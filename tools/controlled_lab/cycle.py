"""One fresh pinned attempt. No resume, retry or standalone restore."""
import argparse
from contextlib import closing
from pathlib import Path
import subprocess
import tempfile
import time

from . import diagnostic, dispatch, journal as j, station, stock, usb_path, witness


def phase(db, session):
    return db.execute('SELECT phase FROM runs WHERE session=? AND serial=?',
                      (j.token(session), j.TARGET)).fetchone()[0]


def wait_for(proc, seconds, ready):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        j.require(proc.poll() is None, 'watcher stopped; inspect private log')
        if ready():
            return
        time.sleep(0.2)
    raise TimeoutError('station deadline; never repeat a pending action')


def transition(serial, port):
    mode, location = usb_path.sample(serial)
    j.require((mode, location) == ('absent', None) or
              (location == port and mode in ('stock', 'fastboot', 'pending_fastboot', 'pending_stock')),
              'unexpected bootloader transition')
    return mode == 'fastboot'


def attempt(db, root, docs, serial, candidate, original, execute):
    exp = docs['experiment']
    session, port = root.name, exp['port']
    watcher = None
    try:
        with tempfile.TemporaryDirectory(dir=root) as tmp, closing(dispatch.PinnedImage(
                candidate, Path(tmp)/'pin', exp['image'], exp['size'])) as image:
            watcher = station.launch(root, serial, session, port, stock_path=original)
            wait_for(watcher, 30, (root/'beat.json').exists)
            first = witness.check(root, session, port, watcher.pid, 'armed')
            with station.context(root, 'experiment', serial, exp['toolkit']):
                stock.health(root/'recovery/adb.exe', serial, port)
                time.sleep(0.5)
                last = witness.check(root, session, port, watcher.pid, 'armed', first['seq'])
                j.require(first['actor'] == last['actor'] and first['challenge'] != last['challenge'],
                          'watcher identity changed')
                dispatch.verify(db, exp, 'experiment', serial, 'bound', 240)
                dispatch.verify(db, docs['recovery'], 'recovery', serial, 'bound', 3600)
                print('armed: both images pinned, fresh watcher, stock verified', flush=True)
                if not execute:
                    return
                j.require(usb_path.sample(serial) == ('stock', port), 'stock departed')
                with db:
                    db.execute('BEGIN IMMEDIATE')
                    dispatch.verify(db, exp, 'experiment', serial, 'bound', 240)
                    db.execute('INSERT INTO events VALUES(?,?,?,?)',
                               (session, 'entry_intent', time.time_ns(), dispatch.pin(exp)))
                r = subprocess.run([str(root/'recovery/adb.exe'), '-s', serial, 'reboot', 'bootloader'],
                                   stdin=subprocess.DEVNULL, capture_output=True, timeout=15)
                j.require(r.returncode == 0 and not r.stderr, 'stock reboot uncertain')
            wait_for(watcher, 100, lambda: transition(serial, port))
            time.sleep(1)
            dispatch.dispatch(db, exp, serial, 'experiment', root/'experiment/tools.json',
                              image, root, watcher.pid)
        print('experiment written; waiting for diagnostic USB', flush=True)
        wait_for(watcher, 180, lambda: phase(db, session) == 'diagnostic_online')
        dis = exp['mode'] in diagnostic.DIS_PROTOCOL
        print('diagnostic online; authenticated ADB', 'DIS' if dis else '+ ACM', flush=True)
        ack = diagnostic.collect(db, docs['recovery'], serial, root, watcher.pid, with_acm=not dis)
        print('return request acknowledgement:', ack, flush=True)
        j.require(watcher.wait(timeout=2550) == 0 and phase(db, session) == 'closed',
                  'restoration not verified')
        print('closed: full stock readback and health verified')
        if dis:
            from ..p358_smi.dis_sample import (bus_observation, classify, clk_observation,
                compare_captures, hold_observation, pin_observation, pll_observation,
                power_observation, smi_observation)
            captures = [p.read_bytes() if p.is_file() else b''
                        for p in (root/'capture/begonia_boot_state.out',root/'capture/later-boot-state.out')]
            verdict = compare_captures(*captures, version=diagnostic.DIS_PROTOCOL[exp['mode']])
            print('DIS observations:', [classify(data) for data in captures], verdict, flush=True)
            if exp['mode'] in ('dis166', 'dis167', 'dis169', 'dis170', 'dis171', 'dis172', 'dis173', 'dis174', 'dis175', 'dis176', 'dis177'):
                pll = [pll_observation(data) for data in captures]
                print('PLL observations:', pll, flush=True)
                if pll[0] != pll[1] or not pll[0].startswith('consistent '):
                    return 2
            if exp['mode'] in ('dis169', 'dis170', 'dis171', 'dis172', 'dis173', 'dis174', 'dis175', 'dis176', 'dis177'):
                pin = [pin_observation(data) for data in captures]
                print('PIN observations:', pin, flush=True)
                if pin[0] != pin[1] or not pin[0].startswith('pinned '):
                    return 2
            if exp['mode'] in ('dis172', 'dis173', 'dis174', 'dis175', 'dis176', 'dis177'):
                hold = [hold_observation(data) for data in captures]
                print('MM HOLD observations:', hold, flush=True)
                if hold[0] != hold[1] or not hold[0].startswith('held '):
                    return 2
            if exp['mode'] in ('dis174', 'dis175', 'dis176', 'dis177'):
                bus = [bus_observation(data) for data in captures]
                print('MM BUS observations:', bus, flush=True)
                if bus[0] != bus[1] or not bus[0].startswith(('issued-no-clear-ack ', 'issued-ack-cleared ')):
                    return 2
            if exp['mode'] in ('dis176', 'dis177'):
                clk = [clk_observation(data) for data in captures]
                print('MM CLK observations:', clk, flush=True)
                if clk[0] != clk[1] or not clk[0].startswith('on '):
                    return 2
            if exp['mode'] == 'dis177':
                smi = [smi_observation(data) for data in captures]
                print('MM SMI observations:', smi, flush=True)
                if smi[0] != smi[1] or not smi[0].startswith('verified '):
                    return 2
            if exp['mode'] in ('dis181', 'dis182'):
                power = [power_observation(data) for data in captures]
                print('MM POWER observations:', power, flush=True)
                if power[0] != power[1] or not power[0].startswith('isolated '):
                    return 2
            return 0 if ack and verdict == 'stable' else 2
        # A closed journal says nothing about transport quality. Check only
        # after restoration; a degraded run is never a reason to retry a write.
        outcomes = sorted(p.name for p in (root/'capture').glob('acm.*') if p.name != 'acm.log')
        if not ack or outcomes != ['acm.ok']:
            print('degraded diagnostics:', outcomes, 'return ACK:', ack, flush=True)
            return 2
        return 0
    finally:
        state = phase(db, session)
        if state == 'bound':
            j.cancel_before_write(db, session, dispatch.pin({'session':session,'stop':'pre-write'}))
            if watcher is not None:
                j.require(watcher.wait(timeout=15) == 0, 'inspect cancelled watcher')
        # Never terminate the independent watcher or clear an outstanding intent.
        print('journal:', phase(db, session), flush=True)


def main():
    p = argparse.ArgumentParser()
    actions = {'rehearse':'fast', 'run-c139':'fast', 'rehearse-c161':'dis161',
               'run-c161':'dis161', 'rehearse-c163':'dis163', 'run-c163':'dis163',
               'rehearse-c166':'dis166', 'run-c166':'dis166',
               'rehearse-c167':'dis167', 'run-c167':'dis167',
               'rehearse-c169':'dis169', 'run-c169':'dis169',
               'rehearse-c170':'dis170', 'run-c170':'dis170',
               'rehearse-c171':'dis171', 'run-c171':'dis171',
               'rehearse-c172':'dis172', 'run-c172':'dis172',
               'rehearse-c173':'dis173', 'run-c173':'dis173',
               'rehearse-c174':'dis174', 'run-c174':'dis174',
               'rehearse-c175':'dis175', 'run-c175':'dis175',
               'rehearse-c176':'dis176', 'run-c176':'dis176',
               'rehearse-c177':'dis177', 'run-c177':'dis177',
               'rehearse-c178':'dis178', 'run-c178':'dis178',
               'rehearse-c179':'dis179', 'run-c179':'dis179',
               'rehearse-c180':'dis180', 'run-c180':'dis180',
               'rehearse-c181':'dis181', 'run-c181':'dis181',
               'rehearse-c182':'dis182', 'run-c182':'dis182'}
    p.add_argument('action', choices=actions)
    p.add_argument('serial')
    for name in ('parent', 'platform', 'node', 'candidate', 'original'):
        p.add_argument(name, type=lambda value: Path(value).resolve(strict=True))
    a = p.parse_args()
    j.require(j.target(a.serial) and a.parent.is_dir(), 'target or private parent')
    with closing(j.machine_db()) as db:
        mode = actions[a.action]
        root, docs = station.prepare(db, a.parent, a.serial, mode, a.platform, a.node)
        return attempt(db, root, docs, a.serial, a.candidate, a.original, a.action.startswith('run-'))


if __name__ == '__main__':
    raise SystemExit(main())
