#!/usr/bin/env python3
"""Independently validate the P3-C.31 host-only Collector 1.6 dynamic run.

All samples and browser captures are SIMULATED.  No device, fastboot, root or
authorization service is used here.  The independent checks read the durable
telemetry history, the synthetic generator's declared mutations, and real
Chrome PNG/JSON captures; they never execute a device command.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
import p329_validate as base
import p330_validate as dyn

read = dyn.read
sha = dyn.sha
ORDER = dyn.ORDER


def boundary_v16(summary, latest, errors, checks):
    """Check the persisted Collector 1.6 terminal accounting verbatim."""
    tb = latest.get("terminal_boundary")
    drain = (tb or {}).get("drain") or {}
    crc = (tb or {}).get("crc_accounting") or {}
    flags = {
        "schema_is_collector_1_6_classifier": (tb or {}).get("schema") == "begonia-usbdiag-termination-classifier/1",
        "same_boundary_in_latest_and_summary": tb == summary.get("terminal_boundary"),
        "host_stop_at_duration_reached": (tb or {}).get("trigger") == "host_stop"
            and (tb or {}).get("session_close_reason") == "duration_reached",
        "no_unclassified_tail_and_no_dropped_tail": (tb or {}).get("tail") is None
            and (tb or {}).get("unclassified_unterminated_tail_bytes") == 0,
        "drain_has_bound_and_honest_outcome": drain.get("budget_s") == 1.5
            and drain.get("reason") == "duration_reached"
            and ((drain.get("attempted") is False and drain.get("outcome") == "no_inflight_command")
                 or (drain.get("attempted") is True and drain.get("outcome") == "inflight_command_completed")),
        "terminal_accounting_matches_strict_parser": crc.get("crc_errors") == summary.get("crc_errors")
            and crc.get("bad_frames") == summary.get("bad_frames")
            and crc.get("terminal_partial_frames") == summary.get("terminal_partial_frames")
            and crc.get("incomplete_frame_counted_as_validated_frame") is False,
        "last_valid_retained_without_promoting_incomplete": ((tb or {}).get("retention") or {}).get(
            "last_valid_detail_samples_preserved") is True
            and ((tb or {}).get("retention") or {}).get("last_success_in_periodic_detail") is True,
        "complete_boundary_this_run_no_wire_or_terminal_corruption": summary.get("crc_errors") == 0
            and summary.get("bad_frames") == 0 and summary.get("terminal_partial_frames") == 0
            and (tb or {}).get("classification") in {
                "clean_complete_boundary", "host_stop_inflight_completed_during_drain",
            }
            and (tb or {}).get("tail") is None
            and (tb or {}).get("inflight_remaining_at_close") == [],
        "collector_v1_6_finished_and_retains_evidence": latest.get("version") == "1.6.0"
            and latest.get("finished") is True and latest.get("exit_reason") == "duration_reached"
            and latest.get("exit_code") == 0 and latest.get("active_session") is None
            and latest.get("terminal_partial_frames") == 0,
    }
    for name, ok in flags.items():
        checks[name] = bool(ok)
        if not ok:
            errors.append("terminal boundary check failed: " + name)
    return dict(tb or {}, collector_version=latest.get("version"),
                classification=(tb or {}).get("classification"), drain=drain,
                crc_accounting=crc, retained_last_valid=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--evidence", type=Path)
    ap.add_argument("--min-active-s", type=float, default=600.0)
    args = ap.parse_args(argv)
    run, collector = args.run.resolve(), args.run.resolve() / "collector"
    result, errors, checks = read(run / "longrun_result.json"), [], {}
    latest = read(collector / "latest_telemetry.json")
    prov, params = result["provenance"], result["parameters"]
    checks["only_host_side_simulated_fixture"] = (
        result["schema"] == "begonia-p330-offline-dynamic-longrun/1"
        and prov.get("simulated") is True and prov.get("dynamic_simulated_fixture") is True
        and all(prov.get(k) is False for k in ("real_device", "kernel_boot", "display", "usb_hardware"))
        and prov.get("transport") == "POSIX_PTY_SIMULATION" and prov.get("runtime") == "QEMU_USER"
        and prov.get("fixture_scenario") == "rich-dynamic" and latest.get("simulated") is True
        and latest.get("evidence_class") == "SIMULATED"
        and latest.get("version") == "1.6.0"
                and params.get("dynamic") is True and params.get("device_timeout_s") == 1800
                and params.get("collector_duration_s", 0) >= args.min_active_s
                and params.get("collector_duration_s", 0) < params.get("hard_timeout_s", 0)
                < params.get("host_timeout_s", 0) < params.get("device_timeout_s", 0)
            )
    checks["collector_clean_exit_first"] = (
        result["exit"].get("collector_exited_first") is True and not result["exit"].get("mutation_error")
        and prov.get("collector_exit_code") == 0 and result["simulated_mutations"].get("error") is None)
    paths = sorted(collector.glob("session_*/session_summary.json"))
    summaries = [read(p) for p in paths]
    accepted = [s for s in summaries if s.get("hello_received") is True and s.get("simulated") is True]
    if len(accepted) != 1:
        raise SystemExit("expected exactly one accepted simulated session, got %d" % len(accepted))
    summary, path = accepted[0], next(p for p, s in zip(paths, summaries) if s is accepted[0])
    checks["single_session_long_active_capture"] = (
        summary["protocol_version"] == "3" and summary["hello_received"] is True
        and summary["close_reason"] == "duration_reached" and summary["duration_s"] >= args.min_active_s
        and summary["active_duration_s"] >= args.min_active_s and summary["frames_received"] > 0)
    boundary = boundary_v16(summary, latest, errors, checks)
    commands, keep = summary["commands"], summary["keepalive"]
    initial_stages = commands.get("stages", [])
    checks["initial_full_preset_all_stages_completed"] = (
        [s.get("name") for s in initial_stages] == ["minimal", "system", "power", "touch", "extras", "detail"]
        and sum(s.get("total", 0) for s in initial_stages) == 23
        and all(s.get("begun") is True and s.get("completed") is True and s.get("finished") is True
                and s.get("abandoned") is False and s.get("timed_out") == 0 and s.get("unsupported") == 0
                and s.get("successful") is True and s.get("responded") == s.get("total")
                for s in initial_stages))
    checks["all_issued_commands_answered_without_timeout_or_cancel"] = (
        commands["finished"] is True and commands["completed"] is True
        and commands["finish_reason"] == "duration_reached" and commands["preset"] == "full"
        and commands["total"] == commands["sent_count"] >= 23 and commands["not_sent_count"] == 0
        and commands["cancelled_count"] == commands["without_response_count"] == commands["awaiting_count"] == 0
        and commands["timed_out_count"] == commands["unsupported_count"] == commands["write_failed_count"] == 0
        and commands["responded_count"] == commands["sent_count"]
        and commands["results"] == {"response": commands["sent_count"]}
        and commands["detail_progress_frames"] > 0 and checks["initial_full_preset_all_stages_completed"])
    # Count scheduled pings from observed lifetime rather than hard-coding 50:
    # the clean 725-second v4 run produced 49 pongs with its final PING not
    # scheduled after duration shutdown.  Require response throughout the
    # active lifetime (allowing bridge latency near the endpoint report).
    checks["keepalive_all_answered_no_timeout"] = (
        keep["enabled"] is True and keep["pongs_ok"] >= 1 and keep["pong_timeouts"] == 0
        and keep["pongs_received"] == keep["pongs_ok"]
        and keep["pings_sent"] == keep["pongs_ok"] + int(bool(keep["pending_ping"])))
    checks["keepalive_last_pong_near_active_endpoint"] = (
        keep.get("last_pong_ok_since_start_ms", 0)
        >= (summary.get("active_duration_s", 0.0) - 30.0) * 1000.0)
    baseline, after, tracked = dyn.dynamic_model(run, checks, errors)
    generations = range(int(read(run / "simulated_mutations.json")["requested_generations"]) + 1)
    rows = [json.loads(x) for x in (path.parent / "telemetry.jsonl").read_text(encoding="utf-8").splitlines()]
    observations, freshness, state_map = dyn.validate_dynamic_samples(
        latest, rows, baseline, after, errors, checks, boundary=None)
    checks["collector_1_6_final_periodic_counts_are_coherent"] = (
        (latest["telemetry"]["periodic_detail"].get("counts") or {}).get("failure_count") == 0
        and (latest["telemetry"]["periodic_detail"].get("counts") or {}).get("timeout_count") == 0
        and (latest["telemetry"]["periodic_detail"].get("counts") or {}).get("success_count")
            == sum((s.get("success_count") or 0) for s in latest["telemetry"]["periodic_detail"]["sources"].values()))
    screenshots = {}
    if args.evidence:
        ev = args.evidence.resolve()
        capture_checks, screenshots = base.validate_capture(ev, summary)
        capture_checks.pop("seven_real_pngs_same_size_and_hash", None)
        shots = screenshots["screens"]
        capture_checks["seven_real_pngs_dynamic_height_hashes_match_manifest_and_model"] = (
            len(shots) == 7 and all(s["png_ihdr"][0] == 1600 and 2200 <= s["png_ihdr"][1] <= 3000
                                   and s["sha_matches_manifest"] and s["sha_matches_model_screenshot"]
                                   and s["png_bytes"] > 100000 for s in shots)
            and len({s["png_sha256"] for s in shots}) == 7)
        checks.update(capture_checks)
        screenshots.update(dyn.captured_dynamic(ev, summary, state_map, observations, checks, errors, generations))
    else:
        checks["real_chrome_capture_supplied"] = False
    report = {
        "schema": "begonia-p331-dynamic-offline-acceptance/1",
        "provenance": "SIMULATED",
        "scope": "Disposable synthetic fixture values read by init.sim under qemu-user -> PTY -> actual Collector CLI1.6.0 periodic --detail-periodic on. This validator does not establish a browser capture; that is a separate, explicitly reported check. No device or hardware calibration claim.",
        "all_pass": None, "failed": [], "validation_errors": errors, "checks": checks,
        "session": {k: summary.get(k) for k in ("session", "duration_s", "active_duration_s", "frames_received",
                                                "close_reason", "protocol_version", "crc_errors", "bad_frames",
                                                "terminal_partial_frames", "simulated")},
        "commands": {k: commands.get(k) for k in ("total", "sent_count", "responded_count", "timed_out_count",
                                                  "unsupported_count", "detail_progress_frames", "finish_reason",
                                                  "cancelled_count", "write_failed_count", "awaiting_count", "results")},
        "terminal_boundary": boundary, "keepalive": keep, "dynamic_samples": observations,
        "freshness_rows_per_source": freshness,
        "periodic_final_counts": latest["telemetry"]["periodic_detail"].get("counts"),
        "periodic_final_sources": {k: {f: v.get(f) for f in (
            "period_s", "stale_after_s", "attempt_count", "success_count", "failure_count",
            "cancelled_count", "timeout_count", "invalid_sample_count", "write_failed_count",
            "deferred_count", "coalesced_count", "sample_seq", "freshness", "state")}
            for k, v in latest["telemetry"]["periodic_detail"]["sources"].items()},
        "harness": {"elapsed_s": result["elapsed_s"], "parameters": params, "bridge": result["bridge"],
                    "provenance": prov, "mutations": {
                        "applied": result["simulated_mutations"]["applied"],
                        "requested": read(run / "simulated_mutations.json").get("requested_generations")}},
        "capture": screenshots if args.evidence else None,
        "artifacts": {
            "session_summary_sha256": sha(path.read_bytes()),
            "telemetry_history_sha256": sha((path.parent / "telemetry.jsonl").read_bytes()),
            "latest_telemetry_sha256": sha((collector / "latest_telemetry.json").read_bytes()),
            "mutations_sha256": sha((run / "simulated_mutations.json").read_bytes()),
            "collector_source_sha256": sha((HERE.parents[1] / "usb_diag_collector/usb_diag_collector.py").read_bytes()),
            "periodic_source_sha256": sha((HERE.parents[1] / "usb_diag_collector/p330_periodic.py").read_bytes()),
            "boundary_source_sha256": sha((HERE.parents[1] / "usb_diag_collector/p331_boundary.py").read_bytes()),
            "validator_source_sha256": sha(HERE.read_bytes()),
        },
    }
    report["all_pass"] = (not errors) and all(v is True for v in checks.values())
    report["failed"] = [k for k, v in checks.items() if v is not True]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"all_pass": report["all_pass"], "failed": report["failed"],
                      "errors": errors[:6], "checks": len(checks), "session": report["session"],
                      "output": str(args.output)}, ensure_ascii=False, indent=2))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
