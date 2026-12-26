"""Explicitly selected offline subprocess adapter.  No hardware executable is accepted.

This exists to exercise the real gate/PinnedImage across an OS process boundary on Windows.
The only executable it can launch is ``sys.executable -I`` running the adjacent inert
``mock_subprocess_child.py``.  There is no PATH lookup, kwargs executable override, or live CLI
route to this class.  A timeout kills only the child handle created here and returns unknown.
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from .common import E5Error, is_num, refuse, require
from .gate import AdapterResult, PinnedImage

MOCK_CASES = frozenset({"success", "known_fail", "timeout", "timeout_after_response", "exception",
                        "forged_success", "tamper", "wrong_device"})


class SubprocessMockAdapter:
    def __init__(self, *, allow_mock: bool, journal_dir: Path, mode: str = "success",
                 expected_serial: str = "E5-MOCK-BEGONIA"):
        require(allow_mock is True and mode in MOCK_CASES, "mock_subprocess_guard",
                "test-only adapter needs explicit allow_mock=True and a known mock case")
        self.mode = mode
        self.expected_serial = expected_serial
        self.journal_dir = Path(journal_dir)
        self.journal_dir.mkdir(parents=True, exist_ok=True)
        self.child = Path(__file__).with_name("mock_subprocess_child.py")
        require(self.child.is_file(), "mock_subprocess_unavailable", "")
        self.spawns: list[dict] = []

    def _spawn(self, action: str, serial: str, image: Path, timeout_s: float, case: str | None = None) -> tuple[subprocess.CompletedProcess[bytes], Path]:
        require(is_num(timeout_s) and 0 < timeout_s <= 900.0, "mock_subprocess_timeout", "")
        tag = hashlib.sha256(os.urandom(16)).hexdigest()[:20]
        response = self.journal_dir / f"response-{tag}.json"
        events = self.journal_dir / "mock-write-processes.jsonl"
        # A minimal environment: no inherited live-tool or operator confirmation variables.
        env = {"E5_MOCK_SUBPROCESS_ONLY": "1", "PYTHONIOENCODING": "utf-8"}
        for key in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP"):
            if os.environ.get(key):
                env[key] = os.environ[key]
        argv = [sys.executable, "-B", "-I", str(self.child), "--mock-only", "--action", action,
                "--case", case or self.mode, "--serial", serial, "--image", str(image),
                "--response", str(response), "--events", str(events)]
        record = {"action": action, "child_pid": None, "timed_out": False}
        self.spawns.append(record)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        proc = subprocess.Popen(argv, shell=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env, creationflags=flags)
        record["child_pid"] = proc.pid
        try:
            out, err = proc.communicate(timeout=float(timeout_s))
        except subprocess.TimeoutExpired:
            record["timed_out"] = True
            # We own this Popen handle; never enumerate/kill by image name or PID from disk.
            proc.kill()
            try:
                proc.communicate(timeout=5.0)
            except subprocess.TimeoutExpired:
                record["kill_wait_timed_out"] = True
            return subprocess.CompletedProcess(argv, 124, b"", b"mock timeout"), response
        return subprocess.CompletedProcess(argv, proc.returncode, out, err), response

    def preflight(self, serial: str) -> None:
        require(serial == self.expected_serial, "mock_serial_mismatch", serial)
        done, _ = self._spawn("product", serial, self.journal_dir / "unused", 5.0,
                              "wrong_device" if self.mode == "wrong_device" else "success")
        # This parse mirrors a strict product question, not a substring search in arbitrary output.
        lines = done.stdout.decode("utf-8", errors="strict").lower().splitlines()
        require(done.returncode == 0 and lines[:2] == ["product: begonia", "finished. total time: 0.001s"],
                "mock_preflight_refused", "mock did not answer as exact begonia product")

    def write_boot(self, pinned, *, serial: str, timeout_s: float) -> AdapterResult:
        require(isinstance(pinned, PinnedImage), "mock_pin_type", "gate-owned PinnedImage required")
        require(serial == self.expected_serial, "mock_serial_mismatch", serial)
        require(pinned.reverify(), "pin_verification_failed", "")
        deadline = time.monotonic() + float(timeout_s)
        done, response = self._spawn("write", serial, pinned.path, timeout_s)
        if done.returncode == 124:
            return AdapterResult("result_unknown", "mock write helper exceeded the bounded wait", timed_out=True)
        if done.returncode != 0:
            raise RuntimeError(f"mock write process failed with exit {done.returncode}")
        try:
            reply = json.loads(response.read_text(encoding="ascii"))
            require(done.returncode == 0 and reply.get("schema") == "e5-mock-device-response/1",
                    "mock_response", "malformed")
            status = reply.get("status")
            require(status in ("success", "failed_known"), "mock_response", "unrecognized status")
            # The child reports what it actually read.  A successful label with wrong bytes is unknown.
            require(reply.get("serial") == serial and reply.get("observed_sha256") == pinned.sha256
                    and reply.get("observed_size") == pinned.size, "mock_response", "unexpected observed image")
            if timed_out_after(deadline):
                return AdapterResult("result_unknown", "mock response arrived after the bounded deadline", timed_out=True)
            return AdapterResult(status, "mock-only response; no hardware or real command involved")
        except (OSError, UnicodeError, ValueError, E5Error) as exc:
            return AdapterResult("result_unknown", f"mock response unusable: {type(exc).__name__}: {exc}")


def timed_out_after(deadline: float) -> bool:
    return time.monotonic() > deadline
