#!/usr/bin/env python3
"""Produce independent diagnostic ramdisks. Only the local host public key is packed."""
import base64, gzip, hashlib, json, stat, struct, subprocess as sp, sys
from pathlib import Path
src=Path(__file__).resolve().parents[1]/'combined_diag_initramfs'
sys.path.insert(0,str(src/'tools'))
import mk_initramfs as cpio

def digest(data):return hashlib.sha256(data).hexdigest()
def elf(path):
    b=path.read_bytes()
    if b[:6]!=b'\x7fELF\x02\x01' or b[18:20]!=b'\xb7\x00':raise ValueError(path)
    ph=sp.check_output(['readelf','-lW',path])
    if b'INTERP' in ph or b'DYNAMIC' in ph:raise ValueError(path)
    return b

def pack(out,build,public,fast=False,e72=None,quiet=False,e81=False,retry=False,direct=False):
    if direct and not retry:raise ValueError('direct timeout needs deferral')
    if retry and not (fast and quiet):raise ValueError('timeout deferral needs fast challenge-first')
    if e81 and (e72 is not None or not quiet):raise ValueError('isolated E81 profile required')
    if fast and e72 is not None and not quiet:raise ValueError('fast touch requires challenge-first')
    service=elf(build/'diag-service')
    adbd=elf(build/'adbd')
    if (b'/sys/class/power_supply/begonia-fg-lab/device/ntc_sample\0' in service) != e81:
        raise ValueError('fuel gauge service profile mismatch')
    if (b'reboot:bootloader\0' in adbd) != fast:raise ValueError('adbd profile mismatch')
    key=base64.b64decode(public.read_bytes().split()[0],validate=True)
    if len(key)!=524 or int.from_bytes(key[:4],'little')!=64 or int.from_bytes(key[-4:],'little')!=65537:
        raise ValueError('expected a single ADB RSA2048 public key')
    out.mkdir(exist_ok=False)
    for i,name in enumerate(('acm','adb','composite')):
        if quiet and i == 1:continue
        if (fast or e81 or e72 is not None) and i != 2:continue
        folder=out/name;folder.mkdir()
        init=folder/'init'
        opts=['-DDIAG_FAST_LAB'] if fast else []
        if retry:opts.append('-DDIAG_FAST_TIMEOUT_RETRY')
        if direct:opts.append('-DDIAG_FAST_TIMEOUT_DIRECT')
        if quiet:opts.append('-DBEGONIA_ACM_CHALLENGE_FIRST')
        sp.run(['aarch64-linux-gnu-gcc','-O2','-std=gnu11','-Wall','-Wextra','-Wpedantic','-Wshadow','-Wformat=2','-Werror','-static','-no-pie','-fno-ident','-s',*opts,f'-DDIAG_USB_MODE={i}','-o',init,src/'init.c','-Wl,--build-id=none'],check=True)
        elf(init)
        entries=cpio.build_entries(str(init))
        if i:
            for path in ['bin','etc']:
                entries.append(dict(path=path,mode=stat.S_IFDIR|0o755,kind='dir',nlink=2,size=0,data=b'',rdev=(0,0)))
            for path,mode,data in [('bin/adbd',0o755,adbd),('bin/diag-service',0o755,service),('etc/diag-host.adbpub',0o400,key)]:
                entries.append(dict(path=path,mode=stat.S_IFREG|mode,kind='file',nlink=1,size=len(data),data=data,rdev=(0,0)))
        if e72 is not None:
            from nvt_firmware import verify
            # C88 can only accept CSOT. Never substitute the Tianma image.
            fwname='novatek_nt36672a_g7_fw01.bin'
            blob=(e72/fwname).read_bytes()
            verify(blob,0)
            for path in ('lib','lib/firmware'):
                entries.append(dict(path=path,mode=stat.S_IFDIR|0o755,kind='dir',nlink=2,size=0,data=b'',rdev=(0,0)))
            entries.append(dict(path='lib/firmware/'+fwname,mode=stat.S_IFREG|0o444,
                                kind='file',nlink=1,size=len(blob),data=blob,rdev=(0,0)))
        archive=gzip.compress(cpio.make_archive(entries),mtime=0)
        (folder/'initramfs.cpio.gz').write_bytes(archive)
        summary={e['path']:digest(e['data']) for e in entries if e['kind']=='file'}
        checksum=digest(archive)
        (folder/'identity.json').write_text(json.dumps(dict(mode=name,challenge_first=quiet,files=summary,sha256=checksum),indent=2))
        print(name,len(archive),checksum)
if __name__=='__main__':
    if sys.argv[1:] in (['-h'],['--help']):
        print('ramdisks.py OUT BIN_DIR PUBLIC_KEY [--e72-csot DIR | --e81] '
              '[--fast-lab] [--challenge-first] [--c141-timeout | --c148-direct]')
        raise SystemExit(0)
    if len(sys.argv)<4:raise SystemExit('expected OUT BIN_DIR PUBLIC_KEY; see --help')
    direct=sys.argv[-1:] == ['--c148-direct']
    retry=direct or sys.argv[-1:] == ['--c141-timeout']
    if retry:
        sys.argv.pop()
        if sys.argv[4:][-2:]!=['--fast-lab','--challenge-first']:raise SystemExit('requires fast challenge-first')
    if len(sys.argv)==8 and sys.argv[4]=='--e72-csot' and sys.argv[6:]==['--fast-lab','--challenge-first']:
        pack(*map(Path,sys.argv[1:4]),e72=Path(sys.argv[5]),fast=True,quiet=True,retry=retry,direct=direct)
    elif sys.argv[4:]==['--e81','--fast-lab','--challenge-first']:
        pack(*map(Path,sys.argv[1:4]),e81=True,fast=True,quiet=True,retry=retry,direct=direct)
    elif len(sys.argv)>=6 and sys.argv[4]=='--e72-csot' and sys.argv[6:] in ([],['--challenge-first']):
        pack(*map(Path,sys.argv[1:4]),e72=Path(sys.argv[5]),quiet=bool(sys.argv[6:]))
    elif sys.argv[4:]==['--e81','--challenge-first']:
        pack(*map(Path,sys.argv[1:4]),e81=True,quiet=True)
    elif sys.argv[4:]==['--fast-lab','--challenge-first']:
        pack(*map(Path,sys.argv[1:4]),fast=True,quiet=True,retry=retry,direct=direct)
    elif sys.argv[4:]==['--challenge-first']:
        pack(*map(Path,sys.argv[1:4]),quiet=True)
    elif sys.argv[4:] in ([],['--fast-lab']):
        pack(*map(Path,sys.argv[1:4]),fast=bool(sys.argv[4:]))
    else:raise SystemExit('unknown profile')
