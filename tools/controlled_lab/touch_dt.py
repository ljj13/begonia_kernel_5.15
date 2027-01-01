"""Read only the stock Novatek configuration, never touch the SPI controller."""
from pathlib import Path
import struct
import subprocess
import sys
from . import journal as j, stock, usb_path

BASE = '/sys/firmware/devicetree/base/ts_novatek/'
PIN = '/sys/firmware/devicetree/base/pinctrl/'
STATES = ('ts_int_active','ts_reset_active','ts_int_suspend','ts_reset_suspend')
LINKS = ('pinctrl-0','pinctrl-1','pinctrl-names')
PIN_FILES = ('compatible','phandle','#gpio-cells',*(s+'/phandle' for s in STATES),
             *(s+'/pins_cmd_dat/pinmux' for s in STATES))
CFG = ('novatek,cfg_0','novatek,cfg_1')
GPIO = ('novatek,reset-gpio','novatek,irq-gpio')

def cell(n):
    return struct.pack('>I',n)

EXPECTED = {'compatible':b'novatek,NVT-ts-spi\0','status':b'ok\0',
            'novatek,config-array-size':cell(2),'spi-max-frequency':cell(5000000),
            'novatek,swrst-n8-addr':cell(0x3f0fe),'novatek,spi-rd-fast-addr':cell(0x3f310)}
for i,(vendor,maker) in enumerate(((0x53,0x42),(0x46,0x36))):
    prefix = CFG[i]+'/novatek,'
    EXPECTED[prefix+'tp-vendor'] = cell(vendor)
    EXPECTED[prefix+'display-maker'] = cell(maker)
    EXPECTED[prefix+'fw-name'] = f'novatek_nt36672a_g7_fw0{i+1}.bin\0'.encode('ascii')


def validate(names, values):
    j.require(set(n for n in names if n.startswith('novatek,cfg_')) == set(CFG) and
              not {'novatek,fw-name','novatek,fw-cfg-index'}.intersection(names),'override or missing config')
    for name,expected in EXPECTED.items():
        j.require(values.get(name)==expected,'stock DT mismatch: '+name)
    reset,irq = (values.get(n,b'') for n in GPIO)
    j.require(len(reset)==len(irq)==12 and reset[:4]==irq[:4] and reset[:4] not in (cell(0),cell(0xffffffff))
              and reset[4:]==cell(2)+cell(0) and irq[4:]==cell(1)+cell(0x2001),'GPIO tuples')


def validate_links(ts,pins):
    parent = pins['phandle']
    ids = [pins[s+'/phandle'] for s in STATES]
    j.require(pins['compatible']==b'mediatek,mt6785-pinctrl\0' and pins['#gpio-cells']==cell(2)
              and len(set([parent,*ids]))==5 and all(len(v)==4 and v not in (cell(0),cell(0xffffffff))
              for v in (parent,*ids)), 'pinctrl identity')
    j.require(all(ts[key][:4]==parent for key in GPIO) and
              ts['pinctrl-names']==b'pmx_ts_active\0pmx_ts_suspend\0' and
              ts['pinctrl-0']==b''.join(ids[:2]) and ts['pinctrl-1']==b''.join(ids[2:]),'pinctrl links')
    for i,state in enumerate(STATES):
        j.require(pins[state+'/pins_cmd_dat/pinmux']==cell(0x100 if i%2==0 else 0x200),'mux '+state)


def inspect(adb,serial):
    j.require(j.target(serial),'wrong device')
    state = usb_path.sample(serial)
    j.require(state[0]=='stock','stock only')
    stock.health(adb,serial,state[1])
    def read(name,base=BASE):
        allowed = {BASE:(*EXPECTED,*GPIO,*LINKS,''), PIN:PIN_FILES}
        j.require(name in allowed[base] and usb_path.sample(serial)==state,'path or identity')
        cmd = ['cat',base+name] if name else ['ls','-1',BASE]
        r = subprocess.run([str(adb),'-s',serial,'exec-out',*cmd],capture_output=True,
                           stdin=subprocess.DEVNULL,timeout=8)
        j.require(r.returncode==0 and not r.stderr and len(r.stdout)<1024 and
                  usb_path.sample(serial)==state,'DT response')
        return r.stdout
    names = read('').decode('ascii').splitlines()
    ts = {name:read(name) for name in (*EXPECTED,*GPIO,*LINKS)}
    validate(names,ts)
    validate_links(ts,{name:read(name,PIN) for name in PIN_FILES})
    print('stock: CSOT fw01 + Tianma fw02, 5MHz, GPIO2 reset / GPIO1 IRQ, active+suspend mux; no DSI or SPI transaction')


if __name__=='__main__':
    if len(sys.argv)!=3:
        raise SystemExit('touch_dt ADB_EXE SERIAL')
    inspect(Path(sys.argv[1]).resolve(strict=True),sys.argv[2])
