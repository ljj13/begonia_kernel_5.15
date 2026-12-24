#!/usr/bin/env python3
"""Regression check of Android boot-stage interpretation against archived
v14/v15/v16 kernel boot consoles (historical real-device logs).

These historical logs are kernel console text, not /proc/begonia_android_diag
snapshots.  They are used ONLY to validate that host-side stage explanation
(a) recognizes genuine console markers, (b) labels them as host-side console
markers rather than kernel-readiness reports, and (c) keeps stages with no
marker UNKNOWN (e.g. boot_completed / system_server / surfaceflinger).
"""
import argparse
import hashlib
import json
import re
from pathlib import Path

MARKERS = [
    ("first_stage_init", r"init first stage started"),
    ("second_stage_init", r"init second stage started"),
    ("metadata_mount", r"mount\(/dev/block/by-name/metadata,/metadata,ext4\)=0"),
    ("selinux_policy", r"Loaded file context from"),
    ("apexd_bootstrap", r"apexd: Started\. subcommand = --bootstrap"),
    ("vold", r"Vold 3\.0 \(the awakening\) firing up|VoldNativeService::start\(\) completed OK|VendorVoldNativeService::try_start\(\) completed OK"),
    ("servicemanager", r"servicemanager: Caller\(pid="),
]
NO_MARKER_STAGES = ["zygote", "surfaceflinger", "system_server", "boot_completed"]

# What the archived logs actually contain.  v16 console text is partly damaged
# by capture noise; its second-stage line is absent, so UNKNOWN is expected.
EXPECTED = {
    "v14": {"first_stage_init", "second_stage_init", "metadata_mount", "selinux_policy", "apexd_bootstrap", "vold", "servicemanager"},
    "v15": {"first_stage_init", "second_stage_init", "metadata_mount", "selinux_policy", "apexd_bootstrap", "vold", "servicemanager"},
    "v16": {"first_stage_init", "metadata_mount", "selinux_policy", "apexd_bootstrap", "vold", "servicemanager"},
}


def parse_console(path, version):
    raw = Path(path).read_bytes()
    text = raw.decode("latin-1", errors="replace")
    stages = {}
    for name, pat in MARKERS:
        rx = re.compile(pat, re.IGNORECASE)
        m = rx.search(text)
        stages[name] = {
            "status": "HOST_CONSOLE_MARKER" if m else "UNKNOWN",
            "source_kind": "HOST_HEURISTIC_FROM_ARCHIVED_KERNEL_CONSOLE",
            "source": "archived kernel console text (not /proc/begonia_android_diag)",
            "real_producer_in_this_log": "userspace printk text",
            "claim": "console_marker_observed_not_kernel_stage_readiness",
            "marker": m.group(0) if m else None,
            "ready_observed": False,
        }
    for name in NO_MARKER_STAGES:
        stages[name] = {
            "status": "UNKNOWN",
            "source_kind": "NO_MARKER_IN_ARCHIVED_CONSOLE",
            "source": "archived kernel console text",
            "real_producer_in_this_log": None,
            "claim": "absent_marker_is_UNKNOWN_not_success",
            "marker": None,
            "ready_observed": False,
        }
    observed = {k for k, v in stages.items() if v["status"] == "HOST_CONSOLE_MARKER"}
    expected = EXPECTED[version]
    return {
        "schema": "begonia-historical-console-regression/1",
        "version": version,
        "file": str(path),
        "size_bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "evidence_semantics": "historical kernel console text; host inferred markers; NOT a begonia_android_diag snapshot",
        "stages": stages,
        "observed_markers": sorted(observed),
        "expected_markers": sorted(expected),
        "matches_expected": observed == expected,
        "service_ready_observed": False,
        "boot_completed_observed": False,
        "ready_observed": False,
        "note": "Console markers are userspace init/service printk text observed in an archived console; they are not kernel tracepoint stage reports and do not prove service readiness or boot completion.",
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--v14", required=True)
    ap.add_argument("--v15", required=True)
    ap.add_argument("--v16", required=True)
    ap.add_argument("--json-out", required=True)
    a = ap.parse_args()
    out = {
        "schema": "begonia-historical-console-regression-report/1",
        "logs": {
            "v14": parse_console(a.v14, "v14"),
            "v15": parse_console(a.v15, "v15"),
            "v16": parse_console(a.v16, "v16"),
        },
    }
    out["all_match_expected"] = all(v["matches_expected"] for v in out["logs"].values())
    Path(a.json_out).write_text(json.dumps(out, indent=2) + "\n")
    print("HISTORICAL_BOOT_OBSERVER_REGRESSION", "PASS" if out["all_match_expected"] else "FAIL")
    for version, r in out["logs"].items():
        print(version, "markers=", ",".join(r["observed_markers"]), "unknown=", ",".join(k for k, v in r["stages"].items() if v["status"] == "UNKNOWN"))
    return 0 if out["all_match_expected"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
