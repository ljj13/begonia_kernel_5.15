"""P1: STATUS/HEARTBEAT carry unified rail + touch state; dashboard absorbs them.

Run: python3 -m unittest tools/usb_diag_web/tests/test_unified_rails_touch.py
"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("usb_diag_web_server_rails", ROOT / "server.py")
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)


def _session(rows, mode="collect"):
    td = tempfile.TemporaryDirectory()
    root = Path(td.name)
    sdir = root / "session_001"
    sdir.mkdir()
    (sdir / "events.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    (root / "manifest.json").write_text(json.dumps({
        "mode": mode, "tool": "usb_diag_collector", "version": "1.3.0",
        "started_utc": "2026-12-26T01:00:00Z", "ended_utc": "2026-12-26T01:01:00Z",
        "exit_reason": "duration", "classification": "device_session", "device_session": True,
        "sessions": [{"session": 1, "started_utc": "2026-12-26T01:00:00Z",
                      "ended_utc": "2026-12-26T01:01:00Z", "frames_received": len(rows),
                      "crc_errors": 0, "bad_frames": 0, "dropped_frames": 0}],
    }), encoding="utf-8")
    return td, root


class UnifiedRailsTouchTests(unittest.TestCase):
    def test_status_scalars_feed_regulator_rails_and_touch_badge(self):
        rows = [
            {"host_time": "2026-12-26T01:00:30Z", "line_no": 1, "event": "HELLO",
             "fields": {"proto": 2, "version": "p3d6-usbdiag-2.0"}},
            {"host_time": "2026-12-26T01:00:31Z", "line_no": 2, "event": "STATUS",
             "fields": {"proto": 2, "seq": 1, "reason": "acm_open", "usb": "configured",
                        "vs1": "ENABLED", "vs2": "UNAVAILABLE", "vcore": "UNKNOWN",
                        "touch": "PASS", "touch_driver": "novatek"}},
            {"host_time": "2026-12-26T01:00:32Z", "line_no": 3, "event": "HEARTBEAT",
             "fields": {"proto": 2, "seq": 1, "uptime_ms": 1500,
                        "vs1": "ENABLED", "vs2": "UNAVAILABLE", "vcore": "UNKNOWN",
                        "touch": "PASS", "touch_driver": "novatek"}},
            {"host_time": "2026-12-26T01:00:33Z", "line_no": 4, "event": "TOUCH",
             "fields": {"present": "1", "proto": "2", "reason": "cmd", "len": "340",
                        "source": "/proc/begonia_touch_diag",
                        "text": "driver: novatek driver_bound: yes (rc=0) input_registered: yes "
                                "handler: registered (rc=0) connected=yes firmware: loaded (rc=0) touch: UP"}},
        ]
        td, root = _session(rows)
        with td:
            model = web.collect_telemetry(root)
            reg = model["subsystems"]["regulator"]
            self.assertEqual(reg["vs1"], "ENABLED")
            self.assertEqual(reg["vs2"], "UNAVAILABLE")
            self.assertEqual(reg["vcore"], "UNKNOWN")
            touch = model["subsystems"]["touch"]
            self.assertEqual(touch["state"], "PASS")
            self.assertEqual(touch["driver"], "novatek")
            self.assertEqual(touch["connected"], "yes")
            tele = model["telemetry"]
            self.assertEqual(tele["touch_state"], "PASS")

    def test_touch_text_does_not_clobber_dash2_badge(self):
        rows = [
            {"host_time": "2026-12-26T01:00:30Z", "line_no": 1, "event": "HELLO",
             "fields": {"proto": 2, "version": "p3d6-usbdiag-2.0"}},
            {"host_time": "2026-12-26T01:00:31Z", "line_no": 2, "event": "STATUS",
             "fields": {"proto": 2, "seq": 1, "reason": "acm_open",
                        "vs1": "unknown", "vs2": "unknown", "vcore": "unknown",
                        "touch": "WAIT", "touch_driver": "none"}},
            {"host_time": "2026-12-26T01:00:32Z", "line_no": 3, "event": "TOUCH",
             "fields": {"present": "1", "proto": "2", "reason": "cmd", "len": "300",
                        "text": "driver: none driver_bound: no input_registered: no connected=no "
                                "handler: registered (rc=0) touch: UP points=0"}},
        ]
        td, root = _session(rows)
        with td:
            model = web.collect_telemetry(root)
            touch = model["subsystems"]["touch"]
            self.assertEqual(touch["state"], "WAIT")
            self.assertEqual(touch["connected"], "no")
            self.assertEqual(touch["driver"], "none")

    def test_absent_nodes_degrade_to_unknown(self):
        rows = [
            {"host_time": "2026-12-26T01:00:30Z", "line_no": 1, "event": "HELLO",
             "fields": {"proto": 2, "version": "p3d6-usbdiag-2.0"}},
            {"host_time": "2026-12-26T01:00:31Z", "line_no": 2, "event": "STATUS",
             "fields": {"proto": 2, "seq": 1, "reason": "acm_open",
                        "vs1": "unknown", "vs2": "unknown", "vcore": "unknown",
                        "touch": "unknown", "touch_driver": "none"}},
            {"host_time": "2026-12-26T01:00:32Z", "line_no": 3, "event": "REGULATOR",
             "fields": {"present": "1", "proto": "2", "reason": "cmd", "len": "38",
                        "source": "/sys/kernel/debug/regulator/regulator_summary",
                        "text": "regulator_summary fixture VS1 ENABLED"}},
        ]
        td, root = _session(rows)
        with td:
            model = web.collect_telemetry(root)
            reg = model["subsystems"]["regulator"]
            self.assertEqual(reg["vs1"], "unknown")
            self.assertIn("VS1 ENABLED", reg["summary"])
            touch = model["subsystems"]["touch"]
            self.assertEqual(touch["state"], "UNKNOWN")
            self.assertIsNone(touch["connected"])


if __name__ == "__main__":
    unittest.main()
