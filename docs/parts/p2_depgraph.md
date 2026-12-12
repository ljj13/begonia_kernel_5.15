# P2.22 UFS 依赖图（begonia / MT6785 / 5.15 GKI）

> 只读调查；证据均为 `文件:行号`（5.15 树 = `sources/gki/common`，4.14 = `sources/ref/begonia-dev_14.0`，4.19 = `sources/ref/xiaomi-mt6785-dev_lineage-24.0`）。
> 状态口径：DONE=5.15 已具备；MISSING=需新增（写明落点）；BLOCKED=依赖内核外（TF-A/ROM/LK）；UNKNOWN=需上机验证。

## 0. 两个直接决定 P3 的结论

**TF-A/EL3（SMC 0x276）= 部分 DONE，关键位 BLOCKED。**
- 5.15 只用 `arm_smccc_smc` 走 `MTK_SIP_UFS_CONTROL`（FID 0x276）：`drivers/ufs/host/ufs-mediatek.h:83-90`（bit0 VA09、bit1 DEVICE_RESET、bit2 CRYPTO、bit3 REF_CLK、bit5 HOST_PWR、bit6 GET_VCC_NUM、bit7 DEVICE_PWR），封装见 `:193-200`；FID 编码 `include/linux/soc/mediatek/mtk_sip_svc.h:15-23`。
- 原厂 4.14 已可见 cmd=1（VA09，`.../mediatek/mt6785/ufs-mtk-platform.c:627,731`）与 cmd=2（device reset，`:318-328`），与 5.15 bit0=1/bit1=2 数值一致 → 原厂 TF-A 至少实现这两位，**bit0/bit1 = DONE（间接证据）**。
- 5.15 的 refclk 走 SMC bit3：`ufs-mediatek.c:285,309,318` 且无 `mediatek,refclk_ctrl` 属性解析（grep 0）；4.14 却用 `clk_buf_ctrl(CLK_BUF_UFS,...)`（`ufs-mtk-platform.c:245-286,612,738`），**从未用过 cmd=3** → 原厂 TF-A 对 bit3 无证据，而 5.15 无 clk-buf 驱动，**refclk 使能 = BLOCKED（TF-A）**（首启若 26M 默认常开可侥幸过，休眠/门控必现）。
- bit2/5/6/7 无任何 4.14 对应调用 → **UNKNOWN**；其中 crypto 失败只降级（`ufs-mediatek.c:156-160`），host/device pwr 只影响 LPM。

**bootdevice 命名 = MISSING（可改内核），不是 BLOCKED。**
- 4.14 在 probe 里 `device_rename(hba->dev,"bootdevice")`（`drivers/scsi/ufs/ufs-mtk.c:860-885`，调用在 :877），sysfs 变 `/devices/platform/bootdevice`，fstab 才能用 `/dev/block/platform/bootdevice/by-name/*`（`/tmp/p2_ufs20/rd/fstab.mt6785:12-16`）。
- 5.15 全树无 "bootdevice"；DT 平台设备名由 `of_device_make_bus_id` 生成 `%llx.%pOFn`（`drivers/of/platform.c:67-95`，reg 基址+节点名）→ 实际会是 `11270000.ufshci`，路径为 `/dev/block/platform/11270000.ufshci`，fstab 全部找不到。
- 5.15 `device_rename` 已导出（`drivers/base/core.c:4297`，EXPORT_SYMBOL_GPL）→ 在 5.15 `ufs-mediatek.c` probe 早期补一行即可，**MISSING**；只有"内核完全冻结"时才退化为 BLOCKED（改 ROM fstab/ramdisk）。

## 1. 依赖表

### A. 时钟（provider 全部已注册）
| 节点 | 5.15 状态 | 证据 / 说明 |
|---|---|---|
| TOP_MUX_FUFS (fufs_sel) | DONE | `drivers/clk/mediatek/clk-mt6785.c:1225-1229`；ID `include/dt-bindings/clock/mt6785-clk.h:52`；5 个 infra gate 的 parent（见下）。 |
| APMIXED_UFS26M | DONE（gate 已注册） | `clk-mt6785.c:1871`（"apmixed_ufs26m", parent f_f26m_ck, shift9）；ID `mt6785-clk.h:193`。 |
| 26M 消费/使能（clk-buf/ref_clk） | **UNKNOWN** | 5.15 无 `clk_buf_ctrl` 调用（drivers/arch grep 0）、`APMIXED_UFS26M` 无 DT 消费者；4.14 用 `clk_buf_ctrl(CLK_BUF_UFS,...)`（`ufs-mtk-platform.c:284-286,612,738`）。**上机验证见 §4-2**。 |
| INFRACFG_AO_UFS_CG | DONE | `clk-mt6785.c:1739-1740`（"infra_ufs", fufs_sel, shift28）；ID `:294`。 |
| UFS_AXI_CG | DONE | `clk-mt6785.c:1758-1759`（"infra_ufs_axi", axi_sel, shift5）；ID `:302`。 |
| UFS_TICK_CG | DONE | `clk-mt6785.c:1743-1744`（shift30）；ID `:296`。 |
| UFS_MP_SAP_BCLK_CG | DONE | `clk-mt6785.c:1709-1710`（shift13）；ID `:279`。 |
| AES_UFSFDE_CG | DONE | `clk-mt6785.c:1741-1742`（parent faes_ufsfde_sel, shift29）；ID `:295`。 |
| TOP_MUX_FAES_UFSFDE | DONE | `clk-mt6785.c:1218-1222`（"faes_ufsfde_sel"）；ID `:51`。 |
| DTS 时钟消费（clock-names + freq-table-hz） | **MISSING** | 5.15 `mt6785.dtsi` 无 UFS 节点。`ufshcd-pltfrm.c:43-51`：无 `freq-table-hz` 直接返回且 **不建 clock 列表**；`ufs-mediatek.c:747-777` 只按名识别 "ufs_sel"/"ufs_sel_max_src"/"ufs_sel_min_src"（缺则仅关 clk-scaling）。落点：`mt6785.dtsi` 新增 UFS 节点，照 4.19 `mt6785.dts:3285-3300`（clocks/names/freq-table）写 4 组 `<0 0>`。 |
| provider 节点 | DONE | `mt6785.dtsi:292-308` topckgen/infracfg_ao/apmixed 均注册；`clk-mt6785.c:3464-3470` CLK_OF_DECLARE。 |

### B. 复位
| 节点 | 状态 | 证据 |
|---|---|---|
| 驱动侧 reset 名/数量 | DONE | `ufs-mediatek.c:182`（devm_reset_control_get）、`:190-200` 取 hci_rst/unipro_rst/crypto_rst、`:163-175` assert/deassert；取不到只置 NULL（软可选）。 |
| RESET_TI_SYSCON 驱动/Kconfig | DONE | `drivers/reset/reset-ti-syscon.c:221`（"ti,syscon-reset"）；`drivers/reset/Kconfig:242-251`；`drivers/ufs/host/Kconfig:71-75` select。 |
| reset 控制器 DTS（MT6785 bit 表） | **MISSING** | 5.15 `mt6785.dtsi` 无 reset 节点。4.19 模板：`mt6785.dts:603-624` infracfg_ao 加 "simple-mfd"（:603）+ 子节点 `infracfg_rst`（:607，`ti,reset-bits` :611：0x130/15、0x140/7、0x150/21，ASSERT/DEASSERT/STATUS_NONE）；UFS `resets=<&infracfg_rst 0..2>` 见 `:3305-3307`。必须加 "simple-mfd"：`drivers/of/platform.c:24-32`、`:392-398` 只对 bus-match 节点递归建子设备。 |

### C. 电源
| 节点 | 状态 | 证据 |
|---|---|---|
| VEMC (vcc) regulator | DONE | `mt6359.dtsi:223-228`（`mt_pmic_vemc_ldo_reg: ldo_vemc`，2.9–3.3V）；`drivers/regulator/mt6359-regulator.c:635-638`；pwrap okay `mt6359.dtsi:36`；配置 `begonia_gki_defconfig:47,49`。 |
| UFS vcc-supply 接线 | **MISSING** | 5.15 无 UFS 节点；`ufshcd-pltfrm.c:176-188` 按名取 "vdd-hba"/"vcc"/"vccq"/"vccq2"，`:130-153` 缺省视为 always-on。落点：UFS 节点 `vcc-supply = <&mt_pmic_vemc_ldo_reg>`（4.19 同，`:3303`）。 |
| vccq/vccq2 | DONE（无需接） | 4.14 注释 VCCQ 不支持、VCCQ2 外部 LDO（4.14 `mt6785.dts:2949-2952`）；`ufs_mtk_vreg_fix_vccqx` 会关 vccq2（`ufs-mediatek.c:822-843`）。 |

### D. PHY
| 节点 | 状态 | 证据 |
|---|---|---|
| phy-mtk-ufs 驱动 | DONE | `drivers/phy/mediatek/phy-mtk-ufs.c:137-170`（power_on/off）、`:204-206` 只 match "mediatek,mt8183-ufsphy"；M-PHY 0x11fa0000 事实见 `p2_ufs20.md`。 |
| UFS PHY 双时钟 | **MISSING**（DTS） | `phy-mtk-ufs.c:78-82` 强制 `devm_clk_bulk_get` "unipro"+"mp"，缺一 probe 失败；binding `.../phy/mediatek,ufs-phy.yaml:40-53`。落点：`ufsphy@11fa0000 { clocks=<&infracfg_ao UNIPRO_SCK_CG>,<&...UFS_MP_SAP_BCLK_CG>; }`（4.19 `mt6785.dts:3314-3317` 无 clocks，不能照抄）。 |
| ufsphy 节点本身 | **MISSING** | 5.15 `mt6785.dtsi` 无节点；host `ufs-mediatek.c:237-274` 用 `devm_of_phy_get_by_index(dev,np,0)`，-EPROBE_DEFER 永久 defer。落点：`reg=<0 0x11fa0000 0 0xc000>; #phy-cells=<0>;`。 |

### E. 总线/DMA/IOMMU
| 节点 | 状态 | 证据 |
|---|---|---|
| IOMMU/SMMU、dma-coherent | DONE（非依赖） | UFS binding 无 iommus（`.../ufs/ufs-mediatek.txt:8-26`）；驱动无 iommu/dma-coherent 调用（grep 0）；5.15 `mt6785.dtsi` 无 iommu 节点；`drivers/iommu/mtk_iommu.c:1107-1112` 无 mt6785。→ 直接 DMA，P3 不要为 UFS 引 IOMMU。 |

### F. 安全/EL3（SMC 0x276）
| 节点 | 状态 | 证据 |
|---|---|---|
| VA09 上/下电（bit0）+ device reset（bit1） | DONE（间接） | 4.14 cmd=1/2 调用见 `ufs-mtk-platform.c:627,731`、`:318-328` → 原厂 TF-A 已实现；5.15 调用点 `ufs-mediatek.c` 的 `ufs_mtk_va09_pwr_ctrl`/`ufs_mtk_device_reset`（宏 `ufs-mediatek.h:205-226`）。 |
| refclk notify（bit3） | **BLOCKED** | 5.15 无条件调 `ufs_mtk_ref_clk_notify`（`:285,309,318`）并等 REG_UFS_REFCLK_CTRL ACK（`:292-312`，超时打印 "missing ack of refclk req"）；4.14 用 clk_buf 而非 SMC（`ufs-mtk-platform.c:245-286`），5.15 无 clk-buf 驱动（全树 grep 0）→ 需 TF-A 补 bit3，否则 link start 失败。 |
| crypto/host_pwr/device_pwr（bit2/5/6/7） | UNKNOWN | 无 4.14 对应调用证据；crypto 失败可降级（`ufs-mediatek.c:156-160`），bit5/7 仅 LPM。 |

### G. 启动路径
| 节点 | 状态 | 证据 |
|---|---|---|
| bootdevice 命名 | **MISSING** | 见 §0；落点 `drivers/ufs/host/ufs-mediatek.c` probe 中 `device_rename(dev,"bootdevice")`（4.14 还修 `pdev->name`，`ufs-mtk.c:881-884`）。 |
| LUN 布局 | DONE（外部已配） | LK/TF-A 分区表决定，内核只枚举；4.14 实测 `logs/bootchain/stage/dev/proc_partitions.txt:36-38`：sda 4096K、sdb 4096K、sdc 124960768K（sdc1..36）。 |
| ROM fstab 依赖 | DONE（只读事实） | `/dev/block/platform/bootdevice/by-name/{userdata,cache,recovery,boot}`（`fstab.mt6785:12-16`）；/metadata 用 `/dev/block/by-name`（`:11`）。 |

### H. 配置/驱动存量
| 节点 | 状态 | 证据 |
|---|---|---|
| 5.15 host 驱动 | DONE | `drivers/ufs/host/ufs-mediatek.c:44-47` 只 match "mediatek,mt8183-ufshci"（4.19 已这样绑 MT6785）。 |
| Kconfig | **MISSING** | `begonia_gki_defconfig` 无任何 UFS 行；需 `CONFIG_SCSI_UFS_MEDIATEK=y`（`drivers/ufs/host/Kconfig:69-75`，会 select PHY/RESET）。`gki_defconfig:544-549` 只有 UFSHCD 核心。 |
| UFS host 节点（reg/IRQ/phys/resets） | **MISSING** | 5.15 `mt6785.dtsi` grep ufshci/ufsphy 均 0；最小属性：`reg=<0 0x11270000 0 0x2300>; interrupts=<GIC_SPI 104 IRQ_TYPE_LEVEL_LOW>; phys=<&ufsphy>; resets=...; reset-names=...;`（地址/IRQ 事实见 `p2_ufs20.md`）。 |

## 2. 拓扑最小打通顺序

1. **配置**：`begonia_gki_defconfig` 加 `CONFIG_SCSI_UFS_MEDIATEK=y`（自动带 PHY/RESET）。
2. **reset 控制器**：`mt6785.dtsi` 给 infracfg_ao 加 `"simple-mfd"`，加 `infracfg_rst` 子节点（3 组 ti,reset-bits）。
3. **PHY 节点**：`ufsphy@11fa0000`（reg 0xc000、#phy-cells=0、unipro/mp 两时钟）。
4. **host 节点**：`ufshci@11270000`（reg/IRQ、phys、resets、clock-names + freq-table-hz 4 组、vcc-supply）。
5. **bootdevice**：5.15 `ufs-mediatek.c` probe 早期 `device_rename("bootdevice")`（替代 4.14 `ufs-mtk.c:877`）。
6. **首启验证**：earlycon 看 probe 到 "link start"；若卡 refclk 则先验证 TF-A bit3 / 26M 常开。
7. **挂载验证**：确认 `/dev/block/platform/bootdevice/by-name/` 与 LUN（sda/sdb/sdc）出现，再验证 /data。

依赖关系：1→2→3→4；4 的 phys 依赖 3、resets 依赖 2；5 与 4 无编译依赖但启动顺序必须在挂载前；6 依赖 1-5，7 依赖 6。

**如果只能先做三件事**：① 加 Kconfig；② DTS 三节点（reset+phy+host，含 freq-table-hz 和 PHY 双时钟）；③ 补 `device_rename("bootdevice")`。这三件做完即可拿到"第一个 probe 日志"，其余（TF-A/26M）由日志定位。

## 3. 三个最可能卡点

1. **时钟 enable 链断了（最高概率，纯 DTS 错）**：`freq-table-hz` 缺失/组数不为 2×clock-names 时 `ufshcd-pltfrm.c:43-60` 直接返回，`clk_list_head` 为空，`ufshcd_init_clocks`（`ufshcd.c:9119-9127`）不会 enable 任何时钟 → 读 UFS 寄存器可能 0xffffffff/挂死。4.19 模板的 4 组 `<0 0>` 必须原样带上。
2. **refclk/26M（BLOCKED）**：5.15 只走 SMC bit3 + REQ/ACK（`ufs-mediatek.c:275-321`），4.14 是 clk_buf 路径（`ufs-mtk-platform.c:245-286`），5.15 又无 clk-buf 驱动 → 极易 "missing ack of refclk req" 后 link start 失败。这是 P3 最可能被判 BLOCKED 的点。
3. **bootdevice 路径（MISSING）**：不改名则 fstab 的 `/dev/block/platform/bootdevice/by-name/*` 全不存在，kernel 起来也挂不上 /data；改名位置/时机（必须在 pinctrl 操作前，4.14 注释 `ufs-mtk.c:860-876`）也要照抄。

## 4. EVIDENCE_MISSING（附验证命令）

1. TF-A 0x276 handler 的 bit2/3/5/6/7 实现：`grep -a "276" bootloader.img` 不可靠；上机 `dmesg | grep -i "refclk\|missing ack"`，或反汇编 TF-A 的 `plat_sip_handler`。
2. 26M 是否默认常开（能否绕过 clk-buf）：4.14 上 `cat /sys/kernel/debug/clk/apmixed_ufs26m/clk_enable_count`，或读 APMIXED gate/REG_UFS_REFCLK_CTRL ACK 位。
3. LUN 布局来源（LK 分区表）：对比 `cat /proc/partitions` 与 LK `partition_table`；当前仅 4.14 日志 `proc_partitions.txt:36-38`。
4. UFS 设备厂商/型号（影响 refclk gating 延时）：`cat /sys/class/scsi_device/*/device/{vendor,model}`。
5. 5.15 PHY 对 MT6785 M-PHY 校准是否完整：4.14 的 resume 手写 0x8C/0xB044 序列（`ufs-mtk-platform.c:620-700`）与 5.15 `phy-mtk-ufs.c:90-170` 对照，仍需实测 link start。
6. P3 是否允许改内核（决定 bootdevice 是 MISSING 还是 BLOCKED）：项目策略问题，需 lead 确认。

## 5. 节点统计

DONE **19** ｜ MISSING **8**（DTS 时钟表、reset 节点、vcc 接线、ufsphy 节点、PHY 双时钟、host 节点、Kconfig、bootdevice）｜ BLOCKED **1**（SMC bit3 refclk）｜ UNKNOWN **2**（SMC bit2/5/6/7、26M 消费/默认常开）。

> 备注：APMIXED_UFS26M gate 本身已注册（DONE），但其"由谁消费/使能"5.15 无代码（4.14 走 clk-buf），归入 UNKNOWN/卡点 2，不重复计数。
