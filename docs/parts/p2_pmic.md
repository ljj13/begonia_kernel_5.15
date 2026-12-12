# P2.5 PMIC / regulator / pwrap（MT6359）链路验证与适配

- 状态：**NEEDS_PATCH** —— 两个驱动文件补丁已落在工作区，需随分支构建；DT 侧交接见 §5。
- 树：`sources/gki/common`（`port/begonia-5.15-bringup`）；4.14 参考：`sources/ref/xiaomi-begonia-dev_aosp-13`（只读，未改动）。
- 验证方式：`/tmp` 下 Kconfig 解析 + 目标文件编译（任务书要求不跑 bazel，整树由 Lead 构建）。日期 2026-12-12。

## 1. 结论

1. **5.15 没有 MT6785 pwrap 支持**：`enum pwrap_type` 无 mt6785，init-done 只认 BIT(21)/BIT(15)；MT6785 用 BIT(22)，且需要 4.14 的 int1 掩码、WDT_SRC_EN_1 与 CS 时序。已补 `mediatek,mt6785-pwrap`（复用 `mt6779_regs`，依据见 §3.1）。
2. **regulator 表完整、无需改表**：5.15 `mt6359_regulators[]` 与 `mt6359p_regulators[]` 各 43 项，与 `MT6359_MAX_REGULATOR`=43 一致（无越界）；4.14 DTS 的 41 轨全部存在，只多 2 条 SSHUB 轨（§3.2）。
3. **MFD cell 缺 of_compatible（阻断性）**：原 `mt6359_devs[0]` 没有 of_compatible ⇒ mfd-core.c:197 的 OF 分支不执行，regulator 平台设备 `of_node=NULL`，DT 电压/ramp 约束静默失效。
   已对齐 upstream `mt6358_devs`（mt6397-core.c:97-100）的写法补上。
4. **MT6359 cell 面对照**：5.15 `mt6359_devs` 仅 3 个 cell（regulator/rtc/sound，mt6397-core.c:116-128）；4.14 begonia 实际用 8 个（mt-pmic/auxadc/regulator/mt6359p-regulator/rtc/misc/mt6359p-misc/ot-debug，mt6358-core.c:84-106）。
   auxadc（4.14 mt6359.dtsi:194-195）、misc（:506）、ot-debug 在 5.15 既无 MFD cell 也无驱动 ⇒ 电量计/温度等辅助通道缺失，属 PMIC 驱动之外缺口，本任务不改。
5. 未做：整树构建、上板测量。pwrap/regulator 代码路径已编译通过（§7）。

## 2. 改动清单（2 文件，+49/-1）

| 文件:行 | 改动 |
|---|---|
| drivers/mfd/mt6397-core.c:117-120 | `mt6359-regulator` cell 增加 `.of_compatible = "mediatek,mt6359-regulator"` |
| drivers/soc/mediatek/mtk-pmic-wrap.c:34 | 新增 `PWRAP_STATE_INIT_DONE0_V2		BIT(22)`（4.14:54） |
| …:81 | 新增 `PWRAP_CAP_INIT_DONE_V2	BIT(6)`（5.15 原有 caps 只到 BIT(5)） |
| …:1082 | `enum pwrap_type` 增加 `PWRAP_MT6785` |
| …:1465-1481 | `pwrap_common_init_reg_clock()` 增加 MT6785 case：RDDMY=0x8、DEW RDDMY_NO=0x8、CSHEXT_WRITE=0x88、CSHEXT_READ=0x55（4.14:2985-2997 原值） |
| …:1553 | `pwrap_init_cipher()` 的 CIPHER_EN=1 组加入 MT6785（4.14:3055-3065） |
| …:1995-2007 | 新增 `pwrap_mt6785`（arb/int/int1/wdt/caps/init clock，值见 §3.1） |
| …:2123-2124 | of_match 增加 `"mediatek,mt6785-pwrap"` |
| …:2255-2256 | probe 的 `mask_done` 增加 INIT_DONE_V2 → BIT(22) 分支 |

## 3. 4.14 → 5.15 值对照（只搬已有值，不新增/不删保护）

### 3.1 pwrap（mt6779_regs 复用依据：5.15 所有被写寄存器与 4.14 `mt6785_regs` 偏移逐一相同）

| 参数 | 4.14 值（mtk-pmic-wrap.c） | 5.15 落地 |
|---|---|---|
| arb_en_all / int_en_all | 0xfbb7f / 0xfffffffe（:3789-3790） | 同值，`pwrap_mt6785` |
| int1_en_all | 0x000017ff（:3791，屏蔽 Matching b13） | 同值 |
| wdt_src | `PWRAP_WDT_SRC_MASK_ALL`（:3792） | 同值（5.15 另用 caps 置 `WDT_SRC_EN_1`） |
| caps | INT1_EN\|MONITOR_V2\|ARB_V2（:3792） | INT1_EN\|WDT_SRC1\|INIT_DONE_V2（5.15 无 MONITOR/ARB_V2 caps） |
| init-done 位 | BIT(22)（:52,:54） | BIT(22)，probe 用 `mask_done` 等待 |
| CS 时序 | RDDMY 0x8、DEW_RDDMY_NO 0x8、CSHEXT_WRITE 0x88、CSHEXT_READ 0x55（:2985-2997） | 同值；CSLEXT_START/END 在 4.14 `mt6785_regs` 也无映射，故不写 |

未移植（4.14 有、5.15 无）：WACS3/INIT_DONE3、ARB_V2 仲裁序列、MONITOR_V2/MONITOR 寄存器、MPU 访问控制、`has_bridge`。⇒ 单主通路 regulator 访问语义一致，多主（SPM/SCP/MD）仲裁与 bus 错误监控不等价。

### 3.2 regulator（脚本逐项比对：`/tmp/verify_tables.py`）

- 41/41 4.14 DTS 轨在 5.15 表中都有；5.15 多 `buck_vcore_sshub`、`ldo_vsram_others_sshub` 两条（可不用）。
- 38/41 电压范围完全一致；3 条 5.15 上限更宽（不改表，DTS 约束仍会收紧）：`ldo_vsram_others`/`ldo_vsram_proc1`/`ldo_vsram_proc2` 500000–**1293750**（4.14 DTS 500000–1193750，mt6359.dtsi:332/389）。
- MT6359P 分支（`mt6359-regulator.c:956-963`，按 0x8 HWCID ≥ 0x5930 选择）名称不同：`ldo_vemc_1`/`ldo_vrfck_1`/`buck_vgpu11_sshub` 替代 `ldo_vemc`/`ldo_vrfck`/`buck_vcore_sshub`，`buck_vcore` 506250–1300000（非 P 400000–1193750）。
  **上板必须先确认芯片变体再定 DT 节点名。**

## 4. defconfig（已满足，无需新增行）

`arch/arm64/configs/begonia_gki_defconfig` 已有（在 fragment 中，行号为该文件）：

```
CONFIG_ARCH_MEDIATEK=y      # :14
CONFIG_MTK_PMIC_WRAP=y      # :47  depends on RESET_CONTROLLER
CONFIG_MFD_MT6397=y         # :48  select MFD_CORE/IRQ_DOMAIN
CONFIG_REGULATOR_MT6359=y   # :49  depends on MFD_MT6397
```

`CONFIG_RESET_CONTROLLER=y` 由 `ARCH_HAS_RESET_CONTROLLER` 默认打开（drivers/reset/Kconfig:5-8），无需显式写；
`CONFIG_REGULATOR=y` 在 gki_defconfig:450。⇒ **P2.5 不需要向 defconfig 追加任何一行**。

## 5. DT 交接（给 DT 工程师）

| 节点 | 4.14 现状 | 5.15 要求 |
|---|---|---|
| `pwrap` | `mediatek,mt6785-pwrap`，0x1000d000/0x1000，reg-names "pwrap"，GIC_SPI 212，clk26m×2（mt6785.dts:618-633） | 完全沿用（本补丁新增该 compatible） |
| PMIC 子节点 | `main_pmic: mt6359-pmic { compatible = "mediatek,mt6359-pmic"; }` | compatible 必须改为 **`"mediatek,mt6359"`**（pwrap `of_slave_match_tbl:1932` 只认它） |
| PMIC 子节点 | `interrupt-parent=<&pio>; interrupts=<193 IRQ_TYPE_LEVEL_HIGH 193 0>;` + `interrupt-controller; #interrupt-cells=<2>; mediatek,num-pmic-irqs=<145>;`（mt6359.dtsi:14-18） | 沿用（pio `#interrupt-cells=<4>`） |
| regulator 节点 | `mt6359regulator: mt6359regulator { compatible = "mediatek,mt6359-regulator"; …41 轨直接在内… }`（mt6359.dtsi:244-498） | 必须作为 PMIC **直接子节点**（MFD 按 compatible 匹配），并**新增一层 `regulators { }`**：5.15 驱动 `.regulators_node = "regulators"`（mt6359-regulator.c:50），41 轨整体缩进一层 |

供电交接（4.14 引用 → 5.15 应接的轨；轨名即 of_match 名，节点名需保持一致）：

| 消费者 | 4.14 引用（文件:行） | 5.15 rail / 范围 |
|---|---|---|
| eMMC msdc0 vmmc | cust_mt6785_msdc.dtsi:36 | `ldo_vemc` 2900000–3300000（mt6359.dtsi:426） |
| SD msdc1 vmmc/vqmmc | cust_mt6785_msdc.dtsi:73-74（`vmch`/`vmc`） | **MT6359 无 VMCH/VMC 轨**，不能照搬；按板级实际供电路径改用 `ldo_vemc` 或 fixed-regulator |
| UFS vcc | mt6785.dts:2953-2954（`vcc-supply`+`vcc-fixed-regulator`） | `ldo_vemc`，vcc-voltage 只能 2700000/2800000/2900000/3000000/3300000/3400000/3500000（4.14 注释） |
| camera cam0-4 vcamio | cust_mt6785_camera.dtsi:435-439 | `ldo_vcamio` 1700000–1900000（mt6359.dtsi:344） |
| touch vtouch | cust_mt6785_touch_1080x2160.dtsi:34,72（`vtp`） | **MT6359 无 VTP 轨**（4.14 链里该 label 也未定义），需 fixed-regulator 或 `ldo_vrfck` 1500000–1700000 |
| CPU | mt6785.dts:5409 仅空 `vproc_buck {}`，无 `proc1/2-supply` | vendor cpufreq/OPP 按名取 `buck_vproc1`/`buck_vproc2`（400000–1193750，mt6359.dtsi:288/294） |

其余可用轨（4.14 已给范围，5.15 同名）：`ldo_vio18`、`ldo_vsram_others`、`ldo_vaud18`、`ldo_vibr`、`ldo_vsim1`、`ldo_vufs`、`ldo_vm18`、`ldo_vbbck`、`buck_vgpu11`、`buck_vmodem`、`buck_vpu`、`buck_vs1/vs2/vpa`。

## 6. 问题清单 / 风险

1. pwrap 未移植 WACS3/INIT_DONE3、ARB_V2、MONITOR_V2、MPU：单主可用，多主仲裁/错误监控不等价（上板验证项，优先级中）。
2. MT6359 vs MT6359P 的 of_match 名称和 buck_vcore 范围不同（§3.2），DT 节点名必须按实测芯片变体确定。
3. 4.14 begonia DTS 链自身不自洽：`vmch`/`vmc`/`vtp` 标签只在 mt6357/mt6358/mt6360/mt6853 DTSI 定义，`mt6359.dtsi` 没有；且 4.14 dts Makefile 无 begonia/k85v1 目标 ⇒ 这两份 DTS 在 4.14 从未编译过。
   5.15 移植时不能当作已验证基线。
4. `mt6359-sound` cell 仍无 of_compatible（mt6397-core.c:127）；若音频改走 MFD 子节点，按 mt6358 模式补 `.of_compatible = "mediatek,mt6359-sound"` 即可（交音频 owner）。
5. PMIC IRQ 走 `<&pio 193>`；5.15 EINT 用 pio 自己的 GIC 204（pinctrl-mtk-common-v2.c:388），**无 pinctrl↔pwrap 环**；pio irqdomain 未就绪时 PMIC probe 返回 -EPROBE_DEFER，可自愈。
6. 上电时序：pwrap 仅在 bootloader 未置 INIT_DONE2 时才跑 `pwrap_init()`（5.15:2245-2249），与 4.14 init_done 判断一致；LK 已初始化时 Linux 不重配时序，若与内核 regulator 默认值不同步需在 DT 显式给轨电压。
7. RTC：5.15 cell 的 of_compatible 是 `mediatek,mt6358-rtc`（mt6397-core.c:125），4.14 DTS 写的是 `mediatek,mt6359-rtc`（mt6359.dtsi:500）⇒ DT 节点必须改用 mt6358 名字（rtc-mt6397.c:344 有该 compatible），否则 RTC 不 probe。

## 7. 验证记录

```
# Kconfig（全部输出到 /tmp，源码树不留文件）
make ARCH=arm64 O=/tmp/pmic-kcfg2 gki_defconfig
ARCH=arm64 scripts/kconfig/merge_config.sh -m -O /tmp/pmic-kcfg2 /tmp/pmic-kcfg2/.config \
    arch/arm64/configs/begonia_gki_defconfig
make ARCH=arm64 O=/tmp/pmic-kcfg2 olddefconfig
# => .config:335 ARCH_MEDIATEK=y, :3300 MFD_MT6397=y, :3410 REGULATOR_MT6359=y,
#    :5501 MTK_PMIC_WRAP=y, :6082 RESET_CONTROLLER=y, :3250 MFD_CORE=y, :1725 REGMAP=y

# 编译（GKI 配置 + aarch64-linux-gnu-gcc，只编改动的两个目标）
make ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- O=/tmp/pmic-kcfg2 -j8 \
    drivers/soc/mediatek/mtk-pmic-wrap.o drivers/mfd/mt6397-core.o
# => CC drivers/mfd/mt6397-core.o / CC drivers/soc/mediatek/mtk-pmic-wrap.o，exit 0，无告警

# 表比对
python3 /tmp/verify_tables.py
# => 4.14 DTS rails:41; 5.15 mt6359:43, mt6359p:43; mismatches:3 (VSRAM 上限), 其余一致
```
