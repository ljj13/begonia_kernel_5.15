import importlib.util
import json
import tempfile
import threading
import urllib.request
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("usb_diag_web_server", ROOT / "server.py")
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)


def make_fixture(root: Path, simulated=False):
    sdir = root / "session_001"
    sdir.mkdir(parents=True)
    (root / "manifest.json").write_text(json.dumps({
        "schema": "begonia-usbdiag-collector-manifest/1",
        "mode": "collect", "tool": "usb_diag_collector", "version": "1.2.0",
        "started_utc": "2026-12-21T00:00:00Z", "ended_utc": "2026-12-21T00:06:00Z",
        "exit_reason": "duration", "classification": "device_session",
        "device_session": True,
        "target_filter": {"protocols_supported": ["2", "3"]},
        "sessions": [{"session": 1, "protocol_version": 3, "frames_received": 4,
                      "v3_frames": 3, "crc_errors": 0, "bad_frames": 0,
                      "dropped_frames": 0, "close_reason": "eof",
                      "identity": {"proto": 3, "version": "p3d7-usbdiag-3.0"}}],
        "rejected_attempts": [],
    }), encoding="utf-8")
    (root / "usb_event_summary.json").write_text(json.dumps({
        "status": "ok", "enabled": True, "event_counts": {"arrival": 1},
        "target": {"healthy_usb_seen": True, "enum_failed_observed": False,
                   "com_ports_observed": ["COM8"], "instances_observed": ["USB\\VID_18D1&PID_D6D6"]},
    }), encoding="utf-8")
    rows = [
        {"host_time": "2026-12-21T00:00:01Z", "event": "HELLO",
         "fields": {"proto": 3, "version": "p3d7-usbdiag-3.0"}},
        {"host_time": "2026-12-21T00:00:02Z", "event": "STATUS",
         "fields": {"proto": 3, "kernel": "5.15.216", "uptime_ms": 9000,
                    "system_uptime_s": 4, "boot_stage": "configured",
                    "usb": "bound", "udc": "musb-hdrc", "udc_state": "configured",
                    "watchdog": "active", "ufs": "ready"}},
        {"host_time": "2026-12-21T00:00:03Z", "event": "LOG",
         "fields": {"text": "DIAG_READY proto=3"}},
        {"host_time": "2026-12-21T00:00:04Z", "event": "BATTERY",
         "fields": {"battery_voltage_uv": 4254000, "battery_current_ua": -600}},
    ]
    (sdir / "events.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


class DashboardTests(unittest.TestCase):
    def test_snapshot_uses_collector_output_and_marks_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_fixture(Path(tmp))
            snap = web.collect_telemetry(Path(tmp))
            self.assertEqual(snap["source"]["label"], "LIVE_COLLECTOR")
            self.assertFalse(snap["source"]["simulated"])
            self.assertTrue(snap["source"]["readonly"])
            self.assertTrue(snap["source"]["hardware_commands"] is False)
            self.assertEqual(snap["telemetry"]["kernel"], "5.15.216")
            self.assertEqual(snap["telemetry"]["usb"], "bound")
            self.assertEqual(snap["collector"]["sessions"], 1)
            self.assertEqual(snap["collector"]["frames"], 4)
            self.assertEqual(snap["telemetry"]["battery_voltage_uv"], 4254000)
            self.assertNotIn("rtc", snap["telemetry"])

    def test_simulated_flag_is_explicit(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_fixture(Path(tmp))
            snap = web.collect_telemetry(Path(tmp), simulation=True)
            self.assertEqual(snap["source"]["label"], "SIMULATED")
            self.assertTrue(snap["source"]["simulated"])
            self.assertIn("SIMULATED", snap["notice"])

    def test_missing_directory_has_no_invented_fields(self):
        snap = web.collect_telemetry(Path("/nonexistent-begonia-diag"))
        self.assertEqual(snap["source"]["label"], "NO_DATA")
        self.assertEqual(snap["telemetry"], {})
        self.assertFalse(snap["source"]["live"])

    def test_server_binds_loopback_only_and_serves_readonly_get(self):
        with tempfile.TemporaryDirectory() as tmp:
            make_fixture(Path(tmp))
            httpd = web.create_server(Path(tmp), port=0)
            host, port = httpd.server_address[:2]
            self.assertEqual(host, "127.0.0.1")
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                base = "http://127.0.0.1:%d" % port
                with urllib.request.urlopen(base + "/api/status", timeout=5) as r:
                    data = json.load(r)
                self.assertEqual(data["schema"], web.DASHBOARD_SCHEMA)
                self.assertEqual(data["telemetry"]["udc_state"], "configured")
                with urllib.request.urlopen(base + "/", timeout=5) as r:
                    html = r.read().decode()
                self.assertIn("read-only host viewer", html)
                with urllib.request.urlopen(base + "/api/export.json?raw=1", timeout=5) as r:
                    raw = json.load(r)
                self.assertEqual(len(raw["kernel_log"]), 1)
                req = urllib.request.Request(base + "/api/status", method="POST", data=b"x")
                with self.assertRaises(urllib.error.HTTPError) as cm:
                    urllib.request.urlopen(req, timeout=5)
                self.assertEqual(cm.exception.code, 405)
            finally:
                httpd.shutdown()
                httpd.server_close()


if __name__ == "__main__":
    unittest.main()
