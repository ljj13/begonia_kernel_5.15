"""Independent USB witness. Drill cannot authorize or perform a write."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time

from ..e5_experiment import process_identity as identity
from . import journal as j, usb_path


def publish(root, session, port, actor, stage, seq):
    data = dict(session=session, port=port, actor=actor, stage=stage, seq=seq,
                monotonic=time.monotonic_ns(), challenge=secrets.token_hex(32))
    path = root / 'beat.tmp'
    with path.open('x', encoding='ascii') as f:
        json.dump(data, f)
    # A Windows reader can briefly deny FILE_SHARE_DELETE during read_bytes.
    # Retry publication only, never an experiment or a recovery command.
    for attempt in range(6):
        try:
            os.replace(path, root / 'beat.json')
            break
        except PermissionError as exc:
            if getattr(exc, 'winerror', None) not in (5, 32, 33) or attempt == 5:
                raise
            time.sleep(0.01)


def check(root, session, port, pid, stage, previous=-1):
    beat = json.loads((root / 'beat.json').read_bytes())
    j.require((beat['session'],beat['port'],beat['actor']['pid'],beat['stage']) ==
              (session,port,pid,stage) and beat['seq'] > previous, 'heartbeat binding')
    j.token(beat['challenge'])
    identity.verify_actor(beat['actor'], probe=identity.default_probe(), expected_role='recovery-watcher',
                          expected_nonce=session, expected_image=str(Path(sys.executable).resolve()),
                          nonce_in_command_line=True, require_alive=True)
    j.require(0 <= time.monotonic_ns() - beat['monotonic'] < 7_000_000_000, 'heartbeat stale')
    return beat


def observe(db, session, serial, port, root, actor):
    # Called in the watcher only after successful experiment flash, before or after reboot.
    row = db.execute('SELECT phase,serial FROM runs WHERE session=?', (j.token(session),)).fetchone()
    j.require(row == ('experiment_written', j.TARGET) and j.target(serial), 'no confirmed experiment')
    observer = usb_path.Return(port, time.monotonic_ns())
    digest = hashlib.sha256((session + port).encode())
    seq = 0
    previous = None
    while True:
        mode, location = usb_path.sample(serial)
        now = time.monotonic_ns()
        phase = observer.feed(now, mode, location)
        digest.update(f'{now}:{mode}:{phase}\n'.encode())
        if phase != previous or seq % 5 == 0:
            publish(root, session, port, actor, phase, seq)
        if phase == 'online' and previous == 'appearing':
            j.record(db, session, 'diagnostic_online', digest.hexdigest())
        if phase == 'candidate':
            # Only evidence: separate live FASTBOOT preflight required to commit returned.
            return digest.hexdigest()
        previous = phase
        seq += 1
        time.sleep(0.2)


def _child(serial, session, port, directory):
    root = Path(directory)
    actor = identity.inspect_actor(identity.default_probe(), os.getpid(), role='recovery-watcher',
                                   session_nonce=j.token(session))
    for seq in range(40):
        j.require(usb_path.sample(serial) == ('stock', j.token(port)), 'stock port changed')
        publish(root, session, port, actor, 'drill-only', seq)
        if (root / 'done').exists():
            return
        time.sleep(0.25)
    raise TimeoutError('drill not acknowledged')


def drill(serial):
    mode, port = usb_path.sample(serial)
    j.require(mode == 'stock', 'requires stock parent')
    session = secrets.token_hex(32)
    bootstrap = ('import runpy,sys;sys.path.insert(0,sys.argv.pop(1));'
                 'runpy.run_module("tools.controlled_lab.witness",run_name="__main__")')
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        cmd = [sys.executable, '-I', '-S', '-B', '-c', bootstrap, str(Path(__file__).resolve().parents[2]),
               'child-drill', serial, session, port, directory]
        flags = subprocess.CREATE_BREAKAWAY_FROM_JOB | subprocess.CREATE_NEW_PROCESS_GROUP | 8
        with subprocess.Popen(cmd, cwd=root, stdin=subprocess.DEVNULL, creationflags=flags) as p:
            try:
                deadline = time.monotonic() + 12
                while not (root / 'beat.json').exists():
                    j.require(p.poll() is None and time.monotonic() < deadline, 'drill failed')
                    time.sleep(0.05)
                first = check(root, session, port, p.pid, 'drill-only')
                time.sleep(0.35)
                last = check(root, session, port, p.pid, 'drill-only', first['seq'])
                j.require(first['challenge'] != last['challenge'], 'stale challenge')
            finally:
                (root / 'done').touch(exist_ok=False)
            j.require(p.wait(timeout=5) == 0, 'drill child exit')
    print('PASS: independent drill-only watcher, live identity, two stock heartbeats; no grant or write')


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == 'drill':
        drill(sys.argv[2])
    elif len(sys.argv) == 6 and sys.argv[1] == 'child-drill':
        _child(*sys.argv[2:])
    else:
        raise SystemExit('usage: python -m tools.controlled_lab.witness drill SERIAL')
