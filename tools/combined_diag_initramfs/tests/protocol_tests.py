#!/usr/bin/env python3
"""Protocol v2 QEMU-user behavioural + abnormal-path tests for begonia USB diag.

Only init.sim (-DUSBDIAG_SIM) is executed as an unprivileged host process
against throw-away synthetic roots.  No real device, mount, or reboot is used.
Coverage: command whitelist/read-only contract, STATUS snapshot fields,
heartbeat, CDC-ACM disconnect/reconnect + ring replay, host inactivity
shutdown, UDC bind failure, gadget config failure, and bounded-ring overflow.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

FRAME_KEYS = ("BEGONIA-DIAG", "HELLO", "STATUS", "LOG", "LOG_REPLAY_DONE",
              "HEARTBEAT", "PONG", "VERSION", "HELP", "ERR", "END", "SCREEN",
              "REPORT_BEGIN", "REPORT_RAW", "REPORT_END", "KLOG", "KLOG_END",
              "REGULATOR", "TOUCH")


class Fail(AssertionError):
    pass


def check(cond, msg):
    if not cond:
        raise Fail(msg)


def write(path, text, binary=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    if binary:
        path.write_bytes(text)
    else:
        path.write_text(text, encoding="utf-8")


def make_root(base, cmdline, udc=True, rich=False, klog_text=None):
    root = base / "root"
    (root / "dev").mkdir(parents=True)
    for name in ("console", "null", "zero", "full", "random", "urandom",
                 "kmsg", "ttyS0", "ttyS1", "ttyGS0"):
        write(root / "dev" / name, "")
    write(root / "proc/cmdline", cmdline + "\n")
    write(root / "proc/version",
          "Linux version 5.15.216-begonia-sim (offline qemu fixture) "
          "#1 SMP PREEMPT\n")
    write(root / "proc/uptime", "123.45 234.56\n")
    write(root / "proc/device-tree/compatible",
          b"mediatek,mt6785\0mediatek,begonia\0", binary=True)
    (root / "sys/kernel/config").mkdir(parents=True)
    (root / "sys/class/udc").mkdir(parents=True)
    write(root / "sys/class/tty/ttyGS0/dev", "246:0\n")
    write(root / "sys/class/tty/tty0/dev", "4:0\n")
    if udc:
        add_udc(root)
    if rich:
        # UFS: MediaTek host driver with one bound platform device.
        (root / "sys/bus/platform/drivers/ufshcd-mtk/112b0000.ufshci").mkdir(
            parents=True)
        # Watchdog: patch 0037 param + bound mtk-wdt platform device.
        write(root / "sys/module/mtk_wdt/parameters/begonia_wdt_keepalive",
              "Y\n")
        (root / "sys/bus/platform/drivers/mtk-wdt/10007000.watchdog").mkdir(
            parents=True)
        # DRM: card0 with one connected DSI connector and driver link.
        write(root / "sys/class/drm/card0-DSI-1/status", "connected\n")
        (root / "sys/class/drm/card0/device").mkdir(parents=True)
        os.symlink("../../../../bus/platform/drivers/mtk-drm",
                   root / "sys/class/drm/card0/device/driver")
    if klog_text is not None:
        write(base / "fixture_klog.txt", klog_text)
    return root


def add_udc(root, name="musb-hdrc"):
    target = root / "sys/devices/platform/11201000.usb/udc" / name
    target.mkdir(parents=True, exist_ok=True)
    write(target / "state", "not attached\n")
    write(target / "current_speed", "unknown\n")
    write(target / "maximum_speed", "super-speed\n")
    write(target / "function", "not attached\n")
    write(target / "soft_connect", "disconnect\n")
    os.symlink("../../devices/platform/11201000.usb/udc/" + name,
               root / "sys/class/udc" / name)


def klog(root):
    p = root / "dev/kmsg"
    if not p.exists():
        return ""
    data = p.read_text(encoding="utf-8", errors="replace")
    return "".join(s[3:] if s.startswith("<6>") else s
                   for s in data.splitlines(keepends=True))


def acm_text(root):
    p = root / "dev/ttyGS0"
    return p.read_text(encoding="utf-8", errors="replace") if p.exists() else ""


def parse_frames(text):
    frames = []
    for line in text.splitlines():
        if not line:
            continue
        key = None
        for k in FRAME_KEYS:
            if line.startswith(k + " "):
                key = k
                break
        if key is None:
            continue
        body = line[len(key) + 1:]
        if key in ("LOG", "REPORT_RAW", "KLOG", "REGULATOR", "TOUCH",
                   "BATTERY", "THERMAL"):
            # text= is free-form and runs to end of line.
            pos = body.find(" text=")
            if pos >= 0:
                fields = parse_kv(body[:pos])
                fields["text"] = body[pos + 6:]
            else:
                fields = {"text": body}
            fields["_key"] = key
            frames.append(fields)
        elif key == "BEGONIA-DIAG":
            parts = body.split()
            fields = parse_kv(" ".join(parts[1:]))
            fields["_key"] = "HELLO"
            fields["_tag"] = parts[0] if parts else ""
            frames.append(fields)
        elif key in ("LOG_REPLAY_DONE", "PONG"):
            # mixed fixed tokens and k=v
            fields = parse_kv(body)
            fields["_key"] = key
            frames.append(fields)
        else:
            fields = parse_kv(body)
            fields["_key"] = key
            frames.append(fields)
    return frames


def parse_kv(body):
    out = {}
    for tok in body.split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k] = v
        elif tok:
            out.setdefault("_words", []).append(tok)
    return out


class Sim:
    def __init__(self, qemu, init, root, extra_env=None, hostin=None,
                 klog_file=None):
        env = dict(os.environ)
        env["USBDIAG_SIM_ROOT"] = str(root)
        if hostin is not None:
            env["USBDIAG_SIM_HOSTIN"] = str(hostin)
        if klog_file is not None:
            env["USBDIAG_SIM_KLOG"] = str(klog_file)
        if extra_env:
            env.update(extra_env)
        self.root = root
        self.t0 = time.monotonic()
        self.proc = subprocess.Popen([qemu, str(init)], env=env,
                                     stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, text=True)
        self._out = None

    def wait_for(self, pred, timeout, what):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            if pred():
                return
            if self.proc.poll() is not None:
                # one last read
                if pred():
                    return
                break
            time.sleep(0.04)
        self.dump()
        raise Fail("timeout waiting for %s" % what)

    def finish(self, timeout=15):
        try:
            out, err = self.proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            out, err = self.proc.communicate()
            raise Fail("qemu did not exit in %ss" % timeout)
        self._out = (out, err)
        return self.proc.returncode, out, err

    def dump(self):
        print("--- klog tail ---")
        print(klog(self.root)[-5000:])
        print("--- acm tail ---")
        print(acm_text(self.root)[-5000:])
        if self._out:
            print("--- stderr ---\n" + self._out[1][-2000:])

    def ok(self, timeout=15):
        rc, out, err = self.finish(timeout)
        check(rc == 0, "init.sim exit code %s stderr=%r" % (rc, err[-500:]))
        check(err == "", "unexpected qemu stderr %r" % err[-500:])
        return out


BASE_CMD = ("console=ttyS0 usbdiag.interval=1 usbdiag.fulllog=0 "
            "usbdiag.action=poweroff ")


def test_protocol_commands(qemu, init, work):
    name = "protocol_whitelist_status_logs"
    base = work / name
    ktext = (
        "[  10.1] random noise line should be filtered out\n"
        "[  10.2] begonia-usb: mtu3 gadget probe ok\n"
        "[  10.3] mtk_wdt: begonia watchdog keepalive armed\n"
        "[  10.4] ufshcd-mtk 112b0000.ufshci: UFS link up\n"
        "[  10.5] mtk-drm: panel present\n")
    root = make_root(base, BASE_CMD + "usbdiag.timeout=3 "
                     "usbdiag.host_timeout=10", rich=True, klog_text=ktext)
    hostin = base / "hostin"
    write(hostin, "")
    sim = Sim(qemu, init, root, hostin=hostin, klog_file=base / "fixture_klog.txt")
    sim.wait_for(lambda: "STATUS proto=2" in acm_text(root) and
                 "BEGONIA-DIAG HELLO" in acm_text(root), 1.5,
                 "initial HELLO + STATUS")
    with hostin.open("a") as f:
        f.write("PING\nSTATUS\nVERSION\nHELP\nLOGS\nSHELL\nrm -rf /\nREPORT\n")
        f.flush()
    sim.wait_for(lambda: "REPORT_END proto=2 reason=host_request" in acm_text(root),
                 2.5, "REPORT_END")
    sim.ok(timeout=8)
    raw = acm_text(root)
    frames = parse_frames(raw)
    hellos = [f for f in frames if f["_key"] == "HELLO"]
    check(len(hellos) >= 1, "no HELLO")
    h = hellos[0]
    for k, v in {"proto": "2", "version": "p3d6-usbdiag-2.0",
                 "serial": "BEGONIA-P3D6-0001", "vid": "0x18d1",
                 "pid": "0xd6d6", "transport": "cdc-acm", "readonly": "1",
                 "session": "1", "log_ring_max": "256",
                 "reason": "acm_open"}.items():
        check(h.get(k) == v, "HELLO %s=%r != %r" % (k, h.get(k), v))
    seq = int(h["log_seq"])
    check(seq > 0, "HELLO log_seq not positive")
    ring = []
    for f in frames:
        if f["_key"] == "LOG_REPLAY_DONE":
            break
        if f["_key"] == "LOG" and f.get("ring") == "1":
            ring.append(f)
    check(len(ring) == min(seq, 256), "initial replay count %d != %d" %
          (len(ring), min(seq, 256)))
    check([int(f["seq"]) for f in ring] == list(range(seq - len(ring) + 1, seq + 1)),
          "initial replay sequence not contiguous/ending at log_seq")

    statuses = [f for f in frames if f["_key"] == "STATUS"]
    s0 = statuses[0]
    expected = {"proto": "2", "reason": "acm_open", "system_uptime_s": "123",
                "kernel": "5.15.216-begonia-sim", "boot_stage": "configured",
                "usb": "configured", "udc": "musb-hdrc",
                "udc_state": "configured", "speed": "high-speed",
                "ufs": "bound", "ufs_driver": "ufshcd-mtk",
                "watchdog": "bound", "wdt_identity": "mtk-wdt",
                "wdt_keepalive": "Y", "drm": "present",
                "drm_driver": "mtk-drm", "drm_connectors": "1/1",
                "ttygs": "ttyGS0", "acm": "open", "acm_sessions": "1",
                "log_ring_count": str(min(seq, 256)),
                "log_dropped": str(max(seq - 256, 0))}
    for k, v in expected.items():
        check(s0.get(k) == v, "STATUS %s=%r != %r" % (k, s0.get(k), v))
    check(int(s0["udc_count"]) == 1 and
          int(s0["log_dropped"]) == max(seq - 256, 0),
          "STATUS udc_count/log_dropped wrong")
    cmd_status = [f for f in statuses if f.get("reason") == "cmd_status"]
    check(len(cmd_status) == 1, "STATUS command did not produce one frame")
    check(int(cmd_status[0]["seq"]) > int(s0["seq"]), "STATUS seq did not advance")

    hbs = [f for f in frames if f["_key"] == "HEARTBEAT"]
    check(len(hbs) >= 2, "expected periodic HEARTBEATs, got %d" % len(hbs))
    check(all(f.get("proto") == "2" and f.get("boot_stage") for f in hbs),
          "HEARTBEAT missing proto/boot_stage")
    check([int(f["seq"]) for f in hbs] == list(range(1, len(hbs) + 1)),
          "HEARTBEAT seq not monotonic from 1")
    check(any(f.get("usb") == "configured" and f.get("ufs") == "bound"
              for f in hbs), "HEARTBEAT missing usb/ufs state")

    pongs = [f for f in frames if f["_key"] == "PONG"]
    check(len(pongs) == 1, "PING did not yield one PONG")
    versions = [f for f in frames if f["_key"] == "VERSION"]
    check(len(versions) == 1 and versions[0].get("readonly") == "1" and
          versions[0].get("version") == "p3d6-usbdiag-2.0", "VERSION frame bad")
    helps = [f for f in frames if f["_key"] == "HELP"]
    check(len(helps) == 1 and helps[0].get("readonly") == "1" and
          "STATUS" in helps[0].get("commands", "") and
          "REPORT" in helps[0].get("commands", ""), "HELP whitelist bad")
    errs = [f for f in frames if f["_key"] == "ERR"]
    check(len(errs) == 2 and all(e.get("code") == "UNSUPPORTED_COMMAND" and
                                 e.get("readonly") == "1" for e in errs),
          "non-whitelisted commands not rejected read-only: %r" % errs)
    check("HOST_CMD_REJECTED readonly=1" in klog(root),
          "rejected command not audited")
    replays = [f for f in frames if f["_key"] == "LOG_REPLAY_DONE"]
    check(len(replays) >= 2, "LOGS did not trigger another bounded replay")
    check(raw.count("BEGONIA-DIAG HELLO") == 1,
          "LOGS must not restart the session with a new HELLO")

    # Inline full report + filtered kernel log for explicit REPORT.
    rb = [f for f in frames if f["_key"] == "REPORT_BEGIN"]
    re = [f for f in frames if f["_key"] == "REPORT_END"]
    rr = [f for f in frames if f["_key"] == "REPORT_RAW"]
    check(any(f.get("reason") == "host_request" and f.get("inline") == "1" and
              int(f.get("bytes", "0")) > 1000 for f in rb), "no inline REPORT_BEGIN")
    check(any(f.get("reason") == "host_request" and int(f.get("lines", "0")) > 10
              for f in re), "no REPORT_END line count")
    joined = "\n".join(f["text"] for f in rr)
    check("=== USBDIAG REPORT" in joined and "CFGFS_ROOT" in joined and
          "=== END USBDIAG REPORT ===" in joined, "REPORT_RAW incomplete")
    kls = [f for f in frames if f["_key"] == "KLOG" and
           f.get("reason") == "host_request"]
    texts = "\n".join(f["text"] for f in kls)
    check(len(kls) == 4, "filtered KLOG expected 4 matching lines, got %d: %s" %
          (len(kls), texts))
    check("begonia-usb" in texts and "mtk_wdt" in texts and
          "ufshcd-mtk" in texts and "mtk-drm" in texts,
          "filtered KLOG lost interesting lines")
    check("random noise" not in texts, "filtered KLOG leaked noise line")
    ke = [f for f in frames if f["_key"] == "KLOG_END"]
    check(ke and ke[-1].get("scanned") == "5" and ke[-1].get("matched") == "4"
          and ke[-1].get("sent") == "4" and ke[-1].get("truncated") == "0" and
          ke[-1].get("readonly") == "1", "KLOG_END counters wrong: %r" % ke)
    ends = [f for f in frames if f["_key"] == "END"]
    check(len(ends) == 1 and ends[0].get("reason") == "boot_timeout" and
          ends[0].get("action") == "poweroff", "missing END boot_timeout")
    # Raw serial-style log lines still go to kmsg; only framed protocol on ACM.
    check("HOST_TIMEOUT" not in klog(root), "unexpected host inactivity timeout")
    return {"frames": len(frames), "ring_replayed": len(ring),
            "heartbeats": len(hbs), "klog_filtered": len(kls)}


def test_disconnect_reconnect(qemu, init, work):
    name = "acm_disconnect_reconnect"
    base = work / name
    root = make_root(base, BASE_CMD + "usbdiag.timeout=4 usbdiag.host_timeout=0")
    marker = base / "acm.offline"
    sim = Sim(qemu, init, root, extra_env={"USBDIAG_SIM_ACM_OFFLINE": str(marker)})
    sim.wait_for(lambda: "BEGONIA-DIAG HELLO" in acm_text(root), 1.5,
                 "session 1 HELLO")
    first = acm_text(root)
    h1 = [f for f in parse_frames(first) if f["_key"] == "HELLO"][0]
    check(h1["session"] == "1", "first session not 1")
    write(marker, "host unplugged\n")
    sim.wait_for(lambda: "ACM_SERIAL_CLOSED errno=5(EIO) action=reopen session=1"
                 in klog(root), 2.0, "ACM_SERIAL_CLOSED after write failure")
    time.sleep(1.2)  # at least one failed reopen while unplugged
    check("ACM_SERIAL_OPEN_FAILED" in klog(root),
          "offline reopen attempt was not audited")
    marker.unlink()
    sim.wait_for(lambda: acm_text(root).count("BEGONIA-DIAG HELLO") >= 2,
                 3.0, "session 2 HELLO after reconnect")
    sim.ok(timeout=8)
    raw = acm_text(root)
    frames = parse_frames(raw)
    hs = [f for f in frames if f["_key"] == "HELLO"]
    check(len(hs) == 2, "expected exactly two HELLO frames, got %d" % len(hs))
    check(hs[1]["session"] == "2" and int(hs[1]["log_seq"]) > int(h1["log_seq"]),
          "reconnect did not start a newer session")
    check(hs[1]["reason"] == "acm_open" and hs[1]["readonly"] == "1",
          "reconnect HELLO attributes wrong")
    # Only frames after the second HELLO belong to session 2.
    second_raw = raw.rsplit("BEGONIA-DIAG HELLO", 1)[1]
    f2 = parse_frames(second_raw)
    ring2 = [f for f in f2 if f["_key"] == "LOG" and f.get("ring") == "1"]
    seq2 = int(hs[1]["log_seq"])
    check(len(ring2) == min(seq2, 256), "session 2 replay length wrong")
    check([int(f["seq"]) for f in ring2] ==
          list(range(seq2 - len(ring2) + 1, seq2 + 1)),
          "session 2 replay sequence not contiguous")
    check(any("ACM_SERIAL_CLOSED" in f["text"] for f in ring2),
          "disconnect event missing from reconnect ring replay")
    check(any(f["_key"] == "STATUS" and f.get("reason") == "acm_open" and
              f.get("acm_sessions") == "2" and f.get("acm") == "open" for f in f2),
          "session 2 STATUS wrong")
    all_hbs = [f for f in frames if f["_key"] == "HEARTBEAT"]
    hbs2 = [f for f in f2 if f["_key"] == "HEARTBEAT"]
    check(len(hbs2) >= 1, "heartbeat did not resume in session 2")
    hb_seqs = [int(f["seq"]) for f in all_hbs]
    check(hb_seqs == sorted(set(hb_seqs)),
          "heartbeat sequence not globally increasing across reconnect")
    ends = [f for f in frames if f["_key"] == "END"]
    check(len(ends) == 1 and ends[0]["reason"] == "boot_timeout",
          "session 2 did not end cleanly at boot timeout")
    return {"sessions": len(hs), "session2_replay": len(ring2),
            "session1_log_seq": int(h1["log_seq"]), "session2_log_seq": seq2}


def test_host_inactivity(qemu, init, work):
    name = "host_inactivity_timeout"
    base = work / name
    root = make_root(base, BASE_CMD + "usbdiag.timeout=15 usbdiag.host_timeout=1 "
                     "usbdiag.interval=5")
    hostin = base / "hostin"
    write(hostin, "PING\n")
    sim = Sim(qemu, init, root, hostin=hostin)
    rc, out, err = sim.finish(timeout=4)
    check(rc == 0 and err == "", "inactivity shutdown exit=%s err=%r" % (rc, err[-200:]))
    k = klog(root)
    raw = acm_text(root)
    frames = parse_frames(raw)
    check(any(f["_key"] == "PONG" for f in frames), "host PING not serviced")
    check("HOST_TIMEOUT inactivity_ms=" in k and
          "host_timeout_s=1 action=poweroff" in k, "HOST_TIMEOUT not logged")
    check("reason=host_timeout" in k and "UDC_UNBOUND reason=host_timeout" in k,
          "inactivity did not unbind gadget")
    ends = [f for f in frames if f["_key"] == "END"]
    check(len(ends) == 1 and ends[0]["reason"] == "host_inactivity_timeout" and
          ends[0]["action"] == "poweroff", "END host_inactivity_timeout missing")
    check("POWER_ACTION simulated action=poweroff" in k, "no power action")
    check("TIMEOUT elapsed_ms=" not in k, "boot timeout should not have fired")
    prefixes = tuple(k + " " for k in FRAME_KEYS)
    check(all(line.startswith(prefixes) for line in raw.splitlines() if line),
          "unframed raw kmsg line leaked into ACM transport")
    return {"ended_after_s": round(time.monotonic() - sim.t0, 2)}


def test_udc_bind_failure(qemu, init, work):
    name = "udc_bind_failure"
    base = work / name
    root = make_root(base, BASE_CMD + "usbdiag.timeout=2 usbdiag.host_timeout=0")
    # A directory where configfs expects the UDC attribute makes the bind
    # write fail deterministically (EISDIR), without needing root.
    (root / "sys/kernel/config/usb_gadget/g1/UDC").mkdir(parents=True)
    sim = Sim(qemu, init, root)
    sim.ok(timeout=6)
    k = klog(root)
    frames = parse_frames(acm_text(root))
    for needle in ("GADGET_CONFIG_READY ok=1", "UDC_BIND_FAILED", "ERROR_EVENT",
                   "TIMEOUT elapsed_ms=", "POWER_ACTION simulated action=poweroff"):
        check(needle in k, "bind-failure klog missing %r" % needle)
    check("GADGET_BOUND" not in k, "bind unexpectedly succeeded")
    check("ACM_SERIAL_OPEN" not in k and acm_text(root) == "",
          "ACM opened without a bound gadget")
    check("ACMD" not in k and "DIAG_READY" in k and "boot_stage=waiting_udc" in k,
          "init did not survive bind failure in waiting_udc stage")
    # No ACM is open, so only kmsg STATUS lines are available.
    status_lines = [ln for ln in k.splitlines() if " STATUS elapsed_ms=" in ln]
    check(status_lines and any("bound=0" in ln and "errors=1" in ln
                              for ln in status_lines),
          "bind failure not reflected in bounded STATUS errors: %r" % status_lines)
    check("STATUS proto=" not in acm_text(root),
          "cannot have protocol STATUS without ACM")
    return {"bind_failed": True, "errors": 1}


def test_gadget_config_failure(qemu, init, work):
    name = "gadget_config_failure"
    base = work / name
    root = make_root(base, BASE_CMD + "usbdiag.timeout=2 usbdiag.host_timeout=0")
    # idVendor is a directory -> g1_write fails, config_ok=0, never bind.
    (root / "sys/kernel/config/usb_gadget/g1/idVendor").mkdir(parents=True)
    sim = Sim(qemu, init, root)
    sim.ok(timeout=6)
    k = klog(root)
    check("GADGET_CONFIG_READY ok=0" in k, "gadget config failure not reported")
    check("GADGET_ATTR_WRITE_FAILED" in k and "ERROR_EVENT" in k,
          "configfs write failure not recorded")
    check("GADGET_BOUND" not in k and "UDC_BIND_BEGIN" not in k,
          "bind attempted despite failed gadget config")
    check("ACM_SERIAL_OPEN" not in k and acm_text(root) == "",
          "ACM opened with failed gadget config")
    check("boot_stage=gadget_failed" in k and "DIAG_READY" in k,
          "gadget_failed stage missing")
    status_lines = [ln for ln in k.splitlines() if " STATUS elapsed_ms=" in ln]
    check(status_lines and any("bound=0" in ln and "config_ok=0" not in ln and
                              "errors=" in ln and "errors=0" not in ln
                              for ln in status_lines),
          "periodic status absent or errors not counted: %r" % status_lines)
    check("TIMEOUT elapsed_ms=" in k and
          "POWER_ACTION simulated action=poweroff" in k,
          "init hung instead of reaching timeout after gadget failure")
    return {"config_ok": 0, "errors": 1}


def test_ring_overflow(qemu, init, work):
    name = "log_ring_overflow_replay"
    base = work / name
    root = make_root(base, BASE_CMD + "usbdiag.timeout=4 usbdiag.host_timeout=0")
    marker = base / "acm.offline"
    write(marker, "offline until after burst\n")
    sim = Sim(qemu, init, root, extra_env={
        "USBDIAG_SIM_ACM_OFFLINE": str(marker),
        "USBDIAG_SIM_LOG_BURST": "300"})
    sim.wait_for(lambda: "SIM_RING_FILL index=299" in klog(root) and
                 "DIAG_READY" in klog(root), 2.0, "log burst completion")
    check(acm_text(root) == "", "ACM unexpectedly captured output while offline")
    marker.unlink()
    sim.wait_for(lambda: "BEGONIA-DIAG HELLO" in acm_text(root), 2.5,
                 "HELLO after offline retry")
    sim.ok(timeout=8)
    raw = acm_text(root)
    frames = parse_frames(raw)
    h = [f for f in frames if f["_key"] == "HELLO"][0]
    seq = int(h["log_seq"])
    dropped = int(h["log_dropped"])
    check(seq > 300, "burst did not increase log_seq enough: %d" % seq)
    check(h["log_ring_max"] == "256" and dropped == seq - 256,
          "log_dropped %d != seq %d - 256" % (dropped, seq))
    ring = [f for f in frames if f["_key"] == "LOG" and f.get("ring") == "1"]
    check(len(ring) == 256, "ring replay count %d != 256" % len(ring))
    check([int(f["seq"]) for f in ring] == list(range(seq - 255, seq + 1)),
          "overflow ring is not the newest contiguous 256 entries")
    check(("DIAG_READY proto=2" in ring[-1]["text"] or
           "ACM_SERIAL_OPEN" in ring[-1]["text"]) and
          int(ring[-1]["seq"]) == seq and
          any("DIAG_READY proto=2" in f["text"] for f in ring),
          "newest ring entry is not the final post-boot line at log_seq")
    check("SIM_RING_FILL index=0" not in "\n".join(f["text"] for f in ring),
          "evicted oldest burst line still present in ring replay")
    idxs = []
    for f in ring:
        if "SIM_RING_FILL index=" in f["text"]:
            idxs.append(int(f["text"].split("SIM_RING_FILL index=")[1].split()[0]))
    check(idxs == list(range(idxs[0], 300)) and idxs[0] > 0,
          "ring does not retain the newest burst suffix: %r..%r" %
          (idxs[:1], idxs[-1:]))
    st = [f for f in frames if f["_key"] == "STATUS"][0]
    check(st["log_ring_count"] == "256" and int(st["log_dropped"]) >= dropped and
          int(st["log_seq"]) >= seq, "STATUS counters after overflow wrong")
    done = [f for f in frames if f["_key"] == "LOG_REPLAY_DONE"]
    check(done and done[0].get("count") == "256", "LOG_REPLAY_DONE count wrong")
    return {"log_seq": seq, "dropped": dropped, "replayed": len(ring),
            "retained_burst_first_index": idxs[0]}


def test_watchdog_revision_compat(qemu, init, work):
    """Observe both watchdog ABIs: patch 0037 keepalive and reviewed 0038."""
    results = {}
    for rev in ("0037", "0038"):
        root = make_root(work / ("wdt_" + rev), BASE_CMD + "usbdiag.timeout=1 ",
                         rich=True)
        paramdir = root / "sys/module/mtk_wdt/parameters"
        write(root / "sys/class/watchdog/watchdog0/state", "active\n")
        write(root / "sys/class/watchdog/watchdog0/identity", "mtk-wdt\n")
        write(root / "sys/class/watchdog/watchdog0/timeout", "31\n")
        write(root / "sys/class/watchdog/watchdog0/timeleft", "29\n")
        if rev == "0038":
            (paramdir / "begonia_wdt_keepalive").unlink()
            write(paramdir / "begonia_wdt_diag", "Y\n")
        hostin = work / ("wdt_hostin_" + rev)
        write(hostin, "REPORT\n")
        Sim(qemu, init, root, hostin=hostin).ok(timeout=15)
        frames = parse_frames(acm_text(root))
        st = [f for f in frames if f["_key"] == "STATUS"]
        check(st, "no STATUS for watchdog revision " + rev)
        f = st[0]
        check(f.get("wdt_identity") == "mtk-wdt" and f.get("watchdog") == "active",
              "sysfs watchdog snapshot wrong for " + rev + ": " + repr(f))
        if rev == "0037":
            check(f.get("wdt_rev") == "0037-keepalive" and
                  f.get("wdt_keepalive") == "Y" and f.get("wdt_diag") == "absent",
                  "0037 params misreported: " + repr(f))
        else:
            check(f.get("wdt_rev") == "0038-core-diag" and
                  f.get("wdt_diag") == "Y" and f.get("wdt_keepalive") == "n/a",
                  "0038 params misreported (legacy timer must not be claimed): " + repr(f))
        rep = [f for f in frames if f["_key"] == "REPORT_RAW"]
        text = "\n".join(f.get("text", "") for f in rep)
        check("--- WATCHDOG (read-only observation) ---" in text and
              ("revision=" + ("0037-keepalive" if rev == "0037" else "0038-core-diag")) in text,
              "report lacks watchdog section for " + rev)
        results[rev] = f.get("wdt_rev")
    # Legacy fixture used by earlier cases still reports patch 0037 accurately.
    legacy = make_root(work / "wdt_legacy_status", BASE_CMD + "usbdiag.timeout=1 ",
                       rich=True)
    Sim(qemu, init, legacy).ok(timeout=15)
    lf = [f for f in parse_frames(acm_text(legacy)) if f["_key"] == "STATUS"]
    check(lf and lf[0].get("wdt_rev") == "0037-keepalive", "legacy revision not reported")
    return results


SCREEN_FIXTURE = (
    "# begonia-boot-state v1\n"
    "meta event_seq=11 msg_seq=2 stage_id=9 stage=late stage_ts_ms=4321 "
    "last_errno=-19 wdt_pings=7\n"
    "subsystem usb_phy READY 0 100 5 MT6785 USB PHY probe ok\n"
    "subsystem mtu3 READY 0 110 5 MTU3 probe ok dr_mode=2\n"
    "subsystem udc READY 0 120 6 UDC registered as mtu3\n"
    "subsystem display READY 0 130 7 simpledrm fbdev 720x1600 active\n"
    "subsystem watchdog READY 0 140 8 ping ok (#7)\n"
    "message 1 150 UDC registered as mtu3\n"
)


def test_screen_boot_state(qemu, init, work):
    """SCREEN is read-only, paired with every STATUS, and parses boot state."""
    name = "screen_boot_state"
    base = work / name
    root = make_root(base, BASE_CMD + "usbdiag.timeout=2 usbdiag.host_timeout=0",
                     rich=True)
    write(root / "proc/begonia_boot_state", SCREEN_FIXTURE)
    (root / "sys/class/graphics/fb0").mkdir(parents=True)
    hostin = base / "hostin"
    write(hostin, "HELP\nPING\nSCREEN\nSTATUS\n")
    sim = Sim(qemu, init, root, hostin=hostin)
    sim.ok(timeout=10)
    frames = parse_frames(acm_text(root))

    hellos = [f for f in frames if f["_key"] == "HELLO"]
    check(hellos, "HELLO missing")
    check(hellos[0].get("version") == "p3d6-usbdiag-2.0" and
          hellos[0].get("serial") == "BEGONIA-P3D6-0001" and
          hellos[0].get("vid") == "0x18d1" and hellos[0].get("pid") == "0xd6d6",
          "legacy collector identity changed: " + repr(hellos[0]))
    check(hellos[0].get("profile") == "p3d9-combined" and
          hellos[0].get("combined") == "BEGONIA-COMBINED-0001",
          "combined markers missing from HELLO: " + repr(hellos[0]))
    helps = [f for f in frames if f["_key"] == "HELP"]
    check(len(helps) == 1 and helps[0].get("readonly") == "1" and
          "SCREEN" in helps[0].get("commands", "").split(","),
          "HELP lacks readonly SCREEN: " + repr(helps))

    screens = [f for f in frames if f["_key"] == "SCREEN"]
    reasons = {f.get("reason") for f in screens}
    check({"acm_open", "cmd_screen", "cmd_status", "periodic"} <= reasons,
          "missing SCREEN replay/command/periodic reasons: %r" % reasons)
    first_status = next(i for i, f in enumerate(frames) if f["_key"] == "STATUS")
    first_screen = next(i for i, f in enumerate(frames) if f["_key"] == "SCREEN")
    check(first_status < first_screen and screens[0].get("reason") == "acm_open",
          "HELLO replay does not carry STATUS then SCREEN")
    # Every STATUS frame is immediately followed by a SCREEN of the same reason.
    for i, f in enumerate(frames):
        if f["_key"] == "STATUS":
            nxt = frames[i + 1] if i + 1 < len(frames) else {}
            check(nxt.get("_key") == "SCREEN" and
                  nxt.get("reason") == f.get("reason"),
                  "STATUS not paired with SCREEN reason=" + repr(f.get("reason")))
    expected = {
        "type": "screen", "fb_ready": "1", "dashboard_ready": "1",
        "last_stage": "late", "last_errno": "-19", "wdt_pings": "7",
        "uptime_s": "123", "usb_phy": "READY", "mtu3": "READY",
        "udc": "READY",
    }
    for f in screens:
        for key, value in expected.items():
            check(f.get(key) == value, "SCREEN %s=%r expected %r in %r" %
                  (key, f.get(key), value, f))
        check(f.get("heartbeat", "").isdigit() and int(f["heartbeat"]) >= 0,
              "bad heartbeat: " + repr(f))
        check(int(f.get("tx", "0")) > 0, "tx counter not moving: " + repr(f))
    served = [f for f in screens if f.get("reason") == "cmd_screen"][0]
    check(served.get("gadget") == "configured" and served.get("configured") == "1"
          and served.get("host_connected") == "1",
          "configured/host state not reflected: " + repr(served))
    check(int(served.get("rx", "0")) > 0, "rx counter not moving: " + repr(served))
    check(any(int(f["heartbeat"]) > 0 for f in screens),
          "heartbeat counter never advanced in later SCREEN frames")
    check(not any(f["_key"] == "ERR" for f in frames),
          "SCREEN/HELP unexpectedly rejected")
    return {"screen_frames": len(screens), "reasons": sorted(reasons)}


def test_screen_fallbacks(qemu, init, work):
    """Missing proc data degrades safely; fb_ready sources are distinct."""
    cases = [
        # (name, boot_state text or None, create fb0, expected subset)
        ("absent_proc_no_fb", None, False, {
            "fb_ready": "0", "dashboard_ready": "0", "last_stage": "unknown",
            "last_errno": "0", "wdt_pings": "0", "usb_phy": "UNKNOWN",
            "mtu3": "UNKNOWN", "udc": "UNKNOWN"}),
        ("deferred_display_with_fb0",
         "# begonia-boot-state v1\n"
         "meta event_seq=3 msg_seq=1 stage_id=5 stage=init stage_ts_ms=20 "
         "last_errno=0 wdt_pings=0\n"
         "subsystem usb_phy INITIALIZING 0 10 3 MT6785 USB PHY probe\n"
         "subsystem mtu3 NOT_STARTED 0 0 0 \n"
         "subsystem udc NOT_STARTED 0 0 0 \n"
         "subsystem display DEFERRED 0 15 4 DT simple-framebuffer ready; "
         "waiting for simpledrm\n", True, {
             "fb_ready": "1", "dashboard_ready": "0", "last_stage": "init",
             "last_errno": "0", "usb_phy": "INITIALIZING",
             "mtu3": "NOT_STARTED", "udc": "NOT_STARTED"}),
        ("fbtest_is_not_dashboard",
         "# begonia-boot-state v1\n"
         "meta event_seq=3 msg_seq=1 stage_id=6 stage=late stage_ts_ms=20 "
         "last_errno=0 wdt_pings=4\n"
         "subsystem usb_phy FAILED -5 10 3 power_on failed -5\n"
         "subsystem mtu3 READY 0 11 4 MTU3 probe ok\n"
         "subsystem udc DEFERRED 0 12 4 waiting for UDC\n"
         "subsystem display READY 0 15 5 fbtest fbdev 720x1600 active\n",
         False, {
             "fb_ready": "1", "dashboard_ready": "0", "last_stage": "late",
             "wdt_pings": "4", "usb_phy": "FAILED", "mtu3": "READY",
             "udc": "DEFERRED"}),
    ]
    seen = {}
    for cname, bstext, make_fb0, expected in cases:
        base = work / cname
        root = make_root(base, BASE_CMD + "usbdiag.timeout=1 usbdiag.host_timeout=0")
        if bstext is not None:
            write(root / "proc/begonia_boot_state", bstext)
        if make_fb0:
            (root / "sys/class/graphics/fb0").mkdir(parents=True)
        hostin = base / "hostin"
        write(hostin, "SCREEN\n")
        Sim(qemu, init, root, hostin=hostin).ok(timeout=8)
        frames = parse_frames(acm_text(root))
        screens = [f for f in frames if f["_key"] == "SCREEN"]
        cmd = [f for f in screens if f.get("reason") == "cmd_screen"]
        check(cmd, cname + ": SCREEN command produced no frame")
        for key, value in expected.items():
            check(cmd[0].get(key) == value, "%s: SCREEN %s=%r expected %r" %
                  (cname, key, cmd[0].get(key), value))
        seen[cname] = {k: cmd[0].get(k) for k in expected}
    return seen


REG_DIAG_FIXTURE = (
    "begonia-regulator-diag v1 readonly=1 source=live_regulator_core registered=4 "
    "legacy_registered_events=4 legacy_initial_consumer_supplies=6 legacy_always_on=1\n"
    "audit enabled=1 audit_mode=1 skipped=1 disabled=0 failed=0 examined=3 "
    "legacy_always_on=1 cleanup_pending=1 cleanup_started=0 cleanup_completed=0 "
    "scheduled_ms=30000 started_ms=0 completed_ms=0 last_name=vcore last_action=examine last_rc=0\n"
    "notice legacy_initial_consumer_supplies is only the DT init_data declaration count, "
    "not live consumer relations; live relations follow each regulator\n"
    "key_rails vs1=ENABLED vs1_rc=1 vs2=UNAVAILABLE vs2_rc=-1 vcore=UNKNOWN vcore_rc=-95\n"
    "regulator index=0 name=vs1 enabled=1 state=ENABLED enabled_rc=1 use_count=1 open_count=0 "
    "bypass_count=0 constraints=present boot_on=1 always_on=1 valid_ops_mask=0x5f "
    "supply_regulator=vsys supply_lookup=vcharger relations=2 external=1 internal=1 "
    "audit_state=skipped audit_reason=always_on audit_enabled=unknown\n"
    "END\n")
TOUCH_DIAG_FIXTURE = (
    "driver: novatek\n"
    "driver_bound: yes (rc=0)\n"
    "input_registered: yes\n"
    "handler: registered (rc=0) connected=yes\n"
    "firmware: loaded (request_firmware rc=0)\n"
    "touch: UP points=0 events=0 down=0 up=0\n"
    "position: none\n")


def test_rail_touch_unified(qemu, init, work):
    """STATUS/HEARTBEAT carry the kernel tri-state rail words and a dash2-grammar
    touch state, sourced from the unified proc nodes; REGULATOR/TOUCH commands
    read the same nodes."""
    name = "rail_touch_unified"
    base = work / name
    root = make_root(base, BASE_CMD + "usbdiag.timeout=2 usbdiag.host_timeout=10",
                     rich=True)
    write(root / "proc/begonia_regulator_diag", REG_DIAG_FIXTURE)
    write(root / "proc/begonia_touch_diag", TOUCH_DIAG_FIXTURE)
    hostin = base / "hostin"
    write(hostin, "")
    sim = Sim(qemu, init, root, hostin=hostin)
    sim.wait_for(lambda: "STATUS proto=2" in acm_text(root), 1.5, "initial STATUS")
    with hostin.open("a") as f:
        f.write("STATUS\nREGULATOR\nTOUCH\n")
        f.flush()
    sim.wait_for(lambda: "TOUCH proto=2" in acm_text(root), 2.0, "TOUCH reply")
    sim.ok(timeout=8)
    raw = acm_text(root)
    frames = parse_frames(raw)
    st = [f for f in frames if f["_key"] == "STATUS"]
    check(st, "no STATUS frames")
    expect = {"vs1": "ENABLED", "vs2": "UNAVAILABLE", "vcore": "UNKNOWN",
              "touch": "PASS", "touch_driver": "novatek"}
    for f in st:
        for k, v in expect.items():
            check(f.get(k) == v, "STATUS %s=%r expected %r (frame %r)" %
                  (k, f.get(k), v, {x: f.get(x) for x in expect}))
    hb = [f for f in frames if f["_key"] == "HEARTBEAT"]
    check(hb, "no HEARTBEAT frames")
    for f in hb:
        for k, v in expect.items():
            check(f.get(k) == v, "HEARTBEAT %s=%r expected %r" % (k, f.get(k), v))
    reg = [f for f in frames if f["_key"] == "REGULATOR"]
    check(len(reg) == 1, "REGULATOR command did not produce exactly one frame")
    check(reg[0].get("source", "").endswith("/proc/begonia_regulator_diag"),
          "REGULATOR source is not the unified proc node: %r" % reg[0].get("source"))
    check("key_rails vs1=ENABLED" in reg[0].get("text", ""),
          "REGULATOR text lost key_rails")
    tch = [f for f in frames if f["_key"] == "TOUCH"]
    check(len(tch) == 1, "TOUCH command did not produce exactly one frame")
    check("connected=yes" in tch[0].get("text", "") and
          "driver: novatek" in tch[0].get("text", ""), "TOUCH text lost fields")
    return {"status_frames": len(st), "heartbeat_frames": len(hb),
            "vs1": st[0].get("vs1"), "touch": st[0].get("touch"),
            "regulator_source": reg[0].get("source")}


def test_rail_touch_absent(qemu, init, work):
    """Absent proc nodes degrade to unknown/none and REGULATOR falls back to
    debugfs regulator_summary; the summary text is still forwarded verbatim."""
    name = "rail_touch_absent"
    base = work / name
    root = make_root(base, BASE_CMD + "usbdiag.timeout=1 usbdiag.host_timeout=0")
    dbg = root / "sys/kernel/debug/regulator"
    write(dbg / "regulator_summary", "regulator_summary fixture\n VS1 ENABLED\n")
    hostin = base / "hostin"
    write(hostin, "REGULATOR\n")
    Sim(qemu, init, root, hostin=hostin).ok(timeout=8)
    frames = parse_frames(acm_text(root))
    st = [f for f in frames if f["_key"] == "STATUS"]
    check(st and st[0].get("vs1") == "unknown" and st[0].get("touch") == "unknown",
          "absent nodes did not degrade to unknown: %r" % (st and st[0].get("vs1")))
    reg = [f for f in frames if f["_key"] == "REGULATOR"]
    check(len(reg) == 1, "no REGULATOR frame")
    check(reg[0].get("source", "").endswith("regulator_summary"),
          "REGULATOR did not fall back to debugfs: %r" % reg[0].get("source"))
    check("VS1 ENABLED" in reg[0].get("text", ""),
          "debugfs text not forwarded")
    return {"vs1": st[0].get("vs1"), "source": reg[0].get("source")}


def _decode_b3(raw):
    """Decode every B3|3 envelope emitted on the simulated ACM node.

    Returns [(seq, type, payload_text, payload_len, envelope_bytes)]. Every
    envelope is checked for length and zlib CRC32 exactly like the collector.
    """
    import base64
    import zlib

    decoded = []
    for line in raw.splitlines():
        if not line.startswith("B3|"):
            continue
        parts = line.split("|", 8)
        check(len(parts) == 9, "short B3 envelope: %r" % line[:80])
        _, ver, sess, seq, ts, typ, plen, crc, b64 = parts
        check(ver == "3", "unexpected B3 version %r" % ver)
        payload = base64.b64decode(b64, validate=True)
        check(len(payload) == int(plen),
              "B3 length mismatch type=%s declared=%s decoded=%d" %
              (typ, plen, len(payload)))
        check("%08x" % (zlib.crc32(payload) & 0xffffffff) == crc.lower(),
              "B3 CRC mismatch type=%s" % typ)
        text = payload.decode("utf-8")
        # HELLO is the one envelope whose payload keeps its legacy
        # "BEGONIA-DIAG HELLO ..." spelling (init.c acm_write_all).
        payload_type = text.split(" ", 1)[0]
        if typ == "HELLO" and text.startswith("BEGONIA-DIAG "):
            payload_type = "HELLO"
        check(payload_type == typ,
              "B3 type %r does not match payload type %r" % (typ, text[:20]))
        decoded.append((int(seq), typ, text, len(payload), len(line) + 1))
    return decoded


def _chunk_fields(payload_text):
    """Split a REGULATOR payload into its k=v prefix and free-form text."""
    pos = payload_text.find(" text=")
    check(pos >= 0, "REGULATOR chunk lost text= field: %r" % payload_text[:80])
    # The protocol line itself is newline terminated; the free-form text never
    # contains a newline because send_text_command flattens CR/LF/TAB.
    return parse_kv(payload_text[:pos]), payload_text[pos + 6:].rstrip("\n")


def _rail_text(lines):
    """Exact text send_text_command should forward for a synthetic proc file."""
    raw = "\n".join(lines) + "\n"
    return raw.rstrip("\r\n").replace("\n", " ").replace("\t", " ").replace("\r", " ")


def test_large_regulator_pagination(qemu, init, work):
    """A regulator summary longer than one legacy frame is split into bounded,
    numbered chunks inside individual proto3 B3 envelopes; the bounded worst
    case stops at 16 chunks and flags truncated=1."""
    name = "large_regulator_pagination"
    base = work / name
    root = make_root(base, BASE_CMD + "usbdiag.timeout=2 usbdiag.host_timeout=0 "
                     "usbdiag.proto=3", rich=True)
    lines = ["begonia-regulator-diag v1 readonly=1 source=SIMULATED_FIXTURE",
             "key_rails vs1=ENABLED vs2=UNAVAILABLE vcore=UNKNOWN"]
    for i in range(56):
        lines.append("regulator index=%d name=mt6360_lodo%d enabled=1 state=ENABLED "
                     "use_count=%d open_count=0 voltage=3300000 uA=100000 "
                     "supply_regulator=vsys relations=2 external=1 internal=1" %
                     (i, i, i % 4))
    lines.append("END")
    expected = _rail_text(lines)
    check(len(expected) > 4000, "fixture too short to paginate: %d" % len(expected))
    write(root / "proc/begonia_regulator_diag", "\n".join(lines) + "\n")
    hostin = base / "hostin"
    write(hostin, "REGULATOR\n")
    sim = Sim(qemu, init, root, hostin=hostin)
    sim.ok(timeout=12)
    decoded = _decode_b3(acm_text(root))
    seqs = [d[0] for d in decoded]
    check(len(seqs) > 2, "no proto3 frames decoded: %d" % len(seqs))
    check(seqs == list(range(seqs[0], seqs[0] + len(seqs))),
          "B3 sequence not contiguous: %r" % seqs[:12])
    reg = [d for d in decoded if d[1] == "REGULATOR"]
    want_chunks = (len(expected) + 999) // 1000
    check(len(reg) == want_chunks,
          "expected %d REGULATOR chunks, got %d" % (want_chunks, len(reg)))
    pieces, chunks_seen, seq_gap_in_cmd = [], [], []
    prev = None
    for seq, typ, text, plen, env in reg:
        kv, chunk_text = _chunk_fields(text)
        check(kv.get("proto") == "3", "chunk proto field %r" % kv.get("proto"))
        check(kv.get("readonly") == "1", "chunk lost readonly=1")
        check(kv.get("reason") == "cmd", "chunk reason %r" % kv.get("reason"))
        check(kv.get("source", "").endswith("/proc/begonia_regulator_diag"),
              "chunk source %r" % kv.get("source"))
        check(kv.get("present") == "1", "chunk present %r" % kv.get("present"))
        check(int(kv.get("len")) >= len(expected), "chunk len field %r" % kv.get("len"))
        check(kv.get("chunks") == str(want_chunks), "chunks field %r" % kv.get("chunks"))
        check(kv.get("truncated") == "0", "unexpected truncated=%r" % kv.get("truncated"))
        check(len(chunk_text) <= 1000, "chunk text exceeds bound: %d" % len(chunk_text))
        chunks_seen.append(kv.get("chunk"))
        pieces.append(chunk_text)
        if prev is not None and seq != prev + 1:
            seq_gap_in_cmd.append((prev, seq))
        prev = seq
    check(chunks_seen == [str(i) for i in range(want_chunks)],
          "chunk indexes out of order: %r" % chunks_seen)
    reassembled = "".join(pieces)
    check(reassembled == expected,
          "reassembled text differs from source (%d vs %d chars)" %
          (len(reassembled), len(expected)))
    max_payload = max(d[3] for d in reg)
    check(max_payload < 2048, "chunk payload grew beyond one legacy line: %d" % max_payload)
    detail_ok = {"chars": len(expected), "chunks": len(reg),
                 "max_chunk_payload_bytes": max_payload,
                 "max_b3_envelope_bytes": max(d[4] for d in decoded),
                 "seq_gaps_inside_command": len(seq_gap_in_cmd)}

    # Bounded worst case: a source far larger than 16 chunks is cut at exactly
    # 16000 chars, truncated=1 is flagged, and no 17th frame is produced.
    base2 = work / (name + "_bound")
    root2 = make_root(base2, BASE_CMD + "usbdiag.timeout=2 usbdiag.host_timeout=0 "
                      "usbdiag.proto=3", rich=True)
    big_lines = ["key_rails vs1=ENABLED vs2=UNAVAILABLE vcore=UNKNOWN"] + \
                ["R" * 150 + "%05d" % i for i in range(260)]   # ~40 KB source
    write(root2 / "proc/begonia_regulator_diag", "\n".join(big_lines) + "\n")
    hostin2 = base2 / "hostin"
    write(hostin2, "REGULATOR\n")
    Sim(qemu, init, root2, hostin=hostin2).ok(timeout=12)
    decoded2 = _decode_b3(acm_text(root2))
    reg2 = [d for d in decoded2 if d[1] == "REGULATOR"]
    check(len(reg2) == 16, "bounded worst case should be 16 chunks, got %d" % len(reg2))
    pieces2 = []
    for idx, (seq, typ, text, plen, env) in enumerate(reg2):
        kv, chunk_text = _chunk_fields(text)
        check(kv.get("chunks") == "16" and kv.get("chunk") == str(idx),
              "bound chunk index %r/%r" % (kv.get("chunk"), kv.get("chunks")))
        check(kv.get("truncated") == "1", "bound chunk did not flag truncated=1")
        check(kv.get("total_chars") == "16000", "total_chars %r" % kv.get("total_chars"))
        check(len(chunk_text) == 1000, "bound chunk text len %d" % len(chunk_text))
        pieces2.append(chunk_text)
    expected2 = _rail_text(big_lines)[:16000]
    check("".join(pieces2) == expected2, "bounded reassembly differs from first 16000 chars")
    detail_ok.update({"bound_chunks": len(reg2), "bound_chars": len("".join(pieces2)),
                      "bound_truncated": True})
    return detail_ok


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--qemu", default="qemu-aarch64-static")
    ap.add_argument("--init", default="./init.sim")
    ap.add_argument("--workdir", default=None)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    qemu = shutil.which(args.qemu) or args.qemu
    init = Path(args.init).resolve()
    check(init.is_file(), "init.sim not found: %s" % init)
    tmp = Path(tempfile.mkdtemp(prefix="usbdiag-proto-"))
    if args.workdir:
        tmp = Path(args.workdir)
        tmp.mkdir(parents=True, exist_ok=True)
    tests = [test_protocol_commands, test_disconnect_reconnect,
             test_host_inactivity, test_udc_bind_failure,
             test_gadget_config_failure, test_ring_overflow,
             test_watchdog_revision_compat, test_screen_boot_state,
             test_screen_fallbacks, test_rail_touch_unified,
             test_rail_touch_absent, test_large_regulator_pagination]
    results, failed = [], 0
    for fn in tests:
        try:
            detail = fn(qemu, str(init), tmp)
            results.append({"name": fn.__name__.replace("test_", ""),
                            "ok": True, "detail": detail})
            print("PASS %-32s %s" % (fn.__name__, json.dumps(detail)))
        except Exception as exc:
            failed += 1
            results.append({"name": fn.__name__.replace("test_", ""),
                            "ok": False, "error": str(exc)})
            print("FAIL %-32s %s" % (fn.__name__, exc))
    summary = {"suite": "p3d9-combined-protocol-v2-qemu-user",
               "passed": len(tests) - failed, "failed": failed,
               "tests": results}
    text = json.dumps(summary, indent=2)
    if args.out:
        Path(args.out).write_text(text + "\n")
    print(json.dumps({"suite": summary["suite"], "passed": summary["passed"],
                      "failed": failed}))
    if not args.workdir and not os.environ.get("USBDIAG_KEEP_TMP"):
        shutil.rmtree(tmp, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
