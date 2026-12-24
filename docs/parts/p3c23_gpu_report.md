# P3-C.23 — GPU kbase remaining dependencies (begonia / MT6785, GKI 5.15.216)

**Scope:** read-only static and artifact audit. No device access, module load, reboot, kernel/kbase source modification, or git write. Only this evidence directory was written. Machine-readable companion: [`p3c23_gpu_audit.json`](p3c23_gpu_audit.json). No `PROPOSED.patch` was emitted because no functional implementation of the four missing hooks is justified with the current dependencies.

## Verdict

| Item | Result |
|---|---|
| Hook symbols defined in final module | **13 / 13** |
| Real local/bound implementations | **9** |
| Compile-only stubs | **4** |
| Unresolved hook symbols | **0** |
| `nm -u` undefined names | **294** |
| Matched to real kernel exports in `Module.symvers` | **294** |
| Of those, supplied by a local stub | **0** |
| Truly missing / unresolved | **0** — list is empty |
| Modpost warnings | **0**, because all 294 references resolved; not warning suppression |
| Runtime functionality / device safety verified? | **No** — build-only artifacts, no runtime test |

**Bottom line:** the prior count `9 real / 4 stub` reconciles, with qualifications: the nine are local implementations inside this module (three notifier functions are a local reimplementation, and six are function-pointer slots bound to real local bodies). The four are explicit empty/zero compile-only stubs, not working GPU power, frequency, or GED DVFS. All 294 undefined symbols are genuine exports of the vmlinux build used for the v28 kernel, and zero modpost warnings is explained by those complete matches.

## 1. Artifacts, baseline, rebuild status

- Latest build-only artifact audited: `/home/Fog/projects/begonia-gki-5.15/artifacts/dist_p3c21_v28_gpu_build_only_20261224_031000/`.
- `mali_kbase.ko`: **36,344,136 bytes**, SHA-256 **`3d0559d98159c9d7c63c0c54372fbd6965ebd2002815bb5bf5220d416bb0912f`**; byte-identical to `/home/Fog/projects/kbase_attempt/midgard/mali_kbase.ko` and the recorded pre/post rebuild hashes. ELF64 AArch64 relocatable, unstripped with debug info. `modinfo` reports `version: r26p0-01eac0 (UK version 11.27)` and vermagic `5.15.216-00061-g57c1481ff527-dirty SMP preempt mod_unload modversions aarch64`.
- Stub source `/home/Fog/projects/kbase_attempt/midgard/platform/mtk_platform_common/mtk_vendor_stubs_5_15.c`: SHA-256 `c084cf7224b1ecc0b88aa04d924331204032f770911b8a1576b0190e39489e91`. Its header lines 2–7 explicitly distinguish the real notifier and real pointer targets from the four compile-only functions at lines 20–25.
- Requested common baseline was `f6d1548769f2d22b2901336a774b671f6433b5c9`; the inspected repo working tree HEAD is `7e8a23899473b2bbacb296c5345862b8578112c8`. Evidence documents report the requested baseline. This audit relies on verified artifact hashes and inspected sources, not on the differing HEAD string.
- **This audit did not rerun make.** Existing v28 evidence already records the rebuild: `rebuild.log` lines 15–17 compile `mtk_platform_common.o`, `mtk_mfg_counter.o`, `mtk_vendor_stubs_5_15.o`; lines 18–19 AR/LTO; line 32 MODPOST; line 33 LD; `rebuild_summary.txt` has `REBUILD_RC=0`, before/after identical hashes, undefined 294/294, stub symbols 13/13. Rebuilding into our own objtree would require duplicating a large O tree outside the allocated write area and would not add evidence. Only BTF generation was skipped (`vmlinux` unavailable in objtree); that is not a modpost warning.
- The objtree `out_p3c18_v24/.config` differs in digest from the v28 power `.config`, but its `Module.symvers` was refreshed to the byte-identical v28 power kernel symvers actually read by modpost. A future from-scratch rebuild must pin its own configuration; this is recorded as provenance, not hidden.
- Earlier v24 dist has a different ko (36,314,408 bytes, SHA-256 `bbbed5af…`) and **292** undefined names. v28 adds only `strcmp` and `strscpy`; nothing was removed. The earlier warning-bearing modpost run is explained in §6.

## 2. Exact 13 hooks and reconciliation

Paths below are relative to `/home/Fog/projects/kbase_attempt/midgard` unless absolute. Final-symbol addresses are from `nm -n` on the unstripped v28 ko.

| # | Hook | Kind | Definition / binding | Kbase call sites or pointer references | Final nm |
|---:|---|---|---|---|---|
| 1 | `mt_gpufreq_power_control_enable` | **stub** | `platform/mtk_platform_common/mtk_vendor_stubs_5_15.c:20`; empty body | call `platform/mt6785/mali_kbase_config_mt6785.c:128`, `pm_callback_power_on_nolock(true,true,true)` | `0000000000045c94 T` |
| 2 | `mt_gpufreq_power_control_disable` | **stub** | same file `:21`; empty body | call `mali_kbase_config_mt6785.c:229`, `pm_callback_power_off_nolock(true,true,true)` | `…045c98 T` |
| 3 | `mt_gpufreq_get_cur_freq` | **stub** | same file `:22`; `return 0` | call `platform/mtk_platform_common/mtk_mfg_counter.c:515`, `_mtk_mfg_update_counter` | `…045c9c T` |
| 4 | `ged_dvfs_get_last_commit_idx` | **stub** | same file `:25`; `return 0` | direct call `mtk_platform_common/mtk_platform_common.c:501` wrapper; wrapper used at `mali_kbase_config_mt6785.c:213` | `…045ca4 T` |
| 5 | `mtk_get_gpu_memory_usage_fp` | **real** | pointer variable `mtk_platform_common/mtk_platform_common.c:38` → real local `mtk_kbase_report_gpu_memory_usage` | no invocation in kbase; initializer `:38`, reassign `:46`, NULL `:52` | `…0025a0 D` |
| 6 | `mtk_dump_gpu_memory_usage_fp` | **real** | `mtk_platform_common.c:39` → real local `mtk_kbase_dump_gpu_memory_usage` | no invocation in kbase; initializer `:39`, reassign `:45`, NULL `:51` | `…0025a8 D` |
| 7 | `mtk_get_gpu_pmu_init_fp` | **real** | pointer variable `mtk_mfg_counter.c:730` → real local `mali_get_gpu_pmu_init` (`:600`) | no invocation in kbase; assignment init `:740`, NULL destroy `:755` | `…0025e8 D` |
| 8 | `mtk_get_gpu_pmu_deinit_fp` | **real** | `mtk_mfg_counter.c:732` → real local `mali_get_gpu_pmu_deinit` (`:710`) | no invocation in kbase; assignment init `:741` | `…0025f0 D` |
| 9 | `mtk_get_gpu_pmu_swapnreset_fp` | **real** | `mtk_mfg_counter.c:733` → real local `mali_get_gpu_pmu_swapnreset` (`:657`) | no invocation in kbase; assignment init `:742`, NULL destroy `:756` | `…0025f8 D` |
| 10 | `mtk_get_gpu_pmu_swapnreset_stop_fp` | **real** | `mtk_mfg_counter.c:735` → real local `mali_get_gpu_pmu_swapnreset_stop` (`:694`) | no invocation in kbase; assignment init `:743` | `…002600 D` |
| 11 | `mtk_register_gpu_power_change` | **real** | local list implementation `mtk_vendor_stubs_5_15.c:36–60` | call `mtk_mfg_counter.c:745`, `mtk_mfg_counter_init` | `…045cac T` |
| 12 | `mtk_unregister_gpu_power_change` | **real** | local list implementation same file `:62–80` | call `mtk_mfg_counter.c:753`, `mtk_mfg_counter_destroy` (return ignored) | `…045db0 T` |
| 13 | `mtk_notify_gpu_power_change` | **real** | local list implementation same file `:82–90` | calls `mali_kbase_config_mt6785.c:167` on power-on, `:197` on power-off | `…045e64 T` |

All 13 are defined in the final ko; none is in `nm -u`. The six pointer symbols show as `D` data objects in the final module even though `nm` on `mtk_mfg_counter.o` may show local-text aliases; the pointer slots are data initialized to real function addresses.

### Reconciling “9 bound to real” versus “13 stub symbols”

- **4 stub symbols = four real T-symbol definitions with placeholder bodies.** The prior `stub_symbols_after.txt` list is a list of vendor-named hook symbols present in the module, not a list of symbols whose implementations are empty. Four are empty/constant (`#1–#4`); the other nine are actually implemented.
- **3 real functions = local power-change notifier** (`#11–#13`): a genuine list/mutex implementation, but local code, not vendor `mtk_gpu_utility.c` verbatim. Behavioral differences: local rejects NULL/duplicate names, uses `name[32]` versus vendor `name[128]`, appends tail versus vendor head, and unregister returns whether found whereas vendor always returns true. The only in-module caller ignores register/unregister return values and unregisters the same name it registered, so this is compatible for that caller. None is exported with `EXPORT_SYMBOL`; external vendor modules could not call these local symbols anyway.
- **2 real memory pointers** (`#5–#6`): `mtk_kbase_report_gpu_memory_usage()` returns `g_mtk_gpu_total_memory_usage_in_pages_debugfs * 4096`; `mtk_kbase_dump_gpu_memory_usage()` emits the meminfo table with `pr_warn` and returns true. They are real local functions, compiled under `ENABLE_MTK_MEMINFO`, not zero stubs. No code in this kbase invokes through these slots; the vendor utility consumer is a separate absent module.
- **4 real PMU pointers** (`#7–#10`): point to real vendor-derived kbase PMU functions (hardware-counter init/dump/reset/term), not empty placeholders. No in-module code invokes through these slots in this tree; vendor wrappers would be external consumers.

Thus `real=9, stub=4, unresolved=0` is numerically supported, but “9 bound to real vendor providers” would overstate it: these are **local real implementations/bindings**, while the four functions that need the missing MTK power/DVFS/GED providers remain stubs.

## 3. The four compile-only hooks: boundaries, return values, safety

Vendor reference root: `/home/Fog/projects/begonia-gki-5.15/sources/ref/begonia-dev_14.0`.

### 3.1 `mt_gpufreq_power_control_enable` / `mt_gpufreq_power_control_disable`

- **Prototype:** `void …(bool cg, bool mtcmos, bool buck)` — [vendor `mtk_gpufreq.h:70–71`]. No return value exists, so kbase cannot detect failure from either call.
- **Vendor implementation:** `drivers/misc/mediatek/base/power/mt6785/mtk_gpufreq_core.c`: enable **437–553**, disable **555–656**.
- **Enable semantics:** under vendor `mt_gpufreq_lock`, for `buck` enable `g_pmic->reg_vsram_gpu` then `g_pmic->reg_vgpu` via `regulator_is_enabled`/`regulator_enable`, mark `g_buck_on`, call `__mt_gpufreq_kick_pbm(1)`; for `mtcmos` call `clk_prepare_enable` on `mtcmos_mfg_async`, `mtcmos_mfg`, `mtcmos_mfg_core0..3`, mark `g_mtcmos_on`; for `cg` enable `subsys_mfg_cg`, mark `g_cg_on`. Regulator failure logs and returns early (also skipping unlock in vendor code); clock failures log and continue.
- **Disable semantics:** reverse order under the same lock: disable/unprepare `subsys_mfg_cg`; then core3→core0, `mtcmos_mfg`, `mtcmos_mfg_async`; then disable `reg_vgpu` then `reg_vsram_gpu` if enabled, clear `g_buck_on`, `__mt_gpufreq_kick_pbm(0)`. Regulator failure logs and returns early.
- **Resources:** `g_pmic` and `g_clk` are populated only by the vendor gpufreq probe (`regulator_get("vgpu11")` → `reg_vgpu`, `regulator_get("vpu")` → `reg_vsram_gpu`, clocks per DT node). This is real power sequencing, not advisory state.
- **Kbase boundary:** enable is called in `pm_callback_power_on_nolock` after suspend/power-flag checks and before `__mtk_set_MFG_HW_CG()` programs `g_MFG_base` registers `0x13fb_f0b0/f020/f024`, followed by timestamp enable at `0x13fb_f130`, setting the GPU power flag, and calling `mtk_set_mt_gpufreq_target(g_curFreqID)`. Disable is the final step of `pm_callback_power_off_nolock`, after notifying power-off, clearing the flag, saving `g_curFreqID`, and polling the bus-idle register. The bound callbacks hold `g_mfg_lock`.
- **Stub behavior / safety:** `{}` for both. These are **not stub-compatible for real hardware operation**. Enable stub means kbase programs GPU registers and declares power ON without enabling BUCK/VSRAM, MTCMOS, or CG. Disable stub leaves clocks/rails powered while kbase declares OFF (a leak, not fail-closed). The static risk with enable is access to an unpowered/ungated block; no crash or hang was observed because no runtime test was performed.
- **Verdict:** compile-only placeholders; do not claim working power control. No honest local implementation is justified without transferring ownership of these shared supplies/clocks and PBM sequencing to a real provider.

### 3.2 `mt_gpufreq_get_cur_freq`

- **Prototype / return:** `unsigned int mt_gpufreq_get_cur_freq(void)` — vendor `mtk_gpufreq.h:43`. Returns **kHz**, nonnegative; vendor body `mtk_gpufreq_core.c:994–998` returns cached `g_cur_opp_freq` and exports it (`EXPORT_SYMBOL` at `:998`). `0` numerically means 0 kHz, not a valid frequency.
- **State ownership:** `g_cur_opp_freq` at vendor core `:218`, initialized from the OPP table at `:3180`, updated on DVFS target/resume paths (e.g. `:2123 g_cur_opp_freq = freq_new`, fixed-frequency paths `:2453`). Static `__mt_gpufreq_get_cur_freq()` at `:2648` reads `MFGPLL_CON1` DDS/POSDIV and is not the exported getter's mechanism.
- **Kbase use:** only call is `mtk_mfg_counter.c:515` in `_mtk_mfg_update_counter`, after a successful kbase gator hardware-counter dump. At `:540–547`, for a `GPU_ACTIVE` counter with nonzero value, active cycles are computed as `gpu_freq * div_u64(timd_diff_us, 1000)` only if `timd_diff_us > 0 && gpu_freq > 0`; otherwise `ret = PMU_RESET_VALUE; goto FINISH`. With stub 0, `active_cycle` stays zero and a nonzero `GPU_ACTIVE` sample is classified as reset/retry. The frequency only otherwise appears in `pr_debug` (`:552–554`). There is no division by `gpu_freq`; the divisor is the constant 1000.
- **Stub behavior:** `return 0`. It does not invent a positive frequency, and the sole current consumer explicitly treats zero as unavailable, so it is **fail-closed/neutral for that telemetry path** but **not functional frequency reporting**. PMU utilization/active-cycle accounting cannot work.
- **Verdict:** no genuine implementation is possible without a real GPU DVFS/OPP provider. Directly reading `MFGPLL_CON1` or using unrelated GKI top clocks would be new, unvalidated hardware logic that still does not equal authoritative `g_cur_opp_freq`. Keep 0 only as an explicit unavailable placeholder for compile-only work.

### 3.3 `ged_dvfs_get_last_commit_idx`

- **Prototype / return:** `unsigned long ged_dvfs_get_last_commit_idx(void)` — vendor `ged/include/ged_dvfs.h:160`; returns the **last committed GED DVFS OPP/frequency index**, not kHz.
- **Vendor implementation:** `drivers/misc/mediatek/gpu/ged/src/ged_dvfs.c`: static `unsigned long g_ged_dvfs_commit_idx` at `:559` (`/* max freq opp idx */`), getter `:564–566` returns it; updated in `ged_dvfs_gpu_freq_commit` around `:630` only when `ui32NewFreqID != ui32CurFreqID`, after bounds/boost/thermal clamping and before the commit callback. No `EXPORT_SYMBOL` was seen on the getter. It is part of the absent GED DVFS state machine.
- **Kbase use:** direct call from wrapper `mtk_platform_common.c:499–502`; called at `mali_kbase_config_mt6785.c:213` during power-off to store `g_curFreqID`. Power-on at `:156` calls the real local `mtk_set_mt_gpufreq_target(g_curFreqID)`.
- **What actually happens in this build:** `ENABLE_COMMON_DVFS` is **not defined** in the compiled `mtk_platform_common.o` flags (`CONFIG_MTK_GPU_COMMON_DVFS_SUPPORT` unset in `out/.config`). Therefore `mtk_set_mt_gpufreq_target()` (`mtk_platform_common.c:479–497`) takes its `#else`, only emits `pr_alert("MALI: GPU DVFS doesn't support\n")`, and returns 0. `g_curFreqID` never reaches hardware. Source calls to `mt_gpufreq_get_cur_freq_index()` at `:191/:224` and optional GED clock-switch notifications are likewise under `#ifdef ENABLE_COMMON_DVFS`; they are not in final undefined symbols.
- **Stub behavior:** `return 0`. Zero equals the BSS initial value of vendor `g_ged_dvfs_commit_idx`, so it looks like a legitimate OPP index even though no GED commit tracking exists. It is a **fabricated placeholder**, but inert in the current configuration. Turning on `ENABLE_COMMON_DVFS` later without real providers would both fail to link (`mt_gpufreq_target` missing) and risk treating 0 as a valid target OPP. Do not present it as evidence of DVFS history.
- **Verdict:** keep compile-only 0 with explicit documentation; no genuine implementation without GED/equivalent commit tracker plus real MTK gpufreq target/OPP support.

## 4. MT6785 power, clock, regulator, OPP, devfreq dependencies

| Dependency | What exists in inspected 5.15 tree/artifact | What is absent / blocker |
|---|---|---|
| MTK GPU gpufreq core | Vendor `mtk_gpufreq_core.c` present only under 4.14 reference; kbase has only stubs and an API header. | No gpufreq provider/driver in GKI build; `drivers/misc/mediatek` contains only `teei`. No state for `g_cur_opp_freq`, `g_pmic`, `g_clk`, OPP tables, PBM/PTPOD. |
| GKI clocks | `drivers/clk/mediatek/clk-mt6785.c` implements real basic clocks: `TOP_MAINPLL_D5` factor `:331`, `TOP_MFGPLL_CK` factor `:435`, `TOP_MUX_MFG` mux/gate `:1068`, `MFGCFG_BG3D` gate `:1833`, MFGPLL `:2602`; registers `mt6785-topckgen`, `mt6785-apmixed`, `mt6785-mfgcfg` compatibles around `:3464–3476`. `out/.config`: `CONFIG_COMMON_CLK_MT6785=y`, `CONFIG_COMMON_CLK=y`. | This is clock supply, not GPU power/DVFS policy. No `SCP_SYS_MFG*`/MTCMOS gate entries were found in `clk-mt6785.c` (IDs exist only in binding header); no consumer in kbase. |
| GPU power domain / MTCMOS | Vendor gpufreq DT binds `mtcmos_mfg_async`, `mtcmos_mfg`, `core0..3` to `scpsys SCP_SYS_MFG0..5`. | GKI `mt6785.dtsi` has no `scpsys`/power-domain node; built DTB has none. Generic `drivers/soc/mediatek/mtk-scpsys.c`/`mtk-pm-domains.c` exist but no MT6785 GPU domain binding was found. GKI clock source grep found no SCP_SYS/mtcmos entries. |
| MT6359 regulators | Real provider source `drivers/regulator/mt6359-regulator.c`: `VGPU11` buck at `:480`, `VPU` buck at `:496` and MT6359P variants `:716,:732`. GKI `mt6359.dtsi:58–73` has `vgpu11` and `vpu`; decompiled DTB lines 436–454 confirms both rails. `CONFIG_REGULATOR=y`, `CONFIG_REGULATOR_MT6359=y`. | Rails exist, but no gpufreq consumer owning/sequencing them with MTCMOS/CG/PBM and voltage DVFS. Kbase stubs must not claim them. |
| OPP / devfreq | GKI `CONFIG_PM_OPP=y`, `CONFIG_PM_DEVFREQ=y`, `CONFIG_DEVFREQ_THERMAL=y`. | No MT6785 GPU OPP table, operating-points-v2 node, GPU devfreq or DVFS governor provider in GKI DT/config inspected. Generic frameworks are not a device provider. |
| GED DVFS | Only vendor 4.14 GED source in reference tree. | No GED module/state in GKI; no committed-index history to query. |
| DT probe path | GKI topckgen and mfgcfg clock nodes exist; PMIC rails exist. | GKI `mt6785.dtsi` grep for mali/gpu/gpufreq/scpsys/power-domain/opp finds only topckgen (`:293–294`), mfgcfg (`:377–378`) and unrelated msdc clock (`:602`). Decompiled v28 power DTB (our `mt6785-begonia.decompiled.dts`, 877 lines) confirms topckgen at `:248`, mfgcfg at `:299`, PMIC rails at `:436+`, **no** mali/gpufreq/power-domain/OPP node. GKI `mt6785-begonia.dts` only enables uart0/ufs etc., no GPU. |

### Additional static probe blocker

`platform/mt6785/mali_kbase_config_mt6785.c:326–337` implements `__mtk_of_ioremap` using `of_find_compatible_node(NULL, NULL, node_name)` then `of_iomap`. `mtk_platform_init` at `:354` passes the literal **`"mediatek,mfgcfg"`**. The actual GKI node and built DTB advertise **`"mediatek,mt6785-mfgcfg","syscon"`**. The GKI clock driver registers both compatibility aliases; kbase does not. Therefore, by static analysis, this DT lookup will not match; `mtk_platform_init` would log failure and return `-1` before power callbacks can execute. This is a probe-time compatibility mismatch beyond the four hook bodies. It was not runtime-observed. Any future enablement needs the binding aligned as well as real providers.

## 5. Undefined symbols: 294 / 294 matched real exports

**Actual symbol database used by modpost:** `/home/Fog/projects/kbase_attempt/out_p3c18_v24/Module.symvers`, size **910,533 bytes**, SHA-256 **`9e96c30eb6aacdf5c21a0ed011abef2400ba4de0670e342bdfab634f54a22a0e`**. It is byte-identical to:

- `/home/Fog/projects/begonia-gki-5.15/artifacts/dist_p3c21_v28_power_20261224_031000/Module.symvers`
- `/home/Fog/projects/begonia-gki-5.15/artifacts/dist_p3c21_v28_power_20261224_031000/kernel_aarch64_begonia_v28_power_Module.symvers`

It has **15,111** unique entries in format `CRC<TAB>name<TAB>provider<TAB>export-type<TAB>namespace`. Every one of the 294 undefined names matches an entry whose provider is exactly `vmlinux`.

| Metric | Count |
|---|---:|
| `nm -u` names in unstripped v28 `mali_kbase.ko` | **294** (all unique) |
| Rows in v28 `undefined_after.txt` / `undefined_before.txt` | 294 / 294; names and order identical to `nm -u` |
| Matched in actual kernel `Module.symvers` | **294** |
| Matched with provider `vmlinux` (real kernel exports) | **294** |
| Export types among matches | `EXPORT_SYMBOL`: **207**; `EXPORT_SYMBOL_GPL`: **87** |
| Present as symbols in v28 power `System.map` | **294 / 294** |
| Missing from `Module.symvers` / `System.map` | **0 / 0** |
| Supplied by local stubs | **0** |
| Truly unresolved (`undefined_truly_missing`) | **0** — `[]` |

- The module's own `/home/Fog/projects/kbase_attempt/midgard/Module.symvers` contains only **16** own-export names (e.g. kbase gator APIs), matches **0** of 294, and is not the kernel export database.
- Only vendor-looking undefined names are `__traceiter_gpu_mem_total` and `__tracepoint_gpu_mem_total`; these are exported kernel GPU-memory tracepoints from vmlinux. No `mt_gpufreq_*`, `ged_*`, or `mtk_*` hook remains undefined.
- The 13 hook symbols are definitions inside the final ko, so they do not belong to the 294 `nm -u` entries. That is why `undefined_stub=0` while four functions are stubbed: the stubs satisfy link references internally, they do not resolve any of the 294 kernel dependencies.
- `undefined_diff.txt` is empty; before and after the existing v28 rebuild both have 294 names. v24 had 292; v28 adds only `strcmp`, `strscpy`.
- Full ordered matched-name list is in the JSON (`undefined_matched_names`); the truly missing list is empty.

**Match method:** parse all entries of the actual objtree `Module.symvers` into a dictionary; independently run `nm -u` on the unstripped v28 ko and assert its 294 names equal both dist artifact lists in order; require every name to exist with provider `vmlinux`; cross-check membership in the corresponding v28 power `System.map`; verify SHA-256 identity of the objtree symvers and power-dist copies; exclude the module's own symvers. `analyze_undef.py` and `build_audit.py` under this evidence directory reproduce these checks with assertions.

## 6. Why modpost emitted zero warnings

**Recorded actual v28 command** from `/home/Fog/projects/kbase_attempt/midgard/.Module.symvers.cmd` (mtime 2026-12-24 04:22:16 +0800):

```sh
sed 's/\.ko$/.lto\.o/' /home/Fog/projects/kbase_attempt/midgard/modules.order |
  scripts/mod/modpost -m -E -o /home/Fog/projects/kbase_attempt/midgard/Module.symvers \
    -e -i Module.symvers -T -
```

Inspected GKI `scripts/Makefile.modpost` (lines 49–54, 126–157) and `scripts/mod/modpost.c` (`getopt` at 2491, options at 2492–2521):

- `-m` = `modversions = 1` because `CONFIG_MODVERSIONS=y`; checks CRCs, does not hide warnings.
- `-E` = `sec_mismatch_warn_only = false`, not unresolved-symbol suppression.
- `-e` = `external_module = 1`.
- `-i Module.symvers` = read kernel input symbol dump from objtree working directory.
- `-T -` = module list from stdin (`modules.order`, `.ko` rewritten to `.lto.o`).
- `-o …` = write this module's own exports.
- **`-w` is absent.** `-w` would set `warn_unresolved=1`. Makefile lines 146–149 append `-w` only when `KBUILD_MODPOST_WARN` is nonempty or an expected input symdump is missing. Thus the v28 run was not lenient mode.

**Why zero:** the objtree `Module.symvers` had been refreshed at 04:22:02, just before this modpost step, from the v28 power build. All 294 undefined names resolve to exported definitions in that file with matching CRCs. Modpost therefore found no undefined symbols to diagnose. It produced no warning or error, and the build continued to LD/BTF with rc 0. The log's only warning-like line is the BTF skip due to unavailable vmlinux, which is not modpost.

**Contrast with old v24 log** (`dist_p3c18_v24_gpu_build_only_20261221_224603/rebuild.log:121–135`): it first reports `WARNING: Symbol version dump "Module.symvers" is missing.` then prints undefined warnings (`module_layout`, `memset`, `memcpy`, …) and `suppressed 283 unresolved symbol warnings because there were too many`, yet returned rc 0. The missing input symdump triggered the Makefile's `-w` path (warn-only). Those old warnings were not proof the names were unexported; they reflected the missing symbol database in that run. The v28 fix supplied the real kernel symvers, yielding complete 294/294 matches and zero warnings without suppressing anything.

This audit checked the recorded cmd/log and scripts but did not itself invoke make or modpost.

## 7. Justified changes and blockers

**Justified functional changes: none** for `enable`, `disable`, `get_cur_freq`, or `ged_dvfs_get_last_commit_idx` with the current tree. No patch is proposed. None of the stubs fabricates a nonzero frequency or performs fake hardware writes; however, enable/disable are not safe as real power control, and the two zero returns must remain labeled compile-only/placeholder rather than evidence of runtime state.

Blockers to genuine implementations:

1. **Power enable/disable:** need a validated MT6785 GPU power/DVFS provider owning `vgpu11`/`vpu` rails, six MTCMOS clocks, `subsys_mfg_cg`, PBM/PTPOD interaction, clock/PLL/OPP policy, and reset/power sequencing. GKI supplies only basic top/MFG clocks and general regulator/OPP frameworks. Ad-hoc kbase toggling would conflict with missing owner state and could cut shared rails; it would be fabricated power sequencing. Also align the `mediatek,mfgcfg` versus `mediatek,mt6785-mfgcfg` probe lookup and add real DT node(s).
2. **Current frequency:** need authoritative kHz state from a real GPU DVFS/OPP provider. No such provider/table exists; reading a PLL register or arbitrary clock would be a new unvalidated design and not the vendor getter contract.
3. **GED commit index:** need GED or validated equivalent commit tracking tied to real gpufreq targets/clamps. GED absent; current common-DVFS code is compiled out, and enabling it would also need the missing `mt_gpufreq_target` provider. Zero is only BSS-like placeholder.

Residual non-blocking note: local notifier is real but not binary-identical vendor code; its only current consumer is intra-module `mfg_counter`, so observed semantic differences do not break this build. If other vendor modules later need these symbols, lack of `EXPORT_SYMBOL` is a separate integration issue. The kbase module remains **build-only, not for device/boot image**, and no runtime functionality is claimed.

## 8. Reproducibility and limits

Key read-only checks (full command list in JSON `reproducibility_commands`; helper scripts are in this evidence directory):

```sh
sha256sum /home/Fog/projects/kbase_attempt/midgard/mali_kbase.ko \
  /home/Fog/projects/begonia-gki-5.15/artifacts/dist_p3c21_v28_gpu_build_only_20261224_031000/mali_kbase.ko
nm -n /home/Fog/projects/kbase_attempt/midgard/mali_kbase.ko | grep -E ' (mt_gpufreq_power_control_enable|mt_gpufreq_power_control_disable|mt_gpufreq_get_cur_freq|ged_dvfs_get_last_commit_idx|mtk_get_gpu_memory_usage_fp|mtk_dump_gpu_memory_usage_fp|mtk_get_gpu_pmu_(init|deinit|swapnreset|swapnreset_stop)_fp|mtk_(register|unregister|notify)_gpu_power_change)$'
python3 /mnt/d/Project/REDMI/__wsl/p34/p3c23/gpu/analyze_undef.py
python3 /mnt/d/Project/REDMI/__wsl/p34/p3c23/gpu/build_audit.py
fold -w 200 /home/Fog/projects/kbase_attempt/midgard/.Module.symvers.cmd | head -4
nl -ba /home/Fog/projects/begonia-gki-5.15/artifacts/dist_p3c21_v28_gpu_build_only_20261224_031000/rebuild.log
```

`build_audit.py` rebuilds the JSON from read-only `nm`, hashes, `Module.symvers`, `System.map`, and inspected-source facts, with assertions on counts/order/hashes. The decompiled DTS was generated from the v28 power DTB into this evidence directory solely for inspection. Runtime behavior, probe success/failure, hardware power sequencing, PMU telemetry, and DVFS were not tested and must not be inferred as verified from this compile/link audit.
