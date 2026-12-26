"""TEST/DRY MOCK ONLY: a real OS process driving SessionWatcher with real Windows identities.

This is deliberately not a production launcher.  It cannot run fastboot/adb or any recovery gate:
the only "recovery" it can perform is creating a JSON marker inside its explicitly supplied
isolated temp session.  Both the environment guard and --mock-watcher-only are required.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

from .common import E5Error, now_utc
from .process_identity import default_probe, make_actor
from .watcher import SessionWatcher, verify_session


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock-watcher-only", action="store_true", required=True)
    ap.add_argument("--session-dir", required=True)
    ap.add_argument("--session-sha256", required=True)
    ap.add_argument("--session-nonce", required=True)
    ap.add_argument("--window-s", type=float, required=True)
    args = ap.parse_args()
    if os.environ.get("E5_MOCK_WATCHER_ONLY") != "1":
        print(json.dumps({"refused": "mock_only_environment_flag_required"}))
        return 2
    root = Path(args.session_dir)
    status_path = root / f"mock.watcher.status.{os.getpid()}.json"
    def status(doc: dict) -> None:
        # Test observation only; never consumed as authorization or ownership.
        temp = status_path.with_suffix(".tmp")
        temp.write_text(json.dumps(doc, sort_keys=True), encoding="utf-8")
        # The parent test observes this file by ordinary reads.  On Windows an open reader can
        # briefly deny rename-over-target; retry only this TEST journal publication, never a
        # hardware operation or safety transition.  The authoritative watcher events are appended
        # independently by SessionWatcher.
        deadline = time.monotonic() + 2.0
        while True:
            try:
                os.replace(temp, status_path)
                return
            except PermissionError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.005)
    try:
        session = verify_session(root, expected_nonce=args.session_nonce, expected_sha256=args.session_sha256)
        probe = default_probe()
        actor = make_actor(probe.inspect(os.getpid()), role="recovery-watcher", session_nonce=args.session_nonce)
        def mock_due() -> bool:
            return (root / "mock.device_due.json").is_file()
        def mock_recover_once() -> dict:
            # Intentionally inert: no subprocess, device API, stock image or authorization operation.
            marker = root / "mock.recovery-called.json"
            with open(marker, "x", encoding="utf-8") as stream:
                json.dump({"mock": True, "pid": os.getpid(), "utc": now_utc()}, stream)
                stream.flush(); os.fsync(stream.fileno())
            return {"mock": True, "hardware_commands": 0, "writes": 0}
        w = SessionWatcher(session_dir=root, session=session, actor=actor, probe=probe,
                           clock_mono=time.monotonic, wall_now=format_utc_now, window_s=args.window_s,
                           arm_check=lambda: True, recovery_due=mock_due, recover_once=mock_recover_once)
        outcome = w.start()
        status({"mock": True, "pid": os.getpid(), "state": outcome.state, "accepted_mono": w.accepted_mono})
        # Real Windows identity queries may legitimately be slow under load.  The observation
        # harness stays alive long enough to record arm expiry; the safety window itself remains
        # exactly args.window_s and is measured only by SessionWatcher's monotonic clock.
        limit = time.monotonic() + args.window_s + 75.0
        while not w.stopped and time.monotonic() < limit:
            outcome = w.tick()
            status({"mock": True, "pid": os.getpid(), "state": outcome.state, "accepted_mono": w.accepted_mono,
                    "deadline_mono": w.deadline_mono, "recovery_calls": w.recovery_calls})
            if not w.stopped:
                time.sleep(0.025)
        status({"mock": True, "pid": os.getpid(), "state": outcome.state, "accepted_mono": w.accepted_mono,
                "deadline_mono": w.deadline_mono, "recovery_calls": w.recovery_calls})
        return 0 if outcome.state in {"expired", "recovery_called"} else 4
    except E5Error as exc:
        try:
            status({"mock": True, "pid": os.getpid(), "refused": exc.code, "detail": str(exc)})
        except OSError:
            pass
        print(json.dumps({"refused": exc.code, "detail": str(exc)}))
        return 3
    except BaseException as exc:
        try:
            status({"mock": True, "pid": os.getpid(), "failed": type(exc).__name__, "detail": str(exc)})
        except OSError:
            pass
        print(json.dumps({"failed": type(exc).__name__, "detail": str(exc)}))
        return 5


def format_utc_now() -> str:
    return now_utc()


if __name__ == "__main__":
    raise SystemExit(main())
