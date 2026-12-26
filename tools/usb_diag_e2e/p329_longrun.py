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
COLLECTOR_TEST = REPO / "tools/usb_diag_collector/tests/test_p329_detail.py"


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


TOUCH_STAGE_NAMES = (
    "CONFIG_COMPILED", "DRIVER_REGISTERED", "SPI_PROVIDER", "SPI_OWNERSHIP",
    "PROBE_ENTERED", "DT_CONFIG", "PINCTRL", "RESET_GPIO", "IRQ_RESOURCE",
    "REGULATORS", "SPI_SETUP", "RESET_ASSERTED", "CHIP_ID_GATED",
    "INPUT_REGISTERED", "IRQ_REQUESTED", "WORKQUEUE_SYSFS", "FIRMWARE_SRAM",
    "INPUT_EVENTS",
)
TOUCH_LADDER_NAMES = (
    "DT_NODE", "SPI_CONTROLLER", "SPI_CHILD", "DRIVER_MATCH", "PROBE", "PINCTRL",
    "REGULATORS", "RESET", "SPI_TRANSFER", "TRIM_ID_READ", "CHIP_MATCH",
    "FW_SELECT", "FW_REQUEST", "FW_READY", "IRQ", "INPUT", "FIRST_TOUCH",
    "FIRST_COORD",
)


def touch_proc_fixture(outcome="real_touch"):
    """Synthetic text in the production btd_show() grammar, not a device sample.

    The label/value lines follow begonia_touch_diag.c.  Values and outcomes
    are intentionally supplied by this test harness for three cases: a normal
    touch report, an all-FF/invalid-ID probe, and an unbound driver.
    """
    healthy = outcome == "real_touch"
    all_ff = outcome == "all_ff"
    if healthy:
        rows = [
            "driver: novatek_nt36672c", "driver_bound: yes (rc=0)",
            "input_registered: yes", "handler: registered (rc=0) connected=yes",
            "firmware: loaded (novatek_nt36672c.bin rc=0)",
            "board: reset_gpio=2 claimed=yes irq_gpio=1 claimed=yes",
            "power: pinctrl_active=selected pinctrl_suspend=available vddi=present avdd=present",
            "chip_id: 36672C000003 valid=yes attempts=2 rc=0",
            "id_gate: result=pass valid=yes attempts=2 rc=0",
            "touch: DOWN points=1 events=17 down=1 up=0", "position: x=412 y=908",
            "trail: 412,908", "diagnostic: initialized=yes at_ns=1000",
            "driver_registration: registered=yes rc=0",
            "ownership: bus=5 chipselect=0 claims=1 rc=0",
            "transport: transfers=17 retries=0 mock=no",
            "probe: state=ready active=no attempts=1 rc=0 started_ns=900 finished_ns=1000 deferred=0",
            "pipeline_error: count=0 first=none last=none",
        ]
        stage_defaults = [("OK", 0, 0, 0, 0)] * 18
        ladder_defaults = [("PASS", 0, "done")] * 18
        tail = [
            "ladder_clock: source=ktime_get_boottime_ns initialized_ns=900 valid=yes",
            "spi: valid=yes controller_bus=5 chip_select=0 mode=0x0 max_frequency=5000000 bits_per_word=8 node=spi5@0 compatible=xiaomi,spi-for-tp controller_node=spi5@11019000 controller_compatible=mediatek,mt6765-spi",
            "pinctrl: devm_acquired=yes active_state=pmx_ts_active:selected suspend_state=pmx_ts_suspend:available",
            "regulators: vddi=present enabled=yes uV=1800000 rc=0 avdd=present enabled=yes uV=3000000 rc=0",
            "reset_gpio: gpio=2 claimed=yes polarity=active_low driver=low_assert_high_release",
            "irq: number=45 trigger=level-high(0x8) requested=yes enabled=yes",
            "chip: raw=36672C000003 valid=yes trim_entry=3 id_gate=pass attempts=2 rc=0",
            "firmware_select: name=novatek_nt36672c.bin reason=selected cfg_index=0 configs=2",
            "firmware_request: name=novatek_nt36672c.bin tried=yes loaded=yes rc=0 search=/vendor/firmware,/lib/firmware",
            "events: frames=17 touches=8 errors=0 crc_errors=0 short_reads=0 timeouts=0 transfers=17",
            "last_frame: len=64 hex=aa55 decode_ok=yes",
            "last_coords: x=412 y=908 points=1",
            "crc_note: point frames carry no CRC field; crc_errors counts only explicit frame CRC rejections (none produced)",
        ]
    elif all_ff:
        rows = [
            "driver: novatek_nt36672c", "driver_bound: yes (rc=0)",
            "input_registered: no", "handler: registered (rc=0) connected=no",
            "firmware: not requested yet",
            "board: reset_gpio=2 claimed=yes irq_gpio=1 claimed=yes",
            "power: pinctrl_active=selected pinctrl_suspend=available vddi=present avdd=present",
            "chip_id: FFFFFFFFFFFF valid=no attempts=3 rc=-19",
            "id_gate: result=bad_id valid=no attempts=3 rc=-19",
            "touch: UP points=0 events=0 down=0 up=0", "position: none", "trail:",
            "diagnostic: initialized=yes at_ns=1200",
            "driver_registration: registered=yes rc=0",
            "ownership: bus=5 chipselect=0 claims=1 rc=0",
            "transport: transfers=3 retries=0 mock=no",
            "probe: state=failed active=no attempts=1 rc=-19 started_ns=900 finished_ns=1300 deferred=0",
            "pipeline_error: count=1 first_stage=T09 first_rc=-19 first_ns=1300 last_stage=T09 last_rc=-19 last_ns=1300",
        ]
        stage_defaults = [("OK", 0, 0, 0, 0)] * 9
        stage_defaults += [("FAIL", -19, 1, -19, -19)]
        stage_defaults += [("SKIP", -125, 0, 0, 0)] * 8
        ladder_defaults = [("PASS", 0, "done")] * 9
        ladder_defaults += [("FAIL", -19, "invalid_chip_id")]
        ladder_defaults += [("SKIP", -95, "dependency_failed")] * 8
        tail = [
            "ladder_clock: source=ktime_get_boottime_ns initialized_ns=1000 valid=yes",
            "spi: valid=yes controller_bus=5 chip_select=0 mode=0x0 max_frequency=5000000 bits_per_word=8 node=spi5@0 compatible=xiaomi,spi-for-tp controller_node=spi5@11019000 controller_compatible=mediatek,mt6765-spi",
            "pinctrl: devm_acquired=yes active_state=pmx_ts_active:selected suspend_state=pmx_ts_suspend:available",
            "regulators: vddi=present enabled=yes uV=1800000 rc=0 avdd=present enabled=yes uV=3000000 rc=0",
            "reset_gpio: gpio=2 claimed=yes polarity=active_low driver=low_assert_high_release",
            "irq: number=0 trigger=other(0x0) requested=no enabled=no",
            "chip: raw=FFFFFFFFFFFF valid=no trim_entry=-1 id_gate=bad_id attempts=3 rc=-24",
            "firmware_select: name=none reason=not_selected cfg_index=-1 configs=2",
            "firmware_request: name=none tried=no loaded=no rc=-24 search=/vendor/firmware,/lib/firmware",
            "events: frames=0 touches=0 errors=0 crc_errors=0 short_reads=0 timeouts=0 transfers=3",
            "last_frame: none", "last_coords: none (last_points=0)",
            "crc_note: point frames carry no CRC field; crc_errors counts only explicit frame CRC rejections (none produced)",
        ]
    else:
        assert outcome == "unbound"
        rows = [
            "driver: none", "driver_bound: no (rc=-19)", "input_registered: no",
            "handler: registered (rc=0) connected=no", "firmware: not requested yet",
            "board: reset_gpio=unset claimed=no irq_gpio=unset claimed=no",
            "power: pinctrl_active=not_selected pinctrl_suspend=absent vddi=absent avdd=absent",
            "chip_id: not_read", "id_gate: result=not_attempted valid=no attempts=0 rc=0",
            "touch: UP points=0 events=0 down=0 up=0", "position: none", "trail:",
            "diagnostic: initialized=no at_ns=0",
            "driver_registration: registered=yes rc=0",
            "ownership: bus=0 chipselect=0 claims=0 rc=-19",
            "transport: transfers=0 retries=0 mock=no",
            "probe: state=not_started active=no attempts=0 rc=0 started_ns=0 finished_ns=0 deferred=0",
            "pipeline_error: count=0 first=none last=none",
        ]
        stage_defaults = [("NOT_RUN", 0, 0, 0, 0)] * 18
        ladder_defaults = [("UNKNOWN", -19, "unbound")] * 18
        tail = [
            "ladder_clock: source=ktime_get_boottime_ns initialized_ns=0 valid=no",
            "spi: valid=no controller_bus=0 chip_select=0 mode=0x0 max_frequency=0 bits_per_word=8 node=unset@unset compatible=unset controller_node=unset@unset controller_compatible=unset",
            "pinctrl: devm_acquired=no active_state=pmx_ts_active:not_selected suspend_state=pmx_ts_suspend:unavailable",
            "regulators: vddi=absent enabled=no uV=0 rc=-19 avdd=absent enabled=no uV=0 rc=-19",
            "irq: number=0 trigger=other(0x0) requested=no enabled=no",
            "events: frames=0 touches=0 errors=0 crc_errors=0 short_reads=0 timeouts=0 transfers=0",
            "last_frame: none", "last_coords: none (last_points=0)",
            "crc_note: point frames carry no CRC field; crc_errors counts only explicit frame CRC rejections (none produced)",
        ]
    for i, (name, (state, rc, errors, first, last)) in enumerate(zip(TOUCH_STAGE_NAMES, stage_defaults)):
        rows.append("stage T%02d: %s state=%s rc=%d attempts=%d deferred=%d errors=%d first_error=%d last_error=%d at_ns=%d first_error_ns=0 last_error_ns=0 detail=%s" %
                    (i, name, state, rc, 1 if healthy or all_ff else 0, 0, errors, first, last, 1000 + i, "done" if not errors else "failed"))
    rows.append("ladder: task T00..T17 status=PASS|FAIL|SKIP|RUNNING|UNKNOWN timestamps=ktime_get_boottime_ns")
    for i, (name, (status, err, reason)) in enumerate(zip(TOUCH_LADDER_NAMES, ladder_defaults)):
        rows.append("ladder T%02d: %s status=%s errno=%d at_ns=%d first_ns=%d reason=%s" %
                    (i, name, status, err, 1000 + i, 900 + i, reason))
    rows.extend(tail)
    return ("\n".join(rows) + "\n").encode("ascii")


def battery_proc_fixture():
    """Full btd-equivalent battery_diag shape with explicitly synthetic values."""
    return (
        "driver=begonia_battery version=3 calibration=not_calibrated clock=ktime_monotonic ns_timestamp_ms=MONOTONIC_MILLISECONDS\n"
        "reason=no_proven_ocv_temperature_compensation_or_production_CAR_seed\n"
        "raw_adc0_word=0x0001 raw_adc0=0x001 adc_rdy=1 adc_ms=123100 voltage_mv=3975 voltage_quality=nominal_conversion\n"
        "raw_adc3_word=0x021d raw_adc3=0x21d bat_temp_rdy=1 temp_ms=123100 temp_tenths_nominal=280 temp_quality=not_calibrated_vbif28_nominal_2800mV_24000ohm\n"
        "raw_cur_con0=0x00f1 raw_cur_signed=241 cur_ms=123100 current_uA=-250000 current_direction=positive_charging vendor_CONFIRMED current_scale=610uA_LSB_LIVE_HW_UNVERIFIED vendor_arithmetic_requires_audit\n"
        "raw_car_lo=0x0001 raw_car_hi=0x0002 raw_car=0x00020001 raw_car_decimal=131073 car_ms=123100 r_fg=255 profile_qmax_uAh=5000000 profile_source=bootloader_mediatek_bat_gm30_battery0_profile_t1\n"
        "model_anchored=1 model_calibrated=0 model_continuity=1 model_invalid=0 anchor_ms=123100 anchor_base_permille=650 anchor_base_car=1000 delta_uah=-25000\n"
        "ocv_estimate_permille=640 ocv_ms=123100 ocv_quality=provisional_raw_voltage_no_temp_comp\n"
        "coulomb_estimate_permille=632 coulomb_remaining_uAh_diagnostic=3160000 coulomb_eval_rc=0 coulomb_quality=uncalibrated_diagnostic_only\n"
        "mcu_charge_counter_raw=not_in_this_driver CAPACITY=unavailable CHARGE_COUNTER=unavailable TEMP=unavailable HEALTH=unknown\n"
        "last_err=0 attach=max_age_ms=5000 max_car_gap_ms=2000 anchor_ttl_ms=600000 relaxed_anchor_current_abs_uA=100000 register_writes=0\n"
        "power_diag_rev=1 power_diag_access=read_only power_diag_writes=0\n"
        "vbif_raw_word=0x0abc vbif_rdy=1 vbif_raw=0xabc vbif_ms=123456 vbif_sample_age_ms=12 vbif_state=VALID vbif_read_errno=0\n"
        "vbif_mv_nominal=2800 vbif_nominal_quality=nominal_fixed_2800mV_model_not_a_reading\n"
        "vbif_mv_measured=2742 vbif_measured_status=MEASURED_VALID vbif_measured_errno=0 vbif_measurement_quality=measured_vendor_ratio_conversion_no_per_die_calibration\n"
        "vbif_formula=((raw*num*1800)/den)>>12_mV vbif_ratio_num=1 vbif_ratio_den=1 vbif_ratio_source=efuse vbif_calibration=none_vendor_ratio_only vbif_calibration_status=not_factory_calibrated\n"
        "bat_temp_diag_raw_word=0x0321 bat_temp_diag_raw=0x321 bat_temp_diag_rdy=1 bat_temp_diag_ms=123457 bat_temp_diag_sample_age_ms=11 bat_temp_diag_state=VALID bat_temp_diag_errno=0\n"
        "ntc_pullup_ohm=100000 ntc_formula=Rpu*Vadc/(Vbif28_measured-Vadc)\n"
        "ntc_resistance_ohm_measured=47000 temp_tenths_measured=250 temp_millidegC_measured=25000 ntc_measured_status=MEASURED_VALID calibration_source=vendor_table_mt6785_include_mach_mtk_battery_table.h_BAT_NTC_10_Fg_Temperature_Table_plus_measured_vbif\n"
    ).encode("ascii")


BATTERY_NO_SAMPLE = (
    "calibration=not_calibrated sampling=no_sample driver_ready=0\n"
    "vbif_mv_measured=UNAVAILABLE vbif_measured_status=UNAVAILABLE vbif_measured_errno=-19 provider=mediatek,mt6359-auxadc register_writes=0\n"
    "ntc_resistance_ohm_measured=UNAVAILABLE temp_tenths_measured=UNAVAILABLE ntc_measured_status=UNAVAILABLE ntc_measured_errno=-19\n"
).encode("ascii")


def fixtures_for(kind, dt, pt):
    """Return ordered fixture path -> bytes; absent paths are deliberate."""
    reg = dt.reg_fixture()
    assert len(reg) > 16384
    rich = {
        "proc/begonia_wdt_diag": dt.WDT,
        "proc/begonia_regulator_diag": reg,
        "sys/kernel/begonia_power/battery_diag": battery_proc_fixture(),
        "proc/begonia_mt6360_diag": dt.MT6360,
        "proc/begonia_touch_diag": touch_proc_fixture("real_touch"),
        "proc/begonia_android_obs": dt.ANDROID_OBS,
    }
    if kind == "rich":
        return rich
    if kind == "missing":
        return {"proc/begonia_regulator_diag": reg}
    if kind not in ("faults", "unbound"):
        raise ValueError("unknown scenario")
    touch = touch_proc_fixture("unbound" if kind == "unbound" else "all_ff")
    # Registered driver with no get_timeleft callback: timeout and ping stay
    # available; timeleft is UNKNOWN rather than a counter heuristic.
    wdt = dt.WDT.replace(b"timeleft=real", b"timeleft=unknown").replace(
        b"timeleft_source=watchdog_ops_get_timeleft", b"timeleft_source=watchdog_ops_no_get_timeleft").replace(
        b"timeleft_s=7", b"timeleft_s=UNKNOWN")
    if wdt == dt.WDT or wdt.count(b"timeleft=unknown") != 1:
        raise ValueError("watchdog no-callback fixture substitution failed")
    mismatch = dt.MT6360
    for old, new in [
        (b"state=READY", b"state=UNKNOWN"),
        (b"chip_id_raw=0x51 mt6360_status=IDENTIFIED", b"chip_id_raw=0xff mt6360_status=MISMATCH"),
        (b"mt6360_status_errno=0 chip_id_vendor_valid=1", b"mt6360_status_errno=-19 chip_id_vendor_valid=0"),
        (b"vbus_status_raw=0x13 vbus_present=1", b"vbus_status_raw=UNKNOWN vbus_present=UNKNOWN"),
        (b"charger_online=1", b"charger_online=UNKNOWN"),
    ]:
        if mismatch.count(old) != 1:
            raise ValueError("adversarial MT6360 fixture did not match exactly once: %r" % old)
        mismatch = mismatch.replace(old, new)
    android = (b"# begonia_android_obs v1 (adversarial fixture)\n"
               b"META\tformat_version\t1\n#AOBS\tSCHEMA\t1\n"
               b"#AOBS\tSTAGE\tSTAGE\tUNKNOWN\tmarker=UNKNOWN\tsource=none\texecuted=0\n"
               b"#AOBS\tREAD_COMPLETE\tring_stored=0\tlife_used=0\twindow_overwritten=0\n")
    values = {
        "proc/begonia_wdt_diag": wdt,
        "proc/begonia_regulator_diag": reg,
        "sys/kernel/begonia_power/battery_diag": BATTERY_NO_SAMPLE,
        "proc/begonia_mt6360_diag": mismatch,
        "proc/begonia_touch_diag": touch,
        "proc/begonia_android_obs": android,
    }
    if kind == "unbound":
        # Missing and unregistered paths are distinct from an all-FF chip.
        values["proc/begonia_mt6360_diag"] = dt.MT6360
        values["proc/begonia_wdt_diag"] = dt.WDT
        values["sys/kernel/begonia_power/battery_diag"] = battery_proc_fixture()
        values["proc/begonia_android_obs"] = dt.ANDROID_OBS
    return values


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
    ap.add_argument("--scenario", choices=["rich", "faults", "unbound", "missing"], default="rich")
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
