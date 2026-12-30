set -eu
umask 077
: "${LAB:?fresh absolute QEMU lab path}" "${DEBS:?ARM64 package directory}" "${BUILD:?static service directory}" "${BUSYBOX:?ARM64 static BusyBox}"
mkdir -m 700 "$LAB";mkdir "$LAB/root"
aarch64-linux-gnu-gcc -static -Os -ffunction-sections -Wl,--gc-sections "$(dirname "$0")/qemu-detail.c" -o "$LAB/root/qemu-detail"
aarch64-linux-gnu-gcc -Wall -Wextra -Werror -static -Os "$(dirname "$0")/qemu-input.c" -o "$LAB/root/qemu-input"
python3 - "$(dirname "$0")/qemu-packages.json" "$DEBS" "$LAB/root" <<'PY'
import sys,json,subprocess,hashlib,pathlib
for name,(url,h) in json.load(open(sys.argv[1])).items():
 p=pathlib.Path(sys.argv[2])/(name+'.deb')
 if not p.exists():subprocess.run(['curl','-fsSL','https://deb.debian.org/debian/'+url,'-o',p],check=True)
 if hashlib.sha256(p.read_bytes()).hexdigest()!=h:raise SystemExit(name)
 subprocess.run(['dpkg-deb','-x',p,sys.argv[3]],check=True)
PY
cd "$LAB/root"
mkdir -p dev proc sys config tmp etc root/.android bin
cp "$BUSYBOX" bin/busybox;cp "$BUILD"/{adbd,diag-service} bin/
ln -sf busybox bin/sh
export QEMU_LD_PREFIX=$PWD
qemu-aarch64-static -E LD_LIBRARY_PATH=$PWD/usr/lib/aarch64-linux-gnu/android:$PWD/lib/aarch64-linux-gnu:$PWD/usr/lib/aarch64-linux-gnu usr/bin/adb version
umask 077
if [ ! -e root/.android/adbkey ];then qemu-aarch64-static -E LD_LIBRARY_PATH=$PWD/usr/lib/aarch64-linux-gnu/android:$PWD/lib/aarch64-linux-gnu:$PWD/usr/lib/aarch64-linux-gnu usr/bin/adb keygen root/.android/adbkey;fi
cut -d' ' -f1 root/.android/adbkey.pub | base64 -d >etc/diag-host.adbpub
wc -c etc/diag-host.adbpub
