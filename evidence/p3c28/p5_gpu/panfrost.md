# P5 — Panfrost assessment for MT6785 / Mali-G76 (build-only)

No Panfrost Kconfig, DT, defconfig or source was changed. This assesses the existing
upstream driver in `sources/gki/common/drivers/gpu/drm/panfrost` against the live FDT
and the vendor kbase target. No runtime probe/render was attempted.

## 1. What the tree supports

- `drivers/gpu/drm/panfrost/Kconfig` defines `DRM_PANFROST`, tristate
  “Panfrost (DRM support for ARM Mali Midgard/Bifrost GPUs)”. It depends on `DRM`,
  `ARM || ARM64 || COMPILE_TEST`, `!GENERIC_ATOMIC64`, `MMU`; it selects `DRM_SCHED`,
  `IOMMU_SUPPORT`, `IOMMU_IO_PGTABLE_LPAE`, `DRM_GEM_SHMEM_HELPER`, `PM_DEVFREQ`,
  `DEVFREQ_GOV_SIMPLE_ONDEMAND`. Help text: “DRM driver for ARM Mali Midgard (T6xx,
  T7xx, T8xx) and Bifrost (G3x, G5x, G7x) GPUs.” The Kconfig has no MTK-specific
  gate; Valhall is not in that stated support list. This is Linux's upstream DRM
  driver, not the vendor kbase.
- `panfrost_drv.c:667` matches generic `"arm,mali-bifrost"` with `default_data`.
  Other matches include explicit Midgard/Bifrost part names and mt8183-specific data
  (`:652-669`); there is no MT6785 entry. `:684` installs `.of_match_table = dt_match`.
- The **live vendor FDT already lists** the GPU
  (`evidence/p3c28/p4_regulator/live_fdt.dts:4851-4856`) as compatible
  `"mediatek,mali","arm,mali-midgard","arm,mali-bifrost"` at `0x13040000`, size
  `0x10000`, with interrupts GPU `0x135`, MMU `0x136`, JOB `0x137`, EVENT `0x138`,
  PWR `0x139`. Thus OF matching would accept the generic `arm,mali-bifrost` entry,
  but that alone does not initialize hardware. Compatible strings overstate both
  families; the actual SoC is Mali-G76.
- Midgard vs Bifrost naming: G76 is **Bifrost**, a G7x family member. The vendor
  kbase is called “Midgard” (architecture of its r26p0 kernel driver) and supports
  G76; this does not make the GPU itself a Midgard T-series part. Panfrost is a
  separate GPL Linux driver with Midgard T and Bifrost G model tables.
- `panfrost_gpu.c:185-208` model table explicitly includes Midgard T600/T620/T720/
  T760/T820/T830/T860/T880 and Bifrost G71/G72/G51/**G76 id `0x7001`**/G52/G31.
  `:256-276` reads `GPU_ID`, splits model/revision and compares against that table.
  For real silicon reporting ID `0x7001`, G76 is in the supported model list in this
  source. This is source-level identification, not evidence that this MT6785 bin
  renders correctly. No reading of GPU_ID or runtime test occurred.

## 2. Conditions for Panfrost on this MT6785

1. **Build enablement, deliberately absent today.** Out config has `CONFIG_DRM=y`
   (line 3880), `CONFIG_DRM_GEM_SHMEM_HELPER=y` (3895), `CONFIG_MMU=y` (289),
   `CONFIG_IOMMU_SUPPORT=y` (5499), `CONFIG_IOMMU_IO_PGTABLE_LPAE=y` (5505),
   `CONFIG_PM_DEVFREQ=y` (5624), `CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND=y` (5629).
   But line 4064 is `# CONFIG_DRM_PANFROST is not set`; the separate kbase module is
   the vendor path. Nothing in P5 enables Panfrost, especially not in the normal
   boot/diagnostic image.
2. **Mandatory GPU clock resource.** `panfrost_device.c:198-216` calls
   `panfrost_clk_init` first. `:35-58` requires a non-optional unnamed
   `devm_clk_get(dev, NULL)` and a real `.clocks` entry on the Mali device, then
   enables it; optional `"bus"` clock follows. The live Mali node has **no `clocks`
   property**. The only GPU clock relationships in live FDT are under the separate
   `gpufreq` node (`live_fdt.dts:4858-4862`). Therefore `devm_clk_get(..., NULL)`
   cannot find the vendor topckgen mfg mux/gate through the current node, and probe
   would fail before touching the GPU. A future port would need a proper Mali-node
   clock/parent description or an explicit consumer binding; reading the separate
   gpufreq node is not something this Panfrost driver does.
3. **Power domains and resets.** `panfrost_device.c:21` gets optional exclusive reset
   controls; `:140-194` handles `power-domains`, called from `panfrost_device_init`
   at `:235`. For `default_data`
   (`panfrost_drv.c:630-635`) there is one supply `"mali"` and one optional pm domain.
   `:145-155` treats no/one domains as optional when `default_data.num_pm_domains=1`.
   With zero domains this returns without attachment, so the live absence isn't the
   first blocker.
   However if domain support is added, upstream expects a real genpd provider; common
   `mtk-scpsys.c` has no matching MT6785 / `"mediatek,scpsys"` data. The vendor MFG
   MTCMOS clocks also lack a clock provider matching live `mediatek,scpsys`.
4. **Regulators / supplies.** Default supply is named `"mali"` (`panfrost_drv.c:630-
   635`). `panfrost_regulator_init` (`panfrost_device.c:84-115`) calls
   `devm_regulator_bulk_get` and `regulator_bulk_enable` for that supply; it does
   not ignore a missing supply. With no OPP table, `panfrost_device_init`
   (`:215-227`) falls back to this function. Live PMIC defines `"vgpu11"` and `"vpu"`
   children but the Mali node has no supply phandles naming `"mali"` or linking
   them (`live_fdt.dts:2249+,2266+` versus Mali `:4851-4856`). Even a regulator
   named `"mali"` would not automatically implement the vendor vgpu11/vpu and
   MTCMOS sequencing. A functioning target needs real power/provider binding.
5. **OPP / devfreq optional at probe, required for scaling.** Panfrost tests
   `devm_pm_opp_of_add_table(dev)` in `panfrost_devfreq.c:116-122`; `-ENODEV` is
   explicitly “continue without devfreq”. If an OPP table exists, it sets regulators,
   picks a recommended OPP, calls `dev_pm_opp_set_opp`, then registers devfreq with
   simple_ondemand (`:124-159`). `:38` changes rate via `dev_pm_opp_set_rate`. The
   live Mali node has no OPP table, so at best this probe path would run without
   devfreq if the mandatory clock and power issues were solved. Adding a table alone
   does not program MT6785 rails/domains correctly.
6. **IOMMU/MMU and firmware.** Kconfig selects IOMMU pgtable LPAE;
   `CONFIG_IOMMU_SUPPORT=y` and `CONFIG_IOMMU_IO_PGTABLE_LPAE=y` are set. The live
   Mali node has no `iommus` phandle seen in its entry; vendor GPU config would need
   proper MMU/SMMU linkage and reset/power handling. Panfrost probe maps the 64 KiB
   register bank (`panfrost_device.c:240`) only after clocks/devfreq/regulator/reset
   setup succeed, so the mandatory clock failure happens earlier. This is a porting
   project, not merely flipping a config symbol.

The upstream driver also advertises `mediatek,mt8183-mali` special data at
`panfrost_drv.c:668`, not MT6785/G76; generic Bifrost data is what live compatible
would select. Do not assume the mt8183 quirk applies.

## 3. Linux rendering versus Android vendor HAL

**What the code says:** Panfrost registers a Linux DRM render device through
`platform_driver.probe` (`panfrost_drv.c:678-687`), with upstream DRM scheduler/GEM
objects and its own model/power code above. Kbase registers the vendor Mali device
and proprietary ioctl interface (r26p0 vendor tree), and the MTK libmali userspace
stack is built against that kbase. These are different kernel ABIs.

**Implication (compatibility reasoning, not tested here):**

- Panfrost can only serve a Linux graphics stack using Mesa's Panfrost user-space
  driver (or other DRM/Panfrost UAPI clients). A DRM node is not the vendor
  `/dev/mali0` kbase ioctl ABI. The stock Android vendor EGL/GLES/Vulkan libraries
  and gralloc are compiled assuming the vendor Mali kbase/DDK and will not simply
  bind to a Panfrost DRM fd. Replacing the GPU kernel driver therefore requires a
  matching open userspace/EGL/Vulkan implementation, display/gralloc integration,
  buffer-sharing/synchronization support, and Android surfaceflinger/HWC testing —
  none is part of this build-only task.
- Vendor buffer formats, AFBC/compression, secure/DRM memory, protected content,
  power/clock management and cache maintenance exposed through Android vendor HAL
  are not automatically reproduced by upstream Panfrost. MT6785 vendor gralloc may
  allocate/describe buffers using vendor kbase UAPI; mixing it with Panfrost is not
  a supported drop-in. Correctness and performance for G76 on this MT6785 cannot be
  inferred from the model table.
- Conversely, if the goal is retaining Android vendor HAL compatibility, the vendor
  kbase path is the relevant one; Panfrost is an alternative Linux DRM/rendering
  direction with a different userspace contract, not an implementation detail that
  hides behind the current vendor HAL.

**Verdict:** source-level interest is warranted because this tree's Panfrost lists
Bifrost G76 and matches the generic `arm,mali-bifrost` compatible already present in
live FDT. It is **not** a supported drop-in for the vendor kbase/Android GPU stack on
MT6785: mandatory Mali-node clock resources and an MT6785 power-domain/provider
binding are missing, Panfrost is disabled in the config, and Android vendor HAL ABI
compatibility would need a separate userspace/gralloc/EGL effort. No rendering,
performance, security or stability claim is made; no runtime was exercised.
