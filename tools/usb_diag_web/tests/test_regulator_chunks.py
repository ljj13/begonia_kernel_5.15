"""SIMULATED unit/regression tests for bounded REGULATOR chunk reassembly.

Only synthetic frames in a temporary directory; no USB device or network.
The real Collector is not involved here: these rows use the same event shape
that SessionWriter writes when it validates a B3|3|...|REGULATOR frame.
"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("usb_diag_web_server_regchunks", ROOT / "server.py")
web = importlib.util.module_from_spec(spec)
spec.loader.exec_module(web)


def chunk(index, total, text, **kw):
    fields = {"proto": "3", "source": "SIMULATED", "present": "1", "chunks": str(total),
              "chunk": str(index), "total_chars": str(total * 1000), "truncated": "0"}
    fields.update({k: str(v) for k, v in kw.items()})
    if text is not None:
        fields["text"] = text
    return {"event": "REGULATOR", "fields": fields}


class RegulatorChunkModelTests(unittest.TestCase):
    def replay(self, rows_by_session):
        with tempfile.TemporaryDirectory(prefix="SIMULATED-regchunks-") as tmp:
            root = Path(tmp)
            sessions = []
            for no, rows in rows_by_session.items():
                sessions.append({"session": no, "frames_received": len(rows), "rx_bytes": 0})
                d = root / ("session_%03d" % no)
                d.mkdir()
                with (d / "events.jsonl").open("w", encoding="utf-8") as fh:
                    for i, row in enumerate(rows):
                        ev = dict(row, session=no, line_no=i + 1,
                                  host_time="2026-01-01T00:00:%02d.000Z" % (i % 60))
                        fh.write(json.dumps(ev) + "\n")
            status = {"schema": "begonia-usbdiag-live-status/1", "tool": "begonia-usbdiag-collector",
                      "version": "1.3.0", "mode": "replay", "sessions": sessions,
                      "updated_unix_ms": 1767225600000}
            (root / "live_status.json").write_text(json.dumps(status), encoding="utf-8")
            model = web.collect_telemetry(root, simulation=True, replay=True)
            return model["telemetry"]

    def test_legacy_single_frame_is_not_marked_chunked(self):
        t = self.replay({1: [{"event": "REGULATOR", "fields": {"proto": "3", "present": "1",
                                                               "text": " VS1 800mV VS2 1800mV VCORE 900mV "}}]})
        self.assertEqual(t["regulator"], "VS1 800mV VS2 1800mV VCORE 900mV")
        for key in ("regulator_chunks", "regulator_incomplete", "regulator_expected_chunks"):
            self.assertNotIn(key, t)

    def test_complete_run_reassembles_and_reports_bound_metadata(self):
        parts = ["SIMULATED chunk zero ", "SIMULATED chunk one ", "SIMULATED chunk two"]
        t = self.replay({1: [chunk(0, 3, parts[0], truncated=1), chunk(1, 3, parts[1], truncated=1),
                             chunk(2, 3, parts[2], truncated=1)]})
        self.assertEqual(t["regulator"], "".join(parts).strip())
        self.assertEqual(t["regulator_chunks"], 3)
        self.assertEqual(t["regulator_chars"], len("".join(parts)))
        self.assertIs(t["regulator_truncated"], True)
        self.assertNotIn("regulator_incomplete", t)
        self.assertNotIn("regulator_expected_chunks", t)

    def test_in_order_with_duplicates_and_late_after_zero_completes(self):
        parts = ["0000 ", "1111 ", "2222"]
        t = self.replay({1: [chunk(0, 3, parts[0]), chunk(2, 3, parts[2]),
                             chunk(1, 3, parts[1]), chunk(1, 3, parts[1]), chunk(2, 3, parts[2])]})
        self.assertEqual(t["regulator"], "".join(parts).strip())
        self.assertEqual(t["regulator_chunks"], 3)

    def test_incomplete_run_never_fabricates_missing_text(self):
        t = self.replay({1: [chunk(0, 3, "AAAA "), chunk(2, 3, "CCCC")]})
        self.assertIs(t.get("regulator_incomplete"), True)
        self.assertEqual(t["regulator_received_chunks"], 2)
        self.assertEqual(t["regulator_expected_chunks"], 3)
        self.assertNotIn("regulator", t)
        self.assertNotIn("regulator_chunks", t)

    def test_partial_predecessor_is_discarded_when_index_zero_restarts(self):
        t = self.replay({1: [chunk(0, 3, "OLD0 "), chunk(1, 3, "OLD1 "),
                             chunk(0, 2, "NEW0 "), chunk(1, 2, "NEW1")]})
        self.assertEqual(t["regulator"], "NEW0 NEW1")
        self.assertEqual(t["regulator_chunks"], 2)
        self.assertNotIn("regulator_incomplete", t)
        self.assertNotIn("OLD", t["regulator"])

    def test_orphan_and_wrong_total_chunks_are_not_spliced(self):
        t = self.replay({1: [chunk(1, 2, "ORPHAN1"), chunk(0, 3, "A0 "),
                             chunk(1, 2, "WRONGTOTAL"), chunk(2, 3, "A2")]})
        self.assertEqual(t["regulator_received_chunks"], 2)
        self.assertEqual(t["regulator_expected_chunks"], 3)
        self.assertIs(t.get("regulator_incomplete"), True)
        self.assertNotIn("regulator", t)

    def test_cross_session_chunks_cannot_be_joined(self):
        t = self.replay({1: [chunk(0, 2, "S1-0 ")], 2: [chunk(1, 2, "S2-1")]})
        self.assertIs(t.get("regulator_incomplete"), True)
        self.assertNotIn("regulator", t)
        t = self.replay({1: [chunk(0, 2, "S1-0 ")], 2: [chunk(1, 2, "ORPHAN"), chunk(0, 2, "S2-0 "), chunk(1, 2, "S2-1")]})
        self.assertEqual(t["regulator"], "S2-0 S2-1")
        self.assertEqual(t["regulator_chunks"], 2)
        self.assertNotIn("S1", t["regulator"])

    def test_legacy_complete_snapshot_supersedes_partial_run(self):
        t = self.replay({1: [chunk(0, 2, "PARTIAL0 "),
                             {"event": "REGULATOR", "fields": {"proto": "3", "present": "1", "text": "fresh single frame"}}]})
        self.assertEqual(t["regulator"], "fresh single frame")
        for key in ("regulator_chunks", "regulator_incomplete", "regulator_expected_chunks",
                    "regulator_received_chunks", "regulator_chars", "regulator_truncated"):
            self.assertNotIn(key, t)

    def test_last_complete_snapshot_remains_during_next_partial_run(self):
        t = self.replay({1: [{"event": "REGULATOR", "fields": {"proto": "3", "present": "1", "text": "last good"}},
                             chunk(0, 2, "NEW0 ")]})
        self.assertEqual(t["regulator"], "last good")
        self.assertIs(t["regulator_incomplete"], True)
        self.assertEqual(t["regulator_received_chunks"], 1)

    def test_malformed_numbers_never_raise_or_grow_state(self):
        tele = {}
        state = {}
        for fields in ({"chunks": "0", "chunk": "0", "text": "x"}, {"chunks": "65", "chunk": "0", "text": "x"},
                       {"chunks": "2", "chunk": "2", "text": "x"}, {"chunks": "2", "chunk": "-1", "text": "x"},
                       {"chunks": "x", "chunk": "0", "text": "x"}, {"chunks": "2", "chunk": "0", "text": None},
                       {"chunks": "2", "chunk": "0"}):
            web._absorb_regulator(tele, {"session": 1}, fields, state)
        self.assertEqual(state["malformed"], 7)
        self.assertFalse(state.get("parts"))
        self.assertEqual(tele, {})

    def test_oversize_chunk_is_rejected_before_storage_then_boundary_is_accepted(self):
        tele = {}
        state = {}
        limit = web.REGULATOR_MAX_CHUNK_CHARS
        web._absorb_regulator(tele, {"session": 1}, {"chunks": "1", "chunk": "0", "text": "x" * (limit + 1)}, state)
        self.assertEqual(state["oversize"], 1)
        self.assertFalse(state.get("parts"))
        self.assertNotIn("regulator", tele)
        web._absorb_regulator(tele, {"session": 1}, {"chunks": "1", "chunk": "0", "text": "y" * limit}, state)
        self.assertEqual(len(tele["regulator"]), limit)
        self.assertEqual(tele["regulator_chars"], limit)
        self.assertFalse(state.get("parts"))

    def test_count_bound_rejects_above_cap_and_accepts_cap_metadata(self):
        self.assertGreaterEqual(web.REGULATOR_MAX_CHUNKS, 16)  # init.c encoder caps at 16
        self.assertGreaterEqual(web.REGULATOR_MAX_CHUNK_CHARS, 1000)  # init.c chunk size
        tele = {}
        state = {}
        over = web.REGULATOR_MAX_CHUNKS + 1
        web._absorb_regulator(tele, {"session": 1}, {"chunks": str(over), "chunk": "0", "text": "x"}, state)
        self.assertEqual(state["malformed"], 1)
        self.assertFalse(state.get("parts"))
        # At the cap only the bounded "expected" metadata is recorded until complete.
        web._absorb_regulator(tele, {"session": 1}, {"chunks": str(web.REGULATOR_MAX_CHUNKS), "chunk": "0", "text": "x"}, state)
        self.assertEqual(tele["regulator_expected_chunks"], web.REGULATOR_MAX_CHUNKS)
        self.assertEqual(tele["regulator_received_chunks"], 1)
        self.assertLessEqual(sum(len(v) for v in state["parts"].values()), web.REGULATOR_MAX_CHUNKS)

    def test_truncated_flag_and_empty_present_semantics(self):
        tele = {}
        state = {}
        web._absorb_regulator(tele, {"session": 1}, {"chunks": "1", "chunk": "0", "text": "x", "truncated": "0", "present": "1"}, state)
        self.assertIs(tele["regulator_truncated"], False)
        self.assertEqual(tele["regulator"], "x")
        web._absorb_regulator(tele, {"session": 1}, {"chunks": "1", "chunk": "0", "text": "", "present": "0"}, state)
        self.assertEqual(tele["regulator"], "unavailable")


if __name__ == "__main__":
    unittest.main(verbosity=2)
