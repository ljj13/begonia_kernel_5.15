# P5 — begonia GPU symbol / provider inventory

All counts below are from **object-level evidence**, not a full module link or a device run.
The kbase tree is `/home/Fog/projects/kbase_attempt/midgard`; common is the real
`sources/gki/common` at head `cc867061b887`.

## 1. Changed objects and implementation classification

Final midgard changes by P5 (the tree is not a git repository; snapshots compared against
`/tmp/mtk_vendor_stubs_5_15.c.before` and `/tmp/mtk_gpufreq.h.before`):

| File | Before → after lines | Diff +/− | Role |
|---|---:|---:|---|
| `platform/mtk_platform_common/mtk_vendor_stubs_5_15.c` | 177 → 271 | +106 / −18 | P5 provider-free stubs, int observation API, notifier unchanged |
| `include/mtk_gpufreq.h` | 114 → 122 | +8 / −0 | prototypes `mtk_gpu_power_control_apply`, `mtk_gpu_power_control_last_rc` |
| **Total** | | **+114 / −18** | no other midgard source changed |

Outer WS deliverables (not kernel sources, untracked): `tools/gpu_diag_test/` host test +
shim, and `evidence/p3c28/p5_gpu/` reports/object. No `sources/gki/common`, no
Kconfig/defconfig, no normal diagnostic image files touched by P5. No commit made.

Classification of **`mtk_vendor_stubs_5_15.o`**, which is the whole object P5 changes:

| Symbol (nm type `T`) | Counted as | Evidence |
|---|---|---:|
| `mt_gpufreq_power_control_enable` | **stub** — vendor void ABI; calls int stub, returns no success | 1 |
| `mt_gpufreq_power_control_disable` | **stub** — same | 1 |
| `mtk_gpu_power_control_apply` | **stub** — always returns `-EOPNOTSUPP`, touches no hardware | 1 |
| `ged_dvfs_get_last_commit_idx` | **stub** — returns BSS zero sentinel documented as “no commit” | 1 |
| `mtk_gpu_power_control_last_rc` | **real support** for stub diagnostic (returns recorded rc), not a provider | 1 |
| `mt_gpufreq_get_cur_freq` | **real conditional consumer** of existing CCF; never fabricates | 1 |
| `mtk_gpu_clock_read_status` | **real read-only CCF observer**, existing provider | 1 |
| `mtk_register_gpu_power_change` | **real implementation** (pre-existing P4 notifier) | 1 |
| `mtk_unregister_gpu_power_change` | **real implementation** (pre-existing P4) | 1 |
| `mtk_notify_gpu_power_change` | **real implementation** (pre-existing P4) | 1 |
| **Total T** | **10** | |

Summary for this object:

- **real implementations = 6** (notifier 3 + clock status 1 + legacy cur_freq 1 + last_rc accessor 1).
- **weak symbols = 0.** `llvm-nm` shows 2 compiler-emitted `W __cfi_check`,
  `__cfi_check_fail` only; there is no `__weak` / weak implementation in kbase. The 2
  weak symbols are CFI runtime hooks, not provider placeholders.
- **stubs = 4** (enable, disable, apply, GED commit index); the three original hooks
  remain stubs and are counted honestly. `apply` is the int error-reporting face of the
  empty power control, not an extra provider.
- Local `d` data = 3 (`begonia_gpu_notify_list`, `begonia_gpu_notify_lock`,
  `mtk_gpu_power_control_warned`), plus CFI `W` 2.
- **undefined symbols = 18 kernel imports** in the object: `_printk`, `clk_get_rate`,
  `clk_hw_is_enabled`, `clk_put`, `__clk_get_hw`, `of_clk_get_from_provider`,
  `of_find_compatible_node`, `kfree`, `kmalloc_caches`, `kmem_cache_alloc_trace`,
  `mutex_lock`, `mutex_unlock`, `strcmp`, `strscpy`, `__list_add_valid`,
  `__list_del_entry_valid`, `__cfi_slowpath_diag`, `__ubsan_handle_cfi_check_fail_abort`.
  `clk_get_rate`, `clk_hw_is_enabled`, `of_clk_get_from_provider` are the real CCF
  consumer imports. `kfree`/kmalloc/list are notifier allocation, not unresolved GPU deps.
- **unresolved dependencies after module scope = 0** recorded in
  `unresolved_after_module_scope.txt` (0 lines). Method: compare the P5 object's 18
  sorted `U` names with the 298 kernel-import names from `llvm-nm -u` on the existing
  `midgard/mali_kbase.ko`; all 18 are already in that existing module import set,
  none outside it. P5 did **not** relink `mali_kbase.ko`, so this is not a fresh
  v30/kbase link. Object compile proves syntax/type/ABI-local consistency only.
  Remaining hardware provider gaps (gpufreq/MTCMOS/etc.) are intentional stubs, not
  unresolved link symbols.
- **actual provider functions implemented by P5 = 0.** No regulator, MTCMOS, genpd,
  DVFSRC, OPP or GED provider was added. Existing providers consumed: **2 CCF onecell
  providers** in `clk-mt6785.c` for GPU: topckgen (`TOP_MUX_MFG`) and MFGCFG
  (`MFGCFG_BG3D`); plus the pre-existing P4 notifier list in this object (not hardware).
  `mt_gpufreq_power_control_apply` is an ABI seam, not a provider.

The built module `mali_kbase.mod` lists **92 objects**. It contains no object whose path
matches `devfreq` or `ipa`; `kbase` generic devfreq is not part of this configured link.
The prior `.o` files `mtk_mfg_counter.o` and `mtk_platform_common.o` were not modified or
recompiled by P5. Their real PMU and memory-usage providers remain as recorded in the
prior P4 handoff.

## 2. Module ABI / exports for the three hooks and relatives

The three requested hooks are declared plain `void`/`unsigned long` functions in
`include/mtk_gpufreq.h:85-86` and `include/ged_dvfs.h` (getter declaration).
`mtk_vendor_stubs_5_15.o` defines them as global `T` symbols. They are **not exported to
other modules**:

```
grep -rn EXPORT_SYMBOL platform/mtk_platform_common/ platform/mt6785/ include/
# no matches for these hooks; midgard has no EXPORT_SYMBOL in those scopes
```

All consumers (`platform/mt6785/mali_kbase_config_mt6785.c`) are linked into the same
`mali_kbase.ko`, so no `EXPORT_SYMBOL` is needed or added. Kbase's own module-level
exports live in core files and were not touched. The two new helpers are global
non-static definitions so a future provider and a host mock can interpose them; they are
plain kernel module-internal ABI, not GPL-exported kernel API. Their header declarations
are the only header ABI change (+8 lines).

Vendor signature compatibility retained:

```
void mt_gpufreq_power_control_enable(bool cg, bool mtcmos, bool buck);
void mt_gpufreq_power_control_disable(bool cg, bool mtcmos, bool buck);
unsigned long ged_dvfs_get_last_commit_idx(void);
unsigned int mt_gpufreq_get_cur_freq(void);
```

New diagnostic additions:

```
int mtk_gpu_power_control_apply(bool enable, bool cg, bool mtcmos, bool buck);
int mtk_gpu_power_control_last_rc(void);
```

The void vendor ABI cannot propagate an errno to kbase's existing call sites. P5 does
not pretend success: `apply` returns `-EOPNOTSUPP` and `last_rc` reports it; the void
wrappers log once per direction and preserve that rc. A future real provider must
replace the stub, not flip the default to zero.

## 3. Exact object compile

The neighboring saved command came from
`midgard/platform/mtk_platform_common/.mtk_vendor_stubs_5_15.o.cmd` (73420 bytes),
generated by the kernel clang `clang-r487747c` for arm64. It uses all original kernel
flags: `--target=aarch64-linux-gnu`, `-D__KERNEL__`, GKI common includes,
`-DMALI_CUSTOMER_RELEASE=1 -DMALI_USE_CSF=0 -DMALI_RELEASE_NAME="r26p0-01eac0"`,
`-DCONFIG_MALI_MIDGARD_DVFS`, `-DENABLE_MTK_MEMINFO`, `-DMALI_KBASE_BUILD`,
`-DCONFIG_MALI_MIDGARD=y` via kbase config environment, `-std=gnu89`, warnings-as-errors,
CFI/LTO/sanitizer flags. The saved unchanged argument array is in
`evidence/p3c28/p5_gpu/compile_cmd.sh`; only `-MMD`/`-o` output paths were retargeted to
the evidence object, and the `clang` argv[0] is the absolute prebuilt binary:

```
/home/Fog/projects/begonia-gki-5.15/sources/gki/prebuilts/clang/host/linux-x86/clang-r487747c/bin/clang
```

The `.cmd` contains cwd-relative `-I./include`, so compile from the out dir:

```
cd /home/Fog/projects/kbase_attempt/out_p3c18_v24
bash /home/Fog/projects/begonia-gki-5.15/evidence/p3c28/p5_gpu/compile_cmd.sh \
  > /home/Fog/projects/begonia-gki-5.15/evidence/p3c28/p5_gpu/obj_compile.log 2>&1
echo compile_exit=$?
```

Result: **`compile_exit=0`**, `obj_compile.log` 0 bytes (clang silent success);
`obj_compile_result.txt` records exit 0. Evidence object:

| Artifact | Bytes | SHA-256 |
|---|---:|---|
| `evidence/p3c28/p5_gpu/mtk_vendor_stubs_5_15.o` | 155840 | `cad82e892212a0e4f9c079b92c89ce5744f84d4b6499aef472d50057938f1fc1` |
| modified source `mtk_vendor_stubs_5_15.c` | — | `caae82cb25263e0fc7fbe243ae7eac8a8b193675212c1cdf05a28b5475f3f4d0` |
| modified header `mtk_gpufreq.h` | — | `1a6a7c242ee374c9480feb96820464a02c9d5c0d524ba92679ecd7a184cc794e` |

Object inspection:

```
NM=sources/gki/prebuilts/clang/host/linux-x86/clang-r487747c/bin/llvm-nm
$NM evidence/p3c28/p5_gpu/mtk_vendor_stubs_5_15.o | sort > evidence/p3c28/p5_gpu/nm_stubs_s5.txt
```

Exact symbol listing is in `nm_stubs_s5.txt` (10 `T`, 18 `U`, 3 local `d`, 2 weak `W`).
The object is not copied over the midgard tree's historical `.o`; midgard's `.o` is from
the older build. No full kernel or `mali_kbase.ko` link was run.

## 4. Host test evidence

`tools/gpu_diag_test/Makefile` compiles the **real** midgard stub source against the
`shim/` kernel headers and `test_gpu.c` mock CCF provider. Run:

```
cd /home/Fog/projects/begonia-gki-5.15/tools/gpu_diag_test
make clean && make run
```

Output (log saved `evidence/p3c28/p5_gpu/host_test.log`):

```
gpu_diag host: 53 checks, 0 failures
GPUTEST_PASS
```

Branches tested: absent provider returns `-EOPNOTSUPP` for both apply directions and
void wrappers record it (never 0); commit idx returns zero sentinel; frequency returns
0 / error on absent node, generic vendor FDT compatibility fallback, gate-read error,
mux lookup error, gate off, mux off, zero rate, and invalid status pointer; healthy
CCF returns 900000 kHz only when enabled; notifier register/notify/unregister regression.
The shim is host-only and deliberately under `tools/`, never compiled into the diagnostic
image.
