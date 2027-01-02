import hashlib
import unittest
from unittest.mock import patch
from subprocess import CompletedProcess
from tools.controlled_lab import stock as s


class StockTest(unittest.TestCase):
    def setUp(self):
        self.serial, self.port = 'fixture', 'a'*64
        self.enterContext(patch.object(s.j,'TARGET',hashlib.sha256(self.serial.encode()).hexdigest()))
        self.usb = self.enterContext(patch.object(s.usb_path,'sample',return_value=('stock',self.port)))
        self.run_adb = self.enterContext(patch.object(s.subprocess,'run'))
        self.args = (s.Path('adb.exe').absolute(), self.serial, self.port)
        self.good = f'fixture\nfixture\nbegonia\n{s.KERNEL}\n1\ngreen\n'
        self.boot = f'{s.j.SIZE}\n{s.j.STOCK}  {s.BOOT}\n'

    def replies(self, *values):
        self.run_adb.side_effect = [CompletedProcess([],0,value.encode(),b'') for value in values]

    def test_complete(self):
        self.replies(self.good,self.boot)
        self.assertEqual(s.full(*self.args), ('begonia',s.KERNEL,'1','green',s.j.SIZE,s.j.STOCK))
        self.assertEqual([c.args[0][1:] for c in self.run_adb.call_args_list],
                         [['-s',self.serial,'shell',x] for x in (s.HEALTH,s.READBACK)])

    def test_wrong_health(self):
        for word in self.good.splitlines():
            self.replies(self.good.replace(word,'bad',1))
            with self.assertRaises(ValueError): s.full(*self.args)

    def test_bad_readback(self):
        for data in (self.boot[1:], self.boot+'extra', self.boot.replace(s.j.STOCK,'0'*64),
                     self.boot.replace(s.BOOT,'other')):
            self.replies(self.good,data)
            with self.assertRaises(ValueError): s.full(*self.args)

    def test_transport_failure_is_redacted_and_not_retried(self):
        self.run_adb.side_effect = [CompletedProcess([],0,self.good.encode(),b''),
                                    CompletedProcess([],1,b'private',b'fixture')]
        with self.assertRaisesRegex(ValueError, '^boot: rc=1 stdout_bytes=7 stderr_bytes=7$'):
            s.full(*self.args)
        self.assertEqual(self.run_adb.call_count,2)

    def test_boot_transient_client_exit_is_not_retried(self):
        self.run_adb.side_effect = [CompletedProcess([],0,self.good.encode(),b''),
                                    CompletedProcess([],s.TRANSIENT_CLIENT[0],b'',b'')]
        with self.assertRaisesRegex(ValueError, '^boot: rc=3221225786 stdout_bytes=0 stderr_bytes=0$'):
            s.full(*self.args)
        self.assertEqual(self.run_adb.call_count,2)

    def test_disconnect(self):
        self.replies(self.good,self.boot)
        self.usb.side_effect = [('stock',self.port)]*3+[('stock','b'*64)]
        with self.assertRaises(ValueError): s.full(*self.args)

    def test_post_write_node_disappearance(self):
        from unittest.mock import Mock
        db = Mock()
        db.execute.return_value.fetchone.return_value = ('recovery_written',s.j.TARGET)
        with patch.object(s.time,'sleep'):
            self.usb.side_effect = [s.usb_path.NodeGone]*3
            with self.assertRaises(s.usb_path.NodeGone):
                s.await_stock(db,'a'*64,*self.args)
            self.assertEqual(self.usb.call_count,3)
            self.usb.side_effect = [s.usb_path.NodeGone, ('stock','b'*64)]
            with self.assertRaisesRegex(ValueError,'unexpected stock transition'):
                s.await_stock(db,'a'*64,*self.args)
            self.run_adb.assert_not_called()

    def test_early_orange_is_wait_only(self):
        from unittest.mock import Mock
        db = Mock()
        db.execute.return_value.fetchone.return_value = ('recovery_written',s.j.TARGET)
        early = self.good.replace('1\ngreen','\norange')
        middle = self.good.replace('green','orange')
        self.replies('device\n',early,'device\n',middle,'device\n',self.good)
        with patch.object(s.time,'sleep'), patch.object(s,'finish') as finish:
            finish.side_effect = RuntimeError('stop after readiness')
            with self.assertRaisesRegex(RuntimeError,'stop after readiness'):
                s.await_stock(db,'a'*64,*self.args)
            finish.assert_called_once_with(db,'a'*64,*self.args)
            self.assertEqual(self.run_adb.call_count,6)
        self.run_adb.reset_mock()
        self.replies('device\n',middle,'device\n',self.good)
        with patch.object(s.time,'sleep'), patch.object(s,'finish') as finish:
            s.await_stock(db,'a'*64,*self.args)
            finish.assert_called_once_with(db,'a'*64,*self.args)

    def test_stale_post_reboot_diagnostic_is_wait_only(self):
        from unittest.mock import Mock
        db = Mock()
        db.execute.return_value.fetchone.return_value = ('recovery_written',s.j.TARGET)
        self.usb.side_effect = [('diagnostic',self.port),
                                ('pending_diagnostic',self.port),
                                ('absent',None), ('stock',self.port),
                                ('stock',self.port),
                                ('stock',self.port)]
        self.replies('device\n', self.good)
        with patch.object(s.time,'sleep'), patch.object(s,'finish') as finish:
            finish.return_value = 'verified'
            self.assertEqual(s.await_stock(db,'a'*64,*self.args), 'verified')
            finish.assert_called_once_with(db,'a'*64,*self.args)
            self.assertEqual(self.usb.call_count,6)

    def test_unknown_health_state_still_rejected_without_readback(self):
        from unittest.mock import Mock
        db = Mock()
        db.execute.return_value.fetchone.return_value = ('recovery_written',s.j.TARGET)
        for invalid in (self.good.replace('green','red'), self.good.replace('green','other'),
                        self.good.replace('\n1\n','\nunknown\n')):
            self.run_adb.reset_mock()
            self.replies('device\n',invalid)
            with patch.object(s.time,'sleep'), patch.object(s,'finish') as finish:
                with self.assertRaisesRegex(ValueError,'unexpected boot identity'):
                    s.await_stock(db,'a'*64,*self.args)
                finish.assert_not_called()
                self.assertEqual(self.run_adb.call_count,2)

    def test_health_poll_retries_only_empty_known_client_exit(self):
        from unittest.mock import Mock
        db = Mock()
        db.execute.return_value.fetchone.return_value = ('recovery_written',s.j.TARGET)
        transient = CompletedProcess([],s.TRANSIENT_CLIENT[0],b'',b'')
        self.run_adb.side_effect = [CompletedProcess([],0,b'device\n',b''),
                                    transient, CompletedProcess([],0,b'device\n',b''),
                                    CompletedProcess([],0,self.good.encode(),b'')]
        with patch.object(s.time,'sleep'), patch.object(s,'finish') as finish:
            s.await_stock(db,'a'*64,*self.args)
            finish.assert_called_once_with(db,'a'*64,*self.args)
            self.assertEqual(self.run_adb.call_count,4)
        self.run_adb.reset_mock()
        self.run_adb.side_effect = [CompletedProcess([],0,b'device\n',b''),
                                    CompletedProcess([],s.TRANSIENT_CLIENT[0],b'x',b'')]
        with patch.object(s.time,'sleep'), patch.object(s,'finish') as finish:
            with self.assertRaisesRegex(ValueError, '^health: rc='):
                s.await_stock(db,'a'*64,*self.args)
            finish.assert_not_called()
            self.assertEqual(self.run_adb.call_count,2)

    def test_finish_health_may_repoll_but_readback_is_single_shot(self):
        from unittest.mock import Mock
        db = Mock()
        db.execute.return_value.fetchone.return_value = ('recovery_written',s.j.TARGET)
        transient = CompletedProcess([],s.TRANSIENT_CLIENT[0],b'',b'')
        self.run_adb.side_effect = [transient, CompletedProcess([],0,self.good.encode(),b''),
                                    CompletedProcess([],0,self.boot.encode(),b'')]
        with patch.object(s.time,'sleep'), patch.object(s.j,'close_verified') as close:
            s.finish(db,'a'*64,*self.args)
            close.assert_called_once_with(db,'a'*64,self.serial,'begonia',s.KERNEL,'1','green',
                                          s.j.SIZE,s.j.STOCK)
            self.assertEqual(self.run_adb.call_count,3)
