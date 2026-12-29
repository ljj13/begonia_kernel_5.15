import ctypes
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import usb_diag_collector as c


@unittest.skipUnless(os.name == 'nt', 'Win32 ABI')
class WindowsRX(unittest.TestCase):
    def test_first_byte_and_driver_flags(self):
        kernel = Mock()
        kernel.CreateFileW.return_value = 42
        seen = []
        def timeouts(handle, p):
            t = p._obj
            seen.append((t.ReadIntervalTimeout, t.ReadTotalTimeoutMultiplier,
                         t.ReadTotalTimeoutConstant))
            return True
        def status(handle, mask, stat):
            mask._obj.value = 3
            stat._obj.cbInQue = 9234
            return True
        def read(handle, data, size, got, overlapped):
            data.raw = b'B3'
            got._obj.value = 2
            return True
        kernel.SetCommTimeouts.side_effect = timeouts
        kernel.ClearCommError.side_effect = status
        kernel.ReadFile.side_effect = read
        with patch.object(ctypes, 'WinDLL', return_value=kernel):
            with c.Win32Serial('COM99') as ser:
                self.assertEqual(seen, [(0xffffffff, 0xffffffff, 50)])
                self.assertEqual(ctypes.sizeof(c.COMSTAT), 12)
                self.assertEqual(ser.read(2), b'B3')
                kernel.ClearCommError.side_effect = None
                kernel.ClearCommError.return_value = False
                self.assertEqual(ser.read(4096), b'B3')
                self.assertEqual(ser.rx_stats, dict(read_calls=2, full_reads=1,
                    samples=1, query_failures=1, max_pending=9234, error_mask=3,
                    rx_overflow_reports=1, overrun_reports=1, first_error_before_read=1))
        kernel.PurgeComm.assert_not_called()
        kernel.CloseHandle.assert_called_once_with(42)
