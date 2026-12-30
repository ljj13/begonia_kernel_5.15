#!/usr/bin/env python3
import os, subprocess as sp, struct, tempfile
from pathlib import Path

with tempfile.TemporaryDirectory(dir='/dev/shm') as box, tempfile.TemporaryDirectory() as build:
    binary=Path(build)/'svc'
    sp.run(['aarch64-linux-gnu-gcc','-static','-Os','-Wall','-Wextra','-Werror',
            f'-DDROPBOX="{box}/"',Path(__file__).with_name('services.c'),'-o',binary],check=True)
    def run(cmd,data=b'',ok=True):
        p=sp.run(['qemu-aarch64-static',binary,cmd],input=data,capture_output=True,timeout=10)
        assert p.returncode==(0 if ok else 1),(p.returncode,p.stderr,p.stdout[:80])
        return p.stdout
    assert b'aarch64' in run('shell:uname -a')
    assert b'Linux' in run('shell:',b'uname\ncat /proc/version\nexit\n')
    for cmd in ['shell:sh','shell:cat /etc/passwd','shell:uname;id','tcp:5555','root:']:
        run(cmd,ok=False)
    def msg(tag,data=b''):
        return struct.pack('<4sI',tag,len(data))+data
    def send(path):return msg(b'SEND',path+b',33261')
    path=os.fsencode(box+'/sample');data=bytes(range(256))*256
    body=msg(b'DATA',data)+msg(b'DATA',b'!')+msg(b'DONE')
    quitmsg=msg(b'QUIT')
    result=run('sync:',send(path)+body+msg(b'STAT',path)+msg(b'RECV',path)+quitmsg)
    assert result[:8]==msg(b'OKAY') and result[8:12]==b'STAT' and result[24:]==body
    assert os.stat(path).st_mode&0o777==0o600
    os.symlink('/proc/version',box+'/sym')
    for bad in [send(path)+body,send(path+b'/../../other')+body,send(path+b'\0trunc')+body,
                send(b'/etc/bad')+body,msg(b'RECV',os.fsencode(box+'/sym')),
                send(path+b'2')+msg(b'DATA',b'partial'),send(path+b'3')+struct.pack('<4sI',b'DATA',65537)]:
        assert run('sync:',bad,False).startswith(b'FAIL')
    assert sorted(os.listdir(box))==['sample','sym']
    assert Path(os.fsdecode(path)).read_bytes()==data+b'!'
    print('ARM64 service: interactive, uname, proc, 5 denials; sync 65537 bytes, STAT, 7 denials, no residue PASS')
