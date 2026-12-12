# P0_SOURCE_AUDIT — begonia（Redmi Note 8 Pro / MT6785）向 Linux 5.15 GKI 2.0 移植的源码审计

> 本文件是 **P0.1 + P0.2 的汇总交付**，由两路独立审计合并而成，并在末尾给出交叉结论：
> - **Part A**（P0.1）参考源码审计：三套候选内核仓库（begonia 系 4.14 ×2、rosemary 4.19 ×1）与 Google 官方 GKI 目标核实。原始文件 `docs/_parts/refsrc.md`（366 行/46 KB）。
> - **Part B**（P0.2）现役内核深度审计：SuzaKu V2 4.14 树（`/home/Fog/susfs/ksrc`）源码级逐子系统取证。原始文件 `docs/_parts/suzaku.md`（490 行/54 KB）。
> - 相关的后续 P0 交付：`docs/MT6785_DRIVER_PORTING_MATRIX.md`（38 子系统移植矩阵）、`docs/GKI_KMI_FEASIBILITY.md`（KMI/Kleaf 可行性）、`docs/BOOT_CHAIN_ANALYSIS.md`（启动链）、`docs/P0_RISK_REGISTER.md`（R1–R18 风险册）。
>
> **证据等级**（全文统一）：`CONFIRMED` = 本次实际读源码/读产物/跑命令得到，附文件路径与行号；`LIKELY` = 多源间接一致但未直接取到；`SPECULATION` = 技术推测，无直接证据；`NOT_FOUND` = 已查但不存在/未取得。

---

## 0. 执行摘要（先看这 10 条）

| # | 结论 | 等级 | 证据位置 |
|---|---|---|---|
| 1 | 目标 GKI 版本**确认为 5.15.216**：`kernel/common` tag `android14-5.15-2026-10_r1` = commit `d27d302768fb6f8fc21251f4d2b44119406effe8`，其 `Makefile` 为 `VERSION=5 / PATCHLEVEL=15 / SUBLEVEL=216`、`NAME="Trick or Treat"` | CONFIRMED | 本文件 §1 |
| 2 | **没有任何 begonia 的 5.15/6.x 移植先例**：`xiaomi-begonia-dev` 的 `aosp-13` 与 `fifteen` 分支均为 4.14.336，全树 bazel/kleaf = 0，无 5.x 代码 | CONFIRMED | Part A §1.1、§2 |
| 3 | begonia 真实 BSP 是**4.14.336** 的两套 fork（A `xiaomi-begonia-dev@aosp-13`、B `begonia-dev@14.0`），8 个板级 dts 逐字节相同 | CONFIRMED | Part A §1、§2.1 |
| 4 | 唯一 4.19 参考是 **rosemary（Redmi Note 10S）** `xiaomi-mt6785-dev@lineage-24.0` = 4.19.325（分支被 rebase，committer 2026-10-31），**不是 begonia 源码**；与 begonia 有 **7 处硬冲突**（存储/充电/显示/触控/指纹/NFC/PMIC dtsi 路径） | CONFIRMED | Part A §4、§5 |
| 5 | **4.19→5.15 不能直搬驱动**：API 迁移面（`do_gettimeofday` 197 文件、`access_ok` 23、`get_user_pages` 8）+ 私有框架（`LCM_DRIVER`/`mtk_charger`/`msdc`/`consys WMT/STP` 41 文件）+ 内核核心被 `MTK_` 补丁侵入 37+21 文件；**只有数据表可迁移**（LCM 时序、电池曲线、GPIO 映射） | CONFIRMED | Part A §6 |
| 6 | 现役 SuzaKu 树 = **4.14.356-openela-rc1** + `LOCALVERSION="-Suzakukernel-V2"` + 完整 `drivers/misc/mediatek`（134 个子目录）；构建走 `Image.gz-dtb` + `APPENDED_DTB_IMAGE_NAMES="mediatek/mt6785"` + `OVERLAY_IMAGE_NAMES="mediatek/begonia"` | CONFIRMED | Part B §2.1、§3.1 |
| 7 | 现役树**显示不走 DRM**（`# CONFIG_DRM is not set`、`CONFIG_FB=y`、`MTK_FB=y` ⇒ `drivers/gpu/drm/mediatek` 整包不编译）；**IOMMU 不走 SMMU**（私有 `MTK_M4U=y`）；**中断是 GICv3 无 ITS**；**存储是 eMMC**（UFS 驱动存在但非 UFS 启动） | CONFIRMED | Part B §4.7–4.10 |
| 8 | 树内 root 栈实为 **KernelSU v0.9.5 + SUSFS v1.5.5**（无 KPROBES，全靠手工 hook），与设备上运行的 ReSukiSU 4.1.0 / SUSFS 2.2.0 不是同一物；公告中的 **SUSFS 2.2.0 = NOT_FOUND**，Android 17 QPR0 = SPECULATION | CONFIRMED / NOT_FOUND | Part B §4.18、§5 |
| 9 | GKI 的 KMI 是 **23 份厂商 symbol list 的并集（29,421 条 → 去重 7,032 = .stg 全集，双向差集 0）**，且 MediaTek 自家的 `mtkott`/`mtktv` 清单里 **`mtk*` 符号 0 个** ⇒ "缺符号就申请"不是 GKI 化路径 | CONFIRMED | `docs/GKI_KMI_FEASIBILITY.md` §2.2 |
| 10 | mainline 5.15 与 master 对 MT6785 **零支持**（无 mt6785 DT/clk/pinctrl/soc，`drivers/thermal/mediatek` 在 5.15 连目录都不存在）⇒ 5.15 移植 100% 依赖重写/移植厂商 BSP，不能靠主线 | CONFIRMED | 本文件 §5、矩阵 §3 |

**一句话结论**：P0 的可行性结论是「**技术上不是把 4.14 树“升级”到 5.15，而是要把 MT6785 的 SoC 支撑在 5.15 上重新落地**」；GKI 2.0 的 KMI 机制不为此设备提供捷径（MTK 私有抽象在 KMI 中命中 0），因此 P2 的路线必须是先做 **非 GKI 的 5.15 bring-up**，再评估收敛到准 GKI。

---

## 1. GKI 目标核实（P0.1-D）

- manifest 仓库分支：`https://android.googlesource.com/kernel/manifest` 的 `common-android14-5.15-2026-10` = `79b9a3d0ac08dc64deeb3e973aadb7a4862623ef`。
- 该 manifest 中：`superproject` rev = `common-android14-5.15-2026-10`；`path="common"` 指向 `kernel/common` rev `android14-5.15-2026-10`；`path="build/kernel"` 提供 `kleaf/bazel.sh→tools/bazel` 与 `WORKSPACE` 两个 linkfile；`prebuilts/{clang/host/linux-x86,bazel/linux-x86_64,jdk/jdk11,build-tools,kernel-build-tools}`、`tools/mkbootimg`、`common-modules/virtual-device`（rev `3bd713568a58641e2c44c41c796836d0f5454f46`）。
- `kernel/common` tag `android14-5.15-2026-10_r1` → commit `d27d302768fb6f8fc21251f4d2b44119406effe8`（tag 对象 `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`）。**注意**：`afaaa030…` 是 tag 对象 SHA，不是 commit SHA，做 `git rev-parse HEAD` 核对时必须是 `d27d3027…`。
- `Makefile`（tag 内）：`VERSION = 5`、`PATCHLEVEL = 15`、`SUBLEVEL = 216`、`EXTRAVERSION =`、`NAME = Trick or Treat` ⇒ **Linux 5.15.216**，与任务书要求一致。
- manifest 的 `refs/tags/android14-5.15-2026-10_r1` **在 kernel/manifest 仓库中不存在**（只有分支）；`repo init -b refs/tags/...` 因此失败，正确做法是 `repo init -b common-android14-5.15-2026-10`，然后在 `common/` 内单独 `git fetch --depth=1 origin refs/tags/android14-5.15-2026-10_r1` 并 `checkout --detach FETCH_HEAD`。

---

## Part A — P0.1 参考源码审计

<!-- A:BEGIN -->
状态：PASS — 三个候选仓库全部浅克隆落地并逐项取证；「rosemary(MT6785/4.19) 与 begonia(MT6785/4.14) 是不同板、且 4.19 的 MTK 私有驱动不能直接搬 5.15」已由 dts/defconfig/驱动目录三重证据证实。

## P0.1 参考源码审计（begonia GKI 2.0 / 5.15 移植的前置基线）

- 审计员：refsrc-audit（共享任务 task-1）
- 时间：2026-11-11（UTC+8）
- 环境：WSL2 Ubuntu-24.04，32 vCPU / 15 GiB，`http_proxy=http://127.0.0.1:7897`，工程根 `$WS=/home/Fog/projects/begonia-gki-5.15`
- 克隆落点：`$WS/sources/ref/`（全部 `--depth=1 --single-branch --no-tags`）
- 原始日志：`$WS/logs/refsrc/`（`lsremote_*.txt`、`inv_*.txt`、`clone_*.log`、`ev_*.txt`、`cmp_*.txt`、`history_deepen.txt`）
- 结论标注：**CONFIRMED** = 本机源码/命令直接证据；**LIKELY** = 强间接证据；**SPECULATION** = 推测；**NOT_FOUND** = 查过没有

---

### 0. 方法与已知限制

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

### 1. 三仓库总表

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

#### 1.1 Makefile 版本行（原文与行号，CONFIRMED）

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

### 2. 仓库 A：xiaomi-begonia-dev/android_kernel_xiaomi_mt6785（**begonia 真身，4.14**）

#### 2.1 版本与分支

- `aosp-13` = `119b3f501476d428815e4f27c3d975217e6e0984`，4.14.336（`Makefile:3-5`）
- `fifteen` = `80d45b2c963e6a9e558988b130d938ea612b40ec`，4.14.336（`Makefile:3-5`）
- `fourteen` = `a77d044dd98d0e399118cee6e4a44a9658c6a1ac`（未克隆，仅 ls-remote）
- `aosp-13` vs `fifteen` 的**板级 dts 逐字节相同**（CONFIRMED，`logs/refsrc/cmp_aosp13_fifteen.txt`）：`begonia.dts`、`begoniain.dts`、`begonia-mt6785.dtsi`、`xiaomi-mt6785-common.dtsi`、`cust_mt6785_msdc.dtsi`、`novatek-nt36xxx-spi.dtsi`、`cust_mt6785_touch_1080x2160.dtsi`、`mt6785.dts` 全部 SAME；defconfig 清单也完全相同（33 项）；差异只在通用代码（f2fs/crypto/llvm 文档等上游回移）。

#### 2.2 defconfig 清单（`arch/arm64/configs/`，33 项，CONFIRMED）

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

#### 2.3 设备树（`arch/arm64/boot/dts/mediatek/`，108 条目；**有 begonia 设备树**，CONFIRMED）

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

#### 2.4 构建系统与许可证

- 传统 **Makefile + Kbuild + `Android.mk` + `kenv.mk`**（CONFIRMED：`kenv.mk` 存在、无 `BUILD.bazel`/`MODULE.bazel`、无 `kleaf`）
- `build.config` 家族 **16 个**：`build.config.aarch64/common/mtk.aarch64/mtk.aarch64.gcc/mtk.aarch64.kasan/mtk.aarch64.ubsan/mtk.arm/mtk.arm.kasan/…`
- `build.config.mtk.aarch64:1-12`：`ARCH=arm64`、`CROSS_COMPILE=aarch64-linux-androidkernel-`、`CC=clang`、`LD=ld.lld`、`LD_LIBRARY_PATH=prebuilts/clang/host/linux-x86/clang-r383902/lib64`、`KERNEL_DIR=kernel-4.14`、`LINUX_GCC_CROSS_COMPILE_PREBUILTS_BIN=prebuilts/gcc/linux-x86/aarch64/aarch64-linux-android-4.9/bin` → **需要树外 prebuilts**（树内 `prebuilts/` NOT_FOUND）
- 许可证：`COPYING` 18693 B，sha1 `d3c00f9396c6d0277727cec522ff6ad1ea0bc2da`（标准 GPL-2.0 文本）；无 `LICENSES/` 目录；`drivers/misc/mediatek` 下 SPDX `GPL-2.0` 头 **3705** 个文件；无 vendor blob 目录；`firmware/` 仅 11 项（`Makefile`、`.gitignore` + 9 个 `.bin.ihex` 文本，Goodix/Novatek/FocalTech 触控固件），**无二进制 blob**

---

### 3. 仓库 B：begonia-dev/android_kernel_xiaomi_mt6785（14.0，**begonia 真身，4.14**）

- 分支 `14.0`，HEAD `2626dbc1810b90f62992c138f06cba9fff2c2bf8`
- `Makefile:2-6` → 4.14.336 `Petit Gorille`
- `begonia_user_defconfig` **仅 487 行**（savedefconfig 片段式，`CONFIG_LOCALVERSION="-perf"`），关键行：`:41 MACH_MT6785`、`:66 APPENDED_DTB_IMAGE_NAMES="mediatek/mt6785"`、`:67 DTB_OVERLAY_IMAGE_NAMES="mediatek/begonia"`、`:93 MTK_PLATFORM="mt6785"`、`:94 ARCH_MTK_PROJECT="k85v1_64"`、`:98 PMIC_CHIP_MT6359`
- defconfig 总数 **32**（比 A 少 `stock_defconfig`）
- **begonia 8 个 dts 与仓库 A 逐字节相同**（CONFIRMED）：`begonia.dts` 20、`begoniain.dts` 20、`begonia-mt6785.dtsi` 218、`xiaomi-mt6785-common.dtsi` 548、`cust_mt6785_msdc.dtsi` 199、`novatek-nt36xxx-spi.dtsi` 501、`cust_mt6785_touch_1080x2160.dtsi` 127、`mt6785.dts` 5654
- 构建系统与 A 相同（`kenv.mk`+`Android.mk`+16 个 `build.config`，无 bazel/kleaf，无 prebuilts）；`COPYING` 同 sha1
- 结论：**B ≈ A 的另一个 fork，板级描述完全一致**（LIKELY 同一份 MTK BSP 派生；差异在 defconfig 表达方式与少量通用代码）

---

### 4. 仓库 C：xiaomi-mt6785-dev/android_kernel_xiaomi_mt6785（lineage-24.0，**Redmi Note 10S / rosemary，4.19**）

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

#### 4.1 rosemary 板级 dts 证据（CONFIRMED）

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

### 5. begonia(A/B) vs rosemary(C) 逐子系统差异（重点）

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

### 6. 「4.19（rosemary）的驱动能否直接搬到 begonia 5.15」——逐项判定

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

### 7. 许可证与可信度

| 仓库 | 官方性 | 许可证文件 | GPL 头覆盖率 | vendor blobs | 可信度评估 |
|---|---|---|---|---|---|
| A `xiaomi-begonia-dev` | **非 Xiaomi 官方 org**（Xiaomi 官方内核仓在 `MiCode/*`）；社区维护者，提交者含 MrErenK / Christopher N. Hesse 等 LineageOS 圈人物 | `COPYING` 18693 B（标准 GPL-2.0 全文本），sha1 `d3c00f93…` | `drivers/misc/mediatek` 下 SPDX GPL-2.0 **3705** 文件 | 无（`firmware/` 仅 11 个 `.bin.ihex` 文本） | **中高**：板级 dts 完整、可交叉验证（A/B 逐字节一致），是 begonia 的最佳源码基线。SPECULATION：其 4.14 基线来自 OEM 泄露+社区反编译补全（LIKELY 基于 MTK BSP 与小米开源包） |
| B `begonia-dev` | 非官方 org（社区） | 同上（sha1 相同） | **3703** 文件 | 无 | 中：与 A 高度重叠，多样性低；可作为交叉验证 |
| C `xiaomi-mt6785-dev` | 非官方 org（"mt6785-dev" 社区，LineageOS 设备维护者 LinkBoi00） | `COPYING` **423 B** ACK 精简版，sha1 `64ad6386…`，**另有 `LICENSES/` 目录 + `OWNERS`** | **8102** 文件 | 无（`firmware/` 2 项） | 中高：是 rosemary 的一手维护树，带 ACK 4.19 骨架（`android/`、`build.config.gki*`）；**但与你目标板无关** |

共性：三个仓库都**没有** `prebuilts/`、**没有**二进制 blob 目录（固件由 Android vendor 分区提供，不在内核树）；**都是社区仓库，不能当作"Xiaomi 官方支持某内核"的证据**（CONFIRMED：org 名非 MiCode；是否有 MiCode 对应仓库 NOT_FOUND，本轮未核实 MiCode 侧）。

---

### 8. 对 Lead 四问的直接回答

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

### 9. 对后续阶段的结论性建议

1. **begonia 的唯一可信源码基线 = 仓库 A（`aosp-13` 或 `fifteen`）+ 仓库 B 作为交叉验证**；硬件事实以 `begonia.dts`/`begonia-mt6785.dtsi`/`xiaomi-mt6785-common.dtsi`/`cust_mt6785_msdc.dtsi` 为准（8 个文件三树两两逐字节一致，CONFIRMED）。
2. **不要试图把 rosemary（4.19）当 begonia 用**：dts 层面就有 7 处硬冲突（eMMC/UFS、面板、触控总线、指纹、NFC、充电拓扑、音频功放），任何"rosemary 能跑所以 begonia 也能跑"的推论都是把「同 SoC 家族」当「硬件兼容」，明确禁止。
3. **5.15 移植的工作量评估应以"重写驱动 + 数据迁移"为模型**，而不是"移植 4.19 驱动"。可迁移的数据：LCM 初始化序列/时序、电池曲线（`mt6785_battery_prop/table.dtsi`）、thermal-mitigation 表、GPIO 映射。
4. **P1 应尽快补的验证**（审计未覆盖，均为 NOT_FOUND）：① 各仓库总提交数与完整历史（`git fetch --deepen` 需在带宽空闲时补跑）；② GitHub 元数据（API 限流，需换令牌或延后）；③ 实际编译一次 A 的 `begonia_user_defconfig`（验证工具链可用性）；④ 5.15 上游对 mt6359/mt6360/mtk-sd/ufs-mediatek 的支持度（等 `sources/gki/kernel/common` 就绪）。

---

### 10. 证据索引与复现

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

### 11. 未验证项（NOT_FOUND / 待补）

1. 各仓库**完整提交数与历史**（depth=1，可读 1 条；加深操作已按要求中止）。
2. GitHub **仓库元数据**（stars/fork/description）：REST API 限流（`54.255.235.130` 配额耗尽）。
3. **实际编译验证**：四份树都缺 in-tree prebuilts，未执行编译，故"可编译"仅基于构建系统形态判断（CONFIRMED 形态、NOT_FOUND 产物）。
4. **5.15 上游对应驱动支持度**（mt6359/mt6360/mtk-sd/ufs-mediatek/上游 panel）：`sources/gki/kernel/common` 审计期间为空，相关判断标 LIKELY。
5. **实物面板/触控/FEM 型号**：dts 未写死（MTK 运行时探测），只能用 `CONFIG_CUSTOM_KERNEL_LCM` + 驱动目录推断（LIKELY）。
6. **MiCode（Xiaomi 官方）是否有 begonia 官方 4.14 仓库**：本轮未核实（属可选交叉验证）。
<!-- A:END -->

---

## Part B — P0.2 SuzaKu 4.14 现役树深度审计

<!-- B:BEGIN -->
## SuzaKu V2（4.14 现役内核树）源码级审计

> **0 状态行**
> 审计对象：`/home/Fog/susfs/ksrc`（HEAD `0d2ec0ae973ec500b559e282fcafb544d295ba5d`，分支 `susfs-work`，脏工作树 48 项）。
> 审计方式：只读读码（未修改、未编译、未 checkout）。**下文中所有相对路径均以 `ksrc/` 为根**，行号取自该 HEAD 工作树快照。
> 结论等级：**CONFIRMED**（树内直接证据）/ **LIKELY**（间接或需实机佐证）/ **SPECULATION**（无树内证据）/ **NOT_FOUND**（树内不存在）。
> 一句话结论：**这是一棵「MTK 4.14.356 + Xiaomi begonia vendor 深度定制 + GKI vendor-hooks 回移植 + 手工 hook 式 KernelSU/SUSFS」的整机内核**；其 KSU/SUSFS 版本（KernelSU v0.9.5 / SUSFS v1.5.5）与公告所称（ReSukiSU 4.1.0 / SUSFS 2.2.0）**不一致**，见 §5.6。GKI 移植时，Android 侧（binder/PSI/EROFS/vendor hooks）可大量复用思路，驱动侧（m4u/iommu、mtkfb、consys、charger、lcm、imgsensor）几乎全部需要重写。

---

### 1 树元信息

| 项 | 值 | 证据 |
|---|---|---|
| 工作树 | `/home/Fog/susfs/ksrc` | — |
| HEAD | `0d2ec0ae973ec500b559e282fcafb544d295ba5d` | `git rev-parse HEAD` |
| 分支 / upstream | `susfs-work`（**无 upstream**） | `git status -sb` |
| 远程 | `origin https://github.com/WuXing90/begonia_kernel_dev` | `git remote -v` |
| 远程分支 | `origin/HEAD -> origin/Suzaku-bka`、`origin/Suzaku-bka`、`origin/KSU` | `git branch -r` |
| 本地分支 | `Suzaku-bka`、`susfs-work` | `git branch` |
| tag / describe | 0 个 tag；`0d2ec0ae973e` | `git tag`、`git describe` |
| 脏状态 | 31 modified + 17 untracked；`31 files changed, 789 insertions(+), 8 deletions(-)` | `git status --porcelain`、`git diff --stat` |
| 顶层 README / Releases | 仓库无 README（`raw/Suzaku-bka/README.md` → 404）；`releases.atom` 为空 feed | web_fetch |
| 构建产物 | 树内已有 `out/`、`out2/`（历史编译产物，本次审计**未**在树内编译） | `ls` |

近 5 提交（同为 2026-08-07）：

| commit | 作者 | 标题 |
|---|---|---|
| `0d2ec0ae973e` | Alistair Delva | arm64: configs: Enable XDP_SOCKETS |
| `5677e46955d6` | WuXing90 | kbuild: Update Version to V2（**仅改 `CONFIG_LOCALVERSION` V1→V2**，`arch/arm64/configs/begonia_user_defconfig:51`） |
| `c6c875804625` | WuXing90 | drivers: block: zram: Set LZ4 as default |
| `f1a87e9f1c2e` | WuXing90 | arch: arm64: defconfig: Enable some EROFS options |
| `7df5eeb41868` | WuXing90 | arch: arm64: defconfig: Enable CONFIG_ANDROID_VENDOR_HOOKS |

与 GKI/root 相关的历史提交（`git log -20`）：

| commit | 日期 | 标题（关键含义） |
|---|---|---|
| `6474ca9bd380` | 2026-07-26 | treewide : millet : adapt 4.14 |
| `bb0ec80ce647` | 2026-07-25 | binder_prio: update from bsp-klimt-v-oss |
| `4f6c11e794a0` | 2026-07-25 | xiaomi: backport binder_prio from sheng-u-oss |
| `6c33cd9a5b7e` | 2026-07-25 | drivers :millet : adapt to 4.14 |
| `fde10b91e5e0` / `590d8bbc5884` | — | sched: task_struct::usage → refcount_t（5.x 语义回移植） |
| `969975552914` | 2026-07-25 | drivers : support full millet also add vendor hook |
| `be0743dbb2b6` | 2026-07-25 | ANDROID: backport some GKI vendor hooks to prepare for millet |
| `1c445c5493ce` | 2026-07-25 | xiaomi: backport millet from xaga-s-oss |
| `0a484953737d` | 2025-07-05 | binder: Promote binder_[return|command]_strings out of CONFIG_ANDROID_BINDER_LOGS |
| `c8e7245a3268` / `f43cbbe271d6` / `434f052323de` | 2019–2024 | binder: 预留 kmem cache / 避免 kzalloc（5.x 分配器清理的回移植） |

**分支差异（重要）**：

- `origin/Suzaku-bka`（发布分支）与当前工作树 `susfs-work` 在 KSU/SUSFS 上完全不同：`git show origin/Suzaku-bka:arch/arm64/configs/begonia_user_defconfig` **不含任何 `CONFIG_KSU*`**；`git ls-tree origin/Suzaku-bka` 顶层**没有** `KernelSU/`、没有 `fs/susfs.c`、没有 `include/linux/susfs.h`。
- HEAD 中 `drivers/kernelsu` 是 **已提交的软链接 blob**（`120000 blob ... drivers/kernelsu`），内容 `../KernelSU/kernel`；但 `KernelSU/` 目录本身未被跟踪（untracked）。即：**HEAD 单独 checkout 会得到一个悬空软链接**，KernelSU 必须外部 clone。
- `origin/KSU`（`45f558055d55` 2026-01-13 "Add RKSU"）与 `Suzaku-bka` 差 1696 个文件，是另一条整体线。

---

### 2 版本与配置基线

#### 2.1 内核版本

| 项 | 值 | 证据 |
|---|---|---|
| VERSION / PATCHLEVEL / SUBLEVEL | `4` / `14` / `356` | `Makefile:2-4` |
| EXTRAVERSION | `-openela-rc1` | `Makefile:5` |
| NAME | `Petit Gorille` | `Makefile:6` |
| LOCALVERSION（用户态构建） | `"-Suzakukernel-V2"` | `arch/arm64/configs/begonia_user_defconfig:51`（`5677e469` 由 V1 改 V2） |
| LOCALVERSION（SUSFS 变体） | `"-Suzakukernel-V2-SUSFS"` | `arch/arm64/configs/susfs_stock_defconfig:51` |
| LOCALVERSION（stock） | `""`，且 `LOCALVERSION_AUTO=y` | `arch/arm64/configs/stock_defconfig:51,53` |
| LOCALVERSION_AUTO（用户态） | 未设（`:52` `# CONFIG_LOCALVERSION_AUTO is not set`） | 同上 |
| DEFAULT_HOSTNAME | `"wuxinG90"` | `begonia_user_defconfig:54` |
| KERNELRELEASE 生成 | `scripts/setlocalversion` | `Makefile:1252` |

预期 `uname -r` = **`4.14.356-openela-rc1-Suzakukernel-V2`**（`include/generated/` 不存在，未在树内构建验证）。

#### 2.2 defconfig 三份对照

| 文件 | 规模 | 头部基线 | 备注 |
|---|---|---|---|
| `arch/arm64/configs/begonia_user_defconfig` | 5296 行 / 142545 B | `# Linux/arm64 4.14.333` | 现役构建用；末尾有手工追加块（`:5277-5295`） |
| `arch/arm64/configs/stock_defconfig` | 5274 行 / 141857 B | `# Linux/arm64 4.14.186` | 上游 MTK/Xiaomi 原厂基线 |
| `arch/arm64/configs/susfs_stock_defconfig` | 5297 行 / 142671 B | 同 begonia_user | **未跟踪**新文件，stock+SUSFS 研究态 |

`diff -u stock_defconfig begonia_user_defconfig` → **+219 / −207 行**。关键差异（每行都可用 `grep -n` 在对应文件复核）：

| 类别 | stock → begonia_user 变化 | 位置 |
|---|---|---|
| 编译 | `CONFIG_CROSS_COMPILE="aarch64-linux-android-"` → `""` | `begonia_user_defconfig:49` |
| 编译 |  新增 `CONFIG_INLINE_OPTIMIZATION=y` | `:53` |
| Xiaomi 框架 | **删除** `CONFIG_MIHW=y`（stock 有） | 全文件搜索 |
| 调度/性能 | 新增 `CONFIG_IRQ_SBALANCE=y` + `IRQ_SBALANCE_POLL_MSEC=10000` + `IRQ_SBALANCE_THRESH=1024` + `SBALANCE_EXCLUDE_CPUS="5,7"` | begonia_user 专有 |
| IPC | 删除 `SYSVIPC`、`POSIX_MQUEUE` | — |
| 文件系统 | 新增 `EROFS_FS=y`(`:4452`)、`EROFS_FS_ZIP=y`、`EROFS_FS_PCPU_KTHREAD=y`、`EROFS_FS_PCPU_KTHREAD_HIPRI=y` | `:4452+` |
| 文件系统 | 新增 `F2FS_FS=y`(`:4495`)、`F2FS_STAT_FS/XATTR/POSIX_ACL/SECURITY/ENCRYPTION`；`F2FS_CHECK_FS`、`F2FS_FS_COMPRESSION` 未开(`:4503`) | `:4495-4503` |
| 存储调试 | 删除 `MTK_UFS_BLOCK_IO_LOG`、`MMC_BLOCK_IO_LOG`；`MTK_MMC_DEBUG` 改 n | — |
| Android | 新增 `ANDROID_VENDOR_HOOKS=y` | `begonia_user_defconfig:238`；susfs_stock 亦有(`:5297`)；**stock 无此符号** |
| 调试 | `DEBUG_INFO=y`(stock) → `# CONFIG_DEBUG_INFO is not set` | `:4683` |
| 符号 | 新增 `KALLSYMS_ALL=y` | `:5294` |

三份共有（= 平台基线，移植时必须整体理解）：`LOG_BUF_SHIFT=21`（2 MiB）、`PRINTK_SAFE_LOG_BUF_SHIFT=13`、**`# CONFIG_KPROBES is not set`**、`KALLSYMS=y`、`PSI=y`(`:113`)、`ANDROID_BINDER_IPC=y`(`:4431`)、`ANDROID_BINDERFS=y`(`:4432`)、`ANDROID_BINDER_DEVICES="binder,hwbinder,vndbinder"`(`:4433`)、`SECURITY_SELINUX=y`(`:4906`)、`DM_VERITY=y`+`FEC=y`(`:2000-2001`)、`ASHMEM=y`(`:3902`)、`ION=y`+`MTK_ION=y`、`CGROUP_FREEZER=y`、`EXT4_FS=y`、`OVERLAY_FS=y`、`MTK_FB=y`(`:1423`)、`MTK_M4U=y`(`:1673`)、`USB_MTU3=y`(`:3441`)、`MMC=y`/`MMC_BLOCK=y`/`MMC_CRYPTO=y`/`MMC_MTK_PRO=y`(`:3578`)、`SCSI_UFSHCD=y`(`:1963`)+`UFSHCD_PLATFORM=y`+`MTK_UFS_SUPPORT=y`(`:1966`)、`ARM_GIC=y`+`ARM_GIC_V3=y`、`CMA=y`+`CMA_AREAS=7`、`ZONE_DMA=y`、`MTK_GPU_SUPPORT=y`(`:1869`)+`MTK_GPU_VERSION="mali bifrost r25p0"`(`:1870`)、`MEDIATEK_SOLUTION=y`、`MICROTRUST_TEE_VERSION="300"`、`MTK_GAUGE_VERSION=30`、`MTK_LCM=y`、`CUSTOM_KERNEL_LCM="tianma_fhd_nt36672a_dsi_vdo csot_fhd_nt36672a_dsi_vdo ebbg_fhd_ft8719_dsi_vdo"`、`MTK_LCM_PHYSICAL_ROTATION="0"`、`MACH_MT6785=y`(`:388`)。

`diff -u begonia_user_defconfig susfs_stock_defconfig`：**删除全部 `EROFS_FS*`、全部 `F2FS_FS*`**，恢复 `MTK_UFS_BLOCK_IO_LOG`/`MMC_BLOCK_IO_LOG`/`MTK_MMC_DEBUG=y`，新增 `SDFAT_VIRTUAL_XATTR_SELINUX_LABEL`，`LOCALVERSION` 追加 `-SUSFS`。→ `susfs_stock` 的定位是「原厂 fs 栈 + SUSFS」，不带 EROFS/F2FS 收益。

#### 2.3 KSU / SUSFS 配置块（未提交的手工块）

`begonia_user_defconfig:5277-5295`，逐行如下（`# dbg7: mount hooks off` 明示这是**调试态**）：

```
5277 # KernelSU + SUSFS (added for hiding)
5278 CONFIG_KSU=y
5279 CONFIG_KSU_DEBUG=y
5280 CONFIG_KSU_SUSFS=y
5281 # CONFIG_KSU_SUSFS_HAS_MAGIC_MOUNT is not set
5282 CONFIG_KSU_SUSFS_SUS_PATH=y
5283 # CONFIG_KSU_SUSFS_SUS_MOUNT is not set  # dbg7: mount hooks off
5284 # CONFIG_KSU_SUSFS_AUTO_ADD_SUS_BIND_MOUNT is not set  # dbg7: ...
5285 # CONFIG_KSU_SUSFS_AUTO_ADD_TRY_UMOUNT_FOR_BIND_MOUNT is not set  # dbg7: ...
5286 CONFIG_KSU_SUSFS_SUS_KSTAT=y
5287 # CONFIG_KSU_SUSFS_SUS_OVERLAYFS is not set  # dbg7: ...
5288 # CONFIG_KSU_SUSFS_TRY_UMOUNT is not set  # dbg7: ...
5289 CONFIG_KSU_SUSFS_SPOOF_UNAME=y
5290 # CONFIG_KSU_SUSFS_ENABLE_LOG is not set
5291 CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS=y
5292 CONFIG_KSU_SUSFS_SPOOF_CMDLINE_OR_BOOTCONFIG=y
5293 CONFIG_KSU_SUSFS_OPEN_REDIRECT=y
5294 CONFIG_KALLSYMS_ALL=y
```

---

### 3 设备树与硬件节点清单

#### 3.1 结构与构建关系（关键）

- `arch/arm64/boot/dts/mediatek/begonia.dts` 仅 **20 行**：`:15 #include "mediatek/begonia-mt6785.dtsi"`、`:18 model = "BEGONIA"`、`:19 compatible = "mediatek,MT6785"`。
- `xiaomi-mt6785-common.dtsi:14-15` 声明 `/dts-v1/;` + **`/plugin/;`** → 这是 **DTBO overlay**，不是完整 dts。
- 构建关系由 defconfig 直接指定（见 §4.4）：基 DTB = `mediatek/mt6785`（`CONFIG_BUILD_ARM64_APPENDED_DTB_IMAGE_NAMES`），板级 overlay = `mediatek/begonia`（`CONFIG_BUILD_ARM64_DTB_OVERLAY_IMAGE_NAMES`），最终产出 `Image.gz-dtb` + `begonia.dtbo`。
- 因此 `mt6785.dts`（5654 行）是 SoC 基座，`begonia-mt6785.dtsi`（218 行）+ `xiaomi-mt6785-common.dtsi`（548 行）+ `cust_*` 是机型 overlay。

#### 3.2 文件清单（begonia 相关）

| 文件 | 行数 | 内容 |
|---|---|---|
| `arch/arm64/boot/dts/mediatek/begonia.dts` | 20 | 机型入口（include + model + compatible） |
| `arch/arm64/boot/dts/mediatek/begoniain.dts` | 20 | 印度版变体（同结构） |
| `arch/arm64/boot/dts/mediatek/begonia-mt6785.dtsi` | 218 | 机型 overlay：指纹/触摸/NFC/充电/PHY 调参 |
| `arch/arm64/boot/dts/mediatek/mt6785.dts` | 5654 | SoC 基座 dts（全节点） |
| `arch/arm64/boot/dts/mediatek/xiaomi-mt6785-common.dtsi` | 548 | 小米公共 overlay：chosen/pmic/typec/pinctrl/redriver/consys/irtx |
| `arch/arm64/boot/dts/mediatek/cust_mt6785_camera.dtsi` | 549 | 相机（imgsensor/cci/eeprom） |
| `arch/arm64/boot/dts/mediatek/cust_mt6785_msdc.dtsi` | 199 | eMMC/SD 参数（`:15 &msdc0`、`:45 &msdc1`、`:83`/`:145` 二次覆盖） |
| `arch/arm64/boot/dts/mediatek/cust_mt6785_touch_1080x2160.dtsi` | 127 | 触摸分辨率/坐标 |
| `arch/arm64/boot/dts/mediatek/novatek-nt36xxx-spi.dtsi` | — | Novatek SPI 触摸（`:55 "novatek,NVT-ts-spi"`、`:95 "novatek-mp-criteria-nvtpid"`） |
| `arch/arm64/boot/dts/mediatek/bat_setting/mt6785_battery_prop.dtsi` 等 | 80/78/1588 | 电池曲线与表 |
| 目录合计 | 105 个 dts/dtsi | `ls arch/arm64/boot/dts/mediatek/*.dts*｜wc -l` |

#### 3.3 关键硬件节点与 compatible（全部带行号，均在 `mt6785.dts` 或注明文件）

| 硬件块 | 节点/行号 | compatible | 说明 |
|---|---|---|---|
| 中断控制器 | `gic` `:403` | **`arm,gic-v3`**(`:404`) | **GICv3**，非 gic-400 |
| 二级中断 | `sysirq` `:417` | `mediatek,mt6785-sysirq` | — |
| PMIC wrapper | `pwrap` `:618` | `mediatek,mt6785-pwrap` | 驱动 `drivers/soc/mediatek/mtk-pmic-wrap.c:3934`（`:3778 pwrap_mt6785`、`:1098 mt6785_regs`） |
| 主 PMIC | `main_pmic` `:626` | `mediatek,mt6359-pmic`(`:627`) | mt6359，`mt6785.dts:5647` include `mt6359.dtsi` |
| 子 PMIC | `mt6785.dts:5650-5651` include | `mt6360.dtsi` + `mt6360_pd.dtsi` | `subpmic_pmu_eint`(`:5360`) |
| PMIC 时钟 buffer | `:5369` | `mediatek,pmic_clock_buffer` | — |
| 充电 | `charger` `:5230` | `mediatek,charger`(`:5231`) | 驱动 `drivers/power/supply/mediatek/charger_begonia/mtk_charger.c:3899` |
| 充电类型检测 | `mt_charger` `:5202` | `mediatek,mt-charger` | `charger_begonia/mtk_chg_type_det.c:861` |
| LK 充电 | `lk_charger` `:5206` | `mediatek,lk_charger` | — |
| PD | `tcpc_pd` `:5400`、`pd_adapter` `:5351`、`rt9465_slave_chr` `:5356` | — | 副充/PD 适配器 |
| 副充（小米） | `begonia-mt6785.dtsi:114-136`（i2c8 `@0x1d`） | **`qcom,smb1351-charger`** | 跨厂器件，移植需 `CONFIG_CHARGER_SMB1351` 类驱动 |
| I/OMMU | `iommu0` `:848`、`iommu1` `:859` | `mediatek,iommu_v0`(`:850`) | **私有 m4u**，见 §4.8 |
| 安全 IOMMU | `iommu0_sec` `:867` | `mediatek,sec_m4u0`(`:869`) | — |
| pseudo m4u | `:879-1052` | `mediatek,mt-pseudo_m4u` | larb0/1/2/3/5/6 + CCU/APU/DISP |
| eMMC | `msdc0` `:2901` | `mediatek,msdc`(`:2902`) | `cust_mt6785_msdc.dtsi:15-40`：`host_function=MSDC_EMMC`、`bootable`、`non-removable`、`mmc-hs400-1_8v`、`status="okay"` |
| SD | `msdc1` `:2907` | `mediatek,msdc` | `cust_mt6785_msdc.dtsi:45+` |
| UFS | `ufshci` `:2923` | `mediatek,ufshci`(`:2924`) | **无 `status` 属性**；驱动 `drivers/scsi/ufs/ufs-mtk.c:2746-2747` 匹配后在 `:2683 ufs_mtk_probe` 内判断 `boot_type != BOOTDEV_UFS → -ENODEV` |
| UFS PHY | `:2993` | `mediatek,ufs_mphy` | — |
| 显示（vendor） | `mtkfb` `:4419` | `mediatek,mtkfb`(`:4420`) | fbdev 主路径 |
| DSI/ovl | `disp_ovl0..wdma0` `:4517-4548`、`disp_color0` `:4553`、`mm_mutex` `:4602`、`dsi_te` `:4512` | — | vendor display 的 ddp 组件 |
| GPU | `mali@13040000` `:3019` | `mediatek,mali`,`arm,mali-midgard`,`arm,mali-bifrost`(`:3021`) | + `gpufreq`(`:3037`) + `mali_tb`(`:3063`) |
| 触摸 | `ts_focal` `:5394`、`ts_novatek` `:5391`、`touch` `:5387` | 见 §4.11 | — |
| 音频 | `afe` `:2676`、`mt6359_snd` `:2838`、`sound` `:2843`、`snd_audio_dsp` `:2857`、`audio_sram` `:2877`、`tfa98xx@34` `:5428` | `mediatek,mt6785-sound`(`:2677`)、`mediatek,mt6359-sound`(`:2839`)、`mediatek,mt6785-mt6359-sound`(`:2844`) | speaker=`tfa98xx`(`:2851-2852`) |
| 连接 | `consys` `:2518` | `mediatek,mt6785-consys`(`:2519`) | + `btif@1100c000` `:2497`（`mediatek,btif`）+ `wifi@18000000` `:3794`（`mediatek,wifi`） |
| Modem | `md_ccif0-4` `:1329-1373`、`md_config@80000000` `:4236` 及 30+ `md_*` 节点至 `:4642` | — | 无 `ccci` 命名，走 `md_*` + `drivers/misc/mediatek/{eccci,ccmni,ccci_util}` |
| 相机 | `camsys@1a000000` `:3966`、`imgsys` `:3616`、`smi_larb6/7` `:3987/3996` | `mediatek,camsys` 等 | + `cust_mt6785_camera.dtsi` |
| USB | `usb3@11200000` `:2594`、`mtu3_0` `:2608`、`xhci0` `:2627`、`extcon_usb` `:2639`、`usb0phy` `:2652` | `mediatek,usb3`、`mediatek,mt6785-mtu3`(`:2609`)、`mediatek,mt67xx-xhci` | — |
| NFC | `xiaomi-mt6785-common.dtsi:127-150`（i2c3 `@0x28`） | `qcom,nq-nci` | 又是跨厂器件 |
| 指纹 | `begonia-mt6785.dtsi:9-32`（spi0） | `goodix,goodix-fp` | — |
| 加速度/传感器 | 用户态（`sensors-1.0` 走 `/dev`，见 §4.16） | — | — |
| irtx | `xiaomi-mt6785-common.dtsi:517-543` | `mediatek,irtx-pwm` | GPIO26 / PWM_0 |
| 振动 | `xiaomi-mt6785-common.dtsi:183-237` &odm | `mediatek,vibrator` | — |
| USB-C | `xiaomi-mt6785-common.dtsi:183-237` | `mediatek,usb_c_pinctrl` | mt6360_typec：`intr_gpio=7`、`pcb_gpio=5`(`:329-340`) |

---

### 4 逐子系统审计

> 表格列：子系统 → 4.14 实现（文件:行号/符号） → 关键 config → 移植备注（GKI 5.15 视角）。

#### 4.1 内核版本

| 项 | 内容 |
|---|---|
| 实现 | `Makefile:2-6`；`scripts/setlocalversion`（`Makefile:1252`）；defconfig `:51` |
| config | `CONFIG_LOCALVERSION`、`CONFIG_LOCALVERSION_AUTO` |
| 备注 | 4.14.356-openela-rc1 是 **OpenELA LTS 分支**（社区维护版），不是 AOSP android-4.14 主线；GKI 侧不存在对应物，版本号体系需整体替换到 5.15. **CONFIRMED** |

#### 4.2 defconfig

见 §2.2、§2.3。要点：三份 defconfig 同源，差异集中在 fs（EROFS/F2FS）、调试（DEBUG_INFO 关）、签名（KALLSYMS_ALL）、调度（IRQ_SBALANCE）与 **KSU/SUSFS 手工块**（`:5277-5295`）。

#### 4.3 设备树

见 §3。要点：**SoC dts + 机型 DTBO 两段式**，`begonia` 只是 overlay（517 行 overlay 之上是 5654 行 SoC 基座）；跨厂器件（`qcom,smb1351-charger`、`qcom,nq-nci`）说明这棵树的 dts 是小米内部多平台拼装件。

#### 4.4 启动与镜像构建

| 项 | 证据 | 结论 |
|---|---|---|
| build.config 族 | 顶层 16 个：`build.config.aarch64`、`build.config.common`、`build.config.mtk.aarch64`、`build.config.mtk.aarch64.gcc/kasan/ubsan`、`build.config.mtk.arm`、`build.config.{x86_64,cuttlefish.*,goldfish.*}` | 采用 **Android build.config（bazel/kleaf 前身）+ MTK 变体** |
| 交叉编译 | `build.config.aarch64`：`CROSS_COMPILE=aarch64-linux-androidkernel-`、`CLANG_TRIPLE=aarch64-linux-gnu-` | — |
| 工具链基线 | `build.config.common`：`BRANCH=android-4.14`、`CC=clang`、`LD=ld.lld`、`CLANG_PREBUILT_BIN=prebuilts-master/clang/host/linux-x86/clang-r383902/bin`、`STOP_SHIP_TRACEPRINTK=1` | clang-r383902（Android 11 代） |
| 产物列表 | `build.config.aarch64` `FILES="arch/arm64/boot/Image arch/arm64/boot/Image.gz vmlinux System.map"` | 只出 Image/Image.gz，DTB 由 make 规则追加 |
| 压缩方式 | `CONFIG_BUILD_ARM64_APPENDED_KERNEL_IMAGE_NAME="Image.gz-dtb"`（`begonia_user_defconfig:585`） | **gzip** |
| DTB 追加 | `arch/arm64/Makefile:199` `Image.gz-dtb: vmlinux scripts dtbs Image.gz`；`arch/arm64/boot/Makefile:52` | 基 DTB 追加到 Image.gz 尾部 |
| 基 DTB / overlay | `:582 CONFIG_BUILD_ARM64_APPENDED_DTB_IMAGE=y`、`:586 ..._IMAGE_NAMES="mediatek/mt6785"`、`:581 CONFIG_BUILD_ARM64_DTB_OVERLAY_IMAGE=y`、`:587 ..._OVERLAY_IMAGE_NAMES="mediatek/begonia"` | **mt6785.dtb 打底 + begonia.dtbo overlay**（`arch/arm64/boot/dts/mediatek/Makefile` 的 `dtb-y += $(addsuffix .dtb, ...CONFIG_..._NAMES)` 分支） |
| cmdline | `:576 CONFIG_CMDLINE="root=/dev/ram vmalloc=496M slub_max_order=0 slub_debug=0 "`；`:577 CONFIG_CMDLINE_FROM_BOOTLOADER=y`（`EXTEND`/`FORCE` 均 n）；dts `mt6785.dts:38` `bootargs = "console=tty0 console=ttyS0,921600n1 root=/dev/ram \` | 运行时 cmdline 由 bootloader 决定，内核内建串口控制台 |
| 备注 | 无 `Image.lz4`/`Image.lzma` 路径；DTBO 依赖 bootloader 加载 `/dtbo` 分区 —— GKI 5.15 侧要用自己的 boot/dtbo 方案（AOSP 的 `mkbootimg` + `DTBO`），不能照搬 | **CONFIRMED** |

#### 4.5 电源 / PMIC / 充电

| 项 | 内容 |
|---|---|
| 实现 | `drivers/soc/mediatek/mtk-pmic-wrap.c`（`:1098 mt6785_regs`、`:3778 pwrap_mt6785`、`:3934 {"mediatek,mt6785-pwrap"}`）；`drivers/misc/mediatek/pmic/*`、`drivers/misc/mediatek/pmic_wrap/*`、`drivers/misc/mediatek/subpmic/*`、`drivers/misc/mediatek/typec/*`；充电主驱动 `drivers/power/supply/mediatek/charger_begonia/mtk_charger.c:3899 {"mediatek,charger"}`、`.../charger_begonia/mtk_chg_type_det.c:861 {"mediatek,mt-charger"}` |
| config | **`CONFIG_MTK_CHARGER=y`**(`:2625`) + **`CONFIG_MTK_CHARGER_BEGONIA=y`**(`:2619`)、`MEDIATEK_SOLUTION=y`、`MTK_GAUGE_VERSION=30`、`MTK_USB_TYPEC=y`(`:1801`)、`MTK_TYPEC_WATER_DETECT=y`(`:1806`)、`MTK_TYPEC_WATER_DETECT_BY_PCB=y`(`:1807`) |
| 驱动选择机制 | `drivers/power/supply/mediatek/Makefile`：`:39-47` 按 `CONFIG_MTK_CHARGER_{BOMB,CEZANNE,CANNON,BEGONIA}` 选目录，`charger_begonia/` 是 **机型专属分支**（`:45`） |
| 备注 | 三套并存的电源栈：main PMIC（mt6359）+ sub PMIC（mt6360）+ 副充（smb1351）+ PD（tcpc_pd/rt9465）。`CONFIG_MTK_CHARGER_BEGONIA` 这种**按机型烘焙目录**的做法在 mainline/GKI 无对应物，必须换成 `power_supply` 标准框架 + 通用 charger 驱动。移植难度：**高**。**CONFIRMED** |

#### 4.6 clk / reset / pinctrl

| 项 | 内容 |
|---|---|
| clk | `drivers/clk/mediatek/{clk-mt6785.c, clk-mt6785-pg.c, clkchk-mt6785.c, clkdbg-mt6785.c, mt6785_clkmgr.c, mt6785_clkmgr.h, clk-mtk-v1.c}`；`Kconfig:97-105 config COMMON_CLK_MT6785`（`default y if MACH_MT6785`，`select COMMON_CLK_MEDIATEK`）；`Makefile:14` |
| reset/scpsys | `drivers/soc/mediatek/{mtk-scpsys.c, mtk-scpsys-ext.c, mtk-cmdq-helper.c, mtk-infracfg.c, mtk-lpm.c, mtk-mbox.c, mtk_tinysys_ipi.c}` |
| pinctrl | `drivers/pinctrl/mediatek/{pinctrl-mt6785.c, pinctrl-mtk-mt6785.h, mtk-eint.c, pinctrl-moore.c, pinctrl-mtk-common-v2.c}`；`Kconfig:163-168 config PINCTRL_MT6785`（`depends on MACH_MT6785`，`select PINCTRL_MTK_PARIS`） |
| 头文件 | `include/dt-bindings/clock/mt6785-clk.h`、`include/dt-bindings/pinctrl/mt6785-pinfunc.h` |
| 备注 | `clk-mtk-v1.c` + `mt6785_clkmgr.c` 是 **MTK 私有 clk 管理层**（非 CCF 顶层）；5.15 mainline 已有 `clk-mt6785*.c`（drivers/clk/mediatek/），可参考上游重写，但 begonia 的 DVFS 依赖 vendor `mtk-clk-dvfs`，属于深定制。**pinctrl-mt6785.c 上游已有**（5.15 存在同名驱动），可直接对齐。**CONFIRMED** |

#### 4.7 中断控制器

| 项 | 内容 |
|---|---|
| dts | `mt6785.dts:403-404` → **`compatible = "arm,gic-v3"`** |
| 驱动 | `drivers/irqchip/irq-gic-v3.c:1317` `IRQCHIP_DECLARE(gic_v3, "arm,gic-v3", gicv3_of_init)`；对照 `drivers/irqchip/irq-gic.c:1412` `IRQCHIP_DECLARE(gic_400, "arm,gic-400", ...)` |
| config | `CONFIG_ARM_GIC=y`、`ARM_GIC_MAX_NR=1`、`ARM_GIC_V3=y`；无 `ARM_GIC_V3_ITS`（defconfig 未设，`drivers/irqchip/Makefile:32` 条件不满足） |
| 备注 | **GICv3 无 ITS**（MT6785 无 PCIe/MSI 需求）。5.15 完全支持，直接沿用 `irq-gic-v3.c`。**CONFIRMED（不是 gic-400）** |

#### 4.8 内存 / DMA / IOMMU

| 项 | 内容 |
|---|---|
| dts | `iommu0 m4u@10220000:848`（`mediatek,iommu_v0`）、`iommu1 m4u@1024f000:859`、`iommu0_sec:867`（`mediatek,sec_m4u0`）、`ion iommu:874`、`pseudo_m4u:879-881`、pseudo larb 表 `:884-1052`、bank `:1065-1114` |
| 驱动（标准框架） | `drivers/iommu/mtk_iommu_v2.c:4712` `{.compatible="mediatek,iommu_v0", .data=&mt6xxx_v0_data}`、`:4778 IOMMU_OF_DECLARE` —— **树内存在但未启用**：`# CONFIG_MTK_IOMMU_V2 is not set`（`begonia_user_defconfig:4006`） |
| 驱动（实际启用） | **`CONFIG_MTK_M4U=y`**(`:1673`) + `drivers/misc/mediatek/pseudo_m4u/pseudo_m4u_v2.c:76/81`（`mediatek,mt-pseudo_m4u` / `-port`） |
| config | `IOMMU_SUPPORT=y`、`IOMMU_DMA=y`、`IOMMU_IO_PGTABLE_LPAE` 未设、`IOMMU_IO_PGTABLE_ARMV7S` 未设、`CMA=y`、`CMA_AREAS=7`、`ZONE_DMA=y` |
| 备注 | **没有 arm-smmu**，也没有走 `iommu` 标准框架：整机显示/相机/编解码全挂在 MTK 私有 `m4u` + larb 上，用 `mtk_iommu` 的 v0 数据表。5.15 侧 `drivers/iommu/mtk_iommu.c`（mtk-iommu v2）已支持 `mediatek,iommu_v0`，**移植路径存在但仍需重做 larb 绑定与 port 描述符表**。移植难度：**高**。**CONFIRMED** |

#### 4.9 存储

| 项 | 内容 |
|---|---|
| dts | `msdc0:2901`（eMMC，`host_function=MSDC_EMMC`、`bootable`、`non-removable`、`hs400`，见 `cust_mt6785_msdc.dtsi:15-40`）、`msdc1:2907`（SD）、`ufshci:2923`、`ufs_mphy:2993` |
| 驱动 | `drivers/mmc/host/{mtk-sd.c, mtk-sdio.c, mtk-legacy-sdio.c}`（`mtk-sdio.c:2194`、`mtk-legacy-sdio.c:4134` `.name="mtk-sdio"`）；`drivers/scsi/ufs/{ufs-mtk.c, ufs-mtk-block.c, ufs-mtk-dbg.c, mediatek/}` |
| config | `MMC=y`、`MMC_BLOCK=y`、`MMC_BLOCK_MINORS=32`(`:3564`)、`MMC_CRYPTO=y`、**`MMC_MTK_PRO=y`**(`:3578`)（`CONFIG_MMC_MTK` 未设）、`SCSI_UFSHCD=y`(`:1963`)、`UFSHCD_PLATFORM=y`、`MTK_UFS_SUPPORT=y`(`:1966`)、`EXT4_FS=y`、`F2FS_FS=y`(`:4495`) |
| eMMC vs UFS | **eMMC 是真实存储**：`ufs-mtk.c:2683(ufs_mtk_probe) 内的 get_boot_type 检查` 在 `get_boot_type() != BOOTDEV_UFS` 时直接 `return -ENODEV`（注释「Add get_boot_type check and return ENODEV if not ufs boot」），UFS 节点只是 SoC 基座残留 |
| 备注 | 5.15 有 `drivers/mmc/host/mtk-sd.c`（上游版），但 begonia 用的是 **`mtk-sd.c` 私有分支 + `MMC_MTK_PRO`**，不能直接替换；F2FS/EXT4/ext4-crypt 均标准。移植难度：**中**。**CONFIRMED** |

#### 4.10 显示

| 项 | 内容 |
|---|---|
| **实际生效** | **fbdev（vendor）**：`# CONFIG_DRM is not set`（**`begonia_user_defconfig:2974`**）、`CONFIG_MTK_FB=y`(`:1423`)、`CONFIG_FB=y`(`:2987`) |
| DRM 侧（存在但**不编译**） | `drivers/gpu/drm/mediatek/`：`mtk_drm_drv.c`（`:2854 mtk_drm_probe`、`:3157 platform_driver`、`:3164 of_match_table`）、`mtk_disp_{color,ccorr,gamma,aal,dither,ovl,rdma,rsz,wdma,dsc,merge,pmqos,postmask,recovery}.c`、`dsi_panel_mi_count.c`；`Kconfig:1 config DRM_MEDIATEK`（`depends on DRM`）→ DRM 关则整包不编译 |
| vendor fbdev | `drivers/misc/mediatek/video/mt6785/{videox,dispsys}`；`videox/` 内 `disp_lcm.c`、`disp_drv*.c`、`disp_partial.c`、`disp_assert_layer.c`、`disp_recovery.c`、`disp_pm_qos.c`、`disp_cust.c`、`disp_dts_gpio.c` 等；`drivers/misc/mediatek/ext_disp`、`drivers/misc/mediatek/hdmi` |
| panel | `drivers/misc/mediatek/lcm/` 共 **82** 个条目；`CONFIG_CUSTOM_KERNEL_LCM="tianma_fhd_nt36672a_dsi_vdo csot_fhd_nt36672a_dsi_vdo ebbg_fhd_ft8719_dsi_vdo"`(`:1421`)；实际绑定 `nt35695_fhd_dsi_cmd_truly_rt5081`（`drivers/misc/mediatek/lcm/nt35695_fhd_dsi_cmd_truly_rt5081/nt35695_fhd_dsi_cmd_truly_rt5081.c:1665 .name="nt35695_fhd_dsi_cmd_truly_rt5081_drv"`，与 `xiaomi-mt6785-common.dtsi:34-35` 的 `lcmname` 一致） |
| 背光 | `# CONFIG_LEDS_MTK_DISP is not set`(`:1734`)；vendor leds 在 `drivers/misc/mediatek/leds/{leds-mtk-disp.c, leds-mtk-pwm.c, mtk_leds_drv.c}`；dts `&odm` `led6 lcd-backlight led_mode=5 pwm_config=<0 6 0 0 0>`（`xiaomi-mt6785-common.dtsi:183-237`） |
| DSI | vendor DDP 走 `disp_drv`；DRM 侧 DSI 在 `drivers/gpu/drm/mediatek/mtk_dsi.c` 一类（未编译） |
| 备注 | **DRM 关、fbdev 开**是这棵树与其他 MTK 4.14 的关键区别：`mtk_drm` 只作为源码存在（含小米加的 `dsi_panel_mi_count.c`）。GKI 5.15 只有 DRM 路线，**mtkfb → mtk_drm 是必做重构**，且 panel 要从 `lcm/*.c` 的 vendor 表改写成 `drm_panel` + `panel-simple`/自建 panel 驱动。移植难度：**最高（与 IOMMU 并列）**。**CONFIRMED** |

#### 4.11 触摸

| 项 | 内容 |
|---|---|
| 驱动目录 | `drivers/input/touchscreen/` 共 118 项：`GT9110/`、`GT9886/`、`GT9896/`、`GT9896S/`、`NT36672A/`、`NT36672C/`、`goodix.c`、`mediatek/`、`xiaomi/`、`xiaomi-spi-tp/` |
| 使能项 | `CONFIG_TOUCHSCREEN_XIAOMI_TOUCHFEATURE=y`(`:2208`)、`CONFIG_TOUCHSCREEN_NT36xxx_HOSTDL_SPI=y`(`:2209`)、`CONFIG_TOUCHSCREEN_NVT_DEBUG_FS=y`(`:2210`)、**`CONFIG_TOUCHSCREEN_FTS=y`**(`:2211`) + `TOUCHSCREEN_FTS_DIRECTORY="focaltech_touch"`(`:2212`)、`TOUCHSCREEN_PROPERTIES=y`(`:2213`) |
| 未使能 | `# CONFIG_TOUCHSCREEN_GOODIX is not set`(`:2231`)、`TOUCHSCREEN_MTK*` 全系列未设(`:2191-2205`)、`CONFIG_TOUCHSCREEN_FOD is not set`(`:2207`) |
| dts | `begonia-mt6785.dtsi:60-69` spi5 `"xiaomi,spi-for-tp"`；`:71-79 &ts_focal`（**`focaltech,fts`**，1080×2340，reset GPIO2/irq GPIO1）；`:104-108 &xiaomi_touch`；`novatek-nt36xxx-spi.dtsi:55 "novatek,NVT-ts-spi"`；`cust_mt6785_touch_1080x2160.dtsi` |
| 结论 | 平台双 IC 支持（Novatek NT36672A + Focaltech FT8719），**begonia 实际用 Focaltech（`ts_focal` 节点带完整 GPIO 配置），Novatek 为同平台另一 SKU** |
| 备注 | `xiaomi-spi-tp/` 是小米把 SPI 触摸做成「通用 SPI 传输层 + 芯片驱动」的框架，值得参考；5.15 需改成标准 `input` + `spi` + `regulator` 模型。移植难度：**中**。**CONFIRMED** |

#### 4.12 GPU

| 项 | 内容 |
|---|---|
| 驱动形态 | **内核内 Mali kbase（ARM Bifrost DDK 源码）**：`drivers/misc/mediatek/gpu/gpu_mali/mali_bifrost/mali-r25p0/{drivers/base,drivers/gpu}`；同目录另有 r14p0…r24p0 各代 |
| config | `CONFIG_MTK_GPU_SUPPORT=y`(`:1869`)、**`CONFIG_MTK_GPU_VERSION="mali bifrost r25p0"`**(`:1870`)；`drivers/misc/mediatek/gpu/Makefile` 用 `MTK_GPU_VERSION` 字符串选择 rXXp0 子目录 |
| dts | `mali@13040000:3019`（`mediatek,mali`/`arm,mali-midgard`/`arm,mali-bifrost`）+ `gpufreq:3037` + `mali_tb:3063` |
| 备注 | 不是「用户态 blob + 内核只留 dma-buf/ion」——**DDK 内核态 kbase 直接编进内核**（`mali_bifrost/<rd>p0`），用户态是 `libGLES_mali.so`。GKI 5.15 的 Mali 只能用 **LKM/模块化 kbase**（或换成 Panfrost/PanVK，G76 有 panfrost 支持但功能/性能不具备产品级）。移植难度：**高**。**CONFIRMED** |

#### 4.13 无线连接（WiFi/BT/GPS/NFC/Modem）

| 项 | 内容 |
|---|---|
| 目录 | `drivers/misc/mediatek/connectivity/{wlan,bt,gps,fmradio,common}`；`wlan/core/gen4m/chips/{mt7663/mt7663.c, mt7668/mt7668.c, ...}`；`bt/mt66xx`；`common/{wmt_build_in_adapter.c, common_detect, debug_utility}` |
| **实际芯片** | **`CONFIG_MTK_COMBO_CHIP_CONSYS_6785=y`**(`:1551`)、`CONFIG_MTK_COMBO_CHIP="CONSYS_6785"`(`:1557`)、`CONFIG_MTK_COMBO_BT=y`(`:1560`)、`CONFIG_MTK_COMBO_GPS=y`(`:1562`)；`mt7663/mt7668` **全部未选**(`:1535-1536`) → **不是外挂 combo，是 SoC 内置 CONSYS（CONNAC）** |
| BT 通路 | **SoC 内置 BTIF**：`drivers/misc/mediatek/btif/common/mtk_btif.c:222`（`mediatek,btif`）；dts `btif@1100c000:2497` + `consys:2518` → **不是 UART 外挂 BT** |
| WiFi 通路 | dts `wifi@18000000:3794`（`mediatek,wifi`，`memory-region=<&wifi_mem>`）；`CONFIG_CFG80211=y`(`:1101`) |
| NFC | dts `xiaomi-mt6785-common.dtsi:127-150` i2c3 `@0x28` = **`qcom,nq-nci`**；`CONFIG_NFC=y`(`:1117`)、`NFC_NCI` 未设、`NFC_PN553_DEVICES=y`(`:1125`)、`MTK_NFC_CLKBUF_ENABLE=y`(`:1381`) |
| Modem | 无 `ccci` 节点，走 `md_*` 节点族（`md_ccif0-4:1329-1373`、`md_config@80000000:4236` 等 30+ 至 `:4642`）+ `drivers/misc/mediatek/{ccci_util,eccci,ccmni,conn_md,mddp,mdp}`；`radio_md_cfg:730`、`modem_temp_share@10018000:798` |
| 备注 | CONSYS/WMT 是 MTK 独有的「WiFi+BT+GPS+FM 一体」私有栈，5.15 无对应物，最接近的是 Mainline `mt76`（仅支持外挂 MT7663/MT7915，**不支持 SoC 内置 CONSYS**）。→ GKI 化后 **WiFi/BT 是最大功能缺口之一**。移植难度：**极高/可能不可行**。**CONFIRMED** |

#### 4.14 USB 与充电接口

| 项 | 内容 |
|---|---|
| dts | `usb3@11200000:2594`、`mtu3_0:2608`（`mediatek,mt6785-mtu3`、`phys=<&usb0phy 0>`、`extcon=<&extcon_usb>`）、`xhci0:2627`（`mediatek,mt67xx-xhci`）、`extcon_usb:2639`、`usb_boost_manager:2643`、`usb0phy@11E40000:2652`、`usb3_phy:2660`；`begonia-mt6785.dtsi:211-218` PHY 调参（`u2_vrt_ref=4,u2_term_ref=4,u2_enhance=1`） |
| 驱动 | `drivers/usb/mtu3/*`（MTK 私有 gadget/host 双模）、`drivers/usb/host/xhci-mtk*`、`drivers/misc/mediatek/typec/*`、`drivers/misc/mediatek/usb_boost*` |
| config | **`CONFIG_USB_MTU3=y`**(`:3441`)、`USB_MTU3_DUAL_ROLE=y`(`:3444`)、`USB_MTU3_PLAT_PHONE=y`(`:3445`)、`USB_XHCI_HCD=y`(`:3388`)、**`USB_XHCI_MTK=y`**(`:3390`)、`MTK_USB_TYPEC=y`(`:1801`)、`MTK_USB_TYPEC_U3_MUX=y`(`:1803`)、`USB_PD_VBUS_STABLE_TOUT=125`(`:1813`) |
| Type-C / PD | mt6360_typec（`xiaomi-mt6785-common.dtsi:329-340`：`intr_gpio=7`、`pcb_gpio=5`）+ `tcpc_pd:5400` + `mt6360_pd.dtsi`（`:5651` include） |
| 备注 | `mtu3` 不在 mainline（只有 `dwc3`）；5.15 GKI 的 USB 是 `dwc3` + `phy-mtk-*`（MTK 已在 5.15 上游提供 `drivers/phy/mediatek/phy-mtk-tphy.c`、`phy-mtk-mipi-dsi` 等），但 **MT6785 的 u3phy 寄存器表未上游化**，需自写 PHY 驱动。移植难度：**高**。**CONFIRMED** |

#### 4.15 音频

| 项 | 内容 |
|---|---|
| dts | `audio@11210000:2670`、`afe mt6785-afe-pcm@11210000:2676`（`mediatek,mt6785-sound`）、`mt6359_snd:2838`（`mediatek,mt6359-sound`）、`sound:2843`（`mediatek,mt6785-mt6359-sound`、`audio-codec=<&mt6359_snd>`、`platform=<&afe>`、speaker `sound-dai=<&tfa98xx>`）、`snd_audio_dsp:2857`、`audio_sram@11211000:2877`；`tfa98xx@34:5428` |
| 驱动 | `sound/soc/mediatek/{common,common_int,mt6785,mt6765,mt6771,...}`、`sound/soc/codecs/`（mt6359）、`drivers/misc/mediatek/{audio_ipi,audio_scp,hifi_dsp,adsp}` |
| config | `CONFIG_SND=y`(`:3032`)、**`CONFIG_SND_SOC_MTK_SMART_PHONE=y`**(`:3106`)、`SND_SOC_MTK_SRAM=y`(`:3105`)、`SND_SOC_MTK_BTCVSD=y`(`:3122`)、`SND_SOC_MTK_AUDIO_DSP=y`(`:3126`)、**`CONFIG_SND_SOC_MT6359=y`**(`:3233`)、`MTK_SND_SOC_CODEC=""`(`:3120`)、`CONFIG_MTK_SND_SOC_NEW_ARCH is not set`(`:3124`) |
| headset | `accdet:4378`（`mediatek,pmic-accdet`）+ `xiaomi-mt6785-common.dtsi:154-180` 四键阈值 |
| 备注 | `SND_SOC_MTK_SMART_PHONE` 是 MTK 私有 ASOC 框架；**5.15 上游已有 `sound/soc/mediatek/mt6785/`（mt6785-afe-pcm.c 等）与 `sound/soc/codecs/mt6359.c`**（MediaTek 主线化成果），**这是 18 个子系统里移植性价比最高的一块**。移植难度：**低-中**。**CONFIRMED** |

#### 4.16 传感器与相机

| 项 | 内容 |
|---|---|
| 传感器 | `drivers/misc/mediatek/sensors-1.0/{accelerometer, alsps, gyroscope, magnetometer, barometer, sensorHub, sensorfusion, situation, step_counter, activity_sensor, biometric, accelgyro, hwmon, dummy.c}`；`CONFIG_MTK_SENSOR_ARCHITECTURE="1.0"`(`:1453`)、`CONFIG_MTK_SENSOR_SUPPORT=y`(`:1452`)、**`CONFIG_CUSTOM_KERNEL_SENSORHUB=y`**(`:1522`，`sensors-1.0/sensorHub/Kconfig:2`)、`CUSTOM_KERNEL_SENSOR_FUSION=y`(`:1484`)、`CUSTOM_KERNEL_SITUATION=y`(`:1506`)、`MTK_STEPSIGNHUB=y`、`MTK_DEVICE_ORIENTATION_HUB=y`、`MTK_MOTION_DETECT_HUB=y` |
| 口径 | sensor hub 在**内核态**（SCP/AP 侧 drivers），不是纯用户态；但算法（fusion/step/situation）在 `sensors-1.0` 内以内核模块形式存在 → 是「内核驱动 + 用户态 HAL 双段」结构 |
| 相机 | `drivers/misc/mediatek/{imgsensor, lens, cam_cal, cameraisp, camera_security, ccu}`；`cust_mt6785_camera.dtsi`（549 行） |
| camera config | `CONFIG_MTK_IMGSENSOR=y`(`:1411`)、`SPECIFY_IMGSENSOR=y`(`:1412`)、`CUSTOM_KERNEL_IMGSENSOR="s5kgw1sunny_mipi_raw s5kgw1ofilm_mipi_raw s5k3t2_mipi_raw s5k3t1sunny_mipi_raw s5k3t1ofilm_mipi_raw ov02a10af_mipi_raw gc2375af_mipi_raw gc5035_mipi_raw gc2375beta_mipi_raw gc2375alpha_mipi_raw ov02a10beta_mipi_raw ov02a10alpha_mipi_raw ov8856sunny_mipi_raw ov8856ofilm_mipi_raw"`(`:1392`)、`IMGSENSOR_MAIN="s5kgw1sunny s5kgw1ofilm"`(`:1413`)、`MAIN2="gc5035/gc2375beta/gc2375alpha/ov02a10beta/ov02a10alpha"`(`:1414`)、`SUB="s5k3t2/s5k3t1sunny/s5k3t1ofilm"`(`:1415`)、`SUB2="ov02a10af/gc2375af"`(`:1416`)、`MAIN3="ov8856sunny/ofilm"`(`:1417`)、`CUSTOM_KERNEL_CAM_CAL_DRV="BRCB032GWZ_3 GT24c32a cat24c16"`(`:1393`) |
| 备注 | 相机是 MTK `imgsensor` 巨型表驱动（14 颗 sensor 编入同一内核，按 cmdline/命令切换），与 upstream V4L2 Media Controller 模型完全不同。GKI 5.15 只能走 `drivers/media/i2c/` 标准 sensor 驱动 + libcamera/CameraX HAL 重写。移植难度：**极高**。**CONFIRMED** |

#### 4.17 Android 依赖（binder / PSI / EROFS / verity / SELinux / memfd / vendor hooks）

| 子项 | 4.14 实现（证据） | config | 判定 |
|---|---|---|---|
| **Binder（5.10 回移植）** | `drivers/android/binder.c`（7339 行）：`BINDER_FREEZE` ioctl(`:5976`,`:6024`)、`binder_ioctl_freeze`(`:5777`)、`binder_frozen_state_info`(`:5069`,`:5829`)、`freeze_wait`(`binder_internal.h:467`)、`binder_ref_freeze`(`binder_internal.h:291`)、oneway spam(`binder.c:3834`; `binder_alloc.c:441-466`,`:553-560`)、`BINDER_TYPE_PTR`(`:1993`,`:2053`,`:2291`,`:3752`)、`sender_euid`(`:3429`,`:5130`)、`binder_alloc_new_buf(&target_proc->alloc,...)`(`:3489`)、`binderfs stats=`(`binderfs.c:57`,`:64`,`:309`,`:347`)、`BINDER_CURRENT_PROTOCOL_VERSION 8`(`include/uapi/linux/android/binder.h:243`)；另有小米 binder_prio 回移植（`binder.c:813-829` `trace_android_vh_binder_priority_skip`） | `ANDROID_BINDER_IPC=y`(`:4431`)、`ANDROID_BINDERFS=y`(`:4432`)、`BINDER_DEVICES="binder,hwbinder,vndbinder"`(`:4433`) | **CONFIRMED（5.10 全量回移植，含 freezer/oneway-spam/euid/PROTOCOL 8）** |
| **PSI** | `kernel/sched/psi.c`（`psi_trigger_create:1163`、`psi_trigger:514/526`）、`include/linux/{psi.h,psi_types.h}`、`init/Kconfig:496 config PSI` | `PSI=y`(`:113`)、`PSI_DEFAULT_DISABLED` 未设(`:114`) | **CONFIRMED（4.19 PSI 完整，且带 5.x trigger 写接口）** |
| **EROFS** | `fs/erofs/`（`super.c`,`inode.c`,`dir.c`,`namei.c`,`data.c`,`zmap.c`,`zdata.c`,`decompressor.c`,`pcpubuf.c`,`tagptr.h`,`zpvec.h`,`xattr.c`）；`erofs_fs.h:19-25` 有 `LZ4_0PADDING`/`COMPR_CFGS`/`BIG_PCLUSTER`；`decompressor.c:11 LZ4_DISTANCE_MAX 65535`、`:231 LZ4_decompress_safe_partial`；`Kconfig:69 EROFS_FS_ZIP`、`:80 EROFS_FS_PCPU_KTHREAD`、`:90 ..._HIPRI` | `EROFS_FS=y`(`:4452`)、`EROFS_FS_ZIP=y`、`EROFS_FS_PCPU_KTHREAD=y`、`EROFS_FS_PCPU_KTHREAD_HIPRI=y` | **CONFIRMED（非 4.14 原生：含 6.1 代 `COMPR_CFGS`/`BIG_PCLUSTER` 与 `pcpubuf` 异步解压，是 6.x 回移植）** |
| dm-verity | `DM_VERITY=y`(`:2000`)、`DM_VERITY_FEC=y`(`:2001`) | — | CONFIRMED |
| SELinux | `security/selinux/{avc.c,hooks.c,netif.c,netlabel.c,netlink.c,netnode.c,ibpkey.c}`；`SECURITY_SELINUX=y`(`:4906`)、`DEFAULT_SECURITY_SELINUX=y`(`:4923`)、`SELINUX_DEVELOP=y`(`:4909`) | — | CONFIRMED |
| ashmem / memfd | `drivers/staging/android/ashmem.c` + `ASHMEM=y`(`:3902`)；`mm/shmem.c:3701 SYSCALL_DEFINE2(memfd_create,...)`、`kernel/sys_ni.c:229` | — | CONFIRMED（ashmem 在 5.15 已被 memfd 取代） |
| **vendor hooks** | `drivers/android/vendor_hook.c`（1426 B）`EXPORT_TRACEPOINT_SYMBOL_GPL()` 导出 17 个 `android_vh_*`（binder_transaction_init / priority_skip / set_priority / restore_priority / wakeup_ilocked / wait_for_work / sync_txn_recvd / alloc_new_buf_locked / reply / trans / preset / proc_transaction / new_ref / del_ref / print_transaction_info / do_send_sig_info）；`include/trace/hooks/{vendor_hooks.h 115 行, binder.h 75 行, sched.h 43 行, signal.h 16 行}`；`drivers/android/Makefile:5` 把 `vendor_hook.o` 链入 `ANDROID_BINDER_IPC` | **`ANDROID_VENDOR_HOOKS=y`**(`begonia_user_defconfig:238`) | **CONFIRMED（GKI vendor-hook 框架回移植，无 `vendor_hooks.c`，只 `vendor_hook.c` 一个导出体）** |

> 说明：`CONFIG_ANDROID_VENDOR_HOOKS` 在 `stock_defconfig` 中**完全不存在**，是 WuXing90 为 millet 新加的（提交 `7df5eeb41868`）。`susfs_stock_defconfig:5297` 亦有此符号。

#### 4.18 KernelSU / ReSukiSU / SUSFS

| 项 | 内容 |
|---|---|
| KernelSU 形态 | **完整 git clone 目录** `ksrc/KernelSU/`（**非 submodule**，无 `.gitmodules`），并通过 `drivers/kernelsu -> ../KernelSU/kernel` 软链入树；该软链**已提交**（`git ls-tree HEAD` `120000 blob ... drivers/kernelsu`） |
| KSU 版本 | `git -C KernelSU describe` = **`v0.9.5`**；commit `b766b98513b5a7eb33bc1c4a76b5702bf1288f07`（2024-05-29, "website: fixed small typo (#1780)"）；origin 指向本地 `/home/Fog/susfs/KernelSU` |
| KSU 源码 | `KernelSU/kernel/{allowlist.c, apk_sign.c, arch.h, core_hook.c(+core_hook.c.orig), embed_ksud.c, export_symbol.txt, kernel_compat.c, klog.h, ksu.c, ksud.c, manager.h, selinux/{selinux.c,sepolicy.c,rules.c}, setup.sh, sucompat.c, throne_tracker.c}`；版本宏 `KERNEL_SU_VERSION KSU_VERSION`（`ksu.h:7`） |
| 接线 | `drivers/Kconfig:228 source "drivers/kernelsu/Kconfig"`；`drivers/Makefile:191 obj-$(CONFIG_KSU) += kernelsu/`；`drivers/kernelsu/Kconfig:3 config KSU`（`tristate`，`depends on OVERLAY_FS`，`default y`）+ `:12 config KSU_DEBUG` |
| SUSFS 版本 | **`include/linux/susfs.h:11 #define SUSFS_VERSION "v1.5.5"`**（`fs/susfs.c:987` 打印） —— **不是公告所称的 v2.2.0** |
| SUSFS 源码 | `fs/susfs.c`（992 行 / 34507 B，**untracked**）、`fs/sus_su.c`（140 行）、`include/linux/{susfs.h, susfs_def.h, sus_su.h}`；`fs/Makefile:18 obj-$(CONFIG_KSU_SUSFS) += susfs.o`（**`sus_su.c` 未被 Makefile 引用 → 死代码**，因 Kconfig 无 `SUS_SU` 选项） |
| SUSFS 功能 Kconfig（15 项） | `KSU_SUSFS`、`KSU_SUSFS_HAS_MAGIC_MOUNT`、`SUS_PATH`、`SUS_MOUNT`、`AUTO_ADD_SUS_KSU_DEFAULT_MOUNT`、`AUTO_ADD_SUS_BIND_MOUNT`、`SUS_KSTAT`、`SUS_OVERLAYFS`(default n)、`TRY_UMOUNT`、`AUTO_ADD_TRY_UMOUNT_FOR_BIND_MOUNT`、`SPOOF_UNAME`、`ENABLE_LOG`、`HIDE_KSU_SUSFS_SYMBOLS`、`SPOOF_CMDLINE_OR_BOOTCONFIG`、`OPEN_REDIRECT`（全在 `drivers/kernelsu/Kconfig:19-149`） |
| SUSFS 核心函数 | `fs/susfs.c`：`susfs_add_sus_path:81`、`susfs_sus_ino_for_filldir64:129`、`susfs_add_sus_mount:182`、`susfs_auto_add_sus_bind_mount:233`、`susfs_add_sus_kstat:342`、`susfs_update_sus_kstat:437`、`susfs_sus_ino_for_generic_fillattr:488`、`susfs_sus_ino_for_show_map_vma:510`、`susfs_add_try_umount:526`、`susfs_try_umount:559`、`susfs_set_uname:662`、`susfs_spoof_uname:687`、`susfs_set_cmdline_or_bootconfig:712`、`susfs_spoof_cmdline_or_bootconfig:741`、`susfs_add_open_redirect:780`、`susfs_sus_su:855`、`susfs_init:974` |
| SUSFS 用户态 ABI | `include/linux/susfs_def.h:10-21`：`CMD_SUSFS_ADD_SUS_PATH 0x55550`、`ADD_SUS_MOUNT 0x55560`、`ADD_SUS_KSTAT 0x55570`、`UPDATE 0x55571`、`STATICALLY 0x55572`、`ADD_TRY_UMOUNT 0x55580`、`SET_UNAME 0x55590`、`ENABLE_LOG 0x555a0`、`SET_CMDLINE_OR_BOOTCONFIG 0x555b0`、`ADD_OPEN_REDIRECT 0x555c0`、`RUN_UMOUNT_FOR_CURRENT_MNT_NS 0x555d0`、`SHOW_VERSION 0x555e1` |
| SUSFS 钩子位置 | `fs/dcache.c:42-43`(include)、`:2232`,`:2320`；`fs/namei.c:42`,`:1033`,`:1115`,`:1160`；`fs/stat.c:20`,`:36`,`:42`,`:184-195`；`fs/statfs.c:12`,`:77`,`:112`,`:139`,`:265`；`fs/readdir.c:25`,`:218`,`:313`,`:413`,`:493`；`fs/proc/task_mmu.c:22`,`:366-392`；`fs/notify/fdinfo.c:16-105`；`fs/proc/cmdline.c:13-20`；`fs/proc_namespace.c`、`fs/namespace.c`、`fs/proc/fd.c`、`fs/overlayfs/{inode,overlayfs.h,readdir,super,util}.c` |
| uname/符号隐藏 | `kernel/sys.c:1188-1189`（extern）+ `:1211-1212`（调用 `susfs_spoof_uname`）；`kernel/kallsyms.c:617` `#ifndef CONFIG_KSU_SUSFS_HIDE_KSU_SUSFS_SYMBOLS` → `:622` 过滤 `strstr(iter->name,"ksu_") || !strncmp(iter->name,"susfs_",6) || !strncmp(iter->name,"ksud",4)` |
| **KSU 挂接方式** | **手工 hook（无 kprobes，`CONFIG_KPROBES` 未设）**：`fs/exec.c:1886-1902`（`ksu_execveat_hook`/`ksu_handle_execveat`/`_sucompat`）、`fs/open.c:362-377`（`ksu_handle_faccessat`）、`fs/stat.c:184-195`（`ksu_handle_stat`）、`fs/read_write.c:432-442`（`ksu_vfs_read_hook`/`ksu_handle_vfs_read`）、`drivers/input/input.c:470-481`（`ksu_input_hook`）、`core_hook.c:241 ksu_handle_rename`、`:280 ksu_handle_prctl`、`:389 ksu_handle_sepolicy`、`:865 ksu_handle_setuid`；`sucompat.c:52 faccessat`、`:73 stat`、`:114 execveat_sucompat`、`:144 execve_sucompat`、`:171 devpts` |
| 补丁痕迹（.orig 备份） | `drivers/kernelsu/core_hook.c.orig`、`fs/{Makefile,dcache.c,namei.c,namespace.c}.orig`、`fs/proc/{cmdline.c,task_mmu.c}.orig`、`include/linux/sched.h.orig`、`kernel/{kallsyms.c,sys.c}.orig` |
| 多管理器 | `KernelSU/kernel/apk_sign.c:317-325`：`#ifdef CONFIG_KSU_SUSFS` → 同时接受官方签名 hash 与 **`384 / 7e0c6d...d0445cc4`（注释 `// 5ec1cff`）** 的第二管理器；`#else` 仅官方。→ 树内只做了「**双签名白名单**」，不是 ReSukiSU 的 dynamic manager |
| 备注 | 这套 KSU/SUSFS 是**应用在 4.14 源码树上的手工补丁集**（对应 `/home/Fog/susfs/ss_new` 的 susfs4ksu 系列：`kernel_patches/50_add_susfs_in_kernel-4.14.patch`），与 GKI 5.15 的 `CONFIG_KSU` / kprobes 方案**技术路线不同**：5.15 GKI 有 kprobes，KSU 上游已改用 `CONFIG_KPROBES` hook，手工改 fs/*.c 的方式不可复用。**CONFIRMED** |

---

### 5 朱雀公告逐条核实

公告来源说明：WuXing90 仓库**无 README、无 GitHub Releases**（`raw/.../README.md` 404、`releases.atom` 空 feed）。公告正文由 Lead 提供（7 条），另据公开搜索摘要，腾讯频道「没有心科技」的 SuzaKu **V1** 公告（2026-04-29）称「初始化 ReSukisu KSU 分支 / 添加支持 SusFS v2.1.0 / 多 KSU 管理器支持 / sdfatfs / DroidSpaces」，V1 HOTFIX（2026-05-11）称「ReSukisu 34895 / AOSP Clang 21 / 重构伪装 uname」。该页面需 JS 渲染，正文未能直接抓取，**属第二手信息**。

| # | 公告条目 | 判定 | 树内证据 / 反证 |
|---|---|---|---|
| 1 | **Binder 5.10 回移植** | **CONFIRMED** | `drivers/android/binder.c` 7339 行含 5.10 全套：`BINDER_FREEZE`(`:5976`,`:6024`)、`binder_ioctl_freeze`(`:5777`)、`binder_frozen_state_info`(`:5069`,`:5829`)、`freeze_wait`(`binder_internal.h:467`)、oneway spam(`binder.c:3834`；`binder_alloc.c:441-466`,`:553-560`)、`BINDER_TYPE_PTR`(`:1993`,`:2053`,`:2291`,`:3752`)、`sender_euid`(`:3429`,`:5130`)、PROTOCOL 8(`include/uapi/linux/android/binder.h:243`)；另有小米 binder_prio（`binder.c:813-829`，提交 `4f6c11e794a0`/`bb0ec80ce647`） |
| 2 | **PSI（4.19 状态）** | **CONFIRMED** | `kernel/sched/psi.c` 完整；`CONFIG_PSI=y`(`begonia_user_defconfig:113`)；`init/Kconfig:496`；且含 `psi_trigger_create`(`psi.c:1163`) = 5.x trigger 写接口，**比 4.19 只多不少** |
| 3 | **EROFS 优化** | **CONFIRMED** | `fs/erofs/` 含 `pcpubuf.c`/`tagptr.h`/`zmap.c`/`zdata.c`；`erofs_fs.h:19-25` 有 `LZ4_0PADDING`+`COMPR_CFGS`+`BIG_PCLUSTER`（6.1 代特性）；`EROFS_FS_PCPU_KTHREAD(+_HIPRI)=y`；提交 `f1a87e9f1c2e` |
| 4 | **Millet** | **CONFIRMED** | `drivers/mihw/millet/{millet_core.c, millet_binder.c, millet_pkg.c, millet_hs.c, millet_sig.c, millet.h, uapi/millet.h, binder_gki.c}`；`binder_gki.c:263-267` 注册 5 个 `android_vh_binder_*`、`millet_sig.c:75` 注册 `android_vh_do_send_sig_info`；依赖 `ANDROID_VENDOR_HOOKS=y`(`:238`)；提交 `1c445c5493ce`/`969975552914`/`6c33cd9a5b7e`/`6474ca9bd380`/`be0743dbb2b6` |
| 5 | **多 KernelSU 管理器支持** | **LIKELY（树内仅双签名）** | `KernelSU/kernel/apk_sign.c:317-325` 在 `CONFIG_KSU_SUSFS` 下额外信任 `384 / 7e0c6d...d0445cc4`（注释 `5ec1cff`）；真正的 dynamic-manager 机制在 ReSukiSU 上游（本地参照 `/home/Fog/susfs/resukisu/kernel/feature/dynamic_manager.c:22-36`），**不在被审计树内** |
| 6 | **SUSFS 2.2.0** | **NOT_FOUND** | `include/linux/susfs.h:11` = **`"v1.5.5"`**；`fs/susfs.c:987` 打印同版本；连本地最新参照 `/home/Fog/susfs/ss_new`（susfs4ksu，`335c579c528c` 2026-02-05）也只有 **`v2.0.0`**（`kernel_patches/include/linux/susfs.h:11`）。**2.2.0 在本树与本地参照中均不存在** |
| 7 | **Android 17 QPR0 初步适配** | **SPECULATION / NOT_FOUND（内核侧）** | 4.14 树内无任何 Android 版本宏；可查的 Android 基线只有 `build.config.common:1 BRANCH=android-4.14` 与 `CLANG_PREBUILT_BIN=...clang-r383902`。此条属 ROM/framework 侧声明，内核侧唯一间接旁证是 `ANDROID_VENDOR_HOOKS`+millet（为 system 侧新特性铺路） |

#### 5.1 与被审计树的版本落差（务必写入移植决策）

公告所述「ReSukiSU 4.1.0 + SUSFS 2.2.0」在**本树中不成立**：

| 组件 | 公告 | 被审计树（`/home/Fog/susfs/ksrc`） | 树外参照（`/home/Fog/susfs/`） |
|---|---|---|---|
| KSU 内核 | ReSukiSU 4.1.0 | **KernelSU v0.9.5**（`b766b98`, 2024-05-29） | `resukisu` clone（`3380d41f` 2026-09-12，`KSU_VERSION_FULL` 由 `kernel/Kbuild:87-98` 构建时注入，代码内无 4.1.0 字样）；`sukisu` = `v4.3.0-r2-18`；`ksun` = `v3.4.2-146` |
| SUSFS | v2.2.0 | **v1.5.5**（`include/linux/susfs.h:11`） | `ss_new` = **v2.0.0**；`susfs4ksu` = v1.5.5 |
| 发布分支 | — | `origin/Suzaku-bka` defconfig **无任何 KSU/SUSFS 配置**，顶层无 `KernelSU/`、无 `fs/susfs.c` | — |

→ 结论：**当前 checkout 是「已封版内核源码 + 未提交的本地 KSU/SUSFS 实验工作树（dbg7 调试态）」**，不能作为「发布版 root 实现」的证据；写驱动移植矩阵时应以 `origin/Suzaku-bka`（`0d2ec0ae`）为 4.14 驱动事实底座，把 KSU/SUSFS 当作**独立、可替换的附加层**。

---

### 6 结论：移植矩阵输入

#### 6.1 可直接参考（改动小、上游已有对应物）

| 子系统 | 理由 |
|---|---|
| **GICv3** | `arm,gic-v3`，5.15 原生支持，无需移植 |
| **音频 ASOC** | `sound/soc/mediatek/mt6785/` 与 `sound/soc/codecs/mt6359.c` **上游已存在**，`SND_SOC_MTK_SMART_PHONE` 之外的 afe/codec 描述可对齐 |
| **pinctrl / clk** | `pinctrl-mt6785.c`、`clk-mt6785*.c` 上游已有同名驱动；`mt6785-pinfunc.h`/`mt6785-clk.h` 可复用（注意 vendor `mt6785_clkmgr.c` 私有层不要带） |
| **Android 核心（binder/PSI/EROFS/dm-verity/SELinux）** | 树内已是「5.10 binder + 4.19+ PSI + 6.x EROFS」的回移植形态，**5.15 原生即具备且更强**，无需回移植 → 这些条目的移植成本≈0，只需确认 config 打开 |
| **eMMC/SD（mmc）** | `mtk-sd.c` 上游有主干版，需要把 begonia 的 `cust_mt6785_msdc` 参数（hs400/8bit/非removable）搬到 5.15 的 `mtk-sd` 绑定 |
| **传感器（部分）** | 加速度/ALS/陀螺的 I2C 器件多半有 upstream 驱动（需按 `sensors-1.0` 的器件表核对具体型号） |

#### 6.2 vendor 深度定制（必须重写，不可照搬）

| 子系统 | 定制点 | 难度 |
|---|---|---|
| **显示** | DRM 关（`:2974`）、mtkfb + 82 个 lcm panel + vendor DDP | **最高** |
| **IOMMU/m4u** | 私有 `MTK_M4U` + pseudo_m4u + larb 表（`：1673`、`pseudo_m4u_v2.c`） | **高** |
| **无线连接** | CONSYS_6785 一体栈（WiFi+BT+GPS+FM），5.15 无对应物（mt76 不支持 SoC 内置 CONNAC） | **极高（可能不可行）** |
| **相机** | imgsensor 14 颗巨型表 + `cameraisp` + `ccu` | **极高** |
| **充电/PMIC** | `charger_begonia/` 机型目录 + mt6359/mt6360/smb1351/rt9465 四路 | **高** |
| **GPU** | Mali Bifrost r25p0 kbase 编入内核（非 LKM） | **高** |
| **USB** | `mtu3`（非 dwc3）+ MT6785 u3phy 未上游化 | **高** |
| **Modem/CCCI** | `md_*` 节点族 + eccci/ccmni/mddp | **极高（GKI 侧通常靠厂商 .ko）** |
| **电源域/scpsys** | `mtk-scpsys.c` + `mt6380/mt6359` 供电表 | 高 |
| **millet（Xiaomi）** | 依赖 GKI vendor hooks（已回移植），GKI 5.15 有 `vendor_hooks` 原生机制 → **反而最容易平移** | 中 |
| **KSU/SUSFS** | 手工改 fs/*.c；5.15 GKI 应用 kprobes 路线，**不能复用本树补丁** | 中 |

#### 6.3 mainline 已替代（4.14 遗留物，移植时直接丢弃）

| 4.14 遗留 | 5.15 替代 | 证据 |
|---|---|---|
| ashmem | memfd (`mm/shmem.c:3701`) | `ASHMEM=y`(`:3902`) |
| `mtu3` gadget 双模 | `dwc3` + `usb-role-switch` | `USB_MTU3_*`(`:3441-3446`) |
| `mtkfb` fbdev | `mediatek-drm`（树内已有源码，只是 `CONFIG_DRM=n`） | `begonia_user_defconfig:2974`、`:1423` |
| `mtk_iommu` v1/v0 私有 | `iommu` 框架 + `mtk_iommu.c`（v2，已在上游） | `drivers/iommu/mtk_iommu_v2.c:4712` vs `CONFIG_MTK_IOMMU_V2 is not set`(`:4006`) |
| EROFS 4.x 老版 | 5.15 原生 EROFS（含 `COMPR_CFGS`、pcpu 解压） | `fs/erofs/erofs_fs.h:19-25` |
| vendor `CONFIG_MTK_SND_SOC_*` | 上游 `sound/soc/mediatek/mt6785` | `SND_SOC_MT6359=y`(`:3233`) |
| `MTK_M4U`/`pseudo_m4u` | 无（需新增 IOMMU 绑定） | `MTK_M4U=y`(`:1673`) |

#### 6.4 未取得证据 / 需实机确认的项

1. **UFS 是否真实存在**：dts 保留 `ufshci`（无 `status`）且 `MTK_UFS_SUPPORT=y`，但 `ufs-mtk.c:2683(ufs_mtk_probe) 内的 get_boot_type 检查` 在非 UFS boot 时 `-ENODEV`。→ 需 `dmesg | grep -i ufs` 或 `cat /proc/partitions` 实机确认（本审计只读、未连设备）。
2. **实际启用的触摸 IC**：dts 双节点 + config 双使能（FTS=y、NT36xxx_HOSTDL_SPI=y），需实机确认 begonia 出货件是 FT8719 还是 NT36672A（`ts_focal` 节点配置最完整 → 倾向 Focaltech）。
3. **公告原文**：V2 的 7 条公告未能从 GitHub/网页直接取得（仓库无 README/Releases、腾讯频道需 JS），第 5.2 节 V1 条目属搜索摘要转述。
4. **ReSukiSU 4.1.0 / SUSFS 2.2.0 的实体**：本树与 `/home/Fog/susfs/` 本地参照均未检出（最高 v2.0.0），需向作者或发布包（`boot.img` 内 `strings`）确认。
5. **`fs/sus_su.c` 是否真被编译**：`fs/Makefile:18` 只列 `susfs.o`，且 Kconfig 无 `SUS_SU` 符号 → 疑为死代码（v1.5.5 残留）。
6. **`CONFIG_ANDROID_VENDOR_HOOKS` 在 `susfs_stock_defconfig` 的位置漂移**：`:5297`（文件尾）vs `begonia_user:238`（Android 段内），diff 会显示成「删除 + 新增」，非语义差异。

---

### 7 证据日志索引（本次审计产出）

均在 `/home/Fog/projects/begonia-gki-5.15/logs/suzaku/`：

| 文件 | 内容 |
|---|---|
| `01_meta.txt` | HEAD/分支/远程/脏工作树明细 |
| `02_defconfig.txt` | 三份 defconfig 全文 diff 统计 |
| `03_confsyms.txt` | 关键 config 符号矩阵 |
| `04_dts.txt` / `05_dts2.txt` | dts 文件清单与结构 |
| `06_mt6785dts.txt` | `mt6785.dts` 全节点标签:行号索引（962 行） |
| `07_drivers.txt` | 驱动目录级清单 |
| `08_disp_touch_gpu.txt` | 显示/触摸/GPU 专项 |
| `09_android.txt` | binder/PSI/EROFS/vendor hooks 专项 |
| `10_ksu_susfs.txt` / `11_susfs.txt` | KSU/SUSFS 源码与钩子点 |
| `12_gaps.txt` | build.config / KSU 版本 / 分支对照 / 触摸音频相机 config |
| `13_gaps2.txt` | 显示 fbdev 判定 / ufshci / DTB 追加 / millet / ss_new 版本 |
| `14_verify.txt` | SUSFS 版本复核 / KSU 多管理器 / SUSFS Kconfig 全表 / binder 5.10 细项 / PSI / EROFS |
| `15_final.txt` | ufs probe 逻辑 / charger 选择 / mihw / trace hooks |
| `16_final2.txt` | GPU DDK / binder binderfs stats / charger/USB config / lcm 清单 |

> 审计边界声明：本次仅做只读读码与本地 git 元数据检查；**未**修改 `ksrc`、**未**执行 `git checkout/reset/clean`、**未**在树内编译、**未**刷机/`fastboot`/`adb` 写入。
<!-- B:END -->

---

## 5. 交叉结论（A×B×GKI 三方对齐）

1. **可复用 = 数据而非代码**：begonia 的 LCM 初始化时序、电池曲线、GPIO/中断映射、分区与 cmdline，是跨版本仍可用的资产；驱动代码本身不能直搬（Part A §6、Part B §6.2）。
2. **必须重写的内核侧抽象**：`mtk_charger`（充电状态机，非上游 `power_supply` 形态）、`msdc`（eMMC 私有调优）、`consys`/WMT/STP（WiFi/BT/FM 一体）、`mtkfb`+`ext_disp`（非 DRM 的显示链路）、`m4u`（私有 IOMMU）、`cmdq`、`ccci`、`imgsensor`/`cameraisp`——这些都不在 mainline 也不在 GKI KMI 中。
3. **GKI 的真实边界**：KMI 覆盖的是"厂商模块与 core 之间的稳定 ABI"，而 MTK 的整套 SoC 基础设施是"core 内部实现"，所以它天然不在 KMI 里（mtkott 清单 0 命中即是证明）。要在标准 GKI 上跑通 MT6785，等价于把 MTK 私有抽象重写成通用子系统 API —— 这不是移植工作，是重写工作。
4. **对 P2 的直接含义**：先做"非 GKI 的 5.15 bring-up"（内建驱动，复用 4.14 数据表），拿到可启动基线后，再评估哪些子系统能外置为 Vendor Module；**任何时候都不得把改过的内核称为 GKI**（命名纪律见 `docs/GKI_KMI_FEASIBILITY.md` §6 L0–L3）。

## 6. 下一阶段优先级（P1 → P2）

1. **P1（当前）**：完成官方 GKI 5.15.216 的本机真实构建 + 产物验证 + 可复现 + 自动化（`docs/P1_*.md`）。
2. **P2 第一步（离线可做）**：`docs/P2_BRINGUP_PLAN.md` 依赖图；建立 5.15 之上的 MT6785 SoC 支撑骨架（clk → pinctrl → GIC/timer → PMIC/regulator → eMMC），全部来自 4.14 树移植 + 5.15 API 适配。
3. **P2 第二步（需真机只读验证）**：启动链（boot header 版本、boot 分区容量、dtbo overlay、AVB）——见 `docs/BOOT_CHAIN_ANALYSIS.md` 与 `docs/P0_RISK_REGISTER.md` R4/R17。

## Part C — 4.19 -> 5.15 迁移面量化（面向移植的代码缺口）

<!-- C:BEGIN -->
状态：PASS — 四项要求均已按「文件/API/节点」计数落地（4.19→5.15 需动代码的调用点 899 处、其中真实失效 892 处；依赖私有 API 的目录 70 个；需重写 binding/补 SoC 数据的 DTS 节点 68 个），工作量估算给出区间并单列 3 个必须从零写的子系统；估算人日部分属 SPECULATION。

## 4.19 → 5.15 迁移面量化（MT6785 / begonia）

> 本文只谈"迁移工作量"，不复述 `refsrc.md` 的仓库清点与 begonia≠rosemary 硬件差异。
> 编写：refsrc-audit（task-8）。全部结论带 `文件:行` 证据，标注 CONFIRMED / LIKELY / SPECULATION / NOT_FOUND。
> 全程零 git 网络操作（仅本地 grep/读文件）。

### 0. 三个关键数字与一句话结论

| 指标 | 数字 | 口径 |
|---|---|---|
| 需改的内核 API 调用点 | **899** 处（340 文件） | 4.19 MT6785 可达范围（排除其它 SoC 变体目录），注释剥离后计数 |
| 依赖 MTK 私有跨模块 API 的目录 | **70** 个（B3 29 + B4 41） | `drivers/misc/mediatek` 114 目录，排除其它 SoC 子目录后 115 个扫描单元 |
| 需重写 binding / 补 SoC 数据的 DTS 节点 | **68** 个（B 类） | 4.19 `mt6785.dts` 链 701 节点 + 4.14 `begonia.dts` 链 24 节点 |
| 5.15 完全无对应驱动的 DTS 节点 | **593** 个（C 类） | 同上 |
| 可直接使用的 DTS 节点 | **64** 个（A 类，其中 46 个是通用 DT 设施） | 同上 |
| 全 MTK 子树 API 命中（含其它 SoC 变体） | 1,345 处 / 569 文件 | 若整棵树照搬则多出 446 处纯开销 |

**一句话结论**：这不是"打补丁级"迁移。5.15 上游对 MT6785 的支持面是 **零**（全树 `mt6785`/`mt6853` 命中数 = 0，CONFIRMED），必须把 4.19 的 MTK 私有路径整体搬过来并对 899 个必失效 API 调用点做机械改造，同时为显示、连接、GPU 三个子系统重写/重新导入——这三块在上游 5.15 没有任何可复用的对应实现。

#### 0.1 对 Lead 任务清单的四处纠正（重要，避免误估工作量）

| Lead 清单中的项 | 实测结论 | 证据 |
|---|---|---|
| `file_operations.ioctl` 在 5.15 被移除 | **不成立**：4.19 根本没有 `.ioctl`（4.14 也没有），5.15 也没有。MTK 树里的 87 处 `.ioctl =` 全是别的结构体（`tty_operations`/`rtc_class_ops`/私有 ops）| 4.19 `include/linux/fs.h:1818-1819`；4.14 `:1740-1741`；5.15 `:2114-2115`（三版均只有 `unlocked_ioctl`/`compat_ioctl`）。样本 `uart/uart.c:2337`、`rtc/mtk_rtc_common.c:915` |
| `class_create` 5.15 起单参 | **不成立**：5.15 仍是两参，单参是 6.4+ | 5.15 `include/linux/device/class.h:279-283 #define class_create(owner, name)` |
| `get_user_pages` 需迁移 | **不成立**：两版签名相同（5 参，含 `vmas`）；只有 `get_user_pages_remote` 少了 `tsk` 参 | 4.19 `include/linux/mm.h:1539`；5.15 `:1905`；remote 4.19 `:1535-1541` vs 5.15 `:1897-1903` |
| `DEFINE_SEMAPHORE`/`spi_master`/`kernel_read`/`kmap_atomic`/`pwm_*`/`regulator_*`/`clk_*`/`dma_alloc_coherent`/`copy_from_user`/`timespec64` 需迁移 | 均**非阻塞**（5.15 仍有同名或兼容别名）| `include/linux/semaphore.h:29`(4.19)/`:28`(5.15)；`include/linux/spi/spi.h:1541 #define spi_master spi_controller`；`include/linux/highmem.h:110 kmap_atomic`；`include/linux/pwm.h:347/373/392` |

另有两条口径警告：
- **grep 数会高估**：4.19 MTK 子树有 55 个 .c 调用 `init_timer/setup_timer`，但**只有 1 个**被同目录 Makefile 引用，其余 54 个是未编译死代码（`logs/refsrc/gap_timer_built.txt`，CONFIRMED）。
- **口径差异**：`1,345` 是整棵 4.19 MTK 子树（含 mt6893/mt6873/mt6853 等 18 类其它 SoC 目录），`899` 才是 begonia 会走到的范围。

### 1. API 迁移清单（逐项计数）

#### 1.1 数据来源与口径

- 源树：`sources/ref/xiaomi-mt6785-dev_lineage-24.0`（4.19.325，`30485853fa89e394dbc3852b1e79c11a8b74f28c`）。
- 目标树：`/home/Fog/gki-common-ref`（5.15.216，`afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`，shallow）。
- 范围：`drivers/misc/mediatek/**` + `drivers/power/supply/mediatek/**`，`.c/.h` 共 **8,590 文件 / 155.2 MB**；`drivers/misc/mediatek` **114 目录**。
- 计数：先剥离 `/* */` 与 `//` 注释，再按正则出现次数计数（`logs/refsrc/gap_counts_authoritative.txt`，脚本 70）。
- 范围一致性校验（CONFIRMED）：`begonia_user_defconfig` 里 `CONFIG_(MTK|MEDIATEK)*[ym]` 共 **129 项**；`rosemary_defconfig` 同口径 **123 项**；4.19 MTK 子树 `Makefile` 有 **118 个 obj- 条目**。即"配置的 129 项 ↔ 118 个编译单元 ↔ 114 个目录"三者同一量级。

#### 1.2 真的会编译失败/必须改的 13 类（按 MT6785 可达范围排序）

| # | 机制 | 4.19（MT6785 范围） | 5.15 状态 | 替代写法 | 结论 |
|---|---|---|---|---|---|
| 1 | `proc_create` / `proc_create_data` | 177 文件/384 处 + 38/78 | 第 4 参从 `const struct file_operations *` 改为 `const struct proc_ops *` | 为每个 proc 用户包一层 `struct proc_ops`（`.proc_read/.proc_write/.proc_open`） | CONFIRMED |
| 2 | `do_gettimeofday` | 78 文件/135 处 | **已删**（5.15 include/kernel 全 0 命中） | `ktime_get_real_ts64(&ts64)`（`include/linux/timekeeping.h:43`） | CONFIRMED |
| 3 | `set_fs()` | 16 文件/84 处 | arm64 **已删**（仅 `include/asm-generic/uaccess.h:113` 留给非 arm64） | 删除"地址空间门控"，改用 `copy_to_user`/`uaccess_*` 直通 | CONFIRMED |
| 4 | `debugfs_create_*` 返回值 | 4 文件/67 处赋给变量 | 返回类型 `struct dentry *` → **`void`** | 去掉赋值与判空 | CONFIRMED |
| 5 | `access_ok()` 3 参 | 22 文件/42 处 | 3 参 → **2 参** | `access_ok(addr, size)`（`arch/arm64/include/asm/uaccess.h:71`） | CONFIRMED |
| 6 | `getnstimeofday` | 19 文件/26 处 | **已删** | `ktime_get_ts64` | CONFIRMED |
| 7 | `init_timer` / `setup_timer` / `init_timer_deferrable` | 13/15 + 2/2 + 3/11 | 宏**已删**（5.15 `include/linux/timer.h` 只剩 `timer_setup:145`、`from_timer:157`） | `timer_setup(&t, cb, flags)` | CONFIRMED |
| 8 | `rtc_time_to_tm` | 10 文件/15 处 | **已删** | `rtc_time64_to_tm(time, &tm)`（`include/linux/rtc.h:26`） | CONFIRMED |
| 9 | `ksys_open` / `ksys_lseek` / `ksys_close` | 2 文件/27 处 | **已删**（`ksys_read/ksys_write` 仍在） | `filp_open`/`vfs_llseek`/`filp_close` | CONFIRMED |
| 10 | `get_user_pages_remote` | 3 文件/3 处 | 去掉 `tsk` 参数 | 删第 1 参 | CONFIRMED |
| 11 | `get_user_pages` | 5 文件/7 处 | 签名未变，但 5.15 对 `FOLL_*`/`vmas` 语义更严 | 逐个复核，多数可直接用 | LIKELY |
| 12 | `->mmap_sem` | 1 文件/2 处（`pseudo_m4u/pseudo_m4u.c:1004/:1074`） | 改名 `mmap_lock` | `mmap_read_lock/…_unlock` | CONFIRMED |
| 13 | `current_kernel_time` | 1 文件/1 处 | **已删** | `ktime_get_real_ts64` / `ktime_get_coarse_real_ts64` | CONFIRMED |
| 附 | `flush_cache_all` | 0 处（8 处全是注释） | arm64 无该符号 | 无需动作 | CONFIRMED（NOT a blocker） |
| 附 | `class_create` 155 文件/161 处 | 两版同签名 | — | 无需动作 | CONFIRMED |

**合计（MT6785 范围）= 899 站点 / 340 文件**；其中注释剥离后的分布见 `logs/refsrc/gap_scope_filter.txt`。

#### 1.3 5.15 头文件证据（可直接引用的声明行）

- 时间：4.19 `include/linux/timekeeping32.h:9 do_gettimeofday(struct timeval *)`、`:23 current_kernel_time(void)`、`:43 getnstimeofday(struct timespec *)`；5.15 `include/linux/timekeeping.h:42 ktime_get_ts64(struct timespec64 *)`、`:43 ktime_get_real_ts64(struct timespec64 *)`。
- RTC：4.19 `include/linux/rtc.h:37 rtc_time_to_tm(unsigned long, struct rtc_time *)`；5.15 `include/linux/rtc.h:25 rtc_tm_to_time64`、`:26 rtc_time64_to_tm`。
- uaccess：4.19 `arch/arm64/include/asm/uaccess.h:38 get_ds()`、`:39 get_fs()`、`:41 set_fs(mm_segment_t)`、`:108 #define access_ok(type, addr, size)`；5.15 同文件 `:71 #define access_ok(addr, size)`，`set_fs/get_fs/get_ds` 全无。
- procfs：4.19 `include/linux/proc_fs.h:50 proc_create(...const struct file_operations *...)`；5.15 `:113 proc_create(...const struct proc_ops *...)`。
- debugfs：4.19 `include/linux/debugfs.h:116 struct dentry *debugfs_create_u32(...)`；5.15 `:121 void debugfs_create_u32(...)`。
- timer：4.19 `include/linux/timer.h:133 #define timer_setup`；5.15 `:145`；两版均无 `#define init_timer` / `#define setup_timer`（这也是为什么 54/55 个调用点从来没编译过）。
- gup：4.19 `include/linux/mm.h:1539 get_user_pages(...)`；5.15 `:1905` 同签名；`get_user_pages_remote` 4.19 `:1535-1541`（带 `tsk`）vs 5.15 `:1897-1903`（无 `tsk`）。

#### 1.4 调用点样本（改造时按此模式批量处理）

| 机制 | 样本（`文件:行`） |
|---|---|
| `do_gettimeofday` | `drivers/misc/mediatek/base/power/spm_v4/mtk_spm_dpidle.c:397`、`:557`；`base/power/hps_v3/mtk_hps_core.c:58` |
| `getnstimeofday` | `drivers/misc/mediatek/ccmni/ccmni.c:254`、`:259`、`:422` |
| `set_fs(KERNEL_DS)` | `elliptic/elliptic.c:668`、`:682`；`apusys/midware/1.1/mdw_sched.c:597`、`:616` |
| `proc_create` | `thermal/…`（187 处，最大户）、`iommu/m4u_secure.c:583`、`freqhopping/mtk_freqhopping_drv.c:485`、`:494` |
| `init_timer/setup_timer` | `timer/timesync/archcounter_timesync.c:206`、`timer/timesync/mtk_sys_timer.c:424`、`mdp/cmdq_test.c:285` |
| `access_ok` | `sspm/sspm_sysfs.c:39`、`sspm/v2/sspm_sysfs.c:42`、`devinfo/devinfo.c:201` |
| `debugfs` 赋值 | `mdla/1.0/mdla_debug.c:264`、`:266`、`:268`、`:270` |
| `ksys_open/close` | `sensors-1.0/sensor_cal/sensor_cal_file_io.c:149`、`:173`、`:184`、`:197` |

#### 1.5 补充：Lead 清单里"形态未变"的 API（计数已给，结论是**不必批量改**）

| API 族 | 4.19 命中（文件/处，全树口径） | 5.15 状态（已逐个查头文件） | 是否需要改 |
|---|---|---|---|
| `tasklet` / `DECLARE_TASKLET` | 51 / 128 | 仍在：`include/linux/interrupt.h:607 DECLARE_TASKLET`、`:706 tasklet_init`、`:708 tasklet_setup` | 否（可选现代化为 `tasklet_setup`） |
| legacy GPIO（`gpio_request`/`gpio_direction_*`） | 59 / 330 | 仍在：`include/linux/gpio.h`（5,423 B，含 `gpio_request` 声明） | 否 |
| `gpiod_*` | 3 / 12 | 仍在（`include/linux/gpio/consumer.h`） | 否 |
| `ktime_get_*` | 152 / 686 | 仍在：`include/linux/timekeeping.h:42 ktime_get_ts64`、`:43 ktime_get_real_ts64`、`:177 ktime_get_mono_fast_ns` | 否 |
| `timespec64` | 34 / 79 | 仍在；且 4.19 树里 `struct timespec`（非 64 位）**0 处** | 否 |
| `dma_alloc_coherent` | 52 / 99 | 同签名：5.15 `include/linux/dma-mapping.h:432` vs 4.19 `:704` | 否 |
| `platform_driver.probe`（`int (*)(struct platform_device *)`） | 514 / 571 | 同签名：5.15 `include/linux/platform_device.h:215` vs 4.19 `:187` | 否（但 i2c/spi 的 `probe_new` 形态要单独看） |
| `DEFINE_SEMAPHORE` | 113 / 136 | 单参同名：`include/linux/semaphore.h:28`(5.15) / `:29`(4.19) | 否 |
| `struct file_operations` 定义 | 518 文件 / 986 处；`.unlocked_ioctl =` 201/206、`.compat_ioctl =` 185/187、`.llseek =` 296/647 | 三个回调签名两版相同 | 否 |

> 结论：Lead 清单里"`tasklet`/`gpiod_*`/`probe`/`ktime`/`timespec64`/`dma_alloc_coherent`/`DEFINE_SEMAPHORE` 要迁移"这几项**不构成工作量**；真正的工作量集中在 §1.2 的 13 类（892 个必须改的站点）+ 表外 7 处 `get_user_pages` 复核。

### 2. 私有框架可移植性分级（`drivers/misc/mediatek` 114 目录）

#### 2.1 判据

- **B1 纯数据/表，无 .c**：可直接搬（多为 dtsi/寄存器表）。
- **B2 只依赖公共内核 API**：判定为"不 include 私有头"（引号本地 include 或 `<mt-plat/…>` 均算私有；`<linux/soc/mediatek/…>` 算公共）。
- **B3 依赖 MTK 私有跨模块 API**：必须整包搬（A 目录 call B 目录，`EXPORT_SYMBOL` 2,798 处、跨目录私有 include 11,117 处）。
- **B4 还命中 5.15 已删机制**：在 B3 基础上必须重写 API 层。
- 范围：排除 18 类其它 SoC 子目录（mt6739/6765/6768/6771/6779/6781/6833/6853/6873/6885/6893/2701/2712/8167/8173/8183/8192/8195）。过滤后 **5,038 文件**在范围内，**3,552 文件**被排除（`logs/refsrc/gap_scope_filter.txt`）。

#### 2.2 结果（MT6785 口径，`logs/refsrc/gap_tiers_scope.txt`）

| 档 | 判定 | 目录数 | 文件数 | 行数 | 已删机制站点 | 处理动作 |
|---|---|---|---|---|---|---|
| B1 | 无 .c，纯数据/表 | **11** | 136 | 107,227 | 0 | 直接搬 |
| B2 | 无私有头，只用公共 API | **34** | 534 | 180,387 | 114 | 改 114 处 API 后可搬 |
| B3 | 私有 API，无已删机制 | **29** | 559 | 638,033 | 0 | 整包搬 + 头文件打通 |
| B4 | 私有 API + 已删机制 | **41** | 3,809 | 2,360,209 | 778 | 先改 API 层，再整包搬 |

- B1：`cache, camera_security, chip, dws, emi_bwl, gpu, hdmi, include, mmp, mu3phy, otp`
- B2：`accdet, atf, btif, cam_cal, conn_md, debug_latch, devapc, elliptic, ext_gic, flashlight, gate_ic, hifi4dsp_spi, iommu, leakage_table_v2, lens, log_store, mboot_params, mddp, memory-amms, mmqos, nfc, performance, power_throttling, ppm_v3, qos, rps, sensor, sensors-1.0, spi_slave_drv, srclken_rc, sync, tee_sanity, twam, videocodec`
- B3（29 个目录 / 559 文件 / 638,033 行，无已删机制但依赖私有头；整包搬即可，不必改 API）：
  `pmic`（228 文件/479,055 行，最大户，94 个私有头）、`lcm`（121/81,262）、`adsp`（40/7,873）、`smi`（29/10,658）、`dvfsrc`（17/3,357）、`cm_mgr`（16/5,447）、`dcm`（15/7,661）、`leds`（14/5,790）、`mmdvfs`（12/7,007）、`clkbuf`（8/2,874）、`power`（6/2,009）、`vdec_fmt`（6/1,701）、`devmpu`（5/777）、`pwm`（5/3,387）、`uart`（5/3,488）、`c2k_usb`（4/2,929）、`subpmic`（4/930）、`vibrator`（4/619）、`dfd`（3/281）、`pmic_wrap`（3/3,931）、`sda`（3/1,445）、`cirq`（2/1,344）、`dbgtop`（2/559）、`extcon`（2/799）、`cqdma`（1/773）、`emi_mpu`（1/94）、`irtx`（1/280）、`rt-regmap`（1/1,646）、`usb2jtag`（1/57）。
- B4（41）：`apusys audio_ipi auxadc base cameraisp ccci_util ccmni ccu cmdq connectivity devinfo dramc eccci emi ext_disp freqhopping geniezone gud imgsensor jpeg lpm m4u masp mcupm mdla mdp pseudo_m4u rtc scp slbc sspm thermal timer trusted_mem typec upower_v2 usb20 video vow vpu` + `drivers/power/supply/mediatek`

B4 站点密度（top，`文件:行` 级证据在 `gap_tiers_scope.txt`）：

| 目录 | 站点 | 文件 | 行数 | 主要机制 |
|---|---|---|---|---|
| thermal | 210 | 160 | 90,352 | `proc_create` 187、`do_gettimeofday` 19 |
| base | 76 | 605 | 204,797 | `proc_create` 31 + 18、`do_gettimeofday` 20 |
| apusys | 71 | 252 | 60,056 | `debugfs` 赋值 39、`getnstimeofday` 9 |
| imgsensor | 52 | 392 | 375,919 | `do_gettimeofday` 34、`proc_create` 18 |
| connectivity | 44 | 883 | 759,989 | `proc_create` 26、`init_timer` 9、`access_ok` 5 |
| m4u | 34 | 52 | 33,046 | `proc_create_data` 31 |
| cameraisp | 30 | 73 | 140,968 | `proc_create` 30 |
| mdla | 28 | 16 | 6,473 | `debugfs` 赋值 28 |
| audio_ipi | 23 | 58 | 16,718 | `set_fs` 20 |
| video | 20 | 157 | 121,642 | `proc_create` 9、`set_fs` 6 |
| power/supply/mediatek | 17 | 82 | 98,301 | `proc_create` 14 |

> 注：B2 的 114 个站点 + B4 的 778 个站点 = **892**，而 §1 的 headline 是 **899**：差的 7 处是 `get_user_pages()`（签名两版相同、只需复核、不必须改）。即 **真正必须改的调用点 = 892**，899 是「必须动代码」的含余量口径。

> 与"全树口径"（不排其它 SoC：B1 6 / B2 5 / B3 42 / B4 61，B4 7,561 文件、4,528,109 行）相比，过滤后 B4 从 61 降到 41：另外 20 个目录（`btif, cam_cal, conn_md, devapc, elliptic, iommu, log_store, mddp, mu3phy, nfc, performance, pmic, ppm_v3, rt-regmap, sensor, sensors-1.0, smi, subpmic, twam, vdec_fmt, videocodec`）的已删站点**全部落在其它 SoC 子目录内**，因此在 MT6785 口径下退回 B2/B3；它们仍要整包搬，但**不必为 API 改造花时间**。

#### 2.3 跨模块耦合规模（决定"整包搬"而非"挑着搬"）

- `EXPORT_SYMBOL*` **2,798 处**；跨目录私有 include **11,117 处**（全树口径）。
- 因此 B3/B4 共 70 个目录只能作为整体移植，无法"按驱动裁片"。CONFIRMED（`gap_dirs.csv` 的 priv_hdr/exports 列）。

### 3. DTS 迁移面

#### 3.1 解析链与节点计数

| 链 | 文件数 | compatible 节点 | 备注 |
|---|---|---|---|
| 4.19 `arch/arm64/boot/dts/mediatek/mt6785.dts` | 9 | **701** | 含 `bat_setting/mt6785_battery_prop{,_dim2_ext,_table}.dtsi`、`v1/mt6359.dtsi`、`v1/mt6360{,_pd}.dtsi`、`cust_mt6785_msdc.dtsi`、`trusty.dtsi` |
| 4.14 `arch/arm64/boot/dts/mediatek/begonia.dts` | 6 | **24** | begonia.dts / begonia-mt6785.dtsi / xiaomi-mt6785-common.dtsi / cust_mt6785_touch_1080x2160.dtsi / novatek-nt36xxx-spi.dtsi / cust_mt6785_camera.dtsi |

合计 **725 个 compatible 节点**（4.19 链 701 + begonia 链 24），两条链各自全量参与分类；按 unique compatible 去重后为 **635** 个（CSV 里 14 行是同一 compatible 同时出现在两条链、节点数只记一次的统计口径差异，不影响下面的分链计数）。

#### 3.2 三类计数（严格口径，`logs/refsrc/gap_dts_strict.txt`）

| 类 | 含义 | unique | 节点 | 处理 |
|---|---|---|---|---|
| **A 能直搬** | 5.15 的 of_match/`of_device_is_compatible` 里能精确匹配 | 23 | **64** | 直接搬；其中 46 个是通用 DT 设施（`syscon` 18、`arm,cpu/idle-state/clock/pool/opp` 等），18 个是真实驱动匹配（sysirq 1、mt6765-spi 8、mt6577-uart 2、mt6577-uart-dma 1、mt8183-ufshci 1、mt8183-ufsphy 1、mtk-xhci 1、mtu3 1、generic-tphy-v2 1、goodix,gt1151 1） |
| **B 需重写 binding / 补 SoC 数据** | 5.15 有驱动，但无 mt6785 数据或 binding 语义不同 | 48 | **68** | 见 3.3 |
| **C 5.15 无对应驱动** | 5.15 全树无该 compatible 的驱动 | 564 | **593** | 随 B3/B4 目录整体搬；绑定可沿用，但驱动必须带过来 |

分链：4.19 链 A/B/C = 63/67/571；4.14 begonia 链 A/B/C = 1/1/22。

#### 3.3 B 类 68 节点明细（按子系统）

| 组 | unique | 节点 | B 的理由（5.15 证据） |
|---|---|---|---|
| smi / memory | 26 | 26 | `drivers/memory/mtk-smi.c` 存在，但 larb 表无 mt6785（`smi_larb0-11`、`smi_common`、`smi_common_ao`、`axi2acp_smi_common`、`fmem_smi`、`mm_vpu_m*_smi_common`） |
| iommu / smi-iommu | 11 | 14 | `drivers/iommu/mtk_iommu.c` of_match 仅 mt2712/mt6779/mt8167/mt8173/mt8183/mt8192-m4u；4.19 用 `mediatek,iommu_v0`（2 节点）+ `mm_iommu`/`vpu_iommu` 各 5 节点 |
| mmc / storage | 4 | 4 | `drivers/mmc/host/mtk-sd.c:597` 的 of_match 只有 mt6779-mmc，**无 mt6785-mmc**；4.19 `mt6785.dts:3257/:3269` 用 `mediatek,mt6785-mmc`，`:3252 msdc0_top` |
| i2c | 3 | 13 | `drivers/i2c/busses/i2c-mt65xx.c:410-416` of_match 无 mt6785（4.19 用 `mediatek,i2c` ×10、`i2c1_imm`、`i2c_common`） |
| mt6360 / pmic | 6 | 6 | 5.15 有 `mfd/mt6360-core.c:615`（`mediatek,mt6360`）、`power/supply/mt6360_charger.c`（`mt6360-chg`）、`usb/typec/tcpm/tcpci_mt6360.c`（`mt6360-tcpc`）、`regulator/mt6360-regulator.c`；**无** `leds/flash/leds-mt6360.c`，且 4.19 的 `mt6360_pmu_core/chg/fled/rgbled/adc` 五个 child 节点需按 upstream MFD cell 重写 |
| pinctrl | 2 | 2 | `drivers/pinctrl/mediatek/` 有 mt6765/mt6779，**无 mt6785**（4.19 `mt6785.dts:750`）；`usb_c_pinctrl` 同理 |
| 其它 | 3 | 3 | `md_auxadc`（`mt6577_auxadc.c` 无 mt6785）、`cmdq-bdg-test`（`mailbox/mtk-cmdq-mailbox.c` 有通用驱动）、`mt-cpufreq`（`cpufreq/mediatek-cpufreq.c:532-542` of_match 无 mt6785，`:561` 直接报 "Machine is not compatible with mtk-cpufreq"） |

#### 3.4 Lead 点名的四项 binding 实测

| 项 | 实测 | 证据 | 结论 |
|---|---|---|---|
| `interrupt-parent = <&sysirq>` | 5.15 **有** 对应驱动 | `drivers/irqchip/irq-mtk-sysirq.c:235 IRQCHIP_DECLARE(mtk_sysirq, "mediatek,mt6577-sysirq", mtk_sysirq_of_init)`；4.19 dts 用 `sysirq` 3 处，全在 `mt6785.dts` | 归 A（能直搬），CONFIRMED |
| `mtkfb` 私有 panel binding | 5.15 **完全不存在** | 5.15 全树 `mtkfb` 命中 0；显示只剩 `drivers/gpu/drm/mediatek` 26 文件/9,926 行（mt2701/mt8167/mt8173/mt8183 数据） | 归 C（21 节点：`mt6785.dts` 2 + `xiaomi-mt6785-common.dtsi` 19），CONFIRMED |
| `mediatek,mt8183-ufshci` | 5.15 **已有驱动** | `drivers/ufs/host/ufs-mediatek.c:45`；4.19 用 `mt6785.dts:3281`；UFS phy `mt8183-ufsphy` → `drivers/phy/mediatek/phy-mtk-ufs.c:205` | 归 A，但需给 ufs-mediatek 补 mt6785 的 ufshci version/quirk 数据 → 实际按 B 备料（LIKELY） |
| `mediatek,iommu_v0` vs 5.15 `mtk_iommu` | binding 语义不同，5.15 用 `mediatek,mtXXXX-m4u` + `mediatek,larb` | `drivers/iommu/mtk_iommu.c` of_match 无 mt6785；4.19 `mt6785.dts` 的 14 个 `mediatek,larb` 节点需改造成 upstream larb 描述 | 归 B（14+2 节点），CONFIRMED |

#### 3.5 构建机制缺口（会阻塞整条 DTB 流水线）

- 4.19/4.14 都用 `CONFIG_BUILD_ARM64_APPENDED_DTB_IMAGE=y` + `CONFIG_BUILD_ARM64_DTB_OVERLAY_IMAGE_NAMES="mediatek/rosemary"|"mediatek/begonia"`（`rosemary_defconfig:1-4`、`begonia_user_defconfig:654-655`）。
- 5.15 的 `scripts/Makefile.lib` 与 `arch/arm64/boot/dts/mediatek/Makefile` 对 `DTB_OVERLAY`/`APPENDED_DTB` **均 0 命中**（CONFIRMED）→ 该 Android/MTK 构建扩展必须自己补（估 3–5 人日，且影响所有设备树变体）。

### 4. 工作量估算

#### 4.1 子系统 × 文件 × 人日（粗表）

估算依据：① 该系统在 4.19 MT6785 范围内的文件/LOC（`logs/refsrc/gap_subsys*.txt`、`gap_tiers_scope.txt`）；② 已删 API 站点密度；③ 5.15 有没有可复用的上游对应实现（有 → 按"改造+接线"，无 → 按"整包搬"，注明）。人日按"1 人熟悉 MTK 私有框架、每天有效产出 300–800 行等效代码"折算，含调试与返工；**全部属 SPECULATION**，误差 ±50%。

| 子系统 | 4.19 MT6785 范围体量 | 5.15 可复用性 | 估算人日 |
|---|---|---|---|
| 显示（DDP/DSI + mtkfb + LCM 面板） | video 157 文件/121,642 行（`video/mt6785` 119/92,123）+ lcm 121/81,262 + ext_disp 27/10,000 ≈ **305 文件/212,904 行** | **零**（`mtkfb` 0 命中；DRM 无 mt6785；无 LCM 框架） | 90–150（必须从零写/重写） |
| 连接（connsys/WMT：WiFi/BT/FM/GPS） | connectivity 883 文件/**759,989 行**（wlan 483/583,828、gps 162/25,343、bt 47/32,423、fm 57/32,380、common 119/81,357、connfem 15/3,926） | **零**（5.15 `drivers/net/wireless/mediatek` 只有 mt76/mt7601u；`drivers/bluetooth/btmtk.c` 不存在） | 70–120（必须从零写/重写） |
| GPU（Mali-G76 kbase） | 4.14 `gpu_mali/mali_bifrost` 1,961 文件/728,951 行 | **零**（5.15 无 `drivers/gpu/arm`；panfrost 不支持 G76/0x908x） | 30–60（外部导入 + 适配，非自研） |
| 相机（imgsensor + cameraisp + cam_cal） | imgsensor 392/375,919 + cameraisp 73/140,968 + cam_cal | 部分（v4l2 框架在，MTK ISP 私有） | 80–140 |
| PMIC / 充电 / TypeC | pmic 228/**479,055** + typec 74/45,878 + upower_v2 + power/supply 82/98,301 ≈ 380 文件/620,000 行 | **较好**（mt6359 MFD+regulator+RTC+codec、mt6360 MFD/ADC/chg/reg/tcpc 上游已有；缺 leds-mt6360、无 mt6785-pwrap） | 50–90 |
| 电源管理（SPM/LPM/DVFS） | base 605/204,797（MT6785 范围）+ lpm 334/79,747（含其它 SoC 子目录） | 无（`mtk-scpsys`/thermal 无 mt6785） | 50–90 |
| 音频 | sound/soc/mediatek 375/264,611 + audio_ipi 58/16,718 + adsp 40/7,873（MT6785 范围） | 部分（`sound/soc/codecs/mt6359.c`、`mt6359-accdet.c` 上游有，机器驱动无 mt6785） | 40–70 |
| 触控/指纹 | input/touchscreen/mediatek 218/205,814（含 focaltech/goodix 多套） | 部分（`goodix.c:1390` 有 gt1151；begonia 用 focaltech `mediatek,ts_focal` 私有） | 40–70 |
| Modem（CCCI/ECCCI/CCMNI） | eccci 112/48,587 + ccmni + ccci_util | 无（CCCI 私有，需 MTK 5.15 分支） | 40–70 |
| 视频编解码 | videocodec 31/15,863 + vdec_fmt 8/1,935 + video/…/videox | 无（上游是 venus/vdec 私有） | 25–45 |
| 热管理 | thermal 160/90,352 | 无（`mtk_thermal` 无 mt6785） | 25–40 |
| 存储（eMMC/UFS） | MTK 主机控制器（`drivers/mmc/host/mtk-sd.c` 等）+ `scsi/ufs` 38/32,606；4.19 侧 eMMC/UFS 主要由 dts 描述，控制器驱动与上游同源 | **好**（mtk-sd 有 mt6779、ufs-mediatek 有 mt8183，补数据即可） | 12–22 |
| 核心基础设施（clk/pinctrl/irqchip/devapc/smi/iommu/pwrap） | `drivers/clk/mediatek` 241/143,176 + `drivers/pinctrl/mediatek` 55/60,546 + `drivers/irqchip`（含 MTK sysirq/cirq，全目录 98/33,342） | 部分（clk-mt6779/mt6765 在、`clk-mt6785.c` 不在；pinctrl mt6785 不在；pwrap 有 mt6873） | 30–60 |
| NFC | nfc 4/2,555 + `drivers/p73-spi`（4.14 有 4 个 SoC 目录）+ st21nfc | 无（`drivers/nfc/nxp-nci` 不匹配 P61/P73） | 10–20 |
| 传感器/杂项（sensors-1.0 等） | sensors-1.0 + sensor + log_store 等 ≈ 140 文件/60,000 行 | 部分（IIO 框架在，MTK 私有校准/工厂模式不在） | 20–35 |
| 构建/DTS/GKI 集成 | 725 dts 节点 + overlay 机制 + GKI ABI/KMI + 模块分组 | 无（DTB_OVERLAY 扩展缺失；GKI 5.15 模块列表需重写） | 25–45 |
| **机械 API 改造**（13 类，899 站点） | 340 文件 | — | 15–25 |
| **合计** | — | — | **≈ 650–1,150 人日（30–53 人月）** |

#### 4.2 三个"不可复用、必须从零写"的子系统

1. **显示**：5.15 完全没有 MTK fbdev（`mtkfb` 0 命中）也没有 LCM 面板框架；`drivers/gpu/drm/mediatek` 只覆盖到 mt8183，且 MT6785 的 DDP/DSI 必须新写 DRM bridge/panel 驱动或整体保留 mtkfb。证据：`mtkfb` 全树 0；`drm/mediatek` 26 文件；4.14 `video/mt6785/videox/mtkfb.c` 系列。
2. **连接（connsys/WMT 栈）**：5.15 无任何 mediatek 无线/蓝牙/连接子系统驱动（`drivers/net/wireless/mediatek` 只有 mt76 系列、无 `btmtk.c`、无 `drivers/misc/mediatek/connectivity`）。4.19 侧该子系统 883 文件/759,989 行、44 个已删站点，只能整体搬 + 对接 5.15 的 cfg80211/bluez。
3. **GPU（Mali-G76）**：5.15 无 kbase，panfrost 无 G76 GPU id（0x908x）支持。必须从 ARM 取 5.15 兼容的 kbase 导入并与 begonia 的 GPU 电源/时钟/thermal 节点对接。

> 备选第 4 个：**Modem（CCCI）**——私有度同样高，若 MTK 不为 MT6785 提供 5.15 分支，也需重写。

### 5. 不确定项与未取证（避免误用）

| 项 | 状态 | 说明 |
|---|---|---|
| 上表人日估算 | SPECULATION | 没有同类"MTK 4.19→GKI 5.15 全量移植"的公开工时基线；按 LOC 与 API 密度折算，±50% |
| MTK 是否有 MT6785 的 5.15 BSP 可用 | NOT_FOUND | 本任务禁止 git 网络操作，未检索厂商 5.15 分支；若存在（如某些 mt6853/mt6873 5.15 分支），工作量可下降 30–50% |
| `ufs-mediatek` 能否直接吃 MT6785 | LIKELY | binding 对得上（`mt8183-ufshci`），但需补 MT6785 的 version/limit 数据，未在硬件上验证 |
| mt6359 上游 regulator 表是否覆盖 begonia 的 12+ 路 LDO/BUCK | LIKELY | `drivers/regulator/mt6359-regulator.c` 用的是 `regulators` 子节点通用表，具体轨数需逐条比对（本轮未做） |
| `init_timer` 那 54 个死文件是否真的不参与编译 | LIKELY | 判据是"同目录 Makefile 未引用"；若通过上层 Makefile 的 `obj-y += dir/` 间接引用则仍会编译，需在真编译时确认（未做编译验证） |
| 899 站点里有多少是 `#if 0` 或死分支 | NOT_FOUND | 只剥离了整行注释，未做预处理求值 |
| DTS 里 C 类 593 节点是否全部必要 | NOT_FOUND | 例如 `trusty.dtsi` 的节点在 5.15 可能整段不需要；需在 begonia 板上逐项验收 |

### 6. 复现方式（全部本地，无网络）

```bash
## 脚本原件在 Windows 侧 D:\Project\REDMI\__wsl\refsrc\，WSL 内路径 /mnt/d/Project/REDMI/__wsl/refsrc/
## 统一执行方式（脚本带 CRLF，必须先 sed 去掉再跑）：
run() { wsl -d Ubuntu-24.04 -- bash -lc "sed 's/\r$//' /mnt/d/Project/REDMI/__wsl/refsrc/$1 > /tmp/x.py; python3 /tmp/x.py"; }

## 1) API 计数（4.19 MTK 子树，注释剥离）→ logs/refsrc/gap_counts_authoritative.txt
run 70_authoritative_counts.py
## 2) 范围过滤（排除 18 类其它 SoC 目录）→ logs/refsrc/gap_scope_filter.txt（899 vs 446）
run 81_scope_filter.py
## 3) 目录四档分级（过滤后）→ logs/refsrc/gap_tiers_scope.txt
run 82_tiers_scope.py
## 4) DTS 严格分类 → logs/refsrc/gap_dts_strict.txt / gap_dts_compat_final.csv
run 60_strict_classes.py
## 5) B 类清单 / binding 支撑 / SoC 覆盖 / 声明行
run 61_b_list.py ; run 50_binding_checks.py ; run 55_socdata.py ; run 54_extra_checks.py
```

### 7. 日志清单

| 文件 | 内容 |
|---|---|
| `logs/refsrc/gap_trees.txt` | 两棵树版本/哈希/规模校验 |
| `logs/refsrc/gap_counts_authoritative.txt` | 全树 API 计数（1,345 站点） |
| `logs/refsrc/gap_scope_filter.txt` | 作用域过滤（899 vs 446） |
| `logs/refsrc/gap_tiers_scope.txt` | 过滤后四档分级 + B3/B4 明细 |
| `logs/refsrc/gap_dts_strict.txt` | DTS 严格分类（A/B/C）+ A 类全表 |
| `logs/refsrc/gap_dts_compat_final.csv` | 635 个 compatible 的逐条分类与证据行 |
| `logs/refsrc/gap_decl_lines.txt` / `gap_more_decl.txt` / `gap_decl.txt` | 4.19/5.15 声明行对比 |
| `logs/refsrc/gap_samples.txt` | 调用点样本（文件:行） |
| `logs/refsrc/gap_bindings.txt` | 具体 binding 的 4.19 用量与 5.15 支撑 |
| `logs/refsrc/gap_socdata.txt` | 5.15 各驱动 of_match 的 SoC 覆盖面 |
| `logs/refsrc/gap_audio_misc.txt` | 音频/杂项上游覆盖 |
| `logs/refsrc/gap_timer_built.txt` | 计时器死代码判定（54/55 未编译） |
| `logs/refsrc/gap_subsys2.txt` / `gap_subsys3.txt` | 各子系统文件/LOC |
| `logs/refsrc/gap_dirs.csv` | 114 目录逐条统计 |

### 8. 给 Lead 的三个数字（摘要用）

1. **899** 个需动代码的 API 调用点（MT6785 可达范围，340 文件；其中 892 处真实失效、7 处仅需复核；若整树照搬则 1,345）。
2. **70** 个目录依赖 MTK 私有跨模块 API 必须整包搬（其中 41 个还要先重写 API 层）。
3. **68** 个 DTS 节点需重写 binding/补 SoC 数据（另有 593 节点 5.15 无对应驱动、64 节点可直接搬）。
<!-- C:END -->


## Part D — 交付索引、关键数字与验收证据（自动汇总）

> 本节由 `scripts/assemble_p0.py` 在每次重新汇编时**自动生成**，数字取自磁盘上真实文件，
> 不依赖任何进度文字。生成时间见文末。

### D.1 文档索引（行数 / 字节数由生成时实测）

| 文档 | 行数 | 字节 | 用途 |
|---|---|---|---|
| `docs/MT6785_DRIVER_PORTING_MATRIX.md` | 272 | 63,365 | 驱动移植矩阵 v2.1（45 子系统 × 11 列） |
| `docs/GKI_KMI_FEASIBILITY.md` | 677 | 65,028 | GKI 2.0 / KMI / Kleaf 可行性（六问全答） |
| `docs/BOOT_CHAIN_ANALYSIS.md` | 564 | 47,963 | 启动链静态分析（boot/dtbo/AVB/LK 实测） |
| `docs/P0_BOOT_PACKAGING_PLAN.md` | 448 | 32,466 | 离线 boot.img 打包流水线（P0.6） |
| `docs/E1_GKI_CONFIG_DIFF.md` | 234 | 18,926 | E1 配置差异量化（4.14 vs 5.15 GKI） |
| `docs/E2_VENDOR_MODULE_PREP.md` | 598 | 49,467 | E2 外部 vendor module 预研 + 实测 |
| `docs/P2_BRINGUP_PLAN.md` | 87 | 7,121 | E3 最小 bring-up 计划（S0–S6） |
| `docs/P0_RISK_REGISTER.md` | 45 | 14,134 | 风险登记册（R1–R26） |
| `docs/P1_SOURCE_IDENTITY.md` | 68 | 5,571 | P1 源码/工具链身份 |
| `docs/P1_BUILD_REPORT.md` | 137 | 10,634 | P1 构建报告（A1–A7） |
| `docs/P1_ARTIFACT_VERIFICATION.md` | 170 | 14,763 | P1 产物验证 + KMI 复算 |
| `docs/P1_REPRODUCIBILITY.md` | 160 | 13,438 | P1 可复现性实验与根因 |
| `docs/P1_BUILD_TROUBLESHOOTING.md` | 297 | 18,781 | P1 故障档案 F1–F14 |

### D.2 关键结论速查（每条都在对应文档里带文件:行号证据）

| # | 结论 | 关键数字 / 证据 | 出处 |
|---|---|---|---|
| 1 | 目标 GKI 身份 | tag `android14-5.15-2026-10_r1` = tag 对象 `d27d302768fb…effe8`；peeled commit `afaaa030ccf4…7ee7c`；`Makefile` = 5.15.216 "Trick or Treat" | `P1_SOURCE_IDENTITY.md` |
| 2 | MT6785 在 5.15 上游完全不存在 | 树内 `mt6785` 命中 0；`ARCH_MEDIATEK` 在 GKI 求值为 not set；`drivers/misc/mediatek` 整体不存在 | `GKI_KMI_FEASIBILITY.md` §2、矩阵 §1 |
| 3 | 唯一不受 `ARCH_MEDIATEK` 门控、可 `=m` 的 MTK 驱动 | `MMC_MTK`（`drivers/mmc/host/Kconfig:1013`） | `E1_GKI_CONFIG_DIFF.md` |
| 4 | KMI 契约 | 7,032 个符号；本地产物覆盖缺失 **0**，额外导出 236 | `P1_ARTIFACT_VERIFICATION.md` §4 |
| 5 | 标准 GKI 交付物能否被本机 bootloader 加载 | **不能**（header v3/v4 BLOCKED：LK 无 bootconfig / header_version 解析）；v2 + Image.gz + dtb 重打包 **LIKELY 可行** | `BOOT_CHAIN_ANALYSIS.md` §6 |
| 6 | 驱动矩阵 | v2.1：45 行 × 11 列，5.15 列全部真树 `[V]` | `MT6785_DRIVER_PORTING_MATRIX.md` |
| 7 | 配置可表达性 | 4.14 的 4,232 个条目里 76.30% 可原样表达；严格"开关一致" 55.69% | `E1_GKI_CONFIG_DIFF.md` §2 |
| 8 | 强制内建 / 必须新增补丁 | 1,027 个 bool 只能内建；523 个厂商符号 / 10 个功能簇无对应 | `E1_GKI_CONFIG_DIFF.md` §3–§4 |
| 9 | 4.19→5.15 代码缺口 | 899 个 API 迁移点（340 文件）、70 个目录依赖私有 API、68 个 DTS 节点需重写 binding | `Part C` |
| 10 | 外部模块机制 | `gki_probe.ko` 实测编译成功（18 s / 248,304 B / `undef_not_in_kmi=0`） | `E2_VENDOR_MODULE_PREP.md` §11 |
| 11 | 离线打包 | mkbootimg v2 空跑复刻现役 19/19 header 字段，`original_image_size` 21,460,992 B 完全相等 | `P0_BOOT_PACKAGING_PLAN.md` |
| 12 | boot 分区容量 | 64 MiB 分区，现役占 21,460,992 B，余量 45,647,872 B；GKI Image 30–55 MiB 各档（gzip）均可容纳 | `P0_BOOT_PACKAGING_PLAN.md` §3 |

### D.3 与 P1 的衔接（P1 已独立验收）

- 本机能真正编译目标 tag：**是**（thin-LTO，`artifacts/dist_thin/`，`Image` 38,246,912 B）。
- 官方口径 full-LTO：**BLOCKED**（15 GiB 内存，链接期 Error 137；见风险 R23 与 `P1_BUILD_TROUBLESHOOTING.md` F11/F13）。
- P1 的验证结果反向支撑 P0 结论：KMI 缺失 0 说明"标准 GKI 的符号面是完整且可计算的"；
  而 MTK 私有驱动在 KMI 与官方厂商清单中均 0 命中，说明"缺的不是符号，是驱动本体"。

生成时间：2026-11-13 00:54:55
