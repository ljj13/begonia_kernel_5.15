#!/usr/bin/env python3
"""P3-C.29 offline long-run: init.sim -> PTY -> actual Collector CLI.

This is a host-only simulator harness.  It never opens a physical serial
port, USB device, bootloader or ADB endpoint.  The real init.c simulator runs
under qemu-aarch64-static; the production Collector is a separate Python CLI
process reading and writing a raw POSIX PTY.  Chrome screenshots are captured
separately from the Collector's real output directory by capture_runner.mjs.

The simulator fixture files below are test data, not device evidence.  Every
output must retain the SIMULATED provenance and must not be labelled a real
boot, firmware load, hardware measurement or USB transfer.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import pty
import shutil
import signal
import subprocess
import sys
import time
import tty
from pathlib import Path

HERE = Path(__file__).resolve()
REPO = HERE.parents[2]
SCRIPTS = REPO / "tools/usb_diag_collector/usb_diag_collector.py"
INIT_DEFAULT = REPO / "tools/combined_diag_initramfs/init.sim"
INIT_SOURCE = REPO / "tools/combined_diag_initramfs/init.c"
TEST_DIR = REPO / "tools/combined_diag_initramfs/tests"


def load_module(name, path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    sys.path.insert(0, str(path.parent))
    try:
        spec.loader.exec_module(module)
    finally:
        sys.path.remove(str(path.parent))
    return module


def sha(data):
    return hashlib.sha256(data).hexdigest()


def fixtures_for(kind, dt, pt):
    """Return ordered fixture path -> bytes; absent paths are deliberate."""
    reg = dt.reg_fixture()
    assert len(reg) > 16384
    rich_steps = [
        ("PASS", "0", "100", "100", "ok"),
        ("FAIL", "-22", "200", "100", "probe_failed"),
        ("SKIP", "-95", "300", "100", "no_ops"),
        ("RUNNING", "0", "400", "100", "in_progress"),
        ("UNKNOWN", "-5", "500", "100", "io_error"),
    ] + [("PASS", "0", str((i + 1) * 1000), "100", "ok") for i in range(5, 18)]
    rich = {
        "proc/begonia_wdt_diag": dt.WDT,
        "proc/begonia_regulator_diag": reg,
        "sys/kernel/begonia_power/battery_diag": dt.BATTERY,
        "proc/begonia_mt6360_diag": dt.MT6360,
        "proc/begonia_touch_diag": dt.touch_fixture(rich_steps),
        "proc/begonia_android_obs": dt.ANDROID_OBS,
    }
    if kind == "rich":
        return rich
    if kind == "missing":
        return {"proc/begonia_regulator_diag": reg}
    if kind != "faults":
        raise ValueError("unknown scenario")
    fault_steps = [
        ("UNKNOWN", "-19", "100", "100", "unbound_or_allFF") for _ in range(18)
    ]
    touch = dt.touch_fixture(fault_steps)
    # Raw diagnostic text supplied by the mock; units/readiness are deliberately
    # contradictory for the UI adversarial scenario, never hardware readings.
    replacements = [
        (b"driver_bound=1", b"driver_bound=0"),
        (b"chip_id raw=0x000000000000 valid=1", b"chip_id raw=0xffffffffffff valid=0"),
        (b"chip raw=000000000000 valid=1 trim=0x5a id_gate=open",
         b"chip raw=ffffffffffff valid=0 trim=UNKNOWN id_gate=allFF"),
    ]
    for old, new in replacements:
        if touch.count(old) != 1:
            raise ValueError("adversarial touch fixture did not match exactly once: %r" % old)
        touch = touch.replace(old, new)
    mismatch = dt.MT6360
    for old, new in [
        (b"state=READY", b"state=UNKNOWN"),
        (b"chip_id_raw=0x51 mt6360_status=IDENTIFIED", b"chip_id_raw=0xff mt6360_status=MISMATCH"),
        (b"mt6360_status_errno=0 chip_id_vendor_valid=1", b"mt6360_status_errno=-19 chip_id_vendor_valid=0"),
        (b"vbus_present=1", b"vbus_present=UNKNOWN"),
    ]:
        if mismatch.count(old) != 1:
            raise ValueError("adversarial MT6360 fixture did not match exactly once: %r" % old)
        mismatch = mismatch.replace(old, new)
    android = (b"# begonia_android_obs v1 (adversarial fixture)\n"
               b"META\tformat_version\t1\n#AOBS\tSCHEMA\t1\n"
               b"#AOBS\tSTAGE\tSTAGE\tUNKNOWN\tmarker=UNKNOWN\tsource=none\texecuted=0\n"
               b"#AOBS\tREAD_COMPLETE\tring_stored=0\tlife_used=0\twindow_overwritten=0\n")
    return {
        "proc/begonia_wdt_diag": dt.WDT_UNKNOWN,
        "proc/begonia_regulator_diag": reg,
        "sys/kernel/begonia_power/battery_diag": dt.BATTERY_UNAVAILABLE,
        "proc/begonia_mt6360_diag": mismatch,
        "proc/begonia_touch_diag": touch,
        "proc/begonia_android_obs": android,
    }


def tail(path, limit=12000):
    try:
        data = Path(path).read_bytes()
        return data[-limit:].decode("utf-8", "replace")
    except OSError:
        return ""


def terminate(proc, grace=4.0):
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=grace)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="fresh output directory (collector lives in out/collector)")
    ap.add_argument("--init", default=str(INIT_DEFAULT))
    ap.add_argument("--qemu", default=shutil.which("qemu-aarch64-static") or "qemu-aarch64-static")
    ap.add_argument("--collector", default=str(SCRIPTS))
    ap.add_argument("--scenario", choices=["rich", "faults", "missing"], default="rich")
    ap.add_argument("--duration", type=float, default=670.0, help="collector wall-clock deadline")
    ap.add_argument("--hard-timeout", type=float, default=705.0, help="harness watchdog")
    ap.add_argument("--device-timeout", type=int, default=680, help="sim only usbdiag.timeout")
    ap.add_argument("--host-timeout", type=int, default=900, help="sim only usbdiag.host_timeout")
    ap.add_argument("--ping-interval", type=float, default=10.0)
    ap.add_argument("--pong-timeout", type=float, default=5.0)
    ap.add_argument("--command-timeout", type=float, default=10.0)
    ap.add_argument("--max-chunk", type=int, default=64)
    ap.add_argument("--chunk-delay", type=float, default=0.0005)
    ap.add_argument("--preset", default="full")
    ap.add_argument("--keep-fixture", action="store_true", default=True)
    ap.add_argument("--no-keep-fixture", dest="keep_fixture", action="store_false")
    args = ap.parse_args(argv)
    out = Path(args.out).expanduser().resolve()
    if out.exists():
        raise SystemExit("refusing existing output directory: %s" % out)
    out.mkdir(parents=True)
    base = out / "fixture"
    collector_out = out / "collector"
    old = load_module("p329_old_sim_bridge", REPO / "tools/usb_diag_e2e/offline_e2e.py")
    pt = load_module("p329_protocol_tests", TEST_DIR / "protocol_tests.py")
    dt = load_module("p329_detail_fixtures", TEST_DIR / "detail_transport_tests.py")
    cmdline = ("console=ttyAMA0 rdinit=/init usbdiag.proto=3 usbdiag.interval=5 "
               "usbdiag.fulllog=0 usbdiag.timeout=%d usbdiag.host_timeout=%d "
               "usbdiag.action=stay usbdiag.udc=musb-hdrc" % (args.device_timeout, args.host_timeout))
    root = pt.make_root(base, cmdline, rich=True)
    # Remove any rich fixture names we deliberately want ABSENT, then write
    # exact bytes (no text newline translation), recording hashes as mock data.
    files = fixtures_for(args.scenario, dt, pt)
    fixture_manifest = {}
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        fixture_manifest[rel] = {"bytes": len(data), "sha256": sha(data), "mock_fixture": True}
    (out / "fixture_manifest.json").write_text(json.dumps({
        "scenario": args.scenario, "provenance": "MOCK_FIXTURE", "files": fixture_manifest,
        "note": "Test vectors written to init.sim fake root; not live device observations."
    }, indent=2) + "\n", encoding="utf-8")
    hostin = base / "hostin"
    hostin.write_bytes(b"")
    klog = base / "fixture_klog.txt"
    klog.write_text("<6>[    0.000000] qemu-user-simulation fixture klog\n")
    env = dict(os.environ)
    env.update({"USBDIAG_SIM_ROOT": str(root), "USBDIAG_SIM_HOSTIN": str(hostin),
                "USBDIAG_SIM_KLOG": str(klog)})
    master_fd, slave_fd = pty.openpty()
    tty.setraw(master_fd)
    tty.setraw(slave_fd)
    pty_name = os.ttyname(slave_fd)
    bridge = old.Bridge(root / "dev/ttyGS0", hostin, master_fd, args.max_chunk, args.chunk_delay)
    qemu_log = open(out / "init_sim.stdout.log", "wb")
    qemu_err = open(out / "init_sim.stderr.log", "wb")
    col_log = open(out / "collector.stdout.log", "wb")
    col_err = open(out / "collector.stderr.log", "wb")
    qemu_proc = None
    collector_proc = None
    started = time.time()
    monotonic_start = time.monotonic()
    timeline = []
    timers = []
    collector_argv = [
        sys.executable, "-u", str(args.collector), "collect",
        "--out", str(collector_out), "--port", pty_name, "--baud", "115200",
        "--preset", args.preset, "--duration", str(args.duration),
        "--ping-interval", str(args.ping_interval), "--pong-timeout", str(args.pong_timeout),
        "--command-timeout", str(args.command_timeout), "--simulated", "--no-usb-events",
    ]
    device_cmd = [args.qemu, args.init]
    exit_info = {}
    try:
        qemu_proc = subprocess.Popen(device_cmd, env=env, stdout=qemu_log, stderr=qemu_err)
        bridge.start()
        # The bridge's parent-owned slave fd keeps the PTY alive before Collector opens it.
        time.sleep(0.3)
        collector_proc = subprocess.Popen(collector_argv, stdout=col_log, stderr=col_err)
        last_note = -1
        while True:
            elapsed = time.monotonic() - monotonic_start
            if elapsed >= args.hard_timeout:
                exit_info["watchdog"] = True
                break
            if collector_proc.poll() is not None:
                exit_info["collector_exited_first"] = True
                break
            if qemu_proc.poll() is not None:
                exit_info["device_exited_first"] = True
                # Give Collector time to consume the final END and flush JSON.
                try:
                    collector_proc.wait(timeout=min(12.0, max(0.1, args.hard_timeout - elapsed)))
                except subprocess.TimeoutExpired:
                    pass
                break
            if int(elapsed) // 10 != last_note:
                last_note = int(elapsed) // 10
                timeline.append({"at_s": round(elapsed, 3), "wall_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                 "collector_poll": collector_proc.poll(), "device_poll": qemu_proc.poll(),
                                 "bridge_device_bytes": bridge.forwarded, "bridge_host_bytes": bridge.host_bytes})
            time.sleep(0.2)
    finally:
        terminate(collector_proc)
        terminate(qemu_proc)
        bridge.stop.set()
        bridge.thread.join(timeout=3)
        for fd in (slave_fd, master_fd):
            try:
                os.close(fd)
            except OSError:
                pass
        qemu_log.close()
        qemu_err.close()
        col_log.close()
        col_err.close()
    if not args.keep_fixture:
        shutil.rmtree(base, ignore_errors=True)
    result = {
        "schema": "begonia-p329-offline-longrun/1",
        "provenance": {"transport": "POSIX_PTY_SIMULATION", "runtime": "QEMU_USER",
                       "device_binary": args.init, "device_binary_sha256": sha(Path(args.init).read_bytes()),
                       "collector": args.collector, "collector_cli_pid": collector_proc.pid if collector_proc else None,
                       "collector_exit_code": collector_proc.returncode if collector_proc else None,
                       "device_exit_code": qemu_proc.returncode if qemu_proc else None,
                       "fixture_scenario": args.scenario, "fixture_data": "MOCK_FIXTURE",
                       "real_device": False, "kernel_boot": False, "display": False,
                       "usb_hardware": False, "simulated": True},
        "command_lines": {"collector": collector_argv, "device": device_cmd},
        "parameters": {"collector_duration_s": args.duration, "hard_timeout_s": args.hard_timeout,
                       "device_timeout_s": args.device_timeout, "host_timeout_s": args.host_timeout,
                       "ping_interval_s": args.ping_interval, "pong_timeout_s": args.pong_timeout,
                       "command_timeout_s": args.command_timeout, "preset": args.preset,
                       "max_chunk": args.max_chunk, "chunk_delay_s": args.chunk_delay},
        "started_unix": started, "ended_unix": time.time(), "elapsed_s": round(time.time() - started, 3),
        "exit": exit_info, "bridge": {"device_to_host_bytes": bridge.forwarded, "host_to_device_bytes": bridge.host_bytes},
        "timeline": timeline, "collector_stdout_tail": tail(out / "collector.stdout.log"),
        "collector_stderr_tail": tail(out / "collector.stderr.log"),
        "init_stderr_tail": tail(out / "init_sim.stderr.log"),
    }
    (out / "longrun_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"out": str(out), "elapsed_s": result["elapsed_s"], "exit": exit_info,
                      "collector_rc": result["provenance"]["collector_exit_code"],
                      "device_rc": result["provenance"]["device_exit_code"],
                      "bridge": result["bridge"]}, ensure_ascii=False))
    return 0 if exit_info.get("collector_exited_first") and result["provenance"]["collector_exit_code"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
