# P2.21 UFS 存量清点（Linux 5.15 ACK / MT6785 begonia）

- 目标树：`sources/gki/common`，Linux 5.15.216（`Makefile:3-5`），分支 `port/begonia-5.15-bringup`，tag `android14-5.15-2026-10_r1`。
- 约定：未特别注明的路径均相对目标树；参考树写 `sources/ref/<tree>/...`。只读清点，未改源码/defconfig，未构建。
- 判定口径：`NOT_FOUND` 表示该路径/符号/配置在目标树中确实不存在；`未设置` 表示 Kconfig 存在但 defconfig 未写（取默认 n）。

## 0. 关键总表
| 文件/符号 | 状态 | 位置 |
|---|---|---|
| 5.15 UFS 核心+MTK host+PHY | 存量齐全；MT6785 缺 compatible/DTS/defconfig（旧 `drivers/scsi/ufs/` 已迁走） | `drivers/ufs/core/ufshcd.c:1`；`drivers/ufs/host/ufs-mediatek.c:1`；`drivers/phy/mediatek/phy-mtk-ufs.c:1`；`arch/arm64/configs/begonia_gki_defconfig:1-55` |
## 1. UFS 核心框架

5.15 没有 `drivers/scsi/ufs/`；核心在 `drivers/ufs/core/`，平台层在 `drivers/ufs/host/`，公共头在 `include/ufs/`（接线：`drivers/ufs/Makefile:6`，`drivers/ufs/core/Makefile:3-10`，`drivers/ufs/host/Makefile:1-25`）。

| 文件 | 状态/作用 | 位置 |
|---|---|---|
| `drivers/ufs/core/ufshcd.c` | 核心 10667 行 | `drivers/ufs/core/ufshcd.c:1` |
| `drivers/ufs/core/ufshcd-priv.h` | 核心私有头 400 行 | `drivers/ufs/core/ufshcd-priv.h:1` |
| `drivers/ufs/core/ufs_bsg.c` | BSG 271 行 | `drivers/ufs/core/ufs_bsg.c:1` |
| `drivers/ufs/core/ufshpb.c` | HPB 2662 行 | `drivers/ufs/core/ufshpb.c:1` |
| `drivers/ufs/core/ufshcd-crypto.c` | 内联加密 261 行 | `drivers/ufs/core/ufshcd-crypto.c:1` |
| `include/ufs/ufs_quirks.h` | dev quirk 定义 | `include/ufs/ufs_quirks.h:1` |
| `include/ufs/ufshci.h` | HCI 寄存器 | `include/ufs/ufshci.h:1` |
| `include/ufs/unipro.h` | UniPro 属性 | `include/ufs/unipro.h:1` |
| `include/uapi/scsi/scsi_bsg_ufs.h` | 唯一 UFS uapi 头 | `include/uapi/scsi/scsi_bsg_ufs.h:1` |

Kconfig（全部无显式 `default`，故默认 n；除被 select）：`SCSI_UFSHCD` 见 `drivers/ufs/Kconfig:6`；`SCSI_UFSHCD_PLATFORM` 见 `drivers/ufs/host/Kconfig:30`；`SCSI_UFS_DWC_TC_PLATFORM` 见 `drivers/ufs/host/Kconfig:49`；`SCSI_UFS_BSG` 见 `drivers/ufs/core/Kconfig:11`；`SCSI_UFS_CRYPTO` 见 `drivers/ufs/core/Kconfig:29`；`SCSI_UFS_HWMON` 见 `drivers/ufs/core/Kconfig:53`；`SCSI_UFS_FAULT_INJECTION` 见 `drivers/ufs/core/Kconfig:46`。

## 2. MediaTek 专属支持

| 文件/符号 | 状态 | 位置 |
|---|---|---|
| `drivers/ufs/host/ufs-mediatek.c` | 存在，1664 行 | `drivers/ufs/host/ufs-mediatek.c:1` |
| `drivers/ufs/host/ufs-mediatek.h` | 存在，226 行 | `drivers/ufs/host/ufs-mediatek.h:1` |
| `drivers/ufs/host/ufs-mediatek-trace.h` | 存在，59 行 | `drivers/ufs/host/ufs-mediatek-trace.h:1` |
| `ufs-mediatek-sip.h` | **NOT_FOUND** | 该文件在 5.15 不存在 |
| `CONFIG_SCSI_UFS_MEDIATEK` | 定义；depends `SCSI_UFSHCD_PLATFORM && ARCH_MEDIATEK`；select `PHY_MTK_UFS`、`RESET_TI_SYSCON` | `drivers/ufs/host/Kconfig:71-75` |
| `CONFIG_SCSI_UFS_MTK` | **NOT_FOUND** | 全树 grep 0 命中 |
| 驱动 compatible | 仅 `"mediatek,mt8183-ufshci"` | `drivers/ufs/host/ufs-mediatek.c:44-47` |

`of_device_id` 表只有 MT8183，无 MT6785/MT8192；最接近 MT6785 的 SoC 是 **MT8183**。4.19 参考树已把 MT6785 的 UFS 节点写成 `"mediatek,mt8183-ufshci"`（`sources/ref/xiaomi-mt6785-dev_lineage-24.0/arch/arm64/boot/dts/mediatek/mt6785.dts:3281`），说明用 MT8183 compatible 绑定 MT6785 有先例，但 5.15 驱动并未声明 mt6785。

- vops：`ufs_hba_mtk_vops` `drivers/ufs/host/ufs-mediatek.c:1507-1524`，含 `init/get_ufs_hci_version/setup_clocks/hce_enable_notify/link_startup_notify/pwr_change_notify/apply_dev_quirks/fixup_dev_quirks/suspend/resume/dbg_register_dump/device_reset/event_notify/config_scaling_param/clk_scale_notify`。
- `ufs_mtk_init_*` 清单（8 个）：`init_reset_control`(:178)、`init_reset`(:190)、`init_host_clk`(:530)、`init_boost_crypt`(:544)、`init_va09_pwr_ctrl`(:591)、`init_host_caps`(:602)、`init_clocks`(:744)、`init`(:856)；`init` 主体在 `drivers/ufs/host/ufs-mediatek.c:856-933`。
- SIP：`MTK_SIP_UFS_CONTROL = MTK_SIP_SMC_CMD(0x276)` 及 7 个 bit 在 `drivers/ufs/host/ufs-mediatek.h:83-90`（`include/ufs/ufs_quirks.h` 中无这些宏）；`_ufs_mtk_smc` 用 `arm_smccc_smc` 发 SMC（同文件 `:193-200`）。
- **编译依赖判断**：5.15 驱动只 include 主线头 `<linux/soc/mediatek/mtk_sip_svc.h>`（`drivers/ufs/host/ufs-mediatek.c:22`），该头只做 `ARM_SMCCC_*` 宏拼装（`include/linux/soc/mediatek/mtk_sip_svc.h:15-23`），**不依赖 Android vendor 头/符号**，可在纯 ACK 树编译。运行时需要 EL3/TF-A 实现 SMC 0x276，否则 probe/初始化会失败；这是运行合同，不是编译依赖。

## 3. PHY

| 项目 | 内容 | 位置 |
|---|---|---|
| PHY 驱动 | `phy-mtk-ufs.c` 存在，`phy_ops` 只有 power_on/off | `drivers/phy/mediatek/phy-mtk-ufs.c:137-170` |
| Kconfig | `PHY_MTK_UFS`，depends `ARCH_MEDIATEK || COMPILE_TEST`、`OF`，select `GENERIC_PHY` | `drivers/phy/mediatek/Kconfig:19-28` |
| compatible | 仅 `"mediatek,mt8183-ufsphy"` | `drivers/phy/mediatek/phy-mtk-ufs.c:204-206` |
| 时钟 | `clk_bulk_data clks[2]`；名字必须是 `"unipro"`、`"mp"`；`devm_clk_bulk_get` 强制两项都存在 | `drivers/phy/mediatek/phy-mtk-ufs.c:78-82` |
| 寄存器 | `MP_GLB_DIG_8C 0x008C`、`MP_LN_DIG_RX_9C 0xA09C`、`MP_LN_DIG_RX_AC 0xA0AC`、`MP_LN_RX_44 0xB044` | `drivers/phy/mediatek/phy-mtk-ufs.c:15-28` |
| 资源 | 单 `reg` 窗口，`devm_platform_ioremap_resource(pdev,0)` | `drivers/phy/mediatek/phy-mtk-ufs.c:184` |

与 4.19 的关键差异：4.19 用两个可选 `struct clk *`，缺时钟可用；5.15 改成 `clk_bulk_get` 强制两项（`drivers/phy/mediatek/phy-mtk-ufs.c:78-82`）。4.19 MT6785 DTS 的 phy 节点没有 clocks（`sources/ref/xiaomi-mt6785-dev_lineage-24.0/arch/arm64/boot/dts/mediatek/mt6785.dts:3314-3316`），直接搬到 5.15 会 probe 失败。

## 4. SCSI 依赖链

| 项目 | 状态 | 位置 |
|---|---|---|
| `CONFIG_SCSI` | `=y`（built-in） | `arch/arm64/configs/gki_defconfig:329` |
| `CONFIG_BLK_DEV_SD` | `=y`（`sd_mod` built-in） | `arch/arm64/configs/gki_defconfig:331` |
| `CONFIG_SCSI_MQ_DEFAULT` | **NOT_FOUND**；5.15 无条件 blk-mq | 全树 Kconfig/defconfig 0 命中 |
| `scsi_mod` / `sd_mod` | 非模块（对应 `SCSI=y` / `BLK_DEV_SD=y`） | 同上 |
| `SCSI_UFSHCD` | `=y` | `arch/arm64/configs/gki_defconfig:544` |
| `SCSI_UFSHCD_PLATFORM` | `=y` | `arch/arm64/configs/gki_defconfig:549` |
| `SCSI_UFS_DWC_TC_PLATFORM` | `=y`（与本移植无关的 test-chip 平台） | `arch/arm64/configs/gki_defconfig:550` |
| KMI 导出 | `ufshcd.c` 中 `EXPORT_SYMBOL*` 共 **44** 个 | `grep -c EXPORT_SYMBOL drivers/ufs/core/ufshcd.c` |
| ABI 清单 | `android/abi_gki_aarch64` 中 `ufshcd` 命中 **0** | `grep -c ufshcd android/abi_gki_aarch64` |

44 个导出中多数是 `EXPORT_SYMBOL_GPL`；例如 `ufshcd_alloc_host`、`ufshcd_system_suspend` 等。KMI 清单没有 UFS 符号，但 `SCSI_UFSHCD=y` 使这些导出本来就在 vmlinux 中，打开 MTK host 不会新增导出。

## 5. 当前实际配置

| 符号/类别 | gki_defconfig | begonia_gki_defconfig |
|---|---|---|
| `SCSI` | `=y`（:329） | 未设置（继承 gki） |
| `BLK_DEV_SD` | `=y`（:331） | 未设置（继承 gki） |
| `SCSI_UFSHCD` | `=y`（:544） | 未设置（继承 gki） |
| `SCSI_UFS_BSG` | `=y`（:545） | 未设置 |
| `SCSI_UFS_CRYPTO` | `=y`（:546） | 未设置 |
| `SCSI_UFS_HPB` | `=y`（:547） | 未设置 |
| `SCSI_UFSHCD_PLATFORM` | `=y`（:549） | 未设置 |
| `SCSI_UFS_MEDIATEK` | 未设置 | **未设置**（全文无 UFS） |
| `PHY_MTK_UFS` | 未设置 | **未设置** |
| `MMC` | `=y`（:538） | 未设置 |
| `MMC_MTK` | 未设置 | `=y`（:55） |
| `ARCH_MEDIATEK` | 未设置 | `=y`（:14） |
| 其他 MTK | 无任何 `MTK` 条目 | `PINCTRL_MT6785=y`(:20)、`MEDIATEK_WATCHDOG=y`(:41)、`MTK_PMIC_WRAP=y`(:47)、`MFD_MT6397=y`(:48)、`REGULATOR_MT6359=y`(:49) |
| `SCSI_UFS_HWMON` / `SCSI_UFS_FAULT_INJECTION` | 未设置 | 未设置 |

begonia fragment 共 55 行（`arch/arm64/configs/begonia_gki_defconfig:1-55`），全文无 `UFS`、`SCSI_UFS_MEDIATEK`、`PHY_MTK_UFS`。`CONFIG_MTK_SIP` 在目标树 **NOT_FOUND**（无此 Kconfig 符号）。

## 6. DTS binding 合同

| 合同 | 必须/可选 | 位置 |
|---|---|---|
| host compatible | 必须；文档列 `mediatek,mt8183-ufshci`、`mediatek,mt8192-ufshci`；驱动只实现 mt8183 | `Documentation/devicetree/bindings/ufs/ufs-mediatek.txt:9-14`；驱动 `drivers/ufs/host/ufs-mediatek.c:44-47` |
| host `reg` / `interrupts` | 必须（controller 寄存器 + IRQ） | 同 txt `:15`；示例 `:34-45` |
| `phys` | 必须，phandle 指向 M-PHY | 同 txt `:16` |
| `clocks` / `clock-names` | 必须；`clock-names` 至少含 `"ufs"`（core clock） | 同 txt `:17-22` |
| `freq-table-hz` | 必须；长度必须为 `2 × clock-names 数` | 同 txt `:21-25`；`drivers/ufs/host/ufshcd-pltfrm.c:38-105` |
| `vcc-supply` | 必须（文档 required）；驱动还读 `vdd-hba/vcc/vccq/vccq2` | 同 txt `:26`；`drivers/ufs/host/ufshcd-pltfrm.c:142-154` |
| phy compatible | 必须；`mediatek,mt8183-ufsphy`（可带 mt8195 fallback） | `Documentation/devicetree/bindings/phy/mediatek,ufs-phy.yaml:24-30` |
| phy `reg` / `#phy-cells` | 必须；单 reg，`#phy-cells = <0>` | 同 yaml `:32-47` |
| phy `clocks` / `clock-names` | 必须；2 项，名字 `"unipro"`、`"mp"` | 同 yaml `:35-43`；驱动 `drivers/phy/mediatek/phy-mtk-ufs.c:78-82` |

驱动额外消费（不写也能 probe，但会关闭对应特性）：`resets` 三项 `hci_rst/unipro_rst/crypto_rst`（`drivers/ufs/host/ufs-mediatek.c:190-200`）；`mediatek,ufs-boost-crypt`、`mediatek,ufs-support-va09`、`mediatek,ufs-broken-vcc`、`mediatek,ufs-pmc-via-fastauto`（同文件 `:607-619`）；`mediatek,ufs-vcc-by-num`/`-by-ver`（`:792-798`）；可选 `ti,syscon-reset`（`:1557`）；`lanes-per-direction`（`drivers/ufs/host/ufshcd-pltfrm.c:170`）。

目标树 DTS **没有 UFS 节点**：`arch/arm64/boot/dts/mediatek/mt6785.dtsi` 与 `mt6785.dts` 中 grep `ufs/unipro/mphy` 均 0 命中；仅 `mt6785-begonia.dts` 存在（2830 B）。4.19 参考节点（供 P2.21 抄地址/时钟）：host `ufshci@11270000`（compatible mt8183、reg 0x11270000+0x2300、IRQ 104、phys、4 路 clock、resets、`mediatek,refclk_ctrl=<1>`）在 `sources/ref/xiaomi-mt6785-dev_lineage-24.0/arch/arm64/boot/dts/mediatek/mt6785.dts:3280-3311`；phy `phy@11fa0000`（reg 0xc000、`#phy-cells=0`）在 `:3314-3316`。

## 7. 与旧树差异

| 版本 | 文件/符号 | 规模/状态 | 位置 |
|---|---|---|---|
| 4.14 | `ufs-mtk.c` / `ufs-mtk.h` | 2772 / 262 行；vendor fork | `sources/ref/begonia-dev_14.0/drivers/scsi/ufs/ufs-mtk.c:1` |
| 4.14 | `mediatek/mt6785/ufs-mtk-platform.c` / `.h` | 760 / 108 行；MT6785 平台 glue | 同树 `drivers/scsi/ufs/mediatek/mt6785/ufs-mtk-platform.c:1` |
| 4.14 | `CONFIG_MTK_UFS_SUPPORT` | 定义，default n，depends `SCSI_UFSHCD_PLATFORM` | `sources/ref/begonia-dev_14.0/drivers/scsi/ufs/Kconfig:105-117` |
| 4.19 | `ufs-mediatek.c` / `.h` | 2084 / 212 行；已主线化 | `sources/ref/xiaomi-mt6785-dev_lineage-24.0/drivers/scsi/ufs/ufs-mediatek.c:1` |
| 5.15 | `ufs-mediatek.c` / `.h` / `-trace.h` | 1664 / 226 / 59 行 | `drivers/ufs/host/ufs-mediatek.c:1` |

- vops：4.14 在 `ufs-mtk.c:2645-2675`，含 `exit/auto_hibern8/res_ctrl/deepidle_lock/scsi_dev_cfg/program_key/abort_handler` 等 vendor 操作；4.19 在 `ufs-mediatek.c:1927-1949`，去掉 vendor 操作但仍有 `setup_xfer_req/compl_xfer_req/setup_task_mgmt/compl_task_mgmt/auto_hibern8/has_vcc_always_on/has_ufshci_perf_heuristic`；5.15 只剩 `drivers/ufs/host/ufs-mediatek.c:1507-1524` 的通用字段，老回调需重写。
- init/quirks：4.14 init `:833`、init_mphy `:1045`；4.19 reset_control `:641`、reset `:656`、init `:1281`；5.15 init `:856`（8 个见 §2）。4.14 quirk 在 `ufs-mtk.c:449,454,458,462,466`；4.19 host cfg 在 `ufs-mediatek.c:77-83`、`.h:102,108,113`；5.15 dev fixups 在 `ufs-mediatek.c:33-42`，另有 WB quirk `:903`。
- 寄存器：4.14 定义在 `drivers/scsi/ufs/ufshci.h:84,87-97`（含 `XOUFS_ST 0x144`、`MTK_START 0x2100`、`OCS_ERR 0x2244`、`COMMAND_MON 0x2288`、`DATAOUT_MON 0x2290`、`RTT_MON 0x22A0` 等）；4.19 仅 6 个在 `ufs-mediatek.h:19-24`；5.15 在 `drivers/ufs/host/ufs-mediatek.h:16-27`（含 `XOUFS_CTRL 0x140`、`REFCLK 0x144`、`MTK_IP_VER 0x2240`、`DEBUG_SEL_B0..B3`），**偏移宏不能整段照抄**。
- SIP：4.14 用 `mt_secure_call` + 私有 `mtk_secure_api.h`（`sources/ref/begonia-dev_14.0/drivers/scsi/ufs/mediatek/mt6785/ufs-mtk-platform.c:22-24,318,328,348,627,731`；`ufs-mtk.c:507,1053,1063,1277,1382,2204,2211`）；4.19/5.15 改为 `arm_smccc_smc`（5.15 `ufs-mediatek.h:193-200`），FID 0x276 保留。4.14 的 `MTK_SIP_KERNEL_UFS_CTL`/`HW_FDE_UFS_CTL`/`CRYPTO_HIE_CFG_REQUEST` 是 Android 私有调用，**纯 ACK 不可编译**，必须重写。
- DTS：4.14 用通用 `"mediatek,ufshci"` + `"mediatek,ufs_mphy"`（`sources/ref/begonia-dev_14.0/arch/arm64/boot/dts/mediatek/mt6785.dts:2923-2924,2993-2994`）；4.19 改用 `"mediatek,mt8183-ufshci"`/`"mediatek,mt8183-ufsphy"` 并增加 `resets`、`refclk_ctrl`；5.15 沿用 4.19 的 compatible 方案，但 phy 强制 clocks、host 的 `clock-names` 合同更严。

| 可直接复用 | 需适配 | 必须重写/新增 |
|---|---|---|
| 5.15 `drivers/ufs/core`、`ufshcd-pltfrm.c`、`include/ufs/*`；gki 的 `SCSI_UFSHCD/PLATFORM/BSG/CRYPTO=y`；4.19 的 MT6785 地址/IRQ/四路时钟/resets/refclk_ctrl 值；5.15 `ufs-mediatek.c` 主体与 PHY 驱动骨架；SIP FID 0x276 与 bit 语义 | 在 host/phy `of_device_id` 增加 mt6785（或确认沿用 mt8183）；DTS 补 phy 的 `"unipro"/"mp"` 时钟、host 的 `"ufs"` 时钟合同、resets、`phys`、`vcc-supply`；按 5.15 的 vops/clock 框架裁剪 4.19 回调；核对 MT6785 的 refclk/va09/vcc 配置 | 4.14 `ufs-mtk.c` + `mt6785/ufs-mtk-platform.c`（`mt_secure_call`、`mtk_idle`、`mtk_spm_resource_req`、`mtk_secure_api`、FDE 私有调用）；MT6785 专属 SIP 服务端合同（TF-A/EL3）；目标树新增 UFS DTS 节点与 defconfig 开关 |

## 8. 构建可行性 / 最小编译改动

- **无 KMI 冲突**：`SCSI_UFSHCD=y` 已把 44 个 `ufshcd` 导出编进 vmlinux（`drivers/ufs/core/ufshcd.c` 统计），MTK host/PHY 自身 **0 个** `EXPORT_SYMBOL`（两文件 grep 0）；`android/abi_gki_aarch64` 没有 UFS 符号，`build.config.begonia:5` 明确“device kernel is not KMI-compliant by design”。
- **无需 `TRIM_UNUSED_KSYMS` 处理**：gki 未设置该符号，`init/Kconfig:2351-2352` 默认 n；44 个导出不会被裁。
- **无 `MTK_SIP`/`arm-smmu` 编译依赖**：`CONFIG_MTK_SIP` NOT_FOUND；`mtk_sip_svc.h` 只用 ARM SMCCC（`include/linux/soc/mediatek/mtk_sip_svc.h:15-23`）；host 驱动不引用 arm-smmu，binding 也不要求 `iommus`。
- **依赖已满足**：`ARCH_MEDIATEK=y`（fragment :14）、`SCSI_UFSHCD_PLATFORM=y`（gki :549）、`SCSI_UFSHCD=y`（gki :544）、`OF=y`（arm64 默认）。`SCSI_UFS_MEDIATEK=y` 会选择 `PHY_MTK_UFS` 与 `RESET_TI_SYSCON`（`drivers/ufs/host/Kconfig:74-75`），后者只是多编一个 reset 驱动，无 DT 节点时空转。
- **模块 vs 内建**：内建最省事（无 module_outs 变更）；若做模块，需把 `drivers/ufs/host/ufs-mediatek.ko`、`drivers/phy/mediatek/phy-mtk-ufs.ko` 加进 `BUILD.bazel:836-839` 的 `_BEGONIA_MODULE_OUTS`，并确认 GKI 内建 `ufshcd` 的导出可链接。当前 begonia 非 KMI 约束下不阻断。
- **运行时风险**：SMC 0x276 的 7 个功能（VA09/device reset/crypto/refclk/host pwr/get vcc num/device pwr）必须由 TF-A/EL3 实现；否则 `ufs_mtk_init` 的 PHY/时钟/复位序列会失败。4.14 的 vendor SIP 编号不能直接假定 5.15 的 TF-A 已实现，需在 P2.21 先做 SMC 探测。

**打开 UFS 的最小编译改动（仅清单，未执行）**：

1. `arch/arm64/configs/begonia_gki_defconfig` 追加 `CONFIG_SCSI_UFS_MEDIATEK=y`；`CONFIG_PHY_MTK_UFS=y` 可显式写（已被 select，非必须）。
2. DTS 增加 host 节点：`compatible="mediatek,mt8183-ufshci"`、`reg=<0x0 0x11270000 0x0 0x2300>`、`interrupts=<GIC_SPI 104 IRQ_TYPE_LEVEL_LOW>`、`phys=<&ufsphy>`、`clocks`/`clock-names`（至少 `"ufs"`，建议保留 4.19 的 4 路并补 `ufs_sel*` 以启用 clock scaling）、`freq-table-hz`（长度 2×clock-names）、`vcc-supply`、`resets`/`reset-names`（hci/unipro/crypto）、`mediatek,refclk_ctrl=<1>`。
3. DTS 增加 phy 节点：`compatible="mediatek,mt8183-ufsphy"`、`reg=<0x0 0x11fa0000 0x0 0xc000>`、`#phy-cells=<0>`、`clocks=<&...>`、`clock-names="unipro","mp"`。
4. 不改 `drivers/ufs/core`；host/phy 是否加 `mt6785` compatible 由 P2.21 实测决定（4.19 已证明 mt8183 compatible 可绑定 MT6785）；不新增 KMI 清单、不启用 `TRIM_UNUSED_KSYMS`、不改 `android/abi_gki_aarch64`。
