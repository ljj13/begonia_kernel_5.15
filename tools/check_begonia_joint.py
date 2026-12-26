"""Verify joint build-only components in the actual linked ELF and its embedded config."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess


CONFIG = '''DRM_MEDIATEK MTK_IOMMU MTK_CMDQ MTK_SMI BEGONIA_ION_COMPAT
BEGONIA_CSOT_LOCKDOWN TOUCHSCREEN_NOVATEK_NVT_TS MTK_BEGONIA_CPU_RATE
BEGONIA_MT6359_IIO_DIAG BEGONIA_ANDROID_OBS'''.split()
SYMBOLS = '''mtk_drm_probe mtk_iommu_probe cmdq_probe mtk_dsi_probe
begonia_ion_ioctl_import begonia_ion_ioctl_heap_query begonia_panel_get_lockdown
mt6785_csot_read_lockdown little_cur_khz_show big_cur_khz_show adc_pair_show'''.split()
OBS_CONFIG = 'BEGONIA_RTC_MARKER_OBSERVER MTK_BEGONIA_PSCI_GUARD BEGONIA_SMB1351_ID'.split()
OBS_SYMBOLS = '''aobs_trace_rename aobs_trace_fork begonia_idle_enter tick_broadcast_hw_ready
begonia_rtc_observe secondary_id_show secondary_status_show'''.split()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('vmlinux', type=Path)
    p.add_argument('--extract-ikconfig', type=Path, required=True)
    p.add_argument('--observe', action='store_true')
    p.add_argument('--nm', default='nm')
    args = p.parse_args()
    config = subprocess.check_output([args.extract_ikconfig.resolve(), args.vmlinux])
    lines = set(config.decode().splitlines())
    elf = subprocess.check_output([args.nm, '--defined-only', args.vmlinux], text=True)
    names = {row[2] for line in elf.splitlines() if len(row := line.split()) == 3 and row[1] in ('T', 't')}
    checks = {'CONFIG_' + k: f'CONFIG_{k}=y' in lines for k in CONFIG + (OBS_CONFIG if args.observe else [])}
    checks.update({k: k in names for k in SYMBOLS + (OBS_SYMBOLS if args.observe else [])})
    with args.vmlinux.open('rb') as f:
        digest = hashlib.file_digest(f, 'sha256').hexdigest()
    print(json.dumps({'vmlinux': digest, 'embedded_config': hashlib.sha256(config).hexdigest(),
                      'checks': checks, 'linked_only': True, 'passed': all(checks.values())}, indent=2))
    return int(not all(checks.values()))


if __name__ == '__main__':
    raise SystemExit(main())
