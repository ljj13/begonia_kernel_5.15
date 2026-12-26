"""Offline-only E5 safety contracts.  Every external effect is a temporary-directory file or mock."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from e5_experiment.common import (E5Error, canonical_sha256, read_json, sha256_file, write_json_new)
from e5_experiment import model, toolkit, collector_evidence as ce, process_identity as pi, watcher, gate
from e5_experiment.mock_transport import MockBootAdapter
from e5_experiment.mock_subprocess import SubprocessMockAdapter

NONCE_AUTH = hashlib.sha256(b"isolated-mock-authorization-not-a-credential").hexdigest()
NONCE_REC = hashlib.sha256(b"isolated-mock-recovery-grant-not-a-credential").hexdigest()
NONCE_SESSION = hashlib.sha256(b"isolated-mock-session-not-a-credential").hexdigest()
SERIAL = "E5-MOCK-BEGONIA"
STAMP = "2026-12-26T00:00:00.000Z"
CMD = ("androidboot.super_partition=system androidboot.super_partition=system ignore_loglevel "
       "usbdiag.timeout=1800 usbdiag.interval=5 usbdiag.action=poweroff usbdiag.host_timeout=900 "
       "usbdiag.proto=3 begonia.diag_level=2 rdinit=/init printk.devkmsg=on clk_ignore_unused")
CAPS_COLLECTOR = ["command_queue", "command_presets", "staged_commands", "disconnect_classification",
                  "active_duration", "live_status", "detail_protocol", "detail_reassembly", "detail_telemetry",
                  "latest_telemetry", "simulated_marking", "periodic_detail_samples", "bounded_detail_backpressure",
                  "detail_freshness"]


def actor_for(probe, pid, role, nonce, cmdline=None, creation="2026-12-25T23:59:00.000Z"):
    raw = cmdline or f"python -B mock-{role} --session-nonce {nonce}"
    probe.add(pid, creation_utc=creation, image_path="C:/mock/python.exe", command_line=raw)
    return pi.make_actor(probe.inspect(pid), role=role, session_nonce=nonce)


class OfflineFixture:
    def __init__(self, root: Path):
        self.root = root
        self.boot = root / "candidate_boot.img"
        self.boot.write_bytes(b"E5-MOCK-CANDIDATE-BOOT-IMAGE" * 1024)
        self.vmlinux = root / "vmlinux"
        self.vmlinux.write_bytes(b"E5-MOCK-VMLINUX" * 100)
        self.stock = root / "stock_boot.img"
        self.stock.write_bytes(b"E5-MOCK-STOCK-BOOT-IMAGE" * 1024)
        self.tools = root / "tools-synthetic"
        self.tools.mkdir()
        (self.tools / "collector.py").write_text(f'VERSION = "{ce.COLLECTOR_VERSION}"\nTOOL = "begonia-usbdiag-collector"\nCOLLECTOR_CAPABILITIES = {CAPS_COLLECTOR!r}\n', encoding="utf-8")
        caps = '"latest_telemetry.json" "usb_event_summary.json" "live_status.json" "--simulated" "--dump"'
        (self.tools / "dashboard.py").write_text(f'VERSION = "3.1.0"\nDASHBOARD_VERSION = VERSION\n# {caps}\n', encoding="utf-8")
        caps = '"Page.captureScreenshot" "capture-manifest.json" "--max-duration-s" "--max-wait-hello-s" "--late-grace-s" "--simulated"'
        (self.tools / "capture.mjs").write_text(f'export const RUNNER_VERSION = "1.0.2";\n// {caps}\n', encoding="utf-8")
        (self.tools / "support.py").write_text("MOCK_SUPPORT = True\n", encoding="utf-8")
        (self.tools / "node.exe").write_bytes(b"MOCK-NODE-EXECUTABLE-INERT")
        self.tkdoc = toolkit.build_toolkit(created_utc=STAMP, collector=self.tools / "collector.py",
                                           dashboard=self.tools / "dashboard.py", capture_runner=self.tools / "capture.mjs",
                                           support=[self.tools / "support.py"], binaries={"node": self.tools / "node.exe"})
        self.toolkit = root / "toolkit.json"
        write_json_new(self.toolkit, self.tkdoc)
        self.report = root / "verify.json"
        bootsha, bootsz = sha256_file(self.boot)
        self.report_doc = {"schema": "begonia-diagnostic-image-verify/1", "verdict": "DIAGNOSTIC_IMAGE_VERIFY_PASS",
                           "passed": 58, "failed": 0, "checks_total": 58,
                           "image": {"sha256": bootsha, "bytes": bootsz}, "boot_header": {"cmdline": CMD}}
        write_json_new(self.report, self.report_doc)
        self.profile_doc = model.build_profile(profile_id="mock-e5-profile", boot=self.boot, vmlinux=self.vmlinux,
                                               vmlinux_declared=None, verification_report=self.report,
                                               created_utc=STAMP, cmdline=CMD)
        self.profile = root / "profile.json"
        write_json_new(self.profile, self.profile_doc)
        self.auth_doc = model.build_authorization(profile_path=self.profile, toolkit_manifest_path=self.toolkit,
                                                  serial=SERIAL, authorization_nonce=NONCE_AUTH,
                                                  issued_utc="2026-12-25T23:00:00.000Z", expires_utc="2026-12-26T02:00:00.000Z")
        self.auth = root / "authorization.json"
        write_json_new(self.auth, self.auth_doc)
        self.rec_doc = model.build_recovery_authorization(stock_path=self.stock, toolkit_manifest_path=self.toolkit,
                                                          serial=SERIAL, authorization_nonce=NONCE_REC,
                                                          issued_utc="2026-12-25T23:00:00.000Z", expires_utc="2026-12-27T02:00:00.000Z")
        self.rec = root / "recovery-authorization.json"
        write_json_new(self.rec, self.rec_doc)
        self.now = "2026-12-26T00:10:00.000Z"

    def gate(self, adapter, probe=None, actor=None, mode="experiment", dirname="gate", timeout_s=900.0):
        probe = probe or pi.FakeProcessProbe()
        if actor is None:
            role = "e5-runner" if mode == "experiment" else "recovery-watcher"
            actor = actor_for(probe, 111, role, NONCE_SESSION)
        common = dict(gate_dir=self.root / dirname, adapter=adapter, actor=actor, actor_probe=probe,
                      session_nonce=NONCE_SESSION, now=self.now, timeout_s=timeout_s)
        if mode == "experiment":
            return gate.run_experiment_gate(authorization=self.auth_doc, auth_sha256=canonical_sha256(self.auth_doc),
                                            profile_path=self.profile, toolkit_path=self.toolkit, boot_path=self.boot,
                                            vmlinux_path=self.vmlinux, **common)
        return gate.run_recovery_gate(authorization=self.rec_doc, auth_sha256=canonical_sha256(self.rec_doc),
                                      toolkit_path=self.toolkit, stock_path=self.stock, **common)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="e5-isolated-unit-")
        self.fx = OfflineFixture(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def refused(self, code, fn, *args, **kwargs):
        with self.assertRaises(E5Error) as ctx:
            fn(*args, **kwargs)
        self.assertEqual(ctx.exception.code, code, str(ctx.exception))
        return ctx.exception


class PF01IdentityAndValidity(Base):
    def test_profile_and_authorization_pin_exact_bytes_serial_nonce_expiry(self):
        verified = model.verify_authorization(self.fx.auth_doc, expected_sha256=canonical_sha256(self.fx.auth_doc), now=self.fx.now)
        self.assertEqual(verified["target"], {"serial": SERIAL, "transport": "usb"})
        self.assertEqual(verified["candidate"]["host_inactivity_s"], 900)
        self.assertEqual(verified["candidate"]["device_timeout_s"], 1800)
        self.assertEqual(verified["experiment_id"], "E5")
        self.refused("auth_pin_mismatch", model.verify_authorization, self.fx.auth_doc, expected_sha256="0" * 64, now=self.fx.now)

    def test_wrong_expired_future_and_device_auth_refused(self):
        sha = canonical_sha256(self.fx.auth_doc)
        self.refused("auth_expired", model.verify_authorization, self.fx.auth_doc, expected_sha256=sha, now="2026-12-26T02:00:00.000Z")
        self.refused("auth_not_yet_valid", model.verify_authorization, self.fx.auth_doc, expected_sha256=sha, now="2026-12-25T22:00:00.000Z")
        changed = json.loads(canonical_sha256(self.fx.auth_doc) and json.dumps(self.fx.auth_doc))
        changed["target"]["serial"] = "OTHER-DEVICE"
        self.refused("auth_pin_mismatch", model.verify_authorization, changed, expected_sha256=sha, now=self.fx.now)

    def test_positive_candidate_then_single_byte_tamper(self):
        got = model.verify_candidate(self.fx.profile_doc, boot_path=self.fx.boot, vmlinux_path=self.fx.vmlinux)
        self.assertEqual(got["boot_size"], len(self.fx.boot.read_bytes()))
        self.fx.vmlinux.write_bytes(self.fx.vmlinux.read_bytes() + b"x")
        self.refused("candidate_vmlinux_mismatch", model.verify_candidate, self.fx.profile_doc,
                     boot_path=self.fx.boot, vmlinux_path=self.fx.vmlinux)

    def test_size_change_and_profile_cmdline_weakening(self):
        self.fx.boot.write_bytes(self.fx.boot.read_bytes() + b"x")
        self.refused("candidate_boot_mismatch", model.verify_candidate, self.fx.profile_doc, boot_path=self.fx.boot, vmlinux_path=self.fx.vmlinux)
        self.refused("profile_cmdline", model.verify_cmdline, CMD.replace("usbdiag.host_timeout=900", ""))
        self.refused("profile_timeout_policy", model.verify_profile, {**self.fx.profile_doc, "timeouts": {"device_s": 1800, "host_inactivity_s": 1801}})
        self.refused("profile_write_policy", model.verify_profile, {**self.fx.profile_doc, "flash_count": 2})

    def test_authorization_builder_needs_explicit_nonce_valid_serial_and_issue_time(self):
        kw = dict(profile_path=self.fx.profile, toolkit_manifest_path=self.fx.toolkit, authorization_nonce=NONCE_AUTH,
                  issued_utc="2026-12-25T23:00:00.000Z", expires_utc="2026-12-26T02:00:00.000Z")
        self.refused("auth_nonce", model.build_authorization, serial=SERIAL, **{**kw, "authorization_nonce": "x"})
        self.refused("auth_serial", model.build_authorization, serial=";shell", **kw)
        self.refused("auth_validity", model.build_authorization, serial=SERIAL, **{**kw, "expires_utc": kw["issued_utc"]})


class PF02PF06PF09Watcher(Base):
    def session(self):
        probe = pi.FakeProcessProbe()
        owner = actor_for(probe, 210, "e5-runner", NONCE_SESSION)
        root = self.fx.root / "sessions"
        directory, doc = watcher.create_session_dir(root, session_nonce=NONCE_SESSION, owner_actor=owner,
                                                     created_utc=self.fx.now, auth_sha256=canonical_sha256(self.fx.auth_doc),
                                                     toolkit_sha256=toolkit.verify_toolkit_file(self.fx.toolkit)["manifest_sha256"])
        wactor = actor_for(probe, 211, "recovery-watcher", NONCE_SESSION)
        return directory, doc, probe, owner, wactor

    def watcher(self, directory, doc, probe, wactor, clock=None, due=None, arm=None, calls=None):
        config = {"clock": [0.0], "due": [False], "arm": [True], "calls": []}
        w = watcher.SessionWatcher(session_dir=directory, session=doc, actor=wactor, probe=probe,
                                   clock_mono=lambda: config["clock"][0], wall_now=lambda: self.fx.now,
                                   window_s=900.0, arm_check=lambda: config["arm"][0],
                                   recovery_due=lambda: config["due"][0],
                                   recover_once=lambda: config["calls"].append(1) or {"mock": "recovery"})
        return w, config

    def test_atomic_exclusive_session_and_lock_foreign_refusal(self):
        directory, doc, probe, owner, wactor = self.session()
        with self.assertRaises(E5Error) as c:
            watcher.create_session_dir(self.fx.root / "sessions", session_nonce=NONCE_SESSION, owner_actor=owner,
                                       created_utc=self.fx.now, auth_sha256=canonical_sha256(self.fx.auth_doc),
                                       toolkit_sha256=toolkit.verify_toolkit_file(self.fx.toolkit)["manifest_sha256"])
        self.assertEqual(c.exception.code, "session_already_exists")
        w, cfg = self.watcher(directory, doc, probe, wactor)
        self.assertEqual(w.start().state, "idle")
        foreign = pathlib_plain = json.loads((directory / "watcher.owner.lock").read_text())
        second, _ = self.watcher(directory, doc, probe, wactor, calls=[])
        self.refused("watcher_already_running", second.start)
        (directory / "watcher.owner.lock").write_text(json.dumps({**foreign, "foreign": True}))
        self.assertEqual((directory / "watcher.armed.owner.lock").exists(), False)
        self.assertEqual(w.shutdown("stopped", "test").state, "stopped")
        self.assertTrue((directory / "watcher.owner.lock").exists())  # tampered foreign lock preserved

    def _armed(self):
        directory, doc, probe, owner, wactor = self.session()
        w, cfg = self.watcher(directory, doc, probe, wactor)
        w.start()
        req = watcher.build_arm_request(doc, owner_actor=owner, request_id=hashlib.sha256(b"REQUEST-MOCK").hexdigest(), requested_utc=self.fx.now)
        watcher.write_arm_request_once(directory, req)
        cfg["clock"][0] = 0.0
        self.assertEqual(w.tick().state, "armed")
        return directory, doc, probe, owner, wactor, w, cfg

    def test_arm_uses_accept_monotone_and_removes_only_own_armed_token(self):
        directory, doc, probe, owner, wactor, w, cfg = self._armed()
        self.assertEqual(w.accepted_mono, 0.0)
        cfg["clock"][0] = 899.99
        cfg["due"][0] = False
        self.assertEqual(w.tick().state, "armed")
        # Mutating wall time is irrelevant. Foreign token would not be deleted by release.
        cfg["clock"][0] = 900.0
        self.assertEqual(w.tick().state, "expired")
        self.assertEqual(w.recovery_calls, 0)
        self.assertFalse((directory / "watcher.armed.owner.lock").exists())

    def test_bad_or_foreign_arm_request_kills_watcher_no_token(self):
        for index, mut in enumerate(({"actor": {"pid": 999}}, {"session_nonce": "a" * 64})):
            probe = pi.FakeProcessProbe()
            owner = actor_for(probe, 210, "e5-runner", NONCE_SESSION)
            wactor = actor_for(probe, 211, "recovery-watcher", NONCE_SESSION)
            directory, doc = watcher.create_session_dir(self.fx.root / f"sessions-{index}", session_nonce=NONCE_SESSION, owner_actor=owner,
                                                       created_utc=self.fx.now, auth_sha256=canonical_sha256(self.fx.auth_doc),
                                                       toolkit_sha256=toolkit.verify_toolkit_file(self.fx.toolkit)["manifest_sha256"])
            w, cfg = self.watcher(directory, doc, probe, wactor)
            w.start()
            good = watcher.build_arm_request(doc, owner_actor=owner, request_id=hashlib.sha256(b"R").hexdigest(), requested_utc=self.fx.now)
            imported = watcher.build_arm_request(doc, owner_actor=owner, request_id=hashlib.sha256(b"R").hexdigest(), requested_utc=self.fx.now)
            bad = {**good, **mut}
            if "actor" in mut:
                bad["actor"] = {**imported["actor"], **mut["actor"]}
            watcher.write_arm_request_once(directory, bad)
            self.assertEqual(w.tick().state, "refused")
            self.assertFalse((directory / "watcher.armed.owner.lock").exists())

    def test_recovery_single_shot_and_exception_no_retry(self):
        directory, doc, probe, owner, wactor, w, cfg = self._armed()
        cfg["clock"][0] = 12.5
        cfg["due"][0] = True
        cfg["calls"].append("sentinel")
        def boom():
            cfg["calls"].append("recovery_ran")
            raise RuntimeError("mock crash")
        w.recover_once = boom
        self.assertEqual(w.tick().state, "recovery_called")
        self.assertEqual(cfg["calls"].count("recovery_ran"), 1)
        self.assertEqual(w.tick().state, "stopped")
        self.assertEqual(cfg["calls"].count("recovery_ran"), 1)

    def test_pid_reuse_or_dead_actor_refuses_start_and_arm(self):
        directory, doc, probe, owner, wactor, w, cfg = self._armed()
        # Same PID with different creation time is not the accepted owner/watcher.
        probe.add(wactor["pid"], creation_utc="2026-12-25T23:58:00.000Z", image_path=wactor["image_path"], command_line=wactor["command_line"])
        cfg["due"][0] = True
        with self.assertRaises(E5Error) as c:
            w.tick()
        self.assertEqual(c.exception.code, "actor_process_mismatch")
        self.assertEqual(w.recovery_calls, 0)

    def test_plain_marker_cannot_arm_or_kill_owner(self):
        directory, doc, probe, owner, wactor, w, cfg = self._armed()
        token = json.loads((directory / "watcher.armed.owner.lock").read_text())
        (directory / "watcher.armed.owner.lock").write_text(json.dumps({**token, "accepted_mono_s": 999999}))
        (directory / "arm.request.json").unlink()
        self.assertEqual(w.shutdown("stopped", "test").state, "stopped")
        self.assertTrue((directory / "watcher.armed.owner.lock").exists())


class PF03PF04CollectorEvidence(Base):
    def make_run(self, *, active=900.5, hello=True, kinds=None, state="disconnected", reason="duration_reached",
                 simulated=False, extra_sessions=False, identity=None, missing=None):
        run = self.fx.root / ("collector_" + str(len(list(self.fx.root.glob("collector_*")))))
        session_dir = run / "session_001"
        session_dir.mkdir(parents=True)
        start_ms = 1798249200000
        duration_ms = 960000
        started = "2026-12-26T00:00:00.000Z"
        ended = "2026-12-26T00:16:00.000Z"
        kinds = kinds or (["HELLO"] + ["HEARTBEAT"] * 4 + ["STATUS"] * 2 + ["LOG"] * 5)
        # Ordinal timestamps over 920 seconds; device and host clocks independently cover >=900 seconds.
        span_ms = max(1, len(kinds) - 1) and 920000
        lines = []
        for i, kind in enumerate(kinds):
            payload = base64.b64encode((kind + "-mock-payload").encode()).decode()
            off = 0 if len(kinds) == 1 else round(i * span_ms / (len(kinds) - 1))
            stamp = f"2026-12-26T00:{10 + off // 60000:02d}:{(off % 60000) / 1000:06.3f}Z"
            lines.append(f"[{stamp}] [session 1] B3|3|deadbeef|{i+1}|{off}|{kind}|{len(base64.b64decode(payload))}|1234abcd|{payload}")
        diag = "\n".join(lines) + "\n"
        counts = {k: kinds.count(k) for k in sorted(set(kinds))}
        first_ts = lines[0][1:25]
        last_ts = lines[-1][1:25] if lines else ended
        hs = {"hello_received": hello, "first_rx_utc": first_ts, "hello_utc": first_ts, "hello_challenges": 4,
              "hello_challenge_bytes": 24, "preamble_frames": 0, "preamble_bytes": 0, "preamble_types": {},
              "preamble_replayed": 0, "preamble_dropped": 0, "hello_mono_s": 0.2,
              "events": ([{"event": "hello_challenge_sent"}] * 4 + ([{"event": "hello_accepted", "proto": "3", "version": "p3d7-usbdiag-3.0"}] if hello else []))}
        ident = {"proto": "3", "version": "p3d7-usbdiag-3.0", "serial": "BEGONIA-MOCK-0001", "vid": "0x18d1",
                 "pid": "0xd6d6", "profile": "p3d9-combined", "combined": "BEGONIA-COMBINED-0001", "transport": "cdc-acm",
                 "readonly": "1", "reason": "acm_mock"}
        if identity: ident.update(identity)
        n = len(lines)
        summary = {"schema": ce.SESSION_SCHEMA, "session": 1, "port": "mock", "baud": 115200, "identity": ident,
                   "started_utc": started, "ended_utc": ended, "started_unix_ms": start_ms, "ended_unix_ms": start_ms + duration_ms,
                   "duration_s": 960.0, "hello_received": hello, "frames_received": n, "rx_bytes": 1000, "tx_bytes": 50,
                   "frames_sent": 4, "close_reason": reason, "line_count": n, "protocol_version": "3", "v3_frames": n,
                   "crc_errors": 0, "bad_frames": 0, "dropped_frames": 0, "handshake": hs, "keepalive": {},
                   "commands": {}, "connected_utc": first_ts, "disconnected_utc": ended, "active_duration_s": active,
                   "active_duration_ms": active * 1000, "t0_mono_s": 0.0, "accepted_mono_s": 0.5, "disconnected_mono_s": active + 0.5,
                   "simulated": simulated, "telemetry_schema": "begonia-usbdiag-detail-telemetry/1",
                   "telemetry": {"schema": "begonia-usbdiag-detail-telemetry/1", "simulated": simulated, "mock": True},
                   "boot_evidence": {}, "event_counts": counts, "state": state, "disconnect_class": "host_stopped" if reason == "duration_reached" else "serial_disconnect",
                   "disconnect_classification": {"schema": "begonia-usbdiag-disconnect-classification/1", "class": "host_stopped" if reason == "duration_reached" else "serial_disconnect", "close_reason": reason, "session": 1}}
        names = {"raw.bin": b"MOCK-RAW", "raw_chunks.jsonl": b"{}\n", "events.jsonl": b"{}\n", "status.csv": b"a,b\n",
                 "diagnostics.log": diag.encode(), "keepalive.jsonl": b"{}\n", "commands.jsonl": b"{}\n",
                 "telemetry.jsonl": b"{}\n", "telemetry.json": b"{}\n"}
        for name, content in names.items():
            (session_dir / name).write_bytes(content)
        # Populate files without the self-referential None above.
        summary["files"] = {name: {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()} for name, content in names.items()}
        (session_dir / "session_summary.json").write_text(json.dumps(summary, ensure_ascii=False), encoding="utf-8", newline="\n")
        sessions = [summary]
        if extra_sessions:
            second = json.loads(json.dumps(summary)); second["session"] = 2
            second["disconnect_classification"]["session"] = 2
            d2 = run / "session_002"; d2.mkdir()
            for name, content in names.items():
                if name == "diagnostics.log":
                    content = diag.replace("[session 1]", "[session 2]").encode()
                    second["files"][name] = {"bytes": len(content), "sha256": hashlib.sha256(content).hexdigest()}
                (d2 / name).write_bytes(content)
            (d2 / "session_summary.json").write_text(json.dumps(second, ensure_ascii=False), encoding="utf-8", newline="\n")
            sessions.append(second)
        status = {"schema": ce.LIVE_STATUS_SCHEMA, "tool": ce.TOOL, "version": ce.COLLECTOR_VERSION, "mode": "collect-live",
                  "out_dir": str(run), "started_utc": started, "updated_utc": ended, "finished": True, "exit_reason": reason,
                  "exit_code": 0, "active": False, "active_session": None, "latest_telemetry": None, "usb_monitor": None,
                  "simulated": simulated, "sessions": sessions}
        (run / "live_status.json").write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8", newline="\n")
        latest = {"schema": ce.LATEST_TELEMETRY_SCHEMA, "tool": ce.TOOL, "version": ce.COLLECTOR_VERSION, "mode": "collect-live",
                  "out_dir": str(run), "finished": True, "exit_reason": reason, "exit_code": 0, "simulated": simulated,
                  "updated_utc": ended, "session": sessions[-1]["session"], "session_state": sessions[-1]["state"],
                  "connected": False, "telemetry": {"mock": True}}
        (run / "latest_telemetry.json").write_text(json.dumps(latest), encoding="utf-8", newline="\n")
        (run / "collector.log").write_text("mock collector only\n", encoding="utf-8", newline="\n")
        events = {}
        for s in sessions:
            for k, v in s["event_counts"].items(): events[k] = events.get(k, 0) + v
        manifest = {"schema": ce.COLLECTOR_MANIFEST_SCHEMA, "tool": ce.TOOL, "version": ce.COLLECTOR_VERSION,
                    "collector_version": ce.COLLECTOR_VERSION, "mode": "collect-live", "simulated": simulated,
                    "started_utc": started, "ended_utc": ended, "exit_reason": reason, "exit_code": 0,
                    "collector_capabilities": CAPS_COLLECTOR, "commands_schema": "begonia-usbdiag-commands/1",
                    "live_status_schema": ce.LIVE_STATUS_SCHEMA, "latest_telemetry_schema": ce.LATEST_TELEMETRY_SCHEMA,
                    "live_status_path": "live_status.json", "latest_telemetry_path": "latest_telemetry.json",
                    "target_filter": {"vid": "0x18d1", "pid": "0xd6d6", "serial_prefix": "BEGONIA-MOCK-", "transport": "cdc-acm", "proto": "2", "protocols_supported": ["2", "3"]},
                    "sessions": sessions, "totals": {"sessions": len(sessions), "events": events,
                    "accepted_lines": sum(s["line_count"] for s in sessions), "active_duration_s": sum(s["active_duration_s"] for s in sessions),
                    "disconnect_classes": {"host_stopped": len(sessions)}}}
        files = {}
        for p in sorted(run.rglob("*")):
            if p.is_file(): files[p.relative_to(run).as_posix()] = {"bytes": p.stat().st_size, "sha256": sha256_file(p)[0]}
        manifest["files"] = files
        (run / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8", newline="\n")
        if missing: (run / missing).unlink()
        return run

    def evaluate(self, run, *, simulated=False):
        probe = pi.FakeProcessProbe()
        col = actor_for(probe, 310, "collector", hashlib.sha256(b"run-nonce").hexdigest())
        binding = ce.build_run_binding(run_nonce=hashlib.sha256(b"run-nonce").hexdigest(), target_serial=SERIAL,
                                       collector_out_dir=run, authorization_sha256=canonical_sha256(self.fx.auth_doc),
                                       collector_sha256=sha256_file(self.fx.tools / "collector.py")[0],
                                       collector_actor=col, launched_utc="2026-12-25T23:59:59.000Z")
        return ce.evaluate_collector_run(run_dir=run, binding=binding, binding_sha256=canonical_sha256(binding),
                                         now_utc=self.fx.now, probe=probe)

    def test_complete_requires_verified_session_hello_active_and_both_clocks(self):
        got = self.evaluate(self.make_run())
        self.assertEqual(got["classification"], "complete", got)
        self.assertTrue(got["complete"])
        self.assertGreaterEqual(got["active_duration_s"], 900)
        self.assertGreaterEqual(got["wall_coverage_s"], 900)

    def test_host_wait_or_extended_run_wall_is_not_kernel_active_duration(self):
        got = self.evaluate(self.make_run(active=899.999))
        self.assertEqual(got["classification"], "short", got)
        self.assertFalse(got["complete"])

    def test_no_hello(self):
        got = self.evaluate(self.make_run(hello=False))
        self.assertEqual(got["classification"], "no_session", got)

    def test_silence_hello_only(self):
        got = self.evaluate(self.make_run(kinds=["HELLO"]))
        self.assertEqual(got["classification"], "silence", got)

    def test_repeated_hello_and_periodic_restart_abnormal(self):
        got = self.evaluate(self.make_run(kinds=["HELLO", "HEARTBEAT", "HELLO"] + ["HEARTBEAT"] * 6))
        self.assertEqual(got["classification"], "abnormal", got)
        got = self.evaluate(self.make_run(extra_sessions=True))
        self.assertEqual(got["classification"], "abnormal", got)

    def test_serial_disconnect_early_close_abnormal(self):
        got = self.evaluate(self.make_run(state="disconnected_early", reason="usb_disconnected"))
        self.assertEqual(got["classification"], "abnormal", got)

    def test_simulated_never_live_completion(self):
        got = self.evaluate(self.make_run(simulated=True))
        self.assertEqual(got["classification"], "abnormal", got)
        self.assertIn("simulated_session", got["reasons"])

    def test_wrong_device_refused(self):
        self.refused("collector_wrong_target", self.evaluate, self.make_run(identity={"pid": "0x1234"}))

    def test_missing_manifest_unfinished_unknown_crash(self):
        run = self.make_run()
        (run / "manifest.json").unlink()
        st = read_json(run / "live_status.json", "test")
        st["finished"] = False; st["active"] = True
        (run / "live_status.json").write_text(json.dumps(st), encoding="utf-8")
        self.assertEqual(self.evaluate(run)["classification"], "unknown")

    def test_sealed_manifest_rejects_missing_extra_corrupt_and_hash_drift(self):
        for mode in ("missing", "extra", "hash", "parse"):
            with self.subTest(mode=mode):
                run = self.make_run()
                if mode == "missing": (run / "session_001/raw.bin").unlink()
                if mode == "extra": (run / "session_001/sneaky.txt").write_text("not sealed")
                if mode == "hash": (run / "session_001/raw.bin").write_bytes(b"changed")
                if mode == "parse": (run / "session_001/diagnostics.log").write_text("not a frame\n")
                with self.assertRaises((E5Error, FileNotFoundError)):
                    self.evaluate(run)

    def test_status_summary_tamper_or_path_escape_refused(self):
        run = self.make_run()
        st = read_json(run / "live_status.json", "test")
        st["sessions"][0]["active_duration_s"] = 9999
        (run / "live_status.json").write_text(json.dumps(st), encoding="utf-8")
        self.refused("collector_seal_mismatch", self.evaluate, run)
        run2 = self.make_run()
        m = read_json(run2 / "manifest.json", "test"); m["files"]["../escape"] = {"bytes": 1, "sha256": "a" * 64}
        (run2 / "manifest.json").write_text(json.dumps(m), encoding="utf-8")
        self.refused("collector_unsafe_path", self.evaluate, run2)


class PF05PF07Gate(Base):
    def adapter(self, mode="success"):
        return MockBootAdapter(allow_mock=True, mode=mode, expected_serial=SERIAL)

    def test_mock_guard_and_success_single_pinned_write(self):
        with self.assertRaises(E5Error): MockBootAdapter(mode="success")
        ad = self.adapter()
        got = self.fx.gate(ad)
        self.assertEqual(got["status"], "success", got)
        self.assertEqual((got["writes_dispatched"], got["max_writes"], got["retry_allowed"]), (1, 1, False))
        self.assertEqual(len(ad.writes), 1)
        self.assertEqual(ad.writes[0]["sha256"], sha256_file(self.fx.boot)[0])
        self.assertEqual(ad.writes[0]["serial"], SERIAL)
        self.assertTrue(got["pinned_handle_held_during_dispatch"])
        self.assertTrue(Path(got["state_file"]).is_file())

    def test_duplicate_runner_cannot_reopen_gate_or_retry(self):
        ad = self.adapter()
        self.fx.gate(ad)
        self.refused("gate_already_owned", self.fx.gate, ad)
        self.assertEqual(len(ad.writes), 1)

    def test_wrong_device_preflight_has_no_write(self):
        ad = self.adapter("wrong_device")
        got = self.fx.gate(ad)
        self.assertEqual(got["status"], "not_started")
        self.assertEqual(got["writes_dispatched"], 0)
        self.assertEqual(ad.writes, [])
        self.assertEqual(ad.preflights, [SERIAL])

    def test_write_known_fail_and_exception_never_retried(self):
        for mode, status in (("known_fail", "failed_known"), ("exception", "result_unknown"), ("forged_success", "result_unknown")):
            with self.subTest(mode=mode):
                ad = self.adapter(mode)
                got = self.fx.gate(ad, dirname="gate-" + mode)
                self.assertEqual(got["status"], status, got)
                self.assertEqual(len(ad.writes), 1)
                self.assertEqual(got["writes_dispatched"], 1)
                self.refused("gate_already_owned", self.fx.gate, ad, dirname="gate-" + mode)
                self.assertEqual(len(ad.writes), 1)

    def test_timeout_returns_result_unknown(self):
        ad = self.adapter("timeout")
        got = self.fx.gate(ad)
        self.assertEqual(got["status"], "result_unknown", got)
        self.assertEqual(len(ad.writes), 1)
        self.assertIn("timed out", got["detail"])

    def test_timeout_above_host_bound_or_bad_profile_refused_before_write(self):
        ad = self.adapter()
        probe = pi.FakeProcessProbe(); actor = actor_for(probe, 111, "e5-runner", NONCE_SESSION)
        common = dict(gate_dir=self.fx.root / "gate-901", adapter=ad, actor=actor, actor_probe=probe,
                      session_nonce=NONCE_SESSION, now=self.fx.now, timeout_s=900.001)
        self.refused("gate_timeout", gate.run_experiment_gate, authorization=self.fx.auth_doc,
                     auth_sha256=canonical_sha256(self.fx.auth_doc), profile_path=self.fx.profile,
                     toolkit_path=self.fx.toolkit, boot_path=self.fx.boot, vmlinux_path=self.fx.vmlinux, **common)
        self.assertEqual(ad.writes, [])

    def test_wrong_hash_or_size_refused_before_gate_exists(self):
        ad = self.adapter()
        self.fx.boot.write_bytes(self.fx.boot.read_bytes() + b"X")
        self.refused("candidate_boot_mismatch", self.fx.gate, ad)
        self.assertFalse((self.fx.root / "gate").exists())
        self.assertEqual(ad.writes, [])

    def test_actor_pid_reuse_before_gate_refused(self):
        ad = self.adapter(); probe = pi.FakeProcessProbe(); actor = actor_for(probe, 111, "e5-runner", NONCE_SESSION)
        probe.add(111, creation_utc="2026-12-25T23:00:00.000Z", image_path="C:/mock/python.exe", command_line=actor["command_line"])
        self.refused("actor_process_mismatch", self.fx.gate, ad, probe=probe, actor=actor)
        self.assertEqual(ad.writes, [])

    def test_recovery_independent_stock_grant_survives_experiment_refusal(self):
        self.fx.gate(self.adapter("wrong_device"), dirname="experiment-refused")
        rec_ad = self.adapter()
        got = self.fx.gate(rec_ad, mode="recovery", dirname="independent-recovery-gate")
        self.assertEqual(got["status"], "success", got)
        self.assertEqual(got["mode"], "recovery")
        self.assertEqual(rec_ad.writes[0]["sha256"], sha256_file(self.fx.stock)[0])
        self.assertNotEqual(rec_ad.writes[0]["sha256"], sha256_file(self.fx.boot)[0])

    def test_recovery_wrong_stock_and_authorization_separation(self):
        ad = self.adapter()
        self.fx.stock.write_bytes(self.fx.stock.read_bytes() + b"x")
        self.refused("recovery_stock_mismatch", self.fx.gate, ad, mode="recovery")
        self.assertEqual(ad.writes, [])
        self.refused("recovery_auth_schema", model.verify_recovery_authorization, self.fx.auth_doc,
                     expected_sha256=canonical_sha256(self.fx.auth_doc), toolkit_sha256=canonical_sha256(self.fx.tkdoc), now=self.fx.now)


class PF08Toolkit(Base):
    def test_explicit_builder_hashes_actual_files_and_verifies_capabilities(self):
        verified = toolkit.verify_toolkit_file(self.fx.toolkit)
        self.assertEqual(verified["manifest_sha256"], canonical_sha256(self.fx.tkdoc))
        for name in ("collector", "dashboard", "capture_runner"):
            comp = verified["components"][name]
            self.assertEqual(comp["sha256"], sha256_file(Path(comp["path"]))[0])
        self.assertNotIn("begonia-usbdiag-collector", json.dumps(toolkit.MIN_VERSIONS))

    def test_hash_drift_and_stale_version_refused(self):
        p = self.fx.tools / "dashboard.py"; original = p.read_text()
        p.write_text(original + "# changed\n")
        self.refused("toolkit_hash_drift", toolkit.verify_toolkit_file, self.fx.toolkit)
        p.write_text(original)
        old = toolkit.build_toolkit(created_utc=STAMP, collector=self.fx.tools / "collector.py", dashboard=self.fx.tools / "dashboard.py",
                                    capture_runner=self.fx.tools / "capture.mjs", support=[self.fx.tools / "support.py"], binaries={"node": self.fx.tools / "node.exe"})
        old["components"]["collector"]["version"] = "1.4.0"
        self.refused("toolkit_version_too_old", toolkit.verify_toolkit_doc, old)

    def test_missing_required_capability_and_injected_digest_rejected(self):
        doc = json.loads(json.dumps(self.fx.tkdoc)); doc["components"]["collector"]["capabilities"].remove("detail_freshness")
        self.refused("toolkit_capability_missing", toolkit.verify_toolkit_doc, doc)
        doc = json.loads(json.dumps(self.fx.tkdoc)); doc["components"]["collector"]["sha256"] = "f" * 64
        self.refused("toolkit_hash_drift", toolkit.verify_toolkit_doc, doc)


class CLIAndSafety(unittest.TestCase):
    def test_dry_run_and_default_live_guard_are_inert(self):
        from e5_experiment import cli
        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf): self.assertEqual(cli.main(["dry-run"]), 0)
        out = json.loads(buf.getvalue()); self.assertEqual((out["writes"], out["device_commands"]), (0, 0))
        buf = io.StringIO()
        old = os.environ.pop("E5_LIVE_OPERATOR_CONFIRM", None)
        try:
            with contextlib.redirect_stdout(buf): self.assertEqual(cli.main(["gate"]), 2)
        finally:
            if old is not None: os.environ["E5_LIVE_OPERATOR_CONFIRM"] = old
        self.assertEqual(json.loads(buf.getvalue())["code"], "live_gate_requires_explicit_flag")


class WindowsSubprocessMocks(Base):
    """Real Windows child processes, but only the explicit inert Python mock worker."""

    def make(self, mode="success", journal="journal"):
        return SubprocessMockAdapter(allow_mock=True, journal_dir=self.fx.root / journal, mode=mode)

    def events(self, adapter):
        path = adapter.journal_dir / "mock-write-processes.jsonl"
        return [] if not path.exists() else [json.loads(line) for line in path.read_text(encoding="ascii").splitlines()]

    def test_explicit_guard_required_and_no_live_route(self):
        with self.assertRaises(E5Error) as ctx:
            SubprocessMockAdapter(allow_mock=False, journal_dir=self.fx.root / "x")
        self.assertEqual(ctx.exception.code, "mock_subprocess_guard")
        with self.assertRaises(E5Error):
            SubprocessMockAdapter(allow_mock=True, journal_dir=self.fx.root / "x", mode="fastboot")

    def test_real_child_success_observes_same_pinned_bytes_and_exits(self):
        adapter = self.make()
        got = self.fx.gate(adapter)
        self.assertEqual((got["status"], got["writes_dispatched"], got["max_writes"], got["retry_allowed"]),
                         ("success", 1, 1, False))
        self.assertTrue(Path(got["state_file"]).is_file())
        events = self.events(adapter)
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["serial"], SERIAL)
        self.assertEqual(sorted(x["action"] for x in adapter.spawns), ["product", "write"])
        state = read_json(Path(got["state_file"]))
        self.assertEqual(state["writes_dispatched"], 1)
        self.assertEqual((state["phase"], state["status"]), ("returned", "success"))
        self.assertTrue(Path(state["pinned_path"]).read_bytes().startswith(b"E5-MOCK-CANDIDATE"))

    def test_timeout_kills_only_owned_mock_child_then_unknown_and_no_retry(self):
        # Exercise actual communicate(timeout), proc.kill(), and durable result state.
        adapter = self.make("timeout")
        # Keep enough margin for cold Python startup but stay far below the helper's 60s sleep.
        got = self.fx.gate(adapter, timeout_s=1.2)
        self.assertEqual(got["status"], "result_unknown")
        self.assertIn("bounded wait", got["detail"])
        self.assertEqual((got["writes_dispatched"], got["retry_allowed"]), (1, False))
        events = self.events(adapter)
        self.assertEqual(len(events), 1)
        if os.name == "nt":
            with self.assertRaises(E5Error) as ctx:
                pi.WindowsProcessProbe().inspect(events[0]["pid"])
            self.assertEqual(ctx.exception.code, "process_missing")
        state = read_json(Path(got["state_file"]))
        self.assertEqual((state["phase"], state["status"]), ("returned", "result_unknown"))
        self.assertTrue(any(r["timed_out"] for r in adapter.spawns if r["action"] == "write"))
        # A second invocation, even with a would-succeed adapter, cannot enter the owned gate.
        second = self.make("success", "journal-second")
        self.refused("gate_already_owned", self.fx.gate, second)
        self.assertEqual(self.events(adapter), events)
        self.assertEqual(self.events(second), [])

    def test_non_success_results_each_dispatch_exactly_once(self):
        cases = {"known_fail": "failed_known", "exception": "result_unknown", "forged_success": "result_unknown",
                 "tamper": "result_unknown"}
        for mode, expected in cases.items():
            with self.subTest(mode=mode):
                adapter = self.make(mode, f"journal-{mode}")
                got = self.fx.gate(adapter, dirname=f"gate-{mode}")
                self.assertEqual((got["status"], got["writes_dispatched"], got["max_writes"], got["retry_allowed"]),
                                 (expected, 1, 1, False))
                self.assertEqual(len(self.events(adapter)), 1)
                self.assertEqual(read_json(Path(got["state_file"]))["writes_dispatched"], 1)

    def test_wrong_product_preflight_refused_without_write_spawn(self):
        adapter = self.make("wrong_device", "journal-wrong")
        got = self.fx.gate(adapter)
        self.assertEqual((got["status"], got["writes_dispatched"]), ("not_started", 0))
        self.assertEqual(self.events(adapter), [])
        self.assertEqual([x["action"] for x in adapter.spawns], ["product"])

    def test_windows_pinned_handle_blocks_overwrite_during_real_child_run(self):
        if os.name != "nt":
            self.skipTest("Windows read-handle share-mode contract")
        observed = []
        parent = self

        class ContentionProbe(SubprocessMockAdapter):
            def write_boot(self, pinned, *, serial, timeout_s):
                try:
                    Path(pinned.path).write_bytes(b"OVERWRITE-ATTEMPT-MUST-NOT-LAND")
                    observed.append("write-succeeded")
                except PermissionError:
                    observed.append("blocked-by-share-denial")
                return super().write_boot(pinned, serial=serial, timeout_s=timeout_s)

        adapter = ContentionProbe(allow_mock=True, journal_dir=self.fx.root / "contend")
        got = self.fx.gate(adapter)
        self.assertEqual(got["status"], "success")
        self.assertEqual(observed, ["blocked-by-share-denial"])
        self.assertEqual(len(parent.events(adapter)), 1)

    def test_recovery_uses_own_stock_while_collector_dashboard_are_absent(self):
        # No dashboard/collector process is created or required by this recovery mock run.
        adapter = self.make("success", "journal-recovery")
        got = self.fx.gate(adapter, mode="recovery", dirname="recovery-gate")
        self.assertEqual((got["mode"], got["status"], got["writes_dispatched"]), ("recovery", "success", 1))
        self.assertEqual(len(self.events(adapter)), 1)
        state = read_json(Path(got["state_file"]))
        self.assertEqual(state["mode"], "recovery")
        self.assertTrue(Path(state["pinned_path"]).read_bytes().startswith(b"E5-MOCK-STOCK"))


@unittest.skipUnless(os.name == "nt", "real Windows process identity boundary")
class WindowsWatcherProcesses(unittest.TestCase):
    """Runs only inert helper owners and the mock-only watcher exit; no production watcher/live gate."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="e5-win-watch-mock-")
        self.root = Path(self.tmp.name)
        self.procs = []
        self.tools = Path(__file__).resolve().parents[1]
        self.probe = pi.default_probe()
        self.nonce = secrets.token_hex(32)

    def tearDown(self):
        for proc in self.procs:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
        self.tmp.cleanup()

    def owner(self):
        code = "import time; time.sleep(120)"
        proc = subprocess.Popen([sys.executable, "-B", "-c", code, "--mock-owner-only", self.nonce],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(proc)
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            try:
                snap = self.probe.inspect(proc.pid)
                if snap.alive and self.nonce in snap.command_line:
                    actor = pi.make_actor(snap, role="e5-runner", session_nonce=self.nonce)
                    directory, doc = watcher.create_session_dir(
                        self.root / "sessions", session_nonce=self.nonce, owner_actor=actor,
                        created_utc="2026-12-26T00:00:00.000Z", auth_sha256=hashlib.sha256(b"mock-auth").hexdigest(),
                        toolkit_sha256=hashlib.sha256(b"mock-toolkit").hexdigest())
                    return proc, actor, directory, doc
            except (E5Error, OSError):
                pass
            time.sleep(0.15)
        self.fail("mock owner did not expose a readable real Windows identity")

    def mock_watcher(self, directory, doc, window_s):
        env = os.environ.copy()
        env["PYTHONPATH"] = str(self.tools) + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
        env["E5_MOCK_WATCHER_ONLY"] = "1"
        argv = [sys.executable, "-B", "-m", "e5_experiment.mock_watcher_process", "--mock-watcher-only",
                "--session-dir", str(directory), "--session-sha256", canonical_sha256(doc),
                "--session-nonce", doc["session_nonce"], "--window-s", str(window_s)]
        proc = subprocess.Popen(argv, cwd=self.tools, env=env, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.procs.append(proc)
        return proc

    def wait_for(self, predicate, seconds=60):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            value = predicate()
            if value:
                return value
            time.sleep(0.04)
        self.fail("timed out waiting for real mock-only helper state")

    def status(self, proc, directory):
        path = directory / f"mock.watcher.status.{proc.pid}.json"
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def events(self, directory):
        path = directory / "watcher.events.jsonl"
        if not path.is_file():
            return []
        return [json.loads(line) for line in path.read_text(encoding="ascii").splitlines()]

    def test_real_windows_identity_and_dead_owner_verification(self):
        proc, actor, directory, doc = self.owner()
        verified = pi.verify_actor(actor, probe=self.probe, expected_role="e5-runner",
                                   expected_nonce=self.nonce, nonce_in_command_line=True)
        self.assertTrue(verified["verified"])
        proc.terminate(); proc.wait(timeout=5)
        with self.assertRaises(E5Error):
            pi.verify_actor(actor, probe=self.probe, expected_role="e5-runner", expected_nonce=self.nonce,
                            nonce_in_command_line=True, require_alive=True)

    def test_real_windows_singleton_live_arming_recovery_and_exit_cleanup(self):
        owner, actor, directory, doc = self.owner()
        window = 1.2
        first = self.mock_watcher(directory, doc, window)
        second = self.mock_watcher(directory, doc, window)
        # Exactly one OS process must own the session; the contender exits without touching it.
        loser = self.wait_for(lambda: next((p for p in (first, second) if p.poll() is not None), None), 60)
        winner = second if loser is first else first
        self.assertEqual(loser.returncode, 3, loser.communicate(timeout=2))
        self.assertIn("watcher_already_running", self.status(loser, directory).get("refused", ""))
        lock = read_json(directory / "watcher.owner.lock", "test")
        self.assertEqual(lock["actor"]["pid"], winner.pid)
        self.wait_for(lambda: (self.status(winner, directory) or {}).get("state") == "idle")
        request = watcher.build_arm_request(doc, actor, request_id=hashlib.sha256(b"real-mock-arm").hexdigest(),
                                            requested_utc="2026-12-26T00:00:01.000Z")
        watcher.write_arm_request_once(directory, request)
        def armed_token():
            if winner.poll() is not None:
                out, err = winner.communicate()
                self.fail(f"mock watcher exited before arming rc={winner.returncode} out={out!r} err={err!r} "
                          f"status={self.status(winner, directory)} events={self.events(directory)}")
            path = directory / "watcher.armed.owner.lock"
            return read_json(path, "test") if path.is_file() else None
        token = self.wait_for(armed_token)
        self.assertEqual(token["actor"]["pid"], winner.pid)
        self.assertAlmostEqual(token["deadline_mono_s"] - token["accepted_mono_s"], window, places=6)
        self.assertGreater(token["accepted_mono_s"], 0)
        # The owner can disappear after acceptance; the independent mock recovery still runs once.
        owner.terminate(); owner.wait(timeout=5)
        (directory / "mock.device_due.json").write_text('{"mock": true}\n', encoding="utf-8")
        out, err = winner.communicate(timeout=75)
        self.assertEqual(winner.returncode, 0, (out, err))
        final = self.status(winner, directory)
        self.assertEqual((final["state"], final["recovery_calls"]), ("recovery_called", 1))
        self.assertTrue((directory / "mock.recovery-called.json").is_file())
        events = self.events(directory)
        self.assertEqual([e["event"] for e in events if e["event"].startswith("recovery_")],
                         ["recovery_triggered", "recovery_returned"])
        self.assertFalse((directory / "watcher.armed.owner.lock").exists())
        self.assertFalse((directory / "watcher.owner.lock").exists())

    def test_real_windows_monotonic_arm_deadline_ignores_old_request_time(self):
        owner, actor, directory, doc = self.owner()
        window = 0.75
        child = self.mock_watcher(directory, doc, window)
        self.wait_for(lambda: (self.status(child, directory) or {}).get("state") == "idle", 60)
        # Deliberately old wall timestamp: it cannot shorten or extend the monotonic window.
        request = watcher.build_arm_request(doc, actor, request_id=hashlib.sha256(b"timer-mock").hexdigest(),
                                            requested_utc="2020-01-01T00:00:00.000Z")
        watcher.write_arm_request_once(directory, request)
        def armed_token():
            if child.poll() is not None:
                out, err = child.communicate()
                self.fail(f"mock watcher exited before expiry rc={child.returncode} out={out!r} err={err!r} "
                          f"status={self.status(child, directory)} events={self.events(directory)}")
            path = directory / "watcher.armed.owner.lock"
            return read_json(path, "test") if path.is_file() else None
        token = self.wait_for(armed_token)
        before_exit = time.monotonic()
        out, err = child.communicate(timeout=75)
        exit_after = time.monotonic() - before_exit
        self.assertEqual(child.returncode, 0, (out, err))
        events = self.events(directory)
        accepted = next(e for e in events if e["event"] == "arm_accepted")
        expired = next(e for e in events if e["event"] == "arm_expired")
        self.assertAlmostEqual(expired["elapsed_s"], window, delta=0.25)
        self.assertGreaterEqual(expired["elapsed_s"], window)
        self.assertEqual(self.status(child, directory)["state"], "expired")
        self.assertLessEqual(exit_after, window + 3.0)
        self.assertAlmostEqual(token["deadline_mono_s"] - accepted["accepted_mono_s"], window, places=6)
        self.assertFalse((directory / "watcher.armed.owner.lock").exists())
        self.assertFalse((directory / "mock.recovery-called.json").exists())


class P331CollectorAndAdapterHardening(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="e5-hardening-mock-")
        self.root = Path(self.tmp.name)
        self.fx = OfflineFixture(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def reseal(self, run):
        manifest_path = run / "manifest.json"
        manifest = read_json(manifest_path, "test")
        for rel in list(manifest["files"]):
            p = run / rel
            manifest["files"][rel] = {"bytes": p.stat().st_size, "sha256": sha256_file(p)[0]}
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    def mutate_sealed_json(self, run, filename, mutator):
        path = run / filename
        doc = read_json(path, "test")
        mutator(doc)
        path.write_text(json.dumps(doc), encoding="utf-8")
        self.reseal(run)
        with self.assertRaises(E5Error):
            ce.evaluate_collector_run(
                run_dir=run, binding=self.make_binding(run), binding_sha256=canonical_sha256(self.make_binding(run)),
                now_utc=self.fx.now, probe=self.make_probe())

    def make_probe(self):
        probe = pi.FakeProcessProbe()
        actor_for(probe, 310, "collector", hashlib.sha256(b"run-nonce").hexdigest())
        return probe

    def make_binding(self, run):
        probe = self.make_probe()
        col = pi.make_actor(probe.inspect(310), role="collector", session_nonce=hashlib.sha256(b"run-nonce").hexdigest())
        return ce.build_run_binding(run_nonce=hashlib.sha256(b"run-nonce").hexdigest(), target_serial=SERIAL,
                                    collector_out_dir=run, authorization_sha256=canonical_sha256(self.fx.auth_doc),
                                    collector_sha256=sha256_file(self.fx.tools / "collector.py")[0],
                                    collector_actor=col, launched_utc="2026-12-25T23:59:59.000Z")

    def run_positive(self):
        # Reuse the original synthetic Collector test fixture; no production Collector is launched.
        from test_e5_experiment import PF03PF04CollectorEvidence
        helper = PF03PF04CollectorEvidence("test_complete_requires_verified_session_hello_active_and_both_clocks")
        helper.fx = self.fx
        helper.fx.now = "2026-12-26T00:10:00.000Z"
        run = helper.make_run()
        self.assertEqual(helper.evaluate(run)["classification"], "complete")
        return run

    def test_status_and_latest_telemetry_cross_binding(self):
        run = self.run_positive()
        for filename, mutations in (
            ("live_status.json", [lambda d: d.__setitem__("out_dir", str(run / "elsewhere")),
                                  lambda d: d.__setitem__("started_utc", "2026-12-25T23:59:00.000Z"),
                                  lambda d: d.__setitem__("updated_utc", "2026-12-25T23:59:58.000Z")]),
            ("latest_telemetry.json", [lambda d: d.__setitem__("out_dir", str(run / "elsewhere")),
                                       lambda d: d.__setitem__("session", 99),
                                       lambda d: d.__setitem__("updated_utc", "not-a-time")]),
        ):
            original = (run / filename).read_bytes()
            for mutate in mutations:
                (run / filename).write_bytes(original)
                self.mutate_sealed_json(run, filename, mutate)
            (run / filename).write_bytes(original)
        self.reseal(run)
        # Original restored complete report remains positive (mutations did not contaminate it).
        self.assertEqual(ce.evaluate_collector_run(
            run_dir=run, binding=self.make_binding(run), binding_sha256=canonical_sha256(self.make_binding(run)),
            now_utc=self.fx.now, probe=self.make_probe())["classification"], "complete")

    def test_legacy_caps_cannot_satisfy_v16_contract(self):
        run = self.run_positive()
        manifest_path = run / "manifest.json"
        manifest = read_json(manifest_path, "test")
        for cap in ("detail_freshness", "periodic_detail_samples"):
            manifest["collector_capabilities"].remove(cap)
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(E5Error) as caught:
            ce.evaluate_collector_run(
                run_dir=run, binding=self.make_binding(run), binding_sha256=canonical_sha256(self.make_binding(run)),
                now_utc=self.fx.now, probe=self.make_probe())
        self.assertEqual(caught.exception.code, "collector_capabilities")
        self.assertIn("detail_freshness", str(caught.exception))

    def test_live_adapter_rejects_unpinned_or_unverified_inputs_without_spawning(self):
        from e5_experiment.live_adapter import FastbootBootAdapter

        def never_spawn(*args, **kwargs):
            self.fail("hardware process boundary would have been reached")

        sha = hashlib.sha256(b"mock-reviewed-executable").hexdigest()
        with self.assertRaises(E5Error):
            FastbootBootAdapter(Path("relative/fastboot.exe"), sha, "mock-reviewed")
        with self.assertRaises(E5Error):
            FastbootBootAdapter(self.fx.root / "mock_fastboot.exe", "not-a-sha", "mock-reviewed")
        with self.assertRaises(E5Error):
            FastbootBootAdapter(self.fx.root / "mock_fastboot.exe", sha, "")
        adapter = FastbootBootAdapter(self.fx.root / "mock_fastboot.exe", sha, "mock-reviewed")
        adapter._run = never_spawn
        with self.assertRaises(E5Error) as caught:
            adapter.write_boot(str(self.fx.boot), serial=SERIAL, timeout_s=1)
        self.assertEqual(caught.exception.code, "fastboot_unverified_image")
        digest, size = sha256_file(self.fx.boot)
        pin = gate.PinnedImage(self.fx.boot, self.root / "mock-pinned", digest, size)
        pin.close()
        with self.assertRaises(E5Error):
            adapter.write_boot(pin, serial=SERIAL, timeout_s=1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
