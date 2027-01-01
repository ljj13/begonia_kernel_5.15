"""Replay the full journal + witness boundary without a device or a writer."""
from pathlib import Path
import hashlib
import tempfile
import unittest
from unittest.mock import patch

from tools.controlled_lab import witness as w


class Integration(unittest.TestCase):
    def test_return_is_evidence_not_permission(self):
        j = w.j
        port, image, serial = 'a'*64, 'b'*64, 'fixture-01'
        pins = [s*64 for s in '1234']
        with tempfile.TemporaryDirectory() as tmp, patch.object(j, 'TARGET', hashlib.sha256(serial.encode()).hexdigest()):
            root = Path(tmp)
            db = j._connect(root / 'journal.db')
            try:
                session = j.reserve(db, serial, image)
                j.bind(db, session, *pins)
                j.consume(db, session, 'experiment', *pins[:2], serial, 'boot', image)
                with self.assertRaises(ValueError):
                    w.observe(db, session, serial, port, root, {})
                j.record(db, session, 'experiment_written', image)
                seq = ['fastboot','absent','diagnostic','diagnostic','absent','absent','fastboot','fastboot']
                observations = [(m, None if m == 'absent' else port) for m in seq]
                with patch.object(w.usb_path, 'sample', side_effect=observations), patch.object(w.time, 'sleep'), \
                        patch.object(w.time, 'monotonic_ns', side_effect=range(0, 30_000_000_000, 800_000_000)):
                    evidence = w.observe(db, session, serial, port, root, {})
                self.assertEqual(len(evidence), 64)
                self.assertEqual(db.execute('SELECT phase FROM runs').fetchone(), ('diagnostic_online',))
                with self.assertRaises(ValueError):
                    j.consume(db, session, 'recovery', *pins[2:], serial, 'boot', j.STOCK)
            finally:
                db.close()


if __name__ == '__main__':
    unittest.main()
