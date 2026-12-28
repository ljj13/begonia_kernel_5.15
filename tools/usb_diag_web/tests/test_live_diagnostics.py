"""P3-C.29: truthful projection of production wire snapshots and Collector files."""
import base64
import copy
import json
import sys
import tempfile
import time
import unittest
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import diagnostics as diag
import server as web


def wire(state, command, text, xfer="x1", **overrides):
    """Build the documented META/CHUNK/END events, not a fabricated device reading."""
    raw = text.encode("utf-8")
    crc = "%08x" % (zlib.crc32(raw) & 0xffffffff)
    meta = {"readonly": "1", "xfer": xfer, "source": "/proc/test", "present": "1", "errno": "0",
            "started_ms": "10", "ended_ms": "20", "validity": "VALID", "capture_complete": "1",
            "complete": "1", "truncated": "0", "total_len": str(len(raw)), "total_crc32": crc,
            "chunks": "1", "chunk_size": "2048"}
    meta.update(overrides)
    stamp = {"event": command + "_META", "host_time": "2026-12-26T04:00:00Z", "session": 1, "line_no": 1}
    diag.ingest(state, command + "_META", meta, stamp)
    chunk = {"xfer": xfer, "seq": "0", "count": "1", "offset": "0", "len": str(len(raw)), "crc32": crc,
             "total_len": str(len(raw)), "total_crc32": crc, "data": base64.b64encode(raw).decode("ascii")}
    diag.ingest(state, command + "_CHUNK", chunk, dict(stamp, event=command + "_CHUNK"))
    end = dict(meta, chunks_sent="1", decoded_records="1", decoded_skipped="0")
    diag.ingest(state, command + "_END", end, dict(stamp, event=command + "_END", host_time="2026-12-26T04:00:01Z"))


def metric(section, key):
    return next(m for m in section["metrics"] if m["key"] == key)


WDT = """begonia-wdt-diag v1 readonly=1 source=mtk_wdt_driver binding=unavailable registered_count=0 timeout=unknown timeout_reason=not_registered timeleft=unknown timeleft_reason=not_registered count=unknown count_reason=not_registered last_ping=unknown
begonia-wdt-values v1 readonly=1 registered_count=0 timeout_s=UNKNOWN timeleft_s=UNKNOWN pings=UNKNOWN hw_running=UNKNOWN active=UNKNOWN
"""
REG = """begonia-regulator-diag v1 readonly=1 source=live_regulator_core registered=4 legacy_registered_events=2 legacy_initial_consumer_supplies=7 legacy_always_on=3
audit enabled=4 disabled=0 failed=0
key_rails vs1=ENABLED vs1_rc=0 vs2=UNAVAILABLE vs2_rc=-19 vcore=ENABLED vcore_rc=0
regulator index=2 name=vs2 enabled=UNAVAILABLE use_count=0 open_count=0 bypass_count=0 state=UNKNOWN audit_enabled=unknown
relation regulator=vs1 supply=vs1 device=usb@1 kind=external_consumer enable_count=1
relation regulator=vcore supply=vs1 device=internal kind=internal_supply enable_count=2
relation_truncated regulator=vs1 shown=1 total=9
END
"""
BAT = """driver=begonia_battery version=3 calibration=not_calibrated reason=no_proven_ocv_temperature_compensation_or_production_CAR_seed raw_adc0_word=0x0123 raw_adc0=0x123 adc_rdy=1 voltage_mv=3900 voltage_quality=nominal_conversion raw_adc3_word=0x111 raw_adc3=0x111 bat_temp_rdy=1 temp_tenths_nominal=250 current_uA=-12345 current_direction=negative_discharging ocv_estimate_permille=550 ocv_quality=provisional_raw_voltage_no_temp_comp coulomb_estimate_permille=480 coulomb_quality=uncalibrated_diagnostic_only raw_car=1234 CAPACITY=unavailable CHARGE_COUNTER=unavailable
vbif_raw_word=0x0123 vbif_raw=0x123 vbif_rdy=1 vbif_mv_measured=UNAVAILABLE vbif_measured_status=UNAVAILABLE vbif_measured_errno=-19 vbif_mv_nominal=2800 vbif_nominal_quality=nominal_fixed_2800mV_model_not_a_reading ntc_resistance_ohm_measured=UNAVAILABLE temp_tenths_measured=UNAVAILABLE ntc_measured_status=UNAVAILABLE ntc_measured_errno=-19
"""
MT = """driver=begonia_mt6360_vbus version=3 state=PROBE_FAILED adapter_bus=0 adapter_present=0 adapter_nr=0 adapter_name=UNKNOWN adapter_identity_proven=0 chip_id_raw=UNAVAILABLE chip_id_vendor_valid=0 chip_id_revision=0x0 client_present=0 charger_online=UNAVAILABLE charger_online_errno=-19 vbus_error=-19 last_error=-19 register_writes=0 bus_scans=0
"""
TOUCH_FAIL = """driver: begonia_touch
firmware: not requested yet
ladder T00: reset status=FAIL errno=-110 at_ns=1 first_ns=1 reason=timeout
ladder T01: irq status=SKIP errno=0 at_ns=0 first_ns=0 reason=not_reached
chip: raw=not_read valid=no trim_entry=-1
last_coords: none (last_points=0)
"""
TOUCH_REAL = """driver: begonia_touch
driver_bound: yes (rc=0)
firmware: loaded (segment good rc=0)
ladder T00: reset status=PASS errno=0 at_ns=1 first_ns=1 reason=ok
probe: state=ready active=no attempts=1 rc=0 started_ns=1 finished_ns=2 deferred=0
chip: raw=3031303233343536 valid=yes trim_entry=12 id_gate=pass attempts=2 rc=0
irq: number=42 trigger=level-low requested=yes enabled=yes
touch: DOWN points=1 events=3 down=1 up=0
position: x=123 y=456
events: frames=4 touches=1 errors=0 crc_errors=0 short_reads=0 timeouts=0 transfers=4
last_coords: x=123 y=456 points=1
"""


class WireProjectionTests(unittest.TestCase):
    def setUp(self):
        self.s = diag.new_state()

    def test_touch_bus_raw_is_lossless_and_not_classifier_input(self):
        rows = []
        for i, stage in enumerate(("setup", "trim", "spi", "pmu", "outcome")):
            rows.append(f"bus_trace lane={i} retained=1 lost=0")
            line = f"bus_sample lane={i} seq=1 ns=123 stage={stage} attempt=0 rc=-5 "
            rows.append(line.ljust(424, 'x') + ' p44=0/1/1/NA pad44_rc=0')
        wire(self.s, "TOUCH_DETAIL", "\n".join(rows) + "\n", simulated=True)
        touch = diag.parse_touch(self.s)
        trace = touch["bus_trace"]
        self.assertEqual(trace["lines"], rows)
        self.assertTrue(trace["simulated"])
        self.assertEqual(trace["state"], "OBSERVED")
        self.assertNotEqual(touch["classification"], "REAL_TOUCH")
        for raw in (rows[:-1], rows[1:], [rows[0].replace('lost=0', 'lost=2')] + rows[1:],
                    rows[:-1] + [rows[-1].replace('seq=1', 'seq=3')]):
            wire(self.s, "TOUCH_DETAIL", "\n".join(raw))
            self.assertEqual(diag.parse_touch(self.s)["bus_trace"]["state"], "INCOMPLETE")
        wire(self.s, "TOUCH_DETAIL", TOUCH_REAL)
        self.assertEqual(diag.parse_touch(self.s)["bus_trace"]["state"], "NOT_OBSERVED")

    def test_production_snapshots_keep_unknown_and_truthful_units(self):
        wire(self.s, "WDT_DETAIL", WDT)
        wire(self.s, "REGULATOR_DETAIL", REG)
        wire(self.s, "BATTERY_DETAIL", BAT)
        wire(self.s, "MT6360", MT)
        wire(self.s, "TOUCH_DETAIL", TOUCH_FAIL)
        d = diag.build(self.s, {})
        sec = d["sections"]
        self.assertEqual(sec["watchdog"]["validity"], "VALID")
        for key in ("timeout_s", "timeleft_s", "pings", "last_ping_ms"):
            fact = metric(sec["watchdog"], key)
            self.assertIsNone(fact["value"], key)
            self.assertIn(fact["state"], ("UNKNOWN", "UNAVAILABLE"), key)
        self.assertEqual(metric(sec["watchdog"], "registered_count")["value"], 0)
        self.assertIn("unavailable", metric(sec["watchdog"], "binding")["value"])
        reg = sec["regulator"]
        self.assertEqual(metric(reg, "registered")["value"], 4)
        self.assertEqual(metric(reg, "legacy_initial_consumer_supplies")["value"], 7)
        vs1, vs2, vcore = reg["key_rails"]
        self.assertEqual((vs1["state"], vs1["rc"]), ("REAL", 0))
        self.assertEqual((vs2["state"], vs2["value"], vs2["rc"]), ("UNAVAILABLE", None, -19))
        self.assertEqual([r["device"] for r in reg["consumers"]], ["usb@1"])
        self.assertEqual(len(reg["internal_relations"]), 1)
        self.assertEqual(reg["relations_truncated"], [{"regulator": "vs1", "shown": 1, "total": 9}])
        bat = sec["battery"]
        self.assertEqual(metric(bat, "voltage_mv")["display"], "3,900 mV")
        self.assertEqual(metric(bat, "current_uA")["display"], "-12.345 mA (-12345 µA)")
        self.assertEqual(metric(bat, "ocv_estimate_permille")["state"], "ESTIMATED")
        self.assertEqual(metric(bat, "ocv_estimate_permille")["display"], "55.0%")
        self.assertEqual(metric(bat, "calibration")["value"], "not_calibrated")
        analog = sec["analog"]
        self.assertIsNone(metric(analog, "vbif_mv_measured")["value"])
        self.assertEqual(metric(analog, "vbif_mv_measured")["state"], "UNAVAILABLE")
        self.assertEqual(metric(analog, "vbif_mv_nominal")["state"], "NOMINAL")
        self.assertIsNone(metric(analog, "ntc_resistance_ohm_measured")["value"])
        # Raw ADC words stay verbatim hex strings (radix/sign are not guessed).
        self.assertEqual(metric(analog, "raw_adc0")["value"], "0x123")
        self.assertEqual(metric(analog, "raw_adc0")["state"], "REAL")
        mt = sec["mt6360"]
        self.assertNotEqual(metric(mt, "chip_id_raw")["state"], "REAL")
        self.assertIsNone(metric(mt, "charger_online")["value"])
        self.assertIn("ENODEV", metric(mt, "charger_online")["reason"])
        touch = sec["touch"]
        self.assertEqual(touch["classification"], "PROBE_FAIL")
        stages = {x["stage"]: x for x in touch["stages"]}
        self.assertEqual(stages["T00"]["status"], "FAIL")
        self.assertEqual(stages["T01"]["status"], "SKIP")
        self.assertEqual(stages["T17"]["status"], "NOT_REPORTED")
        self.assertNotEqual(stages["T17"]["observed"], True)
        self.assertEqual(metric(touch, "trim_entry")["state"], "INVALID")
        self.assertIsNone(metric(touch, "coords")["value"])

    def test_real_controller_touch_is_distinct_and_never_default_coordinates(self):
        wire(self.s, "TOUCH_DETAIL", TOUCH_REAL)
        touch = diag.build(self.s, {})["sections"]["touch"]
        self.assertEqual(touch["classification"], "REAL_TOUCH")
        self.assertEqual(touch["coords"]["x"], 123)
        self.assertEqual(touch["coords"]["y"], 456)
        self.assertEqual(touch["stages_observed"], 1)
        self.assertIn("controller", metric(touch, "coords")["quality"])
        touched = diag.build(self.s, {})["sections"]["touch"]
        self.assertNotIn("0,0", metric(touched, "coords")["value"])

    def test_integrity_failure_never_exposes_values(self):
        raw = b"timeout_s=42 voltage_mv=4000"
        meta = {"xfer": "bad", "validity": "VALID", "total_len": str(len(raw)), "total_crc32": "00000000", "chunks": "1"}
        diag.ingest(self.s, "WDT_DETAIL_META", meta, {"event": "WDT_DETAIL_META"})
        diag.ingest(self.s, "WDT_DETAIL_CHUNK", {"xfer": "bad", "seq": "0", "len": str(len(raw)), "crc32": "%08x" % zlib.crc32(raw), "data": base64.b64encode(raw).decode()}, {})
        diag.ingest(self.s, "WDT_DETAIL_END", meta, {"event": "WDT_DETAIL_END"})
        sec = diag.build(self.s, {})["sections"]["watchdog"]
        self.assertEqual(sec["validity"], "INTEGRITY_ERROR")
        self.assertFalse(sec["valid"])
        self.assertFalse(sec["observed"])
        self.assertIsNone(metric(sec, "timeout_s")["value"])
        self.assertIn("no values", sec["reason"])

    def test_truncated_validity_and_nominal_are_not_promoted(self):
        wire(self.s, "VBIF", "vbif_mv_nominal=2800 vbif_mv_measured=4200 vbif_measured_status=UNAVAILABLE", truncated="1",
             validity="TRUNCATED", complete="0")
        sec = diag.build(self.s, {})["sections"]["analog"]
        self.assertTrue(sec["truncated"])
        self.assertEqual(sec["validity"], "TRUNCATED")
        self.assertIsNone(metric(sec, "vbif_mv_measured")["value"])
        self.assertEqual(metric(sec, "vbif_mv_nominal")["state"], "NOMINAL")
        self.assertEqual(metric(sec, "vbif_mv_nominal")["value"], 2800)

    def test_invalid_typed_snapshot_is_not_trusted(self):
        base = {"schema": "begonia-usbdiag-latest-telemetry/1", "tool": "begonia-usbdiag-collector",
                "interfaces": {"WDT_DETAIL": {"state": "invalid", "validity": {"flag": "CRC_BAD", "valid": False}},
                               "VBIF": {"state": "complete", "validity": {"flag": "VALID", "valid": True}, "raw_available": True}}}
        snap = diag._latest_interfaces(base)[0]
        self.assertNotIn("wdt", snap)
        self.assertIn("analog", snap)
        self.assertEqual(diag._latest_interfaces(dict(base, tool="spoof"))[1], None)
        d = diag.build(self.s, {}, base)
        self.assertTrue(d["collector_snapshot"]["validated"])
        self.assertNotIn("wdt", d["collector_snapshot"]["interfaces"])

    def test_liveness_never_reports_fake_cpu_and_uptime(self):
        sec = diag.build(self.s, {"telemetry": {"uptime_ms": "UNKNOWN"}, "capture_clock": {}})["sections"]["liveness"]
        self.assertNotEqual(metric(sec, "uptime")["state"], "REAL")
        self.assertIsNone(metric(sec, "uptime")["value"])
        for key in ("cpu_percent", "mem_total", "mem_available"):
            self.assertNotEqual(metric(sec, key)["state"], "REAL")
            self.assertIsNone(metric(sec, key)["value"])
        self.assertFalse(sec["observed"])
        live = diag.build(self.s, {"telemetry": {"uptime_ms": "1000", "cpu_percent": "37", "mem_available": "512"},
                                   "capture_clock": {}})["sections"]["liveness"]
        self.assertEqual(metric(live, "cpu_percent")["value"], 37)
        self.assertEqual(metric(live, "mem_available")["value"], 512)
        self.assertNotEqual(metric(live, "mem_available")["unit"], "bytes")
        self.assertNotEqual(metric(live, "mem_total")["state"], "REAL")


class CollectorDirectoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        web.write_simulated_stream(self.root, duration_s=1.0, seed_time=time.time() - 3)

    def tearDown(self):
        self.tmp.cleanup()

    def _as_live(self):
        """Re-label only a disposable temp fixture as Collector-shaped live files."""
        mp, sp = self.root / "manifest.json", self.root / "live_status.json"
        manifest, status = json.loads(mp.read_text(encoding="utf-8")), json.loads(sp.read_text(encoding="utf-8"))
        manifest.update(mode="collect-live", simulated=False, synthetic=False, tool="begonia-usbdiag-collector", version="3.1.0-production")
        status.update(mode="collect-live", tool="begonia-usbdiag-collector", version="3.1.0-production", simulated=False)
        mp.write_text(json.dumps(manifest), encoding="utf-8")
        sp.write_text(json.dumps(status), encoding="utf-8")
        return manifest, status

    def _make_latest(self, status, **kw):
        now = time.time()
        doc = {"schema": "begonia-usbdiag-latest-telemetry/1", "tool": "begonia-usbdiag-collector", "version": "3.1.0-production",
               "mode": "collect-live", "updated_utc": web._utc_iso(now), "updated_unix_ms": int(now * 1000),
               "updated_mono_s": time.monotonic(), "finished": False, "simulated": False, "evidence_class": "REAL_DEVICE",
               "interfaces": {"WDT_DETAIL": {"state": "complete", "complete": True, "raw_available": True, "truncated": False,
                                             "source": "/proc/foo", "validity": {"flag": "VALID", "valid": True, "complete": True},
                                             "raw_length": 12, "raw_sha256": "0" * 64, "errors": [], "warnings": [], "simulated": False}}}
        doc.update(kw)
        (self.root / "latest_telemetry.json").write_text(json.dumps(doc), encoding="utf-8")
        return doc

    def test_live_collector_typed_snapshot_wire_and_finish(self):
        manifest, status = self._as_live()
        now = time.time()
        status.update(updated_utc=web._utc_iso(now), updated_unix_ms=int(now * 1000), updated_mono_s=time.monotonic(), finished=True, exit_reason="experiment_finished")
        (self.root / "live_status.json").write_text(json.dumps(status), encoding="utf-8")
        self._make_latest(status, finished=True, exit_reason="experiment_finished")
        events_file = next(self.root.glob("session_*/events.jsonl"))
        line = {"host_time": web._utc_iso(now), "host_unix_ms": int(now * 1000), "host_mono_ms": 1234.5, "session": 1,
                "line_no": 9999, "event": "HEARTBEAT", "fields": {"uptime_ms": "22000"}}
        with events_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(line) + "\n")
            fh.write(json.dumps({"host_time": web._utc_iso(now), "host_unix_ms": int(now * 1000), "host_mono_ms": 1234.5,
                                 "session": 1, "line_no": 10000, "event": "WDT_DETAIL",
                                 "fields": {"text": WDT, "validity": "VALID", "source": "/proc/test", "truncated": "0"}}) + "\n")
        model = web.collect_telemetry(self.root, now_unix=now, now_mono=time.monotonic())
        self.assertFalse(model["source"]["simulated"])
        self.assertTrue(model["source"]["files"]["latest_telemetry"])
        self.assertTrue(model["experiment_finished"])
        self.assertEqual(model["latest_telemetry"]["interfaces"], ["WDT_DETAIL"])
        self.assertIn("wdt", model["diagnostics"]["collector_snapshot"]["interfaces"])
        self.assertTrue(model["diagnostics"]["collector_snapshot"]["validated"])
        self.assertEqual(model["diagnostics"]["sections"]["watchdog"]["validity"], "VALID")
        raw = web._raw_export(model)
        self.assertEqual(raw["latest_telemetry"]["schema"], "begonia-usbdiag-latest-telemetry/1")
        self.assertEqual(model["diagnostics"]["sections"]["liveness"]["validity"], "VALID")
        # Heartbeat-only interval has no CPU or memory reading.
        for key in ("cpu_percent", "mem_total", "mem_available"):
            self.assertNotEqual(metric(model["diagnostics"]["sections"]["liveness"], key)["state"], "REAL")

    def test_untrusted_or_simulated_latest_cannot_spoof_provenance(self):
        self._as_live()
        self._make_latest({}, schema="other/schema")
        self.assertFalse(web.collect_telemetry(self.root)["source"]["files"]["latest_telemetry"])
        self._make_latest({}, tool="some-other-tool")
        self.assertFalse(web.collect_telemetry(self.root)["source"]["files"]["latest_telemetry"])
        self._make_latest({}, simulated=True, evidence_class="SIMULATED", mode="simulated")
        m = web.collect_telemetry(self.root)
        self.assertTrue(m["source"]["simulated"])
        self.assertEqual(m["source"]["label"], "SIMULATED")

    def test_handshake_monotonic_anchor_survives_restart_and_is_not_first_event(self):
        manifest, status = self._as_live()
        events_file = next(self.root.glob("session_*/events.jsonl"))
        kept = [row for row in (json.loads(x) for x in events_file.read_text(encoding="utf-8").splitlines())
                if row.get("event") != "HELLO"]
        events_file.write_text("".join(json.dumps(row) + "\n" for row in kept), encoding="utf-8")
        stamp = 1766721600.0
        second = stamp + 19.0
        with events_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"host_time": web._utc_iso(stamp), "host_unix_ms": int(stamp * 1000), "session": 1, "line_no": 10000, "event": "HELLO", "fields": {"proto": "3"}}) + "\n")
            fh.write(json.dumps({"host_time": web._utc_iso(second), "host_unix_ms": int(second * 1000), "session": 1, "line_no": 10001, "event": "HELLO", "fields": {"proto": "3"}}) + "\n")
        # The collector's accepted handshake gives a real monotonic anchor;
        # the later HELLO row must not steal attribution.
        mono = 9000.0
        status["updated_mono_s"] = mono + 300.5
        status["updated_unix_ms"] = int((stamp + 300.5) * 1000)
        status["updated_utc"] = web._utc_iso(stamp + 300.5)
        for sess in status.get("sessions", []):
            sess["handshake"] = {"hello_received": True, "hello_utc": web._utc_iso(stamp), "hello_mono_s": mono}
        (self.root / "live_status.json").write_text(json.dumps(status), encoding="utf-8")
        model = web.collect_telemetry(self.root, now_unix=stamp + 300.5, now_mono=mono + 300.5)
        clock = model["capture_clock"]
        self.assertEqual(clock["status"], "ANCHORED")
        self.assertEqual(clock["hello_unix_ms"], int(stamp * 1000))
        self.assertEqual(clock["basis_kind"], "monotonic")
        self.assertAlmostEqual(clock["elapsed_s"], 300.5, places=2)
        self.assertAlmostEqual(model["diagnostics"]["clock"]["elapsed_s"], 300.5, places=2)
        # New runner time/now never rebases it.
        later = web.collect_telemetry(self.root, now_unix=stamp + 430, now_mono=mono + 430)
        self.assertAlmostEqual(later["capture_clock"]["elapsed_s"], 430.0, places=2)

    def test_cross_host_monotonic_epochs_are_never_subtracted(self):
        """A WSL collector clock and Windows reader clock have unrelated origins."""
        manifest, status = self._as_live()
        events_file = next(self.root.glob("session_*/events.jsonl"))
        kept = [row for row in (json.loads(x) for x in events_file.read_text(encoding="utf-8").splitlines())
                if row.get("event") != "HELLO"]
        events_file.write_text("".join(json.dumps(row) + "\n" for row in kept), encoding="utf-8")
        stamp = 1798260774.952  # UTC wall epoch of the accepted HELLO
        with events_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({"host_time": web._utc_iso(stamp), "host_unix_ms": int(stamp * 1000), "session": 1,
                                 "line_no": 10000, "event": "HELLO", "fields": {"proto": "3"}}) + "\n")
        status["updated_mono_s"] = 85490.898 + 300.5
        status["updated_unix_ms"] = int((stamp + 300.5) * 1000)
        status["updated_utc"] = web._utc_iso(stamp + 300.5)
        for sess in status.get("sessions", []):
            sess["handshake"] = {"hello_received": True, "hello_utc": web._utc_iso(stamp), "hello_mono_s": 85490.898}
        (self.root / "live_status.json").write_text(json.dumps(status), encoding="utf-8")
        # This is the actual failure observed with WSL collector and Windows runner:
        # 818319.5 - 85490.898 is not an elapsed duration at all.
        model = web.collect_telemetry(self.root, now_unix=stamp + 300.5, now_mono=818319.886)
        clock = model["capture_clock"]
        self.assertEqual(clock["status"], "ANCHORED")
        self.assertEqual(clock["basis_kind"], "utc")
        self.assertAlmostEqual(clock["elapsed_s"], 300.5, places=3)
        self.assertIsNone(clock["hello_mono_s"])
        self.assertEqual(clock["reported_hello_mono_s"], 85490.898)
        self.assertFalse(clock["clock_guard"]["accepted"])
        self.assertTrue(clock["clock_guard"]["checked"])
        self.assertGreater(clock["clock_guard"]["difference_s"], 700000)
        self.assertEqual(model["diagnostics"]["clock"]["elapsed_s"], clock["elapsed_s"])

    def test_wire_status_and_http_security_still_work(self):
        self._as_live()
        # Use the actual generated events stream and validate HTTP exposure.
        with web.create_server(self.root, port=0) as httpd:
            import threading, urllib.request
            t = threading.Thread(target=httpd.serve_forever, daemon=True)
            t.start()
            try:
                base = "http://127.0.0.1:%d" % httpd.server_address[1]
                with urllib.request.urlopen(base + "/api/status", timeout=5) as r:
                    m = json.load(r)
                self.assertIn("diagnostics", m)
                self.assertNotIn("_raw", m)
                self.assertIn("collector_snapshot", m["diagnostics"])
                with urllib.request.urlopen(base + "/", timeout=5) as r:
                    html = r.read().decode("utf-8")
                self.assertIn("renderDiagnostics", html)
                for method in ("POST", "PUT", "DELETE", "PATCH"):
                    req = urllib.request.Request(base + "/api/status", method=method, data=b"x")
                    with self.assertRaises(urllib.error.HTTPError) as cm:
                        urllib.request.urlopen(req, timeout=5)
                    self.assertEqual(cm.exception.code, 405)
            finally:
                httpd.shutdown()


if __name__ == "__main__":
    unittest.main()
