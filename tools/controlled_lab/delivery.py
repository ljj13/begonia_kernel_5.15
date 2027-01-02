"""Stage one new verified offline build. No device access, no credentials."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import tempfile

from .journal import require, token, STOCK, SIZE

PROFILES = Path(__file__).resolve().parents[2] / 'scripts/c140_profiles.json'
NAME = 'boot_EXPERIMENTAL_OFFLINE_ONLY.img'


RELEASES = {'c149':'touch', 'c151':'touch', 'c153':'display', 'c159':'touch',
            'c161':'fast', 'c163':'fast', 'c166':'fast', 'c167':'fast', 'c169':'fast', 'c170':'fast',
            'c172':'fast', 'c174':'fast', 'c175':'fast', 'c176':'fast', 'c177':'fast', 'c178':'fast', 'c179':'fast', 'c180':'fast', 'c181':'fast', 'c182':'fast',
            'dis171':'fast'}


def release_tag(mode, **flags):
    require(flags.keys() <= RELEASES.keys() and all(type(v) is bool for v in flags.values()),
            'invalid release flags')
    selected = [tag for tag, enabled in flags.items() if enabled]
    require(len(selected) <= 1, 'conflicting releases')
    if not selected:
        return 'c140'
    require(mode == RELEASES[selected[0]], 'release mode mismatch')
    return selected[0]


def pinned(mode, **flags):
    tag = release_tag(mode, **flags)
    return json.loads(PROFILES.with_name(tag + '_profiles.json').read_bytes())[mode]


def validate(report, mode, profile, **flags):
    tag = release_tag(mode, **flags)
    require(report['schema'] == 'begonia-diagnostic-image-verify/1' and
            report['profile'] == 'combined' and report['verdict'] == 'DIAGNOSTIC_IMAGE_VERIFY_PASS' and
            report['validation_profile']['ramdisk_validation_skipped'] is False, 'not verified')
    checks = report['checks']
    names = {r['name'] for r in checks}
    require(report['failed'] == 0 and report['passed'] == report['checks_total'] == len(checks)
            and all(r['result'] == 'PASS' for r in checks), 'partial report')
    required = {'c140_stock','c140_board','c140_bin/adbd','c140_bin/diag-service',
                'adb_host_pinned','adb_reboot_pair','cmdline_fast_lab_only','adb_profile'}
    pair = {f'{tag}_{mode}_kernel','c140_init' if tag == 'c140' else 'c148_direct_init'}
    require(required <= names and {s for s in names if s.endswith(('_kernel','_init'))} == pair,
            'wrong build')
    firmware = {'c140_touch_firmware_profile','e72_csot_raw_identity','e72_csot_version'}
    require(names & firmware == (firmware if mode == 'touch' else set()), 'firmware isolation')
    stock = report['sources']['stock']
    require((stock['sha256'],stock['bytes']) == (STOCK,SIZE) and report['kernel']['decompressed_sha256']
            == report['kernel']['raw_artifact_sha256'] == profile['Image'], 'stock or kernel')
    image = report['image']
    require(0 < image['bytes'] < SIZE and token(image['sha256']) != STOCK, 'invalid candidate')
    return image


def stage(mode, build, packed, dest, **flags):
    profile = pinned(mode, **flags)
    report = (packed / 'verify.json').read_bytes()
    image = validate(json.loads(report), mode, profile, **flags)
    cfg = (build / 'dist/.config').read_bytes()
    require(hashlib.sha256(cfg).hexdigest() == profile['config'], 'config drift')
    src, = (packed / 'image').glob('pack_*/' + NAME)
    require(src.as_posix().endswith('/' + '/'.join(image['path'].split('/')[-3:])), 'unexpected pack')
    dest.mkdir(exist_ok=True)
    final = dest / mode
    require(not final.exists(), 'already staged; do not replace')
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        out = Path(tmp) / mode
        out.mkdir()
        h = hashlib.sha256()
        with src.open('rb') as inp, (out / NAME).open('xb') as f:
            while data := inp.read(1024**2):
                require(f.tell() + len(data) <= image['bytes'], 'oversize')
                f.write(data)
                h.update(data)
            require(f.tell() == image['bytes'] and h.hexdigest() == image['sha256'], 'candidate drift')
        (out / 'verify.json').write_bytes(report)
        (out / '.config').write_bytes(cfg)
        for path in (build / 'build.info', packed / 'verify.log'):
            shutil.copyfile(path, out / path.name)
        out.rename(final)
    print(mode, image['bytes'], image['sha256'], 'offline')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('mode', choices=['fast','touch','power','display'])
    release = ap.add_mutually_exclusive_group()
    for tag in RELEASES:
        release.add_argument('--'+tag, action='store_true')
    for name in ('build','packed','dest'):
        ap.add_argument(name, type=Path)
    stage(**vars(ap.parse_args()))
