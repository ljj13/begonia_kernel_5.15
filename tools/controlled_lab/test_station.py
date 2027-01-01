"""Station lifecycle fixtures, isolated from all physical transports."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tools.controlled_lab import station as s


class StationTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.db = s.j._connect(':memory:')
        self.addCleanup(self.db.close)
        self.serial = 'fixture'
        self.enterContext(patch.object(s.j,'TARGET',hashlib.sha256(self.serial.encode()).hexdigest()))
        self.enterContext(patch.object(s.dispatch,'ENABLED',{'fixture':('a'*64,123)}))
        self.enterContext(patch.object(s.usb_path,'sample',return_value=('stock','b'*64)))
        self.full = self.enterContext(patch.object(s.stock,'full'))
        self.locked = False
        self.full.side_effect = lambda *args: self.assertTrue(self.locked)
        def stage(root,*args,preflight_locks):
            self.locked = True
            preflight_locks.callback(setattr,self,'locked',False)
            pins = {'recovery':'1'*64,'experiment':'2'*64}
            for role in pins:
                (root/role).mkdir()
            return pins
        self.enterContext(patch.object(s,'stage',side_effect=stage))
        self.args = (self.db,self.root,self.serial,'fixture',self.root,None)

    def test_reserved_path(self):
        root,docs = s.prepare(*self.args)
        self.full.assert_called_once()
        for role,doc in docs.items():
            self.assertEqual(doc['session'],root.name)
            self.assertEqual(s.common.read_json(root/role/'grant.json'),doc)
            s.dispatch.verify(self.db,doc,role,self.serial,'bound')
        with self.assertRaises(s.j.sqlite3.IntegrityError): s.prepare(*self.args)
        self.full.assert_called_once()

    def test_abort_before_grant(self):
        self.full.side_effect = ValueError('bad stock')
        with self.assertRaisesRegex(ValueError,'bad stock'): s.prepare(*self.args)
        self.assertEqual(self.db.execute('SELECT phase FROM runs').fetchall(),[('cancelled',)])
        self.assertEqual(self.db.execute('SELECT * FROM grants').fetchall(),[])

    def test_publication_only_retries_sharing_error(self):
        error = PermissionError()
        error.winerror = 32
        with patch.object(s.witness.os,'replace',side_effect=[error,None]) as replace:
            s.witness.publish(self.root,'a'*64,'b'*64,{},'drill-only',1)
            self.assertEqual(replace.call_count,2)
