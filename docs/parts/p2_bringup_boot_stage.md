# P2 Bring-up 启动阶段依赖图（E3）

> 文件：`docs/_parts/p2_bringup_boot_stage.md`（由 Lead 并入 `docs/P2_BRINGUP_PLAN.md`，本文件不修改该计划）
> 作者：teammate `bootchain`｜生成日期：2026-11-12｜任务：task-11（E3）
> 性质：**静态分析 + 现有设备只读观测**。本轮不刷机、不写分区、不产生任何可刷机包。
> 证据等级：**[V]** 实测字节/源码直读 · **[D]** 官方文档明文 · **[I]** 由 [V]+[D] 推断 · **[S]** 推测（未验证）

覆盖范围：P2 顺序中的**前 6 个阶段**（基础 SoC → 时钟/中断/内存 → pinctrl/regulator/PMIC → 存储 → 启动必需设备树 → USB/串口），另加一个前置的**阶段 0：镜像与启动契约**——它不是驱动阶段，而是其余所有阶段能否被观测的前提。

---

## 0. 摘要（TL;DR）

| # | 结论 | 依据 |
|---|---|---|
| 0.1 | **顺序需修正：UART 必须从第 6 阶段前移到第 1 阶段。** 现役设备唯一的启动期日志通道是 `ttyS0`（`/proc/consoles` 无 `tty0`、`/sys/class/leds` 为空、`/sys/class/backlight` 不存在），而 pstore 只能回溯到 0.21 s 之后；不先把 UART 打通，S1–S3 全程"盲飞"。 | §1.3、§1.4 |
| 0.2 | **"eMMC→ramdisk→init→/vendor" 的硬链存在一个被普遍误解的环节**：ramdisk 由 **LK 从 boot 分区读入内存**，不依赖内核 eMMC 驱动；真正依赖内核 eMMC 的是 `first_stage_mount` 挂 `/system`、`/vendor`。因此"把 .ko 放进 ramdisk"这条路的前提不是"ramdisk 能读"，而是"**内核 eMMC 在 first-stage 阶段就活着**"。 | §3.2 |
| 0.3 | **循环依赖必须在 S0 闭合**：ramdisk 布局 / DTB overlay 合并 / AVB 三者都"改错就起不来、起不来就无法验证"，只能用离线复刻（P0.6 已做到 19/19 字段 + header id 复现 + 50 符号对账）把它们从"实验"降级为"运算"。 | §3.3 |
| 0.4 | **显示可以推迟到 S7 之后而不阻塞内核启动**，但**不能**等同"Android 用户空间能起来"：`mtkfb` 是 vendor fbdev、DRM 在 5.15 是死代码，SurfaceFlinger 需要 Composer HAL，二者是两件事。 | §4.1 |
| 0.5 | **触控 S7 / 指纹 S8 / 相机 S9** 最晚可在这些阶段落地而不影响"能开机进桌面"；但它们共享的 regulator/pinctrl 名字必须在 S3 就定下来。 | §4.2 |
| 0.6 | **3 周只做 S0–S4**，不碰 S5。理由：S1–S4 的依赖面是 5 个驱动 + 1 个 Kconfig 总开关；S5 一旦开始同时牵动 DTS 迁移、ramdisk 模块布局、erofs/dm-verity/retrofit-super 三块，每块都能吃掉一周。 | §6 |

---

## 1. 证据基线与三个观测局限

### 1.1 现役设备（begonia / MT6785 / 4.14.356 SuzaKu）实测基线

采集方式：`adb shell` 只读命令，serial `pnq47xf6899t4huc`，设备 2026-11-11 22:03 启动后采集。原始输出在 `logs/bootchain/stage/dev/`。

| 观测点 | 实测值 | 证明了什么 |
|---|---|---|
| `/proc/consoles` | `ttyS0 -W- (EC p a) 4:64`、`pstore-1 -W- (E p a)`；**无 `tty0`** | UART 是唯一活动 console；VT/fbcon 未启用 [V] |
| `/proc/interrupts` | `2: … MT_SYSIRQ 224 Level mtk-clkevt`、`4: … GICv3 30 Level arch_timer`、`7: … MT_SYSIRQ 340 Level CIRQ`；cache_parity 也挂在 `MT_SYSIRQ 22–29` | GICv3 + MTK sysirq 级联均在线，且**绝大多数外设中断经 sysirq 转发** [V] |
| `/proc/filesystems` | `erofs`、`f2fs`（非 nodev） | 只读根与用户分区格式 [V] |
| `/proc/mounts` | `/`=dm-0 erofs ro；`/vendor`=dm-1、`/product`=dm-2、`/odm`=dm-3、`/system_ext`=dm-4；`/metadata`=sdc9 ext4；`/data`=sdc46 f2fs | 5 个 erofs 逻辑分区由 first-stage 挂载成功 [V] |
| `/proc/partitions` | `sda 4096`、`sdb 4096`、`sdc 124,960,768`（KB）…共 140 行（含 dm-0…dm-42、loop41） | eMMC 以 **SCSI `sd*`** 暴露（major 8），不是 `mmcblk*`（major 179）[V] |
| `/dev/block` | `mmcblk0boot0 → sda`、`mmcblk0boot1 → sdb`、`sdc`=8:32 | boot0/boot1 硬件分区被映射为 sd 盘 [V] |
| `/sys/fs/pstore` | `console-ramoops` 120,262 B、`pmsg-ramoops-0` 65,524 B；无 `dmesg-ramoops`；`/proc/last_kmsg` 存在但 **0 B** | 只有一个可用的崩溃现场通道 [V] |
| `console-ramoops` 内容 | 1,647 行，首行 `[ 0.214302] [ccci0/util]get sib info fail`，末行 `[ 524.039888] mtk_rgu_dram_reserved…`；`grep -E 'sysirq\|gic\|clk\|msdc\|mmc0'` = **0 命中** | 0.21 s 之前完全无记录（见 §1.3）[V] |
| `dmesg` | 451 行，首行时间戳 `[ 6779.015580]` | ring 已回绕，启动期日志不可回溯 [V] |
| `/sys/class/graphics` | 仅 `fb0 → devices/platform/mtkfb/graphics/fb0`；`/proc/fb`=`0 mtkfb`；**无 card0** | 显示链路是 vendor fbdev，无 DRM [V] |
| `/sys/class/udc` | `musb-hdrc`，uevent `DRIVER=mtu3_phone`、`OF_COMPATIBLE_0=mediatek,mt6785-mtu3` | USB 走 MTU3（不是 4.14 里另一套 musb 私有栈）[V] |
| `/sys/class/regulator` | `regulator.1… → ../../devices/platform/1000d000.pwrap/1000d000.pwrap:mt6359-pmic/mt6359-regulator/…` | PMIC 拓扑 = pwrap@0x1000d000 + mt6359-pmic + mt6359-regulator [V] |
| `/proc/modules` | 恰好 1 条 `udc_lib` | 现役几乎全内建；"模块化"不是现有启动链的一部分 [V] |
| `/sys/module` | `mt6358_misc`、`primary_display`、`rtc_mt6358`、`smi_drv` 等内建 | 与上一条互证 [V] |

### 1.2 GKI 5.15 侧的关键配置事实（`/tmp/gki_res/.config`，本仓 `sources/gki/common` 求值结果）

| 事实 | 值 | 对阶段的影响 |
|---|---|---|
| 压缩 ramdisk 支持 | `CONFIG_BLK_DEV_INITRD=y`、`CONFIG_RD_GZIP=y`、`CONFIG_RD_LZ4=y`、`# CONFIG_RD_XZ is not set` | S5 可用 gzip（我们的 ramdisk 就是 gzip）；LK 只认 gzip，二者一致 [V] |
| 模块签名 | `CONFIG_MODULE_SIG=y`、`MODULE_SIG_PROTECT=y`、`MODULE_SIG_ALL=y`、`MODULE_SIG_SHA1` | **GKI 与现役 4.14（`# CONFIG_MODULE_SIG is not set`）不同**：未签名模块不会加载，S5 的"ramdisk 塞 .ko"必须由构建系统签名 [V] |
| MTK 支持 | `# CONFIG_ARCH_MEDIATEK is not set`（.config:335）；`CONFIG_MEDIATEK*`/`CONFIG_MTK*`/`CONFIG_MT6*`/`COMMON_CLK_MT*`/`PINCTRL_MT*` 计数 **0** | 所有 MTK 驱动都要 S0 用 fragment 打开 [V] |
| 串口 | `CONFIG_SERIAL_8250=y`、`_CONSOLE=y`、`_DMA=y`、`NR_UARTS=32`、**`RUNTIME_UARTS=0`**；**无 `SERIAL_8250_MT6577`**；`CONFIG_SERIAL_EARLYCON=y` | S1 必须补 `SERIAL_8250_MT6577`；earlycon 框架已在 [V] |
| 内建 cmdline | `CONFIG_CMDLINE="console=ttynull stack_depot_disable=on cgroup_disable=pressure … bootconfig ioremap_guard kvm-arm.mode=protected"` + `CONFIG_CMDLINE_EXTEND=y`（`CMDLINE_FROM_BOOTLOADER`/`CMDLINE_FORCE` 均未设） | 内建 cmdline 会**追加在 LK 传入参数之后**；末尾的 `console=ttynull` 会成为 preferred console [I]（见 §5.3 风险 R2） |
| 控制台/VT | `# CONFIG_VT is not set` | 与现役一致：没有 fbcon，别指望屏幕出日志 [V] |
| 显示框架 | `CONFIG_DRM=y` 等通用 DRM 在，但 `mtk_drm` 需 `ARCH_MEDIATEK` | S7 的现实选项是**继续 vendor mtkfb**（外部模块），而不是接 DRM [I] |
| pstore | `CONFIG_PSTORE=y`、`PSTORE_RAM=y`、`PSTORE_CONSOLE=y`、`PSTORE_PMSG=y` | S1 起就有 ramoops 可用（前提是 DT 里有 reserved-memory 节点）[V] |

### 1.3 三个观测局限（决定了阶段设计的形状）

**局限 A —— pstore 有 0.21 s 盲区。** `console-ramoops` 首行时间戳 0.214302 s，且 `grep sysirq|gic|clk|msdc|mmc0` 0 命中。原因不是"没打日志"，而是 ramoops 的 reserved-memory 区域及其 console 注册都在更晚的初始化路径上 [I]。含义：**S1/S2 的验收不能依赖 pstore**，必须靠 earlycon/UART 的**实时**输出——而 earlycon 又需要串口驱动先起来。这是 §1.4 顺序修正的直接理由。

**局限 B —— `/proc/config.gz` 不可信。** 设备内 `zcat /proc/config.gz` 与本仓 `__config.gz` **内容完全一致**（5,274 行，diff 为空），但该文件头写的是 `# Linux/arm64 4.14.186 Kernel Configuration`、第 4577 行 `# CONFIG_F2FS_FS is not set`、且**全文没有 EROFS 任何一行**，而运行时 `/proc/filesystems` 同时有 `erofs`+`f2fs` 且 `/` 就是 erofs [V]。⇒ 它是**打包时塞进去的旧配置**，不是运行内核的配置。所有阶段判断必须用运行时事实（`/proc/filesystems`、`/proc/mounts`、`/sys/class/*`），不得引用 config.gz 下结论。

**局限 C —— dmesg 已回绕。** 451 行、首行时间戳 6779 s，启动期信息全部丢失 [V]。⇒ 想要启动期证据只剩三条通道：UART 实时、pstore（0.21 s 起）、以及 S0 之前的 LK 串口输出（本轮无法触达）。

### 1.4 顺序修正：UART 前移到 S1（与矩阵 §2.4 的差异及理由）

矩阵 §2.4 给出的顺序是 `UART/earlycon(#44) → PMIC(#22/#23) → GIC+sysirq(#2) → pinctrl(#4)+clk(#3) → eMMC(#7) → …`，即 UART 第一。而 Lead 给的 P2 六阶段顺序把"USB/串口"放在最后。**二者不矛盾但必须取舍**：

- 串口的**驱动依赖**确实很靠后（`8250_mtk` 需要 clk `&clk26m` + `infracfg_ao` 门控，见 `mt6785.dts:2091-2099`）；
- 但串口的**观测价值**必须最靠前，且 GKI 内建 cmdline 的 `console=ttynull` 会让"没配好串口"表现为**完全静默**，而不是给出错误日志 [I]；
- 折中方案（本文采用）：**S1 只争取 `earlycon`**（`OF_EARLYCON_DECLARE(mtk8250, "mediatek,mt6577-uart", …)` 在 `drivers/tty/serial/8250/8250_mtk.c:693`，earlycon 不走 clk 框架、依赖 bootloader 已开的时钟），**S1 的正式 console 验收放到 S2 之后**（clk 起来后再注册 ttyS0）。

因此本文将"USB/串口"拆成两半：**串口观测前移（S1 earlycon / S2 console）**，**USB 保持在第 6 阶段（S6）**。

---

## 2. 阶段表（S0–S6）

> 每行的"最小驱动集"只列**该阶段不能少**的项；文件路径相对 `sources/gki/common/`（5.15 树，`android14-5.15-2026-10_r1` @ `afaaa030`），`#N` 为 `docs/MT6785_DRIVER_PORTING_MATRIX.md` 行号。

### S0 — 镜像与启动契约（不是驱动阶段，但是前置）

| 项 | 内容 |
|---|---|
| **进入条件** | 有一个待验证的 5.15 内核产物（或 P0.6 管线产出的 v2 boot.img） |
| **必须"活"的东西** | ① mkbootimg v2 复刻（`--pagesize 2048 --header_version 2`）② `Image` → `Image.gz-dtb`（trailing DTB）③ dtbo overlay 的 50 个 `__fixups__` 符号在 base DTB 中可解析 ④ AVB footer 策略（flags=3 不重算 / `add_hash_footer --algorithm NONE` 重算） |
| **可观测证据** | 离线：19/19 header 字段一致、header `id` = `7829ce21…`、产物 21,460,992 B；真机：`/proc/version` 出现 `5.15.x-android14` 前缀 |
| **失败典型现象** | LK 串口打印 `invalid boot image version` / `can't find dtb` / `main dtb is not packed with valid fdt format!` / `boot image dtb_overlay fail`（字符串均来自 `lk.bin` [V]） |
| **回退点** | 恢复现役 boot 分区镜像（`/dev/block/sdc34`，21,460,992 B，sha256 `4fe9e846…`）。本轮**只记录，不执行** |

依据：`docs/P0_BOOT_PACKAGING_PLAN.md` §1–§3、§6；`docs/BOOT_CHAIN_ANALYSIS.md` §2、§3；矩阵 #5。

### S1 — 基础 SoC 存活（EL1 入口 + earlycon + ramoops 挂载点）

| 项 | 内容 |
|---|---|
| **进入条件** | S0 通过：LK 解出 Image 并跳转，CPU 在 EL1 执行 `start_kernel` |
| **最小驱动集** | ① PSCI：`drivers/firmware/psci/psci.c`（DT `arm,psci-1.0` ↔ 5.15 `psci.c:620-621` 匹配 [V]）② GICv3 早期：`drivers/irqchip/irq-gic-v3.c`（GKI 已内建）③ earlycon：`drivers/tty/serial/8250/8250_mtk.c:693` `OF_EARLYCON_DECLARE` + GKI 已有 `CONFIG_SERIAL_EARLYCON=y`，需补 `CONFIG_SERIAL_8250_MT6577`（受 `ARCH_MEDIATEK \|\| COMPILE_TEST` 门禁 [V]）④ pstore/ramoops：`drivers/pstore/ram.c`（GKI `PSTORE_RAM=y`），DT 侧需保留 `reserved-memory` 的 ramoops 节点（现役 `/dmesg` cmdline 里有 `ramoops.mem_address=0x4d010000 ramoops.mem_size=0xe0000` [V]） |
| **可观测证据** | `earlycon` 首行（`[ 0.000000] Booting Linux on physical CPU 0x0…`）；`/sys/fs/pstore/` 目录出现；`/proc/consoles` 出现 `ttyS0`（需 S2 的 clk） |
| **失败典型现象** | 完全静默（无 UART、无 pstore、屏幕黑且无背光）；或 earlycon 打出第一行后停在 `Relocating kernel` / `SMP: failed` |
| **回退点** | S0 |

依据：矩阵 #44、#34；`lk.bin` 无 `bootconfig` 字符串 ⇒ 不能靠 bootconfig 传早期参数 [V]。

### S2 — 时钟 / 中断 / 内存

| 项 | 内容 |
|---|---|
| **进入条件** | S1 有输出（哪怕只有 earlycon 两三行） |
| **最小驱动集** | ① sysirq：`drivers/irqchip/irq-mtk-sysirq.c`（`IRQCHIP_DECLARE(mtk_sysirq, "mediatek,mt6577-sysirq", …)` @ :235 [V]）+ `irq-mtk-cirq.c`；**两者只能通过 `irqchip/Makefile:71` 的 `obj-$(CONFIG_ARCH_MEDIATEK)` 编入，5.15 无 `CONFIG_MTK_SYSIRQ` 符号**（矩阵 #2）② GICv3：`irq-gic-v3.c`（标准）③ 时钟：`drivers/clk/mediatek/clk-mt6779.c` + `clk-mt6779-*.c`（`COMMON_CLK_MT6779`，`clk/mediatek/Kconfig:206-210` 依赖 `(ARCH_MEDIATEK && ARM64) \|\| COMPILE_TEST` [V]）④ pwrap 的最小部分：`drivers/soc/mediatek/mtk-pmic-wrap.c`（读 PMIC 内 clk 控制必须，`MTK_PMIC_WRAP` 不被 `ARCH_MEDIATEK` 门禁 [V]）⑤ 内存：memblock（通用，无需驱动） |
| **可观测证据** | `/proc/interrupts` 出现 `MT_SYSIRQ` 域条目（现役格式：`MT_SYSIRQ 224 Level mtk-clkevt`）；`/sys/kernel/debug/clk/clk_summary`（需 debugfs 与 `CONFIG_COMMON_CLK_DEBUGFS`）；`/proc/meminfo` 的 `MemTotal` 接近 5.7 GB（现役 5,755,596 kB） |
| **失败典型现象** | 卡在 `clk: Disabling unused clocks` 之前；`sysirq: probe failed`；GIC 注册成功但定时器中断不来（`arch_timer` 不进 `/proc/interrupts`） |
| **回退点** | S1 |
| **DTS 迁移要点** | 现役 `mt6785.dts:403-415` 把 MTK 私有 INT_POL 区域 `0 0x0c53a650 0 0x50` **塞进 GIC 的 `reg`**；5.15 参考实现 `mt6779.dtsi:121-127` 只保留 GICD+GICR，并把 INT_POL 做成独立节点 `sysirq: intpol-controller@c53a650`（:141-146，compatible `mediatek,mt6779-sysirq`,`mediatek,mt6577-sysirq`，`interrupt-parent = <&gic>`）[V]。**此外 5.15 的 GIC 节点用 `#interrupt-cells = <4>` + `ppi-partitions`（:122、:129-136），与 4.14 的 `<3>` 不同** [V] |

### S3 — pinctrl / regulator / PMIC（+ RTC/WDT/I2C 作为顺带项）

| 项 | 内容 |
|---|---|
| **进入条件** | S2 的 clk 与 sysirq 可用（pinctrl 的寄存器访问要 clk 门控） |
| **最小驱动集** | ① pinctrl：`drivers/pinctrl/mediatek/pinctrl-mt6779.c`（`PINCTRL_MT6779`，`pinctrl/mediatek/Kconfig:97-102` 依赖 `OF` + `ARM64 \|\| COMPILE_TEST`，并 `select PINCTRL_MTK_PARIS` [V]）② MFD/PMIC：`drivers/mfd/mt6397-core.c`（of_match 含 `mediatek,mt6358` / `mediatek,mt6359` @ :247-260 [V]）+ `mfd/mt6358-irq.c` ③ regulator：`drivers/regulator/mt6359-regulator.c`、`mt6358-regulator.c`（作为 MFD 子设备）④ pwrap 完整：`mtk-pmic-wrap.c`（of_match 有 `mediatek,mt6779-pwrap`、`mediatek,mt6765-pwrap`，**没有 `mt6785-pwrap`** [V]）⑤ RTC：`drivers/rtc/rtc-mt6397.c`（`RTC_DRV_MT6397` 依赖 `MFD_MT6397 \|\| COMPILE_TEST` [V]）⑥ WDT：`drivers/watchdog/mtk_wdt.c`（`MEDIATEK_WATCHDOG` 依赖 `ARCH_MEDIATEK \|\| COMPILE_TEST` [V]）⑦ I2C：`drivers/i2c/busses/i2c-mt65xx.c`（触控/PMIC 外设都要） |
| **可观测证据** | `/sys/class/regulator/regulator.*/name` 出现 `mt6359-*`（现役路径形态：`1000d000.pwrap:mt6359-pmic/mt6359-regulator/regulator.N` [V]）；`/sys/class/i2c-adapter/i2c-0…9`；`/sys/kernel/debug/pinctrl/*/pinmux-pins`（需 debugfs） |
| **失败典型现象** | regulator 拿不到电压 → eMMC/显示/触控 probe 全挂；`pwrap: failed to get pmic`；`mt6359-regulator: probe failed`；watchdog 未起来则异常后设备不自愈（表现为"卡死无重启"） |
| **回退点** | S2 |
| **DTS 迁移要点** | 4.14 的 compatible 与 5.15 驱动**逐个对不上**：`mediatek,mt6785-pwrap` → 需改 `mediatek,mt6779-pwrap`（或给驱动加条目）；`mediatek,mt6359-pmic`（`mt6785.dts:626-627`）→ 5.15 MFD 期望 `mediatek,mt6359` [V]；5.15 树**没有 `mt6359.dtsi`**，PMIC 子树要自己写 [V] |

### S4 — 存储（eMMC / ComboA）

| 项 | 内容 |
|---|---|
| **进入条件** | S3 的 pinctrl（eMMC 引脚）+ regulator（vmmc/vqmmc）+ clk（msdc 门控）全部可用 |
| **最小驱动集** | ① `drivers/mmc/host/mtk-sd.c`（`MMC_MTK`，`mmc/host/Kconfig:1013-1018` 依赖 `HAS_DMA` + `COMMON_CLK`，`select REGULATOR` + `MMC_CQHCI`——**是唯一不受 `ARCH_MEDIATEK` 约束的 MTK 驱动**，可 `=m` [V]，矩阵 #7）② mmc core/block（GKI `MMC=y`，`MMC_BLOCK` 默认 y）+ `BLK_DEV_SD=y` + `SCSI=y`（现役 eMMC 就走 sd 栈 [V]）③ 若沿用 RAID/加密：`DM_VERITY`/`fscrypt` 留到 S5 |
| **可观测证据** | `/proc/partitions` 出现 `sda/sdb/sdc`（现役 `sdc 124,960,768 KB`）；`/sys/class/mmc_host/mmc0`（注意等 `mmc0:0001` 子目录出现）；`/dev/block/by-name/*` 52 个符号链接；**只读字节验证**：`dd if=/dev/block/sdc34 bs=8 count=1` 应为 `ANDROID!` |
| **失败典型现象** | 无 `sd*` 节点、无 `mmc0:0001`；`mmc0: error -110`（超时）/ `-84`（电源）；`mmc0: card never left busy state` |
| **回退点** | S3 |
| **DTS 迁移要点** | 4.14 的 msdc 节点 compatible 是 `mediatek,msdc`（`mt6785.dts:2901-2902`），5.15 `mtk-sd.c` 的 of_match（:588-599）**没有这一项**，最接近的是 `mediatek,mt6779-mmc`（:597）；而 **5.15 `mt6779.dtsi` 里根本没有 mmc 节点** [V] ⇒ S4 的 DTS 工作量 = 自己写一个 `mmc@11230000` 节点（clocks/pinctrl/vmmc/vqmmc 全要补） |

### S5 — 启动必需设备树 + ramdisk + init + `/vendor`（"能进桌面"的门槛）

| 项 | 内容 |
|---|---|
| **进入条件** | S4 的 eMMC 在 first-stage 阶段可用（不是"能用 swap 打开"，而是"内核 probe 完成且不依赖 userspace"） |
| **最小驱动集** | ① DTS/DTB（矩阵 #5）：base DTB + dtbo overlay 合并（S0 的 50 符号门禁）② gzip initramfs（GKI `RD_GZIP=y` [V]）③ `init`（AOSP first-stage，静态 AArch64）④ erofs + dm-verity（矩阵 #35/#43；GKI `EROFS_FS=y`、`DM_VERITY=y` [V]）⑤ retrofit-super 的逻辑分区发现（现役 `ro.boot.super_partition=system`、`dynamic_partitions=true` [V]） |
| **可观测证据** | `/proc/mounts` 出现 `/`=erofs 与 `/vendor`、`/product`；`/proc/device-tree/model` = `MT6785V/CC`；`getprop sys.boot_completed=1`、`init.svc.zygote=running` |
| **失败典型现象** | `/init` 报 `First stage mount skipped` 后停住；`Failed to mount /vendor`；`init: cannot exec /system/bin/init`；panic `VFS: Unable to mount root fs` |
| **回退点** | S4 |
| **模块通道的唯一选择** | boot ramdisk 内 `/lib/modules/<kver>/`（`/init` 内含 `Unable to open /lib/modules, skipping module loading.`、`/lib/modules/`、`modules.load`、`/lib/modules` 字符串 [V]）；**注意 GKI 的 `MODULE_SIG_PROTECT=y` 要求这些 .ko 由构建签名** [V] |

### S6 — USB / 串口（交互与二次观测通道）

| 项 | 内容 |
|---|---|
| **进入条件** | S3 的 regulator/PMIC 可用（USB PHY 供电），S5 不必完成 |
| **最小驱动集** | ① `drivers/usb/mtu3/mtu3_plat.c`（of_match 只有 `mediatek,mt8173-mtu3`/`mediatek,mtu3`，**无 `mt6785-mtu3`** [V]）② `drivers/phy/mediatek/phy-mtk-tphy.c`（匹配表 `mtk_tphy_id_table` @ :1379-1388 只有 `mt2701-u3phy`/`mt2712-u3phy`/`mt8173-u3phy`/`mt8195-tphy`/`generic-tphy-v1/v2/v3`，**没有 `mt6785-phy`** [V] ⇒ 4.14 的 `mediatek,mt6785-phy`（`mt6785.dts:2653`）需改成 `mediatek,generic-tphy-v2` 或给驱动加条目）③ `drivers/mfd/mt6360-core.c` + `drivers/usb/typec/tcpm/tcpci_mt6360.c`（Type-C/PD，矩阵 #9）④ `android_usb`/configfs gadget（现役 `/sys/class/android_usb/android0` + `f_mtp` 等 [V]） |
| **可观测证据** | `/sys/class/udc` 出现 DC（现役 `musb-hdrc`，`DRIVER=mtu3_phone`）；`adb devices` 能列出；`/sys/class/tcpc/type_c_port0` |
| **失败典型现象** | 无 `/sys/class/udc`；USB 不枚举；只充电不识别；`mtu3: probe failed` |
| **回退点** | S5 或 S4（若只是想要串口，S2 已提供） |
| **DTS 迁移要点** | 4.14 用 `mediatek,mt6785-mtu3`（`mt6785.dts:2609`）、`mediatek,usb3`（:2595）、`mediatek,mt6785-phy`（:2653）；5.15 mtu3 需要 `"mediatek,mt6785-mtu3", "mediatek,mtu3"` 的 fallback 写法（参考 `mt8183.dtsi:976` 的 `"mediatek,mt8183-mtu3", "mediatek,mtu3"`）[V] |

---

## 3. 依赖图与物理约束

### 3.1 主图（文本图）

```
                        ┌──────────────────────────────────────────────┐
                        │ S0 镜像与启动契约（离线可闭合，不需要真机）  │
                        │  v2 header / Image.gz-dtb / 50 fixup 符号 /  │
                        │  AVB flags=3 或 add_hash_footer              │
                        └───────────────────┬──────────────────────────┘
                                            │ LK 读 boot 分区 + dtbo 分区
                     （LK 自己带 eMMC 驱动，与内核 eMMC 无关）
                                            ▼
   ┌────────────┐   ┌────────────┐   ┌────────────┐   ┌─────────────────┐
   │ S1 EL1+    │──▶│ S2 GICv3/  │──▶│ S3 pinctrl │──▶│ S4 eMMC(mtk-sd) │
   │ earlycon   │   │ sysirq+clk │   │ +PMIC+reg  │   │  + sd/SCSI 栈   │
   │ +ramoops   │   │ +pwrap     │   │ +I2C/RTC   │   │                 │
   └────────────┘   └────────────┘   └────────────┘   └────────┬────────┘
        │                                                        │
        │ 观测通道（唯一）                                        │ 关键：内核 eMMC
        ▼                                                        ▼
   UART ttyS0 / earlycon                          ┌──────────────────────────┐
   pstore（0.21 s 之后才有效）                     │ S5 DTS + ramdisk + init  │
                                                   │ + first_stage_mount      │
                                                   │ → /  /vendor  /product   │
                                                   └────────────┬─────────────┘
                                                                │
                                                   ┌────────────▼─────────────┐
                                                   │ S6 USB(mtu3/tphy/tcpc)   │
                                                   │ 交互与二次观测            │
                                                   └──────────────────────────┘
```

### 3.2 硬链逐环（eMMC → ramdisk 可读 → init 可执行 → /vendor 挂载）

| 环 | 依赖什么 | 物理约束 / 纠正 | 证据 |
|---|---|---|---|
| ① LK 从 eMMC 读 boot 分区 | **LK 自带的存储驱动**（不是内核的） | 与内核 eMMC 驱动无关；LK 能启动现役 4.14 就证明这一环已成立 | 现役设备启动成功 [V] |
| ② ramdisk 进入内存并解压 | 内核 `BLK_DEV_INITRD` + `RD_GZIP`；ramdisk 必须是 **gzip** | LK 只有 zlib/inflate 路径（`lk.bin` 里 `lz4`/`LZO`/`bzip2` 命中 **0**，`xz` 1，gzip 魔法 `1f8b` 出现 1 次）[V]；GKI `RD_GZIP=y` [V] | `docs/BOOT_CHAIN_ANALYSIS.md` §4 |
| ③ init 可执行 | ramdisk 内 `/init`（静态 AArch64，ET_EXEC，非 PIE） | 与 eMMC 无关——**纠正：ramdisk 可读不需要 eMMC 起来** | 现役 ramdisk `/init` 4,052,608 B，`first_stage_init.cpp` 字符串 [V] |
| ④ `/system`、`/vendor` 挂载 | **内核 eMMC 驱动 + pinctrl/regulator/clk + erofs + dm-verity + retrofit super** | 这一环才是"eMMC 起来"的真正含义；现役由 first-stage 挂成 dm-0…dm-4 [V] | `/proc/mounts` [V] |
| ⑤ 用户空间（zygote/SF） | ④ 全部成功 + 显示 HAL（S7 才有） | 桌面可见 ≠ 用户空间起来（见 §4.1） | `init.svc.zygote=running` 但那是 4.14+mtkfb 的组合 [V] |

**结论（写给 P2 排期的人）**：把 .ko 放进 ramdisk 并不能绕开 eMMC——first-stage 挂 `/vendor` 仍然要用内核 `mtk-sd`。**S4 是 S5 的硬前提，不可用"ramdisk 自带模块"跳过。**

### 3.3 循环依赖与在 S0 的闭合方式

| 循环 | 为什么是循环 | S0 的闭合手段（已具备的证据） |
|---|---|---|
| C1：ramdisk 布局 ↔ init 能否跑 | 要验证 ramdisk 里 `/lib/modules` 布局对不对，得让 `/init` 跑；而 `/init` 跑不起来时无法区分是"布局错"还是"别的错" | 离线复刻：向现役 cpio 追加 `/lib/modules/<kver>/{modules.load,modules.dep,placeholder.ko}`，测得 **+1,296 B cpio / +10,196 B gzip / boot.img 21,471,232 B**，并用 `/init` 内字符串证明它确实会读 `/lib/modules`（P0.6 §4）[V] |
| C2：DTB 改动 ↔ overlay 是否失效 | overlay 靠 `__fixups__` 的 phandle 解析，base DTB 一改符号就可能断；断了就是"起不来"，无法在线调试 | 离线对账：现役 overlay 68 个 fragment 全部 `target=<0xffffffff>`，依赖 **50 个 fixup 符号**，这些符号在 `dtbA/dtbB/running_fdt` 的 `__symbols__`（339 条）里 **50/50 可解析**；712 个 overlay 属性在 running FDT 中字节一致（P0.6 §5）[V] |
| C3：AVB ↔ 镜像内容 | 重打包会破坏 vbmeta 里的 hash；验证失败就起不来，而"起不来"看不出是不是 AVB | 现役实测：vbmeta `flags=3`（HASHTREE_DISABLED\|VERIFICATION_DISABLED）⇒ 校验被关；且 boot 的 hash descriptor **本来就不匹配**（`sha256(salt‖boot[0:21297152])` = `974250a3…` ≠ descriptor `d1922a04…`），设备仍能启动 [V]。⇒ 路径 A（不重算）成立；路径 B（`add_hash_footer --algorithm NONE`）也已空跑成功，digest `898f574f…` = `sha256(salt‖image[0:21460992])` [V] |

### 3.4 物理约束表（这些数字决定"能不能装进去"）

| 约束 | 数值 | 含义 |
|---|---|---|
| boot 分区容量 | 67,108,864 B（64 MiB） | 现役占用 21,460,992 B，余量 **45,647,872 B**（P0.6 §3）[V] |
| 内核加载窗口 | `kernel_addr 0x40080000` + `image_size 0x33FF000` = 结束于 `0x4347F000` < `ramdisk_addr 0x47C80000` | 中间空 **0x4801000 ≈ 72 MiB**；即使 GKI Image 到 54 MiB 也不与 ramdisk 重叠 [V] |
| tags/dtb 地址 | `tags_addr = dtb_addr = 0x4BC80000` | 与 ramdisk 末端仍有余量 [V] |
| 压缩格式 | 仅 gzip | LK 无 lz4/lzo/bzip2 路径；Android 13+ 的 `Image.lz4`/lz4 vendor ramdisk **不可用** [V] |
| header 版本 | 必须 **v2** | LK 无 `bootconfig` 字符串（0 命中）、无 v4 语义；`vendor_boot` 字符串存在但分区不存在 [V] |
| 分区表 | 52 个 by-name，**无 vendor_boot / vendor_dlkm / super** | 模块只能进 boot ramdisk 或 `/vendor/lib/modules` [V] |
| DTB 供给 | header `dtb_size=165,214`（dtbB，LK 实际使用）+ gzip 尾部 165,183（dtbA） | 两份 DTB 并存；重打包用 **dtbB**（用 `id` 复现证明）[V] |

---

## 4. 两个关键判定

### 4.1 显示：可以推迟到 S7 之后，但"内核起来"≠"桌面亮"

**事实**（全部 [V]）：
- 现役只有 `mtkfb`：`/sys/class/graphics/fb0 → devices/platform/mtkfb/graphics/fb0`，`/proc/fb` 只有 `0 mtkfb`，**没有 card0/DRM 节点**；
- `/proc/consoles` 无 `tty0`，4.14 config `# CONFIG_VT is not set`，GKI 5.15 同样 `# CONFIG_VT is not set`；
- `/sys/class/backlight` 不存在，`/sys/class/leds` 目录为空 ⇒ **没有"三色灯/背光"这类带外指示可用**；
- 矩阵 #10 的判定是：4.14 的显示是 **vendor mtkfb**，`drm/mediatek` 是死代码；5.15 树里 `mtk_drm_drv.c`（18,383 B）/`mtk_dsi.c`（29,624 B）存在但被 `ARCH_MEDIATEK` 门禁，且**没有 mt6785 的 DSI/panel 绑定**。

**判定**：
1. **内核启动不依赖显示**：`start_kernel` → eMMC → ramdisk → init 全链没有一步需要 fb/DRM。⇒ 显示推迟到 S7 **不阻塞 S1–S6** [I]。
2. **"Android 用户空间起来"也不依赖内核显示驱动**（zygote/system_server 可以起），但 **SurfaceFlinger 需要 Composer HAL**；HAL 之下要么是 mtkfb（vendor 私有 ioctl），要么是 DRM。⇒ **"能开机进桌面"必须等到 S7**，不能在 S5 的验收里承诺"看得见" [I]。
3. 因此 S5/S6 的验收口径要写成：`sys.boot_completed=1` + `init.svc.zygote=running`（**允许黑屏**），而不是"桌面可见"。

**代价**：3 周目标里不包含显示，意味着"看不到屏幕"的三周是常态，团队必须靠 UART 建立信心——这又回到 §1.4 的 UART 前移。

### 4.2 触控 / 指纹 / 相机：最晚可推到 S9，但共享资源必须在 S3 定名

**事实**（[V]）：
- 触控：现役是 **fts8719 + NT36672A 双驱动**（矩阵 #12 修正），`console-ramoops` 里有 `[TP_SPI]: Start probe`、`[FTS_TS/E]fts_ts_probe_entry:not focal IC, unregister driver`、`[GT9886-ERR][goodix_ts_power_init:1161] avdd name is vtouch!` ⇒ 触控已经依赖 **SPI + regulator（vtouch）**；
- 指纹：`/sys/class/input/event3 → platform/fingerprint/input/input5`（goodix 类），依赖 pinctrl + regulator；
- 相机：矩阵 #16/#17 是 imgsensor + ISP 私有栈，5.15 无对应驱动（`drivers/media/i2c` 里没有 mt6785 的 sensor 驱动）⇒ 从零写；
- 三者都是**用户态 ABI 绑定**：内核驱动 + vendor `.so` + HAL 三方版本必须匹配。

**判定**：

| 子系统 | 最晚阶段 | 理由 | 不做的后果 |
|---|---|---|---|
| 触控 | **S7**（与显示同阶段） | 触控要往屏幕上映射坐标，没有显示时序就没有可校准的坐标；且驱动依赖 SPI+regulator，而这两者 S3 就必须为 eMMC/PMIC 打通 | 桌面无触摸（可用 OTG 鼠标/keypad 临时替代，现役 `event1` = `10010000.kp` 键盘 [V]） |
| 指纹 | **S8** | 只影响锁屏解锁；可先用"无锁屏"绕过 | 锁屏只能 PIN/图案 |
| 相机 | **S9** | 与启动无交集；工作量大（sensor+ISP 从零） | 相机 app 打不开 |
| 共享资源前置 | **S3** | 触控的 `vtouch`/`tp` regulator 名、goodix 的供电轨、SPI 控制器（`spi-mt65xx.c`）都必须在 S3 的 regulator/pinctrl 表里出现，否则 S7 会返工 | 返工 1–2 天 |

⚠️ 风险：`/sys/class/regulator` 里现役实名（如 `vtouch`）需要**逐条抄进 5.15 的 DTS**；抄错不会影响启动，但会让 S7 的触控调不动（属"晚发现"型欠账）。

---

## 5. 无刷机验证边界

前提：本轮与 P2 的早期阶段都**不能 fastboot、不能写分区**。因此每个阶段必须回答两件事——"不刷机能证明什么"和"什么必须刷"。

### 5.1 每阶段的只读证据（可直接执行）

| 阶段 | 只读证据命令（在**已启动**的系统上） | 判据 |
|---|---|---|
| S0 | 离线：`avbtool info_image`/`mkbootimg` 空跑、`id` 对比；真机：`cat /proc/version` | `id` 一致 + `/proc/version` 含 `5.15` |
| S1 | `cat /proc/consoles`；`ls /sys/fs/pstore/`；`cat /proc/cmdline` | 出现 `ttyS0`；出现 `console-ramoops` |
| S2 | `grep -c MT_SYSIRQ /proc/interrupts`；`head -3 /proc/meminfo`；`ls /sys/kernel/debug/clk`（若 debugfs 挂着） | `MT_SYSIRQ` ≥1；`MemTotal` ≈ 5.7 GB |
| S3 | `ls -l /sys/class/regulator/`（看路径里有没有 `pwrap`）；`ls /sys/class/i2c-adapter`；`cat /sys/class/rtc/rtc0/name` | regulator 路径含 `1000d000.pwrap`；`i2c-0..9` |
| S4 | `cat /proc/partitions`；`ls -l /dev/block/by-name/`；`dd if=/dev/block/sdc34 bs=8 count=1 2>/dev/null` | 有 `sdc`；`by-name` 52 条；首 8 字节 = `ANDROID!` |
| S5 | `cat /proc/mounts`；`cat /proc/device-tree/model`；`getprop sys.boot_completed` | `/` 与 `/vendor` 为 erofs；model = `MT6785V/CC`；`=1` |
| S6 | `ls /sys/class/udc`；`cat /sys/class/udc/*/uevent`；`adb devices` | 有 DC；`DRIVER=mtu3_phone`；adb 可见 |

### 5.2 必须真机刷入才能验证的清单（本轮不做，仅登记）

1. **LK 是否接受我们的 v2 镜像**（header 字段/`id`/页对齐在真机上的实际行为）——离线只能证明"按 AOSP 规则自洽"；
2. **0.21 s 之前的启动输出**（earlycon/`ttyS0` 在 pstore 盲区内是否有内容）；
3. **GIC/sysirq 是否真的级联成功**（`/proc/interrupts` 里 `MT_SYSIRQ` 域是否出现、`arch_timer` 是否走 PPI 分区）；
4. **eMMC 是否枚举**（`sdc` 与 `by-name` 是否如现役）；
5. **first_stage_mount 是否挂上 `/vendor`**（erofs + dm-verity + retrofit super）；
6. **`/init` 是否执行到 `/system/bin/init`**（`first_stage_ramdisk` → switch_root 路径）。

> 这 6 项之所以"必须刷"，本质是它们都发生在 **pstore 生效之前**或 **init 之前**，而现役设备唯一的早期通道（UART）在 5.15 上能否起来本身就是待验证项（`SERIAL_8250_MT6577` 未在 GKI fragment 中）。

### 5.3 只读验证的两条风险（P2 执行时必须先解决）

- **R1：`CONFIG_SERIAL_8250_RUNTIME_UARTS=0`**（GKI `.config:2698`）。它限制的是"运行时自动探测的 legacy 串口数"；`8250_mtk` 是 platform 驱动、通过 `serial8250_register_8250_port()` 注册，不受该值限制 [I]——但**这一点是推断，必须在首次刷机时用 `/proc/consoles` 证实**。若不成立，则 S1 只能靠 earlycon，S2 之后无 console。
- **R2：GKI 内建 cmdline 末尾的 `console=ttynull`**。`CONFIG_CMDLINE_EXTEND=y` 会把内建串追加到 LK 传入参数之后；`console=` 多值时最后一个会成为 preferred console，`/dev/console` 可能指向 `ttynull` [I]。**规避方式**：在 boot.img header 的 138 B cmdline 里显式把 `console=ttyS0,921600n1` 放在**最后**，或改用 `earlycon` + `/proc/consoles` 观测（printk 仍会写给所有已注册 console）[I]。

---

## 6. 结论：3 周只做 S0–S4

> **一句话**：3 周做到 **S4（eMMC 枚举成功）** 为止，把 S5 明确排除在承诺之外。

**理由（每条都可核）**：

1. **依赖面小**：S1–S4 的内核侧新增面只有 5 个东西——`SERIAL_8250_MT6577`、`irq-mtk-sysirq`+`irq-mtk-cirq`、`clk-mt6779`、`pinctrl-mt6779`+`mt6359-regulator`、`mtk-sd`；其中 **4 个在 5.15 树里现成**（只差 Kconfig 与 DTS 接线），唯一"真缺"的是 `mt6785` 的 compatible 与 **`ARCH_MEDIATEK` 总开关**（矩阵 §4.1-c）。反观 S5：DTS 迁移（50 符号 + GIC 4-cell + 无 mmc/pmic 节点）、ramdisk 模块布局（含 `MODULE_SIG_PROTECT` 签名）、erofs/dm-verity/retrofit-super 三块，任一崩都要重来。
2. **验证成本低**：S4 的验收是 `/proc/partitions` 里出现 `sdc`——这是一条**单点、只读、无歧义**的证据；而 S5 的验收"进桌面"会被显示（S7）和 HAL 版本拖住，三周内几乎必然滑期（§4.1）。
3. **失败模式可控**：S1–S4 失败时，看上一条通过的门槛就知道断在哪（UART→`MT_SYSIRQ`→regulator→`sdc`）；S5 失败时可能是 DTB/AVB/init/erofs/super 五选一，**定位成本翻倍**。
4. **资产可复用**：5.15 自带 `mt6779.dtsi`（288 行，含 GIC 4-cell + sysirq@c53a650 + pwrap + uart0 + psci）与 `mt6779-evb.dts`（`stdout-path = "serial0:921600n8"`）[V]——S1–S4 可以直接以 mt6779 为基线做"减法"，S5 则必须重写 PMIC/MMC 子树。

**3 个可执行验收门槛**（建议写进 P2 的周检查表）：

| 门槛 | 命令（真机，只读） | 通过判据 |
|---|---|---|
| M1（S1） | `cat /proc/consoles` | 第一列出现 `ttyS0`（或 earlycon 已在串口有输出） |
| M2（S2） | `grep -i MT_SYSIRQ /proc/interrupts` | 至少 1 行，且 `arch_timer` 挂在 GIC/PPI 上 |
| M3（S4） | `cat /proc/partitions` + `dd if=/dev/block/sdc34 bs=8 count=1` | 出现 `sdc`；输出 8 字节 = `ANDROID!` |

> 三条都达成 = "内核能在 begonia 上起来并读到自己的 boot 分区"，这正是 S5 可以安全开工的时刻。

---

## 7. 与其他文档的衔接

| 文档 | 本文引用它什么 |
|---|---|
| `docs/BOOT_CHAIN_ANALYSIS.md`（P0.5） | v2 header 字段、`Image.gz-dtb` 结构、dtbo 单条目、ramdisk 15 条目、AVB `flags=3`、LK 能力扫描（无 bootconfig/lz4/header v4） |
| `docs/P0_BOOT_PACKAGING_PLAN.md`（P0.6） | 19/19 字段复刻、header `id` 复现、31 B DTB 差值、50 符号门禁、容量/内存窗口、`add_hash_footer` 空跑 |
| `docs/MT6785_DRIVER_PORTING_MATRIX.md`（v2.1） | `#N` 行号、§2.4 早期启动顺序、§4.1-c `ARCH_MEDIATEK` 总开关 |
| `docs/GKI_KMI_FEASIBILITY.md`（P0.4） | GKI 2.0/KMI 与模块签名对 S5 的约束（`MODULE_SIG_PROTECT`） |
| `sources/gki/common`（5.15.216 @ `afaaa030`） | 所有 `drivers/...` 路径与 Kconfig 行号、`mt6779.dtsi` 参考实现 |
| `/home/Fog/susfs/ksrc`（4.14） | `mt6785.dts` 行号（GIC `:403-415`、sysirq `:417`、pwrap `:618-627`、apuart0 `:2091-2099`、mtu3 `:2608-2609`、msdc `:2901-2902`） |

---

## 附录 A — 证据脚本与日志

全部在 `logs/bootchain/stage/`（设备侧只读采集）：

| 文件 | 用途 |
|---|---|
| `pull_stage_evidence{2,3,4}.cmd`、`pull_cfg_probe.cmd`、`pull_devconfig.cmd` | adb 只读拉取（`/proc/*`、`/sys/class/*`、pstore、分区表、config） |
| `dev/proc_consoles.txt`、`dev/proc_interrupts.txt`、`dev/proc_partitions.txt`、`dev/proc_mounts.txt`、`dev/proc_filesystems.txt`、`dev/pstore_ls.txt`、`dev/console_ramoops.txt`、`dev/class_detail.txt`、`dev/udc.txt`、`dev/reg_i2c.txt`、`dev/svc.txt`、`dev/dmesg.txt` | §1.1 的原始输出（改一次判定就要回来查这几份） |
| `dump_matrix.sh`、`rows.sh` | 从矩阵抽取 `#N` 行号与 §2.4/§4.1-c 原文 |
| `gki_facts{,2,3,4}.sh`、`kconfig{,2}.sh` | 5.15 Kconfig 依赖、of_match 表、GKI 求值配置核对 |
| `dtsprobe.sh`、`dtsprobe2.sh`、`sysirq.sh`、`compat.sh`、`compat2.sh`、`mt6779{,b}.sh` | 4.14 DTS 与 5.15 驱动的 compatible 对账、mt6779 参考实现摘录 |

## 附录 B — 待验证 / 未决项

| # | 项 | 现状 | 验证方式 |
|---|---|---|---|
| B1 | ~~`mtk_tphy` 是否支持 `mediatek,mt6785-phy`~~ | **已解决**：`mtk_tphy_id_table`（`phy-mtk-tphy.c:1379-1388`）无 mt6785 条目，只有 generic-v1/v2/v3 与 mt2701/2712/8173/8195 | 走 `mediatek,generic-tphy-v2` 或补条目（S6） |
| B2 | `SERIAL_8250_RUNTIME_UARTS=0` 是否影响 `8250_mtk` 注册（R1） | [I] 推断为"不影响" | 首次刷机后 `/proc/consoles` |
| B3 | 内建 `console=ttynull` 是否抢占 `/dev/console`（R2） | [I] | 首次刷机后 `cat /proc/consoles` + `ls -l /dev/console` |
| B4 | 5.15 `mtk-sd` 用 `mediatek,mt6779-mmc` 驱动 MT6785 是否时序无碍 | [S] MT6785（Helio G90T）与 MT6779（Helio P90）同族、寄存器布局高度一致，但非同一颗 | S4 真实枚举 |
| B5 | `mt6359` PMIC 在 5.15 的 regulator 子设备命名与 4.14 是否一致（影响 DTS 抄写） | 部分 [V]（驱动在，DT 缺失） | 写 DTS 后编译 + 首次启动 |
| B6 | LK 是否真的会因 `flags=3` 跳过 AVB（现役证据充分但属"观测到的行为"） | [V] 行为已观测，机制未反汇编确认 | 不需要；按行为设计即可 |

---

*本文为静态分析产物，不含任何可刷机交付物；未对设备执行 fastboot、reboot 或任何分区写操作。*
