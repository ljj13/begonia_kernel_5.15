"""Stage isolated Windows tools and exercise both private contexts, without writes."""
from contextlib import closing, ExitStack, contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

from . import dispatch, journal as j, stock, usb_path, witness
from ..e5_experiment import common, toolkit
from ..e5_experiment.gate import _WindowsReadHandle
from ..e5_experiment.windows_fastboot import WindowsFastbootAdapter

TOOLS = Path(__file__).resolve().parents[1]
ADB = ('957e46b8615f7af5b7292a2ddabe98d2e61940c3fb2b0545756507f080613e71',8485016)
PLATFORM = {
    'fastboot.exe': ('dd55fef77ab2753b6423f37f39d91cb00ce53ab4539a2431577f07c4abcaa32a',2199704),
    'AdbWinApi.dll': ('120bef587119c6cb926b86b9be90fdfbce38937588eae28cd91a94ce63c7b965',108184),
    'AdbWinUsbApi.dll': ('6ca69a2ca0e31309c087d288f058977d421ad03500e4c3e1dbd981241a069c60',73368),
}
MODULES = {'controlled_lab': 'station dispatch journal usb_path witness stock diagnostic acm',
           'e5_experiment': 'common gate ledger process_identity toolkit windows_fastboot'}


def stage(root, platform, node, *, preflight_locks=None):
    pins = {}
    for role in ('recovery','experiment'):
        base = root / role
        base.mkdir(mode=0o700)
        support = []
        expected = {**PLATFORM,'adb.exe':ADB} if role == 'recovery' else PLATFORM
        for name in expected:
            dest = base / name
            shutil.copyfile(platform / name, dest)
            if name != 'fastboot.exe':
                support.append(dest)
        for package, modules in MODULES.items():
            dst = base / 'tools' / package
            dst.mkdir(parents=True)
            for module in modules.split():
                file = dst / (module + '.py')
                shutil.copyfile(TOOLS / package / file.name, file)
                support.append(file)
        if role == 'recovery':
            if preflight_locks is not None:
                preflight_locks.enter_context(locked_files(base,expected))
            entry = base / 'tools/controlled_lab/station.py'
            support.remove(entry)
            python = Path(sys.executable).resolve()
            for lib in (f'python{sys.version_info.major}{sys.version_info.minor}.dll',
                        'DLLs/_ctypes.pyd','DLLs/_hashlib.pyd','DLLs/_sqlite3.pyd','DLLs/sqlite3.dll'):
                support.append(python.parent / lib)
            doc = toolkit.build_recovery_toolkit(watcher=entry, runtime=python,
                                                fastboot=base/'fastboot.exe', dependencies=support)
        else:
            col, web = base/'tools/usb_diag_collector', TOOLS/'usb_diag_web'
            col.mkdir()
            for name in ('usb_diag_collector.py','p329_detail.py','p330_periodic.py','p331_boundary.py'):
                shutil.copyfile(TOOLS/'usb_diag_collector'/name,col/name)
            support.extend(col / name for name in ('p329_detail.py','p330_periodic.py','p331_boundary.py'))
            support.append(web/'diagnostics.py')
            doc = toolkit.build_toolkit(created_utc=common.format_utc(datetime.now(timezone.utc)),
                collector=col/'usb_diag_collector.py', dashboard=web/'server.py',
                capture_runner=web/'capture_runner.mjs', support=support,
                binaries={'fastboot':base/'fastboot.exe','node':node})
        actual = {Path(c['path']).name:(c['sha256'],c['bytes']) for c in doc['components'].values()
                  if Path(c['path']).parent == base}
        j.require(actual == expected, 'platform identity drift')
        common.write_json_exclusive(base / 'tools.json', doc)
        pins[role] = common.canonical_sha256(doc)
    return pins


def context(root, role, serial, digest):
    return WindowsFastbootAdapter(serial=serial, toolkit_path=root/role/'tools.json',
        toolkit_sha256=digest, boot_sha256=j.STOCK, recovery=role=='recovery')


def prepare(db, parent, serial, mode, platform, node):
    """Reserve before staging. This function never changes USB mode or starts a write."""
    j.require(j.target(serial) and mode in dispatch.ENABLED, 'not cleared')
    state, port = usb_path.sample(serial)
    j.require(state=='stock' and parent.resolve(strict=True)==parent, 'stock or station path')
    session = j.reserve(db,serial,dispatch.ENABLED[mode][0])
    root = parent/session
    try:
        root.mkdir(mode=0o700)
        with ExitStack() as locks:
            pins = stage(root,platform,node,preflight_locks=locks)
            stock.full(root/'recovery/adb.exe',serial,port)
        docs = dispatch.pair(db,serial,mode,port,pins,reserved=session)
        for role,doc in docs.items():
            common.write_json_new(root/role/'grant.json',doc)
        return root, docs
    except BaseException:
        j.cancel_before_write(db,session,dispatch.pin({'stage':'prepare','session':session}))
        raise


@contextmanager
def locked_files(base,names):
    with ExitStack() as stack:
        for name in names:
            path = base/name
            j.require(path.resolve(strict=True)==path and path.stat().st_nlink==1,'redirected private file')
            stack.callback(_WindowsReadHandle(path).close)
        yield


def child(serial, session, port, digest):
    root = Path.cwd()
    j.require(TOOLS == root/'recovery/tools' and j.target(serial), 'private recovery package')
    with locked_files(root/'recovery',['adb.exe']), context(root,'recovery',serial,digest):
        witness._child(serial,session,port,root)


def recover(serial, session, stock_path):
    """Run only inside the private watcher. Never wait for a parent restore file."""
    root = Path.cwd().resolve(strict=True)
    base = root/'recovery'
    j.require(TOOLS == base/'tools' and root.name == j.token(session) and j.target(serial),
              'wrong watcher root or target')
    doc = common.read_json(base/'grant.json',limit=4096)
    j.require(doc['session']==session, 'watcher session')
    with closing(j.machine_db()) as db:
        dispatch.verify(db,doc,'recovery',serial,'bound',3600)
        j.require(usb_path.sample(serial)==('stock',doc['port']), 'stock missing before standby')
        with locked_files(base,['adb.exe']), tempfile.TemporaryDirectory(dir=base) as private:
            with closing(dispatch.PinnedImage(Path(stock_path),Path(private)/'pin',j.STOCK,j.SIZE)) as pinned:
                dispatch.dispatch(db,doc,serial,'recovery',base/'tools.json',pinned,root,os.getpid())


def collect_acm(serial,session,watcher_pid):
    """Only within a staged experiment subprocess; no flash or reboot entry point."""
    from . import acm
    root = Path.cwd().resolve(strict=True)
    base = root/'experiment'
    j.require(TOOLS==base/'tools' and root.name==j.token(session) and j.target(serial), 'ACM root')
    doc = common.read_json(root/'recovery/grant.json',limit=4096)
    experiment = common.read_json(base/'grant.json',limit=4096)
    j.require(session==doc['session']==experiment['session'],'ACM session')
    directory = TOOLS/'usb_diag_collector'
    with closing(j.machine_db()) as db:
        dispatch.verify(db,experiment,'experiment',serial,'diagnostic_online',350)
        dispatch.verify(db,doc,'recovery',serial,'diagnostic_online',750)
        with locked_files(directory,['usb_diag_collector.py','p329_detail.py','p330_periodic.py','p331_boundary.py']), context(root,'experiment',serial,experiment['toolkit']):
            sys.path.insert(0,str(directory))
            import usb_diag_collector as collector
            print(acm.capture(db,doc,serial,root,int(watcher_pid),collector))


def launch(root, serial, session, port, *, stock_path=None, drill_pin=None):
    j.require(j.target(serial) and (stock_path is None) != (drill_pin is None), 'watcher role')
    j.token(session)
    j.token(port)
    bootstrap = ('import runpy,sys;sys.path.insert(0,sys.argv.pop(1));'
                 'runpy.run_module("tools.controlled_lab.station",run_name="__main__")')
    cmd = [sys.executable,'-I','-S','-B','-c',bootstrap,str(root/'recovery')]
    if drill_pin is not None:
        cmd += ['child-drill',serial,session,port,j.token(drill_pin)]
    else:
        j.require(root.name==session and root.resolve(strict=True)==root and
                  usb_path.sample(serial)==('stock',port), 'invalid station')
        cmd += ['watch',serial,session,str(stock_path.resolve(strict=True))]
    flags = subprocess.CREATE_BREAKAWAY_FROM_JOB | subprocess.CREATE_NEW_PROCESS_GROUP | 8
    with (root/'watcher.log').open('xb') as log:
        return subprocess.Popen(cmd,cwd=root,stdin=subprocess.DEVNULL,creationflags=flags,
                                stdout=log,stderr=subprocess.STDOUT)


def drill(serial, platform, node):
    mode, port = usb_path.sample(serial)
    j.require(mode == 'stock' and j.target(serial), 'requires stock parent')
    session = secrets.token_hex(32)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        with ExitStack() as locks:
            pins = stage(root,platform,node,preflight_locks=locks)
        with context(root,'experiment',serial,pins['experiment']), launch(
                root,serial,session,port,drill_pin=pins['recovery']) as proc:
            try:
                deadline = time.monotonic()+15
                while not (root/'beat.json').exists():
                    j.require(proc.poll() is None and time.monotonic()<deadline,'private watcher failed')
                    time.sleep(0.05)
                first = witness.check(root,session,port,proc.pid,'drill-only')
                import _winapi
                try:
                    handle = _winapi.CreateFile(str(root/'recovery/adb.exe'),0x40000000,7,0,3,0x80,0)
                except OSError as exc:
                    j.require(exc.winerror==32,'unexpected private ADB lock error')
                else:
                    _winapi.CloseHandle(handle)
                    raise RuntimeError('recovery adb not locked')
                time.sleep(0.4)
                last = witness.check(root,session,port,proc.pid,'drill-only',first['seq'])
                j.require(first['actor']==last['actor'] and first['challenge']!=last['challenge'],'identity drift')
            finally:
                (root/'done').touch(exist_ok=False)
            j.require(proc.wait(timeout=5)==0,'watcher exit')
    print('PASS: independent toolkit locks + live stock heartbeats; no boot image, grant or fastboot invocation')


if __name__ == '__main__':
    if len(sys.argv)==6 and sys.argv[1]=='child-drill':
        child(*sys.argv[2:])
    elif len(sys.argv)==5 and sys.argv[1]=='watch':
        recover(*sys.argv[2:])
    elif len(sys.argv)==5 and sys.argv[1]=='collect-acm':
        collect_acm(*sys.argv[2:])
    elif len(sys.argv)==5 and sys.argv[1]=='drill':
        drill(sys.argv[2],Path(sys.argv[3]).resolve(strict=True),Path(sys.argv[4]).resolve(strict=True))
    else:
        raise SystemExit('usage: station drill SERIAL PLATFORM_DIR NODE_EXE')
