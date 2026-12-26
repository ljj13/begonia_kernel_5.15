"""PF05/PF09: durable single-use boot write with a pinned, locked image and fail-closed timeouts.

`MockHardwareAdapter` is deliberately absent from this module.  Importing or constructing a gate
never invokes a command.  The live runner supplies a bounded adapter; offline tests supply an
explicitly selected mock.  Every exception after dispatch is `result_unknown`; there is no retry.
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import stat
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Protocol

from .common import (E5Error, canonical_sha256, format_utc, is_num, is_sha256, parse_utc, read_json, refuse,
                     require, require_exact_keys, require_sha, require_str, sha256_file, write_json_exclusive, write_json_new)
from .process_identity import verify_actor
from .ledger import consume

GATE_SCHEMA = "e5-gate-state/1"
RESULT_SCHEMA = "e5-gate-result/1"
MAX_GATE_TIMEOUT_S = 900.0  # host command bound; device USB diagnostic policy remains 1800 s


@dataclass(frozen=True)
class AdapterResult:
    status: str                 # success | failed_known | result_unknown
    detail: str = ""
    timed_out: bool = False


class BootAdapter(Protocol):
    def preflight(self, serial: str) -> None: ...
    def write_boot(self, pinned: "PinnedImage", *, serial: str, timeout_s: float) -> AdapterResult: ...


class _WindowsReadHandle:
    """GENERIC_READ with FILE_SHARE_READ only: no writer or deleter can open this file."""

    GENERIC_READ = 0x80000000
    FILE_SHARE_READ = 0x00000001
    OPEN_EXISTING = 3
    FILE_ATTRIBUTE_NORMAL = 0x80
    FILE_BEGIN = 0
    INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

    def __init__(self, path: Path):
        from ctypes import wintypes
        self.w = wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.ReadFile.argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                 ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
        k32.ReadFile.restype = wintypes.BOOL
        k32.SetFilePointerEx.argtypes = [wintypes.HANDLE, wintypes.LARGE_INTEGER,
                                         ctypes.POINTER(wintypes.LARGE_INTEGER), wintypes.DWORD]
        k32.SetFilePointerEx.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        k32.CloseHandle.restype = wintypes.BOOL
        self.k32 = k32
        handle = k32.CreateFileW(str(path), self.GENERIC_READ, self.FILE_SHARE_READ, None, self.OPEN_EXISTING,
                                 self.FILE_ATTRIBUTE_NORMAL, None)
        if not handle or handle == self.INVALID_HANDLE_VALUE:
            refuse("image_handle_open", f"CreateFileW({path}) failed: {ctypes.get_last_error()}")
        self.handle = handle
        self.path = path
        self.closed = False

    def rewind(self) -> None:
        if not self.k32.SetFilePointerEx(self.handle, 0, None, self.FILE_BEGIN):
            refuse("image_handle_seek", f"error {ctypes.get_last_error()}")

    def read(self, size: int) -> bytes:
        buf = ctypes.create_string_buffer(size)
        got = self.w.DWORD()
        if not self.k32.ReadFile(self.handle, buf, size, ctypes.byref(got), None):
            refuse("image_handle_read", f"error {ctypes.get_last_error()}")
        return buf.raw[:got.value]

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            self.k32.CloseHandle(self.handle)


class _PosixReadHandle:
    def __init__(self, path: Path, *, exclusive_lock: bool = False):
        flags = os.O_RDONLY | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOFOLLOW", 0)
        self.fd = os.open(path, flags)
        info = os.fstat(self.fd)
        if not stat.S_ISREG(info.st_mode):
            os.close(self.fd)
            refuse("image_handle_open", f"not regular: {path}")
        self.closed = False
        try:
            import fcntl
            fcntl.flock(self.fd, fcntl.LOCK_EX if exclusive_lock else fcntl.LOCK_SH)
        except ImportError:
            pass

    def rewind(self) -> None:
        os.lseek(self.fd, 0, os.SEEK_SET)

    def read(self, size: int) -> bytes:
        return os.read(self.fd, size)

    def close(self) -> None:
        if not self.closed:
            self.closed = True
            os.close(self.fd)


class PinnedImage:
    """A verified copy inside our 0700 gate directory, held open through the adapter call.

    On Windows the source is first opened with FILE_SHARE_READ only, then the copied bytes are
    verified again through a similarly locked destination handle.  On POSIX the copy is the
    object of record: it is never the user's mutable original path.
    """

    def __init__(self, source: Path, pinned_dir: Path, expected_sha256: str, expected_size: int):
        require_sha(expected_sha256, "pin_request", "expected image sha")
        require(isinstance(expected_size, int) and expected_size > 0, "pin_request", "size")
        self.path = Path(pinned_dir) / "boot.img"
        self.sha256 = expected_sha256
        self.size = expected_size
        self._handle: Any = None
        self._closed = False
        pinned_dir = Path(pinned_dir)
        os.mkdir(pinned_dir, 0o700)
        require(os.lstat(pinned_dir).st_mode & 0o077 == 0 or os.name == "nt", "pin_directory_permissions", "")
        src = None
        dest_fd = None
        try:
            src = _WindowsReadHandle(Path(source)) if os.name == "nt" else _PosixReadHandle(Path(source))
            dest_fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
            h = hashlib.sha256()
            copied = 0
            with os.fdopen(dest_fd, "wb", closefd=True) as out:
                dest_fd = None
                while chunk := src.read(1024 * 1024):
                    copied += len(chunk)
                    require(copied <= expected_size, "pin_source_size_mismatch", "source grew while copying")
                    h.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            require(copied == expected_size and h.hexdigest() == expected_sha256, "pin_source_mismatch",
                    "source bytes/hash changed before copy")
            self._handle = _WindowsReadHandle(self.path) if os.name == "nt" else _PosixReadHandle(self.path, exclusive_lock=False)
            require(self.reverify(), "pin_verification_failed", "pinned handle bytes differ")
        except BaseException:
            if dest_fd is not None:
                os.close(dest_fd)
            if src is not None:
                src.close()
            if self._handle is not None:
                self._handle.close()
                self._handle = None
            raise
        finally:
            if src is not None:
                src.close()

    def reverify(self) -> bool:
        require(not self._closed and self._handle is not None, "pin_handle_closed", "")
        self._handle.rewind()
        h = hashlib.sha256()
        total = 0
        while chunk := self._handle.read(1024 * 1024):
            h.update(chunk)
            total += len(chunk)
        ok = total == self.size and h.hexdigest() == self.sha256
        require(ok, "pin_verification_failed", "pinned handle no longer matches exact size/SHA256")
        return True

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            if self._handle is not None:
                self._handle.close()


def _append_event(path: Path, event: dict) -> None:
    line = json.dumps(event, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii") + b"\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "ab") as stream:
        stream.write(line)
        stream.flush()
        os.fsync(stream.fileno())


def _atomic_state(path: Path, value: dict) -> None:
    """Durable replacement under our exclusive gate directory/lock (not a control-message inbox)."""
    raw = json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False).encode("ascii") + b"\n"
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(8).hex()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(tmp, path)
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass  # Windows has no directory fsync; file data was fsynced before atomic replace.


def _run_gate(*, gate_dir: Path, mode: str, serial: str, boot_path: Path, boot_sha256: str, boot_size: int,
              timeout_s: float, adapter: BootAdapter, actor: dict, actor_probe: Any, session_nonce: str,
              expected_role: str, now: str, authorization_pin: dict[str, str]) -> dict:
    require(mode in ("experiment", "recovery"), "gate_mode", mode)
    require(is_num(timeout_s) and 0 < timeout_s <= MAX_GATE_TIMEOUT_S, "gate_timeout", "bounded 0..1800 seconds")
    parsed_now = parse_utc(now, "gate_now")
    require_str(serial, "gate_serial")
    require_sha(boot_sha256, "gate_pin")
    require(isinstance(boot_size, int) and boot_size > 0, "gate_pin", "size")
    require_sha(session_nonce, "gate_session_nonce")
    # Current actor must still be the live process named in its verified identity.
    verify_actor(actor, probe=actor_probe, expected_role=expected_role, expected_nonce=session_nonce,
                 nonce_in_command_line=True, require_alive=True)
    gate_dir = Path(gate_dir)
    try:
        os.mkdir(gate_dir, 0o700)
    except FileExistsError:
        refuse("gate_already_owned", "gate directory already exists; never retry or steal ownership")
    lock_path = gate_dir / "gate.owner.lock"
    write_json_exclusive(lock_path, {"schema": "e5-gate-owner/1", "mode": mode, "session_nonce": session_nonce,
                                     "actor": actor, "created_utc": now, "gate_dir": str(gate_dir.resolve())})
    state: dict[str, Any] = {
        "schema": GATE_SCHEMA, "mode": mode, "experiment_id": "E5", "product": "begonia", "partition": "boot",
        "gate_dir": str(gate_dir.resolve()),
        "serial": serial, "session_nonce": session_nonce, "actor": actor, "created_utc": now,
        "adapter": type(adapter).__name__, "boot_sha256": boot_sha256, "boot_size": boot_size,
        "timeout_s": float(timeout_s), "authorization": authorization_pin, "phase": "initializing",
        "writes_dispatched": 0, "max_writes": 1, "retry_allowed": False, "status": "not_started",
    }
    events = gate_dir / "transitions.jsonl"

    def transition(phase: str, status: str | None = None, detail: str = "") -> None:
        state["phase"] = phase
        if status is not None:
            state["status"] = status
        state["detail"] = detail
        _atomic_state(gate_dir / "state.json", state)
        _append_event(events, {"utc": state.get("updated_utc", now), "phase": phase, "status": state["status"],
                               "detail": detail, "writes_dispatched": state["writes_dispatched"]})

    transition("owned")
    pinned = None
    started_mono = time.monotonic()
    try:
        pinned = PinnedImage(Path(boot_path), gate_dir / "pinned", boot_sha256, boot_size)
        state["pinned_path"] = str(pinned.path)
        state["pinned_handle_class"] = type(pinned._handle).__name__
        transition("verified_pinned")
        try:
            adapter.preflight(serial)
        except BaseException as exc:
            transition("preflight_refused", "not_started", f"{type(exc).__name__}: {exc}")
            return _finish(state, mode, pinned, detail=state["detail"])
        pinned.reverify()
        # The intent record is durable before the first and only possible hardware write.
        if hasattr(adapter, 'before_intent'):
            adapter.before_intent()
        state['ledger'] = str(consume(mode, authorization_pin, state))
        state["writes_dispatched"] = 1
        state["dispatch_started_utc"] = format_utc(parse_utc(now))
        state["dispatch_started_mono_s"] = started_mono
        transition("dispatching", "result_unknown", "write may have reached hardware; never retry")
        try:
            result = adapter.write_boot(pinned, serial=serial, timeout_s=float(timeout_s))
            require(isinstance(result, AdapterResult) and result.status in ("success", "failed_known", "result_unknown"),
                    "adapter_protocol", "unexpected adapter result")
            status = "result_unknown" if result.timed_out else result.status
            detail = result.detail
        except BaseException as exc:
            status = "result_unknown"
            detail = f"adapter raised after dispatch: {type(exc).__name__}: {exc}"
        state["adapter_status"] = status
        state["updated_utc"] = format_utc(parse_utc(now))
        try:
            pinned.reverify()
        except E5Error as exc:
            status = "result_unknown"
            detail = f"post-dispatch image handle verification failed: {exc}"
        transition("returned", status, detail)
        return _finish(state, mode, pinned, detail=detail)
    except BaseException as exc:
        # Before dispatch this is not_started.  After the durable intent it is never downgraded.
        if state["writes_dispatched"] == 0:
            try:
                transition("refused_before_dispatch", "not_started", f"{type(exc).__name__}: {exc}")
            except BaseException:
                pass
        else:
            state["status"] = "result_unknown"
            state["detail"] = f"gate raised after dispatch: {type(exc).__name__}: {exc}"
            try:
                transition("failed_closed", "result_unknown", state["detail"])
            except BaseException:
                pass
        if isinstance(exc, E5Error) and state["writes_dispatched"] == 0:
            raise
        return _finish(state, mode, pinned, detail=state.get("detail", str(exc)))
    finally:
        if pinned is not None:
            pinned.close()


def _finish(state: dict, mode: str, pinned: PinnedImage | None, *, detail: str) -> dict:
    return {"schema": RESULT_SCHEMA, "mode": mode, "status": state["status"], "detail": detail,
            "writes_dispatched": state["writes_dispatched"], "max_writes": 1, "retry_allowed": False,
            "timeout_s": state["timeout_s"], "boot_sha256": state["boot_sha256"], "boot_size": state["boot_size"],
            "pinned_handle_held_during_dispatch": pinned is not None and state["writes_dispatched"] == 1,
            "session_nonce": state["session_nonce"], "serial": state["serial"],
            "state_file": str(Path(state["gate_dir"]) / "state.json")}


def run_experiment_gate(*, gate_dir: Path, authorization: dict, auth_sha256: str, profile_path: Path,
                        toolkit_path: Path, boot_path: Path, vmlinux_path: Path | None,
                        adapter: BootAdapter, actor: dict, actor_probe: Any, session_nonce: str,
                        now: str, timeout_s: float) -> dict:
    from .model import (verify_authorization, verify_authorized_candidate, verify_candidate, verify_profile_file)
    from .toolkit import verify_toolkit_file
    verify_authorization(authorization, expected_sha256=auth_sha256, now=now)
    profile, profile_sha = verify_profile_file(Path(profile_path))
    toolkit = verify_toolkit_file(Path(toolkit_path))
    verify_authorized_candidate(authorization, profile, toolkit, now=now)
    candidate = verify_candidate(profile, boot_path=Path(boot_path), vmlinux_path=vmlinux_path,
                                 expected_sha256=authorization["candidate"]["boot_sha256"])
    return _run_gate(gate_dir=gate_dir, mode="experiment", serial=authorization["target"]["serial"],
                     boot_path=Path(boot_path), boot_sha256=candidate["boot_sha256"],
                     boot_size=authorization["candidate"]["boot_size"], timeout_s=timeout_s, adapter=adapter,
                     actor=actor, actor_probe=actor_probe, session_nonce=session_nonce, expected_role="e5-runner",
                     now=now, authorization_pin={"kind": "authorization", "sha256": auth_sha256,
                                                  "nonce": authorization['authorization_nonce'], "profile_sha256": profile_sha,
                                                 "toolkit_manifest_sha256": toolkit["manifest_sha256"]})


def run_recovery_gate(*, gate_dir: Path, authorization: dict, auth_sha256: str, toolkit_path: Path,
                      stock_path: Path, adapter: BootAdapter, actor: dict, actor_probe: Any,
                      session_nonce: str, now: str, timeout_s: float) -> dict:
    from .model import verify_recovery_authorization
    from .toolkit import verify_recovery_toolkit_file
    toolkit = verify_recovery_toolkit_file(Path(toolkit_path))
    verify_recovery_authorization(authorization, expected_sha256=auth_sha256,
                                  toolkit_sha256=toolkit["manifest_sha256"], now=now)
    stock = authorization["stock"]
    actual, size = sha256_file(Path(stock_path))
    require(actual == stock["sha256"] and size == stock["bytes"], "recovery_stock_mismatch", "")
    return _run_gate(gate_dir=gate_dir, mode="recovery", serial=authorization["target"]["serial"],
                     boot_path=Path(stock_path), boot_sha256=actual, boot_size=size, timeout_s=timeout_s,
                     adapter=adapter, actor=actor, actor_probe=actor_probe, session_nonce=session_nonce,
                     expected_role="recovery-watcher", now=now,
                      authorization_pin={"kind": "recovery-authorization", "sha256": auth_sha256,
                                         "nonce": authorization['authorization_nonce'],
                                         "toolkit_manifest_sha256": toolkit["manifest_sha256"]})
