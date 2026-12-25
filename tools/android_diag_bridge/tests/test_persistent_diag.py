#!/usr/bin/env python3
"""Host-only P6 tests; no ADB, pstore read, QEMU, or device is touched."""
import importlib.util
import pathlib
import unittest

MOD = pathlib.Path(__file__).resolve().parent.parent / "parse_persistent_diag.py"
spec = importlib.util.spec_from_file_location("parse_persistent_diag", MOD)
pd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pd)


def rec(seq, kind, milestone, state, pid=100, comm="servicemanager", ret=0,
        boot="0123456789abcdef", ns=1000, extra="-", name=None, comm_override=None):
    if name is None:
        name = "/system/bin/" + milestone
    fields = (f"boot={boot} seq={seq} mono_ns={ns + seq} kind={kind} "
              f"milestone={milestone} state={state} pid={pid} old_pid=0 comm={comm} "
              f"name={name} extra={extra} flags=0x0 ret={ret}")
    return "[    1.234567] BEGONIA_ANDROID_DIAG_V2 " + fields + f" fnv1a={pd.fnv1a(fields):08x}"


class PersistentTests(unittest.TestCase):
    def test_exec_is_not_ready_and_probe_not_recorded(self):
        r = pd.parse(rec(1, "EXEC", "servicemanager", "EXECUTED"))
        self.assertEqual(r["valid_records"], 1)
        s = r["boots"][0]["milestones"]["servicemanager"]
        self.assertEqual(s["observed_state"], "EXECUTED")
        self.assertEqual(s["current_certainty"], "complete_for_observed_tail_unknown")
        self.assertFalse(r["service_ready_observed"])
        r = pd.parse(rec(1, "EXEC", "servicemanager", "READY"))
        self.assertEqual(r["valid_records"], 0)
        self.assertEqual(r["invalid_records"][0]["why"], "illegal_kind_state")
        self.assertTrue(r["boots"] == [])

    def test_only_exact_trusted_ready_evidence(self):
        text = "\n".join([
            rec(1, "EXEC", "selinux_init", "EXECUTED", pid=1, comm="init", name="/init"),
            rec(2, "SELINUX_READY", "selinux_init", "READY", pid=1, comm="init", extra="policy-initialized", name="-"),
        ])
        r = pd.parse(text)
        self.assertEqual(r["valid_records"], 2)
        self.assertEqual(r["boots"][0]["milestones"]["selinux_init"]["observed_state"], "READY")
        self.assertTrue(r["whole_boot_complete"])
        # A ready mount pertains to one operation and cannot mark any service.
        text = rec(1, "MOUNT", "first_stage_mount", "READY", pid=1, comm="init", extra="erofs", name="mount-source-redacted")
        r = pd.parse(text)
        b = r["boots"][0]
        self.assertEqual(b["milestones"]["first_stage_mount"]["observed_state"], "READY")
        self.assertEqual(b["milestones"]["servicemanager"]["observed_state"], "UNKNOWN")
        self.assertEqual(b["milestones"]["selinux_init"]["observed_state"], "UNKNOWN")
        # Return code and READY state must agree, and a mount is only pid 1.
        for bad in (
            rec(1, "MOUNT", "first_stage_mount", "READY", pid=1, comm="init", extra="erofs", ret=-13),
            rec(1, "MOUNT", "first_stage_mount", "READY", pid=200, comm="init", extra="erofs"),
            rec(1, "MOUNT", "selinux_init", "READY", pid=1, comm="init", extra="erofs"),
        ):
            self.assertEqual(pd.parse(bad)["valid_records"], 0)

    def test_restart_keeps_old_boot_evidence_separate(self):
        old = "\n".join([
            rec(1, "EXEC", "vold", "EXECUTED", comm="vold", name="/system/bin/vold", boot="aaaaaaaaaaaaaaaa"),
            rec(2, "EXIT", "vold", "EXITED", comm="vold", name="-", boot="aaaaaaaaaaaaaaaa"),
        ])
        new = "\n".join([
            rec(1, "EXEC", "zygote", "EXECUTED", comm="zygote64", name="allowlisted-zygote-exec", boot="bbbbbbbbbbbbbbbb"),
            rec(2, "EXEC", "system_server", "EXECUTED", pid=500, comm="system_server", name="allowlisted-system-server-exec", boot="bbbbbbbbbbbbbbbb"),
        ])
        r = pd.parse(old + "\nsome unrelated console line\n" + new)
        self.assertEqual(r["valid_records"], 4)
        self.assertEqual(len(r["boots"]), 2)
        self.assertEqual(r["boots"][0]["boot"], "a" * 16)
        self.assertEqual(r["boots"][0]["milestones"]["vold"]["observed_state"], "EXITED")
        self.assertEqual(r["boots"][0]["milestones"]["zygote"]["observed_state"], "UNKNOWN")
        self.assertEqual(r["boots"][1]["milestones"]["vold"]["observed_state"], "UNKNOWN")
        self.assertEqual(r["boots"][1]["milestones"]["system_server"]["observed_state"], "EXECUTED")
        self.assertTrue(r["whole_boot_complete"])

    def test_truncation_checksum_and_tail_are_not_success(self):
        good = rec(1, "EXEC", "servicemanager", "EXECUTED")
        whole = pd.parse(good)
        self.assertEqual(whole["valid_records"], 1)
        # Kernel timestamp/prefix may be added or removed. Remove suffix, drop
        # a checksum digit, or flip a payload byte: complete record/CRC fails.
        for bad in (good[:good.rindex(" fnv1a")],
                    good.replace("pid=100", "pid=101"), good[:-1]):
            r = pd.parse(bad)
            self.assertEqual(r["valid_records"], 0, bad)
            self.assertEqual(r["invalid_fragments"], 1)
            self.assertEqual(r["boots"], [], "no status inferred from damaged record")
            self.assertFalse(r["whole_boot_complete"])
        # A flipped checksum character is rejected; a later valid fact survives.
        r = pd.parse(good.replace("fnv1a=", "fnv1a=0", 1).replace("fnv1a=0", "fnv1a=1", 1) + "\n" + rec(2, "EXEC", "vold", "EXECUTED", comm="vold", name="/system/bin/vold"))
        self.assertEqual(r["valid_records"], 1)
        self.assertEqual(r["invalid_fragments"], 1)
        self.assertEqual(r["boots"][0]["gaps"], [{"before_seq": 2, "missing_count": 1}])
        self.assertFalse(r["boots"][0]["complete"])
        self.assertFalse(r["whole_boot_complete"])
        self.assertEqual(r["boots"][0]["milestones"]["servicemanager"]["observed_state"], "UNKNOWN")
        self.assertEqual(r["boots"][0]["milestones"]["vold"]["current_certainty"], "STALE_OR_UNKNOWN_GAPS")

    def test_overwrite_middle_gap_and_unknown_tail(self):
        # Simulates bounded ramoops console wrap: first and last records remain,
        # middle is gone. Sequence gap is evidence of loss, not a fabricated event.
        lines = [rec(1, "EXEC", "vold", "EXECUTED", comm="vold", name="/system/bin/vold"),
                 rec(3, "EXEC", "zygote", "EXECUTED", comm="zygote64", name="allowlisted-zygote-exec")]
        r = pd.parse("\n".join(lines))
        b = r["boots"][0]
        self.assertEqual(b["min_seq"], 1)
        self.assertEqual(b["next_expected_seq"], 4)
        self.assertEqual(b["gaps"], [{"before_seq": 3, "missing_count": 1}])
        self.assertEqual(b["milestones"]["servicemanager"]["observed_state"], "UNKNOWN")
        self.assertEqual(b["milestones"]["first_stage_mount"]["observed_state"], "UNKNOWN")
        self.assertEqual(b["milestones"]["zygote"]["observed_state"], "EXECUTED")
        self.assertFalse(b["complete"])
        self.assertFalse(b["tail_absence_detectable"])
        self.assertFalse(r["whole_boot_complete"])
        # Starting mid-ring with first surviving seq=42 is a detectable gap.
        r = pd.parse(rec(42, "EXEC", "vold", "EXECUTED", comm="vold", name="/system/bin/vold"))
        self.assertEqual(r["boots"][0]["gaps"], [{"before_seq": 42, "missing_count": 41}])
        self.assertFalse(r["whole_boot_complete"])

    def test_duplicate_does_not_double_evidence(self):
        line = rec(1, "SELINUX_READY", "selinux_init", "READY", pid=1, comm="init", extra="policy-initialized", name="-")
        r = pd.parse(line + "\n" + line)
        self.assertEqual(r["valid_records"], 2)
        self.assertEqual(r["invalid_records"][0]["why"], "duplicate_seq")
        self.assertTrue(r["boots"][0]["duplicate_seq"])
        self.assertFalse(r["whole_boot_complete"])
        self.assertEqual(r["boots"][0]["milestones"]["selinux_init"]["valid_record_count"], 1)

    def test_blocked_negative_mount_remains_visible(self):
        r = pd.parse(rec(1, "MOUNT", "first_stage_mount", "BLOCKED", pid=1, comm="init", extra="erofs", ret=-13, name="mount-source-redacted"))
        self.assertEqual(r["boots"][0]["milestones"]["first_stage_mount"]["observed_state"], "BLOCKED")
        self.assertEqual(r["boots"][0]["records"][0]["ret"], -13)
        self.assertFalse(r["service_ready_observed"])


if __name__ == "__main__":
    unittest.main()
