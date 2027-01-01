"""No real transport or persistent capability."""
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from tools.controlled_lab import diagnostic as c

RELEASE = b'5.15.216-android14-11-maybe-dirty'
KERNEL = b'Linux (none) '+RELEASE+b' #1 SMP PREEMPT aarch64\n'
LOG = (b'[ T0] Linux version '+RELEASE+b' (builder)\n[ T0] Machine model: MT6785V/CC\n'
       b'[ T1] mt6397-rtc mt6359-rtc: begonia fastboot lab: notifier rc=0\n'
       b'[ T1] USBDIAG: +988ms ADB_READY functionfs=1 auth=pinned tcp=off\n'
       + b'[ T0] printk: debug: ignoring loglevel setting.\n'*24)


class Diagnostic(unittest.TestCase):
    def setUp(self):
        self.db = c.j._connect(':memory:')
        self.addCleanup(self.db.close)
        self.port = 'b'*64
        self.enterContext(patch.object(c.j,'TARGET',hashlib.sha256(b'fixture').hexdigest()))
        self.enterContext(patch.object(c.dispatch,'ENABLED',{'touch':('e'*64,4096)}))
        self.usb = self.enterContext(patch.object(c.usb_path,'sample',return_value=('stock',self.port)))
        docs = c.dispatch.pair(self.db,'fixture','touch',self.port,{'experiment':'1'*64,'recovery':'2'*64})
        doc = docs['experiment']
        self.session = doc['session']
        c.j.consume(self.db,self.session,'experiment',c.dispatch.pin(doc),doc['nonce'],'fixture','boot',doc['image'])
        for phase in ('experiment_written','diagnostic_online'):
            c.j.record(self.db,self.session,phase,'3'*64)
        self.usb.return_value = ('diagnostic',self.port)
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()/self.session
        self.root.mkdir()
        self.args = self.db,docs['recovery'],'fixture',self.root,42
        self.beats = [dict(actor={'pid':42},seq=i,challenge=str(i)*64,monotonic=0) for i in range(1,10)]
        self.enterContext(patch.object(c.witness,'check',side_effect=self.beats))
        self.requests = []
        self.log = LOG
        self.enterContext(patch.object(c.subprocess,'run',side_effect=self.reply))

    def reply(self,args,**kwargs):
        self.assertEqual(args[:3],[str(self.root/'recovery/adb.exe'),'-s',c.usb_path.DIAG])
        self.requests.append(args[3:])
        if args[3:]==['get-state']:
            return subprocess.CompletedProcess(args,0,b'device\n',b'')
        if args[3:] == ['reboot','bootloader']:
            raise subprocess.TimeoutExpired(args,12)
        self.assertEqual(args[3],'shell')
        data = {c.UNAME:KERNEL,c.LOG:self.log,c.UP:b'10.24 30.01\n'}.get(args[4],b'')
        return subprocess.CompletedProcess(args,0,data,b'')

    def test_disconnect_after_intent(self):
        with self.assertRaises(subprocess.TimeoutExpired): c.collect(*self.args)
        self.assertIn(['shell','getevent -p'],self.requests)
        self.assertTrue((self.root/'capture/getevent-p.missing').exists())
        self.assertEqual(self.db.execute('SELECT phase FROM runs').fetchone(),('diagnostic_online',))
        shutil.rmtree(self.root/'capture')
        with self.assertRaises(c.j.sqlite3.IntegrityError): c.collect(*self.args)
        self.assertEqual(self.requests.count(['reboot','bootloader']),1)

    def test_missing_rtc_or_fault(self):
        for log in (LOG.replace(b'rc=0',b'rc=1'),LOG+b'BUG: unable to handle',LOG+b'Call trace:',
                    LOG.replace(b'auth=pinned',b'auth=none'),LOG.replace(b'CC',b'XX'),LOG+LOG):
            with self.assertRaises(ValueError): c.validate(KERNEL,b'10.24 30.01\n',log)

    def test_wrong_port(self):
        self.usb.return_value = ('diagnostic','a'*64)
        with self.assertRaises(ValueError): c.collect(*self.args)
        self.assertFalse(self.requests)

    def test_acm_timeout_returns_once(self):
        def run(args,**kw):
            if args[0]==c.sys.executable:
                self.assertEqual(kw['timeout'],360)
                raise subprocess.TimeoutExpired(args,360)
            return self.reply(args,**kw)
        with patch.object(c.subprocess,'run',side_effect=run),self.assertRaises(subprocess.TimeoutExpired):
            c.collect(*self.args,with_acm=True)
        self.assertTrue((self.root/'capture/acm.timeout').exists())
        self.assertEqual(self.requests.count(['reboot','bootloader']),1)

    def test_acm_error_cannot_override_port_change(self):
        def drift(*args):
            self.usb.return_value = ('absent',None)
            return 'failed'
        with patch.object(c,'_acm',side_effect=drift),self.assertRaisesRegex(ValueError,'port changed'):
            c.collect(*self.args,with_acm=True)
        self.assertNotIn(['reboot','bootloader'],self.requests)

    def test_acm_elapsed_window(self):
        for elapsed,final in ((310,320),(310,11)):
            with self.subTest(final=final):
                times = iter([10,final])
                def reply(args,**kw):
                    if args[3:]==['shell',c.UP]:
                        return subprocess.CompletedProcess(args,0,f'{next(times)}.24 30.01\n'.encode(),b'')
                    return self.reply(args,**kw)
                with (patch.object(c.subprocess,'run',side_effect=reply),
                      patch.object(c,'_acm',return_value='ok'),
                      patch.object(c.time,'monotonic',side_effect=[0,0,0,1,elapsed])):
                    if final==320:
                        with self.assertRaises(subprocess.TimeoutExpired): c.collect(*self.args,with_acm=True)
                    else:
                        with self.assertRaisesRegex(ValueError,'uptime drift'): c.collect(*self.args,with_acm=True)
                shutil.rmtree(self.root/'capture')
        self.assertEqual(self.requests.count(['reboot','bootloader']),1)

    def test_startup_deadline(self):
        with (patch.object(c.subprocess,'run',side_effect=subprocess.TimeoutExpired('get-state',12)) as run,
              patch.object(c.time,'monotonic',side_effect=[0,12,91]),patch.object(c.time,'sleep'),
              self.assertRaisesRegex(ValueError,'startup deadline')):
            c.collect(*self.args,with_acm=True)
        self.assertEqual([call.args[0][3:] for call in run.call_args_list],[['get-state']]*2)

    def test_actor_change(self):
        self.beats[1]['actor']={'pid':43}
        with self.assertRaises(ValueError): c.collect(*self.args)
        self.assertNotIn(['reboot','bootloader'],self.requests)

    def test_missing_registration(self):
        self.log = LOG.replace(b'rc=0',b'rc=1')
        with self.assertRaises(ValueError): c.collect(*self.args)
        self.assertNotIn(['reboot','bootloader'],self.requests)
