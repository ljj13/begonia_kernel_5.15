# P2.4 MT6785 SoC + Begonia 板级设备树（GKI 5.15）

> **DTB 编译成功 ≠ 设备树运行正确。** 截至本文，两个 DTB 只通过了 dtc 静态校验、phandle 闭环、MMIO 窗口重叠与 reserved-memory alloc-range 自检；**从未在真实 begonia 硬件上启动过**，任何运行时语义（GIC/PSCI/pinctrl/EINT/timer/uart/msdc 的 probe 与寄存器行为）均未经板上验证。

## 0 产物与构建命令（WSL，系统 dtc 1.7.0，**没有在源码树里跑 make**）

| 文件（`sources/gki/common/arch/arm64/boot/dts/mediatek/`） | 字节 | 说明 |
|---|---|---|
| `mt6785.dtsi` | 15,554 | SoC 全部节点，唯一事实来源，每行硬件参数都带 4.14 行号 |
| `mt6785.dts` | 901 | MT6785 参考板 ⇒ Kleaf `mediatek/mt6785.dtb` |
| `mt6785-begonia.dts` | 1,934 | begonia 板级 ⇒ Kleaf `mediatek/mt6785-begonia.dtb` |
| `Makefile` | +1 行 | `dtb-$(CONFIG_ARCH_MEDIATEK) += mt6785.dtb mt6785-begonia.dtb` |

```sh
K=<内核树>/sources/gki/common; DT=$K/arch/arm64/boot/dts/mediatek; cd $DT
cpp -nostdinc -I. -I $K/include -undef -D__DTS__ -x assembler-with-cpp \
    mt6785-begonia.dts -o /tmp/mt6785-begonia.pp
dtc -I dts -O dtb -o /tmp/mt6785-begonia.dtb /tmp/mt6785-begonia.pp
dtc -I dtb -O dts /tmp/mt6785-begonia.dtb > /tmp/mt6785-begonia.re.dts
```
脚本（可复跑）：`D:\Project\REDMI\__wsl\dt\dt_build.sh`、`final.sh`、`verify.py`。

## 1 节点清单与 4.14 证据（`mt6785.dts:<行>`，文件见 §0 说明）

| 节点 | compatible | reg / IRQ | 4.14 证据 |
|---|---|---|---|
| `psci` | `arm,psci-1.0` | method=smc | :263-266 |
| `cpus` ×8 | `arm,cortex-a55`×6 / `arm,cortex-a75`×2 | reg 0x000…0x700 | :46-230, :52, :112 |
| `cpu-map` | – | cluster0 六核 / cluster1 双核 | :131-165 |
| `idle-states` ×7 | `arm,idle-state` | psci-suspend-param 0x1…0x01010005 | :167-229（**未接线**） |
| `pmu` | `arm,armv8-pmuv3` | GIC_PPI 7 | :268-272 |
| `oscillator-26m` | `fixed-clock` 26 MHz | – | :427-431 |
| `oscillator-32k` | `fixed-clock` 32 kHz | – | :433-437 |
| `timer` | `arm,armv8-timer` | PPI 13/14/11/10，13 MHz | :776-784 |
| `intpol-controller@c53a650` | `mediatek,mt6577-sysirq` | 0xc53a650+0x50 | :417-423 |
| `interrupt-controller@c000000` | `arm,gic-v3` | GICD 0xc000000+0x40000, GICR 0xc040000+0x200000, PPI 9 | :403-415 |
| `syscon@10000000` | `mediatek,mt6785-topckgen`,`syscon` | 0x10000000+0x1000 | :445-449 |
| `syscon@10001000` | `mediatek,mt6785-infracfg_ao`,`syscon` | 0x10001000+0x1000 | :451-455 |
| `syscon@1000c000` | `mediatek,mt6785-apmixed`,`syscon` | 0x1000c000+0x1000 | :607-611 |
| `pinctrl@10005000` | `mediatek,mt6785-pinctrl` | 9 段：gpio 0x10005000、iocfg_rm 0x11c20000、br 0x11d10000、bl 0x11e20000、lb 0x11e70000、rt 0x11ea0000、lt 0x11f20000、tl 0x11f30000、eint 0x1000b000（各 0x1000）；GIC_SPI 204 | :535-538, :495-528, :601-605, :550, :554, :556 |
| `watchdog@10007000` | `mediatek,mt6785-wdt`,`mediatek,mt6589-wdt` | 0x10007000+0x1000，GIC_SPI 72 | :576-580 |
| `pwrap@1000d000`（disabled） | `mediatek,mt6785-pwrap`,`mediatek,mt6779-pwrap` | 0x1000d000+0x1000，GIC_SPI 212 | :618-632 |
| `serial@11002000` | `mediatek,mt6785-uart`,`mediatek,mt6577-uart` | 0x11002000+0x1000，GIC_SPI 115 | :2091-2100 |
| `serial@11003000` | 同上 | 0x11003000+0x1000，GIC_SPI 116 | :2102-2111 |
| `mmc@11230000`（disabled） | `mediatek,mt6785-mmc` | 0x11230000+0x1000 + 0x11f50000+0x1000，GIC_SPI 101 | :2901-2905, :2918-2921, `cust_mt6785_msdc.dtsi`:15-42 |
| `memory@40000000` | – | 0x40000000+0x3e605000 | :281-284 |
| `reserved-memory` ×9 | 见 §3 | 全部动态分配 | :301-388 |
| `chosen` / `aliases` | 板级 | bootargs（192 B）+ `serial0` | :37-44 |

## 2 与 4.14 的差异及理由（**5.15 语义**）

1. **`pio` 写 9 段 `reg` + `reg-names`**（4.14 用 `reg_bases` phandle + 独立 `eint` 节点）。依据：`pinctrl-paris.c:919-928` 按 `base_names[]` 逐名 `devm_platform_ioremap_resource_byname`，`pinctrl-mtk-common-v2.c:382` 再硬编码按名 `"eint"` 取第 9 段；`pinctrl-paris.c:913` 在 `nbase_names==0` 时返回 `-EINVAL`。前 8 个名字与 `mt6785_pinctrl_register_base_names[]` 逐字一致。
2. **`pio` `#interrupt-cells` 4→2**（4.14 :555 是 4）：5.15 `mtk-eint` 域是 2 cell。
3. **`gic` 保持 3 cell**（4.14 :405 `#interrupt-cells = <3>`）。任务书假设的 4 cell 与源码不符；4 cell 需加 `ppi-partitions` 并把**每个** interrupt tuple 补第 4 个 cell，属无收益改写。5.15 `irq-gic-v3` 只要求 `param_count >= 3`。
4. **删掉 GIC 第三段 reg（0xc53a650）**：4.14 把同一地址描述了两遍（:413 的 GIC 第三段 + :417-423 的 `sysirq`），5.15 无 int-pol 消费者，改由 `sysirq` 节点独占（`irq-mtk-sysirq.c:235` 唯一 `IRQCHIP_DECLARE`）。
5. **`compatible` 大小写**：4.14 根节点是 `mediatek,MT6785`，Linux 匹配区分大小写 ⇒ 用 `mediatek,mt6785`。板级另加 `xiaomi,begonia`（4.14 的 `begonia.dts` 只设了 `model = "BEGONIA"`，该串不匹配任何驱动）。
6. **`msdc0` 由 4.14 的 0x11230000+**0x10000** 改成两段 0x1000**：4.14 的 0x10000 会覆盖到 `msdc1@11240000`；5.15 `mtk-sd` 需要第二段 `msdc0_top@11f50000`，与 `mt8183.dtsi:1011-1021` 写法一致。`mmc-ddr/hs200/hs400-1_8v`、`no-sd`、`no-sdio`、`non-removable`、`bus-width=8`、`max-frequency=200 MHz` 全部来自 `cust_mt6785_msdc.dtsi:15-42`。
7. **`uart0/1` 的 bus clock 是显式 shim**：`clocks = <&clk26m>, <&clk26m>`，注释标 `PENDING clk provider`；第一个时钟确实是 clk26m（:2098），第二个最终要换成 `<&infracfg_ao CLK_INFRA_AO_UART0_CG>`。目的是让 8250 驱动能 probe、bring-up 有 console，**不是**硬件事实。
8. 4.14 的 `gpio@10005000` / `pio` / `eint` 三个节点在 5.15 合并为一个 `pio` 节点（`gpio` 为第 1 段、`eint` 为第 9 段）。

## 3 reserved-memory（9 块，全部 `size`+`alignment`+`alloc-ranges` 动态分配，**无一块用固定 reg**）

| # | 节点 | compatible | size | align | alloc-ranges | 自检 |
|---|---|---|---|---|---|---|
| 1 | `reserve-memory-ssmr` | `mediatek,reserve-memory-ssmr` | 0x1000 | – | 0xc0000000+0x400000000 | **必失败**（窗口在 /memory 之外） |
| 2 | `zmc-default` | `mediatek,zone_movable_cma` | 0x2d000000 | 0x1000000 | 0xc0000000+0x400000000 | **必失败**（同上；720 MiB 不会真的被占走） |
| 3 | `reserve-memory-sspm_share` | `mediatek,reserve-memory-sspm_share` | 0x510000 | 0x10000 | 0x40000000+0x60000000 | 裁剪后 0x3e605000 ≥ size，OK |
| 4 | `reserve-memory-scp_share` | `mediatek,reserve-memory-scp_share` | 0x300000 | 0x1000000 | 0x40000000+0x50000000 | 裁剪 OK |
| 5 | `ion-carveout-heap` | `mediatek,ion-carveout-heap` | 0xc000 | 0x1000 | 0x40000000+0x80000000 | 裁剪 OK |
| 6 | `consys-reserve-memory` | `mediatek,consys-reserve-memory` | 0x400000 | 0x1000000 | 0x40000000+0x80000000 | 裁剪 OK |
| 7 | `wifi-reserve-memory` | `shared-dma-pool` | 0x300000 | 0x1000000 | 0x40000000+0x80000000 | 裁剪 OK |
| 8 | `reserve-memory-adsp_share` | `mediatek,reserve-memory-adsp_share` | 0x1000000 | 0x1000 | 0x40000000+0x40000000 | 裁剪 OK |
| 9 | `soter-shared-mem` | `microtrust,shared_mem` | 0x200000 | 0x200000 | 0x40000000+0x50000000 | 裁剪 OK（4.14 整块在 `#ifdef CONFIG_MICROTRUST_TEE_SUPPORT` 内） |

累计 size `0x2f11d000`（753 MiB，含永不成功的 zmc）；**实际会从 RAM 切走的只有 0x211c000 ≈ 33.1 MiB**，而消费它们的 vendor 驱动（sspm/scp/consys/adsp/ion/TEE）一个都没移植 ⇒ 目前是纯浪费，但为了与 4.14 的 `&reserved_memory` 保持一致而保留（`xiaomi-mt6785-common.dtsi:20-21` 的 overlay 对 `&reserved_memory` 是**空覆盖**，即 begonia 用的就是这 9 块）。默认值取 4.14 的 `#else` 分支（未开 `CONFIG_MTK_GMO_RAM_OPTIMIZE`/`MET_MEM_ALLOC`/`SEC_VIDEO_PATH` 等 vendor 配置）。

## 4 未移植节点 / PENDING 与恢复条件

| 项 | 原因 | 恢复条件 |
|---|---|---|
| `uart0` bus clock、`msdc0` 的 `clocks`/`clock-names` | `include/dt-bindings/clock/mt6785-clk.h` 与 `clk-mt6785.c` 尚不存在（clk-port 负责），不编造 clock ID | clk-port 交付后：uart 换成 `<&infracfg_ao …UART0_CG>`，msdc 换成 `source`/`hclk`/`source_cg` |
| `msdc0` `status` | 缺 `clocks`（`mtk-sd.c:2535,2539` 的 `source`/`hclk` 是必选）+ 缺 `pinctrl-0`（4.14 的 msdc0 pin 组只有 drive-strength、无 pinmux，5.15 paris 需要显式 `pins` 列表） | clk provider + 用 `mt6785-pinfunc.h` 重写 eMMC pin 组 |
| `cpu-idle-states` 接线 | MTK 私有 `psci-suspend-param`（0x0101000x）需要匹配的 TF-A/PSCI；误开会在深睡态 hang | PSCI 报回同样状态（`PSCI_FEATURES`/`SYSTEM_SUSPEND` 验证）后再引用 |
| `pwrap` + 全部 PMIC/regulator | `mt6397-core.c` 无 mt6359 的 `of_compatible`，且 `mt6359_devs[0]` 无 compatible ⇒ regulator 永远拿不到 of_node（`mfd-core.c:197`/`of_regulator.c:469`） | 改 `mt6397-core.c`（**不在本任务写作用域**）；在此之前 pwrap 保持 `disabled` |
| i2c/spi/display/touch/camera/charger/USB/consys/modem | 依赖 PMIC 供电与未移植驱动；4.14 里也都是 overlay 或 `#include` 片段 | 对应驱动移植完成后逐个加，地址与中断从 `mt6785.dts` 抄 |
| `pericfg@10003000`、`apxgpt@10008000`、`cpu_dbgapb`、`dfd`、`devapc` 等 | 5.15 无消费者（`mediatek,pericfg`/`mediatek,apxgpt` 无驱动），加了只是噪声 | 需要 reset/syscon 消费者时再补 |

## 5 校验结果（全部本轮实跑）

- **dtc**：`mt6785.dtb` 7,383 B、`mt6785-begonia.dtb` 7,403 B；**0 error / 0 warning**（空 warning 清单）；两个 DTB `dtb→dts→dtb` **字节完全一致**。
- **没有跑 `dtbs_check`**：`Documentation/devicetree/bindings/` 下**不存在** mt6785/mt6779 的 SoC、serial、mmc、pinctrl schema（`grep -rl mt6785 bindings/` 零命中；mt6779 只出现在 `iommu/mediatek,iommu.yaml` 与 `arm/mediatek/*.txt` 的 syscon 列表里），跑 `dtbs_check` 只会对这些节点报「matched no schema」，不能替代上面三项自检。等上游有 schema 后再补。
- **phandle 闭环**：`&label` 引用 vs `label:` 定义，30 个定义 / 13 个引用 / **0 未解析**；17 个「定义了但没人引用」的 label（`apmixed`、`clk32k`、`idle*`、`mmc0`、`pwrap`、`topckgen`、`toprgu`、`uart1`、`wifi_mem` 等）属正常，dtc 不告警。
- **MMIO**：从编译后的 DTB 反解 22 个 `reg` 窗口，两两重叠 **0 处**（含 pinctrl 的 9 段与 msdc 的两段）。
- **DT ↔ 驱动 compatible 匹配**（grep `drivers/**` + `arch/arm64/kernel/perf_event.c:1270`）：

| compatible | 5.15 落地 | 结论 |
|---|---|---|
| `arm,gic-v3` / `arm,armv8-timer` / `arm,psci-1.0` / `arm,armv8-pmuv3` / `fixed-clock` | `irq-gic-v3.c` / `arm_arch_timer.c` / `psci.c` / `perf_event.c:1270` / `clk-fixed-rate.c` | OK |
| `mediatek,mt6577-sysirq` | `irq-mtk-sysirq.c:235` | OK |
| `mediatek,mt6785-pinctrl` | `pinctrl-mt6785.c:823`（pinctrl-port 新增） | OK |
| `mediatek,mt6785-mmc` | `mtk-sd.c:613`（本轮发现队友已加 `mt6785_compat`） | OK，但仍缺 clocks |
| `mediatek,mt6577-uart` | `8250_mtk.c:664` | 仅 generic 串匹配 |
| `mediatek,mt6589-wdt` | `mtk_wdt.c:419`（无 `.data`，不注册 reset-controller） | 可用 |
| `mediatek,mt6779-pwrap` | `mtk-pmic-wrap.c:2080` | 节点 disabled，布局未验证 |
| `mediatek,mt6785-topckgen` / `infracfg_ao` / `apmixed` | 无（仅 `syscon` 兜底） | 等 clk-port |
| 9 个 `reserved-memory` compatible + `microtrust,shared_mem` | 无消费者 | 仅占位，不 probe |

- 一个反直觉的正面结论：`zmc-default` 与 `reserve-memory-ssmr` 的 alloc 窗口在 0xc0000000 之外，**必然分配失败**，所以 bring-up 阶段不会凭空少 720 MiB 内存。

## 6 已知风险

1. `/memory` 是 4.14 的 0x3e605000（约 997 MiB）。真机上 LK 会用真实 DRAM 布局覆写 `memory` 与 `chosen`（`docs/BOOT_CHAIN_ANALYSIS.md:503`），因此 §3 里「必失败」的两块在真机上**可能成功**，届时会真的切走 720 MiB —— 若启动后内存异常，先查这里。
2. `gic` 3-cell 与 `sysirq` 的协作只在代码层面对齐，未上板；`irq-mtk-sysirq` 依赖 `interrupt-parent = <&gic>` + 根节点 `interrupt-parent = <&sysirq>` 两级域，写错会静默丢中断。
3. `mediatek,mt6589-wdt` 的寄存器偏移取自通用 MTK TOPRGU，MT6785 未逐个核对；开机后先确认 `dmesg | grep -i wdt` 与 `reboot` 行为。
4. uart 的 `clk26m` shim 只保证 probe，921600 波特率是否正确取决于 UART CG 是否已被 LK 打开。
