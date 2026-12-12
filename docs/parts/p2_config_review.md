# P2.23 配置复审：35 条 D 类逐条落实（只读调查）

树：`sources/gki/common` @ `port/begonia-5.15-bringup`（5.15.216）；基线 `gki_defconfig`；当前 fragment `arch/arm64/configs/begonia_gki_defconfig`（55 行）。

> 输入校正：任务书中的 `docs/_parts/p2_config_abi.md` 不存在；P2.16 实际产出为 `docs/_parts/p2_cfg.md`，D 清单以 `logs/abi/config_classes.tsv` 的 35 行为准。

**结论摘要**

- 35 条全部应关：18 条父符号 NEED_ADD，17 条 clk 子符号 DROP（父关后由 dep/default 自动 n，实测 0 条残留）。
- 最小 diff 19 行：18 条 not-set（§3）+ `CONFIG_SCSI_UFS_MEDIATEK=y` 1 条；现 proposal patch 35 行可保留，但含 17 行冗余。
- UFS：GKI 已 y 的 4 项 KEEP，只差 MEDIATEK；PHY/RESET 由 select 自动 y，实测仅 3 个 config delta。
- eMMC 私有符号在 5.15 全部不存在，DROP；`MMC_MTK` 保留只因 SD 槽（mmc0 是 eMMC 且 disabled，SD 为 MSDC1，5.15 DTS 尚无节点）。
- Kconfig 求解：`gki_defconfig` + fragment + 18 行 → 7106 行，35/35 为 n，10 个关键 KEEP 全 y。

## 一、35 条逐条表

`frag`=`begonia_gki_defconfig` 现值（—=未写）；`gki`=`gki_defconfig`（—=未写；GKI 侧 `ARCH_MEDIATEK` 未开，见 `artifacts/dist_full.config:334`，D 全 n）。`clk`=`drivers/clk/mediatek/Kconfig`，`pin`=`drivers/pinctrl/mediatek/Kconfig`，dep/default/select 后为行号。`dist_begonia` 中 D 均 y（pinctrl 3043-3056、clk 5350-5403 区块）。

| # | 符号 | frag | gki | Kconfig 依赖/默认/select | 判定 | 证据 |
|---|---|---|---|---|---|---|
| 1 | `COMMON_CLK_MT2712` | — | — | clk:70 dep72 dflt74 sel73 | NEED_ADD | 默认 y、无 select；DTS 无 mt2712 |
| 2 | `COMMON_CLK_MT6797` | — | — | clk:270 dep272 dflt274 sel273 | NEED_ADD | 无 select；DTS 无 mt6797 |
| 3 | `COMMON_CLK_MT7622` | — | — | clk:302 dep304 dflt306 sel305 | NEED_ADD | 无 select；其 select 带出 MOORE(pin:133) |
| 4 | `COMMON_CLK_MT8167` | — | — | clk:363 dep365 dflt367 sel366 | NEED_ADD | 无 select；DTS 无 mt8167 |
| 5 | `COMMON_CLK_MT8167_AUDSYS` | — | — | clk:371 dep373 dflt374 | DROP | 父 8167 关→自动 n |
| 6 | `COMMON_CLK_MT8167_IMGSYS` | — | — | clk:378 dep380 dflt381 | DROP | 父 8167 关→自动 n |
| 7 | `COMMON_CLK_MT8167_MFGCFG` | — | — | clk:385 dep387 dflt388 | DROP | 父 8167 关→自动 n |
| 8 | `COMMON_CLK_MT8167_MMSYS` | — | — | clk:392 dep394 dflt395 | DROP | 父 8167 关→自动 n |
| 9 | `COMMON_CLK_MT8167_VDECSYS` | — | — | clk:399 dep401 dflt402 | DROP | 父 8167 关→自动 n |
| 10 | `COMMON_CLK_MT8173` | — | — | clk:406 dep408 dflt410 sel409 | NEED_ADD | 无 select；DTS 无 mt8173 |
| 11 | `COMMON_CLK_MT8173_MMSYS` | — | — | clk:414 dep416 dflt417 | DROP | 父 8173 关→自动 n |
| 12 | `COMMON_CLK_MT8183` | — | — | clk:421 dep423 dflt425 sel424 | NEED_ADD | 无 select；DTS 无 mt8183 |
| 13 | `COMMON_CLK_MT8183_AUDIOSYS` | — | — | clk:429 dep431 dflt432 | DROP | 父 8183 关→自动 n |
| 14 | `COMMON_CLK_MT8183_CAMSYS` | — | — | clk:436 dep438 dflt439 | DROP | 父 8183 关→自动 n |
| 15 | `COMMON_CLK_MT8183_IMGSYS` | — | — | clk:443 dep445 dflt446 | DROP | 父 8183 关→自动 n |
| 16 | `COMMON_CLK_MT8183_IPU_ADL` | — | — | clk:464 dep466 dflt467 | DROP | 父 8183 关→自动 n |
| 17 | `COMMON_CLK_MT8183_IPU_CONN` | — | — | clk:471 dep473 dflt474 | DROP | 父 8183 关→自动 n |
| 18 | `COMMON_CLK_MT8183_IPU_CORE0` | — | — | clk:450 dep452 dflt453 | DROP | 父 8183 关→自动 n |
| 19 | `COMMON_CLK_MT8183_IPU_CORE1` | — | — | clk:457 dep459 dflt460 | DROP | 父 8183 关→自动 n |
| 20 | `COMMON_CLK_MT8183_MFGCFG` | — | — | clk:478 dep480 dflt481 | DROP | 父 8183 关→自动 n |
| 21 | `COMMON_CLK_MT8183_MMSYS` | — | — | clk:485 dep487 dflt488 | DROP | 父 8183 关→自动 n |
| 22 | `COMMON_CLK_MT8183_VDECSYS` | — | — | clk:492 dep494 dflt495 | DROP | 父 8183 关→自动 n |
| 23 | `COMMON_CLK_MT8183_VENCSYS` | — | — | clk:499 dep501 dflt502 | DROP | 父 8183 关→自动 n |
| 24 | `COMMON_CLK_MT8192` | — | — | clk:506 dep508 dflt510(ARM64) sel509 | NEED_ADD | 仅 ARM64 时默认 y；DTS 无 mt8192 |
| 25 | `COMMON_CLK_MT8516` | — | — | clk:586 dep588 dflt590 sel589 | NEED_ADD | 无 select；DTS 无 mt8516 |
| 26 | `PINCTRL_MT2712` | — | — | pin:83 dep85/86 dflt87 sel88 | NEED_ADD | 默认 y、无 select；DTS 无 mt2712 |
| 27 | `PINCTRL_MT6397` | — | — | pin:185 dep187/188 dflt189(MFD_MT6397) sel190 | NEED_ADD | MFD_MT6397 已 y(frag:48)→默认 y；必须显式关 |
| 28 | `PINCTRL_MT7622` | — | — | pin:128 dep130/131 dflt132 sel133 | NEED_ADD | 默认 y；select 出 MOORE |
| 29 | `PINCTRL_MT8167` | — | — | pin:135 dep137/138 dflt139 sel140 | NEED_ADD | 默认 y；DTS 无 mt8167 |
| 30 | `PINCTRL_MT8173` | — | — | pin:142 dep144/145 dflt146 sel147 | NEED_ADD | 默认 y；DTS 无 mt8173 |
| 31 | `PINCTRL_MT8183` | — | — | pin:149 dep151/152 dflt153 sel154(PARIS) | NEED_ADD | 默认 y；DTS 无 mt8183 |
| 32 | `PINCTRL_MT8192` | — | — | pin:156 dep158/159 dflt160 sel161 | NEED_ADD | 默认 y；DTS 无 mt8192 |
| 33 | `PINCTRL_MT8195` | — | — | pin:163 dep165/166 dflt167 sel168 | NEED_ADD | 默认 y；DTS 无 mt8195 |
| 34 | `PINCTRL_MT8365` | — | — | pin:170 dep172/173 dflt174 sel175 | NEED_ADD | 默认 y；DTS 无 mt8365 |
| 35 | `PINCTRL_MT8516` | — | — | pin:177 dep179/180 dflt181 sel182 | NEED_ADD | 默认 y；DTS 无 mt8516 |

判定统计：KEEP_Y 0 / NEED_ADD 18 / DROP 17 / DEFER 0。NEED_ADD = 8 个 clk 父项 + 9 个直接 pinctrl + `PINCTRL_MT6397`；DROP 的 17 条均为 clk 子项，父项关闭后自动 n，实测 35/35 n。

## 二、专项复核

### 2.1 MMC / eMMC

| 符号 | 5.15 现状 | frag / gki | 判定 | 证据 |
|---|---|---|---|---|
| `MMC_MTK` | 存在 `drivers/mmc/host/Kconfig:1013`（dep HAS_DMA:1014、COMMON_CLK:1015，select REGULATOR:1016、MMC_CQHCI:1017） | `y:55` / — | KEEP_Y | `dtsi:568` mt6785-mmc、`mtk-sd.c:604,629`；eMMC 节点 `dtsi:586` disabled；SD=MSDC1（`p2_ufs20` #12/#13） |
| `MMC_MTK_PRO` | 不存在（grep 0 文件） | — | DROP | 4.14:415=y；4.19 `Kconfig:16`（dep `!MMC_MTK`:18）；5.15 无 |
| `MTK_EMMC_SUPPORT` | 不存在 | — | DROP | 4.14:416；4.19:27 |
| `MTK_EMMC_HW_CQ` | 不存在 | — | DROP | 4.14:419；4.19 仅 `MTK_EMMC_CQ_SUPPORT`；5.15 用 MMC_CQHCI（1017 select） |

**结论**：eMMC 组按“降级/删除”处理 = 3 DROP + 1 KEEP_Y；`MMC_MTK` 的 SD 用途当前无 DTS 消费方（5.15 无 mmc1 节点），仅保编译面。

### 2.2 UFS

| 符号 | 5.15 Kconfig | frag / gki | 判定 | 证据 |
|---|---|---|---|---|
| `SCSI_UFSHCD` | `drivers/ufs/Kconfig:6` | — / `y:544` | KEEP_Y | GKI 核心；distbeg y |
| `SCSI_UFSHCD_PLATFORM` | `drivers/ufs/host/Kconfig:30` | — / `y:549` | KEEP_Y | 平台 host 框架 |
| `SCSI_UFS_MEDIATEK` | `drivers/ufs/host/Kconfig:71` | — / — | NEED_ADD | dep73 `ARCH_MEDIATEK`；select PHY:74、RESET_TI_SYSCON:75 |
| `PHY_MTK_UFS` | `drivers/phy/mediatek/Kconfig:19` | — / — | NEED_ADD(auto) | select 自动 y；显式写可选 |
| `SCSI_UFS_BSG` | `drivers/ufs/core/Kconfig:11` | — / `y:545` | KEEP_Y | 用户态 bsg |
| `SCSI_UFS_CRYPTO` | `drivers/ufs/core/Kconfig:29` | — / `y:546` | KEEP_Y | dep `BLK_INLINE_ENCRYPTION`:31；4.14:269、4.19 gki:238 均 y |

**结论**：只需 `CONFIG_SCSI_UFS_MEDIATEK=y` 一行，自动带出 `PHY_MTK_UFS`、`RESET_TI_SYSCON`（实测 1 行 → +3 delta）。FDE 有 4.14/4.19 两代配置与 crypto hooks（`ufs-mediatek.c:151-159/:215`）支撑，但 MT6785 运行时协商未验证。gap：5.15 DTS 无 ufs 节点，driver/phy 仅 match mt8183（`:44-45`；`phy-mtk-ufs.c:204-205`）。

### 2.3 PMIC / clk / pinctrl 真名与依赖

| 符号 | 5.15 Kconfig | frag / gki | 判定 | 证据 |
|---|---|---|---|---|
| `MTK_PMIC_WRAP` | `drivers/soc/mediatek/Kconfig:37` | `y:47` / — | KEEP_Y | dep RESET_CONTROLLER:39；select REGMAP:40；节点 `dtsi:516-524`，status disabled:523 |
| `MTK_PMIC_WRAP_HAL` | 不存在（0 文件） | — | DROP | 4.14 HAL 功能由 pwrap+regmap+regulator 取代（`p2_pmic2`） |
| `REGULATOR_MT6359` | `drivers/regulator/Kconfig:780` | `y:49` / — | KEEP_Y | dep MFD_MT6397:782 |
| `MFD_MT6397` | `drivers/mfd/Kconfig:931` | `y:48` / — | KEEP_Y | select MFD_CORE:933、IRQ_DOMAIN:934 |
| `COMMON_CLK_MT6785` | `drivers/clk/mediatek/Kconfig:262` | — / — | KEEP_Y | dep264、dflt266、select COMMON_CLK_MEDIATEK:265；默认 y；必须 builtin（`clk-mt6785.c:3436/3486`） |
| `PINCTRL_MT6785` | `drivers/pinctrl/mediatek/Kconfig:109` | `y:20` / — | KEEP_Y | dep OF:111、ARM64:112；dflt113；select PARIS:114 |

真名核对：除 `MTK_PMIC_WRAP_HAL` 外均存在且名称正确；KEEP 项在 `gki_defconfig` 均为 —，靠 fragment 显式 y（`COMMON_CLK_MT6785` 靠 ARCH_MEDIATEK 默认）。

### 2.4 45 处污染与 ABI/KMI

- 45 名单（`p2_module_boundary.md:109`）逐项核对：35 属 D；1 个 `PINCTRL_MTK_MOORE` 是 MT7622 的 select 副作用（pin:133）；`PINCTRL_MTK_V2` 由 PARIS 保留（pin:44）；余 8 个是真实硬件/必要 select。可清的是 36 条，不是 45。
- 实测：18 行落地后 MOORE 消失、V2 仍 y，D 35/35 n，有效差异 64→31（−35 D −1 MOORE +3 UFS）。
- UFS 引入 3 个新 config delta（`SCSI_UFS_MEDIATEK`/`PHY_MTK_UFS`/`RESET_TI_SYSCON`），不在 45 名单内。
- ABI/KMI：三驱动 0 个 `EXPORT_SYMBOL*`（`p2_ufs21_inventory.md:72-75`；`reset-ti-syscon.c` 无导出），KMI 清单 0 个 `ufshcd` → 无新增 ABI 污染、无 KMI 冲突；extra 7916 不变（`p2_cfg.md:87/93`，根因 TRIM=n）。

## 三、与现状差异与建议最小 diff

### 3.1 差异清单

- frag 仅 26-30 关了 3 个非 D 兄弟项（`PINCTRL_MT6765/6779/6797`、`CLK_MT6765/6779`）；D 35 全未关，`dist_begonia` 全 y。
- UFS：frag 缺 `SCSI_UFS_MEDIATEK`（grep 无），gki 已有 UFSHCD/PLATFORM/BSG/CRYPTO 4 项。
- `MMC_MTK=y`（frag:55）与官方 n 不同但有意；`MMC_CQHCI` 由 select 带入，无需写行。
- PMIC/clk/pinctrl 6 项已 y；`COMMON_CLK_MT6785` 无显式行、靠 default y，建议加显式 `=y` 防默认变动（非必需）。
- 现 proposal patch（`docs/_parts/proposal_p2_cfg_defconfig.patch.txt`，35 行）dry-run exit 0，且不含 `PINCTRL_MT6797`、无重复；但 17 条子符号冗余。

### 3.2 建议最小 diff（仅建议，未改文件；frag:30 后插 18 行，UFS 行追加文件尾）

```
+# CONFIG_COMMON_CLK_MT2712 is not set
+# CONFIG_COMMON_CLK_MT6797 is not set
+# CONFIG_COMMON_CLK_MT7622 is not set
+# CONFIG_COMMON_CLK_MT8167 is not set
+# CONFIG_COMMON_CLK_MT8173 is not set
+# CONFIG_COMMON_CLK_MT8183 is not set
+# CONFIG_COMMON_CLK_MT8192 is not set
+# CONFIG_COMMON_CLK_MT8516 is not set
+# CONFIG_PINCTRL_MT2712 is not set
+# CONFIG_PINCTRL_MT6397 is not set
+# CONFIG_PINCTRL_MT7622 is not set
+# CONFIG_PINCTRL_MT8167 is not set
+# CONFIG_PINCTRL_MT8173 is not set
+# CONFIG_PINCTRL_MT8183 is not set
+# CONFIG_PINCTRL_MT8192 is not set
+# CONFIG_PINCTRL_MT8195 is not set
+# CONFIG_PINCTRL_MT8365 is not set
+# CONFIG_PINCTRL_MT8516 is not set
+CONFIG_SCSI_UFS_MEDIATEK=y
```

17 条子符号不写；`PINCTRL_MT6797` 已在 frag:28，不要再加；`MMC_MTK` 不动；UFS 若同时上 DTS，还需 ufs 节点与 mt6785 compatible（另案）。

## 四、EVIDENCE_MISSING

1. MT6785 UFS 运行时：5.15 driver/phy 仅 mt8183 compatible，DTS 无 ufs 节点；验证＝补节点后抓 `ufshcd` probe 日志。
2. UFS FDE/inline crypto 运行时：配置 y，但 keyslot/硬件密钥协商未验证；验证＝fscrypt + UFS debugfs。
3. SD 槽：5.15 DTS 无 mmc1/MSDC1 节点，`MMC_MTK` 当前无消费方；验证＝补 mmc1 节点后插卡。
4. eMMC boot path（若存在 eMMC 变体）：5.15 无 vendor 驱动；“boot_type 拦截”证据来自 4.14（`p2_ufs20` #19）。
5. pwrap/PMIC 运行时：`dtsi:523` status disabled，board `&pwrap` 有覆盖但 mt6359 child 绑定未验证。
6. `MTK_PMIC_WRAP_HAL` 移除后的 charger/ADC 覆盖：无 5.15 对应驱动清单。
7. 未做内核编译验证（仅 Kconfig 求解）；验证＝按 `build.config.begonia` 全量 build。
8. 4.19 无 begonia 专用 defconfig，`k79v1_64`/`k85v1_64` 仅代理证据。

## 五、证据索引

- `logs/abi/config_classes.tsv`（D 35 原始）、`logs/abi/config_diff_all.tsv`
- `artifacts/dist_begonia/.config`、`artifacts/dist_full.config`
- `docs/_parts/proposal_p2_cfg_defconfig.patch.txt`
- `docs/_parts/p2_cfg.md`、`p2_module_boundary.md`、`p2_ufs20.md`、`p2_ufs21_inventory.md`、`p2_pmic2.md`、`p2_mmc2.md`
