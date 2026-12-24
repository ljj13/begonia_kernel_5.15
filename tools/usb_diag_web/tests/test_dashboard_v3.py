"""Dashboard 3.0 tests: live freshness state machine, replay, simulation, HTTP.

These tests are read-only host tests. They never open a serial port and never
talk to a device. The E2 replay test uses the twelve archived real captures.
"""
import importlib.util
import json
import os
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("usb_diag_web_server_v3", ROOT / "server.py")
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)

NOW0 = 1800000000  # fixed virtual wall clock for repeatable freshness tests
VERSION = "p3d7-usbdiag-3.0"
KERNEL = "5.15.216-android14-11-begonia"


def iso(epoch):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(epoch))


def write_json(path, obj):
    Path(path).write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")


def full_commands(now0, timeout_last=False):
    stages = [
        ("minimal", ["VERSION", "UPTIME", "HEARTBEAT", "BOOT_STAGE"]),
        ("system", ["USB", "UFS", "WATCHDOG", "RTC", "REGULATOR"]),
        ("power", ["BATTERY", "THERMAL"]),
        ("touch", ["TOUCH", "DRIVER_STATUS"]),
        ("extras", ["REBOOT_REASON", "ERROR", "SUMMARY"]),
    ]
    items, stage_docs = [], []
    idx = 0
    for name, commands in stages:
        begin = idx
        for cmd in commands:
            idx += 1
            timed_out = bool(timeout_last and cmd == "SUMMARY")
            sent = now0 - 310 + idx * 1.3
            elapsed = 5000.0 if timed_out else 8.5 + (idx % 4) * 1.75
            received = None if timed_out else sent + elapsed / 1000.0
            item = {
                "index": idx, "command": cmd, "stage": name, "sent": True,
                "sent_utc": iso(sent), "elapsed_ms": elapsed, "waited_ms": elapsed,
                "timeout_ms": 5000, "timed_out": timed_out,
                "result": "timeout" if timed_out else "response",
                "received": not timed_out,
                "received_utc": iso(received) if received is not None else None,
                "response_event": None if timed_out else cmd,
            }
            items.append(item)
        good = [i for i in items[begin:] if i["result"] == "response"]
        stage_docs.append({
            "name": name, "commands": commands, "began": True, "completed": True,
            "responded": len(good), "timed_out": len(commands) - len(good),
            "total": len(commands), "successful": len(good),
        })
    good = [i for i in items if i["result"] == "response"]
    last_good = good[-1]
    last_sent = items[-1]
    last_bad = next((i for i in reversed(items) if i["result"] == "timeout"), None)
    return {
        "schema": "begonia-usbdiag-commands/1", "mode": "queued", "preset": "full",
        "protocol": 3, "description": "five stages in one continuous session",
        "timeout_ms": 5000, "stage_interval_s": 0.2, "finished": True,
        "finish_reason": "preset_complete", "completed": len(items), "total": len(items),
        "sent_count": len(items), "responded_count": len(good),
        "timed_out_count": len(items) - len(good),
        "without_response_count": len(items) - len(good), "awaiting_count": 0,
        "cancelled_count": 0, "write_failed_count": 0, "not_sent_count": 0,
        "timeout_classification": {"response": len(good), "timeout": len(items) - len(good)},
        "command_interval_ms": {"min": 1250.0, "max": 1300.0, "avg": 1275.0,
                                "count": len(items) - 1, "configured_timeout_ms": 5000},
        "last_successful_command": last_good["command"],
        "last_successful_stage": last_good["stage"],
        "last_successful_stage_command_counts": {"last_completed_ok_stage": last_good["stage"]},
        "last_sent_without_response": last_bad,
        "last_command": last_sent,
        "stages": stage_docs, "commands": items,
    }


def keepalive_doc():
    return {
        "enabled": True, "command": "PING", "interval_s": 20, "pong_timeout_s": 5,
        "pings_sent": 15, "pongs_received": 15, "pongs_ok": 15, "pongs_late": 0,
        "unsolicited_pongs": 0, "ping_write_failures": 0, "pong_timeouts": 0,
        "last_rtt_ms": 12.4, "avg_rtt_ms": 10.9, "max_rtt_ms": 18.2,
        "last_pong_ok_utc": iso(NOW0 - 1),
    }


def session_dir(root, session_no):
    return Path(root) / ("session_%03d" % session_no)


def write_events(root, session_no, now0, duration, prior=False):
    sdir = session_dir(root, session_no)
    sdir.mkdir(parents=True, exist_ok=True)
    start = now0 - duration
    base = {
        "proto": 3, "version": VERSION, "kernel": KERNEL,
        "uptime_ms": 1234000 if not prior else 1000000,
        "system_uptime_s": 1234 if not prior else 1000,
        "boot_stage": "late", "boot_state_stage": "late", "drm": "present",
        "usb_phy": "READY", "mtu3": "READY", "udc": "musb-hdrc",
        "udc_state": "configured", "udc_ready": "READY", "gadget": "configured", "usb": "bound",
        "ufs": "bound", "ufs_driver": "ufshcd-mtk", "watchdog": "bound",
        "wdt_identity": "mtk-wdt", "rtc_epoch_s": 1798098463,
        "rtc_iso": "2026-12-24T07:47:43Z", "regulator": "unavailable",
        "acm": "open", "ttygs": "ttyGS0", "speed": "high-speed",
        "host_connected": True, "host_seen": True,
    }
    rows = [
        {"host_time": iso(start), "event": "HELLO", "fields": {"proto": 3, "version": VERSION}},
        {"host_time": iso(start + 0.1), "event": "VERSION", "fields": dict(base)},
        {"host_time": iso(start + 0.2), "event": "STATUS", "fields": dict(base)},
        {"host_time": iso(start + 0.3), "event": "UFS", "fields": dict(base)},
        {"host_time": iso(start + 0.4), "event": "RTC", "fields": {
            "proto": 3, "source": "/sys/class/rtc/rtc0/since_epoch",
            "present": "1", "text": "1798098463"}},
        {"host_time": iso(start + 0.5), "event": "WATCHDOG", "fields": dict(base)},
        {"host_time": iso(start + 0.6), "event": "BATTERY", "fields": {
            "battery_percent": 77, "battery_voltage_uv": 4111000,
            "battery_current_ua": -134200, "battery_temp_c": 21.4,
            "battery_status": "Discharging", "battery_health": "Good",
            "battery_technology": "Li-ion"}},
        {"host_time": iso(start + 0.7), "event": "THERMAL", "fields": {
            "temperature_c": 21.4, "temperature_mc": 21400}},
        {"host_time": iso(start + 0.8), "event": "TOUCH", "fields": {
            "state": "ready", "present": True, "driver": "test-touch"}},
        {"host_time": iso(start + 0.9), "event": "DRIVER_STATUS", "fields": {
            "driver": "test-touch", "status": "ready", "touch": "ready"}},
        {"host_time": iso(start + 1.0), "event": "LOG", "fields": {"text": "DIAG_READY proto=3 session=%d" % session_no}},
    ]
    if not prior:
        # This is the actual last valid event; status heartbeat is one second newer.
        rows[-1]["host_time"] = iso(now0 - 1)
    (sdir / "events.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def make_live_fixture(root, now0=NOW0, duration=310.0, connected=True, finished=False,
                      sessions_before=0, timeout_last=False, crc=0, bad=0, dropped=0):
    """Create a collector-shaped live directory using only the virtual clock."""
    root = Path(root)
    session_no = sessions_before + 1
    prior_sessions = []
    for n in range(1, sessions_before + 1):
        prior_start = now0 - 2000 + n * 100
        write_events(root, n, prior_start + 120, 120.0, prior=True)
        prior_sessions.append({
            "session": n, "port": "COM8", "baud": 115200, "accepted": True,
            "connected": False, "state": "disconnected", "protocol_version": 3,
            "started_utc": iso(prior_start), "connected_utc": iso(prior_start),
            "disconnected_utc": iso(prior_start + 120), "duration_s": 120.0,
            "session_wall_duration_s": 120.0, "active_duration_s": 120.0,
            "frames_received": 10, "v3_frames": 10, "crc_errors": 0,
            "bad_frames": 0, "dropped_frames": 0, "rx_bytes": 5000,
            "tx_bytes": 300, "frames_sent": 4, "close_reason": "eof",
            "identity": {"proto": 3, "version": VERSION}, "partial": False,
        })
    start = now0 - duration
    sdir = session_dir(root, session_no).with_name(".session_%03d.partial" % session_no)
    # Write into the collector's in-progress directory name, then expose through live_status.
    sdir.mkdir(parents=True, exist_ok=True)
    write_events(root, session_no, now0, duration)
    partial = session_dir(root, session_no)
    if sdir != partial:
        if partial.exists():
            for child in partial.iterdir():
                child.replace(sdir / child.name)
            partial.rmdir()
    current = {
        "session": session_no, "port": "COM8", "baud": 115200, "accepted": True,
        "connected": bool(connected), "state": "connected" if connected else "disconnected",
        "protocol_version": 3, "started_utc": iso(start - 2), "connected_utc": iso(start),
        "duration_s": duration + 2, "session_wall_duration_s": duration + 2,
        "active_duration_s": duration, "frames_received": 42, "v3_frames": 42,
        "crc_errors": crc, "bad_frames": bad, "dropped_frames": dropped,
        "rx_bytes": 24000, "tx_bytes": 1100, "frames_sent": 16,
        "identity": {"proto": 3, "version": VERSION, "port": "COM8"},
        "handshake": {"hello_received": True, "accepted": True, "hello_utc": iso(start),
                      "hello_challenges": 1, "first_rx_utc": iso(start - 0.05)},
        "keepalive": keepalive_doc(), "commands": full_commands(now0, timeout_last=timeout_last),
        "partial": True, "mode": "collect-live", "close_reason": None,
        "last_event_utc": iso(now0 - 1), "last_event_type": "LOG",
    }
    if not connected:
        current["close_reason"] = "serial_error_disconnected"
        current["disconnected_utc"] = iso(now0)
        current["disconnect_class"] = "usb_disconnect"
    manifest = {
        "schema": "begonia-usbdiag-collector-manifest/1", "tool": "usb_diag_collector",
        "version": "1.3.0", "mode": "collect-live", "started_utc": iso(now0 - 2000),
        "ended_utc": iso(now0) if finished else None,
        "exit_reason": "host_stopped" if finished else None,
        "classification": "device_session", "device_session": True,
        "target_filter": {"protocols_supported": ["2", "3"]},
        "sessions": prior_sessions, "rejected_attempts": [],
    }
    status = {
        "schema": "begonia-usbdiag-live-status/1", "tool": "usb_diag_collector",
        "version": "1.3.0", "mode": "collect-live", "out_dir": str(root),
        "started_utc": iso(now0 - 2000), "updated_utc": iso(now0),
        "updated_unix_ms": int(now0 * 1000), "finished": bool(finished),
        "exit_reason": "host_stopped" if finished else None, "exit_code": 0 if finished else None,
        "active": bool(connected and not finished), "active_session": session_no if connected else None,
        "sessions": [current],
    }
    write_json(root / "manifest.json", manifest)
    write_json(root / "live_status.json", status)
    write_json(root / "usb_event_summary.json", {
        "status": "ok", "enabled": True, "event_counts": {"arrival": 1},
        "target": {"com_ports_observed": ["COM8"]},
    })
    return root


def edit_status(root, mutate):
    path = Path(root) / "live_status.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    mutate(doc)
    write_json(path, doc)


class LiveTransitions(unittest.TestCase):
    def test_first_screen_live_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_live_fixture(tmp)
            m = web.collect_telemetry(root, now_unix=NOW0 + 2)
            self.assertEqual(m["state"], "LIVE")
            self.assertTrue(m["fresh"])
            self.assertFalse(m["stale"])
            self.assertTrue(m["source"]["live"])
            self.assertFalse(m["source"]["simulated"])
            self.assertFalse(m["source"]["replay"])
            self.assertEqual(m["source"]["collector_version"], "1.3.0")
            self.assertEqual(m["image_version"], VERSION)
            self.assertEqual(m["kernel_version"], KERNEL)
            self.assertEqual(m["device_uptime_ms"], 1234000)
            self.assertEqual(m["device_uptime_s"], 1234)
            self.assertEqual(m["current_session_duration_s"], 310.0)
            self.assertEqual(m["overview"]["current_session_duration_basis"], "active_duration_s")
            self.assertTrue(m["hello"]["received"])
            self.assertTrue(m["hello"]["accepted"])
            self.assertEqual(m["hello_status"], "HELLO_OK")
            self.assertEqual(m["last_successful_command"], "SUMMARY")
            self.assertEqual(m["last_successful_stage"], "extras")
            self.assertIsNone(m["last_sent_without_response"])
            ka = m["ping_pong"]
            self.assertTrue(ka["enabled"])
            self.assertEqual(ka["interval_s"], 20.0)
            self.assertEqual(ka["pong_timeout_s"], 5.0)
            self.assertEqual((ka["pings_sent"], ka["pongs_received"]), (15, 15))
            self.assertEqual(ka["last_rtt_ms"], 12.4)
            self.assertEqual(m["frames_received"], 42)
            self.assertEqual((m["crc_errors"], m["bad_frames"], m["dropped_frames"]), (0, 0, 0))
            self.assertEqual(m["reconnect_count"], 0)
            self.assertEqual(m["target_com_port"], "COM8")
            self.assertEqual(m["last_update_unix_ms"], int((NOW0 - 1) * 1000))
            self.assertEqual(m["data_age_s"], 3.0)
            self.assertEqual(m["heartbeat_age_s"], 2.0)
            self.assertEqual(m["milestones_reached"], [60, 120, 180, 240, 300])
            self.assertEqual(m["next_milestone_s"], 600)
            self.assertEqual([x["seconds"] for x in m["milestones"]], [60, 120, 180, 240, 300, 600])
            ov = m["overview"]
            for key in ("image_version", "kernel_version", "state", "device_uptime_s",
                        "current_session_duration_s", "hello_status", "last_successful_command",
                        "frames_received", "crc_errors", "reconnect_count", "target_com_port",
                        "last_update_utc"):
                self.assertIn(key, ov)
            self.assertEqual(ov["hello_status"], "HELLO_OK")
            self.assertEqual(ov["state"], "LIVE")
            self.assertEqual(ov["frames_received"], 42)
            self.assertEqual(ov["reconnect_count"], 0)
            self.assertEqual(ov["target_com_port"], "COM8")
            # Second section: real observed values only.
            sub = m["subsystems"]
            self.assertEqual(sub["usb"]["phy"], "READY")
            self.assertEqual(sub["usb"]["mtu3"], "READY")
            self.assertEqual(sub["usb"]["udc"], "musb-hdrc")
            self.assertEqual(sub["usb"]["gadget"], "configured")
            self.assertEqual(sub["ufs"], {"state": "bound", "driver": "ufshcd-mtk"})
            self.assertEqual(sub["rtc"]["epoch_s"], 1798098463)
            self.assertEqual(sub["wdt"]["state"], "bound")
            self.assertIsNone(sub["wdt"]["timeout"])  # not reported -> not invented
            self.assertEqual(sub["regulator"]["summary"], "unavailable")
            self.assertEqual(sub["battery"]["percent"], 77)
            self.assertEqual(sub["battery"]["voltage_uv"], 4111000)
            self.assertEqual(sub["temperature"]["c"], 21.4)
            self.assertEqual(sub["touch"]["state"], "ready")
            self.assertEqual(sub["android_stage"]["boot_stage"], "late")
            # Third section.
            self.assertTrue(any("DIAG_READY" in row.get("text", "") for row in m["recent_log"]))
            self.assertTrue(any(ev.get("kind") == "milestone" for ev in m["timeline"]))
            self.assertTrue(any(ev.get("kind") == "session_start" for ev in m["timeline"]))

    def test_live_to_stale_to_disconnected_and_finished_preserves_last_valid_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_live_fixture(tmp)
            live = web.collect_telemetry(root, now_unix=NOW0 + 2)
            key_fields = ("image_version", "kernel_version", "device_uptime_ms",
                          "current_session_duration_s", "frames_received", "crc_errors",
                          "target_com_port", "last_update_unix_ms", "last_update_utc",
                          "last_successful_command", "keepalive", "subsystems")
            before = {k: live[k] for k in key_fields}
            self.assertEqual(live["state"], "LIVE")

            # No heartbeat arrives for 60s -> clearly STALE, never LIVE.
            stale = web.collect_telemetry(root, now_unix=NOW0 + 60, stale_after_s=15)
            self.assertEqual(stale["state"], "STALE")
            self.assertTrue(stale["stale"])
            self.assertFalse(stale["fresh"])
            self.assertFalse(stale["source"]["live"])
            self.assertEqual(stale["source"]["label"], "LIVE_COLLECTOR")
            self.assertEqual(stale["overview"]["state"], "STALE")
            self.assertTrue(stale["overview"]["stale"])
            self.assertIn("STALE", stale["notice"])
            self.assertIn("NOT LIVE", stale["notice"])
            self.assertEqual(stale["source"]["heartbeat_age_s"], 60.0)
            self.assertTrue(any(a["kind"] == "freshness" and "STALE" in a["title"] for a in stale["anomalies"]))
            for k in key_fields:
                self.assertEqual(stale[k], before[k], k)

            # Collector heartbeat returns and reports an unplugged session.
            def disconnect(doc):
                doc.update(updated_utc=iso(NOW0 + 120), updated_unix_ms=int((NOW0 + 120) * 1000),
                           finished=False, active=False, active_session=None)
                s = doc["sessions"][-1]
                s.update(connected=False, state="disconnected", close_reason="serial_error_disconnected",
                         disconnected_utc=iso(NOW0 + 110), disconnect_class="usb_disconnect")
            edit_status(root, disconnect)
            off = web.collect_telemetry(root, now_unix=NOW0 + 121, stale_after_s=15)
            self.assertEqual(off["state"], "DISCONNECTED")
            self.assertTrue(off["stale"])
            self.assertFalse(off["fresh"])
            self.assertFalse(off["source"]["live"])
            self.assertEqual(off["overview"]["state"], "DISCONNECTED")
            self.assertTrue(off["overview"]["stale"])
            self.assertIn("DISCONNECTED", off["notice"])
            self.assertIn("STALE", off["notice"])
            self.assertIn("NOT LIVE", off["notice"])
            self.assertEqual(off["finish_reason"], "serial_error_disconnected")
            self.assertEqual(off["source"]["heartbeat_age_s"], 1.0)
            self.assertTrue(any(a["kind"] == "freshness" and "DISCONNECTED" in a["title"] for a in off["anomalies"]))
            self.assertTrue(any(t.get("kind") == "session_end" and "serial_error_disconnected" in t.get("title", "")
                                for t in off["timeline"]))
            for k in key_fields:
                self.assertEqual(off[k], before[k], k)

            # A clean collector finish is STALE (not DISCONNECTED, not LIVE) and keeps the snapshot.
            def finish(doc):
                doc.update(updated_utc=iso(NOW0 + 130), updated_unix_ms=int((NOW0 + 130) * 1000),
                           finished=True, exit_reason="host_stopped", active=False, active_session=None)
                s = doc["sessions"][-1]
                s.update(connected=False, state="disconnected", close_reason="host_stopped")
            edit_status(root, finish)
            done = web.collect_telemetry(root, now_unix=NOW0 + 131, stale_after_s=15)
            self.assertEqual(done["state"], "STALE")
            self.assertFalse(done["fresh"])
            self.assertFalse(done["source"]["live"])
            self.assertEqual(done["finish_reason"], "host_stopped")
            self.assertIn("finished", done["state_reason"])
            for k in key_fields:
                self.assertEqual(done[k], before[k], k)

    def test_reconnect_is_a_new_session_with_aggregate_frames_but_current_duration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_live_fixture(tmp, sessions_before=1, duration=120.0)
            m = web.collect_telemetry(root, now_unix=NOW0 + 2)
            self.assertEqual(m["state"], "LIVE")
            self.assertEqual(m["collector"]["sessions"], 2)
            self.assertEqual(m["reconnect_count"], 1)
            self.assertEqual(m["overview"]["reconnect_count"], 1)
            self.assertEqual(m["frames_received"], 52)       # 10 previous + 42 current
            self.assertEqual(m["collector"]["frames"], 52)
            self.assertEqual(m["current_session"]["session"], 2)
            self.assertEqual(m["current_session_duration_s"], 120.0)
            self.assertEqual(m["milestones_reached"], [60, 120])
            self.assertEqual(m["next_milestone_s"], 180)
            self.assertTrue(any(ev.get("kind") == "session_end" and ev.get("session") == 1 for ev in m["timeline"]))
            self.assertTrue(any(ev.get("kind") == "session_start" and ev.get("session") == 2 for ev in m["timeline"]))

    def test_command_timeout_is_not_a_response_and_framing_bad_frames_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_live_fixture(tmp, timeout_last=True, crc=2, bad=1, dropped=3)
            m = web.collect_telemetry(root, now_unix=NOW0 + 2)
            self.assertEqual(m["state"], "LIVE")
            cmd = m["commands"]
            self.assertTrue(cmd["available"])
            self.assertEqual((cmd["responded_count"], cmd["timed_out_count"]), (15, 1))
            self.assertEqual(m["last_successful_command"], "ERROR")
            self.assertEqual(m["last_successful_stage"], "extras")
            self.assertEqual(m["last_sent_without_response"]["command"], "SUMMARY")
            self.assertEqual(m["last_sent_without_response"]["result"], "timeout")
            self.assertEqual(m["commands"]["last_command"]["command"], "SUMMARY")
            self.assertEqual((m["crc_errors"], m["bad_frames"], m["dropped_frames"]), (2, 1, 3))
            self.assertEqual((m["collector"]["crc_errors"], m["collector"]["bad_frames"],
                              m["collector"]["dropped_frames"]), (2, 1, 3))
            self.assertEqual((m["overview"]["bad_frames"], m["overview"]["dropped_frames"]), (1, 3))
            self.assertTrue(any(a["kind"] == "framing" and a["severity"] == "error" for a in m["anomalies"]))
            self.assertTrue(any(a["kind"] == "command_timeout" for a in m["anomalies"]))
            self.assertTrue(any(t.get("kind") == "command_timeout" for t in m["timeline"]))


class MilestonesAndSources(unittest.TestCase):
    def test_milestone_boundaries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_live_fixture(tmp)
            self.assertEqual(web.MILESTONES, (60, 120, 180, 240, 300, 600))
            for duration in (0, 59.9, 60, 60.1, 119.9, 120, 180, 240, 299.9, 300, 599.9, 600, 612):
                def set_duration(doc, d=duration):
                    doc["sessions"][-1]["active_duration_s"] = d
                edit_status(root, set_duration)
                m = web.collect_telemetry(root, now_unix=NOW0 + 2)
                self.assertEqual(m["state"], "LIVE")
                expected = [x for x in web.MILESTONES if duration >= x]
                self.assertEqual(m["milestones_reached"], expected, duration)
                self.assertEqual([x["seconds"] for x in m["milestones"] if x["reached"]], expected)
                expected_next = next((x for x in web.MILESTONES if duration < x), None)
                self.assertEqual(m["next_milestone_s"], expected_next, duration)

    def test_simulated_long_run_612s_reaches_all_milestones_and_is_never_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            info = web.write_simulated_stream(tmp, duration_s=612, seed_time=NOW0, port="COM7")
            self.assertEqual(info["commands"], 16)
            self.assertGreater(info["events"], 30)
            m = web.collect_telemetry(tmp, now_unix=NOW0 + 614)
            self.assertEqual(m["state"], "SIMULATED")
            self.assertEqual(m["source"]["label"], "SIMULATED")
            self.assertTrue(m["source"]["simulated"])
            self.assertFalse(m["source"]["live"])
            self.assertFalse(m["source"]["replay"])
            self.assertFalse(m["fresh"])
            self.assertIn("SIMULATED", m["notice"])
            self.assertIn("NOT LIVE", m["notice"])
            self.assertEqual(m["overview"]["state"], "SIMULATED")
            self.assertEqual(m["current_session_duration_s"], 612.0)
            self.assertEqual(m["milestones_reached"], [60, 120, 180, 240, 300, 600])
            self.assertTrue(all(x["reached"] for x in m["milestones"]))
            self.assertIsNone(m["next_milestone_s"])
            for k in ("image_version", "kernel_version", "device_uptime_s", "hello_status",
                      "last_successful_command", "frames_received", "crc_errors", "reconnect_count",
                      "target_com_port", "last_update_utc"):
                self.assertIsNotNone(m["overview"][k], k)
            self.assertEqual(m["image_version"], VERSION + "-SIMULATED")
            self.assertIn("SIMULATED", m["hello"]["identity_version"])
            self.assertEqual(m["hello_status"], "HELLO_OK")
            self.assertEqual(m["last_successful_command"]["command"], "SUMMARY")
            self.assertEqual(m["last_successful_stage"], "extras")
            self.assertEqual(m["commands"]["responded_count"], 16)
            self.assertEqual(m["commands"]["timed_out_count"], 0)
            self.assertEqual(m["keepalive"]["pings_sent"], 30)
            self.assertEqual(m["keepalive"]["pongs_received"], 30)
            self.assertEqual(m["keepalive"]["last_rtt_ms"], 12.4)
            self.assertEqual(m["reconnect_count"], 0)
            self.assertEqual(m["target_com_port"], "COM7")
            self.assertEqual(m["frames_received"], info["events"])
            self.assertGreater(m["frames_received"], 30)
            self.assertEqual(m["crc_errors"], 0)
            for key, expected in (("usb_phy", "READY"), ("mtu3", "READY"), ("udc", "musb-hdrc"),
                                  ("gadget", "configured"), ("udc_ready", "READY"), ("ufs", "bound"),
                                  ("watchdog", "bound"), ("touch", "ready"),
                                  ("boot_stage", "configured")):
                self.assertIn(key, m["telemetry"])
                self.assertEqual(str(m["telemetry"][key]), expected, key)
            self.assertIsNotNone(m["subsystems"]["rtc"]["iso"])
            self.assertEqual(m["subsystems"]["usb"]["udc"], "musb-hdrc")
            self.assertEqual(m["subsystems"]["usb"]["udc_status"], "READY")
            self.assertIsNotNone(m["subsystems"]["battery"]["percent"])
            self.assertIsNotNone(m["subsystems"]["temperature"]["c"])
            self.assertIsNotNone(m["subsystems"]["regulator"]["summary"])
            self.assertTrue(m["recent_log"])
            self.assertTrue(any(t.get("kind") == "milestone" for t in m["timeline"]))
            # A healthy synthetic run need not invent anomalies; the list must exist.
            self.assertIsInstance(m["anomalies"], list)
            # Explicit --simulated still wins even without any synthetic marker.
            flagged = web.collect_telemetry(tmp, now_unix=NOW0 + 614, simulation=True)
            self.assertEqual(flagged["state"], "SIMULATED")
            self.assertFalse(flagged["source"]["live"])
            # Even far past the last heartbeat, simulated data must not become LIVE.
            late = web.collect_telemetry(tmp, now_unix=NOW0 + 10614)
            self.assertEqual(late["state"], "SIMULATED")
            self.assertFalse(late["source"]["live"])

    def test_replay_and_simulated_flags_override_fresh_live_like_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = make_live_fixture(tmp)
            replay = web.collect_telemetry(root, now_unix=NOW0 + 2, replay=True)
            self.assertEqual(replay["state"], "REPLAY")
            self.assertEqual(replay["source"]["label"], "REPLAY")
            self.assertTrue(replay["source"]["replay"])
            self.assertFalse(replay["source"]["live"])
            self.assertFalse(replay["fresh"])
            self.assertIn("REPLAY", replay["notice"])
            self.assertEqual(replay["image_version"], VERSION)
            self.assertEqual(replay["frames_received"], 42)
            sim = web.collect_telemetry(root, now_unix=NOW0 + 2, simulation=True)
            self.assertEqual(sim["state"], "SIMULATED")
            self.assertFalse(sim["source"]["live"])
            self.assertIn("NOT LIVE", sim["notice"])

    def test_e2_twelve_archived_real_sessions_replay_as_replay_not_live(self):
        candidates = []
        if os.environ.get("USB_DIAG_E2_ARCHIVE"):
            candidates.append(Path(os.environ["USB_DIAG_E2_ARCHIVE"]))
        candidates += [
            Path("/mnt/d/Project/REDMI/__wsl/p34/p3c22/real/expE2/usb_collector"),
            Path(r"D:\Project\REDMI\__wsl\p34\p3c22\real\expE2\usb_collector"),
        ]
        archive = next((p for p in candidates if (p / "manifest.json").is_file()), None)
        if archive is None:
            self.skipTest("E2 real archive not mounted on this host")
        manifest = json.loads((archive / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["sessions"]), 12)
        m = web.collect_telemetry(archive)
        self.assertEqual(m["state"], "REPLAY")
        self.assertEqual(m["source"]["label"], "REPLAY")
        self.assertTrue(m["source"]["replay"])
        self.assertTrue(m["source"]["auto_replay"])
        self.assertFalse(m["source"]["simulated"])
        self.assertFalse(m["source"]["live"])
        self.assertFalse(m["fresh"])
        self.assertFalse(m["overview"]["stale"])
        self.assertIn("REPLAY", m["notice"])
        self.assertIn("not a live connection", m["notice"])
        self.assertEqual(m["collector"]["sessions"], 12)
        self.assertEqual(len(m["sessions"]), 12)
        self.assertEqual(m["reconnect_count"], 11)
        self.assertEqual(m["frames_received"], sum(int(s.get("frames_received", 0)) for s in manifest["sessions"]))
        self.assertEqual(m["frames_received"], 266)
        self.assertEqual(m["crc_errors"], 0)
        self.assertEqual(m["image_version"], VERSION)
        self.assertIn("5.15.216", m["kernel_version"])
        self.assertEqual(m["hello_status"], "HELLO_OK")
        self.assertGreater(m["device_uptime_s"], 0)
        self.assertGreater(m["current_session_duration_s"], 0)
        self.assertLess(m["current_session_duration_s"], 2.0)
        self.assertEqual(m["target_com_port"], "COM8")
        self.assertEqual(m["target"]["baud"], 115200)
        # Legacy 1.2.x capture has no per-command or keepalive evidence: do not fabricate it.
        self.assertIsNone(m["last_successful_command"])
        self.assertFalse(m["commands"]["available"])
        self.assertEqual(m["commands"]["commands"], [])
        self.assertEqual(m["crc_errors"], 0)
        self.assertIsNone(m["subsystems"]["touch"]["state"])
        self.assertEqual(m["subsystems"]["battery"]["percent"], 77)
        self.assertEqual(m["subsystems"]["battery"]["voltage_uv"], 4111000)
        self.assertEqual(m["subsystems"]["usb"]["phy"], "READY")
        self.assertEqual(m["subsystems"]["usb"]["udc"], "musb-hdrc")
        self.assertEqual(m["subsystems"]["ufs"]["state"], "bound")
        self.assertIsNotNone(m["subsystems"]["rtc"]["epoch_s"])
        self.assertTrue(m["recent_log"])
        self.assertEqual(m["recent_log"], m["recent_log"][-80:])
        self.assertGreater(len(m["timeline"]), 12)
        self.assertTrue(m["anomalies"])


class ReadOnlyHttp(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = make_live_fixture(self.tmp.name)
        self.httpd = web.create_server(self.root, port=0, poll_ms=250)
        self.host, self.port = self.httpd.server_address[:2]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = "http://127.0.0.1:%d" % self.port

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)
        self.tmp.cleanup()

    def test_loopback_only_binding_rejects_wildcard(self):
        self.assertEqual(self.host, "127.0.0.1")
        for host in ("0.0.0.0", "::", "192.168.1.1", "example.com"):
            with self.assertRaises(ValueError):
                web.create_server(self.root, port=0, host=host)

    def test_get_status_and_html_fields_and_readonly_methods(self):
        with urllib.request.urlopen(self.base + "/api/status", timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.headers.get("Access-Control-Allow-Origin"), None)
            data = json.load(r)
        self.assertEqual(data["schema"], web.DASHBOARD_SCHEMA)
        self.assertEqual(data["state"], "LIVE")
        self.assertEqual(data["overview"]["state"], "LIVE")
        self.assertNotIn("_raw", data)
        self.assertEqual(data["frames_received"], 42)
        self.assertEqual(data["subsystems"]["battery"]["percent"], 77)
        for key in ("image_version", "kernel_version", "device_uptime_ms", "device_uptime_s",
                    "current_session_duration_s", "hello_status", "last_successful_command",
                    "keepalive", "ping_pong", "frames_received", "crc_errors", "reconnect_count",
                    "target_com_port", "milestones", "milestones_reached", "next_milestone_s",
                    "recent_log", "timeline", "anomalies", "subsystems", "source",
                    "last_update_utc", "last_update_unix_ms", "data_age_s", "notice"):
            self.assertIn(key, data, key)
        with urllib.request.urlopen(self.base + "/", timeout=5) as r:
            html = r.read().decode("utf-8")
        low = html.lower()
        self.assertIn("read-only host viewer", low)
        self.assertIn("begonia usb diagnostics", low)
        for label in ("image version", "kernel version", "connection state", "device uptime",
                      "current session duration", "hello handshake", "last successful command",
                      "ping / pong", "frames", "crc errors", "reconnects", "target com",
                      "recent live log", "event timeline", "anomaly events", "data source"):
            self.assertIn(label, low, label)
        for node_id in ("v-image", "v-kernel", "v-state", "v-uptime", "v-duration", "v-hello",
                        "v-cmd", "v-ka", "v-frames", "v-crc", "v-recon", "v-port", "subsystems",
                        "log", "timeline", "anomalies", "source-grid", "ms-fill", "ms-dots"):
            self.assertIn('id="%s"' % node_id, html, node_id)
        # Live JS paints stale/feed-lost notices with the STALE/DISCONNECTED palettes.
        self.assertIn("function applyModel(m)", html)
        self.assertIn("function feedLost(err)", html)
        self.assertIn('data-state="STALE"', html)
        self.assertIn('data-state="DISCONNECTED"', html)

        with urllib.request.urlopen(self.base + "/api/health", timeout=5) as r:
            health = json.load(r)
        self.assertTrue(health["readonly"])
        self.assertTrue(health["loopback_only"])
        self.assertEqual(health["methods"], ["GET", "HEAD"])
        self.assertEqual(health["host"], "127.0.0.1")

        req = urllib.request.Request(self.base + "/api/status", method="HEAD")
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.read(), b"")
            self.assertIsNotNone(r.headers.get("Content-Length"))
        req = urllib.request.Request(self.base + "/", method="HEAD")
        with urllib.request.urlopen(req, timeout=5) as r:
            self.assertEqual(r.status, 200)
            self.assertEqual(r.read(), b"")
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS"):
            req = urllib.request.Request(self.base + "/api/status", method=method, data=b"x")
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req, timeout=5)
            self.assertEqual(cm.exception.code, 405, method)
            self.assertEqual(cm.exception.headers.get("Allow"), "GET, HEAD", method)
            cm.exception.close()
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(self.base + "/not-a-route", timeout=5)
        self.assertEqual(cm.exception.code, 404)
        cm.exception.close()

    def test_api_export_preserves_raw_evidence(self):
        with urllib.request.urlopen(self.base + "/api/export.json?raw=1", timeout=5) as r:
            raw = json.load(r)
        self.assertEqual(raw["schema"], "begonia-usbdiag-dashboard-raw/3")
        self.assertEqual(raw["live_status"]["version"], "1.3.0")
        self.assertEqual(len(raw["sessions"]), 1)
        self.assertTrue(raw["kernel_log"])


if __name__ == "__main__":
    unittest.main()
