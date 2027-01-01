"""Offline physical-line recovery tests; never open a port."""
import base64
import json
import os
from pathlib import Path
import tempfile
import unittest

import usb_diag_collector as collector
from test_p331_terminal_boundary import HELLO, b3


class ReceiveTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.w = collector.SessionWriter(Path(tmp.name), 1, 'OFFLINE', 115200, simulated=True)
        self.addCleanup(self.w.discard)

    def test_oversize_without_lf_hits_byte_limit(self):
        self.w.require_fresh_hello()
        self.w.note_challenge(1)
        for _ in range(collector.MAX_PREAMBLE_BYTES // 4096):
            self.w.feed(b'x' * 4096)
            self.assertLessEqual(len(self.w._cold), 9000)
        self.assertTrue(self.w.handshake_status()['draining_oversize_preamble'])
        with self.assertRaises(collector.IdentityError):
            self.w.feed(b'x')
        self.assertFalse(self.w.accepted)
        self.assertFalse(self.w._cold)
        self.assertEqual(self.w.handshake_status()['quarantined_bytes'],
                         collector.MAX_PREAMBLE_BYTES + 1)

    def finish(self, wire):
        summary = self.w.finalize('duration_reached')
        root = self.w.final_dir
        self.assertEqual((root / 'raw.bin').read_bytes(), wire)
        with (root / 'raw_chunks.jsonl').open(encoding='utf8') as chunks:
            self.assertEqual(b''.join(base64.b64decode(c['b64']) for c in map(json.loads, chunks)
                                      if c['direction'] == 'rx'), wire)
        with (root / 'events.jsonl').open(encoding='utf8') as events:
            issues = [e['rx_error'] for e in map(json.loads, events) if 'rx_error' in e]
        for issue in issues:
            start = issue['raw_offset']
            self.assertEqual(wire[start:].partition(b'\n')[0], wire[start:start + issue['line_bytes']].rstrip(b'\n'))
        return summary, issues

    def test_preamble_same_chunk_retains_raw(self):
        wire = b'LOG proto=2 text=test\n' + HELLO
        self.w.feed(wire)
        self.finish(wire)

    def test_joined_greeting_cannot_identify_unaccepted_peer(self):
        with self.assertRaises(collector.IdentityError):
            self.w.feed(b'B3' + HELLO)
        self.assertFalse(self.w.accepted)
        self.assertIsNone(self.w.finalize('identity_error'))

    def test_fragmented_errors_resume_at_next_line_only(self):
        end = b3('END reason=test', 'END', 3).encode()
        foreign = HELLO.replace(b'a1b2c3d4', b'00000000')
        bad = HELLO[:-6] + b'!AAAA\n'
        wire = (HELLO + b'B3|\xff' + HELLO + b'B3' + foreign + b'B3' + bad + b'B3' + end +
                end.replace(b'a1b2c3d4', b'00000000') + b'END reason=fake\n' +
                b3('STATUS proto=3', 'STATUS', 4).encode() + end[:-1])
        for byte in wire:
            self.w.feed(bytes([byte]))
        s, issues = self.finish(wire)
        self.assertEqual([i['suffix_status'] for i in issues[:4]], [
            'verified_hello_evidence_only', 'identity_mismatch', 'b3_base64_invalid', 'first_frame_not_HELLO:END'])
        self.assertEqual(issues[0]['suffix_offset'], 4)
        self.assertEqual(s['event_counts']['HELLO'], 1)
        self.assertEqual(s['event_counts']['STATUS'], 1)
        self.assertEqual(s['v3_frames'], 2)
        self.assertEqual(s['dropped_frames'], 2)
        self.assertIsNone(s['end_frame'])

    @unittest.skipUnless(os.getenv('C54_E71_RAW'), 'optional historical raw.bin')
    def test_e71_replay(self):
        wire = Path(os.environ['C54_E71_RAW']).read_bytes()
        for i in range(0, len(wire), 4093):
            self.w.feed(wire[i:i + 4093])
        s, issues = self.finish(wire)
        self.assertEqual(len(issues), 17)
        self.assertEqual(s['bad_frames'], 16)
        self.assertEqual(s['event_counts']['UNPARSED'], 1)
        self.assertEqual(s['event_counts']['HELLO'], 1)
        self.assertEqual(s['rx_suffix_counts'], {'verified_hello_evidence_only': 9})
        self.assertIsNone(s['end_frame'])
