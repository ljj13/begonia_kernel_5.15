"""Bound, read-only diagnostic capture and one controlled return request.

Never interprets the ADB result as FASTBOOT evidence. The other process owns
USB observation, bootloader preflight, restoration and stock verification.
"""
import hashlib
import re
import subprocess
import sys
import time

from . import dispatch, journal as j, usb_path, witness

UP = 'cat /proc/uptime'
UNAME = 'uname -a'
LOG = 'dmesg'
COMMON = ('begonia_wdt_diag','begonia_boot_state','begonia_regulator_diag')
DIS_PROTOCOL = {'dis161': 1, 'dis163': 2, 'dis166': 2, 'dis167': 2, 'dis169': 2,
                'dis170': 2, 'dis171': 2, 'dis172': 2, 'dis173': 2, 'dis174': 2,
                'dis175': 2, 'dis176': 2, 'dis177': 2, 'dis178': 2,
                'dis179': 2, 'dis180': 2, 'dis181': 2, 'dis182': 2}
EXTRA = {'fast':('begonia_touch_diag','begonia_mt6360_diag'),
         **dict.fromkeys(DIS_PROTOCOL, ('begonia_touch_diag','begonia_mt6360_diag')),
         'touch':('begonia_touch_diag','bus/input/devices'),
         'power':('begonia_mt6360_diag',), 'display':('begonia_touch_diag',)}
FAULT = re.compile(rb'Kernel panic|\bBUG:|\bOops:|Unable to handle kernel|Call trace:|FASTBOOT_PREFLIGHT denied|Fatal exception|soft lockup|hard LOCKUP|Internal error:',re.I)


def validate(uname, uptime, log):
    j.require(re.fullmatch(rb'Linux \(none\) 5\.15\.216-android14-11-maybe-dirty #[^\r\n]+ aarch64\r?\n',uname), 'kernel identity')
    release = uname.split()[2]
    j.require(re.fullmatch(rb'\d{1,4}\.\d{2} \d{1,6}\.\d{2}\r?\n',uptime), 'uptime format')
    centis = int(uptime.split()[0].replace(b'.',b''))
    j.require(0 < centis < 150000, 'uptime outside capture window')
    j.require(1000 < len(log) <= 1048576 and not FAULT.search(log), 'unsafe kernel log')
    lines = log.splitlines()
    for marker in (b'Machine model: MT6785V/CC',
                   b'mt6397-rtc mt6359-rtc: begonia fastboot lab: notifier rc=0',
                   b'ADB_READY functionfs=1 auth=pinned tcp=off'):
        j.require(sum(line.endswith(b' '+marker) for line in lines)==1,'missing or ambiguous readiness')
    j.require(any(b'] Linux version '+release+b' ' in line for line in lines),'log release')
    return centis


def _acm_command(root, serial, watcher_pid):
    bootstrap = ('import runpy,sys;sys.path.insert(0,sys.argv.pop(1));'
                 'runpy.run_module("tools.controlled_lab.station",run_name="__main__")')
    return [sys.executable,'-I','-S','-B','-c',bootstrap,str(root/'experiment'),
            'collect-acm',serial,root.name,str(watcher_pid)]


def _acm(root, serial, watcher_pid):
    # Never let a stalled serial driver consume the PID1 automatic return window.
    with (root/'capture/acm.log').open('xb') as log:
        try:
            result = subprocess.run(_acm_command(root,serial,watcher_pid),cwd=root,
                                    stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT,
                                    timeout=360)
        except subprocess.TimeoutExpired:
            return 'timeout'
        except OSError:
            return 'launch-error'
        return 'ok' if result.returncode==0 else 'failed'


def collect(db, doc, serial, root, watcher_pid, *, with_acm=False):
    session, port = j.token(doc['session']), j.token(doc['port'])
    j.require(root.name==session and root.resolve(strict=True)==root and doc['mode'] in EXTRA,'session root')
    def live(previous=-1):
        dispatch.verify(db,doc,'recovery',serial,'diagnostic_online',300)
        return witness.check(root,session,port,watcher_pid,'online',previous)
    first = live()
    directory = root/'capture'
    directory.mkdir(mode=0o700)
    adb = root/'recovery/adb.exe'
    def check_port():
        j.require(usb_path.sample(serial)==('diagnostic',port),'diagnostic port changed')
    def run(*args):
        check_port()
        return subprocess.run([str(adb),'-s',usb_path.DIAG,*args],stdin=subprocess.DEVNULL,
                              capture_output=True,timeout=12)
    def read(label,cmd,mandatory=True):
        r = run('shell',cmd)
        check_port()
        j.require(len(r.stdout)<=1048576 and len(r.stderr)<=4096,'response size')
        if r.returncode or r.stderr or not r.stdout:
            j.require(not mandatory,'diagnostic command failed')
            (directory/(label+'.missing')).touch(exist_ok=False)
            return b''
        with (directory/(label+'.out')).open('xb') as f:
            f.write(r.stdout)
        return r.stdout
    def snapshot(prefix):
        uname = read(prefix+'uname',UNAME)
        uptime = read(prefix+'uptime',UP)
        log = read(prefix+'dmesg',LOG)
        return validate(uname,uptime,log),uname,hashlib.sha256(log).hexdigest()
    if with_acm or doc['mode'] in DIS_PROTOCOL:
        # USB parent often precedes FunctionFS and authentication. Retry only
        # get-state, never an action or a failed identity check.
        deadline = time.monotonic()+90
        while True:
            j.require(live()['actor']==first['actor'],'watcher changed during startup')
            try:
                state = run('get-state')
            except subprocess.TimeoutExpired:
                state = None
            check_port()
            j.require(time.monotonic()<deadline,'ADB startup deadline')
            if state is not None and not state.returncode and not state.stderr and state.stdout.strip()==b'device':
                break
            time.sleep(1)
    began = time.monotonic()
    start,kernel,_ = snapshot('initial-')
    for node in COMMON + EXTRA[doc['mode']]:
        read(node.replace('/','-'),'cat /proc/'+node,False)
    if doc['mode']=='touch':
        read('getevent-p','getevent -p',False)
    if doc['mode'] in DIS_PROTOCOL:
        time.sleep(8)
        live(first['seq'])
        read('later-boot-state','cat /proc/begonia_boot_state',False)
    extended = False
    if with_acm:
        check_port()
        j.require(live()['actor']==first['actor'],'watcher changed before ACM')
        # Leave time for the three mandatory final reads and return request.
        extended = start/100 + time.monotonic()-began < 1070
        outcome = _acm(root,serial,watcher_pid) if extended else 'skipped-late'
        (directory/('acm.'+outcome)).touch(exist_ok=False)
    end,current,digest = snapshot('final-')
    elapsed = time.monotonic()-began
    j.require(start <= end <= start+(54000 if extended else 18000) and kernel==current,
              'discontinuous capture')
    if extended:
        j.require(abs((end-start)/100-elapsed)<=40,'uptime drift across ACM')
    # The observer publishes every fifth 200 ms sample in stable online state.
    remaining = first['monotonic'] + 1_250_000_000 - time.monotonic_ns()
    if remaining > 0:
        time.sleep(remaining / 1e9)
    last = live(first['seq'])
    j.require(first['actor']==last['actor'] and first['challenge']!=last['challenge'],'watcher changed')
    check_port()
    with db:
        db.execute('BEGIN IMMEDIATE')
        dispatch.verify(db,doc,'recovery',serial,'diagnostic_online',300)
        db.execute('INSERT INTO events VALUES(?,?,?,?)',(session,'return_intent',time.time_ns(),digest))
    # Unique intent is durable even if the transport disconnects before ACK.
    result = run('reboot','bootloader')
    return result.returncode == 0 and not result.stderr
