# begonia P3-D.8.2 combined debug initramfs

Independent, read-only diagnostic PID 1 for the Redmi Note 8 Pro (`begonia`,
MT6785, GKI 5.15.216) combined debug image
`begonia-p3-debug-combined-boot.img`. It is derived from
`tools/usb_diag_initramfs` (P3-D.6) and keeps that source and its tests intact.

The combined kernel supplies the diagnostic facilities (Safe Dashboard,
simpleDRM framebuffer, USB PHY/MTU3/UDC, CDC ACM, native watchdog core and the
unified `begonia_boot_state` framework). This userspace neither mounts UFS or
any other internal filesystem nor depends on Android userland, DRM/panel
handoff, TEEI, ION, touch or GPU. It only mounts procfs, sysfs, devtmpfs when
available, configfs at `/sys/kernel/config`, and tmpfs for its own `/run`.

## Contents

- `init.c` — single-file PID 1. Production `init` is static, stripped, non-PIE
  AArch64 (`-static -no-pie -fno-ident`, no interpreter or shared libraries).
  `-DUSBDIAG_SIM` builds `init.sim` for QEMU user-mode tests against a fake root.
  The production object contains no simulation branch of the test fixtures.
- `Makefile` — `all`, `init.sim`/`sim`, `test`, `clean`.
- `tools/mk_initramfs.py` — deterministic newc cpio + gzip packer embedding only
  `/init`, fixed empty directories and fixed `/dev` nodes (ordered, uid/gid 0,
  mtime 0, gzip mtime 0). No BusyBox, modules, libraries or host userland.
- `tools/verify_usbdiag.py` — legacy structural helper from the earlier
  experiment; authoritative checking is the lead's generalized
  `scripts/verify_diag_boot_image.py`.
- `tests/sim_tests.py` — QEMU user-mode state-machine/abnormal-path suite,
  extended with SCREEN replay/periodic/field assertions.
- `tests/protocol_tests.py` — QEMU user-mode protocol v2 whitelist/failure
  suite, extended with `SCREEN` command, STATUS pairing, boot-state parsing and
  conservative fallback cases.

## Identity and combined profile markers

The wire identity stays byte-compatible with the P3-D.6 collector gate:

- protocol `BEGONIA-DIAG/2`, VID `0x18d1`, PID `0xd6d6`;
- `version=p3d6-usbdiag-2.0`, `serial=BEGONIA-P3D6-0001` (also configfs
  `serialnumber`).

The combined build adds two constants that must appear in the packed init:

- `DIAG_COMBINED` = `p3d9-combined`
- `DIAG_COMBINED_MARKER` = `BEGONIA-COMBINED-0001`

They are emitted as additive fields in every HELLO:
`profile=p3d9-combined combined=BEGONIA-COMBINED-0001`, and in the boot klog:
`PROFILE combined=p3d9-combined marker=BEGONIA-COMBINED-0001 version=p3d6-usbdiag-2.0 serial=BEGONIA-P3D6-0001`.
No existing HELLO or STATUS field was removed or reordered.

## What PID 1 does

1. Installs signal/fatal handlers, opens `/dev/kmsg`/console logging and mirrors
   logs to `/run/usbdiag/usbdiag.log` when possible. `usbdiag.` cmdline options:
   `timeout` seconds (default 600, 0 disables), `interval` periodic report
   seconds (default 5), `fulllog` seconds (default 60), `host_timeout`
   inactivity seconds (default 120), `action=poweroff|reboot|stay`, `udc=<name>`.
   Heartbeat cadence is fixed `HEARTBEAT_MS=1000`.
2. Mounts only the kernel filesystems listed above and creates essential `/dev`
   nodes if devtmpfs is missing. It never mounts UFS, system, vendor, metadata
   or userdata and never writes internal storage.
3. Registers configfs gadget `g1` with one CDC ACM function (`acm.usb0`) and
   binds it to the MTU3 UDC when `/sys/class/udc/*` appears. Failures are
   logged, bounded-retried and reported, never a crash loop. USB state is
   observed from init's own gadget/ACM bookkeeping; it is independent of the
   display path.
4. Polls UDC/ACM. On host open it emits HELLO, bounded log-ring replay, STATUS
   and SCREEN, then heartbeats, paired periodic STATUS+SCREEN at `interval`,
   and periodic full reports until shutdown. No host command is required for
   the collector to receive screen status.
5. On terminal paths snapshots state for UFS, watchdog, DRM and logs, emits END
   when possible, then unbinds/cleans its gadget. It never feeds or opens the
   hardware watchdog; watchdog state is read-only observation. UFS may be
   recognized by the kernel but this init does not depend on or mount it.

## Read-only protocol additions

All frames remain LF-terminated printable ASCII `TYPE key=value ...`.
Host input is a fixed whitelist; nothing reaches a shell, no path or file is
accepted from the host, no files are modified and no authentication is added.

### `SCREEN` device → host frame

`SCREEN` is derived at call time (no cached/stale snapshot) and has the form:

```
SCREEN type=screen fb_ready=<0|1> dashboard_ready=<0|1> heartbeat=<n> uptime_s=<n> wdt_pings=<n> last_stage=<name> last_errno=<int> usb_phy=<STATE> mtu3=<STATE> udc=<STATE> gadget=<token> configured=<0|1> host_connected=<0|1> tx=<n> rx=<n> reason=<token>
```

Derivation:

- Input is a bounded read (16 KiB) of `/proc/begonia_boot_state` as exported
  by `drivers/soc/mediatek/begonia_boot_state.c`.
- `meta ... stage=<name>` → `last_stage`; `meta ... last_errno=<int>` →
  `last_errno`; `meta ... wdt_pings=<n>` → `wdt_pings`. `uptime_s` is init's
  read-only `/proc/uptime` value. `heartbeat` is init's own monotonic
  `g_heartbeat_seq` counter (it increases with emitted HEARTBEAT frames, so the
  first acm_open SCREEN normally shows `heartbeat=0`).
- `subsystem usb_phy <STATE> ...`, `subsystem mtu3 <STATE> ...` and
  `subsystem udc <STATE> ...` → `usb_phy`, `mtu3`, `udc` (READY / FAILED /
  INITIALIZING / DEFERRED / NOT_STARTED etc.). States are charset-filtered.
- `fb_ready=1` when `/sys/class/graphics/fb0` exists under the init root, or the
  `display` record is READY and its detail mentions `fbdev`.
- `dashboard_ready=1` only when the `display` record is READY and its detail
  contains both `simpledrm fbdev` and `active` — the record written by Safe
  Dashboard (`begonia_boot_ui.c`) once its framebuffer console is live.
  `fbtest fbdev ... active`, INITIALIZING/DEFERRED/UNVERIFIED display records
  and fb0 alone deliberately do not claim the Dashboard is ready.
- `gadget` is init's configfs lifecycle token: `absent` (not created),
  `config_failed`, `ready` (configured but unbound), `bound`, or `configured`.
  `configured=1` iff gadget bound and UDC state is `configured`.
  `host_connected=1` iff ACM is open and the host has been seen on it.
- `tx` counts bytes accepted by writes to ttyGS0 (protocol toward host);
  `rx` counts bytes read from the host input path (production ttyGS0 or SIM
  hostin). Both are monotonic unsigned 64-bit counters held by init.
- `reason` mirrors the STATUS reason (`acm_open`, `cmd_status`,
  `cmd_screen`, `periodic`, ...).

If `/proc/begonia_boot_state` is missing or unreadable, `usb_phy`/`mtu3`/`udc`
are `UNKNOWN`, `last_stage=unknown`, `last_errno=0`, `wdt_pings=0`; fb0 sysfs
can still report `fb_ready=1`, `dashboard_ready=0`. Truncated/unknown lines are
ignored safely. No allocation is performed; parsing uses fixed buffers only.

Delivery:

- HELLO replay on ACM open: HELLO → LOG ring → STATUS → **SCREEN(reason=acm_open)**.
- Command `STATUS`: sends STATUS then SCREEN(reason=cmd_status).
- Periodic tick at every `usbdiag.interval`: STATUS then SCREEN(reason=periodic).
- Command `SCREEN`: sends one SCREEN(reason=cmd_screen); it is read-only and
  whitelisted alongside `PING`, `STATUS`, `HELLO`, `VERSION`, `LOGS`, `REPORT`,
  `HELP`. Any other input still yields `ERR code=UNSUPPORTED_COMMAND readonly=1`.

### Other device → host frames

`BEGONIA-DIAG HELLO proto=2 version=p3d6-usbdiag-2.0 serial=BEGONIA-P3D6-0001 vid=0x18d1 pid=0xd6d6 profile=p3d9-combined combined=BEGONIA-COMBINED-0001 transport=cdc-acm readonly=1 reason=... session=... log_seq=... log_oldest=... log_dropped=... log_ring_max=256`,
`LOG`, `LOG_REPLAY_DONE`, `STATUS`, `HEARTBEAT`, `PONG`, `VERSION`, `HELP`,
`ERR`, `REPORT_BEGIN/REPORT_RAW/REPORT_END`, `KLOG/KLOG_END`, `END` keep the
P3-D.6 schema. `STATUS` reports kernel/UDC/USB/UFS/watchdog/DRM observation and
`HEARTBEAT` reports init liveness every second. `LOGS` streams filtered kernel
log; `REPORT` streams the full inline diagnostic report. There is no shell,
unauthenticated command execution, arbitrary read or write primitive.

## Build and tests

From the project checkout (native WSL ext4, not `/mnt/d`):

```bash
DST=/home/Fog/projects/begonia-gki-5.15/tools/combined_diag_initramfs
make -C "$DST" clean all init.sim
file "$DST/init" "$DST/init.sim"       # AArch64 static stripped; sim unstripped
sha256sum "$DST/init"
mkdir -p /tmp/combined_test/sim /tmp/combined_test/proto
python3 "$DST/tests/sim_tests.py" --qemu qemu-aarch64-static --init "$DST/init.sim" \
  --workdir /tmp/combined_test/sim --json-out /tmp/combined_test/sim.json
python3 "$DST/tests/protocol_tests.py" --qemu qemu-aarch64-static --init "$DST/init.sim" \
  --workdir /tmp/combined_test/proto --out /tmp/combined_test/proto.json
# deterministic initramfs; run twice and compare sha256
python3 "$DST/tools/mk_initramfs.py" --init "$DST/init" --out /tmp/combined_test/combined.cpio.gz --list /tmp/combined_test/combined.list
python3 "$DST/tools/mk_initramfs.py" --init "$DST/init" --out /tmp/combined_test/combined2.cpio.gz --list /tmp/combined_test/combined2.list
cmp /tmp/combined_test/combined.cpio.gz /tmp/combined_test/combined2.cpio.gz
```

The lead's combined-image build script packs this cpio.gz with the integrated
kernel/DTB, attests it and runs the generalized `verify_diag_boot_image.py` for
the combined profile. Verifier expectations for this initramfs: `/init` static
non-PIE stripped AArch64; legacy markers `p3d6-usbdiag-2.0`,
`BEGONIA-P3D6-0001`, `BEGONIA-DIAG`, VID/PID `0x18d1`/`0xd6d6`, protocol 2;
new combined markers `p3d9-combined` and `BEGONIA-COMBINED-0001`; `SCREEN`
read-only whitelist and STATUS-paired replay/periodic frames; no shell or host
path handling. The old `scripts/build_usbdiag.sh` remains the P3-D.6 producer
and must not be used unchanged for this profile.

Offline PASS proves reproducible build and simulated protocol behaviour only;
it is not hardware boot, display refresh or USB enumeration validation on a
device.
