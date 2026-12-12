# P2.31-3 UFS 固件接口专项复核（离线）

**结论先行**：5.15 的 UFS 固件合同整体已从 4.14 的 `mt_secure_call` 迁到 `arm_smccc_smc(0x82000276)`，但只保留了“调用”，没有保留“可验证性”：除 crypto 与 get_vcc_num 外，所有 SMC 返回值都被丢弃；**在本板 DT 下** VA09、VCCQ/VCCQ2 LPM、refclk 半硬件模式、FDE 休眠握手均未等价实现。P3-C 最值得先排的是 **refclk SW/半硬件模式错配**、**VA09/电源时序无人控制（4.14 也可能同样未控）**、**device reset 恒成功导致的假阴性**，以及 **ATF 不实现时 SMC 挂死的黑盒风险**。

## 0. 证据基线

- 【已验证】5.15 树：`sources/gki/common`，`drivers/ufs/host/ufs-mediatek.c`、`drivers/ufs/core/ufshcd.c`、`drivers/phy/mediatek/phy-mtk-ufs.c`；mt6785 UFS 节点 `arch/arm64/boot/dts/mediatek/mt6785.dtsi:636-654`，begonia 使能 `arch/arm64/boot/dts/mediatek/mt6785-begonia.dts:81-87`。
- 【已验证】原厂 4.14：`sources/ref/begonia-dev_14.0`（4.14.336）；平台文件实际路径是 `drivers/scsi/ufs/mediatek/mt6785/ufs-mtk-platform.c`，不是 `drivers/scsi/ufs/ufs-mtk-platform.c`。
- 【已验证】4.19 参考：`sources/ref/xiaomi-mt6785-dev_lineage-24.0`（4.19.325），驱动为 `drivers/scsi/ufs/ufs-mediatek.c`，不是 5.15 的 `drivers/ufs/host/`。
- 【证据缺失】未找到原厂 TF-A/preloader/TEE 固件样本；仅 `__wsl/bootchain/lk.bin`、`lk2.bin` 两个 LK。ATF 是否实现 0x82000276、返回值语义均无法静态确认。
- 【证据缺失】无 5.15 实机 UFS 启动日志、无 UFS 器件型号/厂商 ID、无板级 VEMC/VA09 上电时序与 PMIC OTP 默认值。

## 1. 5.15 ufs-mediatek 的 SMC 合同

### 1.1 ID 与包装

- 【已验证】`MTK_SIP_UFS_CONTROL = MTK_SIP_SMC_CMD(0x276)`，即 FID `0x82000276`：`drivers/ufs/host/ufs-mediatek.h:83`。
- 【已验证】子命令是 a1 的 bit：VA09=`BIT(0)`、DEVICE_RESET=`BIT(1)`、CRYPTO=`BIT(2)`、REF_CLK=`BIT(3)`、HOST_PWR=`BIT(5)`、GET_VCC_NUM=`BIT(6)`、DEVICE_PWR=`BIT(7)`：`ufs-mediatek.h:84-90`。没有 `BIT(4)`。
- 【已验证】统一包装 `arm_smccc_smc(MTK_SIP_UFS_CONTROL, cmd, v1..v6, res)`，SMC64、最多 8 个参数：`ufs-mediatek.h:190-201`；宏见 `:203-225`。
- 【已验证】`ufs_mtk_smc()` 返回 void，`res` 由调用者读取；除 crypto/get_vcc_num 外没有统一错误检查。

### 1.2 逐调用点

| 功能 | 调用点 | a1 | a2/a3 | 期望返回 | 实际失败处理/日志 |
|---|---|---|---|---|---|
| VA09 开/关 | `ufs-mediatek.c:436`、`:442` | `BIT(0)` | a2=1/0 | a0=0 | 不检查 a0；仅 regulator 失败打 `failed to enable/disable va09` `:447-452`；且仅当 `mediatek,ufs-support-va09` 才注册 `:610-611` |
| 设备复位 | `ufs-mediatek.c:1138`、`:1149` | `BIT(1)` | a2=0 再 1（低有效） | a0=0 | 完全丢弃；恒 `dev_info("device reset done")` 并 return 0 `:1154-1156` |
| crypto 时钟 | `ufs-mediatek.c:155` | `BIT(2)` | a2=1 | a0=0 | 唯一检查 a0 的路径：非 0 打 `crypto enable failed, err` 并清 `UFSHCD_CAP_CRYPTO` `:156-160` |
| refclk 通知 | `ufs-mediatek.c:285`、`:309`、`:318` | `BIT(3)` | a2=on，a3=PRE/POST | 不约定 | 不检查 a0；只靠 0x144 的 ack 位判断，超时打 `missing ack of refclk req` `:307` |
| host 电源 | `ufs-mediatek.c:1298`、`:1319` | `BIT(5)` | a2=`HOST_PWR_HCI(0)`，a3=on | 不约定 | 不检查；suspend/resume 均可能静默失败 |
| 取 VCC 编号 | `ufs-mediatek.c:793` | `BIT(6)` | 无 | a1=1/2 | 唯一读 a1 的路径；越界返回 `-ENODEV`，但仅 `mediatek,ufs-vcc-by-num` 才走 `:789-799` |
| 设备电源 LPM | `ufs-mediatek.c:1220` | `BIT(7)` | a2=on，a3=wspecversion | 不约定 | 不检查；且 no-vccq/no-vccq2 时整个函数提前返回 `:1227-1228`，实际不会发 |

- 【已验证】`ufs_mtk_setup_ref_clk()` 的合同是“先发 PRE SMC → 写 0x144 REQUEST/RELEASE → 3 ms 内等 ACK → 发 POST SMC”：`ufs-mediatek.c:285-318`，超时值 `REFCLK_REQ_TIMEOUT_US=3000` 在 `ufs-mediatek.h:33`。
- 【已验证】超时分支把 `host->ref_clk_enabled` 保持旧值并发 POST，然后返回 `-ETIMEDOUT`：`ufs-mediatek.c:307-311`。调用者 `ufs_mtk_init()` 忽略该返回值 `:919`，所以 probe 不会因此失败。
- 【已验证】`ufs_mtk_device_reset()` 先 `ufshcd_hba_stop()`，再 SMC 0/1，低电平 10–15 us、释放后 10–15 ms：`ufs-mediatek.c:1131-1157`。`ufshcd_hba_stop()` 为 `void`（`ufshcd.c:4716`），函数本身也没有失败路径。
- 【已验证】`ufs_mtk_mphy_power_on()` 只在 VA09 regulator 失败时返回错误；`phy_power_on(mphy)` 的返回值被丢弃 `:440`。`ufs_mtk_pwr_ctrl()` 同样直接 `phy_power_on()`/`phy_power_off()` 不检查 `:647`、`:655`。
- 【已验证】`ufs_mtk_init_host_caps()` 只打一行 `caps: 0x%x`（无换行）`:622`；begonia 未给 `mediatek,ufs-support-va09`，所以 VA09 cap 不会置位，日志只能看到 `caps` 值推断。

## 2. 原厂 4.14 / 4.19 对照

| 功能 | 4.14（`begonia-dev_14.0`） | 4.19 参考 | 5.15 | 判定 |
|---|---|---|---|---|
| 设备复位 | `MTK_SIP_KERNEL_UFS_CTL(0x82000276), cmd 2, arg 0/1`，10–15 us / 10–15 ms：`mediatek/mt6785/ufs-mtk-platform.c:316-341` | 同左（`ufs-mediatek.c` 的 SMC 包装） | `BIT(1)` 0/1，延时一致；多一次 `ufshcd_hba_stop` | 已替换，语义一致 |
| VA09 | `regulator_get("va09")` 后只判 `!reg_va09`（未判 `IS_ERR`），成功则 probe 阶段 `regulator_enable`：`ufs-mtk-platform.c:590-599`；resume 再 enable + 200 us + SMC cmd1=1 `:616-627`；suspend SMC cmd1=0 + mdelay(15) + disable `:731-745` | 4.19 也只在 `regulator_get` 后判 `!host->reg_va09`（未判 ERR_PTR，失败日志实际打不出）`ufs-mediatek.c:537-543`；有则 200 us + `UFS_MTK_SIP_VA09_PWR_CTRL` `:878-891` | 仅 `mediatek,ufs-support-va09` 才 get；begonia 无此属性，故完全不控制 | 5.15 未等价实现 |
| refclk | `clk_buf_ctrl(CLK_BUF_UFS)` + 厂商 1/30/100 us 延时，**不写 0x144、不轮询 ACK**：`mt6785/ufs-mtk-platform.c:357-401`（worker `:245-313`）；仅 resume/suspend 的 `CLKBUF_READY` 分支写 0x144=0 `:738-742` | MT6785 DTS 明确 `mediatek,refclk_ctrl = <1>`（半硬件）`mt6785.dts:3311`；驱动在半硬件分支只写 RELEASE 并跳过 ACK `ufs-mediatek.c:771-779` | 无 `refclk_ctrl` 解析，无条件走 SW REQUEST/ACK 3 ms 轮询 `ufs-mediatek.c:275-318` | **关键错配（4.14/4.19 都不等 ACK）** |
| host 电源 | `spm_resource_req(SPM_RESOURCE_USER_UFS, SPM_RESOURCE_RELEASE)` `ufs-mtk-platform.c:287`、`:742` | 无 host/device pwr SMC；仅在 suspend/resume 调 `ufs_mtk_vreg_set_lpm()` 改 VCCQ2 mode `ufs-mediatek.c:1684-1695`、`:1714`、`:1742` | SMC `BIT(5)` host pwr / `BIT(7)` device pwr，返回值不检查 | 5.15 新增 ATF 依赖；ATF 未证 |
| VCC LPM | `ufs_mtk_vreg_lpm()` → PMIC `LDO_VUFS_LP` `ufs-mtk.c:66-72`、`:1212-1222` | 无显式 VUFS LPM | `ufs_mtk_dev_vreg_set_lpm()` 因无 vccq/vccq2 提前返回 | 未实现（本板可能不需要） |
| crypto/FDE | `MTK_SIP_KERNEL_HW_FDE_UFS_CTL(0x82000270)` 的 `1<<1/1<<2/1<<3/1<<5`：`ufs-mtk.c:507`、`:1053`、`:1063`、`:1277`、`:1382` | 仅 `BIT(2)` 开 crypto 时钟 | 仅 `BIT(2)` 开时钟 `ufs-mediatek.c:155`；无 FDE suspend/resume/key 握手 | 部分替换，FDE 缺口 |
| idle lock | `idle_lock_by_ufs()` `ufs-mtk-platform.c:430-436` | 无 | 仅 `cpu_latency_qos` `ufs-mediatek.c:629-640` | 未替换，仅 PM QoS |
| PMIC 诊断 | `ufs_mtk_pltfrm_gpio_trigger_and_debugInfo_dump()` 打 VEMC/VA09、`clk_buf_dump_clkbuf_log()` `ufs-mtk-platform.c:92-108` | 无 | 仅 XOUFS/MPHY 寄存器 dump `ufs-mediatek.c:1336-1358` | 5.15 缺 PMIC 视图 |

- 【已验证】4.14 的 `MTK_SIP_KERNEL_UFS_CTL` 与 5.15 的 `MTK_SIP_UFS_CONTROL` 数值同为 `0x82000276`：`drivers/misc/mediatek/include/mt-plat/mtk_secure_api.h:210` 与 `ufs-mediatek.h:83`。
- 【已验证】4.14 的 `MTK_SIP_KERNEL_HW_FDE_UFS_CTL` 为 `0x82000270`：`mtk_secure_api.h:196`；5.15 树内已无该 FID 的调用点（`grep` 无命中），只有 `BIT(2)` 的 crypto 时钟 SMC。
- 【推断】4.14 的 `regulator_get("va09")` 失败分支只判 `!reg_va09`、未判 `IS_ERR`（`ufs-mtk-platform.c:590-593`），错误处理本身不严；而 4.14 的 `mt6785.dts:2923-2998` UFS 节点没有 `va09-supply`，全树也无该引用；这是 **驱动与 DTS 的合同矛盾**；无 supply 时 regulator core 通常返回 dummy（`regulator_enable` no-op），实际 4.14 启动也可能依赖 dummy、dtbo 或 bootloader 常开。不能把“4.14 强制 VA09”直接当作 5.15 必须复刻的证据。
- 【已验证】4.19 对 MT6785 明确选半硬件 refclk（`refclk_ctrl=1`），并在半硬件分支只写 `REFCLK_RELEASE`、不等待 ACK：`ufs-mediatek.c:752-779`、`mt6785.dts:3311`。5.15 没有该 DT 属性，也没有该分支。
- 【已验证】4.14 的 SW REQUEST/ACK 轮询只出现在 mt6873/mt6893 平台（`mt6893/ufs-mtk-platform.c:315-331`），MT6785 平台没有；5.15 把前者流程套到了 MT6785。
- 【已验证】5.15 的 refclk SMC ABI 新增 a3=stage（PRE/POST）：`ufs-mediatek.h:213-218`；4.14/4.19 只有 `(on)`（4.19 `ufs-mediatek.c:69-70`）。旧 ATF 只读 a2 时 stage 被忽略；新 ATF 若按 3 参数解析，旧调用会传未定义 a3。
- 【已验证】5.15 新增 host_pwr/device_pwr 两个 SMC 子命令（BIT5/7）；4.14 用 `spm_resource_req`，4.19 完全没有对应调用：`ufs-mediatek.c:1298`、`:1319`、`:1220`。这是 5.15 新增的 ATF 合同面，不是 4.14/4.19 的等价迁移。

## 3. 失败可观察性（按初始化阶段）

| 阶段 | 5.15 能识别/打印 | 缺什么 |
|---|---|---|
| host reset | `ufs_mtk_hce_enable_notify()` PRE 调 `ufs_mtk_host_reset()`（assert 3 路 + 100us + deassert，返回值全丢）`ufs-mediatek.c:202-237`；reset control 获取失败只在 init 打 `Failed to get reset control` `:177-184`；HCE 失败由 core 打 `Controller enable failed` `ufshcd.c:4784`；`ufs_mtk_device_reset()` 只打 `device reset done` `:1154` | reset_control 返回、RSTn 实际电平、SMC 返回；`device reset done` 是假阳性 |
| link start | core `link startup failed %d` `ufshcd.c:4968`；`ufs_mtk_pre_link()` 的 UniPro LPM/TX LCC/deep-stall 失败直接 return，无日志 `ufs-mediatek.c:1052-1081` | 失败发生在哪一步、当前 UniPro state、lane 状态 |
| PA layer | UIC error 事件打 `Host UIC Error Code (%s): %08x` 及 PA/DL bit 名 `ufs-mediatek.c:1409-1425`；NOP OUT 失败打 `NOP OUT failed %d` `ufshcd.c:5006` | PA/DME 原始寄存器值、PA_TXHSADAPTTYPE、协商 gear/lane/rate |
| 设备描述符 | 读失败打 `Failed reading descriptor...` `ufshcd.c:3544`；成功路径没有厂商/型号/版本日志 | wManufacturerID、device version、UFS 2.1/3.1 能力 |
| UIC 命令 | 超时 `uic cmd ... completion timeout` `ufshcd.c:2420`；未就绪 `Controller not ready...` `:2451`；4.14 的 batch UIC 错误日志在 5.15 无对应 | 每条 DME get/set 的 cmd/arg1/arg3；5.15 只有 caller 自己打 |
| 电源模式 | core `power mode change failed %d` `ufshcd.c:4574`、`Failed setting power mode` `:8677`；mtk 侧 `failed to determine capabilities` `ufs-mediatek.c:971` | 最终 pwr_rx/tx、gear、lane、hs_rate 的实际值 |
| clock+PHY | refclk `missing ack ...` `ufs-mediatek.c:307`；core clk enable 失败 `prepare enable failed` `ufshcd.c:9068` | PLL lock、CDR lock、DIFZ、MPHY 校准结果；`phy_power_on()` 返回值被丢弃，PHY 时钟失败完全静默 |

- 【已验证】5.15 没有 PLL/CDR lock 轮询，也没有任何 M-PHY 校准步骤；PHY 只做寄存器 force/clear 序列（见 §4）。
- 【已验证】5.15 的 `ufs_mtk_event_notify()` 只对 UIC error 事件打印；其它事件静默。DME get/set 返回 `-EIO` 但调用者不打印时，日志为空。
- 【已验证】4.14 在 UIC 命令层有 `UIC command error: %#x` `ufs-mtk.c:378` 与 batch 失败日志 `:398`；5.15 的等价信息更少。

## 4. M-PHY 初始化与校准

- 【已验证】5.15 `drivers/phy/mediatek/phy-mtk-ufs.c:75-84` 只取 `unipro`/`mp` 两路 clk；`:86-120` 写 `0x8C` 的 PLL_PWR_ON/ISO_EN、`0xB044` 的 CDR_PWR_ON/ISO_EN、`0xA0AC` 的 RX_SQ_EN、`0xA09C` 的 DIFZ；`:152-163` `power_on` = clk enable + set_active；`:165-173` `power_off` = deep hibern + clk disable。
- 【已验证】5.15 PHY **没有** PLL lock 轮询、没有 CDR/DIFZ 校准、没有 vendor 私有 SMC；of_match 只有 `mediatek,mt8183-ufsphy` `:208-211`，begonia DTS 用同一 compatible `mt6785.dtsi:662-670`。
- 【已验证】4.19 PHY 是同一套寄存器序列：`phy-mtk-ufs.c:74-84`、`:93-151`、`:154-179`、`:181-190`；同样无校准。4.14 在此基础上额外做 VA09 regulator+SMC、`clk_buf_ctrl` 和 PMIC dump（`mt6785/ufs-mtk-platform.c:605-760`）。
- 【推断】对 MT6785 UFS 2.1（HS-G3 x1）**够用**：4.14 默认 gear G3（`ufs-mtk.c:973-998`、`:1428-1430`），4.19/5.15 用 host cap 与 device 取 min（`ufs-mediatek.c:1439-1489`；5.15 `:960-1010`），UFS 2.1 器件最高 G3，不会被 5.15 的 G5 cap 抬高。
- 【证据缺失】没有眼图/误码率数据，无法证明“无校准”在 P3-C 板级 margin 足够；只能说明 4.14/4.19 同样无校准，5.15 不是回归。

## 5. PMIC / regulator 实际依赖

- 【已验证】5.15 UFS 节点只有 `vcc-supply = <&mt_pmic_vemc_ldo_reg>`（`mt6785-begonia.dts:86`），无 `vccq`/`vccq2`/`va09`：`mt6785.dtsi:636-654`。`mt_pmic_vemc_ldo_reg` 范围 2.9–3.3 V：`mt6359.dtsi:223-228`；`va09` 0.8–1.2 V：`:247-252`；`vufs` 1.7–1.9 V：`:265-270`。
- 【已验证】5.15 的 `struct ufs_vreg` 只有 `reg/name/always_on/enabled/max_uA`，没有电压字段：`include/ufs/ufs.h:600-606`；`ufshcd_config_vreg()` 只设 load `ufshcd.c:8914-8921`；`ufshcd_init_vreg()` 只 get regulator `:9014-9035`。即 5.15 **不会**把 VEMC 设成 3.0 V。
- 【已验证】5.15 唯一相关的 rail 日志是 populate 阶段 `ufshcd_populate_vreg: Unable to find vccq/vccq2-supply regulator, assuming enabled`（`ufshcd-pltfrm.c:136-138`），只说明“无此轨”，不打印实际电压/rail 名。
- 【已验证】4.14 `mt6785.dts` 的 UFS 节点有 `vcc-fixed-regulator`、`vcc-voltage = <3000000>`、`vcc-voltage-plus = <0>`：`mt6785.dts:2949-2972`。但全树没有 in-tree 驱动解析 `vcc-voltage`；4.14 UFS 正常 probe 也没有 `regulator_set_voltage(VEMC, 3.0V)`。唯一的 3.0V 设压是 `ufs_mtk_pltfrm_gpio_trigger_init()` 对 `vqmmc` 做的（`mt6785/ufs-mtk-platform.c:184-189`），且只在 `CONFIG_MTK_UFS_DEGUG_GPIO_TRIGGER` 的 `bootrom_deputy` 路径调用（`:345-355`），不是正常上电路径。
- 【推断】因此 5.15 与 4.14 正常路径都可能依赖 bootloader/PMIC OTP 默认 VEMC；`vcc-voltage` 也可能由 bootloader/DTBO 消费，但无源码可证。若默认不是 3.0 V，UFS 可能在 link/descriptor 阶段随机失败，而 5.15 没有任何电压日志。
- 【已验证】`ufs_mtk_vreg_fix_vcc()` 在已有 `vcc` 时直接 return `ufs-mediatek.c:780-790`，不会走 `GET_VCC_NUM`；`ufs_mtk_vreg_fix_vccqx()` 在无 `vccq/vccq2` 时 no-op `:822-844`。begonia 只有 VCC，所以这两条 vendor 路径都不会触发。
- 【已验证】VA09：5.15 只有 `mediatek,ufs-support-va09` 才 `regulator_get("va09")` `ufs-mediatek.c:591-601`、`:610-611`；begonia DTS 无此属性，故 **VA09 完全不受内核控制**。4.14 代码语义上要求（`ufs-mtk-platform.c:590-599`，但只判 NULL；本 DTS 无 supply 时通常拿 dummy，实际也可能是 no-op），4.19 可选且其 DTS 也无 `va09-supply`（`ufs-mediatek.c:537-543`）。
- 【推断】上下电顺序：5.15 core 先 `setup_vreg(true)` 开 VCC，再 `variant_hba_init()` 调 `ufs_mtk_init()` 开 PHY/refclk：`ufshcd.c:9223-9227`、`ufs-mediatek.c:918-919`。这满足“VCC 先于 MPHY/refclk”；resume 也是 VCC 先 `ufshcd.c:9971-9976`，再 `mphy_power_on` `ufs-mediatek.c:1319-1321`。
- 【推断】时机缺口：5.15 无 VA09，因此没有 4.14 的“VA09 稳定 200 us → SMC on”和“MPHY off → SMC off → 15 ms T_HIBERNATE → regulator off”；若后续补 VA09，必须补这两段，否则可能违反器件 T_HIBERNATE。
- 【推断】VCCQ/VCCQ2：4.14 DTS 注释明确“VCCQ2 由外部 LDO 自动控制，不需要 SW；VCCQ 不支持”（`mt6785.dts:2949-2952`），5.15 无这两路是符合板级的；代价是 `ufs_mtk_dev_vreg_set_lpm()` 整段失效 `ufs-mediatek.c:1227-1228`，没有 VCCQ LPM 省电。

## 6. P3-C 运行期风险清单

| 风险 | 可观察性 | 依据/说明 |
|---|---|---|
| refclk SW 模式与 MT6785 半硬件模式错配，probe 与后续每次状态切换都可能打 `missing ack` 并空等 3 ms | 可被日志观察 | 5.15 无条件 SW ACK `ufs-mediatek.c:275-318`；4.19 DTS 明确 half-HW `mt6785.dts:3311`、驱动跳过 ACK `ufs-mediatek.c:771-779`；4.14 MT6785 也只做 `clk_buf`+延时、不等 ACK `mt6785/ufs-mtk-platform.c:357-401`。若硬件仍供 clock，可能只是噪声；若不供，link 起不来 |
| device reset 恒返回成功，SMC/硬件未真正复位时 core 继续往下走 | 可被日志观察（但是假阳性） | `ufs-mediatek.c:1131-1157` 无失败分支；后续可能表现为 link startup 超时或 UIC error |
| VA09 无人控制，依赖 bootloader/PMIC 默认常开 | 只能黑盒 | `ufs-mediatek.c:610-611` 未触发；4.14 在本 DTS 下也可能拿 dummy（no-op），4.19 可选，参考树自相矛盾——**不是 5.15 独有回归**。若 VA09 掉电，PHY 模拟可能失效且无日志 |
| VEMC 3.0V 设压缺失（若确实依赖内核设压） | 只能黑盒 | 5.15 无电压字段/设置 `include/ufs/ufs.h:600-606`、`ufshcd.c:8914-8921`；但 4.14 正常路径同样未发现 `regulator_set_voltage`，其 DTS `vcc-voltage` 无 in-tree 驱动解析；唯一 3.0V 设压在 debug GPIO 的 `vqmmc`（`mt6785/ufs-mtk-platform.c:164-189`）。**不能据此判定 5.15 回归**，需 bootloader/DTBO 与原理图证据 |
| PHY `power_on` 返回值被丢弃，clock/PLL 失败静默 | 只能黑盒 | `ufs-mediatek.c:440`、`:647`；PHY 驱动只在 clk bulk enable 失败时返回，但无人看 |
| ATF 未实现 0x82000276 的某个子命令，SMC 不返回 | 可能永久挂死 | 5.15 对 reset/refclk/host_pwr/va09 均不检查 a0；若 secure monitor 不返回，CPU 停在 SMC，日志突然中断。无 TF-A 样本，无法排除 |
| FDE 休眠/恢复握手缺失，休眠后密钥/引擎状态可能丢 | 只能黑盒 | 4.14 有 `1<<1/1<<2/1<<3/1<<5` FDE 调用 `ufs-mtk.c:507/1053/1063/1277/1382`；5.15 只有 `BIT(2)` 开时钟 `ufs-mediatek.c:155` |
| `idle_lock_by_ufs` 被删，仅 PM QoS，深度 idle 下 UFS 可能超时 | 可被日志观察（UIC timeout） | 4.14 `ufs-mtk-platform.c:430-436`；5.15 `ufs-mediatek.c:629-640` 只改 CPU latency，不锁 SPM |
| 无 PMIC rail/clk_buf dump，现场只能看到 UFS 侧错误 | 只能黑盒 | 4.14 `ufs-mtk-platform.c:92-108`；5.15 只有 XOUFS/MPHY dump `ufs-mediatek.c:1336-1358` |

## 7. 明确“证据不足”

- 【证据缺失】无 TF-A/preloader/TEE 样本，无法确认 `0x82000276` 的 cmd 0/1/2/3/5/6/7 是否实现、a0 是否恒 0、SMC 是否会挂死。
- 【证据缺失】无 5.15 实机日志，无法确认 refclk ACK 在 MT6785 上到底是否返回；本报告的“错配”依据是 4.19 DTS 与驱动分支，不是实测。
- 【证据缺失】无 UFS 器件厂商/型号/版本，无法判断实际是 UFS 2.1 还是 3.1，也无法判断 G3/G4 协商结果。
- 【证据缺失】无 VEMC/VA09 上电时序、PMIC OTP 默认值、原理图，无法判定 VA09 是否真的常开、VEMC 默认是否 3.0 V；也无 bootloader/DTBO 源码，无法确认 4.14 DTS 的 `vcc-voltage` 是否被 bootloader 消费。
- 【证据缺失】4.14 DTS 无 `va09-supply` 但驱动 `regulator_get("va09")` 后按“存在”继续（只判 NULL），两者矛盾；未拿到实际 dtbo/overlay，无法判断 4.14 启动时 VA09 由谁开启。
- 【推断】以上“可被日志观察/只能黑盒/可能永久挂死”的分类，除已标注【已验证】的代码路径外，均为基于源码与 DTS 的推断，需 P3-C 实机串口日志验证。
