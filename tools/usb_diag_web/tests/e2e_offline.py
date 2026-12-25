#!/usr/bin/env python3
"""SIMULATED offline end-to-end harness for the begonia USB diagnostic stack.

The simulated device speaks the initramfs wire format (BEGONIA-DIAG/3 B3
envelopes, CRC32, base64).  It is reached over a real loopback TCP byte stream;
the host side is the REAL collector library (RunContext/SessionWriter/
CommandQueue/KeepalivePolicy), writing real evidence files.  The REAL
dashboard HTTP server (tools/usb_diag_web/server.py) serves those files over a
real loopback HTTP session.  No serial port, USB device, ADB or hardware is
touched.  Every record produced here is SIMULATED data, never hardware evidence.
"""
from __future__ import annotations

import argparse
import argparse as _argparse
import base64
import json
import select
import socket
import sys
import tempfile
import threading
import time
import traceback
import urllib.request
import urllib.error
import zlib
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
WEB_DIR = HERE.parent
TOOLS_DIR = WEB_DIR.parent
for _p in (str(WEB_DIR), str(TOOLS_DIR / "usb_diag_collector")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
import server as dashboard_server  # noqa: E402
import usb_diag_collector as collector  # noqa: E402

LABEL = "SIMULATED"
DIAG_VERSION = "24.2"


def _crc_hex(data: bytes) -> str:
    return "%08x" % (zlib.crc32(data) & 0xFFFFFFFF)


def encode_b3(typ: str, payload: bytes, session_id: int, seq: int, mono_ms: int) -> str:
    """Same envelope layout/encoder as init.c acm_write_all(): B3|3|...|crc|base64."""
    return "B3|3|%08x|%d|%d|%s|%d|%s|%s" % (
        session_id & 0xFFFFFFFF, seq, mono_ms, typ, len(payload), _crc_hex(payload),
        base64.b64encode(payload).decode("ascii"))


def _regulator_source() -> str:
    """Deterministic SIMULATED regulator text exceeding one init.c text frame.

    init.c send_text_command() flattens CR/LF/tab to single spaces and keeps
    printable characters before chunking, so the fixture is already flattened
    (a raw payload containing inner newlines would not be one protocol line).
    """
    lines = [
        "begonia-regulator-diag v1 readonly=1 source=SIMULATED_OFFLINE_E2E",
        "key_rails vs1=ENABLED vs2=UNAVAILABLE vcore=UNKNOWN",
        "note this fixture deliberately exceeds the 1000-char single-frame bound",
    ]
    for i in range(96):
        lines.append(
            "regulator index=%d name=mt6360_lodo%d enabled=%d state=ENABLED use_count=%d "
            "open_count=0 voltage=%duV min_uV=3300000 max_uV=3300000 uA=100000 "
            "supply_regulator=vsys relations=2 external=1 internal=1 rail_tag=SIM_RAIL_%03d" % (
                i, i % 16, i % 2, i % 5, 3300000, i))
    lines.append("END source=SIMULATED")
    raw = "\n".join(lines)
    return "".join(c if (32 <= ord(c) < 127) else " " for c in raw)


REGULATOR_TEXT = _regulator_source()
REGULATOR_CHUNK_CHARS = 1000
REGULATOR_MAX_CHUNKS = 16
REGULATOR_TX_CHARS = min(len(REGULATOR_TEXT), REGULATOR_CHUNK_CHARS * REGULATOR_MAX_CHUNKS)
REGULATOR_EXPECTED_TEXT = REGULATOR_TEXT[:REGULATOR_TX_CHARS]
REGULATOR_EXPECTED_CHUNKS = (REGULATOR_TX_CHARS + REGULATOR_CHUNK_CHARS - 1) // REGULATOR_CHUNK_CHARS


class SimulatedDevice:
    """Loopback TCP peer replaying initramfs-shaped proto3 frames (SIMULATED)."""

    def __init__(self, label: str = LABEL):
        self.label = label
        self.lock = threading.RLock()
        self.stop_evt = threading.Event()
        self.suppress_evt = threading.Event()
        self.drop_next = set()
        self.armed = False
        self.errors: list[str] = []
        self.crc_injected = 0
        self.missing_injected = 0
        self.valid_frames_sent = 0
        self.corrupt_frames_sent = 0
        self.max_frame_bytes = 0
        self.commands_received = 0
        self.connections_accepted = 0
        self.client_threads: list[threading.Thread] = []
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(4)
        self.listener.settimeout(0.2)
        self.port = self.listener.getsockname()[1]
        self._accept_thread = threading.Thread(target=self._accept_loop, name="sim-device-accept", daemon=True)

    def start(self):
        self._accept_thread.start()

    def stop(self):
        self.stop_evt.set()
        try:
            self.listener.close()
        except OSError:
            pass
        self._accept_thread.join(timeout=2.0)
        for t in list(self.client_threads):
            t.join(timeout=1.0)

    def set_armed(self, value: bool):
        with self.lock:
            self.armed = bool(value)

    def set_suppress_all(self, value: bool):
        if value:
            self.suppress_evt.set()
        else:
            self.suppress_evt.clear()

    def drop_next_command(self, command: str):
        with self.lock:
            self.drop_next.add(command.upper())

    def snapshot(self) -> dict:
        with self.lock:
            return {
                "valid_frames_sent": self.valid_frames_sent,
                "corrupt_frames_sent": self.corrupt_frames_sent,
                "frames_sent_total": self.valid_frames_sent + self.corrupt_frames_sent,
                "crc_errors_injected": self.crc_injected,
                "missing_fields_frames_injected": self.missing_injected,
                "max_frame_bytes": self.max_frame_bytes,
                "commands_received": self.commands_received,
                "connections_accepted": self.connections_accepted,
                "errors": list(self.errors),
            }

    def _accept_loop(self):
        try:
            while not self.stop_evt.is_set():
                try:
                    conn, _addr = self.listener.accept()
                except socket.timeout:
                    continue
                except OSError:
                    break
                with self.lock:
                    self.connections_accepted += 1
                    nth = self.connections_accepted
                t = threading.Thread(target=self._client_guard, args=(conn, nth), name="sim-device-client-%d" % nth, daemon=True)
                self.client_threads.append(t)
                t.start()
        except Exception:
            self.errors.append("accept_loop: " + traceback.format_exc())

    def _client_guard(self, conn, nth):
        try:
            self._serve_client(conn, nth)
        except (ConnectionResetError, BrokenPipeError, OSError):
            pass
        except Exception:
            with self.lock:
                self.errors.append("client_%d: %s" % (nth, traceback.format_exc()))
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _serve_client(self, conn: socket.socket, nth: int):
        conn.settimeout(0.02)
        session_id = (0xB3D60001 + (nth * 0x101)) & 0xFFFFFFFF
        state = {"seq": 0, "generated": 0, "session_id": session_id,
                 "t0": time.monotonic(), "nth": nth}
        buf = b""
        while not self.stop_evt.is_set():
            try:
                data = conn.recv(65536)
            except socket.timeout:
                continue
            if not data:
                return
            buf += data
            while b"\n" in buf:
                raw_line, buf = buf.split(b"\n", 1)
                cmd = raw_line.decode("ascii", errors="replace").strip().upper()
                if not cmd:
                    continue
                with self.lock:
                    self.commands_received += 1
                if self.suppress_evt.is_set():
                    # SIMULATED device-silence window: consumed, never answered.
                    continue
                with self.lock:
                    drop = cmd in self.drop_next
                    if drop:
                        self.drop_next.discard(cmd)
                if drop:
                    continue  # deliberate missing response -> host command timeout
                self._answer(conn, state, cmd)

    def _send_wire(self, conn: socket.socket, frame: str, corrupt: bool = False):
        wire = (frame + "\n").encode("ascii")
        conn.sendall(wire)
        with self.lock:
            if len(wire) > self.max_frame_bytes:
                self.max_frame_bytes = len(wire)
            if corrupt:
                self.corrupt_frames_sent += 1
                self.crc_injected += 1
            else:
                self.valid_frames_sent += 1

    def _emit(self, conn, state, typ: str, payload_text: str):
        payload = (payload_text.rstrip("\n") + "\n").encode("utf-8")
        state["seq"] += 1
        state["generated"] += 1
        gen = state["generated"]
        mono = int((time.monotonic() - state["t0"]) * 1000)
        frame = encode_b3(typ, payload, state["session_id"], state["seq"], mono)
        with self.lock:
            armed = self.armed
        # CRC-error injection: a real B3 envelope whose CRC field is wrong.
        # The valid frame follows with the same sequence number; BAD_FRAME does
        # not advance the receiver's last-valid-sequence watermark.
        if armed and typ != "HELLO" and gen % 23 == 0:
            parts = frame.split("|")
            crc = parts[7]
            parts[7] = ("1" if crc[0] == "0" else "0") + crc[1:]
            self._send_wire(conn, "|".join(parts), corrupt=True)
        self._send_wire(conn, frame)
        # Missing-fields injection: valid heartbeat that omits uptime/rails/etc.
        if armed and gen % 37 == 0:
            state["seq"] += 1
            missing = "HEARTBEAT proto=3 source=SIMULATED missing_fields=uptime_ms,vs1,vs2,vcore,touch,touch_driver,watchdog".encode("utf-8")
            frame2 = encode_b3("HEARTBEAT", missing, state["session_id"], state["seq"], mono)
            self._send_wire(conn, frame2)
            with self.lock:
                self.missing_injected += 1

    def _answer(self, conn, state, cmd: str):
        uptime_ms = int((time.monotonic() - state["t0"]) * 1000)
        common = "proto=3 readonly=1 source=SIMULATED"
        if cmd == "HELLO":
            self._emit(conn, state, "HELLO",
                       "HELLO proto=3 version=%s readonly=1 vid=%s pid=%s transport=%s serial=%sSIMULATED source=SIMULATED" % (
                           DIAG_VERSION, collector.TARGET_VID, collector.TARGET_PID, collector.TARGET_TRANSPORT,
                           collector.TARGET_SERIAL_PREFIX))
            return
        if cmd == "PING":
            self._emit(conn, state, "PONG", "PONG proto=3 uptime_ms=%d source=SIMULATED rtt_ms=1" % uptime_ms)
            return
        if cmd == "REGULATOR":
            text = REGULATOR_TEXT
            total_chars = len(text)
            chunks = (total_chars + REGULATOR_CHUNK_CHARS - 1) // REGULATOR_CHUNK_CHARS
            if chunks > REGULATOR_MAX_CHUNKS:
                chunks = REGULATOR_MAX_CHUNKS
                total_chars = REGULATOR_MAX_CHUNKS * REGULATOR_CHUNK_CHARS
            truncated = 1 if total_chars < len(text) else 0
            for idx in range(chunks):
                part = text[idx * REGULATOR_CHUNK_CHARS:(idx + 1) * REGULATOR_CHUNK_CHARS]
                # Mirrors init.c send_text_command(): bounded 1000-char chunks,
                # 0-based index, each chunk in its own B3 envelope.
                self._emit(conn, state, "REGULATOR",
                           "REGULATOR proto=3 readonly=1 reason=cmd source=SIMULATED present=1 len=%d chunks=%d chunk=%d total_chars=%d truncated=%d text=%s" % (
                               total_chars, chunks, idx, total_chars, truncated, part))
            return
        typ = collector.COMMAND_RESPONSES.get(cmd, (cmd,))[0]
        if cmd == "STATUS":
            payload = ("STATUS proto=3 seq=%d reason=cmd_sim uptime_ms=%d system_uptime_s=%d boot_stage=SIMULATED_ok "
                       "kernel=5.15.216-SIMULATED udc=sim0 udc_state=configured speed=high usb=configured ufs=SIMULATED_OK "
                       "watchdog=SIMULATED_ARMED wdt_identity=sim_wdt timeout_s=10 timeleft_s=7 keepalive=1 drm=SIMULATED_OK "
                       "ttygs=sim0 acm=open host_seen=1 host_cmds=1 errors=0 warnings=0 log_seq=%d vs1=ENABLED vs2=UNAVAILABLE "
                       "vcore=UNKNOWN touch=SIMULATED_READY touch_driver=SIMULATED_DRIVER source=SIMULATED") % (state["generated"] + 1, uptime_ms, uptime_ms // 1000 + 500, state["generated"] + 1)
        elif cmd == "HEARTBEAT":
            payload = ("HEARTBEAT proto=3 seq=%d uptime_ms=%d boot_stage=SIMULATED_ok usb=configured udc_state=configured "
                       "ufs=SIMULATED_OK watchdog=SIMULATED_ARMED drm=SIMULATED_OK log_seq=%d host_seen=1 errors=0 warnings=0 "
                       "vs1=ENABLED vs2=UNAVAILABLE vcore=UNKNOWN touch=SIMULATED_READY touch_driver=SIMULATED_DRIVER source=SIMULATED") % (state["generated"] + 1, uptime_ms, state["generated"] + 1)
        elif cmd == "UPTIME":
            payload = "UPTIME proto=3 uptime_ms=%d system_uptime_s=%d source=SIMULATED" % (uptime_ms, uptime_ms // 1000 + 500)
        elif cmd == "WATCHDOG":
            payload = "WATCHDOG proto=3 readonly=1 state=SIMULATED_ARMED identity=sim_wdt timeout=10 timeleft=7 keepalive=1 source=SIMULATED"
        elif cmd == "BATTERY":
            text = "POWER_SUPPLY_NAME=battery SIMULATED POWER_SUPPLY_STATUS=Discharging POWER_SUPPLY_CAPACITY=77 POWER_SUPPLY_VOLTAGE_NOW=3900000 POWER_SUPPLY_TEMP=290"
            payload = "BATTERY %s reason=cmd source=SIMULATED present=1 len=%d text=%s" % (common, len(text), text)
        elif cmd == "THERMAL":
            text = "36000"
            payload = "THERMAL %s reason=cmd present=1 len=%d text=%s" % (common, len(text), text)
        elif cmd == "TOUCH":
            text = "touch=SIMULATED_READY touch_driver=SIMULATED_DRIVER irq=sim_irq state=ready"
            payload = "TOUCH %s reason=cmd source=SIMULATED_TOUCH_DIAG present=1 len=%d text=%s" % (common, len(text), text)
        elif cmd == "DRIVER_STATUS":
            text = "touch_driver=SIMULATED_DRIVER touch=SIMULATED_READY wdt_identity=sim_wdt source=SIMULATED"
            payload = "DRIVER_STATUS %s reason=cmd present=1 len=%d text=%s" % (common, len(text), text)
        elif cmd == "RTC":
            text = "1798700000"
            payload = "RTC %s reason=cmd present=1 len=%d text=%s" % (common, len(text), text)
        elif cmd == "BOOT_STAGE":
            text = "boot_stage=SIMULATED_ok source=SIMULATED"
            payload = "BOOT_STAGE %s reason=cmd present=1 len=%d text=%s" % (common, len(text), text)
        elif cmd == "REBOOT_REASON":
            text = "reboot_reason=SIMULATED_NONE source=SIMULATED"
            payload = "REBOOT_REASON %s reason=cmd present=1 len=%d text=%s" % (common, len(text), text)
        elif cmd == "VERSION":
            payload = "VERSION proto=3 version=%s readonly=1 source=SIMULATED" % DIAG_VERSION
        elif cmd == "UFS":
            payload = "UFS proto=3 readonly=1 state=SIMULATED_OK driver=sim_ufshcd source=SIMULATED"
        elif cmd == "USB":
            payload = "USB proto=3 readonly=1 udc=sim0 state=configured speed=high source=SIMULATED"
        elif cmd == "ERROR":
            payload = "ERROR proto=3 readonly=1 errors=0 warnings=0 bad_cmds=0 source=SIMULATED"
        elif cmd == "SUMMARY":
            payload = "SUMMARY proto=3 readonly=1 uptime_ms=%d boot_stage=SIMULATED_ok errors=0 warnings=0 log_seq=%d udc=sim0 acm=open source=SIMULATED" % (uptime_ms, state["generated"] + 1)
        elif cmd == "HELP":
            payload = "HELP proto=3 readonly=1 commands=SIMULATED_LIST source=SIMULATED"
        elif cmd == "REPORT":
            payload = "REPORT_BEGIN proto=3 readonly=1 reason=cmd_sim source=SIMULATED frames=1"
        elif cmd == "KERNEL_LOG":
            payload = "KLOG proto=3 readonly=1 level=info source=SIMULATED text=[SIMULATED] kernel log fixture"
        elif cmd == "LOGS":
            payload = "LOG proto=3 seq=%d source=SIMULATED text=[SIMULATED] diag log fixture" % (state["generated"] + 1)
        elif cmd == "SCREEN":
            payload = "SCREEN %s mode=text present=1 text=BEGONIA SIMULATED OFFLINE DASHBOARD FIXTURE" % common
        else:
            payload = "%s %s cmd=%s note=SIMULATED_OFFLINE_FIXTURE" % (typ, common, cmd)
        self._emit(conn, state, typ, payload)


class Harness:
    def __init__(self, args):
        self.args = args
        self.sim = SimulatedDevice(LABEL)
        self.http_failures: list[str] = []
        self.http_timeout_events: list[dict] = []
        self.http_timeout_recoveries = 0
        self.harness_errors: list[str] = []
        self.probe_errors: list[str] = []
        self.dashboard_ok = 0
        self.status_ok = 0
        self.http_get_root_ok = 0
        self.http_max_body = 0
        self.states_seen: list[str] = []
        self.stale_episodes = 0
        self.stale_observations = 0
        self.expected_stale_episodes = 0
        self.regulator_models_checked = 0
        self.regulator_matches = 0
        self.sessions: list[dict] = []
        self.reconnects = 0
        self.wall_start = 0.0
        self.final_metrics: dict = {}

    def _get(self, url: str, timeout: float = 5.0, attempts: int = 3):
        # A single loopback request may be delayed by a busy WSL VM or another
        # offline test compiling/running in parallel.  Keep the short timeout
        # (so a real hang is visible), but allow bounded retries and RECORD
        # every failed attempt.  Exhausted retries are still hard failures.
        for attempt in range(1, attempts + 1):
            try:
                with urllib.request.urlopen(url, timeout=timeout) as resp:
                    result = (resp.status, resp.headers.get("Content-Type", ""), resp.read())
                if attempt > 1:
                    self.http_timeout_recoveries += 1
                return result
            except Exception as exc:
                reason = getattr(exc, "reason", exc)
                is_timeout = isinstance(exc, (TimeoutError, socket.timeout)) or isinstance(reason, (TimeoutError, socket.timeout)) or "timed out" in str(exc).lower() or "timed out" in str(reason).lower()
                if not is_timeout or attempt >= attempts:
                    raise
                self.http_timeout_events.append({"url": url, "attempt": attempt, "wall_s": round(time.monotonic() - self.wall_start, 3), "error": "%s: %s" % (type(exc).__name__, exc)})
                time.sleep(0.2 * attempt)

    def http_check(self, root_url: str, want_status: bool = False):
        try:
            status, ctype, body = self._get(root_url + "/")
            if status != 200 or not ctype.lower().startswith("text/html") or not body:
                self.http_failures.append("GET / bad status/content: %s %r len=%d" % (status, ctype, len(body)))
            else:
                self.dashboard_ok += 1
                self.http_get_root_ok += 1
                self.http_max_body = max(self.http_max_body, len(body))
        except Exception as exc:
            self.http_failures.append("GET / exception: %s: %s" % (type(exc).__name__, exc))
        if want_status:
            try:
                status, ctype, body = self._get(root_url + "/api/status")
                doc = json.loads(body.decode("utf-8"))
                if status != 200 or not ctype.lower().startswith("application/json"):
                    self.http_failures.append("GET /api/status bad status/content: %s %r" % (status, ctype))
                elif doc.get("source", {}).get("label") != LABEL or doc.get("state") != LABEL or not doc.get("source", {}).get("simulated"):
                    self.http_failures.append("dashboard did not label SIMULATED: state=%r source=%r" % (doc.get("state"), doc.get("source")))
                else:
                    self.status_ok += 1
                    tele = doc.get("telemetry") or {}
                    if "regulator" in tele and tele.get("regulator_chunks"):
                        self.regulator_models_checked += 1
                        ok = tele.get("regulator") == REGULATOR_EXPECTED_TEXT.strip()
                        tele2 = doc.get("telemetry", {})
                        if ok and tele2.get("regulator_incomplete") not in (True, "true", "True", 1):
                            self.regulator_matches += 1
            except Exception as exc:
                self.http_failures.append("GET /api/status exception: %s: %s" % (type(exc).__name__, exc))

    def run(self) -> int:
        args = self.args
        if args.smoke:
            args.wall_seconds = 30.0
            args.session_durations = "12,8"
            args.stall_first = 3.0
            args.stall_every = 10.0
        durations = [float(x) for x in str(args.session_durations).split(",") if x.strip()]
        self.sim.start()
        tmp = tempfile.TemporaryDirectory(prefix="begonia_e2e_SIMULATED_")
        run_root = Path(tmp.name) / "SIMULATED_collector_run"
        httpd = None
        http_thread = None
        ctx = None
        try:
            ctx_args = _argparse.Namespace(no_usb_events=True, no_keepalive=False,
                                          ping_interval=args.ping_interval, pong_timeout=args.pong_timeout)
            ctx = collector.RunContext(run_root, "collect-live", ctx_args)
            httpd = dashboard_server.create_server(run_root, port=0, simulation=True, poll_ms=500,
                                                   replay=False, stale_after_s=args.stale_after)
            http_port = httpd.server_address[1]
            root_url = "http://127.0.0.1:%d" % http_port
            http_thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05}, name="dashboard-http", daemon=True)
            http_thread.start()
            self.wall_start = time.monotonic()
            deadline = self.wall_start + args.wall_seconds
            stalls_done = 0
            next_stall = self.wall_start + args.stall_first
            active_stall_start = None
            sess_idx = 0
            last_http = 0.0
            last_status = 0.0
            last_probe = 0.0
            sock = None
            writer = None
            ka = None
            q = None
            session_start = 0.0
            session_limit = durations[0] if durations else args.wall_seconds
            planned_drop_rtc = False
            current_stall_seen_stale = False
            print("[SIMULATED] offline E2E start utc=%s wall_seconds=%.1f device=tcp://127.0.0.1:%d collector=REAL SessionWriter dashboard=REAL HTTP %s" % (
                datetime.now(timezone.utc).isoformat(), args.wall_seconds, self.sim.port, root_url), flush=True)

            while True:
                now = time.monotonic()
                if now >= deadline:
                    break
                # --- deliberate SIMULATED silence + host publish pause windows ---
                if active_stall_start is None and now >= next_stall and now + 0.5 < deadline:
                    active_stall_start = now
                    current_stall_seen_stale = False
                    self.expected_stale_episodes += 1
                    self.sim.set_suppress_all(True)
                    self.sim.set_armed(False)
                    next_stall += args.stall_every
                if active_stall_start is not None:
                    in_stall = (now - active_stall_start) < args.stall_seconds
                    if not in_stall:
                        active_stall_start = None
                        stalls_done += 1
                        self.sim.set_suppress_all(False)
                        self.sim.set_armed(True)
                        if ctx is not None:
                            ctx.publish_status(force=True)
                else:
                    in_stall = False
                # --- periodic HTTP dashboard checks (still served during stalls) ---
                if now - last_http >= args.http_interval:
                    last_http = now
                    self.http_check(root_url, want_status=(now - last_status >= args.status_interval))
                    if now - last_status >= args.status_interval:
                        last_status = now
                # --- state-machine probe with simulation=False on the SAME files ---
                if ctx is not None and now - last_probe >= args.probe_interval and time.monotonic() > self.wall_start + 0.25:
                    last_probe = now
                    try:
                        model = dashboard_server.collect_telemetry(run_root, simulation=False, replay=False,
                                                                   poll_ms=500, stale_after_s=args.stale_after)
                        st = model.get("state")
                        if not self.states_seen or self.states_seen[-1] != st:
                            self.states_seen.append(st)
                        if in_stall and st == "STALE":
                            self.stale_observations += 1
                            if not current_stall_seen_stale:
                                current_stall_seen_stale = True
                                self.stale_episodes += 1
                    except Exception:
                        self.probe_errors.append(traceback.format_exc())
                # --- connect / handshake a fresh simulated device session ---
                if sock is None:
                    sess_idx = len(self.sessions)
                    writer = ctx.new_session("TCP-SIMULATED", 115200)
                    ka = None
                    q = None
                    sock = socket.create_connection(("127.0.0.1", self.sim.port), timeout=2.0)
                    sock.settimeout(0.5)
                    self.sim.set_armed(False)
                    if not in_stall:
                        if len(self.sessions) == (0 if args.smoke else 1):
                            self.sim.drop_next_command("RTC")
                            planned_drop_rtc = True
                        challenge = b"HELLO\n"
                        try:
                            sock.sendall(challenge)
                            writer.record_tx("HELLO")
                        except OSError as exc:
                            self.harness_errors.append("HELLO challenge send failed: %r" % exc)
                        handshake_deadline = time.monotonic() + 3.0
                        while not writer.accepted and time.monotonic() < handshake_deadline:
                            r, _, _ = select.select([sock], [], [], 0.05)
                            if r:
                                data = sock.recv(65536)
                                if not data:
                                    raise ConnectionError("device closed during handshake")
                                writer.feed(data)
                        if not writer.accepted:
                            raise RuntimeError("simulated HELLO was not accepted by real collector")
                        ka = collector.KeepalivePolicy(interval=args.ping_interval, pong_timeout=args.pong_timeout)
                        ka.start(time.monotonic())
                        writer.keepalive = ka
                        plan = collector.build_command_plan(commands=",".join(sorted(collector.COMMAND_RESPONSES)), protocol="3")
                        q = writer.arm_command_queue(plan, timeout=args.command_timeout)
                        self.sim.set_armed(True)
                        session_start = time.monotonic()
                        if len(self.sessions) > 0:
                            self.reconnects += 1
                        print("[SIMULATED] session %d connected at wall=%.3fs (reconnects=%d)" % (writer.session_no, time.monotonic() - self.wall_start, self.reconnects), flush=True)
                    else:
                        # connect during silent window: keep socket open, handshake next iteration after window
                        pass
                # --- pump real collector keepalive + command queue over the TCP socket ---
                if sock is not None and writer is not None and writer.accepted:
                    now = time.monotonic()
                    if ka is not None:
                        if ka.expire_pong(now):
                            writer.note_keepalive("pong_timeout", ping_index=ka.pings_sent, timeouts_total=ka.pong_timeouts,
                                                  pong_timeout_s=ka.pong_timeout)
                        if ka.take_ping(now):
                            try:
                                sock.sendall(b"PING\n")
                                writer.record_tx("PING")
                                writer.note_keepalive("ping_sent", ping_index=ka.pings_sent, interval_s=ka.interval,
                                                      pong_timeout_s=ka.pong_timeout)
                            except OSError as exc:
                                self.harness_errors.append("keepalive PING write failed: %r" % exc)
                    if q is not None:
                        item = q.next_send(now)
                        if item is not None:
                            try:
                                sock.sendall((item["command"] + "\n").encode("ascii"))
                                writer.record_tx(item["command"])
                                q.mark_sent(item, now)
                            except OSError as exc:
                                self.harness_errors.append("command %s write failed: %r" % (item["command"], exc))
                        expired = q.expire(time.monotonic())
                        if expired:
                            print("[SIMULATED] command timeout(s) at wall=%.3fs: %s" % (time.monotonic() - self.wall_start, ",".join(it["command"] for it in expired)), flush=True)
                # --- receive device bytes through real TCP into REAL SessionWriter ---
                if sock is not None:
                    try:
                        r, _, _ = select.select([sock], [], [], 0.02)
                        if r:
                            data = sock.recv(262144)
                            if data:
                                if writer is not None:
                                    writer.feed(data)
                            else:
                                # Remote EOF: finalize as a disconnected session.
                                if writer is not None and writer.accepted:
                                    summary = writer.finalize("usb_disconnect")
                                    if summary:
                                        self.sessions.append(summary)
                                        ctx.add_session(summary)
                                    ctx.publish_status(force=True)
                                try: sock.close()
                                except OSError: pass
                                sock = None
                    except (BlockingIOError, socket.timeout):
                        pass
                    except OSError as exc:
                        self.harness_errors.append("socket read failed: %r" % exc)
                        try: sock.close()
                        except OSError: pass
                        sock = None
                # --- planned host-side TCP drop + reconnect ---
                if sock is not None and writer is not None and writer.accepted and not in_stall:
                    due = (time.monotonic() - session_start) >= session_limit
                    if due and time.monotonic() + 0.1 < deadline:
                        try: sock.close()
                        except OSError: pass
                        sock = None
                        summary = writer.finalize("usb_disconnect")
                        if summary:
                            self.sessions.append(summary)
                            ctx.add_session(summary)
                            print("[SIMULATED] session %d finalized at wall=%.3fs frames=%s crc=%s pong_timeouts=%s close=%s" % (
                                summary.get("session"), time.monotonic() - self.wall_start, summary.get("frames_received"),
                                summary.get("crc_errors"), (summary.get("keepalive") or {}).get("pong_timeouts"), summary.get("close_reason")), flush=True)
                        ctx.publish_status(force=True)
                        n_closed = len(self.sessions)
                        if n_closed < len(durations):
                            session_limit = durations[n_closed]
                        else:
                            session_limit = max(0.1, deadline - time.monotonic())
                # --- real collector heartbeat publication (paused while stalled) ---
                if not in_stall:
                    try:
                        ctx.publish_status()
                    except Exception:
                        self.harness_errors.append("publish_status: " + traceback.format_exc())
            # ---------------- end of wall-clock window ----------------
            wall = time.monotonic() - self.wall_start
            self.sim.set_suppress_all(False)
            if sock is not None:
                try: sock.close()
                except OSError: pass
            if writer is not None and writer.accepted and getattr(writer, "final_summary", None) is None:
                summary = writer.finalize("duration_reached")
                if summary:
                    self.sessions.append(summary)
                    ctx.add_session(summary)
            if ctx is not None:
                ctx.publish_status(force=True)
            wall_before_finish = time.monotonic() - self.wall_start
            exit_code = ctx.finish("duration_reached", 0) if ctx is not None else 1
            if httpd is not None:
                # final dashboard reads: both routes must work on finalized evidence
                for _ in range(3):
                    self.http_check(root_url, want_status=True)
                    time.sleep(0.05)
            self.wall_seconds = time.monotonic() - self.wall_start
            self.wall_before_finish = wall_before_finish
            self.final_metrics = self._collect_metrics(run_root, http_port, exit_code)
            tmp.cleanup()
            return 0 if self.final_metrics.get("ok") else 2
        except Exception:
            self.harness_errors.append(traceback.format_exc())
            try:
                self.wall_seconds = time.monotonic() - self.wall_start if self.wall_start else 0.0
            except Exception:
                self.wall_seconds = 0.0
            self.final_metrics = {"ok": False, "exceptions": list(self.harness_errors) + list(self.sim.errors)}
            return 3
        finally:
            self.sim.stop()
            if httpd is not None:
                try:
                    httpd.shutdown()
                    httpd.server_close()
                except Exception:
                    pass
            try:
                tmp.cleanup()
            except Exception:
                pass

    def _collect_metrics(self, run_root: Path, http_port: int, exit_code: int) -> dict:
        sim = self.sim.snapshot()
        sessions = self.sessions
        def sumfield(key):
            return sum(int(s.get(key) or 0) for s in sessions)
        crc_detected = sumfield("crc_errors")
        bad_frames = sumfield("bad_frames")
        keep_keys = ("pings_sent", "pongs_ok", "pongs_late", "pongs_received", "pong_timeouts", "unsolicited_pongs", "ping_write_failures")
        keep = {k: sum(int((s.get("keepalive") or {}).get(k) or 0) for s in sessions) for k in keep_keys}
        rtts = [s["keepalive"]["last_rtt_ms"] for s in sessions if isinstance((s.get("keepalive") or {}).get("last_rtt_ms"), (int, float))]
        per_command = {}
        results = {}
        timeouts = []
        for s in sessions:
            for it in ((s.get("commands") or {}).get("commands") or []):
                cmd = it["command"]
                per_command.setdefault(cmd, {"sent": 0, "response": 0, "timeout": 0})
                if it.get("sent"):
                    per_command[cmd]["sent"] += 1
                r = it.get("result")
                results[r] = results.get(r, 0) + 1
                if r in per_command[cmd]:
                    per_command[cmd][r] += 1
                if r == "timeout":
                    timeouts.append({"session": s.get("session"), "command": cmd, "elapsed_ms": it.get("elapsed_ms")})
        missing_commands = [c for c in sorted(collector.COMMAND_RESPONSES) if per_command.get(c, {}).get("response", 0) < 1]
        manifest_path = run_root / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
        exceptions = list(self.harness_errors) + list(sim.get("errors") or []) + list(self.http_failures) + list(self.probe_errors)
        expected_stalls = self.expected_stale_episodes
        ok_checks = {
            "wall_clock_at_least_requested": getattr(self, "wall_seconds", 0.0) >= self.args.wall_seconds,
            "real_manifest_written": bool(manifest) and manifest.get("exit_code") == 0,
            "sessions_finalized": len(sessions) == len([x for x in str(self.args.session_durations).split(",") if x.strip()]) + 1,
            "all_command_classes_answered": not missing_commands,
            "crc_injected_equals_detected": sim["crc_errors_injected"] == crc_detected and crc_detected > 0,
            "missing_fields_injected_nonzero": sim["missing_fields_frames_injected"] > 0,
            "reconnects_observed": self.reconnects >= 2,
            "pong_timeouts_observed": keep["pong_timeouts"] > 0,
            "stale_expirations_observed": self.stale_episodes >= max(1, expected_stalls),
            "dashboard_root_all_ok": self.dashboard_ok > 0 and not self.http_failures,
            "dashboard_labelled_simulated": self.status_ok > 0 and not any("label" in f for f in self.http_failures),
            "regulator_chunks_reassembled": self.regulator_matches > 0 and self.regulator_models_checked > 0,
            "no_exceptions": not exceptions,
        }
        return {
            "ok": all(ok_checks.values()),
            "checks": ok_checks,
            "wall_clock_s": round(getattr(self, "wall_seconds", 0.0), 3),
            "wall_before_finish_s": round(getattr(self, "wall_before_finish", 0.0), 3),
            "label": LABEL,
            "simulated": True,
            "note": "SIMULATED offline replay: loopback TCP simulated initramfs device -> REAL collector library -> REAL dashboard HTTP. No hardware evidence.",
            "frames_sent_by_device_total": sim["frames_sent_total"],
            "valid_frames_sent_by_device": sim["valid_frames_sent"],
            "corrupt_frames_sent_by_device": sim["corrupt_frames_sent"],
            "frames_received_by_collector": sumfield("frames_received"),
            "valid_v3_frames_received_by_collector": sumfield("v3_frames"),
            "frames_sent_by_host": sumfield("frames_sent"),
            "rx_bytes_collector": sumfield("rx_bytes"),
            "tx_bytes_collector": sumfield("tx_bytes"),
            "dropped_frames": sumfield("dropped_frames"),
            "crc_errors_injected": sim["crc_errors_injected"],
            "crc_errors_detected": crc_detected,
            "bad_frames_detected": bad_frames,
            "missing_fields_frames_injected": sim["missing_fields_frames_injected"],
            "reconnects": self.reconnects,
            "sessions": len(sessions),
            "session_ports": [s.get("port") for s in sessions],
            "keepalive": keep,
            "keepalive_config": {"interval_s": self.args.ping_interval, "pong_timeout_s": self.args.pong_timeout},
            "command_timeouts": timeouts,
            "stale_data_expirations": self.stale_episodes,
            "stale_observations": self.stale_observations,
            "stall_windows_expected": expected_stalls,
            "state_machine_states_seen": self.states_seen,
            "probe_mode": "REAL server.collect_telemetry(simulation=False) on same SIMULATED files; HTTP dashboard served with simulation=True so every payload is labelled SIMULATED",
            "max_frame_bytes": sim["max_frame_bytes"],
            "max_host_command_bytes": max([len((c + "\n").encode()) for c in collector.COMMAND_RESPONSES] + [6]),
            "http": {"root_ok_requests": self.dashboard_ok, "api_status_ok_requests": self.status_ok,
                     "failures": self.http_failures[:20], "max_root_body_bytes": self.http_max_body,
                     "port": http_port, "dashboard_state": LABEL,
                     "transient_timeout_events": self.http_timeout_events[:50],
                     "transient_timeout_event_count": len(self.http_timeout_events),
                     "calls_recovered_after_retry": self.http_timeout_recoveries,
                     "retry_policy": {"attempts": 3, "timeout_s": 5.0, "only_timeout_errors_retried": True}},
            "regulator": {"source_chars": len(REGULATOR_TEXT), "expected_chunks": REGULATOR_EXPECTED_CHUNKS,
                          "transmitted_chars": REGULATOR_TX_CHARS, "bounded_truncated": len(REGULATOR_TEXT) > REGULATOR_TX_CHARS,
                          "chunk_chars": REGULATOR_CHUNK_CHARS, "max_chunks_in_init_encoder": REGULATOR_MAX_CHUNKS,
                          "models_checked": self.regulator_models_checked, "models_matching_reassembled_text": self.regulator_matches},
            "commands": {c: per_command.get(c, {"sent": 0, "response": 0, "timeout": 0}) for c in sorted(collector.COMMAND_RESPONSES)},
            "missing_commands": missing_commands,
            "command_result_counts": results,
            "manifest": {"path": "manifest.json (temporary run root, SIMULATED)", "exit_code": manifest.get("exit_code"), "exit_reason": manifest.get("exit_reason"),
                         "schema": manifest.get("schema"), "tool": manifest.get("tool"), "version": manifest.get("version"),
                         "totals": manifest.get("totals")},
            "exceptions": exceptions[:20],
            "harness_errors": self.harness_errors[:20],
            "sim_device_errors": sim.get("errors") or [],
            "probe_errors": self.probe_errors[:5],
        }


def _markdown(metrics: dict) -> str:
    ka = metrics.get("keepalive", {})
    lines = [
        "# P1 item 8 - 900 s offline USB diagnostics E2E (SIMULATED, not hardware evidence)",
        "",
        "Harness: `tools/usb_diag_web/tests/e2e_offline.py`. A **SIMULATED** initramfs-compatible device was served over real loopback TCP with the same B3 envelope encoder as `init.c` (CRC32, base64, per-frame sequence). The host side used the REAL `usb_diag_collector` RunContext/SessionWriter/CommandQueue/KeepalivePolicy; the REAL `tools/usb_diag_web/server.py` HTTP server served the resulting files over real loopback HTTP.",
        "",
        "**Wall-clock duration printed by the harness itself: %.3f s** (requested >= %.1f s; before finalization/flush: %.3f s)." % (metrics.get("wall_clock_s", 0.0), metrics.get("requested_wall_s", 900.0), metrics.get("wall_before_finish_s", 0.0)),
        "",
        "Result: **%s**." % ("PASS" if metrics.get("ok") else "FAIL"),
        "",
        "| Metric | Value |",
        "|---|---:|",
        "| Simulated device frames sent (valid + corrupt) | %s |" % metrics.get("frames_sent_by_device_total"),
        "| Valid device frames / corrupt frames | %s / %s |" % (metrics.get("valid_frames_sent_by_device"), metrics.get("corrupt_frames_sent_by_device")),
        "| Collector frames received (sum of finalized sessions) | %s |" % metrics.get("frames_received_by_collector"),
        "| Host commands sent to device (HELLO/PING/queued) | %s |" % metrics.get("frames_sent_by_host"),
        "| CRC errors injected / detected | %s / %s (bad_frames=%s) |" % (metrics.get("crc_errors_injected"), metrics.get("crc_errors_detected"), metrics.get("bad_frames_detected")),
        "| Missing-field HEARTBEAT frames injected | %s |" % metrics.get("missing_fields_frames_injected"),
        "| Sessions finalized / reconnects | %s / %s |" % (metrics.get("sessions"), metrics.get("reconnects")),
        "| Keepalive PINGs sent / PONGs ok / pong timeouts | %s / %s / %s |" % (ka.get("pings_sent"), ka.get("pongs_ok"), ka.get("pong_timeouts")),
        "| Command timeouts (deliberately suppressed RTC; session/elapsed in JSON) | %s |" % len(metrics.get("command_timeouts") or []),
        "| Stale-data expirations (LIVE->STALE episodes in state-machine probe) | %s (expected stall windows %s) |" % (metrics.get("stale_data_expirations"), metrics.get("stall_windows_expected")),
        "| Max device frame bytes on wire | %s |" % metrics.get("max_frame_bytes"),
        "| HTTP GET / served OK / failures | %s / %s |" % ((metrics.get("http") or {}).get("root_ok_requests"), len((metrics.get("http") or {}).get("failures") or [])),
        "| HTTP /api/status labelled SIMULATED OK | %s |" % (metrics.get("http") or {}).get("api_status_ok_requests"),
        "| HTTP transient timeout attempts / calls recovered by retry / exhausted failures | %s / %s / %s |" % ((metrics.get("http") or {}).get("transient_timeout_event_count"), (metrics.get("http") or {}).get("calls_recovered_after_retry"), len((metrics.get("http") or {}).get("failures") or [])),
        "| REGULATOR chunk models matching reassembled text | %s / %s |" % ((metrics.get("regulator") or {}).get("models_matching_reassembled_text"), (metrics.get("regulator") or {}).get("models_checked")),
        "",
        "## Coverage notes",
        "",
        "- Command plan: all %d names accepted by the collector whitelist (%s); per-command sent/response/timeout counts are in `e2e_900s.json`." % (len(metrics.get("commands") or {}), ", ".join(sorted(metrics.get("commands") or {}))),
        "- Missing command classes: %s." % (", ".join(metrics.get("missing_commands") or []) or "none"),
        "- Device initramfs command table also contains `ANDROID`, which is deliberately not accepted by collector 1.3.0's read-only whitelist; not sent. No kernel `POWER` or `WDT` diagnostic command exists in init.c (watchdog is the `WATCHDOG` class; power actions only appear in events).",
        "- REGULATOR fixture is %d chars, exceeding one init.c text frame: the initramfs encoder emits bounded chunks of <= %d chars (%d chunks here) with 0-based `chunk=`, `chunks=`, `total_chars=`, `truncated=`; each chunk is its own B3 envelope. server.py reassembles ordered chunks and exposes `telemetry.regulator`, `regulator_chunks`, `regulator_chars`, `regulator_truncated`, `regulator_incomplete`." % ((metrics.get("regulator") or {}).get("source_chars", 0), REGULATOR_CHUNK_CHARS, (metrics.get("regulator") or {}).get("expected_chunks", 0)),
        "- CRC injection flips the CRC field of a real B3 envelope while keeping the valid frame (same sequence) immediately after; collector emits BAD_FRAME and increments crc_errors/bad_frames, which are read back from finalized session summaries.",
        "- Device silence windows suppress ALL device output and pause the real RunContext heartbeat; this exercises both KeepalivePolicy pong timeouts and STALE classification. The HTTP dashboard is intentionally started with `simulation=True`, so every served model carries `state=SIMULATED`, `source.label=SIMULATED`, `source.simulated=true`. State-machine transitions are probed with `server.collect_telemetry(simulation=False, stale_after_s=%.1f)` on the same files without altering the labelled HTTP payloads." % 3.0,
        "- All data here is SIMULATED; no USB/ADB/serial/boot/kernel build was used. Collector manifest/log/raw evidence lived only in a temporary directory (removed after verification).",
        "- HTTP timeouts: each GET uses a 5 s timeout with at most 3 attempts; only timeout errors are retried (200 ms / 400 ms backoff). Failed attempts remain in `http.transient_timeout_events` with their wall-clock offsets even when a later attempt recovers; only exhausted retries populate `http.failures` and fail the run.",
        "",
        "Checks:",
        "",
    ]
    for k, v in (metrics.get("checks") or {}).items():
        lines.append("- `%s`: %s" % (k, v))
    if metrics.get("exceptions"):
        lines += ["", "Exceptions (first 5):", "```"] + [str(x)[:1200] for x in metrics["exceptions"][:5]] + ["```"]
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description="SIMULATED offline E2E for begonia USB diag stack")
    ap.add_argument("--wall-seconds", type=float, default=900.0)
    ap.add_argument("--session-durations", default="130,95,170,120,160,110")
    ap.add_argument("--stall-first", type=float, default=25.0)
    ap.add_argument("--stall-every", type=float, default=60.0)
    ap.add_argument("--stall-seconds", type=float, default=4.2)
    ap.add_argument("--stale-after", type=float, default=3.0)
    ap.add_argument("--ping-interval", type=float, default=4.0)
    ap.add_argument("--pong-timeout", type=float, default=2.0)
    ap.add_argument("--command-timeout", type=float, default=1.0)
    ap.add_argument("--http-interval", type=float, default=0.5)
    ap.add_argument("--status-interval", type=float, default=1.0)
    ap.add_argument("--probe-interval", type=float, default=0.25)
    ap.add_argument("--report-json", default="")
    ap.add_argument("--summary-md", default="")
    ap.add_argument("--smoke", action="store_true", help="30 s smoke profile (not the 900 s acceptance run)")
    args = ap.parse_args()
    h = Harness(args)
    rc = h.run()
    metrics = h.final_metrics
    metrics["requested_wall_s"] = args.wall_seconds
    metrics["generated_utc"] = datetime.now(timezone.utc).isoformat()
    metrics["harness"] = "tools/usb_diag_web/tests/e2e_offline.py"
    metrics["smoke"] = bool(args.smoke)
    if args.report_json:
        p = Path(args.report_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(metrics, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if args.summary_md:
        p = Path(args.summary_md)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(_markdown(metrics), encoding="utf-8")
    print("[SIMULATED] wall_clock_duration_s=%.3f measured_by_harness ok=%s report=%s" % (metrics.get("wall_clock_s", 0.0), metrics.get("ok"), args.report_json or "-"), flush=True)
    if not metrics.get("ok"):
        failed = [k for k, v in (metrics.get("checks") or {}).items() if not v]
        print("[SIMULATED] failed_checks=%s exceptions=%s" % (",".join(failed) or "-", metrics.get("exceptions") or []), flush=True)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
