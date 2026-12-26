"""P3-C.31 offline tests: terminal EOF boundaries, bounded drain, retention.

All bytes are synthetic canonical B3 frames.  No serial port, board, network,
or wall-clock sleep is used.  Clocks are injected through collector.time.
"""
import base64
import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock
import zlib

import p330_periodic as periodic
import p331_boundary as boundary
import usb_diag_collector as collector


def b3(inner, typ, seq=50, *, bad_crc=False):
    raw = inner.encode("utf-8")
    crc = zlib.crc32(raw) & 0xFFFFFFFF
    if bad_crc:
        crc ^= 1
    return "B3|3|a1b2c3d4|%d|%d|%s|%d|%08x|%s\n" % (
        seq, 1000 + seq, typ, len(raw), crc, base64.b64encode(raw).decode("ascii"))


_HELLO_V2 = collector.SELFTEST_FIXTURE.splitlines(keepends=True)[0].decode("ascii").strip()
HELLO = b3(_HELLO_V2.replace("proto=2", "proto=3"), "HELLO", 1).encode("ascii")


def detail_frames(cmd, raw_bytes, *, seq=50, xfer="x99"):
    """One genuine v3 transfer: META, a CHUNK, then END, all newline framed."""
    crc = zlib.crc32(raw_bytes) & 0xFFFFFFFF
    meta = ("%s_META proto=3 readonly=1 xfer=%s source=%s requested=%s fallback_used=0 "
            "present=1 errno=0 started_ms=100 ended_ms=250 timestamp_unit=ms "
            "timestamp_clock=CLOCK_MONOTONIC validity=VALID capture_complete=1 truncated=0 "
            "total_len=%d total_crc32=%08x chunks=1 chunk_size=2048 encoding=base64 decoded_encoding=percent" % (
                cmd, xfer, cmd, cmd, len(raw_bytes), crc))
    chunk = ("%s_CHUNK proto=3 readonly=1 xfer=%s seq=0 count=1 offset=0 len=%d crc32=%08x "
             "total_len=%d total_crc32=%08x encoding=base64 data=%s" % (
                 cmd, xfer, len(raw_bytes), crc, len(raw_bytes), crc,
                 base64.b64encode(raw_bytes).decode("ascii")))
    end = ("%s_END proto=3 readonly=1 xfer=%s source=%s present=1 errno=0 started_ms=100 ended_ms=250 "
           "validity=VALID capture_complete=1 complete=1 truncated=0 chunks=1 chunks_sent=1 "
           "total_len=%d total_crc32=%08x chunk_size=2048 encoding=base64 decoded_records=0 decoded_skipped=0" % (
               cmd, xfer, cmd, len(raw_bytes), crc))
    return [b3(part, part.split(" ", 1)[0], seq + i).encode("ascii")
            for i, part in enumerate((meta, chunk, end))]


class Clock:
    def __init__(self, start=1000.0):
        self.now = start

    def monotonic(self):
        return self.now

    def time_ns(self):
        return int(self.now * 1_000_000_000)


class ScriptSerial:
    """Read-only scripted peer. Any write attempt fails the test immediately."""
    def __init__(self, clock, steps, step_s=0.0):
        self.clock, self.steps, self.step_s = clock, list(steps), step_s
        self.reads = self.writes = 0

    def read(self, _size):
        self.reads += 1
        step = self.steps.pop(0) if self.steps else b""
        self.clock.now += self.step_s
        if isinstance(step, BaseException):
            raise step
        return step

    def write(self, _data):
        self.writes += 1
        raise AssertionError("terminal drain attempted to send a new request")


class Context:
    def __init__(self):
        self.lines = []

    def log(self, message, also_stdout=False):
        self.lines.append(message)


class BoundaryClassifierTests(unittest.TestCase):
    def test_partial_header_and_partial_payload_are_probable_prefixes_only(self):
        wire = "".join(b3("REGULATOR_DETAIL_END proto=3 ok=1", "REGULATOR_DETAIL_END", 77)).encode("ascii")
        encoded = base64.b64encode(b"REGULATOR_DETAIL_END proto=3 ok=1")
        header_chars = len(wire) - len(encoded) - 1
        for cut in (3, 5, 8, 13, 18, 24, 30, 40, 46):
            with self.subTest(cut=cut):
                doc = boundary.classify_unterminated_b3_tail(wire[:cut])
                self.assertIsNotNone(doc)
                self.assertTrue(doc["boundary"])
                self.assertFalse(doc["counted_as_frame"])
                self.assertFalse(doc["checksum_evaluated"])
                self.assertIsNone(doc["crc_ok"])
                self.assertEqual(doc["parser_outcome"], "unterminated_probable_prefix")
        for cut in (len(wire) - 25, len(wire) - 17, len(wire) - 5):
            doc = boundary.classify_unterminated_b3_tail(wire[:cut])
            self.assertEqual(doc["classification"], "unterminated_b3_payload_prefix")
            self.assertEqual(doc["reason"], "base64_payload_shorter_than_declared_length")
            self.assertEqual(doc["payload_declared_bytes"], len(b"REGULATOR_DETAIL_END proto=3 ok=1"))
            self.assertLessEqual(doc["payload_decoded_prefix_bytes"], doc["payload_declared_bytes"])
            self.assertEqual(doc["payload_decoded_prefix_bytes"], 3 * ((cut - header_chars) // 4))
            self.assertTrue(doc["prefix_complete_quanta_only"])
        self.assertNotIn("decoded", boundary.classify_unterminated_b3_tail(wire[:-5]))
        self.assertNotIn("payload", boundary.classify_unterminated_b3_tail(wire[:-5]))
        header = boundary.classify_unterminated_b3_tail(b"B3|3|a1b2|")
        self.assertEqual(header["classification"], "unterminated_b3_header")
        self.assertEqual(header["fields_present"], 3)
        self.assertEqual(header["fields_expected"], 8)

    def test_short_payload_reports_only_complete_base64_quanta(self):
        wire = b3("PAYLOAD_DATA", "REGULATOR_DETAIL_END", 88).encode("ascii")
        parts = wire.split(b"|", 8)
        header = b"|".join(parts[:8]) + b"|"
        payload = parts[8]
        # The first four base64 chars encode three declared payload bytes.
        for chars, expect_bytes in ((1, 0), (2, 0), (3, 0), (4, 3), (5, 3), (7, 3), (8, 6)):
            doc = boundary.classify_unterminated_b3_tail(header + payload[:chars])
            self.assertEqual(doc["classification"], "unterminated_b3_payload_prefix")
            self.assertEqual(doc["payload_decoded_prefix_bytes"], expect_bytes)
            self.assertEqual(doc["base64_observed_chars"], chars)
            self.assertEqual(doc["base64_expected_chars"], 16)

    def test_complete_length_or_invalid_base64_is_left_to_strict_parser(self):
        wire = b3("abcdefgh", "REGULATOR_DETAIL_END", 89).encode("ascii")[:-1]
        parts = wire.split(b"|", 8)
        header = b"|".join(parts[:8]) + b"|"
        self.assertIsNone(boundary.classify_unterminated_b3_tail(wire))  # complete, no newline
        for tail in (b"=", b"==", b"A=", b"AB==", b"ABC=", b"ABCDE=", b"ABCD=", b"ABC===",
                     b"AB=C", b"ABCD|junk", b"AB$D", b"ABCD\xff"):
            self.assertIsNone(boundary.classify_unterminated_b3_tail(header + tail), tail)
        for complete in (b"YWJjZGVmZ2g=", b"YWJjZGVmZ2hp", b"YWJjZGVmZ2hpamtsbW5v"):
            self.assertIsNone(boundary.classify_unterminated_b3_tail(header + complete), complete)
        self.assertIsNone(boundary.classify_unterminated_b3_tail(wire + b"\n"))
        self.assertIsNone(boundary.classify_unterminated_b3_tail(b"B"))
        self.assertIsNone(boundary.classify_unterminated_b3_tail(b"B3"))
    def test_bad_header_tokens_unknown_multiple_and_oversize_tail_are_rejected(self):
        good = b3("x", "REGULATOR_DETAIL_END", 90).encode("ascii")
        parts = good.split(b"|", 8)
        bad_headers = []
        for i, replacement in ((1, b"2"), (2, b"zz"), (3, b"x"), (4, b"-1"), (5, b"lower"),
                               (6, b"n"), (7, b"123"), (7, b"123456789")):
            q = list(parts)
            q[i] = replacement
            bad_headers.append(b"|".join(q))
        for wire in (b"", b"UNKNOWN", b"PONG partial", b"B3\n", b"B3|3|sid|1|2|TYPE|3|12345678|AAAA\r",
                     good[:-1] + b"B3|3|sid|1|2|TYPE|3|12345678|AAAA", *bad_headers):
            self.assertIsNone(boundary.classify_unterminated_b3_tail(wire), wire[:70])
        oversized = b"B3|3|a1b2c3d4|1|1000|REGULATOR_DETAIL_END|3|12345678|" + b"A" * 50000
        self.assertIsNone(boundary.classify_unterminated_b3_tail(oversized))
        self.assertIsNone(boundary.classify_unterminated_b3_tail(bytearray(b"not a frame")))


class WriterDrainTests(unittest.TestCase):
    CMD = "REGULATOR_DETAIL"

    def setUp(self):
        self.clock = Clock()
        patcher = mock.patch.object(collector, "time", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)
        td = tempfile.TemporaryDirectory(prefix="p331_boundary_")
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)
        self.writer = self.make_writer("session_000", session_no=1)

    def make_writer(self, name, session_no=1, period=30.0, stale=1.0):
        root = self.root / name
        root.mkdir(parents=True, exist_ok=True)
        w = collector.SessionWriter(root, session_no, "OFFLINE-FAKE", 115200, simulated=True)
        w.feed(HELLO)
        self.assertTrue(w.accepted)
        plan = collector.build_command_plan(commands=self.CMD, protocol=3)
        cfg = periodic.make_periodic_config("on", plan, {self.CMD: period}, stale_after_periods=stale)
        q = w.arm_command_queue(plan, timeout=4.0, stage_interval=0.0, detail_timeout=5.0,
                                periodic_config=cfg)
        return w

    def initial(self, w, raw=b"regulator initial sample"):
        q, s, now = w.command_queue, w.detail_periodic, self.clock.now
        s.tick(now, q, w.telemetry_status())
        item = q.next_send(now)
        self.assertEqual(item["command"], self.CMD)
        q.mark_sent(item, now)
        for frame in detail_frames(self.CMD, raw):
            w.feed(frame)
        self.assertEqual(item["result"], "response")
        s.tick(now, q, w.telemetry_status())
        return item, raw

    def start_periodic(self, w):
        q, s = w.command_queue, w.detail_periodic
        due = s.status(self.clock.now)["sources"][self.CMD]["next_due_mono_s"]
        self.clock.now = due
        s.tick(due, q, w.telemetry_status())
        item = q.next_send(due)
        self.assertTrue(item["periodic"])
        self.assertEqual(item["periodic_round"], 1)
        q.mark_sent(item, due)
        return item

    def drain(self, serial, writer=None, budget=1.0, reason="duration_reached"):
        writer = writer or self.writer
        q = writer.command_queue
        ctx = Context()
        info = collector.drain_inflight_at_terminal(
            serial, writer, q, ctx, "OFFLINE-FAKE", budget, reason)
        return info, ctx

    def test_drain_completes_inflight_sample_then_session_finishes(self):
        w = self.writer
        self.initial(w, b"regulator old")
        item = self.start_periodic(w)
        response = b"".join(detail_frames(self.CMD, b"regulator newly complete", seq=70))
        split = len(response) // 2
        peer = ScriptSerial(self.clock, [response[:split], response[split:]], step_s=0.1)
        info, ctx = self.drain(peer)
        self.assertEqual(info["outcome"], "inflight_command_completed")
        self.assertEqual(item["result"], "response")
        self.assertEqual(peer.writes, 0)
        self.assertEqual(peer.reads, 2)
        self.assertLess(info["elapsed_s"], info["budget_s"])
        before = w.final_summary
        self.assertIsNone(before)
        summary = w.finalize("duration_reached")
        b = summary["terminal_boundary"]
        self.assertEqual(b["classification"], "host_stop_inflight_completed_during_drain")
        self.assertEqual(b["trigger"], "host_stop")
        self.assertEqual(b["stopped_unsent_commands"], 0)
        self.assertEqual(len(b["inflight_at_boundary_start"]), 1)
        self.assertEqual(b["inflight_remaining_at_close"], [])
        self.assertEqual(b["inflight_resolution"][0]["result_at_close"], "response")
        self.assertEqual(summary["crc_errors"], 0)
        self.assertEqual(summary["terminal_partial_frames"], 0)
        pd = summary["periodic_detail"]["sources"][self.CMD]
        self.assertEqual(pd["success_count"], 2)
        self.assertEqual(pd["last_success"]["raw_sha256"], hashlib.sha256(b"regulator newly complete").hexdigest())
        self.assertFalse(pd["current"])
        self.assertEqual(pd["freshness"], "session_closed")
        self.assertEqual(pd["invalidation_reason"], "session_finished:duration_reached")
        self.assertIn("TERMINAL_DRAIN", " ".join(ctx.lines))
        saved = json.loads((w.final_dir / "session_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["terminal_boundary"]["classification"], b["classification"])
        self.assertEqual(saved["periodic_detail"]["sources"][self.CMD]["success_count"], 2)

    def test_host_stop_accepts_truncated_end_only_as_partial_and_keeps_last_complete(self):
        w = self.writer
        _, original = self.initial(w, b"regulator last complete capture")
        item = self.start_periodic(w)
        frames = detail_frames(self.CMD, b"regulator replacement interrupted", seq=80)
        # META and CHUNK were already received; the terminal host deadline cuts
        # the final B3 END frame in its payload before a newline arrives.
        for frame in frames[:-1]:
            w.feed(frame)
        cut = frames[-1][:-12]
        peer = ScriptSerial(self.clock, [cut] + [b""] * 20, step_s=0.37)
        info, _ = self.drain(peer, budget=1.0)
        self.assertEqual(info["outcome"], "deadline_reached_inflight_still_pending")
        self.assertEqual(item["result"], "awaiting_response")
        self.assertLessEqual(info["elapsed_s"], info["budget_s"] + 0.38)
        self.assertGreater(info["budget_overrun_s"], 0.0)
        self.assertEqual(item["result"], "awaiting_response")
        summary = w.finalize("duration_reached")
        self.assertEqual(item["result"], "cancelled_host_stopped")
        self.assertEqual(summary["crc_errors"], 0)
        self.assertEqual(summary["bad_frames"], 0)
        self.assertEqual(summary["terminal_partial_frames"], 1)
        b = summary["terminal_boundary"]
        self.assertEqual(b["classification"], "host_stop_inflight_with_truncated_b3_tail_prefix")
        self.assertEqual(b["tail"]["classification"], "unterminated_b3_payload_prefix")
        self.assertFalse(b["tail"]["checksum_evaluated"])
        self.assertFalse(b["crc_accounting"]["incomplete_frame_counted_as_validated_frame"])
        self.assertEqual(b["drain"]["outcome"], "deadline_reached_inflight_still_pending")
        self.assertEqual(b["inflight_remaining_at_close"][0]["command"], self.CMD)
        self.assertEqual(b["inflight_resolution"][0]["result_at_close"], "cancelled_host_stopped")
        # P329 names a structurally assembled capture without its END invalid.
        # It stays in the interface view as the failed NEW attempt; the last
        # validated OLD capture is retained separately in last_success.
        self.assertEqual(summary["telemetry"]["interfaces"][self.CMD]["state"], "invalid")
        pd = summary["periodic_detail"]["sources"][self.CMD]
        self.assertEqual(pd["last_success"]["raw_sha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual(pd["last_success"]["raw"], original.decode("ascii"))
        self.assertEqual(pd["success_count"], 1)
        self.assertEqual(pd["cancelled_count"], 1)
        self.assertFalse(pd["current"])
        self.assertEqual(pd["freshness"], "session_closed")
        self.assertEqual(pd["invalidation_reason"], "terminal_attempt_failed:cancelled_host_stopped")
        telemetry = json.loads((w.final_dir / "telemetry.json").read_text(encoding="utf-8"))
        # Persisted final interface still reports the incomplete NEW attempt;
        # the complete OLD capture is available only under last_success.
        self.assertEqual(telemetry["interfaces"][self.CMD]["state"], "invalid")
        self.assertEqual(pd["last_success"]["raw_sha256"], hashlib.sha256(original).hexdigest())

    def test_transport_error_during_drain_does_not_send_or_mask_partial_boundary(self):
        w = self.writer
        self.initial(w)
        item = self.start_periodic(w)
        wire = b3("REGULATOR_DETAIL_END proto=3 long_payload=" + "z" * 120,
                  "REGULATOR_DETAIL_END", 91).encode("ascii")
        partial = wire[:97]
        peer = ScriptSerial(self.clock, [partial,
                            collector.SerialAccessError("synthetic peer EOF", disconnected=True)])
        info, ctx = self.drain(peer)
        self.assertEqual(info["outcome"], "transport_error_during_drain")
        self.assertTrue(info["transport_disconnected"])
        self.assertEqual(peer.writes, 0)
        self.assertEqual(item["result"], "awaiting_response")
        self.assertEqual(info["bytes_read"], len(partial))
        self.assertEqual(len(w._buf), len(partial))
        summary = w.finalize("duration_reached")
        self.assertEqual(summary["close_reason"], "duration_reached")
        self.assertEqual(summary["crc_errors"], 0)
        self.assertEqual(summary["terminal_partial_frames"], 1)
        b = summary["terminal_boundary"]
        self.assertEqual(b["tail"]["classification"], "unterminated_b3_payload_prefix")
        self.assertEqual(b["classification"], "host_stop_inflight_with_truncated_b3_tail_prefix")
        self.assertEqual(item["result"], "cancelled_host_stopped")
        self.assertEqual(summary["periodic_detail"]["sources"][self.CMD]["success_count"], 1)
        self.assertTrue(any("TERMINAL_DRAIN_TRANSPORT_ERROR" in line for line in ctx.lines))

    def test_zero_budget_does_not_read_and_no_inflight_is_a_noop(self):
        w = self.writer
        empty = ScriptSerial(self.clock, [])
        info, _ = self.drain(empty)
        self.assertEqual(info["outcome"], "no_inflight_command")
        self.assertEqual(empty.reads, 0)
        self.initial(w)
        self.start_periodic(w)
        peer = ScriptSerial(self.clock, [b"must not be read"], step_s=0.1)
        info, _ = self.drain(peer, budget=0.0)
        self.assertEqual(info["outcome"], "deadline_reached_inflight_still_pending")
        self.assertEqual(peer.reads, 0)
        summary = w.finalize("duration_reached")
        self.assertEqual(summary["terminal_partial_frames"], 0)
        self.assertEqual(summary["crc_errors"], 0)
        self.assertEqual(summary["periodic_detail"]["sources"][self.CMD]["success_count"], 1)
        self.assertEqual(summary["terminal_boundary"]["classification"],
                         "host_stop_inflight_unresolved_before_drain")


class StrictAccountingTests(unittest.TestCase):
    CMD = "REGULATOR_DETAIL"

    def setUp(self):
        td = tempfile.TemporaryDirectory(prefix="p331_strict_")
        self.addCleanup(td.cleanup)
        self.root = Path(td.name)

    def writer(self, name):
        w = collector.SessionWriter(self.root / name, 1, "OFFLINE-FAKE", 115200, simulated=True)
        w.feed(HELLO)
        return w

    def test_complete_newline_bad_crc_still_bad_and_never_becomes_sample(self):
        w = self.writer("newline_crc")
        plan = collector.build_command_plan(commands=self.CMD, protocol=3)
        w.arm_command_queue(plan, timeout=4.0, stage_interval=0.0, detail_timeout=5.0,
                            periodic_config=periodic.make_periodic_config(
                                "on", plan, {self.CMD: 30.0}))
        q, s = w.command_queue, w.detail_periodic
        now = collector.time.monotonic()
        s.tick(now, q, w.telemetry_status())
        item = q.next_send(now)
        q.mark_sent(item, now)
        frames = detail_frames(self.CMD, b"must not validate")
        for frame in frames[:-1]:
            w.feed(frame)
        corrupt = frames[-1].split(b"|", 8)
        corrupt[7] = b"00000000" if corrupt[7] != b"00000000" else b"00000001"
        w.feed(b"|".join(corrupt))
        self.assertEqual(w.crc_errors, 1)
        self.assertEqual(w.bad_frames, 1)
        self.assertEqual(w.terminal_partial_frames, 0)
        self.assertNotEqual(item["result"], "response")
        summary = w.finalize("duration_reached")
        pd = summary["periodic_detail"]["sources"][self.CMD]
        self.assertEqual(pd["success_count"], 0)
        self.assertEqual(pd["failure_count"], 1)
        self.assertIsNone(pd["last_success"])
        self.assertFalse(pd["current"])
        self.assertEqual(summary["terminal_boundary"]["inflight_remaining_at_close"][0]["result"],
                         "cancelled_host_stopped")
        self.assertEqual(summary["crc_errors"], 1)
        self.assertEqual(summary["bad_frames"], 1)
        self.assertEqual(summary["terminal_partial_frames"], 0)

    def test_unknown_and_multiple_unterminated_partials_use_strict_accounting(self):
        w = self.writer("unknown")
        unknown = b"NOPE|still not a B3 frame"
        w.feed(unknown)
        summary = w.finalize("duration_reached")
        # Arbitrary non-B3 bytes are not a "probable B3 prefix": the legacy
        # plaintext parser rejects them as UNPARSED (not a valid typed event),
        # and they are not re-labelled BAD_FRAME or TERMINAL_PARTIAL_FRAME.
        self.assertEqual(summary["crc_errors"], 0)
        self.assertEqual(summary["bad_frames"], 0)
        self.assertEqual(summary["event_counts"]["UNPARSED"], 1)
        self.assertEqual(summary["terminal_partial_frames"], 0)
        b = summary["terminal_boundary"]
        self.assertEqual(b["classification"], "terminal_unclassified_unterminated_tail_not_reclassified")
        self.assertEqual(b["unclassified_unterminated_tail_bytes"], len(unknown))
        self.assertIsNone(b["tail"])

        w2 = self.writer("multiple")
        two = b"B3|3|sid|1|10|REGULATOR_DETAIL_END|2|12345678|QQB3|3|sid|2|11|PONG|0|00000000|"
        w2.feed(two)
        summary2 = w2.finalize("duration_reached")
        self.assertEqual(summary2["crc_errors"], 1)
        self.assertEqual(summary2["bad_frames"], 1)
        self.assertEqual(summary2["terminal_partial_frames"], 0)
        self.assertEqual(summary2["terminal_boundary"]["unclassified_unterminated_tail_bytes"], len(two))

    def test_oversized_complete_newline_bad_frame_is_not_reclassified_at_eof(self):
        w = self.writer("oversize")
        # A complete (newline-terminated) line larger than the strict decoded
        # record bound is BAD_FRAME, even if it looks like a long B3 payload.
        line = b"B3|3|sid|1|10|REGULATOR_DETAIL_END|50000|12345678|" + b"A" * 80000 + b"\n"
        w.feed(line)
        self.assertEqual(w.crc_errors, 1)
        self.assertEqual(w.bad_frames, 1)
        self.assertEqual(w.terminal_partial_frames, 0)
        summary = w.finalize("duration_reached")
        self.assertEqual(summary["terminal_boundary"]["unclassified_unterminated_tail_bytes"], 0)
        self.assertEqual(summary["terminal_boundary"]["classification"], "clean_complete_boundary")


if __name__ == "__main__":
    unittest.main()
