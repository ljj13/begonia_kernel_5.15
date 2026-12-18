# P3-G.1.3 — Mali-G76 (MT6785) 5.15 feasibility and port matrix

**Verdict: BLOCKED / NOT READY for hardware acceleration on 5.15 GKI.** No Mali
kbase or Panfrost device enablement was made. The vendor kernel driver exists
locally (GPL kernel source, 4.14), but it is a roughly 107k-line Arm kbase DDK
deeply adapted to MediaTek GED/GPufreq/power/thermal. No 5.15-compatible kbase is
present in the local trees. Mainline Panfrost source is present but disabled; it
is not ABI-compatible with the stock Android vendor graphics stack and lacks the
MT6785 GPU clock/power-domain integration in this branch. Driving the GPU is not
a safe bring-up step without a verified power/clock/DVFS design and matching
userspace. **Recommendation: keep GPU disabled this round.**

## Evidence roots and abbreviations

- `V` = `sources/ref/begonia-dev_14.0` (vendor Android 14 source, Linux 4.14).
- `M` = `V/drivers/misc/mediatek/gpu/gpu_mali/mali_bifrost/mali-r25p0/drivers/gpu/arm/midgard` (360 files, ~107,213 lines of C/headers).
- `K` = `/home/Fog/projects/wt/power` (Linux 5.15.216 GKI worktree, branch `wt/power`, base `666c5c889`).
- `A` = `/home/Fog/projects/begonia-gki-5.15/artifacts/dist_p3c8_v17_diag_20261219_000651/.config` (built v17 diag candidate, read-only survey).
- `D` = `/home/Fog/projects/begonia-gki-5.15/logs/p3c3_fdt_live_now.bin` (live FDT, 252393 bytes; inspected with the project FDT probe).
- Line numbers below are from the inspected revisions. `V` is read-only reference material; nothing there was modified.

## 1. What the vendor implementation is

- **Selected driver:** `V/drivers/misc/mediatek/gpu/gpu_mali/Makefile:14-18` chooses the `mali_bifrost` family for this build and descends into the configured Mali directory. The bifrost Makefile selects the arm64 platform build and passes the Mali version/release strings. The built candidate path is `mali-r25p0`.
- **Release identity is MTK-patched and internally inconsistent at string level:** `M/Kbuild:27` has `MALI_RELEASE_NAME ?= "r26p0-01eac0"`, while `M/Kbuild-mtk-custom-env:1` prints “building r25p0 DDK” and `M/Kbuild:188-189` includes `platform/$(MALI_PLATFORM_DIR)/Kbuild`. The directory/version choice, DDK release string and MTK customization therefore must not be conflated. A port must pin one exact source snapshot and ABI, not rely on “r25/r26” nomenclature.
- **Build switches:** `M/Kbuild:45` takes the platform name from `CONFIG_MALI_PLATFORM_THIRDPARTY_NAME`; `M/Kbuild-mtk-custom-env:9-10` sets the third-party platform from `CONFIG_MTK_PLATFORM`; `:31` adds `-DENABLE_COMMON_DVFS` for `CONFIG_MTK_GPU_COMMON_DVFS_SUPPORT`; `:34` adds `-DMTK_GPU_BM_2` for MT6785. These are vendor Kbuild fragments, not upstream 5.15 kbuild.
- **Proprietary platform glue is not optional in this tree:** `M/platform/mt6785/mali_kbase_config_mt6785.c` includes `ged_dvfs.h:35`, `mtk_gpufreq.h:36`, `mtk_gpu_power_sspm_ipi.h:39`; its `pm_callback_power_on_nolock` calls `mt_gpufreq_power_control_enable(true,true,true)` at `:128` (BUCK/MTCMOS/SWCG/BG3D), writes several MFG registers around `:59,:63,:145`, restores frequency via `mtk_set_mt_gpufreq_target(g_curFreqID)` at `:156`, notifies GED at `:164` and calls `mtk_notify_gpu_power_change(1)` at `:167`. Power-off reads GED state at `:213` and calls `mt_gpufreq_power_control_disable(true,true,true)` at `:229`. Dropping this into 5.15 without those subsystems is not a build or runtime option.
- **GPufreq is a separate large MTK driver:** `V/drivers/misc/mediatek/base/power/mt6785/mtk_gpufreq_core.c` matches `"mediatek,mt6785-gpufreq"` (`:189-190`), registers platform driver `"gpufreq"` (`:193-200`), probes at `:3461`, and initializes via `module_init(__mt_gpufreq_init)` (`:3569`). Its header `mtk_gpufreq_core.h:20-62` lists GPU OPP frequencies from 900000 kHz down to 270000 kHz, `:64+` lists voltage-table entries, and core `:143-187` holds the GPU OPP array. Silicon segment selection reads efuse index 30 (`:3374-3393`); regulator/PMIC, aging, thermal and PBM limits are involved. These are calibrated, board-specific power decisions that must not be guessed or enabled blindly.
- **No upstream kbase interface:** kbase uses its own internal userspace ABI definitions in `M/mali_kbase_ioctl.h` (e.g. `KBASE_IOCTL_VERSION_CHECK` `:48`, `SET_FLAGS` `:60`, `MEM_ALLOC` `:124`, `GET_DDK_VERSION` `:257`, `MEM_IMPORT` `:480`). No exported `include/uapi/.../mali` header was found; the header is consumed by the vendor DDK/userspace build. Vendor runtime GPU identity is read from hardware (`M/mali_kbase_gpuprops.c:135` stores `regdump.gpu_id`, `:172-201` decodes core props), so the kernel config does not hardcode a “G76” model string. The live DT and product identify the silicon as Mali-G76; the vendor Kconfig help text is legacy “Midgard” wording even though this tree includes Bifrost support.

## 2. Matrix

| Item | Vendor 4.14 evidence (path:line) | 5.15 status | Required action | Risk / blocker |
|---|---|---|---|---|
| Kernel driver availability | `M/Kbuild:27`, 360 files/~107k lines | No kbase driver in `K/drivers/gpu`; only `drm/panfrost`, `drm/lima`, `drm/arm/malidp` | Choose either a careful vendor-kbase port or an open-source Panfrost stack; no third option present | kbase is a large out-of-tree port with Android/MTK dependencies; Panfrost cannot serve stock vendor blobs |
| Exact release identity | r25p0 path vs `MALI_RELEASE_NAME "r26p0-01eac0"` (`M/Kbuild:27`) vs custom-env “r25p0” (`:1`) | No matching kbase imported | Freeze an exact snapshot, record hashes and userspace ABI version handshake | Wrong ABI → `KBASE_IOCTL_VERSION_CHECK` failures or memory/job corruption |
| Kbuild integration | `M/Kbuild:45,:188-189`; `Kbuild-mtk-custom-env:9-10,:31,:34`; `M/platform/mt6785/` | 5.15 kbuild has no `CONFIG_MALI_BIFROST`/`MALI_MIDGARD` symbol in `K` | Write new Kconfig/Makefile only together with a real port; keep disabled | A skeleton with no compiling implementation breaks the serial build; not added |
| GPU DT node | `V/arch/arm64/boot/dts/mediatek/mt6785.dts:3019-3035`: `mali@13040000`, `reg=<0 0x13040000 0 0x10000>`, 5 interrupts GIC_SPI 309–313 LEVEL_LOW names `GPU,MMU,JOB,EVENT,PWR`; live `D` `/mali@13040000` compatible `mediatek,mali`,`arm,mali-midgard`,`arm,mali-bifrost` | No `mediatek,mali`/`mt6785` GPU platform driver binds it | Add an upstream-style GPU node (e.g. `arm,mali-bifrost` for Panfrost) with clock/power references only after provider exists | Vendor compatible strings are not a mainline binding; live FDT would need normalize/compat handling |
| Register/interrupt resources | DTS `:3019-3035`; live `D` `mali@13040000` reg + `interrupt-names` | No consumer in `K` | Map with `devm_platform_ioremap_resource`/OFP mapping and request IRQs in the chosen driver | Wrong IRQ ordering or power state → bus hangs/timeouts; unverified hardware |
| GPU ID / features | `M/mali_kbase_gpuprops.c:135,:172-201` reads and decodes `gpu_id` | Panfrost also discovers GPU model at runtime | Verify probed GPU ID matches G76 and supported feature list | No hardware run; unknown whether a particular Panfrost release handles this exact G76 variant |
| Userspace GLES/Vulkan/gralloc ABI | Vendor userspace binaries are not in the inspected kernel-source trees. Kernel evidence: kbase ioctl ABI `M/mali_kbase_ioctl.h:48,60,124,257,480`; dmabuf import `M/mali_kbase_mem_linux.c:1334-1338`; CPU map/cache flow at `:1127,:1152` | Stock vendor libGLES/Vulkan/gralloc are built against vendor kbase, not Panfrost. No replacement Mesa/gralloc stack is built or present in this workstream | For stock Android GPU: preserve kbase ABI. For Panfrost: integrate Mesa Panfrost + gralloc/dmabuf allocation and Android EGL/Vulkan loader changes, then validate | Highest-level blocker: a kernel that probes is useless if SurfaceFlinger/GLES/Vulkan cannot allocate and submit through the expected UAPI |
| DMA-BUF / memory import | `M/mali_kbase_mem_linux.c:1334 dma_buf_get(fd)`, `:1338 dma_buf_attach`, `:1127 dma_buf_map_attachment`, `:1152` sg checks, `:1026,:1055` attach paths | 5.15 dma-buf/heaps exist; our ION compat test targets they exist. kbase 4.14 dma-buf ops need API porting | Audit dma-buf move_notify/map/unmap callbacks, sg-table and mmap/VMA changes across 4.14→5.15 | Lifetime/refcount or cache-maintenance bugs → memory corruption or display artifacts; must be tested with gralloc workloads |
| GPU MMU / IOMMU | Kbase tree has its own MMU; grep found no `iommu`/`smmu` use in `M` Kconfig/Kbuild/source; DT has GPU MMU interrupt and no mali iommu phandle | Panfrost selects `IOMMU_IO_PGTABLE_LPAE` (software page-table allocator) and uses GPU MMU; no MT6785 MDP/IOMMU provider needed for that path, but no GPU MMU bring-up exists in `K` | For kbase: port its MMU code. For Panfrost: validate GPU page-table setup and fault handling | Unverified page-table format/clocks; faults can hang GPU or corrupt memory; system SMMU integration unknown |
| Clocks | Vendor gpufreq `mtk_gpufreq_core.c:3461,:3569` and header OPP tables; DT mux/PLL gates `mt6785.dts:3037-3061` | `K/drivers/clk/mediatek/clk-mt6785.c` is a large project-added bring-up file (3516 lines) containing MFG PLL register definitions and `mfgcfg_base`, but GPU provider completeness and binding are unverified. No vendor GPufreq port | Expose *reviewed* MFG source/parent/gates as CCF clocks and reference them from a normalized GPU node | Clock parent/rate mistakes during early port can hang the bus or overclock; display bring-up does not prove GPU clock tree |
| Regulators / GPU voltage | Vendor `mt_gpufreq_core.c` OPP/voltage tables (`header:64+`, `core:143-187`) and PMIC info; `mali_kbase_config_mt6785.c:128` enables BUCK etc | No MT6785 GPU OPP/regulator coupling in `K`; mainline MT6359 regulator exists for basic rails only | Derive exact rail names/supplies from vendor schematics/DT and mainline regulator provider; add OPP table | Wrong voltage → instability or hardware damage; vendor voltage table is silicon-segment/efuse dependent (`core:3374-3393`). Do not guess or enable blindly |
| MTCMOS / power domains | DT clock-names include `mtcmos_mfg_async`, `mtcmos_mfg`, `mtcmos_mfg_core0..core3` (`D`; `mt6785.dts:3037-3061`); `mali_kbase_config_mt6785.c:128,:229`; hw calls SGX/MFG power | `K/drivers/soc/mediatek` contains generic pm-domains/scpsys plus project partial mmsys/pmic-wrap; no MT6785 GPU SCPSYS table found | Port/validate MT6785 MFG power-domain sequences (async/MFG/core0-3) and attach to GPU device with runtime PM | Powering GPU cores in wrong order or without isolation can hang SoC; vendor GED/SSPM sequencing is proprietary. Blocker for both kbase and Panfrost |
| DVFS / devfreq / thermal | `M/Kconfig:58-69` `MALI_DEVFREQ` depends on `PM_DEVFREQ`, default y; `Kbuild-mtk-custom-env:31` common DVFS; gpufreq tables and thermal/PBM limits | No GPU devfreq/thermal cooling integration for MT6785 | After static bring-up, add mainline devfreq/OPP and thermal cooling with conservative, verified limits | Over-temperature/over-voltage; vendor uses GED/SSPM and calibrated tables. Out of scope until basic GPU works reliably |
| GED / GPU scheduling / proprietary IPC | `mali_kbase_config_mt6785.c:35,:39,:164,:167,:213`; GED headers in vendor tree | Not ported; not present in `K` | Port would have to replace GED/SSPM hooks with mainline kbase power management or port those MTK subsystems | Large hidden dependency, not just the kbase directory |
| Mainline Panfrost source | Not vendor; `K/drivers/gpu/drm/panfrost/Kconfig` | Present: `DRM_PANFROST` tristate “Mali Midgard/Bifrost”, depends on DRM, ARM/ARM64/COMPILE_TEST, MMU; selects DRM_SCHED, IOMMU_SUPPORT, IOMMU_IO_PGTABLE_LPAE, DRM_GEM_SHMEM_HELPER, PM_DEVFREQ, DEVFREQ_GOV_SIMPLE_ONDEMAND; help mentions Bifrost G3x/G5x/G7x. `A:4042` has `# CONFIG_DRM_PANFROST is not set` (`DRM_LIMA` also unset at `:4041`) | If pursuing open stack: enable as a build candidate only after clock/power-domain/regulator providers exist and with replacement Mesa userspace | Mainline driver is not a drop-in for Android vendor graphics; no device verification; enabling without power providers is useless and may increase attack surface/image |
| Other local reference trees | `sources/ref/xiaomi-begonia-dev_aosp-13`, `xiaomi-begonia-dev_fifteen`, `xiaomi-mt6785-dev_lineage-24.0` | AOSP-13/fifteen expose the same mali_bifrost candidate directory set (r14p0…r25p0); lineage-24.0 does not contain that same path. All have kernel Makefile VERSION=4. No newer 5.15 kbase found | None from these trees; they do not remove the porting work | No ready-made modern kbase in environment; web retrieval would introduce license/version/provenance work and was not needed for this verdict |
| In-tree config cleanliness | Vendor uses many `CONFIG_MALI_*`/`MTK_GPU_*` symbols not in 5.15 | No Mali symbols added; `K` has no GPU platform data header changes | Keep default disabled; do not add a non-functional `CONFIG_MALI_BIFROST` skeleton | False impression of support and potential build breakage avoided |

## 3. Port paths considered

### A. Port vendor Mali kbase r25p0 snapshot to 5.15 (preserves stock blob ABI)

Only path that could in principle keep the existing Android GLES/Vulkan/gralloc
blobs unchanged, because they speak the kbase ioctl ABI. It is a real port, not a
Kconfig flip: 360 files/~107k lines must move from 4.14 to 5.15 kernel APIs
(dma-buf, mmap/VMA, fault handling, sync/fence, shrinkers, workqueues, devfreq,
power management), strip or replace MTK GED/SSPM/proprietary power callbacks, and
add correct CCF clocks, regulators, MTCMOS domains, OPP/DVFS and thermal only after
register-level review. Hardware validation would be mandatory and risky. No such
port was attempted here.

### B. Import a newer Arm kbase release with existing 5.15 support

No such source is present in the environment; the newer local vendor reference
trees still only offer 4.14-era kbase. It would also still require the same MT6785
platform integration and DDK/userspace ABI matching. Not locally actionable.

### C. Enable mainline Panfrost plus open-source userspace

Panfrost in `K` already lists Bifrost support including G7x. It is the cleanest
long-term upstream direction, but requires (1) reviewed MFG clock and power-domain
providers, (2) a GPU DT node with mainline binding and supplies, (3) Mesa
Panfrost/panvk and an Android gralloc/EGL/Vulkan stack that can allocate and share
dmabufs without vendor kbase, and (4) substantial hardware validation. Stock
vendor graphics libraries will not automatically work with it. Suitable as a
future research track, not a bring-up quick win.

### D. Status quo (recommended this round)

Leave `DRM_PANFROST`/`DRM_LIMA` disabled, add no kbase code and no GPU power/freq/
thermal writes. Continue CPU-only bring-up. This avoids risking board hangs or
damage from guessed GPU power sequences while the display/touch/USB path matures.

## 4. Artifacts and status

- This matrix is the deliverable for P3-G.1.3.
- No Kconfig/Makefile skeleton, platform-data header, DTS change, or binary was
  added: a skeleton without a compiling implementation would be dead code and
  could confuse the serial build; any functional enablement would require the
  missing clock/power design and would violate the “do not change GPU voltage/
  frequency/power-domain/thermal management blindly” constraint.
- **Verified:** vendor source presence/layout, release string discrepancy, MTK
  proprietary hooks, vendor DTS and live FDT properties, mainline Panfrost
  presence and disabled config state, absence of a 5.15 kbase port in local trees.
- **Unverified / blocked:** actual G76 feature discovery, any GPU register write,
  MFG clock/power sequence, regulator/OPP selection, IOMMU/MMU fault behavior,
  userspace compatibility, performance/thermal behavior. No device experiment was
  performed and no GPU code was built or booted.
