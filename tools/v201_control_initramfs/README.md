# v20.1 control initramfs (P3-E.8)

Independent, minimal, static AArch64 PID 1 used only to evaluate the v20.1
kernel candidates off-line. It is intentionally separate from the USB
diagnostic and combined initramfs programs.

## Behaviour

1. Mounts `proc`, `sysfs`, `devtmpfs`; opens `/dev/console` as stdio.
2. Parses `/proc/cmdline` for `v201.timeout=<1..3600>` (default 600 s) and
   `v201.milestones=a,b,c` (default 5,15,25,30,32,35,45,60,90,120,180,240,300,420,540).
3. Every milestone logs `BEGONIA-V201: MILESTONE t=<s>` to `/dev/kmsg` and
   writes `M t=<s>` / `E v201 milestone <s>` to `/proc/begonia_dash2_usb`.
4. Every 5 s dumps battery sysfs properties and `/proc/begonia_power/last_probe`
   to `/dev/kmsg` as `power tag=tick prop=<name> value=<v>`.
5. At the deadline dumps `/proc/begonia_boot_state`, `/proc/begonia_dash2_usb`
   and the power snapshot with `tag=deadline`, writes
   `E v201 deadline reached, powering off` / `M timeout-<N>s` / `B none` to
   the Dashboard proc node, then calls `sync(); reboot(RB_POWER_OFF)`.
6. No shell, no internal storage mount, no random-write, no host userland.

## Build and test (host cross-compile)

```
cd tools/v201_control_initramfs
make init                                   # AArch64 static -no-pie init
make sim                                    # init.sim (-DV201_SIM)
make test QEMU=qemu-aarch64-static          # qemu-user simulation tests
python3 tools/mk_initramfs.py --init ./init --out /tmp/initramfs.cpio.gz --list /tmp/inventory.txt
```

`init.sim` is run as an ordinary process against a synthetic root
(`V201_SIM_ROOT`) with `V201_SIM_ACCEL=<n>` (simulated clock speed-up) and
exits at the simulated deadline instead of calling reboot().
