# MT6785 / begonia 驱动移植矩阵（v2，可直接替换 v1）

> **历史分析**：下文保留当时的源码与实验条件，不代表今天的支持状态。请对照[当前硬件矩阵](../README.md#硬件支持)和[实验报告](TASK_REPORT.md)。

> 状态：**v2.1**（2026-11-12 真树复核；v2 为 2026-11-11 23:58，**已由 Lead 于 23:42 合并为正式矩阵**，v1 仅存于 git 历史与日志），基于 `docs/_parts/matrix_review.md` 的逐行源码复核重写；**45 行**（v1 为 38 行）。4.14 侧每条断言均取自只读审计 `/home/Fog/susfs/ksrc`（HEAD `0d2ec0ae973ec500b559e282fcafb544d295ba5d`，分支 `susfs-work`）；5.15 侧本环境**没有真树**，凡无 5.15 探针记录者一律标 [I]/[S] 并注明「待 sources/gki/common 落地复核」，不升为已验证。
>
> 证据等级：**[V]** 本次在 4.14 真树读到文件/符号；**[I]** 间接依据（Lead 的 5.15 探针、同族 SoC、API 存在但不能直接套用）；**[S]** 技术推测；**[X]** 明确缺失/不支持。
> GKI 适配：`IN` 启动路径或与私有 API 强耦合，必须内建／`VM` 可做 vendor module／`VM*` 可模块化但需私有符号导出／`U` 用户态或 HAL 负责／`IN+VM` 混合。
> 变更标记（见 §6）：`⬆` 修正实质错误／`~` 修正口径／`＋` 新增行／`=` 与 v1 一致。
>
> **v2.1（真树复核版）**：`sources/gki/common` 已落地（commit `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`），§1 表 **45 行的 5.15 列已全部由 [I] 升为 [V]**，逐行记录见 **§4.1**。其中 **2 处结论反转**：`irq-mtk-sysirq`/`irq-mtk-cirq` 上游已有（§4.1-b）、EROFS **不是** boot 阻塞项（§4.1-a）；**1 处新发现**：`ARCH_MEDIATEK` 是 MTK 移植总开关（§4.1-c）。

## 0. 输入与基线（可复现）

| 项 | 值 |
|---|---|
| 4.14 基线（SuzaKu） | `/home/Fog/susfs/ksrc` HEAD `0d2ec0ae973ec500b559e282fcafb544d295ba5d`，`Linux 4.14.356-openela-rc1`，分支 `susfs-work`（**未设 upstream**；`origin/Suzaku-bka` 为发布线且不含 KSU/SUSFS） |
| 5.15 目标 | `kernel/common` tag `android14-5.15-2026-10_r1` （tag 对象 `d27d302768fb6f8fc21251f4d2b44119406effe8`，peeled **commit `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`**），`Linux 5.15.216`（**真树已落地**：`sources/gki/common`，`git describe`=`android14-5.15-2026-10_r1`，depth=1 浅克隆 78,501 objects；凡 5.15 列标 **[V]** 者均为真树实测，见 §4.1） |
| 主线参考 | `torvalds/linux` v5.15 与 master 的 `arch/arm64/boot/dts/mediatek`、`drivers/{clk,pinctrl,soc}/mediatek` |
| 4.19 参考 | `xiaomi-mt6785-dev/android_kernel_xiaomi_mt6785@lineage-24.0`（rosemary，同 SoC）；P0.1 已交付 `docs/_parts/refsrc.md`，本列沿用 v1 表述、待合并时对表回填 |
| 5.15/4.14 探针日志 | `logs/lead/414_paths.txt`、`logs/lead/414_paths2.txt`、`logs/lead/515_paths.txt`、`logs/lead/ref_probe.txt` |
| v2 新增证据日志 | `logs/suzaku/17_matrix_paths.txt`(760 行)、`18_matrix_deep.txt`(648)、`19_matrix_deep2.txt`(419)、`20_final_check.txt`(160)、`21_gapfill.txt`(103)；深度审计见 `logs/suzaku/01–16` 与 `docs/_parts/suzaku.md` |

### 0.1 三条硬事实（按复核修正）

1. **[X] 主线与 5.15 GKI 都没有 MT6785 支持**：5.15 tag 的 `arch/arm64/boot/dts/mediatek/` 无 `mt6785`/`begonia`；`drivers/clk/mediatek/` 只有 `clk-mt6765*`；`drivers/pinctrl/mediatek/` 只有 `pinctrl-mt6765.c`、`pinctrl-mt6779.c`；`include/dt-bindings/{clock,pinctrl}` 无 mt6785。（等级 **[V]**，真树实测：`grep -ril mt6785` 全树命中 **0**；`arch/arm64/boot/dts/mediatek/` 63 项无 mt6785/begonia；`drivers/clk/mediatek`、`drivers/pinctrl/mediatek` 均无 mt6785）
2. **[V→修正] 4.14 的 MTK 私有 BSP 面**：`drivers/misc/mediatek` 共 **138 个顶层条目**（**133 个目录** + 5 个文件；v1 写「134 个子目录」不准确）。5.15 GKI 中 `drivers/misc/mediatek` 整体不存在（`drivers/misc` 65 项）**[V]**（真树 `ls drivers/misc/mediatek` 报 No such file）。
3. **[V→口径统一] MT6785 专属代码面**（v1 的计数需按此改写）：
   - `drivers/clk/mediatek` 提及 mt6785 的文件 **9 个**（v1 正确）；
   - `drivers/misc/mediatek/base/power` **46 项**（v1 写 30）；
   - `sound/soc/mediatek` **19 项**（v1 写 26）；
   - `drivers/thermal` 顶层 **19 项**、`thermal/common` **9 项**（v1 写 17，口径不明）；
   - `cameraisp` **13 项**（v1 写 14）；
   - `gpu` / `imgsensor`：v1 的 23 / 6 未给口径，v2 改为明确写法（见 §0.2）。

### 0.2 v1 里含糊、v2 统一后的计数口径

| 目录 | v2 数字 | 口径 |
|---|---|---|
| `drivers/misc/mediatek` | 138 条目 / 133 目录 | `ls -1` 与 `find -maxdepth 1 -type d` |
| `drivers/misc` | 72 条目 | `ls -1` |
| `arch/arm64/boot/dts/mediatek` | 108 条目，其中 `.dts/.dtsi` **105** 个 | `ls -1` 与 `ls *.dts *.dtsi` |
| `drivers/misc/mediatek/gpu/gpu_mali/mali_bifrost` | **8 个 DDK 版本目录**（mali-r14p0…r25p0） | `ls -1`，实际选用 `r25p0`（`CONFIG_MTK_GPU_VERSION`） |
| `drivers/misc/mediatek/imgsensor/src` | 12 项，其中 `mt6785/` 5 文件 | 实际 sensor 由 `CONFIG_CUSTOM_KERNEL_IMGSENSOR`（14 颗）决定，不是看 mt6785 目录 |
| `drivers/misc/mediatek/smi` | 24 项（含 `mt6785/`） | `ls -1` |
| `drivers/misc/mediatek/{dramc,emi,mmdvfs}` | 15 / 10 / 12 项 | `ls -1`，均在 `drivers/misc/mediatek/` **顶层**，不在 `base/power/` 下 |

## 1. 移植矩阵（45 项）

| # | 子系统 | 4.14 实现（路径 + 核心组件） | 4.19 参考 | 5.15 状态 | 设备匹配 | GKI 适配 | 闭源依赖 | 风险 | 优先级 | 证据 |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 ~ | CPU 启动 / SMP / PSCI | `arch/arm64/kernel/head.S`；`drivers/misc/mediatek/base/power/cpuhotplug/mtk_cpuhp_core.c`；`base/power/spm_v4/`（35 文件）；**CPU DVFS 在 `base/power/cpufreq_v1/src/mach/mt6785/mtk_cpufreq_platform.h`**；注意 `base/power/mt6785/` 只有 `mtk_gpufreq_core.c`／`mtk_picachu.c`（GPU 调频 + picachu，**不是** CPU 侧） | 同 SoC（rosemary MT6785 4.19），待 `refsrc.md` 对表回填 | PSCI 通用；**全树 mt6785 命中 0**，无 MT6785 SMP 胶水 [V] | begonia 专属 | IN | 无 | 高 | P0 | `ls base/power/mt6785/`=5 文件；`ls base/power/cpufreq_v1/src/mach/` 含 mt6785、`cpufreq_v2/src/mach/` 仅 mt6739；`CONFIG_MTK_CPU_FREQ=y` defcfg:1367；`CONFIG_MACH_MT6785=y` defcfg:388（`arch/arm64/Kconfig.platforms:110`）[V] |
| 2 ~ | 中断控制器 | **GICv3**：`mt6785.dts:404 compatible="arm,gic-v3"`、`drivers/irqchip/irq-gic-v3.c:1317 IRQCHIP_DECLARE(gic_v3,…)`；**无 ITS**（defcfg 无 `CONFIG_ARM_GIC_V3_ITS`）；**所有外设中断先过 MTK sysirq**：`mt6785.dts:32 interrupt-parent=<&sysirq>`、`:417-418 intpol-controller@0 "mediatek,mt6577-sysirq"`、`drivers/irqchip/irq-mtk-sysirq.c:242`、`CONFIG_MTK_SYSIRQ=y:4402`；modem CIRQ `irq-mtk-cirq.c:306`；EINT 在 `drivers/pinctrl/mediatek/mtk-eint.c` | — | **结论反转（[V]）**：`irq-gic-v3` 原生；且 **5.15 上游自带 `drivers/irqchip/irq-mtk-sysirq.c`**（`:235 IRQCHIP_DECLARE(mtk_sysirq, "mediatek,mt6577-sysirq")`）与 `irq-mtk-cirq.c`（`irqchip/Makefile:71 obj-$(CONFIG_ARCH_MEDIATEK) += ...`）⇒ **sysirq/cirq 无需移植**；但 GKI 求值后 `# CONFIG_ARCH_MEDIATEK is not set`（`/tmp/gki_res/.config:335`）⇒ 纯 GKI 镜像里没有它，仍须内建（见 §4.1-b/c）[V] | 通用（sysirq 为 MTK 通用） | IN（sysirq 必须内建，否则 dts 200+ 节点全要改直连 GIC） | 无 | 中（sysirq 上游已有，但需 `ARCH_MEDIATEK` 内建才生效 ⇒ 仍非纯 GKI） | P0 | 上述 defcfg/源码行 [V]；`irqchip/Makefile:65-66`、`irqchip/Kconfig:332 config MTK_SYSIRQ default y if ARCH_MEDIATEK` [V] |
| 3 ~ | 时钟控制器 | `drivers/clk/mediatek/clk-mt6785.c`(116K)、`clk-mt6785-pg.c`(160K)、`clk-mt6785-pg.h`、`clkchk-mt6785.c`、`clkdbg-mt6785.c`、`include/dt-bindings/clock/mt6785-clk.h`；另有**遗留 clkmgr 路径** `mt6785_clkmgr.c`（与 CCF 并存）；`CONFIG_COMMON_CLK_MT6785=y:3961`、`CONFIG_COMMON_CLK=y:3937`、`CONFIG_MTK_PLATFORM="mt6785":1302` | 同 SoC 可复用（rosemary 4.19） | **缺失 mt6785，但近亲齐全 [V]**：`clk-mt6765*.c`(7)、**`clk-mt6779*.c`(9)**、`clk-mt6797*`、mt8167/mt8183/mt8192/mt8516；**MT6779 与 MT6785 同代同架构，是最佳移植基底** | begonia 专属 | VM*（`clk_hw` 公共 API 可用，但 76 处导出需按 KMI 白名单核对） | 无 | 高 | P0 | `drivers/clk/mediatek/Kconfig:97-105`、`Makefile:14`；defcfg:388/3937/3961/1302 [V] |
| 4 ~ | pinctrl / GPIO | `drivers/pinctrl/mediatek/pinctrl-mt6785.c`(40K)、`pinctrl-mtk-mt6785.h`(48K)、`include/dt-bindings/pinctrl/mt6785-pinfunc.h`(60K)；EINT `mtk-eint.c`；`config PINCTRL_MT6785`（`Kconfig:163-168`，`depends on MACH_MT6785`、`select PINCTRL_MTK_PARIS`） | mt6765 同代模型（**注意 4.14 也没有 `pinctrl-mt6779.c`**，那是 5.15 新增） | **缺失 mt6785**；5.15 有 `pinctrl-mt6765.c`、**`pinctrl-mt6779.c`**、mt6797/mt8127/mt8135/mt8167/mt8173/mt8183/mt8192/mt8195/mt8365/mt8516 [V] | begonia 专属 | VM* | 无 | 高 | P0 | 上述文件与 Kconfig 行；`ls drivers/pinctrl/mediatek/` 无 mt6779 [V] |
| 5 ~ | 设备树 DTS/DTSI/DTB | `arch/arm64/boot/dts/mediatek/` **108 条目 / 105 个 dts+dtsi**：`mt6785.dts`(5654 行)、`begonia.dts`(20 行)、`begoniain.dts`、`begonia-mt6785.dtsi`(218)、`xiaomi-mt6785-common.dtsi`(548)、`cust_mt6785_{camera(549),msdc(199),touch_1080x2160(127)}.dtsi`、`novatek-nt36xxx-spi.dtsi`、`bat_setting/mt6785_battery_*.dtsi`。构建模型：`CONFIG_IMG_GZ_DTB=y:583` + `_APPENDED_KERNEL_IMAGE_NAME="Image.gz-dtb":585` + `_APPENDED_DTB_IMAGE_NAMES="mediatek/mt6785":586`（**mt6785.dtb 打底追加**），`CONFIG_BUILD_ARM64_DTB_OVERLAY_IMAGE=y:581` + `_DTB_OVERLAY_IMAGE_NAMES="mediatek/begonia":587`（**begonia.dtbo 叠加**；`begonia.dts` 仅 20 行、`xiaomi-mt6785-common.dtsi:14-15` 为 `/dts-v1/ + /plugin/`） | rosemary DTS 可参考但硬件（PMIC/存储/显示）不同 | **缺失 [V]**：5.15 `arch/arm64/boot/dts/mediatek/` 63 项，无 mt6785/begonia | begonia 专属 | IN（DTB 由 bootloader 加载，见 BOOT_CHAIN_ANALYSIS） | 无 | 高 | P0 | defcfg:581-587；`arch/arm64/Makefile:158`；`arch/arm64/boot/dts/mediatek/Makefile:11(dtb-y)`、`:15(dtbo)` [V] |
| 6 ⬆ | 电池 / 充电 | `drivers/power/supply/mediatek/`：**`battery_begonia/`(11 文件，`Makefile:30 obj-y += battery_begonia/`)** + **`charger_begonia/`(37 文件，`Makefile:44-45` GAUGE_VERSION=30 + MTK_CHARGER_BEGONIA)**；`mtk_charger.c:3899 {"mediatek,charger"}`、`mtk_chg_type_det.c:861 {"mediatek,mt-charger"}`、`mtk_dual_switch_charging.c`；副充电 `smb1351-charger.c`；MT6360 充电走 `CONFIG_MT6360_PMU_CHARGER=y:1349`。**v1 列的 `battery_common_fg_20.c`／`battery_meter.c` 属 GAUGE_VERSION 20 与 fallback 分支（`Makefile:49-54`），本配置不编译**；`subpmic/` 只有 mt6362，**无 mt6360** | 有同族实现 | **只有 `drivers/power/supply/mt6360_charger.c` [V]**；`drivers/power/supply/mediatek/` 整目录不存在 ⇒ 无 MTK 私有 charger/battery 框架 [V] | begonia 专属（充电策略/曲线） | VM | 充电参数/固件 | 高 | P0 | defcfg:2619 `MTK_CHARGER_BEGONIA=y`、:2621 **`# CONFIG_MTK_SMART_BATTERY is not set`**、:2622 `MTK_GAUGE_VERSION=30`、:2625 `MTK_CHARGER=y`、:1349-1354 MT6360 四项；`drivers/power/supply/mediatek/Makefile:30/37-48/49-54` [V] |
| 7 ⬆ | 存储 eMMC | **实际 host = `drivers/mmc/host/mediatek/ComboA/msdc.o`（vendor MSDC，**复合目标**：`sd.o`+`dbg.o`+`mtk_sd_misc.o`+`msdc_tune.o`+`msdc_partition.o`+`autok.o`+`mt6785/msdc_cust.o`+`mt6785/autok_dvfs.o`，`ComboA/Makefile:41-50`；`DT_COMPATIBLE_NAME="mediatek,msdc"`）**：`CONFIG_MMC_MTK_PRO=y:3578` → `drivers/mmc/host/Makefile:101 obj-$(CONFIG_MMC_MTK_PRO) += mediatek/` → `mediatek/Makefile:49 += ComboA/` → `ComboA/Makefile:41 += msdc.o`。**`mtk-sd.c` 在本 defconfig 下不编译**（`drivers/mmc/host/Makefile:25 obj-$(CONFIG_MMC_MTK) += mtk-sd.o` 而 `# CONFIG_MMC_MTK is not set:3591`）。相关开关：`MTK_EMMC_SUPPORT=y:3579`、`MTK_EMMC_CACHE=y:3580`、`MTK_EMMC_SUPPORT_OTP=y:3581`、`MTK_EMMC_HW_CQ=y:3583`、`# MTK_EMMC_CQ_SUPPORT is not set:3582`、`MMC_BLOCK_MINORS=32:3564`、`MMC_CRYPTO=y:3567`、`# CONFIG_MMC_SDHCI is not set:3585` | 同 SoC 4.19 也用 MSDC 分叉 | **`mtk-sd.c` 在 5.15 [V]**：`of_match` 含 mt8135/8173/8183/2701/2712/7622/8516/7620/**mt6779**（无 mt6785），已含 CQHCI 与 HS400 tune；**`MMC_MTK` 只依赖 `HAS_DMA`+`COMMON_CLK`（GKI 均 =y）⇒ 是唯一可 `=m` 直接进 fragment 的 MTK 驱动**。缺 MT6785 的 400MHz clksrc/OTP/cache/partition 特性 ⇒ 加 compatible + 补 dts 属性即可起步 | 通用 | IN | 无 | 中高（v1「中」上调） | P0 | 上述三级 Makefile 与 defcfg 行；`cust_mt6785_msdc.dtsi:15-40 &msdc0{host_function=<MSDC_EMMC>,non-removable,status="okay",8bit,hs400,clk_src=MSDC0_CLKSRC_400MHZ}` [V] |
| 8 = | USB3 DRD (MTU3) | `drivers/usb/mtu3/`(23 项，含 `mt6785/` 子目录与 `mtu3_dr_v2.c`、`mtu3_debugfs_v2.c`、`mtu3_plat_v2.c`)；PHY `drivers/phy/mediatek/{phy-mtk-mt6785.c,phy-mtk-tphy.c}`；`CONFIG_USB_MTU3=y`；dts `mtu3_0@11200000 "mediatek,mt6785-mtu3"`（`mt6785.dts:2608-2609`）、`xhci0 "mediatek,mt67xx-xhci"`（`:2627-2628`）、`extcon_usb "mediatek,extcon-usb"`（`:2639`） | 同 | `drivers/usb/mtu3/` 在 5.15 [V]（17 文件），**无 `*_v2.c` 变体**；compatible 仅 `"mediatek,mt8173-mtu3"`/`"mediatek,mtu3"`（`mtu3_plat.c:577-578`，**无 mt6785 串**）[V] | 通用 | VM* | 无 | 中 | P0 | 上述路径/行号 [V] |
| 9 ~ | Type-C / PD | `drivers/misc/mediatek/typec/` = `{tcpc, tcpc_begonia, dp, u3_switch, inc}`（5 子目录，含 begonia 专属 `tcpc_begonia/`）；PD 另由 `mt6360_pd.dtsi`（`mt6785.dts:5651` include）与 `drivers/misc/mediatek/pmic/mt6360/pmu` 提供；dts `tcpc_pd`（`:5400`）、`subpmic_pmu_eint mt6360`（`:5360`） | — | **无 MTK tcpc 目录 [V]**；但 `drivers/usb/typec/tcpm/` 有 `tcpm.c`、`tcpci.c`、**`tcpci_mt6360.c`**（MT6360 的 TCPCI 驱动）/`tcpci_rt1711h.c`/`fusb302.c`/`tcpci_maxim.c`/`wcove.c`，无 mt6370 | begonia 专属 | VM | PD 策略/固件 | 高 | P1 | `ls drivers/misc/mediatek/typec/`；mt6785.dts 行号 [V] |
| 10 ⬆ | 显示（**vendor fbdev，非 DRM**） | **`# CONFIG_DRM is not set:2974`** + `CONFIG_FB=y:2987` + `CONFIG_MTK_FB=y:1423` ⇒ `drivers/gpu/drm/mediatek/`(116 项／**59 个 .c**) 在本 defconfig 下**是死代码**。真实栈：`drivers/misc/mediatek/video/mt6785/videox/`(53 文件，入口 `mtkfb.c:3129 platform_driver_register(&mtkfb_driver)`、`mtk_disp_mgr.c:2053`、`primary_display.c`、`disp_lcm.c`、`disp_partial.c`、`disp_recovery.c`、`disp_pm_qos.c`) + `video/mt6785/dispsys/`(63 文件：`ddp_drv.c`、`ddp_ovl.c`、`ddp_rdma_ex.c`、`ddp_wdma_ex.c`、`ddp_dsi.c`、`ddp_m4u.c`、`ddp_clkmgr.c`、`ddp_pwm_mux.c`、`ddp_postmask.c`) + `drivers/misc/mediatek/ext_disp/` + `drivers/misc/mediatek/lcm/`(82 面板；`lcm/Makefile:26 LCM_LISTS := $(subst ",,$(CONFIG_CUSTOM_KERNEL_LCM))`；实绑面板 `nt35695_fhd_dsi_cmd_truly_rt5081.c:1665 .name="nt35695_fhd_dsi_cmd_truly_rt5081_drv"` 与 `xiaomi-mt6785-common.dtsi:34-35 lcmname` 一致，配置串 `CUSTOM_KERNEL_LCM`(:1421) 与实绑不一致属正常，由 dts/boot 择优)。背光：`CONFIG_MTK_LEDS=y:1730` + `leds/mt6785/mtk_leds.c`，`# CONFIG_LEDS_MTK_DISP is not set:1734`。**DSI PHY 无独立驱动**（`drivers/phy/mediatek/phy-mtk-mipi-dsi.c` 在 4.14 不存在；5.15 的 `mtk_mipi_tx` 只挂在 `drivers/gpu/drm/mediatek/Makefile:21`），由 `dispsys/ddp_dsi.c` 直接管寄存器 | — | `drivers/gpu/drm/mediatek/` 面向 mt2701/7623/2712/8167/8173/8183（mmsys 数据表）[V]；**无 mt6785 mmsys/ovl/rdma/dsc**，且 GKI 未开 DRM；4.14 的真实显示栈（vendor fbdev）在 5.15 **整体不存在** [V] | begonia 专属 | IN | 部分（DSC/DP 固件、panel 参数） | **极高**（v1「高」上调：不是「补 mt6785 支持」，而是「用 5.15 DRM 重写一套显示」或整体 vendor 化） | P0 | defcfg:2974/2987/1423/1420/1421/1730/1734；`ls drivers/gpu/drm/mediatek/*.c`=59 但 DRM 关闭；`ls video/mt6785/{videox,dispsys}`=53/63 [V] |
| 11 = | GPU (Mali-G76) | `drivers/misc/mediatek/gpu/gpu_mali/mali_bifrost/`（**ARM Bifrost DDK 内核态 kbase 源码在树**，8 个版本目录 r14p0…r25p0，本机选 r25p0）+ `ged/`、`gpu_bm/`、`hal/`；`CONFIG_MTK_GPU_SUPPORT=y:1869`、`CONFIG_MTK_GPU_VERSION="mali bifrost r25p0":1870` | — | 5.15 无 `drivers/gpu/arm`、无 MTK `ged`（全树 mt6785 命中 0）[V] | begonia 专属 | VM | **是**（ARM Mali DDK 许可 + MTK `ged` 私有接口；固件 `mali_kbase` 固件 blob） | 高 | P1 | defcfg:1869/1870；`ls gpu_mali/mali_bifrost/`=8 版本 [V] |
| 12 ⬆ | 触摸 IC 驱动 | **MTK 触摸框架整包未启用**：`# CONFIG_TOUCHSCREEN_MTK is not set:2191`、`# CONFIG_TOUCHSCREEN_FT5X26 is not set:2199`。真实：**① FocalTech `drivers/input/touchscreen/fts8719/`**（`CONFIG_TOUCHSCREEN_FTS=y:2211` → `Makefile:109 obj-$(CONFIG_TOUCHSCREEN_FTS) += fts8719/`，`fts8719/focaltech_core.c:2162 {.compatible="focaltech,fts"}`，编 `focaltech_core.o/ex_fun.o/ex_mode.o/gesture.o/esdcheck.o/point_report_check.o`）；**② Novatek `drivers/input/touchscreen/NT36672A/`**（`CONFIG_TOUCHSCREEN_NT36xxx_HOSTDL_SPI=y:2209` → `Makefile:112`，`nt36xxx.c:3022 {.compatible="novatek,NVT-ts-spi"}`，`CONFIG_TOUCHSCREEN_NVT_DEBUG_FS=y:2210`）。**陷阱**：`CONFIG_TOUCHSCREEN_FTS_DIRECTORY="focaltech_touch":2212` 只是 `fts8719/Kconfig:12` 定义的字符串符号，树内**无** `focaltech_touch/` 目录 | — | **无**（5.15 无 `fts8719/`、无 `NT36672A/`、无 `xiaomi_touch`/`xiaomi-spi-tp`）[V] | begonia 专属（双 IC 按批次） | VM | 触摸固件/对位参数 | 中 | P0 | defcfg 行号；`fts8719/`、`NT36672A/` 目录与 `Makefile:109/112` [V]。**注意**：dts 侧 `&ts_focal`（`begonia-mt6785.dtsi:71-79`）与 `&ts_novatek`（`novatek-nt36xxx-spi.dtsi:54-56`）**均 `status="ok"`**，本机实际装哪颗**需实机证据**（`/proc/bus/input/devices`、`dmesg` 里的 `fts8719`/`nt36xxx` 探测日志）——树内无法判定（NOT_FOUND） |
| 13 ~ | 音频 AFE | `sound/soc/mediatek/mt6785/`(19 文件：`mt6785-afe-{pcm,clk,gpio,control}.c`、`mt6785-dai-{adda,hostless,hw-gain,i2s,pcm,src,tdm}.c`、`mt6785-mt6359.c`、`mt6785-misc-control.c`、`mt6785-reg.h`) + `common/`；本 SoC 走**旧 machine driver**：`CONFIG_SND_SOC_MT6785=y:3109`、`SND_SOC_MT6785_MT6359=y:3110`、`# MTK_SND_SOC_NEW_ARCH is not set:3124`、`MTK_SND_SOC_CODEC=""`(:3120 空串)、`SND_SOC_MTK_SMART_PHONE=y:3106` | — | 5.15 `sound/soc/mediatek` 共 9 项（`common`+mt2701/6797/8173/8183/8192/8195+Kconfig+Makefile），**无 mt6785 AFE** [V] | begonia 专属 | IN | 部分（DSP 固件） | 高 | P1 | defcfg 行号；`ls sound/soc/mediatek/`=19 [V] |
| 14 = | 音频 codec | `sound/soc/codecs/mt6358.c`(256K)、`mt6359.c`(268K)；`CONFIG_SND_SOC_MT6359=y:3233` | 同 | `sound/soc/codecs/` 有 **`mt6358.c`、`mt6359.c`、`mt6359-accdet.c`** [V] ⇒ codec 与 accdet 可复用 | 通用 | VM* | 无 | 中 | P1 | defcfg:3233；两文件大小 [V] |
| 15 = | ADSP / SCP | `drivers/misc/mediatek/adsp/`(7 项，`common/`)、`drivers/misc/mediatek/scp/`(12 项，含 **`mt6785/`**)；音频侧 `sound/soc/mediatek/{scp_spk,scp_vow,audio_dsp}`；`CONFIG_AUDIO_DSP`(:3126)、`BTCVSD`(:3122) | — | **无**（5.15 无 adsp/scp 私有驱动）[V] | begonia 专属 | VM*（依赖 early load + 私有 DMA） | **是**（ADSP/SCP 固件） | 高 | P2 | `ls` 两目录；defcfg 行号 [V] |
| 16 ~ | Camera imgsensor | `imgsensor/src/mt6785/` **只放平台胶水**（`Makefile`、`camera_hw`、`seninf`、`imx519_mipi_raw`、`s5khm2sp_mipi_raw`）；本机实际 **14 颗**由 `CONFIG_CUSTOM_KERNEL_IMGSENSOR`(defcfg:1392) 决定：`s5kgw1sunny/ofilm、s5k3t2、s5k3t1sunny/ofilm、ov02a10af/beta/alpha、gc2375af/beta/alpha、gc5035、ov8856sunny/ofilm`（均在 `imgsensor/src/common/`）；`CONFIG_MTK_IMGSENSOR=y:1411`、`SPECIFY_IMGSENSOR=y:1412`、`CAM_CAL_DRV="BRCB032GWZ_3 GT24c32a cat24c16":1393` | — | **无**（5.15 无 `imgsensor/`、无 `cameraisp/`）[V] | begonia 专属 | VM | **是**（sensor 校准/PD 数据/OTP） | 高 | P2 | 上述路径与 defcfg 行 [V] |
| 17 = | Camera ISP | `drivers/misc/mediatek/cameraisp/` **13 项**（`dip`、`dpe`、`fdvt`、`mfb`、`owe`、`rsc`、`src`、`tsf`、`wpe`、`mt6873`、`mt6885`、`inc`）；mt6785 走共用 + `src/` 平台层 | — | **无**（5.15 无 `drivers/misc/mediatek/cameraisp`）[V] | begonia 专属 | IN | **是**（ISP 固件 + HAL 约定） | 高 | P2 | `ls drivers/misc/mediatek/cameraisp/`=13 [V] |
| 18 = | 视频编解码 | `drivers/misc/mediatek/videocodec/` **9 项**（`mt6739`、`mt6765`、`mt6771`、`mt6885` + `videocodec_kernel.c/h`、`include`），**无 mt6785 目录**（共用其他 SoC 变体）；`drivers/media/platform/mtk-vcodec/` 35 项 | — | 5.15 有 `drivers/media/platform/mtk-vcodec`（上游化，结构/ioctl 与 vendor 不同）[V]；**无 `videocodec/mt6785`** | 通用 | VM | **是**（VPU 固件、用户态 vcodec 库 ioctl） | 高 | P2 | `ls` 两目录 [V] |
| 19 ⬆ | WiFi / BT / 连接 | `drivers/misc/mediatek/connectivity/{bt,common,fmradio,gps,wlan}`（**无** btif/conn_md/conninfra 子目录）；BT 走 SoC 内置 **BTIF**：`drivers/misc/mediatek/btif/common/mtk_btif.c:222 {"mediatek,btif"}`，dts `btif@1100c000`（`mt6785.dts:2497`）；`conn_md` 在 `drivers/misc/mediatek/conn_md`（顶层）；**树内无 `conninfra`**（4.19+/5.15 概念）；WLAN 栈 `connectivity/wlan/core/gen4m/`（含 `chips/{connac,connac2x2,mt7663,mt7668,mt7961,soc3_0}`）。芯片家族：`CONFIG_MTK_COMBO_CHIP_CONSYS_6785=y:1551`、`MTK_COMBO_CHIP="CONSYS_6785":1557`、`MTK_COMBO_BT=y:1560`、`MTK_COMBO_GPS=y:1562`、`MTK_COMBO_WIFI=y:1563`；**`mt7663`/`mt7668` 子目录存在但未选**（:1535/:1536）。**WLAN 是 built-in 而非 out-of-tree ko**：`CONFIG_WLAN_DRV_BUILD_IN=y:1579` + `CONFIG_WLAN=y:2065` + `WLAN_VENDOR_MEDIATEK=y:2081` | — | **无**（5.15 无 `connectivity/`、无 `btif`/`conn_md`）[V] | begonia 专属（CONSYS_6785 单芯片方案） | VM | **是**（WLAN/BT 固件、NV、wmt 用户态） | 高 | P1 | 上述 defcfg 行；`ls connectivity/*`；`mtk_btif.c:222` [V] |
| 20 = | Modem / CCCI | `drivers/misc/mediatek/{ccci_util(16),eccci(28),ccmni(4),mddp(6)}`；dts 侧为 `md_*` 节点族：`md_ccif0-4`（`mt6785.dts:1329-1373`）、`md_config@80000000`（`:4236`）、`md_uart0/1/2`、`md_gpt`、`md_cirq`、`md_debug1-3`、`md_topsm`、`md_rgu`、`md_eint`、`md_clkctl`、`md_pcm`、`md_elm`、`md_soe` 等 30+ 节点（`:4236-4643`） | — | **无**（5.15 无 `ccci_util`/`eccci`/`ccmni`/`mddp`）[V] | begonia 专属 | VM | **是**（modem 镜像/NVRAM，由 MD 侧提供） | 高 | P2 | `ls` 四目录；mt6785.dts 行号 [V] |
| 21 ~ | 热管理 | `drivers/thermal/` **19 项**；`drivers/thermal/mtk_thermal.c`(24K)；`drivers/misc/mediatek/thermal/common/` **9 项**（`ap_thermal_limit.c`、`coolers`、`inc`、`mtk_change_policy.c`、`mtk_thermal_dummy.c`、`mtk_thermal_platform.c`、`mtk_thermal_timer.c`、`thermal_zones`）；dts `tboard_thermistor1-3`（`mt6785.dts:2431/2437/2443`）、`thermal_message`（`:5422`）、`md_auxadc`（`:734`） | — | `drivers/thermal/mtk_thermal.c` 在 5.15 [V]（`drivers/thermal/Kconfig:404` tristate，`depends on ARCH_MEDIATEK 或 COMPILE_TEST` + `NVMEM` + `RESET_CONTROLLER`）；但无 MT6785 efuse 系数/zone 组合 [V] | begonia 专属 | IN | 无 | 中 | P1 | `ls drivers/thermal/`=19、`ls thermal/common/`=9 [V] |
| 22 ~ | PMIC MFD / PMIC wrap | **树内没有 `mt6359-core.c`**：mt6359 由 `drivers/mfd/mt6358-core.c` 兼管（`:28 #include <linux/mfd/mt6359/irq.h>`、`:31 <linux/mfd/mt6359p/irq.h>`；另有 `mt6358-misc.c`、`mt635x-ot-debug.c`、`mt6397-core.c`、`mt6362-core.c`）；vendor 侧 `drivers/misc/mediatek/pmic/`(13 项，含 `mt6359/`、`mt6359p/`、`mt6360/`)；wrap `drivers/soc/mediatek/mtk-pmic-wrap.c`（`:1098 mt6785_regs`、`:3778 pwrap_mt6785`、`:3934 {"mediatek,mt6785-pwrap"}`）；`CONFIG_MTK_PMIC_NEW_ARCH=y:1333`、`MTK_PMIC_COMMON=y:1334`、`MTK_PMIC_CHIP_MT6359=y:1340` | — | 5.15 `drivers/mfd/` = `mt6358-irq.c`、`mt6360-core.c`、`mt6397-core.c`、`mt6397-irq.c` [V]；**无独立 mt6359 mfd**（4.14 也没有，由 `mt6358-core.c:28/31` 兼管）⇒ 沿用 mt6358 路径，需实测寄存器差异 | 通用 | IN | 无 | 中 | P0 | `ls drivers/mfd/`=6 文件；`mt6358-core.c:28/31`；defcfg:1333/1334/1340；`mt-pmic-wrap.c` 行号 [V] |
| 23 = | Regulator | `drivers/regulator/{mt6358-regulator.c, mt6359-regulator.c, mt6359p-regulator.c, mt6315-regulator.c}`；**4.14 无 `mt6360-regulator.c`** | 同 | `drivers/regulator/` 有 **mt6358/mt6359/mt6360/mt6311/mt6315/mt6323/mt6380/mt6397**-regulator.c [V] ⇒ **此处 5.15 优于 4.14**（4.14 无 mt6360-regulator） | 通用 | VM* | 无 | 低 | P0 | `ls drivers/regulator/` 无 mt6360 [V] |
| 24 = | RTC | `drivers/rtc/rtc-mt6397.c`(28K) | 同 | 在 5.15 [V] | 通用 | VM* | 无 | 低 | P1 | 文件大小 [V] |
| 25 = | Watchdog | `drivers/watchdog/mtk_wdt.c`(20K) | 同 | 在 5.15 [V] | 通用 | VM* | 无 | 低 | P1 | 文件大小 [V] |
| 26 = | I2C / SPI | `drivers/i2c/busses/i2c-mt65xx.c`(24K)、`drivers/spi/spi-mt65xx.c`(32K)；dts `i2c0-9`（`mt6785.dts:2125-2303`）、`spi0-7`（`:2335-2412`） | 同 | `i2c-mt65xx.c`、`spi-mt65xx.c` 均在 5.15 [V]（GKI 求值后 `I2C=y`） | 通用 | VM* | 无 | 低 | P0 | 文件与行号 [V] |
| 27 ⬆ | IOMMU / M4U | **没有 SMMU，用的是 vendor m4u**：`# CONFIG_ARM_SMMU is not set:4004`、`# CONFIG_ARM_SMMU_V3 is not set:4005`、`# CONFIG_MTK_IOMMU_V2 is not set:4006` ⇒ `drivers/iommu/mtk_iommu_v2.c` **不编译**；实际 `CONFIG_MTK_M4U=y:1673`（`drivers/misc/mediatek/m4u/Kconfig:1 config MTK_M4U default y`）。**vendor m4u 3.2 用与上游同名 compatible 抢注节点**：`drivers/misc/mediatek/m4u/3.2/m4u.c:2081,2088 {.compatible="mediatek,iommu_v0"}`（`drivers/iommu/mtk_iommu_v2.c:4712` 同名条目因未配置不参与）；`pseudo_m4u/pseudo_m4u_v2.c:75/80`（`mt-pseudo_m4u`／`-port`）、`:3632 of_find_compatible_node("mediatek,iommu_v0")`、`:3917/:3923 platform_driver_register`。port 表：`m4u/mt6785/{m4u.h,m4u_hw.c,h,m4u_port.h,m4u_priv.h,m4u_reg.h,m4u_platform.h,tz_m4u.h}` + `m4u/3.2/{m4u.c,m4u_mva.c,m4u_pgtable.c,m4u_sec_gp.c}`。dts：`mt6785.dts:850 "mediatek,iommu_v0"`、`:869 "mediatek,sec_m4u0"`、`:874 ion iommu(iommus=<&iommu0 M4U_PORT_DISP_RDMA0>)`、`:880 "mediatek,mt-pseudo_m4u"`、`:885/900/920/938/963/995 "-port"` | — | 5.15 `drivers/iommu/` 仅 `mtk_iommu.c`/`mtk_iommu.h`/`mtk_iommu_v1.c`（**无 v2**）[V]（`Makefile:17-18`）；`MTK_IOMMU` 依赖 `ARCH_MEDIATEK 或 COMPILE_TEST` 且 `select MTK_SMI`，而 GKI 求值后 `ARCH_MEDIATEK` **not set** ⇒ 纯 GKI 下连符号都不可见；无 mt6785 larb/port 表、无 vendor m4u 增强 [V] | begonia 专属 | IN（与 display/camera/vcodec 私有 API 强耦合，必须同一编译单元） | 无 | 高 | P0 | 上述 Kconfig/defcfg/源码行 [V]。另：`CONFIG_MTK_SMI=y:4076`、`MTK_SMI_EXT=y:1419` 是本项前置（见 #39） |
| 28 = | CMDQ / 邮箱 | `drivers/mailbox/mtk-cmdq-mailbox.c`(60K) 与 vendor `drivers/misc/mediatek/cmdq/{v2,v3,mailbox,mdp_sync,kernel-headers}` 并存；dts `gce_mbox`（`mt6785.dts:1905`）、`gce_mbox_svp`（`:1926`） | 同 | `drivers/mailbox/mtk-cmdq-mailbox.c` 在 5.15 [V]；但 MTK 私有 `cmdq` 用户（显示/相机）在 4.14 依赖私有 ioctl，5.15 无 vendor `cmdq/` | 通用 | VM* | 无 | 中 | P1 | 文件与目录/行号 [V] |
| 29 ⬆ | DVFS / cpufreq / EEM | **`base/power/mt6785/` 只有 GPU 侧**（`mtk_gpufreq_core.c`、`mtk_picachu.c`）；**CPU DVFS 在 `base/power/cpufreq_v1/src/mach/mt6785/`**（`cpufreq_v1/src/mach/` 含 mt6765…mt6893；`cpufreq_v2/src/mach/` 只有 `mt6739` ⇒ MT6785 属 V1 代）；`CONFIG_MTK_CPU_FREQ=y:1367`；`drivers/cpufreq/mediatek-cpufreq.c` 在树内但**不是**本 SoC 实际路径；**`mtk_cpufreq_v2` 目录不存在**（v1 笔误）；EEM：`base/power/eem_v2/`(10)、`ptp3_v1/`、`upower_v2/`（含 `mtk_unified_power_mt6785.h`）、`udi_v2/`（含 `mtk_udi_mt6785.h`） | — | 5.15 有 `mediatek-cpufreq.c`/`mediatek-cpufreq-hw.c` [V]，但无 MT6785 OPP/EEM 数据（全树 mt6785 命中 0）[V] | begonia 专属 | IN | 无 | 高 | P1 | `ls` 三处；defcfg:1367/1302 [V] |
| 30 ⬆ | 睡眠 / SPM / DRAM | `base/power/spm_v4/`(35 文件)、`clkbuf_v1/`、`dcm_v1/`、`eem_v2/`；**`dramc`(15) 与 `emi`(10) 是 `drivers/misc/mediatek/` 顶层目录，不在 `base/power/` 下**；`mmdvfs`(12) 同为顶层（`smi/mmtc` 侧另有 `mmdvfs_config_mt6785.h`）；dvfsrc 在 `base/power/dvfsrc/`（见 #40） | — | **无**（5.15 无 SPM/DRAMC/EMI 私有实现）[V] | begonia 专属 | IN | 固件系数 | 高 | P2 | `ls drivers/misc/mediatek/{dramc,emi,mmdvfs}`=15/10/12；`ls base/power/`=46 [V] |
| 31 = | TEE / MASP / DEVAPC | `drivers/misc/mediatek/{masp(3),devapc(20),trusted_mem(21),tee_sanity(5),mtee(24)}`；**是 MicroTRUST 不是 Trustonic**：`CONFIG_MICROTRUST_TEE_SUPPORT=y:1600`、`MICROTRUST_TEE_VERSION="300":1601`、`MTK_TEE_GP_SUPPORT=y:1598`、`MTK_TEE_SANITY=y:1637`、`# CONFIG_TRUSTONIC_TEE_SUPPORT is not set:1599` | — | **无**（5.15 无 `masp`/`devapc`/`mtee`）[V] | begonia 专属 | VM | **是**（TEE 固件 + trustzone） | 高 | P2 | 目录计数与 defcfg 行 [V] |
| 32 ~ | 传感器 hub | `drivers/misc/mediatek/sensors-1.0/`(16 项：`accelerometer`、`accelgyro`、`alsps`、`magnetometer`、`gyroscope`、`barometer`、`step_counter`、`sensorfusion`、`situation`、`sensorHub`…)。**hub 本体在内核**：`sensors-1.0/sensorHub/{SCP_nanoHub,SCP_power_monitor,inc_v1}`，`CONFIG_CUSTOM_KERNEL_SENSORHUB=y:1522`、`MTK_SENSOR_SUPPORT=y:1452`、`ARCHITECTURE="1.0":1453`、`SENSOR_FUSION=y:1484`、`SITUATION=y:1506` ⇒ 内核侧存在，但**仍需用户态 HAL**（SCP 固件 + MTK sensor HAL），不是「最好在用户态」的纯用户态方案 | — | **无**（5.15 无 `sensors-1.0`/`sensorHub`）[V] | begonia 专属 | VM | **是**（sensorhub 固件/校准） | 高 | P2 | defcfg 行号；`ls sensors-1.0/sensorHub/` [V] |
| 33 ⬆ | 按键 / 耳机检测 | **`keypad/` 目录不存在**：按键在 `drivers/input/keyboard/mtk_pmic_keys.c` + `mediatek/`，`CONFIG_KEYBOARD_MTK=y:2152`、`# CONFIG_KEYBOARD_MTK_PMIC is not set:2161`；耳机/ACC：`drivers/misc/mediatek/accdet/`(6 文件) + dts `accdet "mediatek,pmic-accdet"`（`mt6785.dts:4378-4379`）、`xiaomi-mt6785-common.dtsi:154-180 &accdet`（四键阈值） | — | 5.15 无 `mtk-kpd.c`、无 accdet 驱动；但 `mt6359-accdet.c` 在 `sound/soc/codecs/` [V] | begonia 专属 | VM | 无 | 中 | P1 | `find drivers/misc/mediatek -name keypad` 空；`ls drivers/input/keyboard/`；defcfg 行号 [V] |
| 34 ⬆ | 早期启动 / boot 参数 / 诊断 | **`lk/` 目录不存在**（v1 笔误）。实际：`drivers/misc/mediatek/boot/`(4)、`boot_reason/`(3)、`ram_console/`(5：`desc`、`mtk_ram_console.c`、`ram_console.h`)、`mtprintk/`(4)、`systracker/`(17)、`aee/{aed,common,mrdump}`；bootloader 交互见 `BOOT_CHAIN_ANALYSIS`；dts `chosen` 带 `atag,videolfb-*`（`xiaomi-mt6785-common.dtsi:24-36`）、`mt6785.dts:38 bootargs` | — | **无**（5.15 无 `ram_console`/`aee`/`mtprintk`/`systracker`）[V] | begonia 专属 | IN（bootloader 契约） | bootloader 契约 | 高 | P0 | `ls` 各目录；`find ... -maxdepth 1 -name lk` 空 [V] |
| 35 = | Binder / PSI / EROFS | 4.14 靠回移植：Binder **proto 8**（`include/uapi/linux/android/binder.h:243`）、`BINDER_TYPE_PTR`（`binder.c:1993/2053/2291/3752`）、freeze（`binder.c:5976/6024`、`binder_ioctl_freeze:5777`、`binder_internal.h:291/467`）、oneway spam（`binder.c:3834`、`binder_alloc.c:441-466/553-560`）、`sender_euid`（`binder.c:3429/5130`）、binderfs stats（`binderfs.c:57/64/309/347`）；PSI `kernel/sched/psi.c:1163 psi_trigger_create`、`init/Kconfig:496`、`CONFIG_PSI=y:113`；EROFS 是 **6.x 代回移植**（`fs/erofs/{pcpubuf.c,tagptr.h,zmap.c,zdata.c,zpvec.h}`、`erofs_fs.h:19-25` 含 `LZ4_0PADDING/COMPR_CFGS/BIG_PCLUSTER`、`decompressor.c:11 LZ4_DISTANCE_MAX/231 LZ4_decompress_safe_partial`；`EROFS_FS=y:4452`+ZIP/PCPU_KTHREAD/HIPRI 均 =y）。**小米私有**：`binder.c:813-829` 插了 `trace_android_vh_binder_priority_skip` | — | 5.15 全部原生 [V]：binder `BINDER_FREEZE`（uapi `binder.h:303`；`binder.c:5770/5969/6017`）、`PSI`（`init/Kconfig:634`，GKI=y）、EROFS（`fs/erofs/` 22 文件，GKI 已开 ZIP+PCPU_KTHREAD+HIPRI）；**但小米的 binder_prio hook 需在 5.15 重挂**：5.15 `vendor_hooks.c` 导出 **324 个** `android_vh_*`，binder 类仅 `transaction_init/priority_skip/set_priority/restore_priority/wakeup_ilocked`，**Millet 用的 `alloc_new_buf_locked/reply/trans/preset/wait_for_work/new_ref/del_ref/print_transaction_info` 上游没有，需自加** | 通用 | IN | 无 | 低（小米 hook 除外：中） | P0 | 上述行号 [V] |
| 36 ~ | F2FS | `fs/f2fs/` 含 `compress.c`(36K)，但 **`compr.c`（压缩后端框架）不存在**，且 `# CONFIG_F2FS_FS_COMPRESSION is not set:4503` ⇒ **4.14 不可用压缩**；`CONFIG_F2FS_FS=y:4495`、`F2FS_CHECK_FS` 未设 | 同 | 5.15 `fs/f2fs` 31 文件含 `compress.c`（**仍无 `compr.c`**），`F2FS_FS_COMPRESSION`（`fs/f2fs/Kconfig:95`）GKI 求值 **=y**（`/tmp/gki_res/.config:6088`）[V] | 通用 | VM* | 无 | 低 | P1 | `ls fs/f2fs/`；defcfg:4495/4503 [V] |
| 37 ⬆ | KernelSU / SUSFS | **实为 KernelSU v0.9.5 + SUSFS v1.5.5**（不是公告的 ReSukiSU 4.1.0 / SUSFS 2.2.0）：`include/linux/susfs.h:11 #define SUSFS_VERSION "v1.5.5"`；`fs/susfs.c`(992 行)、`include/linux/{susfs.h,susfs_def.h}` 均为 **untracked 工作树文件**；`drivers/kernelsu` 是**已提交的符号链接 blob**（`120000 blob` → `../KernelSU/kernel`），被指向的 `KernelSU/` 目录本身 **untracked**（KernelSU git tag v0.9.5 / `b766b98513b5` / 2024-05-29）。`# CONFIG_KPROBES is not set` ⇒ **manual hook**：`fs/exec.c:1886-1902`、`fs/open.c:362-377`、`fs/stat.c:184-195`、`fs/read_write.c:432-442`、`drivers/input/input.c:470-481`；SUSFS 15 个 Kconfig 符号在 `drivers/kernelsu/Kconfig:19-149`，**无 `SUS_SU` 符号**，`fs/sus_su.c` 未被 `fs/Makefile:18` 引用（死代码）；`origin/Suzaku-bka` 发布线**完全不含** KSU/SUSFS | — | 5.15 树内**无** `drivers/kernelsu`、`fs/susfs.c`（`ls` 不存在）[V] ⇒ 必须外挂；5.15 版 KSU/SUSFS 存在（sukisu/ksun 分支），但 SUSFS 的 `fs/*` 钩子点需按 5.15 重写 | 通用 | IN | 无 | 中 | 后置 | 上述路径/符号；`git ls-tree HEAD drivers/kernelsu` = `120000 blob` [V] |
| 38 ⬆ | 小米 Millet / 性能补丁 | 源码在树：`drivers/mihw/`(3 项：`Kconfig`、`Makefile`、`millet/`)、`drivers/mihw/millet/`(12 项：`millet_core.c`、`millet_binder.c`、`millet_pkg.c`、`millet_hs.c`、`millet_sig.c`、`binder_gki.c`、`oem_cgroup.c`、`uapi/`)；`binder_gki.c:263-267` 注册 5 个 `android_vh_binder_*`，`millet_sig.c:75` 注册 `android_vh_do_send_sig_info`。**但 `CONFIG_MIHW` 在 begonia_user_defconfig 命中 0**（`drivers/Makefile:190 obj-$(CONFIG_MIHW) += mihw/`、`init/Kconfig:307 config MIHW`；`stock_defconfig:52 CONFIG_MIHW=y` 被 begonia 版删除）⇒ **现役内核不编译 Millet**；若要复刻还需 7 个 `CONFIG_MILLET_*` | — | **无**（5.15 无 `drivers/mihw`）；且 `init/Kconfig:307 config MIHW` 是 4.14 vendor 符号，5.15 无此定义 [V] | 小米通用 | VM | 无（源码在树内） | 中 | 后置 | `grep -c MIHW` = 0 / 1；`ls drivers/mihw/`；`init/Kconfig:307` [V] |
| 39 ＋ | **SMI / LARB（总线互连）** | `drivers/misc/mediatek/smi/`(24 项：`smi_drv.c`、`smi_reg.h`、`smi_public.h`、`smi_pmqos.h`、`smi_conf_dbg.h`、`mmdvfs_mgr*.c`、`mmdvfs_config_mt6785.h`、`mt6785/`)；`CONFIG_MTK_SMI=y:4076`、`MTK_SMI_EXT=y:1419`；dts 24 个 `smi_larb`/`smi_common` 节点：`smi_larb0/1`（`mt6785.dts:3145/3154`）、`smi_larb2`（`:3528`）、`larb3`（`:3569`）、`larb4/5`（`:3633/3642`）、`larb6/7`（`:3987/3996`）、`larb8-11`（`:3774-3789`）、`smi_common`（`:3806` 附近） | — | **无**（5.15 只有 `drivers/memory/mtk-smi.c`，无 vendor `smi/` 的 larb 表与 `smi_pmqos`）[V]；`MTK_IOMMU` 的 `select MTK_SMI` 依赖它 | begonia 专属 | IN | 无 | 中高 | P1（显示/相机/vcodec 的前置，必须先于它们） | 上述路径与 dts 行号；defcfg:4076/1419 [V] |
| 40 ＋ | **DVFSRC（动态调压/带宽投票）** | `drivers/misc/mediatek/base/power/dvfsrc/`；dts `dvfsrc`（`mt6785.dts:675`）；上游式 `drivers/devfreq/helio-dvfsrc-v3/` 的 OPP 表**只有 mt6853/mt6885/mt6893**（无 mt6785） | — | 5.15 有 `drivers/devfreq/helio-dvfsrc*` 框架 [V]，**无 mt6785 OPP 表**（只有 mt6853/mt6885/mt6893）[V] | begonia 专属 | IN+VM | 无 | 中（工作量小但易漏，漏则 DDR/带宽投票失效） | P1 | `ls base/power/dvfsrc/`；`ls drivers/devfreq/helio-dvfsrc-v3/`；`mt6785.dts:675` [V] |
| 41 ＋ | **调度 / EAS / 性能追踪** | `drivers/misc/mediatek/{sched,met_drv,perf,performance}/`；`base/power/{hps_v1,ppm_v3,eem_v2,cm_mgr_v1,ses_v1}`；`CONFIG_MTK_SCHED_INTEROP=y:1751`、`MTK_SCHED_EAS_POWER_SUPPORT=y:1757`、`# MTK_PERF_OBSERVER is not set:1819`、`# MTK_PERF_TRACKER is not set:1831`、`# MTK_SCHED_MONITOR is not set:1845` | — | 5.15 有通用 EAS [V]，**无 MTK 私有调参与 met/perf 追踪**（无 `drivers/misc/mediatek/sched`）[V] | begonia 专属（性能/功耗调优） | IN+VM | 无 | 中 | P1（影响功耗与游戏性能，不阻塞 bring-up） | `ls` 各目录；defcfg 行号 [V] |
| 42 ＋ | **小米触摸/指纹特性层** | 传输层：`drivers/input/touchscreen/xiaomi-spi-tp/spi-xiaomi-tp.c`，`CONFIG_XIAOMI_SPI_TOUCH=y:2206`，dts `spi5/touch_spi@0 "xiaomi,spi-for-tp"`（`begonia-mt6785.dtsi:60-69`）；特性层：`drivers/input/touchscreen/xiaomi/xiaomi_touch.c`，`CONFIG_TOUCHSCREEN_XIAOMI_TOUCHFEATURE=y:2208`、`TOUCHSCREEN_PROPERTIES=y:2213`、`# CONFIG_TOUCHSCREEN_FOD is not set:2207`，dts `&xiaomi_touch "xiaomi-touch"`（`:104-108`）；指纹：`drivers/input/fingerprint/`（goodix 等）+ dts `spi0 goodix_fp "goodix,goodix-fp"`（`:9-19`）、`goodix_fp` 节点（`mt6785.dts:4401`）；`CONFIG_GOODIX_GTX8=y` 系列（defcfg:2272-2275） | — | **无**（5.15 无 `xiaomi_touch`/`xiaomi-spi-tp`/`fingerprint`）[V] | 小米通用 | VM | 触摸/指纹固件、厂商 HAL 约定 | 中 | P1 | 上述路径/defcfg/dts 行号 [V] |
| 43 ＋ | **存储加密 / verity / fscrypt** | `CONFIG_MMC_CRYPTO=y:3567`、`SCSI_UFS_CRYPTO=y:1969`、`DM_VERITY=y:2000` + `DM_VERITY_FEC=y:2001`、`EXT4_FS`/`F2FS_FS_ENCRYPTION`、`SECURITY_SELINUX=y:4906`（实际要求见 fstab/vbmeta） | 同 | 5.15 全部原生 [V]：`FS_ENCRYPTION`/`SECURITY_SELINUX`/`DM_VERITY`/`BLK_INLINE_ENCRYPTION` 在 GKI 均 y（`gki_defconfig:116-117/607-608`） | 通用 | IN | 无 | 高（配置/dts 不对齐会直接起不来，属 bring-up 阻塞项） | P0 | defcfg 行号 [V] |
| 44 ＋ | **UART / APDMA** | 8250：`drivers/tty/serial/8250/8250_mtk.c`；dts`apuart0/1`（`mt6785.dts:2091/2102`）、`apdma@11002000`（`:2075`）。**4.14 无 `drivers/dma/mediatek/mtk-uart-apdma.c`**：apdma 只作时钟门 `infra_apdma`（`clk-mt6785.c:1902/2135`）与 vendor `drivers/misc/mediatek/uart/mt6739/platform_uart.c:211 get_apdma_uart0_base()` | 同 | 5.15 有 `8250_mtk` [V]；APDMA：5.15 `drivers/dma/mediatek/` **也没有** `mtk-uart-apdma.c`（与 4.14 相同）[V] | 通用 | IN | 无 | 低（无 DMA 时 FIFO/中断仍可工作，earlycon 可用） | P0（第一优先调试通道） | `grep -rn apdma drivers/` 仅命中时钟名与 vendor uart；mt6785.dts 行号 [V] |
| 45 ＋ | **MTK 调试/诊断面** | `drivers/misc/mediatek/mtprintk/`(4)、`ram_console/`(5)、`boot_reason/`(3)、`systracker/`(17)、`aee/{aed,common,mrdump}`；`drivers/misc/mediatek/systracker` 负责 bus hang/capture | — | **无**（5.15 无 `mtprintk`/`ram_console`/`aee`/`systracker`）[V] | begonia 专属 | IN（纯内存/寄存器操作，依赖 bootloader 约定） | bootloader 契约 | 中（无它则「起不来」类问题无法定位） | P1 | `ls` 各目录 [V] |

> 行数 **45**（v1 为 38，＋7）。新增行建议合并位置：#39 SMI 插到 #10 显示之前；#40 DVFSRC 紧随 #29/#30；#41 调度并入 #1 之后；#42 紧随 #12；#43 紧随 #7；#44 放到 #1 之前（第一优先）；#45 放到 #34 之后。为便于逐行 diff，此处保留追加编号。

## 2. 分类结论（按 v2 修正）

### 2.1 可以按「加 DT/加兼容串」复用的（5.15 原生已有）
`mtu3`+`xhci-mtk`（需带 v2 变体）、`i2c-mt65xx`、`spi-mt65xx`、`mtk_wdt`、`rtc-mt6397`、`mtk-efuse`、`mtk-cmdq-mailbox`、`mt6358/mt6359/... regulator`、`mt6358/mt6359 codec`、`mtk_thermal`（需补 efuse 系数）、`8250_mtk`、`timer-mediatek`、`fs/erofs`、`fs/f2fs`、`binder`、`psi`。
**注意**：v1 把 `mtk-sd.c` 列在此处是错的（见 #7），v2 已移到 §2.2。

**v2.1 新增（真树确认在 5.15 树内）**：`irq-mtk-sysirq`/`irq-mtk-cirq`（§4.1-b）、`mtk_thermal.c`、`mt6358/6359/6360/6311/6315/6323/6380/6397-regulator`、`sound/soc/codecs/mt6359.c` 与 `mt6359-accdet.c`、`usb/typec/tcpm/tcpci_mt6360.c`、`mtk-cmdq-mailbox`、`rtc-mt6397`、`mtk_wdt`、`8250_mtk`、`mtk-sd.c`（唯一可 `=m` 的 MTK 驱动）。

### 2.2 必须新写/移植（5.15 完全缺失且 SoC 专属）
`clk-mt6785` 全套、`pinctrl-mt6785`、`mt6785.dts`+`begonia*`、~~`irq-mtk-sysirq`~~（**v2.1 修正：5.15 上游已自带**，`ARCH_MEDIATEK=y` 即编译，见 §4.1-b）、**MTK 显示 fbdev 栈或新写 DRM**（`video/mt6785` 131 文件 + `ext_disp` + `lcm`）、**vendor m4u 3.2 + mt6785 port 表**、**SMI/LARB**、MTK `base/power`（SPM/CPUFreq v1/EEM/DVFSRC）、**eMMC MSDC 分叉（ComboA）**、MTK Type-C/PD、`mt6785` 音频 AFE、`accdet`/`mtk_pmic_keys`、charger/battery 私有框架、`ccci`、`connectivity`、Millet（若要）。

### 2.3 无法简单模块化 / 依赖闭源
- **Mali GPU**：ARM DDK(kbase) 编译为 vendor module + 适配 MTK `ged`。
- **相机 ISP / imgsensor**、**ADSP/SCP**、**TEE(MicroTRUST/MASP)**、**sensor hub(SCP_nanoHub)**、**modem(ccci)**、**wlan/gen4m**：源码在 4.14 树内，但运行依赖闭源固件与用户态 HAL 约定。
- **Video codec**：4.14 树内**没有** `videocodec/mt6785` 目录，共用其他 SoC 变体 ⇒ 与 MTK 用户态 vcodec 库强耦合。
- **m4u/display/camera 之间的私有 API**（`M4U_PORT_*`、`ddp_m4u.c`、cmdq 私有 ioctl）：必须在同一编译单元，无法用 KMI 表达。

### 2.4 早期启动必须可用的组件（顺序按依赖重排）
**UART/earlycon（#44）→ PMIC wrap + regulator（#22/#23）→ GIC + sysirq（#2）→ pinctrl（#4）+ clk（#3）→ eMMC/ComboA（#7）→ 存储加密/verity 对齐（#43）→ SPM/DVFS 最小集（#30/#29）→ USB（#8）→ 显示（#10）→ 触摸（#12/#42）→ 音频（#13）→ 连接/相机/GPU（#19/#17/#11）**。DTB 内容（`chosen`/`bootargs`/`lcmname`）由 bootloader 读取，须与 `BOOT_CHAIN_ANALYSIS` 一致。

## 3. 与 GKI 规范的冲突点（v2 补强）

1. **[V] `drivers/misc/mediatek/`（4.14 侧 138 条目）在 5.15 GKI 树中整体不存在**（真树 `drivers/misc` = 65 项，`ls drivers/misc/mediatek` 报 No such file）⇒ 只能走 vendor module（Kleaf/DDK）或非标准内核。
2. **[V] 公共注册符号在 5.15 已导出**（`clk_register`/`clk_hw_register`/`devm_clk_hw_register`、`pinctrl_register*`、`iommu_device_register`；真树已复核）⇒ 纯符号层面 clk/pinctrl/iommu 驱动**可**做外部模块。
3. **真正的阻断点是私有接口与启动时序**（本次 4.14 侧新增证据）：
   a. **sysirq 必须内建**：dts 里 200+ 外设节点全部 `interrupt-parent=<&sysirq>`（`mt6785.dts:32`）。**v2.1 修正**：5.15 上游**有** `irq-mtk-sysirq.c`（`irqchip/Makefile:71`，随 `ARCH_MEDIATEK` 编译），但 GKI 的 `ARCH_MEDIATEK` 是 not set ⇒ 纯 GKI 镜像里 sysirq 不存在、dts 全断 ⇒ 仍判 `IN`，但工作量从「重写 sysirq」降为「打开一个 bool」（`IN`）。
   b. **m4u 私有增强无法模块化**：`m4u` 与 display(`ddp_m4u.c`)/camera/vcodec 之间是私有 API + `M4U_PORT_*` 常量，KMI 无法表达 ⇒ 这一簇必须同一个编译单元（`IN`）。
   c. **`arch/arm64/configs/gki_defconfig` 无任何 MEDIATEK 条目** **[V]**（真树 743 行里 MEDIATEK/MTK/MT6 全量命中仅 1 行：`:375 # CONFIG_WLAN_VENDOR_MEDIATEK is not set`；求值后 `# CONFIG_ARCH_MEDIATEK is not set`（`/tmp/gki_res/.config:335`））。注意很多 MTK 子系统靠 `select` 生效，纯文本口径会误判。
   d. ABI/KMI 政策：一旦需要导出新符号或改结构体布局，就脱离「标准 GKI」。
4. **ION → dma-buf heaps 必须重写**：4.14 用 `CONFIG_ION=y` + `MTK_ION=y` + m4u 映射表；5.15 已无 ION ⇒ 显示/相机/编解码的 buffer 路径全部要改，且与 m4u 的 port 表联动。
5. **GICv3 无 ITS 是利好**：5.15 `irq-gic-v3` 在无 ITS 时走 non-ITS 路径，不需要 `msi-controller` DT 与 ITS 初始化，减少一处移植面。
6. 结论（v1 预判保留）：**纯 GKI 2.0 + 全部厂商模块化在 MT6785 上不可行**；现实路线是「GKI 内核 + 内建启动与显示/IOMMU 核心（sysirq、pinctrl、clk、m4u、fbdev/DRM、eMMC）+ 其余 vendor module」的**非标准 GKI**，需在 P2 明确取舍。**v2.1 补（真树）**：`ARCH_MEDIATEK` 是总开关（§4.1-c）——它一个 bool 就决定 clk/pinctrl/iommu/thermal/ufs/sysirq 是否存在于镜像中，而 GKI 求值后它是 not set；唯一不受它约束的 MTK 驱动是 `MMC_MTK`（可 `=m`）。

## 4. 本环境限制与 5.15 列的取证状态

- ~~v2 写作环境只有 4.14 树~~ **v2.1 更新**：`sources/gki/common` 已落地（commit `afaaa030…`，2026-11-11 23:5x）⇒ §1 表 5.15 列已按真树全部升为 [V]，逐行记录见 **§4.1**；原「5.15 列最高只给 [I]」的限制解除。
- 待补的最小证据集（建议 5.15 树落地后一次跑完）：
  1. `drivers/mmc/host/mtk-sd.c` 的 `of_device_id` 与 hs400/cqhci 支持；
  2. `drivers/iommu/mtk_iommu*.c` 的 compatible 列表 + `include/dt-bindings/memory/` 是否有 mt6785 larb/port 宏；
  3. `sound/soc/mediatek/` 与 `sound/soc/codecs/mt6359.c` 的存在性与数量；
  4. `arch/arm64/configs/gki_defconfig` 中 `MEDIATEK` 全量命中；
  5. ~~`fs/erofs/erofs_fs.h` 的 `EROFS_SUPER_MAJOR/MINOR` 与 `BIG_PCLUSTER` 支持~~ **已结案（§4.1-a）**：EROFS **没有** MAJOR/MINOR 字段，兼容性由 `magic + feature_incompat` 位掩码决定，4.14 镜像可被 5.15 读 ⇒ **不是 boot 阻塞项**。
- 4.14 侧仍有 3 处**只有实机才能定论**：具体触摸 IC（fts8719 还是 NT36672A）、UFS 是否真在板上（`ufs-mtk.c:2706-2708` 的 boot_type 检查已兜底）、panel 实际型号（dts lcmname 与实际装配）。

### 4.1 v2→v2.1 复核记录（真树 `sources/gki/common`，commit `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`）

真树已落地：1.5 GB 工作树、depth=1 浅克隆（78,501 objects）、`git describe`=`android14-5.15-2026-10_r1`、`Makefile` 5.15.216 "Trick or Treat"。本轮把 §1 表 **45 行的 5.15 列由 [I] 全部升为 [V]**。取证日志：`logs/suzaku/34_last_evidence.txt`（266 行）、`logs/suzaku/35_v215check.txt`（249 行）。

#### 4.1-a EROFS：**不是** boot 阻塞项（结论反转，[V]）

原假设「`EROFS_SUPER_MAJOR/MINOR` 决定 4.14 镜像能否被 5.15 读」**不成立**——EROFS 超级块根本没有 major/minor 字段，两树的兼容口径是 `magic + feature_incompat 位掩码`。

| 项 | 4.14（`/home/Fog/susfs/ksrc`） | 5.15（`sources/gki/common`） |
|---|---|---|
| 超级块偏移 | `fs/erofs/erofs_fs.h:12 EROFS_SUPER_OFFSET 1024` | `fs/erofs/erofs_fs.h:12` 同值 |
| magic 校验 | `fs/erofs/super.c:279 EROFS_SUPER_MAGIC_V1` | `fs/erofs/super.c:352` 同 |
| `feature_incompat` 掩码 | `erofs_fs.h:19-25` = `LZ4_0PADDING(0x1) / COMPR_CFGS(0x2) / BIG_PCLUSTER(0x2)` = **0x3** | `erofs_fs.h:15-33 EROFS_ALL_FEATURE_INCOMPAT` = 上述 + `CHUNKED_FILE(0x4) / DEVICE_TABLE(0x8) / COMPR_HEAD2(0x8)` = **0xF** |
| 掩码校验逻辑 | `super.c:119 if (feature & ~EROFS_ALL_FEATURE_INCOMPAT)` | `super.c:116` 同一段代码 |
| pcluster 上限 | `erofs_fs.h:208 Z_EROFS_PCLUSTER_MAX_SIZE = 1MB` | `erofs_fs.h:263` 同值 |
| 压缩后端 | LZ4（`decompressor.c:231 LZ4_decompress_safe_partial`） | LZ4 + LZMA（`decompressor_lzma.c`，GKI `EROFS_FS_ZIP_LZMA` not set） |
| GKI 实际开关 | 4.14：`EROFS_FS/ZIP/PCPU_KTHREAD/HIPRI=y`（`defcfg:4452-4456`） | `/tmp/gki_res/.config:6219/6224/6226/6227` 全 **=y**，`:6225 # EROFS_FS_ZIP_LZMA is not set` |

**判定**：4.14 mkfs 产出的镜像其 incompat 位 ⊆ {0x1,0x2} ⊂ 0xF ⇒ **5.15 可直接挂载**；反向（5.15 用 CHUNKED_FILE/DEVICE_TABLE）不被 4.14 接受，但升级方向单向（4.14→5.15）⇒ **EROFS 侧零移植成本、非 boot 阻塞**。唯一注意：若镜像改由 5.15 侧 mkfs 再回灌 4.14 会失败（回滚时须重新 mkfs）。

#### 4.1-b 中断：`irq-mtk-sysirq` **上游已有**（结论反转，[V]）

v2 原写「5.15 无 sysirq，须随内核带」——真树证明上游早已有：

- `drivers/irqchip/irq-mtk-sysirq.c:235 IRQCHIP_DECLARE(mtk_sysirq, "mediatek,mt6577-sysirq", mtk_sysirq_of_init)`；
- `drivers/irqchip/irq-mtk-cirq.c` 同样在树内；
- `drivers/irqchip/Makefile:71 obj-$(CONFIG_ARCH_MEDIATEK) += irq-mtk-sysirq.o irq-mtk-cirq.o`。

⇒ 迁移成本由「重写 sysirq」降为「`ARCH_MEDIATEK=y`」。但 sysirq **没有独立 Kconfig 符号**，它绑定 `ARCH_MEDIATEK`（bool），而 GKI 求值后 `# CONFIG_ARCH_MEDIATEK is not set`（`/tmp/gki_res/.config:335`）⇒ 纯 GKI 镜像里没有 sysirq，dts 里 200+ 个 `interrupt-parent=<&sysirq>` 节点会全断。**§3-3-a 的「sysirq 必须内建」结论保留**，但实现路径改为「打开 `ARCH_MEDIATEK`」而非「移植 sysirq」。

#### 4.1-c 新发现：`ARCH_MEDIATEK` 是 MTK 移植的**总开关**（[V]）

| 依赖链 | 证据（真树 文件:行） |
|---|---|
| `ARCH_MEDIATEK` 在 arm64 也有定义 | `arch/arm64/Kconfig.platforms:158` `bool "MediaTek SoC Family"`，`select ARM_GIC`/`PINCTRL`/`MTK_TIMER` |
| GKI 求值结果 | `/tmp/gki_res/.config:335 # CONFIG_ARCH_MEDIATEK is not set` |
| 受它门控的驱动 | `MTK_IOMMU`（`drivers/iommu/Kconfig:414`，`depends on ARCH_MEDIATEK 或 COMPILE_TEST`，`select MTK_SMI`）、`MTK_THERMAL`（`drivers/thermal/Kconfig:404`）、`COMMON_CLK_MT6779`（`drivers/clk/mediatek/Kconfig:206`，`depends on (ARCH_MEDIATEK && ARM64) 或 COMPILE_TEST`）、`PINCTRL_MT6779`（`drivers/pinctrl/mediatek/Kconfig:97`，`default ARM64 && ARCH_MEDIATEK`）、`SCSI_UFS_MEDIATEK`（`drivers/ufs/host/Kconfig:71`） |
| 唯一不受它门控、可 `=m` 的 MTK 驱动 | `MMC_MTK`（`drivers/mmc/host/Kconfig:1013`，`depends on HAS_DMA` + `COMMON_CLK`，`select REGULATOR` + `MMC_CQHCI`；GKI 里 `COMMON_CLK=y` 满足）⇒ **eMMC 是唯一能进纯 GKI 但必须自带增强的 MTK 块驱动** |

**后果**：纯 GKI 路线下，clk/pinctrl/iommu/thermal/ufs/sysirq **在求值后的 .config 里连符号都不存在**（不是「未开」而是「不可见」），只有 eMMC 例外。这条把 §3-6 的结论钉死：要么接受**非标准 GKI**（打开 `ARCH_MEDIATEK`，等于改内核镜像），要么放弃这六类子系统。

#### 4.1-d 其余逐行修正（数据源 `logs/suzaku/35_v215check.txt`）

| 行号 | 改了什么 | 证据（真树 文件:行） |
|---|---|---|
| 1 | 「无 mt6785 SMP 胶水 [I]」→ [V] | `grep -ril mt6785` 全树 **命中 0** |
| 3 | 「clk 只有 mt6765」→ 有 mt6765(7)/**mt6779(9)**/mt6797/mt8167/mt8183/mt8192/mt8516 | `ls drivers/clk/mediatek/` |
| 4 | pinctrl 有 mt6765/**mt6779**/mt6797/mt8127/mt8135/mt8167/mt8173/mt8183/mt8192/mt8195/mt8365/mt8516 | `ls drivers/pinctrl/mediatek/` |
| 5 | dts 63 项、无 mt6785/begonia | `ls arch/arm64/boot/dts/mediatek/` |
| 6 | 只有 `mt6360_charger.c`，无 `power/supply/mediatek/` | `ls drivers/power/supply/` |
| 7 | `mtk-sd.c` 的 `of_match` 含 **mt6779**（无 mt6785）、已 select `MMC_CQHCI` | `drivers/mmc/host/Kconfig:1013-1018`、`mtk-sd.c` msdc_of_ids |
| 8 | mtu3 17 文件、无 `*_v2.c`；compatible 仅 mt8173-mtu3/mtu3 | `drivers/usb/mtu3/mtu3_plat.c:577-578` |
| 9 | 有 `tcpci_mt6360.c`（MT6360 TCPCI），无 MTK tcpc 目录 | `ls drivers/usb/typec/tcpm/` |
| 12 | 无 fts8719/NT36672A/xiaomi_touch/xiaomi-spi-tp | `ls drivers/input/touchscreen/` |
| 13/14 | AFE 9 项无 mt6785；codec 有 mt6358/mt6359/**mt6359-accdet** | `ls sound/soc/mediatek/`、`ls sound/soc/codecs/` |
| 21 | `mtk_thermal.c` 在 5.15 | `drivers/thermal/mtk_thermal.c`、`Kconfig:404` |
| 22 | mfd=`mt6358-irq.c`/`mt6360-core.c`/`mt6397-core.c`/`mt6397-irq.c`，无 mt6359-core | `ls drivers/mfd/` |
| 23 | regulator 有 mt6358/6359/**6360**/6311/6315/6323/6380/6397 | `ls drivers/regulator/` |
| 24/25/26 | `rtc-mt6397.c`/`mtk_wdt.c`/`i2c-mt65xx.c`+`spi-mt65xx.c` 均在 | `ls` 各目录 |
| 27 | 只有 `mtk_iommu.c`/`mtk_iommu.h`/`mtk_iommu_v1.c`（无 v2），`MTK_IOMMU` 依赖 `ARCH_MEDIATEK` | `drivers/iommu/Makefile:17-18`、`Kconfig:414` |
| 28 | `mtk-cmdq-mailbox.c` 在 | `ls drivers/mailbox/` |
| 29 | 有 `mediatek-cpufreq.c`/`-hw.c`，无 MT6785 OPP/EEM | `ls drivers/cpufreq/` |
| 33 | 无 mtk-kpd；`mt6359-accdet.c` 在 sound/soc/codecs | `ls drivers/input/keyboard/` |
| 35 | binder `BINDER_FREEZE`（uapi:303、`binder.c:5770/5969/6017`）；PSI `init/Kconfig:634`；**vendor hooks 324 个**（4.14 侧 16 个），binder 类只有 5 个 ⇒ Millet 需要的 8 个上游没有 | `grep -c EXPORT_TRACEPOINT_SYMBOL_GPL drivers/android/vendor_hooks.c` = 324 |
| 36 | `fs/f2fs` 仍无 `compr.c`；`F2FS_FS_COMPRESSION` GKI 求值 **=y** | `/tmp/gki_res/.config:6088` |
| 43 | FS_ENCRYPTION/SELINUX/DM_VERITY/BLK_INLINE_ENCRYPTION 在 GKI 均 y | `arch/arm64/configs/gki_defconfig:116-117/607-608` |
| 44 | 5.15 `drivers/dma/mediatek/` 也无 `mtk-uart-apdma.c` | `ls drivers/dma/mediatek/` |
| §2.1/§2.2 | sysirq 由「必须新写」移到「上游已有」；§2.1 增列真树确认可复用项 | 见 4.1-b |
| §3-1/§3-2/§3-3-c | [I]→[V]（`drivers/misc` 65 项实测、公共注册符号已导出、gki_defconfig 唯一 MEDIATEK 行为 `:375`） | §3 |

#### 4.1-e 本轮仍无法用真树定论的项

| 项 | 为什么还降不下来 | 需要什么证据 |
|---|---|---|
| 「4.19 参考」列 | 本环境无 4.19 树 | 拉 `xiaomi-mt6785-dev` 或回填 `docs/_parts/refsrc.md` |
| 触摸实装 IC（FTS vs Novatek） | dts 两个 controller 都 `status="ok"` | 实机 `dmesg` / `/proc/bus/input/devices` |
| UFS 是否在板上 | dts 节点无 `status`，`ufs-mtk.c:2706-2708` 有 boot_type 兜底 | 实机 `dmesg` / `by-name` 分区表 |
| panel 实际型号 | `lcmname` 与 `CUSTOM_KERNEL_LCM` 不一致 | 实机 `dmesg` + `/sys/class/leds` |
| 是否接受「打开 `ARCH_MEDIATEK` 的非标准 GKI」 | 属路线决策，不是取证问题 | P2 路线决策 |

## 5. 相对 v1 的变更清单（逐行可核对）

| # | 变更类型 | v1 写的 | v2 改成 | 为什么 | 证据 |
|---|---|---|---|---|---|
| 标题 | ～ | 「1. 移植矩阵（32 项）」 | 「1. 移植矩阵（45 项）」 | 与表体行数一致（v1 表体 38 行） | v1 第 22 行 vs 第 67 行自述「行数 38」 |
| §0-2 | ～ | `drivers/misc/mediatek` 134 个顶层子目录 | 138 条目（133 目录 + 5 文件） | 计数错误 | `ls -1`=138；`find -maxdepth 1 -type d`=133 |
| §0-3 | ～ | base/power 30、thermal 17、cameraisp 14、sound/soc/mediatek 26 | base/power 46、thermal 顶层 19／common 9、cameraisp 13、sound/soc/mediatek 19 | 计数口径错误/过时 | 各目录 `ls` 实测（见 §0.2） |
| 1 | ～ | `base/power/mt6785/` 作 CPU 证据 | 该目录仅 gpufreq/picachu；CPU DVFS 在 `cpufreq_v1/src/mach/mt6785/` | 目录被误用 | `ls base/power/mt6785/`=5 文件；`defcfg:1367` |
| 2 | ～ | 「MTK sysirq 需核对」 | sysirq **已实装且必需**；GICv3 无 ITS；风险 低→中 | 复核已结案 | `mt6785.dts:32/404/418`、`irq-mtk-sysirq.c:242`、`defcfg:4402` |
| 5 | ～ | 「108 个文件」 | 108 条目 / **105 个 dts+dtsi**；补 mt6785.dtb+begonia.dtbo 构建模型 | 口径不清且缺构建事实 | `defcfg:581-587`、`boot/dts/mediatek/Makefile:11/15` |
| 6 | ⬆ | `battery_common_fg_20.c`/`battery_meter.c` + `subpmic/mt6360*` | `battery_begonia/`+`charger_begonia/`；前两者属 GAUGE_VERSION 20 分支**不编译**；`subpmic/` 无 mt6360 | 实际编译路径错 | `power/supply/mediatek/Makefile:30/37-48/49-54`、`defcfg:2619/2621/2622` |
| 7 | ⬆ | `mtk-sd.c`（并列入「可直接复用」） | **`mediatek/ComboA/msdc.o`**；`mtk-sd.c` 未编译；复用需移植 MSDC 特性 | 结论级错误 | `mmc/host/Makefile:101`→`mediatek/Makefile:49`→`ComboA/Makefile:41`；`defcfg:3578/3591` |
| 9 | ～ | typec `{tcpc,dp}` | `{tcpc,tcpc_begonia,dp,u3_switch,inc}` + mt6360_pd | 目录不全 | `ls drivers/misc/mediatek/typec/` |
| 10 | ⬆ | 「显示 DRM」`drm/mediatek` 59 个 .c | **DRM 关闭、走 vendor fbdev**（`video/mt6785` 131 文件 + `ext_disp` + `lcm`）；风险 高→极高 | 结论级错误 | `defcfg:2974/2987/1423`；`mtkfb.c:3129`；`ls video/mt6785/*`=53/63 |
| 12 | ⬆ | FT5X26（`touchscreen/mediatek/`） | `fts8719/`(FTS) + `NT36672A/`(Novatek) 双驱动，dts 双 `status="ok"`，实装需实机；`FTS_DIRECTORY` 是字符串符号 | 结论级错误 | `defcfg:2191/2199/2209/2211/2212`；`Makefile:109/112`；`focaltech_core.c:2162`、`nt36xxx.c:3022` |
| 16 | ～ | `imgsensor/src/mt6785/`（6 文件提及） | 该目录只放平台胶水；实际 14 颗由 `CUSTOM_KERNEL_IMGSENSOR` 决定 | 口径不准 | `defcfg:1392/1411/1412/1393` |
| 19 | ⬆ | `connectivity/{common,btif,conn_md,conninfra}`；WLAN 为 out-of-tree ko；MT7668 类 | 实际 `{bt,common,fmradio,gps,wlan}`；BT 走 SoC BTIF；WLAN **built-in**；芯片 `CONSYS_6785`；无 conninfra | 路径与形态都错 | `defcfg:1551/1557/1560/1562/1563/1579/2065/2081`；`mtk_btif.c:222` |
| 21 | ～ | thermal 17 文件 | `drivers/thermal` 19 项、`thermal/common` 9 项 | 口径 | `ls` |
| 22 | ～ | 「5.15 无 mt6359 mfd」（隐含是缺项） | 4.14 也无 `mt6359-core.c`，由 `mt6358-core.c:28/31` 兼管 ⇒ 5.15 很可能**已够用**（利好） | 需要说明 | `ls drivers/mfd/`、`mt6358-core.c:28/31` |
| 23 | ～ | regulator 全在 | 4.14 **无** `mt6360-regulator.c`，5.15 有 ⇒ 5.15 优于 4.14 | 需要说明 | `ls drivers/regulator/` |
| 27 | ⬆ | `drivers/iommu/mtk_iommu.c` 为主 | **私有 m4u 3.2 生效**（`MTK_IOMMU_V2` 未设、无 SMMU），m4u 以同名 compatible 抢注 `mediatek,iommu_v0` | 未点明谁生效 | `m4u/3.2/m4u.c:2081`、`defcfg:1673/4004/4005/4006` |
| 29 | ⬆ | `base/power/{mt6785,cpufreq_v1,cpufreq_v2,mtk_cpufreq_v2}` | CPU DVFS=`cpufreq_v1/src/mach/mt6785`；`mtk_cpufreq_v2` **不存在**；`mediatek-cpufreq.c` 非实际路径 | 目录不存在/位置错 | `ls cpufreq_v1/src/mach/`、`ls cpufreq_v2/src/mach/` |
| 30 | ⬆ | `base/power/{spm_v4,dramc,emi,clkbuf_v1,dcm_v1}` | `dramc`/`emi`/`mmdvfs` 在 `drivers/misc/mediatek/` **顶层** | 层级错 | `ls drivers/misc/mediatek/{dramc,emi,mmdvfs}` |
| 32 | ～ | 「传感器 hub（最好在用户态？）」 | hub 内核侧存在（`sensorHub/SCP_nanoHub`，`CUSTOM_KERNEL_SENSORHUB=y:1522`），仍需用户态 HAL | 回答遗漏 | defcfg:1452/1453/1484/1506/1522 |
| 33 | ⬆ | `misc/mediatek/keypad/` | 目录不存在；按键在 `drivers/input/keyboard/mtk_pmic_keys.c`（`KEYBOARD_MTK=y:2152`） | 目录不存在 | `find ... -name keypad` 空 |
| 34 | ⬆ | `misc/mediatek/{boot,boot_reason,lk,ram_console}` | `lk/` 不存在；实为 `{boot,boot_reason,ram_console,mtprintk,systracker,aee/mrdump}` | 目录不存在且漏诊断面 | `ls` 各目录 |
| 35 | ～ | 「Binder 5.10 回移植」 | 补到具体符号（proto 8、BINDER_TYPE_PTR、freeze、spam、sender_euid、binderfs stats、PSI 行号、EROFS 6.x 特征）+ 小米 binder_prio hook 需重挂 | 需可复核证据 | 见 #35 证据列 |
| 36 | ～ | 「f2fs 含 compress.c」 | `compress.c` 在但 `compr.c` 缺 + `F2FS_FS_COMPRESSION` 未设 ⇒ 4.14 **不可用压缩** | 事实补充 | `ls fs/f2fs/`、`defcfg:4503` |
| 37 | ⬆ | KernelSU/SUSFS（未定版本） | **KSU v0.9.5 + SUSFS v1.5.5**；软链接+untracked；`KPROBES` 未设 ⇒ manual hook；`sus_su.c` 死代码 | 版本判断缺位 | `susfs.h:11`；`git ls-tree`=120000；`defcfg` 无 KPROBES |
| 38 | ⬆ | Millet 在树（隐含启用） | **`CONFIG_MIHW` 命中 0 ⇒ 未编译** | 结论级错误 | `grep -c MIHW`=0；`drivers/Makefile:190`、`init/Kconfig:307` |
| §2.1 | ⬆ | `mtk-sd.c` 列入「可直接复用」 | 移出，改列入 §2.2（需改造） | 与 #7 联动 | 同 #7 |
| §2.2 | ～ | 缺 sysirq / SMI / m4u / DVFSRC | 补入 | 启动与显示前置 | 见 #2/#39/#27/#40 |
| §4 | ～ | 「最小 bring-up 顺序」（未含 sysirq/verity） | 重排为 UART→PMIC→GIC+sysirq→pinctrl/clk→eMMC→verity→SPM→USB→显示→触摸→音频→连接/相机/GPU | 依赖顺序修正 | §2.4 |
| 39–45 | ＋ | — | 新增 7 行（SMI/LARB、DVFSRC、调度/EAS、小米触摸指纹层、存储加密/verity、UART/APDMA、MTK 诊断面） | v1 缺项 | 各行证据列 |

## 6. 证据来源汇总

| 文件 | 内容 |
|---|---|
| `docs/_parts/suzaku.md` | 4.14 树 18 项子系统源码级审计（本次 v2 的事实底座） |
| `docs/_parts/matrix_review.md` | 对 v1 的逐行复核（12 ❌ / 9 ⚠️ / 17 ✅）与三块重点补强 |
| `logs/suzaku/01–16` | 树元信息、defconfig 差异、dts、驱动清单、Android 核心、KSU/SUSFS 取证 |
| `logs/suzaku/17_matrix_paths.txt` | 矩阵提到的每条路径存在性 + 关键 config 符号总检（760 行） |
| `logs/suzaku/18_matrix_deep.txt` | 触控归属、中断（gicv3/sysirq/cirq）、DTB 构建符号、LED/背光、keypad/APDMA（648 行） |
| `logs/suzaku/19_matrix_deep2.txt` | mmc ComboA 三级 Makefile、mihw 配置、触摸决定性证据、目录计数、display 注册点（419 行） |
| `logs/suzaku/20_final_check.txt` | MMC_MTK_PRO 链路、MIHW 计数、smi/mt6785、dtb 符号逐行、vendor_hook 16 export、SMMU/GICV3（160 行） |
| `logs/suzaku/21_gapfill.txt` | m4u 抢注 iommu_v0、COMMON_CLK_MT6785、cpufreq_v1 vs v2、mfd 无 mt6359-core、apdma 缺失、sched/met/perf（103 行） |
| `logs/suzaku/34_last_evidence.txt` | **v2.1 真树取证**：erofs magic/feature 掩码、ComboA 真实源文件、MMC_MTK Kconfig 原文、5.15 vendor_hooks 导出清单、staging/ashmem（266 行） |
| `logs/suzaku/35_v215check.txt` | **v2.1 真树取证**：全树 mt6785 命中计数、dts/clk/pinctrl/iommu/irqchip/mfd/regulator/codec 清单、GKI 求值产物 `/tmp/gki_res/.config` 关键行（249 行） |
| `logs/lead/515_paths.txt` 等 | Lead 的 5.15 探针（v2 中依赖它的结论已在 v2.1 用真树升 [V]） |
