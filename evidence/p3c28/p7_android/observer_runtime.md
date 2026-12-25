# P7 A-line observer runtime

## Scope and status

This work wires the existing Android observer vocabulary and persistent text
record format into a kernel runtime path. It is offline evidence only: one
arm64 object was compiled with the prebuilt GKI clang; no full kernel was
built, linked, booted, or run on a device. The UDC helper is a userspace
deliverable and is not claimed to be running in the diagnostic initramfs.

The legacy `/proc/begonia_android_diag` translator unit and its printk schema
are unchanged. The new node is independent and read-only.

## Sources and build wiring

| Role | Path in the kernel tree |
|---|---|
| Shared schema, classification, ring/lifecycle/UDC policy (host + kernel) | `drivers/soc/mediatek/begonia_android_obs_core.h` |
| Kernel producers, persistence, proc view | `drivers/soc/mediatek/begonia_android_obs.c` |
| Opt-in Kconfig symbol | `drivers/soc/mediatek/Kconfig:171` `BEGONIA_ANDROID_OBS`, bool, depends on `ARCH_MEDIATEK && PROC_FS && TRACEPOINTS && KPROBES` |
| Object wiring | `drivers/soc/mediatek/Makefile:15` |
| Enabled on three profiles | `arch/arm64/configs/begonia_gki_{v28_android_diag,v30_android_diag,v30_combined}.config`, each gains `CONFIG_BEGONIA_ANDROID_OBS=y` |

Runtime registration is a `late_initcall`; it allocates nothing on the probe
path. A failed producer registration is recorded as a `REGISTERED` /
`UNKNOWN` probe-health event and shown as `FAILED(errno)` in proc metadata.
The SELinux vendor hook is compiled only with `CONFIG_ANDROID_VENDOR_HOOKS`
and `CONFIG_SECURITY_SELINUX`; otherwise registration is `-EOPNOTSUPP`.

## Event producers: kernel-real versus not observable

| Kind | Source actually registered | What is recorded |
|---|---|---|
| `EXEC` | `register_trace_sched_process_exec` | `bprm->filename` and the task comm are bounded first, then classified by exact startup image (and comm for ambiguous `app_process*`). Only allowlisted startup identities become events. State is `EXECUTED`, never `READY`. |
| `EXIT` | `register_trace_sched_process_exit` | Only a group leader whose TGID was recorded by an observed EXEC is emitted. State `EXITED`; raw `p->exit_code` is retained. Non-zero counts as crashed/abnormal for the stage; clean exit does not. The TGID is forgotten after the leader exit to avoid PID-reuse attribution. |
| `MOUNT` | `register_kretprobe` on in-tree `path_mount` | Entry captures arg1 `struct path *` (resolved with `d_path`), arg2 fs type, arg3 `MS_*` flags, caller pid/tgid and allowlisted caller comm. Arg0 source is read with bounded `strncpy_from_kernel_nofault`; only its basename is retained. Return value 0 gives `READY`; a negative return gives sticky `BLOCKED`. Events only for classified P7 mount targets. |
| `SELINUX_READY` | `register_trace_android_rvh_selinux_is_initialized` | Positive kernel evidence when the GKI hook fires after policy initialization. Stage `selinux init`, state `READY`, name `policy-initialized`, caller pid/tgid and allowlisted current comm. |
| `REGISTERED` | Observer's own registration calls | Probe/dumper registration health only. Stage `NONE`, state `REGISTERED` on success or `UNKNOWN` on failure, pid/tgid 0, comm literal `observer`, name is the probe. These rows never fold into a service stage. |

**Service registration is userspace-only.** No `REGISTERED` event means that
binder/system service registration was observed. GKI 5.15 exposes no binder
`addService` tracepoint to this observer, and no kernel rule infers
registration from an exec, a mount, or a process name. The corresponding
stage row remains `source=userspace-only` and `marker=unknown` in this kernel
view. `REGISTERED` is deliberately named for observer producer health and is
ignored by `aobs_stage_fold`.

Input bounds and trust boundary:

* `EXEC` copies at most 255 path characters plus NUL into a 256-byte buffer;
  encoded event `name` is 64 bytes including NUL. `comm` is 16 bytes; only a
  fixed allowlist is emitted verbatim, otherwise `(unclassified)`.
* `MOUNT` reads the source into a 256-byte nofault buffer, then copies only
  its basename into a 32-byte field. fs type is bounded to 16 bytes. Target
  path is bounded to 256 bytes. A failed source read records no source hint.
  The audited callers supply kernel-owned strings: the mount syscall uses
  `kstrdup(kernel_dev)` and init callers pass kernel literals. Raw user
  pointers from argument slots are not dereferenced.
* `SELINUX_READY` and `MOUNT` sanitize the observed current comm with the same
  allowlist. `argv`, environment, file contents and mount options are not
  read. All text copies are bounded and NUL terminated.

## Event schema

`struct aobs_event` is shared by kernel and host test. In-memory layout is
128 bytes, CRC covers bytes `[0,44)`, and the record is:

| Offset | Bytes | Field | Meaning |
|---:|---:|---|---|
| 0 | 8 | `boot_ns` | `ktime_get_boottime_ns()` sampled while recording |
| 8 | 8 | `seq` | monotonic within boot, starts at 1 |
| 16 | 4 | `kind` | `EXEC`, `EXIT`, `MOUNT`, `SELINUX_READY`, `REGISTERED` |
| 20 | 4 | `stage` | P7 stage enum, or `NONE` for probe health |
| 24 | 4 | `state` | `EXECUTED`, `EXITED`, `REGISTERED`, `READY`, `BLOCKED`, `UNKNOWN` |
| 28 | 4 | `flags` | mount `MS_*` flags; otherwise zero |
| 32 | 4 | `pid` | observed task pid; zero for probe health |
| 36 | 4 | `tgid` | observed task tgid; zero for probe health |
| 40 | 4 | `ret` | mount return, raw exit code, registration rc, or zero |
| 44 | 4 | `crc` | FNV-1a 32-bit over preceding 44 bytes |
| 48 | 16 | `comm` | allowlisted task identity, NUL padded |
| 64 | 64 | `name` | bounded path/name; at most 63 characters plus NUL |

The payload path/name is truncated, not hashed or allocated. `aobs_event_encode`
zeroes padding, masks enum inputs to 8 bits and stamps CRC. `aobs_event_decode`
rejects CRC mismatch, invalid kind, invalid stage, invalid state, and missing
NUL termination in comm/name. Unknown/missing observations are not emitted
as invented successes.

## Bounded lock-safe storage and lifecycle

* Ring is static `512` entries x `128 B` = `64 KiB`. `aobs_ring_push` assigns
  sequence `next_seq`, writes slot `(seq-1) % 512`, and increments `dropped`
  when replacing the previous occupant. Oldest retained record is
  `next_seq - stored`; readers validate `slot->seq` so a concurrently reused
  slot is skipped, not returned as a torn event.
* One irqsave spinlock protects ring, lifecycle table, stage counters,
  EXEC-to-EXIT tracking and persistence emission cursor. Probe handlers use
  bounded local work only; `schedule_work` is after unlocking. Proc and kmsg
  paths copy one row/event under the lock and format it after unlocking.
  A proc read is per-row consistent, not a globally frozen snapshot.
* Lifecycle identity is `(kind, stage, comm, name)`. Up to `256` rows are
  appended once. Every repeat updates `last_seen_ns`, `last_seq`, last pid,
  tgid, state, return and increments `count`; `first_seen_ns`/`first_seq`
  stay unchanged. A full table increments `overflows` and never evicts;
  therefore first-seen is never silently lost. Ring and stage counters still
  receive those events, but lifecycle rows beyond overflow are absent.
* EXIT tracking is a separate bounded `64` TGID table. Only observed EXEC
  inserts/updates it; overflow counts `exit_track_overflows` and exits of
  untracked groups are omitted. This is deliberately not a general process
  lifecycle database.
* Stack buffers in this translation unit are at most 320 bytes (persistence
  payload), below both the task's 512-byte buffer bound and the compiler's
  2048-byte frame gate. Tables stay in static storage.

## Read-only proc interface

`/proc/begonia_android_obs`, mode `0444`, single-shot seq output. It never
blocks for probes, takes no input, and has no write handler. Tab-separated
lines:

1. Two `#` header/semantics lines, then `META` key/value rows: schema/boot id,
   ring capacity/stored/first seq/next seq/overwritten, lifecycle
   used/overflows, exit-tracker used/overflows, each probe registration
   status, kmsg status, persistence cursor/emitted/lost counters, backend and
   `userdata_writes=0`.
2. `#AOBS SCHEMA 3`.
3. Twenty `#AOBS STAGE STAGE <name> marker=<...> source=<kernel|userspace-only> ...`
   rows. Columns also include executed, exited, exited_nonzero, crashed,
   mounts_ok, mounts_fail, last pid/ret/ns. Markers are not boolean ORs:
   sticky mount failure takes precedence, then readiness, then crash, then
   exit/execution; absent evidence is `unknown`. See
   `stage_vocabulary.md` for the full mapping.
4. `#AOBS LIFE first_seen_ns last_seen_ns count kind stage last_state last_pid
   last_tgid last_ret comm name`, oldest appended row first.
5. `#AOBS REC seq boot_ns kind stage state pid tgid comm name flags ret
   fnv1a=<crc>` oldest retained first. `comm` is allowlisted and both text
   fields are bounded and NUL-terminated, but **tab/control characters are
   not escaped or rejected**. Most classified exec names are exact literals;
   a keymaster name suffix, a mount point below an allowed prefix, or a
   source basename from a privileged mount can still contain whitespace or
   control bytes. Such bytes are recorded verbatim and may make the text
   view ambiguous or inject a line into the printk console. This is bounded
   diagnostic telemetry for a privileged caller, not a tamper-proof audit
   format or a parser trust boundary.
6. `#AOBS READ_COMPLETE ring_stored=... life_used=... window_overwritten=...`.

An empty ring still prints metadata and all stage rows. `probe_*=FAILED` or
`unknown` is absence of evidence, not a device-functional result. No
conclusions about a particular phone boot are claimed from this offline work.

## Persistence through the existing read-only observation channel

The driver registers no pstore backend, reserves no memory, writes no block
device, and creates no userdata path. Its `META` explicitly reports
`persistent_backend_registered_by_driver=0` and `userdata_writes=0`.

Two existing kernel channels are reused:

1. Normal event emission. Recording only schedules static work. The worker
   drains assigned sequences in order and, outside the observer lock, prints
   one bounded `pr_info` line:
   `BEGONIA_ANDROID_OBS_V1 boot=%016llx seq=... boot_ns=... kind=... stage=...
   state=... pid=... tgid=... comm=... name=... flags=0x... ret=... fnv1a=%08x`.
   The text payload buffer is 320 bytes and the checksum is FNV-1a over the
   formatted payload. The record is decoded/CRC-checked before printing.
   If a producer overwrote a queued sequence before emission the cursor
   advances and `persist_lost_before_printk` counts it; sequence gaps expose
   the loss. Registration health is flushed synchronously at init.
2. `kmsg_dump_register` with `max_reason = KMSG_DUMP_SHUTDOWN`. On the dump
   path the retained ring is re-printed as bounded `BEGONIA_ANDROID_OBS_DUMP_BEGIN`
   metadata, the same `BEGONIA_ANDROID_OBS_V1` rows, then
   `BEGONIA_ANDROID_OBS_DUMP_END`. This targets panic/oops/shutdown readback
   through printk. Concurrent overwrite is detected by CRC validation.

The platform evidence for an already existing persistent console is recorded
in `docs/TASK_REPORT.md` (stock boot command line with `ramoops.*`, pstore
console backend and captured console records). This work relies on that
existing console plumbing and does not claim to have revalidated it on a
device. The `META persist_backend=printk_console_to_existing_ramoops` label
names the intended path, not a new driver backend. Persistence depends on
printk reaching that console zone and on ramoops buffer capacity; event
emission can be lost to ring overwrite or console buffer wrap, and a dump
adds pressure during a crash. Those are runtime risks, not tested facts.

## Verification

`host_android_obs_test.txt`: `checks=2322 failures=0`, `ANDROIDOBSTEST_PASS`.
`object_compile_evidence.txt`: prebuilt clang 17.0.2, saved GKI arm64 command,
CFI/thinLTO flags and `-Wframe-larger-than=2048`, exit 0 with no diagnostics.
Only the observer's kernel object was rebuilt; modified Kconfig/Makefile and
fragments were inspected, not used for a full build. No claim of link or
device coverage follows from object compilation alone.
