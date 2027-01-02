#!/usr/bin/env python3
"""Offline only. Consume a pinned integrated build and a reusable composite ramdisk."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess as sp
import sys

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'
TREE = 'af931df012d2f27bf7c2944d19cc63a045c60540'
PATCHES = 'b1fb8ce624d01cba4df450cb82fa1261071e55545365793f6f58783e8f5399ca'
TREE149 = 'e71e513ef12123118d18b51f3bc0d310d80fb4bd'
PATCHES149 = '894742333568f5651423c429c7d1c07d3c8807a8caffa847c745d373140a255e'
BUILDS = {
    'c140': (TREE, PATCHES),
    'c149': (TREE149, PATCHES149),
    'c151': ('ee9019db57471e0fe4188d359eb29525c2fcacf7',
             'a4aebb3cb0705b381a5fecab736b70edeefe12432ba2be97280e935fe63986ae'),
    'c153': ('5d97f9082c0c3f68fcf5f42cc13240524d241005',
             'a203999effbd585e555940e14937412f5aedb88cfe6804604f61a675f94e0088'),
    'c159': ('738c64f046666b52d38dcb9a47a050e76f326018',
             'd936c94677fc0a54b6a00c81e27d7636a91e377ad9cbdec7fedd201751a294dd'),
    'c161': ('24d978e5f32c95ee767580464d189901cff8491c',
             '3682be0aa6e0a80b1c66e0373444689a9ebec7f82bb41173e2436529e7ff7075'),
    'c163': ('2a89921a7ef04f781733ccb7d4bc3b227f28b41f',
             '616f85dde9cf4393da211456881e8a01da121c1790e41b89924e42e440da3b4f'),
    'c166': ('4fdf35ee9e2e44cce2b74cf183bb42c7f06e5c9c',
             '95ee3e10fd1db0733ea577e409cd351aed863f4574a3330e270aa7ff1b789935'),
    'c167': ('4773510c19d49906fc72efcd78c34733de95fc4d',
             '79ffd0baff9142c6c6fa01da619fb0e990339ac6971f88e0cc49135b500cc95d'),
    'c169': ('86eb28fdda18aa2703afe85a85e0c27d60746395',
             'd973480193ad861b2f4e366a019dde0df6c6b9706549b2ac9c1854b24ecc52d6'),
    # C170 reuses the same pinned build; only the parameter spelling changes.
    'c170': ('86eb28fdda18aa2703afe85a85e0c27d60746395',
             'd973480193ad861b2f4e366a019dde0df6c6b9706549b2ac9c1854b24ecc52d6'),
    'c172': ('87519de953aa85f171982f3eb447dddba836a422',
             '3242e4eb7ebc23810f4f20c95829ec29924c2d390c34d8edf05a319b565bcde6'),
    'c174': ('86cef2a1f66d11f03cf4ded4f21b524a0579f7b2',
             '169e266447490db60ad5e0e5f722e97c443c8159fd76bc826ec0e70a6b23dcd9'),
    'c175': ('f353bb8bf0870583a867107255988f3ae7b2b253',
             '5cf9a278cf8a5b39fb298adec8816935845aff4a58cc717b3b2a5a4b68da5a32'),
    'c176': ('1b83481a73500b439388fc809782d188ee58893f',
             '5e7ec30835bda70bef11a6316c047f6fb9f0014d32ce5ffeabcf61d9904ce371'),
    'c177': ('4c060f1adec5db642b3a3fdbd2abfb76bc6cde98',
             'c962d1e3c68b00105cb3d2b9f4da96341b940039c05d650849af7dcca8700bbc'),
    'c178': ('8506bf4c067de06c7981c4132bac8d5b74bf50c4',
             '1a1889719d95aa23bd3377de97aec49bfc89a694ffb180d744ade04698260048'),
    'c179': ('8506bf4c067de06c7981c4132bac8d5b74bf50c4',
             '1a1889719d95aa23bd3377de97aec49bfc89a694ffb180d744ade04698260048'),
    'c180': ('8506bf4c067de06c7981c4132bac8d5b74bf50c4',
             '1a1889719d95aa23bd3377de97aec49bfc89a694ffb180d744ade04698260048'),
    'c181': ('e30a68232679e74c94c9fd3a6e1bac1af9e8f051',
             '01b5d7dd03826cf87b54f8ac61e56c9b8249c36b0caa619c9d5a3a3eea960f0d'),
    'c182': ('9308fff2cbf9573ac373cdc04747e4070036f1b5',
             'a8b0d638fd62f176f0f412af0a1c2ab67c9061e21dbd2209af534a7dd61749cc'),
}
TARGET = {'fast':'p394_fast', 'touch':'p350_e72', 'power':'p351_fg', 'display':'p342_pq'}
COMMON = 'BEGONIA_FASTBOOT_LAB RTC_DRV_MT6397 MFD_MT6397 BEGONIA_DT_COMPAT BEGONIA_USB_DT_COMPAT USB_CONFIGFS_ACM USB_CONFIGFS_F_FS LTO_CLANG_THIN'
REQUIRED = {
    'fast':'BEGONIA_TOUCH_ID_ONLY',
    'touch':'BEGONIA_NVT_SPLIT BEGONIA_E72_PANEL BEGONIA_CSOT_LOCKDOWN FW_LOADER INPUT_EVDEV TOUCHSCREEN_NOVATEK_NVT_TS DRM_MEDIATEK_MT6785_PQ_LAB',
    'power':'BEGONIA_FG_ACTIVE BEGONIA_E8_LAB BEGONIA_E81_CALIBRATED BEGONIA_TOUCH_HW_ISOLATION BEGONIA_MT6360_OF_ONLY BEGONIA_MT6360_VBUS',
    'display':'DRM_MEDIATEK_MT6785_PQ_LAB',
}
EXCLUSIVE = {'BEGONIA_TOUCH_ID_ONLY','BEGONIA_E72_PANEL','BEGONIA_E81_CALIBRATED','DRM_MEDIATEK_MT6785_PQ_LAB'}
CMD = ('ignore_loglevel loglevel=8 clk_ignore_unused cpuidle.off=1 begonia.diag_level=2 '
       'printk.devkmsg=on rdinit=/init usbdiag.timeout=1800 usbdiag.interval=5 '
       'usbdiag.fulllog=60 usbdiag.action=bootloader usbdiag.host_timeout=900 usbdiag.proto=3')


def check_config(mode, data, release='c140'):
    cfg = set(data.decode().splitlines())
    required = set((COMMON + ' ' + REQUIRED[mode]).split())
    exclusive = EXCLUSIVE | {'BEGONIA_DIS_SAMPLE'}
    if release in ('c161', 'c163', 'c166', 'c167', 'c169', 'c170', 'c172', 'c174', 'c175', 'c176', 'c177', 'c178', 'c179', 'c180', 'c181', 'c182'):
        if mode != 'fast':
            raise ValueError(f'{release} requires fast')
        required.update(('BEGONIA_DIS_SAMPLE','BEGONIA_BOOT_STATE','PROC_FS','OF_ADDRESS'))
        if release in ('c166', 'c167', 'c169', 'c170', 'c172', 'c174', 'c175', 'c176', 'c177', 'c178', 'c179', 'c180', 'c181', 'c182'):
            required.add('COMMON_CLK_MT6785')
        if release in ('c169', 'c170', 'c172', 'c174', 'c175', 'c176', 'c177', 'c178', 'c179', 'c180', 'c181', 'c182'):
            required.update(('PM_GENERIC_DOMAINS_OF', 'BEGONIA_DIS_INHERIT_PIN'))
        if release in ('c176', 'c177', 'c178', 'c179', 'c180', 'c181', 'c182'):
            required.add('BEGONIA_MM_SMI_GATE')
        exclusive.update(('BEGONIA_DISPLAY_DT_NATIVE','BEGONIA_FG_ACTIVE'))
    if mode in ('touch', 'display'):
        required.update(('COMMON_CLK_MT6785','MTK_SMI','BEGONIA_DISPLAY_DT_NATIVE',
                         'BEGONIA_DSI_PANEL_STRICT','BEGONIA_CSOT_LOCKDOWN'))
    for option in sorted(required | exclusive):
        key = 'CONFIG_' + option + '='
        values = {line[len(key):] for line in cfg if line.startswith(key)}
        if values != ({'y'} if option in required else set()):
            raise ValueError(f'{mode}: unexpected {option} {values}')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('mode', choices=TARGET)
    release = ap.add_mutually_exclusive_group()
    for tag in sorted(BUILDS.keys() - {'c140'}):
        release.add_argument('--'+tag, dest='release', action='store_const', const=tag)
    ap.set_defaults(release='c140')
    variant = ap.add_mutually_exclusive_group()
    variant.add_argument('--c141-timeout', action='store_true')
    variant.add_argument('--c148-direct', action='store_true')
    for name in ('stock', 'integrated', 'binaries', 'public', 'composite', 'out'):
        ap.add_argument(name, type=Path)
    a = ap.parse_args()
    expected_mode = {'c153':'display', 'c161':'fast', 'c163':'fast', 'c166':'fast', 'c167':'fast', 'c169':'fast', 'c170':'fast', 'c172':'fast', 'c174':'fast', 'c175':'fast', 'c176':'fast', 'c177':'fast', 'c178':'fast', 'c179':'fast', 'c180':'fast', 'c181':'fast', 'c182':'fast'}.get(a.release, 'touch')
    if a.release != 'c140' and (a.mode != expected_mode or not a.c148_direct):
        ap.error(f'{a.release} requires {expected_mode} and --c148-direct')
    os.umask(0o077)
    base, rd, mode = a.integrated, a.composite, a.mode
    d = base / 'dist'
    tree, series = BUILDS[a.release]
    info = f'profile={mode}\ntarget=//common:kernel_aarch64_begonia_{TARGET[mode]}_dist\ntree={tree}\nlto=thin\n'
    if (base / 'build.info').read_bytes() != info.encode():
        raise ValueError('wrong target or source tree')
    patches = (base / 'patches.sha256').read_bytes()
    if hashlib.sha256(patches).hexdigest() != series:
        raise ValueError('wrong patch series')
    py = [sys.executable, '-B']
    # Only the complete pinned historical series may be a prefix of today's tree.
    current = sp.check_output([*py, SCRIPTS / 'patch_manifest.py'])
    if not current.startswith(patches):
        raise ValueError('local patch series mismatch')
    cfg = (d / '.config').read_bytes()
    check_config(mode, cfg, a.release)
    profiles = a.release + '_profiles.json'
    pins = json.loads((SCRIPTS / profiles).read_bytes())[mode]
    if hashlib.sha256(cfg).hexdigest() != pins['config']:
        raise ValueError('config mismatch')
    identity = json.loads((rd / 'identity.json').read_bytes())
    if identity['mode'] != 'composite' or identity['challenge_first'] is not True:
        raise ValueError('expected challenge-first composite')
    a.out.mkdir()
    ramdisk = rd / 'initramfs.cpio.gz'
    # Built-in module params carry KBUILD_MODNAME as prefix (C169 proved the
    # unprefixed token stays unclaimed). Keep C169's historical spelling.
    append = {'c169': CMD + ' dis_pin=1',
              'c170': CMD + ' mt6785_dis_controller.dis_pin=1',
              'c172': CMD + ' mt6785_dis_controller.dis_pin=1 mt6785_dis_controller.mm_hold=1',
              'c174': CMD + ' mt6785_dis_controller.dis_pin=1 mt6785_dis_controller.mm_hold=1 mt6785_dis_controller.mm_bus=1',
              'c175': CMD + ' mt6785_dis_controller.dis_pin=1 mt6785_dis_controller.mm_hold=1 mt6785_dis_controller.mm_bus=1',
              'c176': CMD + ' mt6785_dis_controller.dis_pin=1 mt6785_dis_controller.mm_hold=1 mt6785_dis_controller.mm_bus=1 mt6785_dis_controller.mm_clk=1',
              'c177': CMD + ' mt6785_dis_controller.dis_pin=1 mt6785_dis_controller.mm_hold=1 mt6785_dis_controller.mm_bus=1 mt6785_dis_controller.mm_clk=1',
              'c178': CMD + ' mt6785_dis_controller.dis_pin=1 mt6785_dis_controller.mm_hold=1 mt6785_dis_controller.mm_bus=1 mt6785_dis_controller.mm_clk=1',
              'c179': CMD + ' mt6785_dis_controller.mm_power=1',
              'c180': CMD + ' mt6785_dis_controller.mm_bus=1 mt6785_dis_controller.mm_power=1',
              'c181': CMD + ' mt6785_dis_controller.mm_power=1',
              'c182': CMD + ' mt6785_dis_controller.mm_power=1'}.get(a.release, CMD)
    shared = ['--stock', a.stock, '--dtb', d / 'mt6785-begonia.dtb', '--append-cmdline', append]
    with (a.out / 'pack.log').open('x') as log:
        sp.run([*py, SCRIPTS / 'pack_boot_offline.py', '--pack', *shared, '--kernel', d / 'Image.gz',
                '--ramdisk', ramdisk, '--out', a.out / 'image', '--mtk-image-gz-dtb'], stdout=log, check=True)
    image, = (a.out / 'image').glob('pack_*/boot_EXPERIMENTAL_OFFLINE_ONLY.img')
    flags = ['--e72-csot'] if mode == 'touch' else []
    if a.c141_timeout:
        flags.append('--c141-timeout')
    if a.c148_direct:
        flags.append('--c148-direct')
    if a.release != 'c140':
        flags.append('--'+a.release)
    with (a.out / 'verify.log').open('x') as log:
        sp.run([*py, SCRIPTS / 'verify_diag_boot_image.py', *shared, '--image', image,
                '--kernel-gz', d / 'Image.gz', '--kernel-image', d / 'Image', '--initramfs', ramdisk,
                '--expected-ramdisk-sha256', identity['sha256'], '--adb-mode', 'composite',
                '--adb-bin-dir', a.binaries, '--adb-public-key', a.public, '--init', rd / 'init',
                '--profile', 'combined', '--fast-lab', '--challenge-first', '--c140', mode, *flags,
                '--json', a.out / 'verify.json'], stdout=log, check=True)
    print('verified offline only:', image)


if __name__ == '__main__':
    main()
