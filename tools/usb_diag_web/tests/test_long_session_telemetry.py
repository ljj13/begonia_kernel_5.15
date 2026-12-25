import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("usb_diag_web_server_long", ROOT / "server.py")
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)


class LongSessionTelemetryTests(unittest.TestCase):
    def test_early_command_responses_survive_late_heartbeats(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            sdir = root / "session_001"
            sdir.mkdir()
            rows = [
                {"host_time": "2026-12-25T09:52:30Z", "line_no": 1, "event": "HELLO",
                 "fields": {"proto": 3, "version": "p3d7-usbdiag-3.0"}},
                {"host_time": "2026-12-25T09:52:52Z", "line_no": 2, "event": "BATTERY",
                 "fields": {"text": "POWER_SUPPLY_NAME=battery POWER_SUPPLY_TYPE=Battery POWER_SUPPLY_PRESENT=1 "
                                     "POWER_SUPPLY_TECHNOLOGY=Li-ion POWER_SUPPLY_STATUS=Discharging "
                                     "POWER_SUPPLY_VOLTAGE_NOW=4114000 POWER_SUPPLY_CURRENT_NOW=-92720 "
                                     "POWER_SUPPLY_CURRENT_AVG=-92720 POWER_SUPPLY_TEMP=295 "
                                     "POWER_SUPPLY_CAPACITY=77 POWER_SUPPLY_HEALTH=Good"}},
                {"host_time": "2026-12-25T09:53:03Z", "line_no": 3, "event": "TOUCH",
                 "fields": {"present": "1", "proto": "3", "reason": "cmd", "len": "340",
                            "text": "driver: none driver_bound: no input_registered: no connected=no chip_id: not_read touch: UP points=0"}},
                {"host_time": "2026-12-25T09:53:03Z", "line_no": 4, "event": "DRIVER_STATUS",
                 "fields": {"present": "1", "proto": "3", "reason": "cmd", "len": "405",
                            "text": "wakeup_count: 0 suspend_attempts: 0 active_sources: 0"}},
            ]
            for i in range(600):
                rows.append({"host_time": f"2026-12-25T09:{54 + i // 60:02d}:{i % 60:02d}Z",
                             "line_no": 5 + i, "event": "HEARTBEAT", "fields": {"proto": 3, "uptime_ms": 30000 + i * 1000}})
            (sdir / "events.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
            (root / "manifest.json").write_text(json.dumps({
                "mode": "collect", "tool": "usb_diag_collector", "version": "1.3.0",
                "started_utc": "2026-12-25T09:52:30Z", "ended_utc": "2026-12-25T10:05:00Z",
                "exit_reason": "duration", "classification": "device_session", "device_session": True,
                "sessions": [{"session": 1, "started_utc": "2026-12-25T09:52:30Z",
                              "ended_utc": "2026-12-25T10:05:00Z", "frames_received": 604,
                              "crc_errors": 0, "bad_frames": 0, "dropped_frames": 0}],
            }), encoding="utf-8")
            model = web.collect_telemetry(root)
            tele = model["telemetry"]
            self.assertEqual(model["subsystems"]["battery"]["percent"], 77)
            self.assertEqual(model["subsystems"]["battery"]["temp_c"], 29.5)
            self.assertEqual(tele["touch_state"], "no")
            self.assertEqual(tele["touch_driver"], "none")
            self.assertIn("chip_id: not_read", tele["touch"])
            self.assertIn("wakeup_count: 0", tele["driver_status"])
            self.assertEqual(tele["observations"]["touch_events"], 1)
            self.assertEqual(tele["observations"]["driver_status_events"], 1)


if __name__ == "__main__":
    unittest.main()
