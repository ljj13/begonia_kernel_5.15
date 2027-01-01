"""Bound, read-only diagnostic capture and one controlled return request.

Never interprets the ADB result as FASTBOOT evidence. The other process owns
USB observation, bootloader preflight, restoration and stock verification.
"""
import hashlib
import re
import subprocess
import time

from . import dispatch, journal as j, usb_path, witness

UP = 'cat /proc/uptime'
UNAME = 'uname -a'
LOG = 'dmesg'
COMMON = ('begonia_wdt_diag','begonia_boot_state','begonia_regulator_diag')
EXTRA = {'fast':('begonia_touch_diag','begonia_mt6360_diag'),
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


def collect(db, doc, serial, root, watcher_pid):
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
    start,kernel,_ = snapshot('initial-')
    for node in COMMON + EXTRA[doc['mode']]:
        read(node.replace('/','-'),'cat /proc/'+node,False)
    if doc['mode']=='touch':
        read('getevent-p','getevent -p',False)
    end,current,digest = snapshot('final-')
    j.require(start <= end <= start+18000 and kernel==current,'discontinuous capture')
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
