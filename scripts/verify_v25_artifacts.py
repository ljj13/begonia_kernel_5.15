#!/usr/bin/env python3
"""Verify P3-C.19 v25 dist artifacts, config symbols and embedded diagnostics.

This verifier is offline and read-only. It never touches a device.
Profiles: android_diag, power, android_power, touch, combined.
"""
import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

BASE = [
    "CONFIG_BEGONIA_TOUCH_DIAG=y",
    "CONFIG_BEGONIA_WAKEUP_DIAG=y",
    "CONFIG_TOUCHSCREEN_NOVATEK_NVT_TS=y",
    "CONFIG_SPI_MT65XX=y",
    "CONFIG_RTC_CLASS=y",
    "CONFIG_RTC_DRV_MT6397=y",
    "CONFIG_RTC_HCTOSYS=y",
    "CONFIG_BEGONIA_REBOOT_DIAG=y",
    "CONFIG_BEGONIA_REGULATOR_DIAG=y",
    "CONFIG_BEGONIA_REGULATOR_AUDIT=y",
    "CONFIG_BEGONIA_DASH2=y",
    "CONFIG_PSTORE=y",
    "CONFIG_PSTORE_CONSOLE=y",
    "CONFIG_PM_SLEEP=y",
    "CONFIG_PM_WAKELOCKS=y",
    "CONFIG_INPUT_EVDEV=y",
]
POWER = ["CONFIG_BEGONIA_POWER_MON=y", "CONFIG_BEGONIA_BATTERY=y"]
USB = ["CONFIG_USB_MTU3=y", "CONFIG_USB_GADGET=y", "CONFIG_USB_CONFIGFS=y",
       "CONFIG_USB_CONFIGFS_F_FS=y"]
STRINGS = [
    "begonia_touch_diag: input handler registered",
    "begonia_wakeup: diagnostic interface registered",
    "begonia_touch_diag",
    "begonia_wakeup_diag",
]
TOUCH_PINCTRL_STRINGS = [
    "pmx_ts_active",
    "pmx_ts_suspend",
    "pinctrl active selected (pmx_ts_active)",
]
FILES = ["Image", "Image.gz", "mt6785-begonia.dtb", "System.map", ".config",
         "vmlinux", "MANIFEST.txt"]


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist", required=True)
    ap.add_argument("--profile", required=True,
                    choices=["android_diag", "power", "android_power",
                             "touch", "combined"])
    ap.add_argument("--json", required=True)
    args = ap.parse_args()
    d = Path(args.dist)
    checks = {}
    checks["files_present"] = all(
        (d / f).is_file() and (d / f).stat().st_size > 0 for f in FILES)
    cfg = (d / ".config").read_text(errors="replace") if (d / ".config").exists() else ""
    need = list(BASE)
    if args.profile in ("power", "android_power", "combined"):
        need += POWER
    if args.profile in ("touch", "combined"):
        need += USB
    missing = [s for s in need if ("\n" + s + "\n") not in ("\n" + cfg + "\n")]
    checks["config_expected"] = not missing
    checks["config_missing"] = missing
    vmlinux = d / "vmlinux"
    strings = (subprocess.check_output(["strings", "-a", str(vmlinux)],
                                       text=True, errors="replace")
               if vmlinux.exists() else "")
    missing_str = [s for s in STRINGS if s not in strings]
    checks["embedded_diag_strings"] = not missing_str
    checks["embedded_missing"] = missing_str
    missing_pinctrl = [s for s in TOUCH_PINCTRL_STRINGS if s not in strings]
    checks["touch_pinctrl_patch_embedded"] = not missing_pinctrl
    checks["touch_pinctrl_missing"] = missing_pinctrl
    r = subprocess.run(["gzip", "-t", str(d / "Image.gz")], capture_output=True)
    checks["image_gz_valid"] = r.returncode == 0
    manifest_rc = None
    if (d / "MANIFEST.txt").exists():
        v = subprocess.run(["bash", "scripts/verify_dist.sh", str(d)],
                           capture_output=True, text=True)
        manifest_rc = v.returncode
        checks["verify_dist_rc"] = manifest_rc
        checks["verify_dist_tail"] = v.stdout.strip().splitlines()[-2:]
    ok = all(checks[k] for k in ("files_present", "config_expected",
                                 "embedded_diag_strings",
                                 "touch_pinctrl_patch_embedded",
                                 "image_gz_valid"))
    if manifest_rc is not None:
        ok = ok and manifest_rc == 0
    rep = {
        "schema": "begonia-p3c19-v25-artifact-verify/1",
        "verdict": "PASS" if ok else "FAIL",
        "profile": args.profile,
        "dist": str(d),
        "common_head": subprocess.check_output(
            ["git", "-C", "sources/gki/common", "rev-parse", "HEAD"],
            text=True).strip(),
        "common_tree": subprocess.check_output(
            ["git", "-C", "sources/gki/common", "rev-parse", "HEAD^{tree}"],
            text=True).strip(),
        "checks": checks,
        "artifact_sha256": {f: sha(d / f) for f in FILES if (d / f).is_file()},
        "artifact_size": {f: (d / f).stat().st_size for f in FILES if (d / f).is_file()},
        "device_writes": 0,
        "note": "Offline artifact verification only; kernel runtime behavior is not proven.",
    }
    Path(args.json).write_text(json.dumps(rep, indent=2) + "\n")
    print("VERIFY_V25", args.profile, rep["verdict"],
          "missing_cfg=", missing, "missing_str=", missing_str,
          "missing_pinctrl=", missing_pinctrl)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
