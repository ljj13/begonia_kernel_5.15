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

def pack(out,build,public):
    key=base64.b64decode(public.read_bytes().split()[0],validate=True)
    if len(key)!=524 or int.from_bytes(key[:4],'little')!=64 or int.from_bytes(key[-4:],'little')!=65537:
        raise ValueError('expected a single ADB RSA2048 public key')
    out.mkdir(exist_ok=False)
    for i,name in enumerate(('acm','adb','composite')):
        folder=out/name;folder.mkdir()
        init=folder/'init'
        sp.run(['aarch64-linux-gnu-gcc','-O2','-std=gnu11','-Wall','-Wextra','-Wpedantic','-Wshadow','-Wformat=2','-Werror','-static','-no-pie','-fno-ident','-s',f'-DDIAG_USB_MODE={i}','-o',init,src/'init.c','-Wl,--build-id=none'],check=True)
        elf(init)
        entries=cpio.build_entries(str(init))
        if i:
            for path in ['bin','etc']:
                entries.append(dict(path=path,mode=stat.S_IFDIR|0o755,kind='dir',nlink=2,size=0,data=b'',rdev=(0,0)))
            for path,mode,data in [('bin/adbd',0o755,elf(build/'adbd')),('bin/diag-service',0o755,elf(build/'diag-service')),('etc/diag-host.adbpub',0o400,key)]:
                entries.append(dict(path=path,mode=stat.S_IFREG|mode,kind='file',nlink=1,size=len(data),data=data,rdev=(0,0)))
        archive=gzip.compress(cpio.make_archive(entries),mtime=0)
        (folder/'initramfs.cpio.gz').write_bytes(archive)
        summary={e['path']:digest(e['data']) for e in entries if e['kind']=='file'}
        (folder/'identity.json').write_text(json.dumps(dict(mode=name,files=summary,sha256=digest(archive)),indent=2))
        print(name,len(archive),digest(archive))
if __name__=='__main__':pack(*map(Path,sys.argv[1:]))
