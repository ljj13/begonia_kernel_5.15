#!/usr/bin/env python3
import importlib.util
import pathlib
import unittest

MOD = pathlib.Path(__file__).resolve().parent.parent / "parse_boot_observer.py"
spec = importlib.util.spec_from_file_location("parse_boot_observer", MOD)
pbo = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pbo)

HDR = ("# begonia_android_diag v1\n"
       "# evidence_semantics=exec_or_exit_or_mount_result_observed; exec_is_not_service_ready\n"
       "META\tbackend\tproc_only\nMETA\tsysfs_exported\t0\n"
       "META\tevent_producers\tsched_process_exec,sched_process_exit,kretprobe:path_mount\n"
       "META\treadiness_observable\t0\n")


def ev(seq, typ, pid, old, comm, name, extra="-", flags="0x0", ret=0, ns=1000):
    return f"EVENT\t{seq}\t{ns}\t{typ}\t{pid}\t{old}\t{comm}\t{name}\t{extra}\t{flags}\t{ret}"


class ProducerSemanticsTests(unittest.TestCase):
    def test_no_producer_stages_are_unknown(self):
        r = pbo.parse(HDR + ev(1, "EXEC", 1, 0, "init", "/init") + "\n")
        self.assertEqual(r["schema"], "begonia-android-early-observation/2")
        for s in ("boot_completed", "health_HAL", "apexd"):
            if s in r["stages"]:
                self.assertEqual(r["stages"][s]["status"], "UNKNOWN")
                self.assertIsNone(r["stages"][s]["kernel_producer"])
        self.assertIn("boot_completed", r["producers_with_no_kernel_event"])
        self.assertIn("health_HAL", r["producers_with_no_kernel_event"])
        self.assertFalse(r["boot_completed_observed"])
        self.assertFalse(r["ready_observed"])

    def test_named_stage_is_labelled_host_heuristic(self):
        r = pbo.parse(HDR + ev(1, "EXEC", 100, 1, "servicemanager", "/system/bin/servicemanager") + "\n")
        st = r["stages"]["servicemanager"]
        self.assertEqual(st["status"], "exec_observed")
        self.assertEqual(st["source"], "TRACEPOINT:sched_process_exec")
        self.assertEqual(st["source_kind"], "HOST_HEURISTIC_FROM_KERNEL_EVENT")
        self.assertTrue(st["host_inferred"])
        self.assertTrue(st["kernel_event_observed"])
        self.assertFalse(st["ready_observed"])
        self.assertEqual(st["claim"], "exec_observed_not_service_ready")
        self.assertIn("comm == servicemanager", st["host_heuristic"])

    def test_mount_stage_is_not_stage_completion(self):
        r = pbo.parse(HDR + ev(1, "MOUNT", 12, 0, "init", "/dev/block/by-name/super", "ext4", "0x0", 0) + "\n")
        st = r["stages"]["super_mount"]
        self.assertEqual(st["status"], "mount_ok")
        self.assertEqual(st["claim"], "mount_ok_not_service_ready")
        self.assertFalse(st["ready_observed"])
        self.assertTrue(st["host_inferred"])

    def test_ambiguous_exec_not_claimed_as_system_server(self):
        r = pbo.parse(HDR + ev(1, "EXEC", 300, 1, "app_process64", "/system/bin/app_process64") + "\n")
        self.assertEqual(r["stages"]["system_server"]["status"], "UNKNOWN")
        self.assertEqual(r["stages"]["zygote"]["status"], "UNKNOWN")

    def test_raw_events_and_meta_kept(self):
        r = pbo.parse(HDR + ev(1, "EXEC", 1, 0, "init", "/init") + "\n" + ev(2, "EXIT", 1, 0, "init", "-") + "\n")
        self.assertEqual(r["meta"]["backend"], "proc_only")
        self.assertEqual(r["meta"]["sysfs_exported"], "0")
        self.assertEqual(r["meta"]["readiness_observable"], "0")
        self.assertEqual([e["type"] for e in r["events"]], ["EXEC", "EXIT"])
        self.assertEqual(r["stages"]["first_stage_init"]["status"], "exec_observed")


if __name__ == "__main__":
    unittest.main()
