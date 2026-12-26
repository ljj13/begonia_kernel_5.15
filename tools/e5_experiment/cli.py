"""Operator CLI.  All generators require explicit inputs; no timestamps/nonces/serials are invented.

Examples (use ``python -B -m e5_experiment.cli`` with PYTHONPATH=tools):
  dry-run                       inert description, no files or hardware
  build-toolkit ...             hashes reviewed tools named on the command line
  build-profile ...             hashes a candidate and reviewed PASS verification report
  build-authorization ...       requires operator-supplied serial, nonce and validity
  inspect-run ...               strict read-only Collector evidence evaluation
  gate --live ...               guarded real operator entry (never used by offline tests)
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def _emit(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _load(path: str):
    from .common import read_json
    return read_json(Path(path), "cli_json")


def _write_new(path: str, doc) -> None:
    from .common import canonical_sha256, format_utc, now_utc, write_json_new
    out = Path(path)
    write_json_new(out, doc)
    _emit({"written": str(out.resolve()), "sha256": canonical_sha256(doc), "generated_utc": now_utc()})


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="e5-experiment", description="P3-C.30 independent begonia boot-only E5")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("dry-run", help="show inert safety plan; never touches device or evidence")
    t = sub.add_parser("build-toolkit")
    for name in ("collector", "dashboard", "capture-runner", "created-utc", "output", "node", "fastboot", "chrome"):
        t.add_argument("--" + name, required=name in ("collector", "dashboard", "capture-runner", "created-utc", "output"))
    t.add_argument("--support", action="append", default=[])
    pr = sub.add_parser("build-profile")
    for name in ("profile-id", "boot", "verification-report", "created-utc", "cmdline", "output"):
        pr.add_argument("--" + name, required=True)
    pr.add_argument("--vmlinux")
    pr.add_argument("--vmlinux-sha256")
    pr.add_argument("--vmlinux-bytes", type=int)
    pr.add_argument("--vmlinux-evidence")
    for name in ("authorization", "recovery-authorization"):
        a = sub.add_parser("build-" + name)
        for key in ("profile" if name == "authorization" else "stock", "toolkit", "serial", "nonce",
                    "issued-utc", "expires-utc", "output"):
            a.add_argument("--" + key, required=True)
    ins = sub.add_parser("inspect-run")
    for key in ("run-dir", "binding", "binding-sha256", "now-utc"):
        ins.add_argument("--" + key, required=True)
    g = sub.add_parser("gate", help="guarded operator entry; --live plus exact invocation identity required")
    g.add_argument("--live", action="store_true")
    g.add_argument("--mode", choices=("experiment", "recovery"), default="experiment")
    for key in ("authorization", "toolkit", "boot", "vmlinux", "fastboot", "fastboot-sha256",
                "fastboot-version", "actor-file", "probe-file", "query", "session-nonce", "now-utc",
                "gate-dir"):
        g.add_argument("--" + key)
    g.add_argument("--profile")
    g.add_argument("--timeout-s", type=float, default=900.0)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    from .common import E5Error, canonical_sha256, refuse
    try:
        if args.command == "dry-run":
            _emit({"schema": "e5-inert-dry-run/1", "experiment_id": "E5", "product": "begonia", "partition": "boot",
                   "writes": 0, "device_commands": 0, "auto_retry": False, "manifest_changes": 0,
                   "note": "Inert description only. A launcher must hold the exclusive gate before any live dispatch."})
            return 0
        if args.command == "build-toolkit":
            from .toolkit import build_toolkit
            binaries = {k: Path(getattr(args, k)) for k in ("node", "fastboot", "chrome") if getattr(args, k)}
            doc = build_toolkit(created_utc=args.created_utc, collector=Path(args.collector),
                                dashboard=Path(args.dashboard), capture_runner=Path(args.capture_runner),
                                support=[Path(x) for x in args.support], binaries=binaries)
            _write_new(args.output, doc)
            return 0
        if args.command == "build-profile":
            from .model import build_profile
            declared = None
            values = (args.vmlinux_sha256, args.vmlinux_bytes, args.vmlinux_evidence)
            if any(x is not None for x in values):
                refuse("cli_vmlinux", "give all three declared fields or none")
                declared = {"sha256": values[0], "bytes": values[1], "evidence": values[2]}
            doc = build_profile(profile_id=args.profile_id, boot=Path(args.boot),
                                vmlinux=Path(args.vmlinux) if args.vmlinux else None,
                                vmlinux_declared=declared, verification_report=Path(args.verification_report),
                                created_utc=args.created_utc, cmdline=args.cmdline)
            _write_new(args.output, doc)
            return 0
        if args.command == "build-authorization":
            from .model import build_authorization
            doc = build_authorization(profile_path=Path(args.profile), toolkit_manifest_path=Path(args.toolkit),
                                      serial=args.serial, authorization_nonce=args.nonce, issued_utc=args.issued_utc,
                                      expires_utc=args.expires_utc)
            _write_new(args.output, doc)
            return 0
        if args.command == "build-recovery-authorization":
            from .model import build_recovery_authorization
            doc = build_recovery_authorization(stock_path=Path(args.stock), toolkit_manifest_path=Path(args.toolkit),
                                                serial=args.serial, authorization_nonce=args.nonce,
                                                issued_utc=args.issued_utc, expires_utc=args.expires_utc)
            _write_new(args.output, doc)
            return 0
        if args.command == "inspect-run":
            from .collector_evidence import evaluate_collector_run
            result = evaluate_collector_run(run_dir=Path(args.run_dir), binding=_load(args.binding),
                                            binding_sha256=args.binding_sha256, now_utc=args.now_utc)
            _emit(result)
            return 0
        if args.command == "gate":
            if not args.live:
                refuse("live_gate_requires_explicit_flag", "dry-run is the default; no operation performed")
            if os.environ.get("E5_LIVE_OPERATOR_CONFIRM") != "E5-SINGLE-BOOT-WRITE-1800-900":
                refuse("live_gate_requires_operator_confirmation", "set the explicit operator confirmation phrase")
            if args.mode != "experiment" or not all((args.authorization, args.toolkit, args.profile, args.boot,
                                                      args.vmlinux, args.fastboot, args.fastboot_sha256,
                                                      args.fastboot_version, args.session_nonce, args.now_utc,
                                                      args.gate_dir)):
                refuse("live_gate_incomplete", "live entry requires all reviewed inputs; recovery uses its own watcher")
            # This branch is the only CLI path importing the hardware adapter or observing a real PID.
            from .process_identity import default_probe, make_actor
            from .gate import run_experiment_gate
            from .live_adapter import FastbootBootAdapter
            from .common import require
            from .toolkit import verify_toolkit_file
            if any((args.actor_file, args.probe_file, args.query)):
                refuse("live_actor_inputs_forbidden",
                       "identity is observed from the invoking process; caller-supplied actor/probe files are not accepted")
            verified_toolkit = verify_toolkit_file(Path(args.toolkit))
            fastboot_entries = [c for c in verified_toolkit["components"].values() if c["kind"] == "fastboot"]
            require(len(fastboot_entries) == 1, "toolkit_fastboot_missing",
                    "toolkit must pin exactly one reviewed fastboot executable")
            pinned_fastboot = fastboot_entries[0]
            require(Path(args.fastboot).is_absolute()
                    and Path(args.fastboot).resolve() == Path(pinned_fastboot["path"]).resolve()
                    and args.fastboot_sha256 == pinned_fastboot["sha256"], "fastboot_not_toolkit_pinned",
                    "live executable path and SHA256 must equal the verified toolkit component")
            pid = os.getpid()
            actor = make_actor(default_probe().inspect(pid), role="e5-runner", session_nonce=args.session_nonce)
            adapter = FastbootBootAdapter(Path(args.fastboot), args.fastboot_sha256, args.fastboot_version)
            result = run_experiment_gate(gate_dir=Path(args.gate_dir), authorization=_load(args.authorization),
                                         auth_sha256=canonical_sha256(_load(args.authorization)),
                                         profile_path=Path(args.profile), toolkit_path=Path(args.toolkit),
                                         boot_path=Path(args.boot), vmlinux_path=Path(args.vmlinux), adapter=adapter,
                                         actor=actor, actor_probe=default_probe(), session_nonce=args.session_nonce,
                                         now=args.now_utc, timeout_s=args.timeout_s)
            _emit(result)
            return 0 if result["status"] == "success" else 2
        refuse("unknown_command", args.command)
    except E5Error as exc:
        _emit({"refused": True, "code": exc.code, "detail": str(exc)})
        return 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
