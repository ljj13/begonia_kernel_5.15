#!/usr/bin/env python3
import json, os, sys, tempfile, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import usb_host_diag as u


def snap(**kw):
    base = {'schema': 'begonia-usb-host-snapshot-v1', 'timestamp': '2026-12-20T22:00:00Z',
            'computer': 'HOSTTEST', 'devices': [], 'serial_ports': [],
            'usb_controllers': [{'name': 'USB xHCI', 'id': 'PCI\\X', 'status': 'OK', 'error_code': 0}],
            'usb_hubs': [{'name': 'USB Root Hub', 'id': 'USB\\ROOT', 'status': 'OK', 'error_code': 0}],
            'batteries': [], 'events': []}
    base.update(kw)
    return base


class HostDiagTests(unittest.TestCase):
    def test_identity_constants(self):
        self.assertEqual(u.TARGET_VID_PID, 'VID_18D1&PID_D6D6')

    def test_com_ready(self):
        r = u.analyze_snapshot(snap(
            devices=[
                {'status': 'OK', 'class': 'USB', 'friendly': 'Android Composite', 'instance': 'USB\\VID_18D1&PID_D6D6\\ABC123', 'problem': 0},
                {'status': 'OK', 'class': 'Ports', 'friendly': 'COM7', 'instance': 'USB\\VID_18D1&PID_D6D6&MI_00\\ABC123', 'problem': 0}],
            serial_ports=[{'device_id': 'COM7', 'name': 'CDC ACM', 'pnp_id': 'USB\\VID_18D1&PID_D6D6&MI_00\\ABC123', 'status': 'OK'}]))
        self.assertEqual(r['state'], 'COM_READY')
        self.assertTrue(r['ok'])
        self.assertEqual(r['target_com_ports'], ['COM7'])
        self.assertEqual(r['anomalies'], [])

    def test_absent(self):
        r = u.analyze_snapshot(snap(devices=[{'status': 'OK', 'class': 'USB', 'friendly': 'Other', 'instance': 'USB\\VID_18D1&PID_D6D7\\X', 'problem': 0}]))
        self.assertEqual(r['state'], 'ABSENT')
        self.assertIn('TARGET_ABSENT', [a['code'] for a in r['anomalies']])

    def test_problem_code(self):
        r = u.analyze_snapshot(snap(devices=[{'status': 'Error', 'class': 'USB', 'friendly': 'Unknown USB Device', 'instance': 'USB\\VID_18D1&PID_D6D6\\X', 'problem': 43}]))
        self.assertEqual(r['state'], 'ERROR')
        codes = [a['code'] for a in r['anomalies']]
        self.assertIn('TARGET_DEVICE_PROBLEM', codes)
        self.assertIn('TARGET_NO_CDC_COM_PORT', codes)
        self.assertFalse(r['ok'])

    def test_present_no_com(self):
        r = u.analyze_snapshot(snap(devices=[{'status': 'OK', 'class': 'USB', 'friendly': 'Android', 'instance': 'USB\\VID_18D1&PID_D6D6\\X', 'problem': 0}]))
        self.assertEqual(r['state'], 'PRESENT_NO_COM')
        self.assertIn('TARGET_NO_CDC_COM_PORT', [a['code'] for a in r['anomalies']])

    def test_single_item_and_lowercase_normalization(self):
        r = u.analyze_snapshot(snap(
            devices={'status': 'ok', 'class': 'Ports', 'friendly': 'USB Serial Device (COM9)', 'instance': 'usb\\vid_18d1&pid_d6d6&mi_00\\x', 'problem': 0},
            serial_ports={'device_id': 'COM9', 'name': 'USB Serial Device', 'pnp_id': 'USB\\VID_18D1&PID_D6D6&MI_00\\X', 'status': 'OK'}))
        self.assertEqual(r['state'], 'COM_READY')
        self.assertEqual(r['target_com_ports'], ['COM9'])

    def test_controller_hub_and_events(self):
        r = u.analyze_snapshot(snap(
            devices=[{'status': 'OK', 'class': 'USB', 'friendly': 'Android', 'instance': 'USB\\VID_18D1&PID_D6D6\\X', 'problem': 0},
                     {'status': 'OK', 'class': 'Ports', 'friendly': 'COM7', 'instance': 'USB\\VID_18D1&PID_D6D6&MI_00\\X', 'problem': 0}],
            usb_controllers=[{'name': 'xHCI', 'status': 'Error', 'error_code': 10}],
            usb_hubs=[{'name': 'Hub', 'status': 'Degraded', 'error_code': 43}],
            events=[{'provider': 'Microsoft-Windows-USB-USBHUB3', 'level': 'Error', 'id': 11, 'message': 'hub reset failed'}]))
        codes = [a['code'] for a in r['anomalies']]
        self.assertIn('USB_CONTROLLER_PROBLEM', codes)
        self.assertIn('USB_HUB_PROBLEM', codes)
        self.assertIn('RECENT_USB_SYSTEM_EVENTS', codes)
        self.assertFalse(r['ok'])

    def test_missing_com_on_target_other_com_is_other(self):
        r = u.analyze_snapshot(snap(
            devices=[{'status': 'OK', 'class': 'USB', 'friendly': 'Android', 'instance': 'USB\\VID_18D1&PID_D6D6\\X', 'problem': 0}],
            serial_ports=[{'device_id': 'COM3', 'name': 'Other CDC', 'pnp_id': 'USB\\VID_1234&PID_5678\\Y', 'status': 'OK'}]))
        self.assertEqual(r['state'], 'PRESENT_NO_COM')
        self.assertEqual([p['target'] for p in r['serial_ports']], [False])

    def test_collector_is_read_only(self):
        forbidden = ['Set-', 'Remove-', 'Restart-', 'Stop-', 'Disable-', 'Enable-',
                     'Clear-', 'New-Item', 'Out-File', 'Set-Content', 'Add-Content']
        for verb in forbidden:
            self.assertNotIn(verb, u.POWERSHELL_SCRIPT, verb)

    def test_cli_fixture(self):
        path = tempfile.mktemp(suffix='.json')
        with open(path, 'w', encoding='utf-8') as f:
            json.dump(snap(devices=[{'status': 'OK', 'class': 'USB', 'friendly': 'Android', 'instance': 'USB\\VID_18D1&PID_D6D6\\X', 'problem': 0}]), f)
        out = path + '.out.json'
        rep = path + '.txt'
        try:
            rc = u.main(['--fixture', path, '--output', out, '--report', rep])
            self.assertEqual(rc, 0)
            with open(out, encoding='utf-8') as f:
                data = json.load(f)
            self.assertEqual(data['state'], 'PRESENT_NO_COM')
            with open(rep, encoding='utf-8') as f:
                self.assertIn('USB host diagnostic', f.read())
        finally:
            for p in (path, out, rep):
                if os.path.exists(p): os.unlink(p)


if __name__ == '__main__':
    unittest.main(verbosity=2)
