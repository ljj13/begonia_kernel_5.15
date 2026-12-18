# P3-F.3.1 — Keymaster / Microtrust TEEI 300 project port (begonia, MT6785)

> Owner: `tee` (subagent) · 2026-12-19 · kernel worktree `wt/tee` commit `10572e8321916990157b501905cab167950d53be`
> Project worktree: `wtp/tee` (this fragment, `scripts/tee_host_check.sh`, vendor config copy).
> Scope: public-source normal-world kernel side and evidence analysis only. No Bazel/kernel build, no device access, no push, no Secure World/preloader/LK/data modification.

## 0. Result in one page

- The v16 failure is a **userspace Keymaster HAL abort caused by a missing vendor TEEI kernel front-end**, not a missing HAL binary or shared library. The HAL ELF runs `main`, reaches its vendor TEE client and aborts with `Could not initialize TrustyKeymaster (-65528)`. `-65528` is `(int32_t)0xffff0008 = TEEC_ERROR_ITEM_NOT_FOUND` from the vendor GlobalPlatform client API, not a Linux errno and not an SMC status.
- On v16 the image predates this port and compiled no TEEI driver. Consequently the vendor client cannot find any `/dev/isee_tee0..9`; its `teec_open_dev()` loop returns `TEEC_ERROR_ITEM_NOT_FOUND`, the HAL treats that as fatal, and `vendor.keymaster-4-0-beanpod` is respawned and crashes five times in the captured pmsg. hwservicemanager never gets `IKeymasterDevice/default`; vold waits on `android.security.maintenance`; init blocks in `vdc keymaster earlyBootEnded`; Zygote/system_server never appear.
- The complete GPL-2.0 vendor TEEI 300 kernel driver from the actual 4.14 build was ported to 5.15, not just a skeleton: **88 new files, 27 `.c` / 52 `.h`, 14,010 lines of C/headers**, plus Kconfig/Makefiles and a defensive DT normalizer. It registers the stock device names and keeps the vendor ioctl ABI. Host check: all 27 objects compile with cached GKI clang flags and `ld.lld -r` links with only kernel/compiler-runtime references. **Not booted or full-kernel-built here.**
- The live v16-era vendor FDT (`logs/p3c3_fdt_live_now.bin`) already contains a live `/utos` (`microtrust,utos`, GIC_SPI 91/92 rising) and `/reserved-memory/soter-shared-mem` (`microtrust,shared_mem`, `no-map`, size/alignment `0xc00000`, `alloc-ranges` `0x40000000..0x90000000`). The early arm64 reserved-memory scan sees those original nodes before the begonia DT hook runs, so the soter pool binds normally; the hook is a no-op on this device and repairs later consumers only on a hypothetical broken DTB. No bootconfig, cmdline, LK/preloader or firmware change is required or permitted.
- Remaining external pieces are the closed Microtrust TEE OS/TA images in the secure partitions, the proprietary `/vendor` HAL, `libTEECommon.so`, `teei_daemon` and companion services, and the standard Android Keystore/Gatekeeper/Vold stack. They are untouched. Whether the closed daemon's INIT/UNLOCK handshake with this firmware succeeds on 5.15 is an on-device question, not established by host compilation.

## 1. Seven-layer status

| # | Layer | What exists / evidence | Source & ownership | v16 state | P3-F.3.1 action / status |
|---|---|---|---|---|---|
| 1 | Vendor Keymaster HAL (`android.hardware.keymaster@4.0`) | `/vendor/bin/hw/android.hardware.keymaster@4.0-service.beanpod`; init service `vendor.keymaster-4-0-beanpod`, class `early_hal`, user `system`, group `system drmrpc`. Registers alias `android.hardware.keymaster@4.0::IKeymasterDevice/default`. BuildId `10d715397e1a948ade28744128204785`. | Proprietary vendor ELF; absent from kernel/ref source trees; observed in p23 on-device inventory and v16 tombstones. | ELF present and executes `main+368`; aborts from its own fatal log after vendor TEE init returns `-65528`; five restarts. Not missing-binary/library. | Not modified (not ours, already installed by vendor). Kernel ABI kept compatible. |
| 2 | Userspace TEE client / daemon | HAL links `libTEECommon.so` (also `libkeymaster_portable.so`, `libkeymaster4.so`, etc.). Strings: `TEEC_InitializeContext`, `/dev/isee_tee%zu`, `TEE_IOC_VERSION failed`, `TEE_IOC_INVOKE/OPEN_SESSION failed`. Stock also runs `teei_daemon`; vendor init rc includes `microtrust_begonia.rc`, `microtrust.bp_kmsetkey_ca.rc`, `vendor.microtrust.hardware.{se,soter}@1.0-service.rc`. `libMcClient`/`libtrustonic` were not established as used here. | Proprietary vendor binaries, present on stock `/vendor`; no source in refs. | HAL has loaded and called the library; library returns `-65528`. `teei_daemon` is the intended `/dev/teei_config` INIT/UNLOCK client. | Untouched. Port gives it `/dev/isee_tee0..9`, `/dev/teei_client`, `/dev/teei_config` and helper nodes. Runtime handshake not yet tested on 5.15. |
| 3 | 4.14 Linux TEEI kernel driver | `sources/ref/begonia-dev_14.0/drivers/misc/mediatek/teei/300` (Microtrust 300, GPL-2.0): `tee_core/tee_shm/tee_shm_pool/tee_client_api`, `tee/soter`, `tz_driver`, `tz_vfs`, `tz_dcih`, `teei_fp`, `ut_keymaster`. Stock config `CONFIG_MICROTRUST_TEE_SUPPORT=y`, version `300`, TZ/VFS/FP/KEYMASTER/LOG on. | GPL-2.0 source available in vendor kernel tree. | **Not present in v16**: v16 predates the port; no TEEI object/symbol was built. Absence of readable runtime messages is consistent, but build history is the proof. | **Ported and committed** as `CONFIG_BEGONIA_TEEI`; host compile+partial link only. Main missing normal-world piece. |
| 4 | Device Secure World / TEE firmware / LK-preloader | Closed microtrust TEE OS, Keymaster/Gatekeeper TAs, secure image loading and keys. Live FDT has `/utos` and `soter-shared-mem`; stock 4.14 boots the same Android 16/BP2A system with TEEI nodes and `teei_daemon` running. | Closed, immutable vendor trust chain. | Not modified by v16 or this port. v16 logs cannot prove the TEE answered because no normal-world driver ran. | Untouched. Same bootloader flow should leave TEE alive; driver only forwards SMC to whatever firmware LK/preloader set up. **Not verified on 5.15.** |
| 5 | Android Keystore | `keystore2` pmsg lines at 08:00:10.139–10.146: SQLite logging, thread pool started, watching `apexd.status` then `sys.boot_completed=1`. | Android platform/APEX, proprietary/system, outside rebuild. | Process starts early but cannot reach a usable Keymaster-backed keystore; no system_server. | Not modified. Expected to recover only when layer 1 stops aborting. |
| 6 | Gatekeeper | Stock vendor init has `android.hardware.gatekeeper@1.0-service.rc`; trusty_ipc name in `/proc/devices` on stock although `CONFIG_TRUSTY=n`. No direct gatekeeper crash line found in readable v16 logs. | Vendor HAL proprietary; not in ported driver set. | Not reached / not diagnosed by v16 evidence; do not assume it has the same crash without a tombstone. | Never disabled or bypassed; untouched. |
| 7 | Vold / FBE | vold starts and registers, then repeats “waiting one second for `android.security.maintenance`”. init waits in `SVC_EXEC ... vdc keymaster earlyBootEnded`. No zygote, system_server or adb in capture. | Android platform + vendor fscrypt/keymaster integration; data untouched. | Boot is blocked before FBE can be unlocked normally; encrypted userdata is preserved. | No fscrypt/key/vold changes. Not expected to complete until Keymaster works. |

## 2. v16 evidence and exact failure layer

Logs (all under `/home/Fog/projects/begonia-gki-5.15/logs/p3c8/`): `console-ramoops-v16.bin` (88,306 bytes ramoops; bit-corrupted text, de-NUL/strings extraction yields 817 lines), `post_v16/pmsg-ramoops-0`, `post_v16/dmesg-ramoops-1`, `post_v16/stock_dmesg.txt`, `p25_work/v16_exp.log`. The eMMC-backed pmsg/console text is bit-rotted in places (punctuation/characters changed); the repeated stable tokens and whole backtraces below were checked across copies. `dmesg-ramoops-1` is not usable text; `stock_dmesg.txt` is stock-4.14 material, not v16.

### 2.1 hwservicemanager / init

- Console ~12.25 s: `init: Control message: Could not find 'android.hardware.keymaster@4.0::IKeymasterDevice/default' for ctl.interface_start from pid: 242 (.../hwservicemanager)`.
- vold then loops `Waiting 1 seconds for android.security.maintenance`; a lazy-start request cannot get the interface.
- init starts `vendor.keymaster-4-0-beanpod` (console ~15.05 s) and again on each respawn (e.g. ~20.06 s for pid 377).
- init blocks in `service 'exec 5 (/system/bin/vdc keymaster earlyBootEnded)'`, waiting growing from ~11 s to 18.1 s on pid 349. No Zygote/system_server in the readable capture. The absence of readable `teei`/`isee_tee`/`soter` messages is expected for v16 but is supporting, not primary, evidence: v16 was built before any TEEI Kconfig/code existed, so no TEEI driver could register `/dev/isee_tee0`.

### 2.2 pmsg tombstones (five cycles)

Extraction: `tr -d '\000' < post_v16/pmsg-ramoops-0 | strings -n 3`. Tombstone rows are emitted by crash_dump; each contains the crashed HAL's cmdline/pid. Wall-clock stamps `01-01 08:00:10.296`, `:15.174`, `:20.173`, `:25.179`, `:30.182`; dump pids 334/364/380/396/412, target HAL pids 321?/361/377/393/409 (first pid digit slightly corrupted). Stable content:

```
Cmdline: /vendor/bin/hw/android.hardware.keymaster@4.0-service.beanpod
signal 6 (SIGABRT), code -1 (SI_QUEUE), fault addr --------
Abort message: 'Could not initialize TrustyKeymaster (-65528)'
#00 pc ... /apex/com.android.runtime/lib64/bionic/libc.so (abort+156)
#01 pc ... /system/lib64/liblog.so (__android_log_default_aborter+12)
#02 pc ... /apex/com.android.vndk.v30/lib64/libbase.so (android::base::LogMessage::~LogMessage()+320)
#03 pc ... /vendor/bin/hw/android.hardware.keymaster@4.0-service.beanpod (main+368) (BuildId: 10d715397e1a948ade28744128204785)
#04 pc ... /apex/com.android.runtime/lib64/bionic/libc.so (__libc_init+12)
```

Fingerprint `Redmi/begonia/begonia:16/BP2A.250605.031.A3/OS3.0.305.0.WPLCNXM:user/release-keys`; uid 1000. pmsg also shows `keystore2` pid 320 initialising just before the first abort. The string “TrustyKeymaster” comes from the vendor HAL's borrowed log text; it does **not** mean this device uses Android Trusty or the upstream Trusty driver (stock has `CONFIG_TRUSTY=n`, and the same HAL links Microtrust `libTEECommon.so` and `/dev/isee_tee%zu`).

### 2.3 Decoding `-65528` and locating the failure

1. Linux errno candidates are `-2` ENOENT, `-6` ENXIO, `-19` ENODEV, `-13` EACCES; none is `-65528`. It is also not an `arm_smccc_smc` return status.
2. Vendor `300/common/include/tee_client_api.h:177`: `TEEC_ERROR_ITEM_NOT_FOUND 0xFFFF0008`. Zero-extended to 64 bits and printed as signed 32-bit: `0xFFFF0008 - 2^32 = -65528`.
3. Vendor `300/tee/tee_client_api.c`: `teec_open_dev()` (lines ~75–114) loops indices `0..TEEC_MAX_DEV_SEQ-1` (10) building `/dev/isee_tee%zu`, tries legacy kernel `filp_open`; `TEEC_InitializeContext()` (lines ~130–149) returns `TEEC_ERROR_ITEM_NOT_FOUND` when all opens fail. On stock the nodes are `/dev/isee_tee0` char major 246:0 `system:drmrpc` (p23 `ls -lZ /dev`), plus `/dev/teei_client`, `/dev/teei_config`, `/dev/teei_fp`, `/dev/tz_vfs`, `/dev/ut_keymaster`.
4. v16 kernel source (wt/tee base `666c5c889`) contains **no TEEI driver at all**; its image was built before the port. A 5.15 GKI cannot load the vendor 4.14 built-in driver; stock config built TEEI in, not as a loadable module. Therefore in v16 no kernel code allocates the `isee_tee` character region or creates `/dev/isee_tee0`.
5. `-65528` is produced in userspace by `libTEECommon.so` (on-device strings include `/dev/isee_tee%zu` and `TEE_IOC_VERSION failed`); the HAL logs that return as `Could not initialize TrustyKeymaster` and aborts from a libbase `LogMessage` destructor. We did not disassemble `main+368`; the return-site identification is source+string based, while the abort site is directly in the tombstone backtrace.

**Layer conclusion:** the first observed failing component is layer 1 (HAL), but the missing dependency it reports is the normal-world kernel front-end (layer 3). Layers 1 and 2 binaries/libraries are demonstrably present and executing. Layer 4 cannot be blamed from `-65528`, and the same Secure World works under stock flow. Layers 5–7 are downstream consequences: no Keymaster interface means vold/FBE and Android services cannot finish. This is not a claim that merely compiling the driver guarantees Keymaster; closed daemon/firmware and permissions still need runtime validation.

## 3. 4.14 source/dependency audit and what was ported

Vendor location: `sources/ref/begonia-dev_14.0/drivers/misc/mediatek/teei/300`. The vendor top Makefile enters only `$(CONFIG_MICROTRUST_TEE_VERSION)` (`"300"`) when `CONFIG_MICROTRUST_TEE_SUPPORT=y`. Counted tree including tests/UT: 18,841 lines `.c/.h`, 102 files; production sources are GPL-2.0. `tests/` and `ut_tester/` are not built for the product and were not copied. `tee/capi_proxy.c` is gated by `CONFIG_MICROTRUST_TEST_DRIVERS` and is not built; only `capi_proxy.h` is kept because `tee_core.c` includes it. `tz_driver/utr_tui_cmd.c` is not listed in the vendor `teei-objs` and includes `mach/mt_clkmgr.h`; it and its unused header were omitted. `tz_dcih/tz_dcih_test.c` *is* in the vendor `tz_dcih` Makefile for the VFS build and is kept.

| Vendor component | Files (built `.c`) | Public? | Ported? / role |
|---|---|---|---|
| UAPI/internal headers | `common/include/*.h`, `public/isee_kernel_api.h`, `tz_driver/include/*.h`, local headers | GPL-2.0 source | Yes, kept local under driver; vendor UAPI names/sizes unchanged for binary compatibility. Does not replace upstream `include/uapi/linux/tee.h`. |
| TEEC core + soter | `tee_core.c`, `tee_shm.c`, `tee_shm_pool.c`, `tee_client_api.c`, `soter/core.c`, `soter/call.c` | GPL-2.0 | Yes. `/dev/isee_tee0` char front-end, TEEC ioctls, dma-buf exported shared memory, soter in-kernel client and SMC dispatch. `tee_core` also contains the vendor in-kernel client API used by other vendor kernel modules. |
| tz_driver transport | `teei_client_main.c`, `fdrv.c`, `backward_driver.c`, `irq_register.c`, `notify_queue.c`, `teei_fp.c`, `teei_smc_call.c`, `tz_log.c`, `switch_queue.c`, `teei_keymaster.c`, `teei_cancel_cmd.c`, `teei_client_transfer_data.c`, `sysfs.c`, `teei_task_link.c` | GPL-2.0 | Yes, all 14. Platform driver `microtrust,utos`, IRQ handler, SMC world-switch queues, secure workqueue, kthreads, cpuhp, `/dev/teei_client`, `/dev/teei_config`, sysfs/log. |
| tz_vfs + tz_dcih | `vfsFun.c`, `fp_vendor.c`, `tz_dcih.c`, `tz_dcih_test.c` | GPL-2.0 | Yes, as hidden `CONFIG_BEGONIA_TEEI_VFS` default y. `/dev/tz_vfs` and Secure World VFS/DPI proxy. |
| teei_fp | `fp_func.c` | GPL-2.0 | Yes, hidden `CONFIG_BEGONIA_TEEI_FP` default y. `/dev/teei_fp`; supplies `__wait_spi_wq` referenced by sysfs. |
| ut_keymaster | `ut_keymaster.c` | GPL-2.0 | Yes, hidden `CONFIG_BEGONIA_TEEI_KEYMASTER` default y. `/dev/ut_keymaster`; supplies `keymaster_api_lock` referenced by main. |
| Tests / unbuilt vendor extras | `tests/*`, `ut_tester/*`, `capi_proxy.c`, `utr_tui_cmd.*` | GPL-2.0 but not product build | Omitted. |
| Firmware, TAs, HAL, libraries, daemon | outside kernel tree | Closed/proprietary | Not available and not modified. |

Why the helpers are not independent Kconfig options: the vendor product built all of them. `teei_client_main.c` references `keymaster_api_lock` from `ut_keymaster.c`; `tz_driver/sysfs.c` references `__wait_spi_wq` from `teei_fp/fp_func.c`. Disabling them would break the link, so `BEGONIA_TEEI_VFS/FP/KEYMASTER` are non-prompt and default y. The only user-visible symbol is `CONFIG_BEGONIA_TEEI`.

External kernel interfaces actually used by the production port: `arm_smccc_smc` via `<linux/arm-smccc.h>` (fast-call IDs `0xb4000080..84` in `teei_secure_api.h` plus raw IDs elsewhere; no MTK `mt_*` SMC wrapper), `dma_buf_export/fd/get/put`, dma-buf attachment mapping and sg tables, `gen_pool` (GENERIC_ALLOCATOR), `ioremap_cache`, `request_irq/request_threaded_irq` on the DT IRQ, workqueues, kthreads, `cpuhp_setup_state`, `sched_setscheduler_nocheck`, character device/class/sysfs/debugfs APIs. **No ION calls** (`CONFIG_BEGONIA_ION_COMPAT` is unrelated); no `get_user_pages`/`mmap_lock`; no clk/regulator/genpd/icc calls; no `request_firmware` call. MTK-only `met_drv.h` and `tee_sanity.h` dependencies were removed. `GENERIC_ALLOCATOR=y` and `DMA_SHARED_BUFFER=y` are already in the cached GKI config; Kconfig selects them defensively. There is no dependency on mainline `drivers/tee/optee` or `CONFIG_TEE`; those remain untouched and irrelevant to Microtrust. Vendor headers use TEE ioctl magic `0xa4` with vendor-specific structures, so they stay private under the driver directory and never enter `include/uapi`.

## 4. 5.15 API changes handled

All port changes relative to vendor 300, by file:

- `common/include/imsg_log.h`: `do_gettimeofday`/`struct timeval` -> `ktime_get_real_ts64`/`struct timespec64` for log timestamps.
- `common/include/tee_drv.h`: `struct tee_context` gains `bool kernel_client` (zeroed by kzalloc; only set for fds opened by the vendor in-kernel client).
- `tee/tee_client_api.c`: removed `get_fs()/set_fs(KERNEL_DS)` and direct `filp->f_op->unlocked_ioctl` with NULL checks in the kernel client; `__close_fd(current->files, fd)` -> `close_fd(fd)`; after `filp_open` the client calls `isee_mark_kernel_client(file)`.
- `tee/tee_core.c`: added exported `isee_mark_kernel_client()` and `tee_from_user()/tee_to_user()` wrappers: `memcpy` only when `ctx->kernel_client`, otherwise `copy_from_user/copy_to_user`. Every uaccess call in version/shm/session/invoke/cancel/close/supp/set_hostname paths was converted, including integer get/put and param arrays. Normal user ioctl contexts are never marked, so user-pointer checking remains. ARM64 `__flush_dcache_area` -> `dcache_clean_poc`; obsolete `MODULE_SUPPORTED_DEVICE` removed in soter core.
- `tee/tee_shm.c`: dropped vendor `dma_buf_ops` members `.map`, `.map_atomic`, `.kmap` and their NULL-returning helpers, which no longer exist in 5.15 `struct dma_buf_ops`; map/unmap/release/mmap and `dma_buf_export` remain. `remap_pfn_range` mmap path kept. Compiles against real 5.15 headers.
- `tz_driver/backward_driver.c`: `get_monotonic_boottime`/`do_gettimeofday`/`timespec`/`timeval` -> `ktime_get_boottime_ts64`/`ktime_get_real_ts64`/`timespec64`/`time64_t`.
- `tz_driver/include/teei_id.h`: removed `mt-plat/met_drv.h`; ARM64 cache clean/invalidate inline asm wrappers -> `dcache_clean_poc`/`dcache_inval_poc`.
- `tz_driver/tz_log.c`: removed absent `tee_sanity.h` and MTK sanity/tracing branches (always printk path); added `linux/panic_notifier.h`.
- `tz_driver/teei_client_main.c`: profiling `timeval` -> `timespec64`; FP guards use `CONFIG_BEGONIA_TEEI_FP`.
- `tz_vfs/vfsFun.c`: include `<uapi/linux/sched/types.h>` for `struct sched_param`.
- Makefiles: vendor option names -> `CONFIG_BEGONIA_TEEI*`; top adds `-Wno-error`; `tz_dcih` dropped vendor `-Werror` (diagnostic helper code has warnings); `DEBUG_DO`, `UT_DMA_ZONE`, `MTK_PLATFORM` flags retained from vendor (the first two are referenced; build-time `MTK_PLATFORM` macro is not referenced by ported sources). No behavioural change to ioctl numbering, structs, SMC IDs or device names.

## 5. Build wiring, config, DT and boot requirements

### 5.1 Kconfig / Makefile / config (in wt/tee commit `10572e832`)

- New `drivers/misc/mediatek/teei/Kconfig`: `config BEGONIA_TEEI` bool, `depends on ARM64 && OF`, selects `DMA_SHARED_BUFFER` and `GENERIC_ALLOCATOR`, default n; hidden `BEGONIA_TEEI_VFS/FP/KEYMASTER` depend on it and default y.
- New `drivers/misc/mediatek/teei/Makefile` builds `begonia_teei_dt.o`, `tee/`, `tz_driver/` under `BEGONIA_TEEI`; `tz_vfs/` + `tz_dcih/` under VFS; `teei_fp/` under FP; `ut_keymaster/` under KEYMASTER. Includes are private. Subdirectories have their own Makefiles.
- `drivers/misc/Kconfig`: one added line before `endmenu`: `source "drivers/misc/mediatek/teei/Kconfig"`.
- `drivers/misc/Makefile`: one added line `obj-$(CONFIG_BEGONIA_TEEI) += mediatek/teei/` (also restored final newline).
- `arch/arm64/configs/begonia_gki_vendor.config` (and its project copy `wtp/tee/kernel/src/arch/arm64/configs/begonia_gki_vendor.config`): appended comment plus **`CONFIG_BEGONIA_TEEI=y`**. No other config symbol is required from the lead. No bootconfig/cmdline change. No `BUILD.bazel` edit is needed in principle: `kernel_aarch64_begonia_vendor` already uses this fragment (`defconfig_fragments` at wt/tee `BUILD.bazel:1066`); Kbuild discovers the new directory once sources are synced into the Bazel source tree.
- Lead sync set: the four modified files above plus entire new `drivers/misc/mediatek/teei/` (88 files) from wt/tee into project `kernel/src/` (which currently has no `drivers/misc` overlay at all). `begonia_dt_compat.c` is concurrently edited by others: take only the CONFIG_BEGONIA_TEEI extern block, `need_teei/teei_changed/teei_err` variables, `need_teei` scan condition, normalize block after display fixup and `teei_changed` diag/no-op conditions from commit `10572e832`; no other lines were touched. `wtp/tee/kernel/src/arch/arm64/configs/begonia_gki_vendor.config` is already updated in this worktree commit.

### 5.2 DT binding and live values

Live FDT `/home/Fog/projects/begonia-gki-5.15/logs/p3c3_fdt_live_now.bin` was parsed with fdtget; vendor reference is `sources/ref/begonia-dev_14.0/arch/arm64/boot/dts/mediatek/mt6785.dts` plus driver declarations.

```dts
/ {
    utos {
        compatible = "microtrust,utos";
        interrupts = <0 91 1 0 92 1>;   /* GIC_SPI 91, 92; rising; IRQ index 0 used */
    };
    reserved-memory {
        soter-shared-mem {
            compatible = "microtrust,shared_mem";
            no-map;
            size = <0 0xc00000>;         /* live FDT: 12 MiB (secure video config) */
            alignment = <0 0xc00000>;
            alloc-ranges = <0 0x40000000 0 0x50000000>;
        };
    };
};
```

`/utos_tester` (`microtrust,tester-v1`) is also in live DT but only for the omitted unit-test driver. Binding: `platform_driver` `teei_probe` matches `microtrust,utos` and takes IRQ 0; soter's `RESERVEDMEM_OF_DECLARE(soter_shared_mem, "microtrust,shared_mem", ...)` records the no-map pool, which `teei_new_capi_init` registers with `NQ_CMD_REGISTER_SHM_POOL`; later `tee_shm` splits private/DMA-buf pools from it. The normal vendor camera config uses 2 MiB, this device's live FDT uses 12 MiB; do not overwrite it.

Timing caveat (important): `setup_arch()` calls `arm64_memblock_init()` before `begonia_dt_compat_early_fixup()`. `arm64_memblock_init()` already invokes `early_init_fdt_scan_reserved_mem()` -> `RESERVEDMEM_OF_DECLARE` on the original FDT. Therefore the hook cannot retroactively reserve a pool absent/disabled in the original DTB. On begonia both nodes are in the original FDT, so the early scan and later unflatten/platform probe see them; the normalizer reports no changes. New file `drivers/misc/mediatek/teei/begonia_teei_dt.c` (321 lines) is defensive: it checks/creates `/utos` with the live IRQ spec and checks/repairs `soter-shared-mem` (status, no-map, size/alignment/alloc-ranges) for later consumers. Its comments/Kconfig explicitly say a missing soter pool would fail closed (`reserved_mem == NULL`) and this late repair is not a substitute for a correct bootloader FDT. The tiny hook in `begonia_dt_compat.c` runs only when `CONFIG_BEGONIA_TEEI` and `begonia_teei_dt_needs_normalize()` is true, and logs `begonia-teei-dt` lines only on a change.

### 5.3 Boot initialization sequence (normal-world; no firmware download in this code)

- `subsys_initcall(tee_init)` allocates `isee_tee` char majors/class; `module_init(soter_driver_init)` needs the early reserved pool and registers soter transport; `module_init(teei_client_init)` registers `microtrust,utos` platform driver (probe maps/requests IRQ), creates `/dev/teei_client`, `/dev/teei_config`, workqueue/kthreads and cpuhp state; VFS/FP/keymaster initcalls create their nodes.
- Runtime boot is userspace-driven: closed `teei_daemon` writes `TEEI_CONFIG_IOCTL_INIT_TEEI` to `/dev/teei_config` -> `init_teei_framework()` performs stage-1 SMC, checks soter error, sets up NQ/transfer buffers and capi pool, then waits on the boot decrypt lock; `TEEI_CONFIG_IOCTL_UNLOCK` releases it. Keymaster API semaphores are released in that flow. The port contains no TEE binary and does not write preloader/LK/TEE partitions. Any secure image that userspace hands to the firmware remains the vendor daemon's existing business.
- Since LK/preloader are unchanged and stock boots this vendor userland with TEE alive, the expected delta is only the 5.15 normal-world driver. That expectation must be checked on hardware; v16 itself did not run this code.

## 6. Verification performed and limits

- Tooling: cached GKI prebuilt clang (`clang-r487747c`), real generated config headers and cached `drivers/leds/.led-class.o.cmd` flags from `sources/gki/out/cache_A4/last_build/common`, swapped to wt/tee. Not a Bazel/kernel build; no archive linked into vmlinux. Reproduce: `bash scripts/tee_host_check.sh` (env overrides in header; outputs under `/tmp/begonia-teei-host-check`).
- Final result at commit `10572e832`: **27/27 objects compiled**, 4 non-fatal warnings from vendor code while real `-Werror` is neutralized by subdir `-Wno-error`: `switch_queue.c` IMSG_TAG redefinition + unused `s`; `teei_smc_call.c` IMSG_TAG redefinition; `teei_client_main.c` undefined `CONFIG_MICROTRUST_TZ_DRIVER_MTK_BOOTPROF` in `#if`. `ld.lld -r` -> `teei_all.o`: text 90,847, data 4,416, bss 1,310 bytes; **143 unique undefined symbols**, all kernel/compiler-runtime references (printk, kmalloc, SMC, dma-buf, gen_pool, IRQ/workqueue, CFI/UBSAN/KASAN instrumentation, etc.). No missing TEEI-internal symbol. `close_fd`, `init_wait_entry`, `send_sig`, `gic_nonsecure_priorities` exist in the kernel tree; `close_fd` is built-in only (fine for this in-tree bool), and CFI/KASAN references depend on GKI sanitizer config. Host compilation cannot replace the final link.
- `begonia_teei_dt.c` was compiled as part of the 27; its logic was checked against live fdtget values. It was not executed in-kernel. The driver was not loaded on any device and `scripts/tee_host_check.sh` was not wired into Bazel.
- Deliberately not done: key extraction, attestation spoofing, Gatekeeper/Keymaster bypass, disabling fscrypt/vold, modifying userdata, flashing or touching device/TEE/preloader/LK. No original encrypted data or credentials were read or changed.

## 7. Remaining blockers / risks / next device checks

1. **Closed userspace/firmware integration is the main residual risk.** GPL source is complete for the product kernel side, but Microtrust TEE OS/TA images and vendor `/vendor` binaries have no source. The kernel ABI, node names and call protocol were preserved, yet daemon timing, SMC acceptance and TA responses on 5.15 are unverified.
2. **SELinux/ueventd and dynamic majors.** Stock nodes had fixed-looking majors (e.g. isee_tee 246:0) from stock build; this port uses `alloc_chrdev_region`/`device_create` dynamic majors like vendor source. Device names match, so ueventd path/major rules should apply, but vendor policy could encode major numbers; check `ls -lZ /dev/isee_tee* /dev/teei_* /dev/tz_vfs /dev/teei_fp /dev/ut_keymaster` and avc denials on first boot.
3. **Kernel-client uaccess replacement** is the largest semantic code change. User ioctls still use copy_from/`to_user`; only the vendor in-kernel TEEC client (`filp_open` + ioctl) gets memcpy. Must exercise Keymaster and any in-kernel TEEI clients on device. No `get_user_pages` or mmap-lock path exists in this driver.
4. **Full build/link and instrumentation flags.** Cached-clang host objects are strong syntax/flag evidence but not the Bazel result. Warnings are tolerated via `-Wno-error`; if a higher build layer appends `-Werror` after subdir flags, clean the four vendor warnings. Sanitizer calls in objects are expected under GKI; verify the final vmlinux link.
5. **DT early order** described above: no issue on begonia's live FDT; do not deploy on a DTB lacking the original reserved node expecting the hook to fix early allocation.
6. Suggested first vendor-image run (lead, serial/pstore since adb was absent): look for boot marker/diag `begonia-teei-dt` only if changed (silent no-op on stock DT is expected), `dmesg | grep -Ei 'teei|isee|soter|tz_drv|microtrust'`, `/proc/devices`, `/dev` nodes, then `vendor.keymaster-4-0-beanpod` start/exit and pmsg for the old abort. Absence of `-65528` plus successful hwservicemanager registration would be the first confirmation; any new SMC hang/panic must be treated as a firmware-protocol/runtime port defect and debugged without altering Secure World. Success of this layer still does not prove FBE unlock or full boot; those depend on downstream Keystore/vold behavior and are outside this change.