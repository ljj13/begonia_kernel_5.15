"""P3-C.30 deterministic tests for bounded periodic detail sampling.

Virtual monotonic timestamps only: no serial port, device, or wall-clock
sleeping is used by the scheduler scenarios.
"""
import copy
import hashlib
import json
import tempfile
import time
import unittest
from pathlib import Path

import p330_periodic as periodic
import usb_diag_collector as collector


DETAILS = set(periodic.DEFAULT_DETAIL_PERIODS)


class Harness:
    """Small fake clock/queue/MCU. Every detail response publishes a new capture."""

    def __init__(self, preset="full", periods=None, mode="auto", stale=2.5, start=1000.0):
        self.plan = collector.build_command_plan(preset=preset)
        self.config = periodic.make_periodic_config(mode, self.plan, periods, stale)
        self.now = float(start)
        self.q = collector.CommandQueue(self.plan, timeout=4.0, detail_timeout=5.0,
                                        stage_interval=0.0)
        self.sched = periodic.PeriodicDetailScheduler(
            self.config, self.now, "2026-01-01T00:00:00.000Z")
        self.tel = {"interfaces": {}}
        self.serial = 0
        self.keepalive = None
        self.initial_commands = [it["command"] for it in self.q.items]

    def tick(self, now=None):
        if now is not None:
            self.now = float(now)
        return self.sched.tick(self.now, self.q, self.tel, self.keepalive)

    def status(self, now=None):
        return self.sched.status(self.now if now is None else now)

    def record(self, cmd, raw=None):
        self.serial += 1
        n = self.serial
        if raw is None:
            raw = ("raw:%s:%06d" % (cmd, n)).encode("ascii")
        elif isinstance(raw, str):
            raw = raw.encode("ascii")
        digest = hashlib.sha256(raw).digest()
        device_ts = int.from_bytes(digest[:4], "big") % 5000000
        # Host receive wall stamps are deliberately different from the raw
        # device clock and from every other host capture.
        host_stamp = "2026-12-26T15:%02d:%02d.%03dZ" % (
            (n // 60) % 60, n % 60, (n * 37) % 1000)
        return {
            "source": cmd, "requested_source": cmd, "present": True, "errno": 0,
            "state": "complete", "complete": True, "assembled": True,
            "raw": raw.decode("ascii"), "raw_sha256": hashlib.sha256(raw).hexdigest(),
            "raw_length": len(raw), "decoded": [{"sample_serial": int.from_bytes(digest[4:8], "big")}],
            "validity": {"flag": 1, "valid": True, "capture_complete": True,
                         "raw_bytes_complete": True, "device_complete": True},
            "device_timestamp_ms": device_ts, "timestamp_unit": "ms", "timestamp_clock": "device",
            "started_ms": device_ts - 10, "ended_ms": device_ts,
            "host_first_rx_utc": host_stamp, "host_last_rx_utc": host_stamp,
            "chunks": {"declared_total": 1, "received": 1, "valid": 1, "missing_count": 0,
                       "declared_bytes": len(raw), "assembled_bytes": len(raw),
                       "crc32_declared": 0, "crc32_computed": 0, "whole_crc_ok": True},
            "errors": [], "warnings": [], "simulated": True,
        }

    def send_at(self, now):
        self.now = float(now)
        item = self.q.next_send(self.now)
        if item is None:
            raise AssertionError("expected a sendable command at %.6f" % self.now)
        self.q.mark_sent(item, self.now)
        return item

    def finish_at(self, item, now, raw=None):
        self.now = float(now)
        cmd = item["command"]
        if cmd in DETAILS:
            self.tel["interfaces"][cmd] = self.record(cmd, raw)
        frame_type = item["expected_responses"][0]
        self.q.on_frame(frame_type, self.now)
        if item["received"] is not True:
            raise AssertionError("frame did not close %s: %s" % (cmd, item["result"]))
        self.sched.tick(self.now, self.q, self.tel, self.keepalive)

    @staticmethod
    def initial_duration(cmd):
        if cmd == "REGULATOR_DETAIL":
            return 2.0
        return 0.25 if cmd in DETAILS else 0.05

    def drain_initial(self):
        """Complete exactly the planned initial sweep; never send periodic items."""
        count = len(self.q.items)
        self.tick(self.now)
        while any(it["result"] == "queued" for it in self.q.items[:count]):
            item = self.send_at(self.now)
            if item.get("periodic"):
                raise AssertionError("periodic item overtook the initial sweep")
            self.finish_at(item, self.now + self.initial_duration(item["command"]))
        if any(it["result"] != "response" for it in self.q.items[:count]):
            raise AssertionError("initial sweep did not succeed")
        self.tick(self.now)
        return self.now

    def run_until(self, end, duration_for=None, raw_for=None):
        """Run ready periodic work until virtual time reaches end."""
        while self.now < end:
            self.tick(self.now)
            item = self.q.next_send(self.now)
            if item is None:
                due = [s["next_due_mono_s"] for s in self.status()["sources"].values()
                       if s["next_due_mono_s"] is not None]
                if not due or min(due) > end:
                    break
                self.now = max(self.now, min(due))
                continue
            if not item.get("periodic"):
                raise AssertionError("unexpected non-periodic work after initial sweep")
            cmd = item["command"]
            self.q.mark_sent(item, self.now)
            duration = duration_for(cmd) if duration_for else (0.01 if cmd == "WDT_DETAIL" else 0.2)
            raw = raw_for(item) if raw_for else None
            self.finish_at(item, self.now + duration, raw)


class PeriodicConfigTests(unittest.TestCase):
    def test_defaults_full_and_detail_enable_seven_sources(self):
        self.assertEqual(periodic.DEFAULT_DETAIL_PERIODS, {
            "WDT_DETAIL": 5.0, "TOUCH_DETAIL": 2.0, "BATTERY_DETAIL": 10.0,
            "VBIF": 10.0, "MT6360": 10.0, "REGULATOR_DETAIL": 30.0, "ANDROID_OBS": 15.0,
        })
        for preset in ("full", "detail"):
            plan = collector.build_command_plan(preset=preset)
            cfg = periodic.make_periodic_config("auto", plan)
            self.assertTrue(cfg["enabled"])
            self.assertEqual(set(cfg["periods"]), DETAILS)
            self.assertEqual(set(cfg["present"]), DETAILS)
            self.assertEqual(cfg["stale_after_periods"], 2.5)
            for name, seconds in periodic.DEFAULT_DETAIL_PERIODS.items():
                self.assertEqual(cfg["periods"][name], seconds)
                self.assertEqual(cfg["periods"][name] * cfg["stale_after_periods"], seconds * 2.5)

    def test_legacy_plans_disabled_but_explicit_on_is_source_filtered(self):
        for preset in ("minimal", "quick", "registers"):
            try:
                plan = collector.build_command_plan(preset=preset)
            except ValueError:
                continue
            cfg = periodic.make_periodic_config("auto", plan)
            self.assertFalse(cfg["enabled"], preset)
        cfg = periodic.make_periodic_config("auto", collector.build_command_plan(commands="VERSION,UPTIME"))
        self.assertFalse(cfg["enabled"])
        cfg = periodic.make_periodic_config("on", collector.build_command_plan(commands="VERSION,WDT_DETAIL"),
                                           {"WDT_DETAIL": 0.25}, stale_after_periods=4)
        self.assertTrue(cfg["enabled"])
        self.assertEqual(set(cfg["present"]), {"WDT_DETAIL"})
        self.assertEqual(cfg["stale_after_periods"], 4.0)
        self.assertEqual(cfg["periods"]["WDT_DETAIL"], 0.25)
        self.assertEqual(cfg["periods"]["WDT_DETAIL"] * cfg["stale_after_periods"], 1.0)
        for bad in ({"WDT_DETAIL": 0}, {"WDT_DETAIL": -1}, {"WDT_DETAIL": float("nan")}):
            with self.assertRaises(ValueError):
                periodic.make_periodic_config("off", None, bad)
        with self.assertRaises(ValueError):
            periodic.make_periodic_config("off", None, None, 0)
        with self.assertRaises(ValueError):
            periodic.make_periodic_config("sometimes", None)

    def test_disabled_status_is_honest_and_has_no_success(self):
        h = Harness(preset="full", mode="off")
        h.drain_initial()
        st = h.status()
        self.assertFalse(st["enabled"])
        for s in st["sources"].values():
            self.assertEqual(s["freshness"], "disabled")
            self.assertFalse(s["freshness"] == "fresh")
            self.assertFalse(s["current"])
            self.assertIsNone(s["last_success"])
            self.assertIsNone(s["age_s"])
            self.assertEqual(s["attempt_count"], 0)
        self.assertEqual(sum(it.get("periodic", False) for it in h.q.items), 0)


class PeriodicRuntimeTests(unittest.TestCase):
    def test_full_initial_23_then_every_detail_repeats(self):
        h = Harness(preset="full")
        self.assertEqual(len(h.initial_commands), 23)
        self.assertEqual(h.initial_commands[:16], [
            "VERSION", "UPTIME", "HEARTBEAT", "BOOT_STAGE", "USB", "UFS", "WATCHDOG", "RTC",
            "REGULATOR", "BATTERY", "THERMAL", "TOUCH", "DRIVER_STATUS", "REBOOT_REASON",
            "ERROR", "SUMMARY"])
        self.assertEqual(set(h.initial_commands[16:]), DETAILS)
        t0 = h.drain_initial()
        self.assertEqual([it["command"] for it in h.q.items[:23]], h.initial_commands)
        self.assertTrue(all(it["stage"] != "periodic_detail" for it in h.q.items[:23]))
        self.assertEqual(sum(it.get("periodic", False) for it in h.q.items), 0)
        first = {k: s["last_success"]["host_receive_mono_s"] for k, s in h.status()["sources"].items()}
        initial_records = copy.deepcopy(h.tel)
        # The slow initial regulator still succeeds; all seven trackers say fresh.
        self.assertEqual(h.status()["sources"]["REGULATOR_DETAIL"]["success_count"], 1)
        self.assertTrue(all(s["freshness"] == "fresh" for s in h.status()["sources"].values()))
        durations = {"TOUCH_DETAIL": 0.12, "WDT_DETAIL": 0.1, "REGULATOR_DETAIL": 1.2,
                     "BATTERY_DETAIL": 0.08, "VBIF": 0.06, "MT6360": 0.09, "ANDROID_OBS": 0.4}
        h.run_until(t0 + 75.0, durations.__getitem__)
        st = h.status()
        periodic_items = [it for it in h.q.items if it.get("periodic")]
        self.assertGreaterEqual(len(periodic_items), 14)
        self.assertTrue(all(it["result"] == "response" for it in periodic_items))
        self.assertTrue(all(it["stage"] == "periodic_detail" for it in periodic_items))
        self.assertTrue(all(it["timeout_policy"] == "detail_progress" for it in periodic_items))
        self.assertEqual([it["index"] for it in h.q.items[:23]], list(range(1, 24)))
        for cmd in sorted(DETAILS):
            s = st["sources"][cmd]
            self.assertGreaterEqual(s["success_count"], 2, cmd)
            self.assertGreaterEqual(s["attempt_count"], 2, cmd)
            self.assertEqual(s["failure_count"], 0, cmd)
            self.assertGreater(s["last_success"]["host_receive_mono_s"], first[cmd], cmd)
            self.assertNotEqual(s["last_success"]["raw_sha256"], initial_records["interfaces"][cmd]["raw_sha256"], cmd)
            self.assertEqual(s["last_success"]["device_timestamp_ms"],
                             h.tel["interfaces"][cmd]["device_timestamp_ms"], cmd)
            self.assertIn("host_receive_utc", s["last_success"])
            self.assertFalse(s["last_success"]["host_receive_utc"] == s["last_success"]["device_timestamp_ms"])
        reg = [it["elapsed_ms"] for it in periodic_items if it["command"] == "REGULATOR_DETAIL"]
        self.assertTrue(reg and reg[0] >= 1200.0)
        self.assertTrue(all(it["periodic_round"] >= 1 for it in periodic_items))
        self.assertEqual(st["counts"]["success_count"], sum(s["success_count"] for s in st["sources"].values()))
        # JSON boundary: validation/metrics persist without raw bytes objects.
        decoded = json.loads(json.dumps(st))
        self.assertEqual(decoded["schema"], "begonia-usbdiag-periodic-detail/1")
        self.assertTrue(decoded["sources"]["VBIF"]["last_success"]["raw_sha256"])

    def test_slow_regulator_has_one_attempt_no_catchup_and_coalesces(self):
        periods = {name: 1000.0 for name in DETAILS}
        periods["REGULATOR_DETAIL"] = 4.0
        h = Harness(preset="detail", periods=periods)
        h.drain_initial()
        due = h.status()["sources"]["REGULATOR_DETAIL"]["next_due_mono_s"]
        h.tick(due)
        queued = [it for it in h.q.items if it.get("periodic")]
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]["command"], "REGULATOR_DETAIL")
        item = h.send_at(due)
        self.assertIs(h.q.in_flight, item)
        old = copy.deepcopy(h.status(due + 0.1)["sources"]["REGULATOR_DETAIL"]["last_success"])
        for delta in (0.5, 3.99, 6.0):
            h.tick(due + delta)
            self.assertEqual(sum(it.get("periodic", False) for it in h.q.items), 1)
            self.assertIsNone(h.q.next_send(due + delta))
            self.assertEqual(h.status(due + delta)["sources"]["REGULATOR_DETAIL"]["state"], "in_flight")
        # The old capture remains bit-for-bit identical during the long export.
        self.assertEqual(h.tel["interfaces"]["REGULATOR_DETAIL"]["raw_sha256"], old["raw_sha256"])
        h.finish_at(item, due + 7.0)
        s = h.status()["sources"]["REGULATOR_DETAIL"]
        self.assertEqual(s["success_count"], 2)
        self.assertEqual(s["coalesced_count"], 1)  # floor(7 / 4), no backlog
        self.assertEqual(s["last_success"]["host_receive_mono_s"], due + 7.0)
        self.assertNotEqual(s["last_success"]["raw_sha256"], old["raw_sha256"])
        self.assertEqual(s["next_due_mono_s"], due + 11.0)
        for when in (due + 8.0, due + 10.999):
            h.tick(when)
            self.assertEqual(sum(it.get("periodic", False) for it in h.q.items), 1)
        h.tick(due + 11.0)
        self.assertEqual(sum(it.get("periodic", False) for it in h.q.items), 2)
        nxt = h.send_at(due + 11.0)
        h.finish_at(nxt, due + 11.2)
        s = h.status()["sources"]["REGULATOR_DETAIL"]
        self.assertEqual(s["attempt_count"], 3)
        self.assertEqual(s["success_count"], 3)
        self.assertEqual(s["coalesced_count"], 1)
        self.assertEqual(s["next_due_mono_s"], due + 15.2)

    def test_timeout_ages_to_stale_then_recovers_without_catchup(self):
        periods = {name: 1000.0 for name in DETAILS}
        periods["WDT_DETAIL"] = 4.0
        h = Harness(preset="detail", periods=periods, stale=1.0)
        h.drain_initial()
        s0 = h.status()["sources"]["WDT_DETAIL"]
        first = copy.deepcopy(s0["last_success"])
        self.assertEqual(s0["freshness"], "fresh")
        self.assertTrue(s0["current"])
        self.assertGreater(s0["age_s"], 0.0)
        self.assertLessEqual(s0["age_s"], s0["stale_after_s"])
        due = s0["next_due_mono_s"]
        h.tick(due)
        timed = h.send_at(due)
        self.assertEqual(h.status(due)["sources"]["WDT_DETAIL"]["freshness"], "fresh")
        stale = h.status(due + 0.1)["sources"]["WDT_DETAIL"]
        self.assertEqual(stale["freshness"], "stale")
        self.assertFalse(stale["current"])
        self.assertGreater(stale["age_s"], stale["stale_after_s"])
        self.assertEqual(stale["last_success"], first)
        self.assertEqual(h.q.items[-1]["result"], "awaiting_response")
        expired = h.q.expire(due + 5.1)
        self.assertEqual(expired, [timed])
        h.tick(due + 5.1)
        failed = h.status(due + 5.1)["sources"]["WDT_DETAIL"]
        self.assertEqual(failed["timeout_count"], 1)
        self.assertEqual(failed["failure_count"], 1)
        self.assertEqual(failed["success_count"], 1)
        self.assertEqual(failed["last_attempt_result"], "timeout")
        self.assertEqual(failed["last_success"], first)
        self.assertFalse(failed["current"])
        self.assertEqual(failed["coalesced_count"], 1)
        self.assertEqual(failed["next_due_mono_s"], due + 9.1)
        self.assertEqual(sum(it.get("periodic", False) for it in h.q.items), 1)
        h.tick(due + 9.1)
        retry = h.send_at(due + 9.1)
        self.assertIsNot(timed, retry)
        self.assertGreater(retry["index"], timed["index"])
        h.finish_at(retry, due + 9.35)
        fresh = h.status(due + 9.35)["sources"]["WDT_DETAIL"]
        self.assertEqual(fresh["success_count"], 2)
        self.assertEqual(fresh["failure_count"], 1)
        self.assertEqual(fresh["freshness"], "fresh")
        self.assertTrue(fresh["current"])
        self.assertEqual(fresh["last_success"]["host_receive_mono_s"], due + 9.35)
        self.assertNotEqual(fresh["last_success"]["raw_sha256"], first["raw_sha256"])

    def test_write_failure_and_repeated_old_capture_cannot_refresh(self):
        periods = {name: 1000.0 for name in DETAILS}
        periods["WDT_DETAIL"] = 4.0
        h = Harness(preset="detail", periods=periods, stale=1.0)
        h.drain_initial()
        s0 = h.status()["sources"]["WDT_DETAIL"]
        old = copy.deepcopy(s0["last_success"])
        h.tick(s0["next_due_mono_s"])
        item = h.q.next_send(s0["next_due_mono_s"])
        h.q.mark_write_failed(item, s0["next_due_mono_s"], "simulated EIO")
        h.tick(s0["next_due_mono_s"] + 0.01)
        s = h.status()["sources"]["WDT_DETAIL"]
        self.assertEqual(s["write_failed_count"], 1)
        self.assertEqual(s["failure_count"], 1)
        self.assertEqual(s["attempt_count"], 2)
        self.assertEqual(s["attempt_seq"], 2)
        self.assertEqual(s["last_attempt_result"], "write_failed")
        self.assertEqual(s["last_success"], old)
        due = s["next_due_mono_s"]
        self.assertEqual(due, s0["next_due_mono_s"] + 0.01 + 4.0)
        h.tick(due)
        item = h.send_at(due)
        # END alone, with no new META/raw capture, is not a successful sample.
        h.q.on_frame(item["expected_responses"][0], due + 0.2)
        h.tick(due + 0.2)
        s = h.status()["sources"]["WDT_DETAIL"]
        self.assertEqual(s["success_count"], 1)
        self.assertEqual(s["stale_capture_count"], 1)
        self.assertEqual(s["last_attempt_result"], "response")
        self.assertEqual(s["failure_count"], 2)
        self.assertEqual(s["last_success"], old)
        self.assertFalse(s["last_attempt"]["success"])
        self.assertEqual(s["last_attempt"]["validity"], 1)
        self.assertEqual(s["last_attempt"]["failure_reason"], "stale_capture_from_previous_attempt")
        self.assertFalse(s["current"])
        self.assertTrue(s["freshness"] == "fresh" or s["freshness"] == "stale")
        # A real new capture on the retry is accepted and refreshes the age.
        due2 = s["next_due_mono_s"]
        h.tick(due2)
        retry = h.send_at(due2)
        h.finish_at(retry, due2 + 0.3)
        s = h.status()["sources"]["WDT_DETAIL"]
        self.assertEqual(s["success_count"], 2)
        self.assertEqual(s["freshness"], "fresh")
        self.assertTrue(s["current"])
        self.assertEqual(s["age_s"], 0.0)
        self.assertNotEqual(s["last_success"]["raw_sha256"], old["raw_sha256"])

    def test_battery_and_vbif_are_independent_but_compare_raw_hashes(self):
        periods = {name: 1000.0 for name in DETAILS}
        periods["BATTERY_DETAIL"] = 1.0
        periods["VBIF"] = 2.0
        h = Harness(preset="detail", periods=periods, stale=4.0)
        h.drain_initial()
        st = h.status()
        b0, v0 = st["sources"]["BATTERY_DETAIL"], st["sources"]["VBIF"]
        self.assertNotEqual(b0["last_success"]["host_receive_mono_s"], v0["last_success"]["host_receive_mono_s"])
        self.assertFalse(st["battery_diag_consistency"]["latest_raw_sha256_equal"])
        self.assertFalse(st["battery_diag_consistency"]["same_snapshot_observed"])
        raw = b"BATTERY_DIAG;voltage_mv=3948;current_ua=-90000;capacity=268"
        seen = {}

        def raw_for(item):
            if item["command"] in ("BATTERY_DETAIL", "VBIF"):
                return raw
            return None

        def duration(cmd):
            return 0.11 if cmd in ("BATTERY_DETAIL", "VBIF") else 100000.0

        # Drain until both have taken at least one periodic sample.
        h.run_until(h.now + 4.0, duration, raw_for)
        st = h.status()
        b, v = st["sources"]["BATTERY_DETAIL"], st["sources"]["VBIF"]
        self.assertGreaterEqual(b["success_count"], 3)
        self.assertGreaterEqual(v["success_count"], 2)
        self.assertNotEqual(b["last_success"]["host_receive_mono_s"], v["last_success"]["host_receive_mono_s"])
        self.assertNotEqual(b["next_due_mono_s"], v["next_due_mono_s"])
        self.assertEqual(b["period_s"], 1.0)
        self.assertEqual(v["period_s"], 2.0)
        self.assertEqual(b["last_success"]["raw_sha256"], v["last_success"]["raw_sha256"])
        self.assertEqual(b["last_success"]["device_timestamp_ms"], v["last_success"]["device_timestamp_ms"])
        # Wall-clock UTC is millisecond-resolution and two virtual completions
        # may share a real millisecond; ordering is established by monotonic
        # receive times above, not by manufacturing different wall timestamps.
        self.assertTrue(str(b["last_success"]["host_receive_utc"]).endswith("Z"))
        self.assertTrue(str(v["last_success"]["host_receive_utc"]).endswith("Z"))
        self.assertTrue(st["battery_diag_consistency"]["latest_raw_sha256_equal"])
        self.assertTrue(st["battery_diag_consistency"]["same_snapshot_observed"])
        self.assertEqual(st["battery_diag_consistency"]["mode"], "independent_periodic_samples")
        self.assertFalse(st["battery_diag_consistency"]["same_capture_guaranteed"])
        # Advance the earlier-due battery turns until VBIF owns the next slot.
        # A later VBIF capture must not overwrite the retained battery sample.
        for _ in range(8):
            s_now = h.status()["sources"]
            due_b = s_now["BATTERY_DETAIL"]["next_due_mono_s"]
            due_v = s_now["VBIF"]["next_due_mono_s"]
            if due_v < due_b:
                break
            self.assertLess(due_b, due_v)
            h.tick(due_b)
            battery_next = h.send_at(due_b)
            self.assertEqual(battery_next["command"], "BATTERY_DETAIL")
            h.finish_at(battery_next, due_b + 0.11, raw)
        else:
            self.fail("VBIF did not receive a sampling turn")
        due_v = s_now["VBIF"]["next_due_mono_s"]
        h.tick(due_v)
        nxt = h.send_at(due_v)
        self.assertEqual(nxt["command"], "VBIF")
        h.finish_at(nxt, due_v + 0.11, b"newer VBIF battery_diag snapshot")
        changed = h.status()
        self.assertFalse(changed["battery_diag_consistency"]["latest_raw_sha256_equal"])
        self.assertFalse(changed["battery_diag_consistency"]["same_snapshot_observed"])
        self.assertEqual(changed["sources"]["BATTERY_DETAIL"]["last_success"]["raw_sha256"],
                         b["last_success"]["raw_sha256"])

    def test_keepalive_pending_or_due_has_priority_over_bulk(self):
        periods = {name: 1000.0 for name in DETAILS}
        periods["WDT_DETAIL"] = 4.0
        h = Harness(preset="detail", periods=periods)
        t0 = h.drain_initial()
        due = h.status()["sources"]["WDT_DETAIL"]["next_due_mono_s"]
        ka = collector.KeepalivePolicy(interval=due - t0, pong_timeout=3.0)
        ka.start(t0)
        self.assertEqual(h.sched.tick(due, h.q, h.tel, ka), None)
        self.assertEqual(sum(it.get("periodic", False) for it in h.q.items), 0)
        self.assertEqual(h.status(due)["sources"]["WDT_DETAIL"]["state"], "backpressured")
        self.assertGreaterEqual(h.status(due)["sources"]["WDT_DETAIL"]["deferred_count"], 1)
        self.assertTrue(ka.take_ping(due))
        self.assertIsNone(h.sched.tick(due + 0.2, h.q, h.tel, ka))
        self.assertEqual(sum(it.get("periodic", False) for it in h.q.items), 0)
        self.assertIsNone(h.q.next_send(due + 0.2))
        self.assertEqual(ka.on_pong(due + 0.3)[0], "ok")
        h.now = due + 0.3
        h.sched.tick(h.now, h.q, h.tel, ka)
        self.assertEqual(sum(it.get("periodic", False) for it in h.q.items), 1)
        item = h.q.next_send(h.now)
        self.assertEqual(item["command"], "WDT_DETAIL")
        h.q.mark_sent(item, h.now)
        self.assertEqual(h.sched.tick(due + 0.5, h.q, h.tel, ka), None)
        self.assertEqual(sum(it.get("periodic", False) for it in h.q.items), 1)
        h.finish_at(item, due + 0.6)
        self.assertEqual(h.status(due + 0.6)["sources"]["WDT_DETAIL"]["success_count"], 2)
        # A due-but-not-yet-pending PING also keeps bulk queued.
        ka2 = collector.KeepalivePolicy(interval=0.5, pong_timeout=3.0)
        ka2.start(due + 0.6)
        due2 = h.status(due + 0.6)["sources"]["WDT_DETAIL"]["next_due_mono_s"]
        self.assertGreaterEqual(due2, due + 4.6)
        self.assertGreater(due2, due + 0.6 + 0.5 + 0.1)
        # Force next ping due at the sample timestamp without changing cadence.
        ka2.next_ping_at = due2 - 0.001
        self.assertIsNone(h.sched.tick(due2, h.q, h.tel, ka2))
        self.assertEqual(sum(it.get("periodic", False) for it in h.q.items), 1)
        self.assertGreaterEqual(h.status(due2)["sources"]["WDT_DETAIL"]["deferred_count"], 2)

    def test_retention_is_bounded_and_scheduler_counts_survive_pruning(self):
        periods = {name: 1000.0 for name in DETAILS}
        periods["WDT_DETAIL"] = 0.05
        h = Harness(preset="detail", periods=periods, stale=4.0)
        t0 = h.drain_initial()
        h.run_until(t0 + 18.0)
        st = h.status()
        retained = [it for it in h.q.items if it.get("periodic")]
        self.assertEqual(len(retained), collector.CommandQueue.PERIODIC_HISTORY_LIMIT)
        self.assertEqual(len(h.q.items), 7 + 128)  # seven initial items stay intact
        self.assertGreater(h.q.periodic_items_dropped, 128)
        wdt = st["sources"]["WDT_DETAIL"]
        self.assertEqual(wdt["success_count"], 1 + h.q.periodic_items_dropped + len(retained))
        self.assertEqual(wdt["success_count"], wdt["attempt_count"])
        qs = h.q.status()
        self.assertEqual(qs["periodic_history_limit"], 128)
        self.assertEqual(qs["periodic_items_dropped"], h.q.periodic_items_dropped)
        self.assertEqual(qs["periodic_items_retained"], 128)
        self.assertTrue(all(it["result"] == "response" for it in retained))
        self.assertEqual([it["index"] for it in retained], sorted(it["index"] for it in retained))
        self.assertEqual(retained[-1]["index"] - retained[0]["index"], len(retained) - 1)
        self.assertGreater(retained[-1]["index"], 128)
        self.assertEqual(st["sources"]["WDT_DETAIL"]["last_success"]["raw_sha256"],
                         h.tel["interfaces"]["WDT_DETAIL"]["raw_sha256"])
        self.assertEqual(h.q.items[0]["command"], "WDT_DETAIL")
        self.assertFalse(any(it.get("periodic") for it in h.q.items[:7]))


class RestartAndStatusPlumbingTests(unittest.TestCase):
    def test_finish_freezes_ages_and_new_scheduler_starts_empty(self):
        periods = {name: 1000.0 for name in DETAILS}
        periods["WDT_DETAIL"] = 4.0
        old = Harness(preset="detail", periods=periods)
        old.drain_initial()
        s0 = old.status()["sources"]["WDT_DETAIL"]
        old.tick(s0["next_due_mono_s"])
        item = old.send_at(s0["next_due_mono_s"])
        old.finish_at(item, s0["next_due_mono_s"] + 0.3)
        live = old.status()
        self.assertEqual(live["sources"]["WDT_DETAIL"]["success_count"], 2)
        self.assertTrue(live["sources"]["WDT_DETAIL"]["current"])
        old.q.finish("device_restarted", old.now + 1000.0)
        old.sched.finish(old.now + 1000.0, old.q, old.tel, "device_restarted")
        finished = old.status(old.now + 1000.0)
        self.assertTrue(finished["finished"])
        self.assertEqual(finished["finish_reason"], "device_restarted")
        for s in finished["sources"].values():
            self.assertEqual(s["freshness"], "session_closed")
            self.assertFalse(s["current"])
            self.assertIsNone(s["next_due_mono_s"])
            self.assertGreaterEqual(s["age_s"], 1000.0)
            self.assertIsNotNone(s["last_success"])  # history retained, explicitly closed
        # Same Python process, new connection: fresh scheduler/writer state.
        new = Harness(preset="detail", periods=periods, start=old.now + 2000.0)
        fresh = new.status()
        self.assertFalse(fresh["finished"])
        for s in fresh["sources"].values():
            self.assertIsNone(s["last_success"])
            self.assertIsNone(s["age_s"])
            self.assertIsNone(s["last_attempt"])
            self.assertEqual(s["success_count"], 0)
            self.assertEqual(s["attempt_count"], 0)
            self.assertEqual(s["freshness"], "awaiting_first_success")
            self.assertFalse(s["current"])
        self.assertEqual(new.q.items and sum(it.get("periodic", False) for it in new.q.items), 0)
        self.assertFalse(fresh["battery_diag_consistency"]["both_last_success"])
        self.assertIsNone(fresh["battery_diag_consistency"]["latest_raw_sha256_equal"])
        self.assertFalse(fresh["battery_diag_consistency"]["same_snapshot_observed"])

    def test_session_writer_resets_state_and_live_status_marks_closed_session(self):
        periods = {name: 1000.0 for name in DETAILS}
        periods["WDT_DETAIL"] = 3.0
        cfg = periodic.make_periodic_config("auto", collector.build_command_plan(preset="detail"), periods)

        class Stream:
            def __init__(self, rec):
                self.rec = rec

            def record(self, *args, **kwargs):
                return copy.deepcopy(self.rec)

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            root = Path(tmp)
            w1 = collector.SessionWriter(root, 1, "COM_TEST", 115200, simulated=True)
            self.addCleanup(w1.discard)
            self.assertEqual(w1.detail.streams, {})
            self.assertIsNone(w1.periodic_status())
            w1._accept()
            q1 = w1.arm_command_queue(collector.build_command_plan(commands="WDT_DETAIL"), periodic_config=cfg)
            self.assertIsNotNone(w1.periodic_status())
            w1.detail_periodic._bind(q1)
            s = w1.detail_periodic.started["WDT_DETAIL"]
            s["_initial_item"] = None
            s["_initial_done"] = True
            s["next_due_mono_s"] = time.monotonic()
            q1.items[0]["result"] = "response"
            now = time.monotonic()
            h = Harness(preset="detail", periods=periods)
            old_rec = h.record("WDT_DETAIL")
            stream = Stream(old_rec)
            w1.detail.streams["WDT_DETAIL"] = stream
            w1.detail_periodic.tick(now, q1, w1.telemetry_status(), None)
            item = q1.next_send(now)
            self.assertEqual(item["command"], "WDT_DETAIL")
            self.assertTrue(item.get("periodic"))
            q1.mark_sent(item, now)
            # The response publishes a genuinely new capture (new raw and host stamps).
            rec = h.record("WDT_DETAIL", b"fresh WDT capture after real response")
            stream.rec = rec
            q1.on_frame(item["expected_responses"][0], now + 0.05)
            w1.detail_periodic.tick(now + 0.05, q1, w1.telemetry_status(), None)
            live = w1.live_status()
            self.assertEqual(live["periodic_detail"]["schema"], periodic.PeriodicDetailScheduler.SCHEMA)
            self.assertEqual(live["periodic_detail"]["sources"]["WDT_DETAIL"]["success_count"], 1)
            self.assertTrue(live["periodic_detail"]["sources"]["WDT_DETAIL"]["current"])
            self.assertEqual(live["telemetry"]["periodic_detail"]["sources"]["WDT_DETAIL"]["last_success"]["raw_sha256"],
                             rec["raw_sha256"])
            old_hash = live["periodic_detail"]["sources"]["WDT_DETAIL"]["last_success"]["raw_sha256"]
            w1.detail_periodic.finish(time.monotonic(), q1, w1.telemetry_status(), "disconnected")
            closed = w1.live_status()
            self.assertFalse(closed["periodic_detail"]["sources"]["WDT_DETAIL"]["current"])
            self.assertEqual(closed["periodic_detail"]["sources"]["WDT_DETAIL"]["freshness"], "session_closed")
            # A reconnect gets a different SessionWriter and its own state/run directory.
            w2 = collector.SessionWriter(root, 2, "COM_TEST", 115200, simulated=True)
            self.addCleanup(w2.discard)
            w2._accept()
            w2.arm_command_queue(collector.build_command_plan(commands="WDT_DETAIL"), periodic_config=cfg)
            live2 = w2.live_status()
            s2 = live2["periodic_detail"]["sources"]["WDT_DETAIL"]
            self.assertIsNone(s2["last_success"])
            self.assertEqual(s2["success_count"], 0)
            self.assertFalse(s2["current"])
            self.assertEqual(s2["freshness"], "awaiting_first_success")
            self.assertEqual(live2["telemetry"]["interfaces"]["WDT_DETAIL"]["state"], "not_requested")
            self.assertNotEqual(closed["periodic_detail"]["sources"]["WDT_DETAIL"]["last_success"]["raw_sha256"], None)
            self.assertEqual(old_hash, rec["raw_sha256"])
            w1.discard()
            w2.discard()


if __name__ == "__main__":
    unittest.main()
