"""Windows E5 station. Run the isolated recovery copy separately. No auto-flash on USB attach."""
import argparse
import os
import sys
import time
from contextlib import ExitStack
from pathlib import Path

from . import gate, ledger, model, toolkit
from .common import (now_utc, parse_utc, read_json, require,
                     require_sha, sha256_file, write_json_new)
from .process_identity import default_probe, inspect_actor, verify_actor
from .windows_fastboot import WindowsFastbootAdapter

SAFE, STOCK = tuple(ledger.FROZEN)
SIZES = {SAFE: 16533504, STOCK: 67108864}


def check_pack(root, recovery, pin, serial):
    digest = STOCK if recovery else SAFE
    grant = read_json(root / 'grant.json')
    manifest = root / 'tools.json'
    image = root / 'boot.img'
    require(sha256_file(image) == (digest, SIZES[digest]), 'field_image', 'not frozen')
    if recovery:
        tk = toolkit.verify_recovery_toolkit_file(manifest)
        model.verify_recovery_authorization(grant, expected_sha256=pin,
                                            toolkit_sha256=tk['manifest_sha256'], now=now_utc())
        require(grant['stock'] == {'sha256': STOCK, 'bytes': SIZES[STOCK]}, 'stock_identity', '')
        files = tk['components']
        require(Path(files['watcher']['path']) == Path(__file__).resolve() and
                Path(files['runtime']['path']) == Path(sys.executable).resolve(), 'recovery_actor', '')
    else:
        tk = toolkit.verify_toolkit_file(manifest)
        model.verify_authorization(grant, expected_sha256=pin, now=now_utc())
        profile, _ = model.verify_profile_file(root / 'profile.json')
        model.verify_authorized_candidate(grant, profile, tk, now=now_utc())
        model.verify_candidate(profile, boot_path=image, vmlinux_path=root / 'vmlinux', expected_sha256=SAFE)
    require(serial == grant['target']['serial'], 'field_target', '')
    return grant, tk


def verify_heartbeat(root, session, recovery_pin):
    beat = read_json(root / 'heartbeat.json')
    require(beat['drill'] is False and read_json(root / 'owner.json') ==
            dict(actor=beat['actor'], session=session, pin=recovery_pin), 'watcher_identity', '')
    rec, tk = check_external_recovery(root, recovery_pin)
    require((parse_utc(rec['expires_utc']) - parse_utc(now_utc())).total_seconds() > 3600,
            'recovery_window', '')
    tick = last_tick(root, beat['challenge'])
    require(beat['session'] == session and beat['pin'] == recovery_pin and
            0 <= time.monotonic() - tick < 7, 'watcher_stale', '')
    verify_actor(beat['actor'], probe=default_probe(), expected_role='recovery-watcher',
                 expected_nonce=session, expected_image=tk['components']['runtime']['path'],
                 nonce_in_command_line=True, require_alive=True)
    require(' watch ' in beat['actor']['command_line'] and recovery_pin in beat['actor']['command_line'],
            'watcher_command', '')
    require(not (root / 'stop.json').exists(), 'watcher_stop', '')
    require(not (root / 'restore.json').exists(), 'premature_restore', '')
    require(not (ledger.directory('recovery') / 'frozen-E5.intent').exists(), 'recovery_spent', '')


def check_external_recovery(root, pin):
    tk = toolkit.verify_recovery_toolkit_file(root / 'tools.json')
    grant = read_json(root / 'grant.json')
    model.verify_recovery_authorization(grant, expected_sha256=pin,
                                        toolkit_sha256=tk['manifest_sha256'], now=now_utc())
    require(sha256_file(root / 'boot.img') == (STOCK, SIZES[STOCK]) and
            grant['stock'] == dict(sha256=STOCK, bytes=SIZES[STOCK]), 'wrong_stock', '')
    return grant, tk


def last_tick(root, challenge):
    # Immutable identity plus append-only heartbeat. Never rename over open Windows readers.
    with (root / 'ticks.log').open('rb') as stream:
        stream.seek(max(0, os.fstat(stream.fileno()).st_size - 512))
        lines = stream.read(512).split(b'\n')
    require(len(lines) >= 2, 'watcher_starting', '')
    token, tick = lines[-2].decode('ascii').split(' ')
    require(token == challenge, 'watcher_challenge', '')
    return float(tick)


def wait_for_operator(root, actor, nonce, pin, expires, drill=False):
    # No process exit, disconnect or pre-existing FASTBOOT can authorize restoration.
    # The operator explicitly attests a *new* physical FASTBOOT entry after dispatch.
    for name in ('restore.json', 'heartbeat.json', 'stop.json'):
        require(not (root / name).exists(), 'stale_control', name)
    token = os.urandom(32).hex()
    write_json_new(root / 'owner.json', dict(actor=actor, session=nonce, pin=pin))
    with (root / 'ticks.log').open('xb', buffering=0) as stream:
        write_json_new(root / 'heartbeat.json', dict(actor=actor, session=nonce, pin=pin, challenge=token, drill=drill))
        while parse_utc(now_utc()) < parse_utc(expires):
            stream.write(f'{token} {time.monotonic()}\n'.encode('ascii'))
            if (root / 'stop.json').exists():
                return False
            if (root / 'restore.json').exists():
                require(not drill, 'drill_no_write', '')
                prior = read_json(ledger.directory('experiment') / 'frozen-E5.intent')
                require(prior['session'] == nonce and prior['boot'] == SAFE, 'no_experiment_intent', '')
                require(read_json(root / 'restore.json') == dict(session=nonce, challenge=token, pin=pin,
                        confirmation='NEW_PHYSICAL_FASTBOOT_AFTER_E5'), 'restore_interlock', '')
                return True
            time.sleep(1)
    return False


def run(a):
    root = a.pack.resolve(strict=True)
    recovery = a.action in ('watch', 'drill')
    require_sha(a.session_nonce, 'field_session')
    actor = inspect_actor(default_probe(), os.getpid(), role='recovery-watcher' if recovery else 'e5-runner',
                          session_nonce=a.session_nonce)
    grant, tk = check_pack(root, recovery, a.pin, a.serial)
    digest = STOCK if recovery else SAFE
    with ExitStack() as stack:
        if recovery:
            for p in [root / 'boot.img', root / 'grant.json', root / 'tools.json',
                      *(Path(c['path']) for c in tk['components'].values())]:
                stack.callback(gate._WindowsReadHandle(p).close)
            check_pack(root, True, a.pin, a.serial)
        adapter = stack.enter_context(WindowsFastbootAdapter(serial=a.serial, toolkit_path=root / 'tools.json',
                   toolkit_sha256=tk['manifest_sha256'], boot_sha256=digest, recovery=recovery))
        if a.action == 'inspect':
            return
        if a.action == 'preflight':
            adapter.preflight(a.serial)
            return
        kwargs = {}
        def unexpired():
            require(parse_utc(now_utc()) < parse_utc(grant['expires_utc']), 'expired_before_intent', '')
        adapter.before_intent = unexpired
        if recovery:
            if not wait_for_operator(root, actor, a.session_nonce, a.pin, grant['expires_utc'], a.action == 'drill'):
                return
            dispatch = gate.run_recovery_gate
            kwargs['stock_path'] = root / 'boot.img'
        else:
            require(a.confirm == 'PRESENT_AND_ALL_ELEVEN_CHECKS_PASS', 'bedside_confirmation', '')
            require_sha(a.recovery_pin, 'recovery_grant')
            verify_heartbeat(a.recovery, a.session_nonce, a.recovery_pin)
            require(not read_json(a.recovery / 'heartbeat.json')['drill'], 'watcher_drill', '')
            dispatch = gate.run_experiment_gate
            kwargs.update(boot_path=root / 'boot.img', profile_path=root / 'profile.json', vmlinux_path=root / 'vmlinux')
            def final_check():
                unexpired()
                require(read_json(a.recovery / 'grant.json')['target'] == grant['target'], 'watcher_serial', '')
                verify_heartbeat(a.recovery, a.session_nonce, a.recovery_pin)
                require(not read_json(a.recovery / 'heartbeat.json')['drill'], 'watcher_drill', '')
                require(0 <= (parse_utc(now_utc()) - parse_utc(a.confirmed_utc)).total_seconds() <= 180,
                        'bedside_expired', '')
            adapter.before_intent = final_check
        result = dispatch(gate_dir=root / 'gate', authorization=grant, auth_sha256=a.pin,
                          toolkit_path=root / 'tools.json', adapter=adapter, actor=actor,
                          actor_probe=default_probe(), session_nonce=a.session_nonce, now=now_utc(), timeout_s=90,
                          **kwargs)
        write_json_new(root / 'result.json', result)
        require(result['status'] == 'success', 'stop_no_retry', result['status'])
        reboot = adapter.reboot(a.serial)
        write_json_new(root / 'reboot.json', vars(reboot))
        require(reboot.status == 'success', 'reboot_unknown', '')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument('action', choices=['inspect', 'preflight', 'drill', 'watch', 'experiment'])
    parser.add_argument('--pack', type=Path, required=True)
    for option in ('serial', 'pin', 'session-nonce'):
        parser.add_argument('--' + option, required=True)
    parser.add_argument('--recovery', type=Path)
    for option in ('recovery-pin', 'confirm', 'confirmed-utc'):
        parser.add_argument('--' + option)
    run(parser.parse_args())
