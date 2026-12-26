#!/usr/bin/env python3
"""Independently reduce a P3-C.30 host-only dynamic run to an acceptance JSON.

The fixture is a disposable fake proc/sys tree read by the production init
simulator.  Its synthetic display vectors are atomically changed by the harness.
This validator checks the persisted Collector history and, when supplied, the
real Chrome PNG/JSON captures.  It does not run a device command, open a device
port, or turn SIMULATED data into a hardware result.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
import p329_validate as base

FILES = {
    "WDT_DETAIL": ("proc/begonia_wdt_diag", "wdt", 5.0),
    "REGULATOR_DETAIL": ("proc/begonia_regulator_diag", "regulator", 30.0),
    "BATTERY_DETAIL": ("sys/kernel/begonia_power/battery_diag", "battery", 10.0),
    "MT6360": ("proc/begonia_mt6360_diag", "mt6360", 10.0),
    "VBIF": ("sys/kernel/begonia_power/battery_diag", "vbif", 10.0),
    "TOUCH_DETAIL": ("proc/begonia_touch_diag", "touch", 2.0),
    "ANDROID_OBS": ("proc/begonia_android_obs", "android_obs", 15.0),
}
MUTATED = {
    "proc/begonia_wdt_diag", "sys/kernel/begonia_power/battery_diag",
    "proc/begonia_touch_diag", "proc/begonia_mt6360_diag",
}
VECTORS = (
    (3962, -180000, 2734, 260, 45800),
    (3948, -90000, 2728, 268, 44600),
    (3956, 60000, 2739, 255, 46100),
    (3975, -250000, 2742, 250, 47000),
)
ORDER = ("WDT_DETAIL", "REGULATOR_DETAIL", "BATTERY_DETAIL", "MT6360",
         "VBIF", "TOUCH_DETAIL", "ANDROID_OBS")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def compact_sample(sample, key):
    """Check wire/decoder coherence and return only useful mock observations."""
    length = len(sample.get("raw", "").encode("utf-8"))
    summary = ((sample.get("decoded") or {}).get("summary") or {})
    checks = {
        "complete_valid": sample.get("kind") in ("initial", "periodic")
            and sample.get("state") == "complete" and sample.get("complete") is True
            and sample.get("assembled") is True and sample.get("errno") == 0
            and sample.get("validity", {}).get("flag") == "VALID"
            and sample.get("validity", {}).get("valid") is True
            and sample.get("validity", {}).get("raw_bytes_complete") is True
            and sample.get("validity", {}).get("capture_complete") is True
            and sample.get("simulated") is True,
        "raw_integrity": isinstance(sample.get("raw"), str)
            and sha(sample["raw"].encode("utf-8")) == sample.get("raw_sha256")
            and length == sample.get("raw_length")
            and sample.get("chunks", {}).get("whole_crc_ok") is True
            and sample.get("chunks", {}).get("missing_count") == 0,
        "logical_source_and_kind": str(sample.get("source", "")).endswith("/" + FILES[key][0])
            and (sample.get("decoded") or {}).get("kind") == FILES[key][1],
    }
    return checks, summary


def semantic(key, generation, summary):
    """Expected synthetic values.  Values are display vectors, not calibration."""
    g, v = generation, {}
    if key == "WDT_DETAIL":
        v = {"ping_count": 42 + 3 * g, "last_ping_ms": 123456 + 17000 * g}
        got = {k: summary.get(k) for k in v}
        return v, got, got == v
    if key in ("BATTERY_DETAIL", "VBIF"):
        voltage, current, vbif, temp, ntc = VECTORS[(max(g, 1) - 1) % len(VECTORS)]
        view = summary if key == "VBIF" else summary.get("vbif", {})
        nt = summary.get("ntc", {})
        if key == "VBIF":
            view = summary.get("vbif", {})
        expected = {"vbif_measured_mv": vbif,
                    "vbif_measured_status": "MEASURED_VALID", "vbif_nominal_mv": 2800,
                    "ntc_resistance_ohm": ntc, "ntc_temp_tenths": temp,
                    "calibration": "not_calibrated",
                    "vbif_measurement_quality": "measured_vendor_ratio_conversion_no_per_die_calibration"}
        got = {"vbif_measured_mv": view.get("measured_mv"),
               "vbif_measured_status": view.get("measured_status"),
               "vbif_nominal_mv": view.get("nominal_mv"),
               "ntc_resistance_ohm": nt.get("resistance_ohm_measured"),
               "ntc_temp_tenths": nt.get("temp_tenths_measured"),
               "calibration": summary.get("calibration") if key == "VBIF" else summary.get("calibration_state"),
               "vbif_measurement_quality": view.get("measurement_quality")}
        if key == "BATTERY_DETAIL":
            expected.update({"voltage_mv": voltage, "current_uA": current})
            got.update({"voltage_mv": summary.get("voltage_mv"), "current_uA": summary.get("current_uA")})
        return expected, got, got == expected
    if key == "TOUCH_DETAIL":
        # Generation zero is the explicit initial DOWN vector.  Positive
        # generations follow the synthetic display sequence in the harness.
        if g == 0:
            expected = {"state": "DOWN", "points": 1, "x": 412, "y": 908, "frames": 17, "touches": 8,
                        "up": 0, "down": 1, "last_points": 1, "real_touch": True,
                        "stages": 18, "ladder_steps": 18, "steps_ok": 18}
        else:
            x = 422 + ((g - 1) * 17) % 400
            y = 900 - ((g - 1) * 13) % 350
            up = g % 2 == 1
            expected = {"state": "UP" if up else "DOWN", "points": 0 if up else 1,
                        "x": x, "y": y, "frames": 17 + 2 * g, "touches": 8 + g,
                        "up": g if up else g - 1, "down": 0 if up else 1,
                        "last_points": 0 if up else 1, "real_touch": True,
                    "stages": 18, "ladder_steps": 18, "steps_ok": 18}
        touch, events = summary.get("touch", {}), summary.get("events", {})
        coords = summary.get("last_coords", {})
        got = {"state": touch.get("state"), "points": touch.get("points"),
               "x": summary.get("position", {}).get("x"), "y": summary.get("position", {}).get("y"),
               "frames": events.get("frames"), "touches": events.get("touches"),
               "up": touch.get("up"), "down": touch.get("down"), "last_points": coords.get("points"),
               "real_touch": summary.get("real_touch"), "stages": len(summary.get("stages", [])),
               "ladder_steps": len(summary.get("ladder_steps", [])),
               "steps_ok": sum(x.get("ok") is True for x in summary.get("ladder_steps", []))}
        return expected, got, got == expected and summary.get("state") == "real_touch"
    if key == "MT6360":
        online = g % 2 == 0
        expected = {"state": "READY", "online": online, "present": online}
        vbus = summary.get("vbus", {})
        got = {"state": summary.get("state"), "online": vbus.get("online"), "present": vbus.get("present")}
        return expected, got, got == expected
    if key == "REGULATOR_DETAIL":
        expected = {"regulators": 44, "relations": 44, "registered": 301, "format": "begonia-regulator-diag-v1"}
        got = {"regulators": summary.get("regulators_listed"), "relations": len(summary.get("relations", [])),
               "registered": summary.get("registered"), "format": summary.get("format")}
        return expected, got, got == expected and summary.get("end_marker_seen") is True
    expected = {"stage_count": 1, "records_count": 1, "stage": "early"}
    got = {"stage_count": summary.get("stage_count"), "records_count": summary.get("records_count"),
           "stage": summary.get("stages", [{}])[0].get("name")}
    return expected, got, got == expected


def dynamic_model(run, checks, errors):
    manifest = read(run / "fixture_manifest.json")
    mutations = read(run / "simulated_mutations.json")
    baseline = {p: {"sha256": v["sha256"], "bytes": v["bytes"]}
                for p, v in manifest["files"].items()}
    tracked = {p: v["sha256"] for p, v in baseline.items()}
    after, by_rel, requested = {}, defaultdict(list), mutations.get("requested_generations")
    gens_seen = defaultdict(int)
    for ev in mutations.get("events", []):
        rel, gen = ev["disposable_relative_path"], ev["generation"]
        coherent = (ev.get("simulated") is True and ev.get("mock_fixture") is True
                    and ev.get("atomic_replace") is True and rel in MUTATED
                    and tracked.get(rel) == ev.get("before_sha256")
                    and ev.get("after_sha256") != ev.get("before_sha256")
                    and isinstance(ev.get("after_bytes"), int) and ev["after_bytes"] > 0)
        if not coherent:
            errors.append("incoherent mutation event %s generation %s" % (rel, gen))
        tracked[rel] = ev.get("after_sha256")
        gens_seen[gen] += 1
        after[str(gen) + ":" + rel] = ev["after_sha256"]
        by_rel[rel].append(gen)
    fixed = {"schema": "begonia-p330-simulated-fixture-mutations/1",
             "simulated": True, "mock_fixture": True, "atomic_replace": True,
             "requested_generations": mutations.get("requested_generations"),
             "thread_alive": False, "error": mutations.get("error")}
    checks["dynamic_run_declared_only"] = (
        manifest.get("scenario") == "rich-dynamic" and manifest.get("provenance") == "MOCK_FIXTURE"
        and mutations.get("schema") == "begonia-p330-simulated-fixture-mutations/1"
        and all(mutations.get(k) == v for k, v in fixed.items()))
    checks["all_requested_mutations_atomic_and_coherent"] = (
        not errors and isinstance(requested, int) and requested >= 4
        and len(mutations.get("events", [])) == 4 * requested
        and set(gens_seen) == set(range(1, requested + 1))
        and all(n == len(MUTATED) for n in gens_seen.values())
        and all(by_rel[r] == list(range(1, requested + 1)) for r in MUTATED))
    disk_ok = True
    for rel, expected_sha in tracked.items():
        path = run / "fixture/root" / rel
        disk_ok = disk_ok and path.is_file() and not path.is_symlink() and sha(path.read_bytes()) == expected_sha
    checks["fake_tree_final_files_match_mutation_chain"] = disk_ok
    return baseline, after, tracked


def validate_dynamic_samples(latest, rows, baseline, after, errors, checks):
    state_map = defaultdict(lambda: defaultdict(list))
    for k, v in baseline.items():
        state_map[k][v["sha256"]].append(0)
    for item, h in after.items():
        gen, rel = item.split(":", 1)
        state_map[rel][h].append(int(gen))
    found = defaultdict(dict)
    freshness = defaultdict(Counter)
    for row in rows:
        pd = row["telemetry"].get("periodic_detail") or {}
        for key, src in pd.get("sources", {}).items():
            freshness[key][src.get("freshness")] += 1
            sample = src.get("last_success")
            if isinstance(sample, dict):
                found[key][(sample.get("host_receive_mono_s"), sample.get("raw_sha256"))] = sample
    observations, stats, wire_checks_ok, semantic_ok = {}, {}, True, True
    for key in ORDER:
        rel, kind, period = FILES[key]
        records = sorted(found[key].values(), key=lambda s: (float(s.get("host_receive_mono_s") or 0), s.get("sample_seq") or 0))
        periodic = [s for s in records if s.get("kind") == "periodic"]
        hashes, generations, snapshots = Counter(), set(), []
        for sample in records:
            wire, summary = compact_sample(sample, key)
            wire_checks_ok = wire_checks_ok and all(wire.values())
            h = sample["raw_sha256"]
            hashes[h] += 1
            allowed = state_map[rel].get(h, [])
            if not allowed:
                errors.append("%s observed undeclared mock state %s" % (key, h))
                continue
            generations.update(allowed)
            # A repeating electrical vector is identical for g and g+4.
            # Evaluate the semantic vector with the representative generation.
            representative = allowed[-1] if allowed[0] == 0 else allowed[0]
            expected, got, ok = semantic(key, representative, summary)
            semantic_ok = semantic_ok and ok
            if not ok:
                errors.append("%s generation %s semantic mismatch: %s != %s" %
                              (key, allowed, got, expected))
            snapshots.append({"kind": sample.get("kind"), "round": sample.get("round"),
                              "sample_seq": sample.get("sample_seq"), "host_receive_mono_s": sample.get("host_receive_mono_s"),
                              "raw_sha256": h, "generation_classes": allowed, "got": got, "expected": expected})
        # New decoded fields are read from the literal final source snapshot too.
        top = latest["interfaces"].get(key) or {}
        top_ok = (top.get("raw_sha256") in hashes and top.get("state") == "complete"
                  and top.get("complete") is True and (top.get("decoded") or {}).get("kind") == kind
                  and sha((top.get("raw") or "").encode("utf-8")) == top.get("raw_sha256"))
        if records and not top_ok:
            errors.append("%s latest interface disagrees with validated periodic sample" % key)
        obj = {"observed_successes_total": len(records), "periodic_successes_observed": len(periodic),
               "distinct_raw_states": len(hashes), "hash_sample_counts": dict(hashes),
               "representative_generations": sorted(generations),
               "pages_share_latest_interface": top_ok, "first": snapshots[0] if snapshots else None,
               "last": snapshots[-1] if snapshots else None}
        observations[key] = obj
        stats[key] = {"periodic": len(periodic), "distinct_hashes": len(hashes),
                      "generations": sorted(generations), "top_ok": top_ok}
    sources = latest["telemetry"]["periodic_detail"]["sources"]
    expected_periods = {k: v[2] for k, v in FILES.items()}
    checks["periodic_validated_and_enabled_for_all_sources"] = (
        latest["telemetry"]["periodic_detail"].get("schema") == "begonia-usbdiag-periodic-detail/1"
        and latest["telemetry"]["periodic_detail"].get("enabled") is True
        and latest["telemetry"]["periodic_detail"].get("mode") == "on"
        and set(sources) == set(ORDER)
        and all(sources[k].get("enabled") is True and sources[k].get("period_s") == expected_periods[k]
                # The scheduler may legitimately cancel a pending periodic
                # sample at host duration end.  It is not a failed sample and
                # no other failure class is accepted, especially not timeout.
                and sources[k].get("success_count", 0) >= 3
                and sources[k].get("failure_count") == sources[k].get("cancelled_count")
                and sources[k].get("timeout_count") == 0
                and sources[k].get("write_failed_count") == 0
                and sources[k].get("invalid_sample_count") == 0
                for k in ORDER))
    checks["every_source_really_resampled_with_valid_crc_history"] = (
        wire_checks_ok and semantic_ok and all(v["periodic"] >= 2 for v in stats.values())
        and all(v["top_ok"] for v in stats.values()))
    # At least several distinct changes must cross the Collector boundary for
    # every mutable source.  MT6360 has two intentionally alternating states.
    checks["synthetic_changes_observed_on_each_mutable_source"] = (
        stats["WDT_DETAIL"]["distinct_hashes"] >= 4 and stats["BATTERY_DETAIL"]["distinct_hashes"] >= 3
        and stats["VBIF"]["distinct_hashes"] >= 3 and stats["TOUCH_DETAIL"]["distinct_hashes"] >= 4
        and stats["MT6360"]["distinct_hashes"] >= 2)
    checks["fresh_and_stale_ages_were_both_persisted"] = (
        all(freshness[k].get("fresh", 0) > 0 for k in ORDER)
        and all(freshness[k].get("stale", 0) > 0 for k in ("WDT_DETAIL", "TOUCH_DETAIL")))
    # The closed-session final view must not keep presenting last values as live/fresh.
    checks["closed_session_marks_all_sources_session_closed"] = (
        latest["telemetry"]["periodic_detail"].get("finished") is True
        and all(sources[k].get("freshness") == "session_closed" and sources[k].get("state") == "finished"
                for k in ORDER))
    return observations, {k: dict(v) for k, v in freshness.items()}, state_map


def captured_dynamic(evidence, summary, state_map, observations, checks, errors):
    """Read the model actually served during each real-Chrome capture."""
    manifest = read(evidence / "capture-manifest.json")
    screens = []
    for ident in ("hello", "t30", "t60", "t120", "t300", "t600", "end"):
        v = manifest["slots"][ident]
        d = read(evidence / v["json"])
        status = d["status"]
        sampling = status.get("sampling") or {}
        src = sampling.get("sources") or []
        rows = {}
        for x in src:
            sample = x.get("last_success")
            if not isinstance(sample, dict):
                continue
            rows[x.get("key")] = {
                "hash": sample.get("raw_sha256"), "kind": sample.get("kind"),
                "round": sample.get("round"), "rx": sample.get("host_receive_mono_s"),
                "freshness": x.get("freshness"), "display_freshness": x.get("display_freshness"),
                "has_value": x.get("has_value"), "usable": x.get("usable"),
                "decoded_summary": (sample.get("decoded") or {}).get("summary")}
        screens.append({"slot": ident, "dashboard_version": status.get("dashboard_version"),
                        "collector_target": status.get("collector_version_target"),
                        "state": status.get("state"), "sampling_available": sampling.get("available") is True,
                        "validated": sampling.get("validated") is True, "session": sampling.get("session"),
                        "sources": rows})
    checks["captured_api_is_version_3_2_with_periodic_sampling"] = (
        all(s["dashboard_version"] == "3.2.0" and s["collector_target"] == "1.5.0" for s in screens)
        and screens[-1]["sampling_available"] and screens[-1]["validated"])
    late = [screens[4], screens[5], screens[6]]
    checks["six_hundred_and_end_views_expose_all_seven_periodic_sources"] = all(
        set(s["sources"]) == set(ORDER)
        and all(s["sources"][k]["has_value"] is True and s["sources"][k]["hash"] for k in ORDER)
        for s in late)
    valid_display = {"FRESH", "STALE"}
    checks["captured_freshness_chips_are_explicit"] = all(
        s["sources"][k]["display_freshness"] in valid_display for s in screens[3:] for k in ORDER)
    # Compare each rendered sampling source against the declared state machine;
    # this is the model exposed to the page, not merely bytes present in a log.
    model_hashes = defaultdict(set)
    for screen in screens:
        for key, v in screen["sources"].items():
            rel = FILES[key][0]
            allowed = state_map[rel].get(v["hash"], [])
            if not allowed:
                errors.append("capture %s %s has undeclared raw state" % (screen["slot"], key))
                continue
            model_hashes[key].add(v["hash"])
            g = allowed[-1] if allowed[0] == 0 else allowed[0]
            _, _, ok = semantic(key, g, v["decoded_summary"] or {})
            if not ok:
                errors.append("capture %s %s decoded mock value mismatch" % (screen["slot"], key))
    checks["capture_json_exposes_changed_rendered_values"] = (
        len(model_hashes["WDT_DETAIL"]) >= 2 and len(model_hashes["BATTERY_DETAIL"]) >= 2
        and len(model_hashes["VBIF"]) >= 2 and len(model_hashes["TOUCH_DETAIL"]) >= 2
        and len(model_hashes["MT6360"]) >= 2)
    final = screens[-1]
    checks["terminal_capture_keeps_values_but_marks_not_live"] = (
        final["sampling_available"] and all(final["sources"][k]["display_freshness"] == "STALE" for k in ORDER))
    return {"dashboard_model_screens": screens,
            "capture_distinct_hashes_per_source": {k: len(v) for k, v in model_hashes.items()}}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("run", type=Path)
    ap.add_argument("output", type=Path)
    ap.add_argument("--evidence", type=Path)
    ap.add_argument("--min-active-s", type=float, default=600.0)
    args = ap.parse_args(argv)
    run = args.run.resolve()
    collector = run / "collector"
    result, errors = read(run / "longrun_result.json"), []
    latest = read(collector / "latest_telemetry.json")
    checks = {}
    prov = result["provenance"]
    params = result["parameters"]
    checks["only_host_side_simulated_fixture"] = (
        result["schema"] == "begonia-p330-offline-dynamic-longrun/1"
        and prov.get("simulated") is True and prov.get("dynamic_simulated_fixture") is True
        and all(prov.get(k) is False for k in ("real_device", "kernel_boot", "display", "usb_hardware"))
        and prov.get("transport") == "POSIX_PTY_SIMULATION" and prov.get("runtime") == "QEMU_USER"
        and prov.get("fixture_scenario") == "rich-dynamic" and latest.get("simulated") is True
        and latest.get("evidence_class") == "SIMULATED"
        and params.get("dynamic") is True and params.get("device_timeout_s") == 1800
        and params.get("host_timeout_s") == 900)
    checks["collector_clean_exit_first"] = (
        result["exit"].get("collector_exited_first") is True and not result["exit"].get("mutation_error")
        and prov.get("collector_exit_code") == 0 and result["simulated_mutations"].get("error") is None)
    paths = sorted(collector.glob("session_*/session_summary.json"))
    summaries = [read(p) for p in paths]
    accepted = [s for s in summaries if s.get("hello_received") is True and s.get("simulated") is True]
    if len(accepted) != 1:
        raise SystemExit("expected exactly one accepted simulated session, got %d" % len(accepted))
    summary = accepted[0]
    checks["single_session_long_active_capture"] = (
        summary["protocol_version"] == "3" and summary["hello_received"] is True
        and summary["crc_errors"] == 0 and summary["bad_frames"] == 0
        and summary["close_reason"] == "duration_reached" and summary["duration_s"] >= args.min_active_s
        and summary["active_duration_s"] >= args.min_active_s)
    commands, keep = summary["commands"], summary["keepalive"]
    checks["initial_full_preset_all_answered_cleanly"] = (
        (commands["total"], commands["sent_count"], commands["responded_count"],
         commands["timed_out_count"], commands["unsupported_count"]) == (23, 23, 23, 0, 0)
        and commands["finished"] is True and commands["detail_progress_frames"] > 0)
    checks["keepalive_all_answered_no_timeout"] = (
        keep["enabled"] is True and keep["pongs_ok"] >= 50 and keep["pong_timeouts"] == 0
        and keep["pongs_received"] == keep["pongs_ok"]
        and keep["pings_sent"] == keep["pongs_ok"] + int(bool(keep["pending_ping"])))
    baseline, after, tracked = dynamic_model(run, checks, errors)
    rows = [json.loads(x) for x in (paths[0].parent / "telemetry.jsonl").read_text(encoding="utf-8").splitlines()]
    observations, freshness, state_map = validate_dynamic_samples(latest, rows, baseline, after, errors, checks)
    screenshots = {}
    if args.evidence:
        ev = args.evidence.resolve()
        capture_checks, screenshots = base.validate_capture(ev, summary)
        checks.update(capture_checks)
        capture_model = captured_dynamic(ev, summary, state_map, observations, checks, errors)
        screenshots.update(capture_model)
    else:
        checks["real_chrome_capture_supplied"] = False
    report = {
        "schema": "begonia-p330-dynamic-offline-acceptance/1",
        "provenance": "SIMULATED", "scope": "disposable synthetic fixture values read by init.sim under qemu-user -> PTY -> actual Collector CLI1.5 --detail-periodic on -> production Dashboard3.2 -> real Chrome; no device",
        "all_pass": None, "failed": [], "validation_errors": errors, "checks": checks,
        "session": {k: summary.get(k) for k in ("session", "duration_s", "active_duration_s", "frames_received",
                                                "close_reason", "protocol_version", "crc_errors", "bad_frames", "simulated")},
        "commands": {k: commands.get(k) for k in ("total", "sent_count", "responded_count", "timed_out_count",
                                                  "unsupported_count", "detail_progress_frames", "finish_reason")},
        "keepalive": keep, "dynamic_samples": observations,
        "freshness_rows_per_source": freshness,
        "periodic_final_counts": latest["telemetry"]["periodic_detail"].get("counts"),
        "periodic_final_sources": {k: {f: v.get(f) for f in ("period_s", "stale_after_s", "attempt_count", "success_count",
                                                               "failure_count", "cancelled_count", "deferred_count", "coalesced_count",
                                                               "sample_seq", "attempt_seq", "freshness", "state")}
                                                    for k, v in latest["telemetry"]["periodic_detail"]["sources"].items()},
        "harness": {"elapsed_s": result["elapsed_s"], "parameters": params, "bridge": result["bridge"],
                    "provenance": prov, "mutations": {"applied": result["simulated_mutations"]["applied"],
                                                       "requested": read(run / "simulated_mutations.json").get("requested_generations")}},
        "capture": screenshots if args.evidence else None,
        "artifacts": {"session_summary_sha256": sha(paths[0].read_bytes()), "telemetry_history_sha256": sha((paths[0].parent / "telemetry.jsonl").read_bytes()),
                      "latest_telemetry_sha256": sha((collector / "latest_telemetry.json").read_bytes()),
                      "mutations_sha256": sha((run / "simulated_mutations.json").read_bytes()),
                      "collector_source_sha256": sha((HERE.parents[1] / "usb_diag_collector/usb_diag_collector.py").read_bytes()),
                      "periodic_source_sha256": sha((HERE.parents[1] / "usb_diag_collector/p330_periodic.py").read_bytes()),
                      "validator_source_sha256": sha(HERE.read_bytes())},
    }
    report["all_pass"] = (not errors) and all(v is True for v in checks.values())
    report["failed"] = [k for k, v in checks.items() if v is not True]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"all_pass": report["all_pass"], "failed": report["failed"], "errors": errors[:4],
                      "checks": len(checks), "session": report["session"], "stats": {k: {x: y for x, y in v.items() if x != "generations"}
                      for k, v in ((k, {"periodic": o["periodic_successes_observed"], "hashes": o["distinct_raw_states"], "top": o["pages_share_latest_interface"]}) for k, o in observations.items())},
                      "output": str(args.output)}, ensure_ascii=False, indent=2))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
