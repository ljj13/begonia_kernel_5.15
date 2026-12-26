"""Local recovery pack supervisor. No automatic physical-transition inference."""
import argparse
import os
from pathlib import Path
import subprocess
import sys
from .common import read_json, require, write_json_new
from .field import check_external_recovery, verify_heartbeat


def main():
    ap = argparse.ArgumentParser(allow_abbrev=False)
    ap.add_argument('command', choices=['watch', 'drill', 'request-stock'])
    ap.add_argument('--pack', required=True, type=Path)
    ap.add_argument('--session-nonce', required=True)
    ap.add_argument('--pin', required=True)
    ap.add_argument('--serial', required=True)
    ap.add_argument('--confirm')
    a = ap.parse_args()
    root = a.pack.resolve(strict=True)
    grant, tk = check_external_recovery(root, a.pin)
    require(grant['target']['serial'] == a.serial, 'wrong_target', '')
    if a.command == 'request-stock':
        require(a.confirm == 'NEW_PHYSICAL_FASTBOOT_AFTER_E5', 'physical_confirmation', '')
        verify_heartbeat(root, a.session_nonce, a.pin)
        beat = read_json(root / 'heartbeat.json')
        write_json_new(root / 'restore.json', dict(session=a.session_nonce, pin=a.pin,
                       challenge=beat['challenge'], confirmation=a.confirm))
        return
    require(os.name == 'nt' and Path(tk['components']['runtime']['path']) == Path(sys.executable).resolve(),
            'watch_runtime', '')
    bootstrap = ('import runpy,sys;sys.path.insert(0,sys.argv.pop(1));'
                 'runpy.run_module("e5_experiment.field",run_name="__main__")')
    flags = subprocess.CREATE_BREAKAWAY_FROM_JOB | subprocess.CREATE_NEW_PROCESS_GROUP | 8
    with (root / 'watcher.log').open('xb') as log:
        child = subprocess.Popen([sys.executable, '-I', '-S', '-B', '-c', bootstrap, str(root), a.command,
            '--pack', str(root), '--session-nonce', a.session_nonce, '--pin', a.pin, '--serial', a.serial],
            creationflags=flags, cwd=root, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            close_fds=True)
        print('spawned', child.pid, 'verify heartbeat before proceeding')


if __name__ == '__main__':
    main()
