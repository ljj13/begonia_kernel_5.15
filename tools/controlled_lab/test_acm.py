"""Host-only ACM fixture tests. No real port is opened."""
import importlib
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools.controlled_lab import acm as a

ADB = r'USB\VID_18D1&PID_D6D8&MI_00\7&ABC&0&0000'
ACM = r'USB\VID_18D1&PID_D6D8&MI_01\7&ABC&0&0001'
LINK = r'\\?\USB#VID_18D1&PID_D6D8&MI_01#7&ABC&0&0001#{86e0d1e0-8089-11d0-9ce4-08003e301f73}'
PAIR = ('COM34',LINK)


class Acm(unittest.TestCase):
    def test_pair(self):
        nodes = [(ACM,'usbser'),(ADB,'WINUSB')]
        self.assertEqual(a.select(nodes),ACM)
        for bad in (nodes[:1],nodes+nodes[:1],[(ACM,'WINUSB'),nodes[1]],
                    [nodes[0],(ADB.replace('D6D8','D6D6'),'WINUSB')]):
            with self.assertRaises(ValueError): a.select(bad)

    def test_links(self):
        self.assertEqual(a.checked_link(ACM,[LINK],'COM34'),PAIR)
        for links in ([],[LINK,LINK],[LINK.replace('ABC','AAA')],[r'\\.\COM34']):
            with self.assertRaises(ValueError): a.checked_link(ACM,links,'COM34')
        with self.assertRaises(ValueError): a.checked_link(ADB,[LINK],'COM34')

    def test_binding(self):
        writes = []
        class Fake:
            port = 'COM34'
            def write(self,data): writes.append(data)
        with patch.object(a,'resolve',return_value=PAIR) as resolve:
            alias,cls = a.bind(SimpleNamespace(Win32Serial=Fake),'fixture','a'*64)
            self.assertEqual(alias,'COM34')
            dev = cls()
            self.assertEqual(dev._device_path(),LINK)
            dev.write(b'HELLO')
            with self.assertRaises(ValueError): cls()._device_path()
            resolve.return_value = ('COM34',LINK.replace('ABC','DEF'))
            with self.assertRaises(ValueError): dev.write(b'PING')
            self.assertEqual(writes,[b'HELLO'])

    def test_options(self):
        directory = str(Path(__file__).resolve().parents[1]/'usb_diag_collector')
        with patch.object(sys,'path',[directory]+sys.path):
            col = importlib.import_module('usb_diag_collector')
        args = a.options(col,'COM34','unused')
        self.assertFalse(args.reconnect)
        self.assertTrue(args.no_usb_events and args.require_initial_pong and args.fresh_hello)
        self.assertEqual(args.max_sessions,1)
        self.assertEqual(col.build_command_plan(commands=args.commands)['mode'],'queued')
        with patch.object(col,'IS_WINDOWS',True),patch.object(col,'TARGET_PID',col.COMPOSITE_PID):
            args.reconnect = True
            with self.assertRaisesRegex(ValueError,'invalid bound'): col.collect_live(args,bound_serial=col.Win32Serial)

    def test_summary(self):
        data = dict(identity=dict(proto='3',serial=a.usb_path.DIAG,vid='0x18d1',pid='0xd6d8',
                    profile='p3d9-combined',combined='BEGONIA-COMBINED-0001',transport='cdc-acm',
                    readonly='1',reason='cmd_hello_'+'a'*32),simulated=False,hello_received=True,
                    handshake=dict(fresh_hello_required=True),close_reason='duration_reached',
                    crc_errors=0,bad_frames=0,dropped_frames=0,terminal_partial_frames=0,
                    win32_rx=dict(query_failures=0,error_mask=0,rx_overflow_reports=0,overrun_reports=0),
                    keepalive=dict(pongs_late=0,unsolicited_pongs=0,pong_timeouts=0,pings_sent=2,pongs_ok=2),
                    commands=dict(completed=True,mode='queued',total=11,sent_count=11,responded_count=11,
                                  results={'response':11}),v3_frames=50,frames_received=50)
        self.assertEqual(a.evidence(data)['frames'],50)
        for bad in (dict(simulated=True),dict(dropped_frames=1),dict(crc_errors=1),
                    dict(commands={**data['commands'],'responded_count':10}),
                    dict(keepalive={**data['keepalive'],'pongs_ok':1})):
            with self.assertRaises(ValueError): a.evidence({**data,**bad})
