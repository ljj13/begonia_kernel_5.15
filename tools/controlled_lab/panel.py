"""Compare stock driver cache, live LK tag and a previously verified E7.2 report.

No identity export or injection. Not a 5.15 DSI read or a write authorization.
"""
import json
from pathlib import Path
import re
import subprocess
import sys

from . import delivery, journal as j, stock, usb_path

CACHE = '/proc/tp_lockdown_info'
TAG = '/sys/firmware/devicetree/base/chosen/atag,videolfb'
ROOT = Path(__file__).resolve().parents[2]


def packet(cache, tag, report):
    profile = json.loads(delivery.PROFILES.read_bytes())['touch']
    delivery.validate(report,'touch',profile)
    entry, = [e for e in report['ramdisk']['entries'] if e['path'].startswith('/lib/firmware/') and e['type']=='regular']
    j.require(entry['path']=='/lib/firmware/novatek_nt36672a_g7_fw01.bin' and entry['bytes']==118784, 'firmware profile')
    j.require(re.fullmatch(rb'0x[0-9a-f]{2}(,0x[0-9a-f]{2}){7}\n',cache) and len(tag)==56, 'malformed stock evidence')
    return bytes(int(x,16) for x in cache.strip().split(b','))+tag+bytes.fromhex(j.token(entry['sha256']))


def inspect(adb,serial,report):
    mode,port = usb_path.sample(serial)
    j.require(mode=='stock' and j.target(serial),'stock required')
    stock.health(adb,serial,port)
    def read(node):
        j.require(node in (CACHE,TAG) and usb_path.sample(serial)==(mode,port),'stock path')
        r = subprocess.run([str(adb),'-s',serial,'exec-out','cat',node],capture_output=True,
                           stdin=subprocess.DEVNULL,timeout=8)
        j.require(r.returncode==0 and not r.stderr and usb_path.sample(serial)==(mode,port),'stock evidence')
        return r.stdout
    data = packet(read(CACHE),read(TAG),report)
    subprocess.run(['wsl.exe','-e','python3','-B','tools/p353_panel/stock_match.py'],
                   input=data,cwd=ROOT,timeout=25,check=True)


if __name__=='__main__':
    if len(sys.argv)!=4:
        raise SystemExit('panel ADB_EXE SERIAL TOUCH_VERIFY_JSON')
    inspect(Path(sys.argv[1]).resolve(strict=True),sys.argv[2],json.loads(Path(sys.argv[3]).read_bytes()))
