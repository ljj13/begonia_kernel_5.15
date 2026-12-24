#!/usr/bin/env python3
"""Parse /proc/begonia_android_diag kernel observations (read-only, no ADB).

The kernel driver emits only three raw event kinds: sched_process_exec (EXEC),
sched_process_exit (EXIT), and kretprobe path_mount (MOUNT).  There is no sysfs
stage channel and no kernel event that proves an Android init service is ready
or that sys.boot_completed is set.

Every named stage below is therefore a HOST HEURISTIC derived from a raw kernel
event.  The output keeps the raw events, labels each derived stage as
host_inferred, and reports stages with no kernel producer as UNKNOWN.  Process
exec or a successful mount never proves service readiness.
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
PRODUCERS = {
    "first_stage_init": {"kernel_producer": "sched_process_exec", "host_heuristic": "EXEC filename == /init"},
    "second_stage_init": {"kernel_producer": "sched_process_exec", "host_heuristic": "EXEC comm == init and filename ends with /init but is not /init"},
    "metadata_mount": {"kernel_producer": "kretprobe:path_mount", "host_heuristic": "successful MOUNT whose dev/type contains metadata"},
    "super_mount": {"kernel_producer": "kretprobe:path_mount", "host_heuristic": "successful MOUNT whose dev/type contains super"},
    "vendor_mount": {"kernel_producer": "kretprobe:path_mount", "host_heuristic": "successful MOUNT whose dev/type contains vendor"},
    "product_mount": {"kernel_producer": "kretprobe:path_mount", "host_heuristic": "successful MOUNT whose dev/type contains product"},
    "apex_mount": {"kernel_producer": "kretprobe:path_mount", "host_heuristic": "successful MOUNT whose dev/type contains apex"},
    "servicemanager": {"kernel_producer": "sched_process_exec", "host_heuristic": "EXEC comm == servicemanager"},
    "hwservicemanager": {"kernel_producer": "sched_process_exec", "host_heuristic": "EXEC comm == hwservicemanager"},
    "vold": {"kernel_producer": "sched_process_exec", "host_heuristic": "EXEC comm == vold"},
    "zygote": {"kernel_producer": "sched_process_exec", "host_heuristic": "EXEC comm == zygote or zygote64"},
    "keystore2": {"kernel_producer": "sched_process_exec", "host_heuristic": "EXEC comm == keystore2"},
    "surfaceflinger": {"kernel_producer": "sched_process_exec", "host_heuristic": "EXEC comm == surfaceflinger"},
    "system_server": {"kernel_producer": "sched_process_exec", "host_heuristic": "EXEC comm == system_server"},
    "boot_completed": {"kernel_producer": None, "host_heuristic": None},
}
UNOBSERVED_STAGES = [
    "bootloader", "kernel_readiness", "health_HAL", "apexd", "selinux",
    "service_manager_registration", "boot_completed",
]
LIMITATIONS = [
    "No sysfs channels exist; only /proc/begonia_android_diag is exported.",
    "Kernel provides raw EXEC, EXIT and MOUNT results only.",
    "Named stages are host-side heuristics over those raw events, not kernel stage reports.",
    "EXEC does not prove service readiness; mount success does not prove Android stage completion.",
    "A missing or non-matching event is UNKNOWN, never success.",
    "An absent event is not proof that a process never ran (ring wrap/drop or different comm).",
]


def _unknown_stage(stage, why="no_kernel_event_observed"):
    p = PRODUCERS.get(stage, {"kernel_producer": None, "host_heuristic": None})
    return {
        "status": "UNKNOWN", "source": "UNKNOWN", "why": why,
        "kernel_producer": p["kernel_producer"], "host_heuristic": p["host_heuristic"],
        "kernel_event_observed": False, "host_inferred": False,
        "ready_observed": False,
    }


def _stage_map():
    return {k: _unknown_stage(k) for k in STAGE_ORDER}


def parse(text, observed_at=None):
    out = {
        "schema": "begonia-android-early-observation/2",
        "source": "kernel_proc_begonia_android_diag",
        "observed_at": observed_at or datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "source_present": False,
        "evidence_semantics": "raw_kernel_events; named_stages_are_host_inferred_not_service_readiness",
        "meta": {},
        "events": [],
        "stages": _stage_map(),
        "deepest_host_inferred_stage": "UNKNOWN",
        "deepest_raw_event_stage": "UNKNOWN",
        "producers_with_no_kernel_event": list(UNOBSERVED_STAGES),
        "limitations": list(LIMITATIONS),
        "service_ready_observed": False,
        "boot_completed_observed": False,
        "ready_observed": False,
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

    def set_stage(stage, ev, status, heuristic):
        cur = out["stages"].get(stage)
        if cur and cur.get("status") != "UNKNOWN":
            return
        out["stages"][stage] = {
            "status": status, "source": ev["source"],
            "source_kind": "HOST_HEURISTIC_FROM_KERNEL_EVENT",
            "kernel_producer": ev["source"], "kernel_event_observed": True,
            "host_inferred": True, "host_heuristic": heuristic,
            "stage_identity_basis": heuristic,
            "ready_observed": False, "claim": status + "_not_service_ready",
            "event_seq": ev["seq"], "comm": ev["comm"], "name": ev["name"],
            "extra": ev["extra"],
        }

    for ev in by_type["EXEC"]:
        if ev["name"] == "/init":
            set_stage("first_stage_init", ev, "exec_observed", "EXEC filename == /init")
        elif ev["comm"] == "init" and ev["name"].endswith("/init"):
            set_stage("second_stage_init", ev, "exec_observed", "EXEC comm == init and filename ends with /init but is not /init")
        c = ev["comm"]
        if c in EXEC_STAGE_BY_COMM:
            stage = EXEC_STAGE_BY_COMM[c]
            set_stage(stage, ev, "exec_observed", "EXEC comm == " + c)
    for ev in by_type["MOUNT"]:
        if ev["ret"] != 0:
            continue
        hay = (ev["name"] + " " + ev["extra"]).lower()
        if "metadata" in hay:
            set_stage("metadata_mount", ev, "mount_ok", "successful MOUNT dev/type contains metadata")
        if "super" in hay:
            set_stage("super_mount", ev, "mount_ok", "successful MOUNT dev/type contains super")
        if "vendor" in hay:
            set_stage("vendor_mount", ev, "mount_ok", "successful MOUNT dev/type contains vendor")
        if "product" in hay:
            set_stage("product_mount", ev, "mount_ok", "successful MOUNT dev/type contains product")
        if ev["extra"] == "apex" or "apex" in hay:
            set_stage("apex_mount", ev, "mount_ok", "successful MOUNT dev/type contains apex")
    for name in reversed(STAGE_ORDER):
        st = out["stages"].get(name)
        if st and st.get("status") != "UNKNOWN":
            out["deepest_host_inferred_stage"] = name
            out["deepest_raw_event_stage"] = name
            break
    out["service_ready_observed"] = False
    out["boot_completed_observed"] = False
    out["ready_observed"] = False
    out["note"] = ("raw kernel events only; every named stage is a host heuristic over "
                   "EXEC/EXIT/MOUNT; exec and successful mount do not prove Android "
                   "init service readiness or sys.boot_completed; those remain UNKNOWN")
    return out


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
