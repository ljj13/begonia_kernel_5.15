"""In-memory fixture only. Never instantiate a production Fastboot adapter."""
import hashlib
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from tools.controlled_lab import dispatch as d
from tools.e5_experiment.gate import AdapterResult


class Image:
    def __init__(self, doc):
        self._closed = False
        self.sha256, self.size = doc['image'], doc['size']


class DispatchTest(unittest.TestCase):
    def setUp(self):
        self.db = d.j._connect(':memory:')
        self.addCleanup(self.db.close)
        self.serial, self.port = 'fixture', 'a'*64
        self.enterContext(patch.object(d.j, 'TARGET', hashlib.sha256(self.serial.encode()).hexdigest()))
        self.enterContext(patch.object(d, 'ENABLED', {'fixture':('e'*64, 4096)}))
        self.enterContext(patch.object(d, 'PinnedImage', Image))
        self.usb = self.enterContext(patch.object(d.usb_path, 'sample', return_value=('stock',self.port)))
        self.check = self.enterContext(patch.object(d.witness, 'check'))
        self.check.side_effect = [dict(actor={}, seq=i, challenge=str(i)*64) for i in range(1,8)]
        self.fb = self.enterContext(patch.object(d, 'WindowsFastbootAdapter')).return_value.__enter__.return_value
        self.fb.write_boot.return_value = self.fb.reboot.return_value = AdapterResult('success')
        self.docs = d.pair(self.db,self.serial,'fixture',self.port,{'experiment':'1'*64,'recovery':'2'*64})
        self.usb.return_value = ('fastboot',self.port)

    def run_role(self, role='experiment'):
        doc = self.docs[role]
        d.dispatch(self.db,doc,self.serial,role,None,Image(doc),Path('fixture'),os.getpid()+int(role=='experiment'))

    def test_observed_loop(self):
        def observe(db, session, serial, port, root, actor):
            d.j.record(db,session,'diagnostic_online','3'*64)
            return '4'*64
        with (patch.object(d.witness,'observe',side_effect=observe),
              patch.object(d.stock,'await_stock') as readback,
              patch.object(d.witness.identity,'default_probe'),
              patch.object(d.witness.identity,'inspect_actor'),
              patch.object(d.witness,'publish',side_effect=lambda *args: self.run_role()) as publish):
            self.run_role('recovery')
            publish.assert_called_once()
            readback.assert_called_once()
        with self.assertRaises(ValueError): self.run_role('recovery')
        self.assertEqual(self.fb.write_boot.call_count, 2)
        self.assertEqual(self.fb.reboot.call_count, 2)
        self.assertEqual(self.db.execute('SELECT phase FROM runs').fetchone(), ('recovery_written',))

    def test_uncertain_while_armed(self):
        self.fb.write_boot.side_effect = TimeoutError()
        def tick(*args):
            if args[-1] == 0:
                with self.assertRaises(TimeoutError): self.run_role()
            else:
                raise TimeoutError('fixture stop')
        with (patch.object(d.witness.identity,'default_probe'),
              patch.object(d.witness.identity,'inspect_actor'),
              patch.object(d.witness,'publish',side_effect=tick),
              patch.object(d.witness,'observe') as observe):
            with self.assertRaisesRegex(TimeoutError,'fixture stop'): self.run_role('recovery')
            observe.assert_not_called()
        self.assertEqual(self.fb.write_boot.call_count, 1)
        self.fb.reboot.assert_not_called()

    def test_lost_response(self):
        self.fb.write_boot.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError): self.run_role()
        for role in self.docs:
            with self.assertRaises(ValueError): self.run_role(role)
        self.assertEqual(self.fb.write_boot.call_count, 1)
        self.fb.reboot.assert_not_called()

    def test_wrong_port_after_preflight(self):
        self.usb.side_effect = [('fastboot', self.port),('fastboot','b'*64)]
        with self.assertRaises(ValueError): self.run_role()
        self.fb.write_boot.assert_not_called()

    def test_expired(self):
        with patch.object(d.time,'time_ns',return_value=self.docs['experiment']['issued'] + 901_000_000_000):
            with self.assertRaises(ValueError): self.run_role()
        self.fb.write_boot.assert_not_called()

    def test_watcher_replay(self):
        self.check.side_effect = None
        self.check.return_value = dict(actor={}, seq=1, challenge='a'*64)
        with self.assertRaises(ValueError): self.run_role()
        self.fb.write_boot.assert_not_called()

    def test_wrong_nonce(self):
        self.docs['experiment']['nonce'] = '0'*64
        with self.assertRaises(ValueError): self.run_role()
        self.fb.write_boot.assert_not_called()


if __name__ == '__main__':
    unittest.main()
