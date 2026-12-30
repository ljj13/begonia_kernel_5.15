import json
import subprocess
import unittest
from unittest.mock import patch
import usb_diag_collector as col


class Composite(unittest.TestCase):
    def test_ports(self):
        ids = ['D6D8&MI_00', 'D6D8&MI_01', 'D6D8&MI_02', 'D6D7', 'D6D6', 'D6D8']
        rows = [dict(Name=f'设备 (COM{i+1})', PNPDeviceID=f'USB\\VID_18D1&PID_{s}\\BEGONIA-P3D6-0001')
                for i,s in enumerate(ids)]
        with patch.object(col.os,'name','nt'), patch.object(subprocess,'CREATE_NO_WINDOW',0x08000000,create=True), patch.object(subprocess,'run') as run:
            run.return_value.stdout=json.dumps(rows,ensure_ascii=False).encode('utf-8-sig')
            self.assertEqual([x['port'] for x in col.discover_windows_ports()],['COM5'])
            with patch.object(col,'TARGET_PID',col.COMPOSITE_PID):
                self.assertEqual([x['port'] for x in col.discover_windows_ports()],['COM2'])

    def test_gate(self):
        fields=dict(proto='3',version='diag',serial='BEGONIA-P3D6-0001',vid='0x18d1',pid='0xd6d8',transport='cdc-acm',readonly='1')
        frame=dict(type='HELLO',fields=fields,v3=dict(crc_ok=True,proto='3',type='HELLO'))
        self.assertFalse(col.validate_hello(frame)[0])
        with patch.object(col,'TARGET_PID',col.COMPOSITE_PID):
            self.assertTrue(col.validate_hello(frame)[0])
            for bad in (dict(frame,v3=None),dict(frame,v3=dict(frame['v3'],crc_ok=False)),
                        dict(frame,fields=dict(fields,serial='BEGONIA-P3D6-9999')),
                        dict(frame,fields=dict(fields,pid='0xd6d6'))):
                self.assertFalse(col.validate_hello(bad)[0])
