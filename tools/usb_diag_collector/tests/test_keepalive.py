"""Collector 1.2.1 keepalive tests.

These tests run entirely offline. Time is virtual (no real 360 s waits); the
fake CDC device only answers the same read-only protocol as the begonia
gadget. No COM port or USB device is opened.
"""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import usb_diag_collector as collector  # noqa: E402

HELLO_LINE = collector.SELFTEST_FIXTURE.splitlines()[0] + b"\n"
CANDIDATE = {"port": "COM8", "baud": 115200, "source": "pnp", "identity": "pnp-hint", "target": True}


class VirtualClock:
    def __init__(self, start=1000.0):
        self.now = float(start)

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        seconds = max(0.0, float(seconds))
        self.now += seconds
        return None

    def time_ns(self):
        return int(round(self.now * 1_000_000_000))


class FakeDevice:
    """A minimal BEGONIA-DIAG peer on one CDC ACM attachment."""
    def __init__(self, clock, *, quiet=False, drop_pings=0, first_pong_delay_s=0.0,
                 host_timeout_s=None, disconnect_after_s=None, step=0.25):
        self.clock = clock
        self.quiet = quiet
        self.drop_pings = drop_pings
        self.first_pong_delay_s = first_pong_delay_s
        self.host_timeout_s = host_timeout_s
        self.disconnect_after_s = disconnect_after_s
        self.step = step
        self.opened_at = clock.now
        self.last_host_rx = None
        self.ended = False
        self.pongs = 0
        self.pings_rx = 0
        self.pending = []
        self._seq = 0
        self.next_hb = float("inf") if quiet else self.opened_at + 0.005

    def _line(self, body):
        return (body + "\n").encode("ascii")

    def on_write(self, data):
        text = data.decode("ascii", "replace").strip()
        now = self.clock.now
        if self.ended:
            return
        self.last_host_rx = now
        if text == "HELLO":
            # Answer every HELLO frame. A correct 1.2.1 collector sends only
            # the initial identity challenge(s); it never uses HELLO as keepalive.
            self.pending.append((now + 0.02, self._line(HELLO_LINE.decode("ascii").strip())))
        elif text == "PING":
            self.pings_rx += 1
            if self.drop_pings > 0:
                self.drop_pings -= 1
                return
            delay = 0.12
            if self.first_pong_delay_s:
                delay = self.first_pong_delay_s
                self.first_pong_delay_s = 0.0
            self.pending.append((now + delay, self._line(
                "PONG uptime_ms=%d host_cmds=%d" % (int((now - self.opened_at) * 1000), self.pings_rx))))

    def _heartbeat(self, due):
        self._seq += 1
        return self._line(
            "HEARTBEAT proto=2 seq=%d uptime_ms=%d boot_stage=configured usb=configured "
            "udc_state=configured ufs=unavailable watchdog=unavailable drm=absent "
            "log_seq=%d log_dropped=0 host_seen=0 errors=0 warnings=1" %
            (self._seq, max(0, int((due - self.opened_at) * 1000)), self._seq))

    def read(self, _size):
        clock = self.clock
        if (self.disconnect_after_s is not None and
                clock.now - self.opened_at >= self.disconnect_after_s):
            raise collector.SerialAccessError("simulated USB disconnect", disconnected=True)
        clock.sleep(self.step)
        now = clock.now
        cutoff = now
        end_due = None
        if (self.host_timeout_s is not None and not self.ended and
                self.last_host_rx is not None):
            end_due = self.last_host_rx + self.host_timeout_s
            if now >= end_due:
                cutoff = end_due
        due = []
        while self.next_hb <= cutoff:
            due.append((self.next_hb, 0, self._heartbeat(self.next_hb)))
            self.next_hb += 1.0
        for d, line in self.pending:
            if d <= cutoff:
                due.append((d, 1, line))
        self.pending = [(d, line) for d, line in self.pending if d > cutoff]
        if end_due is not None and now >= end_due and not self.ended:
            self.ended = True
            due.append((end_due, 2, self._line(
                "END proto=2 reason=host_inactivity_timeout action=poweroff uptime_ms=%d "
                "boot_stage=configured errors=0 warnings=1" % int((end_due - self.opened_at) * 1000))))
        due.sort(key=lambda item: (item[0], item[1]))
        return b"".join(item[2] for item in due)


def make_fake(clock, *, step=0.25, disconnect_after_s=None, **device_kwargs):
    class FakeSerial:
        instances = []

        def __init__(self, port, baud):
            self.port = port
            self.baud = baud
            self.written = []
            self.closed = False
            idx = len(FakeSerial.instances)
            FakeSerial.instances.append(self)
            if isinstance(disconnect_after_s, (list, tuple)):
                disc = disconnect_after_s[idx] if idx < len(disconnect_after_s) else None
            else:
                disc = disconnect_after_s
            self.device = FakeDevice(clock, step=step, disconnect_after_s=disc, **device_kwargs)

        def read(self, size):
            return self.device.read(size)

        def write(self, data):
            data = bytes(data)
            self.written.append(data)
            self.device.on_write(data)
            return len(data)

        def close(self):
            self.closed = True

    return FakeSerial


def cmd_args(out, duration, *extra):
    args = collector.build_parser().parse_args([
        "collect", "--out", str(out), "--duration", str(duration),
        "--no-usb-events", "--commands", "auto", "--hello-retries", "0",
        "--handshake-timeout", "3.0", *extra,
    ])
    return args


class KeepalivePolicyTests(unittest.TestCase):
    def test_fixed_rate_monotonic_schedule_and_bounded_pong_timeout(self):
        p = collector.KeepalivePolicy(interval=20.0, pong_timeout=5.0)
        p.start(100.0)
        # First PING is one full interval after HELLO acceptance.
        self.assertFalse(p.take_ping(100.0))
        self.assertFalse(p.take_ping(119.999))
        self.assertTrue(p.take_ping(120.0))
        self.assertEqual(p.next_ping_at, 140.0)
        self.assertFalse(p.take_ping(120.001))
        self.assertFalse(p.expire_pong(125.0))
        self.assertTrue(p.expire_pong(125.001))
        self.assertEqual(p.pong_timeouts, 1)
        self.assertTrue(p.take_ping(140.0))
        self.assertEqual(p.pings_sent, 2)
        # Simulate a long process pause: one ping now, no burst, next +interval.
        self.assertTrue(p.take_ping(500.0))
        self.assertFalse(p.take_ping(500.1))
        self.assertEqual(p.pings_sent, 3)
        self.assertEqual(p.next_ping_at, 520.0)

    def test_no_keepalive_negative_control_never_sends_ping(self):
        p = collector.KeepalivePolicy(interval=20.0, pong_timeout=5.0, enabled=False)
        p.start(0.0)
        for t in (0.0, 20.0, 40.0, 360.0):
            self.assertFalse(p.take_ping(t))
        self.assertFalse(p.expire_pong(1000.0))
        self.assertEqual(p.pings_sent, 0)
        st = p.status()
        self.assertFalse(st["enabled"])
        self.assertEqual(st["command"], "PING")

    def test_pong_rtt_timeout_late_and_unsolicited_accounting(self):
        p = collector.KeepalivePolicy(interval=20.0, pong_timeout=5.0)
        p.start(0.0)
        self.assertEqual(p.on_pong(1.0), ("unsolicited", None))
        self.assertEqual(p.unsolicited_pongs, 1)
        self.assertTrue(p.take_ping(20.0))
        outcome, rtt = p.on_pong(20.25)
        self.assertEqual(outcome, "ok")
        self.assertEqual(rtt, 250.0)
        self.assertEqual(p.pongs_ok, 1)
        self.assertEqual(p.last_rtt_ms, 250.0)
        self.assertEqual(p.max_rtt_ms, 250.0)
        self.assertEqual(p.status()["avg_rtt_ms"], 250.0)
        self.assertEqual(p.last_pong_ok_at, 20.25)
        self.assertFalse(p.expire_pong(25.25))
        self.assertTrue(p.take_ping(40.0))
        self.assertTrue(p.expire_pong(45.001))
        self.assertEqual(p.pong_timeouts, 1)
        outcome, rtt = p.on_pong(46.0)
        self.assertEqual(outcome, "late")
        self.assertEqual(rtt, 6000.0)
        self.assertEqual(p.pongs_late, 1)
        self.assertEqual(p.pongs_ok, 1)
        self.assertTrue(p.take_ping(60.0))
        outcome, rtt = p.on_pong(60.5)
        self.assertEqual(outcome, "ok")
        self.assertEqual(p.pongs_ok, 2)
        self.assertEqual(p.max_rtt_ms, 500.0)
        self.assertEqual(p.status()["avg_rtt_ms"], 375.0)
        self.assertEqual(p.last_pong_ok_at, 60.5)
        self.assertEqual(p.status()["last_pong_ok_since_start_ms"], 60500.0)

    def test_default_commands_do_not_repeat_hello(self):
        self.assertNotIn("HELLO", collector.V3_DEFAULT_COMMANDS.split(","))
        self.assertNotIn("HELLO", collector.LEGACY_DEFAULT_COMMANDS.split(","))
        self.assertIn("PING", collector.WHITELIST)


class KeepaliveCollectIntegrationTests(unittest.TestCase):
    def run_collect(self, cls, clock, args, expected_rc=0):
        with mock.patch.object(collector, "IS_WINDOWS", True), \
             mock.patch.object(collector, "time", clock), \
             mock.patch.object(collector, "Win32Serial", cls), \
             mock.patch.object(collector, "discover_windows_ports", return_value=[CANDIDATE]):
            rc = collector.collect_live(args)
        self.assertEqual(rc, expected_rc)
        return json.loads((Path(args.out) / "manifest.json").read_text(encoding="utf-8"))

    def test_oversize_prefix_requires_new_whole_hello(self):
        import hashlib
        from test_collector_130 import b3, HELLO_V3_INNER
        clock = VirtualClock()
        serial = make_fake(clock, step=0.05, quiet=True)
        expected = []

        def reply(peer, data):
            if not data.strip().startswith(b'HELLO ') or expected:
                return
            reason = 'cmd_hello_' + data.strip().split()[1].decode('ascii')
            inner = HELLO_V3_INNER.replace('acm_open', reason) + '\n'
            suffix = b3(inner, 'HELLO', 1)
            stale = b'old\n' + b'x'*9000 + b'y'*12000 + suffix
            expected.append(stale)
            peer.pending.extend([(clock.now+.01, stale[:9004]),
                                 (clock.now+.10, stale[9004:18000]),
                                 (clock.now+.20, stale[18000:] + b3(inner, 'HELLO', 2))])

        with tempfile.TemporaryDirectory() as td, mock.patch.object(FakeDevice, 'on_write', reply):
            args = cmd_args(Path(td)/'run', 4, '--fresh-hello', '--commands', 'none')
            session = self.run_collect(serial, clock, args)['sessions'][0]
            h = session['handshake']
            self.assertEqual(h['hello_challenges'], 1)
            self.assertEqual(h['quarantined_bytes'], len(expected[0]))
            self.assertEqual(h['quarantined_sha256'], hashlib.sha256(expected[0]).hexdigest())
            self.assertEqual(h['preamble_dropped'], 2)
            self.assertEqual(h['oversize_preamble_started'], 1)
            self.assertFalse(h['draining_oversize_preamble'])
            self.assertEqual(session['keepalive']['last_valid_frame_seq'], 2)
            self.assertEqual(session['keepalive']['valid_frame_count'], 1)

    def test_fresh_noise_does_not_extend_valid_frame_deadline(self):
        from test_collector_130 import b3, HELLO_V3_INNER
        for reconnect in (False, True):
            clock = VirtualClock()
            serial = make_fake(clock, step=0.25, quiet=True)
            tags = []
            def reply(peer, data):
                if not data.strip().startswith(b'HELLO '):
                    return
                tag = data.strip().split()[1].decode('ascii')
                tags.append(tag)
                hello = b3(HELLO_V3_INNER.replace('acm_open', 'cmd_hello_' + tag) + '\n', 'HELLO', 1)
                peer.pending.append((clock.now + 0.02, hello))
                if len(tags) != 1:
                    return
                good = b3('HEARTBEAT seq=2\n', 'HEARTBEAT', 2)
                peer.pending.extend([(clock.now + 5, good[:-1]), (clock.now + 6, good[-1:])])
                for i in range(7, 24):
                    frame = b3('HEARTBEAT seq=3\n', 'HEARTBEAT', i)
                    bad = frame.replace(frame.split(b'|')[7], b'00000000')
                    noise = (b'garbage\nERR unsupported\n' + bad + good +
                             frame.replace(b'a1b2c3d4', b'12345678') +
                             b3('HEARTBEAT seq=4', 'HEARTBEAT', i))
                    peer.pending.append((clock.now + i, noise if i < 19 else b'B3|3'))
            with self.subTest(reconnect=reconnect), tempfile.TemporaryDirectory() as td, mock.patch.object(FakeDevice, 'on_write', reply):
                args = cmd_args(Path(td)/'run', 28, '--fresh-hello', '--commands', 'none')
                args.reconnect = reconnect
                result = self.run_collect(serial, clock, args, 0 if reconnect else 2)
                first = result['sessions'][0]
                self.assertEqual(first['close_reason'], 'valid_frame_timeout')
                self.assertGreater(first['bad_frames'], 0)
                self.assertEqual(first['keepalive']['valid_frame_count'], 2)
                self.assertEqual(first['keepalive']['last_valid_frame_seq'], 2)
                self.assertAlmostEqual(first['keepalive']['valid_frame_age_s'], 15, delta=.25)
                if reconnect:
                    self.assertEqual(len(set(tags)), 2)
                    self.assertEqual(result['sessions'][1]['keepalive']['valid_frame_count'], 1)
                else:
                    self.assertEqual(result['exit_reason'], 'valid_frame_timeout')

    def test_fresh_silence_reopens_with_new_challenge_and_preserves_tail(self):
        from test_collector_130 import b3, HELLO_V3_INNER
        clock = VirtualClock()
        serial = make_fake(clock, step=0.25, quiet=True)
        tags = []
        def reply(peer, data):
            if not data.strip().startswith(b'HELLO '):
                return
            tag = data.strip().split()[1].decode('ascii')
            tags.append(tag)
            hello = b3(HELLO_V3_INNER.replace('acm_open', 'cmd_hello_' + tag) + '\n', 'HELLO', 1)
            peer.pending.append((clock.now + 0.02, hello + (b'B3|3' if len(tags) == 1 else b'')))
        with tempfile.TemporaryDirectory() as td, mock.patch.object(FakeDevice, 'on_write', reply):
            args = cmd_args(Path(td)/'run', 25, '--fresh-hello', '--reconnect', '--commands', 'none')
            result = self.run_collect(serial, clock, args)
            self.assertEqual(len(set(tags)), 2)
            first, second = result['sessions']
            self.assertEqual(first['close_reason'], 'rx_silence')
            self.assertEqual(first['terminal_partial_frames'], 1)
            self.assertEqual(second['close_reason'], 'duration_reached')
            self.assertEqual(second['terminal_partial_frames'], 0)

    def test_380_seconds_virtual_bidirectional_ping_pong_keepalive(self):
        clock = VirtualClock()
        FakeSerial = make_fake(clock, step=0.25)
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        args = cmd_args(Path(tmpdir.name) / "run", 380)
        manifest = self.run_collect(FakeSerial, clock, args)
        self.assertEqual(manifest["version"], "1.6.0")
        self.assertEqual(manifest["exit_reason"], "duration_reached")
        self.assertEqual(len(manifest["sessions"]), 1)
        self.assertEqual(len(FakeSerial.instances), 1)
        self.assertTrue(FakeSerial.instances[0].closed)
        writes = FakeSerial.instances[0].written
        self.assertEqual(writes[0], collector.HELLO_CHALLENGE)
        self.assertEqual(writes.count(collector.HELLO_CHALLENGE), 1)
        self.assertEqual(writes.count(collector.PING_COMMAND), sum(1 for w in writes if w == b"PING\n"))
        self.assertGreaterEqual(writes.count(collector.PING_COMMAND), 18)
        self.assertNotIn(b"HELLO\n", writes[1:])
        s = manifest["sessions"][0]
        ka = s["keepalive"]
        self.assertTrue(ka["enabled"])
        self.assertTrue(ka["applicable"])
        self.assertEqual(ka["command"], "PING")
        self.assertEqual(ka["interval_s"], 20.0)
        self.assertGreaterEqual(ka["pings_sent"], 18)
        self.assertEqual(ka["pongs_ok"], ka["pings_sent"])
        self.assertEqual(ka["pongs_received"], ka["pings_sent"])
        self.assertEqual(ka["pong_timeouts"], 0)
        self.assertEqual(ka["pongs_late"], 0)
        self.assertEqual(ka["unsolicited_pongs"], 0)
        self.assertGreaterEqual(ka["last_pong_ok_since_start_ms"], 360000.0)
        self.assertIsNotNone(ka["last_pong_ok_utc"])
        self.assertGreater(ka["max_rtt_ms"], 100.0)
        self.assertGreaterEqual(ka["max_rx_gap_ms"], 200.0)
        self.assertGreater(s["duration_s"], 360.0)
        self.assertEqual(s["protocol_version"], "2")
        self.assertGreaterEqual(s["event_counts"]["PONG"], 18)
        self.assertGreater(s["event_counts"]["HEARTBEAT"], 300)
        self.assertEqual(s["handshake"]["hello_challenges"], 1)
        self.assertEqual(s["handshake"]["preamble_frames"], 1)
        self.assertEqual(s["handshake"]["preamble_replayed"], 1)
        self.assertEqual(manifest["keepalive_policy"]["command"], "PING")
        self.assertTrue(manifest["keepalive_policy"]["enabled"])
        self.assertFalse(manifest["keepalive_policy"]["hello_after_acceptance"])
        kfile = Path(args.out) / "session_001" / "keepalive.jsonl"
        self.assertTrue(kfile.is_file())
        recs = [json.loads(line) for line in kfile.read_text(encoding="utf-8").splitlines()]
        kinds = [r["event"] for r in recs]
        self.assertGreaterEqual(kinds.count("ping_sent"), 18)
        self.assertEqual(kinds.count("pong_ok"), kinds.count("ping_sent"))
        self.assertEqual(kinds.count("pong_timeout"), 0)
        self.assertIn("session_001/keepalive.jsonl", manifest["files"])
        self.assertIn("keepalive.jsonl", s["files"])

    def test_keepalive_runs_while_device_sends_no_unsolicited_data(self):
        clock = VirtualClock()
        FakeSerial = make_fake(clock, step=0.25, quiet=True)
        with tempfile.TemporaryDirectory() as tmp:
            args = cmd_args(Path(tmp) / "run", 70)
            manifest = self.run_collect(FakeSerial, clock, args)
        self.assertEqual(manifest["exit_reason"], "duration_reached")
        s = manifest["sessions"][0]
        ka = s["keepalive"]
        self.assertEqual(ka["pings_sent"], 3)
        self.assertEqual(ka["pongs_ok"], 3)
        self.assertEqual(ka["pong_timeouts"], 0)
        self.assertEqual(s["event_counts"].get("HEARTBEAT", 0), 0)
        self.assertGreaterEqual(ka["max_rx_gap_ms"], 19000.0)
        self.assertGreaterEqual(ka["last_pong_ok_since_start_ms"], 40000.0)
        self.assertEqual(FakeSerial.instances[0].written.count(collector.PING_COMMAND), 3)
        self.assertEqual(FakeSerial.instances[0].written.count(collector.HELLO_CHALLENGE), 1)

    def test_no_keepalive_negative_control_reproduces_host_inactivity_timeout_at_120s(self):
        clock = VirtualClock()
        FakeSerial = make_fake(clock, step=0.25, host_timeout_s=120.0)
        with tempfile.TemporaryDirectory() as tmp:
            args = cmd_args(Path(tmp) / "run", 380, "--no-keepalive")
            manifest = self.run_collect(FakeSerial, clock, args)
        self.assertEqual(manifest["exit_reason"], "device_END_frame")
        self.assertEqual(len(manifest["sessions"]), 1)
        s = manifest["sessions"][0]
        ka = s["keepalive"]
        self.assertFalse(ka["enabled"])
        self.assertEqual(ka["pings_sent"], 0)
        self.assertEqual(ka["pong_timeouts"], 0)
        self.assertNotIn(collector.PING_COMMAND, FakeSerial.instances[0].written)
        self.assertEqual(FakeSerial.instances[0].written.count(collector.HELLO_CHALLENGE), 1)
        self.assertEqual(s["close_reason"], "device_END_frame")
        self.assertEqual(s["end_frame"]["event"], "END")
        self.assertEqual(s["end_frame"]["fields"]["reason"], "host_inactivity_timeout")
        self.assertEqual(s["end_frame"]["fields"]["action"], "poweroff")
        # END was produced by the device exactly 120 s of virtual time after
        # the last (and only) host HELLO/default-command activity.
        end_uptime = int(s["end_frame"]["fields"]["uptime_ms"])
        self.assertGreaterEqual(end_uptime, 119000)
        self.assertLess(end_uptime, 121000)
        self.assertLess(clock.now - 1000.0, 135.0)

    def test_delayed_then_lost_pong_are_recorded_and_next_pongs_succeed(self):
        clock = VirtualClock()
        FakeSerial = make_fake(clock, step=0.25, first_pong_delay_s=6.5, drop_pings=1)
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        args = cmd_args(Path(tmpdir.name) / "run", 70)
        manifest = self.run_collect(FakeSerial, clock, args)
        self.assertEqual(manifest["exit_reason"], "duration_reached")
        s = manifest["sessions"][0]
        ka = s["keepalive"]
        self.assertEqual(ka["pings_sent"], 3)
        self.assertEqual(ka["pongs_ok"], 1)
        self.assertEqual(ka["pong_timeouts"], 2)
        self.assertEqual(ka["pongs_late"], 1)
        self.assertEqual(ka["pongs_received"], 2)
        self.assertGreater(ka["last_rtt_ms"], 100.0)
        self.assertGreater(ka["last_pong_ok_since_start_ms"], 40000.0)
        kinds = [json.loads(line)["event"] for line in
                 (Path(args.out) / "session_001" / "keepalive.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(kinds.count("ping_sent"), 3)
        self.assertEqual(kinds.count("pong_timeout"), 2)
        self.assertEqual(kinds.count("pong_late"), 1)
        self.assertEqual(kinds.count("pong_ok"), 1)

    def test_disconnect_requires_new_hello_and_resets_keepalive_for_second_session(self):
        clock = VirtualClock()
        FakeSerial = make_fake(clock, step=0.25, disconnect_after_s=[21.0, None])
        with tempfile.TemporaryDirectory() as tmp:
            args = cmd_args(Path(tmp) / "run", 47, "--reconnect-window", "10", "--reconnect-delay", "0.1")
            manifest = self.run_collect(FakeSerial, clock, args)
        self.assertEqual(manifest["exit_reason"], "duration_reached")
        self.assertEqual(len(FakeSerial.instances), 2)
        self.assertTrue(all(i.closed for i in FakeSerial.instances))
        self.assertEqual(len(manifest["sessions"]), 2)
        self.assertEqual(manifest["rejected_attempts"], [])
        for idx, (inst, session) in enumerate(zip(FakeSerial.instances, manifest["sessions"]), start=1):
            writes = inst.written
            self.assertEqual(writes[0], collector.HELLO_CHALLENGE)
            self.assertEqual(writes.count(collector.HELLO_CHALLENGE), 1)
            self.assertEqual(writes.count(collector.PING_COMMAND), 1)
            self.assertEqual(session["session"], idx)
            ka = session["keepalive"]
            self.assertTrue(ka["enabled"])
            self.assertEqual(ka["pings_sent"], 1)
            self.assertEqual(ka["pongs_ok"], 1)
            self.assertEqual(session["handshake"]["hello_challenges"], 1)
            self.assertGreaterEqual(session["handshake"]["preamble_frames"], 1)
            self.assertGreaterEqual(session["handshake"]["preamble_replayed"], 1)
        self.assertEqual(manifest["sessions"][0]["close_reason"], "serial_error_disconnected")
        self.assertLess(manifest["sessions"][0]["keepalive"]["last_pong_ok_since_start_ms"], 21000.0)
        self.assertLess(manifest["sessions"][1]["keepalive"]["last_pong_ok_since_start_ms"], 21000.0)
        self.assertEqual(manifest["handshake_policy"]["hello_retries"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
