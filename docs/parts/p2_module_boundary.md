# P2.7 模块化边界重评（GKI 主体 vs Vendor Module）

- 任务：task-23；树 `sources/gki/common` @ `afaaa030c`（`port/begonia-5.15-bringup`，基于 android14-5.15-2026-10_r1 @ `d27d3027`）
- 方法：只读树 + 独立 `O=/tmp/p2mb_*` 做 Kconfig 求解（源码树零写入），未起 bazel
- 标注：**CONFIRMED**=源码/命令直证；**LIKELY**=机制推断+间接证据；**SPECULATION**=未验证；**NOT_FOUND**=查无

## 0. 七问判定摘要

| # | 问题 | 判定 | 依据段 |
|---|---|---|---|
| 1 | 三分类清单（builtin / 可外置 / 需新 KMI） | builtin 6 项 8,750 行 + 159 行 patch；**可外置 0 项**；最小需新 KMI 2+3=5 个符号 + 1 个 core config 项（若 PARIS 也 m 则 33 个） | §1 |
| 2 | pinctrl-mt6785 可外置性 | **CONDITIONAL-NO**：仅 1 个未导出数据符号阻塞，但修它=改 core；若连 PARIS 也 m 需 +33 个 KMI | §2 |
| 3 | mtk-sd 可外置性 | **CONDITIONAL-YES**（唯一干净候选），但 rootfs 依赖 + core 需开 `MMC_CQHCI` + 3 个 KMI ⇒ 不应 m | §3 |
| 4 | mtk-pmic-wrap 可外置性 | **NO**：MT6785 支持是寄生在 GKI 文件里的 +45 行 patch，无法以文件为单位外置 | §4 |
| 5 | DT 与 GKI 关系 | DT 不受 KMI 约束，但 GKI 产物不含 MT6785 DTB + 无 vendor_boot ⇒ 镜像层必然偏离官方产物 | §5 |
| 6 | 双轨精确差异 | 字面 13 条指令、**零重合**；求解后 **+60 enabled**（8 显式 + 7 闭包 + **45 自动连带**）、**80 条为伪差异** | §6 |
| 7 | 一句话判定 | 8,750 行核心 bring-up **一行都无法零改动外置**；模块化边界只能在树外外设 | §7 |

## 1. 三分类清单

### A. 必须 builtin（本仓已入树，全部归入此类）

| 子系统 | 文件:行 / 规模 | 必须内建的理由 |
|---|---|---|
| clk | `drivers/clk/mediatek/clk-mt6785.c` 3,488 行 + `include/dt-bindings/clock/mt6785-clk.h` 499 行 | **机制级不可模块化**：全部 30+ 注册点是 `CLK_OF_DECLARE_DRIVER`（`:3436-3458`）+ `arch_initcall(clk_mt6785_init)`（`:3486`），走 `__clk_of_table` 段由 `of_clk_init()` 在 `time_init` 早期扫描；模块的同名段永不被扫描 ⇒ 加载后不注册任何 clock |
| pinctrl | `drivers/pinctrl/mediatek/pinctrl-mt6785.c` 848 + `pinctrl-mtk-mt6785.h` 2,082 行 | 所有设备 probe 前需 pinmux；`=m` 卡在未导出数据符号（§2）。当前 `=y` 是唯一零 core 改动解 |
| PMIC/pwrap | `drivers/soc/mediatek/mtk-pmic-wrap.c` +45 行 | PMIC 是 regulator/rtc/key/charger 的 regmap 根，`mt6359` 之后所有子设备依赖；时序上须 builtin（LIKELY） |
| MFD | `drivers/mfd/mt6397-core.c` +5/-1 行 | mfd cell 表 + `of_compatible` 匹配，先于 regulator 枚举（CONFIRMED） |
| regulator | `REGULATOR_MT6359=y`（`drivers/regulator/Kconfig:780`） | 由 MFD 按 name 枚举；模块化会与其注册竞争（LIKELY） |
| 存储 | `drivers/mmc/host/mtk-sd.c` +16 行 | 根文件系统在该控制器上（defconfig 只有 `MMC_MTK`，无 UFS 驱动）⇒ rootfs 依赖 ⇒ builtin（CONFIRMED by design，§3 备选） |
| DTS | `mt6785.dtsi` 517 + `mt6785.dts` 33 + `mt6785-begonia.dts` 53 行 | 非驱动，属启动载荷，见 §5 |

小计：新文件 **8,750 行**（含 dt-bindings 1,729 行）+ 既有文件 **+159/−1 行**，分布在 **9 个 GKI 既有文件**（3 个 `.c`：`mtk-sd.c`/`mtk-pmic-wrap.c`/`mt6397-core.c`；2 个 Kconfig；3 个 Makefile；`BUILD.bazel`）。

### B. 适合 external vendor module —— **当前树 0 个文件属于此类 (CONFIRMED)**

已入树文件无一可外置；下列**未收录**的外设是理论候选（全部 **SPECULATION**，未做过 .ko 加载验证）：
触控（goodix/fts，`module_i2c_driver`）、充电/Type-C（`tcpm`/`power_supply`）、加速度/ALS/陀螺（I2C/SPI）、LED、NFC、指纹（SPI+optee）、WiFi/BT 的 SDIO/UART 驱动（上游 `mt76`/`btmtk`）。
判据：只用 `module_{platform,i2c,spi,sdio}_driver` + `devm_*`/`regmap_*`/`gpiod_*`/`regulator_*`/`pinctrl_*`，这些通用 API 在 7,032 条 KMI 中覆盖充分（`mmc_` 61、`regulator_` 51、`clk_` 59、`gpiod_` 28、`regmap_` 27）。

### C. 必须新增 KMI 接口才能外置 —— CONFIRMED（符号在树内可查）

| 目标模块 | 需新增的 KMI 符号 | 现状 |
|---|---|---|
| pinctrl-mt6785 | **最小集 2**：`mtk_paris_pinctrl_probe`（`pinctrl-paris.c:986` 有 EXPORT_SYMBOL_GPL，不在 KMI）、`mtk_paris_pinctrl_pm_ops`（**全树无任何 EXPORT**）。若 PARIS 也 =m 再 +33：`mtk_pinconf_{bias_set_combo,bias_get_combo,drive_set_raw,drive_get_raw}`、`mtk_hw_*`（`pinctrl-mtk-common-v2.c` 26 个）、`mtk_eint_{do_suspend,do_resume,set_debounce,find_irq}`（`mtk-eint.c` 5 个）、PARIS 侧 2 个 | 全部已导出、均不在 KMI；pm_ops 连导出都没有 |
| mtk-sd | `cqhci_init`(`cqhci-core.c:1223`)、`cqhci_irq`(`:867`)、`cqhci_deactivate`(`:323`) + core 需 `CONFIG_MMC_CQHCI` | 已导出、均不在 KMI |
| clk-mt6785 | `mtk_alloc_clk_data`(`clk-mtk.c:46`)、`mtk_clk_register_{gates:153,factors:100,muxes:clk-mux.c:201,composites:267,fixed_clks:73,plls:clk-pll.c:389)` | **无效申请**：即使全开也无法外置（见 §1-A clk） |

`mtk_` 前缀在 7,032 条 KMI 符号中 **0 条**（`grep -c '^mtk_' kmi_symbols.txt` = 0），故所有 MTK 私有 API 都是"已导出但非 KMI"状态。

## 2. pinctrl-mt6785 可外置性：CONDITIONAL-NO

1. 唯一外部函数调用 `mtk_paris_pinctrl_probe()`（`pinctrl-mt6785.c:829`）→ 有 `EXPORT_SYMBOL_GPL`（`pinctrl-paris.c:986`），可跨模块解析。**CONFIRMED**
2. 唯一外部数据引用 `.pm = &mtk_paris_pinctrl_pm_ops`（`pinctrl-mt6785.c:836`）；定义 `pinctrl-paris.c:1002`，声明 `pinctrl-paris.h:66`，全树 `grep` 无 EXPORT（仅 mt6785/mt8183/mt8192 三处直接引用）⇒ `=m` 时 `Unknown symbol mtk_paris_pinctrl_pm_ops`，insmod 必失败。**CONFIRMED**
3. 修法只有两条：core 加 1 行 `EXPORT_SYMBOL_GPL(mtk_paris_pinctrl_pm_ops)`（→ 不再是标准 GKI），或把 pm_ops 复制进 vendor 驱动（两份 suspend 回调，语义漂移风险）。
4. 若连 PARIS 一起 `=m`，还需为 `pinctrl-mtk-common-v2.c` 的 26 个 `EXPORT_SYMBOL_GPL(mtk_pinconf_*/mtk_hw_*)`、`mtk-eint.c` 的 5 个、`pinctrl-paris.c` 的 2 个申请 KMI（共 33 个）。
5. Kconfig 实验（`O=/tmp/p2mb_mod`、`/tmp/p2mb_mod2`，`olddefconfig` rc=0 零 warning）：仅 `PINCTRL_MT6785=m` 时 `PINCTRL_MTK_PARIS` 仍 `=y`——被 MT8183/MT8192/MT8195/MT6765/MT6779/MT6797 六个兄弟 SoC 的 `default ARM64 && ARCH_MEDIATEK`+`select` 钉住（`drivers/pinctrl/mediatek/Kconfig:95,102,114,126,154,161,168`）；再关掉 10 个兄弟 SoC 后 PARIS **依旧 =y**（还有 5 个 `default ARM64 && ARCH_MEDIATEK` 兄弟）。想让 PARIS=m 须把 fragment 扩成"关掉全部 19 个 MTK SoC 驱动"。**CONFIRMED（命令输出）**

6. 配置类型实测：`PINCTRL_MT6785` 是 **tristate**（`drivers/pinctrl/mediatek/Kconfig:109`）；`PINCTRL_MTK_PARIS`（`:36`）、`PINCTRL_MTK_V2`（`:22`）、`EINT_MTK`（`:6`）同为 tristate，`PINCTRL_MTK_MOORE`（`:25`）是 **bool**。任务书假设「select 会强制 PARIS 也 =m」**实测不成立**：`select` 只能把目标抬到被选中值，抬不过 `default y`——PARIS 被六个兄弟 SoC 的 `default ARM64 && ARCH_MEDIATEK` 恒钉在 `=y`，故 `MT6785=m` 时 PARIS 仍是 y（结果恰是「PARIS 内建 + MT6785 模块」的理想形态），真正卡点只有 §2-2 的 pm_ops 导出与 KMI 未收录。**CONFIRMED（命令输出）**

结论：**保持 `=y`**。外置需 1 行 core 导出 + 2 个 KMI；若连 PARIS 也 m 则 1 行导出 + 33 个 KMI，收益为负。

## 3. mtk-sd 可外置性：CONDITIONAL-YES

1. 依赖面极干净：全文件只引用 16 个 `mmc_*` 函数（`mmc_alloc_host`/`mmc_add_host`/`mmc_send_tuning`×8/`mmc_request_done`/`mmc_of_parse`/`mmc_gpiod_request_cd`/`mmc_regulator_get_supply`/`mmc_remove_host`/`mmc_free_host` 等），**16/16 全部在 KMI**（已逐符号对 7,032 条 KMI 清单校验：`grep -cx` 全为 1）；`mmc_priv`/`mmc_from_priv`/`mmc_dev`/`mmc_card_mmc`/`mmc_op_multi` 是 inline/macro，无符号需求。**CONFIRMED**
2. 唯一符号缺口是 CQE：`cqhci_init(`:2740`)`、`cqhci_irq(`:1605`)`、`cqhci_suspend(`:2903`)`→`cqhci_deactivate`（`cqhci_suspend` 是 `cqhci.h:318` 的 static inline）；三者 `EXPORT_SYMBOL` 存在但 **KMI 命中 0/3**（`grep -cx` 同为 0，已核）。
3. 更硬的约束：**GKI 基线 `arch/arm64/configs/gki_defconfig` 没有 `CONFIG_MMC_CQHCI`**（仅 `:538 MMC=y`、`:542 SDHCI=y`、`:543 SDHCI_PLTFM=y`）；begonia solved 的 `MMC_CQHCI=y` 是 `MMC_MTK` select 出来的。外置 `mtk-sd.ko` 等于要求 core 新增 CQHCI 编译 ⇒ core 配置改动。
4. 时序：rootfs 在 eMMC，`mmc_blk` 必须等 host 先 probe；无 vendor_boot 时模块只能进 ramdisk，first-stage 前加载链更脆弱。
5. 实测 `mtk-sd.c:2934 module_platform_driver(mt_msdc_driver)` + `MODULE_LICENSE("GPL v2")`，形态上完全可模块化（LIKELY 可 insmod，未实测）。

结论：**技术上 yes、工程上 no**，保持 `=y`；除非未来 rootfs 迁到 UFS/其它控制器。

## 4. mtk-pmic-wrap 可外置性：NO

1. MT6785 支持**不是独立文件**：+45 行 patch 全部落在 GKI 的 `drivers/soc/mediatek/mtk-pmic-wrap.c`（`PWRAP_STATE_INIT_DONE0_V2`/`PWRAP_CAP_INIT_DONE_V2` 宏、`PWRAP_MT6785` 枚举、`pwrap_common_init_reg_clock()` 新 case、`pwrap_init_cipher()` 新 case、`pwrap_mt6785` 静态结构 `:1995`、`of_match` `:2122-2124`、`pwrap_probe` mask_done 分支）。**CONFIRMED（git diff）**
2. 因此只有两种"外置"：改 core（→ 准 GKI），或复制 2,333 行成 vendor 驱动 —— 后者会有两个 platform driver 抢同一 MMIO，不可行。
3. `mtk-pmic-wrap.c:2329 module_platform_driver(pwrap_drv)` 说明它是 platform driver，形态可 =m；但 PMIC 提供 regmap 根，须先于 `mt6359` 所有子设备（LIKELY 必须 builtin）。
4. PMIC 侧 `mt6397-core.c` 的 +5 行同理（mfd cell 表），无法外置。

结论：**NO**。这 45 行是"标准 GKI core 被修改"的确凿物证之一，必须在准 GKI 轨道上记账。

## 5. DT 与 GKI 的关系

1. DTS 不是内核代码、不进 vmlinux、不受 KMI 约束；3 个文件 603 行编译成 `.dtb`，是 boot 载荷。**CONFIRMED**
2. 但**标准 GKI 产物不含 MT6785 DTB**：`BUILD.bazel:857 outs = DEFAULT_GKI_OUTS + _BEGONIA_DTBS` 证明 DTB 是额外追加项；`make_goals` 里的 `mediatek/mt6785.dtb` 也不是 GKI 默认 goal。
3. 本机 boot header 是 **v2**（`page_size=2048`，带 `dtb_size/dtb_addr`），无 `vendor_boot` 分区 ⇒ DTB 只能随 boot.img 走（append `Image.gz-dtb` 或 header dtb 区）或走 dtbo overlay（32 MiB / 1 entry / 88,492 B）。⇒ **任何可启动镜像都必须重打包 boot.img**，该镜像不再是 Google 签发的 GKI boot.img（**内核 Image 本身仍可以是标准 GKI**）。
4. DT 是驱动匹配面：`compatible` 串（`mediatek,mt6785-topckgen`/`-infracfg_ao`/`-apmixed`/`-pinctrl`/`-mmc`/`-pwrap`）决定 probe；改 DT 不改 KMI，但 **DT 与驱动必须同批发布**，否则 of_match 落空。
5. `CLK_OF_DECLARE_DRIVER` 的时钟节点必须在 bootloader 已合并的树中（base DTB 或 boot 前合并的 dtbo）——这是 `of_clk_init()` 能注册 MT6785 clock 的前提；LIKELY 成立（本机 dtbo 有 1 entry）。

结论：DT 不违反 KMI；硬约束是"DTB 无官方投递通道"，导致**镜像层必然偏离官方 GKI 产物**，而内核层可以保持标准。

## 6. 双轨精确差异清单

### 6.1 字面 diff —— CONFIRMED（命令输出）

| 项 | 值 |
|---|---|
| 轨道 A：`arch/arm64/configs/gki_defconfig` | 743 行 / 19,065 B，**零改动** |
| 轨道 B：`arch/arm64/configs/begonia_gki_defconfig` | 55 行 / 2,672 B / **13 条配置指令**（8 条 `=y` + 5 条 `is not set`） |
| 逐行比对 | 与 base **零重合**：identical **0**、overrides **0**、base 中不存在的 **13**（8 `=y` + 5 not-set） |

即：13 条指令**没有一条在修改 base 的既有取值**，全部是"为 MT6785 新增/预关同类兄弟"。

### 6.2 求解后（`make gki_defconfig` + `merge_config.sh -m` + `olddefconfig`，rc 全 0、零 warning）

- **+60 enabled**，三段构成：
  - **8 条显式需求**：`ARCH_MEDIATEK`、`PINCTRL_MT6785`、`SERIAL_8250_MT6577`、`MEDIATEK_WATCHDOG`、`MTK_PMIC_WRAP`、`MFD_MT6397`、`REGULATOR_MT6359`、`MMC_MTK`
  - **7 条依赖闭包**：`MTK_TIMER`、`COMMON_CLK_MEDIATEK`、`COMMON_CLK_MT6785`、`PINCTRL_MTK`、`PINCTRL_MTK_PARIS`、`EINT_MTK`、`MMC_CQHCI`
  - **45 条自动连带污染**：25 个 `COMMON_CLK_MT*` 兄弟 SoC（MT2712/MT6797/MT7622/MT8167×6/MT8173×2/MT8183×13/MT8192/MT8516）+ 10 个 `PINCTRL_MT*` 兄弟 SoC（MT2712/MT6397/MT7622/MT8167/MT8173/MT8183/MT8192/MT8195/MT8365/MT8516）+ `PINCTRL_MTK_MOORE`/`PINCTRL_MTK_V2` + 8 个 misc（`MTK_INFRACFG`/`MTK_MMSYS`/`MTK_SCPSYS`/`MTK_SCPSYS_PM_DOMAINS`/`MTK_THERMAL`/`HW_RANDOM_MTK`/`MST_IRQ`/`ARM_MEDIATEK_CPUFREQ_HW=m`），来源是各驱动的 `default ARM64 && ARCH_MEDIATEK`（`drivers/pinctrl/mediatek/Kconfig` 13 处、`drivers/clk/mediatek/Kconfig` 同类）。
- **−80 "disabled" 全部是伪差异**：形式均为 `<absent> → n`，即符号在 base 中**根本不存在**，是 `ARCH_MEDIATEK=y` 后才出现的菜单项取默认 n（`COMMON_CLK_MT2712_BDPSYS`、`SND_SOC_MT6359`、`MTK_IOMMU` 等 80 个）。它们不改变任何编译结果。
- ⇒ **"140 条差异"是求解器口径，语义差异只有 60 条**，其中仅 15 条（8+7）是本设备真实需要，**75%（45/60）是连带污染**。

### 6.3 污染可清理性（Kconfig 实验）

- 37 条（25 clk + 10 pinctrl + MOORE/V2）可在 fragment 内以 `# CONFIG_X is not set` 逐条关闭（`default` 可被显式 n 覆盖），能显著减 vmlinux 体积/编译时间。
- 但 `PINCTRL_MTK_PARIS` 与 `EINT_MTK` 会被任何存活兄弟 SoC 继续钉成 `=y`（实验已证），故"减体积"不能"减掉共享库"。
- 副作用耦合：兄弟 SoC 的 `select PINCTRL_MTK_PARIS` 反向把 PARIS 钉 y ⇒ pinctrl 模块化路径彻底关闭（§2-5）。

### 6.4 KMI 缺口（相对轨道 A）

| 缺口 | 数量 | 说明 |
|---|---|---|
| 新 KMI 符号 | **5** | pinctrl 2（`mtk_paris_pinctrl_probe` 已在 KMI 外、`mtk_paris_pinctrl_pm_ops` 需先加 EXPORT）+ mmc 3（cqhci）；若 PARIS 也 =m 则升为 33 |
| core 配置项 | 1 | `CONFIG_MMC_CQHCI`（标准 GKI 未编译） |
| core 源码改动 | 1 行 | `EXPORT_SYMBOL_GPL(mtk_paris_pinctrl_pm_ops)`（若坚持 pinctrl 外置） |
| 无效申请 | 7 | clk 的 `mtk_alloc_clk_data` + 6 个 `mtk_clk_register_*`（受 `CLK_OF_DECLARE` 结构限制，加了也无用） |

## 7. 一句话判定

> 本仓 **8,750 行新文件 + 159 行 patch 的 MT6785 核心 bring-up 中，0 行可以零改动外置为 vendor module**：clk（3,488 行）受 `CLK_OF_DECLARE_DRIVER` 机制限制**原理上不可模块化**；pinctrl（2,930 行）卡在唯一一个未导出的 `mtk_paris_pinctrl_pm_ops`；MTK PMIC（+50 行）以补丁形态寄生在 GKI 文件内、无法以文件为单位外置；mtk-sd（+16 行）符号面最干净但受 rootfs 依赖与 `MMC_CQHCI` 缺口制约不应外置 —— 因此**模块化边界只能划在"当前树尚未收录的外设"（触控/充电/传感器/WiFi-BT/LED/NFC），而这条路线必然使内核成为"改过的准 GKI"，不得称作标准 GKI**。

**轨道判定**：`kernel_aarch64_begonia` 属于 **GKI-derived 定制内核**（`BUILD.bazel:817-881` 自述 `Deliberately NOT a GKI target`、`define_abi_targets = False`、无 `kmi_symbol_list`），**不是**「标准 GKI + vendor modules」。

**回到标准 GKI 的路径优先级**：**P0** 先把 45 条连带污染从 fragment 清到 15 条必要项（零风险、可立即做，收益是体积与编译时间）；**P1** 把树外外设（触控/充电/传感器/WiFi-BT/LED/NFC）全部做成 `=m` 并逐个过 KMI 校验，使内核本体只剩 8 条显式配置项；**P2** 仅在愿意长期维护 core patch 时评估 pinctrl 外置（1 行导出 + 2 个 KMI）；**clk 外置永不可行，直接放弃**。

## 8. 验收纪律（与本判定配套，硬性）

1. 三档命名不得混用：**标准 GKI core**（`gki_defconfig` 零改动 + 无 core 源码 patch，可用 Google 签发产物）/ **准 GKI**（core 被改：必须公开 patch 清单 + 每个 patch 的文件:行 + 上游 tag 基线 hash）/ **非 GKI bring-up**（当前状态，`BUILD.bazel:817-881` 注释已自述 `Deliberately NOT a GKI target`、`define_abi_targets = False`）。
2. 任何新增的 `mt6785*` 支持若落在 GKI 文件内（如本仓 5 个 M），必须在 `docs/` 留 `core-delta` 台账；新增独立驱动文件（本仓 2 个 `.c`）不算 core delta，但改了 `Kconfig`/`Makefile` 仍算。
3. 若某外设确实做成了 `.ko`：必须记录 insmod 实测输出（`Unknown symbol` 为空）+ 该 .ko 的 `modinfo vermagic` 与 `__versions` 校验结果，才算 CONFIRMED；本文 §1-B 的候选一律停留在 SPECULATION。
4. 禁止把"编译通过"当作"可模块化"证据（本仓 clk 就是编译得通、加载后不注册任何 clock 的反例）。

## 9. 证据与日志

- 配置产物：`logs/gki/p2_module_boundary/{config_gki_base.txt,config_begonia_solved.txt,effective_delta_enabled.txt,effective_delta_disabled.txt,effective_delta.txt,kconf_*.log}`
- KMI 符号：`logs/gki/p2_module_boundary/{kmi_symbols.txt,kmi_symbols_short.txt,kmi_crc.json}`（7,032 条）
- 临时求解目录：`/tmp/p2mb_kconf`、`/tmp/p2mb_mod`、`/tmp/p2mb_mod2`（均在 O= 外部，源码树未写入）
- 相关文档：`docs/_parts/kmi_boundary.md`（KMI 符号面）、`docs/BOOT_CHAIN_ANALYSIS.md`（boot header v2 / 无 vendor_boot）
