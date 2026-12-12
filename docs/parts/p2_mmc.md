# P2.6 MT6785 eMMC / mtk-sd 适配（task-21）

> 状态：**ADAPTED / LOCAL_BUILT** —— 5.15 `mtk-sd` 已识别 MT6785 并带正确 SoC data，单文件编译通过；未上机，整树结论以 Lead 的 `logs/device_build_*.log` 为准。
> 执行：mmc-port ｜ 5.15 树 `sources/gki/common`（5.15.216，`afaaa030c`）｜ 4.14 参考 `sources/ref/xiaomi-begonia-dev_aosp-13`（只读）｜ 4.19 参考 `sources/ref/xiaomi-mt6785-dev_lineage-24.0`（`30485853f`，只读）

## 1. 一句话结论

4.14 begonia 的 eMMC 走的是 **MTK 私有 `ComboA`**，不是 `mtk-sd.c`；5.15 原生 `mtk-sd` 与该 SoC 的寄存器表、DMA 描述符、4.19 同 SoC 厂商驱动逐项一致，**只需补 SoC data + DT 节点即可用**。已补 `mt6785_compat` 与 `mediatek,mt6785-mmc`，`clang` 编译 0 error/0 warning。真正未闭环的是 DT（时钟、pinctrl、HS400 延时）与三处厂商差异，见 §10。

## 2. 4.14 实际驱动判定：`ComboA`，`mtk-sd.c` 未编译

| 证据 | 位置 | 说明 |
|---|---|---|
| `CONFIG_MMC_MTK_PRO=y` | `arch/arm64/configs/begonia_user_defconfig:3694` | 私有 MSDC 驱动总开关 |
| `# CONFIG_MMC_MTK is not set` | 同文件 `:3707` | 原生 `mtk-sd.o` 不参与构建 |
| `obj-$(CONFIG_MMC_MTK) += mtk-sd.o` | `drivers/mmc/host/Makefile:25` | 被上一行关掉 |
| `obj-$(CONFIG_MMC_MTK_PRO) += mediatek/` | 同文件 `:101` | 进入私有目录 |
| `obj-$(CONFIG_MMC_MTK_PRO) += ComboA/` | `drivers/mmc/host/mediatek/Makefile:49` | 唯一实际编进的实现 |
| `msdc-y += sd.o … mt6785/msdc_cust.o autok_dvfs.o` | `ComboA/Makefile:41-50` | MT6785 专属 cust/autok 参与构建 |
| `DT_COMPATIBLE_NAME "mediatek,msdc"` | `ComboA/mt6785/msdc_cust.h:35`；`mt6785/msdc_cust.c:81-84` | OF 匹配表 |
| `of_match_table = msdc_of_ids` | `ComboA/sd.c:5600-5611` | 平台驱动绑定 |
| `msdc0: msdc@11230000 { compatible = "mediatek,msdc"; }` | 4.14 `mt6785.dts:2901-2905` | 与上表匹配，故 ComboA 必绑定 |

结论：4.14 的 `drivers/mmc/host/mtk-sd.c` 是死代码（其中 `:1511` 写 `0xffff4089` 不能作为 begonia 实机行为证据）。ComboA 还带 `autok.c` 运行时校准、`mtk_hw_fde.c` 硬件加解密、cmdq/cqhci（`sd.c:5299-5303`），这些是 5.15 主线的能力缺口。

## 3. 5.15 `mtk-sd` 可用性结论

- 5.15 驱动本身已具备 eMMC 8-bit、HS200/HS400 tuning、CQE、64-bit DMA、DMA64 描述符扩展（`mtk-sd.c:332-364`、`2287-2302`、`2729-2747`）。
- 寄存器偏移与 4.14 ComboA **逐项相同**：`MSDC_CFG 0x0`、`SDC_CFG 0x30`、`SDC_CMD 0x34`、`SDC_RESP0 0x40`、`SDC_ADV_CFG0 0x64`、`EMMC_IOCON 0x7c`、`MSDC_DMA_SA 0x90`、`MSDC_DMA_CFG 0x9c`、`MSDC_PATCH_BIT 0xb0`、`PATCH_BIT1 0xb4`、`PAD_TUNE0 0xf0`、`EMMC50_PAD_DS_TUNE 0x188`、`EMMC50_CFG0 0x208`（5.15 `:52-83` vs ComboA `msdc_reg.h:20-96`）。
- GPDMA/BDMA 描述符字段与位宽完全一致（5.15 `:332-364` vs 4.19 `mtk-msdc.h:110-142`）。
- 5.15 原先只缺 `mt6785` 的 `of_device_id` 与 SoC data；本次已补。

## 4. 代码改动（仅 1 个文件，+16 行）

`drivers/mmc/host/mtk-sd.c`：
- `:588-601` 新增 `mt6785_compat`；`:613` 新增 `{ "mediatek,mt6785-mmc", &mt6785_compat }`。
- 未改任何 init/timing/校验逻辑；未动 `BUILD.bazel`、defconfig、DTS、pinctrl、clk。

## 5. SoC data 字段表（值+证据）

4.19 的 `mt6785_compat` 在 `drivers/mmc/host/mtk-sd.c:522-532`；5.15 对应结构在 `:391-403`。

| 字段 | 值 | 4.19 证据 | 5.15 使用点 | 说明 |
|---|---|---|---|---|
| `clk_div_bits` | 12 | `:523` | `:2670-2673`、`:877-933` | 12-bit 分频，决定 f_min |
| `recheck_sdio_irq` | false | 4.19 无此字段（5.15 新增） | `:1174`、`:1556` | eMMC 非 SDIO，false |
| `hs400_tune` | false | `:524` | `:986`、`:2260` | 仅 MT8173 专用路径 |
| `pad_tune_reg` | `MSDC_PAD_TUNE0`(0xf0) | `:525` | `:1674`、`:2816` | 有 top_base 时走 top 调优 |
| `async_fifo` | true | `:526` | `:1731-1752` | 异步 FIFO，RESPWAIT=3 |
| `data_tune` | true | `:527` | `:1757-1769` | RX/CMD delay 由 tuning 扫描 |
| `busy_check` | true | `:528` | `:1728-1729` | 清 PATCH_BIT1 bit7 |
| `stop_clk_fix` | true | `:529` | `:1719-1726` | STOP_DLY=3 + FIFO validsel |
| `enhance_rx` | true | `:530` | `:1734-1740` | 置 `SDC_RX_ENH_EN`（top） |
| `support_64g` | true | `:531` | `:1754`、`:2693-2703` | 36-bit DMA mask / BDMA 扩展长度 |
| `use_internal_cd` | false | 4.19 无此字段（5.15 新增） | `:2677` | 非 removable，禁用内部 CD |

## 6. 中断 / 时钟 / 电源映射

| 项 | 4.14 begonia | 5.15 要求（DT 应写） |
|---|---|---|
| 寄存器窗 | msdc0 `0x11230000/0x10000` + 独立 top 节点 `0x11f50000/0x1000`（`mt6785.dts:2901-2921`） | 同一节点两段 reg：`0x11230000/0x1000`、`0x11f50000/0x1000`（probe `:2608-2618` 取 resource 0/1） |
| IRQ | `GIC_SPI 101, LEVEL_LOW`（`:2904`） | 同名同值（`:2636`） |
| source | `INFRACFG_AO_MSDC0_SCK_CG`（门控，`cust_mt6785_msdc.dtsi:37-38`） | 源时钟 mux `TOP_MUX_MSDC50_0`，name `"source"`（`:2551-2553`）；门控拆到 `source_cg` |
| hclk | `<&infracfg_ao INFRACFG_AO_MSDC0_CG>`（`cust:38-39`） | 同名 clock，name `"hclk"`（`:2555-2557`） |
| source_cg | 4.14 无独立项（合并在 clock[0]） | `INFRACFG_AO_MSDC0_SCK_CG`，name `"source_cg"`（可选，`:2564-2566`） |
| AES clk | `INFRACFG_AO_AES_UFSFDE_CG`（`cust:39-40`） | 5.15 无 FDE 集成，**不要**放进 clocks |
| vmmc | `<&mt_pmic_vemc_ldo_reg>`（`cust:36`） | `vmmc-supply`（`mmc_regulator_get_supply`，core/regulator.c:245） |

## 7. defconfig

`arch/arm64/configs/begonia_gki_defconfig:55` 已有 `CONFIG_MMC_MTK=y`（本轮期间由 Lead/并行任务加入）。它 `select MMC_CQHCI`（`drivers/mmc/host/Kconfig:1013-1021`），GKI 已有 `CONFIG_MMC=y`、`CONFIG_MMC_CRYPTO=y`，**无新增行**；不要再加 `CONFIG_MMC_MTK_PRO`。

## 8. DT mmc0 节点属性清单（给 DT 工程师）

**必需**（缺一 probe 即失败或功能不成立）：
`compatible = "mediatek,mt6785-mmc"`；两段 `reg` 同上；`interrupts = <GIC_SPI 101 IRQ_TYPE_LEVEL_LOW>`；`clocks`/`clock-names` 三时钟（source/hclk/source_cg）；`pinctrl-names = "default","state_uhs"` 与 `pinctrl-0/-1`（5.15 probe `:2642-2661` 硬性检查，**当前 `mt6785.dtsi:385-414` 缺失**）；`bus-width=<8>`；`non-removable`；`no-sd`；`no-sdio`；`max-frequency=<200000000>`；`vmmc-supply=<&mt_pmic_vemc_ldo_reg>`；`status="okay"`。

**建议首批启用**：`cap-mmc-highspeed`、`mmc-ddr-1_8v`、`mmc-hs200-1_8v`（mmc core 解析：`drivers/mmc/core/host.c:361-399`）。

**延后/需实测**：`mmc-hs400-1_8v` + `hs400-ds-delay`（不给属性时 5.15 仍把 0 写进 `PAD_DS_TUNE`，`:2287-2297`，静态 DS 延时为 0 风险高；4.19 rosemary 的 `0x12814` 只是同 SoC 参考，不是 begonia 实测）；`supports-cqe`（5.15 `:2539-2541`；4.19 用 `mediatek,cqhci`，`:26`）。

**4.14 遗留、5.15 不解析，必须删除或改名**：
`index`、`clk_src`、`pinctl`、`pinctl_hs400`、`pinctl_hs200`、`register_setting`、`host_function`、`bootable`、`cd_level`、`cd-gpios`、时钟名 `msdc0-clock/msdc0-hclock/msdc0-aes-clock`。5.15 会静默忽略未知属性，**不会报错但也不会生效**，比报错更危险。

## 9. 验证记录

临时 O= 树（`/tmp/mtk-check`，从设备构建的 `.config` 复制后 `scripts/config -e MMC_MTK`，不改源树）：
`make O=/tmp/mtk-check ARCH=arm64 LLVM=1 olddefconfig prepare && make O=/tmp/mtk-check ARCH=arm64 LLVM=1 drivers/mmc/host/mtk-sd.o`
→ `CC drivers/mmc/host/mtk-sd.o`，无 warning，产物 614284 bytes；`olddefconfig` 自动带出 `CONFIG_MMC_CQHCI=y`。脚本 `D:\Project\REDMI\__wsl\mmc\check_mtk_sd.sh`。

## 10. 风险 / UNVERIFIED

1. **PATCH_BIT1 值不同**：5.15 写 `0xffff4089`（`:1716`），4.19 MT6785 写 `0xfffe4089`（`:1766`），差 bit16。未改；若实机 init/读写异常，这是第一个对照点。
2. **CKGEN 写保护缺失**：4.19 在改 `MSDC_PATCH_BIT` 的 CKGEN 位前后 gate `src_clk_cg`（`:1745-1765`），5.15 `init_hw` 无此保护（`:1714-1716`）；MT6785 可能因此 data timeout。UNVERIFIED。
3. **HS400 DS 延时**：begonia 无静态值（4.14 靠 ComboA autok）；5.15 默认 0。HS400 首批不要开，先 HS200。
4. **pinctrl 阻塞**：5.15 probe 强制 `devm_pinctrl_get` + `default`/`state_uhs`，当前 DT 没有 pinctrl 节点/状态，`mmc0` 仍 disabled。需 DT+pinctrl 侧补齐，非本驱动可绕过（不应为绕过而关检查）。
5. **CQE 未启用**：5.15 与 4.19 的 CQ MMIO 基址/任务描述符一致（`:2737-2740` vs 4.19 `:3212-3216`），但首批不开；开启后需单独验证。
6. **硬件加解密缺失**：ComboA 有 `sw-cqhci-crypto.c`/`mtk_hw_fde.c`，5.15 `MMC_MTK` 未接 inline crypto；依赖 FBE 的 Android 数据分区不能直接沿用，属功能缺口而非启动阻塞。
7. **未上机**：以上均为静态/编译证据；eMMC 枚举、分区、读写、HS200/HS400 稳定性全部 UNVERIFIED。
