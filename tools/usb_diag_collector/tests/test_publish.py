import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import usb_diag_collector as col


class Publication(unittest.TestCase):
    def test_locked(self):
        for failures in [1, 5]:
            with self.subTest(failures=failures), tempfile.TemporaryDirectory() as d:
                source = Path(d) / '.session_001.partial'
                target = Path(d) / 'session_001'
                source.mkdir()
                (source / 'session_summary.json').write_bytes(b'{}')
                raw = source / 'raw.bin'
                raw.write_bytes(b'B3')
                files = {'raw.bin': {'bytes': 2, 'sha256': col.sha256_file(raw)}}
                err = PermissionError('reader open')
                err.winerror = 5
                rename = os.rename
                with patch.object(col.time, 'sleep'), patch.object(os, 'rename', side_effect=[err]*failures+[None]) as m:
                    def move(a, b):
                        if m.call_count <= failures:
                            raise err
                        rename(a, b)
                    m.side_effect = move
                    col.publish_session(source, target, files)
                self.assertEqual(source.exists(), failures == 5)
                self.assertEqual((target / 'raw.bin').read_bytes(), b'B3')
                with self.assertRaises(FileExistsError):
                    col.publish_session(source, target, files)
                if failures == 5:
                    raw.write_bytes(b'B4')
                    with patch.object(col.time, 'sleep'), patch.object(os, 'rename', side_effect=err), self.assertRaises(ValueError):
                        col.publish_session(source, Path(d) / 'corrupt', files)
                    self.assertFalse((Path(d) / 'corrupt').exists())
                    self.assertTrue(raw.exists())
