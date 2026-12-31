#!/usr/bin/env python3
"""Offline qemu-user behavioural tests for the P3-D.4.3 diagnostic init.

Only init.sim (-DUSBDIAG_SIM) is executed.  It runs as an ordinary unprivileged
process against a synthetic root directory; it cannot mount, reboot, or access
any real device.  The production `init` ELF is never run by this harness.
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path


class CheckFailure(AssertionError):
    pass


def check(condition, message):
    if not condition:
        raise CheckFailure(message)


def write(path, text, binary=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if binary:
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")


def touch(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"")


def create_fixture(base, cmdline, udc_names):
    root = Path(base) / "root"
    (root / "dev").mkdir(parents=True)
    for name in ("console", "null", "zero", "full", "random", "urandom",
                 "kmsg", "ttyS0", "ttyS1", "ttyGS0"):
        touch(root / "dev" / name)

    write(root / "proc/cmdline", cmdline + "\n")
    write(root / "proc/version",
          "Linux version 5.15.0-p3d3-sim (offline qemu-user fixture) "
          "#1 SMP PREEMPT\n")
    write(root / "proc/device-tree/compatible",
          b"qcom,begonia\0qcom,sm6225\0", binary=True)

    # Built-in CONFIGFS_FS creates this sysfs mount point before init runs.
    (root / "sys/kernel/config").mkdir(parents=True)
    (root / "sys/class/udc").mkdir(parents=True)
    write(root / "sys/class/tty/ttyGS0/dev", "246:0\n")
    # A non-ACM tty that must be ignored.
    write(root / "sys/class/tty/tty0/dev", "4:0\n")

    mtu3 = root / "sys/bus/platform/drivers/mtu3"
    mtu3.mkdir(parents=True)
    write(mtu3 / "bind", "")
    write(mtu3 / "unbind", "")
    write(mtu3 / "uevent", "")
    os.symlink("../../../devices/platform/11201000.usb",
               mtu3 / "11201000.usb")
    # Name taken from drivers/phy/mediatek/phy-mtk-mt6785.c.  The enabled
    # p3d3 symbol is CONFIG_PHY_MTK_MT6785_USB, not CONFIG_PHY_MTK_TPHY.
    tphy = root / "sys/bus/platform/drivers/mt6785-usb-phy"
    tphy.mkdir(parents=True)
    write(tphy / "bind", "")
    os.symlink("../../../devices/platform/11e40000.usb-phy",
               tphy / "11e40000.usb-phy")

    for name in udc_names:
        add_udc(root, name)
    return root


def add_udc(root, name="musb-hdrc"):
    target = root / "sys/devices/platform/11201000.usb/udc" / name
    target.mkdir(parents=True, exist_ok=True)
    write(target / "state", "not attached\n")
    write(target / "current_speed", "unknown\n")
    write(target / "maximum_speed", "super-speed\n")
    write(target / "function", "not attached\n")
    write(target / "soft_connect", "disconnect\n")
    link = root / "sys/class/udc" / name
    if not link.is_symlink() and not link.exists():
        os.symlink("../../devices/platform/11201000.usb/udc/" + name, link)


def run_sim(qemu, init, root, timeout=20):
    env = dict(os.environ)
    env["USBDIAG_SIM_ROOT"] = str(root)
    started = time.monotonic()
    try:
        proc = subprocess.run([qemu, str(init)], env=env, timeout=timeout,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True)
    except subprocess.TimeoutExpired as exc:
        raise CheckFailure("qemu simulation timed out after %ss" % timeout) from exc
    elapsed = time.monotonic() - started
    return proc, elapsed


def text_no_prefix(path):
    data = path.read_text(encoding="utf-8", errors="replace")
    return "".join(line[3:] if line.startswith("<6>") else line
                   for line in data.splitlines(keepends=True))


def report_blocks(text):
    begin = "=== USBDIAG REPORT version=p3d6-usbdiag-2.0"
    end = "=== END USBDIAG REPORT ==="
    out, pos = [], 0
    while True:
        a = text.find(begin, pos)
        if a < 0:
            break
        b = text.find(end, a)
        check(b >= 0, "diagnostic report has no END marker")
        out.append(text[a:b + len(end)])
        pos = b + len(end)
    return out


def dump_failure(name, root, proc, elapsed):
    print("FAIL %s (exit=%s, %.2fs)" % (name, proc.returncode, elapsed))
    print("--- qemu stdout ---\n" + proc.stdout[-4000:])
    print("--- qemu stderr ---\n" + proc.stderr[-4000:])
    for rel in ("dev/kmsg", "dev/ttyS0", "run/usbdiag/usbdiag.log"):
        p = root / rel
        if p.exists():
            print("--- %s (tail) ---\n%s" % (rel, p.read_text(
                encoding="utf-8", errors="replace")[-6000:]))


def assert_success(proc, elapsed, name):
    check(proc.returncode == 0, "%s: exit code %s" % (name, proc.returncode))
    check(proc.stderr == "", "%s: unexpected qemu stderr: %r" %
          (name, proc.stderr[-500:]))


def test_ready(qemu, init, work):
    name = "ready_eacm"
    root = create_fixture(
        work / name,
        "console=ttyS0 earlycon ignore_loglevel usbdiag.timeout=2 "
        "usbdiag.interval=1 usbdiag.fulllog=0 usbdiag.action=poweroff",
        ["musb-hdrc"])
    # Unified boot-state snapshot + simpleDRM fbdev sysfs node for SCREEN.
    write(root / "proc/begonia_boot_state",
          "# begonia-boot-state v1\n"
          "meta event_seq=11 msg_seq=2 stage_id=9 stage=late stage_ts_ms=4321 "
          "last_errno=0 wdt_pings=3\n"
          "subsystem usb_phy READY 0 100 5 MT6785 USB PHY probe ok\n"
          "subsystem mtu3 READY 0 110 5 MTU3 probe ok dr_mode=2\n"
          "subsystem udc READY 0 120 6 UDC registered as mtu3\n"
          "subsystem display READY 0 130 7 simpledrm fbdev 720x1600 active\n")
    (root / "sys/class/graphics/fb0").mkdir(parents=True)
    proc, elapsed = run_sim(qemu, init, root)
    assert_success(proc, elapsed, name)
    raw = (root / "dev/kmsg").read_text()
    klog = text_no_prefix(root / "dev/kmsg")
    serial = text_no_prefix(root / "dev/ttyS0")
    acm = (root / "dev/ttyGS0").read_text()
    ramlog = (root / "run/usbdiag/usbdiag.log").read_text()

    check(raw.startswith("<6>USBDIAG: +"), "kmsg lacks <6> USBDIAG prefix")
    for needle in (
        "BOOT_BEGIN version=p3d6-usbdiag-2.0",
        "LOGGING_INIT version=p3d6-usbdiag-2.0",
        "PROFILE combined=p3d9-combined marker=BEGONIA-COMBINED-0001 "
        "version=p3d6-usbdiag-2.0 serial=BEGONIA-P3D6-0001",
        "STAGE mount proc target=/proc", "MOUNT_OK fstype=proc target=/proc",
        "STAGE mount sysfs target=/sys", "MOUNT_OK fstype=sysfs target=/sys",
        "STAGE mount devtmpfs target=/dev",
        "MOUNT_OK fstype=devtmpfs target=/dev",
        "STAGE mount configfs target=/sys/kernel/config",
        "MOUNT_OK fstype=configfs target=/sys/kernel/config",
        "KERNEL_VERSION Linux version 5.15.0-p3d3-sim",
        "DEVICE_TREE_COMPATIBLE qcom,begonia,qcom,sm6225",
        "CONFIG timeout_s=2 (0=disabled) interval_s=1 fulllog_s=0 "
        "(0=disabled) host_timeout_s=900 (0=disabled) action=poweroff "
        "requested_udc=<auto> proto=2",
        "UDC_SCAN when=BOOT dir=/sys/class/udc count=1 names=musb-hdrc",
        "UDC_DEVICE when=BOOT name=musb-hdrc sysfs_link="
        "../../devices/platform/11201000.usb/udc/musb-hdrc",
        "GADGET_ROOT_CREATED path=/sys/kernel/config/usb_gadget/g1",
        "GADGET_CONFIG_READY ok=1 vid=0x18d1 pid=0xd6d6 config=c.1 "
        "function=acm.usb0",
        "CFG_LINK ok path=/sys/kernel/config/usb_gadget/g1/configs/c.1/"
        "acm.usb0 -> functions/acm.usb0",
        "GADGET_BOUND udc=musb-hdrc function=acm.usb0",
        "UDC_STATE_CHANGE udc=musb-hdrc from=<initial> to=configured",
        "USB_CONFIGURED udc=musb-hdrc vid=0x18d1 pid=0xd6d6 config=c.1 "
        "function=acm.usb0",
        # The fixture pre-creates /dev/ttyGS0; the production path would
        # additionally log ACM_TTY_NODE_CREATED when it has to mknod it.
        "ACM_TTY_READY device=/dev/ttyGS0 ttygs_count=1",
        "ACM_SERIAL_OPEN path=/dev/ttyGS0",
        "BOOT_COMPLETE gadget_created=1 config_ok=1 bound=1 udc=musb-hdrc "
        "ttygs=ttyGS0",
        "STATUS elapsed_ms=", "bound=1 udc=musb-hdrc state=configured "
        "speed=high-speed ttygs=ttyGS0",
        "TIMEOUT elapsed_ms=", "timeout_s=2 action=poweroff",
        "POWER_ACTION simulated action=poweroff "
        "result=not-executed-in-sim",
    ):
        check(needle in klog, "kmsg missing %r" % needle)
    check("ERROR_EVENT" not in klog and "WARN_EVENT" not in klog,
          "ready fixture produced unexpected error/warning events")
    check("BOOT_COMPLETE" in klog and "errors=0 warnings=0" in
          klog.split("BOOT_COMPLETE", 1)[1].splitlines()[0],
          "BOOT_COMPLETE did not report zero errors/warnings")
    check(klog.count("STATUS elapsed_ms=") >= 2,
          "expected periodic status at 1s and 2s")
    check("TIMEOUT elapsed_ms=" in klog.splitlines()[-2] or
          any(line.startswith("USBDIAG: +") and "TIMEOUT elapsed_ms=" in line
              for line in klog.splitlines()[-6:]),
          "timeout was not near the final log lines")
    # ttyS0 keeps the raw boot console; ACM carries the framed v2 protocol
    # in which live LOG lines are interleaved with HELLO/STATUS/HEARTBEAT.
    for needle in ("BOOT_BEGIN", "GADGET_BOUND", "STATUS elapsed_ms=",
                   "TIMEOUT elapsed_ms=",
                   "=== USBDIAG REPORT version=p3d6-usbdiag-2.0 "
                   "reason=timeout ==="):
        check(needle in serial, "ttyS0 missing %r" % needle)
    check("reason=udc_configured" in serial, "serial lacks configured report")
    for needle in ("BOOT_BEGIN", "GADGET_BOUND", "STATUS elapsed_ms=",
                   "TIMEOUT elapsed_ms=", "LOG ", "HEARTBEAT proto=2 ",
                   "profile=p3d9-combined combined=BEGONIA-COMBINED-0001",
                   "SCREEN type=screen fb_ready=1 dashboard_ready=1 ",
                   "uptime_s=0 wdt_pings=3 last_stage=late last_errno=0 "
                   "usb_phy=READY "
                   "mtu3=READY udc=READY",
                   "REPORT_BEGIN proto=2 reason=timeout bytes=",
                   "END proto=2 reason=boot_timeout action=poweroff"):
        check(needle in acm, "ttyGS0 ACM missing %r" % needle)
    screens = [ln for ln in acm.splitlines() if ln.startswith("SCREEN ")]
    check(len(screens) >= 2, "expected SCREEN on acm_open and periodic STATUS")
    first_screen = acm.splitlines().index(screens[0])
    status_idx = acm.splitlines().index(
        next(ln for ln in acm.splitlines() if ln.startswith("STATUS ")))
    check(status_idx < first_screen, "SCREEN is not after STATUS replay")
    for ln in screens:
        m = re.search(r" tx=(\d+) rx=(\d+) reason=(acm_open|periodic)$", ln)
        check(m is not None and int(m.group(1)) > 0,
              "SCREEN lacks moving tx counter/reason: %r" % ln)
    check(any("reason=periodic" in ln for ln in screens),
          "periodic STATUS tick carried no SCREEN")
    check("reason=udc_configured" in acm, "ACM lacks report metadata")
    check("reason=timeout" in ramlog, "ramlog lacks timeout report")
    check(ramlog.count("=== END USBDIAG REPORT ===") >= 2,
          "ramlog should contain configured and timeout reports")

    g1 = root / "sys/kernel/config/usb_gadget/g1"
    attrs = {
        "idVendor": "0x18d1", "idProduct": "0xd6d6",
        "bcdDevice": "0x0100", "bcdUSB": "0x0200",
        "bDeviceClass": "0x02", "bDeviceSubClass": "0x00",
        "bDeviceProtocol": "0x00", "bMaxPacketSize0": "64",
        "strings/0x409/serialnumber": "BEGONIA-P3D6-0001",
        "strings/0x409/manufacturer": "Begonia USB Diagnostics",
        "strings/0x409/product": "Begonia P3D6 USB Diagnostic ACM",
        "configs/c.1/MaxPower": "250", "configs/c.1/bmAttributes": "0x80",
        "configs/c.1/strings/0x409/configuration":
            "P3D6 read-only diagnostic serial",
        # Bound with musb-hdrc during the run, then explicitly unbound by the
        # timeout poweroff policy (verified via klog below).
        "UDC": "none",  # regular fixture retains store bytes, not kernel show()
    }
    check("GADGET_BOUND udc=musb-hdrc" in klog and
          "UDC_UNBOUND reason=boot_timeout udc=musb-hdrc" in klog,
          "ready fixture did not bind then unbind on timeout")
    for rel, value in attrs.items():
        p = g1 / rel
        check(p.is_file(), "configfs attribute missing: %s" % rel)
        check(p.read_bytes() == value.encode("ascii"),
              "attribute %s bytes %r != %r" % (rel, p.read_bytes(),
                                               value.encode("ascii")))
    for rel in ("strings/0x409", "configs/c.1", "configs/c.1/strings/0x409",
                "functions/acm.usb0"):
        check((g1 / rel).is_dir(), "configfs directory missing: %s" % rel)
    link = g1 / "configs/c.1/acm.usb0"
    check(link.is_symlink(), "ACM function link is not a symlink")
    check(os.readlink(link) == "functions/acm.usb0",
          "unexpected ACM symlink target %r" % os.readlink(link))
    check(not (root / "dev/tty0").exists(),
          "non-ttyGS sysfs entry must not produce a device node")

    cfg_report = [r for r in report_blocks(ramlog)
                  if "reason=udc_configured" in r.splitlines()[0]][0]
    for needle in (
        "SUMMARY elapsed_ms=", "errors=0 warnings=0 events_dropped=0 bound=1 "
        "udc_count=1 config_ok=1",
        "MOUNTS proc=1 sysfs=1 devtmpfs=1 configfs=1",
        "GADGET configfs=1 root_created=1 config_ok=1 bound=1 "
        "bound_udc=musb-hdrc ttygs=ttyGS0 acm_fd=",
        "EVENT_COUNT 0", "UDC_COUNT 1", "UDC name=musb-hdrc bound=1",
        "UDC_ATTR udc=musb-hdrc attr=state value=configured",
        "UDC_ATTR udc=musb-hdrc attr=current_speed value=high-speed",
        "UDC_ATTR udc=musb-hdrc attr=maximum_speed value=super-speed",
        "PLATFORM_DRIVER_MTU3_ENTRIES:11201000.usb,bind,uevent,unbind",
        "PLATFORM_DRIVER_MT6785_USB_PHY_ENTRIES:11e40000.usb-phy,bind",
        "CFGFS_ATTR /idVendor = 0x18d1",
        "CFGFS_ATTR /idProduct = 0xd6d6",
        "CFGFS_ATTR /configs/c.1/MaxPower = 250",
        "CFGFS_LINK /configs/c.1/acm.usb0 -> functions/acm.usb0",
        "CFGFS_DIR /functions/acm.usb0/",
        "CFGFS_ATTR /UDC = musb-hdrc",
        "--- KERNEL LOG BEGIN (klogctl SYSLOG_ACTION_READ_ALL) ---",
        "[sim] klogctl not executed under qemu-aarch64 user-mode",
        "--- KERNEL LOG END ---",
    ):
        check(needle in cfg_report, "configured report missing %r" % needle)
    timeout_report = [r for r in report_blocks(ramlog)
                      if "reason=timeout" in r.splitlines()[0]][0]
    check("CONFIG timeout_s=2 (0=disabled) interval_s=1 fulllog_s=0 "
          "(0=disabled) action=poweroff requested_udc=<auto>" in timeout_report,
          "timeout report mutated configured values")
    status = root / "run/usbdiag/status.txt"
    check(status.is_file(), "emergency status snapshot missing")
    check("reason=after_timeout" in status.read_text(),
          "emergency snapshot was not refreshed after timeout")
    return {"name": name, "exit": proc.returncode, "elapsed_s": round(elapsed, 3),
            "kmsg_lines": len(klog.splitlines()), "reports": len(report_blocks(ramlog))}


def test_no_udc(qemu, init, work):
    name = "no_udc_error_record"
    root = create_fixture(
        work / name,
        "quiet loglevel=4 usbdiag.timeout=1 usbdiag.interval=1 "
        "usbdiag.action=poweroff",
        [])
    proc, elapsed = run_sim(qemu, init, root)
    assert_success(proc, elapsed, name)
    klog = text_no_prefix(root / "dev/kmsg")
    ramlog = (root / "run/usbdiag/usbdiag.log").read_text()
    for needle in (
        "UDC_SCAN when=BOOT dir=/sys/class/udc count=0 names=<none>",
        "ERROR_EVENT seq=1 code=UDC_NOT_FOUND stage=UDC_BIND errno=2(ENOENT) "
        "detail=no entries below /sys/class/udc; gadget configured but "
        "cannot bind (when=BOOT)",
        "UDC_BIND_SKIPPED reason=BOOT udc_count=0",
        "GADGET_CONFIG_READY ok=1",
        "BOOT_COMPLETE gadget_created=1 config_ok=1 bound=0",
        "STATUS elapsed_ms=", "bound=0 udc_count=0",
        "TIMEOUT elapsed_ms=",
    ):
        check(needle in klog, "no-UDC kmsg missing %r" % needle)
    check(klog.count("code=UDC_NOT_FOUND") == 1,
          "missing UDC should be recorded once, not every tick")
    for rel, value in (("idVendor", "0x18d1"), ("idProduct", "0xd6d6"),
                       ("configs/c.1/MaxPower", "250")):
        p = root / "sys/kernel/config/usb_gadget/g1" / rel
        check(p.read_text() == value, "config not fully created without UDC")
    check(not (root / "sys/kernel/config/usb_gadget/g1/UDC").exists(),
          "UDC must not be written when no UDC exists")
    report = [r for r in report_blocks(ramlog)
              if "reason=timeout" in r.splitlines()[0]][0]
    for needle in (
        "SUMMARY elapsed_ms=", "errors=1 warnings=0 events_dropped=0 bound=0 "
        "udc_count=0 config_ok=1",
        "EVENT level=ERROR seq=1 code=UDC_NOT_FOUND stage=UDC_BIND "
        "errno=2(ENOENT)",
        "UDC_COUNT 0", "GADGET configfs=1 root_created=1 config_ok=1 bound=0 "
        "bound_udc=<none>",
    ):
        check(needle in report, "no-UDC report missing %r" % needle)
    return {"name": name, "exit": proc.returncode, "elapsed_s": round(elapsed, 3),
            "recorded_errors": 1}


def test_late_udc(qemu, init, work):
    name = "late_udc_hot_bind"
    root = create_fixture(
        work / name,
        "usbdiag.timeout=4 usbdiag.interval=1 usbdiag.fulllog=0 "
        "usbdiag.action=poweroff",
        [])
    stop = threading.Event()

    def provider():
        if not stop.wait(1.6):
            add_udc(root, "musb-hdrc")

    thread = threading.Thread(target=provider, daemon=True)
    thread.start()
    try:
        proc, elapsed = run_sim(qemu, init, root, timeout=20)
    finally:
        stop.set()
        thread.join(timeout=2)
    assert_success(proc, elapsed, name)
    klog = text_no_prefix(root / "dev/kmsg")
    ramlog = (root / "run/usbdiag/usbdiag.log").read_text()
    for needle in (
        "UDC_SCAN when=BOOT dir=/sys/class/udc count=0 names=<none>",
        "BOOT_COMPLETE gadget_created=1 config_ok=1 bound=0",
        "UDC_APPEARED count=1 after_boot=1",
        "UDC_BIND_BEGIN reason=MONITOR udc=musb-hdrc",
        "GADGET_BOUND udc=musb-hdrc function=acm.usb0",
        "USB_CONFIGURED udc=musb-hdrc vid=0x18d1 pid=0xd6d6",
        "STATUS elapsed_ms=", "bound=1 udc=musb-hdrc state=configured",
        "TIMEOUT elapsed_ms=",
    ):
        check(needle in klog, "late-UDC kmsg missing %r" % needle)
    boot = klog.split("BOOT_COMPLETE", 1)[1].splitlines()[0]
    check("bound=0" in boot, "boot unexpectedly saw the late UDC")
    check("code=UDC_NOT_FOUND" in klog,
          "the genuine boot-time absence was not recorded")
    check("code=UDC_NOT_FOUND" not in klog.split("UDC_APPEARED", 1)[1],
          "absence error was repeated after the UDC appeared")
    check("CFG_WRITE ok path=" in klog and
          "/g1/UDC value=musb-hdrc" in klog and
          "GADGET_BOUND udc=musb-hdrc" in klog,
          "late UDC was not written to configfs")
    # New v2 policy: the boot timeout performs an explicit UDC unbind so the
    # host sees a disconnect before poweroff.
    check((root / "sys/kernel/config/usb_gadget/g1/UDC").read_bytes() == b"none",
          "timeout shutdown did not unbind the late UDC")
    report = [r for r in report_blocks(ramlog)
              if "reason=udc_configured" in r.splitlines()[0]][0]
    check("bound=1 udc_count=1 config_ok=1" in report,
          "late-bind configured report lacks bound summary")
    check("CFGFS_ATTR /UDC = musb-hdrc" in report,
          "late-bind report lacks UDC attribute")
    return {"name": name, "exit": proc.returncode, "elapsed_s": round(elapsed, 3),
            "late_bind": True}


def test_cmdline_and_fallback(qemu, init, work):
    name = "cmdline_validation_and_udc_fallback"
    root = create_fixture(
        work / name,
        "usbdiag.timeout=1 usbdiag.interval=0 usbdiag.fulllog=bad "
        "usbdiag.action=bogus usbdiag.udc=missing-udc usbdiag.unknown=1 "
        "usbdiag.timeout=bad usbdiag.interval=1",
        ["musb-hdrc"])
    proc, elapsed = run_sim(qemu, init, root)
    assert_success(proc, elapsed, name)
    klog = text_no_prefix(root / "dev/kmsg")
    for needle in (
        "WARN_EVENT seq=1 code=CMDLINE_BAD_VALUE stage=CMDLINE errno=22(EINVAL) "
        "detail=option=interval value=0; default_interval_s=5",
        "code=CMDLINE_BAD_VALUE stage=CMDLINE errno=22(EINVAL) "
        "detail=option=fulllog value=bad; default_fulllog_s=60",
        "detail=option=action value=bogus; allowed=poweroff|reboot|stay",
        "code=CMDLINE_UNKNOWN_OPTION stage=CMDLINE errno=22(EINVAL) "
        "detail=unknown option=usbdiag.unknown ignored",
        "detail=option=timeout value=bad; default_timeout_s=1800",
        "detail=requested=missing-udc; falling back to first sorted UDC="
        "musb-hdrc",
        "CONFIG timeout_s=1 (0=disabled) interval_s=1 fulllog_s=60 "
        "(0=disabled) host_timeout_s=900 (0=disabled) action=poweroff "
        "requested_udc=missing-udc proto=2",
        "GADGET_BOUND udc=musb-hdrc",
    ):
        check(needle in klog, "cmdline/fallback kmsg missing %r" % needle)
    check(klog.count("ERROR_EVENT") == 0,
          "invalid cmdline values should warn, not error")
    check(klog.count("WARN_EVENT") == 6,
          "expected 6 warnings (5 cmdline + 1 fallback), got %d" %
          klog.count("WARN_EVENT"))
    ramlog = (root / "run/usbdiag/usbdiag.log").read_text()
    report = [r for r in report_blocks(ramlog)
              if "reason=timeout" in r.splitlines()[0]][0]
    for needle in (
        "errors=0 warnings=6 events_dropped=0 bound=1",
        "requested_udc=missing-udc",
        "EVENT level=WARN seq=6 code=REQUESTED_UDC_NOT_FOUND stage=UDC_BIND",
        "CFGFS_ATTR /UDC = musb-hdrc",
    ):
        check(needle in report, "cmdline/fallback report missing %r" % needle)
    return {"name": name, "exit": proc.returncode, "elapsed_s": round(elapsed, 3),
            "warnings": 6}


def main():
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--qemu", default="qemu-aarch64-static")
    parser.add_argument("--init", default=str(here.parent / "init.sim"))
    parser.add_argument("--workdir", default=None)
    parser.add_argument("--keep", action="store_true")
    parser.add_argument("--json-out", default=None)
    args = parser.parse_args()
    init = Path(args.init).resolve()
    check(init.is_file(), "simulation binary not found: %s" % init)
    work = Path(tempfile.mkdtemp(prefix="usbdiag-sim-",
                                 dir=args.workdir or "/tmp"))
    tests = [test_ready, test_no_udc, test_late_udc,
             test_cmdline_and_fallback]
    results, failed = [], 0
    try:
        for fn in tests:
            name = fn.__name__
            test_dir = work / name
            test_dir.mkdir()
            # Each fixture lives under work/<name>/root; run_sim only gets root.
            # Patch helper lookup for failure diagnostics.
            root = None
            try:
                result = fn(args.qemu, init, work)
                results.append(result)
                print("PASS %-38s exit=%s elapsed=%.2fs" %
                      (result["name"], result["exit"], result["elapsed_s"]))
            except CheckFailure as exc:
                failed += 1
                print("FAIL %s: %s" % (name, exc))
                # Best-effort dump of the fixture's logs.
                root = test_dir / "root" / "root"
                # create_fixture was called with work/<name> as base, so root
                # is work/<name>/root (not nested); correct below.
                cand = work / {"test_ready": "ready_eacm",
                               "test_no_udc": "no_udc_error_record",
                               "test_late_udc": "late_udc_hot_bind",
                               "test_cmdline_and_fallback":
                                   "cmdline_validation_and_udc_fallback"}[name] / "root"
                if cand.exists() and cand.is_dir():
                    for rel in ("dev/kmsg", "run/usbdiag/usbdiag.log"):
                        p = cand / rel
                        if p.exists():
                            print("--- %s (tail) ---\n%s" %
                                  (rel, p.read_text(errors="replace")[-5000:]))
            except Exception as exc:
                failed += 1
                print("ERROR %s: %r" % (name, exc))
        summary = {"suite": "p3d6-usbdiag-qemu-user", "passed": len(results),
                   "failed": failed, "tests": results}
        if args.json_out:
            Path(args.json_out).write_text(json.dumps(summary, indent=2) + "\n",
                                           encoding="utf-8")
        print(json.dumps(summary))
        return 1 if failed else 0
    finally:
        if args.keep:
            print("kept workdir: %s" % work)
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
