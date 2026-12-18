# begonia_boot_state host tests

This directory exercises the kernel's unified boot-status framework
(`drivers/soc/mediatek/begonia_boot_state.c`) on the host with gcc.  The
kernel source is compiled unchanged against small shim headers in `shim/`
(clock, printk capture, procfs/seq_file, CPU/memory sampling and a pthread
mutex standing in for the spinlock).  No kernel/Bazel build is performed and
nothing here is compiled into the kernel image.

## Running

```sh
cd tools/boot_state_test
make clean test COMMON=/home/Fog/projects/wt/dashboard
make clean test COMMON=/home/Fog/projects/wt/dashboard SANITIZE=1
```

`COMMON` points at the kernel common worktree containing the new header and
source.  The test binary is `boot_state_test`; `make clean` removes build
artifacts.

## Coverage

- Enum/name tables, fixed capacities and the never-set `NOT_STARTED` state.
- `late_initcall` sampling of SMP/memory plus `UNVERIFIED` for everything
  without real evidence (never a guessed green), summary printk, procfs and
  `begonia_boot_state_format()` agreement.
- Add/overwrite records, state transitions, READY-with-error downgrade,
  invalid state/subsystem handling, last-error retention, stage tracking and
  NULL detail formatting.
- Detail/message truncation and sanitising of control and non-ASCII bytes.
- Message ring ordering and overwrite across multiple wraps.
- Watchdog ping hook: counter increment, first-ping upgrade to READY, no
  redraw event on steady-state pings.
- Out-of-range reads/writes, fixed-capacity exhaustion and NUL/bounds safety
  of the formatter for sizes from 1 byte upward.
- Eight-thread concurrent updates/reads with pthread-atomic shim locks.
- Host parser (`boot_state_parser.c`) round-trip against both
  `/proc/begonia_boot_state` and `begonia_boot_state_format()`, malformed
  input/capacity-overflow rejection, CRLF tolerance, unknown meta keys and
  future state names.

## Wire text format (v1)

The authoritative description lives in
`include/linux/begonia_boot_state.h`.  One example:

```
# begonia-boot-state v1
meta event_seq=12 msg_seq=3 stage_id=8 stage=late stage_ts_ms=4512 last_errno=-19 wdt_pings=7
subsystem cpu_smp READY 0 4510 8 8/8 CPUs online
subsystem pinctrl READY 0 1200 5 DT reg fixup applied
...
message 1 1190 pinctrl probe ok
```

Every enum subsystem has one line, in enum order; never-set records are
`NOT_STARTED` with timestamp `0` and empty detail.  `detail`/`text` is the
remainder of the line (may be empty).  Readers should tolerate extra meta
keys and future state names.  `boot_state_parser.h` exposes the same format
as a fixed-capacity C snapshot/parser/emitter for reuse by tooling.

State meanings: `READY` is only stored when the producing code has positive
evidence and `err == 0` (a non-zero err with READY is downgraded to FAILED).
`FAILED` is a real failure, `INITIALIZING`/`DEFERRED` are in-progress or
partial, and `UNVERIFIED`/`NOT_STARTED` are grey rows with no proof yet.
