# P2.16 配置污染与 ABI 清理（Begonia / MT6785 / GKI 5.15.216）

> 轨道：`port/begonia-5.15-bringup` @ `afaaa030ccf4c4ee1b97f22b8e463db7257ee7c`（5.15.216，ASB-2025-11）
> 输入全部是冻结产物（`artifacts/dist_full/` = 官方 GKI 基线；`artifacts/dist_begonia/` = 设备内核），本轮**零构建**。
> 结论口径：凡是"能证明"才下结论；不能证明的一律留 E 或写"未完成"。

## 1. 统计口径与复跑

| 口径 | 定义 | 复跑 |
|---|---|---|
| 配置差异 | 以 `artifacts/dist_full.config`（官方 GKI 求解后 .config，7,035 行）为基线，与 `artifacts/dist_begonia/.config`（7,187 行）逐项 `CONFIG_*` 比对，含 `# X is not set` | `python3 scripts/abi/01_config_diff.py --base artifacts/dist_full.config --new artifacts/dist_begonia/.config --out logs/abi/config_diff_all.tsv` |
| Kconfig 依赖图 | 树内 `Kconfig*` 的 `select`/`default y` 边（19,000+ 符号、19,039 条 select 边） | `python3 scripts/abi/02_kconfig_graph.py --root sources/gki/common` |
| 符号面 | `Module.symvers` 行 = `EXPORT_SYMBOL*` 面；`llvm-nm` = ELF 符号面；`abi_symbollist` = KMI 面 | `python3 scripts/abi/03_symbol_audit.py` |
| KMI ABI | `stg` 全量 dump → 按 7,032 KMI 过滤 → `stgdiff` vs 官方 `abi_gki_aarch64.stg` | `bash scripts/abi/04_stg_filter_diff.sh` |
| 配置分类 | A/B/C/D/E，机器可读 | `python3 scripts/abi/05_classify_config.py` |
| LTO 证据 | 冻结证据清单（无构建） | `bash scripts/abi/06_lto_audit.sh` |

工具：`sources/gki/prebuilts/clang/host/linux-x86/clang-r487747c/bin/llvm-nm`、`sources/gki/prebuilts/kernel-build-tools/linux-x86/bin/{stg,stgdiff}`。

## 2. 配置五分类（相对官方 GKI 的全部差异，64 条有效差异）

官方基线 5,633 条 vs 设备 5,768 条；有效差异 **64 = 新增 61 + 移除 3 + 取值变化 0**（另有 80 条属"未变化但写法不同"的伪差异，按 `eff_status` 归一化后剔除）。完整逐条清单：`logs/abi/config_classes.tsv`。

| 类 | 条数 | 含义 | 处置 |
|---|---|---|---|
| **A** 当前启动必须 | 7 | 缺则无 console / 无 rootfs / 内核直接不起来 | 保留，禁区 |
| **B** 后续硬件适配需要 | 7 | MT6785 真实硬件节点存在，但当前启动路径不依赖 | 保留，等硬件适配 |
| **C** 自动依赖引入 | 11 | 被 A/B `select` 或 `default y`，删除无效或连带破坏父项 | 保留（清不掉） |
| **D** 无关配置 | 35 | 仅因 `ARCH_MEDIATEK` 的兄弟 SoC `default y`，MT6785 无任何 DT 节点 | **唯一可清；已出提议 patch（未落树）** |
| **E** 尚未确定 | 4 | LTO/ksym 裁剪策略，属 ABI 政策，不能证明"无关" | 留 E，需 lead 决策 |

### A（7）
`ARCH_MEDIATEK`、`PINCTRL_MT6785`、`SERIAL_8250_MT6577`、`MTK_PMIC_WRAP`、`MFD_MT6397`、`REGULATOR_MT6359`、`MMC_MTK`。
依据：`mt6785.dtsi:299 pio / :344 pwrap / :386 mmc`、uart0/1 为 console、eMMC 为 rootfs、PMIC 为 regulator 与 rtc/key/charger 的 regmap 根。

### B（7）
`MEDIATEK_WATCHDOG`、`MTK_SCPSYS`、`MTK_MMSYS`、`MTK_THERMAL`、`HW_RANDOM_MTK`、`MST_IRQ`、`ARM_MEDIATEK_CPUFREQ_HW(=m)`。
依据：4.14 参考树 `sources/ref/xiaomi-begonia-dev_aosp-13/.../mt6785.dts` 中 `:457 scpsys`、`:1382 hwrng`、`:1655 mt_cpufreq`、`mmsys_config`、thermal zone 均真实存在；当前 5.15 DTS 尚未移植对应节点，故不是启动必需。watchdog 的 `toprgu@10007000` 节点已 enabled（`mt6785.dtsi:326`），只影响 panic 复位时间，不阻塞启动。

### C（11）
`MTK_TIMER`（`arch/arm64/Kconfig.platforms:162` select）、`COMMON_CLK_MEDIATEK`（`drivers/clk/mediatek/Kconfig:265` 由 MT6785 select）、`COMMON_CLK_MT6785`（`:262-266 default y`）、`PINCTRL_MTK`（`drivers/pinctrl/mediatek/Kconfig:114`）、`PINCTRL_MTK_PARIS`（`:115`）、`PINCTRL_MTK_V2`（PARIS `:44` / MOORE `:34` select）、`EINT_MTK`（PINCTRL_MTK `:19`、V2 `:33`、PARIS `:42` select）、`MMC_CQHCI`（`drivers/mmc/host/Kconfig:1018` 由 MMC_MTK select）、`MTK_INFRACFG`（`drivers/soc/mediatek/Kconfig:50` 由 MTK_SCPSYS select）、`MTK_SCPSYS_PM_DOMAINS`（SCPSYS select）、`PINCTRL_MTK_MOORE`（仅被 D 类 `PINCTRL_MT7622 :27` select，但已随 PARIS 生效，本条属"清 MT7622 后自然消失"的连带项）。

### D（35，唯一可清）
25 × `COMMON_CLK_*` 兄弟 SoC：`MT2712 / MT6797 / MT7622 / MT8167(+AUDSYS/IMGSYS/MFGCFG/MMSYS/VDECSYS) / MT8173(+MMSYS) / MT8183(+AUDIOSYS/CAMSYS/IMGSYS/IPU_ADL/IPU_CONN/IPU_CORE0/IPU_CORE1/MFGCFG/MMSYS/VDECSYS/VENCSYS) / MT8192 / MT8516`；
10 × `PINCTRL_*` 兄弟 SoC：`MT2712 / MT6397 / MT7622 / MT8167 / MT8173 / MT8183 / MT8192 / MT8195 / MT8365 / MT8516`。
判定依据（三重）：① 来源是 `drivers/clk/mediatek/Kconfig`、`drivers/pinctrl/mediatek/Kconfig` 里同类 `default ARM64 && ARCH_MEDIATEK`，不是任何 MT6785 符号的 select；② `arch/arm64/boot/dts/mediatek/mt6785*.dts*` 里没有这些 compatible；③ 这些驱动只有 `CLK_OF_DECLARE_DRIVER`/`builtin_platform_driver`，删除不影响 MT6785 probe。
**处置**：只出提议文件 `docs/_parts/proposal_p2_cfg_defconfig.patch.txt`（+39 行：35 条 `is not set` + 注释），`patch -p1 --dry-run` 已通过（Hunk #1 at 29），**未改源码树**（遵守 lead 的写作用域）。这是 D 类清理唯一需要的改动。

### E（4）
`LTO_CLANG_THIN`（设备现用）、移除项 `LTO_CLANG_FULL`、`TRIM_UNUSED_KSYMS`、`UNUSED_KSYMS_WHITELIST`。这四条正是设备 ABI 面偏离的根因（thin-LTO + 未裁剪 ksym），但属"要不要对齐官方 ABI 政策"的决策，不能证明与启动无关 ⇒ 留 E，不在本轮清。

### 45 条"污染"与本分类的对账

`docs/_parts/p2_module_boundary.md` §6 定义的 45 条 = 25 clk 兄弟 + 10 pinctrl 兄弟 + `PINCTRL_MTK_MOORE` + `PINCTRL_MTK_V2` + 8 misc（`MTK_INFRACFG/MTK_MMSYS/MTK_SCPSYS/MTK_SCPSYS_PM_DOMAINS/MTK_THERMAL/HW_RANDOM_MTK/MST_IRQ/ARM_MEDIATEK_CPUFREQ_HW`）。本轮求证后：**35 条确为 D（可清）、4 条 C（MOORE/V2/INFRACFG/PM_DOMAINS，不可清）、6 条 B（MMSYS/SCPSYS/THERMAL/HWRNG/MST_IRQ/CPUFREQ，是真实 MT6785 硬件）**。即上一轮"45 条全是污染"的口径偏大 10 条，且这 10 条并非污染；清单证据 `logs/abi/config_classes.tsv` 与 `logs/abi/select_chain_45.txt`。

## 3. `ARCH_MEDIATEK` 的 select / default-y 链实证

```
Kconfig.platforms:158  config ARCH_MEDIATEK
   ├─ select ARM_GIC / PINCTRL / MTK_TIMER(162) / MFD_SYSCON ...
   └─ (ARM64 下各驱动自己的 default)
        drivers/pinctrl/mediatek/Kconfig:114  PINCTRL_MTK           ← MT6785 select
             :114-115 select PINCTRL_MTK + PARIS
             :19  select EINT_MTK
        drivers/pinctrl/mediatek/Kconfig:115  PINCTRL_MTK_PARIS
             :42-44 select PINCTRL_MTK_V2 + EINT_MTK
                 (V2 同时被 :34 MOORE 依赖)  PINCTRL_MTK_MOORE ← 仅 PINCTRL_MT7622(:27) select
        drivers/clk/mediatek/Kconfig:262-266 COMMON_CLK_MT6785 (default y) → select COMMON_CLK_MEDIATEK
             :265 COMMON_CLK_MEDIATEK
        [D 类] clk/mediatek: 25 个 COMMON_CLK_MT* 各自 default y under ARCH_MEDIATEK
        [D 类] pinctrl/mediatek: 10 个 PINCTRL_MT* 各自 default y under ARCH_MEDIATEK
        drivers/mmc/host/Kconfig:1018 MMC_MTK → select MMC_CQHCI
        drivers/soc/mediatek/Kconfig:50 MTK_SCPSYS → select MTK_INFRACFG + MTK_SCPSYS_PM_DOMAINS
```
逐项反查（谁 select 该符号、出处 file:line）：`logs/abi/select_chain_45.txt`；原始边表 `logs/abi/kconfig_select_edges.tsv`（19,039 条）。关键结论：D 类**没有任何 MT6785 符号 select 它们**，纯 `default y` 副作用；C 类全部有显式 select 边，删除必然被 select 覆盖或破坏父项。

## 4. 7,916 条 extra 的口径复核

**定义**：`Module.symvers` 每行就是一个 `EXPORT_SYMBOL*`（`EXPORT_SYMBOL_GPL`/`EXPORT_SYMBOL_GPL_FUTURE` 等），即"内核导出面"。旧口径 `build_syms=14,607` 其实是 `vmlinux.symvers` 行数，`ref_syms=7,032` 是 KMI 清单，`extra=14,607−7,032=7,575`≠7,916；把模块导出一起算（`dist_begonia/Module.symvers` 14,948 行）才得到 **14,948 − 7,032 = 7,916**，与旧数字精确吻合。

| 分桶（口径可复跑） | 条数 | 说明 |
|---|---|---|
| 设备内核全部导出（`Module.symvers`） | 14,948 | 14,720 vmlinux 导出 + 228 模块导出（`.ko` 各自 `__ksymtab`） |
| 官方 GKI 导出（`dist_full` 的 vmlinux+模块 union） | 7,268 | 官方基线导出面 |
| 官方 KMI 清单（`abi_symbollist` 去重） | 7,032 | 23 个 `abi_gki_aarch64*` 清单并集 |
| KMI 缺失（missing） | **0** | 设备导出面 ⊇ KMI |
| **extra = 设备导出 − KMI** | **7,916** | 真实"A-BI 面膨胀" |
| ├ 来自 vmlinux | 7,688 | |
| ├ 来自 `.ko` 模块（设备专属导出） | 228 | 官方 58 个 ko 之外的设备驱动 |
| ├ 同时是 protected exports | 227 | 另有 103 条 protected 不在设备导出面 |
| **普通 ELF 符号被误算** | **0** | `llvm-nm` 复核：设备 vmlinux ELF total 217,430 / defined 217,427 / global defined 46,937 / undefined 0，导出 14,607 只占 global defined 的 31.1%，未混入非导出符号；旧口径"混入普通符号"的怀疑不成立 |

**真正新增的 KMI 导出符号 = 0**（KMI 集合意义下）。7,916 全部是"已 `EXPORT_SYMBOL*` 但不在 KMI 清单"的符号；根因是 `CONFIG_TRIM_UNUSED_KSYMS` 未开（官方 =y + `UNUSED_KSYMS_WHITELIST="abi_symbollist.raw"`），未裁剪的导出面把 7,688 条 vmlinux 导出 + 228 条设备模块导出全留下。若要压回，需构建侧打开 TRIM，**不是**本轮静态分析能改的（且会改变设备 ABI 面，属 E 类决策）。样本：`logs/abi/symbol_extra_samples.txt`，全量：`logs/abi/symbol_extra_7916.tsv`。

## 5. 官方 ABI target 调查（需构建/静态等价）

| 问题 | 结论 |
|---|---|
| 本树有哪些官方 ABI target | `//common:kernel_aarch64_abi`、`_abi_diff`、`_abi_dump`、`_abi_update`、`_abi_update_symbol_list`、`_abi_dist`，由 `common/BUILD.bazel:127-132` 的 `define_common_kernels(target_configs={"kernel_aarch64": {"kmi_symbol_list_strict_mode": True, "kmi_symbol_list": "android/abi_gki_aarch64", ...}})` 经 `common_kernels.bzl:744` 的 `kernel_abi()` 生成（`kernel_abi.bzl:154-155` `define_abi_targets` 默认 True）。`sources/kleaf-docs/kleaf/docs/abi.md` 有全流程说明。 |
| 需要的输入 | ① `kernel_aarch64` 构建产物：`vmlinux`、unstripped `.ko` tar、`Module.symvers`；② `android/abi_gki_aarch64`（本树是 78 B 桩，仅 3 符号）+ 23 个 `android/abi_gki_aarch64_*` 厂商附加清单（glob 后去重 7,032）；③ ABI 基线 `android/abi_gki_aarch64.stg`（6,535,455 B）；④ protected exports 清单。 |
| 能否在禁构建下实跑 bazel | **不能**：`_abi_dump_full_stg` 依赖 kernel_build 产出，`abi_stgdiff` 依赖 dump 产物；bazel 至少要把 kernel_aarch64 编译到 vmlinux 才能出 stg ⇒ **需构建，本轮暂缓**。 |
| 静态等价比对（已做） | **能，且已完全复现官方法线**：`scripts/abi/run_stg_dump.sh` 用 Kleaf 同款 `stg --elf vmlinux + 全部 unstripped .ko` 得 9,952,952 B 全量 stg；`04_stg_filter_diff.sh` 用 `stg --symbols :<7032 名单>` 过滤得 6,535,455 B；与官方 `abi_gki_aarch64.stg` **sha256 相同、`cmp` 逐字节一致**，`stgdiff` plain/short 报告 0 字节 ⇒ KMI 7,032 符号类型层与官方基线完全一致。 |
| 设备侧 ABI target | **本树不存在**：`kernel_aarch64_begonia` 只有 `kernel_build`（`BUILD.bazel:861`）+ `copy_to_dist_dir`（`:881`），无 `kernel_abi()` 包装、无 `kmi_symbol_list`；`BUILD.bazel:824-830` 注释明说 ABI 强制关闭（`define_abi_targets=False`）。要监控设备 ABI 须新增 `kernel_abi(...)` 并重建。 |
| 工具缺陷（实测，需上报） | `sources/gki/prebuilts/kernel-build-tools/linux-x86/bin/stgdiff` **退出码恒 0**：负样本（仅 200 符号的过滤 stg）产生 plain 13,664 行 / short 6,836 行差异，rc 仍为 0；而 `kleaf/impl/abi/abi_stgdiff.bzl:113-116` 以 `rc==4` 判"有差异" ⇒ 若本树实跑 `_abi_diff`，真差异会被静默判 PASS。**判据必须用报告文件内容，不能看退出码**。 |

## 6. Full-LTO 复现结论更正

| 核查项 | 证据 | 结论 |
|---|---|---|
| 官方 GKI 是否 full-LTO | `artifacts/dist_full.config`：`LTO=y`、`LTO_CLANG_FULL=y`（:730）、`TRIM_UNUSED_KSYMS=y`（:814）、`UNUSED_KSYMS_WHITELIST="abi_symbollist.raw"`；`logs/build_20261113_010911.log:7` "LTO 模式: 官方默认（full）"、`:86` 退出码 0 / 1,426 s、`:186 BUILD_OK` | 是 |
| 官方构建有无逐位复现记录 | `docs/P1_FULL_LTO_FINAL.md`：94 条 sha256 清单 `configs/artifacts_sha256_20261113_013415.txt`（`sha256sum -c` 94/94 OK）、固定测试证书 `artifacts/certs/*.x509`（7 张）、`vmlinux` 438,749,840 B | P1 对**官方 GKI 目标**成立 |
| 设备内核是否 full-LTO | `artifacts/dist_begonia/.config:732` `# CONFIG_LTO_CLANG_FULL is not set`、`:733 CONFIG_LTO_CLANG_THIN=y`、`:816` TRIM 未设；`artifacts/*.config` 中只有 `artifacts/dist_full.config` 含 `LTO_CLANG_FULL=y`（`06_lto_audit.sh` 全扫） | 否，设备是 thin-LTO |
| 仓库内有无设备（begonia）full-LTO 产物/证书/哈希对比 | 无：`artifacts/dist_begonia/` 76 文件里无 certs、无 sha256 清单、无 second-build 记录；`logs/` 无 begonia full-LTO 构建日志 | **未完成** |

**结论更正**：此前 `docs/PROGRESS.md:218` 把 P2.0 标 PASS（带欠项）并隐含继承 P1 的逐位复现。实际是 **P1 的逐位复现只覆盖官方 GKI 目标；P2 设备内核（begonia）的 Full-LTO 固定证书逐位复现从未发生**（P2 自己用 thin-LTO 构建，`docs/P2_REPORT.md:231 §6.6` 也已承认）。故 **P2.0 的 PASS 不予继承，设备侧 Full-LTO 复现重标为"未完成"**，需在允许构建后，用固定测试证书对 `kernel_aarch64_begonia` 连续两次 full-LTO 构建取哈希比对才能闭环。

## 7. 双基线验收表（官方 GKI vs Begonia GKI-derived）

| 维度 | 官方 GKI 基线 `artifacts/dist_full/` | 设备内核 `artifacts/dist_begonia/` |
|---|---|---|
| 构建状态 | BUILD_OK，退出码 0，1,426 s（`logs/build_20261113_010911.log`，P1 时期） | 本轮无构建；产物冻结。产出记录见 `docs/P2_REPORT.md` / `logs/` 既有日志 |
| 产物 | 94 文件：`vmlinux` 438,749,840 B、`Image` 43,493,888、`Image.gz` 17,288,026、`Image.lz4` 20,773,915、`System.map` 6,704,454、58 `.ko`、`boot.img` 67,108,864、`boot-gz.img`/`boot-lz4.img`/`boot-img.tar.gz`、`abi_symbollist`+report、`gki-info.txt`、`toolchain_version`=r487747c | 76 文件：`.config` 7,187 行、`Module.symvers` 14,948 行、`vmlinux` 540 MB、`System.map`、59 `.ko`、`Image`/`Image.gz` 等，无 `abi_symbollist`、无 certs |
| 配置 | 5,633 条启用的求解后配置；full-LTO + TRIM | 5,768 条；thin-LTO + 未 TRIM；相对官方 64 条有效差异（A7/B7/C11/D35/E4） |
| KMI 违规 | `kernel_aarch64_kmi_symbol_list_violations_checked` = 0 B、`kmi_symbol_list_strict_mode_checked` = 0 B（即无违规） | 无 ABI 目标 ⇒ 无官方违规检查；离线复核 missing=0、filtered stg 与官方基线逐字节一致 |
| ABI 状态 | 基线 `android/abi_gki_aarch64.stg` 7,032 符号；官方 ABI target 未实跑（本轮禁止构建） | 导出 14,948，超 KMI **7,916**（其中 vmlinux 7,688 / 模块 228，真正新增 KMI 导出 0）；根因 TRIM=n |
| LTO | full-LTO，有 P1 逐位复现证据（固定证书 + 94 条哈希） | thin-LTO；无 full-LTO 复现证据（**未完成**） |
| 目标/可交付性 | 标准 GKI 交付物（boot.img header v3/v4），本机 bootloader 无法直接加载 | 自建 boot.img（header v2，含 DTB），设备侧交付物；不是 Google 签发镜像 |

## 8. 本轮产出与限制

产出：
- `scripts/abi/{01_config_diff.py,02_kconfig_graph.py,03_symbol_audit.py,04_stg_filter_diff.sh,run_stg_dump.sh,05_classify_config.py,06_lto_audit.sh}`
- `logs/abi/`：`config_diff_all.tsv`、`config_classes.tsv`、`config_class_summary.txt`、`select_chain_45.txt`、`kconfig_select_edges.tsv`、`symbol_audit_summary.txt`、`symbol_buckets.tsv`、`symbol_extra_7916.tsv`、`symbol_extra_samples.txt`、`begonia_full_20261212T143138.stg`、`begonia_kmi_20261212T143327.stg`、`stg_diff_20261212T143327.log`、`lto_audit_<ts>.txt`
- `docs/_parts/proposal_p2_cfg_defconfig.patch.txt`（35 条 D 类，**提议、未落树**）

限制（未完成 / 需构建）：
1. 官方 `//common:kernel_aarch64_abi` 与设备 ABI target 均**未实跑**，只能做静态等价比对（已完成，KMI 层逐字节一致）。
2. 设备侧无 ABI 目标，ABI 漂移只能靠离线 stgdiff 监控；`stgdiff` 退出码不可靠（rc 恒 0），需以报告文件为准。
3. 设备 Full-LTO 逐位复现未做，需构建窗口。
4. D 类清理仅出 patch，未落树（等 lead 在窗口内应用并重建验证）。
