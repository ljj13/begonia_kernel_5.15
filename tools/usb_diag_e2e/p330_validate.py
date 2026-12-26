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


def rendered_values(key, status):
    """Read the values actually exposed by the production dashboard model."""
    sections = status["diagnostics"]["sections"]
    metrics = lambda name: {m["key"]: m.get("value") for m in sections[name].get("metrics", [])}
    if key == "WDT_DETAIL":
        m = metrics("watchdog")
        return {"ping_count": m.get("pings"), "last_ping_ms": m.get("last_ping_ms")}
    if key == "BATTERY_DETAIL":
        m = metrics("battery")
        return {"voltage_mv": m.get("voltage_mv"), "current_uA": m.get("current_uA"),
                "calibration": m.get("calibration")}
    if key == "BATTERY_DIAG_RAW_ANALOG":
        # Dashboard 3.2 renders battery and VBIF/NTC together from the newest
        # complete BATTERY_DETAIL raw snapshot; a separate older VBIF snapshot
        # may still exist in the periodic scheduler's per-source history.
        m = metrics("analog")
        return {"vbif_measured_mv": m.get("vbif_mv_measured"),
                "vbif_measured_status": m.get("vbif_measured_status"),
                "vbif_nominal_mv": m.get("vbif_mv_nominal"),
                "vbif_calibration_status": m.get("vbif_calibration_status"),
                "ntc_resistance_ohm": m.get("ntc_resistance_ohm_measured"),
                "ntc_temp_tenths": m.get("temp_tenths_measured")}
    if key == "MT6360":
        m = metrics("mt6360")
        return {"state": m.get("state"), "vbus_present": m.get("vbus_present"),
                "charger_online": m.get("charger_online"), "chip_id_raw": m.get("chip_id_raw")}
    if key == "TOUCH_DETAIL":
        m = metrics("touch")
        match = re.search(r"x=(\d+), y=(\d+).*?points=(\d+)", str(m.get("coords", "")))
        x, y, points = (int(v) for v in match.groups()) if match else (None, None, None)
        return {"state": m.get("touch_phase"), "points": points, "x": x, "y": y,
                "frames": m.get("frames"), "touch_events": m.get("touch_events"),
                "touches": m.get("touches"), "up": m.get("touch_up"), "down": m.get("touch_down")}
    if key == "REGULATOR_DETAIL":
        s = sections["regulator"]
        return {"registered": metrics("regulator").get("registered"),
                "regulators_listed": len(s.get("regulators", [])),
                "relations": len(s.get("relations", []))}
    if key == "ANDROID_OBS":
        s = sections["android"]
        return {"row_count": s.get("row_count"), "rows_stored": len(s.get("rows", [])),
                "early_marker_rendered": any(
                    row.get("tag") == "#AOBS" and "STAGE" in row.get("cells", []) and "early" in row.get("cells", [])
                    for row in s.get("rows", []))}
    raise KeyError(key)


def rendered_expected(key, generation):
    """Synthetic values for one generation, in the same view as rendered_values."""
    g = generation
    if key == "WDT_DETAIL":
        return {"ping_count": 42 + 3 * g, "last_ping_ms": 123456 + 17000 * g}
    if key in ("BATTERY_DETAIL", "BATTERY_DIAG_RAW_ANALOG"):
        voltage, current, vbif, temp, ntc = VECTORS[(max(g, 1) - 1) % len(VECTORS)]
        if key == "BATTERY_DETAIL":
            return {"voltage_mv": voltage, "current_uA": current, "calibration": "not_calibrated"}
        return {"vbif_measured_mv": vbif, "vbif_measured_status": "MEASURED_VALID",
                "vbif_nominal_mv": 2800, "vbif_calibration_status": "not_factory_calibrated",
                "ntc_resistance_ohm": ntc, "ntc_temp_tenths": temp}
    if key == "MT6360":
        even = g % 2 == 0
        return {"state": "READY", "vbus_present": int(even),
                "charger_online": "online" if even else "offline", "chip_id_raw": "0x51"}
    if key == "TOUCH_DETAIL":
        if g == 0:
            return {"state": "DOWN", "points": 1, "x": 412, "y": 908, "frames": 17,
                    "touch_events": 17, "touches": 8, "up": 0, "down": 1}
        odd = g % 2 == 1
        frames = 17 + 2 * g
        return {"state": "UP" if odd else "DOWN", "points": 0 if odd else 1,
                "x": 422 + ((g - 1) * 17) % 400, "y": 900 - ((g - 1) * 13) % 350,
                "frames": frames, "touch_events": frames, "touches": 8 + g,
                "up": g if odd else g - 1, "down": 0 if odd else 1}
    if key == "REGULATOR_DETAIL":
        return {"registered": 301, "regulators_listed": 44, "relations": 44}
    if key == "ANDROID_OBS":
        return {"row_count": 8, "rows_stored": 8, "early_marker_rendered": True}
    raise KeyError(key)


def rendered_matches(key, allowed, status):
    got = rendered_values(key, status)
    candidates = {g: rendered_expected(key, g) for g in allowed}
    matched = [g for g, expected in candidates.items() if got == expected]
    return got, matched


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


def terminal_boundary(run, summary, latest, errors, checks):
    """Recognize one incomplete wire frame cut off by host-side duration end.

    It is not a complete but corrupt record, and it is not accepted as a
    successful sample.  The terminal event must explain the invalid current
    interface; all previously complete records must remain valid.
    """
    paths = list((run / "collector").glob("session_*/events.jsonl"))
    accepted = [p for p in paths if read(p.parent / "session_summary.json").get("session") == summary.get("session")]
    result = {"kind": "none", "wire_partial_count": None}
    if len(accepted) != 1:
        errors.append("terminal boundary: cannot identify accepted session events")
        return result
    events = [json.loads(line) for line in accepted[0].read_text(encoding="utf-8").splitlines()]
    bad = [(i, event) for i, event in enumerate(events) if event.get("event") == "BAD_FRAME"]
    if not events:
        errors.append("terminal boundary: empty event history")
        return result
    last = events[-1]
    fields, frame = last.get("fields") or {}, last.get("frame") or {}
    frame_type = fields.get("frame_type", "")
    names = {"VBIF_DECODED": "VBIF", "MT6360_DECODED": "MT6360", "ANDROID_OBS_DECODED": "ANDROID_OBS"}
    interface = names.get(frame_type, frame_type.removesuffix("_DECODED"))
    top = latest.get("interfaces", {}).get(interface) or {}
    boundary_ok = (
        len(bad) == 1 and bad[0][0] == len(events) - 1
        and fields.get("error") == "b3_length_mismatch" and last.get("partial_at_eof") is True
        and last.get("v3_error") == "b3_length_mismatch" and frame.get("crc_ok") is False
        and summary.get("crc_errors") == 1 and summary.get("bad_frames") == 1
        and summary.get("dropped_frames") == 0 and summary.get("close_reason") == "duration_reached"
        and top.get("state") == "invalid" and top.get("complete") is False
        and top.get("raw_available") is False and top.get("errors") == ["missing_end:duration_reached"])
    if not bad:
        result = {"kind": "clean_eof_observed", "wire_partial_count": 0}
    elif boundary_ok:
        result = {"kind": "one_terminal_partial_at_host_duration_stop", "wire_partial_count": 1,
                  "interface": interface, "frame_type": frame_type,
                  "error": fields["error"], "partial_at_eof": True, "frame_crc_ok": False,
                  "terminal_host_time": last.get("host_time"), "terminal_line_no": last.get("line_no"),
                  "session_event_rows": len(events), "top_interface_state": top.get("state"),
                  "top_interface_errors": top.get("errors"),
                  "explanation": "The host ended the simulated session mid-frame. This is not a completed corrupt sample; valid periodic history is retained."}
    else:
        errors.append("terminal boundary: bad-frame history or final partial interface is not the recognized EOF case")
    checks["wire_errors_are_absent_or_exactly_one_terminal_partial"] = bool(boundary_ok or not bad)
    return result


def validate_dynamic_samples(latest, rows, baseline, after, errors, checks, boundary=None):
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
        top_complete = (top.get("raw_sha256") in hashes and top.get("state") == "complete"
                  and top.get("complete") is True and (top.get("decoded") or {}).get("kind") == kind
                  and sha((top.get("raw") or "").encode("utf-8")) == top.get("raw_sha256"))
        terminal_cancel = (bool(boundary and boundary.get("wire_partial_count") == 1
                                and boundary.get("interface") == key and bool(records)))
        top_ok = top_complete or terminal_cancel
        if records and not top_ok:
            errors.append("%s latest interface disagrees with validated periodic sample" % key)
        obj = {"observed_successes_total": len(records), "periodic_successes_observed": len(periodic),
               "distinct_raw_states": len(hashes), "hash_sample_counts": dict(hashes),
               "representative_generations": sorted(generations),
                "top_interface": {"state": top.get("state"), "complete": top.get("complete"),
                                  "raw_available": top.get("raw_available"), "errors": top.get("errors", []),
                                  "matches_complete_validated_sample": top_complete,
                                  "cancelled_inflight_at_host_stop": terminal_cancel},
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


def captured_dynamic(evidence, summary, state_map, observations, checks, errors, generations):
    """Read sampling metadata and the values rendered from it at each capture.

    Sampling source summaries deliberately omit raw/decoded bulk data.  The
    rendered diagnostics sections are therefore checked independently against
    the synthetic generator, and correlated with that capture's sampling state.
    """
    manifest = read(evidence / "capture-manifest.json")
    screens = []
    for ident in ("hello", "t30", "t60", "t120", "t300", "t600", "end"):
        v = manifest["slots"][ident]
        status = read(evidence / v["json"])["status"]
        sampling = status.get("sampling") or {}
        rows, rendered = {}, {}
        for x in sampling.get("sources") or []:
            key = x.get("key")
            row = {"freshness": x.get("freshness"), "display_freshness": x.get("display_freshness"),
                   "has_value": x.get("has_value"), "usable": x.get("usable"),
                   "hash": x.get("raw_sha256"), "length": x.get("raw_length"),
                   "generation_classes": [], "sampling_metadata_ok": False}
            rows[key] = row
            sample = x.get("last_success")
            if not isinstance(sample, dict):
                continue
            allowed = state_map[FILES[key][0]].get(sample.get("raw_sha256"), [])
            validity = sample.get("validity") or {}
            row.update({
                "hash": sample.get("raw_sha256"), "length": sample.get("raw_length"),
                "kind": sample.get("kind"), "round": sample.get("round"),
                "rx": sample.get("host_receive_mono_s"), "generation_classes": allowed,
                "sampling_metadata_ok": (
                    bool(allowed) and sample.get("state") == "complete" and sample.get("complete") is True
                    and sample.get("assembled") is True and sample.get("errno") == 0
                    and validity.get("flag") == "VALID" and validity.get("valid") is True
                    and validity.get("raw_bytes_complete") is True and validity.get("capture_complete") is True
                    and sample.get("simulated") is True
                    and sample.get("raw_sha256") == x.get("raw_sha256")
                    and sample.get("raw_length") == x.get("raw_length")),
                "decoded_summary_exposed_here": isinstance(sample.get("decoded"), dict),
                "raw_exposed_here": isinstance(sample.get("raw"), str)})
        if all(isinstance(rows.get(k, {}).get("generation_classes"), list)
               and rows[k]["generation_classes"] for k in ORDER):
            for key in ("WDT_DETAIL", "BATTERY_DETAIL", "BATTERY_DIAG_RAW_ANALOG",
                        "MT6360", "TOUCH_DETAIL", "REGULATOR_DETAIL", "ANDROID_OBS"):
                model_key = "BATTERY_DETAIL" if key == "BATTERY_DIAG_RAW_ANALOG" else key
                allowed = rows[model_key]["generation_classes"]
                if key in ("REGULATOR_DETAIL", "ANDROID_OBS"):
                    allowed = list(generations)
                got, matched = rendered_matches(key, allowed, status)
                rendered[key] = {"got": got, "expected_matching_generations": matched}
                if not matched:
                    errors.append("capture %s %s rendered value does not match its sampling state: %s" %
                                  (ident, key, got))
        screens.append({"slot": ident, "dashboard_version": status.get("dashboard_version"),
                        "collector_target": status.get("collector_version_target"),
                        "state": status.get("state"), "sampling_available": sampling.get("available") is True,
                        "validated": sampling.get("validated") is True, "session": sampling.get("session"),
                        "sampling_finished": sampling.get("finished") is True,
                        "sampling_summary": sampling.get("summary"), "sources": rows, "rendered": rendered})
    checks["captured_api_is_version_3_2_with_periodic_sampling"] = (
        all(s["dashboard_version"] == "3.2.0" and s["collector_target"] == "1.5.0" for s in screens)
        and all(s["sampling_available"] and s["validated"] for s in screens[1:])
        and screens[0]["session"] == screens[-1]["session"] == summary.get("session"))
    checks["captured_sampling_metadata_is_valid_and_complete_from_t30"] = all(
        set(s["sources"]) == set(ORDER)
        and all(s["sources"][k]["sampling_metadata_ok"] and s["sources"][k]["usable"] is True for k in ORDER)
        for s in screens[1:])
    late = [screens[4], screens[5], screens[6]]
    checks["six_hundred_and_end_views_expose_all_seven_periodic_sources"] = all(
        set(s["sources"]) == set(ORDER)
        and all(s["sources"][k]["has_value"] is True and s["sources"][k]["hash"] for k in ORDER)
        and set(s["rendered"]) == set(("WDT_DETAIL", "BATTERY_DETAIL", "BATTERY_DIAG_RAW_ANALOG",
                                      "MT6360", "TOUCH_DETAIL", "REGULATOR_DETAIL", "ANDROID_OBS"))
        for s in late)
    checks["captured_freshness_chips_are_explicit"] = all(
        set(s["sources"]) == set(ORDER)
        and all(s["sources"][k]["display_freshness"] in {"FRESH", "STALE"} for k in ORDER) for s in screens)
    checks["initial_capture_has_no_sample_and_all_sources_marked_stale"] = (
        all(screens[0]["sources"].get(k, {}).get("has_value") is False
            and screens[0]["sources"].get(k, {}).get("display_freshness") == "STALE" for k in ORDER)
        and not screens[0]["rendered"])
    histories = {k: [s["sources"][k]["display_freshness"] for s in screens[1:]] for k in ORDER}
    checks["freshness_visibly_changes_and_not_all_sources_stay_fresh"] = (
        "FRESH" in histories["WDT_DETAIL"] and "STALE" in histories["WDT_DETAIL"]
        and any(a == "STALE" and b == "FRESH" for i, a in enumerate(histories["WDT_DETAIL"])
                for b in histories["WDT_DETAIL"][i + 1:])
        and "FRESH" in histories["TOUCH_DETAIL"] and "STALE" in histories["TOUCH_DETAIL"])
    checks["rendered_dynamic_values_match_capture_sampling_state"] = all(
        len(s["rendered"]) == 7 and all(v["expected_matching_generations"] for v in s["rendered"].values())
        for s in screens[1:])
    distinct_rendered = {key: len({json.dumps(s["rendered"][key]["got"], sort_keys=True)
                                   for s in screens[1:] if key in s["rendered"]})
                         for key in ("WDT_DETAIL", "BATTERY_DETAIL", "BATTERY_DIAG_RAW_ANALOG",
                                     "MT6360", "TOUCH_DETAIL")}
    checks["capture_json_exposes_changed_rendered_values"] = (
        distinct_rendered["WDT_DETAIL"] >= 4 and distinct_rendered["BATTERY_DETAIL"] >= 3
        and distinct_rendered["BATTERY_DIAG_RAW_ANALOG"] >= 3 and distinct_rendered["MT6360"] >= 2
        and distinct_rendered["TOUCH_DETAIL"] >= 4)
    final = screens[-1]
    checks["terminal_capture_keeps_values_but_marks_not_live"] = (
        final["sampling_available"] and final["sampling_finished"]
        and all(final["sources"][k]["freshness"] == "session_closed"
                and final["sources"][k]["display_freshness"] == "STALE"
                and final["sources"][k]["has_value"] is True for k in ORDER))
    return {"dashboard_model_screens": screens, "freshness_display_history": histories,
            "distinct_rendered_values_per_source": distinct_rendered,
            "note": "SIMULATED fixture render only. Sampling metadata omits bulk decoded/raw; rendered sections were checked against the synthetic generator."}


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
        and summary["close_reason"] == "duration_reached" and summary["duration_s"] >= args.min_active_s
        and summary["active_duration_s"] >= args.min_active_s)
    boundary = terminal_boundary(run, summary, latest, errors, checks)
    commands, keep = summary["commands"], summary["keepalive"]
    initial_stages = commands.get("stages", [])
    checks["initial_full_preset_all_stages_completed"] = (
        [s.get("name") for s in initial_stages] == ["minimal", "system", "power", "touch", "extras", "detail"]
        and sum(s.get("total", 0) for s in initial_stages) == 23
        and all(s.get("begun") is True and s.get("completed") is True and s.get("finished") is True
                and s.get("abandoned") is False and s.get("timed_out") == 0 and s.get("unsupported") == 0
                and s.get("successful") is True and s.get("responded") == s.get("total")
                for s in initial_stages))
    checks["initial_full_preset_all_answered_cleanly"] = (
        commands["finished"] is True and commands["completed"] is True
        and commands["finish_reason"] == "duration_reached" and commands["preset"] == "full"
        and commands["total"] == commands["sent_count"] >= 23 and commands["not_sent_count"] == 0
        and commands["timed_out_count"] == commands["unsupported_count"] == 0
        and commands["write_failed_count"] == 0 and commands["awaiting_count"] == 0
        and commands["detail_progress_frames"] > 0 and commands["results"].get("response", 0) >= 23
        and checks["initial_full_preset_all_stages_completed"])
    checks["only_unanswered_command_is_cancelled_terminal_detail"] = (
        (boundary["wire_partial_count"] == 0 and commands["cancelled_count"] == 0
         and commands["responded_count"] == commands["sent_count"] and not commands["results"].get("cancelled_host_stopped"))
        or (boundary["wire_partial_count"] == 1 and commands["cancelled_count"] == 1
            and commands["responded_count"] + commands["cancelled_count"] == commands["sent_count"]
            and commands["results"].get("response") + commands["results"].get("cancelled_host_stopped", 0) == commands["sent_count"]
            and commands["without_response_count"] == 1
            and boundary["terminal_host_time"] >= commands["last_successful_command"]["received_utc"]))
    checks["keepalive_all_answered_no_timeout"] = (
        keep["enabled"] is True and keep["pongs_ok"] >= 50 and keep["pong_timeouts"] == 0
        and keep["pongs_received"] == keep["pongs_ok"]
        and keep["pings_sent"] == keep["pongs_ok"] + int(bool(keep["pending_ping"])))
    baseline, after, tracked = dynamic_model(run, checks, errors)
    generations = range(int(read(run / "simulated_mutations.json")["requested_generations"]) + 1)
    rows = [json.loads(x) for x in (paths[0].parent / "telemetry.jsonl").read_text(encoding="utf-8").splitlines()]
    observations, freshness, state_map = validate_dynamic_samples(latest, rows, baseline, after, errors, checks, boundary)
    screenshots = {}
    if args.evidence:
        ev = args.evidence.resolve()
        capture_checks, screenshots = base.validate_capture(ev, summary)
        # P3-C.29's frozen validator expects one fixed page height.  The P330
        # dynamic page legitimately grows/shrinks as diagnostics render.  Keep
        # the independent hash and same-slot checks, but use this task's rule.
        capture_checks.pop("seven_real_pngs_same_size_and_hash")
        shots = screenshots["screens"]
        capture_checks["seven_real_pngs_dynamic_height_hashes_match_manifest_and_model"] = (
            len(shots) == 7 and all(s["png_ihdr"][0] == 1600 and 2200 <= s["png_ihdr"][1] <= 3000
                                   and s["sha_matches_manifest"] and s["sha_matches_model_screenshot"]
                                   and s["png_bytes"] > 100000 for s in shots)
            and len({s["png_sha256"] for s in shots}) == 7)
        checks.update(capture_checks)
        capture_model = captured_dynamic(ev, summary, state_map, observations, checks, errors, generations)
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
                                                  "unsupported_count", "detail_progress_frames", "finish_reason",
                                                  "cancelled_count", "responded_count", "write_failed_count", "awaiting_count")},
        "terminal_wire_boundary": boundary,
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
