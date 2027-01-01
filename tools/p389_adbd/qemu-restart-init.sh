#!/bin/sh
# Guest-only test launcher. The real diagnostic init takes over as PID 1.
[ "$$" = 1 ] || exit 1
export PATH=/bin:/usr/bin HOME=/root
/bin/busybox --install -s /bin
mount -t proc proc /proc
mount -t sysfs sysfs /sys
mount -t devtmpfs devtmpfs /dev
[ -d /sys/class/udc/dummy_udc.0 ] || exit 1
ip link set lo up
(
    export LD_LIBRARY_PATH=/usr/lib/aarch64-linux-gnu/android:/lib/aarch64-linux-gnu:/usr/lib/aarch64-linux-gnu
    sleep 6
    if [ -f /foreign ]; then
        mv /root/.android /tmp/authorized || exit 1
        adb devices -l
        sleep 3
        if timeout 8 adb -s BEGONIA-P3D6-0001 reboot bootloader; then exit 1; fi
        echo C95_CLIENT_REJECTED
        exit 0
    fi
    adb devices -l
    timeout 20 adb -s BEGONIA-P3D6-0001 wait-for-device || exit 1
    adb -s BEGONIA-P3D6-0001 shell uname -a || exit 1
    if [ -f /no-rtc ]; then
        echo C128_REQUEST_WITHOUT_RTC
        adb -s BEGONIA-P3D6-0001 reboot bootloader
        sleep 3
        timeout 8 adb -s BEGONIA-P3D6-0001 shell ps >/tmp/remaining || exit 1
        grep -q '^1 0 ' /tmp/remaining || exit 1
        echo C128_STILL_ONLINE
        adb -s BEGONIA-P3D6-0001 reboot
    elif [ -f /normal ]; then
        echo C95_CLIENT_NORMAL
        adb -s BEGONIA-P3D6-0001 reboot
    elif [ -f /deadline ]; then
        echo C95_CLIENT_IDLE
    else
        echo C95_CLIENT_BOOTLOADER
        adb -s BEGONIA-P3D6-0001 reboot bootloader
    fi
) </dev/null >/dev/console 2>&1 &
exec /bin/diag-pid1
