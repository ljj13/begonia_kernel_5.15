# P2 集成报告 — begonia（MT6785）在 GKI 5.15 上的离线移植与整树构建

> 阶段：P2（离线 bring-up 预研）｜分支 `port/begonia-5.15-bringup`（基于 `common` HEAD `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`，`ASB-2025-11` 谱系，5.15.216）
> 报告口径：**只写机器可验证的事实**。凡未实测的一律进 §6「未达成」，不使用「应该能」「预计」替代证据。

---

## 0. 一句话结论

P2 产出一个**能编译、能验证、能复现、且明确不可上机**的 GKI-5.15 定制内核：在 GKI 树上改动 **9 个既有文件（+165/−1 行）** + 新增 **10 个文件（8,826 行）**，`//common:kernel_aarch64_begonia_dist` **BUILD_OK**，`nm` 证据表明 clk/pinctrl/mmc/pwrap 四套驱动与 2 个 DTB 都真的进了镜像；13 项离线检查 **PASS 13 / FAIL 0 / SKIP 0**。
**本阶段没有上过任何真机**，因此「内核能启动」这句话在本报告中不成立；P2 证明的只是「源码已进构建、符号已进镜像、设备树已能被驱动匹配」。

---

## 1. 交付物清单

### 1.1 内核代码（`sources/gki/common/`）

| 类型 | 文件 | 行数 / 字节 | 说明 |
|---|---|---|---|
| 新增 | `drivers/clk/mediatek/clk-mt6785.c` | 3,488 行 / 92,922 B | 4.14 移植，48 条活表 mux 全部转换，14 条 `CLK_OF_DECLARE_DRIVER` 别名 |
| 新增 | `drivers/pinctrl/mediatek/pinctrl-mt6785.c` | 848 行 / 39,653 B | paris 架构，13 段 reg_cal |
| 新增 | `drivers/pinctrl/mediatek/pinctrl-mtk-mt6785.h` | 2,082 行 / 48,074 B | 与 4.14 逐字节相同 |
| 新增 | `include/dt-bindings/pinctrl/mt6785-pinfunc.h` | 1,230 行 / 60,494 B | 与 4.14 逐字节相同 |
| 新增 | `include/dt-bindings/clock/mt6785-clk.h` | 499 行 / 13,742 B | sha256 与 4.14 完全相同 |
| 新增 | `arch/arm64/boot/dts/mediatek/mt6785.dtsi` | 517 行 / 15,554 B | 58 节点，22 个 MMIO 窗口 |
| 新增 | `arch/arm64/boot/dts/mediatek/mt6785.dts` | 33 行 / 901 B | Kleaf `mediatek/mt6785.dtb` |
| 新增 | `arch/arm64/boot/dts/mediatek/mt6785-begonia.dts` | 53 行 / 1,934 B | Kleaf `mediatek/mt6785-begonia.dtb` |
| 新增 | `arch/arm64/configs/begonia_gki_defconfig` | 55 行 / 2,672 B | 逐项带 Kconfig 行号证据 |
| 新增 | `build.config.begonia` | 21 行 / 802 B | Kleaf 构建配置 |
| 改动 | `BUILD.bazel` | +77 | `kernel_aarch64_begonia{,_dist,_build_config}` 三 target + `_BEGONIA_MODULE_OUTS` |
| 改动 | `drivers/pinctrl/mediatek/{Kconfig,Makefile}` | +13 | `CONFIG_PINCTRL_MT6785`（select PARIS） |
| 改动 | `drivers/clk/mediatek/{Kconfig,Makefile}` | +9 | `CONFIG_COMMON_CLK_MT6785` |
| 改动 | `drivers/mmc/host/mtk-sd.c` | +16 | `mt6785_compat` + of_match |
| 改动 | `drivers/mfd/mt6397-core.c` | +5/−1 | `mt6359-regulator` 补 `.of_compatible`（阻断性修复） |
| 改动 | `drivers/soc/mediatek/mtk-pmic-wrap.c` | +45 | `PWRAP_MT6785` 全套 + `mediatek,mt6785-pwrap` |
| 改动 | `arch/arm64/boot/dts/mediatek/Makefile` | +1 | 两个 dtb 目标 |

### 1.2 脚本与文档

| 文件 | 说明 |
|---|---|
| `scripts/build_device.sh` | 整树构建入口（内存/LTO 护栏、日志固化、`BUILD_OK/BUILD_FAILED` 机器判据） |
| `scripts/finalize_dist.sh` | **本阶段新增**：补齐 `Module.symvers`/`.config`、`depmod` 生成 `modules.dep`、写 `MANIFEST.txt` |
| `scripts/offline_verify.sh` | **本阶段新增**：13 项离线检查（幂等只读，`OFFLINE_VERIFY PASS/FAIL/SKIP` 汇总行） |
| `scripts/pack_boot_offline.py` | **本阶段新增**：boot header v2 round-trip 与离线打包（产物标 `OFFLINE_ONLY`） |
| `docs/_parts/p2_*.md` | 11 份分项说明，合计 **1,574 行** |
| `docs/P2_REPORT.md` | 本报告 |

---

## 2. 逐子系统结果

### 2.1 时钟（P2.3，`docs/_parts/p2_clk.md`）
- **可编译、已入镜像**：`clk_mt6785_init` 的 initcall 在 `vmlinux` 中存在（`__initcall__kmod_clk_mt6785__324_3486_clk_mt6785_init3`），`CONFIG_COMMON_CLK_MT6785=y`。
- **mux 转换 48/48**（活表）；任务书口径的 49 条含 1 条 `#if MT_CCF_BRINGUP` 死分支，该分支 4.14 出厂值 0、未带过来，已在文档注明。
- **compatible 兼容性陷阱（本阶段最关键的一处）**：5.15 侧 DTSI 写 `mediatek,mt6785-topckgen`，4.14 驱动注册的是 `mediatek,topckgen`；两者一个都对不上，provider 会**全部注册失败且不报错**。处理方式：驱动侧加 14 条 `CLK_OF_DECLARE_DRIVER` 别名（`clk-mt6785.c:3424-3464`），两种写法都注册，**DT 不用改**。
- **`cam_if_on()` 未打空桩**：5.15 树内 `register_pg_callback`/`spm_topapi_protect` 命中数为 0，`cam_if_on()` 按 4.14 `pg.c:5355` 语义重实现（读 SPM `PWR_STATUS 0x0160`/`PWR_STATUS_2ND 0x0164` bit25）。降级影响明确记录：无 `mediatek,mt6785-sleep` 节点时，7 条 `GATE_CAM_CHECK` 时钟门控变 no-op（保持 bootloader 状态、不写寄存器）。
- **未完成**：`clk-mt6785-pg.c`（MTCMOS 电源域）未移植，依赖的私有 SPM 接口在 5.15 不存在；PLL 实际频率、父选择、SPM 偏移 **全部 UNVERIFIED**（唯一交叉验证源是 4.14，5.15 只有 MT8183 系偏移，不适用）。

### 2.2 pinctrl（P2.2，`docs/_parts/p2_pinctrl.md`）
- **已入镜像**：`mt6785_pinctrl_init` initcall 存在，9 个 `mt6785_pinctrl*` 符号，`CONFIG_PINCTRL_MT6785=y` + `CONFIG_PINCTRL_MTK_PARIS=y`。
- **表规模实测**：pin 211（id 0..210 无空洞）／`MTK_EINT_FUNCTION` 211／`MTK_FUNCTION` 1,005／`MTK_RANGE` 13／12 张字段表共 882 条 pin-entry。
- **未改动上游一行**：`pinctrl-paris.c` / `pinctrl-mtk-common-v2.c` / `mtk-eint` 全未改；本地 `ld.lld -r` 合并验证 `mtk_*` 未定义符号 6→0。
- **未完成**：`mt6785_pinctrl_pm_ops` 这个数据符号在整树中**没有 EXPORT**（`pinctrl-paris.c:1002`），因此该驱动**不可能**做成 =m（见 §5）。

### 2.3 PMIC / pwrap / regulator（P2.6，`docs/_parts/p2_pmic.md`）
- **已入镜像**：`pwrap_mt6785` of_table 存在，`CONFIG_MTK_PMIC_WRAP=y`、`CONFIG_MFD_MT6397=y`、`CONFIG_REGULATOR_MT6359=y`，41 个 `mt6359` 符号。
- **一处阻断性修复**：`mt6397-core.c:117-120` 给 `mt6359-regulator` MFD cell 补 `.of_compatible = "mediatek,mt6359-regulator"`。没有这 5 行，`mfd-core.c:197` 的 OF 分支不执行，regulator 的 `of_node` 恒为 NULL，DT 里 41 条轨的 `regulator-min/max-microvolt` 会**静默失效**——这是「编译成功但功能静默缺失」的典型样例。
- **pwrap 移植范围**：`+45 行`（`PWRAP_STATE_INIT_DONE0_V2`/`PWRAP_CAP_INIT_DONE_V2` 两个宏、`PWRAP_MT6785` 枚举、`pwrap_common_init_reg_clock()` MT6785 case、cipher 组、`pwrap_mt6785` 描述符、of_match、probe 的 `mask_done`）。
- **未移植**：WACS3/INIT_DONE3、ARB_V2、MONITOR_V2/MPU、bridge ⇒ 多主仲裁与 bus 错误监控**不等价**，属上板验证项。
- **给 DT 的交接已记录**：PMIC 子节点 compatible 必须是 `"mediatek,mt6359"`（不是 4.14 的 `mediatek,mt6359-pmic`）；regulator 必须新增一层 `regulators { }` 容器；RTC 用 `"mediatek,mt6358-rtc"`；MT6359 **没有 VMCH/VMC/VTP 轨**，SD 卡与 touch 需改 fixed-regulator。

### 2.4 eMMC（P2.5，`docs/_parts/p2_mmc.md`）
- **重要事实纠正**：4.14 begonia 用的**不是** `mtk-sd.c`，而是 MTK 私有 ComboA（`CONFIG_MMC_MTK_PRO=y`、`CONFIG_MMC_MTK is not set`、`compatible = "mediatek,msdc"`）。5.15 侧只能在 `mtk-sd.c` 上加 16 行 `mt6785_compat`。
- **已入镜像**：`mt_msdc_driver_init` initcall 存在，`CONFIG_MMC_MTK=y`、`CONFIG_MMC_CQHCI=y`。
- **寄存器偏移逐项核对一致**（CFG/IOCON/SDC_CFG/CMD/RESP0/ADV_CFG0/EMMC_IOCON/DMA_SA/DMA_CFG/PATCH_BIT/PATCH_BIT1/PAD_TUNE0/PAD_DS_TUNE/EMMC50_CFG0）。
- **已知风险**：`PATCH_BIT1` 5.15 写 `0xffff4089` 而 4.19 MT6785 写 `0xfffe4089`（差 bit16）；5.15 无 MTK inline crypto/FDE；HS400 无 begonia 实测值。**当前 `mt6785.dtsi` 的 mmc0 缺 `pinctrl-names/pinctrl-0/pinctrl-1`，probe 会硬性失败**（见 §6）。

### 2.5 设备树（P2.4，`docs/_parts/p2_dts.md`）
- **已进产物**：dist 中 `mt6785.dtb`（7,383 B）与 `mt6785-begonia.dtb`（7,403 B）；`strings` 实测 compatible：`xiaomi,begonia` / `mediatek,mt6785` / `mediatek,mt6577-sysirq` / `mediatek,mt6785-topckgen` / `-infracfg_ao` / `-apmixed` / `-pinctrl` / `-wdt`。
- **校验**：58 节点、dtc 0 error/0 warning、`dtb→dts→dtb` 字节完全一致、30 label / 13 引用 / 0 未解析、22 个 MMIO 窗口两两重叠 0 处。
- **三个必须知道的设计决定**：①GIC `#interrupt-cells=<3>`（照 4.14 `mt6785.dts:405`，5.15 `irq-gic-v3` 只要求 `param_count>=3`，不做无收益改写）；②pinctrl `#interrupt-cells` 由 4.14 的 4 改为 **2**（5.15 mtk-eint 域语义）；③根 compatible 用小写 `mediatek,mt6785`（4.14 写的是大写 `mediatek,MT6785`，Linux 匹配区分大小写）。
- **reserved-memory 陷阱**：9 块照抄 4.14，其中 `reserve-memory-ssmr`(0x1000) 与 `zmc-default`(0x2d000000=720 MiB) 的 alloc 窗口 `0xc0000000+0x400000000` 与 `/memory` 无交集 ⇒ 当前**必然分配失败**（bring-up 阶段不会凭空少 720 MiB）；但真机 LK 会覆盖 memory/chosen，届时可能真的成功——启动后内存异常先查这里。实际会切走的只有 ~33.1 MiB。
- **未跑 `dtbs_check`**：bindings 里没有 mt6785/mt6779 的 schema（`grep -rl mt6785 bindings/` 零命中），跑了只会报「matched no schema」。

---

## 3. 集成构建（P2.8）

### 3.1 结果

| 项 | 值 |
|---|---|
| 目标 | `//common:kernel_aarch64_begonia_dist` |
| 结论 | **BUILD_OK**（`logs/device_build_20261212_050124.log`，退出码 0） |
| 完整编译那次 | `logs/device_build_20261212_044552.log`：**261.9 s**，峰值 **8.68 GiB**，`--jobs=4`，thin LTO |
| 收尾构建 | 32 s（同一 bazel 输出目录，增量：仅模块声明与 dist 复制步骤重跑） |
| bazel out | 16 G |
| kernel release | `5.15.216-android14-11-maybe-dirty`（`-maybe-dirty` 是 Kleaf `--config=nogit` 的默认行为，**不是源码脏**） |

### 3.2 产物（`artifacts/dist_begonia/`，**76 个文件**，含 `MANIFEST.txt` 逐文件 sha256）

| 文件 | 大小 | 备注 |
|---|---|---|
| `Image` | 40,421,888 B | `Linux kernel ARM64 boot executable Image, little-endian, 4K pages` |
| `Image.gz` | 15,644,606 B | 预算 47,185,920 B（余量 67%） |
| `Image.lz4` | 18,757,532 B | 预算 53,477,376 B |
| `vmlinux` | 539,792,136 B | |
| `System.map` | 10,650,871 B | |
| `Module.symvers` | 901,361 B | `finalize_dist.sh` 补入 |
| `.config` | 196,018 B / 7,187 行 | `finalize_dist.sh` 补入 |
| `modules.dep` | 59 行 | `depmod` 现生成 |
| `.ko` | **59 个** | 58 个在 GKI 列表内 + `mediatek-cpufreq-hw.ko` |
| `mt6785.dtb` / `mt6785-begonia.dtb` | 7,383 / 7,403 B | |

### 3.3 配置求解（`artifacts/dist_begonia/.config` 实测）

```
CONFIG_ARCH_MEDIATEK=y        CONFIG_PINCTRL_MTK_PARIS=y    CONFIG_PINCTRL_MT6785=y
CONFIG_COMMON_CLK_MT6785=y    CONFIG_MTK_PMIC_WRAP=y        CONFIG_MFD_MT6397=y
CONFIG_REGULATOR_MT6359=y     CONFIG_MMC_MTK=y              CONFIG_MMC_CQHCI=y
CONFIG_SERIAL_8250_MT6577=y
```
显式 not-set 的兄弟 SoC（`PINCTRL_MT6765/MT6779/MT6797`、`COMMON_CLK_MT6765/MT6779`）确认未开启。

### 3.4 符号审计（`llvm-nm` 实测，这是「真进镜像」的唯一硬证据）

| 子系统 | 实测符号 |
|---|---|
| clk | `__initcall__kmod_clk_mt6785__324_3486_clk_mt6785_init3` |
| pinctrl | `__initcall__kmod_pinctrl_mt6785__367_845_mt6785_pinctrl_init3`，9 个 `mt6785_pinctrl*` |
| mmc | `__initcall__kmod_mtk_sd__514_2934_mt_msdc_driver_init6` |
| pwrap | `pwrap_mt6785`（of_table） |
| regulator | 41 个 `mt6359*` |
| DT/clk | 68 个 `mt6785` 定义符号 + 14 个 `__of_table_mtk_*_mt6785`（apmixedsys/apu0/apu1/apu_conn/apu_vcore/audio/camsys/imgsys/infracfg_ao/mfg_cfg/mmsys_config/topckgen/vdec_top_global_con/venc_global_con） |
| 反向检查 | `nm -u vmlinux | grep -Ei 'mt6785|mtk6785'` → **0 条** |

### 3.5 构建失败与修复（全部留痕，共 5 次真实失败 + 4 次硬件崩溃）

| # | 日志 | 现象 | 根因 / 修复 |
|---|---|---|---|
| 1 | `034010` | `missing input file '//common:begonia_gki_defconfig'` | `defconfig_fragments` 标签须带路径 → `arch/arm64/configs/begonia_gki_defconfig` |
| 2 | `034156` | `No rule to make target 'mediatek/mt6785.dtb'` | DTS 尚未落地（DT 工程师 04:00 交件后自愈） |
| 3 | `041026` | `-Werror: whitespace recommended after macro name`（6 errors） | `mtk-pmic-wrap.c` 两个宏被写成 `PWRAP_..._V2[spaces]+BIT(n)`；**由协作者编辑事故引起，复查时已自愈为正确形式**，非上游问题 |
| 4 | `044552` | `The following kernel modules are built but not copied`（59 个 .ko） | `ARCH_MEDIATEK=y` 打开了 GKI 基线外模块，`module_outs` 为空 |
| 5 | `045524` | `filegroup rule ... conflicts with existing filegroup rule` | `module_outs` 重复：59 个里有 58 个本就在 `modules.bzl` 的 GKI 列表 → 只保留 `mediatek-cpufreq-hw.ko` |
| — | 4 次 | VM 被 Machine Check 打死 | 宿主硬件故障，见 §7 |

---

## 4. 离线验证（P2.9 / P2.10，`docs/_parts/p2_offline.md`）

### 4.1 套件与结果

`scripts/offline_verify.sh`（幂等只读，13 项，缺输入报 SKIP 不报 FAIL）。第二轮（产物就绪后）实测：

```
$ bash scripts/offline_verify.sh --dist artifacts/dist_begonia
OFFLINE_VERIFY PASS=13 FAIL=0 SKIP=0
```
日志：`logs/offline/offline_verify_20261212_051831.log`

| # | 检查项 | 结果 | 实测数字 |
|---|---|---|---|
| 1 | `build_exit` | PASS | 最近构建日志 exit=0 且含 `BUILD_OK` |
| 2 | `artifacts_present` | PASS | 核心 7/7；`modules.builtin`(22,069 B)、`modules.builtin.modinfo`(139,569 B) 均在 dist |
| 3 | `arch_check` | PASS | `vmlinux` = ELF64 + `EM_AARCH64`(183)；`Image` = ARM64 boot image 魔数 |
| 4 | `version_check` | PASS | `5.15.216-android14-11-maybe-dirty`（按 `5.15.216` 子串判定） |
| 5 | `config_diff` | PASS | vs 源码 `gki_defconfig`(743 条)：added 5,025 / removed 0 / changed 1 / same 742；dist `.config` 5,768 条 |
| 6 | `kmi_symbols` | PASS | missing **0**、extra 7,916；build_syms 14,607 / ref_syms 7,032 |
| 7 | `module_deps` | PASS | 59 entries / 59 `.ko` / deps_missing 0 |
| 8 | `dts_compile` | PASS | 2/2 编译成功、warnings 0、`dtb→dts→dtb` 字节一致、dtb 7,403/7,383 B |
| 9 | `pinctrl_tables` | PASS | 13 / 211 / 1,005（与 4.14 一致） |
| 10 | `image_budget` | PASS | `Image` 余量 26,686,976 B；`Image.gz` 余量 31,541,314 B；`Image.lz4` 余量 34,719,844 B |
| 11 | `boot_roundtrip` | PASS | `ROUNDTRIP_IDENTICAL`：19/19 字段、重建字节一致 |
| 12 | `warnings` | PASS | 最近构建日志 `warning:` **0 条** |
| 13 | `link_symbols` | PASS | required **12/12**、of_table **14**（≥10）、`undefined_mt6785=0`、`mt6785` 定义符号 **68** |

### 4.2 第 13 项 `link_symbols` 的实测符号（这是 P2 相对 P1 的硬区别）

P1 的 GKI 基线里没有一颗 Mediatek 驱动；P2 必须证明「驱动真的进了镜像」，而不只是「源码在树里」。`llvm-nm` 实测：

- pinctrl：`mt6785_pinctrl_probe`、`mt6785_pinctrl_driver`、`mt6785_pinctrl_of_match`、`mtk_pins_mt6785`
- clk：`clk_mt6785_init`、`mt6785_clk_lock`、`mtk_topckgen_mt6785_of_clk_init_driver`
- mmc：`mt_msdc_driver`、`mt_msdc_ops`（+ `kmod_mtk_sd` 的 initcall）
- pwrap：`pwrap_init`、`pwrap_mt6785`、`pwrap_drv`
- 14 个 `__of_table_mtk_*_mt6785`：apmixedsys / apu0 / apu1 / apu_conn / apu_vcore / audio / camsys / imgsys / infracfg_ao / mfg_cfg / mmsys_config / topckgen / vdec_top_global_con / venc_global_con
- 反向判据：`nm -u vmlinux | grep -Ei 'mt6785|mtk6785'` → **0 条**
- 候选名修正（避免方法学错误）：`mtk_paris_pinctrl_probe` 在 vmlinux 只有 `__crc_*`（CRC 不是可调用符号）→ 改用 `mt6785_pinctrl_probe`；`mtk_sd_probe` 实测**不存在** → 改用 `mt_msdc_driver`/`mt_msdc_ops`。

报告：`logs/offline/link_symbols_20261212_051833.txt`

### 4.3 离线启动镜像（P2.9）

- **round-trip（只读，原始镜像不动）**：真实 `__boot_stock.img`（67,108,864 B）解包 → 用完全相同的参数重新打包 → 再解包比对：`ROUNDTRIP_IDENTICAL`，19/19 字段一致、重建字节完全一致；声明镜像 21,460,992 B sha256 `8c29c747…35b47fb`；AVB footer 704 B vbmeta 正常。
- **`--pack`（离线实验包）**：`logs/offline/boot/pack_20261212_051759/boot_EXPERIMENTAL_OFFLINE_ONLY.img`，**17,475,584 B**，sha256 `9cf7c595…4360a`，`PACK_GEOMETRY_MATCH=6/6`，预算余量 49,633,280 B。输入 = dist `Image.gz` + 原厂 ramdisk + dist `mt6785-begonia.dtb`。同目录 `README_OFFLINE.md` 明确 `OFFLINE_ONLY / UNTESTED / 不得刷入设备`，**全文不含 fastboot 字样**，未生成任何刷机命令或脚本。

### 4.4 覆盖边界（必须与结论一起引用）

- QEMU virt 测试**不能**证明 MT6785 能启动；
- DTB 编译成功**不等于**设备树运行正确（`dtbs_check` 因 bindings 无 mt6785 schema 无法执行）；
- 离线 round-trip 与 `--pack` 成功**不等于** bootloader 能加载（仅证明 header/对齐/几何自洽）。

---

## 5. 模块化边界结论（P2.7，`docs/_parts/p2_module_boundary.md`）

在 8,750 行新文件 + 9 个 GKI 文件补丁的实装结果上重评「哪些能留在 GKI 主体之外」：

| 驱动 | 结论 | 依据 |
|---|---|---|
| pinctrl | **CONDITIONAL-NO** | 只差 1 个数据符号：`mtk_paris_pinctrl_pm_ops`（`pinctrl-paris.c:1002`）**全树无 EXPORT** ⇒ =m 必 Unknown symbol。另纠正一个常见误判：`PINCTRL_MTK_PARIS` 不会被 `select` 拉到 =m，反而被 6 个兄弟 SoC 的 `default ARM64 && ARCH_MEDIATEK` 钉死在 =y |
| mtk-sd | **CONDITIONAL-YES** | 16/16 个 `mmc_*` 全在 KMI；但 `cqhci_*` 0/3 在 KMI 且标准 `gki_defconfig` 没开 `CONFIG_MMC_CQHCI`，而 rootfs 在 eMMC ⇒ 技术上可行、工程上不建议 |
| pwrap | **NO** | +45 行是寄生补丁，无法以文件为单位外置 |
| clk | **不可外置（永久）** | `CLK_OF_DECLARE_DRIVER` 段在模块加载时永不被 `of_clk_init()` 扫描，加载也不注册 clock |

**三分类计数**：必须内建 **6 子系统**（clk/pinctrl/pmic/mmc/DT/config），可零改动外置 **0 项**，需新增 KMI 导出 **最少 5 个符号**（pinctrl 2 + cqhci 3）+ core 配置 1 项 + core 源码 1 行。
**双轨差异**：字面 13 条指令（8 `=y` + 5 not-set），求解后 **+60 enabled**（8 显式 + 7 依赖闭包 + 45 自动连带），**−80 全是 `<absent>→n` 伪差异**。其中 45 条连带项属「配置污染」，零风险可清。
**一句话判定**：`kernel_aarch64_begonia` 是 **GKI-derived 定制内核**，不是「标准 GKI + vendor modules」。回归优先级：P0 清 45 条污染 → P1 树外外设全 =m → P2 再考虑 pinctrl（clk 永不可行）。

---

## 6. 偏离与未达成（严格口径）

1. **未上机、未刷机**：`fastboot flash` 一次都没执行；所有镜像产物标 `OFFLINE_ONLY / UNTESTED`，不生成任何刷机脚本。S1–S5 的全部判据（`/proc/consoles` 有 `ttyS0`、`/proc/interrupts` 有 `MT_SYSIRQ`、`sdc34` 首 8 字节 `ANDROID!`）**一条都没验**。
2. **mmc0 目前 probe 必失败**：`mt6785.dtsi:385-414` 的 mmc0 缺 `pinctrl-names/pinctrl-0/pinctrl-1`，且 clocks 依赖尚未交付的 clk provider 节点，节点本身仍是 `disabled`。
3. **pwrap/PMIC/regulator 节点仍 `disabled`**：驱动已进镜像，但 DT 侧尚未接线（交接内容见 `p2_pmic.md`：PMIC compatible `mediatek,mt6359`、新增 `regulators {}` 容器、41 轨整体缩进一层、RTC 改 `mediatek,mt6358-rtc`）。
4. **uart0 bus clock 用 `clk26m` 显式 shim**（真 bus clock 依赖 clk provider 的 `INFRACFG_AO_UART0_CG`）；`cpu-idle-states` 故意不接线（MTK 私有 `psci-suspend-param` 需匹配 TF-A/PSCI，误开会 hang）。
5. **未跑官方 ABI target**：只做了符号面（`Module.symvers` + `.stg` 7,032 符号）比对，未运行 `kernel_aarch64_abi` 目标，因此**不能声称**「通过 GKI 认证」或「KMI 完全兼容」。
6. **构建用 thin LTO**，非 full LTO；未做 P2 版本的逐位可复现（P1 的 `repro` 结论不自动继承到 device 目标）。
7. **`modules.builtin` / `modules.builtin.modinfo` 已在 dist**（22,069 B / 139,569 B）——首轮误判为缺项，第二轮 `artifacts_present` 实测为 present。
8. **45 条配置污染未清理**：GKI 兄弟 SoC 驱动被连带编入（体积/编译时间虚高），清理动作留到 P0 回归项。
9. **4 个 reserved-memory 的 alloc 窗口疑点**、**PATCH_BIT1 bit16 差异**、**MT6359 vs MT6359P 变体未确认**（probe 按 HWCID ≥0x5930 选择，`ldo_vemc`/`buck_vcore` 电压范围两者不同）—— 全部是**上板验证项**，本阶段无法闭环。

---

## 7. 环境故障：宿主 Machine Check Exception（阻断性，非工程缺陷）

构建期间 WSL2 虚拟机被宿主硬件异常打死 **4 次**，`%LOCALAPPDATA%\Temp\wsl-crashes\kernel-panic-*.txt` 记录：

| 时间 | 签名 |
|---|---|
| 04:02:50 / 04:21:13 / 04:28:46 / 04:38:44 | `mce: [Hardware Error]: CPU N: Machine Check Exception: 4 Bank 0: b200000080060001` + `PROCESSOR 0xb0671` + `Machine check: Processor context corrupt` + `Kernel panic - not syncing: Fatal machine check` |

- 失败核在 5 / 8 / 19 之间漂移（非固定核心）；`MCi_STATUS` 解码 **VAL=1 / UC=1 / PCC=1** ⇒ 不可纠正、处理器上下文损坏。
- 发作条件为**构建高负载**；2026-11 上旬同一台机器做过 1,426 s full-LTO 与多次 24 分钟构建均未复现 ⇒ 推断为**宿主硬件近期劣化**（内存/供电/散热），不是 WSL 或工程配置问题。
- 缓解措施：`JOBS` 8→4；改用 `D:\Project\REDMI\__wsl\lead\build_loop.ps1` 自动重试（每次尝试独立日志、`BUILD_OK` 退出、`BUILD_FAILED` 停下待查、否则 8 s 后重试）。之所以可行：bazel 输出目录与 make 时间戳使每次重试都能累积进度。
- **建议**：在继续 P3（上机）之前先做宿主稳定性排查（内存测试 / 清灰 / 电源 / BIOS 更新），否则 S1 阶段的串口日志抓取会反复被中断。

---

## 8. 风险与下一步

### 8.1 进入 S1 之前必须补齐
1. **mmc0 的 pinctrl 组**（`mt6785.dtsi:385-414`）——否则 eMMC 永远不 probe。
2. **clk provider 节点**：audio/camsys/imgsys/mfgcfg/mmsys_config/vdec_gcon/venc_gcon/apu_conn/apu_vcore/apu0/apu1 + `sleep@10006000`；并把 uart0 的 `clocks` 从 `clk26m` shim 换成真正的 `INFRACFG_AO_UART0_CG`。
3. **pwrap/PMIC/regulator 节点接线**（见 §6.3），这是 S3 判据的核心。
4. **宿主 MCE 排查**（§7）。

### 8.2 风险清单（继承 P0 风险登记）
- **R-01 静默失败**：compatible 大小写/别名不匹配时 driver probe 静默跳过（已在 clk 上真实发生过一次）。
- **R-02 配置污染**：45 条连带开启使「GKI 合规」表述失真。
- **R-03 无 vendor_boot**：DTB 没有官方投递通道，镜像层必然偏离官方产物。
- **R-04 PMIC 变体**：MT6359 vs MT6359P 未确认，regulator 电压上限不同，选错会烧外设。
- **R-05 reserved-memory 720 MiB 陷阱**：真机 LK 覆盖 memory 后可能真的分配成功。

---

## 附录 A：复现命令

```bash
# 整树构建（含 finalize_dist 自动补齐 dist）
cd /home/Fog/projects/begonia-gki-5.15
JOBS=4 LTO=thin bash scripts/build_device.sh

# 13 项离线检查
bash scripts/offline_verify.sh --dist artifacts/dist_begonia

# boot header v2 round-trip（只读，原始镜像不动）
python3 scripts/pack_boot_offline.py --roundtrip
```

## 附录 B：文档索引

| 文档 | 内容 |
|---|---|
| `docs/P2_BRINGUP_PLAN.md` | P2 阶段划分、依赖图、三周门槛判据 |
| `docs/_parts/p2_boot_baseline.md` / `p2_bringup_boot_stage.md` | P2.0 基线、P2.1 启动阶段拆解 |
| `docs/_parts/p2_candidates.md` / `p2_first_driver.md` | P2.2 候选与首次驱动移植 |
| `docs/_parts/p2_clk.md` / `p2_pinctrl.md` / `p2_mmc.md` / `p2_pmic.md` / `p2_dts.md` | 五个子系统移植说明 |
| `docs/_parts/p2_module_boundary.md` | 模块化边界重评（GKI vs vendor module） |
| `docs/_parts/p2_offline.md` | 离线验证套件与实测结果 |
| `docs/P1_*` / `docs/P0_*` | 前一阶段报告（构建、复现、镜像、链路） |
