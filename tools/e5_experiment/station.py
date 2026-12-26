"""Build new absolute-path local E5 packs. Never starts Fastboot or issues a write."""
import argparse
import os
import secrets
import shutil
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import model, toolkit
from .common import canonical_sha256, format_utc, read_json, require, sha256_file, write_json_new
from .field import SAFE, STOCK, SIZES


def prepare(out, serial, tools, delivery, stock, node):
    require(os.name == 'nt' and sys.version_info >= (3, 13), 'windows_runtime', '')
    out.mkdir(mode=0o700)
    src = Path(__file__).resolve().parent
    exp, rec = out / 'experiment', out / 'recovery'
    platform = ['fastboot.exe', 'AdbWinApi.dll', 'AdbWinUsbApi.dll']
    for root in (rec, exp):
        root.mkdir(mode=0o700)
        for file in platform:
            shutil.copyfile(tools / file, root / file)
    safe = delivery / 'boot/safe'
    for root, image, digest in ((rec, stock, STOCK), (exp, safe / 'pack_20261226_223553/boot_EXPERIMENTAL_OFFLINE_ONLY.img', SAFE)):
        shutil.copyfile(image, root / 'boot.img')
        require(sha256_file(root / 'boot.img') == (digest, SIZES[digest]), 'frozen_image', '')
    # Recovery uses its own program files and platform tools, never the experiment tree.
    pkg = rec / src.name
    pkg.mkdir()
    for module in ('__init__', 'common', 'field', 'gate', 'ledger', 'model', 'process_identity', 'toolkit', 'windows_fastboot', 'standby'):
        shutil.copyfile(src / (module + '.py'), pkg / (module + '.py'))
    python = Path(sys.executable).resolve()
    runtime = python.parent
    libs = [runtime / f'python{sys.version_info.major}{sys.version_info.minor}.dll',
            runtime / 'DLLs/_ctypes.pyd', runtime / 'DLLs/_hashlib.pyd', runtime / 'DLLs/_winapi.pyd']
    deps = [rec / name for name in platform[1:]] + sorted(p for p in pkg.iterdir() if p.name != 'field.py')
    deps.extend(p for p in libs if p.is_file())
    rt = toolkit.build_recovery_toolkit(watcher=pkg / 'field.py', runtime=python,
                                        fastboot=rec / platform[0], dependencies=deps)
    write_json_new(rec / 'tools.json', rt)
    now = datetime.now(timezone.utc)
    stamp = format_utc(now)
    def grant(hours):
        return dict(serial=serial, authorization_nonce=secrets.token_hex(32), issued_utc=stamp,
                    expires_utc=format_utc(now + timedelta(hours=hours)))
    rg = model.build_recovery_authorization(stock_path=rec / 'boot.img', toolkit_manifest_path=rec / 'tools.json', **grant(12))
    write_json_new(rec / 'grant.json', rg)
    col, web = src.parent / 'usb_diag_collector', src.parent / 'usb_diag_web'
    support = [col / name for name in ('p329_detail.py', 'p330_periodic.py', 'p331_boundary.py')]
    support.extend([web / 'diagnostics.py', *(exp / name for name in platform[1:])])
    support.extend(src / p.name for p in pkg.iterdir())
    et = toolkit.build_toolkit(created_utc=stamp, collector=col / 'usb_diag_collector.py', dashboard=web / 'server.py',
         capture_runner=web / 'capture_runner.mjs', support=support, binaries={'fastboot': exp / platform[0], 'node': node})
    write_json_new(exp / 'tools.json', et)
    shutil.copyfile(delivery / 'dist/safe/vmlinux', exp / 'vmlinux')
    report = safe / 'verify_safe.json'
    profile = model.build_profile(profile_id='v30.4-combined-safe', boot=exp / 'boot.img', vmlinux=exp / 'vmlinux',
              vmlinux_declared=None, verification_report=report, created_utc=stamp, cmdline=read_json(report)['boot_header']['cmdline'])
    write_json_new(exp / 'profile.json', profile)
    eg = model.build_authorization(profile_path=exp / 'profile.json', toolkit_manifest_path=exp / 'tools.json', **grant(4))
    write_json_new(exp / 'grant.json', eg)
    write_json_new(out / 'pins.json', dict(session=secrets.token_hex(32), recovery=canonical_sha256(rg), experiment=canonical_sha256(eg)))


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--serial', required=True)
    for name in ('out', 'tools', 'delivery', 'stock', 'node'):
        ap.add_argument('--' + name, required=True, type=lambda p: Path(p).resolve())
    prepare(**vars(ap.parse_args()))
