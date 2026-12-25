"""E4 real-history replay regression (P1 item 7, offline).

Replays the REAL E4 capture (v24.2-combined, session 7 / COM8, protocol v3,
2026-12-25) through the production Dashboard model ``collect_telemetry`` and
asserts the Dashboard state matches what TASK_REPORT.md §48.3/§48.5 say E4
showed.  This is a REPLAY of archived collector output: nothing here is a
live device run and no frame is re-captured.  Protocol v24.2 "proto3"
compatibility is covered by the real capture itself (every frame in the
capture is a ``B3|3|...`` v3 frame that the collector already validated).

The test skips gracefully (with the reason printed) when the capture is not
present on this machine.
"""
import importlib.util
import json
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("usb_diag_web_server_e4replay", ROOT / "server.py")
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)

# Candidate locations for the real E4 collector output directory.  The first
# existing one wins; env BEGONIA_E4_CAPTURE_DIR overrides.
E4_CANDIDATES = (
    os.environ.get("BEGONIA_E4_CAPTURE_DIR"),
    "/mnt/d/Project/REDMI/__wsl/p36/real/expE4/usb_collector",
    "D:/Project/REDMI/__wsl/p36/real/expE4/usb_collector",
    str(ROOT.parent / "usb_diag_e2e" / "e4_capture"),
    str(Path.home() / "e4_capture"),
)


def find_capture():
    env_dir = os.environ.get("BEGONIA_E4_CAPTURE_DIR")
    # An explicit env override is authoritative: if it is set but invalid, skip
    # (do not silently fall through to another location).
    candidates = (env_dir,) if env_dir else E4_CANDIDATES[1:]
    for cand in candidates:
        p = Path(cand)
        if (p / "manifest.json").is_file() and (p / "session_007" / "events.jsonl").is_file():
            return p
    return None


E4_DIR = find_capture()


def _skip_reason():
    searched = [c for c in E4_CANDIDATES if c]
    return ("E4 real capture not found (searched: %s). Set BEGONIA_E4_CAPTURE_DIR to the "
            "real expE4/usb_collector directory to enable this REPLAY regression." % "; ".join(searched))


@unittest.skipIf(E4_DIR is None, _skip_reason())
class E4RealHistoryReplayTests(unittest.TestCase):
    """REPLAY regression: Dashboard model vs. §48.3/§48.5 E4 ground truth."""

    @classmethod
    def setUpClass(cls):
        # Replay timestamp: a few seconds after the collector's last publish,
        # so data_age_s reflects an archived capture (REPLAY), never LIVE.
        status = json.loads((E4_DIR / "live_status.json").read_text(encoding="utf-8"))
        cls.replay_now = float(status.get("updated_unix_ms", 0)) / 1000.0 + 30.0
        cls.model = web.collect_telemetry(E4_DIR, replay=True, now_unix=cls.replay_now)
        cls.sub = cls.model["subsystems"]
        cls.tel = cls.model["telemetry"]
        cls.summary = json.loads((E4_DIR / "session_007" / "session_summary.json").read_text(encoding="utf-8"))

    # --- provenance / labelling -----------------------------------------------------------
    def test_state_is_replay_never_live(self):
        self.assertEqual(self.model["state"], "REPLAY")
        self.assertFalse(self.model["source"]["live"])
        self.assertTrue(self.model["source"]["replay"])
        self.assertEqual(self.model["source"]["label"], "REPLAY")
        self.assertIn("REPLAY", self.model["notice"])

    def test_raw_wire_frames_are_v3_proto3_and_valid(self):
        """The archived raw.bin is entirely B3|3| frames with valid CRC (proto3 compat)."""
        import base64
        import zlib
        raw = (E4_DIR / "session_007" / "raw.bin").read_bytes()
        frames = 0
        bad = 0
        for line in raw.splitlines():
            if not line.strip():
                continue
            parts = line.decode("ascii", errors="replace").strip("\r\n").split("|", 8)
            self.assertEqual(len(parts), 9, line[:80])
            self.assertEqual(parts[1], "3", "frame proto field must be 3")
            self.assertEqual(parts[0], "B3")
            payload = base64.b64decode(parts[8], validate=True)
            if int(parts[6]) != len(payload) or int(parts[7], 16) != (zlib.crc32(payload) & 0xffffffff):
                bad += 1
            frames += 1
        self.assertEqual(bad, 0, "archived frames must all carry valid CRC/length")
        self.assertGreaterEqual(frames, 1800)
        # Collector design: v2/v3 preamble frames that arrived before HELLO were
        # replayed into events.jsonl from memory but deliberately never persisted
        # to raw.bin ("nothing untrusted was persisted").  raw.bin therefore holds
        # exactly frames_received - preamble_replayed = 1867 - 3 = 1864 frames.
        preamble = self.summary["handshake"]["preamble_replayed"]
        self.assertEqual(preamble, 3)
        self.assertEqual(frames, self.summary["frames_received"] - preamble,
                         "raw.bin frames == frames_received - preamble_replayed")
        # The replayed preamble events themselves are v3 frames with valid CRC.
        for line in (E4_DIR / "session_007" / "events.jsonl").read_text(encoding="utf-8").splitlines()[:3]:
            ev = json.loads(line)
            self.assertEqual(ev["event"], "HEARTBEAT")
            self.assertTrue(ev["raw"].startswith("B3|3|"), "preamble frames are proto3")
            self.assertEqual(ev["protocol"], 3)

    # --- §48.3 rails: USB PHY / MTU3 / UDC / gadget ------------------------------------------
    def test_usb_rails_ready_configured(self):
        usb = self.sub["usb"]
        self.assertEqual(usb["phy"], "READY")
        self.assertEqual(usb["mtu3"], "READY")
        self.assertEqual(usb["udc"], "musb-hdrc")
        self.assertEqual(usb["udc_state"], "configured")
        self.assertEqual(usb["udc_status"], "READY")
        self.assertEqual(usb["usb"], "configured")
        self.assertEqual(usb["speed"], "high-speed")
        self.assertEqual(usb["acm"], "open")
        self.assertEqual(usb["ttygs"], "ttyGS0")

    def test_storage_clock_watchdog(self):
        self.assertEqual(self.sub["ufs"]["state"], "bound")
        self.assertEqual(self.sub["ufs"]["driver"], "ufshcd-mtk")
        self.assertEqual(self.sub["rtc"]["epoch_s"], 1798192362)
        self.assertEqual(self.sub["rtc"]["iso"], "2026-12-25T09:52:42.000Z")
        wdt = self.sub["wdt"]
        self.assertEqual(wdt["state"], "bound")
        self.assertEqual(wdt["identity"], "mtk-wdt")
        self.assertEqual(wdt["timeout"], "?")
        self.assertEqual(wdt["timeleft"], "?")
        self.assertEqual(wdt["keepalive"], "n/a")

    def test_regulator_unavailable_not_fabricated(self):
        self.assertEqual(self.sub["regulator"]["summary"], "unavailable")
        self.assertIsNone(self.sub["regulator"]["vs1"])
        self.assertIsNone(self.sub["regulator"]["vs2"])
        self.assertIsNone(self.sub["regulator"]["vcore"])

    # --- §48.3 battery / thermal -----------------------------------------------------------
    def test_battery_and_thermal(self):
        bat = self.sub["battery"]
        self.assertEqual(bat["percent"], 77)
        self.assertEqual(bat["voltage_uv"], 4114000)
        self.assertEqual(bat["current_ua"], -92720)
        self.assertEqual(bat["temp_c"], 29.5)
        self.assertEqual(bat["status"], "Discharging")
        self.assertEqual(bat["health"], "Good")
        self.assertEqual(bat["technology"], "Li-ion")
        self.assertEqual(self.tel.get("battery_charge_counter"), "3465616")
        self.assertEqual(self.sub["temperature"]["c"], 29.5)
        self.assertEqual(self.sub["temperature"]["millideg_c"], 29500)

    # --- §48.3 touch: responded, hardware not bound -----------------------------------------
    def test_touch_responded_but_hardware_not_bound(self):
        touch = self.sub["touch"]
        self.assertEqual(touch["state"], "no")
        self.assertEqual(touch["driver"], "none")
        self.assertEqual(touch["connected"], "no")
        self.assertEqual(touch["present"], "1")
        self.assertIn("driver: none", self.tel.get("touch", ""))
        self.assertIn("driver_bound: no", self.tel.get("touch", ""))
        self.assertIn("input_registered: no", self.tel.get("touch", ""))
        self.assertIn("chip_id: not_read", self.tel.get("touch", ""))

    def test_driver_status_full_text_retained(self):
        ds = self.tel.get("driver_status", "")
        for needle in ("wakeup_count: 0", "suspend_attempts: 0", "resume_count: 0",
                       "last_suspend_ms: 0", "last_resume_ms: 0", "last_pm_action: 0",
                       "suspend_pending: --", "resume_pending: --"):
            self.assertIn(needle, ds)

    # --- §48.3 identity / uptime / errors --------------------------------------------------
    def test_identity_and_kernel(self):
        hello = self.model["hello"]
        self.assertEqual(hello["status"], "HELLO_OK")
        self.assertTrue(hello["accepted"])
        self.assertEqual(hello["identity_version"], "p3d7-usbdiag-3.0")
        self.assertEqual(self.model["image_version"], "p3d7-usbdiag-3.0")
        self.assertEqual(self.model["kernel_version"], "5.15.216-android14-11-maybe-dirty")
        ident = self.model["current_session"]["identity"]
        self.assertEqual(ident["proto"], "3")
        self.assertEqual(ident["serial"], "BEGONIA-P3D6-0001")
        self.assertEqual(ident["vid"], "0x18d1")
        self.assertEqual(ident["pid"], "0xd6d6")
        self.assertEqual(ident["transport"], "cdc-acm")
        self.assertEqual(ident["readonly"], "1")

    def test_uptime_matches_summary_boot_evidence(self):
        # Device uptime at the last observed event == collector boot_evidence last_uptime_ms.
        self.assertEqual(self.model["device_uptime_ms"], self.summary["boot_evidence"]["last_uptime_ms"])
        self.assertEqual(self.model["device_uptime_s"], 595)
        self.assertGreater(self.model["device_uptime_s"], 566, "uptime exceeds the 566.7 s active session")

    def test_errors_zero_warnings_one(self):
        self.assertEqual(self.tel.get("errors"), "0")
        self.assertEqual(self.tel.get("warnings"), "1")
        kinds = {a["kind"] for a in self.model["anomalies"]}
        self.assertIn("device_warning", kinds)
        self.assertNotIn("device_error", kinds)
        self.assertNotIn("framing", kinds, "E4 had 0 CRC/bad/dropped frames")

    # --- §48.3 session counters --------------------------------------------------------------
    def test_session_counters_match_e4(self):
        ov = self.model["overview"]
        self.assertEqual(ov["frames_received"], 1867)
        self.assertEqual(ov["crc_errors"], 0)
        self.assertEqual(ov["bad_frames"], 0)
        self.assertEqual(ov["dropped_frames"], 0)
        self.assertEqual(ov["reconnect_count"], 0)
        self.assertEqual(self.model["collector"]["sessions"], 1)
        self.assertAlmostEqual(self.model["current_session"]["active_duration_s"], 566.748, places=2)
        self.assertEqual(self.model["current_session"]["close_reason"], "serial_error_disconnected")

    def test_keepalive_56_of_56(self):
        ka = self.model["keepalive"]
        self.assertEqual(ka["pings_sent"], 56)
        self.assertEqual(ka["pongs_ok"], 56)
        self.assertEqual(ka["pong_timeouts"], 0)
        self.assertEqual(ka["pongs_late"], 0)
        self.assertAlmostEqual(ka["avg_rtt_ms"], 179.245, places=2)
        self.assertAlmostEqual(ka["max_rtt_ms"], 1092.777, places=2)
        # reauthenticate_on_reconnect is a collector-side policy flag (SessionWriter.keepalive_status),
        # surfaced in the per-session summary rather than the dashboard's compact keepalive view.
        self.assertEqual(self.summary["keepalive"]["reauthenticate_on_reconnect"], True)
        self.assertEqual(self.summary["keepalive"]["max_rx_gap_ms"], 1058.9)

    def test_all_16_commands_responded_zero_timeouts(self):
        cmds = self.model["commands"]
        self.assertEqual(cmds["total"], 16)
        self.assertEqual(cmds["responded_count"], 16)
        self.assertEqual(cmds["timed_out_count"], 0)
        self.assertEqual(cmds["cancelled_count"], 0)
        self.assertEqual(cmds["not_sent_count"], 0)
        stages_ok = cmds["last_successful_stage_command_counts"]["stages_ok"]
        self.assertEqual(stages_ok, ["minimal", "system", "power", "touch", "extras"])

    def test_milestones_reached_in_566s_session(self):
        self.assertEqual(self.model["milestones_reached"], [60, 120, 180, 240, 300])
        self.assertNotIn(600, self.model["milestones_reached"])
        self.assertEqual(self.model["next_milestone_s"], 600)


if __name__ == "__main__" or os.environ.get("BEGONIA_E4_REPLAY_VERBOSE"):
    # unittest hides skip reasons in the default runner; print it so CI logs show why.
    sys.stderr.write("\n[%s] test_e4_replay: %s\n" % ("SKIP" if E4_DIR is None else "REPLAY",
                                                     _skip_reason() if E4_DIR is None else
                                                     "real E4 capture at %s (REPLAY of archived output, not a live run)" % E4_DIR))


if __name__ == "__main__":
    unittest.main(verbosity=2)
