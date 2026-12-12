# SuzaKu V2（4.14 现役内核树）源码级审计

> **0 状态行**
> 审计对象：`/home/Fog/susfs/ksrc`（HEAD `0d2ec0ae973ec500b559e282fcafb544d295ba5d`，分支 `susfs-work`，脏工作树 48 项）。
> 审计方式：只读读码（未修改、未编译、未 checkout）。**下文中所有相对路径均以 `ksrc/` 为根**，行号取自该 HEAD 工作树快照。
> 结论等级：**CONFIRMED**（树内直接证据）/ **LIKELY**（间接或需实机佐证）/ **SPECULATION**（无树内证据）/ **NOT_FOUND**（树内不存在）。
> 一句话结论：**这是一棵「MTK 4.14.356 + Xiaomi begonia vendor 深度定制 + GKI vendor-hooks 回移植 + 手工 hook 式 KernelSU/SUSFS」的整机内核**；其 KSU/SUSFS 版本（KernelSU v0.9.5 / SUSFS v1.5.5）与公告所称（ReSukiSU 4.1.0 / SUSFS 2.2.0）**不一致**，见 §5.6。GKI 移植时，Android 侧（binder/PSI/EROFS/vendor hooks）可大量复用思路，驱动侧（m4u/iommu、mtkfb、consys、charger、lcm、imgsensor）几乎全部需要重写。

---

## 1 树元信息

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

## 2 版本与配置基线

### 2.1 内核版本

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

### 2.2 defconfig 三份对照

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

### 2.3 KSU / SUSFS 配置块（未提交的手工块）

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

## 3 设备树与硬件节点清单

### 3.1 结构与构建关系（关键）

- `arch/arm64/boot/dts/mediatek/begonia.dts` 仅 **20 行**：`:15 #include "mediatek/begonia-mt6785.dtsi"`、`:18 model = "BEGONIA"`、`:19 compatible = "mediatek,MT6785"`。
- `xiaomi-mt6785-common.dtsi:14-15` 声明 `/dts-v1/;` + **`/plugin/;`** → 这是 **DTBO overlay**，不是完整 dts。
- 构建关系由 defconfig 直接指定（见 §4.4）：基 DTB = `mediatek/mt6785`（`CONFIG_BUILD_ARM64_APPENDED_DTB_IMAGE_NAMES`），板级 overlay = `mediatek/begonia`（`CONFIG_BUILD_ARM64_DTB_OVERLAY_IMAGE_NAMES`），最终产出 `Image.gz-dtb` + `begonia.dtbo`。
- 因此 `mt6785.dts`（5654 行）是 SoC 基座，`begonia-mt6785.dtsi`（218 行）+ `xiaomi-mt6785-common.dtsi`（548 行）+ `cust_*` 是机型 overlay。

### 3.2 文件清单（begonia 相关）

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

### 3.3 关键硬件节点与 compatible（全部带行号，均在 `mt6785.dts` 或注明文件）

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

## 4 逐子系统审计

> 表格列：子系统 → 4.14 实现（文件:行号/符号） → 关键 config → 移植备注（GKI 5.15 视角）。

### 4.1 内核版本

| 项 | 内容 |
|---|---|
| 实现 | `Makefile:2-6`；`scripts/setlocalversion`（`Makefile:1252`）；defconfig `:51` |
| config | `CONFIG_LOCALVERSION`、`CONFIG_LOCALVERSION_AUTO` |
| 备注 | 4.14.356-openela-rc1 是 **OpenELA LTS 分支**（社区维护版），不是 AOSP android-4.14 主线；GKI 侧不存在对应物，版本号体系需整体替换到 5.15. **CONFIRMED** |

### 4.2 defconfig

见 §2.2、§2.3。要点：三份 defconfig 同源，差异集中在 fs（EROFS/F2FS）、调试（DEBUG_INFO 关）、签名（KALLSYMS_ALL）、调度（IRQ_SBALANCE）与 **KSU/SUSFS 手工块**（`:5277-5295`）。

### 4.3 设备树

见 §3。要点：**SoC dts + 机型 DTBO 两段式**，`begonia` 只是 overlay（517 行 overlay 之上是 5654 行 SoC 基座）；跨厂器件（`qcom,smb1351-charger`、`qcom,nq-nci`）说明这棵树的 dts 是小米内部多平台拼装件。

### 4.4 启动与镜像构建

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

### 4.5 电源 / PMIC / 充电

| 项 | 内容 |
|---|---|
| 实现 | `drivers/soc/mediatek/mtk-pmic-wrap.c`（`:1098 mt6785_regs`、`:3778 pwrap_mt6785`、`:3934 {"mediatek,mt6785-pwrap"}`）；`drivers/misc/mediatek/pmic/*`、`drivers/misc/mediatek/pmic_wrap/*`、`drivers/misc/mediatek/subpmic/*`、`drivers/misc/mediatek/typec/*`；充电主驱动 `drivers/power/supply/mediatek/charger_begonia/mtk_charger.c:3899 {"mediatek,charger"}`、`.../charger_begonia/mtk_chg_type_det.c:861 {"mediatek,mt-charger"}` |
| config | **`CONFIG_MTK_CHARGER=y`**(`:2625`) + **`CONFIG_MTK_CHARGER_BEGONIA=y`**(`:2619`)、`MEDIATEK_SOLUTION=y`、`MTK_GAUGE_VERSION=30`、`MTK_USB_TYPEC=y`(`:1801`)、`MTK_TYPEC_WATER_DETECT=y`(`:1806`)、`MTK_TYPEC_WATER_DETECT_BY_PCB=y`(`:1807`) |
| 驱动选择机制 | `drivers/power/supply/mediatek/Makefile`：`:39-47` 按 `CONFIG_MTK_CHARGER_{BOMB,CEZANNE,CANNON,BEGONIA}` 选目录，`charger_begonia/` 是 **机型专属分支**（`:45`） |
| 备注 | 三套并存的电源栈：main PMIC（mt6359）+ sub PMIC（mt6360）+ 副充（smb1351）+ PD（tcpc_pd/rt9465）。`CONFIG_MTK_CHARGER_BEGONIA` 这种**按机型烘焙目录**的做法在 mainline/GKI 无对应物，必须换成 `power_supply` 标准框架 + 通用 charger 驱动。移植难度：**高**。**CONFIRMED** |

### 4.6 clk / reset / pinctrl

| 项 | 内容 |
|---|---|
| clk | `drivers/clk/mediatek/{clk-mt6785.c, clk-mt6785-pg.c, clkchk-mt6785.c, clkdbg-mt6785.c, mt6785_clkmgr.c, mt6785_clkmgr.h, clk-mtk-v1.c}`；`Kconfig:97-105 config COMMON_CLK_MT6785`（`default y if MACH_MT6785`，`select COMMON_CLK_MEDIATEK`）；`Makefile:14` |
| reset/scpsys | `drivers/soc/mediatek/{mtk-scpsys.c, mtk-scpsys-ext.c, mtk-cmdq-helper.c, mtk-infracfg.c, mtk-lpm.c, mtk-mbox.c, mtk_tinysys_ipi.c}` |
| pinctrl | `drivers/pinctrl/mediatek/{pinctrl-mt6785.c, pinctrl-mtk-mt6785.h, mtk-eint.c, pinctrl-moore.c, pinctrl-mtk-common-v2.c}`；`Kconfig:163-168 config PINCTRL_MT6785`（`depends on MACH_MT6785`，`select PINCTRL_MTK_PARIS`） |
| 头文件 | `include/dt-bindings/clock/mt6785-clk.h`、`include/dt-bindings/pinctrl/mt6785-pinfunc.h` |
| 备注 | `clk-mtk-v1.c` + `mt6785_clkmgr.c` 是 **MTK 私有 clk 管理层**（非 CCF 顶层）；5.15 mainline 已有 `clk-mt6785*.c`（drivers/clk/mediatek/），可参考上游重写，但 begonia 的 DVFS 依赖 vendor `mtk-clk-dvfs`，属于深定制。**pinctrl-mt6785.c 上游已有**（5.15 存在同名驱动），可直接对齐。**CONFIRMED** |

### 4.7 中断控制器

| 项 | 内容 |
|---|---|
| dts | `mt6785.dts:403-404` → **`compatible = "arm,gic-v3"`** |
| 驱动 | `drivers/irqchip/irq-gic-v3.c:1317` `IRQCHIP_DECLARE(gic_v3, "arm,gic-v3", gicv3_of_init)`；对照 `drivers/irqchip/irq-gic.c:1412` `IRQCHIP_DECLARE(gic_400, "arm,gic-400", ...)` |
| config | `CONFIG_ARM_GIC=y`、`ARM_GIC_MAX_NR=1`、`ARM_GIC_V3=y`；无 `ARM_GIC_V3_ITS`（defconfig 未设，`drivers/irqchip/Makefile:32` 条件不满足） |
| 备注 | **GICv3 无 ITS**（MT6785 无 PCIe/MSI 需求）。5.15 完全支持，直接沿用 `irq-gic-v3.c`。**CONFIRMED（不是 gic-400）** |

### 4.8 内存 / DMA / IOMMU

| 项 | 内容 |
|---|---|
| dts | `iommu0 m4u@10220000:848`（`mediatek,iommu_v0`）、`iommu1 m4u@1024f000:859`、`iommu0_sec:867`（`mediatek,sec_m4u0`）、`ion iommu:874`、`pseudo_m4u:879-881`、pseudo larb 表 `:884-1052`、bank `:1065-1114` |
| 驱动（标准框架） | `drivers/iommu/mtk_iommu_v2.c:4712` `{.compatible="mediatek,iommu_v0", .data=&mt6xxx_v0_data}`、`:4778 IOMMU_OF_DECLARE` —— **树内存在但未启用**：`# CONFIG_MTK_IOMMU_V2 is not set`（`begonia_user_defconfig:4006`） |
| 驱动（实际启用） | **`CONFIG_MTK_M4U=y`**(`:1673`) + `drivers/misc/mediatek/pseudo_m4u/pseudo_m4u_v2.c:76/81`（`mediatek,mt-pseudo_m4u` / `-port`） |
| config | `IOMMU_SUPPORT=y`、`IOMMU_DMA=y`、`IOMMU_IO_PGTABLE_LPAE` 未设、`IOMMU_IO_PGTABLE_ARMV7S` 未设、`CMA=y`、`CMA_AREAS=7`、`ZONE_DMA=y` |
| 备注 | **没有 arm-smmu**，也没有走 `iommu` 标准框架：整机显示/相机/编解码全挂在 MTK 私有 `m4u` + larb 上，用 `mtk_iommu` 的 v0 数据表。5.15 侧 `drivers/iommu/mtk_iommu.c`（mtk-iommu v2）已支持 `mediatek,iommu_v0`，**移植路径存在但仍需重做 larb 绑定与 port 描述符表**。移植难度：**高**。**CONFIRMED** |

### 4.9 存储

| 项 | 内容 |
|---|---|
| dts | `msdc0:2901`（eMMC，`host_function=MSDC_EMMC`、`bootable`、`non-removable`、`hs400`，见 `cust_mt6785_msdc.dtsi:15-40`）、`msdc1:2907`（SD）、`ufshci:2923`、`ufs_mphy:2993` |
| 驱动 | `drivers/mmc/host/{mtk-sd.c, mtk-sdio.c, mtk-legacy-sdio.c}`（`mtk-sdio.c:2194`、`mtk-legacy-sdio.c:4134` `.name="mtk-sdio"`）；`drivers/scsi/ufs/{ufs-mtk.c, ufs-mtk-block.c, ufs-mtk-dbg.c, mediatek/}` |
| config | `MMC=y`、`MMC_BLOCK=y`、`MMC_BLOCK_MINORS=32`(`:3564`)、`MMC_CRYPTO=y`、**`MMC_MTK_PRO=y`**(`:3578`)（`CONFIG_MMC_MTK` 未设）、`SCSI_UFSHCD=y`(`:1963`)、`UFSHCD_PLATFORM=y`、`MTK_UFS_SUPPORT=y`(`:1966`)、`EXT4_FS=y`、`F2FS_FS=y`(`:4495`) |
| eMMC vs UFS | **eMMC 是真实存储**：`ufs-mtk.c:2683(ufs_mtk_probe) 内的 get_boot_type 检查` 在 `get_boot_type() != BOOTDEV_UFS` 时直接 `return -ENODEV`（注释「Add get_boot_type check and return ENODEV if not ufs boot」），UFS 节点只是 SoC 基座残留 |
| 备注 | 5.15 有 `drivers/mmc/host/mtk-sd.c`（上游版），但 begonia 用的是 **`mtk-sd.c` 私有分支 + `MMC_MTK_PRO`**，不能直接替换；F2FS/EXT4/ext4-crypt 均标准。移植难度：**中**。**CONFIRMED** |

### 4.10 显示

| 项 | 内容 |
|---|---|
| **实际生效** | **fbdev（vendor）**：`# CONFIG_DRM is not set`（**`begonia_user_defconfig:2974`**）、`CONFIG_MTK_FB=y`(`:1423`)、`CONFIG_FB=y`(`:2987`) |
| DRM 侧（存在但**不编译**） | `drivers/gpu/drm/mediatek/`：`mtk_drm_drv.c`（`:2854 mtk_drm_probe`、`:3157 platform_driver`、`:3164 of_match_table`）、`mtk_disp_{color,ccorr,gamma,aal,dither,ovl,rdma,rsz,wdma,dsc,merge,pmqos,postmask,recovery}.c`、`dsi_panel_mi_count.c`；`Kconfig:1 config DRM_MEDIATEK`（`depends on DRM`）→ DRM 关则整包不编译 |
| vendor fbdev | `drivers/misc/mediatek/video/mt6785/{videox,dispsys}`；`videox/` 内 `disp_lcm.c`、`disp_drv*.c`、`disp_partial.c`、`disp_assert_layer.c`、`disp_recovery.c`、`disp_pm_qos.c`、`disp_cust.c`、`disp_dts_gpio.c` 等；`drivers/misc/mediatek/ext_disp`、`drivers/misc/mediatek/hdmi` |
| panel | `drivers/misc/mediatek/lcm/` 共 **82** 个条目；`CONFIG_CUSTOM_KERNEL_LCM="tianma_fhd_nt36672a_dsi_vdo csot_fhd_nt36672a_dsi_vdo ebbg_fhd_ft8719_dsi_vdo"`(`:1421`)；实际绑定 `nt35695_fhd_dsi_cmd_truly_rt5081`（`drivers/misc/mediatek/lcm/nt35695_fhd_dsi_cmd_truly_rt5081/nt35695_fhd_dsi_cmd_truly_rt5081.c:1665 .name="nt35695_fhd_dsi_cmd_truly_rt5081_drv"`，与 `xiaomi-mt6785-common.dtsi:34-35` 的 `lcmname` 一致） |
| 背光 | `# CONFIG_LEDS_MTK_DISP is not set`(`:1734`)；vendor leds 在 `drivers/misc/mediatek/leds/{leds-mtk-disp.c, leds-mtk-pwm.c, mtk_leds_drv.c}`；dts `&odm` `led6 lcd-backlight led_mode=5 pwm_config=<0 6 0 0 0>`（`xiaomi-mt6785-common.dtsi:183-237`） |
| DSI | vendor DDP 走 `disp_drv`；DRM 侧 DSI 在 `drivers/gpu/drm/mediatek/mtk_dsi.c` 一类（未编译） |
| 备注 | **DRM 关、fbdev 开**是这棵树与其他 MTK 4.14 的关键区别：`mtk_drm` 只作为源码存在（含小米加的 `dsi_panel_mi_count.c`）。GKI 5.15 只有 DRM 路线，**mtkfb → mtk_drm 是必做重构**，且 panel 要从 `lcm/*.c` 的 vendor 表改写成 `drm_panel` + `panel-simple`/自建 panel 驱动。移植难度：**最高（与 IOMMU 并列）**。**CONFIRMED** |

### 4.11 触摸

| 项 | 内容 |
|---|---|
| 驱动目录 | `drivers/input/touchscreen/` 共 118 项：`GT9110/`、`GT9886/`、`GT9896/`、`GT9896S/`、`NT36672A/`、`NT36672C/`、`goodix.c`、`mediatek/`、`xiaomi/`、`xiaomi-spi-tp/` |
| 使能项 | `CONFIG_TOUCHSCREEN_XIAOMI_TOUCHFEATURE=y`(`:2208`)、`CONFIG_TOUCHSCREEN_NT36xxx_HOSTDL_SPI=y`(`:2209`)、`CONFIG_TOUCHSCREEN_NVT_DEBUG_FS=y`(`:2210`)、**`CONFIG_TOUCHSCREEN_FTS=y`**(`:2211`) + `TOUCHSCREEN_FTS_DIRECTORY="focaltech_touch"`(`:2212`)、`TOUCHSCREEN_PROPERTIES=y`(`:2213`) |
| 未使能 | `# CONFIG_TOUCHSCREEN_GOODIX is not set`(`:2231`)、`TOUCHSCREEN_MTK*` 全系列未设(`:2191-2205`)、`CONFIG_TOUCHSCREEN_FOD is not set`(`:2207`) |
| dts | `begonia-mt6785.dtsi:60-69` spi5 `"xiaomi,spi-for-tp"`；`:71-79 &ts_focal`（**`focaltech,fts`**，1080×2340，reset GPIO2/irq GPIO1）；`:104-108 &xiaomi_touch`；`novatek-nt36xxx-spi.dtsi:55 "novatek,NVT-ts-spi"`；`cust_mt6785_touch_1080x2160.dtsi` |
| 结论 | 平台双 IC 支持（Novatek NT36672A + Focaltech FT8719），**begonia 实际用 Focaltech（`ts_focal` 节点带完整 GPIO 配置），Novatek 为同平台另一 SKU** |
| 备注 | `xiaomi-spi-tp/` 是小米把 SPI 触摸做成「通用 SPI 传输层 + 芯片驱动」的框架，值得参考；5.15 需改成标准 `input` + `spi` + `regulator` 模型。移植难度：**中**。**CONFIRMED** |

### 4.12 GPU

| 项 | 内容 |
|---|---|
| 驱动形态 | **内核内 Mali kbase（ARM Bifrost DDK 源码）**：`drivers/misc/mediatek/gpu/gpu_mali/mali_bifrost/mali-r25p0/{drivers/base,drivers/gpu}`；同目录另有 r14p0…r24p0 各代 |
| config | `CONFIG_MTK_GPU_SUPPORT=y`(`:1869`)、**`CONFIG_MTK_GPU_VERSION="mali bifrost r25p0"`**(`:1870`)；`drivers/misc/mediatek/gpu/Makefile` 用 `MTK_GPU_VERSION` 字符串选择 rXXp0 子目录 |
| dts | `mali@13040000:3019`（`mediatek,mali`/`arm,mali-midgard`/`arm,mali-bifrost`）+ `gpufreq:3037` + `mali_tb:3063` |
| 备注 | 不是「用户态 blob + 内核只留 dma-buf/ion」——**DDK 内核态 kbase 直接编进内核**（`mali_bifrost/<rd>p0`），用户态是 `libGLES_mali.so`。GKI 5.15 的 Mali 只能用 **LKM/模块化 kbase**（或换成 Panfrost/PanVK，G76 有 panfrost 支持但功能/性能不具备产品级）。移植难度：**高**。**CONFIRMED** |

### 4.13 无线连接（WiFi/BT/GPS/NFC/Modem）

| 项 | 内容 |
|---|---|
| 目录 | `drivers/misc/mediatek/connectivity/{wlan,bt,gps,fmradio,common}`；`wlan/core/gen4m/chips/{mt7663/mt7663.c, mt7668/mt7668.c, ...}`；`bt/mt66xx`；`common/{wmt_build_in_adapter.c, common_detect, debug_utility}` |
| **实际芯片** | **`CONFIG_MTK_COMBO_CHIP_CONSYS_6785=y`**(`:1551`)、`CONFIG_MTK_COMBO_CHIP="CONSYS_6785"`(`:1557`)、`CONFIG_MTK_COMBO_BT=y`(`:1560`)、`CONFIG_MTK_COMBO_GPS=y`(`:1562`)；`mt7663/mt7668` **全部未选**(`:1535-1536`) → **不是外挂 combo，是 SoC 内置 CONSYS（CONNAC）** |
| BT 通路 | **SoC 内置 BTIF**：`drivers/misc/mediatek/btif/common/mtk_btif.c:222`（`mediatek,btif`）；dts `btif@1100c000:2497` + `consys:2518` → **不是 UART 外挂 BT** |
| WiFi 通路 | dts `wifi@18000000:3794`（`mediatek,wifi`，`memory-region=<&wifi_mem>`）；`CONFIG_CFG80211=y`(`:1101`) |
| NFC | dts `xiaomi-mt6785-common.dtsi:127-150` i2c3 `@0x28` = **`qcom,nq-nci`**；`CONFIG_NFC=y`(`:1117`)、`NFC_NCI` 未设、`NFC_PN553_DEVICES=y`(`:1125`)、`MTK_NFC_CLKBUF_ENABLE=y`(`:1381`) |
| Modem | 无 `ccci` 节点，走 `md_*` 节点族（`md_ccif0-4:1329-1373`、`md_config@80000000:4236` 等 30+ 至 `:4642`）+ `drivers/misc/mediatek/{ccci_util,eccci,ccmni,conn_md,mddp,mdp}`；`radio_md_cfg:730`、`modem_temp_share@10018000:798` |
| 备注 | CONSYS/WMT 是 MTK 独有的「WiFi+BT+GPS+FM 一体」私有栈，5.15 无对应物，最接近的是 Mainline `mt76`（仅支持外挂 MT7663/MT7915，**不支持 SoC 内置 CONSYS**）。→ GKI 化后 **WiFi/BT 是最大功能缺口之一**。移植难度：**极高/可能不可行**。**CONFIRMED** |

### 4.14 USB 与充电接口

| 项 | 内容 |
|---|---|
| dts | `usb3@11200000:2594`、`mtu3_0:2608`（`mediatek,mt6785-mtu3`、`phys=<&usb0phy 0>`、`extcon=<&extcon_usb>`）、`xhci0:2627`（`mediatek,mt67xx-xhci`）、`extcon_usb:2639`、`usb_boost_manager:2643`、`usb0phy@11E40000:2652`、`usb3_phy:2660`；`begonia-mt6785.dtsi:211-218` PHY 调参（`u2_vrt_ref=4,u2_term_ref=4,u2_enhance=1`） |
| 驱动 | `drivers/usb/mtu3/*`（MTK 私有 gadget/host 双模）、`drivers/usb/host/xhci-mtk*`、`drivers/misc/mediatek/typec/*`、`drivers/misc/mediatek/usb_boost*` |
| config | **`CONFIG_USB_MTU3=y`**(`:3441`)、`USB_MTU3_DUAL_ROLE=y`(`:3444`)、`USB_MTU3_PLAT_PHONE=y`(`:3445`)、`USB_XHCI_HCD=y`(`:3388`)、**`USB_XHCI_MTK=y`**(`:3390`)、`MTK_USB_TYPEC=y`(`:1801`)、`MTK_USB_TYPEC_U3_MUX=y`(`:1803`)、`USB_PD_VBUS_STABLE_TOUT=125`(`:1813`) |
| Type-C / PD | mt6360_typec（`xiaomi-mt6785-common.dtsi:329-340`：`intr_gpio=7`、`pcb_gpio=5`）+ `tcpc_pd:5400` + `mt6360_pd.dtsi`（`:5651` include） |
| 备注 | `mtu3` 不在 mainline（只有 `dwc3`）；5.15 GKI 的 USB 是 `dwc3` + `phy-mtk-*`（MTK 已在 5.15 上游提供 `drivers/phy/mediatek/phy-mtk-tphy.c`、`phy-mtk-mipi-dsi` 等），但 **MT6785 的 u3phy 寄存器表未上游化**，需自写 PHY 驱动。移植难度：**高**。**CONFIRMED** |

### 4.15 音频

| 项 | 内容 |
|---|---|
| dts | `audio@11210000:2670`、`afe mt6785-afe-pcm@11210000:2676`（`mediatek,mt6785-sound`）、`mt6359_snd:2838`（`mediatek,mt6359-sound`）、`sound:2843`（`mediatek,mt6785-mt6359-sound`、`audio-codec=<&mt6359_snd>`、`platform=<&afe>`、speaker `sound-dai=<&tfa98xx>`）、`snd_audio_dsp:2857`、`audio_sram@11211000:2877`；`tfa98xx@34:5428` |
| 驱动 | `sound/soc/mediatek/{common,common_int,mt6785,mt6765,mt6771,...}`、`sound/soc/codecs/`（mt6359）、`drivers/misc/mediatek/{audio_ipi,audio_scp,hifi_dsp,adsp}` |
| config | `CONFIG_SND=y`(`:3032`)、**`CONFIG_SND_SOC_MTK_SMART_PHONE=y`**(`:3106`)、`SND_SOC_MTK_SRAM=y`(`:3105`)、`SND_SOC_MTK_BTCVSD=y`(`:3122`)、`SND_SOC_MTK_AUDIO_DSP=y`(`:3126`)、**`CONFIG_SND_SOC_MT6359=y`**(`:3233`)、`MTK_SND_SOC_CODEC=""`(`:3120`)、`CONFIG_MTK_SND_SOC_NEW_ARCH is not set`(`:3124`) |
| headset | `accdet:4378`（`mediatek,pmic-accdet`）+ `xiaomi-mt6785-common.dtsi:154-180` 四键阈值 |
| 备注 | `SND_SOC_MTK_SMART_PHONE` 是 MTK 私有 ASOC 框架；**5.15 上游已有 `sound/soc/mediatek/mt6785/`（mt6785-afe-pcm.c 等）与 `sound/soc/codecs/mt6359.c`**（MediaTek 主线化成果），**这是 18 个子系统里移植性价比最高的一块**。移植难度：**低-中**。**CONFIRMED** |

### 4.16 传感器与相机

| 项 | 内容 |
|---|---|
| 传感器 | `drivers/misc/mediatek/sensors-1.0/{accelerometer, alsps, gyroscope, magnetometer, barometer, sensorHub, sensorfusion, situation, step_counter, activity_sensor, biometric, accelgyro, hwmon, dummy.c}`；`CONFIG_MTK_SENSOR_ARCHITECTURE="1.0"`(`:1453`)、`CONFIG_MTK_SENSOR_SUPPORT=y`(`:1452`)、**`CONFIG_CUSTOM_KERNEL_SENSORHUB=y`**(`:1522`，`sensors-1.0/sensorHub/Kconfig:2`)、`CUSTOM_KERNEL_SENSOR_FUSION=y`(`:1484`)、`CUSTOM_KERNEL_SITUATION=y`(`:1506`)、`MTK_STEPSIGNHUB=y`、`MTK_DEVICE_ORIENTATION_HUB=y`、`MTK_MOTION_DETECT_HUB=y` |
| 口径 | sensor hub 在**内核态**（SCP/AP 侧 drivers），不是纯用户态；但算法（fusion/step/situation）在 `sensors-1.0` 内以内核模块形式存在 → 是「内核驱动 + 用户态 HAL 双段」结构 |
| 相机 | `drivers/misc/mediatek/{imgsensor, lens, cam_cal, cameraisp, camera_security, ccu}`；`cust_mt6785_camera.dtsi`（549 行） |
| camera config | `CONFIG_MTK_IMGSENSOR=y`(`:1411`)、`SPECIFY_IMGSENSOR=y`(`:1412`)、`CUSTOM_KERNEL_IMGSENSOR="s5kgw1sunny_mipi_raw s5kgw1ofilm_mipi_raw s5k3t2_mipi_raw s5k3t1sunny_mipi_raw s5k3t1ofilm_mipi_raw ov02a10af_mipi_raw gc2375af_mipi_raw gc5035_mipi_raw gc2375beta_mipi_raw gc2375alpha_mipi_raw ov02a10beta_mipi_raw ov02a10alpha_mipi_raw ov8856sunny_mipi_raw ov8856ofilm_mipi_raw"`(`:1392`)、`IMGSENSOR_MAIN="s5kgw1sunny s5kgw1ofilm"`(`:1413`)、`MAIN2="gc5035/gc2375beta/gc2375alpha/ov02a10beta/ov02a10alpha"`(`:1414`)、`SUB="s5k3t2/s5k3t1sunny/s5k3t1ofilm"`(`:1415`)、`SUB2="ov02a10af/gc2375af"`(`:1416`)、`MAIN3="ov8856sunny/ofilm"`(`:1417`)、`CUSTOM_KERNEL_CAM_CAL_DRV="BRCB032GWZ_3 GT24c32a cat24c16"`(`:1393`) |
| 备注 | 相机是 MTK `imgsensor` 巨型表驱动（14 颗 sensor 编入同一内核，按 cmdline/命令切换），与 upstream V4L2 Media Controller 模型完全不同。GKI 5.15 只能走 `drivers/media/i2c/` 标准 sensor 驱动 + libcamera/CameraX HAL 重写。移植难度：**极高**。**CONFIRMED** |

### 4.17 Android 依赖（binder / PSI / EROFS / verity / SELinux / memfd / vendor hooks）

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

### 4.18 KernelSU / ReSukiSU / SUSFS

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

## 5 朱雀公告逐条核实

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

### 5.1 与被审计树的版本落差（务必写入移植决策）

公告所述「ReSukiSU 4.1.0 + SUSFS 2.2.0」在**本树中不成立**：

| 组件 | 公告 | 被审计树（`/home/Fog/susfs/ksrc`） | 树外参照（`/home/Fog/susfs/`） |
|---|---|---|---|
| KSU 内核 | ReSukiSU 4.1.0 | **KernelSU v0.9.5**（`b766b98`, 2024-05-29） | `resukisu` clone（`3380d41f` 2026-09-12，`KSU_VERSION_FULL` 由 `kernel/Kbuild:87-98` 构建时注入，代码内无 4.1.0 字样）；`sukisu` = `v4.3.0-r2-18`；`ksun` = `v3.4.2-146` |
| SUSFS | v2.2.0 | **v1.5.5**（`include/linux/susfs.h:11`） | `ss_new` = **v2.0.0**；`susfs4ksu` = v1.5.5 |
| 发布分支 | — | `origin/Suzaku-bka` defconfig **无任何 KSU/SUSFS 配置**，顶层无 `KernelSU/`、无 `fs/susfs.c` | — |

→ 结论：**当前 checkout 是「已封版内核源码 + 未提交的本地 KSU/SUSFS 实验工作树（dbg7 调试态）」**，不能作为「发布版 root 实现」的证据；写驱动移植矩阵时应以 `origin/Suzaku-bka`（`0d2ec0ae`）为 4.14 驱动事实底座，把 KSU/SUSFS 当作**独立、可替换的附加层**。

---

## 6 结论：移植矩阵输入

### 6.1 可直接参考（改动小、上游已有对应物）

| 子系统 | 理由 |
|---|---|
| **GICv3** | `arm,gic-v3`，5.15 原生支持，无需移植 |
| **音频 ASOC** | `sound/soc/mediatek/mt6785/` 与 `sound/soc/codecs/mt6359.c` **上游已存在**，`SND_SOC_MTK_SMART_PHONE` 之外的 afe/codec 描述可对齐 |
| **pinctrl / clk** | `pinctrl-mt6785.c`、`clk-mt6785*.c` 上游已有同名驱动；`mt6785-pinfunc.h`/`mt6785-clk.h` 可复用（注意 vendor `mt6785_clkmgr.c` 私有层不要带） |
| **Android 核心（binder/PSI/EROFS/dm-verity/SELinux）** | 树内已是「5.10 binder + 4.19+ PSI + 6.x EROFS」的回移植形态，**5.15 原生即具备且更强**，无需回移植 → 这些条目的移植成本≈0，只需确认 config 打开 |
| **eMMC/SD（mmc）** | `mtk-sd.c` 上游有主干版，需要把 begonia 的 `cust_mt6785_msdc` 参数（hs400/8bit/非removable）搬到 5.15 的 `mtk-sd` 绑定 |
| **传感器（部分）** | 加速度/ALS/陀螺的 I2C 器件多半有 upstream 驱动（需按 `sensors-1.0` 的器件表核对具体型号） |

### 6.2 vendor 深度定制（必须重写，不可照搬）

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

### 6.3 mainline 已替代（4.14 遗留物，移植时直接丢弃）

| 4.14 遗留 | 5.15 替代 | 证据 |
|---|---|---|
| ashmem | memfd (`mm/shmem.c:3701`) | `ASHMEM=y`(`:3902`) |
| `mtu3` gadget 双模 | `dwc3` + `usb-role-switch` | `USB_MTU3_*`(`:3441-3446`) |
| `mtkfb` fbdev | `mediatek-drm`（树内已有源码，只是 `CONFIG_DRM=n`） | `begonia_user_defconfig:2974`、`:1423` |
| `mtk_iommu` v1/v0 私有 | `iommu` 框架 + `mtk_iommu.c`（v2，已在上游） | `drivers/iommu/mtk_iommu_v2.c:4712` vs `CONFIG_MTK_IOMMU_V2 is not set`(`:4006`) |
| EROFS 4.x 老版 | 5.15 原生 EROFS（含 `COMPR_CFGS`、pcpu 解压） | `fs/erofs/erofs_fs.h:19-25` |
| vendor `CONFIG_MTK_SND_SOC_*` | 上游 `sound/soc/mediatek/mt6785` | `SND_SOC_MT6359=y`(`:3233`) |
| `MTK_M4U`/`pseudo_m4u` | 无（需新增 IOMMU 绑定） | `MTK_M4U=y`(`:1673`) |

### 6.4 未取得证据 / 需实机确认的项

1. **UFS 是否真实存在**：dts 保留 `ufshci`（无 `status`）且 `MTK_UFS_SUPPORT=y`，但 `ufs-mtk.c:2683(ufs_mtk_probe) 内的 get_boot_type 检查` 在非 UFS boot 时 `-ENODEV`。→ 需 `dmesg | grep -i ufs` 或 `cat /proc/partitions` 实机确认（本审计只读、未连设备）。
2. **实际启用的触摸 IC**：dts 双节点 + config 双使能（FTS=y、NT36xxx_HOSTDL_SPI=y），需实机确认 begonia 出货件是 FT8719 还是 NT36672A（`ts_focal` 节点配置最完整 → 倾向 Focaltech）。
3. **公告原文**：V2 的 7 条公告未能从 GitHub/网页直接取得（仓库无 README/Releases、腾讯频道需 JS），第 5.2 节 V1 条目属搜索摘要转述。
4. **ReSukiSU 4.1.0 / SUSFS 2.2.0 的实体**：本树与 `/home/Fog/susfs/` 本地参照均未检出（最高 v2.0.0），需向作者或发布包（`boot.img` 内 `strings`）确认。
5. **`fs/sus_su.c` 是否真被编译**：`fs/Makefile:18` 只列 `susfs.o`，且 Kconfig 无 `SUS_SU` 符号 → 疑为死代码（v1.5.5 残留）。
6. **`CONFIG_ANDROID_VENDOR_HOOKS` 在 `susfs_stock_defconfig` 的位置漂移**：`:5297`（文件尾）vs `begonia_user:238`（Android 段内），diff 会显示成「删除 + 新增」，非语义差异。

---

## 7 证据日志索引（本次审计产出）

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
