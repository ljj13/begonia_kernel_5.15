# P2.14 MMC / eMMC 启动依赖闭环（第二轮）

- 分支 `port/begonia-5.15-bringup`，HEAD `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`（5.15.216）
- 只读参考：`sources/ref/begonia-dev_14.0`（4.14 原厂，最权威）、
  `sources/ref/xiaomi-mt6785-dev_lineage-24.0`（4.19 同 SoC）、`.../xiaomi-begonia-dev_aosp-13`
- 本轮**没有**改 DTS（dts-audit 独占）；DTS 片段见 `docs/_parts/proposal_mmc.txt`
- mmc0 仍 `status = "disabled"`（`mt6785.dtsi:413`），依赖未闭环

## 0. 结论摘要

| 项 | 结论 | 证据 |
|---|---|---|
| 能否只补 DTS 就宣布完成 | **不能** | mmc0 缺 pinctrl/时钟/vmmc 三类依赖，且 defconfig 选错 PMIC（§6） |
| mmc0 pinctrl 是否补齐 | **提案已补齐**（default + `state_uhs` 两态，pinmux/DRV/断言齐全，离线 cpp+dtc 通过） | `proposal_mmc.txt` §1.4；`pinctrl-paris.c:363-368` |
| 5.15 是否真的要求 `state_uhs` | **是，probe 级硬要求**（不是只在 HS400 用） | `mtk-sd.c:2675-2680` |
| SoC 差异 | 发现 1 处需驱动的差异：`MSDC_PATCH_BIT1` bit16；**已实现补丁并编译通过** | §4；`mtk-sd.c:247-250/:410-417/:616/:1732-1735` |
| DMA descriptor 是否不同 | **完全相同**（宏表 215 项同名同值，`msdc_dma_setup` 逐字节相同） | §5 |
| 5.15 `mtk-sd` 与 4.19 最大差异 | 初始化时钟门控方式（CKPDN vs src_clk 门控）、`reset_hw` 改 `readl_poll_timeout_atomic`、IRQ 里去掉死等 | §3 |
| HS400 能否现在开 | **不能**，且风险是「卡初始化整体失败」而非「降速」 | §7（`mmc.c:1804-1816` goto free_card） |
| 供电归属 | VMMC = **MT6358 LDO_VEMC**（`mt6358_vemc_reg`）；**无 VQMMC 轨** | §6 |
| 时钟依赖 | **已闭环**：`clk-mt6785.c` + `CONFIG_COMMON_CLK_MT6785 default y` | `Kconfig:262-268` |
| 数据完整性检查 | 未关闭任何检查；HS400 的 CFGCRCSTS 清零是上游 `mtk-sd.c:2318` 行为 | §7.3 |

## 1. 本轮改动

仅动写作用域内文件：`sources/gki/common/drivers/mmc/host/mtk-sd.c`（+36/−1，未 commit）。
**改动已真实进树**，`git diff --stat drivers/mmc/host/mtk-sd.c` 实测：

```
 drivers/mmc/host/mtk-sd.c | 37 ++++++++++++++++++++++++++++++++++++-
 1 file changed, 36 insertions(+), 1 deletion(-)
```

`git diff` 中属于本任务的行（连同此前 +16 行 MT6785 SoC data 一起）：

| 位置（当前行号） | 内容 | 本轮？ |
|---|---|---|
| `mtk-sd.c:246-251` | `MSDC_PB1_SINGLE_BURST (0x1 << 16)` 宏 + 指向字段注释 | 是 |
| `mtk-sd.c:409-417` | `bool no_single_burst;` 字段 + 证据注释 | 是 |
| `mtk-sd.c:604-617` | `mt6785_compat` 定义（`.clk_div_bits=12` 等，原来已有） | 否（上一轮 +16 行） |
| `mtk-sd.c:616` | `.no_single_burst = true,` | 是 |
| `mtk-sd.c:629` | `{ .compatible = "mediatek,mt6785-mmc", .data = &mt6785_compat }` | 否（上一轮） |
| `mtk-sd.c:1729-1735` | `val = 0xffff4089; if (dev_comp->no_single_burst) val &= ~MSDC_PB1_SINGLE_BURST; writel(val, ...)` | 是 |

落地顺序上的注意事项：`msdc_init_hw()` 的 PATCH_BIT1 写入（`:1732`）在
`msdc_reset_hw()`（`:1702`）之后、`sdr_clr_bits(MSDC_CFG, CKPDN)`（`:1783`）之前，
与 4.19 在 `:1766` 的写入点同段（4.19 见 `sources/ref/xiaomi-mt6785-dev_lineage-24.0/
drivers/mmc/host/mtk-sd.c:1746-1766`：先清 CKPDN → 门控 src_clk → 写 PATCH_BIT →
再置 CKPDN → `MSDC_CFG_CKSTB` 轮询 → 写 PATCH_BIT1）⇒ 5.15 的写入时机没有问题。

编译验证（允许范围内的离线单文件检查，宿主机 MCE 风险下不做全量构建）：

```
make O=/tmp/mtk-check2 ARCH=arm64 LLVM=1 defconfig
scripts/config --file /tmp/mtk-check2/.config -e MMC -e MMC_MTK -e MMC_CQHCI -e MMC_CRYPTO \
    -e COMMON_CLK_MT6785 -e PINCTRL_MT6785 -e ARCH_MEDIATEK
make O=/tmp/mtk-check2 ARCH=arm64 LLVM=1 olddefconfig prepare
make O=/tmp/mtk-check2 ARCH=arm64 LLVM=1 -j2 drivers/mmc/host/mtk-sd.o
```

结果：`PREPARE_OK` / `COMPILE_OK`，clang 18.1.3，产物
`/tmp/mtk-check2/drivers/mmc/host/mtk-sd.o`（469552 B），`CONFIG_MMC_MTK=y`。
脚本 `/tmp/check2.sh`（注意：pwsh→wsl 会吞 `$VAR`，脚本里必须用字面路径）。

## 2. Pinctrl 缺口（上一轮报告 §6 的根因，已实证）

### 2.1 5.15 侧要求（三处硬约束）

1. **probe 就要两个态**：`mtk-sd.c:2661-2680`
   `devm_pinctrl_get()` → `pinctrl_lookup_state("default")`（:2668）→
   `pinctrl_lookup_state("state_uhs")`（:2675），任一失败 `goto host_free`。
   ⇒ 只补 `pinctrl-0` 不补 `pinctrl-1` = probe 直接失败，与 HS400 无关。
2. **每组必须有 pinmux**：`pinctrl-paris.c:363-368`
   `of_find_property(node, "pinmux")` 为空即 `-EINVAL`（日志 "missing pins property"）。
3. **`state_uhs` 只由电压切换函数选中**：`mtk-sd.c:1513-1529`
   只有 `if (!IS_ERR(mmc->supply.vqmmc))` 之内才会
   `pinctrl_select_state(pins_uhs)`（:1526）/`pins_default`（:1528）。
   无 vqmmc ⇒ 永远停在 default 态。

### 2.2 4.14 为什么能跑而 5.15 不能照抄

4.14 begonia 的 msdc0 三组（`pinctl`/`pinctl_hs400`/`pinctl_hs200`）全部指向
同一个 `pins_default`，而 `pins_default` 只有 `drive-strength = /bits/ 8 <4>`，
**没有 pinmux**：
`sources/ref/begonia-dev_14.0/arch/arm64/boot/dts/mediatek/cust_mt6785_msdc.dtsi:27-29`、
`:86-131`。
⇒ 4.14 依赖 preloader/LK 预置 pinmux，驱动从不重设；5.15 paris 必须显式声明 pins。

### 2.3 提案的三源交叉

| 来源 | 提供什么 | 行号 |
|---|---|---|
| 4.14 pinfunc | GPIO167-178 → MSDC0 功能号（func 1） | `mt6785-pinfunc.h:1061-1094` |
| 4.14 begonia msdc0 | DRV=4（运行态），无 bias，无 pinmux | `cust_mt6785_msdc.dtsi:86-131` |
| 4.19 同 SoC vendor | default/uhs 两态拆分；uhs 才 mux `DSL(GPIO175)` 且 DRV=4 | `cust_mt6785_msdc.dtsi:30-78` |
| 5.15 paris | 需要 pinmux；DRV 为原始值直写 | `pinctrl-paris.c:363-368`、`pinctrl-mt6785.c:818-819`、`pinctrl-mtk-common-v2.c:886-891` |

结论：default = 4.14 运行态（DRV=4）+ 显式 pinmux；`state_uhs` = 4.19 vendor 原样
（含 `pins_ds`）。**不写任何 bias 属性**（三者都没有 MT6785 eMMC bias 数据；
对比 MT6885 才有 `bias-pull-up`，`mt6885.dts:56-100`）。

离线校验：独立 `.dts` 经 `cpp -nostdinc -I .../include -undef -D__DTS__`
+ `dtc -I dts -O dtb` 通过，pinmux 展开
`0xa801 0xac01 0xa901 0xb101 0xaa01 0xad01 0xab01 0xae01 0xa701`
（GPIO168/172/169/177/170/173/171/174/167 func1）。

## 3. 5.15 `mtk-sd` vs 4.19 同 SoC vendor 逐项比对

方法：Python 大括号提取函数体 + difflib 对齐（脚本 `/tmp/mmc/ext.py`、`/tmp/mmc/d.py`，
`/tmp` 丢失后按此重建：5.15 拷成 `/tmp/mmc/515.c`、4.19 拷成 `/tmp/mmc/419.c`）。
5.15 2936 行 vs 4.19 3515 行。

### 3.1 函数级结果

- **SAME（28 个）**：`msdc_dma_setup`（逐字节相同）、`msdc_init_gpd_bd`、
  `msdc_prepare_data`/`msdc_unprepare_data`、`msdc_pre_req`/`msdc_post_req`、
  `msdc_start_data`、`msdc_set_buswidth`、`msdc_set_cmd_delay`、`msdc_set_data_delay`、
  `msdc_prepare_hs400_tuning`（注：两边实现同为写 `PAD_DS_TUNE`，5.15 见 `mtk-sd.c:2306-2322`）、
  `msdc_tune_data`、`msdc_tune_together`、`msdc_card_busy`、`msdc_cmd_find_resp`、
  `msdc_cmd_next`、`msdc_hw_reset`、`msdc_request_timeout`、`msdc_save_reg`、
  `msdc_track_cmd_data`、`get_best_delay`、`get_delay_len`、`test_delay_bit`、`sdr_*`
- **ONLY_419**：`msdc_retry`、`is_e1_chip`、`sd_tune_response`、`sd_tune_data`、
  `msdc_detect_bad_sd`、`msdc_reset_bad_sd_detecter`、`msdc_ops_card_event`、
  `check_boot_type`；`msdc_get_cd` 另有实现
- **ONLY_515**：`msdc_cqe_disable`/`_pre_enable`/`_post_disable`、`msdc_gate_clock`/
  `msdc_ungate_clock`、`msdc_hs400_enhanced_strobe`、`msdc_of_clock_parse`、
  `msdc_recheck_sdio_irq`

### 3.2 有内容的差异

| # | 主题 | 5.15 | 4.19 vendor | 判断 |
|---|---|---|---|---|
| 1 | `msdc_init_hw` 时钟保护 | `:1699` 置 `MSDC_CFG_MODE|CKPDN`，`:1730`/`:1751` 写 `MSDC_PATCH_BIT`*，`:1783` 清 CKPDN ⇒ 整个 init_hw 的寄存器写入都在 CKPDN 窗口内 | 先清 CKPDN（`:1746`）→ 门控 src_clk（`:1751-1754`）→ 写 PATCH_BIT（`:1755`）→ 再置 CKPDN（`:1765`）→ `MSDC_CFG_CKSTB` 轮询（`:1763`）→ 写 PATCH_BIT1（`:1766`） | 两套机制目标相同（保护 CKGEN delay 写）。**上一轮 §10.2「CKPDN 保护缺失」结论不成立**；但 5.15 init_hw 里没有 src_clk 门控而 4.19 有，两者是否在本硬件等价 **UNVERIFIED**（CKPDN 的确切语义未从参考代码直接证明） |
| 2 | `msdc_set_mclk` | `:940` clr CKPDN → `:945-948` 门控 src_clk 或其 parent → `:950-956` 写 CKDIV → `:957-960` ungate → `:962` `readl_poll_timeout(CKSTB)` → `:963` set CKPDN | 同结构（且注释称 src_clk/HCLK 共用 gate 位） | 5.15 保留 `src_clk_cg` 可选时钟，MT6785 上 `INFRACFG_AO_MSDC0_CG`(bit2) 与 `SCK_CG`(bit6) 是**不同位** ⇒ 该 vendor 注释不适用于 MT6785，DT 应同时给 `hclk` 和 `source_cg` |
| 2 | `msdc_reset_hw` | `:666+` `readl_poll_timeout_atomic(..., 0, 0)`（无超时自旋，失败仅告警） | `msdc_retry(..., 100, 1000, ...)`（100 次×1ms 超时） | MT6785 上复位是同步位，无超时风险；不移植 vendor 私有 retry 封装 |
| 3 | `msdc_tune_response` 重试次数 | `j < 3` | `for (j = 0; j < 10; j++)`（每相位重试 10 次） | **决定不改**：3 是 mt8183/mt6779 上游验证值，10 是 BSP 泛化调整，非 MT6785 寄存器事实 ⇒ 记 UNVERIFIED，A/B 验证项 |
| 4 | `msdc_irq` / `msdc_data_xfer_done` | 用 `readl_poll_timeout_atomic`（20ms）等 DMA_STOP/DMA_CFG_STS，返回 void/bool | 死等（`while (...) cpu_relax()`） | 5.15 更安全，保留 |
| 5 | `msdc_ops_set_ios` | 不选 pinctrl 态 | 额外 select `pins_default`/`pins_pull_down` + `mdelay(1)` | 4.19 的 `pull_down` 态 lineage DT 都没定义（lookup 失败可容忍）；5.15 由 switch_volt 管理态，保留 5.15 |
| 6 | `msdc_ops_switch_volt` | 无 vqmmc/错误直接 return；仅 180/330 合法 | 额外错误分支 | 见 §2.1(3)，5.15 语义清楚，保留 |
| 7 | PM | 标准 runtime PM（`cqhci_suspend` + `pm_runtime_force_*`） | 仅 `mmc_gpio_set_cd_wake` | MSDC0 是 `non-removable`、无 CD gpio ⇒ 启动路径无差异 |
| 8 | `msdc_restore_reg` | 去掉 src_clk 门控 | 有 src_clk 门控 | 与 #1 同源，保留 5.15 |

## 4. SoC-specific 差异：`MSDC_PATCH_BIT1` bit16（已实现驱动补丁）

### 4.1 证据

| 来源 | 值 | 行号 |
|---|---|---|
| 4.14 MT6785 专属默认值 | `MSDC_PB1_DEFAULT_VAL 0xFFE20349`（bit16 = 0） | `begonia-dev_14.0/drivers/mmc/host/mediatek/ComboA/mt6785/msdc_cust.h:522` |
| 4.14 位定义 | `MSDC_PB1_SINGLE_BURST (0x1 << 16)` | `ComboA/msdc_reg.h:717` |
| 4.19 同 SoC 初始化 | `writel(0xfffe4089, ... + MSDC_PATCH_BIT1)`（bit16 = 0） | `xiaomi-mt6785-dev_lineage-24.0/drivers/mmc/host/mtk-sd.c:1766` |
| 5.15 上游初始化 | `writel(0xffff4089, ...)`（bit16 = 1） | 改前 `mtk-sd.c:1734`；改后 :1732-1735 |

位级解码（python 验证）：

| 来源 | 生效值 | 置位 bit |
|---|---|---|
| 5.15 init | `0xffff4309` | 0,3,8,9,14,16,17-31 |
| 4.19 init | `0xfffe4309` | 0,3,8,9,14,17-31（**缺 16**） |
| 4.14 MT6785 cust | `0xFFE20349` | 0,3,6,8,9,17,21-31（**bit16=0**） |

`diff(5.15_init, 4.19_init) = {16}` ⇒ 5.15 的 MT6785 初始化里**唯一**与该 SoC 厂商数据
冲突的可配置位就是 bit16（SINGLE_BURST）。其余差异位（6/14/18/19/20）属 autok 上下文，
两侧都从同一个 `sdr_set_bits(MSDC_PATCH_BIT, ...)` 派生，不单独比较。

### 4.2 实现与为何这样实现

- 采用 per-SoC 字段 `no_single_burst`（而不是按 compatible 字符串打补丁），
  与现有 `dev_comp` 风格一致，其它 SoC 行为零变化（默认 `false`）。
- 清 bit16 = **关闭 single burst**，属于更保守的传输模式，不影响任何完整性检查；
  不涉及 CRC/ECC/tuning 判定。
- 编译验证见 §1；`mtk-sd.o` 生成成功，说明字段/宏被所有引用点正确解析。

## 5. 寄存器与 DMA：无差异的证据

- 寄存器宏表：5.15 215 条 / 4.19 233 条，**同名宏没有任何一个值不同**；
  4.19 多的是 vendor 私有宏，5.15 多的是 `EMMC51_CFG0 0x204`、`EMMC50_CFG1 0x20c`、
  `CQHCI_SETTING 0x7fc`、`MSDC_PS_DATA1`、`SDC_DAT1_IRQ_TRIGGER`、
  `EMMC50_CFG_CMD_RESP_SEL` 等。
- `msdc_dma_setup` 两边**逐字节相同**：GPDMA/BDMA descriptor 位域
  （`GPDMA_DESC_HWO/BD/CHECKSUM`、`BDMA_DESC_BLKPAD/DWPAD/PTR_H4(bit28)/BUFLEN_EXT/
  BUFLEN/EOL`、`DECSEN`、`(MSDC_BURST_64B << 12) | (1 << 8)`、`DMA_SA_H4BIT`、`MSDC_DMA_SA`）
  完全一致 ⇒ 不存在「4.14 与 5.15 DMA 描述符布局不同」的移植风险。
- `MSDC_CFG_CKDIV` 位宽：4.14 宏为 `(0xfff << 8)`（12 位，`ComboA/msdc_reg.h:506`），
  5.15 宏为 `(0xff << 8)`（8 位，`mtk-sd.c:109`），但 5.15 用字段宽度
  `clk_div_bits` 扩展，`mt6785_compat.clk_div_bits = 12`（`mtk-sd.c:605`）⇒ 等价。
  4.19 同 SoC 的 `mt6785_compat`（`mtk-sd.c:522-532`）与 5.15 现有
  `mt6785_compat`（`mtk-sd.c:604-617`）**逐字段相同**，5.15 仅多
  `recheck_sdio_irq`/`use_internal_cd` 两个新字段 ⇒ 上一轮 +16 行 SoC data 被同 SoC
  厂商数据验证。

## 6. 供电与时钟闭环状态

### 6.1 VMMC（阻塞，pmic-chain）

| 事实 | 证据 |
|---|---|
| 4.14：msdc0 `vmmc-supply = <&mt_pmic_vemc_ldo_reg>`，且只有 vmmc | `cust_mt6785_msdc.dtsi:15-42` |
| 4.14 标签定义：LDO_VEMC，2.9-3.3V，ramp 60us | `begonia-dev_14.0/arch/arm64/boot/dts/mediatek/mt6358.dtsi:449-454` |
| 5.15 标签名是 `mt6358_vemc_reg`（不是 `mt_pmic_vemc_ldo_reg`） | `sources/gki/common/arch/arm64/boot/dts/mediatek/mt6358.dtsi:273-277` |
| 5.15 驱动支持 VEMC | `drivers/regulator/mt6358-regulator.c:469`；`Kconfig:771-777`；`Makefile:96` |
| 5.15 mt6358.dtsi 是 overlay（`&pwrap` 开头，:6），无 mt6785 文件 include | `mt6358.dtsi:1-8` |
| 5.15 pwrap 节点 disabled | `mt6785.dtsi:343-346` |
| **defconfig 选错 PMIC**：begonia fragment 写 `CONFIG_REGULATOR_MT6359=y` | `arch/arm64/configs/begonia_gki_defconfig:49` |

⇒ 需要 pmic-chain：fragment 改 `CONFIG_REGULATOR_MT6358=y`（删 MT6359）、板级
include `mt6358.dtsi`、`&pwrap { status = "okay"; }`。否则 `&mt6358_vemc_reg`
无驱动、mmc probe 永久 `-EPROBE_DEFER`。

### 6.2 VQMMC：硬件不存在

4.14/4.19 的 msdc0 都只有 `vmmc-supply`。后果已代码实证（见 `proposal_mmc.txt` §3.2）：
`mtk-sd.c:1505-1530` 无 vqmmc 时直接 return 0 且不 select `pins_uhs`
⇒ HS200 仍可选（电压切换假成功），但 **DS(GPIO175) 永不复用 ⇒ HS400 不可用**。

### 6.3 时钟：已闭环

| 事实 | 证据 |
|---|---|
| 驱动存在，`CLK_OF_DECLARE_DRIVER` 三项 | `clk-mt6785.c:3436/:3438/:3440` |
| `CONFIG_COMMON_CLK_MT6785` default y | `drivers/clk/mediatek/Kconfig:262-268` |
| 时钟 ID（无 `CLK_` 前缀） | `include/dt-bindings/clock/mt6785-clk.h`：`TOP_MUX_MSDC50_0 9`、`INFRACFG_AO_MSDC0_CG 29`、`INFRACFG_AO_MSDC0_SCK_CG 32` |
| 实际注册：mux `msdc50_0_sel` / gate `infra_msdc0`(bit2) / gate `infra_msdc0_sck`(bit6) | `clk-mt6785.c:1111-1117`、`:1636`、`:1642` |
| mtk-sd 解析：source 必需 / hclk 必需 / bus_clk 可选 / source_cg 可选 | `mtk-sd.c:2565-2585`（source `:2570-2572`、hclk `:2574-2576`、bus_clk `:2578-2580`、source_cg `:2583-2585`） |

注意 MT6785 的两个 gate 是**不同 bit**（2 vs 6），不能参照 4.19 注释里
「src_clk 与 HCLK 共用一位（MT6781）」的说法；DT 同时给 `hclk` 与 `source_cg` 安全。
另外 `mt6785.dtsi` 目前**没有** `#include <dt-bindings/clock/mt6785-clk.h>`
（只 include gic/irq，`:26-27`），落 DTS 前需 dts-audit 补。

## 7. HS400：为什么阶段 A 必须去掉 `mmc-hs400-1_8v`

7.1 失败是**致命**的，不是降速：

```
drivers/mmc/core/mmc.c:1804  err = mmc_select_timing(card); if (err) goto free_card;
drivers/mmc/core/mmc.c:1808      err = mmc_hs200_tuning(card);
drivers/mmc/core/mmc.c:1809      if (!err) err = mmc_select_hs400(card);
drivers/mmc/core/mmc.c:1814      if (err) goto free_card;     <== 卡初始化失败
drivers/mmc/core/mmc.c:1250-1254 mmc_select_hs400() 的 out_err 直接返回错误
                                 （不自动回退 HS200）
```

7.2 mtk-sd 的 HS400 路径依赖 DS：`msdc_prepare_hs400_tuning()` 写 `PAD_DS_TUNE`
（`mtk-sd.c:2306-2322`），`msdc_execute_hs400_tuning()` 扫描 DLY1 窗口、失败返回
`-EIO`（`:2324-2385`，错误串 "Failed to tuning DS pin delay!" :2383）。
DS 未 mux ⇒ 采样窗口无效 ⇒ tuning 失败 ⇒ §7.1 的 `goto free_card`。
⇒ 阶段 A（HS200-only）先跑通；HS400 必须有 vqmmc（正规）或把 DS 放进 default 态
（B-0 变体，UNVERIFIED），且保留 HS200 镜像回退。

7.3 完整性检查：本方案**没有**关闭任何检查。HS400 下清 `MSDC_PATCH_BIT2_CFGCRCSTS`
是上游 `mtk-sd.c:2318` 的行为（"hs400 mode must set it to 0"），不是本项目加的；
本轮唯一清掉的 `PATCH_BIT1` bit16 只是关掉 single burst（更保守）。

## 8. 保守档位阶梯（详见 `proposal_mmc.txt` §5）

| 档 | 内容 | 目的 |
|---|---|---|
| A0 | mmc0 disabled | 依赖未闭环前的唯一合法状态 |
| A1 | 提案 §3 节点：HS200 + DDR52，无 HS400 | 首个可启动目标 |
| A2 | 去掉 `mmc-hs200-1_8v`，退 DDR52/HS | HS200 CRC/timeout 时（无 vqmmc 的电气风险） |
| A3 | `max-frequency = <52000000>` | 定位时钟/时序问题，不动完整性检查 |
| B | 加 `mmc-hs400-1_8v` + `hs400-ds-delay = <0x12814>` | 需 B-1（vqmmc）或 B-0（DS 进 default） |

## 9. UNVERIFIED

| # | 内容 | 原因 |
|---|---|---|
| U1 | MT6358 VEMC 实际输出电压 | DT 只给范围 2.9-3.3V；实际值由 LK/PMIC 决定，未读回 |
| U2 | 无 vqmmc 时 HS200 的电气合规性 | 4.14 如此出货，但无 JEDEC 级验证 |
| U3 | `hs400-ds-delay = 0x12814` | 仅来自 4.19 vendor DT（`cust_mt6785_msdc.dtsi:25`），未在 5.15 验证 |
| U4 | `drive-strength = 4` 的欧姆值 | DRV_GRP4 的电气含义未换算 |
| U5 | eMMC 是否需要 bias | 4.14/4.19 均无；MT6785 pin 无 per-pin bias 缺省 |
| U6 | DS 放进 default 态的 B-0 变体 | 偏离 4.19 vendor 结构，需实测 |
| U7 | HS400 因 DS 未 mux 必失败 | 由代码链路推导，未真机复现（本任务禁止刷机） |
| U8 | `msdc_tune_response` 重试 3 次 vs 10 次 | 上游值 vs BSP 值，需 A/B |
| U9 | 全部 pinctrl/节点改动 | 仅离线 cpp+dtc 通过，未编译进 dtb、未上机 |

## 10. 证据索引

- 5.15 驱动：`drivers/mmc/host/mtk-sd.c`（probe `:2661-2680`、switch_volt `:1505-1530`、
  init_hw `:1687-1815`、PATCH_BIT1 patch `:1732-1735`、HS400 tuning `:2306-2385`、
  clock parse `:2548-2582`、compat `:604-617`）
- 5.15 core：`drivers/mmc/core/mmc.c:1161-1256`、`:1466-1482`、`:1804-1816`；
  `drivers/mmc/core/core.c:1161-1176`；`drivers/mmc/core/host.c:285-400`
- 5.15 pinctrl：`drivers/pinctrl/mediatek/pinctrl-paris.c:363-368`、
  `pinctrl-mt6785.c:677-680/:818-819`、`pinctrl-mtk-common-v2.c:886-891`、
  `pinctrl-mtk-mt6785.h:1734-1740`、`include/dt-bindings/pinctrl/mt6785-pinfunc.h:1061-1094`
- 5.15 clk：`drivers/clk/mediatek/clk-mt6785.c:1111-1117/:1636/:1642/:3436-3440`、
  `Kconfig:262-268`、`include/dt-bindings/clock/mt6785-clk.h`
- 5.15 pmic：`mt6358.dtsi:273-277`、`drivers/regulator/mt6358-regulator.c:469`、
  `arch/arm64/configs/begonia_gki_defconfig:49`
- 4.14：`begonia-dev_14.0/.../cust_mt6785_msdc.dtsi:15-42/:86-131`、
  `ComboA/mt6785/msdc_cust.h:522`、`ComboA/msdc_reg.h:506/:717`、
  `mt6358.dtsi:449-454`
- 4.19：`xiaomi-mt6785-dev_lineage-24.0/.../cust_mt6785_msdc.dtsi:30-78`、
  `mt6785.dts:3261-3266`、`drivers/mmc/host/mtk-sd.c:522-532/:1766`
- 本轮提案：`docs/_parts/proposal_mmc.txt`
