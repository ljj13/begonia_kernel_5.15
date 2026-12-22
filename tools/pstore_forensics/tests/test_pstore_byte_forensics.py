import importlib.util
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location(
    "pstore_byte_forensics", ROOT / "pstore_byte_forensics.py")
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


class PstoreForensicsTests(unittest.TestCase):
    def test_complete_kernel_lines_are_validated(self):
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(b"[    0.000000][    T0] Booting Linux\n"
                    b"[    0.100000][    T1] second line\n")
            p = f.name
        rep = mod.analyze(p)
        self.assertEqual(rep["syntactically_complete_kernel_lines"], 2)
        self.assertEqual(rep["recovery_conclusion"], "complete lines validated")
        Path(p).unlink()

    def test_corrupt_bytes_do_not_become_complete_lines(self):
        raw = bytes(range(255)) * 4
        with tempfile.NamedTemporaryFile(delete=False) as f:
            f.write(raw)
            p = f.name
        rep = mod.analyze(p)
        self.assertEqual(rep["syntactically_complete_kernel_lines"], 0)
        self.assertGreater(rep["nul_bytes"], 0)
        self.assertIn("cannot be reconstructed", rep["recovery_conclusion"])
        Path(p).unlink()


if __name__ == "__main__":
    unittest.main()
