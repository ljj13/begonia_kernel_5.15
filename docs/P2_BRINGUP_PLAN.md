# P2 Bring-up 计划 — begonia（MT6785）5.15 离线预研版

> 状态：**PARTIAL（离线设计完成，未进入真机）**　最后更新：2026-11-12
> 依据：`docs/_parts/p2_bringup_boot_stage.md`（366 行，S0–S6 七张阶段表）、`docs/BOOT_CHAIN_ANALYSIS.md`、`docs/P0_BOOT_PACKAGING_PLAN.md`、`docs/MT6785_DRIVER_PORTING_MATRIX.md` v2.1、`docs/_parts/porting_gap_419_515.md`。
> **边界（本轮硬约束）**：不执行 `fastboot flash`/`fastboot boot`，不改 boot/vbmeta/dtbo/super，不动手机上的 KernelSU/SELinux/系统文件。本文只产出"到真机前必须做完什么"的判定，不产出可刷机包。

## 0. 一句话结论

**MT6785 的 5.15 bring-up 在 3 周内现实可达的边界是 S4（rootfs 可见、可读分区），不是 S5/S6（Android 用户空间启动）。** 理由不是"驱动难"，而是**观测能力**：现役设备的可观测起点是 0.21 s，而 S1–S3 全部发生在 0.21 s 之前。

## 1. 三个把计划推翻重排的实测事实

| # | 事实 | 证据 | 对计划的影响 |
|---|---|---|---|
| 1 | 现役内核的 console **只有 `ttyS0`**，没有 `tty0`；`/sys/class/leds` 为空；`console-ramoops` 首行时间戳 **0.214302**，且该行不含 `sysirq`/`gic`/`clk`/`msdc` | `logs/bootchain/stage/`（36 份只读取证） | **UART 必须从第 6 阶段前移到 S1**。没有 earlycon 的 S1–S3 是盲飞，失败后连"死在哪"都不知道 |
| 2 | ramdisk 由 **LK 从 boot 分区载入**，不依赖内核 eMMC；但 first-stage 要挂 `/vendor` 必须用内核 `mtk-sd` | 同上 + P0.5 | "把驱动塞进 ramdisk 就能绕过存储"是错的：S5 的硬前提仍是 S4 的 eMMC 可用 |
| 3 | 5.15 自带 `mt6779.dtsi`（288 行：GIC 4-cell、`sysirq@c53a650`、pwrap、uart0）与 `mt6779-evb.dts` | `sources/gki/common/arch/arm64/boot/dts/mediatek/` | **S1–S4 的最佳基线不是从零写，而是从 mt6779 改名**（见 §5） |

## 2. 阶段划分（摘要；逐阶段"进入条件/最小驱动集/可观测证据/失败现象/回退点"见 part 文档）

| 阶段 | 目标 | 最小驱动集 | 通过判据（可观测） |
|---|---|---|---|
| **S0** | 代码基线可编译 | 无（纯 GKI 5.15.216 已产出） | `artifacts/dist/Image` 存在且为 ARM64 |
| **S1** | 串口出字 | `8250` + `earlycon` + mt6779 uart0 改名 | 出现 `Booting Linux` / earlycon 输出 |
| **S2** | 中断可用 | `irq-mtk-sysirq`（上游已有） + GICv3 | `/proc/interrupts` 出现 `MT_SYSIRQ` |
| **S3** | 时钟/pinctrl/PMIC/regulator 起来 | `clk-mt6779` 派生的 mt6785、`pinctrl-mt6779` 派生、`mt6359`（mfd `mt6358-core` 兼容） | 串口能打印 clock/pinctrl 初始化完成、regulator 名可读；**触控/指纹/相机共享的 regulator 名必须在此定型**（`vtouch` 等） |
| **S4** | 存储可见 | `mtk-sd`（eMMC） | `/proc/partitions` 有 `sdc`，且 `sdc34` 首 8 字节 = `ANDROID!` |
| **S5** | Android 用户空间 | S4 + first-stage `/vendor` 挂载 + AVB 现状（flags=3） | init 起来、`/vendor` 可读；**不承诺亮屏** |
| **S6** | 系统服务 | — | 本轮不设计 |
| S7/S8/S9 | 显示（DRM+Composer HAL）/ 触控指纹 / 相机 | — | 显示推 S7：内核启动不依赖它 |

## 3. 依赖图（硬链 / 软链）

```
S0 编译产物
 └─硬→ S1 UART ──硬→ S2 GIC/sysirq ──硬→ S3 clk/pinctrl/PMIC/regulator
                                        ├─硬→ S4 eMMC(mtk-sd) ──硬→ S5 /vendor 挂载 ──硬→ S6 user space
                                        └─软→ S7 显示（可在 S3 之后任意时点并行验证，不阻塞 S4/S5）
S5 另需：boot.img 重打包成 v2 + Image.gz(+dtb) + gzip ramdisk（见 P0.6；标准 GKI 交付物不可加载）
S7 另需：Composer HAL 与 DRM 桥接（4.14 是 fbdev，5.15 只有 DRM ⇒ 不是"驱动移植"而是"栈重写"）
```

循环依赖检查：S3 的 regulator 需要 pinctrl 的 I2C/SPI 引脚（同阶段内闭合）；S4 的 eMMC 需要 S3 的 MSDC 时钟与 regulator（跨阶段单向依赖）⇒ **无环**。

## 4. 三周门槛（判据写死，避免"看起来能跑"）

1. `/proc/consoles` 中出现 `ttyS0`；
2. `/proc/interrupts` 中出现 `MT_SYSIRQ`；
3. `/proc/partitions` 中出现 `sdc`，且 `sdc34` 前 8 字节等于 `ANDROID!`。

三条全绿才算 S4 完成；任何一条没绿，**不得**进入 S5，也不得用"能进 fastboot/bootloader"替代。

## 5. 从 mt6779 改名的 compatible 映射（S1–S4 直接受益）

| 4.14/MT6785 写法 | 5.15 可用写法 | 依据 |
|---|---|---|
| `mediatek,mt6785-pwrap` | `mediatek,mt6779-pwrap` | 5.15 无 `mt6785` 条目（全树 grep 0） |
| `mediatek,msdc` | `mediatek,mt6779-mmc` | `mtk-sd.c` 的 of_match 表 |
| `mediatek,mt6359-pmic`（mfd） | `mediatek,mt6359` | 由 `mfd/mt6358-core.c` 兼管 |
| `mediatek,mt6785-mtu3` | 保留 `mt6785-mtu3` + 加 `mtu3` fallback | `mtu3` 通用 compatible |
| `mediatek,mt6785-phy` | `generic-tphy-v2` | 同上 |

> 改名只是让驱动"匹配得上"，**不等于**时序/电压正确；每一项都要在 S3 用实测（regulator 读数、clock 频率）确认。

## 6. 风险（与 `docs/P0_RISK_REGISTER.md` 编号对应）

| 风险 | 说明 | 缓解 |
|---|---|---|
| R21/R23 | 无 vendor_boot/vendor_dlkm/init_boot ⇒ 早启动驱动必须内建，boot 分区 64 MiB | P0.6 已算容量（余量 45,647,872 B，gzip 40.7%） |
| R24（新增） | GKI `SERIAL_8250_RUNTIME_UARTS=0`，串口可能要改配置或走 earlycon | S1 阶段用 earlycon + `console=ttyS0` 双路验证 |
| R25（新增） | GKI 内建 cmdline 末尾 `console=ttynull`（`CMDLINE_EXTEND=y`）可能抢 `/dev/console` | S1 实测 `/proc/consoles` 顺序，必要时在 DT `chosen/bootargs` 末尾补 `console=ttyS0` |
| R19 | 显示栈必须重写（4.14 fbdev → 5.15 仅 DRM） | 推 S7，S5 不承诺亮屏 |
| R20 | 存储栈必须改造（4.14 `ComboA/msdc.o`） | S4 用 5.15 `mtk-sd` + mt6779 改名 + EMMC 时钟表实测 |
| R11 | "缺符号就往核心加" ⇒ 工期系统性低估 | 任何 KMI 追加都要在文档记 ABI 后果 |

## 7. 与 GKI 合规的关系（不可含混）

- 本计划的 S1–S5 产物**不是标准 GKI**：`ARCH_MEDIATEK` 需打开、`CFI_CLANG/LTO_CLANG_FULL/MODULE_SIG/MODVERSIONS` 与 4.14 全未开、1,027 个 bool 必须内建（见 `E1_GKI_CONFIG_DIFF.md`）、523 个厂商符号需新增补丁。
- 命名纪律（`GKI_KMI_FEASIBILITY.md` §6，L0–L3）：改过核心的内核**只能**称 "GKI-derived"/"准 GKI"，报告与脚本输出都不得写 "GKI"。

## 8. 下一步（P1 构建完成后立即执行）

1. S0 已达成（本机 5.15.216 ARM64 产物），把 `artifacts/dist` 的 Image/vmlinux/System.map/.config 与 SHA-256 固化；
2. 用 P0.6 的 mkbootimg v2 流水线做**离线**打包（不刷机），验证容量与 dtbo `__symbols__` 门禁（50 个符号）；
3. 以 `mt6779-evb.dts` 为骨架起草 `begonia-s1.dts`（只保留 S1–S4 所需节点），用 5.15 的 `make dtbs` 验证可编译；
4. 上述 3 步全部离线完成前，不产生任何"可刷机"交付物。
