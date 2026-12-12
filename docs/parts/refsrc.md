状态：PASS — 三个候选仓库全部浅克隆落地并逐项取证；「rosemary(MT6785/4.19) 与 begonia(MT6785/4.14) 是不同板、且 4.19 的 MTK 私有驱动不能直接搬 5.15」已由 dts/defconfig/驱动目录三重证据证实。

# P0.1 参考源码审计（begonia GKI 2.0 / 5.15 移植的前置基线）

- 审计员：refsrc-audit（共享任务 task-1）
- 时间：2026-11-11（UTC+8）
- 环境：WSL2 Ubuntu-24.04，32 vCPU / 15 GiB，`http_proxy=http://127.0.0.1:7897`，工程根 `$WS=/home/Fog/projects/begonia-gki-5.15`
- 克隆落点：`$WS/sources/ref/`（全部 `--depth=1 --single-branch --no-tags`）
- 原始日志：`$WS/logs/refsrc/`（`lsremote_*.txt`、`inv_*.txt`、`clone_*.log`、`ev_*.txt`、`cmp_*.txt`、`history_deepen.txt`）
- 结论标注：**CONFIRMED** = 本机源码/命令直接证据；**LIKELY** = 强间接证据；**SPECULATION** = 推测；**NOT_FOUND** = 查过没有

---

## 0. 方法与已知限制

| 项 | 做法 | 结果 |
|---|---|---|
| 分支枚举 | `git ls-remote --heads <url>` | CONFIRMED，3 仓库共 3+9+11=23 个分支（见 §1） |
| 取真实文件 | 浅克隆 4 份工作树（repo1 两分支各一份） | CONFIRMED，各 1.5–1.6 GB，工作树完整（`git rev-parse HEAD` + `ls Makefile` 校验） |
| 提交历史 | `--depth=1` 只含分支尖端 1 个提交 | CONFIRMED（可读提交数=1，非仓库总提交数） |
| 加深历史 | 曾启动 `git fetch --deepen=500`，因 Lead 要求停止占用共享代理带宽而**中止**（其后团队 23:22 `repo sync` 遇 googlesource HTTP 429 限流，Lead 下令全队停 git 网络操作，本人已确认零网络操作、全程本地静态分析） | NOT_FOUND（各仓库**总提交数未取得**；`logs/refsrc/history_deepen.txt` 仅含首行，待带宽空闲可续跑） |
| 仓库元数据 API | `api.github.com/repos/...` 三次重试均返回 `API rate limit exceeded for 54.255.235.130` | NOT_FOUND（stars/fork/description 未取，属次要信息） |
| 5.15 上游可比对树 | `$WS/sources/gki/kernel/common` 在审计期间仍为空（Lead 正在同步） | 涉及「5.15 上游是否有对应驱动」的判据一律标 **LIKELY**，待 P1 用 GKI 树复核 |

> 提交数说明：Lead 的四个「最后提交时间」中 lineage-24.0 的 `2026-10-31` 是 **committer date**（分支被重建/rebase 过），其 **author date 仍是 2023-01-02**；下表两列都给。

---

## 1. 三仓库总表

| # | URL | 组织可信度 | 实际检查分支 | commit SHA（40 位） | 内核版本 | 最后提交（author / committer） | 可读提交数 |
|---|---|---|---|---|---|---|---|
| A1 | https://github.com/xiaomi-begonia-dev/android_kernel_xiaomi_mt6785 | 社区 org（非 Xiaomi 官方） | `aosp-13` | `119b3f501476d428815e4f27c3d975217e6e0984` | 4.14.336 | 2024-01-26 12:09:25 +0000 / 同 | 1（depth=1） |
| A2 | 同上 | 同上 | `fifteen`（另一份工作树） | `80d45b2c963e6a9e558988b130d938ea612b40ec` | 4.14.336 | 2025-01-11 21:02:24 +0000 / 同 | 1（depth=1） |
| B | https://github.com/begonia-dev/android_kernel_xiaomi_mt6785 | 社区 org | `14.0` | `2626dbc1810b90f62992c138f06cba9fff2c2bf8` | 4.14.336 | 2024-06-15 16:12:37 +0800 / 2024-07-16 14:02:20 +0000 | 1（depth=1） |
| C | https://github.com/xiaomi-mt6785-dev/android_kernel_xiaomi_mt6785 | 社区 org | `lineage-24.0` | `30485853fa89e394dbc3852b1e79c11a8b74f28c` | **4.19.325** | 2023-01-02 20:03:44 +0200 / **2026-10-31 20:28:38 +0100** | 1（depth=1） |

分支清单（`git ls-remote --heads` 原样，CONFIRMED）：

- **A. xiaomi-begonia-dev**（3 分支）：`aosp-13` `119b3f50…`、`fifteen` `80d45b2c…`、`fourteen` `a77d044d…`
- **B. begonia-dev**（9 分支）：`11.0` `17c2ae9f…`、`12.0` `b206dc63…`、`12.1` `dce87ab5…`、`13.0` `4c4acc4e…`、`13.0-bak`、`13.0-staging` `cd0aa495…`、`14.0` `2626dbc1…`、`14.0-bak` `2511aea1…`、`14.0-data` `af45eb4e…`
- **C. xiaomi-mt6785-dev**（11 分支）：`lineage-20` `81a4186a…`、`lineage-21` `b46a1098…`、`lineage-22.2` `262ad067…`、`lineage-22.2-erofs`、`lineage-22.2-uffd`、`lineage-23.0` `a5f47f1e…`、`lineage-23.0-bpf`、`lineage-23.1` `fa13cfef…`、`lineage-23.2` `b74ec728…`、`lineage-23.2-rebase`、`lineage-24.0` `30485853…`

> 分支名 ≠ 内核版本：A 的 `aosp-13/fourteen/fifteen` 指目标 Android 版本（13/14/15 ROM），三条分支的 Makefile **都是 4.14.336**；C 的 `lineage-24.0` 指 LineageOS 24（Android 16 世代），内核是 4.19.325。**没有一条分支是 5.15。**

### 1.1 Makefile 版本行（原文与行号，CONFIRMED）

**A（aosp-13 与 fifteen 完全相同）** `arch/…/Makefile` 即根 `Makefile:1-7`：

```
1:
2: # SPDX-License-Identifier: GPL-2.0
3: VERSION = 4
4: PATCHLEVEL = 14
5: SUBLEVEL = 336
6: EXTRAVERSION =
7: NAME = Petit Gorille
```

**B（14.0）** `Makefile:2-6`：`VERSION = 4 / PATCHLEVEL = 14 / SUBLEVEL = 336 / EXTRAVERSION = (空)`，`NAME = Petit Gorille`。

**C（lineage-24.0）** `Makefile:2-6`：`VERSION = 4 / PATCHLEVEL = 19 / SUBLEVEL = 325 / EXTRAVERSION = (空)`，`NAME = People's Front`。

> 注意（易错点，CONFIRMED）：A 的 `begonia_user_defconfig` 头部注释写的是 `Linux/arm64 4.14.323 Kernel Configuration`（生成该 .config 时的版本），与 Makefile 的 4.14.336 不一致；**以 Makefile 为准**。

无任何 5.x/6.x 移植痕迹（CONFIRMED，否定证据，见 §8-Q1）。

---

## 2. 仓库 A：xiaomi-begonia-dev/android_kernel_xiaomi_mt6785（**begonia 真身，4.14**）

### 2.1 版本与分支

- `aosp-13` = `119b3f501476d428815e4f27c3d975217e6e0984`，4.14.336（`Makefile:3-5`）
- `fifteen` = `80d45b2c963e6a9e558988b130d938ea612b40ec`，4.14.336（`Makefile:3-5`）
- `fourteen` = `a77d044dd98d0e399118cee6e4a44a9658c6a1ac`（未克隆，仅 ls-remote）
- `aosp-13` vs `fifteen` 的**板级 dts 逐字节相同**（CONFIRMED，`logs/refsrc/cmp_aosp13_fifteen.txt`）：`begonia.dts`、`begoniain.dts`、`begonia-mt6785.dtsi`、`xiaomi-mt6785-common.dtsi`、`cust_mt6785_msdc.dtsi`、`novatek-nt36xxx-spi.dtsi`、`cust_mt6785_touch_1080x2160.dtsi`、`mt6785.dts` 全部 SAME；defconfig 清单也完全相同（33 项）；差异只在通用代码（f2fs/crypto/llvm 文档等上游回移）。

### 2.2 defconfig 清单（`arch/arm64/configs/`，33 项，CONFIRMED）

`begonia_user_defconfig`、`stock_defconfig`、`defconfig`、`cuttlefish_defconfig`、`ranchu64_defconfig`、
`k39tv1_64_bsp(_debug)`、`k6853v1_64_6360(_debug)`、`k6853v1_64(_debug)`、`k6873v1_64(_debug)`、`k6875v1_64(_debug)`、`k6883v1_64(_debug)`、`k6885v1_64(_debug)`、`k6889v1_64(_debug)`、`k6891v1_64(_debug)`、`k6893v1_64(_debug)`、`k68v1_64(_debug)`、`k69v1_64(_debug)`、`k71v1_64_bsp(_debug)`、`k85v1_64(_debug)`
（`debug` 变体与主变体成对，共 33 个文件）

`begonia_user_defconfig` 是**完整 .config**（`aosp-13` 5318 行；`fifteen` 5319 行，非 fragment），关键行：

| 行 | 内容 | 含义 |
|---|---|---|
| 452 | `CONFIG_MACH_MT6785=y` | SoC = MT6785 |
| 1419 | `CONFIG_MTK_PLATFORM="mt6785"` | MTK 平台标识 |
| 1420 | `CONFIG_ARCH_MTK_PROJECT="k85v1_64"` | 板型 ID = k85v1_64（MTK 参考板名） |
| 1457 | `CONFIG_MTK_PMIC_CHIP_MT6359=y` | 主 PMIC = MT6359（1458 行 MT6359P not set） |
| 1466/1467 | `CONFIG_MT6360_PMU_CHARGER=y` / `…_CHARGER_TYPE_DETECT=y` | 子 PMIC MT6360 负责充电 |
| 1537 | `CONFIG_CUSTOM_KERNEL_LCM="tianma_fhd_nt36672a_dsi_vdo csot_fhd_nt36672a_dsi_vdo ebbg_fhd_ft8719_dsi_vdo"` | 3 款面板驱动 |
| 1544/1545 | `CONFIG_LCM_HEIGHT="2340"` / `CONFIG_LCM_WIDTH="1080"` | **1080×2340** |
| 1667 | `CONFIG_MTK_COMBO_CHIP_CONSYS_6785=y` | WiFi/BT = SoC 内 consys |
| 1690 | `CONFIG_MTK_FM_CHIP="MT6631_FM"` | FM = MT6631 |
| 1918 | `CONFIG_TCPC_MT6360=y` | TypeC/PD = MT6360 |
| 2076/2079 | `CONFIG_SCSI_UFSHCD=y` / `CONFIG_MTK_UFS_SUPPORT=y` | UFS 驱动**被编译进去但板上不用**（见 §2.3 存储） |
| 2322 | `CONFIG_XIAOMI_SPI_TOUCH=y` | 小米 SPI 触控封装 |
| 3694/3695 | `CONFIG_MMC_MTK_PRO=y` / `CONFIG_MTK_EMMC_SUPPORT=y` | eMMC（MTK 私有 msdc 驱动） |
| 4571 | `CONFIG_BEGONIA_NFC=y` | 板级 NFC 开关（另 1236 行 `CONFIG_NFC_PN553_DEVICES=y`） |
| 654/655 | `…APPENDED_DTB_IMAGE_NAMES="mediatek/mt6785"` / `…DTB_OVERLAY_IMAGE_NAMES="mediatek/begonia"` | DTB overlay 机制：begonia 板级 dts 以 overlay 叠加到 mt6785 基础 dtb 上 |

### 2.3 设备树（`arch/arm64/boot/dts/mediatek/`，108 条目；**有 begonia 设备树**，CONFIRMED）

| 文件 | 行数 | 作用 |
|---|---|---|
| `begonia.dts` | 20 | 入口：`:15 #include "mediatek/begonia-mt6785.dtsi"`、`:18 model = "BEGONIA"`、`:19 compatible = "mediatek,MT6785"` |
| `begoniain.dts` | 20 | begonia 印度版（同内容） |
| `begonia-mt6785.dtsi` | 218 | 板级核心：触控 SPI / 指纹 SPI / NFC SPI / 副充电 IC / 充电参数 |
| `xiaomi-mt6785-common.dtsi` | 548 | 小米公共：chosen/videolfb、mtkfb pinctrl、MT6360、gpslna、触摸 profile include |
| `mt6785.dts` | 5654 | SoC 级（pinctrl/pwrap/PMIC/msdc/ufs/consys/dsi/mt6360…） |
| `cust_mt6785_msdc.dtsi` | 199 | 存储板级参数（eMMC HS400 + SD） |
| `cust_mt6785_camera.dtsi` | 549 | 相机 |
| `cust_mt6785_touch_1080x2160.dtsi` | 127 | goodix 触摸 profile 备选 |
| `novatek-nt36xxx-spi.dtsi` | 501 | novatek SPI 触控备选 |
| `k85v1_64.dts` | 424 | MTK 参考板 k85v1_64（begonia 的 project 名） |

SoC 级 `mt6785.dts` 关键节点（CONFIRMED，行号固定）：

- `:626-627` `main_pmic: mt6359-pmic { compatible = "mediatek,mt6359-pmic"; }` → **主 PMIC = MT6359**
- `:2901` `msdc0: msdc@11230000 { compatible = "mediatek,msdc"; }`、`:2907` `msdc1: msdc@11240000` → eMMC/SD 控制器
- `:2923` `ufshci:ufshci@11270000 { compatible = "mediatek,ufshci"; … }` → UFS 控制器存在但板上不用
- `:2518` `consys: consys@18002000`、`:3794` `wifi@18000000 { compatible = "mediatek,wifi"; }` → WiFi/BT/FM 集成在 SoC
- `:5360` `subpmic_pmu_eint: mt6360_pmu_eint` → MT6360 中断线
- `:5206-5207` `lk_charger: lk_charger { compatible = "mediatek,lk_charger"; }`
- `:5647-5651` 收尾 include：`mediatek/mt6359.dtsi`、`mediatek/cust_mt6785_msdc.dtsi`、`mediatek/cust_mt6785_camera.dtsi`、`mediatek/mt6360.dtsi`、`mediatek/mt6360_pd.dtsi`

板级 begonia 关键证据（CONFIRMED，`begonia-mt6785.dtsi`）：

| 行 | 内容 | 结论 |
|---|---|---|
| 9-19 | `&spi0 { fingerprint@0 { compatible = "goodix,goodix-fp"; } }`（:12/:13） | 指纹 = Goodix，走 **SPI0** |
| 21-32 | `&goodix_fp { … fpc,gpio_irq = <&pio 4 0>; }`（:21；:27 附近 gpio） | 指纹中断 GPIO4 |
| 60-69 | `&spi5 { touch_spi@0 { compatible = "xiaomi,spi-for-tp"; } }`（:60/:63/:64） | 触控走 **SPI5**，小米封装 |
| 71-79 | `&ts_focal { compatible = "focaltech,fts"; }`（:71/:72）, `:75 reset-gpio = <&pio 2 0>`, `:76 irq-gpio = <&pio 1 0x2002>`, `:77 max-touch-number = 10`, `:78 display-coords = <0 0 1080 2340>` | 触控 = FocalTech，**1080×2340** |
| 92-101 | `&spi1 { p61@31 { compatible = "nxp,p61"; } }`（:92/:95/:96） | NFC = NXP PN61/P61，走 **SPI1** |
| 114-135 | `&i2c8 { smb1351-charger@1d { compatible = "qcom,smb1351-charger"; } }`（:114/:115/:116，:122 `qcom,smb1351_susp = <&pio 21 0>`） | **副充电 IC = Qualcomm SMB1351**（I2C8） |
| 137-146 | `&lk_charger { … }` | 充电参数 |
| 148-209 | `&charger { algorithm_name = "DualSwitchCharging"; … parallel_vbus; pd_vbus_upper_bound = <9000000>; … }`（:148/:149/:158/:159） | **双路并联充电**（MT6360 + SMB1351），PD 上限 9 V |
| 211-218 | `&usb0phy { phy_tuning… }` | USB PHY 调优 |

`:329-339`（`xiaomi-mt6785-common.dtsi`）：`&mt6360_pmu { mt6360,intr_gpio_num = <16>; }`、`&mt6360_typec { mt6360pd,intr_gpio_num = <7>; mt6360pd,pcb_gpio = <&pio 5 0>; }` → MT6360 充电/TypeC 中断 GPIO16/GPIO7、PCB 检测 GPIO5。

存储（CONFIRMED，`cust_mt6785_msdc.dtsi:15-42`）：`&msdc0` = `bus-width = <8>`、`max-frequency = <200000000>`、`mmc-hs400-1_8v`、`no-sd`、`no-sdio`、`non-removable`、`host_function = <MSDC_EMMC>`、`bootable`、`vmmc-supply = <&mt_pmic_vemc_ldo_reg>` → **begonia 内部存储 = eMMC 8-bit HS400（可启动）**；`:45+` `&msdc1` = SD 卡（`cd-gpios = <&pio 8>`）。SoC 的 `ufshci` 节点在 begonia 链路上**从未被使能**（dts 里 0 处覆写，NOT_FOUND）。

> 悬空 include（CONFIRMED，属源码瑕疵）：`xiaomi-mt6785-common.dtsi:545 #include <k85v1_64/cust.dtsi>`，而 `arch/arm64/boot/dts/k85v1_64/` 目录在两棵树里都不存在；`k85v1_64.dts:422` 同样引用该路径。⇒ begonia 的 DTB 构建依赖 `k85v1_64.dts` 路径而非该 include，若单独 `make mediatek/begonia.dtb` 需注意此死引用。

### 2.4 构建系统与许可证

- 传统 **Makefile + Kbuild + `Android.mk` + `kenv.mk`**（CONFIRMED：`kenv.mk` 存在、无 `BUILD.bazel`/`MODULE.bazel`、无 `kleaf`）
- `build.config` 家族 **16 个**：`build.config.aarch64/common/mtk.aarch64/mtk.aarch64.gcc/mtk.aarch64.kasan/mtk.aarch64.ubsan/mtk.arm/mtk.arm.kasan/…`
- `build.config.mtk.aarch64:1-12`：`ARCH=arm64`、`CROSS_COMPILE=aarch64-linux-androidkernel-`、`CC=clang`、`LD=ld.lld`、`LD_LIBRARY_PATH=prebuilts/clang/host/linux-x86/clang-r383902/lib64`、`KERNEL_DIR=kernel-4.14`、`LINUX_GCC_CROSS_COMPILE_PREBUILTS_BIN=prebuilts/gcc/linux-x86/aarch64/aarch64-linux-android-4.9/bin` → **需要树外 prebuilts**（树内 `prebuilts/` NOT_FOUND）
- 许可证：`COPYING` 18693 B，sha1 `d3c00f9396c6d0277727cec522ff6ad1ea0bc2da`（标准 GPL-2.0 文本）；无 `LICENSES/` 目录；`drivers/misc/mediatek` 下 SPDX `GPL-2.0` 头 **3705** 个文件；无 vendor blob 目录；`firmware/` 仅 11 项（`Makefile`、`.gitignore` + 9 个 `.bin.ihex` 文本，Goodix/Novatek/FocalTech 触控固件），**无二进制 blob**

---

## 3. 仓库 B：begonia-dev/android_kernel_xiaomi_mt6785（14.0，**begonia 真身，4.14**）

- 分支 `14.0`，HEAD `2626dbc1810b90f62992c138f06cba9fff2c2bf8`
- `Makefile:2-6` → 4.14.336 `Petit Gorille`
- `begonia_user_defconfig` **仅 487 行**（savedefconfig 片段式，`CONFIG_LOCALVERSION="-perf"`），关键行：`:41 MACH_MT6785`、`:66 APPENDED_DTB_IMAGE_NAMES="mediatek/mt6785"`、`:67 DTB_OVERLAY_IMAGE_NAMES="mediatek/begonia"`、`:93 MTK_PLATFORM="mt6785"`、`:94 ARCH_MTK_PROJECT="k85v1_64"`、`:98 PMIC_CHIP_MT6359`
- defconfig 总数 **32**（比 A 少 `stock_defconfig`）
- **begonia 8 个 dts 与仓库 A 逐字节相同**（CONFIRMED）：`begonia.dts` 20、`begoniain.dts` 20、`begonia-mt6785.dtsi` 218、`xiaomi-mt6785-common.dtsi` 548、`cust_mt6785_msdc.dtsi` 199、`novatek-nt36xxx-spi.dtsi` 501、`cust_mt6785_touch_1080x2160.dtsi` 127、`mt6785.dts` 5654
- 构建系统与 A 相同（`kenv.mk`+`Android.mk`+16 个 `build.config`，无 bazel/kleaf，无 prebuilts）；`COPYING` 同 sha1
- 结论：**B ≈ A 的另一个 fork，板级描述完全一致**（LIKELY 同一份 MTK BSP 派生；差异在 defconfig 表达方式与少量通用代码）

---

## 4. 仓库 C：xiaomi-mt6785-dev/android_kernel_xiaomi_mt6785（lineage-24.0，**Redmi Note 10S / rosemary，4.19**）

> 这是 **rosemary（Redmi Note 10S, MT6785, 4.19.325）** 的源码，**不是 begonia**。可作 4.19 世代的 MTK 参考，但板级描述与 begonia 完全不同（§5）。

- 分支 `lineage-24.0`，HEAD `30485853fa89e394dbc3852b1e79c11a8b74f28c`
- `Makefile:2-6` → **4.19.325** `People's Front`
- defconfig **25 个**：`defconfig`、`gki_defconfig`、`k39tv1_64_bsp_k419`、`k61v1_64_bsp`、`k62v1_64_bsp`、`k65v1_64_bsp`、`k6781v1_64_k419`、`k6833v1_64_4gb_a32k64_k419`、`k6833v1_64_k419`、`k6853v1_64_6360_k419`、`k6853v1_64_k419`、`k6873v1_64_k419`、`k6875v1_64_k419`、`k6877v1_64_k419`、`k6883v1_64_k419`、`k6885v1_64_k419`、`k6889v1_64_k419`、`k6891v1_64_k419`、`k6893v1_64_k419`、`k68v1_64_k419`、`k69v1_64_k419`、`k79v1_64`、`k79v1_64_emmc`、`k85v1_64_k419`、**`rosemary_defconfig`**
- `rosemary_defconfig`（403 行 fragment）关键行：`:1-4` DTB `mediatek/mt6785` + overlay `mediatek/rosemary`；`:5-7 LTO_CLANG/CFI_CLANG/SHADOW_CALL_STACK`；`:24 MACH_MT6785`；`:61 MTK_PLATFORM="mt6785"`；`:62 ARCH_MTK_PROJECT="rosemary"`；`:72 PMIC_CHIP_MT6359`；`:80 CONFIG_BATTERY_MAXIM=y`；`:81 CONFIG_CHARGER_TI=y`；`:89 CUSTOM_KERNEL_LCM="dsi_panel_k7_38_0c_0a_fhdp_video dsi_panel_k7_44_06_0b_fhdp_video dsi_panel_k7_44_0e_0b_fhdp_video"`；`:94/95 LCM_HEIGHT=2400 / WIDTH=1080`；`:146 NFC_CHIP_SUPPORT`；`:174 CONFIG_MTK_COMBO_CHIP_CONSYS_6785=y`；`:175 CONFIG_MTK_CONNFEM=y`；`:183 FM_CHIP="MT6631_FM"`；`:199 TCPC_MT6360`；`:238 SCSI_UFSHCD`；`:240 SCSI_UFS_MEDIATEK`；`:245 SCSI_UFS_HPB`；`:270 TOUCHSCREEN_FTS`；`:271 TOUCHSCREEN_GOODIX_GTX8`；`:275 GOODIX_FINGERPRINT`；`:291 MTK_CHARGER`；`:344 MTK_EMMC_SUPPORT_OTP`；`:346 MMC_MTK`
- 设备树（`mediatek/` 184 条目）：`mt6785.dts`(6372)、`rosemary.dts`(525)、`rosemary/cust.dtsi`(407)、`cust_rosemary_camera.dtsi`(384)、`touchscreen.dtsi`(156)、`cust_mt6785_msdc.dtsi`(140)、`cust_mt6785_touch_1080x2340.dtsi`(88)、`cust_mt6785_fingerprint.dtsi`(52)、`cust_mt6785_camera{,_8185p3,_8789p1}.dtsi`、`v1/{mt6357,mt6359,mt6360,mt6360_pd}.dtsi`（4.19 版把 PMIC dtsi 挪进 `v1/`）；并存 `mt6853.dts`/`mt6853-clkitg.dtsi` 等其它 SoC（多项目 BSP 树）
- **无 begonia 设备树**（NOT_FOUND：`find` 无任何 `*begonia*` dts；`grep -rn begonia drivers/` 亦 0 命中）
- 构建：`Android.mk` 有、`kenv.mk` 无、**26 个 build.config**（含 `build.config.gki`/`gki-debug`/`gki.aarch64`/`gki_kasan`/`gki_kprobes` 全套 + `mtk.aarch64{,.gcc,.kasan,.ubsan,.tiramisu}` + `mtk.arm{,.tiramisu}`）；无 bazel/kleaf、无 prebuilts；**有 `android/` 目录**：`abi_gki_aarch64`、`abi_gki_aarch64.xml`、`abi_gki_aarch64_cuttlefish`、`abi_gki_aarch64_qcom`（ACK 4.19 GKI-1.0 形态，CONFIRMED）
- `build.config.mtk.aarch64.tiramisu:1-8`：`LLVM=1`、`LLVM_IAS=1`、`LD_LIBRARY_PATH=prebuilts/clang/host/linux-x86/clang-r433403b/lib64`、`KERNEL_DIR=kernel-4.19`、`CLANG_PREBUILT_BIN=…/clang-r433403b/bin` → 需树外 prebuilts（树内无）
- 许可证：`COPYING` **仅 423 B**（首行 `The Linux Kernel is provided under:`，ACK 精简版），sha1 `64ad6386bae45ebd6788e404758a247e26e5c778`；**有 `LICENSES/` 目录**、有 `OWNERS`；`drivers/misc/mediatek` 下 SPDX `GPL-2.0` 头 **8102** 文件；`firmware/` 仅 2 项（`Makefile`、`valhall-1691526.wa`）
- 板级驱动定制：`drivers/misc/mediatek/dws/mt6785/{rosemary,k85v1_64_k419,k6781v1_64_k419}.dws`；`power/supply/mediatek/` 只有 `battery/charger/misc`（**无 rosemary 专属 charger/battery 目录**）；`typec/` 无 `*_rosemary`

### 4.1 rosemary 板级 dts 证据（CONFIRMED）

| 文件:行 | 内容 | 结论 |
|---|---|---|
| `rosemary.dts:18` | `#include <dt-bindings/pinctrl/mt6785-pinfunc.h>` | SoC = MT6785（pinfunc 绑定） |
| `rosemary.dts:19` | `#include "mediatek/touchscreen.dtsi"` | 触控走公共 i2c0 profile |
| `rosemary.dts:20` | `#include "mediatek/cust_mt6785_fingerprint.dtsi"` | 指纹 profile |
| `rosemary.dts:521-524` | `rosemary/cust.dtsi`、`cust_rosemary_camera.dtsi`、（注释掉的 `cust_mt6785_touch_1080x2160.dtsi`）、`cust_aw87xxx_audio.dtsi` | 板级组合 |
| `rosemary/cust.dtsi:2` | 头注释 `Generated by MTK SP DrvGen Version: 3.5.160809 for MT6785` | MT6785（第三方工具生成，可交叉验证） |
| `rosemary.dts:53-63` | `&lk_charger { enable_pe_plus; }`、`&charger { enable_pe_plus; enable_pe_2; enable_pe_4; pd_vbus_upper_bound = <12000000>; }` | PE+/PE2/PE4，PD 上限 **12 V** |
| `rosemary.dts:65-72` | `&mt6360_pmu { mt6360,intr_gpio_num = <16>; }`、`&mt6360_pmic { pwr_off_seq = [04 00 00 02]; }` | MT6360 充电/PMU |
| `rosemary.dts:311-316` | `&mt6360_typec { intr_gpio_num = <7>; pcb_gpio = <&pio 5 0>; }` | TypeC 中断 GPIO7 / PCB GPIO5 |
| `rosemary.dts:284-301` | `&mtkfb` **11 组** pinctrl（`pinctrl-0..10`）：`lcd_bias_enp1/0`、`lcd_bias_enn1/0`、`lcm_rst_out1/0`、`lcm_dsi_te`、`lcd_ldo18_out1/0`、`lcm_ldo3_out1/0` | rail 组合与 begonia **不同**：begonia（`xiaomi-mt6785-common.dtsi:241-324`，定义 241-310、`&mtkfb` 311-324）为 **9 组**：`lcd_bias_enp1/0`、`lcd_bias_enn1/0`、`lcm_rst_out1/0`、`lcm_dsi_te`、`lcd_bl_bias_en1/0`（背光偏置）；rosemary 有 `lcd_ldo18`/`lcm_ldo3` 而**无** `lcd_bl_bias` |
| `rosemary.dts:481-484` | `&consys { … pinctrl-0 = <&consys_pins_default>; }` | consys + gpslna(GPIO155) |
| `touchscreen.dtsi:26-40` | `goodix-gtx8@5d { compatible = "goodix,gt9885"; }`、`panel-max-x = 1080`、`panel-max-y = 2400` | 触控备选 1 = Goodix GT9885（I2C0） |
| `touchscreen.dtsi:54-64` | `touch@0 { compatible = "focaltech,fts"; reg = <0x38>; display-coords = <0 0 1079 2399>; }` | 触控备选 2 = FocalTech（I2C0，1080×2400） |
| `cust_mt6785_fingerprint.dtsi:14-16` | `&spi0 { … compatible = "fpc,fpc_spi"; }` | 指纹 = **FPC**（SPI0），与 begonia 的 Goodix 不同 |
| `rosemary.dts:26-38` | `chosen` 里 `atag,videolfb-lcmname = "nt35695_fhd_dsi_cmd_truly_rt5081_drv"` | MTK 通用占位串，**不能据此认定面板型号**（vdo/cmd 由 LCM 驱动运行时按 ID 选择） |
| `rosemary/cust.dtsi:162-191` | `&i2c5`：`subpmic@34`、`usb_type_c@4e`、`subpmic_pmic@1a`、`subpmic_ldo@64` | MT6360 挂在 I2C5（时钟 3.4 MHz） |
| `rosemary/cust.dtsi:231-235` | `&i2c9 { vproc_buck@6b { compatible = "mediatek,vproc_buck"; } }` | 外挂 vproc buck |
| `rosemary/cust.dtsi:245-341` | EINT 表：touch=pio1、fpsensor=pio5、tcpc_pd=pio7、msdc1_ins=pio8、subpmic_pmu_eint=pio16、irq_nfc=pio31、dsi_te=pio43、smart_pa=pio69、main_pmic=pio193 | GPIO 映射（可与 begonia 对照） |

存储（CONFIRMED，SoC 级写死在 `mt6785.dts`，板级不再覆写）：`:3280 ufshci:ufshci@11270000 { compatible = "mediatek,mt8183-ufshci"; … phys = <&ufsphy>; }`、`:3314-3318 ufsphy: phy@11fa0000 { compatible = "mediatek,mt8183-ufsphy"; }`；**eMMC 节点被注释掉**：`msdc0: msdc@11230000`（`:3228`）整段位于 `/* … */`（`:3227-3233`），`msdc1: msdc@11240000`（`:3239`）位于 `/* … */`（`:3238-3244`）；新增通用 `mmc0: mmc0@11230000`（:3256，`compatible = "mediatek,mt6785-mmc"`，`status = "disabled"`）与 `mmc1`（:3268）；`msdc1_ins`（SD 插入）保留在 `:5911`。⇒ **rosemary 内部存储 = UFS，SD 卡走 msdc1**。

---

## 5. begonia(A/B) vs rosemary(C) 逐子系统差异（重点）

> 两棵树同 SoC 字串（都是 `mediatek,MT6785` / `CONFIG_MACH_MT6785=y`），但**不是同一块板**。以下每条都给出文件:行。

| 子系统 | begonia（仓库 A，4.14.336） | rosemary（仓库 C，4.19.325） | 判定 |
|---|---|---|---|
| **SoC** | `begonia.dts:19 compatible="mediatek,MT6785"`；`begonia_user_defconfig:452 CONFIG_MACH_MT6785=y`、`:1419 MTK_PLATFORM="mt6785"`、`:1420 ARCH_MTK_PROJECT="k85v1_64"` | `rosemary.dts:18 mt6785-pinfunc.h`；`rosemary_defconfig:24 MACH_MT6785`、`:61 mt6785`、`:62 ARCH_MTK_PROJECT="rosemary"`；`rosemary/cust.dtsi:2` 头注释 `for MT6785` | **同为 MT6785（CONFIRMED），但 project 名不同：k85v1_64 vs rosemary**。rosemary **不是** mt6853（树里另有 `mt6853.dts` 供别的项目用，NOT_FOUND 于 rosemary 链路） |
| **主 PMIC** | `mt6785.dts:626-627 main_pmic: mt6359-pmic` + `begonia_user_defconfig:1457 PMIC_CHIP_MT6359` | `mt6785.dts:845 main_pmic: mt6359-pmic` + `rosemary_defconfig:72 PMIC_CHIP_MT6359` | **相同 = MT6359（CONFIRMED）**；但 dtsi 引用路径不同：A 用 `mediatek/mt6359.dtsi`（`mt6785.dts:5647`），C 用 `mediatek/v1/mt6359.dtsi`（`:6366`）⇒ **4.19 的 PMIC 绑定目录结构不同，不可直接复用** |
| **子 PMIC / 充电 IC** | MT6360（`mt6785.dts:5360 subpmic_pmu_eint`；`xiaomi-mt6785-common.dtsi:329-339`；**加 Qualcomm SMB1351 副充电 I2C8**：`begonia-mt6785.dtsi:114-116`） | MT6360（`rosemary.dts:65-72`、`:311-316`；`cust.dtsi:162-191` 挂 I2C5）；副路为 **Maxim + TI**（`rosemary_defconfig:80 CONFIG_BATTERY_MAXIM`、`:81 CONFIG_CHARGER_TI`），dts 无 SMB1351 | **不同板（CONFIRMED）**：begonia = MT6360 + 高通 SMB1351 双路并联；rosemary = MT6360 + Maxim/TI 方案 |
| **充电算法** | `begonia-mt6785.dtsi:149 algorithm_name="DualSwitchCharging"`、`:158 parallel_vbus`、`:159 pd_vbus_upper_bound=<9000000>`、`:189-208 qcom,thermal-mitigation-*` + `mi,cycle-count-cv`；专用驱动目录 `charger_begonia/`、`battery_begonia/`、`mt6360_pmu_chg_begonia.c`、`tcpc_begonia/` | `rosemary.dts:53-63 enable_pe_plus/pe_2/pe_4`、`pd_vbus_upper_bound=<12000000>`；无板级 charger 目录（通用 `mediatek/charger`） | **不同板（CONFIRMED）**：电压上限 9 V vs 12 V、双路并联 vs 通用 PE、有/无板级定制驱动 |
| **内部存储** | eMMC 8-bit HS400 **bootable**（`cust_mt6785_msdc.dtsi:15-42`：`host_function=MSDC_EMMC`、`non-removable`、`bootable`、`vmmc-supply=mt_pmic_vemc_ldo_reg`）；`mt6785.dts:2901 msdc0` 有效；ufshci 存在但从未使能 | **UFS**（`mt6785.dts:3280-3311 ufshci`、`:3314 ufsphy`，板级不覆写即启用）；**eMMC 节点被整段注释**（`msdc0` 见 `:3227-3233`、`msdc1` 见 `:3238-3244`）；新增 `mmc0/mmc1`（`:3256/:3268`，`mediatek,mt6785-mmc`，disabled） | **根本不同（CONFIRMED）**：begonia=eMMC，rosemary=UFS |
| **SD 卡** | `cust_mt6785_msdc.dtsi:45+ &msdc1`（`cd-gpios=<&pio 8>`） | `msdc1_ins` EINT pio8（`cust.dtsi:293`）+ `mmc1`（`mt6785.dts:3268`） | 都有 SD，都是 GPIO8 插入检测（CONFIRMED → 说明 BSP 同一血缘，但不代表板相同） |
| **显示** | 3 款面板驱动：`tianma_fhd_nt36672a_dsi_vdo`、`csot_fhd_nt36672a_dsi_vdo`、`ebbg_fhd_ft8719_dsi_vdo`（`begonia_user_defconfig:1537`）；**1080×2340**（`:1544-1545`）；`&mtkfb` **9 组** pinctrl = bias enp/enn + lcm_rst + dsi_te + `lcd_bl_bias_en1/0`（`xiaomi-mt6785-common.dtsi:241-324`）；`chosen` lcmname 为 MTK 占位（`:34`） | 3 款面板驱动：`dsi_panel_k7_38_0c_0a_fhdp_video`、`_k7_44_06_0b_`、`_k7_44_0e_0b_`（`rosemary_defconfig:89`）；**1080×2400**（`:94-95`）；`&mtkfb` **11 组** pinctrl 含 `lcd_bias_enp/enn`、`lcm_rst`、`lcm_dsi_te`、`lcd_ldo18`、`lcm_ldo3`（`rosemary.dts:284-301`） | **不同板（CONFIRMED）**：分辨率 2340 vs 2400、面板厂商/驱动目录互不重叠（交叉核验：begonia 的 3 个面板目录在 C 树 **不存在**，rosemary 的 3 个在 A 树 **不存在**）、显示供电 rail 组合不同（begonia 有 `lcd_bl_bias`，rosemary 有 `lcd_ldo18`/`lcm_ldo3`）。面板 compatible 均不在 dts 里写死（MTK LCM 运行时按 ID 探测）→ 只能从 `CONFIG_CUSTOM_KERNEL_LCM` 判定（CONFIRMED 于配置层，LIKELY 于实物面板型号） |
| **触控** | FocalTech over **SPI5**（`begonia-mt6785.dtsi:60-79`：`compatible="xiaomi,spi-for-tp"` 包装 + `compatible="focaltech,fts"`、`spi-max-frequency=<4500000>`、`display-coords=<0 0 1080 2340>`）；`begonia_user_defconfig:2322 CONFIG_XIAOMI_SPI_TOUCH=y`、`TOUCHSCREEN_MTK is not set` | FocalTech / Goodix over **I2C0**（`touchscreen.dtsi:26-40 goodix,gt9885` 与 `:54-64 focaltech,fts reg=<0x38>` 同时 okay）；`rosemary_defconfig:270 FTS=y`、`:271 GOODIX_GTX8=y` | **不同板（CONFIRMED）**：总线不同（SPI vs I2C）、驱动封装不同（小米 SPI 包装 vs MTK 标准 tpd）、坐标不同（2340 vs 2399） |
| **指纹** | Goodix over **SPI0**（`begonia-mt6785.dtsi:9-19`：`compatible="goodix,goodix-fp"`；`:21-32 &goodix_fp`，irq GPIO4） | FPC over **SPI0**（`cust_mt6785_fingerprint.dtsi:14-16 compatible="fpc,fpc_spi"`；`&fpsensor_finger` :28） | **不同板（CONFIRMED）**：Goodix vs FPC |
| **NFC** | **NXP P61 over SPI1**（`begonia-mt6785.dtsi:92-101 compatible="nxp,p61"`）；`begonia_user_defconfig:4571 CONFIG_BEGONIA_NFC=y`、`:1236 NFC_PN553_DEVICES`；驱动目录 `drivers/p73-spi/` | **MTK NFC / ST21NFC over I2C3**（`rosemary/cust.dtsi:100-106`：`&i2c3 { nfc_mtk:nfc@08 { compatible = "mediatek,nfc"; } }`；`drivers/misc/mediatek/nfc/st21nfc/st21nfc.c` 存在）；`rosemary_defconfig:146 CONFIG_NFC_CHIP_SUPPORT=y` | **不同板（CONFIRMED）**：NXP SPI vs ST/MTK I2C |
| **WiFi/BT/FM** | **SoC 集成 consys**：`CONFIG_MTK_COMBO_CHIP_CONSYS_6785=y`（`begonia_user_defconfig:1667`）；`mt6785.dts:2518 consys`、`:3794 wifi@18000000`；FM=`MT6631_FM`（`:1690`）；无 `connfem` 目录 | 同样 **consys_6785**（`rosemary_defconfig:174`）、FM=`MT6631_FM`（`:183`）；**额外 `CONFIG_MTK_CONNFEM=y`（:175）+ `drivers/misc/mediatek/connectivity/connfem/` 目录**；`rosemary.dts:481 &consys` + gpslna(GPIO155) | **硅层面同族（CONFIRMED 同宏 `CONSYS_6785`）**，但板级前端不同：rosemary 有外部 CONN FEM 表，begonia 无。⇒ **WiFi/BT 不能据"同 SoC"判定兼容**，必须比对 FEM/校准表（本项判 SPECULATION→LIKELY：硬件 FEM 型号无法从 dts 确定） |
| **音频功放** | 无 aw87xxx | `rosemary.dts:524 #include "mediatek/cust_aw87xxx_audio.dtsi"`（AW87xxx 智能功放） | 不同板（CONFIRMED） |
| **其他** | `begonia-mt6785.dtsi:137-146 &lk_charger`、`:211-218 &usb0phy`；`xiaomi-mt6785-common.dtsi:481-510 gpslna pinctrl` | `cust.dtsi:231-235 vproc_buck@6b`、`:387-405 keypad 映射`、`msdc1_ins`（`mt6785.dts:5911`）、`rt-pd-manager`（`:5920-5921`）等空壳 EINT 节点 | 板级外设组合不同（CONFIRMED） |

**§5 结论（CONFIRMED）**：begonia 与 rosemary 同为 MT6785，但 **存储介质（eMMC vs UFS）、副充电方案（SMB1351 vs Maxim/TI）、面板（NT36672A/FT8719/2340 vs k7/2400）、触控总线（SPI vs I2C）、指纹（Goodix vs FPC）、NFC（NXP SPI vs ST/MTK I2C）、音频功放（无 vs AW87xxx）全部不同** —— 是两块不同的板。**禁止把 rosemary 的 dts/驱动当作 begonia 现成件。**

补充（同名同源 ≠ 相同）：两棵 `mt6785.dts` 的 sha1 不同（A：`50a5279e…` 5654 行；C：`2752361d…` 6372 行），`diff` 有 **1406 行改动**（+1062/−344），其中存储相关：`ufshci compatible` 由 `mediatek,ufshci`→`mediatek,mt8183-ufshci`（`mt6785.dts:3281` 侧）、新增 `ufsphy`（`:3314`）、PMIC dtsi 路径 `mediatek/mt6359.dtsi`→`mediatek/v1/mt6359.dtsi`。⇒ 4.19 BSP 对 SoC dts 动过大手术，**不能把 4.14 与 4.19 的 SoC dts 互换**。

---

## 6. 「4.19（rosemary）的驱动能否直接搬到 begonia 5.15」——逐项判定

**总判定：不能直接搬。** 原因分三层（每层都有源码证据）：

**第一层：内核 API 层（移植工作量，CONFIRMED 有实证）**

| 证据（仓库 C，4.19.325） | 说明 |
|---|---|
| `access_ok(VERIFY_…` 出现在 **23** 个 `drivers/misc/mediatek` / `drivers/power/supply/mediatek` 文件 | 5.0 起 `access_ok()` 去掉 type 参数 → 编译失败需改 |
| `->mmap_sem` 出现 1 处 | 5.8 起改名为 `mmap_lock` |
| `get_user_pages(...)`（旧签名）8 个文件 | 5.6 起签名变更 → 需改 |
| `kernel_read(...)`（旧签名）1 个文件 | 5.10 起签名变更 |
| `do_gettimeofday(...)` **197 个文件** | 5.11 起已移除 → 大面积替换为 `ktime_get_real_ts64` |
| `drivers/misc/mediatek/connectivity/common` 中 **41** 个文件引用 `mtk_wcn_stp`/WMT 私有驱动框架 | GKI 5.15 无此框架，且它不是"标准子系统"，只能整包移植 |

**第二层：私有驱动框架 / 绑定层（CONFIRMED，属"重写"而非"移植"）**

| 子系统 | 4.19 的形态（仓库 C 证据） | 5.15 的处境 | 判定 |
|---|---|---|---|
| 显示 | MTK 私有 LCM 框架：`drivers/misc/mediatek/lcm/inc/lcm_drv.h` 定义 `struct LCM_DRIVER` / `LCM_DSI_PARAMS`（begonia 4.14 树同源，`lcm_drv.h` 也有 `struct LCM_DRIVER`） | 上游/ACK 5.15 用 **DRM panel + mipi_dsi**，没有 LCM 框架 | **必须重写为 DRM panel 驱动**；LCM 参数表（时序/初始化序列）可人工迁移，代码不能。LIKELY（"5.15 无 LCM 框架"待 P1 用 `sources/gki/kernel/common` 复核） |
| 存储 | 4.14/4.19 私有 msdc（`mediatek,msdc`）/ 4.19 私有 `mediatek,mt8183-ufshci` + `ufsphy` | 上游 `mtk-sd`（eMMC/SD）与 `ufs-mediatek`（UFS）绑定名与属性都不同（`mediatek,...` 前缀/`mtk-sd` 兼容族） | begonia 是 eMMC：需要把 `cust_mt6785_msdc.dtsi:15-42` 的板级参数（HS400/8bit/`vmmc-supply`）翻译到 `mtk-sd` 绑定。LIKELY（上游支持存在），工作量中等 |
| PMIC | `mediatek,mt6359-pmic` + pwrap（`mt6785.dts:618-628` 4.14；4.19 在 `:845`）| 上游有 mt6397/mt6359 家族与 pwrap 驱动，但 A 树用 `mediatek/mt6359.dtsi`、C 树用 `mediatek/v1/mt6359.dtsi`，regulator 命名（`mt_pmic_vemc_ldo_reg` 等）是 MTK 自定义 | LIKELY 可复用上游驱动 + 重写 dts；但**begonia 的 eMMC vmmc 依赖 `mt_pmic_vemc_ldo_reg`**，regulator 映射必须逐个核对 |
| 充电/TypeC | MTK 私有 `mtk_charger` 框架（`drivers/power/supply/mediatek/charger/mtk_charger_intf.h`）+ MT6360 MFD 子设备 + begonia 专属 `DualSwitchCharging`/`smb1351` | 上游 5.15 有 `mt6360_charger`/`mt6360_typec`（LIKELY），但 **begonia 的核心是"双路并联（MT6360+SMB1351）+ mi 循环衰减"私有算法**，上游没有对应实现 | **驱动程序可部分复用（MT6360 侧），策略层必须自研**；quest: `qcom,smb1351-charger` 驱动在 5.15 上游无（高通原厂代码只在其自家树）→ 需自写 |
| 触控 | begonia：FocalTech 小米 SPI 包装（`xiaomi,spi-for-tp`）；rosemary：MTK tpd + `focaltech,fts`/`goodix,gt9885` | 上游有通用 i2c focaltech/goodix 驱动，但没有"SPI 包装 + 小米触控特性"层 | **可参考上游驱动，但 SPI 绑定、GPIO/中断、report 校准必须重写**。LIKELY |
| WiFi/BT/FM | `drivers/misc/mediatek/connectivity/{wlan,bt,gps,fmradio,connfem}` 全套私有栈，`WIFI_RAM_CODE*`/`ROM_PATCH*` 固件加载 + WMT/STP 字符设备 + `mtk_wcn_*` 内核 API | GKI 5.15 **完全没有** consys 栈，且 GKI 不允许修改核心（这些代码大量依赖 MTK 私有 core patch） | **不可移植，只能整包 port 并解决 GKI 冲突**：这是本项目最大技术风险（CONFIRMED 风险存在，工作量属 LIKELY 极大） |
| NFC | begonia：`nxp,p61` over SPI + `drivers/p73-spi`；rosemary：`mediatek,nfc` over I2C + `st21nfc` | 上游有 nxp-nci/pn544 等驱动，P61 私有 | begonia 需自研/移植 `p73-spi`（含固件下载）。LIKELY |
| 指纹 | begonia：`goodix,goodix-fp` SPI0；rosemary：`fpc,fpc_spi` SPI0 | 上游无 Goodix/FPC 指纹 SPI 驱动 | 需从 4.14 树移植（小驱动，工作量低）。LIKELY |

**第三层：GKI 约束层（CONFIRMED）**

- 计数证据：仓库 C 在 `kernel/`、`mm/`、`include/linux/` 内就有 **37** 个文件含 `MTK_`、**21** 个含 `mtk_` 私有补丁（样本：`include/linux/pm_qos.h`、`include/linux/blk_types.h`、`include/linux/dma-iommu.h`、`include/linux/iova.h`、`include/linux/platform_data/{mtk_scp,spi-mt65xx}.h`）。⇒ 这些 BSP 是**打过核心补丁的 vendor kernel**，不是可以"编译成 GKI 兼容模块"的形态：
  - GKI 2.0（5.15）要求 vendor 部分只能以模块形式使用 **稳定 KMI（导出符号）**，且核心（`mm/`、`kernel/sched`、`include/linux` 内部结构）不可改；
  - MTK 私有栈（consys、LCM、mtk_charger、msdc、ddp）大量直接调用核心内部 API 并依赖核心补丁 → 必须以"模块 + 上游等价实现"重写，不能整树移植。
- C 树虽有 `android/abi_gki_aarch64*`（ACK 4.19 GKI-1.0 形态，`lineage-23.x` 世代可能做过 GKI 化尝试），但其 `build.config.gki*` 指向的是 **4.19 的 ACK**，**不是 5.15**；GKI-1.0(4.19) 与 GKI-2.0(5.15) 的 KMI 规则不同。LIKELY（ABI 文件确实是 4.19 ACK 形态，AOSP 5.15 使用 `android/abi_gki_aarch64.stg` 等，需 P1 用 `sources/gki` 复核）

**§6 可直接落地的结论（对 P1/P2 有用）**：

1. **硬件事实清单（GPIO/I2C 地址/中断/面板参数）可以从 begonia 4.14 dts 100% 继承**（CONFIRMED）——这部分和内核版本无关。
2. **可复用为"参考实现"但不能编译复用的驱动**：FocalTech 触控参数、Goodix 指纹、NXP P61 NFC、SMB1351 充电策略参数、NT36672A/FT8719 面板初始化序列（LCM 时序表是数据，可迁移）。
3. **必须新写的**：DRM panel 驱动外壳、mtk-sd/eMMC 绑定映射、mtk_charger 策略层（DualSwitchCharging/SMB1351）、consys + WiFi/BT/FM 桥接。
4. **完全不能用 rosemary（4.19）的**：全部 dts（eMMC 被删、UFS 写死）、面板驱动、触控总线配置、充电策略（12 V / Maxim+TI）、指纹/NFC 配置。

---

## 7. 许可证与可信度

| 仓库 | 官方性 | 许可证文件 | GPL 头覆盖率 | vendor blobs | 可信度评估 |
|---|---|---|---|---|---|
| A `xiaomi-begonia-dev` | **非 Xiaomi 官方 org**（Xiaomi 官方内核仓在 `MiCode/*`）；社区维护者，提交者含 MrErenK / Christopher N. Hesse 等 LineageOS 圈人物 | `COPYING` 18693 B（标准 GPL-2.0 全文本），sha1 `d3c00f93…` | `drivers/misc/mediatek` 下 SPDX GPL-2.0 **3705** 文件 | 无（`firmware/` 仅 11 个 `.bin.ihex` 文本） | **中高**：板级 dts 完整、可交叉验证（A/B 逐字节一致），是 begonia 的最佳源码基线。SPECULATION：其 4.14 基线来自 OEM 泄露+社区反编译补全（LIKELY 基于 MTK BSP 与小米开源包） |
| B `begonia-dev` | 非官方 org（社区） | 同上（sha1 相同） | **3703** 文件 | 无 | 中：与 A 高度重叠，多样性低；可作为交叉验证 |
| C `xiaomi-mt6785-dev` | 非官方 org（"mt6785-dev" 社区，LineageOS 设备维护者 LinkBoi00） | `COPYING` **423 B** ACK 精简版，sha1 `64ad6386…`，**另有 `LICENSES/` 目录 + `OWNERS`** | **8102** 文件 | 无（`firmware/` 2 项） | 中高：是 rosemary 的一手维护树，带 ACK 4.19 骨架（`android/`、`build.config.gki*`）；**但与你目标板无关** |

共性：三个仓库都**没有** `prebuilts/`、**没有**二进制 blob 目录（固件由 Android vendor 分区提供，不在内核树）；**都是社区仓库，不能当作"Xiaomi 官方支持某内核"的证据**（CONFIRMED：org 名非 MiCode；是否有 MiCode 对应仓库 NOT_FOUND，本轮未核实 MiCode 侧）。

---

## 8. 对 Lead 四问的直接回答

**Q1：`xiaomi-begonia-dev_fifteen`（2025-01）是否包含 5.x/6.x 移植尝试？**
**没有（CONFIRMED，否定证据齐全）**：
1. `Makefile:1-7`：`VERSION = 4 / PATCHLEVEL = 14 / SUBLEVEL = 336 / EXTRAVERSION = (空) / NAME = Petit Gorille`（与 `aosp-13` 完全一致）；
2. `find` 全树：文件名含 `bazel`/`kleaf` 的条目 **0**（A1/A2/B/C 四棵树全为 0）；
3. `grep 'KERNEL_VERSION_5|5\.15|6\.1'`：`Makefile`、`arch/arm64/Kconfig`、`build.config.common`、`build.config.mtk.aarch64`、`kenv.mk`、`Android.mk` **全部 0 命中**；
4. defconfig 里也没有 `5.15` 字样；`CONFIG_LOCALVERSION="-Astera"`（`begonia_user_defconfig:51`）只是本地名；
5. 分支名 `fifteen/fourteen/aosp-13` 是 **ROM Android 版本**，不是内核版本；`fifteen` 相对 `aosp-13` 的差异是通用代码上游回移（`Documentation/filesystems/f2fs.rst`、`arch/arm64/crypto/*` 等），**板级 8 个 dts 逐字节相同**（`logs/refsrc/cmp_aosp13_fifteen.txt`）。
⇒ **结论：不存在 begonia 的 5.x 内核分支/移植，5.15 必须从零起。**

**Q2：rosemary 逐子系统对比 + 4.19 驱动能否直接搬到 5.15？**
见 §5（逐子系统表格：PMIC/存储/显示/触控/充电/WiFi-BT 全部有 file:line）与 §6（三层判定）。一句话：**不能直接搬**；卡点按优先级 = ①consys WiFi/BT/FM 私有栈（含固件与 WMT/STP）②LCM 私有显示框架（须改 DRM panel）③mtk_charger 双充策略（begonia 是 MT6360+SMB1351）④eMMC msdc→mtk-sd 绑定 ⑤触控 SPI 包装 ⑥核心补丁 37+21 文件与 GKI KMI 冲突。寄存器/Ioctl 层面：MTK 私有驱动大量使用自定义 ioctl/字符设备（如 WMT、`/proc/`、`/dev/` 节点）与私有寄存器表（`*_reg.h`），这些**不随内核版本变化**，但**必须重写成 5.15 的 driver 框架**才能编译；"能否直搬"的答案是 **不能，需按模块重写，只有数据表可迁移**。

**Q3：四仓库许可证与可信度？** 见 §7。要点：A/B/C 均**非 Xiaomi 官方 org**；A/B 用完整 GPL-2.0 `COPYING`(18693B)，C 用 ACK 精简 `COPYING`(423B)+`LICENSES/`；四树都无二进制 blob；`drivers/misc/mediatek` 的 GPL 头覆盖率 3705/3703/8102 文件（A/B/C）。

**Q4：各仓库 defconfig 与可编译性？**

| 仓库 | defconfig 数 | 关键 defconfig | 构建系统 | 可编译性判定 |
|---|---|---|---|---|
| A aosp-13 | **33** | `begonia_user_defconfig`（**5318 行完整 .config**，最实用）、`k85v1_64_defconfig`（参考板）、`stock_defconfig` | 传统 Makefile+Kbuild+`Android.mk`+`kenv.mk`；16 个 `build.config`；**无 Prebuilt 工具链**（`build.config.mtk.aarch64:6-12` 指向 `prebuilts/clang/...clang-r383902`） | **需外部工具链**：用 AOSP/Lineage 的 `kernel/build` + prebuilts（clang-r383902 + aarch64 GCC 4.9）或 `build.config` 流程；树内 `make ARCH=arm64 begonia_user_defconfig && make` 需自备 `aarch64-linux-android-` 交叉工具链。CONFIRMED 缺工具链，实际编译未验证（NOT_FOUND 编译产物） |
| A fifteen | 33 | 同上 | 同上 | 同上 |
| B 14.0 | **32** | `begonia_user_defconfig`（**仅 487 行 fragment**，需 `savedefconfig` 补齐或配合 `k85v1_64_defconfig`） | 同 A | 同 A，但 defconfig 是片段，**不能单独直接 `make begonia_user_defconfig`**（LIKELY 需 `make k85v1_64_defconfig` 后再叠加） |
| C lineage-24.0 | **25** | `rosemary_defconfig`（403 行 fragment）、`gki_defconfig`、`k85v1_64_k419_defconfig` | 传统 Makefile + `Android.mk`（无 `kenv.mk`）+ **26 个 build.config（含 GKI 套件）** + `android/abi_gki_aarch64*` | 需外部 clang-r433403b（`build.config.mtk.aarch64.tiramisu:5-8`）；4.19 + LLVM=1 + LTO/CFI/SCS（`:5-7`）；**实际编译未验证**（NOT_FOUND） |

---

## 9. 对后续阶段的结论性建议

1. **begonia 的唯一可信源码基线 = 仓库 A（`aosp-13` 或 `fifteen`）+ 仓库 B 作为交叉验证**；硬件事实以 `begonia.dts`/`begonia-mt6785.dtsi`/`xiaomi-mt6785-common.dtsi`/`cust_mt6785_msdc.dtsi` 为准（8 个文件三树两两逐字节一致，CONFIRMED）。
2. **不要试图把 rosemary（4.19）当 begonia 用**：dts 层面就有 7 处硬冲突（eMMC/UFS、面板、触控总线、指纹、NFC、充电拓扑、音频功放），任何"rosemary 能跑所以 begonia 也能跑"的推论都是把「同 SoC 家族」当「硬件兼容」，明确禁止。
3. **5.15 移植的工作量评估应以"重写驱动 + 数据迁移"为模型**，而不是"移植 4.19 驱动"。可迁移的数据：LCM 初始化序列/时序、电池曲线（`mt6785_battery_prop/table.dtsi`）、thermal-mitigation 表、GPIO 映射。
4. **P1 应尽快补的验证**（审计未覆盖，均为 NOT_FOUND）：① 各仓库总提交数与完整历史（`git fetch --deepen` 需在带宽空闲时补跑）；② GitHub 元数据（API 限流，需换令牌或延后）；③ 实际编译一次 A 的 `begonia_user_defconfig`（验证工具链可用性）；④ 5.15 上游对 mt6359/mt6360/mtk-sd/ufs-mediatek 的支持度（等 `sources/gki/kernel/common` 就绪）。

---

## 10. 证据索引与复现

| 文件（`$WS/logs/refsrc/`） | 内容 |
|---|---|
| `lsremote_{xiaomi-begonia-dev,begonia-dev,xiaomi-mt6785-dev}.txt` | 三仓库分支枚举原文 |
| `clone_{xiaomi-begonia-dev_aosp-13,xiaomi-begonia-dev_fifteen,begonia-dev_14.0,xiaomi-mt6785-dev_lineage-24.0}.log` | 克隆日志 |
| `inv_xiaomi-begonia-dev_aosp-13.txt`、`inv_xiaomi-begonia-dev_fifteen.txt`、`inv_begonia-dev_14.0.txt`、`inv_xiaomi-mt6785-dev_lineage-24.0.txt` | 逐仓库清点（版本/defconfig/dts/构建/许可证） |
| `ev_begonia_dts.txt`、`ev_rosemary.txt`、`ev_rosemary_board.txt`、`ev_mt6785dts.txt` | 板级 dts 原文摘录（含行号） |
| `cmp_begonia_rosemary.txt` | 存储/defconfig/后选/GKI 产物对比（442 行） |
| `cmp_aosp13_fifteen.txt` | A 仓库两分支板级一致性 |
| `ev_chips.txt` | WiFi/BT 组合芯片、面板目录、charger 定制目录、dts 规模 |
| `ev_final_checks.txt` | 悬空 include、ufs/emmc 节点状态、充电参数原文、触控节点原文 |
| `ev_lead_questions.txt` | 四问原始证据（bazel/kleaf 计数、COPYING、build.config、API 迁移统计） |
| `ev_gaps.txt` | author/committer 日期、固件名、dts 清单、mt6785.dts 差异统计 |
| `ev_linenos.txt` | 本文件所有引用行号的原始 grep 输出（232 行） |
| `history_deepen.txt` | 加深历史尝试（按 Lead 要求中止，仅首行） |

复现命令（示例）：

```bash
git -C $WS/sources/ref/xiaomi-begonia-dev_aosp-13 rev-parse HEAD       # 119b3f50…
sed -n '1,7p' $WS/sources/ref/xiaomi-begonia-dev_aosp-13/Makefile     # 4.14.336
grep -n 'main_pmic: mt6359-pmic' $WS/sources/ref/xiaomi-begonia-dev_aosp-13/arch/arm64/boot/dts/mediatek/mt6785.dts   # :626
grep -n 'msdc0: msdc@\|ufshci:ufshci@\|ufsphy:' $WS/sources/ref/xiaomi-mt6785-dev_lineage-24.0/arch/arm64/boot/dts/mediatek/mt6785.dts
grep -n 'CONFIG_CUSTOM_KERNEL_LCM\|CONFIG_LCM_HEIGHT\|CONFIG_MTK_COMBO_CHIP_CONSYS_6785' $WS/sources/ref/*/arch/arm64/configs/*.defconfig
```

---

## 11. 未验证项（NOT_FOUND / 待补）

1. 各仓库**完整提交数与历史**（depth=1，可读 1 条；加深操作已按要求中止）。
2. GitHub **仓库元数据**（stars/fork/description）：REST API 限流（`54.255.235.130` 配额耗尽）。
3. **实际编译验证**：四份树都缺 in-tree prebuilts，未执行编译，故"可编译"仅基于构建系统形态判断（CONFIRMED 形态、NOT_FOUND 产物）。
4. **5.15 上游对应驱动支持度**（mt6359/mt6360/mtk-sd/ufs-mediatek/上游 panel）：`sources/gki/kernel/common` 审计期间为空，相关判断标 LIKELY。
5. **实物面板/触控/FEM 型号**：dts 未写死（MTK 运行时探测），只能用 `CONFIG_CUSTOM_KERNEL_LCM` + 驱动目录推断（LIKELY）。
6. **MiCode（Xiaomi 官方）是否有 begonia 官方 4.14 仓库**：本轮未核实（属可选交叉验证）。
