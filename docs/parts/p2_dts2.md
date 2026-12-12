# P2.15 DTS 全面复核与依赖闭环 — 交付报告

状态：**DTS_V2_OK（静态结构全部通过；运行时硬件行为未验证）**
负责人：dts-audit（task-27）  日期：2026-12-12
写作用域：`sources/gki/common/arch/arm64/boot/dts/mediatek/`、本文件。**未执行任何 build/commit/刷机**。

> 结论边界（务必连同结论一起引用）：`dtc warning=0` 与 DTB byte round-trip 只证明
> **结构合法、序列化稳定、无未解析引用/重叠**，**不证明**寄存器地址、IRQ、clock ID、
> 电压域等硬件参数正确。参数正确性的依据只有两类：① 4.14 原厂手写源文件行号；
> ② 原厂 DTB/DTBO 二进制实测（dtbA=934 节点 = boot image 内 FDT，dtbo0=400 fragments）。
> 两者都没有的写 PENDING，不猜。

## 1. 交付物与规模

| 文件 | 旧（05:16 产物） | 新 |
|---|---|---|
| `mt6785.dtsi` | 517 行（旧文件，字节数未留档） | **20485 B，重写** |
| `mt6359.dtsi` | 不存在 | **11077 B，新增**（41 rail PMIC） |
| `mt6785-begonia.dts` | 旧版被覆盖，未留档 | **2830 B** |
| `mt6785.dts`（参考板） | 未动（901 B） | 未动 |
| `mt6785.dtb` | 7383 B | 9592 B，80 节点 |
| `mt6785-begonia.dtb` | **7403 B，58 节点** | **13667 B，125 节点**（+67） |

节点增量 = 11 个 clock provider + sleep + dsu-pmu + pmic(41 rail + regulators + rtc) + 3 组 eint/pinctrl 状态等。

## 2. 复核与修正表（旧 → 新，附证据）

| # | 项 | 旧状态 | 修正 | 证据 |
|---|---|---|---|---|
| 1 | CPU | 8 核 + cpu-map，freq 沿用 4.14 | 保留（cpu6/7 用 2171032768，未抄错） | 4.14 `mt6785.dtsi` CPU 节点；pairwise 对比表 |
| 2 | GIC | 缺 `#address-cells/#size-cells`；intpol 独立节点 | gic 3 cells/2 cells、3 个 reg 窗口合进 gic；sysirq 独立 `mediatek,sysirq` 0xc53a650（3 cells） | 4.14 `mt6785.dts:356-360`；stock dtbA `gic:358-369`（含 redistributor-regions） |
| 3 | dsu-pmu | 缺 | 新增 `dsu-pmu-0`：`arm,dsu-pmu`，GIC_SPI 18 LEVEL_HIGH，cpus 8 个 phandle | 4.14 `mt6785.dts:274-280`；stock dtbA `dsu-pmu-0:246-251` |
| 4 | timer | 已有（`arm,armv8-timer`，PPI 13/14/11/10） | 不动 | stock dtbA `timer:378-385` 同 |
| 5 | PSCI | `psci` 方法 smc | 不动 | 4.14 `mt6785.dts:263-266` |
| 6 | CPU idle | `cpu-idle-states` 已写但**故意不接线** | 保持（无 TF-A/PSCI 私有态固件证据，不得启用） | 任务硬约束 |
| 7 | memory | 1 GB `0x40000000+0x3e605000` | 不动（LK 运行时改大，见 §5） | 4.14 `mt6785.dts:281-284`；stock dtbA 同 |
| 8 | reserved-memory | 9 块 | 保留 9 块；`soter` size/align 0x400000 → **0xc00000**（stock 实测，0x400000 装不下 SoT 区）；补 PENDING 注释 | stock dtbA `:341-347`；见 §5 |
| 9 | UART0/1 | 无 clocks、无 bus gate（`8250_mtk.c:498` 要求 `bus`，缺则 probe 失败） | `clocks=<&clk26m>,<&infracfg_ao INFRACFG_AO_UART0_CG=21>`（uart1=22），names baud/bus；compatible 收敛为 `mediatek,mt6577-uart` | `8250_mtk.c:483`(baud)/`:498`(bus)/`:663`(match)；4.14 `mt6785.dtsi` uart compatible；stock dtbA serial 节点 |
| 10 | watchdog | `mediatek,mt6785-wdt`（**无此驱动匹配串**） | → `mediatek,mt6589-wdt`（mtk_wdt.c 唯一 MTK 串） | `mtk_wdt.c:417-419`；4.14 toprgu compatible 同 |
| 11 | clock 框架 | 3 个 provider（无 syscon、无 sleep） | 3 个改 `mt6785-*` + `"syscon"`；**新增 11 个 syscon provider**（audio/camsys/imgsys/mfgcfg/mmsys/vdec/venc/apu_conn/apu0/apu1/apu_vcore）+ `sleep@10006000`（dual compatible，disabled，#clock-cells 无）；全部 `#clock-cells=<1>`，不声明 clocks 属性 | clk-mt6785.c:3464-3491 CLK_OF_DECLARE_DRIVER；:3493-3514 `clk_mt6785_init` 找 `mediatek,mt6785-sleep` 否则 :3510 pr_warn；4.14 mt6785.dtsi 各 provider reg | 
| 12 | pinctrl | 8 窗口、无 eint、`#interrupt-cells=1` | 9 窗口 + `eint`（0x1000b000）+ `#interrupt-cells=2` + `gpio-ranges` 210；新增 msdc0 两组 pin state | pinctrl-paris.c 按 `base_names[]` 顺序取 8 个窗口 + byname 取 `eint`；mtk-eint 需要 2 cell；4.14 `mt6785.dtsi:308-348` pio |
| 13 | pwrap | dtsi 内 disabled、无 PMIC 子节点 | 保留 dtsi disabled；板级经 `mt6359.dtsi` 变 okay；**clocks/clocks-names 一字不改**（clk26m/clk26m，spi/wrap；MT6785 无 pwrap gate） | 4.14 `mt6785.dts:623-624`；stock dtbA `pwrap:1460-1480`；lead m00719 纠正 |
| 14 | PMIC | 完全缺失 | `mt6359.dtsi`：`mediatek,mt6359` + `mt6359-regulator` 41 rail（regulators 容器，节点名=of_match）+ `mt6358-rtc`（见 §4 偏离） | proposal_pmic；mt6397-core.c:116-126；mt6359-regulator.c of_match 表；`mfd/mt6397.txt` |
| 15 | MMC0 | 无 pinctrl-names/vmmc/clocks，HS400 | 补 pinctrl default/state_uhs、clocks source=9/hclk=29、vmmc；**HS400 整链删除**（见 §4）；status 保持 disabled | 4.14 `mt6785.dts` msdc0；mtk-sd.c:2560-2600/2660-2680；proposal_mmc |
| 16 | USB/IOMMU | 未写 | **未写**（4.14 无节点、5.15 无 bindings，见 §7 PENDING） | — |
| 17 | firmware interface | 无 | **无 scmi/ffa 节点**（4.14 无证据；PSCI 由 ATF 提供） | 4.14 无对应节点 |

## 3. 三个 FAIL 的闭环

1. **`uart0` 缺 bus clock** → 已补：`clocks=<&clk26m>,<&infracfg_ao 21>`、`clock-names="baud","bus"`。`8250_mtk.c:498` 取不到 bus 直接 `-EINVAL`，是致命项。uart1 同理 id 22。
2. **`pwrap` 缺 PMIC 子节点 → regulator 无 consumer** → 新增 `mt6359.dtsi` 41 rail，begonia 板 include 后 pwrap okay；`mt_pmic_vemc_ldo_reg` 供 `&mmc0`。pwrap 的 clocks 保持 clk26m/clk26m（lead m00719 已确认 MT6785 无 INFRACFG_AO_PWRAP_CG gate）。
3. **`mmc0` status=disabled 且缺 pinctrl-names/vmmc** → 补 `pinctrl-names="default","state_uhs"`、`pinctrl-0/1`、`clocks`、`vmmc-supply=<&mt_pmic_vemc_ldo_reg>`；`status` 按 pmic-chain 要求保持 disabled（A0 阶段不冒险）。

## 4. 三份提案整合结果

| 提案 | 结果 | 说明 |
|---|---|---|
| `proposal_clk.txt` | **全量采纳** | uart0/1 bus gate、mmc0 source/hclk、11 provider + sleep 全按提案；provider 保留 `mt6785-*` 名 + `"syscon"`，均 disabled（可按需启用） |
| `proposal_pmic.txt` | **采纳，1 处偏离** | 41 rail 节点名逐条对 `mt6359-regulator.c` of_match 校验通过；6 条 `MT6359_REG_FIXED` rail（ldo_vaud18/vusb/vcn18/vfe28/vaux18/vbif28）已删掉提案里的 `compatible="regulator-fixed"`（固定轨由驱动 REG_FIXED 宏处理，写 compatible 会二次绑定且违反 schema）。**偏离**：`mt6359_rtc` 删去 `interrupts=<64>`/`base`——`rtc-mt6397.c:278` 的 `platform_get_irq()` 会先 `of_irq_get()`，`<64>` 在 `interrupt-parent=<&pio>` 下解析成 **GPIO64 而不是 PMIC hwirq 64**；真实 RTC IRQ 来自 MFD cell resource（mt6397-core.c:38-42）经 irq domain 映射（mfd-core.c:255-265）。已同步 pmic-chain。 |
| `proposal_mmc.txt` | **采纳（stage A）** | pinctrl default（drive-strength=4，pinmux 167-178 func1）/state_uhs（无 bias）、clocks、vmmc；**HS400 链不启用**（4.14 无 hs400-ds-delay 证据，4.19 值 0x12814 未在本树/stock 证实） |

## 5. reserved-memory 边界检查（脚本实测）

memory = `0x40000000 + 0x3e605000`（end `0x7e605000`，静态 1 GB）：

- 可分配 8 块，合计 `0x2b1d000` = **43.1 MiB**（max 占 35% RAM，可 alloc）。
- **`zmc-default`（0x2d000000 = 720 MiB）装不下**：需要 [0x40000000,0x6d000000)，DRAM end 0x7e605000 但该块自身越界。
- **`reserve-memory-ssmr`（0x1000，window 0xc0000000）装不下**：0xc0000000 > 0x7e605000。
- 二者失败会被 `memblock` 打印 "reserved memory: failed to reserve"，**无害但属噪声**；真机 LK 会重写 `/memory`（运行态 FDT 实测 `0x40000000,0x180000000`，6 GB），届时两块均可满足。故保留节点（供 LK 覆盖）并在此登记。

## 6. 校验方法与结果

- 编译：`cpp -nostdinc -I include -I arch/arm64/boot/dts -undef -D__DTS__ -x assembler-with-cpp` → `dtc -I dts -O dtb`（dtc 1.7.0，**全部默认 check 开启**）：`mt6785.dtb` 9592 B、`mt6785-begonia.dtb` 13667 B，**warning=0，rc=0**。
  - 注：`-Wlevel=2` 在 dtc 1.7.0 **不是合法选项**（`FATAL ERROR: Unrecognized check name "level=2"`），任务文本里的写法不成立，已用默认全检查替代。
- Round-trip：`dtc -I dtb -O dts` → `dtc -I dts -O dtb` 两个 DTB **byte-identical**。反编译出的 dts 重编译会出现 8 条 `clocks_property: cell N is not a phandle reference`（pwrap/uart0/uart1/mmc0）——这是 dtc 反编译把 `&clk26m` 写成裸数字 0x13 导致的**反编译伪影**，源文件编译无此警告。
- 自写 `check_dtb.py`（fdtlib 解析新 DTB + stock dtbA.bin 对账）：125 节点全部通过——gic/sysirq/pio interrupts cells、11 个 interrupts 节点父 cells 一致、clock ID 21/22/29/9 均 < NR_CLK(154)/INFRACFG_AO_NR_CLK(111)、uart0 clocks 长度 3（clk26m #clock-cells=0）、pmic interrupts `<193,4>`、41 rail 名字全部命中驱动 of_match 且无 compatible、rtc 无 interrupts、reserved-memory 边界如上；stock 锚点（pwrap IRQ 212、GIC 窗口、soter 0xc00000、pio IRQ 204）全部对上。
- `dtbs_check`：**未运行→matched no schema**。原因双份：环境无 `dtschema` python 包；且本树中 `mediatek,mt6785-pinctrl/pwrap/mt6359-regulator/mt6785-mmc/topckgen/infracfg_ao/apmixed/sleep` 的 binding 文件数为 **0**；`mediatek,mt6359`/`mt6358-rtc` 仅出现在 `Documentation/devicetree/bindings/mfd/mt6397.txt`（自由文本，非 schema）。因此该结论是"无法用 schema 验证"，不是"schema 验证通过"。

## 7. 仍缺 / PENDING（不猜，交下游）

- **mcucfg**：5.15 `mediatek,mcucfg` 绑定要求 `reg`，4.14/stock 均无该节点，唯一可用基址来自 mt8183 `0x10200000`（**PENDING：MT6785 基址数据缺失**，未写）。
- **scpsys / mali / hdmi / dpe / emi**：4.14 手写 dtsi 未给控制地址，5.15 需 per-SoC compatible + regs，**PENDING**，节点未写。
- **cpu-idle-states**：已定义但未接线（任务硬约束：无 TF-A/PSCI 私有态固件证据）。
- **USB/IOMMU**：4.14 dts 无节点、5.15 `mediatek,mtu3`/`mtk-iommu` 绑定要求多路 clocks/power-domains，本树无 power-domain provider → **不写**（写了也 probe 不了，属幻想节点）。
- **PMIC 运行时**：41 rail 只是 DT 就绪；`CONFIG_MT6397_RTC`（rtc 驱动）未开、regulator/rtc probe 未经实机验证 → 需后续 config + boot 验证，不归 DTS。
- **HS400/DS**：4.14 无 hs400-ds-delay，4.19 值 0x12814 未证实；`mmc-hs200-1_8v` 保留但 1.8V 切换依赖 vqmmc（未建模）→ 保留 stage A。
- **MT6359P/MT6360**：外挂 PMIC/charger，4.14 在 board 层，未建模（超出 P2.15）。
- **eint 映射**：eint 窗口已给，但 PMIC 的 `<193>` 中断需 pinctrl/eint probe 后由 `irq_create_mapping` 生效；未实机验证。

## 8. 证据路径

- 树内文件：`sources/gki/common/arch/arm64/boot/dts/mediatek/{mt6785.dtsi,mt6359.dtsi,mt6785-begonia.dts,mt6785.dts}`
- 产物：`/tmp/mt6785.dtb`（9592 B）、`/tmp/mt6785-begonia.dtb`（13667 B）、`/tmp/mt6785-begonia.rt.dtb`（roundtrip 证明）
- 检查脚本：`D:\Project\REDMI\__wsl\dtsaudit\{fdtlib.py,check_dtb.py,check_rails.py,mk_mt6359.py,fix_dtsi.py,apply_build.sh,oldtree.sh}`
- stock 基准：`D:\Project\REDMI\__wsl\dtsaudit\extract\dtbA.bin` / `dtbA.dts`（boot image FDT）、`dtbo0.dtb`（400 fragments）；`__boot_stock.img`/`__dtbo_stock.img` 原件未改。
- 提案原文：`docs/_parts/proposal_{clk,pmic,mmc}.txt`
