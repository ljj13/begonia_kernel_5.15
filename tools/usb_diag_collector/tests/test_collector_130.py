#!/usr/bin/env python3
"""Collector 1.3.0 host tests: presets, ordered queue, virtual-clock long run,
disconnect classification, reconnect and live status publication.

No real serial port or device is touched; collect_live tests substitute a
deterministic in-memory protocol peer.
"""
import argparse
import base64
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest import mock
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import usb_diag_collector as collector


def b3(inner: str, typ: str, seq: int) -> bytes:
    raw = inner.encode("utf-8")
    crc = "%08x" % (zlib.crc32(raw) & 0xFFFFFFFF)
    enc = base64.b64encode(raw).decode("ascii")
    return ("B3|3|a1b2c3d4|%d|%d|%s|%d|%s|%s\n" %
            (seq, 1000 + seq, typ, len(raw), crc, enc)).encode("ascii")


HELLO_V2 = collector.SELFTEST_FIXTURE.splitlines(keepends=True)[0]
HELLO_V3_INNER = HELLO_V2.decode("ascii").strip().replace("proto=2", "proto=3")
HELLO_V3 = b3(HELLO_V3_INNER, "HELLO", 1)


class CommandPresetTests(unittest.TestCase):
    def test_version_and_presets_are_exact_and_ordered(self):
        self.assertEqual(collector.VERSION, "1.6.0")
        self.assertEqual(collector.COMMAND_PRESETS["minimal"], ["VERSION", "UPTIME", "HEARTBEAT", "BOOT_STAGE"])
        self.assertEqual(collector.COMMAND_PRESETS["system"], ["USB", "UFS", "WATCHDOG", "RTC", "REGULATOR"])
        self.assertEqual(collector.COMMAND_PRESETS["power"], ["BATTERY", "THERMAL"])
        self.assertEqual(collector.COMMAND_PRESETS["touch"], ["TOUCH", "DRIVER_STATUS"])
        self.assertEqual(collector.COMMAND_PRESETS["extras"], ["REBOOT_REASON", "ERROR", "SUMMARY"])
        self.assertEqual(collector.COMMAND_PRESETS["detail"],
                         ["WDT_DETAIL", "REGULATOR_DETAIL", "BATTERY_DETAIL", "MT6360",
                          "VBIF", "TOUCH_DETAIL", "ANDROID_OBS"])
        for name in ("minimal", "system", "power", "touch"):
            plan = collector.build_command_plan(preset=name)
            self.assertEqual(plan["mode"], "queued")
            self.assertEqual(plan["preset"], name)
            self.assertEqual(plan["stages"], [{"name": name, "commands": collector.COMMAND_PRESETS[name]}])
            self.assertEqual(plan["commands"], collector.COMMAND_PRESETS[name])

    def test_default_is_one_staged_plan_in_preset_order(self):
        plan = collector.build_command_plan()
        self.assertEqual(plan["mode"], "queued")
        self.assertEqual(plan["preset"], "full")
        self.assertEqual([s["name"] for s in plan["stages"]],
                         ["minimal", "system", "power", "touch", "extras", "detail"])
        expected = []
        for name in ["minimal", "system", "power", "touch", "extras", "detail"]:
            expected.extend(collector.COMMAND_PRESETS[name])
        self.assertEqual(plan["commands"], expected)
        self.assertEqual(len(plan["commands"]), len(set(plan["commands"])))
        self.assertEqual(len(expected), 23)
        parser = collector.build_parser()
        args = parser.parse_args(["collect", "--out", "x"])
        self.assertIsNone(args.commands)
        self.assertIsNone(args.preset)
        self.assertEqual(args.command_timeout, collector.DEFAULT_COMMAND_TIMEOUT)
        self.assertEqual(args.stage_interval, 0.0)
        self.assertEqual(parser.parse_args(["collect", "--out", "x", "--preset", "minimal"]).preset, "minimal")
        self.assertEqual(parser.parse_args(["collect", "--out", "x", "--stages", "system,power"]).preset, "system,power")
        self.assertEqual(collector.build_command_plan(preset="system,power")["commands"],
                         collector.COMMAND_PRESETS["system"] + collector.COMMAND_PRESETS["power"])

    def test_auto_keeps_legacy_pipelined_burst_for_both_protocols(self):
        p3 = collector.build_command_plan(commands="auto", protocol="3")
        self.assertEqual(p3["mode"], "legacy_pipelined")
        self.assertEqual(p3["commands"], collector.parse_commands(collector.V3_DEFAULT_COMMANDS))
        p2 = collector.build_command_plan(commands="auto", protocol="2")
        self.assertEqual(p2["mode"], "legacy_pipelined")
        self.assertEqual(p2["commands"], ["STATUS", "REPORT"])
        self.assertEqual(collector.build_command_plan(commands="none")["mode"], "none")
        custom = collector.build_command_plan(commands="VERSION,UFS")
        self.assertEqual(custom["mode"], "queued")
        self.assertEqual(custom["commands"], ["VERSION", "UFS"])
        with self.assertRaises(ValueError):
            collector.build_command_plan(commands="VERSION", preset="minimal")
        with self.assertRaises(ValueError):
            collector.build_command_plan(preset="does-not-exist")


class CommandQueueVirtualTests(unittest.TestCase):
    def test_strict_order_single_in_flight_and_per_command_accounting(self):
        plan = collector.build_command_plan(preset="minimal")
        q = collector.CommandQueue(plan, timeout=2.0)
        now = 100.0
        delays = [0.03, 0.12, 0.50, 1.90]
        sends, receives = [], []
        self.assertEqual(q.next_send(now)["command"], "VERSION")
        for item, delay in zip(q.items, delays):
            self.assertIs(q.next_send(now), item, "queue must offer exactly the next command")
            q.mark_sent(item, now)
            sends.append((item["command"], now))
            self.assertIsNone(q.next_send(now + delay / 2.0), "no overlapping write while in flight")
            self.assertIsNone(q.next_send(now + delay - 0.001), "still in flight just before response")
            self.assertEqual(q.expire(now + delay - 0.001), [])
            typ = collector.command_response_types(item["command"])[0]
            resolved = q.on_frame(typ, now + delay)
            self.assertIs(resolved, item)
            receives.append(now + delay)
            nxt = q.next_send(now + delay)
            if item["index"] < len(q.items):
                self.assertEqual(nxt["command"], q.items[item["index"]]["command"],
                                 "the next command may be offered only after THIS response resolved")
            else:
                self.assertIsNone(nxt)
            now = now + delay + 0.05
        st = q.status()
        self.assertTrue(st["completed"])
        self.assertEqual(st["mode"], "queued")
        self.assertEqual([it["command"] for it in st["commands"]], plan["commands"])
        self.assertEqual([it["index"] for it in st["commands"]], [1, 2, 3, 4])
        self.assertEqual(st["total"], 4)
        self.assertEqual(st["sent_count"], 4)
        self.assertEqual(st["responded_count"], 4)
        self.assertEqual(st["timed_out_count"], 0)
        self.assertEqual(st["results"], {"response": 4})
        self.assertEqual(st["timeout_classification"],
                         {"response": 4, "timeout": 0, "cancelled": 0, "write_failed": 0, "not_sent": 0, "unsupported": 0})
        for it, sent_t, recv_t, delay in zip(st["commands"], [s[1] for s in sends], receives, delays):
            self.assertEqual(it["result"], "response")
            self.assertTrue(it["sent"] and it["received"] and not it["timed_out"])
            self.assertEqual(it["sent_mono_s"], sent_t)
            self.assertEqual(it["received_mono_s"], recv_t)
            self.assertAlmostEqual(it["elapsed_ms"], delay * 1000.0, places=6)
            self.assertAlmostEqual(it["receive_offset_ms"], (recv_t - 100.0) * 1000.0, places=6)
            self.assertTrue(it["sent_utc"] and it["received_utc"])
            self.assertEqual(it["response_event"], it["expected_responses"][0])
        for prev, cur in zip(st["commands"], st["commands"][1:]):
            self.assertAlmostEqual(cur["interval_since_prev_send_ms"],
                                   (cur["sent_mono_s"] - prev["sent_mono_s"]) * 1000.0, places=6)
        self.assertEqual(st["last_successful_command"]["command"], "BOOT_STAGE")
        self.assertEqual(st["last_successful_command"]["result"], "response")
        self.assertEqual(st["last_successful_stage"], "minimal")
        self.assertEqual(st["last_successful_stage_command_counts"],
                         {"last_completed_ok_stage": "minimal", "stages_ok": ["minimal"]})
        self.assertIsNone(st["last_sent_without_response"])
        self.assertEqual(st["stages"][0]["name"], "minimal")
        self.assertTrue(st["stages"][0]["successful"])
        self.assertGreaterEqual(st["command_interval_ms"]["min"], 50.0)

    def test_delayed_response_within_timeout_is_response_not_timeout(self):
        q = collector.CommandQueue(collector.build_command_plan(commands="UPTIME"), timeout=2.0)
        it = q.next_send(10.0)
        q.mark_sent(it, 10.0)
        self.assertEqual(q.expire(11.999), [])
        self.assertIs(q.on_frame("UPTIME", 11.999), it)
        st = q.status()
        self.assertEqual(st["results"], {"response": 1})
        self.assertAlmostEqual(st["last_successful_command"]["elapsed_ms"], 1999.0, places=6)
        self.assertFalse(st["last_successful_command"]["timed_out"])
        self.assertIsNone(st["last_sent_without_response"])

    def test_timeout_is_classified_separately_and_late_response_never_becomes_success(self):
        q = collector.CommandQueue(collector.build_command_plan(commands="VERSION,UPTIME"), timeout=2.0)
        first = q.next_send(0.0)
        q.mark_sent(first, 0.0)
        self.assertEqual(q.expire(1.999), [])
        expired = q.expire(2.0)
        self.assertEqual([e["command"] for e in expired], ["VERSION"])
        self.assertEqual(first["result"], "timeout")
        self.assertTrue(first["timed_out"])
        self.assertAlmostEqual(first["waited_ms"], 2000.0, places=6)
        second = q.next_send(2.0)
        self.assertEqual(second["command"], "UPTIME", "timed-out command must not block the queue forever")
        q.mark_sent(second, 2.0)
        # A delayed VERSION arrives after it was already classified as a timeout.
        self.assertIsNone(q.on_frame("VERSION", 2.1))
        self.assertEqual(first["result"], "timeout")
        self.assertFalse(first["received"])
        self.assertEqual(second["result"], "awaiting_response")
        self.assertIs(q.on_frame("UPTIME", 2.25), second)
        st = q.status()
        self.assertEqual(st["results"], {"timeout": 1, "response": 1})
        self.assertEqual(st["timeout_classification"],
                         {"response": 1, "timeout": 1, "cancelled": 0, "write_failed": 0, "not_sent": 0, "unsupported": 0})
        self.assertEqual(st["last_successful_command"]["command"], "UPTIME")
        self.assertAlmostEqual(st["last_successful_command"]["elapsed_ms"], 250.0, places=6)
        self.assertEqual(st["last_sent_without_response"]["command"], "VERSION")
        self.assertEqual(st["last_sent_without_response"]["result"], "timeout")
        self.assertEqual(st["last_successful_stage"], "custom")
        self.assertTrue(st["completed"])

    def test_cancel_on_disconnect_keeps_queued_items_not_sent(self):
        q = collector.CommandQueue(collector.build_command_plan(preset="minimal"), timeout=3.0)
        first = q.next_send(0.0)
        q.mark_sent(first, 0.0)
        q.on_frame("VERSION", 0.01)
        second = q.next_send(0.02)
        q.mark_sent(second, 0.02)
        st = q.finish("serial_error_disconnected", 0.5)
        self.assertEqual(st["results"], {"response": 1, "cancelled_disconnect": 1, "not_sent": 2})
        self.assertEqual(st["timed_out_count"], 0)
        self.assertEqual(st["cancelled_count"], 1)
        self.assertEqual(st["not_sent_count"], 2)
        self.assertEqual(st["timeout_classification"]["timeout"], 0)
        self.assertEqual(st["last_successful_command"]["command"], "VERSION")
        self.assertFalse(st["last_successful_stage_command_counts"]["last_completed_ok_stage"])
        self.assertTrue(any(s["abandoned"] for s in st["stages"]))

    def test_long_duration_virtual_clock_over_600_seconds(self):
        # 80 rounds of the complete 23-command V1.4 set = 1840 commands, answered
        # with varied real-looking latencies; every 13th command times out.
        names = collector.build_command_plan()["commands"]
        plan = collector.build_command_plan(commands=",".join(names * 80))
        q = collector.CommandQueue(plan, timeout=3.0)
        start = 1000.0
        now = start
        delays = [0.30, 0.45, 0.60, 0.75, 0.90]
        responded = timed_out = 0
        previous_send = None
        while True:
            item = q.next_send(now)
            if item is None:
                if q.expire(now):
                    timed_out += 1
                nxt = next((it for it in q.items if it["result"] == "queued"), None)
                if nxt is None:
                    break
                self.assertEqual(q.in_flight, None, "a timeout must clear the single in-flight slot")
                now += 0.0001
                continue
            self.assertIsNone(q.in_flight)
            if previous_send is not None:
                self.assertGreaterEqual(now, previous_send)
            q.mark_sent(item, now)
            previous_send = now
            if item["index"] % 13 == 0:
                # Ordinary commands use the short --command-timeout. The
                # seven additive detail commands use the longer progress
                # timeout (60 s default) even when no progress arrives.
                wait_s = 60.0 if item["timeout_policy"] == "detail_progress" else 3.0
                expired = q.expire(now + wait_s - 0.001)
                self.assertEqual(expired, [])
                expired = q.expire(now + wait_s)
                self.assertEqual([e["index"] for e in expired], [item["index"]])
                timed_out += 1
                now += wait_s
            else:
                typ = collector.command_response_types(item["command"])[0]
                delay = delays[(item["index"] - 1) % len(delays)]
                self.assertIs(q.on_frame(typ, now + delay), item)
                responded += 1
                now += delay
            now += 0.0001
        elapsed = now - start
        st = q.status()
        self.assertGreaterEqual(elapsed, 600.0, "virtual long-duration run must span >= 600 simulated seconds")
        total_n = len(names) * 80
        expect_timeouts = total_n // 13
        self.assertEqual(st["total"], total_n)
        self.assertEqual(st["sent_count"], total_n)
        self.assertEqual(st["responded_count"], responded)
        self.assertEqual(st["timed_out_count"], timed_out)
        self.assertEqual(timed_out, expect_timeouts)
        self.assertEqual(responded + timed_out, total_n)
        self.assertEqual(st["results"], {"response": responded, "timeout": timed_out})
        self.assertEqual(st["timeout_classification"]["response"], responded)
        self.assertEqual(st["timeout_classification"]["timeout"], timed_out)
        self.assertTrue(st["completed"])
        self.assertEqual(st["last_successful_stage"], "custom")
        self.assertEqual(st["command_interval_ms"]["count"], total_n - 1)
        self.assertTrue(all(it["elapsed_ms"] is not None for it in st["commands"]))
        self.assertTrue(all(it["sent_utc"] and (it["received_utc"] or it["result"] == "timeout")
                            for it in st["commands"]))
        self.assertGreater(now - start, 0.0)
        self.assertIsNotNone(st["last_successful_command"])


class DisconnectClassificationTests(unittest.TestCase):
    BASE = {
        "session": 1, "port": "COM8", "close_reason": "serial_error_disconnected",
        "started_utc": "2026-12-24T10:00:00.000Z", "ended_utc": "2026-12-24T10:00:10.000Z",
        "duration_s": 10.0, "identity": {"proto": "3", "serial": "BEGONIA-P3D6-0001"},
        "keepalive": {"pong_timeouts": 0}, "commands": {"timed_out_count": 0},
        "crc_errors": 0, "bad_frames": 0,
        "boot_evidence": {"first_uptime_ms": 5000, "last_uptime_ms": 15000, "max_log_seq": 100,
                          "hello_log_seq": 80, "boot_tokens": {"boot_count": 3, "boot_id": "aaa"},
                          "uptime_went_backwards": False, "log_seq_resets": [], "boot_token_changes": []},
    }

    def summary(self, **fields):
        out = json.loads(json.dumps(self.BASE))
        for key, value in fields.items():
            if isinstance(value, dict) and isinstance(out.get(key), dict):
                out[key].update(value)
            else:
                out[key] = value
        return out

    @staticmethod
    def ev(etype, when, target=True, instance=r"USB\VID_18D1&PID_D6D6\BEGONIA-P3D6-0001", device=None):
        rec = {"event_type": etype, "host_time": when, "target_match": target, "instance_id": instance}
        if device:
            rec["device"] = device
            rec["com_port"] = device if etype.startswith("com_") else None
            rec["friendly_name"] = "USB serial device (%s)" % device
        return rec

    def test_usb_disconnect_removal_without_reenumeration(self):
        events = [self.ev("removal", "2026-12-24T10:00:10.100Z"),
                  self.ev("com_removal", "2026-12-24T10:00:10.101Z", device="COM8"),
                  # An unrelated device arrival must not be evidence for the target.
                  self.ev("arrival", "2026-12-24T10:00:12.000Z", target=False, instance="USB\\VID_1234&PID_5678\\X")]
        c = collector.classify_disconnect(self.summary(), usb_events=events)
        self.assertEqual(c["class"], "usb_disconnect")
        self.assertTrue(c["usb_removal_observed"])
        self.assertFalse(c["usb_reenumeration_observed"])
        self.assertEqual(c["usb_removal_utc"], "2026-12-24T10:00:10.100Z")
        self.assertIsNone(c["usb_reenumeration_utc"])
        self.assertIn("usb_target_removal_observed", c["signals"])
        self.assertIn("serial_transport_disconnected", c["signals"])

    def test_serial_drop_without_usb_evidence_does_not_fabricate_usb_events(self):
        c = collector.classify_disconnect(self.summary(), usb_events=[])
        self.assertEqual(c["class"], "usb_disconnect")
        self.assertFalse(c["usb_removal_observed"])
        self.assertFalse(c["usb_reenumeration_observed"])
        self.assertIsNone(c["usb_removal_utc"])
        self.assertFalse(c["usb_events_available"])
        self.assertEqual(c["signals"], ["serial_transport_disconnected"])
        self.assertEqual(c["explanation"], "USB target/COM removed or serial transport dropped without re-enumeration")

    def test_device_reboot_by_usb_reenumeration_on_same_port(self):
        events = [self.ev("removal", "2026-12-24T10:00:10.100Z"),
                  self.ev("arrival", "2026-12-24T10:00:22.200Z", device="COM8"),
                  self.ev("com_arrival", "2026-12-24T10:00:22.201Z", device="COM8")]
        c = collector.classify_disconnect(self.summary(), usb_events=events)
        self.assertEqual(c["class"], "device_reboot")
        self.assertTrue(c["usb_reenumeration_observed"])
        self.assertFalse(c["new_com_port_observed"])
        self.assertEqual(c["reenum_com_ports"], ["COM8"])
        self.assertEqual(c["usb_reenumeration_utc"], "2026-12-24T10:00:22.200Z")
        self.assertIn("usb_target_reenumeration_observed_after_disconnect", c["signals"])

    def test_device_reboot_reenumerated_on_new_com_port(self):
        events = [self.ev("removal", "2026-12-24T10:00:10.100Z"),
                  self.ev("com_arrival", "2026-12-24T10:00:15.000Z", device="COM9")]
        c = collector.classify_disconnect(self.summary(), usb_events=events)
        self.assertEqual(c["class"], "device_reboot")
        self.assertTrue(c["new_com_port_observed"])
        self.assertEqual(c["reenum_com_ports"], ["COM9"])
        self.assertIn("usb_target_reappeared_on_different_com_port", c["signals"])

    def test_arrival_before_disconnect_is_not_reenumeration(self):
        events = [self.ev("arrival", "2026-12-24T10:00:01.000Z", device="COM8"),
                  self.ev("removal", "2026-12-24T10:00:10.100Z")]
        c = collector.classify_disconnect(self.summary(), usb_events=events)
        self.assertEqual(c["class"], "usb_disconnect")
        self.assertFalse(c["usb_reenumeration_observed"])

    def test_device_reboot_from_boot_counter_uptime_and_log_sequence_reset(self):
        prev = self.summary(boot_evidence={"last_uptime_ms": 900000, "max_log_seq": 500,
                                           "boot_tokens": {"boot_count": 3, "boot_id": "aaa"}},
                            session=1, close_reason="usb_disconnect")
        cur = self.summary(boot_evidence={"first_uptime_ms": 1200, "hello_log_seq": 12,
                                          "boot_tokens": {"boot_count": 4, "boot_id": "bbb"}},
                           session=2, started_utc="2026-12-24T10:01:00.000Z",
                           ended_utc="2026-12-24T10:01:05.000Z")
        c = collector.classify_disconnect(cur, previous=prev, usb_events=[])
        self.assertEqual(c["class"], "device_reboot")
        self.assertTrue(c["uptime_reset_across_sessions"])
        self.assertEqual(c["uptime_reset_values"],
                         {"previous_last_uptime_ms": 900000, "current_first_uptime_ms": 1200})
        self.assertTrue(c["log_seq_reset_across_sessions"])
        self.assertEqual(c["log_seq_reset_values"],
                         {"previous_max_log_seq": 500, "current_hello_log_seq": 12})
        self.assertEqual({x["field"] for x in c["boot_tokens_changed"]}, {"boot_count", "boot_id"})
        self.assertFalse(c["usb_reenumeration_observed"])
        self.assertIn("uptime_reset_between_sessions", c["signals"])
        self.assertIn("device_log_sequence_reset", c["signals"])
        self.assertIn("boot_identity_token_changed", c["signals"])
        forward = self.summary(boot_evidence={"first_uptime_ms": 20000, "hello_log_seq": 120,
                                              "boot_tokens": {"boot_count": 4, "boot_id": "bbb"}})
        monotonic = collector.classify_disconnect(forward, previous=cur, usb_events=[])
        self.assertFalse(monotonic["uptime_reset_across_sessions"], "monotonic uptime increase across reconnect is normal")
        self.assertFalse(monotonic["log_seq_reset_across_sessions"])
        self.assertEqual(monotonic["boot_tokens_changed"], [])

    def test_device_reboot_within_session_uptime_backwards(self):
        cur = self.summary(boot_evidence={"uptime_went_backwards": True, "log_seq_resets": [{"previous_max": 10, "observed": 2}]})
        c = collector.classify_disconnect(cur, usb_events=[])
        self.assertEqual(c["class"], "device_reboot")
        self.assertIn("uptime_went_backwards_within_session", c["signals"])
        self.assertIn("device_log_sequence_reset", c["signals"])

    def test_protocol_error_from_reason_or_crc_errors(self):
        c = collector.classify_disconnect(self.summary(close_reason="protocol_error"), usb_events=[])
        self.assertEqual(c["class"], "protocol_error")
        c = collector.classify_disconnect(self.summary(crc_errors=2), usb_events=[])
        self.assertEqual(c["class"], "protocol_error")
        self.assertIn("frame_protocol_errors", c["signals"])
        self.assertEqual(c["crc_errors"], 2)

    def test_device_timeout_from_pong_or_command_timeout_without_reboot(self):
        c = collector.classify_disconnect(self.summary(keepalive={"pong_timeouts": 1}), usb_events=[])
        self.assertEqual(c["class"], "device_timeout")
        self.assertIn("keepalive_pong_timeout", c["signals"])
        cmd = {"index": 1, "command": "UFS", "stage": "system", "result": "timeout", "timed_out": True}
        c = collector.classify_disconnect(self.summary(commands={"timed_out_count": 1, "last_sent_without_response": cmd}),
                                          usb_events=[])
        self.assertEqual(c["class"], "device_timeout")
        self.assertIn("command_response_timeout", c["signals"])
        self.assertEqual(c["last_command_result"], "timeout")

    def test_device_timeout_then_usb_reenumeration_is_classified_reboot_with_timeout_signal(self):
        events = [self.ev("removal", "2026-12-24T10:00:10.100Z"),
                  self.ev("arrival", "2026-12-24T10:00:16.000Z", device="COM8")]
        c = collector.classify_disconnect(self.summary(keepalive={"pong_timeouts": 1}), usb_events=events)
        self.assertEqual(c["class"], "device_reboot")
        self.assertIn("keepalive_pong_timeout", c["signals"])
        self.assertIn("usb_target_reenumeration_observed_after_disconnect", c["signals"])

    def test_host_stopped_and_device_end(self):
        events = [self.ev("removal", "2026-12-24T10:00:10.100Z")]
        for reason in ("duration_reached", "max_events_reached", "heartbeat_target_reached",
                       "max_sessions_reached", "operator_interrupt", "host_stopped"):
            c = collector.classify_disconnect(self.summary(close_reason=reason, keepalive={"pong_timeouts": 2}), usb_events=events)
            self.assertEqual(c["class"], "host_stopped", reason)
        c = collector.classify_disconnect(self.summary(close_reason="device_END_frame"), usb_events=[])
        self.assertEqual(c["class"], "device_session_end")

    def test_reconnect_sequence_classification_uses_previous_session_baseline(self):
        first = self.summary(session=1, ended_utc="2026-12-24T10:00:10.000Z",
                             boot_evidence={"first_uptime_ms": 5000, "last_uptime_ms": 15000, "max_log_seq": 140,
                                            "boot_tokens": {"boot_count": 3}})
        second = self.summary(session=2, started_utc="2026-12-24T10:00:22.000Z",
                              ended_utc="2026-12-24T10:00:30.000Z", close_reason="duration_reached",
                              boot_evidence={"first_uptime_ms": 1800, "last_uptime_ms": 9800, "hello_log_seq": 9,
                                             "boot_tokens": {"boot_count": 4}})
        third = self.summary(session=3, started_utc="2026-12-24T10:00:40.000Z",
                             ended_utc="2026-12-24T10:00:50.000Z",
                             boot_evidence={"first_uptime_ms": 12000, "last_uptime_ms": 21000, "hello_log_seq": 120,
                                            "boot_tokens": {"boot_count": 4}})
        events = [self.ev("removal", "2026-12-24T10:00:10.100Z"),
                  self.ev("arrival", "2026-12-24T10:00:21.500Z", device="COM8")]
        classes = collector.classify_sessions([first, second, third], events)
        self.assertEqual([c["class"] for c in classes], ["device_reboot", "host_stopped", "usb_disconnect"])
        # Arrival belongs to session 1's disconnect window; it is not reused for session 3.
        self.assertTrue(classes[0]["usb_reenumeration_observed"])
        # Boot resets are attributed to the session that booted (session 2 was
        # accepted after session 1's baseline uptime/log sequence/counter).
        self.assertTrue(classes[1]["uptime_reset_across_sessions"])
        self.assertTrue(classes[1]["log_seq_reset_across_sessions"])
        self.assertEqual([c["field"] for c in classes[1]["boot_tokens_changed"]], ["boot_count"])
        self.assertFalse(classes[2]["usb_reenumeration_observed"])
        self.assertFalse(classes[2]["uptime_reset_across_sessions"])


class LiveStatusPublicationTests(unittest.TestCase):
    def test_live_then_disconnected_status_is_atomic_and_never_claims_live_after_finalize(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run"
            ctx = collector.RunContext(out, "collect-live", argparse.Namespace())
            try:
                writer = ctx.new_session("COM8", 115200)
                writer.feed(HELLO_V2)
                self.assertTrue(writer.accepted)
                ka = collector.KeepalivePolicy()
                ka.start(time.monotonic())
                writer.keepalive = ka
                self.assertTrue(ctx.publish_status(force=True))
                doc = json.loads((out / "live_status.json").read_text(encoding="utf-8"))
                self.assertEqual(doc["schema"], collector.LIVE_STATUS_SCHEMA)
                self.assertEqual(doc["version"], "1.6.0")
                self.assertFalse(doc["finished"])
                self.assertTrue(doc["active"])
                self.assertEqual(doc["active_session"], 1)
                entry = doc["sessions"][0]
                self.assertEqual(entry["state"], "connected")
                self.assertTrue(entry["connected"])
                self.assertEqual(entry["port"], "COM8")
                self.assertEqual(entry["protocol_version"], "2")
                self.assertGreater(entry["frames_received"], 0)
                self.assertIsInstance(entry["active_duration_s"], (int, float))
                self.assertIn("keepalive", entry)
                self.assertEqual(entry["commands"]["mode"], "none")
                self.assertIn("pong_timeouts", entry["keepalive"])
                # Finalization freezes the writer; the derived view must flip to disconnected.
                summary = writer.finalize("duration_reached")
                self.assertEqual(summary["state"], "disconnected")
                self.assertTrue(ctx.publish_status(exit_reason="duration_reached", exit_code=0, force=True))
                doc2 = json.loads((out / "live_status.json").read_text(encoding="utf-8"))
                self.assertFalse(doc2["active"])
                self.assertIsNone(doc2["active_session"])
                self.assertEqual(doc2["sessions"][0]["state"], "disconnected")
                self.assertFalse(doc2["sessions"][0]["connected"])
                self.assertEqual(doc2["sessions"][0]["close_reason"], "duration_reached")
                self.assertFalse(list(out.glob("*.tmp")))
                ctx.add_session(summary)
                self.assertTrue(ctx.publish_status(finished=True, exit_reason="duration_reached", exit_code=0,
                                                   sessions_override=ctx.sessions, force=True))
                doc3 = json.loads((out / "live_status.json").read_text(encoding="utf-8"))
                self.assertTrue(doc3["finished"])
                self.assertEqual(doc3["exit_reason"], "duration_reached")
                self.assertEqual(len(doc3["sessions"]), 1)
            finally:
                if not ctx.log_fh.closed:
                    ctx.log_fh.close()

    def test_realtime_status_reports_last_successful_stage_while_session_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "run"
            ctx = collector.RunContext(out, "collect-live", argparse.Namespace())
            try:
                writer = ctx.new_session("COM8", 115200)
                writer.feed(HELLO_V3)
                plan = collector.build_command_plan(preset="minimal")
                q = writer.arm_command_queue(plan, timeout=0.5)
                self.assertIsNotNone(q)
                now = time.monotonic()
                for typ in ("VERSION", "UPTIME"):
                    item = q.next_send(now)
                    q.mark_sent(item, now)
                    q.on_frame(typ, now + 0.01)
                    now += 0.02
                self.assertTrue(ctx.publish_status(force=True))
                doc = json.loads((out / "live_status.json").read_text(encoding="utf-8"))
                cmds = doc["sessions"][0]["commands"]
                self.assertEqual(cmds["mode"], "queued")
                self.assertEqual(cmds["responded_count"], 2)
                self.assertEqual(cmds["last_successful_command"]["command"], "UPTIME")
                self.assertEqual(cmds["last_successful_command"]["result"], "response")
                self.assertEqual(cmds["last_successful_stage"], "minimal")
                self.assertEqual(cmds["awaiting_count"], 0)
                self.assertEqual(doc["sessions"][0]["state"], "connected")
                writer.discard()
            finally:
                if not ctx.log_fh.closed:
                    ctx.log_fh.close()


class LiveCollectorIntegrationTests(unittest.TestCase):
    """Drive collect_live against an in-memory v3 diagnostic peer (no COM port)."""

    @staticmethod
    def _peer(behavior):
        class FakeSerial:
            instances = []

            def __init__(self, port, baud):
                self.port, self.baud, self.closed = port, baud, False
                self.written = []
                self.buf = b""
                self.seq = 2
                self.served = 0
                self.index = len(FakeSerial.instances)
                FakeSerial.instances.append(self)
                self.kind = behavior(self.index)

            def read(self, _size):
                if self.buf:
                    out, self.buf = self.buf, b""
                    return out
                time.sleep(0.001)
                if self.kind == "disconnect" and self.served >= 1:
                    raise collector.SerialAccessError("device removed (test peer)", disconnected=True)
                return b""

            def write(self, data):
                data = bytes(data)
                self.written.append(data)
                if data == collector.HELLO_CHALLENGE:
                    self.buf += HELLO_V3
                    return len(data)
                cmd = data.decode("ascii").strip()
                if cmd == 'PING' and self.kind == 'pong':
                    self.buf += b3('PONG proto=3', 'PONG', self.seq)
                    self.seq += 1
                    return len(data)
                if cmd == "PING" or self.kind == "silent":
                    return len(data)
                if self.kind == "ignore" and cmd == "UPTIME":
                    return len(data)
                typ = collector.command_response_types(cmd)[0]
                seq = self.seq
                self.seq += 1
                self.buf += b3("%s proto=3 seq=%d uptime_ms=%d" % (typ, seq, 5000 + seq), typ, seq)
                self.served += 1
                return len(data)

            def close(self):
                self.closed = True

        return FakeSerial

    def _run(self, tmp, *extra, behavior=None):
        peer = self._peer(behavior or (lambda idx: "normal"))
        candidate = {"port": "COM8", "baud": 115200, "source": "pnp", "identity": "pnp-hint", "target": True}
        args = collector.build_parser().parse_args([
            "collect", "--out", str(Path(tmp) / "run"), "--no-usb-events", "--hello-retries", "0",
            "--handshake-timeout", "1.0", *extra])
        with mock.patch.object(collector, "IS_WINDOWS", True), \
             mock.patch.object(collector, "Win32Serial", peer), \
             mock.patch.object(collector, "discover_windows_ports", return_value=[candidate]):
            rc = collector.collect_live(args)
        return rc, Path(args.out), peer

    def test_first_queued_command_requires_live_roundtrip_if_requested(self):
        for kind in ('silent', 'pong'):
            with tempfile.TemporaryDirectory() as tmp:
                rc, out, peer = self._run(tmp, '--require-initial-pong', '--preset', 'minimal',
                                          '--duration', '0.6', '--ping-interval', '0.1',
                                          '--pong-timeout', '0.08', behavior=lambda i: kind)
                self.assertEqual(rc, 0)
                sent = [v.strip() for v in peer.instances[0].written if v != collector.HELLO_CHALLENGE]
                self.assertEqual(sent[0], b'PING')
                self.assertEqual(sent.count(b'VERSION'), int(kind == 'pong'))
                if kind == 'silent':
                    self.assertEqual(set(sent), {b'PING'})

    def test_default_staged_full_preset_runs_in_one_session_with_per_command_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, peer = self._run(tmp, "--duration", "0.9", "--command-timeout", "0.2")
            self.assertEqual(rc, 0)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["version"], "1.6.0")
            self.assertEqual(manifest["collector_version"], "1.6.0")
            self.assertEqual(len(manifest["sessions"]), 1, "all stages must be appended to the same accepted session")
            s = manifest["sessions"][0]
            self.assertEqual(s["protocol_version"], "3")
            self.assertEqual(s["close_reason"], "duration_reached")
            self.assertEqual(s["disconnect_class"], "host_stopped")
            plan = collector.build_command_plan()
            cmds = s["commands"]
            self.assertEqual(cmds["mode"], "queued")
            self.assertEqual(cmds["preset"], "full")
            self.assertEqual([it["command"] for it in cmds["commands"]], plan["commands"])
            self.assertEqual(cmds["total"], 23)
            self.assertEqual(cmds["sent_count"], 23)
            self.assertEqual(cmds["responded_count"], 23)
            self.assertEqual(cmds["timed_out_count"], 0)
            self.assertTrue(cmds["completed"])
            self.assertEqual(cmds["results"], {"response": 23})
            self.assertEqual(cmds["last_successful_command"]["command"], plan["commands"][-1])
            self.assertEqual(cmds["last_successful_stage"], "detail")
            self.assertIsNone(cmds["last_sent_without_response"])
            self.assertEqual([st["name"] for st in cmds["stages"]], ["minimal", "system", "power", "touch", "extras", "detail"])
            self.assertTrue(all(st["successful"] for st in cmds["stages"]))
            for it in cmds["commands"]:
                self.assertEqual(it["result"], "response")
                self.assertTrue(it["sent"] and it["received"] and not it["timed_out"])
                self.assertIsNotNone(it["sent_mono_s"])
                self.assertGreaterEqual(it["received_mono_s"], it["sent_mono_s"])
                self.assertGreaterEqual(it["elapsed_ms"], 0.0)
                self.assertTrue(it["sent_utc"] and it["received_utc"])
            intervals = [it["interval_since_prev_send_ms"] for it in cmds["commands"][1:]]
            self.assertTrue(all(v is not None and v >= 0 for v in intervals))
            self.assertEqual(cmds["command_interval_ms"]["count"], 22)
            # The wire saw HELLO exactly once and each command exactly once, in order, no PINGs (<20s).
            serial = peer.instances[0]
            self.assertEqual(serial.written[0], collector.HELLO_CHALLENGE)
            wire_commands = [w.decode("ascii").strip() for w in serial.written[1:]]
            self.assertEqual(wire_commands, plan["commands"])
            self.assertNotIn("PING", wire_commands)
            self.assertTrue(serial.closed)
            # Per-command evidence and human-readable log.
            command_records = [json.loads(line) for line in (out / "session_001" / "commands.jsonl").read_text(encoding="utf-8").splitlines()]
            events = [r["event"] for r in command_records]
            self.assertEqual(events.count("command_plan"), 1)
            self.assertEqual(events.count("command_queued"), 23)
            self.assertEqual(events.count("command_sent"), 23)
            self.assertEqual(events.count("command_response"), 23)
            self.assertEqual(events.count("command_timeout"), 0)
            self.assertEqual(events.count("stage_begin"), 6)
            self.assertEqual(events.count("stage_complete"), 6)
            self.assertEqual([r["command"] for r in command_records if r["event"] == "command_sent"], plan["commands"])
            self.assertTrue(all(r["received_utc"] and r["elapsed_ms"] is not None
                                for r in command_records if r["event"] == "command_response"))
            log_text = (out / "collector.log").read_text(encoding="utf-8")
            self.assertEqual(log_text.count("HANDSHAKE_OK"), 1)
            self.assertIn("COMMAND_PLAN port=COM8 mode=queued preset=full", log_text)
            self.assertIn("same_session=1", log_text)
            self.assertEqual(log_text.count("COMMAND_SENT port=COM8"), 23)
            self.assertEqual(log_text.count("COMMAND_RESPONSE port=COM8"), 23)
            self.assertNotIn("COMMAND_TIMEOUT", log_text)
            for cmd in plan["commands"]:
                self.assertIn("command=%s" % cmd, log_text)
            live = json.loads((out / "live_status.json").read_text(encoding="utf-8"))
            self.assertTrue(live["finished"])
            self.assertFalse(live["active"])
            self.assertEqual(live["exit_reason"], "duration_reached")
            self.assertEqual(live["sessions"][0]["disconnect_class"], "host_stopped")
            self.assertEqual(manifest["totals"]["disconnect_classes"], {"host_stopped": 1})
            self.assertEqual(manifest["disconnect_classifications"][0]["class"], "host_stopped")
            self.assertEqual(manifest["command_policy"]["default_preset"], "full")
            self.assertTrue(manifest["command_policy"]["one_in_flight"])
            self.assertEqual(manifest["command_plan"]["mode"], "queued")
            self.assertEqual(json.loads((out / "session_001" / "session_summary.json").read_text(encoding="utf-8"))["disconnect_class"], "host_stopped")

    def test_timed_out_command_logged_then_queue_advances(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, peer = self._run(tmp, "--duration", "0.7", "--commands", "VERSION,UPTIME",
                                      "--command-timeout", "0.06", behavior=lambda idx: "ignore")
            self.assertEqual(rc, 0)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            cmds = manifest["sessions"][0]["commands"]
            self.assertEqual(cmds["mode"], "queued")
            self.assertEqual(cmds["preset"], "custom")
            self.assertEqual(cmds["results"], {"response": 1, "timeout": 1})
            self.assertEqual(cmds["timeout_classification"],
                             {"response": 1, "timeout": 1, "cancelled": 0, "write_failed": 0, "not_sent": 0, "unsupported": 0})
            self.assertEqual(cmds["last_successful_command"]["command"], "VERSION")
            self.assertEqual(cmds["last_sent_without_response"]["command"], "UPTIME")
            self.assertEqual(cmds["last_sent_without_response"]["result"], "timeout")
            self.assertTrue(cmds["last_sent_without_response"]["timed_out"])
            self.assertGreaterEqual(cmds["last_sent_without_response"]["waited_ms"], 60.0)
            self.assertEqual([w.decode("ascii").strip() for w in peer.instances[0].written[1:]], ["VERSION", "UPTIME"])
            log_text = (out / "collector.log").read_text(encoding="utf-8")
            self.assertIn("COMMAND_TIMEOUT port=COM8", log_text)
            self.assertIn("command=UPTIME", log_text)
            self.assertIn("classification=timeout", log_text)
            self.assertEqual(log_text.count("COMMAND_RESPONSE port=COM8"), 1)

    def test_auto_mode_keeps_legacy_pipelined_burst_and_v2_v3_selection(self):
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, peer = self._run(tmp, "--duration", "0.45", "--commands", "auto")
            self.assertEqual(rc, 0)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            s = manifest["sessions"][0]
            expected = collector.parse_commands(collector.V3_DEFAULT_COMMANDS)
            self.assertEqual(s["commands"]["mode"], "legacy_pipelined")
            self.assertEqual(s["commands"]["preset"], "auto")
            self.assertEqual([it["command"] for it in s["commands"]["commands"]], expected)
            wire = [w.decode("ascii").strip() for w in peer.instances[0].written[1:]]
            self.assertEqual(wire, expected, "auto mode still writes the compatible pipelined burst")
            self.assertTrue(all(w in wire for w in expected))
            self.assertIn("HANDSHAKE_OK", (out / "collector.log").read_text(encoding="utf-8"))
            plan2 = collector.build_command_plan(commands="auto", protocol="2")
            self.assertEqual(plan2["commands"], ["STATUS", "REPORT"])
        with tempfile.TemporaryDirectory() as tmp:
            rc, out, peer = self._run(tmp, "--duration", "0.45", "--commands", "none")
            self.assertEqual(rc, 0)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["sessions"][0]["commands"]["mode"], "none")
            self.assertEqual([w for w in peer.instances[0].written[1:]], [])

    def test_reconnect_after_disconnect_creates_second_session_without_losing_first(self):
        peer = self._peer(lambda idx: "disconnect" if idx == 0 else "normal")
        candidate = {"port": "COM8", "baud": 115200, "source": "pnp", "identity": "pnp-hint", "target": True}
        with tempfile.TemporaryDirectory() as tmp:
            args = collector.build_parser().parse_args([
                "collect", "--out", str(Path(tmp) / "run"), "--duration", "1.2", "--no-usb-events",
                "--hello-retries", "0", "--handshake-timeout", "1.0", "--commands", "VERSION",
                "--command-timeout", "0.2", "--reconnect-delay", "0.01", "--reconnect-window", "1.0",
                "--max-sessions", "2"])
            with mock.patch.object(collector, "IS_WINDOWS", True), \
                 mock.patch.object(collector, "Win32Serial", peer), \
                 mock.patch.object(collector, "discover_windows_ports", return_value=[candidate]):
                rc = collector.collect_live(args)
            out = Path(args.out)
            self.assertEqual(rc, 0)
            self.assertEqual(len(peer.instances), 2, "collector must reopen a fresh verified session after disconnect")
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(len(manifest["sessions"]), 2)
            self.assertEqual([s["session"] for s in manifest["sessions"]], [1, 2])
            self.assertEqual(manifest["sessions"][0]["close_reason"], "serial_error_disconnected")
            self.assertEqual(manifest["sessions"][0]["disconnect_class"], "usb_disconnect")
            self.assertEqual(manifest["sessions"][1]["disconnect_class"], "host_stopped")
            self.assertEqual(manifest["totals"]["sessions"], 2)
            # Reconnect count is free from the session records (2 sessions => 1 reconnect).
            self.assertEqual(manifest["totals"]["sessions"] - 1, 1)
            self.assertEqual(manifest["sessions"][0]["commands"]["results"], {"response": 1})
            self.assertEqual(manifest["sessions"][1]["commands"]["results"], {"response": 1})
            self.assertTrue((out / "session_001" / "session_summary.json").is_file())
            self.assertTrue((out / "session_002" / "session_summary.json").is_file())
            log_text = (out / "collector.log").read_text(encoding="utf-8")
            self.assertIn("SERIAL_ERROR port=COM8", log_text)
            self.assertIn("DISCONNECTED port=COM8", log_text)
            self.assertEqual(log_text.count("HANDSHAKE_OK"), 2)
            self.assertEqual(log_text.count("COMMAND_RESPONSE port=COM8"), 2)
            live = json.loads((out / "live_status.json").read_text(encoding="utf-8"))
            self.assertTrue(live["finished"])
            self.assertEqual([s["state"] for s in live["sessions"]], ["disconnected", "disconnected"])
            self.assertEqual([s["session"] for s in live["sessions"]], [1, 2])


if __name__ == "__main__":
    unittest.main(verbosity=2)
