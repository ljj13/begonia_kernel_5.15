# P2.3 — clk-mt6785 时钟/复位子系统移植

**状态：PORTED + 编译验证通过（clang 告警级）；整树构建结论以 Lead 的
`scripts/build_device.sh //common:kernel_aarch64_begonia_dist`（thin-LTO）日志为准。**
目标树 `sources/gki/common`（分支 `port/begonia-5.15-bringup`），只读参考
`sources/ref/xiaomi-begonia-dev_aosp-13`。复位 bindings：4.14 ref **无**
`include/dt-bindings/reset-controller/mt6785-resets.h`（已 `ls` 确认），MT6785 无独立 reset 表，
故**不新增 reset 头文件**，reset 侧沿用 `clk-mtk.c` 公共部分。
## 1. 结论速览

| 项 | 结果 |
|---|---|
| 驱动 | `drivers/clk/mediatek/clk-mt6785.c`，3488 行（4.14 原文件 4294 行，含 `#if` 死分支） |
| 时钟总数 | 393 = 243 gate + 48 mux-with-gate + 78 fixed-factor + 7 div-gate + 6 mux + 1 fixed + 10 PLL；另 1 张 audio composite 表 |
| mux 转换 | 活表 **48/48**；grep 到的第 49 条在 `MT_CCF_BRINGUP=1` 死分支（4.14 出厂值 0） |
| pg.c | **未移植**（5.15 无私有 SPM/MTCMOS 接口，证据见 §6）；`cam_if_on()` 重实现 |
| DT | 发现 5.15 DTSI 用带 SoC 前缀的 compatible，驱动侧已双向兼容（§8） |
| 编译 | clang `-fsyntax-only` + 内核等价告警集：**0 诊断** |

## 2. 改动清单与代码量

| 文件 | 动作 | 行数 |
|---|---|---|
| `drivers/clk/mediatek/clk-mt6785.c` | 新增（由 4.14 逐表移植） | +3488 |
| `drivers/clk/mediatek/Kconfig:262` | 新增 `config COMMON_CLK_MT6785` | +8 |
| `drivers/clk/mediatek/Makefile:20` | `obj-$(CONFIG_COMMON_CLK_MT6785) += clk-mt6785.o` | +1 |
| `include/dt-bindings/clock/mt6785-clk.h` | 新增（4.14 原样） | 460 |
| `docs/_parts/p2_clk.md` | 本文 | — |

未触碰：`BUILD.bazel`、`begonia_gki_defconfig`、`build.config.begonia`、`arch/arm64/boot/dts/**`、
`pinctrl/**`、`mmc/**`、`soc/**`、`docs/*.md` 正式文件、`sources/ref/**`。未改他人文件，无需 patch。

**Kconfig 理由**：`COMMON_CLK_MT6785` 复制 MT6779 形状——`tristate` +
`depends on (ARCH_MEDIATEK && ARM64) || COMPILE_TEST` + `select COMMON_CLK_MEDIATEK` +
`default ARCH_MEDIATEK && ARM64`。`COMMON_CLK_MEDIATEK` 已存在（`drivers/clk/mediatek/Kconfig:8`，
选中后 `Makefile:2` 一并编译 `clk-mtk.o clk-pll.o clk-gate.o clk-mux.o reset.o`）。
`begonia_gki_defconfig:14` 已有 `CONFIG_ARCH_MEDIATEK=y`，且显式写了
`# CONFIG_COMMON_CLK_MT6765/MT6779 is not set`，新符号无 not-set 行 → 下次 olddefconfig 自动 `=y`，
**defconfig 无需改动**（旁证：`out/cache/*/common/.config` 已含 `CONFIG_COMMON_CLK_MEDIATEK=y`）。

## 3. mux 转换（48/48）

5.15 `clk-mux.h:62-76`：`MUX_GATE_CLR_SET_UPD_FLAGS(_id,_name,_parents,_mux_ofs,_set_ofs,_clr_ofs,
_shift,_width,_gate,_upd_ofs,_upd,_flags)`；`MUX_GATE_CLR_SET_UPD` 为 11 参版本（自动补
`CLK_SET_RATE_PARENT`）。4.14 `MUX_CLR_SET_UPD_FLAGS` 参数表与之一一对应，故是**纯重命名**
（`MUX_CLR_SET_UPD_FLAGS` → `MUX_GATE_CLR_SET_UPD_FLAGS`），位域/寄存器未改一个字节。

按寄存器分组（合计 48，全部在 `clk-mt6785.c:1018-1282` 的 `top_muxes[]`）：
CLK_CFG_0:3（含唯一 FLAGS 条 `axi_sel`，`:1020-1023`，`0x004,0,CLK_IS_CRITICAL`）、CLK_CFG_1:2、
CLK_CFG_2:3、CLK_CFG_3:2、CLK_CFG_4:4、CLK_CFG_5:4、CLK_CFG_6:4、CLK_CFG_7:3、CLK_CFG_8:4、
CLK_CFG_9:4、CLK_CFG_10:4、CLK_CFG_11:4、CLK_CFG_12:4、CLK_CFG_13:3。
父表 72 个 `*_parents[]` 在 `:479-1016`；`top_audmuxes[]`（audio composite 表）在 `:1283-1300`，
用 5.15 `mtk_composite` 未改语义。另有 6 条纯 mux、7 条 `DIV_GATE`、78 条 `FACTOR`、
1 条 `FIXED_CLK`、10 条 `PLL` 均原样转换。

## 4. gate 转换（243 条 / 13 张表）

gate 寄存器组 `:1481-1574`，gate 表 `:1577-2418`：infra、mfg_cfg、apmixed、audio、cam、img、mm、
vdec、venc_global_con、apu_conn、apu0、apu1、apu_vcore。4.14 自带 8 个私有 `clk_ops`
（`:1433-1480`：`mtk_clk_gate_ops`、`_check`、`_dummy`、`_dummy_all`、`_inv`、`_inv_dummy`、
`_setclr_inv_dummy`、`_setclr_dump`）**原样保留**——其语义（单寄存器 `sta_ofs` 写 1/写 0、CAM 上电判定、
MTCMOS 域 dummy、极性反转）在 5.15 无等价物；其余 gate 沿用 5.15 全局 `mtk_clk_gate_ops_setclr`
/ `_setclr_inv`（`clk-gate.c` 导出，三段式 set/clr/sta，与 4.14 同构）。243 条全部经本地 `GATE_*`
宏展开，无逐条改写遗漏。

## 5. PLL 字段核对（10 个 PLL，13 个字段全兼容）

| 4.14 | 5.15 | 结论 |
|---|---|---|
| `en_reg` | `en_reg` + 新 `pll_en_bit` | 兼容：`en_reg=0` 时 `en_addr=base+REG_CON0`，EN 落 CON0 bit0，同 `PLL_EN=(1<<0)`；`pll_en_bit` 缺省 0 |
| `pcwchg_reg` | `pcw_chg_reg` | 重命名；未指定时回落 `base+REG_CON1`，同 4.14 |
| `iso_mask`、`pwron_mask`、`rst_bar_reg` | **已删除** | 本文件 10 条 PLL 一次都没用，无需处理 |
| `PLL_PWR_ON`/`PLL_ISO_EN` | `CON0_PWR_ON=BIT(0)`/`CON0_ISO_EN=BIT(1)` | 位值一致（`clk-pll.c:20-22`） |
| `en_mask`、`rst_bar_mask`、`HAVE_RST_BAR`、`PLL_AO`、`tuner_*`、`div_table` | 仍在 | 编译期验证通过 |

## 6. cam_if_on 与 clk-mt6785-pg.c（依赖缺口，有证据）

4.14 `clk-mt6785-pg.c` 共 5508 行，主体是 MTCMOS 域数据表 + `register_pg_callback()`
（`ref/.../clk-mt6785-pg.c:801`）把 `struct pg_callbacks` 挂到 SPM 私有框架，再借 `spm_read()` /
`spm_topapi_protect()` 读电源状态；它同时提供 `cam_if_on()`（同文件 `:5355`）。

5.15 树内 grep（`drivers/ include/ --include=*.c --include=*.h`）结果：
`register_pg_callback` **0**、`spm_topapi_protect` **0**、`struct pg_callbacks` **0**、
`spm_read`/`spm_write` **0**（唯一命中是我写在 `clk-mt6785.c:49` 的注释）。
结论：**pg.c 不可移植且不能打空桩**。处理方式：

1. 不移植 pg.c、不建 `clk-mt6785-pg.c`；`mtk_clk_register_gates()` 路径本身不依赖 pg.c，
   驱动独立成立（243 个 gate 全部注册）。
2. `cam_if_on()` 在 `clk-mt6785.c:62-95` 重实现：直接 `readl` SPM `PWR_STATUS(0x0160)` /
   `PWR_STATUS_2ND(0x0164)` 的 `BIT(25)`（值取自 4.14 pg.c 的 `CAM_PWR_STA_MASK=(0x1<<25)`）；
   SPM 基址由 `clk_mt6785_init()`（`:3466-3488`）可选解析 `mediatek,mt6785-sleep`/`mediatek,sleep` 节点，
   解析失败只 `pr_warn` 并返回 0（不 panic、不是空桩）。
3. **因此不可用的门控**：`cam_clks[]` 里 7 条 `GATE_CAM_CHECK` —— `camsys_cam`、`camsys_camtg`、
   `camsys_seninf`、`camsys_camsv0`、`camsys_camsv1`、`camsys_ccu`、`camsys_fake_eng`
   （`clk-mt6785.c:2032-2046`）。无 sleep 节点时它们 enable/disable 变 no-op（保持 bootloader 状态、
   不写 CAMSYS 寄存器，安全但无法软件关断）。另 3 条 `GATE_CAM_DUMMY`（larb6/larb7/gals）本就是 no-op
   （MTCMOS 域管理），不受影响。pg.c 里其余域的 MTCMOS 时钟（mm/img/vdec/venc/apu 的 `*_DUMMY`）
   4.14 同样是 dummy ops，不由 clk 驱动开关，行为一致。

## 7. 时钟 ID / bindings 一致性

`include/dt-bindings/clock/mt6785-clk.h` 与 4.14 源**逐字节相同**
（`sha256 e31650fd16cd471c67ee36a1f3643a492bf76e1116dfdd3d9858bb31d54d75dd`，451 个 `#define`：
TOP_ 154、INFRACFG_ 111、APMIXED_ 26、SCP_ 25、AUDIO_ 13、CAMSYS_ 11、MMSYS_ 6、VENC_ 5、
APU_ 4、MFGCFG_ 2、其余各 1）。驱动 `NR_CLKS=451` 与之一致，无 ID 重编号 → DTS 里
`<&topckgen CLK_TOP_XXX>` 与 4.14 兼容。守护宏保留 vendor 的 `_DT_BINDINGS_CLK_MT6779_H`（避免冲突）。

## 8. 给 DT 工程师的交接

`#clock-cells = <1>`，onecell provider；引用格式 `clocks = <&topckgen CLK_TOP_XXX>;`。

| DT 节点 | compatible（两种写法都注册） | 基址 | 状态 |
|---|---|---|---|
| `topckgen` | `mediatek,mt6785-topckgen` / `mediatek,topckgen` | 0x10000000 | **已有** `mt6785.dtsi:275` |
| `infracfg_ao` | `mediatek,mt6785-infracfg_ao` / `mediatek,infracfg_ao` | 0x10001000 | **已有** `:281` |
| `apmixed` | `mediatek,mt6785-apmixed` / `mediatek,apmixed` | 0x1000c000 | **已有** `:287` |
| `audio` / `imgsys` | `mediatek,mt6785-audio` / `mediatek,mt6785-imgsys` | 0x11210000 / 0x15020000 | 缺 |
| `mfgcfg` / `mmsys_config` | `mediatek,mt6785-mfgcfg` / `mediatek,mt6785-mmsys_config` | 0x13fbf000 / 0x14000000 | 缺 |
| `vdec_gcon` / `venc_gcon` | `mediatek,mt6785-vdec_gcon` / `mediatek,mt6785-venc_gcon` | 0x16000000 / 0x17000000 | 缺 |
| `camsys` | `mediatek,mt6785-camsys` / `mediatek,camsys` | 0x1a000000 | 缺 |
| `apu_conn`/`apu_vcore`/`apu0`/`apu1` | `mediatek,mt6785-apu_conn` 等同名四种 | 0x19000000/0x19020000/0x19180000/0x19280000 | 缺 |
| `sleep`（非 clk provider） | `mediatek,mt6785-sleep` / `mediatek,sleep` | 0x10006000 | 缺（仅供 `cam_if_on()`） |

要点：① 双写法注册在 `clk-mt6785.c:3424-3464`（14 条 `CLK_OF_DECLARE_DRIVER` 别名），同一节点**只能给
一种**，否则 init 跑两次；② 现有三个节点用 `mediatek,mt6785-*` 写法，驱动已适配，**DT 不用改**；
③ `#include <dt-bindings/clock/mt6785-clk.h>` 已可用；④ `sleep` 缺失不会让 clk 驱动失败，只让 §6 的
7 个 CAM 门控退化 no-op；⑤ UART/MMC 依赖 `infracfg_ao` 的 gate（如 `CLK_INFRA_AO_UART0_CG`），
基础三个 provider 就位即可。

## 9. 剩余风险 / UNVERIFIED

1. **UNVERIFIED — SPM 偏移**：`0x0160/0x0164`、bit25 取自 4.14 pg.c，5.15 内无 MT6785 实现可交叉验证
   （`drivers/soc/mediatek/mtk-pm-domains.h:25-26` 的 `0x060c/0x0610` 属 MT8183 系布局，**不可**套用；
   5.15 `mtk-scpsys.c` 只支持到 `mt6797-scpsys`）。无 sleep 节点时该路径不执行，真机 CAM 用例待验。
2. **UNVERIFIED — 实际频率/父选择**：`mt_get_ckgen_freq()`/`mt_get_abist_freq()`（`:3075`/`:3117`）、
   `armpll_control()`（`:3320`）、`pll_if_on()`、`clock_force_off()`、`pll_force_off()`、
   `check_cam_clk_sts()`（`:3389`）等 vendor ABI 函数保留但**无 EXPORT_SYMBOL**（外部模块要调用需另行导出，
   未做以免无依据导出）；它们只做寄存器读写，无空实现。
3. **构建风险**：`__clk_get_name()`（`clk-provider.h:1209`）与 `hw->clk` 已确认存在；
   `mtk_clk_gate_ops_setclr*` 是 `clk-gate.c` 全局符号，需 `CONFIG_COMMON_CLK_MEDIATEK=y`（Kconfig 已 select）。
   本文件 clang 告警级 0 诊断，但**整树链接/节大小以 Lead 构建日志为准**。
4. **修过一处 -Werror 隐患**：`mt_get_ckgen_freq`/`mt_get_abist_freq` 里 4.14 遗留“set but not used”
   变量（`clk26cali_1`）已删除死变量、保留 volatile 采样读，否则 `CONFIG_WERROR=y` 直接失败。
5. 私有 inv/dummy ops 与 5.15 全局 ops 并存是 4.14 原样设计（不同栈域寄存器语义不同），非移植引入。

## 10. 复现/验证命令

WSL 内 `clang -fsyntax-only -D__KERNEL__ -include …/gen/autoconf.h -Wdeclaration-after-statement -Wall
-Werror=implicit-function-declaration drivers/clk/mediatek/clk-mt6785.c` → **0 诊断**；同类检查对
`clk-mt6779.c` 亦为 0，证明检查环境可信。整树构建走 Lead 的 `scripts/build_device.sh`。
