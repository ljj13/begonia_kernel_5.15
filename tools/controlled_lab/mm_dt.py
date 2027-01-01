"""Check the stock DIS/SMI resource graph without accessing display registers."""
from pathlib import Path
import struct
import subprocess
import sys
from . import journal as j, stock, usb_path

ROOT = '/sys/firmware/devicetree/base/'
SCP = 'scpsys@10001000'
MM = 'mmsys_config@14000000'
COMMON = 'smi_common@14019000'
LARB = 'smi_larb0@14017000'
PROPS = {
    SCP: ('compatible','reg','#clock-cells','phandle'),
    MM: ('compatible','reg','#clock-cells','phandle'),
    COMMON: ('compatible','reg','clocks','clock-names','mediatek,smi-id','mmsys_config'),
    LARB: ('compatible','reg','clocks','clock-names','mediatek,smi-id'),
}


def cells(*args):
    return struct.pack('>'+str(len(args))+'I',*args)


def region(address):
    return cells(0,address,0,4096)


def validate(tree):
    scp,mm,common,larb = (tree[k] for k in (SCP,MM,COMMON,LARB))
    j.require(scp['compatible']==b'mediatek,scpsys\0' and mm['compatible']==b'mediatek,mmsys_config\0syscon\0'
              and scp['#clock-cells']==mm['#clock-cells']==cells(1),'provider type')
    s,m = scp['phandle'],mm['phandle']
    j.require(s!=m and all(len(x)==4 and x not in (cells(0),cells(0xffffffff)) for x in (s,m)),'provider identity')
    j.require(scp['reg']==b''.join(map(region,(0x10001000,0x10006000,0x1020e000,0x10000000,0x14019000)))
              and mm['reg']==region(0x14000000),'DIS resources')
    j.require(common['reg']==scp['reg'][-16:] and common['mmsys_config']==m and
              common['compatible']==b'mediatek,smi_common\0' and larb['reg']==region(0x14017000) and
              larb['compatible']==b'mediatek,smi_larb0\0mediatek,smi_larb\0','SMI resources')
    for node,ident,gate,name in ((common,8,1,b'mm-common'),(larb,0,2,b'mm-larb0')):
        j.require(node['mediatek,smi-id']==cells(ident) and node['clocks']==s+cells(3)+m+cells(gate)
                  and node['clock-names']==b'scp-dis\0'+name+b'\0','SMI clock binding')
    for key,props in PROPS.items():
        names = tree[key]['names']
        j.require(set(props)<=names and not names.intersection({'power-domains','status','xiaomi,mm-retained-by-firmware'}),
                  'not the stock graph')
    j.require(not common['names'].intersection({'iommus','phandle','linux,phandle'}) and
              not larb['names'].intersection({'iommus','mediatek,smi','mediatek,larb-id'}),'SMI ownership')
    return 'stock DIS selector 3; COMMON 1 + LARB0 2; SCP[4] aliases COMMON 0x14019000; no retention declaration'


def inspect(adb,serial):
    j.require(j.target(serial),'wrong target')
    state = usb_path.sample(serial)
    j.require(state[0]=='stock','stock required')
    stock.health(adb,serial,state[1])
    def read(node,prop=None):
        j.require(node in PROPS and (prop is None or prop in PROPS[node]) and usb_path.sample(serial)==state,'binding')
        cmd = ['cat',ROOT+node+'/'+prop] if prop else ['ls','-1',ROOT+node+'/']
        r = subprocess.run([str(adb),'-s',serial,'exec-out',*cmd],stdin=subprocess.DEVNULL,
                           capture_output=True,timeout=8)
        j.require(r.returncode==0 and not r.stderr and 0<len(r.stdout)<1024 and usb_path.sample(serial)==state,'DT response')
        return r.stdout
    tree = {}
    for key,props in PROPS.items():
        names = set(read(key).decode('ascii').splitlines())
        tree[key] = dict(names=names,**{p:read(key,p) for p in props})
    print(validate(tree))


if __name__=='__main__':
    if len(sys.argv)!=3:
        raise SystemExit('mm_dt ADB_EXE SERIAL')
    inspect(Path(sys.argv[1]).resolve(strict=True),sys.argv[2])
