import json
import subprocess
import unittest
from unittest.mock import patch
import usb_diag_collector as col


class HiddenDiscovery(unittest.TestCase):
    def test_hidden_utf8(self):
        rows = [dict(Name='串行设备 (COM8)', PNPDeviceID='USB\\VID_18D1&PID_D6D6\\BEGONIA-P3D6-0001'),
                dict(Name='其它 (COM2)', PNPDeviceID='USB\\VID_0001&PID_0002')]
        with patch.object(col.os, 'name', 'nt'), patch.object(subprocess, 'CREATE_NO_WINDOW', 0x08000000, create=True), patch.object(subprocess, 'run') as run:
            for data in (None, b'', b'\r\n'):
                run.return_value.stdout = data
                self.assertEqual(col.discover_windows_ports(), [])
            for enc in ('utf-8', 'utf-8-sig'):
                run.return_value.stdout = json.dumps(rows, ensure_ascii=False).encode(enc)
                self.assertEqual([x['port'] for x in col.discover_windows_ports()], ['COM8'])
            run.return_value.stdout = b'\xb4'
            with self.assertRaises(UnicodeDecodeError):
                col.discover_windows_ports()
            for call in run.call_args_list:
                self.assertEqual(call.kwargs['creationflags'], 0x08000000)
                self.assertEqual(call.kwargs['stdin'], subprocess.DEVNULL)
                self.assertFalse(call.kwargs['text'])
                self.assertIn('Hidden', call.args[0])
                self.assertIn('OutputEncoding', call.args[0][-1])
