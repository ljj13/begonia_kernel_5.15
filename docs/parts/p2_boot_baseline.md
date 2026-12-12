# P2 启动阶段与设备树基线（离线预研）

> 任务：Lead 指派 task-16（面板缺失，补建为 task-14）。范围：**严格离线**——只用仓库内已有文件，不联网、不起 bazel、不写设备、不刷机、不改他人文件。
> 证据标签：`[V]` = 本次从源码/文件逐行核对；`[I]` = 由 `[V]` 推导；`[S]` = 推测（需后续验证）。
> 路径约定：`G` = `sources/gki/common`（android14-5.15-2026-10_r1，commit afaaa030）；`D` = `sources/ref/xiaomi-begonia-dev_aosp-13/arch/arm64/boot/dts/mediatek`。行号均为该文件内行号。
> 行号约定：正文中写作 `文件:行号` 的为完整引用；表格内写作 `:行号` 的，文件由该表表头或同句给出。

## 0. 结论摘要

1. **5.15 有完整的 MT6779 启动基线，但没有一行 MT6785 代码**：`G` 全树（drivers/ + arch/arm64/boot/dts）`mt6785` 出现 **0 次**，`mt6779` 出现在 23 个驱动文件 [V]。begonia `mt6785.dts`（5,654 行 / 619 个顶层节点 / 577 个带 compatible）中只有 **21 个 compatible 能在 5.15 命中**，556 个未命中 [V]。
2. **IRQ 是唯一"零驱动改动"的子系统**：`irq-mtk-sysirq.c:235` 全文件唯一一条 `IRQCHIP_DECLARE(mtk_sysirq, "mediatek,mt6577-sysirq", …)`，而 begonia 的 sysirq 节点用的正是这个字符串 [V] ⇒ 不需要新增 compatible、不需要改驱动。
3. **PMIC 是最大的结构差**：`mt6359_devs[0]` 没有 `of_compatible`（`mt6397-core.c:116-124`），`mfd-core.c:197` 因此跳过 DT 匹配，regulator 平台设备 `of_node = NULL`，`of_regulator.c:469` 直接返回 ⇒ **MT6359 的 regulator 在 5.15 拿不到 DT init data，`vmmc-supply` 等 phandle 无法解析** [V]。
4. **eMMC 只认 `mediatek,mt6779-mmc`**（`mtk-sd.c:597`），且只解析 7 个 DT 属性（`mtk-sd.c:2502-2523`）；`cust_mt6785_msdc.dtsi` 的 vendor 属性（index / clk_src / host_function / register_setting / bootable / pinctl）**全部无解析** [V]。
5. 三条硬约束（§6）决定 S1–S4 的可行边界，其中"pio 结构不兼容 + PMIC 中断依赖 pio"构成必须在 S3 前解开的循环依赖。

## 1. 5.15 现成 MTK 启动基线盘点

### 1.1 `G/arch/arm64/boot/dts/mediatek/mt6779.dtsi`（288 行 / 6,907 B，24 个节点）[V]

| 节点 | compatible | 行号 | 对 begonia 的可用性 |
|---|---|---|---|
| psci | `arm,psci-0.2` | :19-20 | begonia 用 `arm,psci-1.0`（`D/mt6785.dts:263`），5.15 `psci.c:620-621` 两者都认 ⇒ 保留 1.0 |
| cpus | cortex-a55 ×6 / cortex-a75 ×2 | :30-79 | begonia 是 4×A55+4×A75（MT6785），**核数与拓扑需重写** |
| pmu | `arm,armv8-pmuv3` | :85-86 | 可直接用 |
| clk26m / clk32k | `fixed-clock` | :91-99 | 可直接用 |
| timer | `arm,armv8-timer` | :105-106 | 可直接用 |
| soc | `simple-bus` | :114-117 | 可直接用 |
| gic | `arm,gic-v3`，**`#interrupt-cells=<4>`**，reg 仅 GICD+GICR | :120-127 | 见 §2.2（3-cell 仍可用） |
| ppi-partitions | — | :129-136 | 4-cell 才需要；3-cell 方案可删 |
| sysirq | `mediatek,mt6779-sysirq`,`mediatek,mt6577-sysirq` | :141-146 | **begonia 已用第二串 ⇒ 直接可用** |
| topckgen | `mediatek,mt6779-topckgen`,`syscon` | :150-151 | 需改名（begonia 是 `mediatek,topckgen`） |
| infracfg_ao | `mediatek,mt6779-infracfg_ao`,`syscon` | :156-157 | 需改名 |
| pio | `mediatek,mt6779-pinctrl`,`syscon`，9 段 reg + reg-names，`#interrupt-cells=<2>` | :162-183 | **结构需重写**（见 §6.3） |
| apmixed | `mediatek,mt6779-apmixed`,`syscon` | :186-187 | 需改名 |
| pwrap | `mediatek,mt6779-pwrap` | :192-199 | 需改名（begonia 是 `mediatek,mt6785-pwrap`） |
| devapc | `mediatek,mt6779-devapc` | :201-202 | 非启动必需 |
| uart0/1/2 | `mediatek,mt6779-uart`,`mediatek,mt6577-uart` | :209/219/229 | **begonia 已用第二串 ⇒ 直接可用** |
| audio / mfgcfg / mmsys / imgsys / vdecsys / vencsys / camsys / ipesys | `mediatek,mt6779-*` | :239-282 | 非 S1–S4 范围 |

**mt6779.dtsi 没有**：mmc/msdc、i2c、spi、usb、spmi、thermal、efuse、rtc、wdt、keypad、iommu、显示控制器（只有 mmsys syscon）、PMIC 子节点 [V]。PMIC 模型在独立的 `mt6358.dtsi`（10,048 B）；**5.15 没有 `mt6359.dtsi`** [V]。

### 1.2 `mt6779-evb.dts`（32 行 / 462 B）[V]
`model = "MediaTek MT6779 EVB"`、`compatible = "mediatek,mt6779-evb","mediatek,mt6779"`、`aliases { serial0 = &uart0; }`、`memory@40000000 { reg = <0 0x40000000 0 0x1e800000>; }`、`chosen { stdout-path = "serial0:921600n8"; }`、`&uart0 { status = "okay"; }`。⇒ **P2 最小 DTS 的板级骨架可直接照抄这 5 行**（改 memory 大小与 stdout-path 波特率）。

### 1.3 与 begonia `mt6785.dts` 的三类对照（577 个带 compatible 的节点）[V]

| 类别 | 计数 | 代表项（compatible + 行号） |
|---|---|---|
| **A. 可直接改名复用**（5.15 有同族驱动，仅字符串不同） | 约 12 | `mediatek,mt6577-sysirq`(:417 无需改)、`mediatek,mt6577-uart`(:2091 无需改)、`mediatek,mt6765-spi`(:2335 无需改)、`mediatek,mt6785-pinctrl`(:540→`mt6779-pinctrl`)、`mediatek,mt6785-pwrap`(:618→`mt6779-pwrap`)、`mediatek,topckgen`(:445→`mt6779-topckgen`)、`mediatek,infracfg_ao`(:451→`mt6779-infracfg_ao`)、`mediatek,apmixed`(:607→`mt6779-apmixed`)、`mediatek,msdc`(:2899→`mt6779-mmc`)、`mediatek,mt6768-auxadc`(:2057→`mt6765-auxadc`)、`mediatek,toprgu`(:576→`mt6589-wdt`)、`mediatek,efusec`(:3008→`mediatek,efuse`) |
| **B. 需重写**（结构/属性不兼容） | 约 8 | `arm,gic-v3`(:403，3-cell + INT_POL 第三段)、`mediatek,mt6785-pinctrl`(:540，`reg_bases` 8 个 syscon + 4-cell 中断)、`mediatek,mt6359-pmic`(:625，需改 `mediatek,mt6359` + 2-cell 中断)、`mediatek,msdc`(:2899，reg 需两段 + 时钟名 + pinctrl 状态名)、`mediatek,mt6785-mtu3`(:2608→`mediatek,mtu3`)、`mediatek,mt6785-phy`(:2652→`generic-tphy-v2`)、`mediatek,iommu_v0`(:834，需 `mediatek,larbs`/`larb-id`/`smi` 三属性)、`mediatek,kp`(:664，5.15 无 mtk-kpd) |
| **C. 5.15 无对应驱动** | 约 15 | `mediatek,mt_soc_*`（音频 AFE/codec 全家）、`mediatek,mtkfb`(:4419)、`mediatek,dispsys`/`mediatek,mt6785-disp`、`mediatek,imgsensor`/`mediatek,isp`、`mediatek,mt6785-mfgcfg`(GPU)、`mediatek,consys`(:2518)、`mediatek,ccci`/`mddriver`(:700)、`mediatek,scp`(:786)、`mediatek,sspm`(:1975)、`mediatek,adsp_common`(:2018)、`mediatek,mt6785-dvfsrc`(:675)、`mediatek,mt6785-mcdi`(:1219)、`mediatek,mt6785-devapc`(:1305)、`mediatek,mt6785-hacc`(:595)、`mediatek,mt6785-apxgpt`(:582) |

> 说明：A 类里 `mediatek,mt6577-sysirq` / `mediatek,mt6577-uart` / `mediatek,mt6765-spi` 三项**连改名都不需要**，是 P2 唯一"零改动"的三块基石。

## 2. IRQ / 中断控制器

### 2.1 sysirq：不需要新增 compatible [V]
- `G/drivers/irqchip/irq-mtk-sysirq.c:235`：`IRQCHIP_DECLARE(mtk_sysirq, "mediatek,mt6577-sysirq", mtk_sysirq_of_init)` —— **全文件唯一一条**，没有 `mediatek,mt6785-sysirq` 也没有 `mediatek,mt6779-sysirq` 的独立条目。
- begonia `D/mt6785.dts:417-423`：`compatible = "mediatek,mt6577-sysirq"`、`reg = <0 0x0c53a650 0 0x50>`、`#interrupt-cells = <3>`、`interrupt-parent = <&gic>` ⇒ **逐字段匹配**。
- 驱动只按 `reg` 逐段 `of_address_to_resource` 建 intpol 域（`irq-mtk-sysirq.c:165-170`），不读任何额外属性 [V]。
- **结论：sysirq 节点原样保留即可，无需新增字符串、无需改驱动。** 若想与上游写法一致，可写成 `compatible = "mediatek,mt6779-sysirq","mediatek,mt6577-sysirq"`（`mt6779.dtsi:141-146` 的写法），但**不是必需**。

### 2.2 GIC：3-cell 在 5.15 仍然可用 [V]
- `irq-gic-v3.c:1479-1509` `gic_irq_domain_translate()`：`if (fwspec->param_count < 3) return -EINVAL;`，随后按 `param[0]` 区分 SPI/PPI/ESPI/EPPI/LPI ⇒ **3-cell 与 4-cell 都能解析**，第 4 个 cell 只是 PPI partition 索引。
- 5.15 的 GIC 驱动**没有任何 mediatek int-pol 处理**，只有 quirk `mediatek,broken-save-restore-fw`（`irq-gic-v3.c:1735-1736`）[V]。
- begonia 的 gic 节点（`D/mt6785.dts:403-415`）有三段 reg，第三段 `0 0x0c53a650 0 0x50 /* INT_POL */` 在 5.15 无消费者 ⇒ **建议删除第三段**（保留也无害，驱动只取 GICD/GICR）。
- **取舍**：保持 3-cell（改动最小，不需要 ppi-partitions）；若将来要 PPI 亲和性分区，再改 4-cell + 加 `ppi-partitions`。

### 2.3 cirq / apirq：无匹配，建议丢弃 [V]
`irq-mtk-cirq.c:298` 只认 `mediatek,mtk-cirq`，属性 `mediatek,ext-irq-range`（`irq-mtk-cirq.c:267,272`）；begonia 的 `apirq`（`D/mt6785.dts:601`，`mediatek,apirq`）无匹配。apirq 非启动必需，**S1–S4 直接不写该节点**。

## 3. PMIC / regulator（MT6359）

### 3.1 匹配链（三段，每段都要改）[V]
1. **pwrap**：`mtk-pmic-wrap.c:2074-2104` 的 pwrap 表含 `mediatek,mt6779-pwrap`（`:2080`），**无 mt6785** ⇒ begonia `D/mt6785.dts:618` 的 `mediatek,mt6785-pwrap` 必须改名。
2. **PMIC 本体**：`mt6397-core.c:249-258` 的 `mt6397_of_match` 含 `mediatek,mt6323`(:249)、`mediatek,mt6358`(:252)、**`mediatek,mt6359`(:255)**、`mediatek,mt6397`(:258) ⇒ begonia `D/mt6785.dts:625` 的 `mediatek,mt6359-pmic` 必须改成 **`mediatek,mt6359`**（去掉 `-pmic`）。
3. **regulator 子设备**：`mt6359_devs`（`mt6397-core.c:116-124`）= `{ .name = "mt6359-regulator" }`（**无 of_compatible**）、`{ .name = "mt6359-rtc", .of_compatible = "mediatek,mt6358-rtc" }`、`{ .name = "mt6359-sound" }`。

### 3.2 关键缺口：MT6359 regulator 拿不到 of_node [V]
- `mfd-core.c:197`：`if (IS_ENABLED(CONFIG_OF) && parent->of_node && cell->of_compatible)` —— cell 没有 `of_compatible` 时整段跳过，`pdev->dev.of_node` 保持 NULL（`:222-225` 还会打 `Failed to locate of_node` 警告）。
- `of_regulator.c:469`：`if (!dev->of_node || !desc->of_match) return NULL;` ⇒ 直接返回，**既不读 init data，也不设置 `config->of_node`**。
- 后果：`rdev->dev.of_node == NULL` ⇒ `vmmc-supply = <&mt_pmic_vemc_ldo_reg>` 这类 phandle **解析不到任何 regulator**，`regulator_get_optional()` 返回 `-ENODEV`。
- 对比：`mt6358_devs` 的 regulator cell **有** `of_compatible = "mediatek,mt6358-regulator"`，所以 mt6358 在 5.15 是正常的 [V]。

### 3.3 DTS 结构差 [V]

| 维度 | 4.14 `D/mt6359.dtsi`（13,835 B / 509 行） | 5.15 `mt6359-regulator.c`（997 行） | 5.15 `mt6358.dtsi`（10,048 B） |
|---|---|---|---|
| regulator 容器 | `mt6359regulator { compatible="mediatek,mt6359-regulator"; buck_vs1{…} … }`，**无 `regulators` 包裹层** | 宏里 `.regulators_node = of_match_ptr("regulators")`（`mt6359-regulator.c:48-50`）⇒ 要求 `regulators` 子节点 | `mt6358regulator { … buck_vdram1{…} }`，**也无包裹层** |
| 驱动侧容器要求 | — | 有（`regulators`） | 无（`mt6358-regulator.c` 宏不设 `regulators_node`） |
| 子节点数 | **41 个**（buck_vs1…ldo_vsram_proc1） | **63 条宏**（mt6359 / mt6359p 两张表，每表约 32 个） | — |
| 名称匹配 | `buck_vs1`、`ldo_vemc` 等 | `MT6359_LDO("ldo_vemc", …)`（`mt6359-regulator.c:635`）⇒ **名称能对上** | — |
| 4.14 独有、5.15 无对应 | `ldo_vaud18`、`ldo_vusb`、`ldo_vsram_proc2`、`ldo_vcn18`、`ldo_vfe28`、`ldo_vaux18`、`ldo_vbif28`、`ldo_vsram_md`、`ldo_vsram_proc1`（9 个） | — | 多余节点被忽略，无害 |

### 3.4 两条修法（都需改驱动，二选一）
- **修法 A（推荐，改动最小）**：`mt6397-core.c` 给 `mt6359_devs[0]` 加 `.of_compatible = "mediatek,mt6359-regulator"`；同时在 DTS 里把 41 个 regulator 子节点包进 `regulators { }`。⇒ 驱动零改动，只改 DTS + 1 行 mfd cell。
- **修法 B**：同上加 `of_compatible`，并把 `mt6359-regulator.c` 宏里的 `.regulators_node` 删掉（对齐 mt6358 的写法）⇒ DTS 不用加包裹层。
- 影响面：**eMMC 可降级启动**（mmc core 把 `-ENODEV` 当作"无 vmmc"，而 VEMC 由 LK/preloader 已打开）；但 **cpufreq/DVFS（`proc-supply`）、GPU、显示、音频全部依赖 regulator phandle**，必须在 S5 之前修好。

## 4. eMMC 早期挂载（mtk-sd）

### 4.1 of_match：只有 mt6779 [V]
`G/drivers/mmc/host/mtk-sd.c:589-597`：`mt8135`、`mt8173`、`mt8183`、`mt2701`、`mt2712`、`mt7622`、`mt8516`、`mt7620`、**`mediatek,mt6779-mmc`（:597）**。**无 `mt6785`、无 `mediatek,msdc`** ⇒ begonia `D/mt6785.dts:2899` 的 `compatible = "mediatek,msdc"` 必须改。

### 4.2 `cust_mt6785_msdc.dtsi`（4,172 B / 199 行）逐属性表 [V]

| 4.14 属性 | 5.15 `mtk-sd.c` 是否解析 | 处置 |
|---|---|---|
| `compatible = "mediatek,msdc"` | 否（表里没有） | **改 `mediatek,mt6779-mmc`** |
| `reg = <0 0x11230000 0 0x10000>` | 需要两段（msdc + msdc0_top） | **合并 `msdc0_top@11f50000` 为第二段**（参考 `mt8183.dtsi:1011-1021`） |
| `interrupts = <GIC_SPI 101 …>`（`D/mt6785.dts:2902`） | 通用 | 保留 |
| `clocks = <infracfg_ao MSDC0_SCK_CG>,<MSDC0_CG>,<AES_UFSFDE_CG>` + `clock-names = "msdc0-clock","msdc0-hclock","msdc0-aes-clock"` | 只认 `"source"`(必需)、`"hclk"`(必需)、`"bus_clk"`/`"source_cg"`/`"sys_cg"`(可选)（`mtk-sd.c:2535-2553`） | **时钟名必须重写**：`msdc0-clock→source`、`msdc0-hclock→hclk`、`msdc0-aes-clock→source_cg`；时钟源改用 `topckgen CLK_TOP_MSDC50_0`（`mt6779-clk.h:19`）与 `infracfg_ao CLK_INFRA_MSDC0`(:29)/`CLK_INFRA_MSDC0_SCK`(:32) |
| `pinctl` / `pinctl_hs400` / `pinctl_hs200` | 只认标准 `pinctrl-names = "default","state_uhs"`（`mtk-sd.c:2626-2643`） | **改写为 pinctrl-0/pinctrl-1 + pinctrl-names** |
| `bus-width = <8>`、`max-frequency = <200000000>`、`cap-mmc-highspeed`、`mmc-ddr-1_8v`、`mmc-hs200-1_8v`、`mmc-hs400-1_8v`、`no-sd`、`no-sdio`、`non-removable`、`cd-gpios`、`vqmmc-supply` | mmc core 通用属性 | **原样保留** |
| `index`、`clk_src`、`host_function`、`register_setting`、`bootable`、`cmd_edge`、`rdata_edge`、`wdata_edge`、`cd_level`、`drive-strength` | **全部无解析**（`mtk-sd.c` 只读 7 个属性：`mediatek,latch-ck`、`hs400-ds-delay`、`mediatek,hs400-ds-dly3`、`mediatek,hs200-cmd-int-delay`、`mediatek,hs400-cmd-int-delay`、`mediatek,hs400-cmd-resp-sel-rising`、`supports-cqe`，`:2502-2523`） | **丢弃**（由 clk 驱动与默认值决定） |
| `mediatek,src-filter`（Lead 提问项） | **该属性在 `cust_mt6785_msdc.dtsi` 与 `mt6785.dts` 中都不存在**（grep 0 命中）；5.15 `mtk-sd.c` 亦无解析 | 无需处理；若将来从 MTK 4.19 移植该属性，需自行实现 |
| `vmmc-supply = <&mt_pmic_vemc_ldo_reg>` | mmc core 通用，但 phandle 需 regulator 有 of_node | 依赖 §3.4；未修时降级为"无 vmmc"，eMMC 仍可 probe |

### 4.3 结论
eMMC 在 S4 可打通，但 **msdc0 节点必须重写（约 20 行）**：两段 reg、三个标准时钟名、两个 pinctrl 状态、compatible 改名。`mtk-sd.c` 本身**不需要任何改动** [V]。

## 5. P2 最小 DTS 草案（只列节点名 + compatible + 驱动存在性）

| 节点 | 5.15 期望 compatible | 驱动 | 状态 |
|---|---|---|---|
| `psci` | `arm,psci-1.0` | `drivers/firmware/psci/psci.c:620-621` | ✅ 有 |
| `cpus` | `arm,cortex-a55`×4 + `arm,cortex-a75`×4 | `arch/arm64/kernel` | ✅ 有（拓扑需按 MT6785 重写） |
| `timer` | `arm,armv8-timer` | `drivers/clocksource/arm_arch_timer.c` | ✅ 有 |
| `gic` | `arm,gic-v3`（3-cell，删 INT_POL 段） | `drivers/irqchip/irq-gic-v3.c` | ✅ 有 |
| `sysirq` | `mediatek,mt6577-sysirq` | `irq-mtk-sysirq.c:235` | ✅ 有（零改动） |
| `topckgen` | `mediatek,mt6779-topckgen`,`syscon` | `clk-mt6779.c:1280` | ⚠ 改名 |
| `infracfg_ao` | `mediatek,mt6779-infracfg_ao`,`syscon` | `clk-mt6779.c:1283` | ⚠ 改名 |
| `apmixed` | `mediatek,mt6779-apmixed`,`syscon` | `clk-mt6779.c:1277` | ⚠ 改名 |
| `pio` | `mediatek,mt6779-pinctrl`,`syscon`（9 段 reg + reg-names，2-cell 中断） | `pinctrl-mt6779.c:761` | ⚠ **结构重写** |
| `pwrap` | `mediatek,mt6779-pwrap` | `mtk-pmic-wrap.c:2080` | ⚠ 改名 |
| `pmic` | `mediatek,mt6359` | `mt6397-core.c:255` | ⚠ 改名 + 2-cell 中断 |
| `regulators` | `mediatek,mt6359-regulator` | `mt6359-regulator.c:987` | ❌ **需驱动补丁**（§3.4） |
| `uart0` | `mediatek,mt6577-uart`（`clock-names="baud","bus"`） | `8250_mtk.c:664,693` | ✅ 有（零改动，earlycon 也支持） |
| `mmc0` | `mediatek,mt6779-mmc` | `mtk-sd.c:597` | ⚠ 节点重写（§4.3） |
| `clk26m` / `clk32k` | `fixed-clock` | `drivers/clk/clk-fixed-rate.c` | ✅ 有 |
| `memory` / `chosen` | — | — | ✅ 照抄 `mt6779-evb.dts` |

> 骨架顺序（按 probe 依赖）：`psci → cpus → timer → gic → sysirq → clk26m/clk32k → topckgen/infracfg_ao/apmixed → pio → pwrap → pmic → regulators → uart0 → mmc0`。**不要**在 P2 最小 DTS 里写 display/GPU/camera/audio/modem 节点（§1.3 C 类，5.15 无驱动）。

## 6. 三条阻塞 S1–S4 的硬约束

1. **`ARCH_MEDIATEK` 总开关**：5.15 GKI 求值配置里 `# CONFIG_ARCH_MEDIATEK is not set`（`/tmp/gki_res/.config:335`），而 `irqchip/Makefile:71`、`COMMON_CLK_MT6779`、`PINCTRL_MT6779`、`MEDIATEK_WATCHDOG`、`MTK_THERMAL` 全部挂在它下面 ⇒ **clk/pinctrl/sysirq/wdt 一个都不会被编译**。唯一不受约束的是 `MMC_MTK`（`mmc/host/Kconfig:1013-1018`，只依赖 `HAS_DMA`+`COMMON_CLK`，可 `=m`）。⇒ S1 之前必须自建 defconfig（打开 `ARCH_MEDIATEK` + 上述驱动），否则 §5 的 DTS 全部 probe 失败。
2. **PMIC 无 of_node**（§3.2）：所有 regulator phandle 失效。eMMC 可降级启动，但 **DVFS/cpufreq、GPU、显示、音频**全部依赖它 ⇒ 必须在 S5（`/vendor` 挂载）之前修好，否则后续阶段全部卡住。
3. **pio 结构不兼容 + PMIC 中断依赖 pio**：begonia 的 pio 用 `reg_bases`（8 个独立 syscon 节点）+ `#interrupt-cells=<4>`（`D/mt6785.dts:540-558`），5.15 要求 9 段 `reg` + `reg-names` + `#interrupt-cells=<2>`（`mt6779.dtsi:162-183`）；而 PMIC 的 `interrupts = <193 …>` 又挂在 pio 上（`D/mt6785.dts:628`）⇒ **pio 起不来 → PMIC 中断起不来 → regulator/按键/触摸全部 probe 失败**。这是 S3 必须解开的循环依赖，解法：先把 pio 的 9 段 reg 地址从 begonia 的 `iocfg_*` 节点抄过来（注意 begonia 有 `iocfg_bl`、mt6779 用 `iocfg_lm`，**名字必须按 5.15 驱动的 reg-names 顺序映射**），再改 2-cell 中断。

## 附录 A 证据与脚本
- 脚本：`D:\Project\REDMI\__wsl\bootchain\baseline\probe1.py`（ref 树定位 + mt6779 盘点）、`probe2.py`（compatible 抽取 + 5.15 索引）、`probe3b.py`（节点解析器）、`probe4.py`（全表 + 反向索引 15,706 条）、`probe5.py`（启动关键节点分类）、`probe6.sh`–`probe16.sh`（各驱动 compatible 表、mfd/regulator 匹配链、mtk-sd 属性、GIC 3-cell、pio/uart/msdc 原文）。
- 日志：`logs/bootchain/baseline/`（probe 输出 + 本文件校验脚本）。
- 关键文件：`G/arch/arm64/boot/dts/mediatek/mt6779.dtsi`、`mt6779-evb.dts`、`mt6358.dtsi`、`mt8183.dtsi`；`G/drivers/{irqchip/irq-mtk-sysirq.c,irqchip/irq-gic-v3.c,soc/mediatek/mtk-pmic-wrap.c,mfd/mt6397-core.c,mfd/mfd-core.c,regulator/mt6359-regulator.c,regulator/of_regulator.c,mmc/host/mtk-sd.c,tty/serial/8250/8250_mtk.c}`；`D/mt6785.dts`、`D/mt6359.dtsi`、`D/cust_mt6785_msdc.dtsi`。

## 附录 B 待验证（离线无法确认）
1. `mt6359-regulator.c` 的 63 条宏里，mt6359 与 mt6359p 两张表的**实际选择逻辑**（`probe` 读 `MT6359P_HWCID`）在 begonia 的 MT6359（非 P）上是否走对分支 —— 需真机 `dmesg` 确认。
2. begonia 的 `iocfg_bl` 与 mt6779 的 `iocfg_lm` 是否**同一物理块**（地址需从 `D/mt6785.dts` 的 `iocfg_*` 节点逐个核对，本次未展开）。
3. `mtk-sd.c` 的 `hs400-ds-delay` 等 7 个属性在 begonia 的 `register_setting` 里是否有对应值（4.14 用 vendor 表，5.15 需手工填）。
4. `CLK_TOP_MSDC50_0`（`mt6779-clk.h:19`）在 MT6785 上的实际频率上限（200 MHz vs 400 MHz）—— 需查 MT6785 datasheet 或真机 `clk_summary`。
5. 5.15 的 `mt6779.dtsi` 没有 mmc 节点，`mt8183.dtsi:1011-1021` 只是**结构参考**，MT6785 的 `msdc0_top` 偏移（0x11f50000）需与 begonia 的 `msdc0_top@11f50000` 核对一致（本次已核对：一致）。
