#!/usr/bin/env python3
"""P3-C.30 offline dynamic run: init.sim -> PTY -> actual Collector CLI.

This is a host-only, SIMULATED test.  The disposable fake proc/sysfs files are
atomically replaced while the production init simulator rereads them.  The
mutations below are synthetic UI/transport test vectors, not measurements or
a model of a particular battery.  No device, bootloader, ADB, USB hardware or
real authorization is touched.  The frozen P3-C.29 harness is left unchanged.
"""
from __future__ import annotations

import argparse
import json
import os
import pty
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
import p329_longrun as base


def replace_once(data, old, new, field):
    assert isinstance(old, bytes) and isinstance(new, bytes)
    if data.count(old) != 1:
        raise ValueError("dynamic fixture replacement must occur once: %s %r" % (field, old))
    return data.replace(old, new, 1)


# Synthetic battery/VBIF snapshots: (voltage mV, current uA, VBIF mV, temp
# tenths C, NTC ohm).  These are deliberately simple display test values,
# not a calibrated electrical or thermal model.
ELECTRICAL_VECTORS = (
    (3962, -180000, 2734, 260, 45800),
    (3948, -90000, 2728, 268, 44600),
    (3956, 60000, 2739, 255, 46100),
    (3975, -250000, 2742, 250, 47000),
)


def dynamic_generation(files, gen):
    """Return (new files, changed fields) for positive integer generation gen."""
    assert gen >= 1
    result = dict(files)
    changed = {}

    p = "proc/begonia_wdt_diag"
    d = files[p]
    pings = 42 + 3 * gen
    last_ping = 123456 + gen * 17000
    d = replace_once(d, b"pings=42 ", ("pings=%d " % pings).encode(), "wdt.pings")
    d = replace_once(d, b"last_ping_ms=123456", ("last_ping_ms=%d" % last_ping).encode(), "wdt.last_ping_ms")
    result[p] = d
    changed[p] = {"pings": {"before": 42, "after": pings},
                  "last_ping_ms": {"before": 123456, "after": last_ping}}

    p = "sys/kernel/begonia_power/battery_diag"
    d = files[p]
    voltage, current, vbif, temp, ntc = ELECTRICAL_VECTORS[(gen - 1) % len(ELECTRICAL_VECTORS)]
    d = replace_once(d, b"voltage_mv=3975 voltage_quality", ("voltage_mv=%d voltage_quality" % voltage).encode(), "battery.voltage_mv")
    d = replace_once(d, b"current_uA=-250000 current_direction", ("current_uA=%d current_direction" % current).encode(), "battery.current_uA")
    d = replace_once(d, b"vbif_mv_measured=2742 vbif_measured_status", ("vbif_mv_measured=%d vbif_measured_status" % vbif).encode(), "battery.vbif_mv_measured")
    old = b"ntc_resistance_ohm_measured=47000 temp_tenths_measured=250 temp_millidegC_measured=25000"
    new = ("ntc_resistance_ohm_measured=%d temp_tenths_measured=%d temp_millidegC_measured=%d" %
           (ntc, temp, temp * 100)).encode()
    d = replace_once(d, old, new, "battery.ntc_resistance_and_temperature")
    result[p] = d
    changed[p] = {
        "voltage_mv": {"before": 3975, "after": voltage},
        "current_uA": {"before": -250000, "after": current},
        "vbif_mv_measured": {"before": 2742, "after": vbif},
        "ntc_resistance_ohm_measured": {"before": 47000, "after": ntc},
        "temp_tenths_measured": {"before": 250, "after": temp},
    }

    p = "proc/begonia_touch_diag"
    d = files[p]
    x = 422 + ((gen - 1) * 17) % 400
    y = 900 - ((gen - 1) * 13) % 350
    frames = 17 + 2 * gen
    touches = 8 + gen
    if gen % 2:
        touch = ("touch: UP points=0 events=%d down=0 up=%d" % (17 + 2 * gen, gen)).encode()
    else:
        touch = ("touch: DOWN points=1 events=%d down=1 up=%d" % (17 + 2 * gen, gen - 1)).encode()
    d = replace_once(d, b"touch: DOWN points=1 events=17 down=1 up=0", touch, "touch.state")
    d = replace_once(d, b"position: x=412 y=908", ("position: x=%d y=%d" % (x, y)).encode(), "touch.position")
    d = replace_once(d, b"trail: 412,908", ("trail: %d,%d" % (x, y)).encode(), "touch.trail")
    d = replace_once(d, b"events: frames=17 touches=8 ", ("events: frames=%d touches=%d " % (frames, touches)).encode(), "touch.events")
    d = replace_once(d, b"last_coords: x=412 y=908 points=1", ("last_coords: x=%d y=%d points=%d" % (x, y, 1 if gen % 2 == 0 else 0)).encode(), "touch.last_coords")
    result[p] = d
    changed[p] = {"state": {"before": "DOWN", "after": "UP" if gen % 2 else "DOWN"},
                  "x": {"before": 412, "after": x}, "y": {"before": 908, "after": y},
                  "frames": {"before": 17, "after": frames}}

    p = "proc/begonia_mt6360_diag"
    d = files[p]
    online = gen % 2 == 0
    d = replace_once(d, b"vbus_status_raw=0x13 vbus_present=1", b"vbus_status_raw=0x13 vbus_present=1" if online else b"vbus_status_raw=0x03 vbus_present=0", "mt6360.vbus_present")
    d = replace_once(d, b"charger_online=1 charger_online_source", b"charger_online=1 charger_online_source" if online else b"charger_online=0 charger_online_source", "mt6360.charger_online")
    result[p] = d
    changed[p] = {"vbus_present": {"before": True, "after": online},
                  "charger_online": {"before": True, "after": online}}
    return result, changed


def atomic_mock_replace(path, data):
    """Replace only a regular fixture under our disposable fake root."""
    if path.is_symlink() or not path.is_file():
        raise RuntimeError("mock fixture is not a regular file: %s" % path)
    tmp = path.with_name(path.name + ".p330-next")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


class DynamicFixtures:
    def __init__(self, root, baseline, log_path, start, interval, count):
        self.root, self.baseline, self.log_path = Path(root), dict(baseline), Path(log_path)
        self.start, self.interval, self.count = float(start), float(interval), int(count)
        self.stop = threading.Event()
        self.thread = None
        self.mutations = []
        self.error = None
        self.started = None

    def run(self):
        self.started = time.monotonic()
        try:
            with open(self.log_path, "w", encoding="utf-8") as log:
                for gen in range(1, self.count + 1):
                    target = self.started + self.start + (gen - 1) * self.interval
                    if self.stop.wait(max(0.0, target - time.monotonic())):
                        break
                    if self.stop.is_set():
                        break
                    values, changed = dynamic_generation(self.baseline, gen)
                    # Write each disposable fixture atomically.  A reader sees
                    # either the complete old vector or the complete new one.
                    for rel in sorted(changed):
                        p = self.root / rel
                        before = p.read_bytes()
                        after = values[rel]
                        atomic_mock_replace(p, after)
                        event = {
                            "schema": "begonia-p330-simulated-fixture-mutation/1",
                            "simulated": True, "mock_fixture": True, "generation": gen,
                            "elapsed_s": round(time.monotonic() - self.started, 6),
                            "wall_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                            "disposable_relative_path": rel, "atomic_replace": True,
                            "before_sha256": base.sha(before), "after_sha256": base.sha(after),
                            "after_bytes": len(after), "changed_fields": changed[rel],
                        }
                        self.mutations.append(event)
                        log.write(json.dumps(event, ensure_ascii=False) + "\n")
                        log.flush()
        except Exception as exc:  # surfaced in longrun_result and nonzero exit
            self.error = "%s: %s" % (type(exc).__name__, exc)

    def begin(self):
        self.thread = threading.Thread(target=self.run, name="p330-simulated-fixtures", daemon=True)
        self.thread.start()

    def finish(self):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=3)
        return {"schema": "begonia-p330-simulated-fixture-mutations/1", "simulated": True,
                "mock_fixture": True, "atomic_replace": True,
                "start_after_s": self.start, "interval_s": self.interval,
                "requested_generations": self.count, "thread_alive": bool(self.thread and self.thread.is_alive()),
                "error": self.error, "events": self.mutations}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", required=True, help="fresh output directory (collector lives in out/collector)")
    ap.add_argument("--init", default=str(base.INIT_DEFAULT))
    ap.add_argument("--qemu", default=shutil.which("qemu-aarch64-static") or "qemu-aarch64-static")
    ap.add_argument("--collector", default=str(base.SCRIPTS))
    ap.add_argument("--duration", type=float, default=670.0, help="collector wall-clock deadline")
    ap.add_argument("--hard-timeout", type=float, default=745.0, help="harness watchdog")
    ap.add_argument("--device-timeout", type=int, default=1800, help="sim only usbdiag.timeout")
    ap.add_argument("--host-timeout", type=int, default=900, help="sim only usbdiag.host_timeout")
    ap.add_argument("--ping-interval", type=float, default=10.0)
    ap.add_argument("--pong-timeout", type=float, default=5.0)
    ap.add_argument("--command-timeout", type=float, default=60.0)
    ap.add_argument("--max-chunk", type=int, default=64)
    ap.add_argument("--chunk-delay", type=float, default=0.0005)
    ap.add_argument("--preset", default="full")
    ap.add_argument("--keep-fixture", action="store_true", default=True)
    ap.add_argument("--no-keep-fixture", dest="keep_fixture", action="store_false")
    ap.add_argument("--dynamic", action="store_true", help="enable the synthetic, atomic mock-value mutations")
    ap.add_argument("--mutation-start", type=float, default=20.0, help="seconds after fixture thread starts")
    ap.add_argument("--mutation-interval", type=float, default=20.0)
    ap.add_argument("--mutation-count", type=int, default=32)
    args = ap.parse_args(argv)
    if args.dynamic and (args.mutation_interval <= 0 or args.mutation_start < 0 or args.mutation_count < 1):
        ap.error("dynamic mutation parameters must be bounded and positive")
    out = Path(args.out).expanduser().resolve()
    if out.exists():
        raise SystemExit("refusing existing output directory: %s" % out)
    out.mkdir(parents=True)
    base_out, collector_out = out / "fixture", out / "collector"
    old = base.load_module("p330_sim_bridge", base.REPO / "tools/usb_diag_e2e/offline_e2e.py")
    pt = base.load_module("p330_protocol_tests", base.TEST_DIR / "protocol_tests.py")
    dt = base.load_module("p330_detail_fixtures", base.TEST_DIR / "detail_transport_tests.py")
    root = pt.make_root(base_out, ("console=ttyAMA0 rdinit=/init usbdiag.proto=3 usbdiag.interval=5 "
                                  "usbdiag.fulllog=0 usbdiag.timeout=%d usbdiag.host_timeout=%d "
                                  "usbdiag.action=stay usbdiag.udc=musb-hdrc" %
                                  (args.device_timeout, args.host_timeout)), rich=True)
    files = base.fixtures_for("rich", dt, pt)
    fixture_manifest = {}
    for rel, data in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        fixture_manifest[rel] = {"bytes": len(data), "sha256": base.sha(data), "mock_fixture": True}
    (out / "fixture_manifest.json").write_text(json.dumps({
        "scenario": "rich-dynamic" if args.dynamic else "rich", "provenance": "MOCK_FIXTURE", "files": fixture_manifest,
        "note": "Baseline test vectors in init.sim fake root; later atomic synthetic mutations are recorded separately; not device observations."
    }, indent=2) + "\n", encoding="utf-8")
    hostin, klog = base_out / "hostin", base_out / "fixture_klog.txt"
    hostin.write_bytes(b"")
    klog.write_text("<6>[    0.000000] qemu-user-simulation fixture klog\n")
    env = dict(os.environ)
    env.update({"USBDIAG_SIM_ROOT": str(root), "USBDIAG_SIM_HOSTIN": str(hostin), "USBDIAG_SIM_KLOG": str(klog)})
    master_fd, slave_fd = pty.openpty()
    import tty
    tty.setraw(master_fd)
    tty.setraw(slave_fd)
    pty_name = os.ttyname(slave_fd)
    bridge = old.Bridge(root / "dev/ttyGS0", hostin, master_fd, args.max_chunk, args.chunk_delay)
    logs = [open(out / name, "wb") for name in ("init_sim.stdout.log", "init_sim.stderr.log", "collector.stdout.log", "collector.stderr.log")]
    qemu_log, qemu_err, col_log, col_err = logs
    qemu_proc = collector_proc = mutator = None
    started, monotonic_start = time.time(), time.monotonic()
    timeline, exit_info = [], {}
    collector_argv = [sys.executable, "-u", str(args.collector), "collect",
                      "--out", str(collector_out), "--port", pty_name, "--baud", "115200",
                      "--preset", args.preset, "--duration", str(args.duration),
                      "--ping-interval", str(args.ping_interval), "--pong-timeout", str(args.pong_timeout),
                      "--command-timeout", str(args.command_timeout), "--simulated", "--no-usb-events"]
    if args.dynamic:
        collector_argv += ["--detail-periodic", "on"]
    mutation_summary = None
    try:
        qemu_proc = subprocess.Popen([args.qemu, args.init], env=env, stdout=qemu_log, stderr=qemu_err)
        bridge.start()
        time.sleep(0.3)
        collector_proc = subprocess.Popen(collector_argv, stdout=col_log, stderr=col_err)
        if args.dynamic:
            mutator = DynamicFixtures(root, files, out / "simulated_mutations.jsonl", args.mutation_start, args.mutation_interval, args.mutation_count)
            mutator.begin()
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
                try:
                    collector_proc.wait(timeout=min(12.0, max(0.1, args.hard_timeout - elapsed)))
                except subprocess.TimeoutExpired:
                    pass
                break
            if mutator and mutator.error:
                exit_info["mutation_error"] = True
                break
            if int(elapsed) // 10 != last_note:
                last_note = int(elapsed) // 10
                timeline.append({"at_s": round(elapsed, 3), "wall_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                 "collector_poll": collector_proc.poll(), "device_poll": qemu_proc.poll(),
                                 "bridge_device_bytes": bridge.forwarded, "bridge_host_bytes": bridge.host_bytes,
                                 "simulated_mutation_count": len(mutator.mutations) if mutator else 0})
            time.sleep(0.2)
    finally:
        if mutator:
            mutation_summary = mutator.finish()
            (out / "simulated_mutations.json").write_text(json.dumps(mutation_summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        base.terminate(collector_proc)
        base.terminate(qemu_proc)
        bridge.stop.set()
        bridge.thread.join(timeout=3)
        for fd in (slave_fd, master_fd):
            try:
                os.close(fd)
            except OSError:
                pass
        for f in logs:
            f.close()
    if not args.keep_fixture:
        shutil.rmtree(base_out, ignore_errors=True)
    result = {
        "schema": "begonia-p330-offline-dynamic-longrun/1",
        "provenance": {"transport": "POSIX_PTY_SIMULATION", "runtime": "QEMU_USER",
                       "device_binary": args.init, "device_binary_sha256": base.sha(Path(args.init).read_bytes()),
                       "collector": args.collector, "collector_cli_pid": collector_proc.pid if collector_proc else None,
                       "collector_exit_code": collector_proc.returncode if collector_proc else None,
                       "device_exit_code": qemu_proc.returncode if qemu_proc else None,
                       "fixture_scenario": "rich-dynamic" if args.dynamic else "rich", "fixture_data": "MOCK_FIXTURE",
                       "real_device": False, "kernel_boot": False, "display": False,
                       "usb_hardware": False, "simulated": True, "dynamic_simulated_fixture": bool(args.dynamic)},
        "command_lines": {"collector": collector_argv, "device": [args.qemu, args.init]},
        "parameters": {"collector_duration_s": args.duration, "hard_timeout_s": args.hard_timeout,
                       "device_timeout_s": args.device_timeout, "host_timeout_s": args.host_timeout,
                       "ping_interval_s": args.ping_interval, "pong_timeout_s": args.pong_timeout,
                       "command_timeout_s": args.command_timeout, "preset": args.preset,
                       "max_chunk": args.max_chunk, "chunk_delay_s": args.chunk_delay,
                       "dynamic": args.dynamic, "mutation_start_s": args.mutation_start,
                       "mutation_interval_s": args.mutation_interval, "mutation_count": args.mutation_count},
        "started_unix": started, "ended_unix": time.time(), "elapsed_s": round(time.time() - started, 3),
        "exit": exit_info, "bridge": {"device_to_host_bytes": bridge.forwarded, "host_to_device_bytes": bridge.host_bytes},
        "simulated_mutations": {"applied": len(mutator.mutations) if mutator else 0, "error": mutator.error if mutator else None},
        "timeline": timeline, "collector_stdout_tail": base.tail(out / "collector.stdout.log"),
        "collector_stderr_tail": base.tail(out / "collector.stderr.log"),
        "init_stderr_tail": base.tail(out / "init_sim.stderr.log"),
    }
    (out / "longrun_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"out": str(out), "elapsed_s": result["elapsed_s"], "exit": exit_info,
                      "collector_rc": result["provenance"]["collector_exit_code"],
                      "device_rc": result["provenance"]["device_exit_code"],
                      "simulated_mutations": result["simulated_mutations"], "bridge": result["bridge"]}, ensure_ascii=False))
    return 0 if exit_info.get("collector_exited_first") and result["provenance"]["collector_exit_code"] == 0 and not exit_info.get("mutation_error") else 1


if __name__ == "__main__":
    raise SystemExit(main())
