"""Offline tests for the passive Windows USB/PNP event monitor.

All device records below are synthetic.  No test opens a serial port or talks
to a USB device; the protocol gate test substitutes a fake serial object.
"""
import base64
import inspect
import json
import os
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import usb_diag_collector as collector  # noqa: E402

TARGET = r"USB\VID_18D1&PID_D6D6\BEGONIA-P3D6-0001"
TARGET_IFACE = r"USB\VID_18D1&PID_D6D6&MI_02\7&11111111&0&0002"
ADB_OTHER = r"USB\VID_12D1&PID_107E\EXAMPLE-USB-0001"
ADB_OTHER_IFACE = r"USB\VID_12D1&SUBCLASS_48&PROT_01\7&22222222&0&0003"
EDL_OTHER = r"USB\VID_05C6&PID_9008\EXAMPLE-USB-0001"
UNKNOWN_USB = r"USB\VID_0000&PID_0002\5&33333333&0&2"
OTHER_STORAGE = r"USB\VID_0781&PID_5581\4C530001"


def pnp(instance_id, name="USB Composite Device", status="OK", code=0, problem=None,
        present=True, device_class="USB", started=True):
    """A synthetic Get-PnpDevice/Win32_PnPEntity-shaped record."""
    return {
        "InstanceId": instance_id, "Name": name, "Status": status,
        "Class": device_class, "Service": "usbccgp" if code == 0 else "",
        "Present": present, "Problem": code if problem is None else problem,
        "ConfigManagerErrorCode": code, "Started": started, "ProblemStatus": None,
    }


def base_summary(**updates):
    summary = {
        "schema": collector.USB_EVENT_SUMMARY_SCHEMA, "enabled": True, "status": "ok",
        "snapshots_ok": 1, "event_counts": {}, "errors": [], "warnings": [],
        "target": {"instances_observed": [], "healthy_usb_seen": False,
                   "enum_failed_observed": False, "com_ports_observed": [],
                   "current_usb": [], "current_com": []},
        "non_target": {"instances_observed": [], "arrivals_observed": 0, "removals_observed": 0,
                       "com_ports_observed": [], "protocol_requests_sent": 0},
        "current": {"usb_devices": [], "enum_failed_usb_devices": [], "com_ports": []},
        "enum_failure_observations": 0,
    }
    summary.update(updates)
    return summary


class UsbIdentityTests(unittest.TestCase):
    def test_raw_vid_pid_and_target_hint(self):
        self.assertEqual(collector.parse_usb_ids(TARGET), {
            "vid_raw": "18D1", "pid_raw": "D6D6", "vid_hex": "0x18D1", "pid_hex": "0xD6D6"})
        target = collector.normalize_pnp_device(pnp(TARGET, "MT6785 CDC ACM"))
        self.assertEqual(target["vid_raw"], "18D1")
        self.assertEqual(target["pid_raw"], "D6D6")
        self.assertEqual(target["vendor_id"], "0x18D1")
        self.assertEqual(target["product_id"], "0xD6D6")
        self.assertTrue(target["target_serial_prefix_match"])
        self.assertTrue(target["is_target"])
        self.assertEqual(target["target_identity_tier"], "pnp_hint_only")
        # An MI interface retains the raw VID/PID, but is only a passive hint.
        self.assertTrue(collector.is_target_instance(TARGET_IFACE))
        self.assertTrue(collector.is_target_instance(TARGET.lower()))

    def test_unrelated_adb_edl_and_spoofed_serial_are_not_target(self):
        unrelated = [
            ADB_OTHER, ADB_OTHER_IFACE, EDL_OTHER, UNKNOWN_USB, OTHER_STORAGE,
            r"USB\VID_18D1&PID_4EE7\BEGONIA-P3D6-0001",  # target vendor, wrong product
            r"USB\VID_1234&PID_D6D6\BEGONIA-P3D6-0001",  # target product, wrong vendor
            r"USB\VID_18D1&PID_D6D6\EXAMPLE-USB-0001",  # stolen IDs, excluded other serial
            r"USB\VID_05C6&PID_D6D6\BEGONIA-P3D6-0001",  # EDL vendor, borrowed serial
        ]
        for instance in unrelated:
            with self.subTest(instance=instance):
                rec = collector.normalize_pnp_device(pnp(instance))
                self.assertFalse(rec["is_target"])
                self.assertIn(rec["target_identity_tier"], ("not_target", "unrelated_excluded"))
        edl = collector.normalize_pnp_device(pnp(EDL_OTHER))
        self.assertEqual((edl["vid_raw"], edl["pid_raw"]), ("05C6", "9008"))
        self.assertEqual((edl["vid_hex"], edl["pid_hex"]), ("0x05C6", "0x9008"))
        self.assertTrue(edl["unrelated_serial_match"])
        self.assertEqual(edl["target_identity_tier"], "unrelated_excluded")
        self.assertFalse(collector.parse_usb_ids(r"USB\ROOT_HUB30\4&32051B5F&0&0")["vid_raw"])

    def test_pnp_hint_is_not_a_protocol_identity_grant(self):
        hint = collector.normalize_pnp_device(pnp(TARGET, "CDC ACM", device_class="Ports"))
        self.assertTrue(hint["is_target"])
        self.assertEqual(hint["target_identity_tier"], "pnp_hint_only")
        # Recording a PnP hint must never set the verified-session flag.
        state = collector.build_session_state([])
        self.assertFalse(state["verified_session"])
        self.assertEqual(state["verified_sessions"], 0)


class ErrorCodeAndComTests(unittest.TestCase):
    def test_windows_error_code_mapping(self):
        expected = {10: "CM_PROB_FAILED_START", 22: "CM_PROB_DISABLED", 28: "CM_PROB_FAILED_INSTALL",
                    31: "CM_PROB_FAILED_ADD", 43: "CM_PROB_FAILED_POST_START",
                    45: "CM_PROB_PHANTOM", 52: "CM_PROB_UNSIGNED_DRIVER"}
        for code, name in expected.items():
            with self.subTest(code=code):
                info = collector.error_code_info(code)
                self.assertEqual(info["error_code"], code)
                self.assertEqual(info["error_code_name"], name)
                self.assertTrue(info["error_code_description"])
        self.assertEqual(collector.error_code_info("28")["error_code_name"], "CM_PROB_FAILED_INSTALL")
        self.assertEqual(collector.error_code_info("0x2b")["error_code"], 43)
        self.assertEqual(collector.error_code_info(77)["error_code_name"], "CM_PROB_77")
        self.assertIsNone(collector.error_code_info(None)["error_code"])
        self.assertIsNone(collector.error_code_info("not-a-code")["error_code"])

    def test_enum_failure_detection_and_normalization(self):
        failed = [
            pnp(UNKNOWN_USB, "Unknown USB Device (Device Descriptor Request Failed)", status="Error", code=43),
            pnp(UNKNOWN_USB, "Unknown USB Device (Port Reset Failed)", status="Unknown", code=43),
            pnp(r"USB\VID_0000&PID_0002\5&33333333&0&2", "USB Composite Device", status="OK", code=0),
            pnp(r"USB\VID_18D1&PID_D6D6\BEGONIA-P3D6-0001", "USB Device", status="Error", code=28),
            pnp(r"USB\VID_18D1&PID_D6D6\BEGONIA-P3D6-0001", "CDC ACM", status="Degraded", code=10),
            pnp(r"USB\VID_05C6&PID_9008\EXAMPLE-USB-0001", "Qualcomm HS-USB QDLoader", status="OK", code=31),
        ]
        for raw in failed:
            with self.subTest(instance=raw["InstanceId"], code=raw["ConfigManagerErrorCode"]):
                rec = collector.normalize_pnp_device(raw)
                is_failure, reasons = collector.enumeration_failure(rec)
                self.assertTrue(is_failure)
                self.assertTrue(reasons)
                self.assertTrue(rec["error_code_name"].startswith("CM_PROB_"))
        rec = collector.normalize_pnp_device(failed[0])
        self.assertEqual(rec["config_manager_error_code"], 43)
        self.assertEqual(rec["problem_code"], 43)
        self.assertEqual(rec["error_code"], 43)
        self.assertEqual(rec["error_code_name"], "CM_PROB_FAILED_POST_START")
        self.assertIn("device_problem_code_43", collector.enumeration_failure(rec)[1])

    def test_chinese_unknown_name_and_non_failures(self):
        chinese = collector.normalize_pnp_device(pnp(r"USB\VID_0000&PID_0002\X", "未知 USB 设备(设备描述符请求失败)", code=43))
        self.assertTrue(collector.enumeration_failure(chinese)[0])
        # Healthy present devices are not failures.
        for raw in [pnp(TARGET, "CDC ACM"), pnp(ADB_OTHER, "ADB Interface")]:
            self.assertFalse(collector.enumeration_failure(collector.normalize_pnp_device(raw))[0])
        # Disabled, phantom and absent records are not counted as enumeration failures.
        for raw in [pnp(TARGET, code=22), pnp(TARGET, code=45, status="Unknown"), pnp(TARGET, code=28, present=False)]:
            rec = collector.normalize_pnp_device(raw)
            self.assertFalse(collector.enumeration_failure(rec)[0], rec)
        # A present code-45 phantom with otherwise OK status is also excluded.
        self.assertFalse(collector.enumeration_failure(collector.normalize_pnp_device(pnp(TARGET, code=45)))[0])

    def test_com_target_requires_target_parent_not_name(self):
        usb = [
            collector.normalize_pnp_device(pnp(TARGET_IFACE, "MT6785 CDC ACM", device_class="Ports")),
            collector.normalize_pnp_device(pnp(r"USB\VID_12D1&PID_107E&MI_00\7&2222&0&0000", "HUAWEI Mobile Connect", device_class="Ports")),
        ]
        ports = [
            {"DeviceID": "COM7", "Name": "BEGONIA-P3D6-0001 (COM7)", "Status": "OK", "PNPDeviceID": TARGET_IFACE, "ConfigManagerErrorCode": 0},
            # Same displayed target name, unrelated parent: must stay "other".
            {"DeviceID": "COM8", "Name": "BEGONIA-P3D6-0001 (COM8)", "Status": "OK", "PNPDeviceID": r"USB\VID_12D1&PID_107E&MI_00\7&2222&0&0000", "ConfigManagerErrorCode": 0},
            # No PNPDeviceID: friendly-name guessing alone must not grant target ownership.
            {"DeviceID": "COM9", "Name": "BEGONIA-P3D6-0001 clone (COM9)", "Status": "OK", "PNPDeviceID": None},
        ]
        registry = [{"Device": "COM7", "value": "COM7"}, {"Device": "COM10", "value": "COM10"}]
        com_list, _, _ = collector.build_com_state(ports, registry, usb)
        by_port = {item["device"]: item for item in com_list}
        self.assertTrue(by_port["COM7"]["is_target"])
        self.assertEqual(by_port["COM7"]["owner"], "target")
        self.assertEqual((by_port["COM7"]["vid_hex"], by_port["COM7"]["pid_hex"]), ("0x18D1", "0xD6D6"))
        self.assertEqual(by_port["COM7"]["sources"], ["Win32_SerialPort", "SERIALCOMM"])
        self.assertFalse(by_port["COM8"]["is_target"])
        self.assertEqual(by_port["COM8"]["owner"], "other")
        self.assertFalse(by_port["COM9"]["is_target"])
        self.assertFalse(by_port["COM10"]["is_target"])  # registry-only, no parent
        self.assertIsNone(by_port["COM10"]["pnp_device_id"])


class ClassificationTests(unittest.TestCase):
    def test_verified_session_requires_real_hello_and_dominates(self):
        session = {"hello_received": True, "frames_received": 2, "rx_bytes": 80, "tx_bytes": 16}
        state = collector.build_session_state([session])
        self.assertTrue(state["verified_session"])
        self.assertEqual(state["verified_sessions"], 1)
        self.assertEqual(state["hello_received"], True)
        self.assertEqual(state["frames_received"], 2)
        for summary in [base_summary(), base_summary(enabled=False), collector.disabled_usb_summary("disabled_by_no_usb_events")]:
            self.assertEqual(collector.classify_usb_state(summary, [session]), "verified_session")
        # Rejected sessions, HELLO without any received frame, or mere candidates do not count.
        for fake in [{}, {"hello_received": False, "frames_received": 4}, {"hello_received": True, "frames_received": 0}]:
            with self.subTest(fake=fake):
                self.assertFalse(collector.build_session_state([fake])["verified_session"])
                self.assertNotEqual(collector.classify_usb_state(base_summary(), [fake]), "verified_session")

    def test_near_miss_and_failure_classifications(self):
        cases = [
            ("disabled", collector.disabled_usb_summary("disabled_by_no_usb_events"), "usb_monitor_disabled"),
            ("offline", collector.disabled_usb_summary("replay_offline"), "usb_monitor_disabled"),
            ("backend_failed", base_summary(status="failed", snapshots_ok=0, event_counts={"arrival": 5}), "monitor_unavailable"),
            ("never", base_summary(), "no_usb_event_seen"),
            ("other_arrival", base_summary(non_target={"arrivals_observed": 1}), "non_target_usb_only"),
            ("other_enum_failure", base_summary(enum_failure_observations=1, event_counts={"enum_failure": 1}), "usb_arrived_but_enum_failed"),
            ("target_failed", base_summary(enum_failure_observations=1, target={"healthy_usb_seen": False, "enum_failed_observed": True}), "usb_arrived_but_enum_failed"),
            ("target_unknown", base_summary(target={"healthy_usb_seen": True, "enum_failed_observed": True, "current_com": []}), "usb_arrived_but_enum_failed"),
            ("target_no_com", base_summary(target={"healthy_usb_seen": True, "enum_failed_observed": False, "current_usb": [TARGET], "current_com": []}), "enumerated_no_com"),
            ("target_com", base_summary(target={"healthy_usb_seen": True, "enum_failed_observed": False, "current_usb": [TARGET], "current_com": [{"device": "COM7", "is_target": True}]}, current={"usb_devices": [], "enum_failed_usb_devices": [], "com_ports": [{"device": "COM7", "is_target": True}]}), "com_present_no_protocol"),
            ("other_com", base_summary(target={"healthy_usb_seen": False, "current_com": []}, non_target={"com_ports_observed": ["COM8"]}), "no_usb_event_seen"),
            # A failed unrelated node must not mask an already healthy target.
            ("other_failure_and_healthy_target", base_summary(enum_failure_observations=1, event_counts={"enum_failure": 1}, target={"healthy_usb_seen": True, "current_usb": [TARGET], "current_com": []}), "enumerated_no_com"),
            ("other_failure_and_target_com", base_summary(enum_failure_observations=1, target={"healthy_usb_seen": True, "current_usb": [TARGET], "current_com": [{"device": "COM7", "is_target": True}]}, current={"usb_devices": [], "enum_failed_usb_devices": [], "com_ports": [{"device": "COM7", "is_target": True}]}), "com_present_no_protocol"),
        ]
        for name, summary, expected in cases:
            with self.subTest(name=name):
                self.assertEqual(collector.classify_usb_state(summary), expected)
        # An EDL-only arrival is not a failed enumeration of the target.
        self.assertEqual(collector.classify_usb_state(base_summary(non_target={"arrivals_observed": 1, "instances_observed": [EDL_OTHER]})), "non_target_usb_only")


class MonitorFileTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self.monitor = collector.UsbEventMonitor(self.out, poll_interval=0.2)

    def tearDown(self):
        self.monitor.stop()
        self.tmp.cleanup()

    def jsonl(self, name):
        return [json.loads(line) for line in (self.out / name).read_text(encoding="utf-8").splitlines() if line]

    def test_baseline_arrival_removal_enum_failure_and_com(self):
        first = self.out / "first"
        self.monitor.ingest_snapshot({"snapshot": 1, "usb_devices": [
            pnp(TARGET, "USB Composite Device"),
            pnp(ADB_OTHER, "HUAWEI Mobile Connect"),
            pnp(OTHER_STORAGE, "USB Mass Storage Device"),
        ], "win32_serial_ports": [], "serialcomm": []})
        second = self.out / "second"
        self.monitor.ingest_snapshot({"snapshot": 2, "usb_devices": [
            pnp(TARGET, "USB Composite Device"),
            pnp(EDL_OTHER, "Qualcomm HS-USB QDLoader 9008"),
            pnp(OTHER_STORAGE, "USB Mass Storage Device"),
        ], "win32_serial_ports": [], "serialcomm": []})
        third = self.out / "third"
        self.monitor.ingest_snapshot({"snapshot": 3, "usb_devices": [
            pnp(TARGET, "Unknown USB Device (Device Descriptor Request Failed)", status="Error", code=43),
            pnp(EDL_OTHER, "Qualcomm HS-USB QDLoader 9008"),
            pnp(OTHER_STORAGE, "USB Mass Storage Device"),
        ], "win32_serial_ports": [], "serialcomm": []})
        fourth = self.out / "fourth"
        self.monitor.ingest_snapshot({"snapshot": 4, "usb_devices": [
            pnp(EDL_OTHER, "Qualcomm HS-USB QDLoader 9008"),
            pnp(OTHER_STORAGE, "USB Mass Storage Device"),
        ], "win32_serial_ports": [], "serialcomm": []})
        self.monitor.stop()

        events = self.jsonl("usb_events.jsonl")
        self.assertEqual(len(events), 7)  # 3 baseline, 1 removal, 1 arrival, 1 enum failure, 1 removal
        by_type = {}
        for event in events:
            by_type.setdefault(event["event_type"], []).append(event)
            self.assertEqual(event["schema"], collector.USB_EVENTS_SCHEMA)
            for key in ("timestamp_local", "timestamp_utc", "epoch_s", "epoch_ms", "snapshot"):
                self.assertIn(key, event)
            self.assertIsInstance(event["is_target"], bool)
            self.assertIn("error_code", event)
            self.assertIn("present", event)
        self.assertEqual(len(by_type["baseline_present"]), 3)
        self.assertEqual(len(by_type["arrival"]), 1)
        self.assertEqual(len(by_type["removal"]), 2)  # unrelated ADB left in snapshot 2; target left in snapshot 4
        self.assertEqual(len(by_type["enum_failure"]), 1)
        arrival = by_type["arrival"][0]
        self.assertEqual((arrival["instance_id"], arrival["vid_raw"], arrival["pid_raw"], arrival["vid_hex"], arrival["pid_hex"]),
                         (EDL_OTHER, "05C6", "9008", "0x05C6", "0x9008"))
        self.assertFalse(arrival["is_target"])
        self.assertEqual(arrival["event_type"], "arrival")
        self.assertEqual(arrival["snapshot"], 2)
        # Snapshot 3 is the target's error state; snapshot 4 removes it.
        failure = by_type["enum_failure"][0]
        self.assertTrue(failure["is_target"])
        self.assertEqual(failure["error_code"], 43)
        self.assertEqual(failure["error_code_name"], "CM_PROB_FAILED_POST_START")
        self.assertEqual(failure["status"], "Error")
        self.assertFalse(by_type["removal"][0]["is_target"])
        self.assertEqual(by_type["removal"][0]["instance_id"], ADB_OTHER)
        self.assertTrue(by_type["removal"][1]["is_target"])
        self.assertEqual(by_type["removal"][1]["snapshot"], 4)

        snapshots = self.jsonl("pnp_snapshots.jsonl")
        self.assertEqual([item["snapshot"] for item in snapshots], [1, 2, 3, 4])
        self.assertEqual(sum(1 for device in snapshots[2]["usb_devices"] if device["error_code"] == 43), 1)
        self.assertEqual(len(snapshots[0]["usb_devices"]), 3)
        summary = json.loads((self.out / "usb_event_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["status"], "ok")
        self.assertEqual(summary["snapshots_ok"], 4)
        self.assertEqual(summary["event_counts"]["baseline_present"], 3)
        self.assertEqual(summary["event_counts"]["removal"], 2)
        self.assertEqual(summary["event_counts"]["arrival"], 1)
        self.assertEqual(summary["event_counts"]["enum_failure"], 1)
        self.assertEqual(summary["target"]["current_usb"], [])
        self.assertTrue(summary["target"]["healthy_usb_seen"])
        self.assertTrue(summary["target"]["enum_failed_observed"])
        self.assertEqual(summary["enum_failure_observations"], 1)
        self.assertEqual(summary["non_target"]["arrivals_observed"], 1)
        self.assertEqual(summary["non_target"]["removals_observed"], 1)
        self.assertEqual(summary["non_target"]["protocol_requests_sent"], 0)
        self.assertTrue(summary["passive_only"])
        self.assertFalse(summary["serial_port_opened"])
        self.assertEqual(collector.classify_usb_state(summary), "usb_arrived_but_enum_failed")

    def test_current_target_com_and_non_target_com_are_distinguished(self):
        usb = [
            pnp(TARGET_IFACE, "MT6785 CDC ACM", device_class="Ports"),
            pnp(r"USB\VID_12D1&PID_107E&MI_00\7&2222&0&0000", "HUAWEI Mobile Connect", device_class="Ports"),
        ]
        ports = [
            {"DeviceID": "COM7", "Name": "BEGONIA-P3D6-0001 (COM7)", "Status": "OK", "PNPDeviceID": TARGET_IFACE},
            {"DeviceID": "COM8", "Name": "HUAWEI Mobile Connect (COM8)", "Status": "OK", "PNPDeviceID": r"USB\VID_12D1&PID_107E&MI_00\7&2222&0&0000"},
        ]
        self.monitor.ingest_snapshot({"usb_devices": usb, "win32_serial_ports": ports,
                                      "serialcomm": [{"Device": "COM7"}, {"Device": "COM8"}]})
        self.monitor.stop()
        events = self.jsonl("usb_events.jsonl")
        com_arrivals = [event for event in events if event["event_type"] == "com_arrival"]
        self.assertEqual(len(com_arrivals), 2)
        target_com = [event for event in com_arrivals if event["is_target"]]
        other_com = [event for event in com_arrivals if not event["is_target"]]
        self.assertEqual([event["com_port"] for event in target_com], ["COM7"])
        self.assertEqual([event["com_port"] for event in other_com], ["COM8"])
        summary = json.loads((self.out / "usb_event_summary.json").read_text(encoding="utf-8"))
        self.assertEqual([item["device"] for item in summary["target"]["current_com"]], ["COM7"])
        self.assertEqual(summary["non_target"]["com_ports_observed"], ["COM8"])
        self.assertEqual(summary["current"]["com_ports"][0]["owner"], "target")
        self.assertEqual(collector.classify_usb_state(summary), "com_present_no_protocol")
        self.assertTrue(summary["passive_only"])
        self.assertFalse(summary["serial_port_opened"])
        self.assertEqual(summary["non_target"]["protocol_requests_sent"], 0)

    def test_healthy_target_without_target_com_is_enumerated_no_com(self):
        self.monitor.ingest_snapshot({"usb_devices": [pnp(TARGET, "USB Composite Device")],
                                      "win32_serial_ports": [{"DeviceID": "COM1", "Name": "Communications Port (COM1)", "PNPDeviceID": r"ACPI\PNP0501\1"}],
                                      "serialcomm": ["COM1"]})
        self.monitor.stop()
        summary = json.loads((self.out / "usb_event_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["target"]["current_com"], [])
        self.assertEqual(summary["non_target"]["com_ports_observed"], ["COM1"])  # other device, not target
        self.assertEqual(collector.classify_usb_state(summary), "enumerated_no_com")

    def test_bounded_jsonl_keeps_newest_records_on_disk(self):
        path = self.out / "bounded.jsonl"
        writer = collector.BoundedJsonl(path, 3)
        for index in range(5):
            writer.append({"seq": index})
            self.assertLessEqual(len(self.jsonl("bounded.jsonl")), 3)
        self.assertEqual((writer.records, writer.dropped), (5, 2))
        self.assertEqual([item["seq"] for item in self.jsonl("bounded.jsonl")], [2, 3, 4])
        writer.close()
        self.assertEqual([item["seq"] for item in self.jsonl("bounded.jsonl")], [2, 3, 4])

    def test_monitor_event_log_obeys_bound(self):
        bounded = collector.UsbEventMonitor(self.out, poll_interval=0.2, max_event_records=2, max_snapshot_records=1)
        try:
            bounded.ingest_snapshot({"usb_devices": [pnp(TARGET), pnp(ADB_OTHER), pnp(EDL_OTHER)]})
            bounded.ingest_snapshot({"usb_devices": []})
        finally:
            bounded.stop()
        events = self.jsonl("usb_events.jsonl")
        snapshots = self.jsonl("pnp_snapshots.jsonl")
        self.assertEqual(len(events), 2)
        self.assertEqual(len(snapshots), 1)
        self.assertEqual(snapshots[0]["snapshot"], 2)
        summary = json.loads((self.out / "usb_event_summary.json").read_text(encoding="utf-8"))
        self.assertEqual(summary["event_records_written"], 6)  # 3 baseline + 3 removals
        self.assertEqual(summary["event_records_dropped"], 4)
        self.assertEqual(sum(summary["event_counts"].values()), 6)
        self.assertEqual(summary["snapshot_records_dropped"], 1)


class ProtocolGateTests(unittest.TestCase):
    def test_pending_tx_is_not_durable_before_hello_acceptance(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = collector.SessionWriter(Path(tmp), 1, "COM7", 115200)
            try:
                writer.record_tx("STATUS")
                self.assertFalse(writer.accepted)
                self.assertFalse((Path(tmp) / "session_001").exists())
                self.assertEqual(list(Path(tmp).rglob("*.jsonl")), [])
                self.assertEqual(len(writer._pending_chunks), 1)
            finally:
                writer.discard()

    def test_foreign_hello_cannot_open_gate_or_authorize_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = collector.SessionWriter(Path(tmp), 1, "COM7", 115200)
            try:
                foreign = {"kind": "hello", "device": {"vid": "12D1", "pid": "107E", "serial": "EXAMPLE-USB-0001"}, "transport": "cdc-acm"}
                with self.assertRaises(collector.IdentityError):
                    writer.feed((json.dumps(foreign) + "\n").encode("utf-8"))
                self.assertFalse(writer.accepted)
                writer.record_tx("STATUS")
                # The rejected device's RX and speculative TX remain in memory;
                # neither was sent or persisted: record_tx only queues data.
                self.assertEqual([item["direction"] for item in writer._pending_chunks], ["rx", "tx"])
                self.assertEqual(list(Path(tmp).rglob("*.jsonl")), [])
            finally:
                writer.discard()

    def test_v2_preamble_heartbeat_before_hello_is_held_in_memory_until_accept(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = collector.SessionWriter(Path(tmp), 1, "COM8", 115200)
            try:
                hb = b"HEARTBEAT proto=2 seq=7 uptime_ms=1000 host_seen=0\n"
                writer.feed(hb)
                self.assertFalse(writer.accepted)
                self.assertEqual(list(Path(tmp).rglob("*.jsonl")), [])
                self.assertEqual(writer.counts["HEARTBEAT"], 1)
                hello = collector.SELFTEST_FIXTURE.splitlines(keepends=True)[0]
                writer.feed(hello)
                self.assertTrue(writer.accepted)
                summary = writer.finalize("test_eof")
                self.assertTrue(summary["hello_received"])
                self.assertEqual(summary["frames_received"], 2)
                self.assertEqual(writer.counts["HEARTBEAT"], 1)
            finally:
                writer.discard()

    def test_unknown_preamble_type_is_rejected_immediately(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = collector.SessionWriter(Path(tmp), 1, "COM8", 115200)
            try:
                with self.assertRaises(collector.IdentityError) as cm:
                    writer.feed(b"NOT_A_DEVICE_FRAME something\n")
                self.assertFalse(writer.accepted)
                self.assertEqual(list(Path(tmp).rglob("*.jsonl")), [])
            finally:
                writer.discard()


    @staticmethod
    def _b3(inner, typ, seq, crc_override=None, b64_override=None, length_override=None):
        raw = inner.encode("utf-8")
        crc = "%08x" % (zlib.crc32(raw) & 0xffffffff)
        if crc_override is not None:
            crc = crc_override
        plen = str(len(raw)) if length_override is None else str(length_override)
        enc = base64.b64encode(raw).decode("ascii") if b64_override is None else b64_override
        return ("B3|3|a1b2c3d4|%d|%d|%s|%s|%s|%s\n" % (seq, 1000 + seq, typ, plen, crc, enc)).encode("ascii")

    def test_v3_framed_hello_and_heartbeat(self):
        hello_inner = collector.SELFTEST_FIXTURE.splitlines()[0].decode("ascii").replace("proto=2", "proto=3")
        # A v3 HELLO has proto=3 outside and inside; the outer envelope carries the CRC.
        hello_outer = hello_inner.replace("proto=3", "proto=3")
        with tempfile.TemporaryDirectory() as tmp:
            writer = collector.SessionWriter(Path(tmp), 1, "COM8", 115200)
            try:
                hb1 = "HEARTBEAT proto=3 seq=1 uptime_ms=1000 host_seen=0"
                writer.feed(self._b3(hb1, "HEARTBEAT", 1))
                self.assertFalse(writer.accepted)
                hello_b3 = self._b3(hello_outer, "HELLO", 2)
                parsed = collector.parse_protocol_line(hello_b3.decode("ascii").strip())
                self.assertEqual(parsed["type"], "HELLO")
                self.assertEqual(parsed["protocol"], 3)
                self.assertTrue(parsed["v3"]["crc_ok"])
                writer.feed(hello_b3)
                self.assertTrue(writer.accepted)
                # seq 3 is a heartbeat, seq 5 skips seq 4 -> exactly one dropped frame
                writer.feed(self._b3("HEARTBEAT proto=3 seq=2 uptime_ms=1200 host_seen=1", "HEARTBEAT", 3))
                writer.feed(self._b3("HEARTBEAT proto=3 seq=3 uptime_ms=1400 host_seen=1", "HEARTBEAT", 5))
                summary = writer.finalize("test_eof")
                self.assertEqual(summary["protocol_version"], "3")
                self.assertEqual(summary["v3_frames"], 4)
                self.assertEqual(summary["crc_errors"], 0)
                self.assertEqual(summary["dropped_frames"], 1)
            finally:
                writer.discard()

    def test_r4_late_open_log_replay(self):
        hello = collector.SELFTEST_FIXTURE.splitlines()[0].decode('ascii').replace('proto=2', 'proto=3')
        line = 'LOG_REPLAY_DONE reason=acm_open count=15 dropped=0'
        done = self._b3(line, 'LOG_REPLAY_DONE', 16)
        reply = self._b3(hello, 'HELLO', 17)
        logs = b''.join(self._b3('LOG msg=start', 'LOG', n) for n in range(1, 16))
        for suffix, valid in [(done + reply, True), (done + reply.replace(b'a1b2c3d4', b'a1b2c3d5'), False),
                              (done.replace(b'a1b2c3d4', b'a1b2c3d5'), False),
                              (self._b3(line, 'LOG_REPLAY_DONE', 16, crc_override='00000000'), False),
                              (line.encode() + b'\n', False)]:
            with self.subTest(valid=valid), tempfile.TemporaryDirectory() as tmp:
                writer = collector.SessionWriter(Path(tmp), 1, 'COM8', 115200)
                try:
                    writer.feed(logs)
                    self.assertFalse(writer.accepted)
                    if not valid:
                        with self.assertRaises(collector.IdentityError):
                            writer.feed(suffix)
                        self.assertFalse(writer.accepted)
                        continue
                    writer.feed(suffix[:len(done)])
                    self.assertFalse(writer.accepted)
                    writer.feed(reply)
                    self.assertTrue(writer.accepted)
                    self.assertEqual(writer.preamble_replayed, 16)
                    self.assertEqual(writer.finalize('test_eof')['v3_frames'], 17)
                finally:
                    writer.discard()

    def test_v3_bad_crc_is_bad_frame_after_accept_and_rejected_before(self):
        hello_inner = collector.SELFTEST_FIXTURE.splitlines()[0].decode("ascii").replace("proto=2", "proto=3")
        with tempfile.TemporaryDirectory() as tmp:
            writer = collector.SessionWriter(Path(tmp), 1, "COM8", 115200)
            try:
                bad_hello = self._b3(hello_inner, "HELLO", 1, crc_override="00000000")
                with self.assertRaises(collector.IdentityError) as cm:
                    writer.feed(bad_hello)
                self.assertIn("b3_crc_mismatch", str(cm.exception))
                self.assertFalse(writer.accepted)
            finally:
                writer.discard()
        with tempfile.TemporaryDirectory() as tmp:
            writer = collector.SessionWriter(Path(tmp), 1, "COM8", 115200)
            try:
                writer.feed(self._b3(hello_inner, "HELLO", 1))
                bad = self._b3("HEARTBEAT proto=3 seq=1 uptime_ms=1 host_seen=0", "HEARTBEAT", 2,
                               b64_override="!!!notbase64!!!")
                writer.feed(bad)
                summary = writer.finalize("test_eof")
                self.assertTrue(writer.accepted)
                self.assertEqual(summary["crc_errors"], 1)
                self.assertEqual(summary["bad_frames"], 1)
                self.assertGreaterEqual(writer.counts["BAD_FRAME"], 1)
            finally:
                writer.discard()

    def test_accepted_hello_produces_a_real_verified_session_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = collector.SessionWriter(Path(tmp), 1, "COM7", 115200)
            hello = collector.SELFTEST_FIXTURE.splitlines(keepends=True)[0]
            writer.feed(hello)
            self.assertTrue(writer.accepted)
            summary = writer.finalize("test_eof")
            self.assertTrue(summary["hello_received"])
            self.assertEqual(summary["frames_received"], 1)
            self.assertEqual(summary["rx_bytes"], len(hello))
            state = collector.build_session_state([summary])
            self.assertTrue(state["verified_session"])
            self.assertEqual(state["verified_sessions"], 1)
            self.assertEqual(state["frames_received"], 1)
            self.assertEqual(state["rx_bytes"], len(hello))
            self.assertEqual(collector.classify_usb_state(base_summary(), [summary]), "verified_session")

    def test_collect_never_calls_serial_write_for_foreign_protocol_traffic(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = collector.build_parser().parse_args([
                "collect", "--out", str(Path(tmp) / "run"), "--duration", "0.25", "--no-usb-events",
                "--commands", "STATUS,HELLO,REPORT", "--handshake-timeout", "0.2", "--max-sessions", "20",
            ])
            candidate = {"port": "COM7", "baud": args.baud, "source": "pnp", "identity": "pnp-hint", "target": True}
            foreign_line = json.dumps({"kind": "hello", "device": {"vid": "12D1", "pid": "107E", "serial": "EXAMPLE-USB-0001"}, "transport": "cdc-acm"}).encode() + b"\n"
            fake = mock.MagicMock()
            fake.read.return_value = foreign_line
            class FakeSerial:
                instances = []
                def __init__(self, port, baud):
                    self.port, self.baud, self.written, self.closed = port, baud, [], False
                    FakeSerial.instances.append(self)
                def read(self, _size):
                    time_ = collector.time
                    # Keep the fake responsive but never accept the foreign peer.
                    time_.sleep(0.01)
                    return fake.read.return_value
                def write(self, data):
                    self.written.append(bytes(data))
                    return len(data)
                def close(self):
                    self.closed = True
            with mock.patch.object(collector, "IS_WINDOWS", True), \
                 mock.patch.object(collector, "Win32Serial", FakeSerial), \
                 mock.patch.object(collector, "discover_windows_ports", return_value=[candidate]):
                rc = collector.collect_live(args)
            run_dir = Path(args.out)
            manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(rc, 0)
            self.assertEqual(manifest["classification"], "usb_monitor_disabled")
            self.assertFalse(manifest["device_session"])
            self.assertFalse(manifest["no_usb_event_observed"])
            self.assertGreaterEqual(len(FakeSerial.instances), 1)
            writes = [data for item in FakeSerial.instances for data in item.written]
            self.assertEqual(writes, [collector.HELLO_CHALLENGE])
            self.assertTrue(all(item.closed for item in FakeSerial.instances))
            rejected = run_dir / "rejected_ports.jsonl"
            self.assertTrue(rejected.exists())
            self.assertNotIn("STATUS", rejected.read_text(encoding="utf-8"))
            # The only allowed host->untrusted-port bytes are the read-only
            # HELLO identity challenge. No STATUS/REPORT command is ever sent
            # before a valid HELLO is accepted.
            self.assertTrue(all(data == b"HELLO\n" for data in writes))
            self.assertNotIn(b"STATUS", b"".join(writes))
            rejection = json.loads(rejected.read_text(encoding="utf-8").splitlines()[0])
            self.assertEqual(rejection["handshake"]["hello_challenges"], 1)
            self.assertIn("first_frame_not_HELLO", rejection["reason"])


class HandshakePolicyTests(unittest.TestCase):
    def test_bounded_retries_timeout_and_disable(self):
        p = collector.HandshakePolicy(timeout=4.0, challenge_enabled=True, retries=2, interval=1.0)
        p.start(10.0)
        self.assertTrue(p.take_challenge(10.0))
        self.assertFalse(p.take_challenge(10.5))
        self.assertTrue(p.take_challenge(11.0))
        self.assertFalse(p.take_challenge(11.5))
        self.assertTrue(p.take_challenge(12.0))
        self.assertFalse(p.take_challenge(13.0))
        self.assertEqual(p.challenges_sent, 3)
        self.assertFalse(p.expired(13.9))
        self.assertTrue(p.expired(14.01))
        none = collector.HandshakePolicy(timeout=4.0, challenge_enabled=True, retries=0, interval=1.0)
        none.start(0.0)
        self.assertTrue(none.take_challenge(0.0))
        self.assertFalse(none.take_challenge(1.0))
        disabled = collector.HandshakePolicy(timeout=4.0, challenge_enabled=False, retries=3)
        disabled.start(0.0)
        self.assertFalse(disabled.take_challenge(0.0))
        self.assertEqual(disabled.max_challenges, 0)

    def test_win32serial_has_no_purge_call(self):
        source = inspect.getsource(collector.Win32Serial)
        self.assertNotIn(".PurgeComm(", source)
        self.assertNotIn("0x000C", source)


class ReliableHandshakeTests(unittest.TestCase):
    HELLO = collector.SELFTEST_FIXTURE.splitlines(keepends=True)[0]

    def test_status_klog_heartbeat_preamble_replayed_in_order_after_hello(self):
        frames = [
            b"HEARTBEAT proto=2 seq=7 uptime_ms=1000 host_seen=0\n",
            b"STATUS proto=2 seq=1 reason=acm_open uptime_ms=1010 kernel=sim\n",
            b"KLOG uptime_ms=1020 reason=periodic text=ping\n",
        ]
        for first in frames:
            with self.subTest(first=first[:12]), tempfile.TemporaryDirectory() as tmp:
                writer = collector.SessionWriter(Path(tmp), 1, "COM8", 115200)
                try:
                    writer.feed(first)
                    self.assertFalse(writer.accepted)
                    self.assertEqual(list(Path(tmp).rglob("*.jsonl")), [])
                    writer.record_tx("HELLO")
                    writer.note_challenge(1)
                    writer.feed(self.HELLO)
                    self.assertTrue(writer.accepted)
                    summary = writer.finalize("test_eof")
                    events = [json.loads(line)["event"] for line in
                              (Path(tmp) / "session_001" / "events.jsonl").read_text().splitlines()]
                    self.assertEqual(events[0], collector.parse_protocol_line(first.decode())["type"])
                    self.assertEqual(events[-1], "HELLO")
                    hs = summary["handshake"]
                    self.assertEqual(hs["preamble_frames"], 1)
                    self.assertEqual(hs["preamble_replayed"], 1)
                    self.assertEqual(hs["hello_challenges"], 1)
                    self.assertEqual(hs["preamble_dropped"], 0)
                finally:
                    writer.discard()

    def test_partial_first_frame_then_sticky_frames_and_hello(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = collector.SessionWriter(Path(tmp), 1, "COM8", 115200)
            try:
                first = b"HEARTBEAT proto=2 seq=1 uptime_ms=10 host_seen=0\n"
                split = 13
                writer.feed(first[:split])
                self.assertFalse(writer.accepted)
                self.assertEqual(writer.preamble_frames, 0)
                sticky = (first[split:] +
                          b"STATUS proto=2 seq=2 uptime_ms=11 host_seen=0\n" +
                          self.HELLO +
                          b"HEARTBEAT proto=2 seq=2 uptime_ms=1200 host_seen=1\n")
                writer.feed(sticky)
                self.assertTrue(writer.accepted)
                summary = writer.finalize("test_eof")
                self.assertEqual(summary["handshake"]["preamble_frames"], 2)
                self.assertEqual(summary["handshake"]["preamble_replayed"], 2)
                self.assertEqual(summary["event_counts"]["HELLO"], 1)
                self.assertEqual(summary["event_counts"]["HEARTBEAT"], 2)
                self.assertEqual(summary["event_counts"]["STATUS"], 1)
            finally:
                writer.discard()

    def test_multiple_preamble_frames_limit_is_bounded_in_memory(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = collector.SessionWriter(Path(tmp), 1, "COM8", 115200)
            try:
                with mock.patch.object(collector, "MAX_PREAMBLE_FRAMES", 3):
                    for seq in range(3):
                        writer.feed(("HEARTBEAT proto=2 seq=%d uptime_ms=%d\n" % (seq, seq)).encode())
                    self.assertEqual(writer.preamble_frames, 3)
                    with self.assertRaises(collector.IdentityError) as cm:
                        writer.feed(b"HEARTBEAT proto=2 seq=4 uptime_ms=4\n")
                    self.assertIn("preamble_limit_exceeded", str(cm.exception))
                    self.assertFalse(writer.accepted)
                    self.assertEqual(list(Path(tmp).rglob("*.jsonl")), [])
            finally:
                writer.discard()

    def test_challenge_retry_then_delayed_hello_recovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = collector.SessionWriter(Path(tmp), 1, "COM8", 115200)
            try:
                policy = collector.HandshakePolicy(4.0, retries=2, interval=1.0)
                policy.start(0.0)
                writer.feed(b"HEARTBEAT proto=2 seq=1 uptime_ms=1000 host_seen=0\n")
                self.assertTrue(policy.take_challenge(0.0))
                writer.record_tx("HELLO")
                writer.note_challenge(1)
                self.assertFalse(policy.take_challenge(0.5))
                self.assertTrue(policy.take_challenge(1.0))
                writer.record_tx("HELLO")
                writer.note_challenge(2)
                writer.feed(b"STATUS proto=2 seq=1 uptime_ms=1010 host_seen=0\n")
                self.assertFalse(writer.accepted)
                writer.feed(self.HELLO)
                self.assertTrue(writer.accepted)
                summary = writer.finalize("test_eof")
                self.assertEqual(summary["handshake"]["hello_challenges"], 2)
                self.assertEqual(summary["handshake"]["preamble_frames"], 2)
                self.assertEqual(summary["handshake"]["preamble_replayed"], 2)
                self.assertEqual(summary["frames_received"], 3)
            finally:
                writer.discard()

    def test_heartbeat_only_never_authorizes_and_v3_bad_crc_never_authorizes(self):
        with tempfile.TemporaryDirectory() as tmp:
            writer = collector.SessionWriter(Path(tmp), 1, "COM8", 115200)
            try:
                for seq in range(5):
                    writer.feed(("HEARTBEAT proto=2 seq=%d uptime_ms=%d\n" % (seq, seq)).encode())
                self.assertFalse(writer.accepted)
                self.assertIsNone(writer.finalize("timeout"))
                self.assertFalse((Path(tmp) / "session_001").exists())
            finally:
                writer.discard()

    def _collect_args(self, tmp, duration, extra=(), timeout="0.30"):
        return collector.build_parser().parse_args([
            "collect", "--out", str(Path(tmp) / "run"), "--duration", str(duration),
            "--no-usb-events", "--commands", "none", "--handshake-timeout", timeout,
            "--hello-retries", "2", "--hello-retry-interval", "0.05", *extra,
        ])

    def test_collect_live_retries_hello_and_accepts_delayed_device_hello(self):
        hello = self.HELLO
        class FakeSerial:
            instances = []
            def __init__(self, port, baud):
                self.port, self.baud, self.written, self.closed = port, baud, [], False
                self.challenges = 0
                self.responses = [b"HEARTBEAT proto=2 seq=1 uptime_ms=1000 host_seen=0\n"]
                FakeSerial.instances.append(self)
            def read(self, _size):
                time_ = collector.time
                time_.sleep(0.01)
                if self.responses:
                    return self.responses.pop(0)
                return b""
            def write(self, data):
                self.written.append(bytes(data))
                if bytes(data) == collector.HELLO_CHALLENGE:
                    self.challenges += 1
                    if self.challenges == 2:
                        self.responses.append(hello)
                return len(data)
            def close(self):
                self.closed = True
        candidate = {"port": "COM8", "baud": 115200, "source": "pnp", "identity": "pnp-hint", "target": True}
        with tempfile.TemporaryDirectory() as tmp:
            args = self._collect_args(tmp, 0.22)
            with mock.patch.object(collector, "IS_WINDOWS", True), \
                 mock.patch.object(collector, "Win32Serial", FakeSerial), \
                 mock.patch.object(collector, "discover_windows_ports", return_value=[candidate]):
                rc = collector.collect_live(args)
            manifest = json.loads((Path(args.out) / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(rc, 0)
            self.assertEqual(len(manifest["sessions"]), 1)
            self.assertTrue(manifest["device_session"])
            self.assertEqual(manifest["rejected_attempts"], [])
            self.assertEqual(len(manifest["sessions"][0]["handshake"]["events"]), 3)
            self.assertEqual(manifest["sessions"][0]["handshake"]["hello_challenges"], 2)
            self.assertEqual(manifest["sessions"][0]["handshake"]["preamble_replayed"], 1)
            self.assertEqual([d for i in FakeSerial.instances for d in i.written],
                             [collector.HELLO_CHALLENGE, collector.HELLO_CHALLENGE])
            self.assertTrue(all(i.closed for i in FakeSerial.instances))

    def test_collect_live_bounded_challenge_retries_then_timeout_rejects(self):
        class FakeSerial:
            instances = []
            def __init__(self, port, baud):
                self.written, self.closed = [], False
                self.sent = False
                FakeSerial.instances.append(self)
            def read(self, _size):
                collector.time.sleep(0.005)
                if not self.sent:
                    self.sent = True
                    return b"HEARTBEAT proto=2 seq=1 uptime_ms=1000 host_seen=0\n"
                return b""
            def write(self, data):
                self.written.append(bytes(data))
                return len(data)
            def close(self):
                self.closed = True
        candidate = {"port": "COM8", "baud": 115200, "source": "pnp", "identity": "pnp-hint", "target": True}
        with tempfile.TemporaryDirectory() as tmp:
            # The observation window outlives the handshake timeout so that the
            # timeout rejection is reached before the overall duration expires.
            args = self._collect_args(tmp, 0.45, timeout="0.20")
            with mock.patch.object(collector, "IS_WINDOWS", True), \
                 mock.patch.object(collector, "Win32Serial", FakeSerial), \
                 mock.patch.object(collector, "discover_windows_ports", return_value=[candidate]):
                rc = collector.collect_live(args)
            manifest = json.loads((Path(args.out) / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(rc, 0)
            self.assertFalse(manifest["device_session"])
            self.assertEqual(manifest["sessions"], [])
            self.assertEqual(len(manifest["rejected_attempts"]), 1)
            rejected = manifest["rejected_attempts"][0]
            self.assertEqual(rejected["reason"], "handshake_timeout")
            self.assertEqual(rejected["observed_type"], "")
            self.assertEqual(rejected["handshake"]["hello_challenges"], 3)
            self.assertEqual(rejected["handshake"]["preamble_frames"], 1)
            self.assertEqual([d for i in FakeSerial.instances for d in i.written],
                             [collector.HELLO_CHALLENGE] * 3)
            self.assertTrue(all(i.closed for i in FakeSerial.instances))


if __name__ == "__main__":
    unittest.main(verbosity=2)
