# MT6785 驱动移植矩阵复核（基于 4.14 树源码证据）

> 状态：v1（2026-11-11 23:55）。复核对象：`docs/MT6785_DRIVER_PORTING_MATRIX.md`（v1，103 行，38 行子系统表）。
> 复核人：suzaku-audit（4.14 树审计员）。**只复核、不改矩阵本体**；本文所有修正建议可直接抄回矩阵。
> 证据来源：只读审计 `/home/Fog/susfs/ksrc`（HEAD `0d2ec0ae973ec500b559e282fcafb544d295ba5d`，分支 `susfs-work`），新证据日志 `logs/suzaku/17_matrix_paths.txt`、`18_matrix_deep.txt`、`19_matrix_deep2.txt`、`20_final_check.txt`、`21_gapfill.txt`；既有日志 `logs/suzaku/01–16`；主文档 `docs/_parts/suzaku.md`。
> 标注：**CONFIRMED** = 本次直接读源码/符号确认；**LIKELY** = 强间接证据；**SPECULATION** = 推断未证；**NOT_FOUND** = 树内无证据。

---

## 0. 复核结论速览

- 38 行中：**12 行存在实质性错误（❌）**，**9 行需补强或口径修正（⚠️）**，**17 行可保留（✅）**。
- §0「三条硬事实」中，第 1 条成立；**第 2 条的目录计数与第 3 条的多个计数不准确**（见 §1.2）。
- 三处**方向性错误**会影响后续 P2 排期，建议优先改：
  1. **行 7 存储**：4.14 的 eMMC 用的是 `mediatek/ComboA/msdc.o`（vendor MSDC），`mtk-sd.c` 在此 defconfig 下**根本没编译**——「5.15 mtk-sd.c 直接复用」的可行性需要重估（CONFIRMED）。
  2. **行 10 显示**：`CONFIG_DRM` 整包未启用，`drivers/gpu/drm/mediatek/` 59 个 `.c` 是死代码；真实显示栈是 vendor fbdev（CONFIRMED）。
  3. **行 12 触摸**：FT5X26 路径未启用，真实驱动是 `fts8719/`（FocalTech）+ 备选 `NT36672A/`（Novatek），且二者在设备树里**同时 status="ok"**（CONFIRMED 编译/节点，LIKELY 具体机型装配）。
- 另：矩阵 §1 标题写「移植矩阵（32 项）」而表体有 38 行（第 22、67 行自相矛盾），建议改为「38 项」。

---

## 1. 逐行复核表

图例：❌ 错误（结论会变）｜⚠️ 过时/不精确（结论不变，需改路径或口径）｜✅ 保留（本次已独立证实）｜❓ 证据不足。

### 1.1 子系统行（行号 = 矩阵表体第 # 列；引用文本为矩阵原文摘要）

| 行 | 现有内容摘要 | 问题 | 建议修正（可直接抄进矩阵） | 证据（文件:行 / 符号） |
|---|---|---|---|---|
| 1 | CPU/SMP/PSCI：`base/power/mt6785/`（目录存在）、`cpuhotplug/mtk_cpuhp_core.c`、`spm_v4/` | ⚠️ `base/power/mt6785/` 被当成 CPU 侧证据是误用：该目录只有 `Makefile`、`mtk_gpufreq.h`、`mtk_gpufreq_core.c/.h`、`mtk_picachu.c`——是 **GPU 调频 + picachu(AVS)**；CPU cpufreq 不在那里 | 「`arch/arm64/kernel/head.S`、`drivers/misc/mediatek/base/power/cpuhotplug/mtk_cpuhp_core.c`、`spm_v4/`、`cpufreq_v1/src/mach/mt6785/mtk_cpufreq_platform.h`（CPU DVFS 在此）；`base/power/mt6785/` 仅 GPU freq/picachu，勿当作 CPU 证据」 | `ls drivers/misc/mediatek/base/power/mt6785/` = 5 项（Makefile/mtk_gpufreq.h/mtk_gpufreq_core.c/.h/mtk_picachu.c）；`ls drivers/misc/mediatek/base/power/cpufreq_v1/src/mach/` 含 `mt6785`；`CONFIG_MTK_CPU_FREQ=y` begonia_user_defconfig:1367 **CONFIRMED** |
| 2 | 中断：`irq-gic*.c`、MTK `mtk-sysirq`/EINT；「GICv3 原生[V]；MTK sysirq 需核对」 | ⚠️ 可结案升级 | 「GICv3（`mt6785.dts:404 compatible="arm,gic-v3"`，`irq-gic-v3.c:1317 IRQCHIP_DECLARE(gic_v3,…)`）**无 ITS**（defconfig 无 `ARM_GIC_V3_ITS`）；MTK sysirq **已实装且必需**：`mt6785.dts:32 interrupt-parent=<&sysirq>`、`:418 mediatek,mt6577-sysirq`、`irq-mtk-sysirq.c:242`、`CONFIG_MTK_SYSIRQ=y:4402`」 | 上述行号；另 `irq-mtk-cirq.c:306 IRQCHIP_DECLARE(mtk_cirq,"mediatek,mtk-cirq")`（modem CIRQ） **CONFIRMED** |
| 3 | 时钟：`clk-mt6785.c`、`clk-mt6785-pg.c`、`clkchk-mt6785.c`、dt-bindings [V] | ✅ 保留（补 2 点） | 补：`CONFIG_COMMON_CLK_MT6785=y:3961`、`CONFIG_MACH_MT6785=y:388`、`CONFIG_MTK_PLATFORM="mt6785":1302`；另存在**遗留 clkmgr 路径** `mt6785_clkmgr.c`（与 CCF 并存，需在 5.15 侧确认不依赖） | `drivers/clk/mediatek/{clk-mt6785.c 116K, clk-mt6785-pg.c 160K, clkchk-mt6785.c, clkdbg-mt6785.c, mt6785_clkmgr.c}`；`drivers/clk/mediatek/Kconfig:97-105 config COMMON_CLK_MT6785 default y if MACH_MT6785` **CONFIRMED** |
| 4 | pinctrl：`pinctrl-mt6785.c`、`pinctrl-mtk-mt6785.h`、pinfunc.h [V] | ✅ 保留（补 1 点） | 补：EINT 走 `pinctrl/mediatek/mtk-eint.c`，`config PINCTRL_MT6785 depends on MACH_MT6785, select PINCTRL_MTK_PARIS`；注意 4.14 也**没有** `pinctrl-mt6779.c`（矩阵把 mt6779 当作"同代模型可参照"需注明 4.14 侧无此文件，是 5.15 侧新增） | `drivers/pinctrl/mediatek/Kconfig:163-168`；`ls drivers/pinctrl/mediatek/` 无 mt6779 **CONFIRMED** |
| 5 | DTS：「`arch/arm64/boot/dts/mediatek/` 108 个文件」 | ⚠️ 数字口径错；且未写清构建模型 | 「目录 108 个**条目**，其中 `.dts/.dtsi` **105 个**。构建：`CONFIG_BUILD_ARM64_APPENDED_DTB_IMAGE=y:582` + `_APPENDED_DTB_IMAGE_NAMES="mediatek/mt6785":586`（mt6785.dtb 追加进 Image.gz-dtb，`CONFIG_IMG_GZ_DTB=y:583`），`CONFIG_BUILD_ARM64_DTB_OVERLAY_IMAGE=y:581` + `_DTB_OVERLAY_IMAGE_NAMES="mediatek/begonia":587`（begonia.dtbo 本身约 20 行、靠 `/plugin/` 拼 `mt6785.dtb`」 | `ls *.dts *.dtsi \| wc -l`=105；`ls -1`=108；defconfig:581-587；`arch/arm64/Makefile:158`、`arch/arm64/boot/dts/mediatek/Makefile:11(dtb-y)/:15(dtbo)`；`begonia.dts` 20 行；`xiaomi-mt6785-common.dtsi:14-15 /dts-v1/+ /plugin/` **CONFIRMED** |
| 6 | 电池/充电：`charger_begonia/`、`battery_begonia/`、`battery_common_fg_20.c`、`battery_meter.c`；`subpmic/mt6360*` | ❌ 后两项在本 defconfig 下**不编译**；`subpmic/` 里**没有 mt6360** | 「`drivers/power/supply/mediatek/{charger_begonia/,battery_begonia/}`（`Makefile:30 obj-y += battery_begonia/`、`:37-45 GAUGE_VERSION=30 + MTK_CHARGER_BEGONIA → charger_begonia/`）；MT6360 充电由 `CONFIG_MT6360_PMU_CHARGER=y:1349` + `MT6360_PMU_CHARGER_TYPE_DETECT=y:1350` 提供；`battery_meter*.c / battery_common*.c` 属 GAUGE_VERSION 20/其它分支（`Makefile:49-54`），本配置不编译；MT6360 PMU 驱动在 `drivers/misc/mediatek/pmic/mt6360/`（`subpmic/` 只有 mt6362）」 | defconfig:2619 `MTK_CHARGER_BEGONIA=y`、:2621 **`# CONFIG_MTK_SMART_BATTERY is not set`**、:2622 `MTK_GAUGE_VERSION=30`、:2625 `MTK_CHARGER=y`、:1349-1354 MT6360 四项；`drivers/power/supply/mediatek/Makefile:37-48`；`ls drivers/misc/mediatek/subpmic/` = mt6362_{dbg,buck_manager}.c **CONFIRMED** |
| 7 | 存储 eMMC：`drivers/mmc/host/mtk-sd.c` [V]（并列入 §2.1「可直接复用」） | ❌ **结论级错误**：`CONFIG_MMC_MTK` 未设 ⇒ `mtk-sd.o` 不编译；实际 eMMC host 是 vendor ComboA MSDC | 「eMMC host = `drivers/mmc/host/mediatek/ComboA/msdc.o`（`CONFIG_MMC_MTK_PRO=y:3578` → `drivers/mmc/host/Makefile:101 obj-$(CONFIG_MMC_MTK_PRO) += mediatek/` → `mediatek/Makefile:49 += ComboA/` → `ComboA/Makefile:41 += msdc.o`）。`mtk-sd.c` 在树内但**本 defconfig 不编译**（`# CONFIG_MMC_MTK is not set:3591`），因此"5.15 mtk-sd.c 直接复用"需重估：必须把 ComboA 的 MT6785 特性（MSDC_EMMC host_function、400MHz clksrc、HS400/CQ/OTP/cache）搬进 5.15 的 `mtk-sd.c` 或整包 vendor 化。另：`CONFIG_MTK_EMMC_SUPPORT=y:3579`、`MTK_EMMC_CACHE=y:3580`、`MTK_EMMC_SUPPORT_OTP=y:3581`、`MTK_EMMC_HW_CQ=y:3583`、`# MTK_EMMC_CQ_SUPPORT is not set:3582`、`MMC_BLOCK_MINORS=32:3564`、`MMC_CRYPTO=y:3567`」 | 上述 Makefile/defconfig 行；`drivers/mmc/host/mediatek/ComboA/Makefile:41`；`cust_mt6785_msdc.dtsi:15-40 &msdc0{host_function=<MSDC_EMMC>,non-removable,status="okay"}` **CONFIRMED** |
| 8 | USB3 DRD MTU3：`drivers/usb/mtu3/` 含 `mtu3_dr_v2.c`、`mtu3_debugfs_v2.c` [V] | ✅ 保留（补 1 点） | 补：`CONFIG_USB_MTU3=y`；MT6785 的 USB PHY 在树内 `drivers/phy/mediatek/phy-mtk-mt6785.c`（+`phy-mtk-tphy.c`），type-C 角色切换在 `drivers/misc/mediatek/typec/u3_switch`；dts `mtu3_0@11200000 compatible="mediatek,mt6785-mtu3"`（`mt6785.dts:2609`）、`xhci0 "mediatek,mt67xx-xhci"`（`:2628`）、`extcon_usb "mediatek,extcon-usb"`（`:2639`） | 上述路径与行号 **CONFIRMED** |
| 9 | Type-C/PD：`drivers/misc/mediatek/typec/{tcpc,dp}/` [V] | ⚠️ 目录不全 | 「`drivers/misc/mediatek/typec/{tcpc,tcpc_begonia,dp,u3_switch,inc}`（5 个子目录，含 begonia 专属 `tcpc_begonia/`）；PD 另由 `mt6360_pd.dtsi` + `drivers/misc/mediatek/pmic/mt6360/pmu` 提供」 | `ls drivers/misc/mediatek/typec/` = dp inc tcpc tcpc_begonia u3_switch；`mt6785.dts:5651 #include <mt6360_pd.dtsi>`、`:5400 tcpc_pd` **CONFIRMED** |
| 10 | 显示 DRM：`drivers/gpu/drm/mediatek/` 59 个 `.c` + `ext_disp/`、`video/` [V] | ❌ **结论级错误**：DRM 整包关闭，59 个 `.c` 是死代码；真实是 vendor fbdev | 「4.14 显示**不用 DRM**：`# CONFIG_DRM is not set:2974`、`CONFIG_FB=y:2987`、`CONFIG_MTK_FB=y:1423`、`CONFIG_MTK_LCM=y:1420`。真实栈 = `drivers/misc/mediatek/video/mt6785/{videox(53 文件), dispsys(63 文件)}`（`videox/mtkfb.c:3129 platform_driver_register(&mtkfb_driver)`）+ `drivers/misc/mediatek/ext_disp/` + `drivers/misc/mediatek/lcm/`（82 面板，`lcm/Makefile:26 LCM_LISTS := $(subst ",,$(CONFIG_CUSTOM_KERNEL_LCM))`，实际面板 `nt35695_fhd_dsi_cmd_truly_rt5081.c:1665 .name="nt35695_fhd_dsi_cmd_truly_rt5081_drv"` 与 `xiaomi-mt6785-common.dtsi:34-35 lcmname` 一致）。背光：`CONFIG_MTK_LEDS=y:1730` + `drivers/misc/mediatek/leds/mt6785/mtk_leds.c`，`# CONFIG_LEDS_MTK_DISP is not set:1734`。DSI PHY 不在 5.15 的 `mtk_mipi_tx`（该驱动只挂在 `drivers/gpu/drm/mediatek/Makefile:21`），由 vendor `dispsys/ddp_dsi.c` 控制」 | 上述 defconfig/Makefile/源码行；`ls drivers/gpu/drm/mediatek/*.c \| wc -l`=59 但 `# CONFIG_DRM is not set` **CONFIRMED** |
| 11 | GPU：`gpu_mali/mali_bifrost/` + `ged/`、`gpu_bm/`、`hal/` | ✅ 保留（补 1 点） | 补：内核态 kbase 源码在树（不是用户态 blob），版本由 `CONFIG_MTK_GPU_VERSION="mali bifrost r25p0":1870` + `CONFIG_MTK_GPU_SUPPORT=y:1869` 选择；`gpu_mali/mali_bifrost/` 有 8 个版本目录（r14p0…r25p0） | `drivers/misc/mediatek/gpu/gpu_mali/mali_bifrost/{mali-r14p0…r25p0}` **CONFIRMED** |
| 12 | 触摸：`drivers/input/touchscreen/mediatek/FT5X26/focaltech_*.c` + ihex 固件；「begonia 专属 FocalTech FT5X26」 | ❌ **结论级错误**：MTK 触摸框架整包未启用 | 「`# CONFIG_TOUCHSCREEN_MTK is not set:2191`、`# CONFIG_TOUCHSCREEN_FT5X26 is not set:2199` ⇒ `touchscreen/mediatek/` 不参与编译。真实触摸：`CONFIG_TOUCHSCREEN_FTS=y:2211` → `drivers/input/touchscreen/Makefile:109 obj-$(CONFIG_TOUCHSCREEN_FTS) += fts8719/`（`fts8719/focaltech_core.c:2162 {.compatible="focaltech,fts"}`）；备选 `CONFIG_TOUCHSCREEN_NT36xxx_HOSTDL_SPI=y:2209` → `Makefile:112 += NT36672A/`（`NT36672A/nt36xxx.c:3022 {.compatible="novatek,NVT-ts-spi"}`）。`CONFIG_TOUCHSCREEN_FTS_DIRECTORY="focaltech_touch":2212` 只是**字符串符号**（`fts8719/Kconfig:12`），树内**不存在** `focaltech_touch/` 目录，不可当路径用。传输层为 SPI：`CONFIG_XIAOMI_SPI_TOUCH=y:2206` + `spi5/touch_spi@0 compatible="xiaomi,spi-for-tp"`（`begonia-mt6785.dtsi:60-69`）+ `&xiaomi_touch "xiaomi-touch"`（`:104-108`）」 | 上述 defconfig/Makefile/Kconfig 行；`novatek-nt36xxx-spi.dtsi:54-56 &ts_novatek{status="ok"}`；`begonia-mt6785.dtsi:71-79 &ts_focal{status="ok"}` **CONFIRMED** |
| 13 | 音频 AFE：`sound/soc/mediatek/mt6785/`（`mt6785-afe-pcm.c` …）+ `common/` | ✅ 保留（补 1 点） | 补：本 SoC 用**旧 machine driver**：`CONFIG_SND_SOC_MT6785=y:3109`、`SND_SOC_MT6785_MT6359=y:3110`、`# MTK_SND_SOC_NEW_ARCH is not set:3124`、`MTK_SND_SOC_CODEC=""`（空串，:3120）⇒ 走 `mt6785-mt6359.c` 直连 codec，不依赖 SOF/new_arch。另 `SND_SOC_MTK_SMART_PHONE=y:3106` | `sound/soc/mediatek/mt6785/` 19 文件（afe-clk/afe-gpio/afe-pcm/dai-*/mt6785-mt6359.c）；defconfig 上述行 **CONFIRMED** |
| 14 | codec：`sound/soc/codecs/mt6358.c`、`mt6359.c` [V] | ✅ 保留 | 补 `CONFIG_SND_SOC_MT6359=y:3233` | defconfig:3233 **CONFIRMED** |
| 15 | ADSP/SCP：`adsp/common/*.c`、`scp/` | ✅ 保留（补 1 点） | 补：`drivers/misc/mediatek/scp/` 含 `mt6785/` 子目录；音频侧 `sound/soc/mediatek/{scp_spk,scp_vow,audio_dsp}` 也在树内 | `ls drivers/misc/mediatek/scp/` = 12 项含 mt6785；`sound/soc/mediatek` = 19 项 **CONFIRMED** |
| 16 | Camera imgsensor：`imgsensor/src/mt6785/`（6 文件提及）+ 各 sensor 驱动 | ⚠️ 口径不准 | 「`imgsensor/src/mt6785/` 只放平台胶水：`{Makefile,camera_hw,seninf,imx519_mipi_raw,s5khm2sp_mipi_raw}`；本机实际启用的 **14 颗 sensor** 由 `CONFIG_CUSTOM_KERNEL_IMGSENSOR`（begonia_user_defconfig:1392）列出：`s5kgw1sunny/ofilm、s5k3t2、s5k3t1sunny/ofilm、ov02a10af/beta/alpha、gc2375af/beta/alpha、gc5035、ov8856sunny/ofilm`（均在 `imgsensor/src/common/`），`CONFIG_MTK_IMGSENSOR=y:1411`、`CONFIG_SPECIFY_IMGSENSOR=y:1412`、`CAM_CAL_DRV="BRCB032GWZ_3 GT24c32a cat24c16":1393`」 | 上述路径与 defconfig 行 **CONFIRMED** |
| 17 | Camera ISP：`cameraisp/`（14 文件提及 mt6785，含 dip/fdvt/mfb/dpe） | ✅ 保留 | 补：`drivers/misc/mediatek/cameraisp/` = 13 项（`dip,dpe,fdvt,mfb,owe,rsc,src,tsf,wpe,mt6873,mt6885,inc`），mt6785 走共用 + src 层 | `ls drivers/misc/mediatek/cameraisp/` **CONFIRMED** |
| 18 | 视频编解码：`videocodec/` 子目录无 mt6785 + `mtk-vcodec` | ✅ 保留 | 补：`videocodec/` = 9 项（`mt6739,mt6765,mt6771,mt6885` + `videocodec_kernel.c/h`），确认无 mt6785；`drivers/media/platform/mtk-vcodec/` = 35 项 | `ls` 两处 **CONFIRMED** |
| 19 | WiFi/BT：「`connectivity/{common,btif,conn_md,conninfra}`」；「begonia 专属（MT7668 类）」；「wlan 驱动为厂商 out-of-tree ko + 固件」 | ❌ 路径与形态都错 | 「`drivers/misc/mediatek/connectivity/{bt,common,fmradio,gps,wlan}`（**无** btif/conn_md/conninfra 子目录）：BT 走 SoC 内置 **BTIF**（`drivers/misc/mediatek/btif/common/mtk_btif.c:222 compatible="mediatek,btif"`，dts `btif@1100c000`:`mt6785.dts:2497`）；`conn_md` 在 `drivers/misc/mediatek/conn_md`（顶层）；树内**无** `conninfra`（那是 4.19+/5.15 的 BSP 概念）。芯片家族：`CONFIG_MTK_COMBO_CHIP_CONSYS_6785=y:1551`、`CONFIG_MTK_COMBO_CHIP="CONSYS_6785":1557`、`MTK_COMBO_BT=y:1560`、`MTK_COMBO_GPS=y:1562`、`MTK_COMBO_WIFI=y:1563`；`mt7663/mt7668` 子目录存在但**未选**（:1535/:1536）。**WLAN 是内建（built-in）驱动而非 out-of-tree ko**：`CONFIG_WLAN_DRV_BUILD_IN=y:1579` + `CONFIG_WLAN=y:2065` + `WLAN_VENDOR_MEDIATEK=y:2081`」 | 上述 defconfig 行；`ls drivers/misc/mediatek/connectivity/*/` **CONFIRMED** |
| 20 | Modem/CCCI：`ccci_util/`、`eccci/` | ✅ 保留（补 1 点） | 补：dts 侧是 `md_*` 节点族：`md_ccif0-4`（`mt6785.dts:1329-1373`）、`md_config@80000000`（`:4236`）等 30+ 节点；驱动另有 `ccmni/`(4)、`mddp/`(6) | `ls drivers/misc/mediatek/{ccci_util,eccci,ccmni,mddp}`；mt6785.dts 行号 **CONFIRMED** |
| 21 | 热管理：`drivers/thermal/mtk_thermal.c` + `thermal/common/*.c`（17 文件提及 mt6785） | ⚠️ 计数口径 | 「`drivers/thermal/` 19 项、`drivers/thermal/mtk_thermal.c` 24K、`drivers/misc/mediatek/thermal/common/` 9 项（`ap_thermal_limit.c,coolers,inc,mtk_change_policy.c,mtk_thermal_dummy.c,mtk_thermal_platform.c,mtk_thermal_timer.c,thermal_zones`）」 | `ls` 两处 **CONFIRMED** |
| 22 | PMIC MFD：`drivers/mfd/mt6358-core.c`、`mt6397-core.c` + `pmic/mt6359/`、`pmic_wrap` | ⚠️ 需说明「无 mt6359-core.c 但功能在」 | 「**树内没有 `mt6359-core.c`**：mt6359 由 `drivers/mfd/mt6358-core.c` 兼管（`#include <linux/mfd/mt6359/irq.h>` `:28`、`<linux/mfd/mt6359p/irq.h>` `:31`）；vendor 侧在 `drivers/misc/mediatek/pmic/mt6359/`(v1)、`pmic_wrap`、`drivers/soc/mediatek/mtk-pmic-wrap.c:3934 compatible="mediatek,mt6785-pwrap"`；配置 `CONFIG_MTK_PMIC_NEW_ARCH=y:1333`、`MTK_PMIC_COMMON=y:1334`、`MTK_PMIC_CHIP_MT6359=y:1340`。5.15 侧若只有 `mt6358-core.c`，**很可能已足够**（同族寄存器集）——这条对矩阵是"利好修正"」 | `ls drivers/mfd/`；`drivers/mfd/mt6358-core.c:28,31`；defconfig:1333/1334/1340 **CONFIRMED** |
| 23 | Regulator：`mt6358/mt6359/mt6359p-regulator.c` | ✅ 保留（补 1 点方向性） | 补：4.14 **无** `mt6360-regulator.c`，5.15 有 ⇒ 5.15 侧在此处**优于** 4.14（可用上游 mt6360 regulator 取代 vendor PMU LDO 路径）；另 4.14 有 `mt6315-regulator.c` | `ls drivers/regulator/ \| grep mt6` 无 mt6360 **CONFIRMED** |
| 24 | RTC：`rtc-mt6397.c` | ✅ 保留 | — | `drivers/rtc/rtc-mt6397.c` 28K **CONFIRMED** |
| 25 | Watchdog：`mtk_wdt.c` | ✅ 保留 | — | `drivers/watchdog/mtk_wdt.c` 20K **CONFIRMED** |
| 26 | I2C/SPI：`i2c-mt65xx.c`、`spi-mt65xx.c` | ✅ 保留（补 1 点） | 补：UART/APDMA 侧注意——`mt6785.dts:2075 apdma@11002000` 有节点，但 `drivers/dma/mediatek/mtk-uart-apdma.c` 在 4.14 **不存在**（APDMA 只作为时钟门 `infra_apdma` 出现，UART DMA 由 vendor `drivers/misc/mediatek/uart/*/platform_uart.c` 自管）⇒ 5.15 若无 APDMA 驱动，UART 仍可轮询/中断工作，**不构成阻塞** | `drivers/i2c/busses/i2c-mt65xx.c` 24K、`spi-mt65xx.c` 32K；`grep -rn apdma drivers/` 仅命中时钟名与 `platform_uart.c:211 get_apdma_uart0_base` **CONFIRMED** |
| 27 | IOMMU/M4U：`drivers/iommu/mtk_iommu.c`、`misc/mediatek/m4u/mt6785/`、`m4u/2.x`、`3.2` | ❌ 未点明"谁真正生效" | 「`CONFIG_MTK_IOMMU_V2 is not set:4006` ⇒ `drivers/iommu/mtk_iommu_v2.c` **不编译**；`# CONFIG_ARM_SMMU is not set:4004`、`# CONFIG_ARM_SMMU_V3 is not set:4005`（无 SMMU），`IOMMU_SUPPORT=y:3994`。实际生效：`CONFIG_MTK_M4U=y:1673`（`drivers/misc/mediatek/m4u/Kconfig:1 config MTK_M4U default y`）——**vendor m4u 3.2 用与上游相同的 compatible 串 `mediatek,iommu_v0` 抢注节点**：`drivers/misc/mediatek/m4u/3.2/m4u.c:2081,2088 {.compatible="mediatek,iommu_v0"}`，而 `drivers/iommu/mtk_iommu_v2.c:4712` 的同名条目因未配置而不参与；`pseudo_m4u/pseudo_m4u_v2.c:3632 of_find_compatible_node(…"mediatek,iommu_v0")` 再取句柄。dts 证据：`mt6785.dts:850 "mediatek,iommu_v0"`、`:869 "mediatek,sec_m4u0"`、`:880 "mediatek,mt-pseudo_m4u"`、`:885/900/920/938/963/995 "mediatek,mt-pseudo_m4u-port"`。另 `CONFIG_MTK_SMI=y:4076`、`MTK_SMI_EXT=y:1419`（smi/larb 是显示/相机/vcodec 的前置）」 | 上述 Kconfig/defconfig/源码行 **CONFIRMED** |
| 28 | CMDQ/邮箱：`mtk-cmdq-mailbox.c` | ✅ 保留（补 1 点） | 补：`drivers/misc/mediatek/cmdq/{v2,v3,mailbox,mdp_sync,kernel-headers}` 与上游 mailbox 并存；GCE 邮箱 dts `gce_mbox:1905`、`gce_mbox_svp:1926` | `ls drivers/mailbox/`、`ls drivers/misc/mediatek/cmdq/`；mt6785.dts 行号 **CONFIRMED** |
| 29 | DVFS/cpufreq/EEM：`drivers/cpufreq/mediatek-cpufreq.c` + `base/power/{mt6785,cpufreq_v1,cpufreq_v2,eem_v2,mtk_cpufreq_v2}` | ❌ `mtk_cpufreq_v2` 不存在；`base/power/mt6785` 不是 CPU 侧 | 「`drivers/cpufreq/mediatek-cpufreq.c` 在树内但**不是**本 SoC 实际路径（`CONFIG_MTK_CPU_FREQ=y:1367` 走 vendor）。CPU DVFS：`base/power/cpufreq_v1/src/mach/mt6785/`（`cpufreq_v1/src/mach/` 有 mt6765…mt6893 含 mt6785；`cpufreq_v2/src/mach/` 只有 `mt6739`）⇒ **MT6785 属 V1 代**；`base/power/mt6785/` 只含 `mtk_gpufreq_core.c`/`mtk_picachu.c`（GPU 调频/picachu）。`mtk_cpufreq_v2` **目录不存在**（矩阵笔误）。EEM：`base/power/eem_v2/`(10)、`ptp3_v1/`、`upower_v2/`（含 `mtk_unified_power_mt6785.h`）、`udi_v2/`（含 `mtk_udi_mt6785.h`）」 | `ls cpufreq_v1/src/mach/`（含 mt6785）、`ls cpufreq_v2/src/mach/`（仅 mt6739）、`ls base/power/mt6785/`；defconfig:1367 **CONFIRMED** |
| 30 | 睡眠/SPM/DRAM：`base/power/{spm_v4,dramc,emi,clkbuf_v1,dcm_v1}` | ❌ 层级错 | 「`base/power/{spm_v4(35 文件),clkbuf_v1,dcm_v1,eem_v2,...}`；`dramc`(15) 与 `emi`(10) 是 **`drivers/misc/mediatek/` 顶层目录**，不在 `base/power/` 下；`mmdvfs`(12) 同为顶层且 `smi/` 内有 `mmdvfs_config_mt6785.h`。dvfsrc：`base/power/dvfsrc/`，但上游式 `drivers/devfreq/helio-dvfsrc-v3/` 的 opp 表只有 mt6853/mt6885/mt6893（**无 mt6785**）⇒ 5.15 侧 dvfsrc 需自备 OPP 表」 | `ls drivers/misc/mediatek/{dramc,emi,mmdvfs}`；`ls drivers/misc/mediatek/base/power/` 46 项；`ls drivers/devfreq/helio-dvfsrc-v3/` **CONFIRMED** |
| 31 | TEE/MASP/DEVAPC：`{masp,devapc,trusted_mem,tee_sanity,mtee}` | ✅ 保留（补 1 点） | 补：`CONFIG_MICROTRUST_TEE_SUPPORT=y:1600`、`MICROTRUST_TEE_VERSION="300":1601`、`MTK_TEE_GP_SUPPORT=y:1598`、`MTK_TEE_SANITY=y:1637`；`# CONFIG_TRUSTONIC_TEE_SUPPORT is not set:1599` ⇒ 不是 Trustonic，是 MicroTRUST | defconfig 行号；`ls` 各目录（masp 3/devapc 20/trusted_mem 21/tee_sanity 5/mtee 24） **CONFIRMED** |
| 32 | 传感器 hub：`sensors-1.0/`（`accelerometer/`、`accelgyro/` 等） | ⚠️ 漏了 hub 本体，且「最好在用户态？」的疑问要回答 | 「`sensors-1.0/` 16 项；hub 本体在 **内核**：`sensors-1.0/sensorHub/{SCP_nanoHub,SCP_power_monitor,inc_v1}`，`CONFIG_CUSTOM_KERNEL_SENSORHUB=y:1522` + `CONFIG_MTK_SENSOR_SUPPORT=y:1452` + `ARCHITECTURE="1.0":1453`；fusion/situation 也启用（`SENSOR_FUSION=y:1484`、`SITUATION=y:1506`）。⇒ 内核侧存在，但**仍需用户态 HAL**（SCP 固件 + MTK sensor HAL）」 | defconfig 行号；`ls drivers/misc/mediatek/sensors-1.0/sensorHub/` **CONFIRMED** |
| 33 | 按键/耳机：`drivers/misc/mediatek/accdet/`、`keypad/` | ❌ `keypad/` 不存在 | 「耳机/按键：`drivers/misc/mediatek/accdet/`(6 文件) + dts `accdet "mediatek,pmic-accdet"`（`mt6785.dts:4378-4379`）；**keypad 不在 misc**：`drivers/input/keyboard/mtk_pmic_keys.c` + `mediatek/`，`CONFIG_KEYBOARD_MTK=y:2152`，`# CONFIG_KEYBOARD_MTK_PMIC is not set:2161`」 | `find drivers/misc/mediatek -name keypad` 空；`ls drivers/input/keyboard/ \| grep mtk`；defconfig 行号 **CONFIRMED** |
| 34 | 早期启动：`{boot,boot_reason,lk,ram_console}` | ❌ `lk/` 不存在；漏 aee/mrdump | 「`drivers/misc/mediatek/boot`(4)、`boot_reason`(3)、`ram_console`(5: `desc`,`mtk_ram_console.c`,`ram_console.h`)、`aee/{aed,common,mrdump}`、`mtprintk`(4)、`systracker`(17)。**无 `lk/` 目录**（矩阵笔误）。崩溃/黑屏诊断面在 `aee/mrdump`，bring-up 阶段必带」 | `ls` 各目录；`find drivers/misc/mediatek -maxdepth 1 -name lk` 空 **CONFIRMED** |
| 35 | Binder/PSI/EROFS：4.14 靠 Binder 5.10 回移植 + `psi.c` + `fs/erofs` | ✅ 保留（建议补证据强度） | 补（把"回移植"落到具体符号，便于 5.15 侧对照）：Binder proto 8（`include/uapi/linux/android/binder.h:243`）、`BINDER_TYPE_PTR`（`binder.c:1993/2053/2291/3752`）、freeze（`binder.c:5976/6024`、`binder_ioctl_freeze:5777`、`binder_internal.h:291/467`）、oneway spam（`binder.c:3834`、`binder_alloc.c:441-466/553-560`）、`sender_euid`（`binder.c:3429/5130`）、binderfs stats（`binderfs.c:57/64/309/347`）；PSI（`kernel/sched/psi.c:1163 psi_trigger_create`、`init/Kconfig:496`、`CONFIG_PSI=y:113`）；EROFS 是 **6.x 代回移植**（`fs/erofs/{pcpubuf.c,tagptr.h,zmap.c,zdata.c,zpvec.h}`、`erofs_fs.h:19-25` 有 `LZ4_0PADDING/COMPR_CFGS/BIG_PCLUSTER`、`decompressor.c:11/231`；`EROFS_FS=y:4452`、`EROFS_FS_ZIP/PCPU_KTHREAD/HIPRI` 均 =y）。另小米私有：`binder.c:813-829` 插了 `trace_android_vh_binder_priority_skip`，5.15 侧需重挂 | 上述行号 **CONFIRMED** |
| 36 | F2FS：`fs/f2fs/`（含 `compress.c`） | ⚠️ 有 compress.c 但**压缩未启用** | 「`fs/f2fs/compress.c` 36K 在，但 `fs/f2fs/compr.c`（压缩后端框架）**不存在**，且 `# CONFIG_F2FS_FS_COMPRESSION is not set:4503` ⇒ 压缩路径不可用；`CONFIG_F2FS_FS=y:4495`，`F2FS_CHECK_FS` 未设。5.15 侧 f2fs 完整，可直接用」 | `ls fs/f2fs/`；defconfig:4495/4503 **CONFIRMED** |
| 37 | KernelSU/SUSFS：`drivers/kernelsu/`、`fs/susfs.c`、`include/linux/susfs.h`[V]（core_hook.c.orig 说明有未提交改动） | ❌ 版本判断缺位（公告≠树内），且"未提交改动"需精确化 | 「**root 栈实为 KernelSU v0.9.5 + SUSFS v1.5.5**（不是公告所称 ReSukiSU 4.1.0 / SUSFS 2.2.0）：`include/linux/susfs.h:11 #define SUSFS_VERSION "v1.5.5"`；`drivers/kernelsu` 是**已提交的符号链接 blob**（`../KernelSU/kernel`），被指向的 `KernelSU/` 目录本身 **untracked**（KernelSU git tag v0.9.5，commit `b766b98513b5`，2024-05-29）；`fs/susfs.c`(992 行)、`include/linux/susfs.h`、`susfs_def.h` 全为 untracked 工作树文件。另 `origin/Suzaku-bka`（发布线）**完全不含** KSU/SUSFS 配置与文件 ⇒ 现役 root 能力来自未提交改动。`# CONFIG_KPROBES is not set` ⇒ KSU 用**手工 hook**：`fs/exec.c:1886-1902`、`fs/open.c:362-377`、`fs/stat.c:184-195`、`fs/read_write.c:432-442`、`drivers/input/input.c:470-481`。SUSFS 15 个 Kconfig 符号在 `drivers/kernelsu/Kconfig:19-149`；**无 `CONFIG_KSU_SUSFS_SUS_SU` 符号**，`fs/sus_su.c` 未被 Makefile 引用（死代码，`fs/Makefile:18` 只有 `obj-$(CONFIG_KSU_SUSFS) += susfs.o`）」 | 上述路径/行号；`git ls-tree HEAD drivers/kernelsu` = `120000 blob`；`grep -c KSU arch/arm64/configs/stock_defconfig`=0 **CONFIRMED** |
| 38 | 小米 Millet：`drivers/mihw/millet/{millet_pkg.c,millet_hs.c,binder_gki.c}` | ❌ 源码在但**本 defconfig 未启用** | 「源码在树：`drivers/mihw/millet/`(12 项) + `binder_gki.c:263-267` 注册 5 个 `android_vh_binder_*`；但 `drivers/Makefile:190 obj-$(CONFIG_MIHW) += mihw/`，而 **begonia_user_defconfig 中 `CONFIG_MIHW` 命中数为 0**（stock_defconfig:52 有 `CONFIG_MIHW=y`，被 begonia 版删除）⇒ 现役内核**不编译 Millet**。若要在 5.15 复刻，还需一批 `CONFIG_MILLET_*`（`millet/Makefile` 用 7 个符号分别编译）| `grep -c MIHW` 分别 =0 / 1；`init/Kconfig:307 config MIHW` **CONFIRMED** |

### 1.2 §0「三条硬事实」与元数据

| 位置 | 现有内容 | 问题 | 建议修正 | 证据 |
|---|---|---|---|---|
| 行 22 | 「## 1. 移植矩阵（32 项）」 | ❌ 与表体 38 行矛盾 | 改为「（38 项）」 | 行 67 自述「行数 38」 |
| 行 19 | 「`drivers/misc/mediatek` 有 **134 个顶层子目录**」 | ⚠️ 计数不准 | 「有 **138 个顶层条目**（133 个目录 + 5 个文件）」 | `ls -1 drivers/misc/mediatek \| wc -l`=138；`find -maxdepth 1 -type d \| tail -n +2 \| wc -l`=133 **CONFIRMED** |
| 行 20 | 「clk 9 文件、base/power 30、gpu 23、thermal 17、cameraisp 14、imgsensor 6、sound/soc/mediatek 26」 | ⚠️ 多项口径不一致 | 「clk 9 文件 ✅；`base/power` **46 项目录**；`thermal` 顶层 19 项、`thermal/common` 9 项；`cameraisp` **13 项**；`sound/soc/mediatek` **19 项**；`gpu` 与 `imgsensor` 请注明统计口径（顶层目录 vs 提及 mt6785 的文件数）」 | `ls` 各处；`sound/soc/mediatek`=19 **CONFIRMED**（base/power=46、cameraisp=13、thermal=19 同批 ls 证实） |
| 行 10 | 「分支 `susfs-work`（跟踪 `origin/Suzaku-bka`）」 | ⚠️ 易误读 | 补一句：「`susfs-work` **未配置 upstream**；`origin/Suzaku-bka` 是发布线，**不含** KSU/SUSFS（见行 37）」 | `git rev-parse --abbrev-ref @{u}` 失败；Suzaku-bka defconfig 无 KSU **CONFIRMED** |

---

## 2. 三块重点补强（矩阵写得浅的地方）

### 2.1 显示与触控（(a)）

**显示：不是 DRM，是 vendor fbdev —— 这一条会改变 5.15 的移植对象。**

| 事实 | 证据 | 判定 |
|---|---|---|
| DRM 整包关闭 | `begonia_user_defconfig:2974 # CONFIG_DRM is not set`；`:2987 CONFIG_FB=y` | CONFIRMED |
| `drivers/gpu/drm/mediatek/` 59 个 `.c` 是死代码 | 同上 + `mtk_drm_drv.c:2854/3157/3164`（probe/驱动表在，但不参与编译） | CONFIRMED |
| 真实显示入口 | `drivers/misc/mediatek/video/mt6785/videox/mtkfb.c:3129 platform_driver_register(&mtkfb_driver)`；`:1423 CONFIG_MTK_FB=y` | CONFIRMED |
| 硬件抽象层 | `video/mt6785/dispsys/`（63 文件：`ddp_drv.c`、`ddp_ovl.c`、`ddp_rdma_ex.c`、`ddp_wdma_ex.c`、`ddp_dsi.c`、`ddp_m4u.c`、`ddp_clkmgr.c`、`ddp_pwm_mux.c`、`ddp_postmask.c`）—— 显示是 **m4u 消费者**（`ddp_m4u.c`），与 §27 的 M4U 强耦合 | CONFIRMED |
| 扩展屏 | `drivers/misc/mediatek/ext_disp/` 存在 | CONFIRMED |
| 面板 | `lcm/` 82 面板；`CONFIG_CUSTOM_KERNEL_LCM`（`:1421`）= `tianma_fhd_nt36672a_dsi_vdo csot_fhd_nt36672a_dsi_vdo ebbg_fhd_ft8719_dsi_vdo`，但 dts `lcmname` 与实绑驱动是 `nt35695_fhd_dsi_cmd_truly_rt5081_drv`（`lcm/nt35695_fhd_dsi_cmd_truly_rt5081/…c:1665`、`xiaomi-mt6785-common.dtsi:34-35`） | CONFIRMED（事实：配置串与实绑驱动不一致）；「择优由 dts lcmname 决定」为 LIKELY |
| 背光 | `CONFIG_MTK_LEDS=y:1730` + `leds/mt6785/mtk_leds.c`；`# CONFIG_LEDS_MTK_DISP is not set:1734` | CONFIRMED |
| DSI PHY | 5.15 的 `mtk_mipi_tx` 只在 `drivers/gpu/drm/mediatek{,_cannon}/Makefile:21`；4.14 此处由 vendor `dispsys/ddp_dsi.c` 直接管寄存器，**没有独立 dsi-phy 驱动**（`drivers/phy/mediatek/phy-mtk-mipi-dsi.c` 在 4.14 不存在） | CONFIRMED（缺失项） |

→ 对矩阵的建议：行 10 的「4.14 实现」列改为 fbdev 栈；「5.15 状态」列的判断对象也要换：不是"5.15 的 mtk_drm 支不支持 mt6785"，而是"**要用 5.15 的 DRM 重写一套 mt6785 显示**（或整体 vendor 化 fbdev）"。这是 P0 里工作量最大的一项，建议在矩阵里把风险从"高"提到"极高"，并单列子任务（DRM: mmsys/ovl/rdma/wdma/dsi/dsc + m4u 绑定 + panel 描述符化）。

**触控：两个驱动同时编译、两个 dts 节点同时 status="ok" —— 选择依据必须写成"按机型/批次"，并给出判定方法。**

| 事实 | 证据 | 判定 |
|---|---|---|
| MTK 触摸框架不启用 | `# CONFIG_TOUCHSCREEN_MTK is not set:2191`；`# CONFIG_TOUCHSCREEN_FT5X26 is not set:2199` | CONFIRMED |
| FocalTech 实际驱动目录是 `fts8719/` | `Makefile:109 obj-$(CONFIG_TOUCHSCREEN_FTS) += fts8719/`；`CONFIG_TOUCHSCREEN_FTS=y:2211`；`fts8719/focaltech_core.c:2162 {.compatible="focaltech,fts"}`；`fts8719/Makefile` 编 `focaltech_core.o/ex_fun.o/ex_mode.o/gesture.o/esdcheck.o/point_report_check.o` | CONFIRMED |
| Novatek 备选 | `Makefile:112 obj-$(CONFIG_TOUCHSCREEN_NT36xxx_HOSTDL_SPI) += NT36672A/`；`:2209`；`NT36672A/nt36xxx.c:3022 {.compatible="novatek,NVT-ts-spi"}`；`NVT_DEBUG_FS=y:2210` | CONFIRMED |
| dts 两节点都为 okay | `begonia-mt6785.dtsi:71-79 &ts_focal{status="ok";复位 GPIO2、中断 GPIO1、1080x2340}`；`novatek-nt36xxx-spi.dtsi:54-56 &ts_novatek{status="ok"; reset GPIO2、irq GPIO1、reset-tddi GPIO44、swrst-n8-addr=0x03F0FE/*672A*/}` | CONFIRMED |
| 传输层统一 | `CONFIG_XIAOMI_SPI_TOUCH=y:2206` → `xiaomi-spi-tp/spi-xiaomi-tp.c`；`spi5/touch_spi@0 "xiaomi,spi-for-tp"`（`begonia-mt6785.dtsi:60-69`）；`&xiaomi_touch "xiaomi-touch"`（`:104-108`），`CONFIG_TOUCHSCREEN_XIAOMI_TOUCHFEATURE=y:2208` → `xiaomi/xiaomi_touch.c` | CONFIRMED |
| 陷阱 | `CONFIG_TOUCHSCREEN_FTS_DIRECTORY="focaltech_touch"`（`:2212`）是 `fts8719/Kconfig:12` 定义的**字符串符号**，树内无 `focaltech_touch/` 目录；不要据此写路径 | CONFIRMED |
| 具体本机装配哪一颗 | 需实机证据：`/proc/bus/input/devices`、`dmesg \| grep -iE 'fts8719\|nt36xxx\|novatek\|focaltech'`、或 `/sys/bus/spi/devices/*/modalias` | **NOT_FOUND**（树内只能证明"两套都编译、两节点都 okay"） |

→ 对矩阵的建议：行 12 改为「FT8719(FocalTech, `fts8719/`) / NT36672A(Novatek, `NT36672A/`) 双驱动并存，dts 双 status="ok"，按机型/批次择一；传输层为 Xiaomi SPI TP + xiaomi_touch 特性层」。同时把"触摸固件 blob"的闭源标注保留（`fts8719/` 与 `NT36672A/` 均有固件/对位/升级逻辑，`NVT_DEBUG_FS` 等调试面）。

### 2.2 中断与 IOMMU（(b)）

**中断：GICv3 但无 ITS，且所有外设中断先过 MTK sysirq。**

| 事实 | 证据 | 判定 |
|---|---|---|
| GICv3 | `mt6785.dts:403-404 gic{compatible="arm,gic-v3"}`；`irq-gic-v3.c:1317 IRQCHIP_DECLARE(gic_v3,…)` | CONFIRMED |
| 无 ITS | defconfig 无 `CONFIG_ARM_GIC_V3_ITS`；`irqchip/Makefile:32` 那条 ITS 目标不会被选 | CONFIRMED |
| 所有外设经 sysirq | `mt6785.dts:32 interrupt-parent=<&sysirq>`；`:417-418 intpol-controller@0 compatible="mediatek,mt6577-sysirq"`；`irq-mtk-sysirq.c:242`；`CONFIG_MTK_SYSIRQ=y:4402`；`irqchip/Kconfig:332 default y if ARCH_MEDIATEK`；`irqchip/Makefile:65-66` | CONFIRMED |
| modem CIRQ | `irq-mtk-cirq.c:306 IRQCHIP_DECLARE(mtk_cirq,"mediatek,mtk-cirq")` | CONFIRMED |

→ **对 GKI KMI 的影响（回答矩阵 §3 的缺口）**：
1. 5.15 GKI 有 `irq-gic-v3`，GICv3 本体可原生使用；**无 ITS 反而降低难度**（不需要 5.15 的 ITS 分支与 `msi-controller` DT）。
2. 但 **GKI 无 `mediatek,mt6577-sysirq`**。若照原样搬 4.14 dts（全 soc 外设 `interrupt-parent=<&sysirq>`），必须随内核带 `irq-mtk-sysirq.c`（约 250 行，`IRQCHIP_DECLARE` 单入口，无 KMI 依赖）；替代方案是把 dts 里 200+ 个节点的 interrupt 改直连 GIC —— 不现实。**结论：sysirq 必须 built-in（IN），属"必然偏离纯 GKI"的第 1 条硬证据。**
3. sysirq 的 SPIs 窗口编号（`mt6577-sysirq` 的 polarity/每窗口 32 个源）会让 5.15 的 `irq_domain` 层级多一层（gic → sysirq → 设备），`irq_desc` 链路无 KMI 面，纯内核内部实现，**不触发 KMI 变更**。

**IOMMU：没有 SMMU，用的是 vendor m4u，并且它用同一 compatible 串"顶替"了上游驱动。**

| 事实 | 证据 | 判定 |
|---|---|---|
| 无 ARM SMMU | `# CONFIG_ARM_SMMU is not set:4004`、`# CONFIG_ARM_SMMU_V3 is not set:4005` | CONFIRMED |
| 上游 MTK IOMMU 未启用 | `# CONFIG_MTK_IOMMU_V2 is not set:4006` ⇒ `drivers/iommu/mtk_iommu_v2.c` 不编译 | CONFIRMED |
| vendor m4u 生效且抢注同名 compatible | `CONFIG_MTK_M4U=y:1673`；`m4u/Kconfig:1 config MTK_M4U default y`；`m4u/3.2/m4u.c:2081,2088 {.compatible="mediatek,iommu_v0"}`；`pseudo_m4u_v2.c:75/80/3632/3917/3923`（`mt-pseudo_m4u`/`-port` + 取 iommu_v0 节点） | CONFIRMED |
| dts 依赖伪设备 | `mt6785.dts:848 iommu0("iommu_v0")`、`:867 iommu0_sec("sec_m4u0")`、`:874 ion iommu(iommus=<&iommu0 M4U_PORT_DISP_RDMA0>)`、`:879 pseudo_m4u`、`:885/900/920/938/963/995 pseudo_m4u-port` | CONFIRMED |
| SMI/LARB 是前置 | `CONFIG_MTK_SMI=y:4076`、`MTK_SMI_EXT=y:1419`、`smi/mt6785/`、24 个 `smi_larbN` dts 节点 | CONFIRMED |
| port 表 | `m4u/mt6785/{m4u.h,m4u_hw.c,h,m4u_port.h,m4u_priv.h,m4u_reg.h,m4u_platform.h,tz_m4u.h}`；3.2 版 `{m4u.c,m4u_mva.c,m4u_pgtable.c,m4u_sec_gp.c,…}` | CONFIRMED |

→ **对 GKI KMI 的影响**：
1. 5.15 的 `mtk_iommu.c` 面向 `mediatek,mt8195-iommu` 等新 binding，**不支持 mt6785 的 larb/port 编号**；`mediatek,iommu_v0` 在 5.15 里由 **v2 驱动**（`mtk_iommu_v2.c`，`CONFIG_MTK_IOMMU_V2`）覆盖，而 5.15 GKI 的 gki_defconfig 无 MEDIATEK 条目 ⇒ **两个驱动都不在**。
2. 因此 IOMMU 只有两条路：**(a) 把 4.14 的 vendor m4u 3.2 + mt6785 port 表搬进 5.15 并 built-in**（放弃 iommu 框架，`IN`）；**(b) 为 mt6785 写新的 `mtk_iommu` 实例 + 新 DT binding + larb/port 表（工作量 ≈ 一个新 SoC 支持）**。
3. KMI 面：`iommu_device_register`/`iommu_map`/`iommu_domain_alloc` 等在 5.15 已导出（矩阵 §3.2 已实测），所以作为**外部模块**在符号层面可行；但 `m4u` 与 display/camera/vcodec 之间是私有 API（`ddp_m4u.c`、`mtk_iommu` 私有增强、`M4U_PORT_*` 常量），**跨模块耦合无法用 KMI 表达** ⇒ 显示/相机/编解码必须与 m4u 同处一个编译单元（IN 或同一 vendor module 包）。
4. 提示：4.14 的 `ion` + `MTK_ION` 也是这条链的一环（`CONFIG_ION=y`、`MTK_ION=y`），5.15 已改为 dma-buf heaps ⇒ 这部分**必须重写**，且与 m4u 的 `M4U_PORT_*` 映射表一起改。

### 2.3 存储（(c)）

| 事实 | 证据 | 判定 |
|---|---|---|
| 板载是 eMMC，非 UFS | `cust_mt6785_msdc.dtsi:15-40 &msdc0{host_function=<MSDC_EMMC>,non-removable,status="okay",bus-width=8,hs400,clk_src=MSDC0_CLKSRC_400MHZ,max-frequency=200000000}` | CONFIRMED |
| UFS 节点存在但无 status（=enabled） | `mt6785.dts:2923-2924 ufshci@11270000 compatible="mediatek,ufshci"`（无 status）、`:2993 ufs_mphy`；板级 dts **无** ufshci 引用/enable | CONFIRMED（节点在、板上没有） |
| 保护机制（重要） | `drivers/scsi/ufs/ufs-mtk.c:2706-2708`：注释「Add get_boot_type check and return ENODEV if not ufs boot」，`boot_type = get_boot_type(); if (boot_type != BOOTDEV_UFS) return -ENODEV;`（`:2687` 附近为 probe 内 boot_type 取值） | CONFIRMED |
| 4.14 实际 eMMC 驱动 | `mediatek/ComboA/msdc.o`（见行 7）；`mtk-sd.c` 仅 `obj-$(CONFIG_MMC_MTK)`，而 `# CONFIG_MMC_MTK is not set` | CONFIRMED |
| 文件系统 | `EXT4_FS=y`、`# CONFIG_F2FS_FS_COMPRESSION is not set:4503`、`EROFS_FS=y:4452`+压缩 4 项 =y、`DM_VERITY=y/FEC=y:2000-2001`、`MMC_CRYPTO=y:3567`、`SCSI_UFS_CRYPTO=y:1969` | CONFIRMED |

→ **5.15 可复用性判断（供矩阵改写）**：
- **不能直接复用 `mtk-sd.c`**：4.14 的 msdc 是 vendor 分叉，MT6785 特性（`MSDC_EMMC` host_function、400MHz clksrc、HS400 tune、CQ/OTP/cache）不在上游 `mtk-sd.c` 里。工作量评估应从"加 compatible"上调为"**把 ComboA 的 mt6785 参数与 HS400/CQ 逻辑移植进 5.15 mtk-sd.c，或整包 vendor 化**"（LIKELY，需 5.15 侧读代码确认 mtk-sd.c 的 mt6785 兼容串与 hs400 支持）。
- **UFS 可以彻底不做**：节点虽 enabled，但 `ufs-mtk.c` 的 boot_type 检查会在非 UFS boot 设备上返回 -ENODEV；5.15 侧直接删除 dts 的 ufshci/ufs_mphy 节点即可（避免为不存在硬件带 `ufs-mtk` 驱动）。（CONFIRMED + 1 条合理推断）
- **文件系统/verity/crypto 全部原生**：EXT4/F2FS/EROFS/dm-verity/fscrypt 在 5.15 都在，只需 dts `chosen`/`fstab` 对齐；EROFS 4.14 那套 6.x 回移植**不需要**带到 5.15。

---

## 3. 矩阵缺失但建议加入的子系统

| 建议新增行 | 为什么必须单列 | 4.14 实现（证据） | 5.15 状态 |
|---|---|---|---|
| SMI / LARB | 显示、相机、vcodec、mdp 的**总线互连前置**；4.14 有 24 个 `smi_larbN` dts 节点与独立驱动，矩阵完全没提，会导致显示/相机工作量低估 | `drivers/misc/mediatek/smi/{smi_drv.c,smi_reg.h,smi_public.h,smi_pmqos.h,mt6785/,mmdvfs_config_*}`；`CONFIG_MTK_SMI=y:4076`、`MTK_SMI_EXT=y:1419`；dts `smi_larb0/1:3145/3154`、`2:3528`、`3:3569`、`4/5:3633/3642`、`6/7:3987/3996`、`8-11:3774-3789` | 5.15 无 MTK SMI（[I]，需 `sources/gki` 复核）；属 IN |
| DVFSRC | 动态调压/带宽投票，CPU/GPU/DDR 频率决策的入口；矩阵只在行 29/30 夹带 | `base/power/dvfsrc/`；dts `dvfsrc:675`；上游 `drivers/devfreq/helio-dvfsrc-v3/` 的 opp 表**只有 mt6853/6885/6893，无 mt6785** | 需自备 mt6785 OPP 表（LIKELY 工作量小但易漏） |
| 调度 / EAS / 性能追踪 | `CONFIG_MTK_SCHED_*` 与 `met_drv`/`perf`/`performance` 在 4.14 是启用的，直接决定 5.15 的 EAS 与 kernel 侧性能接口 | `CONFIG_MTK_SCHED_INTEROP=y:1751`、`MTK_SCHED_EAS_POWER_SUPPORT=y:1757`；`drivers/misc/mediatek/{sched,met_drv,perf,performance}/`；`base/power/{hps_v1,ppm_v3,eem_v2,cm_mgr_v1}` | 5.15 有通用 EAS 但无 MTK 私有调参；IN/VM 混合 |
| 小米触摸/指纹特性层 | 矩阵把触摸当单一驱动，实际小米在其上叠了两层私有扩展（触摸特性 + SPI 传输 + 指纹 goodix） | `xiaomi-spi-tp/spi-xiaomi-tp.c`、`xiaomi/xiaomi_touch.c`；`CONFIG_XIAOMI_SPI_TOUCH=y:2206`、`TOUCHSCREEN_XIAOMI_TOUCHFEATURE=y:2208`、`TOUCHSCREEN_PROPERTIES=y:2213`；指纹 `spi0 goodix_fp "goodix,goodix-fp"`（`begonia-mt6785.dtsi:9-19`）、dts `goodix_fp:4401` | 5.15 无（VM；用户态 HAL 依赖强） |
| 存储加密 / verity / fscrypt | 4.14 已启用 MMC crypto + dm-verity + FEC，GKI 侧也有，但 dts/fstab 对齐是 bring-up 的**阻塞项**（否则起不来） | `MMC_CRYPTO=y:3567`、`DM_VERITY=y:2000`、`DM_VERITY_FEC=y:2001`、`F2FS_FS_ENCRYPTION`、`EXT4_FS_ENCRYPTION` | 原生可用（CONFIRMED 于 4.14 侧同构能力） |
| UART / APDMA | 早期启动第一依赖；矩阵 §2.4 提到 UART 但没有行，且 4.14 的 APDMA 驱动其实**不存在**（易踩坑） | `8250_mtk.c` 在；`mt6785.dts:2075 apdma@11002000` 有节点但 `drivers/dma/mediatek/mtk-uart-apdma.c` **缺失**；vendor `uart/*/platform_uart.c:211 get_apdma_uart0_base` | 5.15 有 `8250_mtk`；APDMA 缺失**不阻塞**（轮询/FIFO 可用） |
| MTK 调试/诊断面 | bring-up 阶段没有它无法定位"起不来"类问题（last_kmsg、boot reason、mrdump） | `drivers/misc/mediatek/{mtprintk,ram_console,boot_reason,systracker,aee/{aed,common,mrdump}}` | 5.15 无；建议最小集：`ram_console` + `boot_reason`（IN，纯内存/寄存器操作） |

---

## 4. 「5.15 状态」列的证据状态（我无法验证的部分）

`sources/gki` 尚未同步完成，本环境**读不到 5.15 真实树**（本次只读 `/home/Fog/susfs/ksrc` 的 4.14 侧）。因此：

- 矩阵中所有 5.15 断言，我一律**不改判**，但分两类标注：
  - **(a) 由矩阵自身 `logs/lead/515_paths.txt` 探针得出的 [V]**（如「5.15 `sound/soc/mediatek` 只有 9 项」「5.15 `drivers/misc` 65 项无 mediatek」「`clk_register` 等已导出」）——我保留其等级，标注「待 `sources/gki` 同步后用真实树复核」。
  - **(b) 未给探针证据、只写"在 5.15"的**（如行 7 `mtk-sd.c` 在、行 27 `mtk_iommu.c/v1` 在、行 23 regulator 全在、行 36 f2fs 含 compress.c）——降级为 **[I]**，需补下列证据。
- **需要补的最小证据集（5 条，建议 Lead 在 sources/gki 同步后一次跑完）**：
  1. `drivers/mmc/host/mtk-sd.c` 的 `of_device_id` 列表里有哪些 compatible（是否含 `mediatek,mt6785-msdc`）与是否支持 `hs400`/`cqhci`；
  2. `drivers/iommu/mtk_iommu*.c` 的 compatible 列表（是否含 `mediatek,iommu_v0`），以及 `include/dt-bindings/memory/` 是否有 mt6785 的 larb/port 宏；
  3. `sound/soc/mediatek/mt6785/` 与 `sound/soc/codecs/mt6359.c` 的确切存在性（矩阵已给 9 项结论，需复核）；
  4. `arch/arm64/configs/gki_defconfig` 里 `CONFIG_*MEDIATEK*` 全量命中（矩阵称 743 行里只有一条 WLAN 反向条目）；
  5. `fs/erofs/` 的 `erofs_fs.h` 版本宏（`EROFS_SUPER_MAJOR/MINOR`）与 `z_erofs` 是否支持 `BIG_PCLUSTER`（决定 4.14 的镜像能否被 5.15 读，属 boot 阻塞项）。

---

## 5. 复核后建议的矩阵改写摘要（按优先级，可直接抄）

1. **行 22** 标题 32 项 → 38 项；**行 19** 134 子目录 → 138 条目（133 目录）。
2. **行 7**：eMMC = `mediatek/ComboA/msdc.o`（MMC_MTK_PRO），`mtk-sd.c` 未编译；"直接复用"降级为"需移植 mt6785 参数/HS400/CQ"。**§2.1 里 `mtk-sd.c` 从"可直接复用"移到"需改造复用"。**
3. **行 10**：显示 = vendor fbdev（`MTK_FB=y`、`DRM is not set`），DRM 59 个 `.c` 为死代码；5.15 侧实为"重写一套 DRM 或整体 vendor 化"，风险"极高"。
4. **行 12**：触摸 = `fts8719/`(FTS) + `NT36672A/`(Novatek) 双驱动 + Xiaomi SPI TP/特性层；FT5X26 未启用；具体装配需实机确认（NOT_FOUND）。
5. **行 27**：IOMMU = vendor m4u（`MTK_M4U=y`），`MTK_IOMMU_V2` 未设、无 SMMU；m4u 用 `mediatek,iommu_v0` 抢注；与 display/camera/vcodec 私有 API 强耦合 ⇒ 必须同编译单元。
6. **行 29/30**：`base/power/mt6785` 是 GPU freq/picachu；CPU DVFS 在 `cpufreq_v1/src/mach/mt6785`；`mtk_cpufreq_v2` 不存在；`dramc/emi` 在 `drivers/misc/mediatek/` 顶层。
7. **行 19**：`connectivity/{bt,common,fmradio,gps,wlan}`；BT 走 SoC BTIF；WLAN 是 **built-in**（`WLAN_DRV_BUILD_IN=y`）非 ko；芯片家族 `CONSYS_6785`；树内无 `conninfra`。
8. **行 37**：KernelSU **v0.9.5** + SUSFS **v1.5.5**（非 ReSukiSU 4.1.0 / SUSFS 2.2.0）；`drivers/kernelsu` 是指向 untracked `KernelSU/` 的**已提交符号链接**；`KPROBES` 未设 ⇒ manual hook。
9. **行 38**：Millet 源码在树但 `CONFIG_MIHW` 在 begonia_user_defconfig **命中 0** ⇒ 现役内核不编译。
10. **行 33/34**：`keypad/` 与 `lk/` 目录不存在（keypad 在 `drivers/input/keyboard/mtk_pmic_keys.c`；崩溃转储在 `aee/mrdump`）。
11. **行 2/22/23/32/36**：可升级/修正为——sysirq CONFIRMED；mt6359 无独立 mfd 文件但由 mt6358-core 兼管；5.15 有 mt6360 regulator 而 4.14 无（5.15 更优）；sensor hub 内核侧存在于 `sensors-1.0/sensorHub/SCP_nanoHub`；`F2FS_FS_COMPRESSION` 未设（4.14 不可用压缩）。
12. **§0 硬事实**：第 2 条计数改正；第 3 条各项口径统一；补一条「4.14 的 root/显示/IOMMU 三处都与公告/直觉不同」的提示。

---

## 6. 证据日志索引（本次新增）

| 文件 | 内容 |
|---|---|
| `logs/suzaku/17_matrix_paths.txt` | 760 行：矩阵提到的每条路径存在性 + 关键 config 符号一次总检 |
| `logs/suzaku/18_matrix_deep.txt` | 648 行：触控（FTS/NT36/FT5X26 归属）、中断（gicv3/sysirq/cirq）、DTB 构建符号、LED/背光、keypad/APDMA 深查 |
| `logs/suzaku/19_matrix_deep2.txt` | 419 行：mmc（ComboA 三级 Makefile）、mihw/millet 配置、触摸归属决定性证据、目录计数、display 注册点、lcm 选择机制 |
| `logs/suzaku/20_final_check.txt` | 160 行：MMC_MTK_PRO 链路、MIHW 计数、smi/mt6785、dtb 符号逐行、vendor_hook 16 个 export、SMMU/GICV3 状态 |
| `logs/suzaku/21_gapfill.txt` | 103 行：m4u 抢注 iommu_v0、COMMON_CLK_MT6785=y、cpufreq_v1(mt6785) vs v2(mt6739)、mfd 无 mt6359-core、apdma 缺失、sched/met/perf 目录 |
