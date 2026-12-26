"""Inert child used ONLY by the offline subprocess mock; never a device command.

Only Python's standard library is imported.  The parent passes a temporary directory and an
opaque mock case.  This process reads the already-pinned copy and emits a private JSON response;
it never opens a USB handle, runs another program, or contacts a network service.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path


def _write(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, sort_keys=True) + "\n", encoding="ascii")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mock-only", action="store_true", required=True)
    ap.add_argument("--action", choices=("product", "write"), required=True)
    ap.add_argument("--case", required=True)
    ap.add_argument("--serial", required=True)
    ap.add_argument("--image", required=True)
    ap.add_argument("--response", required=True)
    ap.add_argument("--events", required=True)
    args = ap.parse_args()
    if not args.mock_only or os.environ.get("E5_MOCK_SUBPROCESS_ONLY") != "1":
        print("mock-only child refused", file=sys.stderr)
        return 64
    events = Path(args.events)
    response = Path(args.response)
    if args.action == "product":
        product = "mock-not-begonia" if args.case == "wrong_device" else "begonia"
        sys.stdout.write(f"product: {product}\nfinished. total time: 0.001s\n")
        return 0
    # Append, never replace, so the test can prove the real number of spawned write workers.
    with events.open("a", encoding="ascii") as stream:
        stream.write(json.dumps({"event": "mock-write-process", "pid": os.getpid(),
                                 "serial": args.serial}) + "\n")
        stream.flush()
    image = Path(args.image)
    with image.open("rb") as stream:
        observed = hashlib.file_digest(stream, "sha256").hexdigest()
        size = stream.tell()
    if args.case in ("timeout", "timeout_after_response"):
        # The mock-only deadline belongs to the parent.  An unresponsive mock is deliberate.
        if args.case == "timeout_after_response":
            _write(response, {"schema": "e5-mock-device-response/1", "status": "success",
                              "serial": args.serial, "observed_sha256": observed, "observed_size": size})
        time.sleep(60)
        return 0
    if args.case == "exception":
        return 23
    status = {"success": "success", "known_fail": "failed_known", "forged_success": "not-a-result",
              "tamper": "success"}.get(args.case)
    if status is None:
        return 24
    _write(response, {"schema": "e5-mock-device-response/1", "status": status, "serial": args.serial,
                      "observed_sha256": "0" * 64 if args.case == "tamper" else observed,
                      "observed_size": size})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
