"""Windows orphan drill. Only temporary SQLite, synthetic serial and fake transports."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from tools.controlled_lab import dispatch as d
from tools.controlled_lab import diagnostic
from tools.controlled_lab.test_diagnostic import KERNEL, LOG
from tools.controlled_lab.test_dispatch import Image, AdapterResult

SERIAL, PORT = 'fixture', 'a'*64
REPO = Path(__file__).resolve().parents[2]


def command(role,root,session):
    return [sys.executable,'-B','-m','tools.controlled_lab.test_orphan',role,str(root),session]


def worker(role,root,session):
    d.j.TARGET = hashlib.sha256(SERIAL.encode()).hexdigest()
    d.ENABLED = {'touch':('e'*64,4096)}
    d.PinnedImage = Image
    db = d.j._connect(root/'fixture.db')
    docs = json.loads((root/'pair').read_bytes())
    doc = docs[role]
    d.j.require(session == doc['session'] and root.name == session,'session')
    pid = os.getpid()
    if role == 'experiment':
        flags = subprocess.CREATE_BREAKAWAY_FROM_JOB | subprocess.CREATE_NEW_PROCESS_GROUP | 8
        with (root/'log').open('xb') as log:
            p = subprocess.Popen(command('recovery',root,session),cwd=REPO,creationflags=flags,
                                 stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
        pid = p.pid
        deadline = time.monotonic()+10
        while not (root/'beat.json').exists():
            d.j.require(p.poll() is None and time.monotonic()<deadline,'watcher startup')
            time.sleep(.05)
    modes = iter(['diagnostic']*5 + ['absent']*6 + ['fastboot']*10)
    normal = (root/'normal').exists()
    def sample(serial):
        d.j.require(serial == SERIAL,'fixture only')
        if (root/'recovery-reboot').exists(): return 'stock',PORT
        if normal and (root/'experiment-reboot').exists():
            if not (root/'return').exists(): return 'diagnostic',PORT
            mode = next(modes)
            return mode,None if mode=='absent' else PORT
        if role == 'experiment': return 'fastboot',PORT
        if not (root/'controller-exited').exists(): return 'fastboot',PORT
        mode = next(modes)
        return mode,None if mode=='absent' else PORT
    d.usb_path.sample = sample
    def diagnostic_reply(args,**kw):
        d.j.require(args[:3]==[str(root/'recovery/adb.exe'),'-s',d.usb_path.DIAG],'fixture diag')
        if args[3:] == ['get-state']:
            data = b'device\n'
        elif args[3:] == ['reboot','bootloader']:
            (root/'return').touch(exist_ok=False)
            data = b''
        else:
            d.j.require(args[3]=='shell','fixture command')
            data = {'dmesg':LOG,'uname -a':KERNEL,'cat /proc/uptime':b'10.24 30.01\n'}.get(args[4],b'fixture')
        return subprocess.CompletedProcess(args,0,data,b'')
    def response(args,**kw):
        d.j.require(args[:3] == [str(root/'recovery/adb.exe'),'-s',SERIAL], 'fixture adb')
        if args[3:] == ['get-state']: data = 'device\n'
        elif args[3:] == ['shell',d.stock.HEALTH]:
            data = f'{SERIAL}\n{SERIAL}\nbegonia\n{d.stock.KERNEL}\n1\ngreen\n'
        elif args[3:] == ['shell',d.stock.READBACK]:
            (root/'read-once').touch(exist_ok=False)
            digest = '0'*64 if (root/'mismatch').exists() else d.j.STOCK
            data = f'{d.j.SIZE}\n{digest}  {d.stock.BOOT}\n'
        else: raise AssertionError(args)
        return subprocess.CompletedProcess(args,0,data.encode(),b'')
    def mark(action):
        (root/(role+'-'+action)).touch(exist_ok=False)
        return AdapterResult('success')
    with patch.object(d,'WindowsFastbootAdapter') as adapter:
        fb = adapter.return_value.__enter__.return_value
        fb.write_boot.side_effect = lambda *a,**k: mark('write')
        fb.reboot.side_effect = lambda *a,**k: mark('reboot')
        if role == 'experiment':
            d.dispatch(db,doc,SERIAL,role,None,Image(doc),root,pid)
            if normal:
                deadline = time.monotonic()+10
                while db.execute('SELECT phase FROM runs').fetchone()!=('diagnostic_online',):
                    d.j.require(p.poll() is None and time.monotonic()<deadline,'diagnostic startup')
                    time.sleep(.05)
                def run(args,**kw):
                    if args[0]==sys.executable:
                        d.j.require(args[1:5]==['-I','-S','-B','-c'] and
                                    args[6:]==[str(root/'experiment'),'collect-acm',SERIAL,session,str(pid)]
                                    and kw['timeout']==360,'ACM child scope')
                        fixture = ('from pathlib import Path; Path("started").touch(exist_ok=False);'
                                   'raise SystemExit(2 if Path("fail-acm").exists() else 0)')
                        return subprocess.run(args[:5]+[fixture],**kw)
                    return diagnostic_reply(args,**kw)
                try:
                    with patch.object(diagnostic,'subprocess',wraps=subprocess) as diag:
                        diag.run.side_effect = run
                        diag.TimeoutExpired = subprocess.TimeoutExpired
                        diag.DEVNULL,diag.STDOUT = subprocess.DEVNULL,subprocess.STDOUT
                        d.j.require(diagnostic.collect(db,docs['recovery'],SERIAL,root,pid,with_acm=True),'return ACK')
                    d.j.require(p.wait(timeout=20)==0,'watcher exit')
                finally:
                    if p.poll() is None:
                        p.kill()
                        p.wait(timeout=5)
                db.close()
                return
            os._exit(47)
        with patch.object(d.stock,'subprocess',wraps=subprocess) as transport:
            transport.run.side_effect = response
            try:
                d.dispatch(db,doc,SERIAL,role,None,Image(doc),root,pid)
            except ValueError as exc:
                if str(exc) != 'full boot mismatch' or not (root/'mismatch').exists(): raise
    db.close()
    (root/'done').touch(exist_ok=False)


@unittest.skipUnless(os.name=='nt','Windows breakaway watcher')
class Orphan(unittest.TestCase):
    def exercise(self,mismatch,normal=False,fail_acm=False):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            db = d.j._connect(base/'fixture.db')
            with (patch.object(d.j,'TARGET',hashlib.sha256(SERIAL.encode()).hexdigest()),
                  patch.object(d,'ENABLED',{'touch':('e'*64,4096)}),
                  patch.object(d.usb_path,'sample',return_value=('stock',PORT))):
                docs = d.pair(db,SERIAL,'touch',PORT,{'experiment':'1'*64,'recovery':'2'*64})
            db.close()
            session = docs['experiment']['session']
            root = base/session
            root.mkdir()
            (base/'fixture.db').rename(root/'fixture.db')
            (root/'pair').write_text(json.dumps(docs))
            if mismatch: (root/'mismatch').touch()
            if normal: (root/'normal').touch()
            if fail_acm: (root/'fail-acm').touch()
            result = subprocess.run(command('experiment',root,session),cwd=REPO,timeout=45)
            self.assertEqual(result.returncode,0 if normal else 47,(root/'log').read_bytes())
            if not normal:
                import _winapi
                pid = json.loads((root/'beat.json').read_bytes())['actor']['pid']
                handle = _winapi.OpenProcess(0x00100000,False,pid)  # SYNCHRONIZE only
                try:
                    (root/'controller-exited').touch()
                    self.assertEqual(_winapi.WaitForSingleObject(handle,20000),0)
                finally:
                    _winapi.CloseHandle(handle)
            self.assertTrue((root/'done').exists(),(root/'log').read_bytes())
            for event in ('experiment-write','experiment-reboot','recovery-write','recovery-reboot','read-once'):
                self.assertTrue((root/event).exists())
            db = d.j._connect(root/'fixture.db')
            try:
                if normal:
                    self.assertTrue((root/'started').exists())
                    self.assertTrue((root/'capture'/('acm.failed' if fail_acm else 'acm.ok')).exists())
                    phases = [row[0] for row in db.execute('SELECT phase FROM events ORDER BY rowid')]
                    self.assertEqual(phases[3:],['diagnostic_online','return_intent','returned',
                                                 'recovery_unknown','recovery_written','closed'])
                self.assertEqual(db.execute('SELECT phase FROM runs').fetchone(),
                                 ('recovery_written' if mismatch else 'closed',))
            finally: db.close()

    def test_orphan(self): self.exercise(False)
    def test_controlled(self): self.exercise(False,normal=True)
    def test_acm_error_returns(self): self.exercise(False,normal=True,fail_acm=True)
    def test_readback_conflict(self): self.exercise(True)


if __name__ == '__main__':
    worker(sys.argv[1],Path(sys.argv[2]),sys.argv[3])
