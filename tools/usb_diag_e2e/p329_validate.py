#!/usr/bin/env python3
"""Reduce one offline P3-C.29 long run to an explicit acceptance report.

This is deliberately independent of the simulator's success exit code.  It
checks the persisted production Collector session and, for a captured run,
the PNG/JSON pairs written by Chrome through the production Dashboard.
Nothing here opens a serial port, starts a browser, or touches a device.
"""

import argparse
import hashlib
import json
import re
import struct
import sys
from pathlib import Path


INTERFACES = {
    "WDT_DETAIL": ("proc/begonia_wdt_diag", "wdt", "/proc/begonia_wdt_diag"),
    "REGULATOR_DETAIL": ("proc/begonia_regulator_diag", "regulator", "/proc/begonia_regulator_diag"),
    "BATTERY_DETAIL": ("sys/kernel/begonia_power/battery_diag", "battery", "/sys/kernel/begonia_power/battery_diag"),
    "MT6360": ("proc/begonia_mt6360_diag", "mt6360", "/proc/begonia_mt6360_diag"),
    "VBIF": ("sys/kernel/begonia_power/battery_diag", "vbif", "/sys/kernel/begonia_power/battery_diag"),
    "TOUCH_DETAIL": ("proc/begonia_touch_diag", "touch", "/proc/begonia_touch_diag"),
    "ANDROID_OBS": ("proc/begonia_android_obs", "android_obs", "/proc/begonia_android_obs"),
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_raw(scenario, key, item, fixture):
    """Return facts for one interface.  A valid transfer != healthy hardware."""
    raw = item["raw"].encode("utf-8") if isinstance(item.get("raw"), str) else b""
    transferred = (
        item["state"] == "complete"
        and item["complete"] is True
        and item["assembled"] is True
        and item["raw_available"] is True
        and item["truncated"] in (False, 0)
        and item["validity"].get("capture_complete") is True
        and item["validity"].get("raw_bytes_complete") is True
        and item["validity"].get("device_complete") is True
    )
    if fixture is None:
        return {
            "complete_transfer": False, "present": False, "state": item["state"],
            "raw_available": item["raw_available"], "validity": item["validity"],
            "errors": item.get("errors"), "reason": item.get("reason"),
            "absent_consistent": item["raw_available"] is False and item["complete"] is False
                                  and item["state"] in ("unavailable", "absent")
                                  and item["validity"].get("flag") == "ABSENT"
                                  and item.get("errno") == -2 and not item.get("raw"),
        }
    expected_sha = digest(fixture)
    logical_path = INTERFACES[key][2]
    return {
        "complete_transfer": transferred,
        "present": bool(item["present"]) and item["present"] in (True, 1),
        "state": item["state"], "raw_bytes": len(raw),
        "raw_sha256": digest(raw), "expected_mock_sha256": expected_sha,
        "equals_mock_fixture": raw == fixture and item.get("raw_sha256") == expected_sha,
        "raw_length_matches": item.get("raw_length") == len(raw),
        "source_matches_requested": bool(item.get("source")) and item.get("source") == item.get("requested_source")
                                      and item["source"].endswith(logical_path),
        "validity_flag": item["validity"].get("flag"),
        "decoded_kind": item["decoded"].get("kind"),
        "decoded_summary_keys": sorted(item["decoded"].get("summary", {})),
        "simulated": item["simulated"],
    }


def semantic(scenario, items):
    """Check the exact healthy/degraded distinction intended by each mock."""
    summaries = {k: ((v.get("decoded") or {}).get("summary") or {}) for k, v in items.items()}
    wdt, reg, bat = summaries["WDT_DETAIL"], summaries["REGULATOR_DETAIL"], summaries["BATTERY_DETAIL"]
    mt, touch, android = summaries["MT6360"], summaries["TOUCH_DETAIL"], summaries["ANDROID_OBS"]
    if scenario == "missing":
        return {
            "present_regulator_still_healthy": reg.get("regulators_listed") == 44 and reg.get("end_marker_seen") is True,
            "no_touch_data_invented": not touch,
        }
    # VBIF is the dedicated view of the same battery_diag capture; its
    # decoder namespaces the voltage facts under "vbif".
    vbif = summaries["VBIF"].get("vbif", {})
    healthy = scenario in ("rich", "unbound", "missing")
    if scenario in ("rich", "unbound"):
        c = {
            "watchdog_configured_real_counters": wdt.get("state") == "CONFIGURED" and wdt.get("registered") is True
                and wdt.get("timeout_state") == "real" and wdt.get("timeleft_state") == "real" and wdt.get("timeleft_s") == 7
                and wdt.get("ping_count_state") == "real" and wdt.get("ping_count") == 42,
            "battery_calibration_honestly_unavailable": bat.get("calibrated") is False
                and not bat.get("soc", {}).get("calibrated")
                and "provisional" in bat.get("soc", {}).get("ocv_quality", "")
                and "uncalibrated" in bat.get("soc", {}).get("coulomb_quality", "")
                and bat.get("voltage_mv") == 3975 and bat.get("current_uA") == -250000,
            "vbif_distinguishes_nominal_and_measured": vbif.get("nominal_mv") == 2800
                and vbif.get("measured_mv") == 2742 and vbif.get("nominal_is_measurement") is False
                and vbif.get("measured_status") == "MEASURED_VALID" and "no_per_die_calibration" in vbif.get("measurement_quality", ""),
        }
    else:
        c = {
            "watchdog_no_callback_timeleft_unknown": wdt.get("registered") is True and wdt.get("timeout_state") == "real"
                and wdt.get("timeleft_state") == "unknown" and wdt.get("timeleft_s") is None
                and wdt.get("timeleft_known") is False and wdt.get("ping_count") == 42,
            "battery_no_sample_not_zero": bat.get("driver_ready") is False and bat.get("calibration") == "not_calibrated"
                and bat.get("voltage_mv") is None and bat.get("current_uA") is None and bat.get("calibrated") is False,
            "vbif_unavailable_negative_errno_preserved": vbif.get("measured_status") == "UNAVAILABLE"
                and vbif.get("measured_errno") == -19 and vbif.get("measured_mv") is None,
        }
    if scenario in ("rich", "unbound"):
        c["mt6360_identity_and_vbus_available"] = mt.get("state") == "READY"
        c["ntc_measured_distinct_from_nominal"] = bat.get("ntc", {}).get("measured_status") == "MEASURED_VALID" \
            and bat.get("ntc", {}).get("temp_tenths_measured") == 250 \
            and bat.get("ntc", {}).get("temp_tenths_nominal") == 280
        c["regulator_long_output_fully_decoded"] = reg.get("regulators_listed") == 44 \
            and reg.get("registered") == 301 and len(reg.get("relations", [])) == 44 \
            and reg.get("end_marker_seen") is True and reg.get("format") == "begonia-regulator-diag-v1"
        c["android_observer_evidence"] = android.get("stage_count", 0) >= 1 and android.get("records_count", 0) >= 1
    if scenario in ("rich", "faults", "unbound"):
        c["touch_18_ladder_rows_all_decoded"] = len(touch.get("ladder_steps", [])) == 18 \
            and not touch.get("ladder_missing") and touch.get("ladder_seen") == ["T%02d" % i for i in range(18)]
        c["touch_18_legacy_stages_all_decoded"] = len(touch.get("stages", [])) == 18 \
            and [s.get("stage") for s in touch.get("stages", [])] == ["T%02d" % i for i in range(18)]
    if scenario == "rich":
        c.update({
            "touch_real_touch_state_from_events": touch.get("state") == "real_touch" and touch.get("real_touch") is True
                and touch.get("driver_bound") is True and touch.get("chip_valid") is True
                and touch.get("chip_state") == "valid" and touch.get("trim") == "3"
                and touch.get("last_coords") == {"x": 412, "y": 908, "points": 1, "none": False},
            "touch_steps_drive_dashboard": sum(x.get("ok") is True for x in touch.get("ladder_steps", [])) == 18,
        })
    elif scenario == "faults":
        c.update({
            "mt6360_mismatch_not_ready": mt.get("state") == "UNKNOWN"
                and mt.get("chip_id", {}).get("vendor_valid") is False
                and mt.get("chip_id", {}).get("status") == "MISMATCH"
                and mt.get("chip_id", {}).get("status_errno") == -19
                and mt.get("vbus", {}).get("online") is None and mt.get("vbus", {}).get("present") is None,
            "touch_all_ff_isolated": touch.get("state") == "all_ff" and touch.get("chip_state") == "all_ff"
                and touch.get("driver_bound") is True and touch.get("chip_valid") is False
                and touch.get("real_touch") is False and sum(x.get("ok") is True for x in touch.get("ladder_steps", [])) == 9,
            "android_unknown_stage_preserved": android.get("stage_count") == 1
                and android.get("stages", [{}])[0].get("name") == "UNKNOWN",
        })
    elif scenario == "unbound":
        c.update({
            "mt6360_healthy_control": mt.get("state") == "READY",
            "touch_unbound_with_18_observed_unknown_steps": touch.get("state") == "unbound" and touch.get("driver_bound") is False
                and touch.get("real_touch") is False and sum(x.get("ok") is True for x in touch.get("ladder_steps", [])) == 0
                and all(x.get("status") == "UNKNOWN" for x in touch.get("ladder_steps", [])),
        })
    elif scenario == "missing":
        c.update({
            "present_regulator_still_healthy": reg.get("regulators_listed") == 44 and reg.get("end_marker_seen") is True,
            "no_touch_data_invented": touch.get("state") is None,
        })
    return c


def validate_capture(evidence, summary):
    manifest = read(evidence / "capture-manifest.json")
    anchor = manifest["anchor"]
    slots = manifest["slots"]
    screens = []
    for name in ("hello", "t30", "t60", "t120", "t300", "t600", "end"):
        v = slots[name]
        png = (evidence / v["png"]).read_bytes()
        signature_ok = png[:8] == b"\x89PNG\r\n\x1a\n"
        w, h = struct.unpack(">II", png[16:24]) if signature_ok else (None, None)
        screen = read(evidence / v["json"])
        png_sha256 = digest(png)
        model_shot = screen.get("screenshot") or {}
        screens.append({
            "id": name, "state": v["state"], "provenance": v["provenance"],
            "scheduled_offset_s": v["scheduled_offset_s"], "actual_offset_s": v["actual_offset_s"],
            "capture_utc": v["capture_utc"], "png_bytes": len(png), "png_sha256": png_sha256,
            "json_bytes": (evidence / v["json"]).stat().st_size,
            "png_ihdr": [w, h], "sha_matches_manifest": digest(png) == v["sha256_png"],
            "sha_matches_model_screenshot": model_shot.get("file") == v["png"]
                and model_shot.get("width") == w and model_shot.get("height") == h
                and model_shot.get("bytes") == len(png) and model_shot.get("sha256") == png_sha256,
            "json_sha256": digest((evidence / v["json"]).read_bytes()),
            "sync_json_is_simulated": screen.get("provenance") == "SIMULATED" and screen.get("simulated") is True,
        })
    c = {
        # The accepted Collector session may be 001 on a clean first handshake
        # (rejected startup attempts can make it 002).  Bind the capture's
        # anchor to that actual finalized session rather than a run number.
        "capture_anchor_bound_to_accepted_session_valid": anchor["status"] == "ANCHORED" and anchor["valid"] is True
            and anchor["basis_kind"] == "utc" and anchor["session"] == summary["session"]
            and isinstance(anchor.get("hello_utc"), str) and anchor["hello_utc"].endswith("Z"),
        "capture_simulated_everywhere": manifest["provenance"] == "SIMULATED"
            and all(s["provenance"] == "SIMULATED" and s["sync_json_is_simulated"] for s in screens),
        "seven_real_pngs_same_size_and_hash": len(screens) == 7 and all(
            s["png_ihdr"] == [1600, 2203] and s["sha_matches_manifest"] and s["sha_matches_model_screenshot"]
            and s["png_bytes"] > 100000 for s in screens),
        "first_milestone_through_end_timing": all(
            s["state"] == ("end" if s["id"] == "end" else "captured") for s in screens)
            and screens[1]["actual_offset_s"] >= 30 and screens[2]["actual_offset_s"] >= 60
            and screens[3]["actual_offset_s"] >= 120 and screens[4]["actual_offset_s"] >= 300
            and screens[5]["actual_offset_s"] >= 600,
        "terminal_after_six_hundred_second_capture": screens[6]["actual_offset_s"] > screens[5]["actual_offset_s"],
    }
    return c, {"anchor": {k: anchor.get(k) for k in ("status", "valid", "basis_kind", "session", "clock_guard")},
               "screens": screens}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run", type=Path, help="offline harness output directory")
    ap.add_argument("output", type=Path, help="acceptance JSON destination")
    ap.add_argument("--evidence", type=Path, help="Chrome capture evidence directory (rich acceptance run)")
    ap.add_argument("--min-active-s", type=float, default=600.0)
    args = ap.parse_args(argv)
    run, outdir = args.run.resolve(), args.run.resolve() / "collector"
    result, fixture = read(run / "longrun_result.json"), read(run / "fixture_manifest.json")
    scenario = result["provenance"]["fixture_scenario"]
    latest = read(outdir / "latest_telemetry.json")
    sessions = [p / "session_summary.json" for p in outdir.glob("session_*") if (p / "session_summary.json").exists()]
    if len(sessions) != 1:
        raise SystemExit("expected one finalized accepted session, got %r" % sessions)
    session_path = sessions[0]
    summary = read(session_path)
    commands, keep = summary["commands"], summary["keepalive"]
    items = latest["interfaces"]
    raw = {}
    for key, (rel, kind, _) in INTERFACES.items():
        item = items[key]
        expected = None if scenario == "missing" and key != "REGULATOR_DETAIL" else (run / "fixture/root" / rel).read_bytes()
        raw[key] = check_raw(scenario, key, item, expected)
        raw[key]["expected_kind"] = kind
    present = {k: v for k, v in items.items() if k in INTERFACES}
    checks = {
        "simulated_not_hardware": result["provenance"]["simulated"] is True and result["provenance"]["real_device"] is False
            and result["provenance"]["kernel_boot"] is False and result["provenance"]["usb_hardware"] is False
            and latest["simulated"] is True and latest["evidence_class"] == "SIMULATED"
            and all(v.get("simulated") is True for v in raw.values() if v.get("present")),
        "real_collector_cli_clean_exit_first": result["exit"].get("collector_exited_first") is True
            and result["provenance"]["collector_exit_code"] == 0,
        "protocol3_handshake_crc_clean": summary["hello_received"] is True and summary["protocol_version"] == "3"
            and summary["crc_errors"] == 0 and summary["bad_frames"] == 0,
        "collector_graceful_duration_reached": summary["close_reason"] == "duration_reached",
        "all_23_full_commands_responded_no_timeout_or_unsupported": (
            commands["total"], commands["sent_count"], commands["responded_count"],
            commands["timed_out_count"], commands["unsupported_count"]) == (23, 23, 23, 0, 0)
            and commands["finished"] is True and commands["detail_progress_frames"] > 0,
        "keepalive_no_timeouts_all_sent_answered_or_one_pending": keep["enabled"] is True and keep["pong_timeouts"] == 0
            and keep["pongs_ok"] >= (50 if scenario == "rich" else 1)
            and keep["pings_sent"] == keep["pongs_ok"] + int(bool(keep["pending_ping"]))
            and keep["pongs_received"] == keep["pongs_ok"],
        "six_present_interfaces_transfer_complete_and_identical_to_mock": all(
            v["complete_transfer"] and v["equals_mock_fixture"] and v["raw_length_matches"] and v["present"]
            and v["source_matches_requested"] and v["decoded_kind"] == v["expected_kind"]
            and v["validity_flag"] == "VALID" for v in raw.values() if v.get("present")),
    }
    if scenario == "missing":
        checks["only_regulator_present_other_six_absent_no_raw"] = all(
            v["absent_consistent"] for k, v in raw.items() if k != "REGULATOR_DETAIL") \
            and raw["REGULATOR_DETAIL"]["present"] is True
    else:
        checks["all_seven_new_interfaces_present"] = all(v.get("present") for v in raw.values())
    checks.update(semantic(scenario, present))
    report = {
        "schema": "begonia-p329-offline-acceptance/1",
        "scenario": scenario, "provenance": "SIMULATED",
        "scope": "produced init.c simulator (init.sim, qemu-user) -> PTY -> actual Collector CLI -> production Dashboard; no device boot/hardware",
        "all_pass": None, "checks": checks, "raw": raw,
        "session": {k: summary.get(k) for k in ("duration_s", "active_duration_s", "frames_received", "close_reason",
                                              "protocol_version", "crc_errors", "bad_frames", "simulated")},
        "commands": {k: commands.get(k) for k in ("total", "sent_count", "responded_count", "timed_out_count",
                                                 "unsupported_count", "detail_progress_frames", "results", "finish_reason")},
        "keepalive": keep, "harness": result["provenance"], "harness_elapsed_s": result["elapsed_s"],
        "bridge": result["bridge"],
        "artifacts": {
            "init_sim_sha256": result["provenance"]["device_binary_sha256"],
            "session_summary_sha256": digest(session_path.read_bytes()),
            "latest_telemetry_sha256": digest((outdir / "latest_telemetry.json").read_bytes()),
            "collector_source_sha256": digest((Path(__file__).resolve().parents[1] / "usb_diag_collector/usb_diag_collector.py").read_bytes()),
            "decoder_source_sha256": digest((Path(__file__).resolve().parents[2] / "tools/usb_diag_collector/p329_detail.py").read_bytes()),
        },
    }
    if scenario == "rich":
        checks["single_session_active_at_least_threshold"] = summary["active_duration_s"] >= args.min_active_s \
            and summary["duration_s"] >= args.min_active_s
        if args.evidence:
            capture_checks, capture = validate_capture(args.evidence.resolve(), summary)
            checks.update(capture_checks)
            report["capture"] = capture
        elif args.min_active_s >= 600:
            checks["capture_required_for_rich_600_acceptance"] = False
    report["all_pass"] = all(v is True for v in checks.values())
    report["failed"] = [k for k, v in checks.items() if v is not True]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"scenario": scenario, "all_pass": report["all_pass"], "failed": report["failed"],
                      "session": report["session"], "commands": report["commands"],
                      "keepalive": {k: keep[k] for k in ("pings_sent", "pongs_ok", "pongs_received", "pong_timeouts", "pending_ping", "max_rtt_ms", "avg_rtt_ms", "busy_deferrals")},
                      "checks": len(checks), "output": str(args.output)}, ensure_ascii=False, indent=2))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
