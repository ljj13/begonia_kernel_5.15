# P2.13 PMIC / Pwrap / Regulator 真正闭环 — 第二轮实测报告

状态：**PARTIAL**（代码链路 1–7 已闭，RTC 支链卡在 config，DT consumer 段未闭）
内核树：`sources/gki/common`，分支 `port/begonia-5.15-bringup`，HEAD `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`（5.15.216）
硬件参考：`sources/ref/begonia-dev_14.0`（4.14 原厂，MT6785 + MT6359）
本轮纪律：只做移植与接线；默认电压/电压范围/上电时序/充电/过流/温控/电池保护/PMIC 寄存器定义**一律未改**；离线可验证项与真机行为分开标注。

---

## 0. 结论摘要

1. **真实 PMIC 是 MT6359（非 MT6359P）**，由 4.14 DTS、4.14 MFD/regulator 驱动、5.15 现有定义三方交叉验证（见 §2）。因此电压表、上电时序必须用 `mt6359_regulators`（43 轨）/`mt6359/*` 寄存器定义，**不得混用 MT6359P / MT6358 / MT6360**。
2. **pwrap 的 mt6785 SoC data 在本轮补齐**（`mtk-pmic-wrap.c` +81 行）：vendor 的 arb/int/int1/wdt/caps/init-done 位全部落到 5.15 的同一批寄存器偏移上（§3.1）。mt6785 专属差异是 **INT1_EN 使能**、**WDT 0x3f（ARB_V2 路径）**、**CS 时序 0x88/0x55 + RDDMY 0x8**；三者在 4.14 与 5.15 寄存器表里都能逐项对上。
3. **MFD 子设备匹配语义查清**：5.15 `mfd_add_device()` 只在 `cell->of_compatible` 存在时才会去找 DT 子节点并把 `of_node` 挂到子 platform_device 上；**绑定本身仍走 platform device name**（`platform_match` 先试 OF 再比名字，regulator 驱动无 `of_match_table`、驱动名 == cell 名）。所以 `of_compatible` 决定“有没有 of_node”，不决定“绑不绑得上”。这解释了上一轮现象，也是 `regulators {}` 容器必须存在的根本原因（§3.3）。
4. **`mt6397-core.c` 本轮不需要再改**：regulator cell 的 `of_compatible` 上一轮已加（`mt6397-core.c:117-120`），rtc cell 上游本来就带 `"mediatek,mt6358-rtc"`（`:122-126`），sound cell 有意不加（5.15 codec 按名字绑定、无 DT 节点）。相对 4.14 缺的 auxadc/misc/ot-debug/oc-debug/mt6359p-regulator 六个 cell **5.15 树内无驱动**，加进去只会产生 unbound device，故不加（§3.3）。
5. **regulator 子设备代码闭环**：`of_regulator` 用 `desc->regulators_node="regulators"` + 子节点名 == `desc->of_match` 定位每一条轨（`of_regulator.c:463-508`），41 条 DTS 轨全部能在 MT6359 非 P 表里命中。顺手修了一个真实的越界读：旧循环用 `MT6359_MAX_REGULATOR`(=43) 遍历 42 项的 MT6359P 表（§3.2）。
6. **DTS 提案已产出并被 dtc 验证**：`docs/_parts/proposal_pmic.txt`（396 行/15914 B，41 轨，容器化缩进），另用 `dtc` 对提案片段做了独立 roundtrip，`DTC_OK`、41 条 `regulator-name` 全部保留（§5）。**未改任何 DTS**（dts-audit 独占）。
7. 五段链：**pwrap → MFD → regmap → regulator 四段代码闭环**；**consumer 段是 OPEN**（5.15 树内还没有任何 `mt_pmic_*` 消费者，属 dts-audit 的板级工作）；**RTC 支链代码闭环但 `CONFIG_RTC_DRV_MT6397` 未开**（`begonia_gki_defconfig` 里没有该符号，config 文件不在本任务写作用域）。

8. **MT6360 不在本轮范围**：它是 **I2C 从 PMIC**（充电/闪充 + 额外 regulator/ADC），5.15 树内已有独立驱动（`drivers/mfd/mt6360-core.c` 的 `i2c_driver`，compatible `mediatek,mt6360`，`:615`/`:620-628`；另有 `drivers/regulator/mt6360-regulator.c`、`drivers/power/supply/mt6360_charger.c`），但它走独立 I2C 总线、**不经过 pwrap**，不属于 P2.13 的 pwrap/PMIC/regulator 主链，也不会阻塞 regulator/MMC/UART 启动。4.14 `mt6785.dts:5650-5651` 另 include `mt6360.dtsi`/`mt6360_pd.dtsi`（`mt6360.dtsi:16` 的 `mt6360_pmu` 是独立节点），属充电链单独任务；本轮 PMIC 节点与提案里**没有任何 MT6360 寄存器或子节点**。
9. **`mt6359.dtsi` 落地**：5.15 树里只有 `mt6358.dtsi`、没有 `mt6359.dtsi`。建议**新建** `arch/arm64/boot/dts/mediatek/mt6359.dtsi`（内容 = 提案 §2），由 `mt6785-begonia.dts` 在 `mt6785.dtsi` 之后 include；理由：4.14 `mt6785.dts:5647` 就是这么 include 的，5.15 上游同构先例是 `mt8183-evb.dts:10`/`mt8183-kukui.dtsi:11`/`mt8183-pumpkin.dts:11` include `mt6358.dtsi`，且 41 轨约 300 行内联会把 board dts 撑大。内联进 `mt6785-begonia.dts` 也可行（`&pwrap` 标签由 `mt6785.dtsi` 提供），提案内容两种方式都不用改。

---

## 1. 九步链路逐段实测（5.15 侧代码位置 + 缺口）

| # | 链路步骤 | 5.15 代码位置 | 状态 | 缺口 / 说明 |
|---|---|---|---|---|
| 1 | pwrap probe | `drivers/soc/mediatek/mtk-pmic-wrap.c:2180-2200`（probe 入口）、`:2019-2033`（`pwrap_mt6785`）、`:1469-1474`（CS 时序）、`:2280`（init-done mask）、`:2292-2301`（WDT） | **代码闭**；DTS 待应用 | `mt6785.dtsi:343-351` 的 pwrap 仍 `status="disabled"`，子节点 PMIC 也还没有；probe 要求 `np->child` 命中 `of_slave_match_tbl`，否则 `-EINVAL`（`:2185-2192`） |
| 2 | PMIC 型号 / chip ID | `drivers/mfd/mt6397-core.c:180-186`（`mt6359_core`：`MT6359_SWCID`=0xa、shift 8）、`:221-227`（`regmap_read` 后 `chip_id=(id>>8)&0xff`）、`include/linux/mfd/mt6397/core.h:16`（`MT6359_CHIP_ID=0x59`） | **代码闭** | 只差 DT 里 `"mediatek,mt6359"` 节点；真机实际读值 UNVERIFIED |
| 3 | MFD cell 注册 | `mt6397-core.c:116-129`（`mt6359_devs`，3 个 cell）、`:250-254`（`devm_mfd_add_devices(PLATFORM_DEVID_NONE, cells, irq_domain)`） | **代码闭** | cell 名与驱动名一一对应：`mt6359-regulator`/`mt6359-rtc`/`mt6359-sound` |
| 4 | OF compatible 匹配 | `drivers/mfd/mfd-core.c:211`（`platform_device_alloc(cell->name)`）、`:227-266`（仅当 `cell->of_compatible` 才遍历 parent 子节点，匹配 `compatible` 且 `available`；找不到就置 NULL 并告警）；`regulator/mt6359-regulator.c:958-961`（`platform_device_id`，**无 of_match_table**） | **代码闭** | regulator cell 的 `of_compatible` 上一轮已补（`mt6397-core.c:117-120`）；没有它，regulator 子设备拿不到 of_node |
| 5 | IRQ domain | `drivers/mfd/mt6358-irq.c:215-226`（按 `chip_id` 选 `mt6359_irqd`）、`:252-256`（`irq_domain_add_linear(dev->of_node,145,...,xlate_twocell)`）、`:260-263`（`devm_request_threaded_irq(chip->dev, chip->irq, ... IRQF_ONESHOT)`） | **代码闭** | 依赖 parent IRQ：`mt6397-core.c:229-231` 的 `platform_get_irq()` 必须先把 pio EINT 解析出来（pio 先 probe，否则 `-EPROBE_DEFER`） |
| 6 | regmap | `mtk-pmic-wrap.c:1847-1849`（`reg_bits=16/val_bits=16`）、`:2330`（`devm_regmap_init`）；`mt6397-core.c:207-214`（`dev_get_regmap(pdev->dev.parent)`，取不到直接 `-ENODEV`）；`mt6359-regulator.c:981-982`（`config.regmap`） | **代码闭** | 无 DT 依赖，只要 pwrap 绑定成功 |
| 7 | regulator 子设备 | `drivers/regulator/mt6359-regulator.c:956`（读 HWCID）、`:971-977`（按变体选表）、`:985-990`（`devm_regulator_register(&pdev->dev,...)`）；`drivers/regulator/of_regulator.c:463-508`（`regulators` 容器 + 子节点名）；`drivers/regulator/core.c:5558`（`rdev->dev.of_node = config->of_node`） | **代码闭** | DTS 必须同时满足：PMIC 节点下有 `compatible="mediatek,mt6359-regulator"` 的子节点，其下再有 `regulators { }` 容器，容器子节点名 == `desc->of_match`（如 `buck_vs1`）。缺任何一层 → `rdev->dev.of_node=NULL` → consumer phandle 永远匹配不上 |
| 8 | DT consumer | 5.15 树内 **无** `mt_pmic_*` 引用（`grep -rn mt_pmic arch/arm64/boot/dts/` 为空）；`mt6785-begonia.dts:12` 注释明确写了“regulator/PMIC consumer 全部未搬” | **OPEN** | 归 dts-audit：按 `proposal_pmic.txt` 的 label（`mt_pmic_vemc_ldo_reg` 等 41 个）去接 mmc/usb/camera/cpufreq 等 consumer。4.14 里真正接上的 consumer 也只有 MMC `vcc-supply`（`mt6785.dts:2953`）和注释掉的 USB LDO（`:2623-2624`） |
| 9 | pinctrl / EINT 依赖 | `arch/arm64/boot/dts/mediatek/mt6785.dtsi:322`（pio `#interrupt-cells=<2>`）、`:251-258`（gic 保持 3 cell）；5.15 `mtk-eint` 域 + `mt6785_eint_hw`（port_mask 7/ports 6/ap_num 212/db_cnt 13，与 mt8183 同构） | **就绪** | PMIC 节点需 `interrupt-parent=<&pio>`、`interrupts=<193 IRQ_TYPE_LEVEL_HIGH>`（vendor 4.14 `mt6785.dts:618-632` 同为 GPIO193/EINT）。5.15 EINT 在 `irq_set_type` 时动态 `set_gpio_as_eint`，**不需要额外 pinmux 表**；193 < ap_num 212，落在 EINT 域内 |
| RTC | 支链 | `mt6397-core.c:38-44`（`mt6358_rtc_resources`：base 0x0588/size 0x3c/IRQ 64）、`:122-126`（cell `mt6359-rtc` + `"mediatek,mt6358-rtc"`）；`drivers/rtc/rtc-mt6397.c:334-348`（of_match 有 `"mediatek,mt6358-rtc"`，`.name="mt6397-rtc"`） | **代码闭；config OPEN** | 驱动名 `mt6397-rtc` ≠ cell 名 `mt6359-rtc`，只能靠 OF 匹配 → DTS 节点 `compatible="mediatek,mt6358-rtc"` 必须存在。另外 `CONFIG_RTC_DRV_MT6397` 在 `arch/arm64/configs/begonia_gki_defconfig` 里**没有**（gki_defconfig 只有 `CONFIG_RTC_CLASS=y:556`），驱动根本不会被编进去 —— config 文件不在本任务写作用域，需 config 负责人补 |

补充：keys / auxadc / misc 支链本轮**有意不接**。5.15 `mtk-pmic-keys.c` 只声明 `mt6397-keys`/`mt6323-keys`（`:227`/`:230`），begonia 4.14 DT 里也没有 pmic-keys 节点；`auxadc`/`misc`/`ot-debug`/`oc-debug` 在 5.15 树内无驱动（`ls drivers/iio/adc | grep 6359` 为空），加 cell 只会产生 unbound device。

---

## 2. 真实 PMIC 型号：三方交叉验证

**结论：begonia (MT6785) 用的是 MT6359，不是 MT6359P。**

| 证据源 | 内容 | 位置 |
|---|---|---|
| ① 4.14 设备树 | `mt6785.dts` 只 include `mt6359.dtsi`；同一 vendor 树里 `mt6359p.dtsi` 被 MT6853/MT6873/MT6885/MT6893 include，**没有任何 mt6785 板子 include mt6359p.dtsi** | `arch/arm64/boot/dts/mediatek/mt6785.dts:5647`；对照 `mt6853.dts:6479`、`mt6873.dts:6659`、`mt6885.dts:8113`、`mt6893.dts:8113` |
| ② 4.14 DT 节点 | `main_pmic: mt6359-pmic { compatible = "mediatek,mt6359-pmic"; ... }`，pwrap 下唯一 PMIC 子节点 | `mt6785.dts:618-632`（节点在 `:626`） |
| ③ 4.14 MFD 驱动 | pwrap 的 slave 表只认 `"mediatek,mt6359-pmic"`；probe 读 `PMIC_HWCID_ADDR`（= `MT6358_HWCID` = `PMIC_BASE+0x8`），按 `id & 0xFF00` 分派，`MT6359_CID_CODE = 0x5900`；`mt6359_devs` 同时挂 `mt6359-regulator` 和 `mt6359p-regulator` 两个 cell，**变体完全由 DT compatible 决定** | `drivers/soc/mediatek/mtk-pmic-wrap.c:3677-3699`；`drivers/mfd/mt6358-core.c:441`、`:448-476`（`:472` MT6359 case）、`:41`（CID code）、`:82-110`（cell 表）、`:502`（of_match `mediatek,mt6359-pmic`） |
| ④ 4.14 regulator 驱动 | **没有 HWCID 判断**：`mt6359_regulator_probe` 直接按 `of_device_id` 的 `.data` 选表，`mediatek,mt6359-regulator` → 非 P 表 | `drivers/regulator/mt6358-regulator.c`（`grep HWCID` 无结果，整个文件无该逻辑） |
| ⑤ 5.15 定义 | `MT6359_CHIP_ID = 0x59`、`MT6359_SWCID = 0xa`、`MT6359P_HWCID = 0x8`、`MT6359P_CHIP_VER = 0x5930` | `include/linux/mfd/mt6397/core.h:16`；`include/linux/mfd/mt6359/registers.h:10`；`include/linux/mfd/mt6359p/registers.h:12`、`:9` |
| ⑥ 电压表反证 | DTS 的 41 条轨**全部**能在非 P 表命中；其中 `buck_vcore_sshub`、`ldo_vrfck`、`ldo_vemc` 只存在于非 P 表，而 P 表独有 `buck_vgpu11_sshub`、`ldo_vrfck_1` 且**没有 VEMC**。DT 用了 `ldo_vemc`，P 表根本注册不出来 | `mt6359-regulator.c`（两表定义）、`include/linux/regulator/mt6359-regulator.h:9-54` |

**芯片 ID 读法对照（不混用的关键）**：
- 4.14：读 **HWCID(0x8)**，值形如 `0x59xx`，`id & 0xFF00 == 0x5900` → MT6359 分支（`mt6358-core.c:441,448,472`，`registers.h:1965` `PMIC_HWCID_ADDR=MT6358_HWCID`，`:26` `MT6358_HWCID=PMIC_BASE+0x8`）。
- 5.15：MFD 读 **SWCID(0xa)**、shift 8、mask 0xff → `chip_id=0x59`（`mt6397-core.c:180-186,221-227`），走 `mt6358_irq_init` 的 `MT6359_CHIP_ID` 分支（`mt6358-irq.c:218-220`）。
- 5.15 regulator 变体判断读的是 **HWCID(0x8)** 全 16 位并和 `0x5930` 比较（`mt6359-regulator.c:956,971`）——与 4.14 读的是同一个寄存器，但判据不同（见 §4 风险）。
- 三个寄存器是**不同地址、不同用途**，没有把 MT6358/MT6360 的 ID 或表混进来；唯一复用 MT6358 命名的地方是 RTC 资源与 DT compatible（见下）。

**RTC 复用 MT6358 名字的合法性（逐值核对，不是“套用”）**：
- 4.14 `mt6359.dtsi` 的 rtc 节点 base `0x580`，RTC 寄存器组在 `0x588` 起；
- 5.15 `mt6358_rtc_resources = { MEM(MT6358_RTC_BASE, MT6358_RTC_SIZE), IRQ(MT6358_IRQ_RTC) }`，`MT6358_RTC_BASE=0x0588`、`MT6358_RTC_SIZE=0x3c`；
- IRQ 号：4.14 `mt6359-irq.h` 的 `INT_RTC = 64` 与 5.15 `MT6358_IRQ_RTC = 64` 相同；`MT6359_IRQ_NR = 145`，64 在域内。
- 因此 `"mediatek,mt6358-rtc"` + `mt6358_rtc_resources` 对 MT6359 是**同值复用**，不是跨芯片定义混用。真机 RTC 走时未验证。

### 2.1 43 轨 ↔ 4.14 标签 ↔ `MT6359_ID_*` 全映射（dts-audit 接线用）

比对方式：脚本解析 5.15 `mt6359_regulators[]`（43 项，按 ID 索引）与 4.14 `mt6359.dtsi`（41 个节点），再与 `proposal_pmic.txt` 三方对照（`_tmp_railmap3.py`）。结果：
- **41 条 DT 轨全部命中非 P 表**；label 与 `regulator-name` 同提案**0 处不一致**（可直接照提案接线）。
- 非 P 表另有 **2 条 DT 未声明的轨**（`buck_vcore_sshub` ID=9 与 `VCORE_SSHUB` 同值、`ldo_vsram_others_sshub` ID=42）：DT 没有对应节点时 `of_regulator_get_init_node()` 返回 `-ENODEV`，`devm_regulator_register()` 仍会注册（无约束），不影响消费主链。
- “出现在”列：`非P+P` = 两种表都有；`仅非P` 的 3 条（`buck_vcore_sshub`、`ldo_vemc`、`ldo_vrfck`）**正是变体判错 MT6359P 时最先消失的轨**（P 表独有 `buck_vgpu11_sshub`、`ldo_vrfck_1`，且没有 VEMC）。

| # | DT 节点 = of_match | 4.14 label | regulator-name | ID define | ID | 类型 | 出现在 |
|---|---|---|---|---|---|---|---|
| 0 | `buck_vs1` | `mt_pmic_vs1_buck_reg` | `vs1` | `MT6359_ID_VS1` | 0 | buck | 非P+P |
| 1 | `buck_vgpu11` | `mt_pmic_vgpu11_buck_reg` | `vgpu11` | `MT6359_ID_VGPU11` | 1 | buck | 非P+P |
| 2 | `buck_vmodem` | `mt_pmic_vmodem_buck_reg` | `vmodem` | `MT6359_ID_VMODEM` | 2 | buck | 非P+P |
| 3 | `buck_vpu` | `mt_pmic_vpu_buck_reg` | `vpu` | `MT6359_ID_VPU` | 3 | buck | 非P+P |
| 4 | `buck_vcore` | `mt_pmic_vcore_buck_reg` | `vcore` | `MT6359_ID_VCORE` | 4 | buck | 非P+P |
| 5 | `buck_vs2` | `mt_pmic_vs2_buck_reg` | `vs2` | `MT6359_ID_VS2` | 5 | buck | 非P+P |
| 6 | `buck_vpa` | `mt_pmic_vpa_buck_reg` | `vpa` | `MT6359_ID_VPA` | 6 | buck | 非P+P |
| 7 | `buck_vproc2` | `mt_pmic_vproc2_buck_reg` | `vproc2` | `MT6359_ID_VPROC2` | 7 | buck | 非P+P |
| 8 | `buck_vproc1` | `mt_pmic_vproc1_buck_reg` | `vproc1` | `MT6359_ID_VPROC1` | 8 | buck | 非P+P |
| 9 | `buck_vcore_sshub` | `-` | `-` | `MT6359_ID_VCORE_SSHUB` | 9 | buck | 仅非P |
| 10 | `ldo_vaud18` | `mt_pmic_vaud18_ldo_reg` | `vaud18` | `MT6359_ID_VAUD18` | 10 | ldo 定压 | 非P+P |
| 11 | `ldo_vsim1` | `mt_pmic_vsim1_ldo_reg` | `vsim1` | `MT6359_ID_VSIM1` | 11 | ldo | 非P+P |
| 12 | `ldo_vibr` | `mt_pmic_vibr_ldo_reg` | `vibr` | `MT6359_ID_VIBR` | 12 | ldo | 非P+P |
| 13 | `ldo_vrf12` | `mt_pmic_vrf12_ldo_reg` | `vrf12` | `MT6359_ID_VRF12` | 13 | ldo | 非P+P |
| 14 | `ldo_vusb` | `mt_pmic_vusb_ldo_reg` | `vusb` | `MT6359_ID_VUSB` | 14 | ldo 定压 | 非P+P |
| 15 | `ldo_vsram_proc2` | `mt_pmic_vsram_proc2_ldo_reg` | `vsram_proc2` | `MT6359_ID_VSRAM_PROC2` | 15 | ldo | 非P+P |
| 16 | `ldo_vio18` | `mt_pmic_vio18_ldo_reg` | `vio18` | `MT6359_ID_VIO18` | 16 | ldo | 非P+P |
| 17 | `ldo_vcamio` | `mt_pmic_vcamio_ldo_reg` | `vcamio` | `MT6359_ID_VCAMIO` | 17 | ldo | 非P+P |
| 18 | `ldo_vcn18` | `mt_pmic_vcn18_ldo_reg` | `vcn18` | `MT6359_ID_VCN18` | 18 | ldo 定压 | 非P+P |
| 19 | `ldo_vfe28` | `mt_pmic_vfe28_ldo_reg` | `vfe28` | `MT6359_ID_VFE28` | 19 | ldo 定压 | 非P+P |
| 20 | `ldo_vcn13` | `mt_pmic_vcn13_ldo_reg` | `vcn13` | `MT6359_ID_VCN13` | 20 | ldo | 非P+P |
| 21 | `ldo_vcn33_1_bt` | `mt_pmic_vcn33_1_bt_ldo_reg` | `vcn33_1_bt` | `MT6359_ID_VCN33_1_BT` | 21 | ldo | 非P+P |
| 22 | `ldo_vcn33_1_wifi` | `mt_pmic_vcn33_1_wifi_ldo_reg` | `vcn33_1_wifi` | `MT6359_ID_VCN33_1_WIFI` | 22 | ldo | 非P+P |
| 23 | `ldo_vaux18` | `mt_pmic_vaux18_ldo_reg` | `vaux18` | `MT6359_ID_VAUX18` | 23 | ldo 定压 | 非P+P |
| 24 | `ldo_vsram_others` | `mt_pmic_vsram_others_ldo_reg` | `vsram_others` | `MT6359_ID_VSRAM_OTHERS` | 24 | ldo | 非P+P |
| 25 | `ldo_vefuse` | `mt_pmic_vefuse_ldo_reg` | `vefuse` | `MT6359_ID_VEFUSE` | 25 | ldo | 非P+P |
| 26 | `ldo_vxo22` | `mt_pmic_vxo22_ldo_reg` | `vxo22` | `MT6359_ID_VXO22` | 26 | ldo | 非P+P |
| 27 | `ldo_vrfck` | `mt_pmic_vrfck_ldo_reg` | `vrfck` | `MT6359_ID_VRFCK` | 27 | ldo | 仅非P |
| 28 | `ldo_vbif28` | `mt_pmic_vbif28_ldo_reg` | `vbif28` | `MT6359_ID_VBIF28` | 28 | ldo 定压 | 非P+P |
| 29 | `ldo_vio28` | `mt_pmic_vio28_ldo_reg` | `vio28` | `MT6359_ID_VIO28` | 29 | ldo | 非P+P |
| 30 | `ldo_vemc` | `mt_pmic_vemc_ldo_reg` | `vemc` | `MT6359_ID_VEMC` | 30 | ldo | 仅非P |
| 31 | `ldo_vcn33_2_bt` | `mt_pmic_vcn33_2_bt_ldo_reg` | `vcn33_2_bt` | `MT6359_ID_VCN33_2_BT` | 31 | ldo | 非P+P |
| 32 | `ldo_vcn33_2_wifi` | `mt_pmic_vcn33_2_wifi_ldo_reg` | `vcn33_2_wifi` | `MT6359_ID_VCN33_2_WIFI` | 32 | ldo | 非P+P |
| 33 | `ldo_va12` | `mt_pmic_va12_ldo_reg` | `va12` | `MT6359_ID_VA12` | 33 | ldo | 非P+P |
| 34 | `ldo_va09` | `mt_pmic_va09_ldo_reg` | `va09` | `MT6359_ID_VA09` | 34 | ldo | 非P+P |
| 35 | `ldo_vrf18` | `mt_pmic_vrf18_ldo_reg` | `vrf18` | `MT6359_ID_VRF18` | 35 | ldo | 非P+P |
| 36 | `ldo_vsram_md` | `mt_pmic_vsram_md_ldo_reg` | `vsram_md` | `MT6359_ID_VSRAM_MD` | 36 | ldo | 非P+P |
| 37 | `ldo_vufs` | `mt_pmic_vufs_ldo_reg` | `vufs` | `MT6359_ID_VUFS` | 37 | ldo | 非P+P |
| 38 | `ldo_vm18` | `mt_pmic_vm18_ldo_reg` | `vm18` | `MT6359_ID_VM18` | 38 | ldo | 非P+P |
| 39 | `ldo_vbbck` | `mt_pmic_vbbck_ldo_reg` | `vbbck` | `MT6359_ID_VBBCK` | 39 | ldo | 非P+P |
| 40 | `ldo_vsram_proc1` | `mt_pmic_vsram_proc1_ldo_reg` | `vsram_proc1` | `MT6359_ID_VSRAM_PROC1` | 40 | ldo | 非P+P |
| 41 | `ldo_vsim2` | `mt_pmic_vsim2_ldo_reg` | `vsim2` | `MT6359_ID_VSIM2` | 41 | ldo | 非P+P |
| 42 | `ldo_vsram_others_sshub` | `-` | `-` | `MT6359_ID_VSRAM_OTHERS_SSHUB` | 42 | ldo | 非P+P |

### 2.2 MT6360 的角色与范围声明

- 角色：**I2C 从 PMIC**（充电/闪充 + 额外 regulator/ADC），不是主 PMIC；`drivers/mfd/mt6360-core.c` 是 `i2c_driver`（`:615` `{ .compatible = "mediatek,mt6360" }`，`:620-628` `i2c_driver` 注册），**不经过 pwrap**。
- 5.15 树内已有 `mt6360-core.c` / `mt6360-regulator.c` / `mt6360_charger.c`，具备单独移植的条件；但充电链不在 P2.13 范围，其 probe 失败**不影响** MT6359 主 PMIC、regulator、MMC、UART 启动。
- 本轮 PMIC 节点/提案内**没有任何 MT6360 寄存器、电压表或子节点**；4.14 `mt6785.dts:5650-5651` 的 include 属充电链任务。
- 顺带纠正 `mmc-close` 的结论：Begonia 的 VMMC 来自 **MT6359 的 `ldo_vemc`**（4.14 `mt6359.dtsi:426-427`，label **`mt_pmic_vemc_ldo_reg`**，`regulator-name = "vemc"`，2.9–3.3V），不是 MT6358 的 LDO_VEMC；MMC consumer 请直接引用该 label。

---
## 3. 驱动改动逐条（含 4.14 证据行号）

改动仅 3 个文件，合计 `+112/-7`（`git diff --stat`）：
- `drivers/soc/mediatek/mtk-pmic-wrap.c`：`+81`
- `drivers/regulator/mt6359-regulator.c`：`+26/-6`
- `drivers/mfd/mt6397-core.c`：`+5/-1`（**上一轮**改的，本轮 mtime 未变；见 §3.3）

### 3.1 `mtk-pmic-wrap.c`（pwrap SoC data）

| 改动 | 5.15 落点 | 4.14 证据 | 说明 |
|---|---|---|---|
| 新增 `PWRAP_CAP_WDT_UNIT_3F BIT(7)` | `mtk-pmic-wrap.c:82` | `mtk-pmic-wrap.c:4189-4192`（ARB_V2 写 `0x3f` 到 `PWRAP_WDT_CTRL`） | 5.15 原来非 ARB 一律写 `0xf`，会把 vendor 的 63-cycle 看门狗改成 15-cycle |
| probe WDT 分支 | `:2292-2301` | 同上 | `WDT_UNIT_3F` cap 存在时写 `0x3f` 到 `PWRAP_WDT_UNIT`（=4.14 的 `WDT_CTRL`，偏移 0xF8） |
| `pwrap_mt6785` SoC data | `:2019-2033` | `:3778-3793`（arb `0xfbb7f`、int `0xfffffffe`、int1 `0x000017ff`、`wdt_src=wdt_src1=MASK_ALL`、caps `INT1_EN|MONITOR_V2|ARB_V2`、`init_done=INIT_DONE0_V2` BIT22） | 5.15 无 `init_soc_specific`，该字段为空（4.14 也为 NULL） |
| CS 时序 case | `:1469-1474` | `:2986-2991`（`pwrap_init_chip_select_ext(0x88, 0x55, 3, 0)`） | 只移植 `CSHEXT_WRITE=0x88`、`CSHEXT_READ=0x55` + `RDDMY=0x8`/`DEW RDDMY_NO=0x8` |
| probe init-done 判定 | `:2280`（`mask_done=INIT_DONE0_V2`） | `:4169-4184`（先读 `PWRAP_INIT_DONE2` 0xA0 判 skip，再用 `WACS2_RDATA & init_done`） | 5.15 已经是“读 `PWRAP_INIT_DONE2` 判 skip + `mask_done` 校验”，与 vendor 一致 |
| of_match 表项 | `:2147`（`"mediatek,mt6785-pwrap"`） | `:3677-3699`（`"mediatek,mt6785-pwrap"`） | — |

**故意没有照抄的 vendor 行为（写进结构体注释，避免以后被当回归）**：
- `PWRAP_CAP_ARB_V2` 在 4.14 还会写 `PWRAP_WACS3_EN`（`:3333-3334`）和 `PWRAP_INIT_DONE3`（`:3356-3357`）。5.15 的寄存器表里没有 WACS3/INIT_DONE3 条目（`mt6779_regs`、`mt6785_regs` 都没有），且 5.15 从不使用 WACS3，硬加只会往 0x0 写非法地址，因此不移植。
- 4.14 `mt6785_regs` 里 `CSLEXT_START/END` 未映射（4.14 寄存器表只到 `CSLEXT_READ=0x30`），而 4.14 的 `pwrap_writel` 没有 offset==0 保护，所以 vendor `pwrap_init_chip_select_ext` 的最后两次写实际落在 `MUX_SEL(0x0)`（写 3 再写 0）。协议上等价于“先临时改 MUX_SEL 再复原”，而 0 正是 `pwrap_reset_spislave()` 的复位值，所以对 CS 时序**无净效果**；5.15 同样没有这两个寄存器，故只写有意义的两项。
- 4.14 的 `wdt_src1` 只写 `0x17ff`？不——4.14 `pwrap_mt6785` 的 `wdt_src1` 就是 `PWRAP_WDT_SRC_MASK_ALL`，5.15 用 `WDT_SRC1` cap 走同一分支，值相同。

### 3.2 `mt6359-regulator.c`

改动全部在 probe，**没有碰任何一条轨的 min/max/step/上电时序/使能延时**（`git diff` 只显示 `:951-995` 区域）：

- 新增 `int num`，按变体分别用 `ARRAY_SIZE(mt6359p_regulators)` / `ARRAY_SIZE(mt6359_regulators)` 作为注册循环上界（`:973`/`:976`，循环 `:985`）。
  原因：`MT6359_MAX_REGULATOR`（= `MT6359_ID_RG_MAX` = 43）比 MT6359P 表（42 项，`VGPU11_SSHUB` 与 `VCORE_SSHUB` 别名、且无 VEMC）大 1，旧循环 `i < MT6359_MAX_REGULATOR` 会读出表尾 1 项，属于真实越界读。
- 新增 `dev_info("HWCID=0x%x, using %s regulator table (%d rails)")`（`:979`），让真机 bootlog 能直接判定变体选择。
- 硬件参数零改动：`mt6359_regulators[]` / `mt6359p_regulators[]` 两个表逐字节未变（diff 无表内行）。

### 3.3 `mt6397-core.c` / `mt6359_devs[]`（回答 lead 的 q2）

**5.15 现状（`mt6397-core.c:116-129`）**：

| cell | `of_compatible` | 说明 |
|---|---|---|
| `mt6359-regulator` | `"mediatek,mt6359-regulator"` | **上一轮加的**（`:117-120`） |
| `mt6359-rtc` | `"mediatek,mt6358-rtc"` | 上游 5.15 原本就有（`:122-126`） |
| `mt6359-sound` | 无 | **有意**：5.15 `sound/soc/codecs/mt6359.c` 的 platform driver 名就是 `mt6359-sound`，按 cell 名绑定，无 DT 节点也能 probe |

**相对 4.14 缺的 cell（`mt6358-core.c:82-110`）**：`mt6359-auxadc`、`mt6359p-regulator`、`mt6359-misc`、`mt6359p-misc`、`mt635x-ot-debug`、`pmic-oc-debug`。
**方案：一个都不加**。理由：5.15 树内没有对应驱动（auxadc/misc/ot-debug/oc-debug 全无），`mt6359p-regulator` 与 `mt6359-regulator` 同 cell 名体系下 5.15 已用单驱动 + HWCID 分支覆盖；加进来只会在 `/sys/bus/platform/devices` 里多出 unbound 设备，制造“支持了”的假象。等真有驱动再补。

**MFD 子设备到底靠什么匹配（机制实测）**：
1. `mfd_add_device()` 先 `platform_device_alloc(cell->name, ...)`（`drivers/mfd/mfd-core.c:211`）——名字就是 cell 名。
2. 只有当 `cell->of_compatible` 非空时，才遍历 parent 的 DT 子节点，要求 `compatible` 相等**且** 节点 `available`（`mfd-core.c:227-266`）；一个都没命中 → 打印 `Failed to locate of_node` 并把子设备的 `of_node` 留空，**但不阻止设备创建**（`ret=0`）。
3. 绑定阶段：`platform_match()` 先试 `of_driver_match_device`，再比 `pdev->name` 与 `drv->name`。`mt6359-regulator` 驱动**没有 `of_match_table`**（只有 `platform_device_id`，`mt6359-regulator.c:958-961`），所以实际绑定是**按名字**；`of_node` 只用于后续 `of_regulator` 取约束和 consumer 反查。
4. 因此：**compatible 决定 of_node 的有无，name 决定驱动能否绑上**。上一轮“regulator 拿不到 of_node”的诊断正确；补 `of_compatible` 是必要不充分条件，DTS 还必须给 `mediatek,mt6359-regulator` 节点和 `regulators { }` 容器。

**为什么本轮没再动 `mt6397-core.c`**：regulator 的 `of_compatible` 上一轮已在（`:117-120`，mtime 04:20:50 未变），rtc cell 上游已带正确 compatible，sound 不需要；剩下要加的六个 cell 无驱动（上面已论证）。**结论：该文件当前状态即目标状态，本轮无改动是正确结果，不是遗漏。**

### 3.4 明确没改的东西（纪律自查）

- 默认电压、电压范围、`enable_ramp_delay`、上电时序：`git diff` 里 `mt6359-regulator.c` 仅有 probe 段，两个轨表 0 行变动。
- 充电/过流/温控/电池保护：未涉及（`mt6359-charger`、`mt6359-accdet` 等不在本轮改动内）。
- PMIC 寄存器硬件定义：`include/linux/mfd/mt6359/*`、`mt6359p/*` 未改（`git status` 无这些文件）。
- MT6358/MT6360 定义：只复用 `MT6358_RTC_BASE/SIZE/IRQ_RTC` 与 `"mediatek,mt6358-rtc"` 字符串，且已逐值核对与 MT6359 相同（§2）；没有引入任何 MT6360 符号。
- 没有全量构建、没有 bazel、没有 git commit、没有改 DTS。

---

## 4. MT6359 vs MT6359P 变体风险（必须在真机确认）

- 4.14：变体由 **DT compatible** 静态决定（`mt6359-regulator` vs `mt6359p-regulator` 两个 cell，`mt6358-core.c:91-94`）。
- 5.15：变体由 **运行时 HWCID >= 0x5930** 决定（`mt6359-regulator.c:971`）。
- 风险：若 begonia 这颗 die 的 HWCID 低字节/版本号恰好 >= 0x30，5.15 会选 P 表 —— P 表没有 `ldo_vemc`、`buck_vcore_sshub` 与 `ldo_vrfck`，会直接丢掉 3 条 DTS 里存在的轨，且 `buck_vgpu11_sshub`/`ldo_vrfck_1` 命名对不上，属于**真实错误配置**。
- 缓解（已做）：`dev_info` 打印 HWCID 和实际选用表（`:979`），真机 bootlog 一眼可判；若选错，最稳妥是给 5.15 驱动加一个按 DT 强制的变体属性（例如 `mediatek,pmic-variant = "mt6359"`），但这属于新增 ABI，需 lead 决策后再做，本轮未加。
- 4.14 的 `mt6359p.dtsi` 是否被某块 begonia 变体用过：已查，**没有**（§2 证据①）。

---

## 5. DTS 提案与校验（未改 DTS）

提案文件：`docs/_parts/proposal_pmic.txt`（396 行 / 15914 B），包含：

1. `/ { pmic: mt6359 { ... } }` 挂在 `&pwrap` 下：`compatible = "mediatek,mt6359"`、`interrupt-parent = <&pio>`、`interrupts = <193 IRQ_TYPE_LEVEL_HIGH>`、`interrupt-controller`、`#interrupt-cells = <2>`、`mediatek,num-pmic-irqs = <145>`（5.15 驱动不读该属性，仅文档化）；**删掉了** 4.14 的 `mediatek,pmic-irqs = <...>` 平铺映射（5.15 改为 `mt6359_ints[]` 表 + 计算映射，属性会被忽略）。
2. `mt6359regulator { compatible = "mediatek,mt6359-regulator"; regulators { ... } }`：41 条轨从 4.14 `mt6359.dtsi` **逐字复制** min/max/step/enable-ramp-delay/regulator-name，**只多缩进一层**，label 全部保持 `mt_pmic_*_reg` 供 consumer 引用。
3. `rtc`：`compatible = "mediatek,mt6358-rtc"`（不是 `mt6359-rtc`）、`interrupts = <64 IRQ_TYPE_LEVEL_HIGH>`。
4. 明确不生成：keys（5.15 驱动不支持 MT6359）、auxadc/misc（无驱动）、sound（由 machine driver 按名字绑定）。
5. `&pwrap { status = "okay"; }` 与 `&pmic` 的 `status` 建议：**pwrap 打开、pmic 打开**；RTC/regulator 子节点不需要单独 status。

**dtc 独立校验（本轮实测）**：因源树没有 `.config`，无法跑 kernel 的 `make dtbs_check`；改为把提案片段包成独立 DTS（mock `pio`/`pwrap`，IRQ 宏替换为数值），用 `/usr/bin/dtc` 编译：
- `dtc -I dts -O dtb` → 成功，roundtrip 回读 `regulator-name` 计数 = **41**；
- 结构确认：`compatible = "mediatek,mt6359"`、`mt6359regulator`、`regulators {`、`compatible = "mediatek,mt6358-rtc"` 均在 dtb 中；
- 仅有 mock 节点自身缺 `reg`/`interrupt-parent` 的 warning（真实 mt6785.dtsi 里都有，不影响提案）。
- 复现脚本：`/tmp/pmic_prop_test.dts` 生成器见本机 `D:\Project\REDMI\_tmp_regen_test4.py`（临时文件，可删）。

**给 dts-audit 的两点**：
- `mt6785.dtsi:344` 现在写成 `"mediatek,mt6785-pwrap", "mediatek,mt6779-pwrap"`。mt6785 表项存在时没问题；但若有人删掉 mt6785 表项，`mt6779-pwrap` 回退会用 BIT21 的 init-done mask，在 MT6785 上 probe 会失败。建议**去掉 mt6779 回退**，只留 mt6785。
- consumer 接线时请用提案里的 label；`ldo_vemc`/`ldo_vrfck`/`buck_vcore_sshub` 只在非 P 表存在，若真机 HWCID 判定为 P（见 §4），这三条会消失。

### 5.1 `mt6359.dtsi` 落地方式（推荐新建文件）

- 推荐：新建 `arch/arm64/boot/dts/mediatek/mt6359.dtsi`，内容 = 提案 §2 的 `/ { pmic: mt6359 { ... } }` + `&pwrap { status = "okay"; }`，由 `mt6785-begonia.dts` 在 `mt6785.dtsi` 之后 include。
- 理由：① 4.14 就是 `mt6785.dts:5647` include `mt6359.dtsi`；② 5.15 上游同构先例：`mt8183-evb.dts:10`、`mt8183-kukui.dtsi:11`、`mt8183-pumpkin.dts:11` 都 include `mt6358.dtsi`；③ 41 轨约 300 行，内联会显著撑大 board 文件；④ 5.15 树内没有 `mt6359.dtsi`，新建不冲突。
- 备选：直接内联进 `mt6785-begonia.dts`，内容保持不变（`&pwrap` 标签已由 `mt6785.dtsi` 提供）。
- 顺带：`mt6785.dtsi:336-342` 那段 “PMIC BLOCKED（mt6397-core 没有 mt6359 of_compatible…）” 的注释**已过期**（regulator cell 已带 `of_compatible`、驱动已适配），dts-audit enable pwrap 时应一并更新。

### 5.2 clocks 对齐（与 proposal_clk.txt 一致）

- **pwrap 保持现状**：`clocks = <&clk26m>, <&clk26m>; clock-names = "spi", "wrap";`（`mt6785.dtsi:348-349` == 4.14 `mt6785.dts:623-624`）。5.15 驱动只取 `"spi"`/`"wrap"` 两路 `devm_clk_get()`（`mtk-pmic-wrap.c:2237,2244`）并 enable（`:2251,2255`）；MT6785 的 clock 绑定里**没有** `INFRACFG_AO_PWRAP_CG`（`include/dt-bindings/clock/mt6785-clk.h` 里只有 `TOP_MUX_FPWRAP_ULPOSC 14`，`clk-mt6785.c:778,1135` 也只有 `fpwrap_ulposc` mux），所以 pwrap 不能写成 `<&infracfg_ao ...>`。`proposal_clk.txt` §D 第 4 条“pwrap 不动”与此一致。
- UART0/UART1 的 bus clock 按 clk 提案改成 `INFRACFG_AO_UART*_CG`，与本 PMIC 提案不冲突；PMIC 节点不引入第二套 clocks 写法。

---
## 6. 验证记录

| 项目 | 结果 | 证据 |
|---|---|---|
| 驱动 diff 审查 | pwrap +81、regulator +26/-6（仅 probe）、mfd +5/-1（上轮） | `git diff --stat`；本节 §3 逐条 |
| dtc 提案 roundtrip | `DTC_OK`，41 条 `regulator-name` | `/tmp/pmic_prop_test.dtb` / `.rt.dts`（本轮生成） |
| 离线对象编译（**重启前** 14:37–14:39） | `O=/tmp/pmicbuild` + `defconfig` + `MFD_MT6397/REGULATOR_MT6359/MTK_PMIC_WRAP/RTC_DRV_MT6397=y`，编译 `mtk-pmic-wrap.o`、`mt6397-core.o`、`mt6359-regulator.o`、`rtc-mt6397.o`，`BUILD_EXIT=0`，仅 CC 行无 warning | 现场输出；`/tmp` 已被 19:29 重启清空，**如需新证据要重跑**（受宿主 MCE 约束，本轮未重跑） |
| 真机行为 | 未验证 | 无板可刷；本轮禁止刷机 |

**为什么没有重跑编译**：lead 明确“24h 内 6 次 fatal MCE，重负载必再触发”，而 `make O=... <4 个 .o>` 仍会先跑 `prepare`（host tools + vdso），属于中等负载；为稳妥不再触发。代码自 14:37 未变，重启前的 `BUILD_EXIT=0` 对当前文件仍然有效（mtime 可证：`mtk-pmic-wrap.c`/`mt6359-regulator.c` 均 14:37:39）。

---

## 7. UNVERIFIED 清单（真机前不得宣称闭环）

1. pwrap 在 MT6785 上能否完成 init：`pwrap_init()` 的 FSM idle 等待、`WACS2_RDATA` 读值、`INIT_DONE0_V2`(BIT22) 校验。
2. **DUALIO 风险**：5.15 `pmic_mt6359.caps = DUALIO`（`mtk-pmic-wrap.c:1894`），`pwrap_init_dual_io()`（`:1410`）会写 DEW `DIO_EN=1` + `PWRAP_DIO_EN=1`，然后要求读回 `PWRAP_DEW_READ_TEST_VAL`，否则 `-EFAULT` 直接 probe 失败；而 4.14 `pmic_mt6359.caps = 0`，**vendor 从不主动开 DIO**，依赖 bootloader 状态。5.15 树内没有任何板子用 MT6359（`grep mediatek,mt6359 arch/arm64/boot/dts` 为空），这条路径上游从未被真机验证。真机若卡在这里，第一优先试验是去掉 DUALIO cap（不改时序，只是不主动切模式）。
3. `WDT 0x3f`、INT1_EN、CS 0x88/0x55 对 MT6785 的实际时序影响。
4. HWCID 实际值（决定 §4 变体走向）与 SWCID 读值。
5. 41 条轨的注册顺序、默认电压是否与 4.14 一致（表值逐字相同，但 regulator core 的 `of_regulator` 约束合并顺序未在真机验证）。
6. EINT 193 是否能正常触发（GPIO 方向/上拉由 bootloader 设置）。
7. RTC 走时与 alarm（且 RTC 驱动当前根本没编进内核）。
8. sound / auxadc / keys / charger：本轮未接线。

---

## 8. 剩余缺口与下一步

| 缺口 | 归属 | 需要的动作 |
|---|---|---|
| RTC 驱动未编入 | config 负责人 | `begonia_gki_defconfig` 增加 `CONFIG_RTC_DRV_MT6397=y`（`RTC_CLASS` 已在 gki_defconfig） |
| consumer 全空 | dts-audit | 按 proposal 的 41 个 label 接 mmc/usb/camera/cpufreq 等；优先 MMC `vcc-supply`（4.14 唯一真接的 consumer） |
| pwrap/PMIC 节点仍未 enable | dts-audit | 应用 `proposal_pmic.txt` §1/§3；建议删掉 mt6779-pwrap 回退 |
| 变体强制机制（可选） | 需 lead 决策 | 若真机 HWCID>=0x5930，加 DT 属性强制 MT6359 表 |
| 真机验证 | 需要板 | 按 §7 顺序：pwrap init → HWCID log → 41 轨注册数 → RTC → consumer |

---

## 9. 证据索引（5.15 / 4.14）

**5.15（sources/gki/common）**
- `drivers/soc/mediatek/mtk-pmic-wrap.c`：`:34` INIT_DONE0_V2、`:82` WDT_UNIT_3F、`:1083` enum、`:1410` dual_io、`:1469-1474` CS、`:1847-1849` regmap16、`:1894` pmic_mt6359 caps、`:1930-1959` slave 表、`:2019-2033` pwrap_mt6785、`:2147` of_match、`:2185-2192` probe 入口检查、`:2280` mask_done、`:2292-2301` WDT、`:2330` regmap init、`:2336` `of_platform_populate`
- `drivers/mfd/mt6397-core.c`：`:38-44` rtc 资源、`:116-129` mt6359_devs、`:180-186` mt6359_core、`:207-214` regmap、`:221-227` CID、`:229-231` IRQ、`:250-254` add_devices
- `drivers/mfd/mt6358-irq.c`：`:31-53` 表、`:215-226` chip 分支、`:252-256` 域、`:260-263` threaded irq
- `drivers/mfd/mfd-core.c`：`:211`、`:227-266`
- `drivers/regulator/mt6359-regulator.c`：`:50`（及各 desc 的 `regulators_node`）、`:956`、`:971-977`、`:979`、`:985-990`、`:958-961`
- `drivers/regulator/of_regulator.c`：`:463-508`；`drivers/regulator/core.c:5558`
- `drivers/rtc/rtc-mt6397.c`：`:334-348`、`:352`
- `include/linux/mfd/mt6397/core.h:16`；`include/linux/mfd/mt6359/registers.h:10`；`include/linux/mfd/mt6359p/registers.h:9,12`；`include/linux/regulator/mt6359-regulator.h:9-54`
- `arch/arm64/boot/dts/mediatek/mt6785.dtsi`：`:322` pio cells、`:343-351` pwrap（disabled）、`:344` compatible
- `arch/arm64/boot/dts/mediatek/mt6785-begonia.dts:12`（consumer 未搬注释）
- `arch/arm64/configs/begonia_gki_defconfig:47-49`；`drivers/{mfd,regulator,soc/mediatek}/Kconfig|Makefile` 对应条目

**4.14（sources/ref/begonia-dev_14.0）**
- `arch/arm64/boot/dts/mediatek/mt6785.dts:618-632`（pwrap + main_pmic）、`:626`（`mediatek,mt6359-pmic`）、`:5647`（include mt6359.dtsi）、`:2953`（vcc-supply）、`:2623-2624`（注释的 USB LDO）
- `arch/arm64/boot/dts/mediatek/mt6359.dtsi`（41 轨原文）
- `drivers/soc/mediatek/mtk-pmic-wrap.c`：`:2986-2991`（CS）、`:3328-3337`（WACS3）、`:3352-3357`（INIT_DONE3）、`:3677-3699`（slave 表）、`:3778-3793`（mt6785 SoC data）、`:4186-4210`（WDT/TIMER）
- `drivers/mfd/mt6358-core.c`：`:41` CID code、`:82-110` cell 表、`:441` HWCID 读、`:448-476` 分派、`:477-479` add_devices、`:495-505` of_match
- `include/linux/mfd/mt6358/registers.h:26`（HWCID 地址）、`:1965`
- `drivers/regulator/mt6358-regulator.c`（无 HWCID 逻辑）

---

## 附：复现命令

```bash
# dtc 校验提案片段（不依赖 .config）
python3 _tmp_regen_test4.py          # 生成 /tmp/pmic_prop_test.dts（41 轨 + mock pio/pwrap）
dtc -I dts -O dtb -o /tmp/pmic_prop_test.dtb /tmp/pmic_prop_test.dts
dtc -I dtb -O dts /tmp/pmic_prop_test.dtb | grep -c regulator-name   # 期望 41

# 有 .config 时（本机未跑，避免 MCE）
make -C sources/gki/common O=/tmp/pmicbuild ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- \
     drivers/soc/mediatek/mtk-pmic-wrap.o drivers/mfd/mt6397-core.o \
     drivers/regulator/mt6359-regulator.o drivers/rtc/rtc-mt6397.o
```
