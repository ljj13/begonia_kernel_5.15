"""Offline P3-C.29 E5 preflight tests over the existing E4 baseline.

This is not an E5 authorization generator, gate, or dry-run runner.  It reads
the existing E4 documents and scripts.  Policy tests mutate only deep copies
in RAM.  The one quota-reset copy models the historical pre-write state of E4
solely to exercise reserve/record rules without consuming or writing anything.
No token is printed or saved.  No stage script, ADB, fastboot, serial port,
Dashboard server, Collector process, or authorization CLI is executed.
"""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import re
import sys
import unittest
from pathlib import Path

sys.dont_write_bytecode = True

REPO = Path(__file__).resolve().parents[2]
WORKSPACE = REPO.parent
P36 = WORKSPACE / "__wsl" / "p36"
AUTH_DIR = P36 / "auth"
STAGE = P36 / "stage"
EVIDENCE = REPO / "evidence" / "p3c29" / "e5_preflight"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8-sig")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


@unittest.skipUnless((AUTH_DIR / "verify_experiment_authorization.py").is_file(),
                     "existing E4 authorization verifier is not present at the audited path")
class ExistingE4PolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = AUTH_DIR / "verify_experiment_authorization.py"
        spec = importlib.util.spec_from_file_location("e4_verifier_iut", path)
        cls.mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.mod)
        cls.auth = cls.mod.load_json(AUTH_DIR / "experiment_authorization.json")
        cls.ledger = cls.mod.load_json(AUTH_DIR / "experiment_ledger.json")
        cls.digest = cls.mod.authorization_digest(cls.auth)
        cls.exp = cls.auth["experiments"][0]
        cls.image = AUTH_DIR / "images" / cls.exp["image_filename"]
        cls.recovery = cls.mod.to_host_path(cls.auth["recovery"]["image_path"])

    def setUp(self):
        # No on-disk document is ever passed to a mutating pure function.
        self.a = copy.deepcopy(self.auth)
        self.l = copy.deepcopy(self.ledger)

    def historical_e4_quota(self):
        ledger = copy.deepcopy(self.ledger)
        row = ledger["experiments"]["E4"]
        row.update(consumed=0, remaining=1, state="authorized", events=[])
        return ledger

    def kwargs(self, **overrides):
        kw = dict(experiment_id="E4", serial=self.auth["target_serial"],
                  product="begonia", partition="boot", image_path=self.image,
                  images_dir=self.image.parent, recovery_path=self.recovery,
                  user_assist_ok=True, now="2000-01-01T00:00:00+00:00")
        kw.update(overrides)
        return kw

    def rejects(self, code, fn, *args, **kwargs):
        with self.assertRaises(self.mod.GateError) as cm:
            fn(*args, **kwargs)
        self.assertEqual(cm.exception.code, code)

    def test_actual_e4_pin_and_ledger_are_intact(self):
        self.assertEqual(self.mod.PINNED_AUTHORIZATION_SHA256, self.digest)
        self.assertEqual(self.exp["experiment_id"], "E4")
        self.assertEqual(self.exp["allowed_partition"], "boot")
        self.assertEqual(self.exp["allowed_flash_count"], 1)
        self.mod.validate_ledger(self.auth, self.ledger, self.digest)
        row = self.ledger["experiments"]["E4"]
        self.assertEqual((row["consumed"], row["remaining"], row["state"]),
                         (1, 0, "write_completed"))
        self.assertEqual(len([e for e in row["events"]
                              if e["kind"] == "experiment_write_reserved"]), 1)

    def test_pinned_gate_refuses_edits_and_expansion(self):
        for mutation in ("id", "partition", "count", "hash", "second_exp",
                         "second_experiment", "recovery_hash"):
            a = copy.deepcopy(self.auth)
            exp = a["experiments"][0]
            if mutation == "id":
                exp["experiment_id"] = "E5"
            elif mutation == "partition":
                exp["allowed_partition"] = "system"
            elif mutation == "count":
                exp["allowed_flash_count"] = 2
            elif mutation == "hash":
                exp["image_sha256"] = "0" * 64
            elif mutation == "second_exp":
                exp["allowed_flash_count"] = 1  # metadata edit, digest no longer pinned
                a["issued_at"] = "2000-01-01T00:00:00+00:00"
            elif mutation == "second_experiment":
                a["experiments"].append(copy.deepcopy(exp))
            elif mutation == "recovery_hash":
                a["recovery"]["sha256"] = "0" * 64
            with self.subTest(mutation=mutation):
                self.rejects("AUTH_DIGEST_MISMATCH",
                             self.mod.verify_authorization_integrity, a)

    def test_semantic_policy_also_refuses_widening(self):
        # Explicit test-only pin recomputation bypasses only the digest layer,
        # showing that ID/boot/count checks are independently implemented.
        cases = [("id", "experiment_id", "E5", "AUTH_EXPERIMENTS"),
                 ("partition", "allowed_partition", "system", "AUTH_POLICY"),
                 ("count", "allowed_flash_count", 2, "AUTH_POLICY")]
        for label, field, value, code in cases:
            with self.subTest(field=label):
                a = copy.deepcopy(self.auth)
                a["experiments"][0][field] = value
                self.rejects(code, self.mod.verify_authorization_integrity,
                             a, self.mod.authorization_digest(a))

    def test_e5_and_wrong_targets_are_not_eligible(self):
        ledger = self.historical_e4_quota()
        self.rejects("EXPERIMENT_NOT_AUTHORIZED", self.mod.verify_image_candidate,
                     self.auth, ledger, self.digest, **self.kwargs(experiment_id="E5"))
        for override, code in [
            (dict(serial="other-device"), "SERIAL_MISMATCH"),
            (dict(product="other-product"), "PRODUCT_MISMATCH"),
            (dict(partition="system"), "PARTITION_NOT_ALLOWED"),
            (dict(user_assist_ok=False), "USER_ASSIST_NOT_CONFIRMED"),
            (dict(image_path=self.image.parent / "substitute.img"), "IMAGE_NAME_MISMATCH"),
        ]:
            with self.subTest(code=code):
                self.rejects(code, self.mod.verify_image_candidate, self.auth, ledger,
                             self.digest, **self.kwargs(**override))

    def test_existing_write_is_exhausted_and_no_retry_is_available(self):
        self.rejects("QUOTA_EXHAUSTED", self.mod.verify_image_candidate,
                     self.auth, self.ledger, self.digest, **self.kwargs())
        self.rejects("QUOTA_EXHAUSTED", self.mod.reserve_experiment,
                     self.auth, self.ledger, self.digest, **self.kwargs())

    def test_pure_reserve_consumes_once_and_blocks_second_reservation(self):
        raw_before = (AUTH_DIR / "experiment_ledger.json").read_bytes()
        ledger = self.historical_e4_quota()
        out, ledger, exp = self.mod.reserve_experiment(
            self.auth, ledger, self.digest, **self.kwargs())
        row = ledger["experiments"]["E4"]
        self.assertTrue(out["ok"])
        self.assertEqual(exp["image_sha256"], self.exp["image_sha256"])
        self.assertEqual((row["consumed"], row["remaining"], row["state"]),
                         (1, 0, "write_intent_recorded"))
        self.assertEqual(row["events"][-1]["kind"], "experiment_write_reserved")
        self.mod.validate_ledger(self.auth, ledger, self.digest)
        self.rejects("QUOTA_EXHAUSTED", self.mod.reserve_experiment,
                     self.auth, ledger, self.digest, **self.kwargs())
        self.assertEqual(raw_before, (AUTH_DIR / "experiment_ledger.json").read_bytes())

    def test_failed_write_does_not_refund_quota_or_allow_record_replay(self):
        out, ledger, _ = self.mod.reserve_experiment(
            self.auth, self.historical_e4_quota(), self.digest, **self.kwargs())
        self.rejects("RECORD_TOKEN", self.mod.record_experiment, self.auth, ledger,
                     self.digest, experiment_id="E4", token="not-the-reserved-token",
                     result="failed")
        rec, ledger = self.mod.record_experiment(
            self.auth, ledger, self.digest, experiment_id="E4", token=out["token"],
            result="failed")
        self.assertTrue(rec["ok"])
        row = ledger["experiments"]["E4"]
        self.assertEqual((row["consumed"], row["remaining"], row["state"]),
                         (1, 0, "write_failed"))
        self.rejects("QUOTA_EXHAUSTED", self.mod.reserve_experiment,
                     self.auth, ledger, self.digest, **self.kwargs())
        self.rejects("RECORD_STATE", self.mod.record_experiment, self.auth, ledger,
                     self.digest, experiment_id="E4", token=out["token"], result="success")

    def test_independent_recovery_hash_path_and_partition(self):
        self.assertEqual(sha256(self.image), self.exp["image_sha256"])
        self.assertEqual(sha256(self.recovery), self.auth["recovery"]["sha256"])
        bad_hash = copy.deepcopy(self.auth)
        bad_hash["recovery"]["sha256"] = "0" * 64
        self.rejects("RECOVERY_HASH_MISMATCH", self.mod.verify_recovery_artifact,
                     bad_hash, self.recovery)
        self.rejects("RECOVERY_PATH_NOT_AUTHORIZED", self.mod.verify_recovery_artifact,
                     self.auth, self.image)
        bad_partition = copy.deepcopy(self.auth)
        bad_partition["recovery"]["allowed_partition"] = "system"
        self.rejects("RECOVERY_POLICY", self.mod.verify_recovery_artifact,
                     bad_partition, self.recovery)
        self.rejects("RECOVERY_PATH_NOT_AUTHORIZED", self.mod.verify_image_candidate,
                     self.auth, self.historical_e4_quota(), self.digest,
                     **self.kwargs(recovery_path=self.image))

    def test_recovery_is_independently_recorded_and_never_restores_quota(self):
        ledger = copy.deepcopy(self.ledger)  # real exhausted E4 is still recoverable
        row_before = copy.deepcopy(ledger["experiments"]["E4"])
        out, ledger = self.mod.reserve_recovery(
            self.auth, ledger, self.digest, serial=self.auth["target_serial"],
            product="begonia", partition="boot", recovery_path=self.recovery,
            now="2000-01-01T00:00:00+00:00")
        self.assertTrue(out["ok"])
        self.assertEqual(ledger["experiments"]["E4"], row_before)
        rec, ledger = self.mod.record_recovery(
            ledger, token=out["token"], result="success")
        self.assertTrue(rec["ok"])
        self.assertEqual(ledger["experiments"]["E4"], row_before)
        self.rejects("RECORD_STATE", self.mod.record_recovery, ledger,
                     token=out["token"], result="success")


@unittest.skipUnless(STAGE.is_dir(), "existing E4 stage scripts are not present")
class ExistingE4ScriptBaselineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runner = read(STAGE / "run_experiment_e4.ps1")
        cls.watcher = read(STAGE / "recovery_watcher_e4.ps1")
        cls.tools = read(STAGE / "start_e4_tools.ps1")
        cls.gate = read(AUTH_DIR / "boot_write_gate.ps1")

    def test_gate_is_e4_only_and_boot_only(self):
        head = "\n".join(self.gate.splitlines()[:19])
        self.assertIn("[ValidateSet('E4')][string]$ExperimentId", head)
        self.assertIn("no arbitrary image/partition arguments are accepted", head)
        self.assertIn("'--partition','boot'", self.gate)
        self.assertIn("Invoke-Fb @('flash', 'boot', $reservedImage)", self.gate)
        self.assertIn("Invoke-Fb @('flash', 'boot', $STOCK)", self.gate)
        self.assertEqual(len(re.findall(r"Invoke-Fb @\('flash'", self.gate)), 2)

    def test_runner_calls_gate_once_then_arms_after_departure(self):
        self.assertIn("[ValidateSet('E4')][string]$Id = 'E4'", self.runner)
        self.assertIn("[int]$Window = 420", self.runner)
        self.assertEqual(self.runner.count("-Mode experiment"), 1)
        self.assertNotIn("-Mode recover", self.runner)
        self.assertRegex(self.runner, r"-Mode experiment -ExperimentId \$Id -UserAssistOk -Reboot")
        gate_pos = self.runner.index("-Mode experiment")
        tb_pos = self.runner.index("$tboot = Get-Date", gate_pos)
        arm_pos = self.runner.index("Set-Content -Path $ARMED", tb_pos)
        self.assertLess(gate_pos, tb_pos)
        self.assertLess(tb_pos, arm_pos)
        tail = self.runner[gate_pos:]
        self.assertNotRegex(tail, r"(?i)\b(?:flash|erase|format|set_active|oem\s+lock|fastboot\s+update)\b")
        self.assertIn("TELL_USER_ENTER_FASTBOOT", self.runner)
        self.assertNotIn("recovery_watcher_e4.ps1", self.runner)  # does not spawn watcher

    def test_watcher_requires_arming_file_and_uses_only_recover_gate(self):
        self.assertEqual(len(re.findall(r"-Mode\s+\w+", self.watcher)), 1)
        self.assertIn("-Mode recover", self.watcher)
        self.assertNotIn("-Mode experiment", self.watcher)
        self.assertIn("$isArmed = Test-Path $armed", self.watcher)
        self.assertIn("$dev = if ($isArmed) { FbDevices } else { '' }", self.watcher)
        self.assertIn("if ($isArmed -and $targetFb)", self.watcher)
        self.assertEqual(len(re.findall(r"Start-Process", self.watcher)), 0)
        self.assertNotRegex(self.watcher, r"(?i)\bflash\b")
        self.assertIn("if ($rc -ne 0)", self.watcher)
        self.assertIn("no retry", self.watcher)

    def test_tools_launcher_has_no_device_write_or_watcher_action(self):
        self.assertEqual(len(re.findall(r"Start-Process", self.tools)), 2)
        self.assertNotRegex(self.tools, r"(?i)\b(?:adb|fastboot)\b")
        self.assertNotIn("boot_write_gate", self.tools)
        self.assertNotIn("recovery_watcher", self.tools)
        self.assertNotIn("-Mode", self.tools)
        self.assertIn("'--duration', [string]$Duration", self.tools)
        self.assertIn("'--reconnect-window', '120'", self.tools)
        self.assertIn("[int]$Duration = 840", self.tools)

    def test_audited_e4_has_no_e5_runner_or_e5_arm(self):
        self.assertFalse(list(STAGE.glob("*e5*")))
        self.assertNotIn("'E5'", self.runner + self.gate)
        self.assertFalse((AUTH_DIR / "experiments" / "E5").exists())

    def test_combined_init_defaults_and_explicit_cmdline_agree(self):
        # Read-only cross-check of the separately owned generator work.  The
        # legacy usbdiag profile is intentionally distinct and not required to
        # adopt the combined debug image's longer observation budget.
        init = read(REPO / "tools" / "combined_diag_initramfs" / "init.c")
        self.assertIn("#define DEFAULT_TIMEOUT_S 1800u", init)
        self.assertIn("#define DEFAULT_HOST_TIMEOUT_S 900u", init)
        combined = read(REPO / "scripts" / "build_combined_diag.sh")
        cmdline = next(line for line in combined.splitlines()
                       if line.strip().startswith("APPEND_CMDLINE="))
        for token in ("usbdiag.timeout=1800", "usbdiag.host_timeout=900",
                      "usbdiag.action=poweroff"):
            self.assertIn(token, cmdline)
        self.assertNotIn("usbdiag.timeout=600", cmdline)
        self.assertNotIn("usbdiag.host_timeout=120", cmdline)
        verifier = read(REPO / "scripts" / "verify_diag_boot_image.py")
        combined_profile = verifier.split('"combined": {', 1)[1].split('"control": {', 1)[0]
        for token in ("usbdiag.timeout=1800", "usbdiag.host_timeout=900",
                      "usbdiag.action=poweroff"):
            self.assertIn(token, combined_profile)
        self.assertNotIn("usbdiag.timeout=600", combined_profile)
        self.assertNotIn("usbdiag.host_timeout=120", combined_profile)


if __name__ == "__main__":
    unittest.main(verbosity=2)
