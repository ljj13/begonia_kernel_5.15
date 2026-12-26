"""PF03/PF04: strict, read-only acceptance of a Collector run and its sealed file tree.

The v1.5.0 Collector wire protocol carries no E5 experiment nonce.  Current-run ownership is
therefore a host attestation (RunBinding) over the fresh output directory and verified Collector
process identity; it is never described as device/kernel evidence.  Wall time spent waiting is
never substituted for Collector monotonic active duration.
"""
from __future__ import annotations

import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .common import (E5Error, canonical_sha256, format_utc, is_int, is_num, is_sha256, parse_utc, read_json,
                     refuse, require, require_exact_keys, require_keys, require_sha, require_str, safe_relative_posix)

COLLECTOR_MANIFEST_SCHEMA = "begonia-usbdiag-collector-manifest/1"
COLLECTOR_VERSION = "1.6.0"  # exact reviewed Collector generation pinned in the generated toolkit
TOOL = "begonia-usbdiag-collector"
SESSION_SCHEMA = "begonia-usbdiag-collector-session/1"
LIVE_STATUS_SCHEMA = "begonia-usbdiag-live-status/1"
LATEST_TELEMETRY_SCHEMA = "begonia-usbdiag-latest-telemetry/1"
BINDING_SCHEMA = "e5-collector-run-binding/1"
MIN_ACTIVE_DURATION_S = 900.0
MIN_WALL_COVERAGE_S = 900.0
MAX_CLOCK_SKEW_S = 2.0
TERMINAL_OK_REASONS = {"duration_reached", "end_frame"}
CLASSIFICATIONS = {"complete", "no_session", "silence", "short", "abnormal", "unknown"}
DIAG_LINE = re.compile(r"^\[(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z)\] \[session (\d+)\] (B3\|[^\x00-\x1f\x7f]+)$")
BINDING_KEYS = {"schema", "experiment_id", "run_nonce", "product", "partition", "target_serial",
                "collector_out_dir", "run_dir_was_fresh", "authorization_sha256", "collector_sha256",
                "collector_version", "collector_actor", "launched_utc", "simulated"}


def _ts_ms(value: Any, code: str, what: str) -> str:
    require(isinstance(value, str), code, what)
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise E5Error(code, f"{what}: {exc}") from None
    return value


def _digest_ref(ref: Any, code: str) -> None:
    require_exact_keys(ref, {"bytes", "sha256"}, code, "sealed file entry")
    require(is_int(ref["bytes"]) and ref["bytes"] >= 0, code, "file bytes")
    require(is_sha256(ref["sha256"]), code, "file sha256")


def _safe_sealed_path(root: Path, rel: str, *, allow_link: bool = False) -> Path:
    """Lexical manifest name, then per-component non-link check, then root containment."""
    require(safe_relative_posix(rel), "collector_unsafe_path", repr(rel))
    current = root
    for part in rel.split("/"):
        current = current / part
        try:
            st = os.lstat(current)
        except OSError as exc:
            refuse("collector_missing_file", f"{rel}: {exc}")
        require(not stat.S_ISLNK(st.st_mode) and not getattr(st, "st_file_attributes", 0) & 0x400,
                "collector_link_rejected", rel)
    try:
        resolved = current.resolve(strict=True)
    except OSError as exc:
        refuse("collector_missing_file", f"{rel}: {exc}")
    require(os.path.normcase(str(resolved)) == os.path.normcase(str(root.resolve() / rel))
            and resolved.is_relative_to(root.resolve()), "collector_path_escape", rel)
    return current


def _hash_regular(path: Path, expected: dict, code: str) -> None:
    import hashlib
    with open(path, "rb") as stream:
        st = os.fstat(stream.fileno())
        require(stat.S_ISREG(st.st_mode), code, str(path))
        require(st.st_size == expected["bytes"], code, f"size drift {path.name}")
        h = hashlib.sha256()
        while chunk := stream.read(1024 * 1024):
            h.update(chunk)
    require(h.hexdigest() == expected["sha256"], code, f"hash drift {path.name}")


def verify_sealed_tree(root: Path, manifest: dict) -> None:
    root = Path(root)
    st = os.lstat(root)
    require(stat.S_ISDIR(st.st_mode) and not stat.S_ISLNK(st.st_mode), "collector_not_dir", str(root))
    files = manifest["files"]
    require(isinstance(files, dict) and files, "collector_schema", "manifest.files missing/empty")
    for rel, ref in files.items():
        require(isinstance(rel, str) and rel != "manifest.json", "collector_schema", "manifest in sealed files")
        _digest_ref(ref, "collector_schema")
        path = _safe_sealed_path(root, rel)
        require(stat.S_ISREG(os.lstat(path).st_mode), "collector_schema", f"not regular: {rel}")
        _hash_regular(path, ref, "collector_seal_mismatch")
    # A sealed tree may not smuggle an unlisted extra regular file into a session.
    for name in os.listdir(root):
        if name != "manifest.json":
            require(name in files or os.path.isdir(root / name), "collector_unsealed_file", name)
            if os.path.isdir(root / name):
                for child in os.listdir(root / name):
                    rel = f"{name}/{child}"
                    require(rel in files, "collector_unsealed_file", rel)


def build_run_binding(*, run_nonce: str, target_serial: str, collector_out_dir: Path, authorization_sha256: str,
                      collector_sha256: str, collector_actor: dict, launched_utc: str) -> dict:
    """Host attestation made by the live runner after exclusive directory creation and launch."""
    require_sha(run_nonce, "binding_schema", "run nonce")
    require_str(target_serial, "binding_schema", "target serial")
    require_sha(authorization_sha256, "binding_schema", "authorization sha")
    require_sha(collector_sha256, "binding_schema", "Collector artifact sha")
    launched = parse_utc(launched_utc, "binding_schema", "collector launch time")
    actor = collector_actor
    require(isinstance(actor, dict) and actor.get("role") == "collector" and actor.get("session_nonce") == run_nonce,
            "binding_actor_invalid", "collector must be launched with this run nonce")
    return {"schema": BINDING_SCHEMA, "experiment_id": "E5", "run_nonce": run_nonce, "product": "begonia",
            "partition": "boot", "target_serial": target_serial,
            "collector_out_dir": str(Path(collector_out_dir).resolve()), "run_dir_was_fresh": True,
            "authorization_sha256": authorization_sha256, "collector_sha256": collector_sha256,
            "collector_version": COLLECTOR_VERSION, "collector_actor": actor,
            "launched_utc": format_utc(launched), "simulated": False}


def verify_binding(binding: Any, *, expected_sha256: str, run_dir: Path, now_utc: str, probe: Any = None) -> dict:
    from .process_identity import verify_actor
    require(isinstance(binding, dict), "binding_schema", "binding must be object")
    require_exact_keys(binding, BINDING_KEYS, "binding_schema", "run binding")
    require(is_sha256(expected_sha256) and canonical_sha256(binding) == expected_sha256,
            "binding_pin_mismatch", "run binding not the operator-pinned document")
    require(binding.get("schema") == BINDING_SCHEMA, "binding_schema", "")
    require(binding["experiment_id"] == "E5" and is_sha256(binding["run_nonce"]), "binding_schema", "")
    require(binding["collector_version"] == COLLECTOR_VERSION and is_sha256(binding["collector_sha256"]),
            "collector_identity_mismatch", "binding was not made for the reviewed Collector")
    require(binding["simulated"] is False, "binding_not_live", "simulated Collector binding is not live evidence")
    require(binding.get("product") == "begonia" and binding.get("partition") == "boot",
            "binding_schema", "identity")
    require_str(binding.get("target_serial"), "binding_schema", "target_serial")
    launched = parse_utc(binding.get("launched_utc"), "binding_schema", "launched_utc")
    parsed_now = parse_utc(now_utc, "binding_schema", "now")
    require(parsed_now >= launched, "binding_future", "")
    try:
        bound_dir = os.path.normcase(os.path.realpath(binding["collector_out_dir"]))
    except (KeyError, TypeError, OSError):
        refuse("binding_schema", "collector_out_dir")
    require(bound_dir == os.path.normcase(os.path.realpath(run_dir)), "binding_wrong_directory",
            "binding names a different output dir")
    require(binding.get("run_dir_was_fresh") is True, "binding_not_fresh", "")
    require(is_sha256(binding["authorization_sha256"]), "binding_schema", "authorization_sha256")
    actor = binding.get("collector_actor")
    require(isinstance(actor, dict), "binding_schema", "collector_actor")
    verdict = verify_actor(actor, probe=probe, expected_role="collector", expected_nonce=binding["run_nonce"],
                           require_alive=False)
    require(verdict["verified"], "binding_actor_invalid", verdict.get("reason", ""))
    return binding


def _check_handshake(summary: dict, code: str) -> None:
    hs = require_exact_keys(summary.get("handshake"), {
        "hello_received", "first_rx_utc", "hello_utc", "hello_challenges", "hello_challenge_bytes",
        "preamble_frames", "preamble_bytes", "preamble_types", "preamble_replayed", "preamble_dropped",
        "events", "hello_mono_s"}, code, "handshake")
    require(isinstance(hs["hello_received"], bool), code, "handshake.hello_received must be bool")
    _ts_ms(hs["first_rx_utc"], code, "first_rx_utc")
    _ts_ms(hs["hello_utc"], code, "hello_utc")
    for key in ("hello_challenges", "hello_challenge_bytes", "preamble_replayed", "preamble_dropped",
                "preamble_bytes"):
        require(is_int(hs[key]) and hs[key] >= 0, code, f"handshake.{key} must be nonnegative int")
    require(is_num(hs["hello_mono_s"]) and hs["hello_mono_s"] >= 0, code, "handshake.hello_mono_s")
    require(is_int(hs["preamble_frames"]) and hs["preamble_frames"] >= 0,
            code, "preamble_frames must be nonnegative int")
    require(isinstance(hs["preamble_types"], dict)
            and all(isinstance(k, str) and is_int(v) and v >= 0 for k, v in hs["preamble_types"].items()),
            code, "preamble_types must map str->int")
    require(isinstance(hs["events"], list) and hs["events"], code, "handshake.events nonempty list")
    kinds = []
    for ev in hs["events"]:
        require(isinstance(ev, dict) and isinstance(ev.get("event"), str), code, "handshake event object")
        kinds.append(ev["event"])
    if hs["hello_received"]:
        require(kinds[-1] == "hello_accepted" and kinds.count("hello_accepted") == 1, code,
                "accepted HELLO lacks one terminal hello_accepted event")
        accepted = hs["events"][-1]
        require(accepted.get("event") == "hello_accepted" and accepted.get("proto") == "3", code,
                "hello_accepted must name protocol 3")


def _check_summary(summary: Any, manifest: dict, root: Path, number_hint: int) -> None:
    code = "collector_summary_schema"
    require(isinstance(summary, dict), code, "summary object")
    require(summary.get("schema") == SESSION_SCHEMA, code, "session summary schema")
    require(is_int(summary.get("session")) and summary["session"] == number_hint, code, "session number")
    require(isinstance(summary.get("hello_received"), bool), code, "hello_received bool")
    require(isinstance(summary.get("simulated"), bool), code, "simulated bool")
    _ts_ms(summary.get("started_utc"), code, "started_utc")
    _ts_ms(summary.get("ended_utc"), code, "ended_utc")
    for key in ("started_unix_ms", "ended_unix_ms", "frames_received", "rx_bytes", "tx_bytes", "frames_sent",
                "line_count", "v3_frames", "crc_errors", "bad_frames", "dropped_frames"):
        require(is_int(summary.get(key)) and summary[key] >= 0, code, f"{key} must be int >= 0")
    require(summary["ended_unix_ms"] >= summary["started_unix_ms"], code, "negative wall interval")
    for key in ("duration_s", "active_duration_s", "active_duration_ms", "t0_mono_s", "accepted_mono_s"):
        require(is_num(summary.get(key)) and summary[key] >= 0, code, f"{key} numeric >= 0")
    require(summary["active_duration_s"] <= summary["duration_s"] + 0.01, code,
            "active monotonic duration exceeds wall session interval")
    require(abs(summary["duration_s"] - (summary["ended_unix_ms"] - summary["started_unix_ms"]) / 1000.0) <= 0.02,
            code, "wall duration inconsistent with timestamps")
    require(abs(summary["active_duration_s"] - summary["active_duration_ms"] / 1000.0) <= 0.01, code,
            "active duration ms/s inconsistent")
    require(isinstance(summary.get("close_reason"), str), code, "close_reason")
    require(isinstance(summary.get("protocol_version"), str), code, "protocol_version")
    require(isinstance(summary.get("state"), str), code, "state")
    require(isinstance(summary.get("identity"), dict), code, "identity")
    ident = summary["identity"]
    expected_ident = {"proto": "3", "version": "p3d7-usbdiag-3.0", "vid": "0x18d1", "pid": "0xd6d6",
                      "transport": "cdc-acm"}
    for key, value in expected_ident.items():
        require(ident.get(key) == value, "collector_wrong_target", f"summary identity.{key}")
    require_str(ident.get("serial"), code, "identity.serial")
    filt = manifest.get("target_filter")
    require(isinstance(filt, dict) and ident["serial"].startswith(filt.get("serial_prefix", "\0")),
            "collector_wrong_target", "identity not matching explicit product filter")
    require(isinstance(summary.get("event_counts"), dict)
            and all(isinstance(k, str) and is_int(v) and v >= 0 for k, v in summary["event_counts"].items()),
            code, "event_counts str->int")
    _check_handshake(summary, code)
    require(isinstance(summary.get("keepalive"), dict), code, "keepalive object")
    require(isinstance(summary.get("commands"), dict), code, "commands object")
    _ts_ms(summary.get("connected_utc"), code, "connected_utc")
    _ts_ms(summary.get("disconnected_utc"), code, "disconnected_utc")
    dc = summary.get("disconnect_classification")
    require(isinstance(dc, dict) and dc.get("schema") == "begonia-usbdiag-disconnect-classification/1"
            and isinstance(summary.get("disconnect_class"), str) and dc.get("class") == summary["disconnect_class"]
            and dc.get("close_reason") == summary.get("close_reason") and dc.get("session") == summary["session"],
            code, "disconnect classification")
    require(isinstance(summary.get("telemetry"), dict) and isinstance(summary.get("telemetry_schema"), str),
            code, "telemetry object")
    session_dir = f"session_{summary['session']:03d}"
    files = summary.get("files")
    require(isinstance(files, dict) and files, code, "summary.files")
    sealed = manifest["files"]
    require(f"{session_dir}/session_summary.json" in sealed, "collector_missing_sealed_session", session_dir)
    stored = read_json(_safe_sealed_path(root, f"{session_dir}/session_summary.json"), "collector_summary_schema")
    require(stored == summary, "collector_summary_drift", "manifest session != sealed summary")
    for name, ref in files.items():
        require(isinstance(name, str) and "/" not in name and name != "session_summary.json", code, "summary file name")
        _digest_ref(ref, code)
        rel = f"{session_dir}/{name}"
        require(rel in sealed, "collector_missing_sealed_session_file", rel)
        require(sealed[rel] == ref, "collector_summary_seal_mismatch", rel)
    for required in ("diagnostics.log", "raw.bin", "events.jsonl", "keepalive.jsonl", "commands.jsonl",
                     "telemetry.jsonl", "telemetry.json", "raw_chunks.jsonl", "status.csv"):
        require(required in files and f"{session_dir}/{required}" in sealed, "collector_missing_session_file", required)


def _check_diagnostics(root: Path, summary: dict) -> dict:
    rel = f"session_{summary['session']:03d}/diagnostics.log"
    path = _safe_sealed_path(root, rel)
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8", errors="strict")
    except (OSError, UnicodeError) as exc:
        refuse("collector_diagnostics_parse", f"{rel}: {exc}")
    require(text.endswith("\n") and "\r" not in text, "collector_diagnostics_parse", "must be LF-terminated text")
    lines = text.splitlines()
    require(len(lines) == summary["line_count"], "collector_diagnostics_count",
            f"lines {len(lines)} != summary line_count {summary['line_count']}")
    first = last = None
    previous = None
    previous_dev = first_dev = None
    hello = data = 0
    kinds: dict[str, int] = {}
    for index, line in enumerate(lines, 1):
        match = DIAG_LINE.fullmatch(line)
        if not match:
            refuse("collector_diagnostics_parse", f"{rel}:{index} malformed")
        stamp, number, frame = match.groups()
        if int(number) != summary["session"]:
            refuse("collector_diagnostics_parse", f"{rel}:{index} wrong session")
        instant = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
        if previous is not None and instant < previous:
            refuse("collector_diagnostics_parse", f"{rel}:{index} timestamp went backwards")
        previous = instant
        first = first or instant
        last = instant
        fields = frame.split("|")
        require(len(fields) >= 9 and fields[0] == "B3" and fields[1] == "3", "collector_diagnostics_parse",
                f"{rel}:{index} not a B3 protocol-3 pipe frame")
        import base64, binascii
        try:
            payload = base64.b64decode(fields[8], validate=True)
        except (ValueError, binascii.Error):
            refuse("collector_diagnostics_parse", f"{rel}:{index} payload not canonical base64")
        try:
            length_value = int(fields[6])
            crc_value = int(fields[7], 16)
            dev_ms = int(fields[4])
            seq = int(fields[3])
        except ValueError:
            refuse("collector_diagnostics_parse", f"{rel}:{index} nonnumeric frame header")
        require(re.fullmatch(r"[0-9a-f]{8}", fields[2]) is not None, "collector_diagnostics_parse",
                f"{rel}:{index} malformed frame nonce")
        require(seq == index and dev_ms >= 0 and length_value == len(payload) and 0 <= crc_value <= 0xffffffff,
                "collector_diagnostics_parse", f"{rel}:{index} length/sequence/device time/CRC header invalid")
        require(re.fullmatch(r"[0-9a-f]{8}", fields[7]) is not None, "collector_diagnostics_parse",
                f"{rel}:{index} CRC must be eight hex digits")
        if previous_dev is not None:
            require(dev_ms >= previous_dev, "collector_diagnostics_parse", f"{rel}:{index} device time went backwards")
        previous_dev = dev_ms
        first_dev = first_dev if first_dev is not None else dev_ms
        kind = fields[5]
        require(bool(kind) and all(c.isalnum() or c == "_" for c in kind), "collector_diagnostics_parse",
                f"{rel}:{index} invalid frame type")
        kinds[kind] = kinds.get(kind, 0) + 1
        if kind == "HELLO":
            hello += 1
        else:
            data += 1
    require(first is not None and last is not None and first_dev is not None, "collector_diagnostics_empty", rel)
    # event_counts is baked into the signed summary by the Collector; HELLO counted there are device
    # frames, not host HELLO challenges.  Exact diagnostic tally is an additional cross-check.
    require(summary["event_counts"] == kinds, "collector_diagnostics_count",
            "diagnostic frame-type tally differs from event_counts")
    return {"lines": len(lines), "hello_frames": hello, "data_frames": data, "types": kinds,
            "device_coverage_s": (previous_dev - first_dev) / 1000.0,
            "coverage_s": (last - first).total_seconds(), "first_utc": first, "last_utc": last}


def _check_status(root: Path, manifest: dict, summaries: list[dict]) -> None:
    code = "collector_status_schema"
    status = read_json(_safe_sealed_path(root, manifest["live_status_path"]), code)
    require(status.get("schema") == LIVE_STATUS_SCHEMA, code, "schema")
    require(status.get("tool") == TOOL and status.get("version") == COLLECTOR_VERSION, code, "tool identity")
    require(status.get("finished") is True and status.get("active") is False, code, "run not finalized")
    require(status.get("exit_reason") == manifest["exit_reason"], code, "exit_reason differs from manifest")
    require(status.get("exit_code") == manifest["exit_code"], code, "exit_code differs from manifest")
    require(status.get("simulated") is manifest["simulated"], code, "simulated differs")
    require(isinstance(status.get("out_dir"), str) and os.path.isabs(status["out_dir"])
            and os.path.normcase(os.path.realpath(status["out_dir"])) == os.path.normcase(os.path.realpath(root)),
            code, "status out_dir is not this Collector output directory")
    require(status.get("started_utc") == manifest.get("started_utc"), code, "status start differs from manifest")
    entries = status.get("sessions")
    require(isinstance(entries, list) and len(entries) == len(summaries), code, "session count differs")
    for i, (entry, summary) in enumerate(zip(entries, summaries)):
        # A finalized status record is exactly the sealed summary, not a separately counted approximation.
        require(entry == summary, code, f"sessions[{i}] differs from sealed summary")
    status_updated = datetime.strptime(_ts_ms(status.get("updated_utc"), code, "updated_utc"),
                                       "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=timezone.utc)
    require(status_updated >= _parse_ms(manifest.get("ended_utc"), "collector_manifest_schema"),
            code, "final status predates manifest end")
    require(status.get("mode") == manifest.get("mode"), code, "status mode differs")
    require(status.get("active_session") is None and (status.get("usb_monitor") is None
            or isinstance(status.get("usb_monitor"), dict)), code, "status final active links")
    reference = status.get("latest_telemetry")
    require(reference is None or (isinstance(reference, dict)
            and reference.get("schema") == manifest["latest_telemetry_schema"]
            and reference.get("path") == manifest["latest_telemetry_path"]
            and isinstance(reference.get("interfaces"), dict)), code,
            "status latest telemetry reference differs from manifest")
    latest = read_json(_safe_sealed_path(root, manifest["latest_telemetry_path"]), code)
    require(isinstance(latest, dict) and latest.get("schema") == LATEST_TELEMETRY_SCHEMA
            and latest.get("tool") == TOOL and latest.get("version") == COLLECTOR_VERSION
            and latest.get("finished") is True and latest.get("exit_reason") == manifest["exit_reason"]
            and latest.get("exit_code") == manifest["exit_code"] and latest.get("simulated") == manifest["simulated"]
            and latest.get("mode") == manifest.get("mode")
            and isinstance(latest.get("telemetry"), dict), code, "latest telemetry identity/finalization")
    require(isinstance(latest.get("out_dir"), str) and os.path.isabs(latest["out_dir"])
            and os.path.normcase(os.path.realpath(latest["out_dir"])) == os.path.normcase(os.path.realpath(root)),
            code, "latest telemetry out_dir is not this Collector output directory")
    _ts_ms(latest.get("updated_utc"), code, "latest telemetry updated_utc")
    require(latest.get("session") == summaries[-1]["session"], code,
            "latest telemetry is not the final sealed session")
    if reference is not None:
        require(reference.get("session") == latest["session"], code, "status telemetry reference stale")


def self_schema(manifest: dict) -> str:
    # manifest.latest_telemetry_schema is begonia-usbdiag-latest-telemetry/1
    return manifest.get("latest_telemetry_schema", "")


def evaluate_collector_run(*, run_dir: Path, binding: dict | None, binding_sha256: str | None,
                           now_utc: str, require_live_not_simulated: bool = True,
                           probe: Any = None) -> dict:
    """Verify before classifying.  Seal/schema/parse failures raise E5Error, never 'short'."""
    root = Path(run_dir)
    try:
        info = os.lstat(root)
    except OSError as exc:
        refuse("collector_missing_run", f"{root}: {exc}")
    require(stat.S_ISDIR(info.st_mode) and not stat.S_ISLNK(info.st_mode), "collector_not_dir", str(root))
    manifest_path = root / "manifest.json"
    if not os.path.lexists(manifest_path):
        # No final seal can mean a live or interrupted run, never a successful completion.
        status_path = root / "live_status.json"
        if os.path.lexists(status_path):
            try:
                live = read_json(status_path, "collector_status_schema")
            except E5Error:
                raise
            if isinstance(live, dict) and live.get("finished") is False:
                return {"classification": "unknown", "complete": False, "reasons": ["run_in_progress_no_final_manifest"],
                        "active_duration_s": None, "wall_coverage_s": None}
        refuse("collector_missing_manifest", "final manifest is absent")
    manifest = read_json(manifest_path, "collector_manifest_schema")
    require_exact = manifest.get("schema") == COLLECTOR_MANIFEST_SCHEMA, "collector_manifest_schema", "schema"
    require(require_exact, "collector_manifest_schema", "")
    require(manifest.get("tool") == TOOL and manifest.get("version") == COLLECTOR_VERSION
            and manifest.get("collector_version") == COLLECTOR_VERSION, "collector_identity_mismatch", "")
    require(isinstance(manifest.get("simulated"), bool), "collector_manifest_schema", "simulated bool")
    caps = manifest.get("collector_capabilities")
    required_caps = {"active_duration", "live_status", "latest_telemetry", "detail_protocol", "simulated_marking",
                     "periodic_detail_samples", "bounded_detail_backpressure", "detail_freshness"}
    require(isinstance(caps, list) and required_caps.issubset(set(caps)), "collector_capabilities",
            f"missing {sorted(required_caps - set(caps or []))}")
    require(manifest.get("commands_schema") == "begonia-usbdiag-commands/1", "collector_manifest_schema", "commands schema")
    require(manifest.get("live_status_schema") == LIVE_STATUS_SCHEMA, "collector_manifest_schema", "live status schema")
    require(manifest.get("latest_telemetry_schema") == LATEST_TELEMETRY_SCHEMA, "collector_manifest_schema",
            "latest telemetry schema")
    verify_sealed_tree(root, manifest)
    sessions = manifest.get("sessions")
    require(isinstance(sessions, list), "collector_manifest_schema", "sessions list")
    numbers = []
    for s in sessions:
        require(isinstance(s, dict) and is_int(s.get("session")), "collector_manifest_schema", "session object")
        numbers.append(s["session"])
    require(len(numbers) == len(set(numbers)), "collector_manifest_schema", "duplicate session numbers")
    _check_status(root, manifest, sessions)
    start = _parse_ms(manifest.get("started_utc"), "collector_manifest_schema")
    end = _parse_ms(manifest.get("ended_utc"), "collector_manifest_schema")
    require(end >= start, "collector_manifest_schema", "run end precedes start")
    diag = []
    for summary in sessions:
        _check_summary(summary, manifest, root, summary["session"])
        diag.append(_check_diagnostics(root, summary))
    totals = manifest.get("totals")
    require(isinstance(totals, dict) and is_int(totals.get("sessions")) and isinstance(totals.get("events"), dict)
            and all(isinstance(k, str) and is_int(v) and v >= 0 for k, v in totals["events"].items())
            and is_int(totals.get("accepted_lines")) and is_num(totals.get("active_duration_s"))
            and isinstance(totals.get("disconnect_classes"), dict),
            "collector_manifest_schema", "totals")
    require(totals["sessions"] == len(sessions), "collector_totals", "sessions")
    summed_events: dict[str, int] = {}
    for s in sessions:
        for k, v in s["event_counts"].items():
            summed_events[k] = summed_events.get(k, 0) + v
    require(totals["events"] == summed_events, "collector_totals", "aggregate event_counts")
    require(totals["accepted_lines"] == sum(s["line_count"] for s in sessions),
            "collector_totals", "accepted diagnostic lines")
    require(abs(totals["active_duration_s"] - sum(s["active_duration_s"] for s in sessions)) <= 0.02,
            "collector_totals", "active duration")
    if binding is not None or binding_sha256 is not None:
        require(binding is not None and binding_sha256 is not None, "binding_schema", "both needed")
        verify_binding(binding, expected_sha256=binding_sha256, run_dir=root, now_utc=now_utc, probe=probe)
        require(binding.get("collector_version") == COLLECTOR_VERSION, "binding_schema", "version")
        launched_ms = int(parse_utc(binding["launched_utc"]).timestamp() * 1000)
        require(int(start.timestamp() * 1000) >= launched_ms, "binding_time_reversed",
                "collector started before verified launch")
    else:
        refuse("binding_required", "verified host RunBinding is required")
    return classify(manifest, sessions, diag, require_live_not_simulated=require_live_not_simulated)


def _parse_ms(value: Any, code: str) -> datetime:
    require(isinstance(value, str) and value.endswith("Z"), code, "timestamp")
    try:
        return datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise E5Error(code, str(exc)) from None


def classify(manifest: dict, sessions: list[dict], diag: list[dict], *, require_live_not_simulated: bool) -> dict:
    reasons: list[str] = []
    active = sum(s["active_duration_s"] for s in sessions)
    # Both independent clocks must cover the interval; host wall time around the run is irrelevant.
    coverage = max((min(d["coverage_s"], d["device_coverage_s"]) for d in diag), default=0.0)
    if require_live_not_simulated and manifest["simulated"]:
        reasons.append("simulated_collector_output_not_live_evidence")
    if manifest.get("exit_code") != 0 or manifest.get("exit_reason") not in TERMINAL_OK_REASONS:
        reasons.append("collector_not_clean_terminal_exit")
    if not sessions:
        return _result("no_session", reasons + ["no_accepted_collector_session"], active, coverage)
    accepted = [s for s in sessions if s["hello_received"]]
    if not accepted:
        return _result("no_session", reasons + ["no_valid_HELLO"], active, coverage)
    if len(sessions) != 1 or len(accepted) != 1:
        reasons.append("multiple_sessions_or_repeated_boot_in_one_run")
    s = accepted[0]
    d = diag[sessions.index(s)]
    if any(s["simulated"] for s in sessions) and require_live_not_simulated:
        reasons.append("simulated_session")
    if d["data_frames"] <= 0:
        return _result("silence", reasons + ["HELLO_only_or_no_runtime_frames"], active, coverage)
    if s["state"] != "disconnected" or s["close_reason"] not in TERMINAL_OK_REASONS:
        reasons.append("session_not_cleanly_terminal")
    if s["crc_errors"] or s["bad_frames"] or s["dropped_frames"]:
        reasons.append("corrupt_or_dropped_frames")
    if s["protocol_version"] != "3" or s["v3_frames"] <= 0:
        reasons.append("not_protocol_v3")
    hs = s["handshake"]
    if not hs["hello_received"] or hs["events"][-1].get("event") != "hello_accepted":
        reasons.append("HELLO_not_accepted")
    if hs["preamble_replayed"] or hs["preamble_dropped"]:
        reasons.append("handshake_replayed_or_dropped")
    if d["hello_frames"] < 1:
        reasons.append("no_HELLO_frame_in_diagnostics")
    if d["hello_frames"] > 1:
        reasons.append("repeated_HELLO_frame_in_one_session")
    if s["event_counts"].get("HEARTBEAT", 0) <= 0 or d["types"].get("HEARTBEAT", 0) <= 0:
        reasons.append("no_HEARTBEAT_data")
    if d["data_frames"] <= 0:
        reasons.append("HELLO_only_silence")
    if s["frames_received"] != s["line_count"] or s["frames_received"] != d["lines"]:
        reasons.append("frame_count_not_covered_by_diagnostics")
    # Device diagnostics timestamps are evidence of coverage, not a substitute for monotonic active time.
    if s["active_duration_s"] < MIN_ACTIVE_DURATION_S or coverage < MIN_WALL_COVERAGE_S:
        if not reasons or reasons == ["simulated_collector_output_not_live_evidence"]:
            return _result("short", reasons + [
                f"active_or_coverage_below_{int(MIN_ACTIVE_DURATION_S)}s:active={active:.3f},coverage={coverage:.3f}"], active, coverage)
        reasons.append("active_or_coverage_below_threshold")
    # Structural data defects outrank a plain duration shortfall; noncompletion is always explicit.
    fatal = [r for r in reasons if r not in ("simulated_collector_output_not_live_evidence",)
             and not r.startswith("active_or_coverage_below")]
    if fatal:
        return _result("abnormal", reasons, active, coverage)
    if reasons:
        cls = "short" if only_time(reasons) else "abnormal"
        if cls == "short" and any(r.startswith("simulated") for r in reasons):
            # Simulated output is never live acceptance, even with long synthetic durations.
            cls = "abnormal"
        return _result(cls, reasons, active, coverage)
    return _result("complete", [], active, coverage)


def only_time(reasons: list[str]) -> bool:
    return all(r.startswith("active_or_coverage_below") for r in reasons)


def _result(cls: str, reasons: list[str], active: float, coverage: float) -> dict:
    assert cls in CLASSIFICATIONS
    return {"classification": cls, "complete": cls == "complete", "reasons": reasons,
            "active_duration_s": round(active, 3), "wall_coverage_s": round(coverage, 3),
            "thresholds": {"active_s": MIN_ACTIVE_DURATION_S, "coverage_s": MIN_WALL_COVERAGE_S}}
