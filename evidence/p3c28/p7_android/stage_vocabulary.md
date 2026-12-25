# P7 stage vocabulary and evidence mapping

The vocabulary is the stable `AOBS_STAGE_LIST` in
`drivers/soc/mediatek/begonia_android_obs_core.h:96`. `source=kernel` means a
kernel producer path exists in the new runtime; it does not mean the event
was observed on a handset. `source=userspace-only` means the stage is never
produced or inferred by this kernel code. Unobserved rows remain `unknown`
with zero counters.

## Stage-by-stage mapping

| P7 stage / proc name | source | Kernel producer, if any | How its row changes |
|---|---|---|---|
| first-stage init | kernel | `EXEC` from `sched_process_exec`; exact `bprm->filename` `/init` | `EXECUTED`; an `EXIT` of that tracked TGID later gives `EXITED` or crash counters. |
| first-stage mount | kernel | `MOUNT` kretprobe fallback: no more-specific target matched and caller TGID is still tracked as `FIRST_STAGE_INIT` from an observed `/init` exec | Return 0 gives READY/mounts_ok; negative gives sticky BLOCKED/mounts_fail. It is evidence of a mount made during the observed first-stage init, not proof of which firmware stage a particular partition belongs to. More-specific targets below take priority. |
| selinux init | kernel, conditional | `SELINUX_READY` from registered `android_rvh_selinux_is_initialized` | positive hook gives `READY`/ready_evidence. If vendor hooks/SELinux are not compiled the probe reports `-EOPNOTSUPP`; no event is faked. |
| second-stage init | kernel | `EXEC`; exact `/system/bin/init` | `EXECUTED`, later exit accounting as above. |
| servicemanager | kernel | `EXEC`; exact `/system/bin/servicemanager` | Positive evidence is process image replacement. `EXECUTED` is never treated as service registered or service ready. Later tracked EXIT may add exited/crash counters. |
| hwservicemanager | kernel | `EXEC`; exact `/system/bin/hwservicemanager` | Same conservative EXEC/EXIT accounting. |
| vold | kernel | `EXEC`; exact `/system/bin/vold` | Same EXEC/EXIT accounting. Its mount syscalls can also produce separately classified mount events with observed caller pid/tgid/allowlisted comm. |
| keymaster | kernel | `EXEC`; basename prefix `android.hardware.security.keymaster-service`, `android.hardware.security.keymint-service`, or `android.hardware.keymaster@<digit>` | Match is an observed executable identity only, not Keymaster operation, TEE readiness, or security bypass. Same EXEC/EXIT accounting. |
| zygote | kernel | `EXEC`; observed comm `zygote`/`zygote64` and image `/system/bin/app_process`, `app_process64`, `zygote`, or `zygote64` | `EXECUTED`; tracked group-leader EXIT may mark crash. Not every child forked from zygote is tracked as an exit source. |
| system_server | kernel | `EXEC`; comm `system_server` and image `/system/bin/app_process` or `app_process64` | Same. A successful exec is not a completed Java system_server boot claim. |
| SurfaceFlinger | kernel | `EXEC`; exact `/system/bin/surfaceflinger` and comm `surfaceflinger` | Same. |
| SystemUI | userspace-only | none | The kernel classifier does not promote a process name/path to this stage. Always `source=userspace-only`; absent userspace evidence leaves `unknown`. |
| service registered | userspace-only | none. `REGISTERED` records only observer probe/dumper registration health with stage `NONE`; `aobs_stage_fold` ignores it even if mislabelled with a real stage | This row is never produced by any kernel kind. Its marker remains `unknown`; the row's `source=userspace-only` is the explicit statement that binder/service-manager registration was not observed. |
| APEX mount | kernel | `MOUNT`: point exactly `/apex` or prefix `/apex/`; also `EXEC` `/system/bin/apexd` maps to this existing stage | Mount return 0 gives ready/mounts_ok; failure gives sticky blocked. Exec-only evidence gives executed. If both exist, counters keep both; marker precedence is below. |
| metadata mount | kernel | `MOUNT`: point exactly `/metadata` or prefix `/metadata/` | Ready on return 0; sticky blocked on negative return. |
| system mount | kernel | `MOUNT`: point exactly `/system` or prefix `/system/` | Same. |
| vendor mount | kernel | `MOUNT`: point exactly `/vendor` or prefix `/vendor/` | Same. |
| product mount | kernel | `MOUNT`: point exactly `/product` or prefix `/product/` | Same. |
| dm-linear mount | kernel heuristic | `MOUNT`, only after no point-specific target matched: bounded source basename starts `dm-` | Return 0 gives ready, negative blocked. The kernel text format calls this dm-linear; the probe can identify only device-mapper naming at mount time, not the target table type. dm-verity/default-key/crypt sources also match this heuristic. Treat as dm-backed partition mount candidate. |
| UFS partition mount | kernel heuristic | `MOUNT`, only after no point-specific target matched: bounded source basename starts `sd`, `mmcblk`, or `loop` | Return 0 gives ready, negative blocked. On this platform `sd*` is the expected UFS block naming, but the vocabulary also admits mmcblk/loop candidates; it is not proof the backing hardware is UFS. |

Mount point priority is `/apex...`, `/metadata...`, `/system...`,
`/vendor...`, `/product...`, then device-source fallback `dm-*`, then
`sd*`/`mmcblk*`/`loop*`, then the first-stage-init fallback. Thus a dm device
mounted at a matching `/system` point counts as system mount with its
ready/block counters; it is not double-counted as dm-linear. A dm or raw
device at a different path (for example `/data`) is classified only in the
generic dm or UFS heuristic row. Filesystem type and `MS_*` flags are in the
event, but fs type alone is not used as proof of dm target type or hardware.

The source basename is actually passed into `aobs_classify_mount` by the
runtime kretprobe. It is read only from the in-tree kernel-owned path_mount
argument using a bounded nofault read, then reduced to a basename; no mount
options or user-buffer contents are recorded.

## Marker precedence

`aobs_stage_marker` in the shared header and `aobs_stage_recompute` use one
conservative state machine. The stage row shows separate marker, source and
counters; the marker is not the only information and not a service-health
oracle.

| Condition (in priority order) | State / marker | Why |
|---|---|---|
| any negative classified mount return | `BLOCKED`, `mount-blocked` | Sticky for that stage even if a later retry succeeds; successes still increment mounts_ok. |
| any READY evidence (successful mount or SELinux hook) | `READY`; marker `process-executed` if that stage also accumulated executed evidence, otherwise `service-ready` | `service-ready` here means positive kernel readiness evidence of this row. For mount/policy rows it does not establish a binder service registration or completed Android userspace boot. |
| no READY/BLOCKED, at least one non-zero EXIT code | marker `service-crashed` (state `EXITED`; `crashed=1`) | An abnormal exit of a previously observed tracked startup group. Raw exit code can also be a non-zero ordinary exit status, not only a fatal signal. |
| no READY/BLOCKED, only clean EXIT evidence | state `EXITED`, marker `process-exited` | Clean exits are not counted as crashed. |
| only observed EXEC evidence | state `EXECUTED`, marker `process-executed` | Image-replaced process evidence only; never implies readiness. |
| no evidence, or only ignored `REGISTERED` probe-health rows | `UNKNOWN`, `unknown` | Missing evidence is not success. |

`crashed=N` is emitted independently as `exited_nonzero > 0`; a row can
therefore carry `crashed=1` while its displayed marker is `mount-blocked` or
ready/process-executed because those states have higher precedence. This is
intentional; counters disambiguate what marker hides. `mount-blocked` and
`process-exited` are additional separate markers beyond the requested list.

## Requested marker classes

| Requested class | Kernel view produced here |
|---|---|
| process executed | `process-executed` on executed `EXEC` rows, and on ready rows with executed evidence. |
| service registered | **not produced as a kernel claim.** The `service registered` row is `source=userspace-only`, `marker=unknown`. The string `service-registered` is not fabricated from `REGISTERED` probe health or from an exec heuristic. |
| service ready | `service-ready` on READY rows without executed evidence, such as positive SELinux init or a successful classified mount. `ready_evidence`/`mounts_ok` counters remain visible where exec evidence takes marker precedence. |
| service crashed | `service-crashed` for a tracked group exiting non-zero when no ready/blocked state outranks it; `crashed=1` is also separate. |
| unknown | `unknown` when no positive/negative evidence exists, including userspace-only service registration and unobserved stages. |

The shared `AOBS_KIND_REGISTERED` / `AOBS_REGISTERED` state is observer
registration health terminology. It must not be read as the requested
service-registration observation. Actual system service registration would
need trusted userspace evidence outside this kernel-only node; none is
invented or injected here.

## Bounds on what a row means

* `EXEC` covers only an allowlisted startup image/comm table, not all
  processes on the phone. An unlisted process legitimately stays unknown.
* `EXIT` is emitted only for a group leader whose TGID was inserted by an
  observed `EXEC`; the tracking table has 64 slots, never evicts, and counts
  overflows. Untracked threads/groups and children forked without their own
  matching exec produce no EXIT attribution. Thus `crashed=0` is not proof
  that no service ever crashed.
* MOUNT is a kretprobe return observation, not a security policy. Negative
  return sticky failure may be a harmless exploratory mount that init later
  retries. `path_mount` kretprobe `maxactive=32` can miss under extreme
  concurrency; those misses are not synthesized. Generic dm/UFS labels are
  heuristic as disclosed above.
* The wording of stage names is the existing P7 vocabulary. Positive exec,
  SELinux hook, or mount evidence is deliberately not upgraded to an
  assertion that a full Android userspace service became operational.
