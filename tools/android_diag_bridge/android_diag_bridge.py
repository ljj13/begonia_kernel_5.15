#!/usr/bin/env python3
"""Read-only Android boot-stage bridge over an explicit ADB target.

The bridge never writes device state and never guesses a stage without an
observed property/procfs value.  Sources are recorded with each observation.
"""
import argparse
import datetime
import json
import re
import subprocess
import sys
import time

STAGE_SERVICES = [
    ("servicemanager", "init.svc.servicemanager"),
    ("hwservicemanager", "init.svc.hwservicemanager"),
    ("vold", "init.svc.vold"),
    ("zygote", "init.svc.zygote"),
    ("keystore2", "init.svc.keystore2"),
    ("surfaceflinger", "init.svc.surfaceflinger"),
    ("system_server", "init.svc.system_server"),
]
PROCESS_PROBES = [
    ("system_server", "system_server"),
    ("systemui", "com.android.systemui"),
]
STAGE_ORDER = [
    "kernel_entry", "android_first_stage_init", "ufs_gpt", "metadata_mount",
    "super_mount", "dm_linear", "vendor_mount", "product_mount", "apex_mount",
    "selinux_policy_load", "second_stage_init", "servicemanager",
    "hwservicemanager", "vold", "zygote", "keystore2", "surfaceflinger",
    "system_server", "systemui", "boot_completed",
]
UNOBSERVABLE = [
    "android_first_stage_init", "ufs_gpt", "metadata_mount",
    "super_mount", "dm_linear", "vendor_mount", "product_mount", "apex_mount",
    "selinux_policy_load", "second_stage_init", "health_hal", "systemui",
]


def adb(serial, *args, timeout=15):
    return subprocess.run(["adb", "-s", serial, *args],
                          capture_output=True, text=True, timeout=timeout,
                          encoding="utf-8", errors="replace")


def parse_getprop(text):
    props = {}
    for line in text.splitlines():
        m = re.match(r"^\[([^\]]+)\]: \[(.*)\]$", line.strip())
        if m:
            props[m.group(1)] = m.group(2)
    return props


def probe(serial):
    info = {}
    r = adb(serial, "shell", "uname -r")
    info["kernel_release"] = r.stdout.strip() if r.returncode == 0 else None
    info["kernel_source"] = "kernel_procfs_host_adb" if r.returncode == 0 else "UNKNOWN"
    r = adb(serial, "shell", "cat", "/proc/uptime")
    if r.returncode == 0 and r.stdout.strip():
        info["uptime_s"] = float(r.stdout.split()[0])
        info["uptime_source"] = "kernel_procfs_host_adb"
    else:
        info["uptime_s"] = None
        info["uptime_source"] = "UNKNOWN"
    r = adb(serial, "shell", "cat", "/proc/1/comm")
    info["pid1_comm"] = r.stdout.strip() if r.returncode == 0 else None
    r = adb(serial, "shell", "getprop")
    props = parse_getprop(r.stdout) if r.returncode == 0 else {}
    keys = [
        "sys.boot_completed", "dev.bootcomplete", "ro.boot.bootreason",
        "ro.boot.verifiedbootstate", "ro.build.version.release",
        "ro.build.version.sdk", "ro.product.device", "ro.serialno",
        "ro.boot.serialno", "ro.boot.slot_suffix", "init.svc.bootanim",
        "init.svc.charger", "init.svc.keymaster-3-0", "init.svc.keystore2",
    ] + [key for _, key in STAGE_SERVICES]
    info["properties"] = {k: props.get(k) for k in keys if k in props}
    info["property_source"] = "android_init_getprop"
    stages = {}
    if info["kernel_release"] and info["uptime_s"] is not None:
        stages["kernel_entry"] = {
            "status": "observed_running",
            "source": "kernel_procfs_host_adb",
        }
    for name, key in STAGE_SERVICES:
        val = props.get(key)
        stages[name] = {
            "status": val if val is not None else "UNKNOWN",
            "source": "android_init_property" if val is not None else "UNKNOWN",
        }
    for name, proc in PROCESS_PROBES:
        r = adb(serial, "shell", "pidof", proc)
        pids = r.stdout.split() if r.returncode == 0 else []
        if pids:
            stages[name] = {
                "status": "running",
                "source": "android_process_pidof_host_adb",
                "pids": pids,
            }
        elif name not in stages:
            stages[name] = {"status": "UNKNOWN", "source": "UNKNOWN"}
    bc = props.get("sys.boot_completed")
    stages["boot_completed"] = {
        "status": ("complete" if bc == "1" else (bc or "UNKNOWN")),
        "source": "android_init_property" if bc is not None else "UNKNOWN",
    }
    for name in UNOBSERVABLE:
        stages[name] = {"status": "UNKNOWN", "source": "UNKNOWN"}
    info["stages"] = stages
    info["deepest_reliably_observed_stage"] = "UNKNOWN"
    for name in STAGE_ORDER:
        if stages.get(name, {}).get("status") not in (
                "UNKNOWN", "stopped", "restarting"):
            info["deepest_reliably_observed_stage"] = name
    info["observed_at"] = datetime.datetime.now(
        datetime.timezone.utc).isoformat()
    info["serial"] = serial
    return info


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--serial", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--duration", type=float, default=0.0,
                    help="0 = single snapshot")
    a = ap.parse_args(argv)
    end = time.monotonic() + a.duration if a.duration else 0
    n = 0
    with open(a.out, "w", encoding="utf-8") as f:
        while True:
            snap = probe(a.serial)
            snap["n"] = n
            f.write(json.dumps(snap, ensure_ascii=False) + "\n")
            n += 1
            if not a.duration or time.monotonic() >= end:
                break
            time.sleep(a.interval)
    print(json.dumps({"snapshots": n, "last": snap}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
