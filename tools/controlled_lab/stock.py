"""Target-bound stock health and boot-only readback, no mutation endpoints."""
from pathlib import Path
import subprocess
from . import journal as j, usb_path

KERNEL = '4.14.356-openela-rc1-Suzakukernel-V2'
HEALTH = ('getprop ro.serialno; getprop ro.boot.serialno; getprop ro.product.device; uname -r; '
          'getprop sys.boot_completed; getprop ro.boot.verifiedbootstate')
BOOT = '/dev/block/by-name/boot'
READBACK = f"su -c 'blockdev --getsize64 {BOOT} && sha256sum {BOOT}'"


def _read(adb, serial, port, request):
    j.require(j.target(serial) and request in (HEALTH, READBACK), 'invalid read')
    path = Path(adb)
    j.require(path.is_absolute() and path.name.lower() == 'adb.exe', 'explicit platform tools')
    expected = ('stock', j.token(port))
    j.require(usb_path.sample(serial) == expected, 'stock port')
    result = subprocess.run([str(path), '-s', serial, 'shell', request], stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=40 if request == READBACK else 8)
    j.require(result.returncode == 0 and not result.stderr and len(result.stdout) < 512 and
              usb_path.sample(serial) == expected, 'readback response')
    return result.stdout.decode('ascii').replace('\r\n','\n')


def health(adb, serial, port):
    data = _read(adb, serial, port, HEALTH)
    j.require(data == f'{serial}\n{serial}\nbegonia\n{KERNEL}\n1\ngreen\n',
              'stock system identity')
    return data.splitlines()[2:]


def full(adb, serial, port):
    facts = health(adb, serial, port)
    data = _read(adb, serial, port, READBACK)
    j.require(data == f'{j.SIZE}\n{j.STOCK}  {BOOT}\n', 'full boot mismatch')
    return (*facts, int(data.splitlines()[0]), data.splitlines()[1].split()[0])


def finish(db, session, adb, serial, port):
    row = db.execute('SELECT phase,serial FROM runs WHERE session=?', (j.token(session),)).fetchone()
    j.require(row == ('recovery_written',j.TARGET), 'not awaiting stock readback')
    j.close_verified(db, session, serial, *full(adb, serial, port))
