#!/usr/bin/env python3
import importlib.util
import pathlib
import unittest

MOD = pathlib.Path(__file__).resolve().parent.parent / "parse_boot_observer.py"
spec = importlib.util.spec_from_file_location("parse_boot_observer", MOD)
pbo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pbo)

HDR = "# begonia_android_diag v1\n# evidence_semantics=exec_or_exit_or_mount_result_observed; exec_is_not_service_ready\n"


def snapshot(lines, meta=True):
    s = HDR
    if meta:
        s += "META\tcapacity\t512\nMETA\tstored\t5\nMETA\tnext_seq\t6\nMETA\tdropped\t0\n"
        s += "META\tprobe_exec\tREGISTERED(0)\nMETA\tprobe_exit\tREGISTERED(0)\nMETA\tprobe_mount\tREGISTERED(0)\n"
    return s + "\n".join(lines) + "\n"


def ev(seq, typ, pid, old, comm, name, extra="-", flags="0x0", ret=0, ns=1000):
    return f"EVENT\t{seq}\t{ns}\t{typ}\t{pid}\t{old}\t{comm}\t{name}\t{extra}\t{flags}\t{ret}"


class BootObserverTests(unittest.TestCase):
    def test_empty_or_missing_is_unknown_not_success(self):
        for txt in ("", "garbage\n", None):
            r = pbo.parse(txt or "")
            self.assertFalse(r["source_present"])
            self.assertTrue(all(v["status"] == "UNKNOWN" for v in r["stages"].values()))
            self.assertFalse(r["boot_completed_observed"])

    def test_exec_mount_and_never_ready(self):
        lines = [
            ev(1, "EXEC", 1, 0, "init", "/init"),
            ev(2, "MOUNT", 12, 0, "init", "/dev/block/by-name/metadata", "ext4", "0x0", 0),
            ev(3, "MOUNT", 12, 0, "init", "/dev/block/by-name/super", "ext4", "0x0", 0),
            ev(4, "MOUNT", 12, 0, "init", "system", "ext4", "0x0", 0),
            ev(5, "MOUNT", 12, 0, "init", "vendor", "ext4", "0x0", 0),
            ev(6, "MOUNT", 12, 0, "init", "/dev/block/loop0", "ext4", "0x0", 0),
            ev(7, "EXEC", 100, 1, "servicemanager", "/system/bin/servicemanager"),
            ev(8, "EXIT", 100, 0, "servicemanager", "-"),
            ev(9, "MOUNT", 12, 0, "init", "bad", "ext4", "0x0", -13),
        ]
        r = pbo.parse(snapshot(lines), observed_at="2026-12-24T00:00:00+00:00")
        self.assertTrue(r["source_present"])
        self.assertEqual(r["stages"]["first_stage_init"]["status"], "exec_observed")
        self.assertEqual(r["stages"]["metadata_mount"]["status"], "mount_ok")
        self.assertEqual(r["stages"]["super_mount"]["status"], "mount_ok")
        self.assertEqual(r["stages"]["vendor_mount"]["status"], "mount_ok")
        self.assertEqual(r["stages"]["servicemanager"]["status"], "exec_observed")
        self.assertEqual(r["stages"]["product_mount"]["status"], "UNKNOWN")
        self.assertEqual(r["stages"]["system_server"]["status"], "UNKNOWN")
        self.assertFalse(r["service_ready_observed"])
        self.assertFalse(r["boot_completed_observed"])
        self.assertEqual([e["type"] for e in r["events"]].count("EXIT"), 1)
        m = [e for e in r["events"] if e["type"] == "MOUNT"][-1]
        self.assertEqual(m["result"], "MOUNT_FAILED")
        self.assertEqual(r["deepest_raw_event_stage"], "servicemanager")

    def test_meta_probe_failure_is_not_hidden(self):
        r = pbo.parse(snapshot([ev(1, "EXIT", 1, 0, "init", "-")],
                               meta=False) + "META\tprobe_mount\tFAILED(-38)\n")
        self.assertEqual(r["meta"]["probe_mount"], "FAILED(-38)")
        self.assertEqual(r["stages"]["first_stage_init"]["status"], "UNKNOWN")

    def test_malformed_line_does_not_invent_event(self):
        r = pbo.parse(snapshot([ev(1, "EXEC", 1, 0, "init", "/init"), "EVENT\tbad"]))
        self.assertEqual(len(r["events"]), 1)
        self.assertEqual(len(r["parse_errors"]), 1)

    def test_second_stage_by_system_path(self):
        r = pbo.parse(snapshot([ev(1, "EXEC", 2, 1, "init", "/system/bin/init")]))
        self.assertEqual(r["stages"]["second_stage_init"]["status"], "exec_observed")
        self.assertEqual(r["stages"]["first_stage_init"]["status"], "UNKNOWN")


if __name__ == "__main__":
    unittest.main()
