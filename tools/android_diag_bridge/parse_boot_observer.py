#!/usr/bin/env python3
"""Parse /proc/begonia_android_diag kernel observations (read-only, no ADB).

Every stage is derived only from a kernel tracepoint event in the supplied
snapshot.  A process exec is evidence that exec happened, never that a service
reported ready.  A missing event is reported UNKNOWN, never success.
"""
import argparse
import datetime
import json
import sys

STAGE_ORDER = [
    "first_stage_init", "second_stage_init", "metadata_mount", "super_mount",
    "vendor_mount", "product_mount", "apex_mount", "servicemanager",
    "hwservicemanager", "vold", "zygote", "keystore2", "surfaceflinger",
    "system_server", "boot_completed",
]
EXEC_STAGE_BY_COMM = {
    "servicemanager": "servicemanager", "hwservicemanager": "hwservicemanager",
    "vold": "vold", "zygote": "zygote", "zygote64": "zygote",
    "keystore2": "keystore2", "surfaceflinger": "surfaceflinger",
    "system_server": "system_server",
}


def _unknown_stage(why="no_kernel_event_observed"):
    return {"status": "UNKNOWN", "source": "UNKNOWN", "why": why}


def parse(text, observed_at=None):
    out = {
        "schema": "begonia-android-early-observation/1",
        "source": "kernel_proc_begonia_android_diag",
        "observed_at": observed_at or datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "source_present": False,
        "evidence_semantics": "exec_or_exit_or_mount_result_observed; exec_is_not_service_ready",
        "meta": {},
        "events": [],
        "stages": {k: _unknown_stage() for k in STAGE_ORDER},
        "deepest_raw_event_stage": "UNKNOWN",
        "service_ready_observed": False,
        "boot_completed_observed": False,
    }
    if not text or not text.strip():
        return out
    lines = text.splitlines()
    if not any(l.startswith("# begonia_android_diag") for l in lines):
        out["error"] = "not_a_begonia_android_diag_snapshot"
        return out
    out["source_present"] = True
    by_type = {"EXEC": [], "EXIT": [], "MOUNT": []}
    for lineno, line in enumerate(lines, 1):
        line = line.rstrip("\r\n")
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        if parts[0] == "META" and len(parts) == 3:
            out["meta"][parts[1]] = parts[2]
            continue
        if parts[0] != "EVENT" or len(parts) != 11:
            out.setdefault("parse_errors", []).append({"line": lineno, "why": "malformed"})
            continue
        try:
            ev = {
                "seq": int(parts[1]), "mono_ns": int(parts[2]), "type": parts[3],
                "pid": int(parts[4]), "old_pid": int(parts[5]), "comm": parts[6],
                "name": parts[7], "extra": parts[8], "flags": parts[9], "ret": int(parts[10]),
                "source": {"EXEC": "TRACEPOINT:sched_process_exec",
                           "EXIT": "TRACEPOINT:sched_process_exit",
                           "MOUNT": "KPROBE:path_mount"}.get(parts[3], "UNKNOWN"),
            }
            if ev["type"] == "MOUNT":
                ev["result"] = "MOUNT_OK" if ev["ret"] == 0 else "MOUNT_FAILED"
            elif ev["type"] not in ("EXEC", "EXIT"):
                out.setdefault("parse_errors", []).append({"line": lineno, "why": "unknown_type"})
                continue
            by_type[ev["type"]].append(ev)
            out["events"].append(ev)
        except ValueError:
            out.setdefault("parse_errors", []).append({"line": lineno, "why": "bad_integer"})

    def set_stage(stage, ev, status):
        cur = out["stages"].get(stage)
        if cur and cur.get("status") != "UNKNOWN":
            return
        out["stages"][stage] = {"status": status, "source": ev["source"],
                                "event_seq": ev["seq"], "comm": ev["comm"],
                                "name": ev["name"], "extra": ev["extra"]}

    for ev in by_type["EXEC"]:
        if ev["name"] == "/init" or ev["name"].endswith("/init"):
            if ev["name"] == "/init":
                set_stage("first_stage_init", ev, "exec_observed")
            else:
                set_stage("second_stage_init", ev, "exec_observed")
        c = ev["comm"]
        if c in EXEC_STAGE_BY_COMM:
            set_stage(EXEC_STAGE_BY_COMM[c], ev, "exec_observed")
        if c in ("init",) and ev["name"] not in ("/init",) and ev["name"].endswith("/init"):
            set_stage("second_stage_init", ev, "exec_observed")
    for ev in by_type["MOUNT"]:
        if ev["ret"] != 0:
            continue
        hay = (ev["name"] + " " + ev["extra"]).lower()
        if "metadata" in hay:
            set_stage("metadata_mount", ev, "mount_ok")
        if "super" in hay:
            set_stage("super_mount", ev, "mount_ok")
        if "vendor" in hay:
            set_stage("vendor_mount", ev, "mount_ok")
        if "product" in hay:
            set_stage("product_mount", ev, "mount_ok")
        if ev["extra"] == "apex" or "apex" in hay:
            set_stage("apex_mount", ev, "mount_ok")
    for name in _reverse_order():
        st = out["stages"].get(name)
        if st and st.get("status") != "UNKNOWN":
            out["deepest_raw_event_stage"] = name
            break
    out["service_ready_observed"] = False
    out["boot_completed_observed"] = False
    out["note"] = ("kernel events only; process exec and successful mount do not prove "
                   "Android init service readiness or sys.boot_completed; those remain UNKNOWN")
    return out


def _reverse_order():
    return list(reversed(STAGE_ORDER))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("snapshot", nargs="?", help="captured /proc/begonia_android_diag text; stdin if omitted")
    ap.add_argument("--json-out")
    a = ap.parse_args()
    text = open(a.snapshot, encoding="utf-8", errors="replace").read() if a.snapshot else sys.stdin.read()
    r = parse(text)
    s = json.dumps(r, indent=2)
    if a.json_out:
        open(a.json_out, "w", encoding="utf-8").write(s + "\n")
    print(s)
    return 0 if r["source_present"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
