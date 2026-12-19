#!/usr/bin/env python3
"""qemu-user simulation tests for the v20.1 control init (init.sim)."""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile

PASS = 0
FAIL = 0
FAILURES = []


def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print("PASS", name)
    else:
        FAIL += 1
        FAILURES.append(name)
        print("FAIL", name, detail)


def make_root(cmdline="", with_power=True):
    root = tempfile.mkdtemp(prefix="v201sim_")
    for d in ("dev", "proc", "log", "tmp", "sys/class/power_supply/battery"):
        os.makedirs(os.path.join(root, d), exist_ok=True)
    # cmdline file (add trailing newline like procfs)
    with open(os.path.join(root, "proc/cmdline"), "w", encoding="ascii") as fh:
        fh.write(cmdline + "\n")
    for name in ("kmsg",):
        with open(os.path.join(root, "dev", name), "wb") as fh:
            fh.write(b"")
    with open(os.path.join(root, "proc/begonia_dash2_usb"), "wb") as fh:
        fh.write(b"")
    with open(os.path.join(root, "proc/begonia_boot_state"), "w", encoding="ascii") as fh:
        fh.write("state=init\nlast_errno=0\n")
    os.makedirs(os.path.join(root, "proc/begonia_power"), exist_ok=True)
    with open(os.path.join(root, "proc/begonia_power/last_probe"), "w", encoding="ascii") as fh:
        fh.write("last_probe=none deferred=0\n")
    if with_power:
        bat = os.path.join(root, "sys/class/power_supply/battery")
        vals = {
            "present": "1\n", "status": "Charging\n",
            "voltage_now": "3987000\n", "current_now": "412000\n",
            "current_avg": "-12345\n", "capacity": "64\n", "temp": "-50\n",
            "charge_counter": "2200000\n", "health": "Good\n",
            "uevent": "POWER_SUPPLY_NAME=battery\nPOWER_SUPPLY_CAPACITY=64\n",
        }
        for k, v in vals.items():
            with open(os.path.join(bat, k), "w", encoding="ascii") as fh:
                fh.write(v)
    return root


def run_sim(qemu, init, root, accel=5000, timeout=60):
    env = dict(os.environ)
    env["V201_SIM_ROOT"] = root
    env["V201_SIM_ACCEL"] = str(accel)
    proc = subprocess.run([qemu, init], env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, timeout=timeout)
    kmsg = open(os.path.join(root, "dev/kmsg"), "r", encoding="ascii",
                errors="replace").read()
    dash = open(os.path.join(root, "proc/begonia_dash2_usb"), "r", encoding="ascii",
                errors="replace").read()
    return proc, kmsg, dash


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--qemu", default="qemu-aarch64-static")
    ap.add_argument("--init", default="./init.sim")
    args = ap.parse_args()
    roots = []

    def root(c, **kw):
        r = make_root(c, **kw)
        roots.append(r)
        return r

    try:
        # 1. default timeout when cmdline has no v201 options
        r = root("console=ttyS0")
        p, k, d = run_sim(args.qemu, args.init, r, accel=50000)
        check("default_exit0", p.returncode == 0, p.stderr[-400:])
        check("default_timeout600", "timeout_s=600" in k and "using default" not in k)
        check("default_15_milestones", len([l for l in k.splitlines() if "MILESTONE" in l and "milestone=" in l]) == 15,
              str([l for l in k.splitlines() if "MILESTONE" in l]))
        check("default_deadline", "DEADLINE elapsed_ms=" in k and "timeout_s=600" in k)
        check("default_poweroff", "POWEROFF_REQUESTED sim=1" in k)
        check("default_dash_boot_mode", "BM boot: normal boot" in d)
        check("default_dash_lines", "M init started timeout=600s" in d and
              "B waiting: control init running, deadline 600s (no userspace shell)" in d and
              "E v201 deadline reached, powering off" in d and "M timeout-600s" in d and
              "B none" in d, d)
        check("default_last_milestone", "M t=540s" in d and "E v201 milestone 540s" in d)

        # 2. custom timeout + milestones
        r = root("v201.timeout=12 v201.milestones=1,2,3 v201.boot_mode=control-sim")
        p, k, d = run_sim(args.qemu, args.init, r, accel=5000)
        check("custom_exit0", p.returncode == 0, p.stderr[-400:])
        check("custom_timeout12", "timeout_s=12 " in k and "timeout_s=12\n" in k)
        check("custom_boot_mode", "boot_mode=control-sim" in k)
        check("custom_milestones", all(("MILESTONE t=%d" % m) in k for m in (1, 2, 3)) and
              "MILESTONE t=5" not in k, k)
        check("custom_deadline12", "DEADLINE elapsed_ms=" in k and "timeout_s=12" in k)
        check("custom_dash", "M init started timeout=12s" in d and "M t=3s" in d and
              "E v201 milestone 3s" in d and "M timeout-12s" in d, d)

        # 3. invalid timeout falls back to default and warns
        r = root("v201.timeout=0")
        p, k, d = run_sim(args.qemu, args.init, r, accel=50000)
        check("invalid_timeout_exit0", p.returncode == 0)
        check("invalid_timeout_warn", "invalid v201.timeout=0 using default 600" in k, k[:800])
        check("invalid_timeout_default", "timeout_s=600" in k)
        r = root("v201.timeout=abc")
        p, k, d = run_sim(args.qemu, args.init, r, accel=50000)
        check("invalid_timeout_abc_warn", "invalid v201.timeout=abc using default 600" in k)

        # 4. power snapshots at tick and deadline, incl dash and boot_state dumps
        r = root("v201.timeout=6 v201.milestones=2")
        p, k, d = run_sim(args.qemu, args.init, r, accel=500)
        check("power_capacity", "power tag=tick prop=capacity value=64|" in k, k[:2000])
        check("power_deadline_temp", "power tag=deadline prop=temp value=-50|" in k)
        check("power_deadline_current", "power tag=deadline prop=current_now value=412000|" in k)
        check("power_deadline_status", "power tag=deadline prop=status value=Charging|" in k)
        check("dump_dash", "dump tag=deadline file=/proc/begonia_dash2_usb" in k)
        check("dump_boot_state", "dump tag=deadline file=/proc/begonia_boot_state" in k)
        check("dump_power", "dump tag=deadline file=/proc/begonia_power/last_probe" in k)

        # 5. missing power supply files are tolerated
        r = root("v201.timeout=3 v201.milestones=1", with_power=False)
        p, k, d = run_sim(args.qemu, args.init, r, accel=500)
        check("nopower_exit0", p.returncode == 0)
        check("nopower_errno_logged", "power tag=" in k and "errno=2" in k)
        check("nopower_still_deadline", "DEADLINE elapsed_ms=" in k and "POWEROFF_REQUESTED sim=1" in k)

        # 6. invalid milestone tokens are skipped
        r = root("v201.timeout=8 v201.milestones=0,abc,5,99999")
        p, k, d = run_sim(args.qemu, args.init, r, accel=5000)
        check("milestone_invalid_exit0", p.returncode == 0)
        check("milestone_only_valid", k.count("MILESTONE") == 2 and "MILESTONE t=5s milestone=5" in k, k[:1500])

        # 7. invalid timeouts at bounds
        r = root("v201.timeout=99999")
        p, k, d = run_sim(args.qemu, args.init, r, accel=50000)
        check("timeout_upper_bound_rejected", "invalid v201.timeout=99999 using default 600" in k)
        r = root("v201.timeout=-1")
        p, k, d = run_sim(args.qemu, args.init, r, accel=50000)
        check("timeout_negative_rejected", "invalid v201.timeout=-1 using default 600" in k)
    finally:
        for r in roots:
            shutil.rmtree(r, ignore_errors=True)
    print("RESULT pass=%d fail=%d" % (PASS, FAIL))
    if FAIL:
        print("FAILURES=" + ",".join(FAILURES))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
