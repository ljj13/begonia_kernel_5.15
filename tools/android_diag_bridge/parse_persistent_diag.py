#!/usr/bin/env python3
"""Read-only offline decoder for BEGONIA_ANDROID_DIAG_V2 console records.

Input is pstore console-ramoops text (or synthetic host fixtures), never a
device. A record is accepted only with a complete schema and matching FNV-1a.
pstore's bounded console zone may lose prefix, suffix or whole lines. Valid
checksummed fact records survive independently; gaps mark the aggregate
incomplete and EXEC/EXIT state may be stale. No absent record is success.
"""
import argparse
import json
import re
import sys

MILESTONES = (
    "first_stage_init", "first_stage_mount", "selinux_init",
    "second_stage_init", "servicemanager", "hwservicemanag", "vold",
    "keystore2", "keymaster_hal", "apex", "zygote", "system_server",
    "surfaceflinger",
)
KINDS = ("EXEC", "EXIT", "MOUNT", "SELINUX_READY")
STATES = ("UNKNOWN", "EXECUTED", "EXITED", "REGISTERED", "READY", "BLOCKED")
MARKER = "BEGONIA_ANDROID_DIAG_V2 "
RECORD = re.compile(
    r"BEGONIA_ANDROID_DIAG_V2 (boot=[0-9a-f]{16} seq=[0-9]+ mono_ns=[0-9]+ "
    r"kind=[A-Z_]+ milestone=[a-z_]+ state=[A-Z]+ pid=-?[0-9]+ old_pid=-?[0-9]+ "
    r"comm=[A-Za-z0-9_.@-]+ name=[A-Za-z0-9_./@-]+ extra=[A-Za-z0-9_.@-]+ "
    r"flags=0x[0-9a-f]+ ret=-?[0-9]+) fnv1a=([0-9a-f]{8})"
)


def fnv1a(data):
    """FNV-1a 32-bit over exact ASCII payload bytes (kernel format)."""
    if isinstance(data, str):
        data = data.encode("ascii")
    h = 2166136261
    for byte in data:
        h = ((h ^ byte) * 16777619) & 0xffffffff
    return h


def _reject(message):
    raise ValueError(message)


def parse(text):
    out = {
        "schema": "begonia-android-persistent-observation/1",
        "source": "existing_console_backend_best_effort_not_pstore_reservation",
        "valid_records": 0,
        "invalid_fragments": 0,
        "invalid_records": [],
        "boots": [],
        "service_ready_observed": False,
        "whole_boot_complete": False,
        "note": ("Valid checksummed records are retained evidence. Console wrap/"
                 "tear and sequence gaps are not success. EXEC is not READY; "
                 "only SELINUX_READY or one successful eligible mount is READY."),
    }
    by_boot = {}
    order = []
    for lineno, line in enumerate((text or "").splitlines(), 1):
        pos = line.find(MARKER)
        if pos < 0:
            continue
        # The first marker may itself be a tail-truncated remnant; it cannot
        # pass the complete anchored schema and checksum.
        match = RECORD.search(line[pos:])
        if not match:
            out["invalid_fragments"] += 1
            out["invalid_records"].append({"line": lineno, "why": "torn_or_schema"})
            continue
        payload, expected = match.group(1), match.group(2)
        if int(expected, 16) != fnv1a(payload.encode("ascii")):
            out["invalid_fragments"] += 1
            out["invalid_records"].append({"line": lineno, "why": "checksum_mismatch"})
            continue
        fields = dict(item.split("=", 1) for item in payload.split(" "))
        if (fields["kind"] not in KINDS or fields["milestone"] not in MILESTONES
                or fields["state"] not in STATES or fields["comm"] == "unclassified"):
            out["invalid_fragments"] += 1
            out["invalid_records"].append({"line": lineno, "why": "semantic_vocabulary"})
            continue
        try:
            ev = {
                "line": lineno, "boot": fields["boot"], "seq": int(fields["seq"]),
                "mono_ns": int(fields["mono_ns"]), "kind": fields["kind"],
                "milestone": fields["milestone"], "state": fields["state"],
                "pid": int(fields["pid"]), "old_pid": int(fields["old_pid"]),
                "comm": fields["comm"], "name": fields["name"],
                "extra": fields["extra"], "flags": int(fields["flags"], 16),
                "ret": int(fields["ret"]), "checksum": "valid",
            }
        except (ValueError, TypeError):
            out["invalid_fragments"] += 1
            out["invalid_records"].append({"line": lineno, "why": "bad_integer"})
            continue
        if ev["seq"] < 1 or ev["mono_ns"] < 1:
            out["invalid_fragments"] += 1
            out["invalid_records"].append({"line": lineno, "why": "bad_sequence_time"})
            continue
        # Strict combination checks: registration is a producer concept, not
        # a milestone result; an exec/exit can never directly be READY.
        legal = (
            (ev["kind"] == "EXEC" and ev["state"] in ("EXECUTED", "EXITED", "UNKNOWN"))
            or (ev["kind"] == "EXIT" and ev["state"] in ("EXITED", "EXECUTED", "READY", "UNKNOWN"))
            or (ev["kind"] == "MOUNT" and ev["milestone"] == "first_stage_mount"
                and ev["state"] in ("READY", "BLOCKED") and ev["pid"] == 1
                and ((ev["state"] == "READY") == (ev["ret"] == 0)))
            or (ev["kind"] == "SELINUX_READY" and ev["milestone"] == "selinux_init"
                and ev["state"] == "READY" and ev["extra"] == "policy-initialized")
        )
        if ev["kind"] == "SELINUX_READY":
            legal = legal and ev["comm"] == "init"
        if not legal:
            out["invalid_fragments"] += 1
            out["invalid_records"].append({"line": lineno, "why": "illegal_kind_state"})
            continue
        out["valid_records"] += 1
        if ev["boot"] not in by_boot:
            by_boot[ev["boot"]] = []
            order.append(ev["boot"])
        by_boot[ev["boot"]].append(ev)

    for boot in order:
        recs = by_boot[boot]
        gaps, duplicate = [], False
        expected = 1
        seen = set()
        unique = []
        last = "UNKNOWN"
        for ev in recs:
            if ev["seq"] in seen:
                duplicate = True
                out["invalid_fragments"] += 1
                out["invalid_records"].append({"line": ev["line"], "why": "duplicate_seq"})
                continue
            if ev["seq"] < expected:
                out["invalid_fragments"] += 1
                out["invalid_records"].append({"line": ev["line"], "why": "out_of_order"})
                continue
            if ev["seq"] > expected:
                missing = ev["seq"] - expected
                gaps.append({"before_seq": ev["seq"], "missing_count": missing})
            seen.add(ev["seq"])
            unique.append(ev)
            expected = ev["seq"] + 1
            last = ev["state"]
        complete = not gaps and not duplicate
        states = {}
        for milestone in MILESTONES:
            mine = [e for e in unique if e["milestone"] == milestone]
            if not mine:
                st = "UNKNOWN"
            elif any(e["state"] == "BLOCKED" for e in mine):
                st = "BLOCKED"
            elif any(e["state"] == "READY" for e in mine):
                st = "READY"
            elif any(e["state"] == "EXECUTED" for e in mine):
                st = "EXITED" if mine[-1]["state"] == "EXITED" else "EXECUTED"
            elif any(e["state"] == "EXITED" for e in mine):
                st = "EXITED"
            else:
                st = "UNKNOWN"
            states[milestone] = {
                "observed_state": st,
                "current_certainty": "complete_for_observed_tail_unknown" if complete else "STALE_OR_UNKNOWN_GAPS",
                "valid_record_count": len(mine),
            }
        out["boots"].append({
            "boot": boot, "records": recs, "record_count": len(recs),
            "min_seq": min(seen) if seen else None, "next_expected_seq": expected,
            "gaps": gaps, "duplicate_seq": duplicate, "complete": complete,
            "last_observed_state": last, "milestones": states,
            "tail_absence_detectable": False,
        })
    out["whole_boot_complete"] = bool(out["boots"]) and all(b["complete"] for b in out["boots"])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input", nargs="?", help="pstore console text; stdin if omitted")
    ap.add_argument("--json-out")
    a = ap.parse_args()
    text = open(a.input, encoding="utf-8", errors="replace").read() if a.input else sys.stdin.read()
    result = parse(text)
    encoded = json.dumps(result, indent=2, ensure_ascii=False)
    if a.json_out:
        open(a.json_out, "w", encoding="utf-8").write(encoded + "\n")
    print(encoded)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
