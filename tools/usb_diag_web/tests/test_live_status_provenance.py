#!/usr/bin/env python3
"""Regression: Collector 1.3 publishes live_status.json continuously but writes
manifest.json only at exit. Dashboard must show LIVE from a fresh schema-valid
live heartbeat, and must show STALE once finished/old."""
import json
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import server as web  # noqa: E402


def iso(ts):
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + f"{int(ts*1000)%1000:03d}Z"


def make_live(root: Path, age_s=1.0, finished=False, tool="begonia-usbdiag-collector"):
    now = time.time()
    ts = now - age_s
    status = {
        "schema": "begonia-usbdiag-live-status/1",
        "tool": tool,
        "version": "1.3.0",
        "mode": "collect-live",
        "started_utc": iso(now - 60),
        "updated_utc": iso(ts),
        "updated_unix_ms": int(ts * 1000),
        "finished": finished,
        "exit_reason": "reconnect_window_expired" if finished else None,
        "active": not finished,
        "active_session": None if finished else 1,
        "sessions": [{
            "schema": "begonia-usbdiag-collector-session/1",
            "session": 1, "port": "COM8", "baud": 115200,
            "started_utc": iso(now - 30), "ended_utc": iso(now - 20),
            "started_unix_ms": int((now - 30) * 1000), "ended_unix_ms": int((now - 20) * 1000),
            "duration_s": 9.5, "active_duration_s": 9.5,
            "hello_received": True, "frames_received": 32, "v3_frames": 32,
            "rx_bytes": 4096, "tx_bytes": 109, "frames_sent": 14,
            "close_reason": "serial_error_disconnected",
            "connected": not finished, "state": "connected" if not finished else "closed",
            "identity": {"proto": "3", "version": "p3d7-usbdiag-3.0", "serial": "BEGONIA-P3D6-0001", "vid": "0x18d1", "pid": "0xd6d6", "profile": "p3d9-combined"},
            "event_counts": {"HELLO": 1, "HEARTBEAT": 2},
        }],
        "usb_monitor": {},
    }
    (root / "live_status.json").write_text(json.dumps(status), encoding="utf-8")
    sdir = root / "session_001"
    sdir.mkdir(exist_ok=True)
    ev = {"host_time": iso(now - 2), "session": 1, "line_no": 1, "event": "HELLO", "fields": {
        "proto": "3", "version": "p3d7-usbdiag-3.0", "serial": "BEGONIA-P3D6-0001", "profile": "p3d9-combined"}}
    (sdir / "events.jsonl").write_text(json.dumps(ev) + "\n", encoding="utf-8")
    return now


class LiveStatusProvenanceTests(unittest.TestCase):
    def test_fresh_hello_requires_same_session_frame_even_with_new_status(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_live(root)
            path = root / 'live_status.json'
            status = json.loads(path.read_text(encoding='utf-8'))
            now = status['updated_unix_ms'] / 1000 + 1
            ka = status['sessions'][0]['keepalive'] = {'fresh_rx_stall_limit_s': 15}
            def snapshot():
                path.write_text(json.dumps(status), encoding='utf-8')
                return web.collect_telemetry(root, now_unix=now, stale_after_s=60)
            self.assertEqual(snapshot()['state'], 'STALE')
            for age in (None, -1, True, '0', 14, 18):
                ka['valid_frame_age_s'] = age
                self.assertEqual(snapshot()['state'], 'STALE')
            ka['valid_frame_age_s'] = 13
            live = snapshot()
            self.assertEqual(live['state'], 'LIVE')
            self.assertEqual(live['source']['valid_frame_age_s'], 14)
            status['active_session'] = 2
            self.assertEqual(snapshot()['state'], 'STALE')

    def test_fresh_live_heartbeat_without_manifest_is_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = make_live(root)
            self.assertFalse((root / "manifest.json").exists())
            snap = web.collect_telemetry(root, now_unix=now + 0.2)
            self.assertEqual(snap["source"]["label"], "LIVE_COLLECTOR")
            self.assertTrue(snap["source"]["live"])
            self.assertIn("LIVE - fresh collector heartbeat", snap["notice"])
            self.assertNotIn("NO_DATA", snap["notice"])

    def test_stale_heartbeat_is_stale_not_live(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = make_live(root, age_s=60)
            snap = web.collect_telemetry(root, now_unix=now + 0.2, stale_after_s=15.0)
            self.assertFalse(snap["source"]["live"])
            self.assertIn("STALE", snap["notice"])
            self.assertNotIn("LIVE - ", snap["notice"])

    def test_finished_heartbeat_without_manifest_is_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = make_live(root, finished=True)
            snap = web.collect_telemetry(root, now_unix=now + 0.2)
            self.assertFalse(snap["source"]["live"])
            self.assertIn("STALE", snap["notice"])
            self.assertIn("finished", snap["notice"])

    def test_wrong_tool_schema_is_not_live_provenance(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = make_live(root, tool="not-the-collector")
            snap = web.collect_telemetry(root, now_unix=now + 0.2)
            self.assertFalse(snap["source"]["live"])
            self.assertEqual(snap["state"], "NO_DATA")

    def test_simulated_never_live_even_with_fresh_heartbeat(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            now = make_live(root)
            snap = web.collect_telemetry(root, simulation=True, now_unix=now + 0.2)
            self.assertEqual(snap["state"], "SIMULATED")
            self.assertFalse(snap["source"]["live"])


if __name__ == "__main__":
    unittest.main()
