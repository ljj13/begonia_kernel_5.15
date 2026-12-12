#!/bin/bash
# ci_config_check.sh — sanity checks on the Begonia GKI defconfig without running kconfig.
#
# usage: bash scripts/ci_config_check.sh <kernel-tree>
set -eu
K=${1:?kernel tree path}
CFG="$K/arch/arm64/configs/begonia_gki_defconfig"
[ -f "$CFG" ] || { echo "FAIL: defconfig missing"; exit 1; }

rc=0
echo "defconfig lines: $(wc -l < "$CFG")"

echo "--- malformed lines ---"
if grep -nE '^[^#].*[[:space:]]+$' "$CFG"; then echo "FAIL: trailing spaces"; rc=1; else echo "ok: none"; fi
if grep -nE '^(CONFIG_=|CONFIG_[A-Z0-9_]+=$)' "$CFG"; then echo "FAIL: empty symbol"; rc=1; else echo "ok: none"; fi

echo "--- duplicate opposite settings ---"
python3 - "$CFG" <<'PY'
import sys, re, collections
p = sys.argv[1]
on, off = collections.defaultdict(list), collections.defaultdict(list)
for i, line in enumerate(open(p, encoding='utf-8'), 1):
    line = line.strip()
    m = re.match(r'^(CONFIG_[A-Za-z0-9_]+)=', line)
    if m: on[m.group(1)].append(i); continue
    m = re.match(r'^# (CONFIG_[A-Za-z0-9_]+) is not set', line)
    if m: off[m.group(1)].append(i)
bad = 0
for k in sorted(set(on) & set(off)):
    print(f'FAIL: {k} both set (line {on[k]}) and unset (line {off[k]})'); bad = 1
dups = [k for k, v in on.items() if len(v) > 1]
for k in dups:
    print(f'WARN: {k} assigned {len(v)} times at {on[k]}')
sys.exit(bad)
PY
[ $? -eq 0 ] || rc=1

echo "--- required hardware symbols present ---"
for sym in \
  CONFIG_ARCH_MEDIATEK CONFIG_COMMON_CLK_MT6785 CONFIG_PINCTRL_MT6785 \
  CONFIG_MTK_PMIC_WRAP CONFIG_MFD_MT6397 CONFIG_REGULATOR_MT6359 \
  CONFIG_MMC_MTK CONFIG_SCSI_UFSHCD CONFIG_SCSI_UFS_MEDIATEK \
  CONFIG_PHY_MTK_UFS CONFIG_SERIAL_8250_MT6577 CONFIG_MTK_IOMMU ; do
  if grep -q "^${sym}=y" "$CFG"; then
    echo "  ok: $sym"
  elif grep -q "^# ${sym} is not set" "$CFG"; then
    echo "FAIL: $sym explicitly disabled"; rc=1
  else
    echo "WARN: $sym not mentioned"
  fi
done

[ "$rc" -eq 0 ] && echo "CONFIG_CHECK: PASS" || echo "CONFIG_CHECK: FAILED"
exit "$rc"
