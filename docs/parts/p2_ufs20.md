# P2.20 系统存储判定：UFS，不是 eMMC（只读调查）

**一句话结论**：begonia 的系统存储是 **UFS 2.1**，host 基址 `0x11270000`（IRQ GIC_SPI 104、1 lane、HS-G3），M-PHY 基址 `0x11fa0000`；`mmc0` **不是 eMMC**，而是 SD 控制器 MSDC1（`0x11240000`，重命名 `externdevice`）；eMMC 控制器 MSDC0（`0x11230000`）在 UFS 启动时被驱动按 `boot_type` 主动 `-ENODEV`，根本没有注册块设备。

## 0. 两个假设都检验过

| 假设 | 判定 | 决定性证据 |
|---|---|---|
| 系统存储 = UFS | **成立** | 真机启动日志 `ufshcd bootdevice`（`logs/bootchain/stage/dev/console_ramoops.txt:31,36`）；`/proc/partitions` 只有 sda/sdb/sdc、**无 mmcblk**（同目录 `proc_partitions.txt:36-38`）；`by-name/boot -> /dev/block/sdc34`（`docs/BOOT_CHAIN_ANALYSIS.md:40-43`） |
| 系统存储 = eMMC | **不成立** | 无 mmcblk 设备；`/sys/class/mmc_host/mmc0 -> devices/platform/externdevice/...`（`class_detail.txt:34-36`）；MSDC0 在非 SDMMC 启动时返回 `-ENODEV`（`cust_mt6785_msdc.dtsi` 同源驱动 `mt6785/msdc_cust.c:1432-1435`） |

## 1. 证据表

| # | 结论 | 证据（文件:行号） |
|---|---|---|
| 1 | 4.14 begonia 构建配置启用 UFS：UFSHCD + PLATFORM + 私有 MTK 框架 + crypto | `arch/arm64/configs/begonia_user_defconfig:266-269` |
| 2 | 同一配置也启用私有 eMMC 驱动（两套同时编入，靠 boot_type 二选一） | `begonia_user_defconfig:415-419`（MMC_MTK_PRO / MTK_EMMC_SUPPORT / HW_CQ） |
| 3 | 出厂 4.14.186 内核同样启用 UFS 与 eMMC | `D:\Project\REDMI\__config.gz:2025-2032`；MMC 段 `:3643-3667` |
| 4 | 4.14 UFS = MTK 私有框架叠在 `ufshcd-core` 上，**不是**上游 `ufs-mediatek.c` | `drivers/scsi/ufs/Kconfig:105`；`Makefile:23-24`（ufshcd-core）、`:32-35`（ufs-mtk/平台/dbg） |
| 5 | 驱动 of_match 只有 `"mediatek,ufshci"` | `drivers/scsi/ufs/ufs-mtk.c:2746-2747` |
| 6 | probe 仅在 `get_boot_type()==BOOTDEV_UFS` 时继续，否则 `-ENODEV` | `ufs-mtk.c:2706-2713`；枚举 `drivers/misc/mediatek/include/mt-plat/mtk_boot_common.h:35-36` |
| 7 | 4.14 无独立 UFS PHY 驱动，PHY 由平台文件直接 iomap 私有寄存器（0x008C/0xB044/0xA0AC…） | `mediatek/mt6785/ufs-mtk-platform.c:560-572,630-693`；`drivers/phy/mediatek/` 下无 ufs 源文件 |
| 8 | SoC dts 的 ufshci **没有 status 属性（默认启用）**，出厂 DTB 亦然 | `mt6785.dts:2923-2989`；`stock.dts:3756-3774`；`logs/suzaku/15_final.txt:2` |
| 9 | UFS PHY 节点 `ufs_mphy@11fa0000`（compatible `mediatek,ufs_mphy`） | `mt6785.dts:2993-2996`；`stock.dts:3776-3779` |
| 10 | MSDC0（eMMC host）节点与板级参数：8-bit、HS400、`bootable`、`status=okay` | `mt6785.dts:2901-2905`；`cust_mt6785_msdc.dtsi:15-36`（index/bus-width/non-removable/host_function/bootable） |
| 11 | MSDC1（microSD）：4-bit、`MSDC_SD`、`no-mmc`、`cd-gpios=<&pio 8>`、VMCH/VMC | `mt6785.dts:2907-2911`；`cust_mt6785_msdc.dtsi:45-74` |
| 12 | MSDC 侧同款 boot_type 门控：`id==0 && boot_type!=SDMMC → -ENODEV` | `drivers/mmc/host/mediatek/ComboA/mt6785/msdc_cust.c:1432-1435`（调用链 `:1589-1592`） |
| 13 | msdc0→`bootdevice`、msdc1→`externdevice` 重命名 | `mt6785/msdc_cust.c:1541-1544` |
| 14 | UFS 把自己也重命名为 `bootdevice`，统一 ROM 的 fstab 路径 | `ufs-mtk.c:833,877` |
| 15 | LK 的 `/proc/cmdline` 同时列出两种 boot device，UFS 在列 | `logs/bootchain/stage/dev/cmdline_raw.txt:1`（`androidboot.boot_devices=bootdevice,soc/11230000.mmc,...,soc/11270000.ufshci,11270000.ufshci`） |
| 16 | 真机启动日志：UFS 以 `bootdevice` 绑定，协商 gear=3/1 lane/FAST MODE rate=2 | `console_ramoops.txt:31,36-37` |
| 17 | 真机分区：sda 4096K、sdb 4096K、sdc 124,960,768K（+sdc1…sdc47），无 mmcblk | `proc_partitions.txt:36-38` 起 |
| 18 | sda/sdb 被兼容命名成 `mmcblk0boot0/1`（只是符号链接，block 设备仍是 SCSI） | `devnodes.txt:1-3` |
| 19 | `mmc0` 是全系统唯一 mmc host，属于 `externdevice`（MSDC1/SD），且无卡 | `class_detail.txt:34-36`；`mmc.txt:1-4`（`mmc0:0001` 不存在） |
| 20 | boot 分区实为 UFS LUN 上的 sdc34（sha256 与出厂 boot.img 相同） | `docs/BOOT_CHAIN_ANALYSIS.md:40-43`（另 `:316-317` 分区表） |
| 21 | ROM fstab 用 `platform/bootdevice/by-name/*`；`emmc` 只是 fstype 标签 | boot.img ramdisk `fstab.mt6785:11-17,22`（`/tmp/p2_ufs20/rd/` 提取件） |
| 22 | 4.19 参考树换成上游 `ufs-mediatek`+`phy-mtk-ufs`，并删掉私有 msdc 节点 | `mt6785.dts:3280-3321`、`:3227-3244`（msdc0/1 整段注释）、`:3256/:3268`（mmc0/mmc1 disabled）；`ufs-mediatek.c:89`；`phy-mtk-ufs.c:241` |
| 23 | 5.15 已有上游驱动可直接复用 | `drivers/ufs/host/ufs-mediatek.c:45`；`drivers/phy/mediatek/Kconfig:19`、`Makefile:7`、`phy-mtk-ufs.c:205`；GKI `gki_defconfig:544-549` |
| 24 | 5.15 begonia 现状：未开 UFS、dts 无 ufshci/ufsphy，只有 disabled 的 eMMC mmc0 | `arch/arm64/configs/begonia_gki_defconfig:55`（仅 `CONFIG_MMC_MTK=y`）；`mt6785.dtsi:567-586`；`mt6785-begonia.dts:70-71` |

## 2. UFS 节点参数表（4.14 实测 / 4.19 模板 / 5.15 目标）

| 参数 | 4.14 begonia（出厂 DTB 同） | 4.19 参考树（模板） | 5.15 需要 |
|---|---|---|---|
| compatible | `mediatek,ufshci`（`mt6785.dts:2924`） | `mediatek,mt8183-ufshci`（`:3281`） | 抄 4.19；5.15 驱动只匹配 mt8183（`ufs-mediatek.c:45`） |
| reg | `0x11270000` + `0x2300`（`:2925`） | 同（`:3282`） | 同 |
| interrupts | GIC_SPI 104, LEVEL_LOW（`:2926`） | 同（`:3283`） | 同 |
| clocks | `ufs0-clock`/`ufs0-unipro-clk`/`ufs0-mp-clk`/`ufs0-aes-clk`（`:2929-2938`） | 同（`:3285-3297`） | 同（驱动 `ufs-mediatek.c:465` 按名取） |
| vcc | `<&mt_pmic_vemc_ldo_reg>`，`vcc-voltage=<3000000>`（`:2946,2956`）；vemc 范围 2.9-3.3V（`mt6359.dtsi:426-431`） | `vcc-supply=<&mt_pmic_vemc_ldo_reg>`（`:3299`） | 同（5.15 由 `ufshcd-pltfrm.c:180` 按 "vcc" 取） |
| vccq/vccq2 | 硬件不接；注释明说 VCCQ2 由外部 LDO、VCCQ 当前 UFS 器件不支持（`:2945-2954`） | 无 vccq 属性 | 无需 |
| resets | 无（私有驱动自己做复位） | 3 路：`hci_rst`/`unipro_rst`/`crypto_rst`（`:3301-3303`） | **必须补**，5.15 驱动 `reset_control_get` 3 路（`ufs-mediatek.c:194-199`） |
| refclk | 无属性 | `mediatek,refclk_ctrl=<1>`（`:3306-3307`） | 抄 4.19（5.15 驱动读同一 binding） |
| PHY | `ufs_mphy@11fa0000`，`mediatek,ufs_mphy`，驱动裸 iomap（`:2993-2996`） | `phys=<&ufsphy>` + `phy@11fa0000`，`mediatek,mt8183-ufsphy`（`:3284,3314-3320`） | 抄 4.19；PHY 驱动 `phy-mtk-ufs.c:205` |
| lanes / 低功耗 | `lanes-per-direction=<1>`；hibern8=10；spm=3；rpm=1/2000/3（`:2971-2988`） | lanes 未写；有 refclk_ctrl | 同 4.14 即可 |
| status | **无**（默认启用） | 无（默认启用） | 保持启用 |

## 3. MSDC 用途表

| 控制器 | 基址/IRQ | DTS 状态 | 实际接什么 | 本机运行结果 |
|---|---|---|---|---|
| MSDC0 | `0x11230000`/101（`mt6785.dts:2901-2905`） | `status=okay`、`bootable`、8-bit HS400（`cust_msdc:15-36`） | 设计为 eMMC（平台共用 DTS） | **probe 被 `-ENODEV` 拒绝**（`msdc_cust.c:1434-1435`），无 mmcblk、无 host 注册 |
| MSDC1 | `0x11240000`/102（`:2907-2911`） | `status=okay`、`MSDC_SD`、`cd-gpios` GPIO8（`cust_msdc:45-74`） | microSD 卡槽 | 注册为 **mmc0**（经 `externdevice` 重命名），无卡时 `mmc0:0001` 不存在 |
| MSDC2/3 | 仅 GCE 基址 `0x17020000`/`0x18000000`（`mt6785.dts:1684,1686`） | 无节点 | 无 | 不参与 |

**mmc0 结论**：`mmc0` = MSDC1/SD 槽的 host（`/sys/class/mmc_host/mmc0 -> devices/platform/externdevice/mmc_host/mmc0`），不是 eMMC，也不是系统盘。所谓“mmc0 是系统启动存储”不成立。

## 4. 4.14 / 4.19 / 5.15 实现差异（决定 P2.21 策略）

- **4.14**：私有 `ufs-mtk.c` + `mediatek/mt6785/ufs-mtk-platform.c`，核心仍复用 `ufshcd-core`（`Makefile:23-24`）。无 reset/phy 框架；PHY 寄存器裸写；`get_boot_type()` 决定是否 probe（`ufs-mtk.c:2707`）；成功后 `device_rename(...,"bootdevice")`（`:877`）。⇒ 是 **MTK 私有框架**，不是主线 `ufs-mediatek`。
- **4.19**：改用上游 `ufs-mediatek.c`（`mt8183-ufshci`）+ `phy-mtk-ufs.c`，dts 增加 `phys`、3 路 `resets`、`refclk_ctrl=1`；同时把私有 msdc0/1 节点注释掉、换 upstream 风格 `mmc0/mmc1`（disabled）。⇒ **4.19 的 dts 就是 MT6785 上 UFS 的可用模板**。
- **5.15**：同一族上游驱动（`drivers/ufs/host/ufs-mediatek.c`，只 match mt8183），核心在 `drivers/ufs/core/`。无 `get_boot_type` 门控、无 bootdevice 重命名 ⇒ 需要在 DTS/驱动侧补“bootdevice”路径兼容（见 §7）。

## 5. 5.15 可复用 / 缺失清单

**可直接复用**
- `drivers/ufs/core/*`（ufshcd 核心、crypto、bsg、debugfs；GKI 已 `CONFIG_SCSI_UFSHCD=y`，`gki_defconfig:544-549`）
- `drivers/ufs/host/ufs-mediatek.c`/`.h`/`-trace.h`（`:45` mt8183 匹配，`:1566` 走 `ufshcd_pltfrm_init`）
- `drivers/phy/mediatek/phy-mtk-ufs.c`（`:205` 支持 `mediatek,mt8183-ufsphy`）+ `Kconfig:19`/`Makefile:7`
- 4.19 `mt6785.dts:3280-3321` 作为 DTS 蓝本；4.14 `cust_mt6785_msdc.dtsi` 的 SD(msdc1) 参数可继续用
- 5.15 已就绪的 `mtk-sd`（`:604` mt6785_compat、`:629` 匹配 `mediatek,mt6785-mmc`）

**缺失 / 必须新增**
- DTS：5.15 `mt6785.dtsi` **完全没有** ufshci/ufsphy 节点（grep 仅命中 mmc 注释 `:552`）；需按 4.19 模板新增
- 配置：`begonia_gki_defconfig` 缺 `CONFIG_SCSI_UFS_MEDIATEK`（`drivers/ufs/host/Kconfig:71-75`，会自动 select `PHY_MTK_UFS`）
- 启动路径兼容：5.15 无 `device_rename→bootdevice`，而 ROM `fstab.mt6785:12-13` 写死 `platform/bootdevice/by-name/userdata`；需选“DT 节点名 `bootdevice@11270000`”或驱动内改名或改 fstab（ROM 只读，建议前两者）
- 4.14 私有 `ufs-mtk-platform.c` 的 Mphy 校准序列（`mt6785/ufs-mtk-platform.c:630-693`）在 5.15 无对应；依赖 `phy-mtk-ufs` 是否覆盖，未上机验证（`EVIDENCE_MISSING`）

## 6. 待修正的既有结论（只列错在哪/应改成什么）

| 位置 | 现结论 | 应改为 |
|---|---|---|
| `docs/P0_SOURCE_AUDIT.md:167,189,265,301` | “UFS 控制器存在但板上不用”“begonia 内部存储=eMMC/HS400 bootable” | **错**：begonia 系统盘=UFS；msdc0 的 `okay/bootable` 只是平台共用 DTS，运行期被 `boot_type` 门控（`msdc_cust.c:1434`）。证据见 §1-#16~#20 |
| `docs/P0_SOURCE_AUDIT.md:593,876` | 只把 UFS probe 的 `boot_type` 检查当备注、列为“待实机确认” | 该检查正是判定依据；实机已确认 UFS 启动（`console_ramoops.txt:31`、`proc_partitions.txt:36-38`） |
| `docs/_parts/matrix_review.md:151,158` | “UFS 可以彻底不做”“5.15 直接删 ufshci/ufs_mphy 节点” | **错且危险**：删 UFS 将无根文件系统；UFS 是 P0 关键路径 |
| `docs/_parts/refsrc.md:124,146,222,258` | 同 P0 审计的 eMMC 结论 | 同第 1 行修正 |
| `docs/_parts/p2_mmc2.md`（全篇前提，如 `:11`） | 把 mmc0 当系统存储、HS400/vmmc 当启动关键路径 | mmc0=SD host；eMMC/HS400 工作降级为**非启动关键路径**（可延后或删除）。真机 mmc0 连卡都没有 |
| `docs/_parts/p2_bringup_boot_stage.md:137,283,322` | 判据含“`/sys/class/mmc_host/mmc0` 等 `mmc0:0001`” | 应改为：`ufshcd`/`scsi host` 出现、`/proc/partitions` 有 `sda/sdb/sdc`、`dd if=/dev/block/sdc34 bs=8 count=1` 得 `ANDROID!`；`mmc0:0001` 只在插 SD 卡时才有 |
| `docs/MT6785_DRIVER_PORTING_MATRIX.md:218` | “UFS 是否在板上：待实机 dmesg” | 改为 **CONFIRMED：是**（证据 §1-#16~#20） |
| 5.15 DTS/配置（`mt6785.dtsi:567-586`、`mt6785-begonia.dts:70-71`、`begonia_gki_defconfig:55`） | 只准备了 eMMC mmc0 | 保留 mmc0 但保持 disabled；新增 ufshci/ufsphy 节点 + `CONFIG_SCSI_UFS_MEDIATEK=y`；把 UFS 加入 bring-up 依赖图 |

## 7. 未解决问题 / EVIDENCE_MISSING

1. **5.15 上游 `ufs-mediatek` 能否在 MT6785 上一次点亮**：4.19 lineage 同 SoC 有可用实现（同一 compatible），`LIKELY`；但 4.14 私有 Mphy 校准（`ufs-mtk-platform.c:630-693`）是否被 `phy-mtk-ufs` 完全覆盖，**未上机前无法确认**。
2. `bootdevice` 路径在 5.15 的兼容方案未定（DT 节点名 vs 驱动 `device_rename` vs 改 fstab），影响 first-stage 挂 `/data`。
3. `/dev/block/mmcblk0boot0|1 -> sda|sdb` 这两个兼容符号链由谁创建（ROM init/ueventd 规则？）**EVIDENCE_MISSING**；但底层块设备确为 SCSI（`devnodes.txt:1-3`、`proc_partitions.txt:36-37`）。
4. UFS LUN 布局（sda/sdb=4MB boot LUN、sdc=用户 LUN）来自 LK/厂商配置，内核树内无出处，**EVIDENCE_MISSING**。
5. 链路速率：日志 `gear=[3,3] lane=[1,1] rate=2` 与 DT `lanes-per-direction=<1>` 一致；是否硬件只布 1 lane 无原理图佐证，**EVIDENCE_MISSING**。
