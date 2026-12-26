"""PF02/PF06/PF09: session-scoped ownership and a single, explicitly armed recovery watcher.

The only process allowed to remove a watcher token is the exact watcher that created it.  A
plain file, old PID, mtime or wall clock can never arm/control it.  Elapsed time is monotonic and
starts at the moment the verified arm request is accepted.  This module never starts a process.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .common import (E5Error, canonical_sha256, format_utc, is_num, is_sha256, now_utc, parse_utc, read_json,
                     refuse, require, require_exact_keys, require_sha, require_str, write_json_exclusive, write_json_new)
from .process_identity import verify_actor

SESSION_SCHEMA = "e5-session/1"
ARM_SCHEMA = "e5-arm-request/1"
WATCHER_LOCK_SCHEMA = "e5-watcher-owner-lock/1"
ARMED_SCHEMA = "e5-watcher-armed-token/1"


def create_session_dir(root: Path, *, session_nonce: str, owner_actor: dict, created_utc: str,
                       auth_sha256: str, toolkit_sha256: str, run_binding_sha256: str | None = None) -> tuple[Path, dict]:
    """Atomic exclusive session directory.  `owner_actor` is the live E5 runner process."""
    require_sha(session_nonce, "session_schema")
    require_sha(auth_sha256, "session_schema")
    require_sha(toolkit_sha256, "session_schema")
    parse_utc(created_utc, "session_schema")
    require(owner_actor.get("role") == "e5-runner" and owner_actor.get("session_nonce") == session_nonce,
            "session_owner_identity", "")
    root = Path(root)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = root / f"session_{session_nonce[:24]}"
    try:
        os.mkdir(directory, 0o700)
    except FileExistsError:
        refuse("session_already_exists", "never reuse a session directory")
    doc = {"schema": SESSION_SCHEMA, "experiment_id": "E5", "product": "begonia", "partition": "boot",
           "session_nonce": session_nonce, "created_utc": created_utc, "owner": owner_actor,
           "authorization_sha256": auth_sha256, "toolkit_manifest_sha256": toolkit_sha256,
           "run_binding_sha256": run_binding_sha256}
    write_json_new(directory / "session.json", doc)
    return directory, doc


def verify_session(session_dir: Path, *, expected_nonce: str, expected_sha256: str) -> dict:
    root = Path(session_dir)
    st = os.lstat(root)
    require(os.path.isdir(root) and not os.path.islink(root), "session_dir", str(root))
    doc = read_json(root / "session.json", "session_schema")
    require_exact_keys(doc, {"schema", "experiment_id", "product", "partition", "session_nonce", "created_utc",
                             "owner", "authorization_sha256", "toolkit_manifest_sha256", "run_binding_sha256"},
                       "session_schema", "session")
    require(doc["schema"] == SESSION_SCHEMA and doc["experiment_id"] == "E5"
            and doc["product"] == "begonia" and doc["partition"] == "boot", "session_schema", "")
    require_sha(doc["session_nonce"], "session_schema")
    require(doc["session_nonce"] == expected_nonce and canonical_sha256(doc) == expected_sha256,
            "session_pin_mismatch", "session nonce or canonical digest differs")
    parse_utc(doc["created_utc"], "session_schema")
    return doc


class WatcherOwnership:
    """Own lock/token files by content + exact monotic timestamps; check before every removal."""

    def __init__(self, session_dir: Path, actor: dict, nonce: str):
        self.session_dir = Path(session_dir)
        self.actor = actor
        self.nonce = nonce
        self.lock_path = self.session_dir / "watcher.owner.lock"
        self.armed_path = self.session_dir / "watcher.armed.owner.lock"
        self.owned_lock: dict | None = None
        self.owned_armed: dict | None = None

    def acquire(self, accepted_utc: str) -> None:
        lock = {"schema": WATCHER_LOCK_SCHEMA, "session_nonce": self.nonce, "actor": self.actor,
                "started_utc": accepted_utc, "ownership": "exclusive-create"}
        write_json_exclusive(self.lock_path, lock)  # existing lock -> E5Error, never stale-steal
        self.owned_lock = lock

    def create_armed(self, token: dict) -> None:
        require(self.owned_lock is not None, "watcher_not_owner", "")
        write_json_exclusive(self.armed_path, token)
        self.owned_armed = token

    def _remove_if_exact_own(self, path: Path, owned: dict | None) -> str:
        if owned is None or not os.path.lexists(path):
            return "not_present_or_not_owned"
        try:
            current = read_json(path, "watcher_token")
        except E5Error:
            return "foreign_or_unreadable_preserved"
        if current != owned:
            return "foreign_or_tampered_preserved"
        try:
            os.unlink(path)
            return "removed_own"
        except OSError:
            return "removal_failed_preserved"

    def release_armed(self) -> str:
        result = self._remove_if_exact_own(self.armed_path, self.owned_armed)
        self.owned_armed = None
        return result

    def release_lock(self) -> str:
        # Never remove an armed token as collateral of lock cleanup.
        result = self._remove_if_exact_own(self.lock_path, self.owned_lock)
        self.owned_lock = None
        return result


@dataclass
class WatchOutcome:
    state: str                 # idle | armed | refused | expired | recovery_called | stopped
    accepted_mono: float | None = None
    deadline_mono: float | None = None
    detail: str = ""


class SessionWatcher:
    def __init__(self, *, session_dir: Path, session: dict, actor: dict, probe: Any, clock_mono: Callable[[], float],
                 wall_now: Callable[[], str], window_s: float, arm_check: Callable[[], bool],
                 recovery_due: Callable[[], bool], recover_once: Callable[[], dict]):
        require(isinstance(window_s, (int, float)) and not isinstance(window_s, bool) and 0 < window_s <= 1800,
                "watcher_window", "must be bounded 0..1800s")
        self.root = Path(session_dir)
        self.session = session
        self.nonce = session["session_nonce"]
        self.actor = actor
        self.probe = probe
        self.clock_mono = clock_mono
        self.wall_now = wall_now
        self.window_s = float(window_s)
        self.arm_check = arm_check
        self.recovery_due = recovery_due
        self.recover_once = recover_once
        self.ownership = WatcherOwnership(self.root, actor, self.nonce)
        self.accepted_mono: float | None = None
        self.deadline_mono: float | None = None
        self.armed = False
        self.started = False
        self.stopped = False
        self.recovery_calls = 0
        self.events: list[dict] = []

    def _event(self, name: str, **fields: Any) -> None:
        ev = {"utc": self.wall_now(), "event": name, **fields}
        self.events.append(ev)
        try:
            path = self.root / "watcher.events.jsonl"
            import json
            line = json.dumps(ev, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_BINARY", 0), 0o600)
            with os.fdopen(fd, "a", encoding="ascii") as stream:
                stream.write(line)
                stream.flush()
                os.fsync(stream.fileno())
        except OSError:
            pass

    def _verify_self(self) -> None:
        verify_actor(self.actor, probe=self.probe, expected_role="recovery-watcher", expected_nonce=self.nonce,
                     nonce_in_command_line=True, require_alive=True)

    def start(self) -> WatchOutcome:
        if self.started:
            refuse("watcher_already_started", "")
        self.started = True
        try:
            self._verify_self()
            verify_actor(self.session["owner"], probe=self.probe, expected_role="e5-runner",
                         expected_nonce=self.nonce, require_alive=True)
            self.ownership.acquire(self.wall_now())
            self._event("started", pid=self.actor["pid"], session_nonce=self.nonce,
                        monotonic_start=self.clock_mono())
            return WatchOutcome("idle", detail="single instance lock acquired")
        except BaseException as exc:
            self.stopped = True
            self._event("start_refused", detail=f"{type(exc).__name__}: {exc}")
            if isinstance(exc, E5Error) and exc.code == "already_exists":
                raise E5Error("watcher_already_running", "existing watcher token/process was not touched") from None
            raise

    def _accept_arm_if_requested(self) -> WatchOutcome | None:
        path = self.root / "arm.request.json"
        if not os.path.lexists(path):
            return None
        code = "arm_refused"
        try:
            req = read_json(path, code)
            require_exact_keys(req, {"schema", "session_nonce", "actor", "requested_utc", "request_id"},
                               code, "arm request")
            require(req["schema"] == ARM_SCHEMA and req["session_nonce"] == self.nonce, code, "wrong session")
            require_sha(req["request_id"], code, "request id")
            parse_utc(req["requested_utc"], code)
            require(req["actor"] == self.session["owner"], "arm_foreign_actor",
                    "requester is not the exact verified session owner")
            verify_actor(req["actor"], probe=self.probe, expected_role="e5-runner", expected_nonce=self.nonce,
                         require_alive=True)
            self._verify_self()
            # Acceptance happens HERE, never from request timestamp, file age or uptime.
            accepted_mono = float(self.clock_mono())
            accepted_utc = self.wall_now()
            deadline_mono = accepted_mono + self.window_s
            token = {"schema": ARMED_SCHEMA, "session_nonce": self.nonce, "actor": self.actor,
                     "request_id": req["request_id"], "accepted_utc": accepted_utc,
                     "accepted_mono_s": accepted_mono, "deadline_mono_s": deadline_mono,
                     "window_s": self.window_s}
            self.ownership.create_armed(token)
            self.accepted_mono, self.deadline_mono, self.armed = accepted_mono, deadline_mono, True
            self._event("arm_accepted", request_id=req["request_id"], accepted_mono_s=accepted_mono,
                        deadline_mono_s=deadline_mono)
            return WatchOutcome("armed", accepted_mono, deadline_mono)
        except E5Error as exc:
            self._event("arm_refused", code=exc.code, detail=exc.detail)
            return self.shutdown("refused", f"{exc.code}: {exc.detail}")

    def tick(self) -> WatchOutcome:
        if not self.started or self.stopped:
            return WatchOutcome("stopped", self.accepted_mono, self.deadline_mono, "watcher not running")
        now_mono = float(self.clock_mono())
        if not self.armed:
            outcome = self._accept_arm_if_requested()
            if outcome is not None:
                return outcome
            if not self.arm_check():
                return self.shutdown("stopped", "owner arm permission withdrawn")
            return WatchOutcome("idle")
        # Expiry is monotonic from arm acceptance, not from arm request creation or wall time.
        if now_mono >= self.deadline_mono:  # type: ignore[operator]
            self._event("arm_expired", elapsed_s=now_mono - self.accepted_mono)  # type: ignore[operator]
            return self.shutdown("expired", "recovery arm window elapsed")
        if not self.arm_check():
            return self.shutdown("stopped", "owner arm permission withdrawn")
        try:
            due = bool(self.recovery_due())
        except BaseException as exc:
            self._event("device_probe_error", detail=f"{type(exc).__name__}: {exc}")
            due = False
        if not due:
            return WatchOutcome("armed", self.accepted_mono, self.deadline_mono)
        self._verify_self()
        self.recovery_calls += 1
        self._event("recovery_triggered", elapsed_s=now_mono - self.accepted_mono)  # type: ignore[operator]
        try:
            result = self.recover_once()
            self._event("recovery_returned", result=result)
        except BaseException as exc:
            # The recovery gate has its own durable intent.  No retry regardless of exception type.
            self._event("recovery_failed_closed", detail=f"{type(exc).__name__}: {exc}")
        return self.shutdown("recovery_called", "single recovery action returned; watcher exits, no retry")

    def shutdown(self, state: str, detail: str) -> WatchOutcome:
        if not self.stopped:
            self.stopped = True
            armed_cleanup = self.ownership.release_armed()
            lock_cleanup = self.ownership.release_lock()
            self._event("stopped", state=state, detail=detail, armed_cleanup=armed_cleanup,
                        lock_cleanup=lock_cleanup)
        return WatchOutcome(state, self.accepted_mono, self.deadline_mono, detail)


def build_arm_request(session: dict, owner_actor: dict, *, request_id: str, requested_utc: str) -> dict:
    """Runner-side explicit request. It is not ownership and cannot be removed/substituted by watcher."""
    require_sha(request_id, "arm_schema")
    parse_utc(requested_utc, "arm_schema")
    require(owner_actor == session["owner"], "arm_foreign_actor", "")
    return {"schema": ARM_SCHEMA, "session_nonce": session["session_nonce"], "actor": owner_actor,
            "requested_utc": requested_utc, "request_id": request_id}


def write_arm_request_once(session_dir: Path, request: dict) -> None:
    write_json_exclusive(Path(session_dir) / "arm.request.json", request)
