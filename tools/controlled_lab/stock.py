"""Target-bound stock health and boot-only readback, no mutation endpoints."""
from pathlib import Path
import subprocess
import time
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
    kind = 'boot' if request == READBACK else 'health'
    # Never log command text, device identifiers or shell output.
    j.require(usb_path.sample(serial) == expected, f'{kind}: port changed after read')
    j.require(result.returncode == 0 and not result.stderr and len(result.stdout) < 512,
              f'{kind}: rc={result.returncode} stdout_bytes={len(result.stdout)} '
              f'stderr_bytes={len(result.stderr)}')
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


def await_stock(db, session, adb, serial, port):
    """Wait only for enumeration and Android readiness; never retry readback."""
    j.require(j.target(serial) and j.token(port) and db.execute(
        'SELECT phase,serial FROM runs WHERE session=?',(j.token(session),)).fetchone()
        == ('recovery_written',j.TARGET), 'recovery not committed')
    deadline = time.monotonic() + 300
    departed = False
    gone_budget = 2
    while time.monotonic() < deadline:
        try:
            mode, location = usb_path.sample(serial)
        except usb_path.NodeGone:
            # Only during post-write enumeration. Discard the entire sample;
            # never retry an ADB operation, readback or identity failure.
            if not gone_budget:
                raise
            gone_budget -= 1
            time.sleep(1)
            continue
        j.require((mode == 'absent' and location is None) or
                  (location == port and (mode in ('stock','pending_stock') or
                   (mode == 'fastboot' and not departed))), 'unexpected stock transition')
        departed |= mode != 'fastboot'
        if mode == 'stock':
            r = subprocess.run([str(adb),'-s',serial,'get-state'],capture_output=True,
                               stdin=subprocess.DEVNULL,timeout=5)
            if r.returncode == 0 and not r.stderr and r.stdout.strip() == b'device':
                data = _read(adb,serial,port,HEALTH)
                if data == f'{serial}\n{serial}\nbegonia\n{KERNEL}\n1\ngreen\n':
                    # Separate the first boot-complete edge from the second
                    # identity/port check in full(). No retry of the hash.
                    time.sleep(5)
                    if time.monotonic() >= deadline:
                        break
                    return finish(db,session,adb,serial,port)
                # Early adbd can precede Android completion. A transient orange
                # is never proof of recovery and cannot authorize readback.
                prefix = f'{serial}\n{serial}\nbegonia\n{KERNEL}\n'
                j.require(data.startswith(prefix), 'unexpected boot identity: device/kernel')
                fields = data[len(prefix):].split('\n')
                j.require(len(fields) == 3 and fields[-1] == '', 'unexpected boot identity: shape')
                done, state, _ = fields
                j.require(done in ('','0') and state in ('green','orange'),
                          'unexpected boot identity: completion=' +
                          (done if done in ('0','1') else 'other') + ' verification=' +
                          (state if state in ('green','orange') else 'other'))
        time.sleep(1)
    raise TimeoutError('stock not verified; leave journal open')
