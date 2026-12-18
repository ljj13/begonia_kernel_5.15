# begonia ION compatibility userspace acceptance test

Status: **built, ABI/layout host-verified, device run UNVERIFIED**.
The test is a freestanding (no libc, no NDK) raw-syscall program targeting the
legacy ION ioctl front-end in `drivers/dma-buf/heaps/begonia_ion_compat.c`.
It allocates only small temporary system/uncached buffers and frees them; it
does not program chargers, regulators, clocks, GPU or any other hardware.

## Files

| File | Purpose |
|---|---|
| `ion_compat_test.c` | Complete test: frozen UAPI, compile-time layout checks, test harness and device acceptance suite |
| `Makefile` | Host (`gcc`) and static aarch64 (`aarch64-linux-gnu-gcc`) builds plus qemu self-test |
| `prebuilt/ion_compat_test_aarch64` | Stripped static aarch64 ELF built from this source (about 28 KiB) |
| `README.md` | This document: coverage, run procedure, ABI notes, findings |

The binary is intentionally small and self-contained so it can be pushed to
`/data/local/tmp` and run without Android Bionic, `adb shell` toybox `ion` or
links. No actual random bytes or entropy-quality claims are involved; memory
is filled with a deterministic pattern.

## Build and host-side verification

```sh
make host          # build/ion_compat_test_x86_64, raw syscalls, still no libc
make aarch64       # build/ion_compat_test_aarch64 (needs aarch64-linux-gnu-gcc)
make self-test     # runs --self-test natively and under qemu-aarch64-static
```

Observed in the authoring environment:

* x86_64 `gcc -O2 -Wall -Wextra -Werror` freestanding static link: OK,
  `ELF 64-bit LSB executable, x86-64, statically linked, stripped`, 32216 bytes.
* `aarch64-linux-gnu-gcc` 13.3.0 with the same flags: OK,
  `ELF 64-bit LSB executable, ARM aarch64, statically linked, stripped`, 28456 bytes.
* `--self-test` host and `qemu-aarch64-static ... --self-test`: **pass=14 fail=0**
  on both ABIs.
* No-argument run on the host and under qemu has no `/dev/ion`; both exit 1 at
  D01 with the explicit `open returned -2 (ENOENT)` diagnostic. The device-only
  functional cases have **not** executed against a kernel and are UNVERIFIED.

No `-m32`/ARM32 compiler is installed here. The 32-bit compat ABI is frozen and
statically asserted in the same source, and a native LP64 run verifies that the
compat ALLOC request number is rejected with `ENOTTY` on the native path.
Executing an actual AArch32 process requires a 32-bit toolchain or the final
Android userspace and remains UNVERIFIED.

## Running once on the device (not performed in this round)

Prerequisites:

1. An image whose kernel includes `CONFIG_BEGONIA_ION_COMPAT=y` together with
   `CONFIG_DMABUF_HEAPS=y`, `CONFIG_DMABUF_HEAPS_SYSTEM=y` (and optionally the
   CMA heap), and the `/dev/ion` misc device registered at boot.
2. An executable location such as `/data/local/tmp`.

```sh
adb push prebuilt/ion_compat_test_aarch64 /data/local/tmp/ion_compat_test
adb shell chmod 755 /data/local/tmp/ion_compat_test
adb shell /data/local/tmp/ion_compat_test --self-test
adb shell /data/local/tmp/ion_compat_test
```

The exit status is 0 only when every non-skipped case passed. Output lines are
`[PASS] id description`, `[FAIL] id description` (with a `got ... expected ...`
detail line where useful) and `[SKIP] id reason`, ending in
`RESULT device: pass=N fail=N skip=N`.

### Important build-configuration finding

The v16 and v17 diagnostic images actually present in
`artifacts/dist_p3c7_v16_diag_20261218_213812/.config` and
`artifacts/dist_p3c8_v17_diag_20261219_000651/.config` have
`CONFIG_DMABUF_HEAPS=y` but `CONFIG_DMABUF_HEAPS_SYSTEM is not set` and no
`CONFIG_BEGONIA_ION_COMPAT` entry. The diagnostic Bazel target includes only
`begonia_gki_defconfig` and `begonia_gki_diag.config`; the vendor fragment that
enables the shim and system heap is attached only to the separate vendor target.
On those images `/dev/ion` is expected to be absent and D01 reports it clearly.
This is a configuration/build-target gap, not results from a device run.

## What the driver implements (source of truth for this test)

`begonia_ion_compat.c` is an ioctl compatibility front-end, not the old ION
allocator. Heap 0 is the upstream system DMA-BUF heap. Its native LP64 and
AArch32 compat ioctl tables expose only:

| Request | Native number | Compat number | Behaviour |
|---|---:|---:|---|
| `ION_IOC_ALLOC` | `0xc0204900` | `0xc0144900` | Validate, allocate from system heap, return positive handle; flags `CACHED_NEEDS_SYNC` allowed, unknown flags rejected; optional alignment must be power of two `<= PAGE_SIZE` |
| `ION_IOC_FREE` | `0xc0044901` | same | Drop handle reference; zero/double/unknown id `-EINVAL` |
| `ION_IOC_MAP` | `0xc0084902` | same | Export DMA-BUF fd (`O_CLOEXEC`) with a new reference |
| `ION_IOC_SHARE` | `0xc0084904` | same | Same export semantics on this driver |
| `ION_IOC_IMPORT` | `0xc0084905` | same | `dma_buf_get(fd)`, install new handle in calling client |
| `ION_IOC_CUSTOM` | `0xc0104906` | `0xc0084906` | No vendor custom commands; `-ENOTTY` |
| `ION_IOC_SYNC` | `0xc0084907` | same | Legacy flush: `DMA_BUF_SYNC_END | DMA_BUF_SYNC_RW` through `ION_IOC_SYNC` fd |
| `ION_IOC_HEAP_QUERY` | `0xc0184908` | same | Count/enumerate the single `ion_system_heap` entry (type 0, heap_id 0) |

`ION_IOC_CUSTOM` data is `{u32 cmd; unsigned long arg;}` — 16 bytes native
(`arg` at offset 8) and 8 bytes compat (`arg` at offset 4). The shim has no
custom command handler. `ION_IOC_SYNC` takes a native `ion_fd_data` on both
paths; the 32-bit compat handler converts it to native layout. Other compat
structs have the same field offsets as native because every field is fixed
width or a 32-bit handle/fd; `ion_heap_query` stays 24 bytes with the `u64`
pointer at offset 8 because 32-bit ARM EABI aligns 64-bit values to 8 bytes.

## Coverage in `ion_compat_test.c`

`--self-test` / `--abi-only` (14 checks, runs on host/qemu):

* sizes/offsets of native `ion_allocation_data` (32 bytes, handle at 24, pad at
  28), compat allocation data (20 bytes, handle at 16), `ion_fd_data`,
  `ion_handle_data`, native/compat `ion_custom_data`, `ion_heap_data` (52
  bytes), `ion_heap_query` (24 bytes), `dma_buf_sync`.
* exact native and compat ioctl request numbers and dma-buf ioctl numbers/flags.

Device suite (default, raw syscalls):

* **Open/enumeration:** `/dev/ion` O_RDWR|O_CLOEXEC, second client;
  `ION_IOC_HEAP_QUERY` count-only, enumeration name/type/heap_id/reserved
  fields, clamp count to one entry, reject zero count with non-NULL buffer,
  each reserved field nonzero, bad output pointer and NULL argument.
* **Allocation:** uncached (flags 0), cached with `CACHED|CACHED_NEEDS_SYNC`,
  `CACHED_NEEDS_SYNC` alone with alignment 256, non-page-multiple length
  4219 (rounds to two pages), positive handle checks. Rejections: zero length,
  zero/non-system heap masks, unknown flag bits 2 and 31, non-power-of-two
  alignment, alignment above `PAGE_SIZE`, alignment `U64_MAX`, NULL argument,
  and the huge lengths `U64_MAX`, `U64_MAX-(PAGE_SIZE-2)` and `2^63`, all above
  the driver's maximum and rejected before any allocator call.
* **Wrong ABI/unsupported:** native-size path rejects compat ALLOC number with
  `ENOTTY`; unknown ION number and `ION_IOC_CUSTOM` return `ENOTTY`.
* **Export/fd lifecycle:** MAP and SHARE descriptors, handle echo,
  close-on-exec on exported fds, `dup()` yields a distinct descriptor without
  close-on-exec, closing one reference preserves the others, double close
  gives `EBADF`, SYNC on closed fd gives `EBADF`, and closing all references
  releases the test buffers.
* **mmap and cache sync:** `mmap` of MAP, SHARE and dup descriptors; sync
  START/END around CPU writes across all three mappings; the complete 64 KiB
  buffer is checked word by word (deterministic pattern) through each mapping;
  mutations through SHARE are observed via dup and MAP mappings. Legacy
  `ION_IOC_SYNC` flush checked. Direction matrix covers READ, WRITE, RW with
  START/END; invalid flags 0, END-only, bit 3, low-byte `0xff` and all-ones
  return `EINVAL`; the buffer remains usable after rejected flags. Invalid
  legacy SYNC fds/arguments check `EBADF`, `EINVAL`, `EFAULT`.
* **DMA-BUF naming through exported fds:** `DMA_BUF_SET_NAME_B`, rename via
  `DMA_BUF_SET_NAME_A` on dup, oversize name `EINVAL`, NULL name `EFAULT`, then
  sync still succeeds.
* **Uncached cache maintenance:** separate MAP and SHARE mmaps; full page
  pattern written via uncached fd, sync START/END, legacy flush, verified
  through SHARE fd and SYNC READ path.
* **Page rounding:** requested 4219 bytes maps as two 4096-byte pages; bytes
  spanning page boundary and final byte at offset 8191 are checked through a
  separate SHARE export.
* **Import / second client:** `ION_IOC_IMPORT` of a cached dmabuf fd into a
  second open client, handle returned with input fd preserved, imported handle
  MAP'd, its mmap verified against existing pattern, imported handle freed,
  stale handle rejected, exported fd remains usable after handle free.
  Invalid imports: non-dma-buf `/dev/ion` fd `EINVAL`, bad fd `EBADF`, NULL
  `EFAULT`.
* **Release and lifetime:** a private buffer allocated on the second client is
  exported, mapped and written; closing the client fd with the handle still
  live exercises implicit release while the exported fd and mapping keep the
  buffer alive and intact. The original cached handle is freed while exported
  fds stay open; double free and stale MAP are rejected; a fresh mmap through
  the exported fd still verifies all data. Duplicate-fd ordering and invalid
  MAP/SHARE/FREE arguments are covered. Finally the test frees its own buffers
  and closes its descriptors.

### Explicit limitations / skips

* `N06`: this 5.15 tree has no `DMA_BUF_IOCTL_EXPORT_SYNC_FILE` (or
  `dma_buf_attach`/`map_attachment` userspace ioctl); the driver neither
  implements nor can userspace invoke sync-file export. No such ioctl is called.
* `N07`: dma-buf device attachment is a kernel-importer API. There is no
  userspace "attach" ioctl in this kernel/driver. Userspace-side sharing is
  exercised by ION MAP/SHARE, dup and ION IMPORT into a second client instead.
* The live cross-process/device DMA attachment path cannot be fabricated from
  userspace without a kernel importer; the test stays within `/dev/ion` and
  exported dma-buf fds.

## Compat (32-bit ABI) notes

The driver registers `begonia_ion_ioctl_compat` as `file_operations.compat_ioctl`.
The VFS dispatches AArch32 tasks there based on the task ABI, not on an
`in_compat_syscall()` test inside the ioctl. The compat handler accepts only the
32-bit command numbers and copies the 20-byte compat allocation structure
(`u32 len; u32 align; u32 heap_id_mask; u32 flags; s32 handle`) with
`copy_from_user`; the native handler does not accept that number. The 8-byte
compat `ion_custom_data` is translated to native layout for the common custom
path. `ION_IOC_FREE/MAP/SHARE/IMPORT/SYNC/HEAP_QUERY` and their structs are
layout-compatible between the two ABIs. The kernel source and these layout
assertions are verified; execution in a real AArch32 process is not.

## Hardening observation from source review (not changed by the test)

`begonia_ion_alloc_handle()` rejects `len == 0` and
`len > ~(size_t)0 - (PAGE_SIZE - 1)`, i.e. it accepts lengths up to
`U64_MAX-(PAGE_SIZE-1)`. The upstream `dma_heap_buffer_alloc()` page-rounds such
a near-maximum length without wrapping it to zero (for `len = max` the result
is still `max`), then enters the page allocator for an enormous size. That is
not a buffer overflow, but the driver has no practical upper bound and a
request just below the check could drive the allocator into severe memory
pressure rather than returning a quick error. The test deliberately does not
send such lengths on a device (it uses only values strictly above the driver
maximum, which the driver rejects before allocation). A future hardening patch
could reject lengths above a small policy cap or above the maximum order the
system heap can serve; this is reported to the lead for the driver owner.
