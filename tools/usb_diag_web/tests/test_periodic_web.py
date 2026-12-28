"""P3-C.30 dynamic web integration tests (offline, no device / no collector edits).

Synthetic collector documents follow _scratch/p330_collector_contract.md.  The
sample payloads are protocol-shaped text snapshots, not extra fixture claims:
freshness, ages, counters and last_success metadata are always supplied by the
fake collector document and are changed between reads.
"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diagnostics as diag
import server as web

EPOCH = "2026-12-26T10:00:00.000Z"
COMMANDS = ["WDT_DETAIL", "REGULATOR_DETAIL", "BATTERY_DETAIL", "VBIF", "MT6360", "TOUCH_DETAIL", "ANDROID_OBS"]
KINDS = {"WDT_DETAIL": "watchdog", "REGULATOR_DETAIL": "regulator", "BATTERY_DETAIL": "battery", "VBIF": "analog",
         "MT6360": "mt6360", "TOUCH_DETAIL": "touch", "ANDROID_OBS": "android"}


def sample_raw(command, n):
    """Deterministic raw snapshot whose reported values move with n."""
    if command == "WDT_DETAIL":
        return ("begonia-wdt-diag v1 readonly=1 source=mtk_wdt_driver binding=registered registered_count=1 state=CONFIGURED active=1 timeout_s=real timeout_source=watchdog_device pretimeout_s=0 timeleft=real timeleft_source=watchdog_ops_get_timeleft count=real count_source=begonia_boot_state last_ping=real\n"
                "begonia-wdt-values v1 readonly=1 registered_count=1 timeout_s=30 timeleft_s=%d pings=%d hw_running=1 active=1 pretimeout_s=0 last_ping_ms=%d\n"
                % (9 - n, 50 + 3 * n, 1000 + 10 * n))
    if command == "REGULATOR_DETAIL":
        return ("begonia-regulator-diag v1 readonly=1 source=live_regulator_core registered=4 legacy_registered_events=2 legacy_initial_consumer_supplies=7 legacy_always_on=3\n"
                "audit enabled=4 disabled=0 failed=0\n"
                "key_rails vs1=ENABLED vs1_rc=0 vs2=ENABLED vs2_rc=0 vcore=ENABLED vcore_rc=0\n"
                "regulator index=2 name=vs2 enabled=1 use_count=1 open_count=0 bypass_count=0 state=ENABLED audit_enabled=1\n"
                "relation regulator=vs1 supply=vs1 device=usb@1 kind=external_consumer enable_count=%d\n"
                "relation regulator=vcore supply=vs1 device=internal kind=internal_supply enable_count=2\n" % (1 + n))
    if command == "BATTERY_DETAIL":
        return ("driver=begonia_battery version=3 calibration=not_calibrated\n"
                "raw_adc0_word=0x0123 raw_adc0=0x123 adc_rdy=1 voltage_mv=%d voltage_quality=nominal_conversion\n"
                "raw_adc3_word=0x0111 raw_adc3=0x111 bat_temp_rdy=1 temp_tenths_nominal=%d\n"
                "current_uA=%d current_direction=negative_discharging\n"
                "ocv_estimate_permille=%d ocv_quality=provisional_raw_voltage_no_temp_comp coulomb_estimate_permille=480 raw_car=1234 CAPACITY=unavailable CHARGE_COUNTER=unavailable\n"
                "vbif_raw_word=0x0123 vbif_raw=0x123 vbif_rdy=1 vbif_mv_measured=%d vbif_measured_status=MEASURED_VALID vbif_mv_nominal=2800 vbif_nominal_quality=nominal_fixed_2800mV_model_not_a_reading\n"
                "ntc_resistance_ohm_measured=100000 temp_tenths_measured=%d ntc_measured_status=MEASURED_VALID\n"
                % (3900 + 7 * n, 250 + n, -100000 - 1000 * n, 550 - n, 2700 + 5 * n, 260 + n))
    if command == "VBIF":
        return ("driver=begonia_battery version=3 calibration=not_calibrated\n"
                "raw_adc0_word=0x0123 raw_adc0=0x123 adc_rdy=1 voltage_mv=%d voltage_quality=nominal_conversion\n"
                "raw_adc3_word=0x0111 raw_adc3=0x111 bat_temp_rdy=1 temp_tenths_nominal=%d\n"
                "current_uA=%d current_direction=negative_discharging\n"
                "vbif_raw_word=0x0124 vbif_raw=0x124 vbif_rdy=1 vbif_mv_measured=%d vbif_measured_status=MEASURED_VALID vbif_mv_nominal=2800 vbif_nominal_quality=nominal_fixed_2800mV_model_not_a_reading\n"
                "ntc_resistance_ohm_measured=100000 temp_tenths_measured=%d ntc_measured_status=MEASURED_VALID\n"
                % (3900 + 7 * n, 250 + n, -100000 - 1000 * n, 2700 + 5 * n, 260 + n))
    if command == "MT6360":
        return ("driver=begonia_mt6360_vbus version=3\n"
                "state=%s adapter_bus=5 adapter_present=%d adapter_nr=5 adapter_name=i2c5 adapter_identity_proven=1\n"
                "chip_id_raw=0x51 mt6360_status=IDENTIFIED chip_id_vendor_valid=1 chip_id_revision=1\n"
                "vbus_present=%d charger_online=%d charger_online_errno=0\n"
                % ("READY" if n % 2 == 0 else "PROBE_FAILED", 0 if n % 2 == 0 else 1, n % 2, n % 2))
    if command == "TOUCH_DETAIL":
        down = n != 3
        x, y = (120 + 9 * n, 340 + 11 * n) if down else (490, 848)
        points = 1 if down else 0
        return ("driver: novatek_nt36672c\n"
                "driver_bound: yes (rc=0)\ninput_registered: yes\nhandler: registered (rc=0) connected=yes\n"
                "firmware: loaded (novatek_nt36672c.bin rc=0)\n"
                "chip: raw=36672C000003 valid=yes trim_entry=%d id_gate=pass attempts=2 rc=0\n"
                "probe: state=ready active=no attempts=1 rc=0 started_ns=900 finished_ns=1000 deferred=0\n"
                "irq: number=42 trigger=level-low requested=yes enabled=%s\n"
                "touch: %s points=%d events=%d down=%d up=%d\n"
                "events: frames=%d touches=%d errors=%d crc_errors=0 short_reads=0 timeouts=0 transfers=%d irq_count=%d irq_fired=%d irq_events=%d\n"
                "last_coords: x=%d y=%d points=%d\n"
                % (12 + n, "no" if n == 2 else "yes", "DOWN" if down else "UP", points, 10 + n,
                   1 if down else 0, 0 if down else n, 7 + n, 4 + n, 1 if n == 2 else 0, 8 + n,
                    9 + n, 9 + n, 9 + n + (1 if n == 2 else 0), x, y, points))
    if command == "ANDROID_OBS":
        return "android_obs: samples=%d\n" % n
    raise KeyError(command)


def last_success(command, raw, n):
    body = raw.encode("utf-8")
    return {"kind": "periodic" if n else "initial", "round": 1 if n else None, "sample_seq": n, "attempt_seq": n,
            "host_receive_mono_s": 100.0 + n, "host_receive_utc": "2026-12-26T10:00:%02d.000Z" % (n + 1),
            "host_first_rx_utc": "2026-12-26T10:00:%02d.000Z" % n, "host_last_rx_utc": "2026-12-26T10:00:%02d.000Z" % (n + 1),
            "device_timestamp_ms": 1000 + n, "started_ms": 10, "ended_ms": 20, "timestamp_unit": "ms", "timestamp_clock": "monotonic",
            "source": "/proc/test", "present": True, "errno": 0,
            "validity": {"flag": "VALID", "valid": True, "capture_complete": True, "raw_bytes_complete": True, "device_complete": True},
            "state": "complete", "complete": True, "assembled": True, "raw": raw, "raw_sha256": hashlib.sha256(body).hexdigest(),
            "raw_length": len(body), "decoded": {"summary": {"state": "real_touch"}} if command == "TOUCH_DETAIL" else None,
            "chunks": {"declared_total": 1, "received": 1, "valid": 1, "missing_count": 0, "declared_bytes": len(body), "assembled_bytes": len(body), "whole_crc_ok": True},
            "errors": [], "warnings": [], "simulated": True}


def periodic_doc(n=0, *, session=1, enabled=True, fresh=None, finished=False, mode="on", raw_override=None):
    """Contract-shaped periodic_detail. fresh maps command -> fresh|stale|awaiting_first_success|disabled|closed."""
    fresh = fresh or {}
    srcs = {}
    for i, cmd in enumerate(COMMANDS):
        state_choice = fresh.get(cmd, "disabled" if cmd == "ANDROID_OBS" else ("closed" if finished else "fresh"))
        enabled_src = enabled and state_choice != "disabled"
        if not enabled_src or state_choice == "disabled":
            srcs[cmd] = {"key": cmd, "command": cmd, "interface": cmd, "enabled": False, "period_s": 15.0, "stale_after_s": 37.5,
                         "state": "disabled", "freshness": "disabled", "current": False, "age_s": None, "sample_seq": 0, "attempt_seq": 0,
                         "queued_count": 0, "attempt_count": 0, "success_count": 0, "failure_count": 0, "timeout_count": 0, "unsupported_count": 0,
                         "write_failed_count": 0, "invalid_sample_count": 0, "cancelled_count": 0, "deferred_count": 0, "coalesced_count": 0,
                         "last_attempt_mono_s": None, "last_attempt_utc": None, "last_attempt_result": None, "last_attempt_success": None,
                         "last_attempt": None, "last_success_mono_s": None, "last_success_utc": None, "last_success": None}
            continue
        row = {"key": cmd, "command": cmd, "interface": cmd, "enabled": True, "period_s": 2.0 + i, "stale_after_s": (2.0 + i) * 2.5,
               "state": "queued", "freshness": "awaiting_first_success", "current": False, "age_s": None,
               "sample_seq": 2 * n, "attempt_seq": 2 * n + 1, "queued_count": 2 * n + 1, "attempt_count": 2 * n + 1,
               "success_count": 0 if state_choice == "awaiting_first_success" else n + 1, "failure_count": 1, "timeout_count": 1 if state_choice == "awaiting_first_success" else 0,
               "unsupported_count": 0, "write_failed_count": 0, "invalid_sample_count": 0, "cancelled_count": 0, "deferred_count": 0, "coalesced_count": 0,
               "last_attempt_mono_s": 110.0 + n, "last_attempt_utc": EPOCH, "last_attempt_result": "timeout" if state_choice == "awaiting_first_success" else "ok",
               "last_attempt_success": state_choice != "awaiting_first_success",
               "last_attempt": {"kind": "periodic", "round": 1, "attempt_seq": 2 * n + 1, "sent_mono_s": 101.0, "sent_utc": EPOCH,
                                "resolved_mono_s": 102.0, "resolved_utc": EPOCH, "result": "ok" if state_choice != "awaiting_first_success" else "timeout",
                                "success": state_choice != "awaiting_first_success", "sample_state": None if state_choice == "awaiting_first_success" else "complete",
                                "failure_reason": "terminal_attempt_failed:cancelled_host_stopped" if state_choice == "awaiting_first_success" else None,
                                "raw_sha256": None, "validity": None, "errno": None, "present": None, "device_timestamp_ms": None,
                                "host_first_rx_utc": None, "host_last_rx_utc": None},
               "last_success_mono_s": None, "last_success_utc": None, "last_success": None,
               "fresh_until_mono_s": None, "invalidated_mono_s": None, "invalidation_reason": None}
        if state_choice != "awaiting_first_success":
            raw = (raw_override or {}).get(cmd, sample_raw(cmd, n))
            ls = last_success(cmd, raw, n)
            row.update(last_success=ls, last_success_mono_s=101.0 + n, last_success_utc=ls["host_receive_utc"], fresh_until_mono_s=106.5 + n)
            if state_choice == "stale":
                row.update(state="queued", freshness="stale", current=False, age_s=row["stale_after_s"] + 1.25)
            elif state_choice == "closed":
                row.update(state="finished", freshness="session_closed", current=False, age_s=30.0 + i,
                           invalidated_mono_s=140.0, invalidation_reason="session_finished:duration_reached")
            else:
                row.update(state="queued", freshness="fresh", current=True, age_s=0.5 + 0.1 * i)
        srcs[cmd] = row
    return {"schema": "begonia-usbdiag-periodic-detail/1", "enabled": enabled, "mode": mode, "reason": "cli_on",
            "started_mono_s": 90.0, "started_utc": EPOCH, "finished": finished, "finished_mono_s": 140.0 if finished else None,
            "finished_utc": EPOCH if finished else None, "finish_reason": "duration_reached" if finished else None,
            "as_of_mono_s": 102.0 + n, "as_of_utc": EPOCH, "stale_after_periods": 2.5, "sources": srcs,
            "battery_diag_consistency": {"group": "battery_diag", "members": ["BATTERY_DETAIL", "VBIF"], "mode": "independent_periodic_samples",
                                         "same_capture_guaranteed": False, "both_last_success": True, "latest_raw_sha256_equal": False,
                                         "battery_last_success_mono_s": 101.0 + n, "vbif_last_success_mono_s": 101.0 + n,
                                         "note": "Independent periodic captures; raw equality is not guaranteed."},
            "policy": {"note": "synthetic offline fixture"}}


def latest_doc(n=0, **kw):
    pd = periodic_doc(n, **kw)
    finished = pd["finished"]
    return {"schema": "begonia-usbdiag-latest-telemetry/1", "tool": "begonia-usbdiag-collector", "version": "1.6.0",
            "mode": "collect-live", "simulated": True, "session": kw.get("session", 1), "active_session": None if finished else kw.get("session", 1),
            "session_state": "disconnected" if finished else "active", "connected": not finished, "finished": finished,
            "updated_mono_s": 102.0 + n, "updated_utc": EPOCH, "interfaces": {}, "telemetry": {"periodic_detail": copy.deepcopy(pd)},
            "periodic_detail": copy.deepcopy(pd)}


def section_metric(model, section, key):
    sections = (model.get("diagnostics") or model).get("sections", {})
    return next(m for m in sections[section]["metrics"] if m["key"] == key)


class PeriodicApiModelTests(unittest.TestCase):
    def test_bus_samples_keep_periodic_provenance_and_all_rows(self):
        rows = ["bus_trace lane=2 retained=170 lost=3"] + [
            f"bus_sample lane=2 seq={i} ns=123 stage=spi rc=-5 tx=" + "ab" * 150
            for i in range(1, 171)]
        doc = latest_doc(2, fresh={"TOUCH_DETAIL": "stale"}, raw_override={"TOUCH_DETAIL": "\n".join(rows)})
        touch = diag.build(diag.new_state(), {}, doc)["sections"]["touch"]
        self.assertEqual(touch["sample_freshness"], "STALE")
        self.assertTrue(touch["bus_trace"]["simulated"])
        self.assertEqual(touch["bus_trace"]["lines"], rows)
        self.assertIn("lane 2: lost=3", touch["bus_trace"]["warnings"])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write_latest(self, doc):
        (self.root / "latest_telemetry.json").write_text(json.dumps(doc), encoding="utf-8")

    def test_dynamic_samples_update_api_values_freshness_counts_and_serialize(self):
        self.write_latest(latest_doc(0))
        m0 = web.collect_telemetry(self.root)
        json.dumps(m0)  # the public API model is plain serializable JSON
        s = m0["sampling"]
        self.assertEqual(m0["dashboard_version"], "3.2.0")
        self.assertEqual(m0["collector_version_target"], "1.6.0")
        self.assertTrue(s["validated"])
        self.assertEqual(s["origin"], "latest_telemetry")
        self.assertEqual([r["command"] for r in s["sources"]], COMMANDS)
        self.assertEqual((s["summary"]["fresh"], s["summary"]["stale"], s["summary"]["disabled"], s["summary"]["unknown"]), (6, 0, 1, 0))
        self.assertIs(m0["diagnostics"]["sampling"]["sources"], s["sources"])  # same JSON values / no second truth
        dumped = json.dumps(m0["sampling"])
        self.assertNotIn("begonia-wdt-diag", dumped)
        self.assertNotIn("novatek_nt36672c", dumped)
        self.assertNotIn("decoded", dumped)
        self.assertEqual(section_metric(m0, "watchdog", "pings")["value"], 50)
        self.assertEqual(section_metric(m0, "touch", "coords")["value"], "x=120, y=340 · points=1")
        self.assertEqual(m0["diagnostics"]["sections"]["touch"]["classification"], "REAL_TOUCH")
        self.assertEqual(section_metric(m0, "battery", "voltage_mv")["value"], 3900)
        self.assertEqual(m0["diagnostics"]["sections"]["analog"]["sample_freshness"], "FRESH")
        self.assertEqual([x["key"] for x in m0["diagnostics"]["sections"]["analog"]["sample_members"]], ["VBIF", "BATTERY_DETAIL"])
        # A sample with a baseline valid old capture is labelled historical once a replacement fails.
        self.write_latest(latest_doc(1))
        m1 = web.collect_telemetry(self.root)
        self.assertEqual(section_metric(m1, "watchdog", "pings")["value"], 53)
        self.assertEqual(section_metric(m1, "touch", "coords")["value"], "x=129, y=351 · points=1")
        self.assertEqual(section_metric(m1, "battery", "voltage_mv")["value"], 3907)
        self.assertEqual(section_metric(m1, "battery", "current_uA")["value"], -101000)
        self.assertEqual(section_metric(m1, "analog", "vbif_mv_measured")["value"], 2705)
        w = m1["sampling"]["sources"][0]
        self.assertEqual((w["sample_seq"], w["attempt_seq"], w["success_count"], w["attempt_count"]), (2, 3, 2, 3))
        self.assertEqual(w["raw_sha256"], hashlib.sha256(sample_raw("WDT_DETAIL", 1).encode()).hexdigest())
        # step 2: IRQ disabled on the touch sample changes classification/capability.
        self.write_latest(latest_doc(2))
        m2 = web.collect_telemetry(self.root)
        irq_enabled = next(x for x in m2["diagnostics"]["sections"]["touch"]["metrics"] if x["key"] == "irq_enabled")
        self.assertEqual((irq_enabled["value"], irq_enabled["state"]), ("no", "REAL"))
        self.assertEqual(section_metric(m2, "touch", "irq_count")["value"], 11)
        self.assertEqual(section_metric(m2, "watchdog", "pings")["value"], 56)
        self.assertEqual(m2["sampling"]["sources"][0]["success_count"], 3)

    def test_stale_awaiting_disabled_zero_missing_errno_and_closed(self):
        # WDT is overdue but retains last-good bytes as history; TOUCH is awaiting its
        # first success, MT6360 is disabled, and the remaining enabled sources are closed.
        doc = latest_doc(2, fresh={"WDT_DETAIL": "stale", "TOUCH_DETAIL": "awaiting_first_success", "MT6360": "disabled",
                                   "REGULATOR_DETAIL": "closed", "BATTERY_DETAIL": "closed", "VBIF": "closed"}, finished=True)
        self.write_latest(doc)
        m = web.collect_telemetry(self.root)
        rows = {r["command"]: r for r in m["sampling"]["sources"]}
        self.assertEqual(rows["WDT_DETAIL"]["display_freshness"], "STALE")
        self.assertEqual(rows["WDT_DETAIL"]["state"], "queued")
        self.assertFalse(rows["WDT_DETAIL"]["current"])
        self.assertTrue(rows["WDT_DETAIL"]["has_value"])
        self.assertIn("overdue", rows["WDT_DETAIL"]["stale_reason"])
        self.assertEqual(rows["TOUCH_DETAIL"]["display_freshness"], "STALE")
        self.assertEqual(rows["TOUCH_DETAIL"]["freshness"], "awaiting_first_success")
        self.assertFalse(rows["TOUCH_DETAIL"]["has_value"])
        self.assertIn("no validated successful sample", rows["TOUCH_DETAIL"]["stale_reason"])
        self.assertEqual(rows["MT6360"]["display_freshness"], "DISABLED")
        self.assertFalse(rows["MT6360"]["tracked"])
        self.assertEqual(rows["REGULATOR_DETAIL"]["display_freshness"], "STALE")
        self.assertIn("session_finished:duration_reached", rows["REGULATOR_DETAIL"]["stale_reason"])
        # session_closed wins over the raw scheduler `enabled` flag; never current.
        for cmd in ("REGULATOR_DETAIL", "BATTERY_DETAIL", "VBIF"):
            self.assertEqual(rows[cmd]["invalidation_reason"], "session_finished:duration_reached")
            self.assertFalse(rows[cmd]["current"])
            self.assertIsInstance(rows[cmd]["invalidated_mono_s"], float)
        # Overdue WDT still shows its last validated value, explicitly STALE in the section view.
        self.assertEqual(section_metric(m, "watchdog", "pings")["value"], 56)
        self.assertEqual(m["diagnostics"]["sections"]["watchdog"]["sample"]["display_freshness"], "STALE")
        # Awaiting first success must not display stale raw values from prior wire/latest data.
        self.assertFalse(m["diagnostics"]["sections"]["touch"]["observed"])
        self.assertIsNone(section_metric(m, "touch", "frames")["value"])

    def test_numeric_zero_missing_unknown_and_errno_stay_distinct(self):
        zero_wdt = ("begonia-wdt-diag v1 readonly=1 source=mtk_wdt_driver binding=registered registered_count=0\n"
                    "begonia-wdt-values v1 readonly=1 registered_count=0 timeout_s=30 timeleft_s=0 pings=0 hw_running=0 active=0 pretimeout_s=0 last_ping_ms=0\n")
        err_mt = ("driver=begonia_mt6360_vbus version=3\nstate=PROBE_FAILED adapter_bus=0 adapter_present=0 adapter_name=UNKNOWN\n"
                  "chip_id_raw=UNAVAILABLE chip_id_vendor_valid=0 client_present=0 charger_online=UNAVAILABLE charger_online_errno=-19 vbus_error=-19 last_error=-19 register_writes=0 bus_scans=0\n")
        self.write_latest(latest_doc(0, raw_override={"WDT_DETAIL": zero_wdt, "MT6360": err_mt}))
        m = web.collect_telemetry(self.root)
        for key in ("registered_count", "pings", "last_ping_ms", "active"):
            met = section_metric(m, "watchdog", key)
            self.assertEqual(met["value"], 0, key)
            self.assertEqual(met["state"], "REAL", key)
        self.assertFalse(section_metric(m, "watchdog", "active")["value"])
        # Missing / unknown values are None, never coerced to numeric zero.
        unk = "begonia-wdt-values v1 readonly=1 registered_count=1 timeout_s=UNKNOWN timeleft_s=UNKNOWN pings=UNKNOWN hw_running=UNKNOWN active=UNKNOWN last_ping_ms=UNKNOWN\n"
        self.write_latest(latest_doc(1, raw_override={"WDT_DETAIL": unk, "MT6360": err_mt}))
        m = web.collect_telemetry(self.root)
        p = section_metric(m, "watchdog", "pings")
        self.assertIsNone(p["value"])
        self.assertIn(p["state"], ("UNKNOWN", "UNAVAILABLE"))
        mt = m["diagnostics"]["sections"]["mt6360"]
        online = next(x for x in mt["metrics"] if x["key"] == "charger_online")
        self.assertIsNone(online["value"])
        self.assertIn("errno", str(online.get("reason", "")) + str(online.get("quality", "")) + str(mt.get("evidence_line", "")))
        self.assertNotEqual(online["state"], "REAL")
        self.assertEqual(len(m["sampling"]["sources"]), 7)

    def test_active_newer_session_suppresses_stale_latest_document_and_fresh_session_replaces(self):
        latest1 = latest_doc(0, session=1)
        periodic, sess, origin, note = diag.select_periodic(latest1, {"active": True, "active_session": 2})
        self.assertIsNone(periodic)
        self.assertEqual(note, "session_mismatch")
        # The active newer session suppresses the older latest document entirely.
        self.write_latest(latest1)
        status2 = {"schema": "begonia-usbdiag-live-status/1", "tool": "begonia-usbdiag-collector", "version": "1.6.0", "active": True,
                   "active_session": 2, "periodic_detail": periodic_doc(3, session=2)}
        (self.root / "live_status.json").write_text(json.dumps(status2), encoding="utf-8")
        m = web.collect_telemetry(self.root)
        self.assertFalse(m["sampling"]["validated"])
        self.assertEqual(m["sampling"]["sources"], [])
        self.assertNotEqual(section_metric(m, "watchdog", "pings")["value"], 50)
        self.assertIsNone(m["diagnostics"]["sections"]["watchdog"].get("sample"))
        # A fresh latest publication (or status-only fallback) carries the new session.
        status2 = {"schema": "begonia-usbdiag-live-status/1", "tool": "begonia-usbdiag-collector", "version": "1.6.0", "active": True,
                   "active_session": 2, "periodic_detail": periodic_doc(3, session=2)}
        p, sess, origin, note = diag.select_periodic(None, status2)
        self.assertIsNotNone(p)
        self.assertEqual((sess, origin), (2, "live_status"))
        # End-to-end API with a new live session while the latest doc is one behind.
        (self.root / "latest_telemetry.json").unlink()
        (self.root / "live_status.json").write_text(json.dumps(status2), encoding="utf-8")
        m = web.collect_telemetry(self.root)
        self.assertTrue(m["sampling"]["validated"])
        self.assertEqual(m["sampling"]["session"], 2)
        self.assertEqual(section_metric(m, "watchdog", "pings")["value"], 59)
        self.assertNotEqual(section_metric(m, "watchdog", "pings")["value"], 50)
        # No aligned periodic source: old session sample values are not displayed.
        status2b = dict(status2); status2b.pop("periodic_detail")
        (self.root / "live_status.json").write_text(json.dumps(status2b), encoding="utf-8")
        m = web.collect_telemetry(self.root)
        self.assertFalse(m["sampling"]["validated"])
        self.assertEqual(m["sampling"]["sources"], [])
        self.assertNotEqual(section_metric(m, "watchdog", "pings")["value"], 50)
        self.assertIsNone(m["diagnostics"]["sections"]["watchdog"].get("sample"))
        # Reusing the same in-memory diagnostics state with a new session clears old adopted data.
        st = diag.new_state()
        old = latest_doc(0, session=1)
        d1 = diag.build(st, {}, old, periodic=diag.select_periodic(old)[0], periodic_session=1, periodic_origin="latest_telemetry")
        self.assertEqual(section_metric(d1, "watchdog", "pings")["value"], 50)
        newp = diag.select_periodic(latest_doc(3, session=2))[0]
        d2 = diag.build(st, {}, None, periodic=newp, periodic_session=2, periodic_origin="live_status")
        self.assertEqual(section_metric(d2, "watchdog", "pings")["value"], 59)
        self.assertEqual(d2["sections"]["touch"]["classification"], "REAL_TOUCH")

    def test_http_api_dynamic_poll_and_static_live_model_route(self):
        self.write_latest(latest_doc(0))
        httpd = web.create_server(self.root, port=0, poll_ms=250)
        host, port = httpd.server_address[:2]
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        base = "http://127.0.0.1:%d" % port
        try:
            def get_json():
                with urllib.request.urlopen(base + "/api/status", timeout=5) as r:
                    self.assertEqual(r.status, 200)
                    return json.load(r)
            a = get_json()
            self.assertEqual(section_metric(a, "watchdog", "pings")["value"], 50)
            self.assertEqual(a["sampling"]["sources"][0]["success_count"], 1)
            self.write_latest(latest_doc(1))
            b = get_json()
            self.assertEqual(section_metric(b, "watchdog", "pings")["value"], 53)
            self.assertEqual(b["sampling"]["sources"][0]["success_count"], 2)
            self.assertEqual(b["sampling"]["sources"][0]["last_success"]["raw_sha256"], hashlib.sha256(sample_raw("WDT_DETAIL", 1).encode()).hexdigest())
            self.assertNotIn("begonia-wdt-diag", json.dumps(b["sampling"]))
            with urllib.request.urlopen(base + "/ui_live_model.js", timeout=5) as r:
                self.assertEqual(r.status, 200)
                self.assertIn("javascript", r.headers.get("Content-Type", ""))
                body = r.read().decode("utf-8")
                self.assertIn("function step(previousState, m)", body)
                self.assertIn("function touchMetrics(m)", body)
            with urllib.request.urlopen(base + "/", timeout=5) as r:
                html = r.read().decode("utf-8")
            self.assertIn('<script src="/ui_live_model.js"></script>', html)
            for needle in ('id="sampling-panel"', 'id="sampling-grid"', 'id="live-deltas"', "function renderSampling", "function renderLiveDeltas", "function sampleChip", "LM.step(liveState, m)"):
                self.assertIn(needle, html)
            self.assertLess(html.index('<script src="/ui_live_model.js"></script>'), html.index("var liveState = null"))
        finally:
            httpd.shutdown(); httpd.server_close(); thread.join(timeout=3)

    def test_legacy_regulator_projection_survives_diagnostic_routing(self):
        # REGULATOR is both a legacy telemetry projection and a structured
        # diagnostic sample. Routing it to diagnostics must not hide it from
        # the existing bounded chunk reassembler used by the legacy API field.
        telemetry = {}
        reg_state = {}
        diag_state = diag.new_state()
        logs = ([], [], [], [])
        parts = ["begonia-regulator-diag v1 readonly=1 part-one ", "part-two"]
        for idx, part in enumerate(parts):
            ev = {"event": "REGULATOR", "session": 1, "port": "SIMULATED", "line_no": idx + 1,
                  "host_time": "2026-12-26T10:00:0%d.000Z" % idx,
                  "fields": {"proto": "3", "source": "SIMULATED", "present": "1", "chunks": "2",
                             "chunk": str(idx), "total_chars": str(sum(map(len, parts))),
                             "truncated": "0", "text": part}}
            web._absorb_event(telemetry, ev, *logs, reg_state=reg_state, diag_state=diag_state)
        self.assertEqual(telemetry.get("regulator"), parts[0] + parts[1])
        self.assertEqual(telemetry.get("regulator_chunks"), 2)
        self.assertFalse(telemetry.get("regulator_incomplete"))
        self.assertEqual(diag_state["latest"]["regulator"]["event"], "REGULATOR")
        self.assertIn("begonia-regulator-diag", diag_state["latest"]["regulator"]["text"])


if __name__ == "__main__":
    unittest.main()
