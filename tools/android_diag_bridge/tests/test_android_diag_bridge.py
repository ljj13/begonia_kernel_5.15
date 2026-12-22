import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "android_diag_bridge", ROOT / "android_diag_bridge.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class BridgeParseTests(unittest.TestCase):
    def test_getprop_parser(self):
        props = mod.parse_getprop(
            "[sys.boot_completed]: [1]\n"
            "[init.svc.zygote]: [running]\n"
            "malformed line\n")
        self.assertEqual(props["sys.boot_completed"], "1")
        self.assertEqual(props["init.svc.zygote"], "running")
        self.assertEqual(len(props), 2)

    def test_unknown_stages_are_not_fabricated(self):
        self.assertIn("health_hal", mod.UNOBSERVABLE)
        self.assertIn("android_first_stage_init", mod.UNOBSERVABLE)
        self.assertIn("system_server", [n for n, _ in mod.PROCESS_PROBES])
        self.assertEqual(mod.STAGE_ORDER[-1], "boot_completed")


if __name__ == "__main__":
    unittest.main()
