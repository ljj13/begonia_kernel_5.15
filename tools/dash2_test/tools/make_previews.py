#!/usr/bin/env python3
"""Run the host render test and convert every scenario .raw frame into PNG."""
import os, subprocess, sys
here = os.path.dirname(os.path.abspath(__file__))
d = os.path.dirname(here)
out = os.path.join(d, "preview")
os.makedirs(out, exist_ok=True)
r = subprocess.run([os.path.join(d, "dash2_test"), out], capture_output=True, text=True)
print(r.stdout, end=""); print(r.stderr, end="")
if r.returncode:
    sys.exit(r.returncode)
names = {
 "01_normal": "01_normal_control.png", "02_gauge_missing": "02_battery_gauge_missing.png",
 "03_ufs_fault": "03_ufs_fault.png", "04_usb_wait_enum": "04_usb_waiting_enum.png",
 "05_wdt_risk": "05_wdt_timeout_risk.png", "06_android_keymaster": "06_android_wait_keymaster.png",
 "07_poweroff_request": "07_poweroff_request.png",
}
for raw, png in names.items():
    subprocess.run([sys.executable, os.path.join(here, "raw_to_png.py"), os.path.join(out, raw + ".raw"), os.path.join(out, png)], check=True)
    os.remove(os.path.join(out, raw + ".raw"))
    print("wrote", png)
