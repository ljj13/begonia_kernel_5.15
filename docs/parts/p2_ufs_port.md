# P2.21 — MT6785 / begonia UFS 2.1 移植（host + PHY + reset + defconfig + bootdevice）

状态：代码已落盘（2026-12-12 22:16–22:17，早于 r6 构建启动；按 lead 指示未回滚），dtc/checkpatch 静态通过，**未上机验证**。硬件数值均带 `文件:行号`；无依据项见 §7，未编造属性。

## 1. 改动清单（4 个文件）

| 文件 | 行 | 改动 |
|---|---|---|
| `arch/arm64/boot/dts/mediatek/mt6785.dtsi` | 34 | `+ #include <dt-bindings/reset/ti-syscon.h>`（ASSERT_SET/DEASSERT_SET/STATUS_NONE） |
| 同上 | 299-332 | `infracfg_ao` 兼容串追加 `"simple-mfd"`；新增 `infracfg_rst: reset-controller`（`ti,syscon-reset`，3 条 UFS reset 位） |
| 同上 | 636-670 | 新增 `ufshci@11270000`（636）与 `ufs-phy@11fa0000`（662），dtsi 内 `status="disabled"` |
| `arch/arm64/boot/dts/mediatek/mt6785-begonia.dts` | 75-88 | `&ufsphy { status="okay"; };`、`&ufshci { vcc-supply=<&mt_pmic_vemc_ldo_reg>; status="okay"; };` |
| `arch/arm64/configs/begonia_gki_defconfig` | 57-62 | UFS 分组注释 + `CONFIG_SCSI_UFS_MEDIATEK=y` |
| `drivers/ufs/host/ufs-mediatek.c` | 1564-1578 | `skip_reset:` 后 `device_rename(dev,"bootdevice")` + `pdev->name` 同步 |

`git diff --stat`（DTS/defconfig 在本树是 `??` untracked，P2.15 新建，diff 不显示；唯一 tracked 改动）：
```
 drivers/ufs/host/ufs-mediatek.c | 13 +++++++++++++
```
driver 片段：`1572: err = device_rename(dev, "bootdevice");` / `1576: to_platform_device(dev)->name = dev->kobj.name;`（1573-1575 为 -ENODEV 时 dev_warn）。

## 2. DTS 最终节点（注释行省略，正文见文件）

### 2.1 infracfg_ao + reset（mt6785.dtsi:299-332；模板 4.19 `mt6785.dts:597-623`）
```dts
infracfg_ao: syscon@10001000 {
	compatible = "mediatek,mt6785-infracfg_ao", "syscon", "simple-mfd";
	reg = <0 0x10001000 0 0x1000>;		/* mt6785.dts:451-455 */
	#clock-cells = <1>;
	infracfg_rst: reset-controller {
		compatible = "ti,syscon-reset";
		#reset-cells = <1>;
		ti,reset-bits = <
			0x130 15 0x134 15 0 0 (ASSERT_SET | DEASSERT_SET | STATUS_NONE) /* 0 hci_rst */
			0x140  7 0x144  7 0 0 (ASSERT_SET | DEASSERT_SET | STATUS_NONE) /* 1 unipro_rst */
			0x150 21 0x154 21 0 0 (ASSERT_SET | DEASSERT_SET | STATUS_NONE) /* 2 crypto_rst */
		>;
	};
};
```

### 2.2 host（mt6785.dtsi:636-654）
```dts
ufshci: ufshci@11270000 {
	compatible = "mediatek,mt8183-ufshci";
	reg = <0 0x11270000 0 0x2300>;
	interrupts = <GIC_SPI 104 IRQ_TYPE_LEVEL_LOW>;
	phys = <&ufsphy>;
	clocks = <&infracfg_ao INFRACFG_AO_UFS_CG>,
		 <&infracfg_ao INFRACFG_AO_UNIPRO_SCK_CG>,
		 <&infracfg_ao INFRACFG_AO_UFS_MP_SAP_BCLK_CG>,
		 <&infracfg_ao INFRACFG_AO_AES_UFSFDE_CG>;
	clock-names = "ufs", "unipro", "mp", "aes";
	freq-table-hz = <0 0>, <0 0>, <0 0>, <0 0>;
	resets = <&infracfg_rst 0>, <&infracfg_rst 1>, <&infracfg_rst 2>;
	reset-names = "hci_rst", "unipro_rst", "crypto_rst";
	status = "disabled";
};
```

### 2.3 PHY（mt6785.dtsi:662-670；窗口 4.19 `mt6785.dts:3314-3318`）
```dts
ufsphy: ufs-phy@11fa0000 {
	compatible = "mediatek,mt8183-ufsphy";
	reg = <0 0x11fa0000 0 0xc000>;
	clocks = <&infracfg_ao INFRACFG_AO_UNIPRO_SCK_CG>,
		 <&infracfg_ao INFRACFG_AO_UFS_MP_SAP_BCLK_CG>;
	clock-names = "unipro", "mp";
	#phy-cells = <0>;
	status = "disabled";
};
```
begonia.dts:81-88 置 `okay` 并补 `vcc-supply = <&mt_pmic_vemc_ldo_reg>`（label 在 `mt6359.dtsi:223`，generic `mt6785.dts` 不含 mt6359.dtsi，故不放 dtsi）。

## 3. 驱动名 ↔ DTS 对照表

| 驱动侧（文件:行号，字符串） | DTS 侧 | 4.14/4.19 依据 |
|---|---|---|
| `ufs-mediatek.c:45` of_match `"mediatek,mt8183-ufshci"` | dtsi:637 `compatible` | 4.19:3282；4.14:2925 |
| `ufs-mediatek.c:244` `devm_of_phy_get_by_index(dev,np,0)` | dtsi:640 `phys=<&ufsphy>`（单 phy） | 4.19:3284 |
| `ufs-mediatek.c:182/195-199` `hci_rst`/`unipro_rst`/`crypto_rst` | dtsi:649-651 `resets=<&infracfg_rst 0/1/2>` + 同名 `reset-names` | 4.19:3288-3290；4.14 位定义 `ufs-mtk-platform.h:47-66` |
| `phy-mtk-ufs.c:80-81` clk_bulk `"unipro"`,`"mp"` | dtsi:665-667 | 4.19 phy 无 clocks（host 代管），5.15 必须自带 |
| `ufshcd-pltfrm.c:38/51/61/73` 按 `clock-names` 数解析 `freq-table-hz`（2 cell/项，缺/数不对 -EINVAL） | dtsi:642-647（4 时钟 ↔ **4 组** `<0 0>`） | 4.19:3285-3301（4 组） |
| `ufshcd-pltfrm.c:176-188` `vdd-hba`/`vcc`/`vccq`/`vccq2` 可选（缺省 info "assuming enabled"） | begonia.dts:86 `vcc-supply`（binding required） | 4.19:3303；4.14:2947 `vcc-voltage=<3000000>` |
| `ufs-mediatek.c:1530-1565` 找 `ti,syscon-reset` + device_link 等 supplier | dtsi:316-331（`syscon`+`simple-mfd` 父节点下的子设备） | 4.19:597-623 |

### 3.1 clock-names ↔ 5.15 clk-mt6785.c ↔ 4.14 宏/ID

| clock-names | 5.15 宏 / id | 5.15 gate 注册（clk-mt6785.c） | 4.14 宏 / id（同值） |
|---|---|---|---|
| `"ufs"` | `INFRACFG_AO_UFS_CG` 79 | `"infra_ufs"`，parent `fufs_sel`（:1739） | 同宏 79（4.14 mt6785-clk.h:294） |
| `"unipro"` | `INFRACFG_AO_UNIPRO_SCK_CG` 62 | `"infra_unipro_sck"`，parent `fufs_sel`（:1705） | 同宏 62（:277） |
| `"mp"` | `INFRACFG_AO_UFS_MP_SAP_BCLK_CG` 64 | `"infra_ufs_mp_sap_bck"`，parent `fufs_sel`（:1709） | 同宏 64（:279） |
| `"aes"` | `INFRACFG_AO_AES_UFSFDE_CG` 80 | `"infra_aes_ufsfde"`，parent `faes_ufsfde_sel`（:1741） | 同宏 80（:295） |

注：4.14 的 `ufs_0_clk/ufs_1_clk/ufs_2_clk/ufs_mbck_clk` 命名在 4.14 树 `drivers/` 内 grep 0 命中（§7.1），故以上表用 4.14 dt-bindings 宏/ID 作映射，不用查不到的字符串。

## 4. freq-table-hz 结论
写了 **4 组** `<0 0>`，与 4 个 `clock-names` 严格一一对应（dtsi:642-647）。依据：`ufshcd-pltfrm.c:38` 取 `clock-names` 项数 N，`:51-63` 要求 `freq-table-hz` 存在且长度 = 2N，否则 `:61 dev_err("%s len mismatch")` 后失败 → HBA 初始化中止、时钟不 enable。dtc 反编译确认 8 cell（4 对）。

## 5. device_rename 位置与理由
`ufs-mediatek.c:1564 skip_reset:` 之后、`ufshcd_pltfrm_init()`（:1579）之前，即 **pinctrl/PHY/时钟任何操作之前**（均在 `ufshcd_pltfrm_init → ufshcd_init → ufs_mtk_init` 内）。理由：`drivers/of/platform.c:88-93` 用 `dev_set_name("%llx.%pOFn")` 生成 `11270000.ufshci`，而 ROM `fstab.mt6785:12-16` 写死 `/dev/block/platform/bootdevice/by-name/*`；DT 改名无法生成该平台设备名，只能 probe 早期 rename，SCSI host/block 设备创建后才继承 `bootdevice` 路径。4.14 `ufs-mtk.c:877`、4.19 `mtk-sd.c:3047` 同法。

## 6. 静态校验（原文）
```
$ cpp -nostdinc ... mt6785-begonia.dts && dtc -I dts -O dtb -o /tmp/begonia.dtb /tmp/begonia.dts; echo DTC_EXIT=$?
DTC_EXIT=0
$ cpp ... mt6785.dts ... && dtc ...; echo DTC_EXIT2=$?
DTC_EXIT2=0
$ dtc -I dtb -O dts /tmp/begonia.dtb | grep -A12 ufshci@11270000
	clocks = <0x0d 0x4f 0x0d 0x3e 0x0d 0x40 0x0d 0x50>;  /* 79/62/64/80 */
	clock-names = "ufs\0unipro\0mp\0aes";
	freq-table-hz = <0x00 0x00 0x00 0x00 0x00 0x00 0x00 0x00>;
	resets = <0x13 0x00 0x13 0x01 0x13 0x02>; status = "okay"; vcc-supply = <0x11>;
$ git diff drivers/ufs/host/ufs-mediatek.c | perl scripts/checkpatch.pl --no-tree -
total: 0 errors, 0 warnings, 19 lines checked
Your patch has no obvious style problems and is ready for submission.
```
`make dt_binding_check` 未跑（全树 schema 成本高、且会与 r6 构建抢 IO），按要求只做局部 dtc。

## 7. EVIDENCE_MISSING / 未添加的属性
1. **4.14 gate 字符串名**（`ufs_0_clk…ufs_mbck_clk`）：4.14 树 `drivers/` grep 0 命中 ⇒ 无法证明其位号；改用 4.14 dt-bindings 宏/ID（§3.1）。
2. **reset 条目号 0/1/2 的 SoC 文档出处**：仅 4.19 dts 顺序 + 4.14 `ufs-mtk-platform.h:47-66` 位号，间接证据。
3. **PHY 校准/tuning**：5.15 `phy-mtk-ufs` 无 DT 校准属性（binding 只有 clocks），4.14/4.19 dts 也无；link 不稳需另找 MTK 参数。
4. **TF-A refclk bit3**：5.15 走 `arm_smccc`/`mtk_sip_svc`（ufs-mediatek.c:275-318），DTS 无 `mediatek,refclk_ctrl`（4.19:3306 有、5.15 0 命中），refclk 模式由 SMC/固件决定；bit3 语义树内无据 ⇒ 未添加属性。
5. **`vcc-supply` 是否真有 regulator 可用**：`mt6359.dtsi:223` 有 ldo_vemc，但须该板 regulator probe 后才可用；未上机 ⇒ EVIDENCE_MISSING（binding 侧已满足）。
6. **未做实例运行验证**：无设备，所有"能启动"结论未证实。
7. `begin -1`：本任务 dtc/checkpatch 未产生该标记，推测属 P2.22 构建日志，未处理。

## 8. 风险 / 复杂度
- `"aes"` 时钟 5.15 驱动从不 enable（树内 0 引用），保留依据是 4.19:3285-3287；上机 inline crypto 异常时首个怀疑点。
- `simple-mfd` 来自 4.19:599-602；不加则 `of_platform` 不 populate reset 子设备（of/platform.c:24-32、:392-404），`ti,syscon-reset` 不 probe，UFS 永久 -EPROBE_DEFER。
- 4.14 私有 `mt_secure_call`/`mtk_idle`（UFS 与 SPM/idle 交互）**未迁移**（BLOCKED）：5.15 无对应调用；suspend/idle 冲突需单独评估。
- defconfig:58 注释写 `Kconfig:69-75`，实际 `drivers/ufs/host/Kconfig:71-75`；仅注释偏差，构建窗口结束后修（不改逻辑）。

## 9. cfg-review 18 条清理建议
**未落盘**。当前 defconfig 只有 5 条 `# ... is not set`（pinctrl 3 + COMMON_CLK 2，:26-30），与 UFS 改动无交集；`:62 CONFIG_SCSI_UFS_MEDIATEK=y` 是纯新增，不依赖也不冲突那 18 条清理。

## 10. 上机验证清单（boot 后）
- `dmesg | grep -iE "ufs|mphy|bootdevice"`：ufs_mtk probe、PHY power on、rename 无 warn。
- `ls -l /sys/devices/platform/bootdevice`、`ls /sys/bus/platform/drivers/ufshcd-mtk`。
- `ls -l /dev/block/platform/bootdevice/by-name/`（system/vendor/userdata…）。
- 失败先看 `dmesg | grep -i "refclk\|hci_rst\|probe failed"`。

## 11. 回滚
- tracked：`git checkout -- drivers/ufs/host/ufs-mediatek.c`（只回滚本任务 13 行）。
- untracked（无 git 基线）：按 §1 行号删除 mt6785.dtsi 的 34/299-332/636-670 三块、begonia.dts:75-88、defconfig:57-62，或从构建机 P2 备份恢复；**不要** 对这 3 个文件用 `git checkout`。
