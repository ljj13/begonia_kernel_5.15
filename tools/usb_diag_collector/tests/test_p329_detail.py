"""P3-C.29 collector tests: real wire grammar, reassembly integrity and diagnostic decoders.

All frames here are constructed by the TEST as synthetic fixtures. They are marked
SIMULATED when driven through the collector CLI; they are not hardware evidence.
"""
import argparse
import base64
import binascii
import json
from pathlib import Path
import sys
import tempfile
import time
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import usb_diag_collector as collector
import p329_detail as detail


def _crc(data: bytes) -> str:
    return "%08x" % (zlib.crc32(data) & 0xFFFFFFFF)


def _enc(value: str) -> str:
    out = []
    for b in str(value).encode("utf-8"):
        c = chr(b)
        if c.isalnum() or c in "-._~":
            out.append(c)
        else:
            out.append("%%%02X" % b)
    return "".join(out)


def _b3(inner: str, typ: str, seq: int) -> str:
    raw = inner.encode("utf-8")
    return "B3|3|a1b2c3d4|%d|%d|%s|%d|%s|%s\n" % (
        seq, 1000 + seq, typ, len(raw), _crc(raw), base64.b64encode(raw).decode("ascii"))


HELLO_V2 = collector.SELFTEST_FIXTURE.splitlines(keepends=True)[0].decode("ascii")
HELLO_V3 = _b3(HELLO_V2.strip().replace("proto=2", "proto=3"), "HELLO", 1)


def _detail_frames(cmd, raw_bytes, *, proto=3, xfer="x42", source="/proc/begonia_test_diag",
                   validity="VALID", present=1, errno=0, started=100, ended=250,
                   truncated=None, capture_complete=None, chunk_size=2048,
                   mutate_crc=None, chunk_order=None, duplicate=None, omit=(),
                   decoded=None, end_override=None, meta_override=None):
    """Build the exact v2 plaintext or v3 B3-wrapped frames of one detail transfer."""
    length = len(raw_bytes)
    crc = _crc(raw_bytes)
    n = (length + chunk_size - 1) // chunk_size if length else 0
    if truncated is None:
        truncated = 1 if validity == "TRUNCATED" else 0
    if capture_complete is None:
        capture_complete = 1 if validity in ("VALID", "EMPTY") else 0
    complete = 1 if validity in ("VALID", "EMPTY") and present == 1 and not truncated and capture_complete else 0
    meta = ("%s_META proto=%d readonly=1 xfer=%s source=%s requested=%s fallback_used=0 present=%d errno=%d "
            "started_ms=%d ended_ms=%d timestamp_unit=ms timestamp_clock=CLOCK_MONOTONIC validity=%s "
            "capture_complete=%d truncated=%d total_len=%d total_crc32=%s chunks=%d chunk_size=%d "
            "encoding=base64 decoded_encoding=percent") % (
        cmd, proto, xfer, _enc(source), _enc(source), present, errno, started, ended, validity,
        capture_complete, truncated, length, crc, n, chunk_size)
    if meta_override is not None:
        meta = meta_override(meta) if callable(meta_override) else meta_override
    parts = [meta]
    chunks = []
    for i in range(n):
        data = raw_bytes[i * chunk_size:(i + 1) * chunk_size]
        c_crc = _crc(data)
        if mutate_crc == ("chunk", i):
            c_crc = "%08x" % ((int(c_crc, 16) ^ 1) & 0xFFFFFFFF)
        chunks.append(("%s_CHUNK proto=%d readonly=1 xfer=%s seq=%d count=%d offset=%d len=%d crc32=%s "
                       "total_len=%d total_crc32=%s encoding=base64 data=%s") % (
            cmd, proto, xfer, i, n, i * chunk_size, len(data), c_crc, length, crc,
            base64.b64encode(data).decode("ascii")))
    order = list(range(n)) if chunk_order is None else list(chunk_order)
    for i in order:
        if i in omit:
            continue
        parts.append(chunks[i])
        if duplicate == i:
            parts.append(chunks[i])
    if decoded:
        parts.extend(decoded)
    # END repeats capture declaration, plus transfer counters.
    end = ("%s_END proto=%d readonly=1 xfer=%s source=%s present=%d errno=%d started_ms=%d ended_ms=%d "
           "validity=%s capture_complete=%d complete=%d truncated=%d chunks=%d chunks_sent=%d total_len=%d "
           "total_crc32=%s chunk_size=%d encoding=base64 decoded_records=%d decoded_skipped=0") % (
        cmd, proto, xfer, _enc(source), present, errno, started, ended, validity, capture_complete,
        complete, truncated, n, n, length, crc, chunk_size, len(decoded or []))
    if end_override is not None:
        end = end_override(end)
    parts.append(end)
    lines = []
    seq = 50
    for p in parts:
        if proto == 3:
            typ = p.split(" ", 1)[0]
            lines.append(_b3(p + "\n", typ, seq).encode("ascii"))
            seq += 1
        else:
            lines.append((p + "\n").encode("ascii"))
    return lines


def _feed(lines, *, hello=True, proto=3, simulated=False):
    tmp = tempfile.TemporaryDirectory(prefix="p329_detail_")
    root = Path(tmp.name)
    w = collector.SessionWriter(root, 1, "TEST-PORT", 115200, simulated=simulated)
    if hello:
        w.feed((HELLO_V3 if proto == 3 else HELLO_V2).encode("ascii"))
    for line in lines:
        w.feed(line if isinstance(line, bytes) else line.encode("ascii"))
    return tmp, root, w


WDT_RAW = (
    "begonia-wdt-diag v1 readonly=1 source=mtk_wdt_driver binding=registered registered_count=1 state=active "
    "active=1 timeout_s=real timeout_source=watchdog_device pretimeout_s=0 timeleft=real "
    "timeleft_source=watchdog_ops_get_timeleft count=real count_source=begonia_boot_state last_ping=real\n"
    "begonia-wdt-values v1 readonly=1 registered_count=1 timeout_s=31 timeleft_s=7 pings=3 hw_running=1 "
    "active=1 pretimeout_s=0 last_ping_ms=900\n").encode()


def reg_raw(extra_rails=3):
    parts = [
        "begonia-regulator-diag v1 readonly=1 source=live_regulator_core registered=%d legacy_registered_events=9 "
        "legacy_initial_consumer_supplies=12 legacy_always_on=2" % (extra_rails + 2),
        "audit enabled=1 audit_mode=read_only skipped=0 disabled=0 failed=0 examined=5 legacy_always_on=2 "
        "cleanup_pending=0 cleanup_started=0 cleanup_completed=0 scheduled_ms=10 started_ms=11 completed_ms=12 "
        "last_name=vs1 last_action=probe last_rc=0",
        "notice legacy_initial_consumer_supplies is only the DT init_data declaration count, not live consumer "
        "relations; live relations follow each regulator",
        "key_rails vs1=ENABLED vs1_rc=0 vs2=ENABLED vs2_rc=0 vcore=DISABLED vcore_rc=0",
        "regulator index=0 name=vs1 enabled=1 state=ENABLED enabled_rc=0 use_count=2 open_count=1 bypass_count=0 "
        "constraints=0x1 boot_on=1 always_on=1 valid_ops_mask=0x7 supply_regulator=UNKNOWN supply_lookup=ok "
        "relations=2 external=1 internal=1 audit_state=OK audit_reason=consumer_probe audit_enabled=1",
        "relation regulator=vs1 supply=vs1 device=1-001a kind=external_consumer enable_count=2",
        "relation regulator=vs1 supply=vs1 device=touch-core kind=internal_supply enable_count=1",
        "regulator index=1 name=vcore enabled=0 state=DISABLED enabled_rc=0 use_count=0 open_count=0 bypass_count=0 "
        "constraints=0x2 boot_on=0 always_on=0 valid_ops_mask=0x3 supply_regulator=vs1 supply_lookup=ok "
        "relations=0 external=0 internal=0 audit_state=OK audit_reason=none audit_enabled=1",
        "relation_truncated regulator=vs1 shown=2 total=9",
    ]
    for j in range(extra_rails):
        parts.append("regulator index=%d name=vtest%d enabled=0 state=DISABLED enabled_rc=0 use_count=0 open_count=0 "
                     "bypass_count=0 constraints=0x0 boot_on=0 always_on=0 valid_ops_mask=0x1 supply_regulator=vs2 "
                     "supply_lookup=ok relations=0 external=0 internal=0 audit_state=OK audit_reason=none "
                     "audit_enabled=1" % (2 + j, j))
    parts.append("END")
    return ("\n".join(parts) + "\n").encode()


BATTERY_RAW = (
    "driver=begonia_battery version=3 calibration=not_calibrated clock=ktime_monotonic "
    "ns_timestamp_ms=MONOTONIC_MILLISECONDS reason=no_proven_ocv_temperature_compensation_or_production_CAR_seed "
    "driver_ready=1 sampling=idle raw_adc0_word=0x0010 raw_adc0=0x10 adc_rdy=1 adc_ms=120 voltage_mv=3975 "
    "voltage_quality=nominal_conversion raw_adc3_word=0x20 raw_adc3=0x20 bat_temp_rdy=1 temp_ms=120 "
    "temp_tenths_nominal=305 temp_quality=nominal_conversion raw_cur_con0=0x40 raw_cur_signed=64 cur_ms=120 "
    "current_uA=-250000 current_direction=positive_charging current_scale=nominal "
    "raw_car_lo=0x1 raw_car_hi=0x2 raw_car=0x20001 raw_car_decimal=131073 car_ms=120 r_fg=20m "
    "profile_qmax_uAh=5000000 profile_source=test_profile model_anchored=1 model_calibrated=0 model_continuity=1 "
    "model_invalid=0 anchor_ms=100 anchor_base_permille=650 anchor_base_car=1000 delta_uah=-25 "
    "ocv_estimate_permille=640 ocv_ms=80 ocv_quality=diagnostic_uncalibrated coulomb_estimate_permille=632 "
    "coulomb_remaining_uAh_diagnostic=3160000 coulomb_eval_rc=0 coulomb_quality=diagnostic_uncalibrated "
    "mcu_charge_counter_raw=not_in_this_driver CAPACITY=unavailable CHARGE_COUNTER=unavailable "
    "TEMP=unavailable HEALTH=unknown last_err=0 max_age_ms=5000 max_car_gap_ms=2000 anchor_ttl_ms=600000 "
    "relaxed_anchor_current_abs_uA=100000 register_writes=0 power_diag_rev=1 power_diag_access=read_only "
    "power_diag_writes=0 vbif_raw_word=0x30 vbif_rdy=1 vbif_raw=0x030 vbif_ms=119 vbif_sample_age_ms=1 "
    "vbif_state=valid vbif_read_errno=0 vbif_mv_nominal=2800 "
    "vbif_nominal_quality=nominal_fixed_2800mV_model_not_a_reading vbif_mv_measured=2742 "
    "vbif_measured_status=MEASURED_VALID vbif_measured_errno=0 vbif_measurement_quality=nominal_conversion "
    "vbif_formula=nominal vbif_ratio_num=1 vbif_ratio_den=1 vbif_ratio_source=datasheet "
    "vbif_calibration=factory vbif_calibration_status=not_factory_calibrated "
    "bat_temp_diag_raw_word=0x40 bat_temp_diag_raw=0x040 bat_temp_diag_rdy=1 bat_temp_diag_ms=119 "
    "bat_temp_diag_sample_age_ms=1 bat_temp_diag_state=valid bat_temp_diag_errno=0 ntc_pullup_ohm=100000 "
    "ntc_formula=Rpu*Vadc/(Vbif28_measured-Vadc) ntc_resistance_ohm_measured=47000 temp_tenths_measured=310 "
    "temp_millidegC_measured=31000 ntc_measured_status=MEASURED_VALID calibration_source=test_table\n").encode()

BATTERY_NOT_READY = (
    "calibration=not_calibrated sampling=no_sample driver_ready=0 vbif_mv_measured=UNAVAILABLE "
    "vbif_measured_status=UNAVAILABLE vbif_measured_errno=-19 provider=mediatek,mt6359-auxadc register_writes=0 "
    "ntc_resistance_ohm_measured=UNAVAILABLE temp_tenths_measured=UNAVAILABLE "
    "ntc_measured_status=UNAVAILABLE ntc_measured_errno=-19 vbif_mv_nominal=2800 "
    "vbif_nominal_quality=nominal_fixed_2800mV_model_not_a_reading\n").encode()

MT6360_RAW = (
    "driver=begonia_mt6360_vbus version=3 state=bound adapter_bus=2 adapter_present=1 adapter_nr=2 "
    "adapter_name=i2c-mt6360 adapter_of=/i2c@2 adapter_of_node=/i2c@2 adapter_identity_proven=1 "
    "adapter_identity_method=of_node adapter_reg_base=0x1100a000 adapter_controller_phandle=0x1 "
    "adapter_parent_of_node_phandle=0x2 adapter_parent_phandle_value=0x2 attach_attempts=2 last_error=0 "
    "mt6360_status=ready mt6360_status_errno=0 mt6360_addr=0x34 chip_id_reg=0x0300 chip_id_raw=0x44 "
    "chip_id_vendor_valid=1 chip_id_revision=0x2 client_present=1 source=mt6360_pmu@i2c-2:0x34 read_only=1 "
    "register_writes=0 bus_scans=0 power_supply=mt6360_charger dev_info=0x48 dev_info_error=0 chip_valid=1 "
    "revision=0x2 vbus_error=0 charger_online=1 charger_online_errno=0 vbus_status_raw=0x10 vbus_present=1 "
    "vbus_source=0x3e7.bit4_chrdet_ext fod_stat=0x00 charger_online_source=0x3e7.bit4_chrdet_ext "
    "usb_status_error=0 usb_status1=0x10 usb_type_code=4 usb_type=SDP usb_status_source=0x327[6:4] "
    "chg_stat_error=0 chg_stat=0x40 charge_state=1 charge_state_name=charging vbat_lvl=87 "
    "chg_source=0x34a[7:6]\n").encode()

TOUCH_RAW = (
    "driver: novatek_nt36672c\n"
    "driver_bound: yes (rc=0)\n"
    "input_registered: yes\n"
    "handler: novatek handler connected=yes\n"
    "firmware: novatek_nt36672c.bin\n"
    "chip_id: 0x36672C valid=yes attempts=2 rc=0\n"
    "id_gate: result=pass valid=yes attempts=1 rc=0\n"
    "touch: down points=2 events=17 down=1 up=0\n"
    "position: x=412 y=908\n"
    "diagnostic: initialized=yes at_ns=1000\n"
    "probe: state=ready active=no attempts=1 rc=0 started_ns=900 finished_ns=1000 deferred=0\n"
    "irq: number=45 trigger=level-high(0x8) requested=yes enabled=yes\n"
    "chip: raw=0036672C0000 valid=yes trim_entry=3 id_gate=pass attempts=2 rc=0\n"
    "events: frames=99 touches=8 errors=0 crc_errors=0 short_reads=0 timeouts=0 transfers=99\n"
    "last_frame: len=64 hex=aa55 decode_ok=yes\n"
    "last_coords: x=412 y=908 points=2\n"
) + "".join(
    "stage T%02d: stage_name state=OK rc=0 attempts=1 deferred=0 errors=0 first_error=0 last_error=0 "
    "at_ns=%d first_error_ns=0 last_error_ns=0 detail=done\n" % (i, 1000 + i) for i in range(18)
) + "".join(
    "ladder T%02d: ladder_name status=OK errno=0 at_ns=%d first_ns=%d reason=done\n" % (i, 1000 + i, 900 + i)
    for i in range(18)
)
TOUCH_RAW = TOUCH_RAW.encode()

ANDROID_RAW = (
    "META\tformat_version\t3\n"
    "META\tboot_id\t0123456789abcdef\n"
    "META\tring_capacity\t64\n"
    "META\tring_stored\t2\n"
    "META\tprobe_exec\tREGISTERED(0)\n"
    "#AOBS\tSCHEMA\t3\n"
    "#AOBS\tSTAGE\tSTAGE\tlate-init\tmarker=androidboot.test=1\texecuted=1\texited=1\texited_nonzero=0\tcrashed=0\tmounts_ok=2\tmounts_fail=0\tlast_pid=123\tlast_ret=0\tlast_ns=555000\n"
    "#AOBS\tREC\t1\t2\tSTAGE\tlate-init\tstarted\t1\t0\tok\tcmdline\t0x2\t0\tfnv1a=deadbeef\n"
    "#AOBS\tLIFE\t7\t8\tprobe\t9\n"
    "#AOBS\tREAD_COMPLETE\tring_stored=2\tlife_used=1\twindow_overwritten=0\n").encode()


class PercentAndAvailabilityTests(unittest.TestCase):
    def test_percent_decode_strict(self):
        self.assertEqual(detail.percent_decode_bytes("a%2Fb%20c"), b"a/b c")
        self.assertEqual(detail.percent_decode_bytes("plain-._~09AZ"), b"plain-._~09AZ")
        for bad in ("bad%", "bad%2", "bad%zz", "bad%GG"):
            with self.assertRaises(ValueError):
                detail.percent_decode_bytes(bad)

    def test_availability_never_coerces_sentinels(self):
        self.assertEqual(detail.classify_availability("42"), "AVAILABLE")
        self.assertEqual(detail.classify_availability("-42"), "AVAILABLE")
        self.assertEqual(detail.classify_availability("UNKNOWN"), "UNKNOWN")
        self.assertEqual(detail.classify_availability("UNKNOWN:0"), "UNKNOWN")
        self.assertEqual(detail.classify_availability("UNAVAILABLE"), "UNAVAILABLE")
        self.assertEqual(detail.classify_availability("NOT_ENABLED"), "NOT_ENABLED")
        self.assertEqual(detail.classify_availability("NOT_READ"), "NOT_READ")
        self.assertEqual(detail.classify_availability(""), "EMPTY")
        gen = detail._generic_decoded("a=0 b=UNKNOWN:0 c=UNAVAILABLE d=not_in_this_driver e=-19 f=0x44")
        self.assertEqual(gen["values"]["a"], 0)
        for k in ("b", "c"):
            self.assertNotIn(k, gen["values"])
            self.assertIsNone(gen["fields"][k]["value"])
        self.assertEqual(gen["fields"]["b"]["availability"], "UNKNOWN")
        self.assertEqual(gen["fields"]["c"]["availability"], "UNAVAILABLE")
        self.assertEqual(gen["fields"]["e"]["value"], -19)
        self.assertEqual(gen["values"]["e"], -19)
        self.assertEqual(gen["fields"]["f"]["value"], 68)
        self.assertEqual(gen["fields"]["f"]["raw"], "0x44")


class DecoderTests(unittest.TestCase):
    def test_wdt_real_fields_and_unknown_timeleft(self):
        dec = detail.decode_wdt(WDT_RAW.decode(), {"capture_ended_ms": 250})
        s = dec["summary"]
        self.assertEqual(s["timeout_s"], 31)
        self.assertEqual(s["timeleft_s"], 7)
        self.assertEqual(s["ping_count"], 3)
        self.assertEqual(s["last_ping_ms"], 900)
        # A capture ended before the reported last ping cannot support an age.
        self.assertIsNone(s["last_ping_age_ms_derived"])
        s_after = detail.decode_wdt(WDT_RAW.decode(), {"capture_ended_ms": 950})["summary"]
        self.assertEqual(s_after["last_ping_age_ms_derived"], 50)
        self.assertEqual(s["hw_running"], 1)
        # None of the context-less sentinels become zero.
        noleft = WDT_RAW.decode().replace("timeleft=real", "timeleft=unknown").replace("timeleft_s=7", "timeleft_s=UNKNOWN:0")
        s2 = detail.decode_wdt(noleft, {})["summary"]
        self.assertIsNone(s2["timeleft_s"])
        self.assertFalse(s2["timeleft_known"])
        self.assertEqual(s2["timeout_s"], 31)
        unavailable = ("begonia-wdt-diag v1 readonly=1 source=mtk_wdt_driver registered_count=0 "
                       "timeout=UNKNOWN:0 timeout_reason=not_registered\n").replace("timeout=UNKNOWN:0", "timeout=unknown")
        s3 = detail.decode_wdt(unavailable, {})["summary"]
        self.assertFalse(s3["registered"])
        self.assertIsNone(s3["timeout_s"])
        self.assertIsNone(s3["timeleft_s"])
        self.assertIsNone(s3["last_ping_ms"])

    def test_regulator_totals_live_consumers_and_key_rails(self):
        dec = detail.decode_regulator(reg_raw(3).decode())
        s = dec["summary"]
        self.assertEqual(s["registered"], 5)
        self.assertEqual(s["total_regulators"], 5)
        self.assertEqual(s["regulators_listed"], 5)
        self.assertEqual(s["legacy_initial_consumer_supplies_declared_only"], 12)
        self.assertEqual(s["key_rails"]["vs1"], {"state": "ENABLED", "rc": 0, "enabled": True})
        self.assertEqual(s["key_rails"]["vcore"]["enabled"], False)
        self.assertEqual(s["consumer_count"], 1)
        self.assertEqual(s["real_consumers"][0]["device"], "1-001a")
        self.assertEqual(s["real_consumers"][0]["regulator"], "vs1")
        self.assertEqual(s["internal_supplies"][0]["device"], "touch-core")
        self.assertEqual(s["relation_truncated"][0]["total"], 9)
        self.assertTrue(s["end_marker_seen"])
        self.assertEqual(len(s["regulators"]), 5)
        self.assertEqual(s["regulators"][0]["consumers"][0]["device"], "1-001a")
        self.assertEqual(s["regulators"][1]["enabled"], False)

    def test_battery_vbif_ntc_and_calibration(self):
        dec = detail.decode_battery(BATTERY_RAW.decode())
        s = dec["summary"]
        self.assertEqual(s["voltage_mv"], 3975)
        self.assertEqual(s["current_uA"], -250000)
        self.assertEqual(s["current_direction"], "positive_charging")
        self.assertEqual(s["calibration"], "not_calibrated")
        self.assertFalse(s["calibrated"])
        self.assertEqual(s["soc"]["ocv_permille"], 640)
        self.assertEqual(s["soc"]["ocv_percent_derived"], 64.0)
        self.assertEqual(s["soc"]["calibration_state"], "not_calibrated")
        self.assertIsNone(s["soc"]["capacity"])
        self.assertEqual(s["soc"]["capacity_raw"], "unavailable")
        self.assertEqual(s["soc"]["charge_counter_raw"], "unavailable")
        self.assertIsNone(s["capacity"])
        self.assertEqual(s["charge_counter_raw"], "unavailable")
        self.assertEqual(s["vbif"]["nominal_mv"], 2800)
        self.assertFalse(s["vbif"]["nominal_is_measurement"])
        self.assertEqual(s["vbif"]["measured_mv"], 2742)
        self.assertEqual(s["vbif"]["measured_status"], "MEASURED_VALID")
        self.assertEqual(s["vbif"]["raw"], 0x30)
        self.assertEqual(s["ntc"]["resistance_ohm_measured"], 47000)
        self.assertEqual(s["ntc"]["temp_tenths_measured"], 310)
        self.assertEqual(s["ntc"]["temp_millidegC_measured"], 31000)
        self.assertEqual(s["ntc"]["sample_state"], "valid")
        self.assertEqual(s["adc"]["raw_adc0"], 16)
        self.assertEqual(s["adc"]["raw_adc3"], 32)
        self.assertEqual(s["ntc"]["raw_word"], 64)
        self.assertEqual(dec["fields"]["vbif_mv_measured"]["availability"], "AVAILABLE")
        vb = detail.decode_vbif(BATTERY_RAW.decode())
        self.assertEqual(vb["kind"], "vbif")
        self.assertEqual(vb["summary"]["vbif"]["measured_mv"], 2742)
        self.assertEqual(vb["summary"]["ntc"]["temp_tenths_measured"], 310)
        self.assertEqual(vb["summary"]["temperature"]["measured_milliC"], 31000)
        self.assertEqual(vb["battery_summary_ref"]["voltage_mv"], 3975)

    def test_battery_not_ready_unavailable_never_zero(self):
        dec = detail.decode_battery(BATTERY_NOT_READY.decode())
        s = dec["summary"]
        self.assertFalse(s["driver_ready"])
        self.assertFalse(s["calibrated"])
        self.assertIsNone(s["voltage_mv"])
        self.assertIsNone(s["current_uA"])
        self.assertIsNone(s["vbif"]["measured_mv"])
        self.assertEqual(s["vbif"]["measured_status"], "UNAVAILABLE")
        self.assertEqual(s["vbif"]["measured_errno"], -19)
        self.assertEqual(s["vbif"]["nominal_mv"], 2800)
        self.assertIsNone(s["ntc"]["resistance_ohm_measured"])
        self.assertIsNone(s["ntc"]["temp_tenths_measured"])
        self.assertIsNone(s["ntc"]["temp_millidegC_measured"])
        self.assertEqual(s["ntc"]["measured_status"], "UNAVAILABLE")
        self.assertEqual(s["ntc"]["measured_errno"], -19)
        self.assertNotIn("vbif_mv_measured", dec["values"])
        self.assertEqual(dec["absent"]["vbif_mv_measured"], "UNAVAILABLE")
        self.assertEqual(dec["fields"]["vbif_measured_errno"]["value"], -19)

    def test_mt6360_chip_adapter_vbus(self):
        s = detail.decode_mt6360(MT6360_RAW.decode())["summary"]
        self.assertEqual(s["chip_id"]["raw"], "0x44")
        self.assertEqual(s["chip_id"]["raw_int"], 0x44)
        self.assertEqual(s["chip_id"]["register"], "0x0300")
        self.assertEqual(s["chip_id"]["revision"], "0x2")
        self.assertTrue(s["chip_id"]["vendor_valid"])
        self.assertTrue(s["chip_id"]["proven"])
        self.assertEqual(s["i2c"]["adapter_bus"], 2)
        self.assertEqual(s["i2c"]["adapter_name"], "i2c-mt6360")
        self.assertTrue(s["i2c"]["identity_proven"])
        self.assertEqual(s["i2c"]["source"], "mt6360_pmu@i2c-2:0x34")
        self.assertTrue(s["i2c"]["read_only"])
        self.assertEqual(s["i2c"]["register_writes"], 0)
        self.assertEqual(s["vbus"]["online"], 1)
        self.assertEqual(s["vbus"]["present"], 1)
        self.assertEqual(s["vbus"]["source"], "0x3e7.bit4_chrdet_ext")
        self.assertEqual(s["usb"]["type"], "SDP")
        self.assertEqual(s["charger"]["state_name"], "charging")
        bad = detail.decode_mt6360(
            MT6360_RAW.decode().replace("chip_id_raw=0x44", "chip_id_raw=UNAVAILABLE").replace(
                "charger_online=1 ", "charger_online=UNAVAILABLE "))["summary"]
        self.assertIsNone(bad["chip_id"]["raw_int"])
        self.assertFalse(bad["chip_id"]["proven"])
        self.assertIsNone(bad["vbus"]["online"])
        self.assertEqual(bad["vbus"]["online_raw"], "UNAVAILABLE")

    def test_touch_full_ladder_coords_and_state_machine(self):
        s = detail.decode_touch(TOUCH_RAW.decode(), {})["summary"]
        self.assertEqual(s["state"], "real_touch")
        self.assertTrue(s["real_touch"])
        self.assertEqual(s["driver"], "novatek_nt36672c")
        self.assertEqual(s["chip_id"], "0x36672C")
        self.assertEqual(s["chip"]["trim"]["raw"], "0036672C0000")
        self.assertEqual(s["trim"], "3")
        self.assertEqual(s["irq"]["number"], 45)
        self.assertEqual(s["irq"]["trigger"], "level-high(0x8)")
        self.assertIs(s["irq"]["requested"], True)
        self.assertEqual(s["irq"]["requested_raw"], "yes")
        self.assertIs(s["irq"]["enabled"], True)
        self.assertEqual(s["irq"]["enabled_raw"], "yes")
        self.assertEqual(s["touch"]["points"], 2)
        self.assertEqual(s["last_coords"], {"x": 412, "y": 908, "points": 2, "none": False})
        self.assertEqual(s["stage_count"] if "stage_count" in s else len(s["stages"]), 18)
        self.assertEqual(len(s["ladder_steps"]), 18)
        self.assertEqual(s["ladder_missing"], [])
        self.assertEqual(s["events"]["frames"], 99)
        self.assertEqual(s["events"]["touches"], 8)
        # allFF at chip ID with no decode events -> derived all_ff only
        t = TOUCH_RAW.decode()
        for old, new in [
            ("driver: novatek_nt36672c", "driver: unknown_chip"),
            ("chip_id: 0x36672C valid=yes attempts=2 rc=0", "chip_id: FFFFFFFFFFFF valid=no attempts=2 rc=-19"),
            ("chip: raw=0036672C0000", "chip: raw=FFFFFFFFFFFF"),
        ]:
            t = t.replace(old, new)
        t = " ".join(t.splitlines())
        t = t.replace("events: frames=99 touches=8", "events: frames=0 touches=0")
        s2 = detail.decode_touch(t, {})["summary"]
        self.assertEqual(s2["state"], "all_ff")
        # no firmware / IRQ not triggered / unbound are explicit derived states
        t0 = TOUCH_RAW.decode().replace("firmware: novatek_nt36672c.bin", "firmware: none (not found)").replace(
            "events: frames=99 touches=8", "events: frames=0 touches=0")
        self.assertEqual(detail.decode_touch(t0.replace("\n", " "), {})["summary"]["state"], "no_firmware")
        irq0 = TOUCH_RAW.decode().replace("events: frames=99 touches=8", "events: frames=0 touches=0").replace(
            "touch: down points=2 events=17 down=1 up=0", "touch: up points=0 events=0 down=0 up=0").replace(
            "last_coords: x=412 y=908 points=2", "last_coords: none (last_points=0)")
        self.assertEqual(detail.decode_touch(irq0.replace("\n", " "), {})["summary"]["state"], "no_touch_irq_zero")
        unbound = TOUCH_RAW.decode().replace("driver: novatek_nt36672c", "driver: (none)").replace(
            "driver_bound: yes (rc=0)", "driver_bound: no (rc=-19)").replace(
            "events: frames=99 touches=8", "events: frames=0 touches=0")
        s3 = detail.decode_touch(unbound.replace("\n", " "), {})["summary"]
        self.assertIn(s3["state"], ("unbound", "probe_failed"))
        self.assertTrue(s3["state_evidence"])

    def test_touch_inline_ladder_reports_all_eighteen_including_t17_at_eof(self):
        # Regression: inline records are physical lines and the stream after
        # T17 begins with colon-less ``spi valid=`` / ``ladder_clock ``.
        # The former lookahead only accepted colon markers and lost T17.
        header = [
            "begonia_touch_diag v1 readonly=1 source=live_driver",
            "driver: novatek",
            "ladder_clock monotonic_ns=123456789 period_ns=50",
            "spi valid=1 max_frequency=1000000",
        ]
        rows = [
            "ladder T%02d: step_%02d status=%s errno=%s at_ns=%s first_ns=100 reason=%s" %
            (i, i, status, err, (i + 1) * 1000, reason)
            for i, (status, err, reason) in enumerate(
                [("PASS", "0", "ok"), ("FAIL", "-22", "probe_failed"), ("SKIP", "-95", "no_ops"),
                 ("RUNNING", "0", "in_progress"), ("UNKNOWN", "-5", "io_error")]
                + [("PASS", "0", "ok")] * 13
            )
        ]
        for raw in ("\n".join(header[:2] + rows + header[2:]) + "\n",
                    "\n".join(header[:2] + rows) + "\n"):
            s = detail.decode_touch(raw, {})["summary"]
            self.assertEqual(len(s["ladder_steps"]), 18)
            self.assertEqual(s["ladder_seen"], ["T%02d" % i for i in range(18)])
            self.assertEqual(s["ladder_missing"], [])
            self.assertEqual(s["ladder_steps"][-1]["stage"], "T17")
            self.assertEqual(s["ladder_steps"][-1]["reason"], "ok")
            self.assertTrue(s["ladder_steps"][-1]["ok"])
            self.assertEqual(s["ladder_steps"][0]["status"], "PASS")
            self.assertTrue(s["ladder_steps"][0]["ok"])
            self.assertFalse(s["ladder_steps"][1]["ok"])
            self.assertFalse(s["ladder_steps"][4]["ok"])

    def test_touch_legacy_stage_rows_keep_t17_with_following_ladder_and_newline(self):
        # The production show routine writes one legacy stage per line, then
        # a "ladder:" heading and the ladder rows.  Preserve T17 even when the
        # final captured line ends in a newline.
        raw = TOUCH_RAW.decode()
        for text in (raw, raw + "\n"):
            s = detail.decode_touch(text, {})["summary"]
            self.assertEqual(len(s["stages"]), 18)
            self.assertEqual([x["stage"] for x in s["stages"]], ["T%02d" % i for i in range(18)])
            self.assertTrue(s["stages"][-1]["name"])
            self.assertEqual(s["stages"][-1]["state"], "OK")
            self.assertEqual(s["stages"][-1]["at_ns"], 1017)
            self.assertEqual(s["stages"][-1]["detail"], "done")
            self.assertEqual(len(s["ladder_steps"]), 18)

    def test_android_obs_tab_rows_preserved(self):
        dec = detail.decode_android_obs(ANDROID_RAW.decode())
        s = dec["summary"]
        self.assertEqual(s["schema"], 3)
        self.assertEqual(s["meta"]["format_version"], "3")
        self.assertEqual(s["meta"]["probe_exec"], "REGISTERED(0)")
        self.assertEqual(s["stage_count"], 1)
        st = s["stages"][0]
        self.assertEqual(st["name"], "late-init")
        self.assertEqual(st["marker"], "androidboot.test=1")
        self.assertEqual(st["executed"], 1)
        self.assertEqual(st["exited"], 1)
        self.assertEqual(st["crashed"], 0)
        self.assertEqual(st["last_pid"], 123)
        self.assertEqual(st["last_ns"], 555000)
        self.assertEqual(s["records_count"], 1)
        self.assertEqual(s["records"][0][0], "#AOBS")
        self.assertEqual(len(s["records"][0]), 14)
        self.assertEqual(s["read_complete"]["ring_stored"], 2)
        self.assertEqual(s["read_complete"]["window_overwritten"], 0)
        self.assertEqual(s["life_count"], 1)
        self.assertIsNone(s["records_count"] and None)
        self.assertEqual(s["tab_line_count"], 10)


class WireReassemblyTests(unittest.TestCase):
    def test_v3_multi_chunk_complete_reassembles_exact_raw(self):
        raw = reg_raw(30)
        self.assertGreater(len(raw), 3 * 2048)
        lines = _detail_frames("REGULATOR_DETAIL", raw, proto=3)
        tmp, root, w = _feed(lines, proto=3, simulated=True)
        self.addCleanup(tmp.cleanup)
        live = w.live_status()
        tel = live["telemetry"]
        rec = tel["interfaces"]["REGULATOR_DETAIL"]
        self.assertEqual(rec["state"], "complete")
        self.assertTrue(rec["complete"])
        self.assertTrue(rec["assembled"])
        self.assertEqual(rec["raw"], raw.decode())
        self.assertEqual(rec["raw_length"], len(raw))
        self.assertEqual(rec["raw_sha256"], __import__("hashlib").sha256(raw).hexdigest())
        self.assertEqual(rec["chunks"]["declared_total"], 5)
        self.assertEqual(rec["chunks"]["received"], 5)
        self.assertEqual(rec["chunks"]["valid"], 5)
        self.assertEqual(rec["chunks"]["missing"], [])
        self.assertTrue(rec["chunks"]["whole_crc_ok"])
        self.assertEqual(rec["chunks"]["crc32_declared"], _crc(raw))
        self.assertEqual(len(rec["chunks"]["per_chunk"]), 5)
        self.assertTrue(all(c["crc_ok"] and c["v3_crc_ok"] for c in rec["chunks"]["per_chunk"]))
        self.assertEqual(rec["source"], "/proc/begonia_test_diag")
        self.assertEqual(rec["validity"]["flag"], "VALID")
        self.assertEqual(rec["decoded"]["summary"]["total_regulators"], 32)
        self.assertEqual(rec["decoded"]["summary"]["legacy_initial_consumer_supplies_declared_only"], 12)
        self.assertEqual(rec["decoded"]["summary"]["consumer_count"], 1)
        self.assertEqual(tel["counters"]["complete"], 1)
        self.assertTrue(tel["simulated"])
        summary = w.finalize("duration_reached")
        self.assertEqual(summary["telemetry"]["interfaces"]["REGULATOR_DETAIL"]["raw"], raw.decode())
        final = root / "session_001"
        events = [json.loads(x) for x in (final / "events.jsonl").read_text(encoding="utf-8").splitlines()]
        chunk_events = [e for e in events if e["event"] == "REGULATOR_DETAIL_CHUNK"]
        self.assertEqual(len(chunk_events), 5)
        for e in chunk_events:
            self.assertEqual(e["protocol"], 3)
            self.assertTrue(e["raw"].startswith("B3|3|"))
            self.assertTrue(e["frame"]["crc_ok"])
            self.assertIn("data", e["fields"])
        on_disk = json.loads((final / "telemetry.json").read_text(encoding="utf-8"))
        self.assertEqual(on_disk["interfaces"]["REGULATOR_DETAIL"]["raw"], raw.decode())
        upd = [json.loads(x) for x in (final / "telemetry.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertGreaterEqual(len(upd), 6)
        self.assertEqual(upd[-1]["telemetry"]["interfaces"]["REGULATOR_DETAIL"]["state"], "complete")
        self.assertIn("telemetry.jsonl", summary["files"])
        self.assertIn("telemetry.json", summary["files"])

    def test_v2_plaintext_and_out_of_order_chunks(self):
        raw = b"".join(b"%03d-abcdefgh-" % i for i in range(330))
        self.assertEqual(len(raw), 4290)
        lines = _detail_frames("ANDROID_OBS", raw, proto=2, chunk_order=[2, 0, 1])
        tmp, root, w = _feed(lines, proto=2)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["ANDROID_OBS"]
        self.assertEqual(rec["state"], "complete")
        self.assertTrue(rec["complete"])
        self.assertEqual(rec["raw"], raw.decode())
        self.assertEqual(rec["chunks"]["out_of_order"], 2)
        self.assertTrue(any("chunk_out_of_order" in x for x in rec["warnings"]))
        self.assertEqual(rec["chunks"]["missing"], [])
        self.assertTrue(all(c["v3_seq"] is None for c in rec["chunks"]["per_chunk"]))
        self.assertTrue(all(not c["v3_crc_ok"] for c in rec["chunks"]["per_chunk"]))
        summary = w.finalize("duration_reached")
        self.assertTrue(summary["telemetry"]["interfaces"]["ANDROID_OBS"]["complete"])
        events = [json.loads(x) for x in (root / "session_001" / "events.jsonl").read_text().splitlines()]
        self.assertTrue(all(e["protocol"] == 2 and e["raw"].startswith("ANDROID_OBS_")
                            for e in events if e["event"] != "HELLO"))
        self.assertEqual(len([e for e in events if e["event"] == "ANDROID_OBS_CHUNK"]), 3)

    def test_v3_bad_outer_crc_is_rejected_before_detail(self):
        raw = b"hello world " * 300
        lines = _detail_frames("WDT_DETAIL", raw, proto=3)
        # Corrupt an actual base64 payload character (not '=' padding) of the
        # first CHUNK while keeping the outer B3 CRC stale.
        parts = lines[1].decode("ascii").rstrip("\n").split("|")
        payload = parts[8]
        pos = len(payload) // 2
        payload = payload[:pos] + ("A" if payload[pos] != "A" else "B") + payload[pos + 1:]
        parts[8] = payload
        bad = ("|".join(parts) + "\n").encode("ascii")
        tmp, root, w = _feed([lines[0], bad] + lines[2:], proto=3)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["WDT_DETAIL"]
        self.assertFalse(rec["complete"])
        self.assertFalse(rec["assembled"])
        self.assertIsNone(rec["raw"])
        self.assertEqual(rec["state"], "incomplete")
        # The corrupted CHUNK is rejected before detail processing; the other
        # independently protected chunk is still valid but cannot complete.
        self.assertEqual(rec["chunks"]["valid"], rec["chunks"]["declared_total"] - 1)
        self.assertEqual(rec["chunks"]["missing"], [0])
        self.assertEqual(w.live_status()["crc_errors"], 1)

    def test_missing_chunk_is_incomplete_never_raw(self):
        raw = reg_raw(9)
        lines = _detail_frames("REGULATOR_DETAIL", raw, proto=3, omit=(1,))
        tmp, root, w = _feed(lines)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["REGULATOR_DETAIL"]
        self.assertEqual(rec["state"], "incomplete")
        self.assertFalse(rec["complete"])
        self.assertFalse(rec["assembled"])
        self.assertIsNone(rec["raw"])
        self.assertIsNone(rec["decoded"])
        self.assertEqual(rec["chunks"]["missing"], [1])
        self.assertEqual(rec["chunks"]["missing_count"], 1)
        self.assertEqual(rec["chunks"]["valid"], rec["chunks"]["declared_total"] - 1)
        self.assertFalse(rec["chunks"]["whole_crc_ok"])
        self.assertIsNone(rec["chunks"]["crc32_computed"])
        self.assertEqual(rec["chunks"]["assembled_bytes"], 0)

    def test_missing_chunk_without_end_stays_partial_after_close(self):
        raw = reg_raw(20)
        lines = _detail_frames("REGULATOR_DETAIL", raw, proto=2, omit=(2,))
        lines = lines[:-1]
        tmp, root, w = _feed(lines, proto=2)
        self.addCleanup(tmp.cleanup)
        live = w.live_status()["telemetry"]["interfaces"]["REGULATOR_DETAIL"]
        self.assertIn(live["state"], ("meta_received", "receiving"))
        self.assertIsNone(live["raw"])
        summary = w.finalize("disconnected")
        rec = summary["telemetry"]["interfaces"]["REGULATOR_DETAIL"]
        self.assertEqual(rec["state"], "invalid")
        self.assertFalse(rec["complete"])
        self.assertFalse(rec["assembled"])
        self.assertIsNone(rec["raw"])
        self.assertTrue(any("missing_end" in e for e in rec["errors"]))
        self.assertIn(2, rec["chunks"]["missing"])

    def test_duplicate_chunk_invalidates(self):
        raw = reg_raw(9)
        lines = _detail_frames("REGULATOR_DETAIL", raw, proto=3, duplicate=0)
        tmp, root, w = _feed(lines)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["REGULATOR_DETAIL"]
        self.assertEqual(rec["state"], "invalid")
        self.assertFalse(rec["complete"])
        self.assertFalse(rec["assembled"])
        self.assertIsNone(rec["raw"])
        self.assertEqual(rec["chunks"]["duplicates"][0]["seq"], 0)
        self.assertTrue(any("duplicate_chunk:0" in e for e in rec["errors"]))
        self.assertEqual(rec["chunks"]["rejected"], 1)

    def test_per_chunk_bad_crc_invalidates(self):
        raw = reg_raw(9)
        lines = _detail_frames("REGULATOR_DETAIL", raw, proto=3, mutate_crc=("chunk", 1))
        tmp, root, w = _feed(lines)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["REGULATOR_DETAIL"]
        self.assertEqual(rec["state"], "invalid")
        self.assertFalse(rec["complete"])
        self.assertFalse(rec["assembled"])
        self.assertIsNone(rec["raw"])
        self.assertEqual(rec["chunks"]["bad_crc"], [1])
        self.assertTrue(any("chunk_crc_mismatch:seq=1" in e for e in rec["errors"]))
        bad = [c for c in rec["chunks"]["per_chunk"] if c["seq"] == 1][0]
        self.assertFalse(bad["crc_ok"])
        self.assertNotEqual(bad["declared_crc32"], bad["computed_crc32"])

    def test_whole_crc_mismatch_invalidates_even_if_chunks_ok(self):
        raw = reg_raw(9)
        wrong = "%08x" % ((int(_crc(raw), 16) ^ 0x1234) & 0xFFFFFFFF)
        # Both META and every CHUNK repeat the (wrong) whole CRC, so only the
        # final computed whole CRC can catch the corruption.
        def meta_mut(m):
            return m.replace("total_crc32=" + _crc(raw), "total_crc32=" + wrong)
        lines = _detail_frames("REGULATOR_DETAIL", raw, proto=2)
        lines = [line.replace(_crc(raw).encode(), wrong.encode()) for line in lines]
        tmp, root, w = _feed(lines, proto=2)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["REGULATOR_DETAIL"]
        self.assertEqual(rec["state"], "invalid")
        self.assertFalse(rec["complete"])
        self.assertFalse(rec["assembled"])
        self.assertIsNone(rec["raw"])
        self.assertFalse(rec["chunks"]["whole_crc_ok"])
        self.assertEqual(rec["chunks"]["crc32_declared"], wrong)
        self.assertEqual(rec["chunks"]["crc32_computed"], _crc(raw))
        self.assertTrue(all(c["crc_ok"] for c in rec["chunks"]["per_chunk"]))
        self.assertTrue(any("whole_crc_mismatch" in e for e in rec["errors"]))

    def test_truncated_capture_assembled_but_never_complete(self):
        raw = BATTERY_RAW[:1500]
        lines = _detail_frames("BATTERY_DETAIL", raw, proto=3, validity="TRUNCATED", truncated=1)
        tmp, root, w = _feed(lines)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["BATTERY_DETAIL"]
        self.assertEqual(rec["state"], "truncated")
        self.assertFalse(rec["complete"])
        self.assertTrue(rec["assembled"])
        self.assertTrue(rec["truncated"])
        self.assertEqual(rec["validity"]["flag"], "TRUNCATED")
        self.assertFalse(rec["validity"]["capture_complete"])
        self.assertFalse(rec["validity"]["device_complete"])
        self.assertFalse(rec["validity"]["valid"])
        self.assertEqual(rec["raw"], raw.decode())
        self.assertEqual(rec["chunks"]["assembled_bytes"], len(raw))
        self.assertEqual(rec["chunks"]["declared_bytes"], 1500)
        self.assertEqual(rec["decoded"]["summary"]["voltage_mv"], 3975)

    def test_read_error_and_incomplete_capture_not_complete(self):
        raw = reg_raw(0)
        lines = _detail_frames("REGULATOR_DETAIL", raw, proto=2, validity="READ_ERROR", capture_complete=0)
        tmp, root, w = _feed(lines, proto=2)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["REGULATOR_DETAIL"]
        self.assertEqual(rec["state"], "read_error")
        self.assertFalse(rec["complete"])
        self.assertTrue(rec["assembled"])
        self.assertEqual(rec["raw"], raw.decode())
        # END complete=0 despite VALID wording in META: capture is not clean.
        raw2 = WDT_RAW
        lines2 = _detail_frames("WDT_DETAIL", raw2, proto=3,
                                end_override=lambda e: e.replace(" complete=1 ", " complete=0 "))
        w2 = collector.SessionWriter(Path(tempfile.mkdtemp(prefix="p329_detail_")), 1, "TEST-PORT", 115200)
        w2.feed((HELLO_V3).encode())
        for line in lines2:
            w2.feed(line)
        rec2 = w2.live_status()["telemetry"]["interfaces"]["WDT_DETAIL"]
        self.assertFalse(rec2["complete"])
        self.assertEqual(rec2["state"], "incomplete")
        self.assertFalse(rec2["validity"]["device_complete"])
        self.assertFalse(rec2["validity"]["valid"])
        self.assertIsNone(rec2["raw"])
        w2.discard()

    def test_oversize_declared_total_len_and_chunks_bounded(self):
        big = 256 * 1024 + 1
        raw = b"A"
        lines = _detail_frames("REGULATOR_DETAIL", raw, proto=3, meta_override=lambda m: m.replace(
            "total_len=%d" % len(raw), "total_len=%d" % big))
        tmp, root, w = _feed(lines[:1])
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["REGULATOR_DETAIL"]
        self.assertEqual(rec["state"], "oversize")
        self.assertFalse(rec["complete"])
        self.assertFalse(rec["assembled"])
        self.assertIsNone(rec["raw"])
        self.assertTrue(any("declared_oversize" in e for e in rec["errors"]))
        self.assertEqual(rec["chunks"]["valid"], 0)
        # Feed a flood of chunks/decoded after oversize: bounded, no raw.
        for i in range(200):
            inner = ("REGULATOR_DETAIL_CHUNK proto=3 readonly=1 xfer=x42 seq=%d count=999 offset=0 len=1 "
                     "crc32=00000000 total_len=%d total_crc32=00000000 encoding=base64 data=QQ==\n" % (i, big))
            w.feed(_b3(inner, "REGULATOR_DETAIL_CHUNK", 500 + i).encode())
        rec2 = w.live_status()["telemetry"]["interfaces"]["REGULATOR_DETAIL"]
        self.assertEqual(rec2["chunks"]["valid"], 0)
        self.assertEqual(rec2["chunks"]["received"], 0)
        self.assertIsNone(rec2["raw"])
        summary = w.finalize("duration_reached")
        self.assertEqual(summary["telemetry"]["interfaces"]["REGULATOR_DETAIL"]["state"], "oversize")

    def test_zero_chunk_oversize_and_chunk_size_bounds(self):
        for override in (lambda m: m.replace("chunk_size=2048", "chunk_size=999999"),
                         lambda m: m.replace("chunks=0", "chunks=129")):
            lines = _detail_frames("MT6360", b"", proto=3, validity="EMPTY", present=1, errno=0,
                                   meta_override=override)
            tmp, root, w = _feed(lines[:1])
            rec = w.live_status()["telemetry"]["interfaces"]["MT6360"]
            self.assertEqual(rec["state"], "oversize")
            self.assertIsNone(rec["raw"])
            w.discard()
            tmp.cleanup()

    def test_empty_valid_and_absent_are_distinct_from_invalid(self):
        empty = _detail_frames("MT6360", b"", proto=3, validity="EMPTY", present=1, errno=0)
        tmp, root, w = _feed(empty)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["MT6360"]
        self.assertEqual(rec["state"], "empty")
        self.assertTrue(rec["complete"])
        self.assertTrue(rec["assembled"])
        self.assertEqual(rec["raw"], "")
        self.assertEqual(rec["chunks"]["declared_total"], 0)
        self.assertEqual(rec["chunks"]["whole_crc_ok"], True)
        self.assertEqual(rec["chunks"]["crc32_computed"], "00000000")
        self.assertEqual(rec["decoded"]["summary"]["chip_id"]["raw"], None)
        absent = _detail_frames("MT6360", b"", proto=3, validity="ABSENT", present=0, errno=-2)
        tmp2, root2, w2 = _feed(absent)
        self.addCleanup(tmp2.cleanup)
        rec2 = w2.live_status()["telemetry"]["interfaces"]["MT6360"]
        self.assertEqual(rec2["state"], "absent")
        self.assertFalse(rec2["complete"])
        self.assertFalse(rec2["present"])
        self.assertEqual(rec2["errno"], -2)
        self.assertEqual(rec2["validity"]["flag"], "ABSENT")
        self.assertIsNone(rec2["decoded"])
        self.assertIsNone(rec2["raw"])

    def test_end_meta_mismatch_invalidates(self):
        raw = WDT_RAW
        lines = _detail_frames("WDT_DETAIL", raw, proto=3, end_override=lambda e: e.replace("total_len=%d" % len(raw), "total_len=999"))
        tmp, root, w = _feed(lines)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["WDT_DETAIL"]
        self.assertEqual(rec["state"], "invalid")
        self.assertFalse(rec["complete"])
        self.assertFalse(rec["assembled"])
        self.assertIsNone(rec["raw"])
        self.assertTrue(any("end_meta_mismatch:total_len" in e for e in rec["errors"]))

    def test_v2_proto_claim_inside_v3_is_invalid(self):
        raw = WDT_RAW
        lines = _detail_frames("WDT_DETAIL", raw, proto=3)
        # The inner payload changed, so the outer B3 CRC is recomputed: the
        # frame reaches the detail stream and is rejected there as a mismatch.
        inner = base64.b64decode(lines[0].decode().split("|")[-1].strip()).decode("utf-8")
        inner = inner.replace("proto=3", "proto=2", 1)
        lines[0] = _b3(inner, "WDT_DETAIL_META", 50).encode()
        tmp, root, w = _feed(lines)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["WDT_DETAIL"]
        self.assertFalse(rec["complete"])
        self.assertFalse(rec["assembled"])
        self.assertIsNone(rec["raw"])
        self.assertTrue(rec["errors"])  # BAD_FRAME outer CRC or proto mismatch inside stream
        self.assertTrue(w.live_status()["crc_errors"] >= 1 or any("proto_mismatch" in e for e in rec["errors"]))

    def test_proto_mismatch_v3_inner_reaches_stream(self):
        raw = WDT_RAW
        # Build raw lines then wrap with proto field forged to 2 while valid B3.
        lines = _detail_frames("WDT_DETAIL", raw, proto=3)
        meta = lines[0].decode().split("|")[-1].strip()
        inner = base64.b64decode(meta).decode("utf-8").replace("proto=3", "proto=2", 1)
        lines[0] = _b3(inner, "WDT_DETAIL_META", 50).encode()
        tmp, root, w = _feed(lines)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["WDT_DETAIL"]
        self.assertTrue(any("proto_mismatch" in e for e in rec["errors"]))
        self.assertFalse(rec["complete"])
        self.assertFalse(rec["assembled"])
        self.assertIsNone(rec["raw"])


class LegacyCompatibilityTests(unittest.TestCase):
    def test_legacy_text_regulator_single_frame(self):
        text = ("key_rails vs1=ENABLED vs1_rc=0 vs2=UNKNOWN vs2_rc=-19 vcore=DISABLED vcore_rc=0 "
                "note=old_firmware")
        frame = "REGULATOR proto=2 readonly=1 reason=cmd source=/sys/kernel/debug/regulator/regulator_summary present=1 len=%d text=%s\n" % (len(text), text)
        tmp, root, w = _feed([frame.encode()], proto=2)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["REGULATOR"]
        self.assertEqual(rec["transport"], "legacy_text")
        self.assertEqual(rec["validity"]["flag"], "LEGACY_TEXT")
        self.assertTrue(rec["validity"]["legacy_no_crc"])
        self.assertIsNone(rec["errno"])
        self.assertTrue(rec["complete"])
        self.assertEqual(rec["raw"], frame.split("text=", 1)[1].rstrip("\n"))
        self.assertEqual(rec["decoded"]["summary"]["key_rails"]["vs2"], {"state": "UNKNOWN", "rc": -19, "enabled": None})
        self.assertEqual(rec["decoded"]["summary"]["key_rails"]["vcore"]["enabled"], False)
        self.assertEqual(rec["chunks"]["crc32_computed"], None)
        w.finalize("duration_reached")
        events = [json.loads(x) for x in (Path(root) / "session_001" / "events.jsonl").read_text().splitlines()]
        self.assertEqual([e["event"] for e in events if e["event"] != "HELLO"], ["REGULATOR"])
        states = w.live_status()["telemetry"]["states"]
        self.assertEqual(states["REGULATOR"], "complete")
        self.assertEqual(states["REGULATOR_DETAIL"], "not_requested")

    def test_legacy_text_unavailable_and_missing_chunks(self):
        unavailable = "BATTERY proto=2 readonly=1 reason=cmd source=/sys/class/power_supply/battery/uevent present=0 len=0 text=unavailable\n"
        tmp, root, w = _feed([unavailable.encode()], proto=2)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["BATTERY"]
        self.assertEqual(rec["transport"], "legacy_text")
        self.assertFalse(rec["complete"])
        self.assertEqual(rec["state"], "unavailable")
        self.assertFalse(rec["present"])
        self.assertEqual(rec["raw"], "unavailable")
        # old init chunked text: one chunk of two missing -> never reassembled
        c0 = "REGULATOR proto=2 readonly=1 reason=cmd source=/proc/begonia_regulator_diag present=1 len=20 chunks=2 chunk=0 total_chars=20 truncated=0 text=key_rails vs1=ENABLED\n"
        c2 = "REGULATOR proto=2 readonly=1 reason=cmd source=/proc/begonia_regulator_diag present=1 len=20 chunks=2 chunk=1 total_chars=20 truncated=0 text= trailing text\n"
        tmp2, root2, w2 = _feed([c0.encode()], proto=2)
        self.addCleanup(tmp2.cleanup)
        rec2 = w2.live_status()["telemetry"]["interfaces"]["REGULATOR"]
        self.assertEqual(rec2["state"], "receiving")
        self.assertFalse(rec2["complete"])
        self.assertIsNone(rec2["raw"])
        self.assertEqual(rec2["chunks"]["missing"], [1])
        self.assertEqual(rec2["chunks"]["declared_total"], 2)
        summary = w2.finalize("duration_reached")
        rec3 = summary["telemetry"]["interfaces"]["REGULATOR"]
        self.assertEqual(rec3["state"], "receiving")
        self.assertFalse(rec3["complete"])
        self.assertTrue(any("legacy_missing_chunks" in x for x in rec3["warnings"]))
        self.assertIsNone(rec3["raw"])

    def test_legacy_text_chunked_complete_and_truncated(self):
        part0 = "key_rails vs1=ENABLED vs1_rc=0 "
        part1 = "vs2=DISABLED vs2_rc=0 vcore=ENABLED vcore_rc=0"
        total = part0 + part1
        frames = []
        for idx, part in enumerate((part0, part1)):
            frames.append(("REGULATOR proto=2 readonly=1 reason=cmd source=/proc/begonia_regulator_diag present=1 len=%d chunks=2 chunk=%d total_chars=%d truncated=0 text=%s\n" % (len(total), idx, len(total), part)).encode())
        tmp, root, w = _feed(frames, proto=2)
        self.addCleanup(tmp.cleanup)
        rec = w.live_status()["telemetry"]["interfaces"]["REGULATOR"]
        self.assertTrue(rec["complete"])
        self.assertEqual(rec["raw"], total)
        self.assertEqual(rec["decoded"]["summary"]["key_rails"]["vs1"]["state"], "ENABLED")
        self.assertEqual(rec["chunks"]["missing"], [])
        trunc = [("WATCHDOG proto=2 readonly=1 reason=cmd source=/proc/begonia_wakeup_diag present=1 len=5 chunks=2 chunk=0 total_chars=5 truncated=1 text=state=RUNNING\n").encode()]
        tmp2, root2, w2 = _feed(trunc, proto=2)
        self.addCleanup(tmp2.cleanup)
        # WATCHDOG with text is not a real structured status; it must not be complete.
        rec2 = w2.live_status()["telemetry"]["interfaces"]["WATCHDOG"]
        self.assertFalse(rec2["complete"])
        self.assertEqual(rec2["state"], "truncated")

    def test_legacy_structured_watchdog_and_old_android_proc_frames_untouched(self):
        frame = "WATCHDOG proto=2 readonly=1 state=RUNNING identity=upstream-mtk timeleft=UNKNOWN keepalive=3\n"
        android = ["ANDROID proto=2 readonly=1 source=/proc/begonia_android_diag present=1 stream=1\n",
                   "ANDROID_LINE proto=2 readonly=1 seq=1 text=rows=2\n",
                   "ANDROID_END proto=2 readonly=1 lines=1 bytes=9 errno=0\n"]
        tmp, root, w = _feed([frame.encode()] + [x.encode() for x in android], proto=2)
        self.addCleanup(tmp.cleanup)
        live = w.live_status()
        rec = live["telemetry"]["interfaces"]["WATCHDOG"]
        self.assertEqual(rec["transport"], "legacy_structured")
        self.assertEqual(rec["validity"]["flag"], "LEGACY_STRUCTURED")
        self.assertTrue(rec["complete"])
        self.assertEqual(rec["decoded"]["kind"], "wdt_legacy")
        self.assertEqual(rec["decoded"]["summary"]["state"], "RUNNING")
        self.assertIsNone(rec["decoded"]["summary"]["timeout_s"])
        self.assertNotIn("ANDROID", live["telemetry"]["interfaces"])
        self.assertEqual(live["event_counts"].get("ANDROID_LINE"), 1)
        summary = w.finalize("duration_reached")
        self.assertEqual(summary["telemetry"]["interfaces"]["WATCHDOG"]["decoded"]["summary"]["identity"], "upstream-mtk")

    def test_new_detail_and_legacy_regulator_coexist(self):
        legacy = "REGULATOR proto=2 readonly=1 reason=cmd source=/sys/kernel/debug/regulator/regulator_summary present=1 len=5 text=hello\n"
        lines = [legacy.encode()] + _detail_frames("REGULATOR_DETAIL", reg_raw(0), proto=3)
        tmp, root, w = _feed(lines)
        self.addCleanup(tmp.cleanup)
        tel = w.live_status()["telemetry"]
        self.assertTrue(tel["interfaces"]["REGULATOR"]["complete"])
        self.assertEqual(tel["interfaces"]["REGULATOR"]["raw"].strip(), "hello")
        self.assertTrue(tel["interfaces"]["REGULATOR_DETAIL"]["complete"])
        self.assertEqual(tel["interfaces"]["REGULATOR_DETAIL"]["decoded"]["summary"]["total_regulators"], 2)
        self.assertEqual(tel["counters"]["complete"], 2)


class OldInitUnsupportedTests(unittest.TestCase):
    def test_unsupported_err_keeps_stage_moving_and_is_diagnosed(self):
        plan = collector.build_command_plan(preset="detail", protocol="3")
        self.assertEqual([s["name"] for s in plan["stages"]], ["detail"])
        self.assertEqual(len(plan["commands"]), 7)
        events = []
        q = collector.CommandQueue(plan, timeout=5.0, on_record=events.append)
        now = 10.0
        done = []
        for _ in range(7):
            it = q.next_send(now)
            self.assertIsNotNone(it)
            q.mark_sent(it, now)
            actor = q.on_frame("ERR", now + 0.01, fields={"code": "UNSUPPORTED_COMMAND", "readonly": "1", "bad_cmds": "1"})
            self.assertIs(actor, it)
            done.append((it["command"], it["result"]))
            self.assertTrue(it["timed_out"] is False)
            now += 0.02
        self.assertEqual(done, [(c, "unsupported") for c in detail.DETAIL_COMMANDS])
        self.assertIsNone(q.next_send(now))
        st = q.status()
        self.assertEqual(st["results"], {"unsupported": 7})
        self.assertEqual(st["timeout_classification"]["unsupported"], 7)
        self.assertEqual(st["timeout_classification"]["timeout"], 0)
        self.assertEqual(len(st["stages"]), 1)
        self.assertTrue(st["stages"][0]["completed"])
        self.assertTrue(st["stages"][0]["finished"])
        self.assertNotIn("timeout", [e for e in events if e["event"] == "command_timeout"])
        self.assertEqual(len([e for e in events if e["event"] == "command_unsupported"]), 7)

    def test_other_err_does_not_mark_unsupported(self):
        plan = collector.build_command_plan(preset="detail", protocol="3")
        q = collector.CommandQueue(plan, timeout=5.0)
        it = q.next_send(0.0)
        q.mark_sent(it, 0.0)
        self.assertIsNone(q.on_frame("ERR", 0.1, fields={"code": "BUSY"}))
        self.assertEqual(it["result"], "awaiting_response")
        # old legacy auto still records plain ERR as a response to an unknown queue-less command? no queue here.

    def test_old_init_preset_continues_after_old_commands_then_detail(self):
        # A mixed-stage plan: old command responds normally, then detail commands
        # all get UNSUPPORTED; the remaining original stages still run.
        plan = collector.build_command_plan(preset="power", protocol="3")
        plan2 = collector.build_command_plan(preset="full", protocol="3")
        self.assertEqual([s["name"] for s in plan2["stages"]], ["minimal", "system", "power", "touch", "extras", "detail"])
        self.assertEqual([c for c in plan2["commands"] if c in detail.DETAIL_COMMANDS], list(detail.DETAIL_COMMANDS))
        for old in ("minimal", "system", "power", "touch", "extras"):
            self.assertNotIn(detail.DETAIL_COMMANDS[0], collector.COMMAND_PRESETS[old])
        self.assertEqual(collector.COMMAND_PRESETS["power"], ["BATTERY", "THERMAL"])
        q = collector.CommandQueue(plan2, timeout=5.0)
        now = 0.0
        results = {}
        for _ in plan2["commands"]:
            it = q.next_send(now)
            self.assertIsNotNone(it)
            q.mark_sent(it, now)
            if it["command"] in detail.DETAIL_COMMANDS:
                q.on_frame("ERR", now + 0.01, fields={"code": "UNSUPPORTED_COMMAND", "readonly": "1"})
            else:
                q.on_frame(collector.command_response_types(it["command"])[0], now + 0.01)
            results[it["command"]] = it["result"]
            now += 0.02
        st = q.status()
        self.assertEqual(st["results"].get("response"), 16)
        self.assertEqual(st["results"].get("unsupported"), 7)
        self.assertEqual(st["results"].get("timeout"), None)
        self.assertTrue(all(results[c] == "unsupported" for c in detail.DETAIL_COMMANDS))
        self.assertEqual(st["last_successful_stage"], "extras")
        self.assertTrue(all(s["completed"] for s in st["stages"]))

    def test_writer_marks_unsupported_interface_and_session_survives(self):
        tmpdir = tempfile.TemporaryDirectory(prefix="p329_detail_")
        root = Path(tmpdir.name)
        self.addCleanup(tmpdir.cleanup)
        w = collector.SessionWriter(root, 1, "TEST-PORT", 115200)
        self.addCleanup(w.discard)
        w.feed(HELLO_V3.encode())
        plan = collector.build_command_plan(preset="detail", protocol="3")
        w.arm_command_queue(plan, timeout=5.0, stage_interval=0.0)
        it = w.command_queue.next_send(time.monotonic())
        w.command_queue.mark_sent(it, time.monotonic())
        w.record_tx(it["command"])
        w.feed(b"ERR code=UNSUPPORTED_COMMAND readonly=1 bad_cmds=7\n")
        live = w.live_status()
        self.assertEqual(live["commands"]["results"].get("unsupported"), 1)
        rec = live["telemetry"]["interfaces"]["WDT_DETAIL"]
        self.assertEqual(rec["state"], "unsupported")
        self.assertEqual(rec["unsupported"]["code"], "UNSUPPORTED_COMMAND")
        self.assertIsNone(rec["raw"])
        self.assertIsNone(rec["decoded"])
        self.assertFalse(rec["complete"])
        self.assertIsInstance(live["telemetry"]["interfaces"]["REGULATOR_DETAIL"], dict)
        self.assertEqual(len(live["telemetry"]["interfaces"]), 7)
        nxt = w.command_queue.next_send(time.monotonic() + 0.01)
        self.assertEqual(nxt["command"], "REGULATOR_DETAIL")
        self.assertEqual(live["event_counts"], {"HELLO": 1, "ERR": 1})
        summary = w.finalize("duration_reached")
        self.assertFalse(summary["simulated"])
        self.assertEqual(summary["telemetry"]["interfaces"]["WDT_DETAIL"]["state"], "unsupported")


class ReplaySurfaceTests(unittest.TestCase):
    def _write_transcript(self, path, proto, commands):
        lines = [HELLO_V3 if proto == 3 else HELLO_V2]
        for idx, cmd in enumerate(commands):
            lines.extend(line.decode("ascii") for line in _detail_frames(cmd, [WDT_RAW, reg_raw(1), BATTERY_RAW, MT6360_RAW, BATTERY_RAW, TOUCH_RAW, ANDROID_RAW][idx], proto=proto))
        path.write_text("".join(lines), encoding="ascii")

    def test_replay_v2_produces_latest_telemetry_live_status_and_summary(self):
        with tempfile.TemporaryDirectory(prefix="p329_replay_") as td:
            base = Path(td)
            tr = base / "transcript.txt"
            self._write_transcript(tr, 2, list(detail.DETAIL_COMMANDS))
            out = base / "out"
            args = argparse.Namespace(input=[str(tr)], out=str(out), baud=115200, chunk_size=37, simulated=True)
            rc, out_path = collector.replay(args)
            self.assertEqual(rc, 0)
            latest = json.loads((out / "latest_telemetry.json").read_text(encoding="utf-8"))
            self.assertEqual(latest["schema"], detail.LATEST_TELEMETRY_SCHEMA)
            self.assertEqual(latest["version"], collector.VERSION)
            self.assertEqual(latest["mode"], "replay")
            self.assertTrue(latest["finished"])
            self.assertTrue(latest["simulated"])
            self.assertEqual(latest["evidence_class"], "SIMULATED")
            self.assertTrue(latest["telemetry"]["simulated"])
            self.assertEqual(list(latest["interfaces"].keys())[:7], list(detail.DETAIL_COMMANDS))
            for k in detail.DETAIL_COMMANDS:
                rec = latest["interfaces"][k]
                self.assertEqual(rec["state"], "complete", (k, rec["errors"], rec["state"]))
                self.assertTrue(rec["complete"])
                self.assertTrue(rec["raw"])
                self.assertIsNotNone(rec["decoded"])
                self.assertTrue(rec["simulated"])
                for field in ("source", "present", "errno", "timestamp_unit", "timestamp_clock", "validity", "raw",
                              "decoded", "truncated", "complete", "received" if False else "chunks"):
                    self.assertIn(field, rec)
            self.assertEqual(latest["interfaces"]["WDT_DETAIL"]["decoded"]["summary"]["timeout_s"], 31)
            self.assertEqual(latest["interfaces"]["WDT_DETAIL"]["decoded"]["summary"]["ping_count"], 3)
            self.assertEqual(latest["interfaces"]["BATTERY_DETAIL"]["decoded"]["summary"]["voltage_mv"], 3975)
            self.assertEqual(latest["interfaces"]["VBIF"]["decoded"]["summary"]["vbif"]["measured_mv"], 2742)
            self.assertEqual(latest["interfaces"]["MT6360"]["decoded"]["summary"]["chip_id"]["raw"], "0x44")
            self.assertEqual(latest["interfaces"]["TOUCH_DETAIL"]["decoded"]["summary"]["state"], "real_touch")
            self.assertEqual(latest["interfaces"]["ANDROID_OBS"]["decoded"]["summary"]["meta"]["boot_id"], "0123456789abcdef")
            ls = json.loads((out / "live_status.json").read_text(encoding="utf-8"))
            self.assertEqual(ls["schema"], collector.LIVE_STATUS_SCHEMA)
            self.assertTrue(ls["simulated"])
            self.assertIn("latest_telemetry", ls)
            self.assertEqual(ls["latest_telemetry"]["schema"], detail.LATEST_TELEMETRY_SCHEMA)
            self.assertEqual(ls["latest_telemetry"]["path"], "latest_telemetry.json")
            sess = ls["sessions"][0]
            self.assertTrue(sess["simulated"])
            self.assertIn("telemetry", sess)
            self.assertEqual(sess["telemetry"]["interfaces"]["WDT_DETAIL"]["raw"], sess["telemetry"]["interfaces"]["WDT_DETAIL"]["raw"])
            self.assertIsInstance(sess["t0_mono_s"], float)
            self.assertIsInstance(sess["accepted_mono_s"], float)
            self.assertIsInstance(sess["handshake"]["hello_mono_s"], float)
            manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
            self.assertTrue(manifest["simulated"])
            self.assertEqual(manifest["evidence_class"], "SIMULATED")
            self.assertEqual(manifest["detail_telemetry_schema"], detail.DETAIL_SCHEMA)
            self.assertEqual(manifest["latest_telemetry_path"], "latest_telemetry.json")
            self.assertEqual(manifest["detail_commands"], list(detail.DETAIL_COMMANDS))
            self.assertIn("session_001/telemetry.jsonl", manifest["files"])
            self.assertIn("session_001/telemetry.json", manifest["files"])
            self.assertIn("latest_telemetry.json", manifest["files"])
            self.assertIn("live_status.json", manifest["files"])
            import hashlib
            for rel in ("latest_telemetry.json", "live_status.json"):
                self.assertEqual(manifest["files"][rel]["sha256"], hashlib.sha256((out / rel).read_bytes()).hexdigest())
            self.assertFalse(manifest["files"].get("latest_telemetry.json", {}).get("sha256", "") == "")
            summary = json.loads((out / "session_001" / "session_summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["telemetry"]["interfaces"]["TOUCH_DETAIL"]["state"], "complete")
            self.assertEqual(summary["simulated"], True)

    def test_replay_v3_not_marked_real_unless_flag_or_hello_simulated(self):
        with tempfile.TemporaryDirectory(prefix="p329_replay_") as td:
            base = Path(td)
            tr = base / "transcript.txt"
            self._write_transcript(tr, 3, list(detail.DETAIL_COMMANDS))
            out = base / "out"
            args = argparse.Namespace(input=[str(tr)], out=str(out), baud=115200, chunk_size=37)
            rc, out_path = collector.replay(args)
            self.assertEqual(rc, 0)
            latest = json.loads((out / "latest_telemetry.json").read_text(encoding="utf-8"))
            self.assertFalse(latest["simulated"])
            self.assertEqual(latest["evidence_class"], "REAL_DEVICE")
            self.assertEqual(latest["interfaces"]["REGULATOR_DETAIL"]["state"], "complete")
            self.assertIn("raw", latest["interfaces"]["REGULATOR_DETAIL"])
            self.assertNotIn("simulated_pending", json.dumps(latest))

    def test_no_detail_frames_yields_all_not_requested(self):
        with tempfile.TemporaryDirectory(prefix="p329_") as td:
            t = detail.empty_telemetry()
            self.assertEqual(len(t["interfaces"]), 7)
            self.assertTrue(all(v["state"] == "not_requested" for v in t["interfaces"].values()))
            latest = detail.make_latest_telemetry(t, mode="replay", out_dir=td, finished=True, exit_code=0)
            self.assertEqual(latest["schema"], detail.LATEST_TELEMETRY_SCHEMA)
            self.assertEqual(latest["interfaces"], latest["telemetry"]["interfaces"])
            self.assertEqual(len(latest["interfaces"]), 7)


if __name__ == "__main__":
    unittest.main()
