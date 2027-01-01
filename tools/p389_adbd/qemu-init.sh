#!/bin/sh
# QEMU ONLY. This ramdisk hosts both ends of the dummy USB link.
export PATH=/bin:/usr/bin HOME=/root
/bin/busybox --install -s /bin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
mount -t tmpfs -o size=32m tmpfs /tmp
mkdir -m 700 /tmp/diag
mount -t configfs configfs /config
ip link set lo up
trap 'echo C91_EXIT; poweroff -f' EXIT
set -ex
[ -d /sys/class/udc/dummy_udc.0 ]
mkdir /config/usb_gadget/test
cd /config/usb_gadget/test
echo 0x18d1 > idVendor
echo 0x4ee7 > idProduct
mkdir strings/0x409 configs/c.1
echo C91VIRTUAL >strings/0x409/serialnumber
echo QEMU >strings/0x409/manufacturer
echo Begonia >strings/0x409/product
mkdir functions/ffs.adb
mkdir -p /dev/usb-ffs/adb
mount -t functionfs adb /dev/usb-ffs/adb
/bin/adbd &
for i in $(seq 1 50);do [ ! -e /dev/usb-ffs/adb/ep2 ] || break;sleep 0.1;done
ls /dev/usb-ffs/adb
ln -s functions/ffs.adb configs/c.1/
mkdir functions/acm.usb0
ln -s functions/acm.usb0 configs/c.1/
echo dummy_udc.0 >UDC
sleep 2
ls /dev/tty*ACM* /dev/ttyGS*
export LD_LIBRARY_PATH=/usr/lib/aarch64-linux-gnu/android:/lib/aarch64-linux-gnu:/usr/lib/aarch64-linux-gnu
if [ -e /negative ]; then
    mkdir /tmp/foreign
    export HOME=/tmp/foreign
    mv /root/.android /tmp/authorized
    adb devices -l
    sleep 3
    if timeout 8 adb -s C91VIRTUAL shell uname -a >/tmp/rejected; then exit 1; fi
    [ ! -s /tmp/rejected ]
    echo C91_FOREIGN_DENIED
    exit 0
fi
adb devices -l
sleep 3
adb devices -l
timeout 15 adb -s C91VIRTUAL shell uname -a > /tmp/uname
cat /tmp/uname
grep -q aarch64 /tmp/uname
timeout 15 adb -s C91VIRTUAL shell ps >/tmp/ps
grep -q '^1 0 ' /tmp/ps
grep -q ' adbd$' /tmp/ps
grep -q '^END rows=' /tmp/ps
timeout 10 adb -s C91VIRTUAL shell 'ps -ef' | grep -q 'denied or unavailable'
timeout 10 adb -s C91VIRTUAL shell cat /proc/1/environ | grep -q 'denied or unavailable'
echo C127_PROCESS_PASS
stty raw -echo </dev/ttyACM0
stty raw -echo </dev/ttyGS0
dd if=/dev/urandom of=/tmp/source bs=1024 count=128
timeout 25 head -c 131072 </dev/ttyACM0 >/tmp/acm &
reader=$!
cat /tmp/source >/dev/ttyGS0 &
writer=$!
adb -s C91VIRTUAL push /tmp/source /tmp/diag/random
adb -s C91VIRTUAL pull /tmp/diag/random /tmp/returned
wait "$writer"
wait "$reader"
cmp /tmp/source /tmp/acm
cmp /tmp/source /tmp/returned
echo C91_COMPOSITE_PASS
if [ -x /qemu-detail ]; then
    test -r /proc/begonia_touch_diag
    exec 8<>/dev/ttyGS0
    timeout 10 /qemu-detail challenge 3>/tmp/challenge
    set +x
    echo C98_BEGIN
    base64 /tmp/challenge
    echo C98_END
    set -x
    exec 7<>/dev/ttyACM0
    timeout 20 /qemu-detail rx <&7 >/tmp/b3 &
    rx=$!
    /qemu-detail &
    tx=$!
    timeout 15 adb -s C91VIRTUAL pull /proc/begonia_touch_diag /tmp/adbdiag
    wait "$tx"
    wait "$rx"
    exec 7>&- 8>&-
    test -s /tmp/adbdiag
    set +x
    echo C97_WIRE
    base64 /tmp/b3
    echo C97_PULL
    base64 /tmp/adbdiag
    echo C97_STOP
    set -x
fi
adb -s C91VIRTUAL push /tmp/uname /tmp/diag/probe
adb -s C91VIRTUAL pull /tmp/diag/probe /tmp/result
cmp /tmp/uname /tmp/result
mkdir -p /dev/input
mount -t tmpfs tmpfs /dev/input
/qemu-input &
producer=$!
sleep 1
test -z "$(ls /dev/input)"
timeout 15 adb -s C91VIRTUAL shell getevent -c 6 >/tmp/events
cat /tmp/events
grep -q '0003 0035 ' /tmp/events
grep -q '0003 0036 ' /tmp/events
test "$(wc -l </tmp/events)" -eq 6
timeout 10 adb -s C91VIRTUAL shell getevent -p >/tmp/caps
cat /tmp/caps
target=$(awk '/bus=0006 .*mt_xy=1 x=0:2400 y=0:2400$/{print $1}' /tmp/caps)
test -n "$target"
timeout 10 adb -s C91VIRTUAL shell getevent -c 6 "$target" >/tmp/selected
test "$(grep -c "$target:" /tmp/selected)" -eq 6
grep -q '0003 0035 ' /tmp/selected
grep -q '0003 0036 ' /tmp/selected
timeout 10 adb -s C91VIRTUAL shell getevent -c 6 "$target/../event0" | grep -q 'denied or unavailable'
echo C112_SELECTOR_PASS
ls -l /dev/input
kill "$producer"
echo C93_SYNTHETIC_EVDEV_PASS
/qemu-input 2 &
producer=$!
sleep 1
timeout 10 adb -s C91VIRTUAL shell getevent -p >/tmp/mtcaps
target=$(awk '/bus=0006 .*mt_xy=1 x=0:2400 y=0:2400 slot=0:1$/{print $1}' /tmp/mtcaps)
test -n "$target"
timeout 12 adb -s C91VIRTUAL shell getevent --reports 3 "$target" >/tmp/mtdata
test "$(grep -c ' 0000 0000 00000000$' /tmp/mtdata)" -eq 3
tail -n 1 /tmp/mtdata | grep -q ' 0000 0000 00000000$'
timeout 8 adb -s C91VIRTUAL shell getevent --reports 0 "$target" | grep -q 'denied or unavailable'
timeout 8 adb -s C91VIRTUAL shell getevent --reports 3 "$target/../event0" | grep -q 'denied or unavailable'
echo C129_REPORTS_PASS
echo C113_MT_BEGIN
cat /tmp/mtdata
echo C113_MT_END
kill "$producer"
echo C91_USB_PASS
