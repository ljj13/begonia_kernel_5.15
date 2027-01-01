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
from tools.controlled_lab.test_dispatch import Image, AdapterResult

SERIAL, PORT = 'fixture', 'a'*64
REPO = Path(__file__).resolve().parents[2]


def command(role,root,session):
    return [sys.executable,'-B','-m','tools.controlled_lab.test_orphan',role,str(root),session]


def worker(role,root,session):
    d.j.TARGET = hashlib.sha256(SERIAL.encode()).hexdigest()
    d.ENABLED = {'fixture':('e'*64,4096)}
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
    def sample(serial):
        d.j.require(serial == SERIAL,'fixture only')
        if role == 'experiment': return 'fastboot',PORT
        if (root/'recovery-reboot').exists(): return 'stock',PORT
        if not (root/'controller-exited').exists(): return 'fastboot',PORT
        mode = next(modes)
        return mode,None if mode=='absent' else PORT
    d.usb_path.sample = sample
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
    def exercise(self,mismatch):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            db = d.j._connect(base/'fixture.db')
            with (patch.object(d.j,'TARGET',hashlib.sha256(SERIAL.encode()).hexdigest()),
                  patch.object(d,'ENABLED',{'fixture':('e'*64,4096)}),
                  patch.object(d.usb_path,'sample',return_value=('stock',PORT))):
                docs = d.pair(db,SERIAL,'fixture',PORT,{'experiment':'1'*64,'recovery':'2'*64})
            db.close()
            session = docs['experiment']['session']
            root = base/session
            root.mkdir()
            (base/'fixture.db').rename(root/'fixture.db')
            (root/'pair').write_text(json.dumps(docs))
            if mismatch: (root/'mismatch').touch()
            result = subprocess.run(command('experiment',root,session),cwd=REPO,timeout=20)
            self.assertEqual(result.returncode,47,(root/'log').read_bytes())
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
                self.assertEqual(db.execute('SELECT phase FROM runs').fetchone(),
                                 ('recovery_written' if mismatch else 'closed',))
            finally: db.close()

    def test_orphan(self): self.exercise(False)
    def test_readback_conflict(self): self.exercise(True)


if __name__ == '__main__':
    worker(sys.argv[1],Path(sys.argv[2]),sys.argv[3])
