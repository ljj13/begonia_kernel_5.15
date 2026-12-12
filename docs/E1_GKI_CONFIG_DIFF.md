> 状态：**E1 交付（v1，2026-11-12）**——4.14 现役 defconfig（SuzaKu V2，`begonia_user_defconfig`）与 5.15 GKI（`android14-5.15-2026-10_r1`）的**配置级**差异分类、10 个高风险符号取证、fragment 可行性设计与结论。作者：suzaku-audit（task-9）。所有 4.14 断言均带 `文件:行`；所有 5.15 断言均来自真树 `sources/gki/common`（commit `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`）或该树的 kconfig 求值产物。
>
> 证据等级：**[V]** 真树读到 文件/符号/求值结果；**[I]** 间接推断（未直接读到）；**[S]** 技术推测；**[X]** 明确不存在。

## 0. 摘要（先给四个关键数字）

| 指标 | 值 | 口径 |
|---|---|---|
| **七类计数** | ①508 / ②2,719 / ③2 / ④470 / ⑤523 / ⑥0 / ⑦3+7 | 分母 **4,232**（唯一符号）；⑦拆两桶：⑦a 政策硬冲突 3、⑦b GKI 更严 7 |
| **可原样表达比例** | **76.30%（3,229/4,232）** | M1：5.15 Kconfig 里存在同名符号；严格「打开状态也一致」只有 **55.69%（905/1,625）**（M2） |
| **强制内建项数** | **1,027** | ②类里 5.15 定义为 bool 的符号（只能内建，不能做成 fragment 里的 `=m`） |
| **必须新增补丁的功能数** | **523 个符号 / 10 个功能簇** | ⑤纯厂商（5.15 无对应符号）；功能簇＝显示、IOMMU/m4u、SMI、充电/电量、无线连接、相机、音频 AFE、modem、TEE、sensorhub |

一句话结论：**4.14 现役配置中有 76.3% 的符号在 5.15 有对应物，但真正能「原样表达」的只有 55.7%；而 MTK 这块的约束不在符号层面，在一个 bool——`ARCH_MEDIATEK`**（5.15 GKI 求值后为 not set，见 §4）。

## 1. 口径与可复现命令

### 1.1 分母：4,227 还是 4,232

| 口径 | 数字 | 命令 |
|---|---|---|
| Lead 报告值 | 4,227 | 严格 `^\s*(# )?CONFIG_\w+` + 行尾锚定（漏掉 5 条行尾带注释的条目） |
| **本次采用** | **4,234 条目行 → 4,232 唯一符号** | `grep -cE '^(# )?CONFIG_[A-Z0-9_]+[= ]' arch/arm64/configs/begonia_user_defconfig` |
| 差额来源 | 5 条 | `begonia_user_defconfig:5283-5288` 的 `# CONFIG_KSU_SUSFS_* is not set  # dbg7: mount hooks off`（行尾注释导致 `$` 锚定失配） |
| 重复符号 | 2 个 | `CONFIG_KALLSYMS_ALL`、`CONFIG_TMPFS_XATTR` 在 defconfig 里各出现两次 |

```bash
# 复现分母（4.14 侧）
D=/home/Fog/susfs/ksrc/arch/arm64/configs/begonia_user_defconfig
grep -cE '^CONFIG_[A-Z0-9_]+='            $D    # 1625
grep -cE '^# CONFIG_[A-Z0-9_]+ is not set' $D    # 2609   -> 4234 条目行
grep -oE '^(# )?CONFIG_[A-Z0-9_]+' $D | sed 's/^# //' | sort -u | wc -l   # 4232 唯一
```

### 1.2 「MEDIATEK 前缀 489」的口径澄清

Lead 记的 489 与本次 469 的差异来自不同正则，六个口径都给出（4.14 侧）：

| 口径 | 计数 | 说明 |
|---|---|---|
| `^(# )?CONFIG_(MTK\|MEDIATEK)` | **469** | 本次采用的「MTK 前缀」口径 |
| 仅 `=...` 行 | 208 | 其中 `=y` 208、`=m` **0** |
| 名称任意位置含 `MTK`/`MEDIATEK` | 527 | 会带进 `USB_MTK_*`、`MTK_...` 之外的混入 |
| `CONFIG_MEDIATEK` 长写 | 6 | |
| 含 MTK/MEDIATEK 且 `=` 行 | 235 | |
| `CONFIG_MTK_` 开头 | 463 | |

**关键事实**：4.14 现役配置里 MTK 前缀的 `=m` 条目是 **0**（全 `=y` 或未设）⇒ **本 SoC 从没有「厂商模块化」先例**，fragment 机制要从零建立。

### 1.3 5.15 侧基线

| 项 | 值 | 证据 |
|---|---|---|
| 真树 | `sources/gki/common`，`describe`=`android14-5.15-2026-10_r1` | `git describe` |
| commit | `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c` | tag `d27d302…` 的 peeled commit |
| 版本 | 5.15.216 "Trick or Treat" | `Makefile:1-5` |
| `gki_defconfig` | 743 行 / 19,065 B；与树内 `arch/arm64/configs/gki_defconfig` **完全一致** | `diff` 无输出 |
| 其中 MEDIATEK 命中 | **仅 1 行** `:375 # CONFIG_WLAN_VENDOR_MEDIATEK is not set` | `grep -in 'mediatek' arch/arm64/configs/gki_defconfig` |
| **求值产物** | `/tmp/gki_res/.config`（`make ARCH=arm64 O=/tmp/gki_res gki_defconfig`）：190,108 B、5,597 条 CONFIG 行（y=1,859 / m=60 / notset=3,569） | s31 日志 |
| 5.15 全树 MTK 相关 Kconfig 符号 | **83 个**，GKI 一个都没开 | `/tmp/e1/ksym515.tsv` |

**为什么必须求值**：`gki_defconfig` 只有 743 行，但大量子系统靠 `Kconfig` 的 `select` 生效（`arch/arm64/Kconfig:109 select ARM_GIC_V3`、`:110 select ARM_GIC_V3_ITS if PCI`、`:114 select COMMON_CLK`、`:226 select POWER_SUPPLY`、`drivers/gpu/drm/Kconfig:14 select I2C`）。**纯文本口径会把 `I2C`/`PINCTRL`/`COMMON_CLK`/`POWER_SUPPLY`/`LEDS_CLASS` 全判成「未开」，实际求值是 `=y`。**

## 2. 七类分类（分母 4,232）

| 类 | 定义 | 计数 | 占比 | 子拆分 |
|---|---|---|---|---|
| **①** | 5.15 原生已有 **且 GKI 已开** | **508** | 12.00% | 4.14 侧 `=y` 301 / 值型 12 / 显式 off 195 |
| **②** | 5.15 原生已有 **但 GKI 未开** | **2,719** | 64.25% | 4.14 侧 `=y` 809 / 值型 51 / off 1,859 |
| **③** | 符号已改名/合并 | **2** | 0.05% | `CONFIG_ION`、`CONFIG_MTK_ION` → `DMABUF_HEAPS`/`UDMABUF`（无 1:1 对应，见 §3.10） |
| **④** | 5.15 已删除/废弃 | **470** | 11.11% | `=y` 172 / 值型 31 / off 267 |
| **⑤** | 纯厂商（5.15 树无此符号） | **523** | 12.36% | `=y` 218 / 值型 23 / off 282 |
| **⑥** | 需额外补丁才有对应功能 | **0** | 0 | 本口径下并入 ⑤（凡是「有符号但要打补丁」的，都落在 ②/⑦b；见 §5 说明） |
| **⑦a** | 与 GKI 政策**直接冲突** | **3** | 0.07% | `CONFIG_KSU`、`CONFIG_KSU_DEBUG`、`CONFIG_KSU_SUSFS`（GKI 明令禁止非上游模块注入） |
| **⑦b** | GKI **比 4.14 更严**（4.14 关闭/GKI 强制开） | **7** | 0.17% | `=y` 3：`MODVERSIONS`、`KALLSYMS_ALL`、`ANDROID_VENDOR_HOOKS`；4.14 off 4：`MODULE_SIG`、`LTO_CLANG`、`INIT_ON_ALLOC_DEFAULT_ON`、`KPROBES` |
| 合计 | | **4,232** | 100% | 508+2719+2+470+523+0+3+7 = 4,232 ✔ |

### 2.1 ②类的可模块化程度（决定 fragment 能写多少）

| 类型 | 计数 | 含义 |
|---|---|---|
| tristate | **1,641** | 可写成 `=m`（放进 fragment） |
| **bool** | **1,027** | **只能内建**（`=y` 或不做），fragment 无法把它变成模块 |
| 值型（`=n`/数字） | 50 | 只能改内核自身配置 |
| select 被动项 | 1 | 由别的符号带出，不能单独写 |

其中「4.14 明确 `=y`/`=m` 且 5.15 为 tristate」的**真实片段候选 = 285 项**：drivers 125、net 57、crypto 51、lib 21、sound 14、fs 11、arch 3、block 2、init 1。

### 2.2 ①/②类的顶层目录分布（bool 项，必须内建）

drivers 339、arch 161、lib 102、kernel 93、init 92、net 81、fs 49、security 32、mm 31、sound 17、block 11、crypto 7、usr 6、certs 4、scripts 2。

### 2.3 ⑤类纯厂商的 8 个前缀族

| 前缀 | 计数 |
|---|---|
| `MTK_` | 456 |
| `CUSTOM_KERNEL_` | 25 |
| `MICROTRUST` | 14 |
| `KSU` | 13 |
| `MT6360` | 6 |
| `MEDIATEK_` | 5 |
| `XIAOMI` | 3 |
| `TRUSTONIC` | 1 |

MEDIATEK 前缀 469 个的归属：⑤ **461** + ② 7 + ③ 1（= 469）。

## 3. 十个高风险符号逐个取证

| # | 符号 | 4.14（文件:行 / 值） | 5.15 定义（文件:行 / 类型 / 值） | 归类 |
|---|---|---|---|---|
| 1 | `MTK_M4U` | `defcfg:1673` `=y`；`drivers/misc/mediatek/m4u/Kconfig:1 config MTK_M4U default y` | **全树零命中**（无 Kconfig 定义、无文件提及）[X] | ⑤ |
| 2 | `MTK_IOMMU_V2` | `defcfg:4006` 未设（故 `drivers/iommu/mtk_iommu_v2.c:4712` 不编译） | **零命中**；5.15 只有 `MTK_IOMMU`（`drivers/iommu/Kconfig:414` tristate）与 `MTK_IOMMU_V1`（`:429`）[X/V] | ④ |
| 3 | `MTK_CHARGER_BEGONIA` | `defcfg:2619` `=y`；`drivers/power/supply/mediatek/Makefile:45` | **零命中**；5.15 只有 `drivers/power/supply/mt6360_charger.c` [X/V] | ⑤ |
| 4 | `MTK_COMBO_CHIP_CONSYS_6785` | `defcfg:1551` `=y`、`MTK_COMBO_CHIP="CONSYS_6785"` `:1557` | **零命中**（5.15 无 `connectivity/`、无 `btif`/`conn_md`）[X/V] | ⑤ |
| 5 | `MIHW` | **4.14 也未启用**（`defcfg` grep 命中 0；`drivers/Makefile:190`、`init/Kconfig:307` 有定义；`stock_defconfig:52` 为 y） | **零命中** [X] | ⑤（且现役内核本就没编） |
| 6 | `ANDROID_VENDOR_HOOKS` | `defcfg:238` `=y` | `drivers/android/Kconfig:68` **bool**；GKI `=y`（`gki_defconfig:596`；求值后仍 y） | ①（一致） |
| 7 | `EROFS_FS_ZIP` / `LZ4HC` | `defcfg:4453` `=y` / **`EROFS_FS_LZ4HC` 两侧都不存在** | `fs/erofs/Kconfig:76` **bool**，`select LZ4_DECOMPRESS`，**default y**；GKI 未列但求值 **=y**（`.config:6224`）[V] | ① |
| 8 | `F2FS_FS_COMPRESSION` | `defcfg:4503` **未设** ⇒ 4.14 不可用 f2fs 压缩 | `fs/f2fs/Kconfig:95` **bool**；GKI `=y`（`gki_defconfig:605`、`.config:6088`）[V] | ⑦b/①（反向：5.15 更强） |
| 9 | `SCHED_PSI` / `PSI` | `SCHED_PSI` **不存在**；`PSI` `defcfg:113` `=y`（`init/Kconfig:496`） | `SCHED_PSI` **不存在**；`PSI` `init/Kconfig:634` **bool**，GKI `=y`（`:13`、求值 y）[V] | ①（`SCHED_PSI` 是误记，7 个 defconfig 条目里无此符号） |
| 10 | `BINDER_FREEZE` / `MTK_FB` | `BINDER_FREEZE` **不是 Kconfig 符号**（是 uapi ioctl：`include/uapi/linux/android/binder.h` `_IOW('b',14,…)`；`binder.c:5976/6024`）；`MTK_FB` `defcfg:1423` `=y` | 5.15 `BINDER_FREEZE` 同为 uapi ioctl（`binder.h:303`、`binder.c:5770/5969/6017`）⇒ **恒开、无需配置**；`MTK_FB` **零命中** [X/V] | ioctl 恒开 / ⑤ |

**小结**：10 组里 **6 组在 5.15 完全不存在**（`MTK_M4U`/`MTK_IOMMU_V2`/`MTK_CHARGER_BEGONIA`/`MTK_COMBO_CHIP_CONSYS_6785`/`MIHW`/`MTK_FB`），**2 组是「本来就是恒开」**（`BINDER_FREEZE`、`EROFS_FS_ZIP` default y），**1 组符号名记错**（`SCHED_PSI`→`PSI`），**1 组方向反转**（`F2FS_FS_COMPRESSION` 4.14 未开、5.15 强制开）。

## 4. 关键发现：`ARCH_MEDIATEK` 是总开关

| 事实 | 证据 |
|---|---|
| `ARCH_MEDIATEK` 在 **arm64** 也有定义 | `arch/arm64/Kconfig.platforms:158` `bool "MediaTek SoC Family"`，`select ARM_GIC`/`PINCTRL`/`MTK_TIMER` |
| GKI 求值结果 | `/tmp/gki_res/.config:335 # CONFIG_ARCH_MEDIATEK is not set` |
| 受它门控的子系统 | `MTK_IOMMU`（`drivers/iommu/Kconfig:414`）、`MTK_THERMAL`（`drivers/thermal/Kconfig:404`）、`COMMON_CLK_MT6779`（`drivers/clk/mediatek/Kconfig:206`）、`PINCTRL_MT6779`（`drivers/pinctrl/mediatek/Kconfig:97`）、`SCSI_UFS_MEDIATEK`（`drivers/ufs/host/Kconfig:71`）、`irq-mtk-sysirq`/`irq-mtk-cirq`（`drivers/irqchip/Makefile:71`，无独立符号） |
| **唯一不受它门控的 MTK 驱动** | `MMC_MTK`（`drivers/mmc/host/Kconfig:1013`，`depends on HAS_DMA` + `COMMON_CLK`，`select REGULATOR` + `MMC_CQHCI`；GKI 里 `COMMON_CLK=y` 满足） |

**语义差别（重要）**：这些符号在求值后的 `.config` 里**不是 `# ... is not set`，而是根本不存在**——Kconfig 认为「依赖不满足，符号不可见」。所以「GKI 未开」这个说法对这些项是错的，正确说法是「GKI 下不可表达」。

⇒ 结论：**纯 GKI 2.0 不可能承载 MT6785 的 clk/pinctrl/IOMMU/thermal/UFS/sysirq**。要么打开 `ARCH_MEDIATEK`（＝改内核镜像，变成非标准 GKI），要么这六类全部放弃。这是配置层面最硬的一条。

## 5. GKI fragment 设计

### 5.1 官方入口

5.15 的 `build.config.gki.aarch64`（`:24`）末尾有：

```sh
if [ -n "${GKI_BUILD_CONFIG_FRAGMENT}" ]; then source ${GKI_BUILD_CONFIG_FRAGMENT}; fi
```

即 Kleaf 允许通过 `GKI_BUILD_CONFIG_FRAGMENT` 叠加片段，最终仍然是「一份内核镜像 + 可选 DLKM」。**但片段只能改 Kconfig 值，不能把 bool 变成模块，也不能让「依赖不满足而不可见」的符号出现。**

### 5.2 可写进片段的（`ARCH_MEDIATEK=y` 前提下的 tristate）

```text
# begonia-gki-5.15.fragment   —— 「非标准 GKI」路线（打开 ARCH_MEDIATEK）
CONFIG_ARCH_MEDIATEK=y              # bool，必须内建：总开关，连带 ARM_GIC/PINCTRL/MTK_TIMER
CONFIG_MTK_SMI=m                    # MTK_IOMMU 的 select 依赖
CONFIG_MTK_IOMMU=m                  # drivers/iommu/Kconfig:414（无 mt6785 larb 表，需补）
CONFIG_MTK_THERMAL=m                # drivers/thermal/Kconfig:404
CONFIG_COMMON_CLK_MT6779=m          # 近亲 SoC，MT6785 需另写 clk-mt6785
CONFIG_PINCTRL_MT6779=m             # 近亲 SoC，MT6785 需另写 pinctrl-mt6785
CONFIG_MTK_PMIC_WRAP=m              # PMIC wrap（依赖 ARCH_MEDIATEK）
CONFIG_REGULATOR_MT6359=m           # 4.14 有、5.15 有
CONFIG_SND_SOC_MT6359=m             # codec（另有 mt6359-accdet）
CONFIG_SND_SOC_MEDIATEK=m           # AFE 框架（无 mt6785 机器驱动）
CONFIG_SCSI_UFS_MEDIATEK=m          # 需 ARCH_MEDIATEK
CONFIG_TYPEC_TCPM=m
CONFIG_TYPEC_TCPCI=m
CONFIG_TYPEC_TCPCI_MT6360=m         # 5.15 新增，4.14 没有
CONFIG_SERIAL_8250_MT6577=m         # UART（MTK 8250 变体）
CONFIG_MEDIATEK_MT6577_AUXADC=m
CONFIG_MTK_CMDQ=m / CONFIG_MTK_CMDQ_MBOX=m
CONFIG_MTK_DEVAPC=m
```

### 5.3 **不依赖** `ARCH_MEDIATEK`、纯 GKI 也能写的（仅 2 个有意义的）

```text
CONFIG_MMC_MTK=m        # depends HAS_DMA + COMMON_CLK（GKI 均 y）⇒ 真·可插拔 eMMC（需另补 MT6785 特性）
CONFIG_PHY_MTK_TPHY=m   # USB3 PHY 族（compatible 到 mt8173/mt8195，MT6785 需加串）
```

### 5.4 片段里**写不进去**的项

| 类别 | 符号/子系统 | 原因 |
|---|---|---|
| 5.15 根本不存在（写进去 kconfig 会警告并忽略） | `MTK_M4U`、`MTK_IOMMU_V2`、`MTK_CHARGER_BEGONIA`、`MTK_COMBO_CHIP_CONSYS_6785`、`MIHW`+`MILLET_*`、`MTK_FB`、`MTK_LCM`+`CUSTOM_KERNEL_LCM`、`MTK_GPU_*`(mali kbase)、`MTK_SYSIRQ`、`MTK_ION` | 5.15 无定义（§3、§2.3） |
| 只能内建、不能 `=m` 的 **bool** | `ARCH_MEDIATEK`、`EROFS_FS`/`EROFS_FS_ZIP`/`PCPU_KTHREAD`、`F2FS_FS_COMPRESSION`、`ANDROID_VENDOR_HOOKS`、`PSI`、`KALLSYMS_ALL`、`MODULE_SIG`/`MODVERSIONS`、`DM_VERITY`、`ASHMEM`、`DMABUF_HEAPS` | Kconfig 定义为 bool（② 类共 **1,027** 项） |
| 依赖不满足而不可见 | 未打开 `ARCH_MEDIATEK` 时的 `MTK_IOMMU`/`MTK_THERMAL`/`COMMON_CLK_MT6779`/`PINCTRL_MT6779`/`SCSI_UFS_MEDIATEK`/`USB_MTU3`/`USB_XHCI_MTK`/`SND_SOC_MEDIATEK`/`VIDEO_MEDIATEK_VCODEC`/`MTK_PMIC_WRAP`/`MTK_SMI`/`EINT_MTK`/`PINCTRL_MTK_V2`/`SPI_MT65XX`/`SERIAL_8250_MT6577`（共 **73** 项） | 依赖 `ARCH_MEDIATEK` 等未满足 |
| 政策禁止 | `CONFIG_KSU`、`KSU_SUSFS`（⑦a 3 项） | 非上游模块、改内核安全模型 |

### 5.5 片段治理建议（写进 P2）

1. 片段分两级：`fragment.gki-mtk-common`（只放 §5.3 这类真可插拔项 + `ARCH_MEDIATEK` 决策项）、`fragment.begonia`（放 per-device 的 `=y` 启动项）。
2. 每个片段行后标注来源，便于 `make defconfig` 变更时审计。
3. 片段不能替代 DTS：`mt6785.dts`+`begonia*` 仍必须作为外部 DTB/DTBO 提供（4.14 是 `APPENDED_DTB_IMAGE_NAMES="mediatek/mt6785"` + `DTB_OVERLAY_IMAGE_NAMES="mediatek/begonia"`）。

## 6. 结论页

**一句话回答「4.14 现役配置有多少比例在 5.15 可原样表达」**：
> 以 4,232 个唯一符号为分母，**3,229 个（76.30%）在 5.15 Kconfig 里有同名对应物**；但「打开状态也一致」的只有 905/1,625 = **55.69%**，另有 212/1,625（13.05%）在 5.15 有符号而 GKI 未开（可尝试 fragment），522/1,625（32.12%）在 GKI 下**不可见或已删**。实际命令：`grep -oE '^(# )?CONFIG_[A-Z0-9_]+' $D | sed 's/^# //' | sort -u` 与 `/tmp/e1/ksym515.tsv`（18,997 条 5.15 定义）交叉。

### 6.1 进 P2 前必须解决的 5 个配置级阻断项

| # | 阻断项 | 证据 | 影响 |
|---|---|---|---|
| **B-1** | **`ARCH_MEDIATEK` 在 GKI 里不可见**（bool 且 not set），导致 73 个 MTK 符号「依赖不满足而不可见」 | `/tmp/gki_res/.config:335`；`arch/arm64/Kconfig.platforms:158` | clk/pinctrl/IOMMU/thermal/UFS/sysirq 全部无法以模块形态进 GKI ⇒ 必须决定「非标准 GKI」 |
| **B-2** | **显示栈在 5.15 无任何对应符号**（`MTK_FB`/`MTK_LCM`/`CUSTOM_KERNEL_LCM` 全零命中，DRM 侧无 mt6785） | §3 #10；`grep -ril mt6785` = 0 | bring-up 的第二个里程碑（点亮）没有可复用配置路径，只能新写驱动 |
| **B-3** | **1,027 个 bool 只能内建**，其中 drivers 339 + sound 17 与设备直接相关 | §2.1/§2.2 | fragment 无法承载，必须承认「改内核」；这也解释了为什么 4.14 全配置 `=m` 为 0 |
| **B-4** | **厂商私有 523 符号**无 5.15 对应（显示/IOMMU/SMI/充电/连接/相机/AFE/modem/TEE/sensorhub 十簇） | §2.3 | 需要选择「重写」或「整簇 vendor 化」；重写量 = 4.14 树 138 个 `drivers/misc/mediatek` 条目的大部分 |
| **B-5** | **GKI 强制项与 4.14 相反**：`CFI_CLANG`/`LTO_CLANG_FULL`/`SHADOW_CALL_STACK`/`MODULE_SIG`/`MODVERSIONS` 4.14 全未开 | `gki_defconfig:103-111`；4.14 `defcfg` 无这些项 | 所有 vendor `.ko` 必须按 GKI 工具链/签名链重建，且 4.14 的 `manual hook`（KSU/SUSFS/Millet 共 16 个 `android_vh_*`）在 5.15 只有 5 个 binder hook 存在 ⇒ 需自加 |

### 6.2 与矩阵（`docs/MT6785_DRIVER_PORTING_MATRIX.md` v2.1）的对应

- 矩阵 #2/#3/#4/#27/#39 的「5.15 状态」列由本条 B-1 一次性解释；
- 矩阵 #7 的「唯一可 `=m`」结论 = §5.3；
- 矩阵 #10 的「极高风险」= 本条 B-2；
- 矩阵 #35 的「vendor hooks 324 vs 16」= 本条 B-5。

## 7. 证据与日志索引

| 文件 | 内容 |
|---|---|
| `logs/suzaku/23_e1_prep.txt` | 素材点检：区间常量、行数/大小、Kconfig 符号索引构建 |
| `logs/suzaku/24_e1_classify.txt` | 首轮七分类（分母 4,229）+ 10 符号首轮取证 |
| `logs/suzaku/25_e1_verify.txt` | 5.15 全树符号验证（erofs/f2fs/vendor_hooks/PSI 等原文） |
| `logs/suzaku/26_e1_reconcile.txt` | 口径核对：4,234/4,232/4,227、MEDIATEK 六口径 |
| `logs/suzaku/27_tree_integrity.txt` | 树完整性：73,923 文件、Kconfig 合并 18,997 定义、B4 抽样复查 |
| `logs/suzaku/28_e1_final.txt` | 终版七分类（分母 4,232）、B2 类型细分、B5 前缀族、片段候选 285 |
| `logs/suzaku/30_gki_kconfig.txt` | `gki_defconfig` 与树内文件一致性 + select 生效链 |
| `logs/suzaku/31_gki_resolve.txt` | host kconfig 求解产物（`/tmp/gki_res/.config`）关键值 |
| `logs/suzaku/32_e1_metrics.txt` | 交叉表（4.14 状态 × GKI 求值）、M1–M4 指标、73 项不可见清单 |
| `logs/suzaku/34_last_evidence.txt`、`35_v215check.txt` | 真树复核（erofs magic/feature、irqchip sysirq、ARCH_MEDIATEK、MTK 驱动清单） |
| `/tmp/e1/ksym515.tsv` | 5.15 全树 Kconfig 符号索引（name/file/line/type） |
| `/tmp/e1/e1_final.tsv` | 4,232 个符号的逐条分类结果（name/bucket/414_state/515_state/type/file） |
