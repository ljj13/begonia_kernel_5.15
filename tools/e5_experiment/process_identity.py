"""PF06: observed OS process identity, kept separate from any hardware operation.

Windows uses kernel creation time/image query and CIM for the full command line.  POSIX uses
/proc.  A FakeProbe is supplied explicitly by offline tests; no process is signalled here.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Protocol

from .common import E5Error, format_utc, is_int, is_sha256, parse_utc, refuse, require, require_exact_keys, require_str

ACTOR_SCHEMA = "e5-process-identity/1"
ROLES = {"e5-runner", "collector", "capture-runner", "dashboard", "recovery-watcher"}


@dataclass(frozen=True)
class ProcessSnapshot:
    pid: int
    creation_utc: str
    image_path: str
    command_line: str
    alive: bool


class ProcessProbe(Protocol):
    def inspect(self, pid: int) -> ProcessSnapshot: ...


class FakeProcessProbe:
    """Offline-only registry. Changes are explicit test actions, never OS actions."""

    def __init__(self) -> None:
        self.processes: dict[int, ProcessSnapshot] = {}

    def add(self, pid: int, *, creation_utc: str, image_path: str, command_line: str, alive: bool = True) -> ProcessSnapshot:
        snap = ProcessSnapshot(pid, creation_utc, image_path, command_line, alive)
        self.processes[pid] = snap
        return snap

    def inspect(self, pid: int) -> ProcessSnapshot:
        require(is_int(pid) and pid > 0, "process_identity", "pid")
        try:
            return self.processes[pid]
        except KeyError:
            refuse("process_missing", f"mock pid {pid}")


def _norm_path(value: str) -> str:
    return os.path.normcase(os.path.normpath(value))


def make_actor(snapshot: ProcessSnapshot, *, role: str, session_nonce: str | None) -> dict:
    require(isinstance(snapshot, ProcessSnapshot), "process_identity", "snapshot")
    require(role in ROLES, "process_identity", f"unknown role {role!r}")
    require(is_int(snapshot.pid) and snapshot.pid > 0, "process_identity", "pid")
    parse_utc(snapshot.creation_utc, "process_identity", "creation_utc")
    require_str(snapshot.image_path, "process_identity", "image_path")
    require_str(snapshot.command_line, "process_identity", "command_line")
    require(snapshot.alive, "process_not_alive", str(snapshot.pid))
    require(session_nonce is None or is_sha256(session_nonce), "process_identity", "session_nonce")
    return {"schema": ACTOR_SCHEMA, "role": role, "pid": snapshot.pid,
            "creation_utc": snapshot.creation_utc, "image_path": snapshot.image_path,
            "command_line": snapshot.command_line, "session_nonce": session_nonce}


def inspect_actor(probe: ProcessProbe, pid: int, *, role: str, session_nonce: str | None) -> dict:
    return make_actor(probe.inspect(pid), role=role, session_nonce=session_nonce)


def verify_actor(actor: object, *, probe: ProcessProbe | None = None, expected_role: str | None = None,
                 expected_nonce: str | None = None, expected_image: str | None = None,
                 nonce_in_command_line: bool = False, require_alive: bool = True) -> dict:
    """Exact OS snapshot reconciliation. Never signals, terminates or deletes anything."""
    code = "actor_identity"
    require_exact_keys(actor, {"schema", "role", "pid", "creation_utc", "image_path", "command_line",
                               "session_nonce"}, code, "actor")
    require(actor["schema"] == ACTOR_SCHEMA and actor["role"] in ROLES, code, "schema/role")
    require(is_int(actor["pid"]) and actor["pid"] > 0, code, "pid")
    parse_utc(actor["creation_utc"], code, "creation_utc")
    require_str(actor["image_path"], code, "image_path")
    require_str(actor["command_line"], code, "command_line")
    require(actor["session_nonce"] is None or is_sha256(actor["session_nonce"]), code, "session_nonce")
    if expected_role is not None:
        require(actor["role"] == expected_role, "actor_wrong_role", f"need {expected_role}, got {actor['role']}")
    if expected_image is not None:
        require(_norm_path(actor["image_path"]) == _norm_path(expected_image), "actor_wrong_image", "")
    if expected_nonce is not None:
        require(is_sha256(expected_nonce) and actor["session_nonce"] == expected_nonce, "actor_wrong_nonce", "")
        if nonce_in_command_line:
            argv = actor["command_line"].split()
            require(expected_nonce in argv, "actor_nonce_not_in_command_line", "")
            require(argv.count(expected_nonce) == 1, "actor_duplicate_nonce_argument", "")
    if probe is None:
        probe = default_probe()
    try:
        actual = probe.inspect(actor["pid"])
    except E5Error as exc:
        if exc.code == "process_missing" and not require_alive:
            return {"verified": True, "currently_matches": False, "reason": "historical_actor_not_running"}
        raise
    matches = (actual.pid == actor["pid"] and format_utc(parse_utc(actual.creation_utc)) == actor["creation_utc"]
               and _norm_path(actual.image_path) == _norm_path(actor["image_path"])
               and actual.command_line == actor["command_line"] and actual.alive)
    require(matches, "actor_process_mismatch",
            f"pid {actor['pid']} creation/image/command line no longer matches the observed actor")
    return {"verified": True, "currently_matches": True}


class PosixProcessProbe:
    """Linux /proc backend. It is not used on Windows and never signals a process."""

    def inspect(self, pid: int) -> ProcessSnapshot:
        base = Path("/proc") / str(pid)
        try:
            raw = (base / "stat").read_text(encoding="ascii", errors="strict")
            right = raw.rindex(")")
            fields = raw[right + 2:].split()
            # fields[0] is state (3rd stat field); starttime is field 22 overall = index 19 here.
            state = fields[0]
            start_ticks = int(fields[19])
            hz = os.sysconf(os.sysconf_names["SC_CLK_TCK"])
            boot = None
            for line in Path("/proc/stat").read_text(encoding="ascii").splitlines():
                if line.startswith("btime "):
                    boot = int(line.split()[1])
            require(boot is not None, "process_probe_unavailable", "no btime")
            created = datetime.fromtimestamp(boot, tz=timezone.utc) + timedelta(seconds=start_ticks / hz)
            exe = os.readlink(base / "exe")
            args = (base / "cmdline").read_bytes()
            require(args.endswith(b"\0") and b"\0\0" not in args, "process_probe_unavailable", "cmdline layout")
            command_line = " ".join(args[:-1].decode("utf-8", errors="strict").split("\0"))
            if not command_line:
                command_line = exe
            return ProcessSnapshot(pid, format_utc(created), exe, command_line, state not in ("Z", "X"))
        except E5Error:
            raise
        except (OSError, ValueError, UnicodeError, IndexError) as exc:
            refuse("process_missing", f"pid {pid}: {exc}")


class WindowsProcessProbe:
    """ctypes Win32 query; command line is read from Win32_Process (not from the actor record)."""

    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259

    def __init__(self) -> None:
        if os.name != "nt":
            refuse("process_probe_unavailable", "WindowsProcessProbe requires Windows")
        import ctypes
        from ctypes import wintypes
        self.ctypes, self.wintypes = ctypes, wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k32.OpenProcess.restype = wintypes.HANDLE
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        k32.GetProcessTimes.restype = wintypes.BOOL
        k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k32.GetExitCodeProcess.restype = wintypes.BOOL
        k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                   ctypes.POINTER(wintypes.DWORD)]
        k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        self.k32 = k32

    def _command_line(self, pid: int) -> str:
        exe = shutil.which("powershell.exe") or shutil.which("pwsh.exe")
        require(exe is not None, "process_probe_unavailable", "no PowerShell for CIM query")
        script = f"(Get-CimInstance Win32_Process -Filter 'ProcessId = {int(pid)}').CommandLine"
        try:
            done = subprocess.run([exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                                  capture_output=True, timeout=8, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            refuse("process_probe_unavailable", f"CIM: {exc}")
        text = done.stdout.decode("utf-8", errors="replace").strip()
        require(done.returncode == 0 and bool(text) and "\r" not in text and "\n" not in text,
                "process_probe_unavailable", "empty/ambiguous command line from CIM")
        return text

    def inspect(self, pid: int) -> ProcessSnapshot:
        require(is_int(pid) and pid > 0, "process_missing", "pid")
        c, w = self.ctypes, self.wintypes
        handle = self.k32.OpenProcess(self.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            refuse("process_missing", f"pid {pid}: OpenProcess error {c.get_last_error()}")
        try:
            creation, exit_, kernel, user = w.FILETIME(), w.FILETIME(), w.FILETIME(), w.FILETIME()
            if not self.k32.GetProcessTimes(handle, c.byref(creation), c.byref(exit_), c.byref(kernel), c.byref(user)):
                refuse("process_missing", f"pid {pid}: GetProcessTimes error {c.get_last_error()}")
            size = w.DWORD(32768)
            buf = c.create_unicode_buffer(size.value)
            if not self.k32.QueryFullProcessImageNameW(handle, 0, buf, c.byref(size)):
                refuse("process_missing", f"pid {pid}: image query error {c.get_last_error()}")
            exit_code = w.DWORD()
            if not self.k32.GetExitCodeProcess(handle, c.byref(exit_code)):
                refuse("process_missing", f"pid {pid}: exit code error {c.get_last_error()}")
            ticks = (creation.dwHighDateTime << 32) | creation.dwLowDateTime
            epoch = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=ticks // 10)
            cmd = self._command_line(pid)
            return ProcessSnapshot(pid, format_utc(epoch), buf.value, cmd, exit_code.value == self.STILL_ACTIVE)
        finally:
            self.k32.CloseHandle(handle)


def default_probe() -> ProcessProbe:
    return WindowsProcessProbe() if os.name == "nt" else PosixProcessProbe()
