# P5 — MT6785 GPU build dependency analysis (build-only)

Scope: the Midgard vendor kbase module in `/home/Fog/projects/kbase_attempt/midgard`
against the real GKI common tree in `sources/gki/common` (head `cc867061b887`) and the
captured live vendor FDT. No GPU path was added to the normal diagnostic image.

Evidence sources:

- **Common C**: `sources/gki/common/drivers/...` below.
- **Vendor C**: `sources/ref/begonia-dev_14.0/drivers/misc/mediatek/...` (4.14 vendor reference).
- **Live FDT**: `evidence/p3c28/p4_regulator/live_fdt.dts` (309077 bytes, identical to the
  `/tmp/live_fdt.dts` decoded in this task; binary `live_fdt.bin` beside it).
- **Out config**: `/home/Fog/projects/kbase_attempt/out_p3c18_v24/.config` (historical
  object-build config reused with the saved flags, not a fresh full kernel build).

## Table

“Present in tree” means a compiled driver or framework implementation useful to MT6785,
not merely a filename. “Absent” can mean the subsystem framework exists but no MT6785
provider/matching compatible exists; the notes say which.

| Dependency | Status in 5.15 common (MT6785 useful?) | Node in live FDT | Consumed by this kbase build? |
|---|---|---|---|
| **gpufreq** | **Absent as a driver.** No `mtk_gpufreq*` provider in common. The vendor implementation exists only as reference: `ref/begonia-dev_14.0/drivers/misc/mediatek/base/power/mt6785/mtk_gpufreq_core.c` (platform driver at 189-201/3461/3546). | **Present**, `evidence/p3c28/p4_regulator/live_fdt.dts:4858-4862`: `gpufreq { compatible = "mediatek,mt6785-gpufreq"; clocks = ...; clock-names = ...; }`. | **Yes, by direct MTK glue.** `platform/mt6785/mali_kbase_config_mt6785.c:128` enable, `:229` disable, `:213` last commit idx; these go to the P5 stubs. No child OF platform device is instantiated from a `gpufreq` subnode; it is a standalone node. |
| **GED** | **Absent.** No GED (`ged_dvfs.c`, `ged_notify_sw_vsync.c`, etc.) in common. Vendor reference only: `.../gpu/ged/src/ged_dvfs.c:559-566`. | **No dedicated GED node found.** Searches for `ged` in the live DTS only hit unrelated bootargs text; the relevant GPU node is `mali@13040000`. | **Yes, weakly in practice.** `mtk_get_ged_dvfs_last_commit_idx()` is always called on power-off at `mali_kbase_config_mt6785.c:213`; GED SW-vsync/DVFS work is not built (`CONFIG_MALI_MIDGARD_DVFS` is only vendor accounting glue in this configuration). |
| **MFGCFG** | **Present.** Real CCF provider in `sources/gki/common/drivers/clk/mediatek/clk-mt6785.c`: `TOP_MUX_MFG` at `:1068`, `MFGCFG_BG3D` at `:1833`; OF declarations at `:3464-3465` and `:3476-3477`. `CONFIG_COMMON_CLK_MT6785=y` (out config line 5446). | **Present**, `live_fdt.dts:4844-4849`: `mfgcfg@13fbf000`, compatible `"mediatek,mfgcfg","syscon"`, reg size `0x1000`, `#clock-cells = <1>`, phandle `0x60`. Topckgen at `:606-611` is `"mediatek,topckgen","syscon"`, phandle `0x12`. | **Yes, read-only.** `mtk_gpu_clock_read_status()` resolves registered CCF clocks by provider compatible and reads rate/enabled state. It registers no clock provider and changes no parent/gate. |
| **MTCMOS** | **No MT6785 domain provider.** Framework present: `CONFIG_PM_GENERIC_DOMAINS{,_OF}=y`; `CONFIG_MTK_SCPSYS=y`, `CONFIG_MTK_SCPSYS_PM_DOMAINS=y` (out config 561-564, 5586-5587). But `common/drivers/soc/mediatek/mtk-scpsys.c:1084-1105` matches only mt2701, mt2712, mt6797, mt7622, mt7623a, mt8173; it does **not** match `"mediatek,scpsys"` or MT6785. No `mediatek,mt6785-scpsys` compatible in the vendor soc dir either. | **No standalone `mtcmos` node.** Live `scpsys@10001000` at `live_fdt.dts:620-625` has compatible `"mediatek,scpsys"`, five reg ranges, `#clock-cells = <1>`, phandle `0x20`. `gpufreq` consumes seven clocks through this phandle: `mtcmos_mfg_async`, `mtcmos_mfg`, `mtcmos_mfg_core0..3` (`:1860-1861`). Those are the MTCMOS dependencies. | **Not usable today.** Generic kbase resource probe reads `of_clk_get(kbdev->dev->of_node, i)` / `regulator_get_optional` (`mali_kbase_core_linux.c:3800-3872`); the live Mali node has no clocks/regulators/domain phandle. The vendor gpufreq provider would call `clk_prepare_enable` on its own bound `g_clk` (`mtk_gpufreq_core.c:495-536`), which never gets bound here. |
| **SPM** | **Absent for MT6785 GPU use.** No MT6785 SPM firmware/sleep driver in common relevant to MFG; common `mtk-scpsys` is the only consumed candidate and lacks the compatible above. Vendor MFG enable/disable does not directly write SPM registers in the two P5 hooks; it operates clocks/regulators. | **Present as a generic sleep node**, `live_fdt.dts:2085-2092`: `sleep@10006000`, compatible `"mediatek,sleep"`, reg `0x10006000` size `0x1000`, interrupt `0xd5`, phandle `0xbb`. | **No direct kbase consumer.** Not touched by the P5 stubs; no raw SPM writes added. |
| **DVFSRC** | **No MT6785 provider.** Common `drivers/regulator/mtk-dvfsrc-regulator.c` matches only `"mediatek,mt8183-dvfsrc"`, `"mediatek,mt8192-dvfsrc"`, `"mediatek,mt6873-dvfsrc"` (`:145-152`); no driver registers `"mediatek,dvfsrc"` / MT6785 DVFSRC. No `MTK_DVFSRC` config in out config. | **Present**, `live_fdt.dts:2647-2652`: `dvfsrc@10012000`, compatible `"mediatek,dvfsrc"`, reg size `0x1000`, interrupt `0xf0`, phandle `0xec`. | **No direct consumer in this build.** kbase's MTK DVFS glue only uses vendor gpufreq/GED when those exist; generic OPP/devfreq path below is not enabled. No DVFSRC register map added. |
| **OPP** | **Framework present, MT6785 GPU provider absent.** `CONFIG_PM_OPP=y` (out config 6291), `CONFIG_PM_DEVFREQ=y` (5624), `CONFIG_DEVFREQ_GOV_SIMPLE_ONDEMAND=y` (5629), `CONFIG_DEVFREQ_THERMAL=y` (3227). Common OPP core and devfreq core are real. No MT6785 GPU OPP table/populator in the build; vendor gpufreq uses its own frequency/voltage arrays, not generic OPP. | **No operating points on the Mali node.** `live_fdt.dts:4851-4856` has only compatible/reg/interrupts/interrupt-names; no `operating-points-v2`, `opp-table`, `clocks`, `power-domains`, or supply phandles. | **Not consumed by MTK integration.** `CONFIG_MALI_DEVFREQ` is not in the saved kbase compile flags; `mali_kbase.mod` lists no devfreq/ipa objects. `mali_kbase_config_mt6785.c` supplies `power_on_callback`/`power_off_callback` at `:294-295` and calls vendor hooks directly. |

## What the vendor reference would actually need (no implementation claimed)

The two hooks are not just a missing PMIC call; they require a whole vendor provider
context:

1. `mtk_gpufreq_core.c:3195,3204` binds regulators `"vgpu11"` and `"vpu"` (vsram) from
   its platform device. The live PMIC child nodes do define those regulator names
   (`live_fdt.dts:2249+` `regulator-name = "vgpu11"` and `:2266+` `regulator-name = "vpu"`),
   but binding them to the GPU is done by the missing gpufreq driver.
2. `mtk_gpufreq_core.c:3278,3310...` gets `clk_mux`, parent clocks, `subsys_mfg_cg`,
   and six `mtcmos_mfg*` clocks from `"mediatek,mt6785-gpufreq"` DT phandles. The live
   FDT supplies those phandles, but common has no provider for the scpsys clock phandle
   for MT6785, and no gpufreq driver to request them.
3. Enable order is documented in vendor code: vsram then vgpu (`:450,:464`), mtcmos
   mfg_async → mfg → core0..3 (`:495-515`), then subsys_mfg_cg (`:536`). Disable is the
   reverse: cg (`:567`), core3..core0 → mfg → async (`:597-602`), vgpu then vsram
   (`:621,:635`). All calls are `void`, several only print errors after a failure and
   keep a `g_*_on` flag; a robust provider would have to handle partial failure, not
   blindly copy this. That is why P5 leaves it absent instead of re-creating a broken
   partial provider against resources it cannot bind.
4. There is no legitimate short cut: direct `writel` to MFG/SPM/DVFSRC registers would
   duplicate undocumented hardware sequencing and is not attempted.

## GED index and frequency, with vendor meaning

- `ged_dvfs.c:559` stores `g_ged_dvfs_commit_idx`; the getter at `:564-566` returns it.
  It is assigned `ui32NewFreqID` at `:630` only when a new index differs from the
  current one (`mt_gpufreq_get_cur_freq_index()`, vendor `:575`), i.e. GED's **last
  requested/committed OPP index** — not a measured clock and not even updated on a
  no-change commit. Without GED or gpufreq no index has ever been committed. P5 leaves
  the zero-initialized value and documents `0 == no commit`, never “OPP 0”.
- `mtk_gpufreq_core.c:994-997` vendor `mt_gpufreq_get_cur_freq()` returns cached
  `g_cur_opp_freq` (written when target succeeds at `:2123`). The 5.15 P5 hook instead
  returns a measured CCF source only when the mux and `MFGCFG_BG3D` gate are enabled;
  it returns 0 for any error/disabled/zero case, and the int API preserves the error.
  It is not the vendor “last requested target”, and GED index cannot be recovered from
  it.
