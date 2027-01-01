set -eu
umask 077
base=$(cd "$(dirname "$0")" && pwd)
: "${LAB:?private QEMU lab path}" "${IMAGE:?QEMU-only Image}"
cd "$LAB/root"
test -f etc/diag-host.adbpub && test -f root/.android/adbkey || exit 1
case "$1" in positive) test ! -e negative;; negative) touch negative;trap 'rm -f "$LAB/root/negative"' EXIT;; *) exit 2;; esac
cp "$base/qemu-init.sh" init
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
timeout -k 5 80 "$Q/usr/bin/qemu-system-aarch64" -machine virt -cpu cortex-a57 -smp 2 -m 2048 -nic none -nographic -monitor none -no-reboot -kernel "$IMAGE" -initrd initrd -append 'console=ttyAMA0 rdinit=/init panic=-1' > "$log" 2>&1
if [ "$1" = negative ]; then
 grep -q '^error: device unauthorized' "$log" && grep -q '^C91_FOREIGN_DENIED' "$log" || exit 1
else
 grep -q '^C91_COMPOSITE_PASS' "$log" && grep -q '^C91_USB_PASS' "$log" && grep -q '^C93_SYNTHETIC_EVDEV_PASS' "$log" || exit 1
   grep -q '^C112_SELECTOR_PASS' "$log" || exit 1
   grep -q '^C127_PROCESS_PASS' "$log" || exit 1
   grep -q '^C129_REPORTS_PASS' "$log" || exit 1
  test -x "$LAB/root/qemu-detail"
  python3 -B "$base/qemu-dual.py" "$log"
   python3 -B "$base/test_mt.py" "$log"
   python3 -B "$base/test_view.py" "$log"
fi
