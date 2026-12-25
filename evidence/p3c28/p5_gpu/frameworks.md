# P5 — genpd / devfreq / OPP compatibility study for the existing kbase

Build-only assessment; no framework code was added. Source of truth is the Midgard
kbase tree `/home/Fog/projects/kbase_attempt/midgard` and real
`sources/gki/common`. Config is the historical object-build
`/home/Fog/projects/kbase_attempt/out_p3c18_v24/.config`.

## 1. Which kbase is this?

- Vendor Midgard kbase, **r26p0**: `Kbuild:27` `MALI_RELEASE_NAME ?= "r26p0-01eac0"`;
  `mali_kbase_core_linux.c:128` version string `"K:" MALI_RELEASE_NAME "(GPL)"`;
  `:4750` `MODULE_VERSION(MALI_RELEASE_NAME ...)`.
- `Kbuild:22` includes `Kbuild-mtk-custom-env`. That file's line 1 prints the stale
  info text `building r25p0 DDK`; the actual compile flags and `Kbuild:27` establish
  the r26p0 kernel-side release. `Kbuild-mtk-custom-env:6,9,10,15,23,30,31` selects
  Midgard, third-party MTK platform, the configured platform name, debug off,
  `-DCONFIG_MALI_MIDGARD_DVFS`, `-DENABLE_MTK_MEMINFO`, and conditionally
  `-DENABLE_COMMON_DVFS` when `CONFIG_MTK_GPU_COMMON_DVFS_SUPPORT`.
- Actual saved P5 compile flags include `-DMALI_CUSTOMER_RELEASE=1`,
  `-DMALI_USE_CSF=0`, `-DMALI_RELEASE_NAME="r26p0-01eac0"`,
  `-DCONFIG_MALI_MIDGARD_DVFS`, `-DENABLE_MTK_MEMINFO`, `-DMALI_KBASE_BUILD`.
  They include **no `-DCONFIG_MALI_DEVFREQ` and no `-DENABLE_COMMON_DVFS`**;
  IPA objects are not in the configured module (section 2).

So the built driver is vendor Midgard kbase with MTK's manual platform callbacks, not
the upstream kbase devfreq integration and not CSF. There is no Mali driver enabled in
the normal image; this is a separate external module build.

## 2. What the source can bind generically

### Generic power domains (genpd)

- Linux framework is configured: `CONFIG_PM_GENERIC_DOMAINS=y`,
  `CONFIG_PM_GENERIC_DOMAINS_SLEEP=y`, `CONFIG_PM_GENERIC_DOMAINS_OF=y` (out config
  561,563,564); `CONFIG_MTK_SCPSYS=y` and `_PM_DOMAINS=y` (5586-5587).
- The existing kbase has no active genpd provider binding: tree grep
  `genpd|dev_pm_domain_attach|power-domain|of_genpd` hits only an unrelated arbiter
  platform string (`arbitration/mali_arb_plat/mali_arb_plat.c:614`) and our comments.
  The MTK platform glue instead invokes vendor hooks directly inside its own
  `pm_callback_power_on_nolock` / `power_off_nolock`
  (`platform/mt6785/mali_kbase_config_mt6785.c:105,128,177,229,294-295`).
- The common driver `drivers/soc/mediatek/mtk-scpsys.c:1084-1105` cannot bind the live
  `scpsys@10001000` (`live_fdt.dts:620-625`, compatible `"mediatek,scpsys"`); its OF
  table only lists mt2701/mt2712/mt6797/mt7622/mt7623a/mt8173. No
  `mediatek,mt6785-scpsys` or MT6785 domain data is present. `CONFIG_MTK_SCPSYS=y`
  is therefore not an MT6785 GPU power-domain provider.
- The vendor gpufreq reference demonstrates the hardware sequence but not a genpd
  implementation: MTCMOS MFG is exposed as clocks (`mtcmos_mfg_async`, `mtcmos_mfg`,
  `mtcmos_mfg_core0..3`) in live `gpufreq` node lines 4860-4861, and enable uses
  `clk_prepare_enable(g_clk->mtcmos_mfg_async)` etc. (`mtk_gpufreq_core.c:495-536`).
  It would also need the bank of PMIC regulators `vgpu11`/`vpu`.

**Missing for MT6785 before generic genpd can matter:** actual MT6785 scpsys/genpd
provider and MFG domain data, a GPU DT `power-domains` link (live Mali node has none),
and changes to kbase to attach/detach runtime PM domains or rely on driver-core
genpd. The kbase module here never calls a generic domain API; hooking its vendor
callbacks to genpd would require a new platform provider, not an OPP table.

### Generic devfreq / OPP (existing kbase backend)

The code does exist under `backend/gpu/` and `ipa/` but is guarded:

- `Kbuild:192-196`: only `ifeq ($(CONFIG_MALI_DEVFREQ),y)` enters devfreq; nested
  `CONFIG_DEVFREQ_THERMAL=y` includes `ipa/Kbuild`.
- `mali_kbase_core_linux.c:4426-4446`: `kbase_backend_devfreq_init()` calls
  `kbase_devfreq_init()` only under `#ifdef CONFIG_MALI_DEVFREQ`; if it returns an
  error, kbase merely logs `Continuing without devfreq` and returns 0. Termination is
  likewise guarded.
- `mali_kbase.mod` has 92 objects and no `*devfreq*` or `*ipa*` entry. The actual
  compiled object flags confirm `CONFIG_MALI_DEVFREQ` is absent. Merely having
  `CONFIG_PM_DEVFREQ=y` in the kernel does not turn this kbase feature on.

If enabled, the existing implementation's contract would be:

1. `backend/gpu/mali_kbase_devfreq.c:34-43` includes `<linux/pm_opp.h>` on Linux ≥3.13.
   `kbase_devfreq_init()` (`:598-684`) requires `kbdev->nr_clocks != 0`; otherwise it
   returns `-ENODEV` (“Clock not available for devfreq”, `:604-606`). It seeds
   `current_freqs[i]` and `current_nominal_freq` from `clk_get_rate(kbdev->clocks[i])`
   (`:609-620`).
2. `kbase_devfreq_init_freq_table()` reads `dev_pm_opp_get_opp_count(kbdev->dev)`
   (`:255`) and obtains rates with `dev_pm_opp_find_freq_floor()` (`:271`) /
   `..._ceil()` (`:295`); OPP must be populated for the Mali device. The core-mask
   table is also initialized from OPP rate/core-mask data (`:621-636` call sites).
3. It registers `devfreq_add_device(kbdev->dev, dp, "simple_ondemand", NULL)`
   (`:650-651`) with profile `target = kbase_devfreq_target` and
   `get_cur_freq = kbase_devfreq_cur_freq`. The target loops clocks and may call
   `regulator_set_voltage()` (`:146-152`), then switches clock(s). It registers an
   OPP notifier (`:663`). With thermal enabled it initializes IPA and registers a
   cooling device (`:671-678`).
4. OPP is the source of nominal voltage/frequency and is not itself a hardware
   driver. Devfreq target needs real clock/regulator/genpd controls behind it.

### Generic resource lookup is not satisfied by the live Mali node

Core resource acquisition is in `mali_kbase_core_linux.c`: names “mali”,
“shadercores” at `:3800`; `regulator_get_optional(kbdev->dev, ...)` around `:3819`;
`of_clk_get(kbdev->dev->of_node, i)` around `:3848`; `kbdev->nr_clocks = i` around
`:3872`. OPP is looked up on `kbdev->dev`.

Live `mali@13040000` (`evidence/p3c28/p4_regulator/live_fdt.dts:4851-4856`) has
compatible `"mediatek,mali","arm,mali-midgard","arm,mali-bifrost"`, reg range,
five interrupts (GPU/MMU/JOB/EVENT/PWR) and names; it has **no `clocks`, no supply
phandles, no `power-domains`, no OPP table**. The clocks and PMIC links live on a
separate `gpufreq` node (`:4858-4862`) consumed only by the missing vendor driver.
So even enabling the generic kbase backend would stop at `nr_clocks == 0`.

The kernel's generic PM_OPP, devfreq core, simple_ondemand governor and thermal
framework are real and enabled (`CONFIG_PM_OPP=y`, `CONFIG_PM_DEVFREQ=y`,
`CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND=y`, `CONFIG_DEVFREQ_THERMAL=y`). They do not
provide an MT6785 GPU OPP table or a consumer binding.

## 3. What would be required (sketch only, no code)

| Layer | What exists | Missing / decision for MT6785 |
|---|---|---|
| OPP data | Generic OPP core; kbase OPP parser only under `CONFIG_MALI_DEVFREQ` | Trusted MT6785 GPU frequency/voltage pairs. Vendor gpufreq uses its own arrays, not `operating-points-v2`; cannot copy numbers from the 4.14 tree as verified silicon data in a build-only task. No fake table was added. |
| Supply/clock binding | CCF source + mfg gate observer; generic kbase `of_clk_get`/regulator optional | Mali node must own usable `clocks` and supplies through real providers. `vgpu11`/`vpu` are present as PMIC child definitions but no gpufreq binding; mfg source parent and gate exist as CCF, but the Mali node does not list them. Binding vgpu11/vpu is also unsafe without the correct voltage/DVFS relationships. |
| Genpd / power-up | generic genpd framework; kbase has no active generic genpd calls | Implement/port MT6785 scpsys domain provider with MFG clocks/power sequencing, or use vendor gpufreq manual sequence. Hooking existing callbacks to genpd does not create the provider. |
| Devfreq/OPP activation | kbase source backend + ipa exists | Must build with `CONFIG_MALI_DEVFREQ=y` (and optionally IPA), make OPP table real, then ensure target safely programs clock and rails; today actual module excludes it. This would be a new runtime path, not a framework toggle alone. |
| DVFSRC/thermal | generic framework and regulator subdriver for other SoCs only | No MT6785 DVFSRC provider; no kbase IPA build. Out of scope until base GPU power/clock is real. |

Conclusion: r26p0 kbase *has* generic devfreq/OPP code in its source tree, but the
configured begonia build does not compile it and live DT lacks the resources it
needs. The right first provider is real MT6785 MFG power/clock binding; generic
genpd/OPP is an alternative architecture requiring porting, not a switch already
available. All of the above is static/build-only; no device timing or power claims.
