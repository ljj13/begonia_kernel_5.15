状态：PASS — 推荐 `pinctrl-mt6785.c` 作为 P2 首个移植驱动：3 个外来文件、2 个约 8 行的 helper、零私有跨模块 API、编译期不依赖 DT。

# P2 首个移植驱动候选选型（Lead 指派「task-14」，但面板 task-14 已被 bootchain 占用为「P2 启动阶段与设备树基线」，故本文不认领该 id）

## 0. 结论

| 排序 | 候选 | 外来文件 | 外来行数 | 需改 5.15 现有文件 | 私有跨模块 API | 编译期需 DT | 不改功能可编译 |
|---|---|---|---|---|---|---|---|
| **1** | `pinctrl-mt6785.c` | **3** | **4,129** | 1 个（+~20 行） | 无 | **否** | **是** |
| 2 | `mtk-pmic-wrap` 的 mt6785 数据 | 0 | 0（+~90 行 patch） | 1 个 | 无 | 否 | 是（但非独立驱动） |
| 3 | `clk-mt6785.c` | 3 | 4,793 | 2 个（49 条 mux 重写） | 有（`cam_if_on`→pg.c） | 是 | 否 |
| 4 | `clk-mt6785-pg.c` | 3 | 5,570 | 1 个 | 有（spm） | 是 | 否 |
| 5 | vendor thermal | 267 文件/4.2 MB | — | 多个 | 有（mt-plat/mach/sspm） | 是 | 否 |
| 6 | `mtk-sd.c`/MT6359/8250/i2c | 0 | 0 | — | 无 | 否 | 不适用（5.15 已有） |

**第一名理由**：判据是"搬进 5.15 的外来文件最少"。pinctrl 只需 3 个文件（驱动 817 行 + 纯数据头 2,082 行 + DT binding 1,230 行），且**唯一**的 API 缺口是两个 8 行 helper；clk 虽然也是"一个 SoC 文件"，但它把 `cam_if_on()` 留给 5,508 行的 `clk-mt6785-pg.c`，还要重写 49 条 mux 表项，外来面反而更大。

## 1. 口径与判据（全部实测）

- 源树：`sources/ref/xiaomi-begonia-dev_aosp-13`（4.14.336，`119b3f501476d428815e4f27c3d975217e6e0984`）。
- 目标树：`sources/gki/common`（5.15.216，`afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`）。
- `/home/Fog/susfs/ksrc` = 4.14.356-openela-rc1（`0d2ec0ae…`），**无 `.config`、无任何 `.o`**（`ls` 实测为空）⇒ 不能当"实际编译集合"证据，一律按 `begonia_user_defconfig` 判断（CONFIRMED）。
- defconfig 关键开关：`CONFIG_COMMON_CLK_MT6785=y`(:4077)、`CONFIG_PINCTRL_MT6785=y`(:2640)、`CONFIG_PINCTRL_MTK_PARIS=y`(:2638)、`CONFIG_MMC_MTK_PRO=y`(:3694) 而 `CONFIG_MMC_MTK` 未设、`CONFIG_MTK_FB=y`(:138)、`CONFIG_DRM` 未设。
- 日志：`logs/refsrc/p2_{env,sizes,deps,api,coupling,detail,final,bodies}.txt`。

## 2. 候选逐项

### 2.1 `drivers/pinctrl/mediatek/pinctrl-mt6785.c`（推荐）

1. **规模**：817 行；`#include` 仅 2 条且全为私有（`pinctrl-mtk-mt6785.h`、`pinctrl-paris.h`），**0 条 dt-bindings、0 条 linux/**；数据头 `pinctrl-mtk-mt6785.h` 2,082 行（211 个 pin）；函数 2 个（probe/init）+ 13 张 reg_cal 表。
2. **依赖闭合度**：5.15 树内已有 `pinctrl-paris.c`[V]、`pinctrl-paris.h`[V]、`pinctrl-mtk-common-v2.c`[V]、`pinctrl-mtk-common-v2.h`[V]、`mtk-eint.c`[V]；`mtk_paris_pinctrl_probe` 在 5.15 已导出（`pinctrl-paris.c:986`），签名与 4.14 完全一致（两版均在 `pinctrl-paris.h:60-61`）。`struct mtk_pin_desc` 两版逐字段相同（4.14 `:188-194` / 5.15 `:176-182`）；`MTK_PIN`/`MTK_FUNCTION`/`MTK_EINT_FUNCTION` 宏两版相同（`pinctrl-paris.h:31/37/43`）。
3. **API 迁移面**：缺口只有 3 处 —— ①`mtk_pinconf_drive_set_direct_val`（4.14 `pinctrl-mtk-common-v2.c:1036`，body 仅 `mtk_hw_set_value(hw,desc,PINCTRL_PIN_REG_DRV,arg)`）②`mtk_pinconf_drive_get_direct_val`（`:1046`，body 仅 `mtk_hw_get_value`）③`mtk_eint_pm_ops_v2`（`:484`）—— 5.15 三者均 0 命中，但 5.15 已提供等价 `mtk_paris_pinctrl_pm_ops`（`pinctrl-paris.c:1002`）可直接替换。另 `struct mtk_pin_soc` 在 5.15 删除了 `race_free_access`/`eh_pin_pinmux` 两字段（4.14 `:219/:222`），`mt6785_data` 里删 1 行即可（5.15 全树对这两个字段 0 引用）。**需改行数估计：+20 / −2（±50%）**。
4. **是否需要 DT**：编译期**不需要**（`.c` 不 include 任何 dt-bindings）；运行期需要 `mediatek,mt6785-pinctrl` 节点（`pinctrl-mt6785.c:795`）。`mt6785-pinfunc.h`（1,230 行）只被 DTS 使用，可后补。
5. **私有跨模块 API**：**无**。只依赖 pinctrl 核心 + 已导出的 MTK helper（`pinctrl-mtk-common-v2.c` 26 个 EXPORT、`mtk-eint.c` 5 个）⇒ 5.15 的 `tristate` Kconfig 模型下可做成模块。
6. **风险**：5.15 的 paris 只解引用 `soc->{pins,npins,ngrps,nfuncs,reg_cal,eint_hw,gpio_m,base_names,nbase_names,bias_*,drive_*,adv_*}`，`mt6785_data` 全部提供（`base_names` 两版都未设，行为一致）；风险集中在"drive 直值 vs rev1 缩放"语义，逐字搬两个 helper 即保持原功能。

### 2.2 `mtk-pmic-wrap` 的 mt6785 数据（最小 diff，但不算独立驱动）

4.14 `drivers/soc/mediatek/mtk-pmic-wrap.c` 有 `mt6785_regs[]`(:1098)、`pwrap_mt6785`(:3778)、compatible `mediatek,mt6785-pwrap`(:3934)；5.15 同文件 2,288 行、`mt6785` 命中 **0**。移植 = 抄 regs 表 + 1 个 `pmic_wrapper_type` + 1 条 of_match（约 90 行，±50%）。优点：零新文件、零私有 API；缺点：它是共享驱动补 SoC 数据，不满足"MT6785 首发驱动"的叙事，且 5.15 的 `struct pmic_wrapper_type` 字段需逐项核对。

### 2.3 `drivers/clk/mediatek/clk-mt6785.c`

1. **规模**：4,294 行；10 条 include（4 私有 + 1 dt-bindings + 5 linux）；函数约 47 个；49 条 mux 表项 + 1 组 composite + PLL 表。
2. **依赖闭合度**：5.15 有 `clk-mtk.c/.h`[V]、`clk-gate.c/.h`[V]、`clk-mux.c/.h`[V]、`clk-pll.c`[V]、`clk-cpumux.c/.h`[V]、`reset.c`[V]；`mtk_clk_register_{gates,muxes,plls,factors,fixed_clks,composites}` 全部存在且已导出（`clk-mtk.c` 5 个 EXPORT、`clk-mux.c:201`）。**但** `clk-mt6785.c` 调用的 `cam_if_on()` 不在本文件（本文件只自带 `check_*_clk_sts`、`mt_get_abist_freq`、`mt_get_ckgen_freq`），定义在 `clk-mt6785-pg.c` ⇒ 必须连 pg.c 一起搬或打桩。
3. **API 迁移面**：①49 条 mux 全用 4.14 的 `MUX_CLR_SET_UPD_FLAGS`（实测 49 条，`CLR_SET_UPD_FLAGS` 单独 0 条），5.15 已改名 `GATE_CLR_SET_UPD_FLAGS` 且 `struct mtk_clk_mux` 从"平铺字段"改为 `const struct mtk_mux *data`（`clk-mux.h` 4.14:12-30 vs 5.15:12-20）⇒ 49 条逐条重写；②`struct mtk_pll_data` 5.15 删了 `iso_mask/pwron_mask/rst_bar_reg`、`pcwchgreg`→`pcw_chg_reg`、`en_reg` 移到末尾并新增 `pll_en_bit`（4.14 `clk-mtk.h:254` vs 5.15 `:214`），本文件用到 `.fmax/.fmin/.en_mask`（各 1 处）需核对；③`struct mtk_gate` 5.15 删了 `pwr_stat`（4.14 `:205`），本文件 0 使用（安全）。**需改行数估计：49 条 mux + 若干 PLL 字段 ≈ 120–200 行（±50%）**。
4. **是否需要 DT**：编译期**需要** `dt-bindings/clock/mt6785-clk.h`（499 行，5.15 无）；运行期需要 `mediatek,mt6785-*` 时钟节点。
5. **私有跨模块 API**：有 —— `cam_if_on()`（pg.c）、以及 pg.c 侧的 `register_pg_callback`/`spm_topaxi_protect`（spm 私有）。
6. **风险**：mux 表重写是机械但易错的 49 处；`cam_if_on` 打桩会改变 cam 时钟门控行为 ⇒ **不能"不改功能"编译通过**。

### 2.4 `drivers/clk/mediatek/clk-mt6785-pg.c`

5,508 行 + `clk-mt6785-pg.h`(79) + `clk-mtk-v1.h`(62，5.15 无)；include 里 `clk-mtk-v1.h` 与 `mtk_clk_lock/unlock` 是 4.14 私有；`register_pg_callback`/`spm_topaxi_protect` 属 spm 私有跨模块 API。作为"首个移植"体量过大且依赖私有框架，排除。

### 2.5 vendor thermal（`drivers/misc/mediatek/thermal`）

267 个 .c/.h、4.2 MB；`mt6785/` 25 个文件，私有 include 含 `mach/mtk_thermal.h`、`mt-plat/mtk_thermal_monitor.h`、`mt-plat/sync_write.h`、`sspm_ipi.h`、`mtk_idle.h`、`mtk_gpufreq.h`；5.15 只有 `drivers/thermal/mtk_thermal.c`（无 mt6785 数据）。私有跨模块依赖最多，排除。

### 2.6 已在 5.15 的"可复用件"（说明为何不算首发驱动）

`mtk-sd.c`（5.15 2,920 行，`mt6785` 命中 0）、`mt6359-regulator.c`（997 行，`mt6359` 55 处）、`rtc-mt6397.c`（363 行）、`mfd/mt6397-core.c`（285 行，`mt6359` 11 处）、`i2c-mt65xx.c`、`8250_mtk.c` 均已在 5.15；它们要么是基线参照，要么只需加 1–2 行 compatible，不构成"MT6785 驱动移植"。另注：4.14 的 begonia 实际用 `CONFIG_MMC_MTK_PRO=y`（vendor `drivers/mmc/host/mediatek/`），上游 `mtk-sd.c` 根本没编进来 ⇒ 拿它当"begonia 现役驱动"是错的。

## 3. 依赖闭合度矩阵

| 5.15 文件 | pinctrl | clk | pg.c |
|---|---|---|---|
| `pinctrl-paris.c/.h` | [V] | — | — |
| `pinctrl-mtk-common-v2.c/.h` | [V]（缺 2 helper） | — | — |
| `mtk-eint.c` | [V] | — | — |
| `clk-mtk.c/.h` | — | [V] | [V] |
| `clk-gate.c/.h`、`clk-mux.c/.h`、`clk-pll.c`、`clk-cpumux.c/.h` | — | [V]（mux 结构变了） | [V] |
| `clk-mtk-v1.h` | — | — | [X] |
| `dt-bindings/.../mt6785-clk.h` | — | [X]（编译期） | [X] |
| `dt-bindings/.../mt6785-pinfunc.h` | [X]（仅 DTS） | — | — |
| `clk-mt6785-pg.c`（`cam_if_on`） | — | [X] | 自身 |

## 4. 推荐与实施清单（第一名）

**选 `pinctrl-mt6785.c`。** 落地步骤（预计 1 人日，±50%）：
1. 拷 `pinctrl-mt6785.c`(817) + `pinctrl-mtk-mt6785.h`(2,082) 到 5.15 `drivers/pinctrl/mediatek/`；
2. 在 5.15 `pinctrl-mtk-common-v2.c` 补 `mtk_pinconf_drive_set_direct_val`/`_get_direct_val`（各 8 行，逐字搬 4.14 `:1036-1056`）+ 导出；
3. `mt6785_data` 删 `.race_free_access`、`.pm` 改用 `mtk_paris_pinctrl_pm_ops`；
4. `Makefile` 加 `obj-$(CONFIG_PINCTRL_MT6785) += pinctrl-mt6785.o`，`Kconfig` 加 6 行（照 `PINCTRL_MT6765` 模板，`select PINCTRL_MTK_PARIS`）；
5. 编译验证：`make ARCH=arm64 defconfig` + 打开 `CONFIG_PINCTRL_MT6785`，只编 `drivers/pinctrl/mediatek/`；DT 后补 `mt6785-pinfunc.h` 即可跑 probe。

## 5. 不确定性与阻碍

- 行数/改动量均为 grep 实测 + 人工判读，**±50%**；未做真编译（本任务只读）。
- 5.15 paris 在 `base_names=NULL` 时的运行时行为未验证（4.14 同样未设，风险低）。
- `mtk-pmic-wrap` 若作为"第 0 号热身"更稳，但需先核对 5.15 `struct pmic_wrapper_type` 字段。
- 未联网，未核对厂商是否有 MT6785 的 5.15 BSP（若有，上述外来文件数可整体下降）。

## 6. 给移植执行者的交接要点（pinctrl-mt6785，可直接照做）

**A. 要拷的 3 个文件（源 = `sources/ref/xiaomi-begonia-dev_aosp-13`，目标 = `sources/gki/common`）**

| # | 4.14 源路径 | 行数 | 5.15 目标路径 | 编译期必需 |
|---|---|---|---|---|
| 1 | `drivers/pinctrl/mediatek/pinctrl-mt6785.c` | 817 | `drivers/pinctrl/mediatek/pinctrl-mt6785.c` | 是 |
| 2 | `drivers/pinctrl/mediatek/pinctrl-mtk-mt6785.h` | 2,082 | `drivers/pinctrl/mediatek/pinctrl-mtk-mt6785.h` | 是（被 #1 include） |
| 3 | `include/dt-bindings/pinctrl/mt6785-pinfunc.h` | 1,230 | `include/dt-bindings/pinctrl/mt6785-pinfunc.h` | **否**（只给 DTS 用，可后补） |

**B. 两个 helper 的落点**

- 4.14 源：`drivers/pinctrl/mediatek/pinctrl-mtk-common-v2.c:1036`（`mtk_pinconf_drive_set_direct_val`）与 `:1046`（`mtk_pinconf_drive_get_direct_val`），各 8 行，body 分别是 `mtk_hw_set_value(hw, desc, PINCTRL_PIN_REG_DRV, arg)` / `mtk_hw_get_value(hw, desc, PINCTRL_PIN_REG_DRV, val)`。
- 5.15 落点建议：插在 `mtk_pinconf_drive_get_rev1()` 结束（5.15 `pinctrl-mtk-common-v2.c:884`）之后、`mtk_pinconf_drive_set_raw()`（`:886`）之前，即**约 `:885` 处**；两个函数后各加一行 `EXPORT_SYMBOL_GPL(...)`（5.15 该文件 26 个 helper 全部导出，保持一致）。

**C. `mt6785_data` 的两处改动（4.14 `pinctrl-mt6785.c:779-792`）**

- 删 `:787` 的 `.race_free_access = true,`（5.15 `struct mtk_pin_soc` 已无此字段，全树 0 引用）。
- `:808` 的 `.pm = &mtk_eint_pm_ops_v2` 改为 `.pm = &mtk_paris_pinctrl_pm_ops`（5.15 `pinctrl-paris.h:69` 已 `extern` 声明，无需额外 include；先例 `pinctrl-mt8192.c:1396`）。

**D. 构建接线（照 5.15 的 mt6765 模板）**

- `drivers/pinctrl/mediatek/Makefile`：`obj-$(CONFIG_PINCTRL_MT6785) += pinctrl-mt6785.o`（模板见该文件 `:14`）。
- `drivers/pinctrl/mediatek/Kconfig`：6 行块，照 `PINCTRL_MT6765`（5.15 `:90-95`），`tristate` + `depends on OF` + `depends on ARM64 || COMPILE_TEST` + `default ARM64 && ARCH_MEDIATEK` + `select PINCTRL_MTK_PARIS`。
- 编译验证（不需要 DT）：`make ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- defconfig` → 打开 `CONFIG_PINCTRL_MT6785` → `make ARCH=arm64 drivers/pinctrl/mediatek/`。

**E. `mtk_eint_pm_ops_v2` 与 5.15 `mtk_paris_pinctrl_pm_ops` 等价性（已逐字段核对，CONFIRMED）**

两者成员完全相同：`.suspend_noirq` / `.resume_noirq`，两个回调签名均为 `static int f(struct device *device)`，body 均为 `dev_get_drvdata(device)` 取 `struct mtk_pinctrl *` 后调 `mtk_eint_do_suspend/resume(pctl->eint)`（4.14 `pinctrl-mtk-common-v2.c:470-487` vs 5.15 `pinctrl-paris.c:988-1004`）⇒ **可直接换用，无行为差异**。
