#!/usr/bin/env python3
"""QEMU user path fixtures only; no gadget, device or real battery required."""
import subprocess as sp, sys, tempfile
from pathlib import Path
from struct import pack
base='/sys/class/power_supply/begonia-fg-lab/'
with tempfile.TemporaryDirectory() as td:
    def run(binary, cmd, data=b''):
        return sp.run(['qemu-aarch64-static','-L',td,binary,cmd],input=data,capture_output=True,timeout=5)
    for leaf in ['current_now','current_avg','voltage_now','temp','capacity','charge_counter','device/ntc_sample','charge_control_limit','device/uevent']:
        name=base+leaf
        path=Path(td+name);path.parent.mkdir(parents=True,exist_ok=True)
        payload=('fixture:'+leaf+'\n').encode();path.write_bytes(payload)
        allowed=leaf not in ('charge_control_limit','device/uevent')
        for binary, ok in ((sys.argv[1],allowed),(sys.argv[2],False)):
            shell=run(binary,'shell:cat '+name)
            assert (shell.returncode==0)==ok and (shell.stdout==payload)==ok, (leaf,shell)
            msg=pack('<4sI',b'RECV',len(name))+name.encode()+pack('<4sI',b'QUIT',0)
            sync=run(binary,'sync:',msg)
            if ok:
                assert sync.stdout==pack('<4sI',b'DATA',len(payload))+payload+pack('<4sI',b'DONE',0)
            else:
                assert sync.stdout.startswith(b'FAIL')
    print('PASS E81 cat + sync: seven exact fixture paths, two denied siblings, ordinary profile denied all')
