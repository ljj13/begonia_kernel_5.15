# begonia P3-D.6 USB diagnostic initramfs

This directory is the committed source of truth for the independent, read-only
USB diagnostic environment on Xiaomi Redmi Note 8 Pro (`begonia`, MT6785, GKI
5.15.216). The boot image is compiled from this source together with a fresh
integrated kernel dist; historical temp directories and old kernel binaries are
not inputs to the build.

## Contents

- `init.c` — single-file PID 1 diagnostic program; production build is static,
  stripped, non-PIE AArch64, no dynamic loader or shared libraries. It also
  compiles with `-DUSBDIAG_SIM` as `init.sim` for QEMU user-mode tests against a
  fake root directory. The production object does not contain simulation mode.
- `Makefile` — cross-compiler and `init.sim` targets (`all`, `sim`, `test`, `clean`).
- `tools/mk_initramfs.py` — deterministic newc cpio + gzip packer. It embeds
  only `/init`, fixed empty directories and fixed static `/dev` nodes; no host
  userland, BusyBox, modules or libraries. Entries are ordered, uid/gid 0,
  mtime 0, gzip mtime 0/filename empty. The generated inventory is staging
  evidence, not a tracked artifact (`initramfs.list` is git-ignored).
- `tools/verify_usbdiag.py` — standalone structural checker for initramfs/boot
  artifacts from the earlier experiment.
- `tests/sim_tests.py` — QEMU user-mode state-machine/abnormal-path suite.
- `tests/protocol_tests.py` — QEMU user-mode protocol v2 suite covering commands
  and failure/recovery paths.
- `scripts/build_usbdiag.sh` (repository root) — forced rebuild, two-run
  deterministic ramdisk comparison, offline boot pack, attestation, provenance
  gate and publish. `scripts/usbdiag_attest.py` and
  `scripts/check_usbdiag_provenance.py` implement producer and 12-item verifier.

## What PID 1 does

1. Installs signal/fatal handlers, opens `/dev/kmsg`/console logging and mirrors
   logs to `/run/usbdiag/usbdiag.log` when a writable tmpfs/log node is available.
   It parses `/proc/cmdline` options prefixed `usbdiag.`:
   `timeout` seconds (default 180, 0 disables), `interval` periodic report
   seconds (default 5), `fulllog` seconds (default 60), `host_timeout`
   inactivity seconds (default 120), `action=poweroff|reboot|stay` (default
   poweroff) and `udc=<name>` (default auto). Heartbeat cadence is the fixed
   `HEARTBEAT_MS=1000`; there is no `usbdiag.heartbeat_ms` option.
2. Mounts only kernel filesystems needed for observation: procfs, sysfs,
   devtmpfs (when available), configfs at `/sys/kernel/config`, plus tmpfs for
   its own `/run` state. It creates essential `/dev` nodes if devtmpfs is absent.
   It never mounts UFS, system, vendor, metadata or userdata and never writes
   internal storage.
3. Registers a configfs USB gadget (`g1`, VID `0x18d1`, PID `0xd6d6`, serial
   `BEGONIA-P3D6-0001`) with a CDC ACM function linked into the default
   configuration, exposing `/dev/ttyGS0`. The gadget uses the kernel's MT6785
   USB PHY/MTU3 UDC, UDC class, libcomposite, ConfigFS, ACM and FunctionFS
   support. It waits for `/sys/class/udc/*` to appear while drivers probe in
   parallel, then binds after configuration; failed bind/configuration is
   logged, bounded-retried and reported rather than causing a crash loop.
4. Polls the UDC state and the ACM port. On a host open it emits a bounded log
   ring replay, identity greeting, status and heartbeat; it keeps emitting
   heartbeats and periodic full diagnostic reports until shutdown. With no host
   or on command timeout it follows the configured power action and emits an
   `END` frame first when possible.
5. On every terminal path it snapshots state for UFS, watchdog, DRM and logs,
   then unbinds/cleans its gadget as supported. It never feeds or opens the
   hardware watchdog for control; watchdog state is observation only.

The init is robust when UFS, display/DRM, watchdog or even the UDC is not ready:
each snapshot reports `unavailable`/`absent`/`unknown` with reasons, and the
USB path continues retrying independently.

## Read-only protocol (`BEGONIA-DIAG/2`)

Transport: CDC ACM serial (`/dev/ttyGS0`), default Windows line rate 115200.
All frames are single LF-terminated printable ASCII lines `TYPE key=value ...`.
Free-form `text=` is always the final field. Host input is a fixed whitelist;
nothing is passed to a shell, no host-supplied path/file is read, no user data
or keys are accessed. ADB authentication is a completely separate interface and
is not implemented or weakened by this gadget.

### Device → host

- `BEGONIA-DIAG HELLO proto=2 version=p3d6-usbdiag-2.0 serial=BEGONIA-P3D6-0001 vid=0x18d1 pid=0xd6d6 transport=cdc-acm readonly=1 reason=... session=... log_seq=... log_oldest=... log_dropped=... log_ring_max=256`
- `LOG seq=<n> uptime_ms=<n> ring=<0|1> text=<message>` — real-time log ring
  lines; bounded ring of 256 lines. Overflow drops the oldest lines while
  preserving monotonically increasing sequence numbers and a dropped count.
  On ACM open the retained ring is replayed (`ring=1`) followed by
  `LOG_REPLAY_DONE reason=... count=<n> dropped=<n>`.
- `STATUS proto=2 seq=... reason=... uptime_ms=... system_uptime_s=... boot_stage=... kernel=<uname release> udc_count=... udc=... udc_state=... speed=... usb=... ufs=... ufs_driver=... watchdog=... wdt_identity=... wdt_timeout=... wdt_timeleft=... wdt_keepalive=... wdt_rev=... wdt_diag=... drm=... drm_driver=... drm_connectors=... ttygs=... acm=... acm_sessions=... host_seen=... host_idle_ms=... host_cmds=... bad_cmds=... errors=... warnings=... log_seq=... log_dropped=... log_ring_count=...`
- `HEARTBEAT proto=2 seq=... uptime_ms=... boot_stage=... usb=... udc_state=... ufs=... watchdog=... drm=... log_seq=... log_dropped=... host_seen=... errors=... warnings=...`
- `LOG_REPLAY_DONE`, `REPORT_BEGIN proto=2 reason=... bytes=... inline=<0|1>`,
  `REPORT_RAW <line>` (for explicit REPORT/signal reports), `REPORT_END ...`.
  The full report includes boot/cmdline/kernel, USB gadget/UDC/configfs state,
  UFS, watchdog revision/state observation, DRM and filtered logs.
- `KLOG uptime_ms=... reason=... text=<filtered kernel log line>` followed by
  `KLOG_END proto=2 reason=... scanned=... matched=... sent=... truncated=... readonly=1`;
  only interesting kernel lines (USB, UFS, watchdog, DRM, etc.) are selected.
- `PONG uptime_ms=... host_cmds=...`, `VERSION ...`, `HELP ...`, `ERR code=... readonly=1 ...`
- `END proto=2 reason=... action=... uptime_ms=... boot_stage=... errors=... warnings=... log_seq=... log_dropped=...`
  before timeout, host inactivity, signal or fatal shutdown.

Watchdog observation accepts either verified revision: patch `0037` exposes
legacy `begonia_wdt_keepalive` (`wdt_rev=0037-keepalive`), while the reviewed
`0038-core-diag` revision removes the custom timer and exposes
`begonia_wdt_diag` with watchdog-core feeding (`wdt_keepalive=n/a`,
`wdt_diag=Y`). Both/neither are reported explicitly.

### Host → device (case-insensitive, whitespace-trimmed, max 160 bytes)

Only `PING`, `STATUS`, `HELLO`, `VERSION`, `LOGS`, `REPORT`, `HELP` are accepted.
Anything else returns `ERR code=UNSUPPORTED_COMMAND readonly=1 bad_cmds=...`
and is counted; it is never executed. `REPORT` streams the full inline report
and filtered klog on demand. This is a diagnostic status menu, not a shell.

## Build, provenance and tests

From a clean committed project checkout with the latest integrated Bazel dist:

```bash
BEGONIA_COMMON=/home/Fog/projects/begonia-gki-5.15/sources/gki/common \
BEGONIA_BUILD_LOG=/path/to/v18.build.log \
scripts/build_usbdiag.sh --dist /path/to/latest/dist_v18
```

The build compiles `init` and `init.sim` from this repository only, runs static
ELF checks, QEMU simulation + protocol tests, builds the deterministic cpio.gz
twice and compares bytes, packs with `scripts/pack_boot_offline.py`, creates a
provenance attestation with `scripts/usbdiag_attest.py`, then runs
`scripts/check_usbdiag_provenance.py`. Only a PASS is copied to
`artifacts/begonia-p3d6-usb-diagnostic-boot.img`. Any stale dist, old kernel,
missing UDC/watchdog/HWRNG/UFS config or symbol, dirty/uncommitted diagnostic
source or missing Bazel target evidence fails closed and publishes nothing.

Standalone checker (same gate as CI/lead can rerun):

```bash
python3 scripts/check_usbdiag_provenance.py \
  --image artifacts/begonia-p3d6-usb-diagnostic-boot.img \
  --dist /path/to/latest/dist_v18 \
  --attestation artifacts/usbdiag_attestation.json \
  --common /home/Fog/projects/begonia-gki-5.15/sources/gki/common \
  --report artifacts/usbdiag_provenance_report.json
```

The 12 required checks are: common tree, patch count/series, Image SHA-256,
Image.gz SHA-256, config SHA-256, ramdisk SHA-256, DTB SHA-256, boot.img
SHA-256, required UDC configs, required watchdog configs, key driver symbols
(plus required patch-profile markers), and embedded kernel byte-identical to the
build directory (gzip payload prefix, DTB tail, decompressed Image equality,
boot DTB segment equality). Additional guards cover attestation schema/final
label/exact target/Bazel build-log evidence/required watchdog patch, committed
clean diagnostic sources, UFS/HWRNG/target configs, boot header geometry and
absence of a fake AVB footer. JSON report + nonzero exit on any failure.

Offline tests can also be run directly:

```bash
make -C tools/usb_diag_initramfs clean all init.sim
qemu-aarch64-static --version
python3 tools/usb_diag_initramfs/tests/sim_tests.py --qemu qemu-aarch64-static --init tools/usb_diag_initramfs/init.sim
python3 tools/usb_diag_initramfs/tests/protocol_tests.py --qemu qemu-aarch64-static --init tools/usb_diag_initramfs/init.sim
```

Note: an offline PASS confirms reproducible build/provenance structure only; it
is not a hardware boot/USB enumeration validation. The lead's authoritative
fresh v18 build and device testing remain separate gates.
