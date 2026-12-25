# P7 host tests and object compile — result summary

All commands ran in the WSL Ubuntu workspace, offline. Final runs were made
after the last source edit (classifier comments in the shared core header
changed; no behavior changed). No device operations, full kernel build, or
outer-WS commit were performed.

## Observer event core — `tools/android_obs_test`

`make -C tools/android_obs_test run` rebuilt the C11 test with
`-Wall -Wextra -Werror -pedantic` against
`common/drivers/soc/mediatek/begonia_android_obs_core.h`.

```
android_obs_test: checks=2322 failures=0
ANDROIDOBSTEST_PASS
```

Exit code 0. Raw output: `host_android_obs_test.txt` in this evidence
directory. The test suite covers event encode/decode and checksum rejection,
field validation, ring fill/wrap and overwritten-record handling, bounded
truncation of comm/name and NUL handling, mount/exec classification
including the heuristic dm/UFS cases, separate executed/ready/crashed/
unknown/blocked/exited marker classes, REGISTERED probe health not folding
into service registration, lifecycle first/last/count and overflow behavior,
and the shared UDC action vocabulary. This is host logic evidence; it is not
a kernel boot or probe-runtime trace.

## UDC helper — `tools/udc_arbiter_test`

`make -C tools/udc_arbiter_test run` rebuilt and ran the normal dynamically
linked C11 helper test using temporary fake trees under `/tmp`.

```
udc_arbiter_test: checks=685 failures=0
UDCARBITERTEST_PASS
```

Exit code 0. All fifteen named tests print `ok`; exact matrix and outputs
are in `udc_arbitration.md`, `host_udc_arbiter_test.txt`.

`make -C tools/udc_arbiter_test run-static` rebuilt the libc-only helper and
test with `-static` and ran it against fresh fake trees.

```
udc_arbiter_test: checks=685 failures=0
UDCARBITERTEST_STATIC_PASS
```

Exit code 0. All fifteen named tests print `ok`; raw output:
`host_udc_arbiter_test_static.txt`. Neither run touched real sysfs,
configfs, a UDC, or any USB gadget.

## Object compile — final observer TU

Replayed the saved GKI arm64 command from the neighbouring generated command
file, with prebuilt clang 17.0.2 (`clang-r487747c`). The exact command hash,
compiler version, flags, timestamps, source/header/object SHA-256 and byte
counts are captured in `object_compile_evidence.txt`. Result:

* exit code `0`; zero stdout/stderr bytes (no warnings or errors);
* `--target=aarch64-linux-gnu`, `-O2`, GNU89, CFI/thinLTO and
  `-Wframe-larger-than=2048` enabled in the replayed command;
* final object is LLVM IR bitcode, 272432 bytes, SHA-256
  `04ef7b8947702684ccd65443381f92df93f05b6427487c3a39c41afdf1d450ab`;
* final runtime C is 684 lines / 24601 bytes, LF; shared core header is 757
  lines / 24615 bytes, LF;
* only this translation unit was compiled. Kconfig, Makefile, platform
  fragment edits and `init.c` were not built into an image; no link or
  device behavior is claimed.

Raw empty compiler log: `object_compile_observer.log`. Object path in the
pre-existing GKI output cache:
`sources/gki/out/cache/d06f857f/common/drivers/soc/mediatek/begonia_android_obs.o`.
