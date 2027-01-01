set -eu
umask 077
base=$(cd "$(dirname "$0")" && pwd)
: "${LAB:?private QEMU lab path}" "${IMAGE:?QEMU-only Image}"
cd "$LAB/root"
test -f etc/diag-host.adbpub && test -f root/.android/adbkey || exit 1
case "$1" in normal|deadline|bootloader|foreign|no-rtc) ;; *) exit 2;; esac
for mode in normal deadline bootloader foreign no-rtc; do test ! -e "$mode"; done
touch "$1";trap 'rm -f "$LAB/root/$1"' EXIT
cp "$PID1" bin/diag-pid1
cp "$base/qemu-restart-init.sh" init
chmod 755 init
python3 - <<'PY'
import os,subprocess
names=[]
for top,dirs,files in os.walk('.'):
 dirs.sort();files.sort()
 for n in dirs+files:names.append(os.path.join(top,n))
with open('../initrd','wb') as f:subprocess.run(['cpio','-o','-H','newc','--owner=0:0','--null'],input=('\0'.join(names)+'\0').encode(),stdout=f,check=True)
PY
cd ..
Q=$HOME/qemu-local/root
export LD_LIBRARY_PATH=$Q/usr/lib/x86_64-linux-gnu
log=$LAB/$1.log
timeout -k 5 120 "$Q/usr/bin/qemu-system-aarch64" -machine virt -cpu cortex-a57 -smp 2 -m 2048 -nic none -nographic -monitor none -no-reboot -kernel "$IMAGE" -initrd initrd -append 'console=ttyAMA0 rdinit=/init panic=-1 loglevel=8 usbdiag.proto=3 usbdiag.timeout=45 usbdiag.action=bootloader' > "$log" 2>&1
case "$1" in
 no-rtc)
  grep -q 'C128_REQUEST_WITHOUT_RTC' "$log"
  grep -q 'FASTBOOT_PREFLIGHT denied' "$log"
  grep -q 'C128_STILL_ONLINE' "$log"
  ! grep -Eq '(ADB_PID1_REQUEST|POWER_ACTION begin) action=bootloader' "$log" || exit 1
  grep -q 'ADB_PID1_REQUEST action=reboot' "$log"
  grep -q 'POWER_ACTION begin action=reboot' "$log"
  grep -q 'Restarting system[[:space:]]*$' "$log"
  exit 0;;
 foreign) grep -q 'C95_CLIENT_REJECTED' "$log"; grep -q 'unauthorized' "$log"; ! grep -q 'ADB_PID1_REQUEST' "$log" || exit 1;;
 normal) grep -q 'ADB_PID1_REQUEST action=reboot' "$log";;
 deadline) grep -q 'C95_CLIENT_IDLE' "$log"; ! grep -q 'ADB_PID1_REQUEST' "$log" || exit 1;;
 bootloader) grep -q 'ADB_PID1_REQUEST action=bootloader' "$log";;
esac
if [ "$1" = normal ];then grep -q 'POWER_ACTION begin action=reboot' "$log";else grep -q 'POWER_ACTION begin action=bootloader' "$log";fi
if [ "$1" = normal ];then grep -q 'Restarting system\r\?$' "$log" || grep -q 'Restarting system[[:space:]]*$' "$log";else grep -q "Restarting system with command 'bootloader'" "$log";fi
