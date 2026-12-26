#!/usr/bin/env python3
"""P3-C.25 P2 offline USB diagnostic end-to-end harness.

Runs the real device-side diagnostic C program compiled with -DUSBDIAG_SIM
(``init.sim``, a static AArch64 ELF executed by qemu-aarch64-static) against a
synthetic rootfs, and bridges its simulated CDC-ACM ttyGS0 bytes over a real
POSIX PTY (master/slave, raw mode, chunked with delays) into the production
Collector 1.3.0 ``SessionWriter`` / ``CommandQueue`` / ``KeepalivePolicy``
classes.  No Windows COM port, real USB device, adb or fastboot is touched.

Provenance is deliberately explicit: transport=PTY_SIMULATION,
device_binary=init.sim (-DUSBDIAG_SIM), runtime=QEMU_USER (qemu-aarch64-static),
never REAL_DEVICE.  This is host-side validation only.
"""
from __future__ import annotations

import argparse
import errno
import importlib.util
import json
import os
import pty
import random
import select
import shutil
import subprocess
import sys
import threading
import time
import tty
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve()
P = HERE.parents[2]


def load_collector():
    path = P / "tools/usb_diag_collector/usb_diag_collector.py"
    # Collector 1.4 imports its sibling reassembly/decoder module by name.
    if str(path.parent) not in sys.path:
        sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location("usb_diag_collector_prod", path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def load_protocol_tests():
    path = P / "tools/combined_diag_initramfs/tests/protocol_tests.py"
    spec = importlib.util.spec_from_file_location("combined_protocol_tests", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Bridge:
    """Tail init.sim's fake /dev/ttyGS0 and forward to PTY master in chunks;
    forward host bytes written to the PTY slave into init.sim's hostin file."""

    def __init__(self, tty_file: Path, hostin: Path, master_fd: int, max_chunk: int, delay: float):
        self.tty_file = tty_file
        self.hostin = hostin
        self.master_fd = master_fd
        self.max_chunk = max(1, max_chunk)
        self.delay = max(0.0, delay)
        self.stop = threading.Event()
        self.forwarded = 0
        self.host_bytes = 0
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def _run(self):
        offset = 0
        rng = random.Random(251225)
        while not self.stop.is_set():
            try:
                data = self.tty_file.read_bytes()
            except (FileNotFoundError, OSError):
                data = b""
            if len(data) > offset:
                chunk_bytes = data[offset:]
                offset = len(data)
                pos = 0
                while pos < len(chunk_bytes) and not self.stop.is_set():
                    n = rng.randint(1, self.max_chunk)
                    part = chunk_bytes[pos:pos + n]
                    pos += len(part)
                    view = memoryview(part)
                    while view and not self.stop.is_set():
                        try:
                            w = os.write(self.master_fd, view)
                            view = view[w:]
                        except OSError as exc:
                            if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                                time.sleep(0.005)
                                continue
                            raise
                    self.forwarded += len(part)
                    if self.delay:
                        time.sleep(self.delay)
            r, _, _ = select.select([self.master_fd], [], [], 0.01)
            if r:
                try:
                    host = os.read(self.master_fd, 1024)
                except OSError:
                    host = b""
                if host:
                    with open(self.hostin, "ab") as fh:
                        fh.write(host)
                        fh.flush()
                    self.host_bytes += len(host)


def args_for_ctx(ap):
    return SimpleNamespace(
        no_usb_events=True, no_keepalive=False, ping_interval=ap.ping_interval,
        pong_timeout=ap.pong_timeout, no_hello_challenge=False, hello_retries=3,
        hello_retry_interval=0.5, handshake_timeout=4.0,
        command_timeout=ap.command_timeout, stage_interval=0.0,
    )


def run_session(coll, pt, ap, out_dir: Path, session_no: int, host_slave_fd: int,
                device_proc, tty_file: Path):
    """One production SessionWriter session. Returns (summary, session_dir)."""
    args = args_for_ctx(ap)
    plan = coll.build_command_plan(commands=coll.V3_DEFAULT_COMMANDS, protocol="3")
    ctx = coll.RunContext(out_dir, "offline-e2e", args)
    ctx.command_plan = plan
    writer = ctx.new_session("pty-sim:/dev/pts/%d" % session_no, 115200)
    writer.mode = "collect-live"  # preserve production live-state semantics
    writer.arm_command_queue(plan, timeout=ap.command_timeout, stage_interval=0.0)
    writer.keepalive = coll.KeepalivePolicy(interval=ap.ping_interval,
                                             pong_timeout=ap.pong_timeout, enabled=True)
    # Mimic collector opening a port: send HELLO challenge on the PTY slave.
    writer.note_challenge(1)
    writer.record_tx("HELLO")
    os.write(host_slave_fd, coll.HELLO_CHALLENGE)
    challenge_at = time.monotonic()
    writer.keepalive.start(challenge_at) if writer.accepted else None
    started = time.monotonic()
    deadline = started + ap.duration
    last_pub = 0.0
    injected = False
    queue = writer.command_queue
    while time.monotonic() < deadline:
        now = time.monotonic()
        # Device bytes arriving at the PTY slave.
        r, _, _ = select.select([host_slave_fd], [], [], 0.02)
        if r:
            try:
                data = os.read(host_slave_fd, 4096)
            except OSError as exc:
                if exc.errno in (errno.EAGAIN, errno.EWOULDBLOCK):
                    data = b""
                else:
                    raise
            if data:
                writer.feed(data)
        if not writer.accepted:
            if time.monotonic() - challenge_at > ap.handshake_timeout:
                break
            continue
        if writer.keepalive.started is None:
            # Collector starts keepalive and commands right after acceptance.
            writer.keepalive.start(time.monotonic())
        now = time.monotonic()
        if writer.keepalive.expire_pong(now):
            writer.note_keepalive("pong_timeout", pong_timeout_s=writer.keepalive.pong_timeout,
                                  timeouts_total=writer.keepalive.pong_timeouts)
        if writer.keepalive.take_ping(now):
            cmd = b"PING\n"
            os.write(host_slave_fd, cmd)
            writer.record_tx("PING")
            writer.note_keepalive("ping_sent", ping_index=writer.keepalive.pings_sent,
                                  interval_s=writer.keepalive.interval,
                                  pong_timeout_s=writer.keepalive.pong_timeout)
        item = queue.next_send(now)
        if item is not None:
            os.write(host_slave_fd, (item["command"] + "\n").encode("ascii"))
            writer.record_tx(item["command"])
            queue.mark_sent(item, now)
        queue.expire(now)
        if ap.inject_bad_frame and not injected and now - started > 2.0:
            # Synthetic corruption is fed to the COLLECTOR ONLY (never to the
            # kernel/device path). It is recorded as injected_fault in the run
            # summary so crc/BAD_FRAME accounting is separately attributable.
            os.write(host_slave_fd, b"")  # keep slave alive
            writer.feed(b"B3|3|deadbeef|1|1|HEARTBEAT|5|crcbad!!|AAAA\n")
            injected = True
        if now - last_pub >= 0.4:
            ctx.publish_status()
            last_pub = now
        if device_proc.poll() is not None:
            # Drain remaining bytes and finish.
            time.sleep(0.05)
            while True:
                r, _, _ = select.select([host_slave_fd], [], [], 0)
                if not r:
                    break
                try:
                    data = os.read(host_slave_fd, 4096)
                except OSError:
                    break
                if not data:
                    break
                writer.feed(data)
                if writer.keepalive.started is not None:
                    now2 = time.monotonic()
                    item = queue.next_send(now2)
                    if item is not None:
                        os.write(host_slave_fd, (item["command"] + "\n").encode("ascii"))
                        writer.record_tx(item["command"])
                        queue.mark_sent(item, now2)
                    queue.expire(now2)
            break
    summary = writer.finalize("duration_reached" if time.monotonic() >= deadline else
                              ("device_exit" if device_proc.poll() is not None else "host_stopped"))
    if summary is None:
        # Force discard path if identity never accepted.
        ctx.reject(writer, "handshake_timeout", "", 0, handshake=writer.handshake_status())
        return None, out_dir
    ctx.add_session(summary)
    ctx.finish(summary["close_reason"], 0)
    return summary, out_dir


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--qemu", default=shutil.which("qemu-aarch64-static") or "qemu-aarch64-static")
    ap.add_argument("--init", default=str(P / "tools/combined_diag_initramfs/init.sim"))
    ap.add_argument("--duration", type=float, default=20.0)
    ap.add_argument("--device-timeout", type=int, default=600)
    ap.add_argument("--host-timeout", type=int, default=120)
    ap.add_argument("--ping-interval", type=float, default=10.0)
    ap.add_argument("--pong-timeout", type=float, default=5.0)
    ap.add_argument("--command-timeout", type=float, default=3.0)
    ap.add_argument("--handshake-timeout", type=float, default=8.0)
    ap.add_argument("--max-chunk", type=int, default=23)
    ap.add_argument("--chunk-delay", type=float, default=0.002)
    ap.add_argument("--inject-bad-frame", action="store_true")
    ap.add_argument("--keep-fixture", action="store_true")
    ap.add_argument("--reconnect-test", action="store_true",
                    help="close first SessionWriter then open a second one against the same device")
    args = ap.parse_args()
    args.handshake_timeout = 8.0
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    coll = load_collector()
    pt = load_protocol_tests()
    base = out / "_fixture"
    cmdline = ("console=ttyAMA0 rdinit=/init usbdiag.proto=3 usbdiag.interval=5 "
               "usbdiag.fulllog=0 usbdiag.timeout=%d usbdiag.host_timeout=%d "
               "usbdiag.action=stay usbdiag.udc=musb-hdrc")
    pt.make_root(base, cmdline % (args.device_timeout, args.host_timeout), rich=True)
    root = base / "root"
    hostin = base / "hostin"
    hostin.write_bytes(b"")
    klog_file = base / "fixture_klog.txt"
    klog_file.write_text("<6>[    0.000000] qemu-user-simulation fixture klog\n")
    env = dict(os.environ)
    env.update({"USBDIAG_SIM_ROOT": str(root), "USBDIAG_SIM_HOSTIN": str(hostin),
                "USBDIAG_SIM_KLOG": str(klog_file)})
    tty_file = root / "dev/ttyGS0"
    master_fd, slave_fd = pty.openpty()
    tty.setraw(master_fd)
    tty.setraw(slave_fd)
    host_slave_fd = os.open(os.ttyname(slave_fd), os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    sim_out = open(out / "init_sim.stdout.log", "wb")
    sim_err = open(out / "init_sim.stderr.log", "wb")
    proc = subprocess.Popen([args.qemu, args.init], env=env, stdout=sim_out, stderr=sim_err)
    bridge = Bridge(tty_file, hostin, master_fd, args.max_chunk, args.chunk_delay)
    bridge.start()
    t0 = time.time()
    try:
        # Wait for device-side HELLO to reach the PTY before starting the collector.
        time.sleep(0.4)
        summary, sdir = run_session(coll, pt, args, out / "run", 1, host_slave_fd, proc, tty_file)
        second = None
        if args.reconnect_test and summary is not None:
            # Second production SessionWriter against same live init.sim. The
            # device still holds its fake fd; HELLO challenge yields cmd_hello
            # HELLO and preamble heartbeats are buffered then replayed.
            second, _ = run_session(coll, pt, args, out / "run_reconnect", 1,
                                    host_slave_fd, proc, tty_file)
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
    finally:
        bridge.stop.set()
        bridge.thread.join(timeout=2)
        try:
            os.close(host_slave_fd)
            os.close(slave_fd)
            os.close(master_fd)
        except OSError:
            pass
        sim_out.close()
        sim_err.close()
    result = {
        "schema": "begonia-offline-e2e/v1",
        "provenance": {"transport": "PTY_SIMULATION", "runtime": "QEMU_USER",
                       "device_binary": "init.sim", "device_source": "tools/combined_diag_initramfs/init.c",
                       "collector": "tools/usb_diag_collector/usb_diag_collector.py",
                       "collector_version": coll.VERSION, "real_device": False,
                       "kernel_boot": False, "display": False, "usb_hardware": False},
        "parameters": {"duration_s": args.duration, "device_timeout_s": args.device_timeout,
                       "host_timeout_s": args.host_timeout, "ping_interval_s": args.ping_interval,
                       "pong_timeout_s": args.pong_timeout, "command_timeout_s": args.command_timeout,
                       "chunk_min": 1, "chunk_max": args.max_chunk, "chunk_delay_s": args.chunk_delay,
                       "protocol": "3", "commands": list(coll.V3_DEFAULT_COMMANDS),
                       "inject_bad_frame": args.inject_bad_frame,
                       "reconnect_test": args.reconnect_test},
        "elapsed_s": round(time.time() - t0, 3),
        "bridge": {"device_bytes_forwarded": bridge.forwarded, "host_bytes_to_device": bridge.host_bytes},
        "sessions": [summary] if summary else [],
        "reconnect_session": second,
        "pass": bool(summary and summary.get("hello_received") and summary["frames_received"] > 0),
    }
    (out / "offline_e2e_result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"pass": result["pass"], "summary": summary and {
        "frames": summary["frames_received"], "rx_bytes": summary["rx_bytes"],
        "v3_frames": summary["v3_frames"], "crc_errors": summary["crc_errors"],
        "bad_frames": summary["bad_frames"], "event_counts": summary["event_counts"],
        "commands_mode": summary["commands"].get("mode"),
        "commands_total": len(summary["commands"].get("items", [])),
        "commands_responded": summary["commands"].get("responded"),
        "keepalive": summary["keepalive"], "close_reason": summary["close_reason"]},
        "reconnect": bool(second and second.get("hello_received")),
        "out": str(out)}, ensure_ascii=False, indent=2))
    return 0 if result["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
