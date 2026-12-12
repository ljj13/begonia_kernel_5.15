# P2 首个真实 MT6785 驱动移植报告（pinctrl-mt6785 → Linux 5.15）

> 生成时间：2026-11-13 01:45（Asia/Singapore）
> 任务：m01825 的 E 项「P2 离线预研：挑一个真实 MT6785 驱动做 5.15 API 适配与独立编译验证」
> 结论一句话：**`pinctrl-mt6785.c`（817 行）只改 7 处 API 即在 5.15.216 真树上编译通过（0 error / 0 warning，产出 97,144 B aarch64 `.o`），不需要给 5.15 打任何 helper 补丁；但它无法链接进 stock GKI——6 个 MTK pinctrl helper 符号不在 GKI `Module.symvers` 中，根因是 `CONFIG_ARCH_MEDIATEK` 未开（配置级阻断，非代码级）。**

---

## 1. 为什么选 pinctrl-mt6785

| 判据 | pinctrl-mt6785 | clk-mt6785 | 说明 |
|---|---|---|---|
| 外来文件 | **3**（817 + 2,082 + 1,230 行） | 3（4,793 行） | pinctrl 的两个头是纯数据 |
| 需改 5.15 现有文件 | **0**（实测） | 2 | 候选文档预估要加 20 行 helper，实测**不需要** |
| 私有跨模块 API | **无** | 有（`cam_if_on` → pg.c） | |
| 编译期依赖 DT | **否** | 是（`dt-bindings/clock/mt6785-clk.h`） | |
| 不改功能可编译 | **是** | 否（49 条 mux 需重写） | |

选型依据与完整比较见 `docs/_parts/p2_candidates.md`（refsrc-audit，120 行，含 §6 交接要点）。

---

## 2. 改动清单（7 处，净 +31 行，全部可追溯两侧行号）

| # | 4.14 位置 | 改动 | 5.15 依据 |
|---|---|---|---|
| 1 | `pinctrl-mt6785.c:9-10` | 加 `#include <linux/module.h>` | 5.15 驱动是 tristate，需 `MODULE_*`；`pinctrl-mt6779.c:8` |
| 2 | `:772-781` | 新增 `mt6785_pinctrl_register_base_names[]`（8 项） | **功能性必需**：5.15 `pinctrl-paris.c:913` 在 `nbase_names==0` 时直接 `-EINVAL`；4.14 走 `:963` 的 `reg_bases` phandle 回退，5.15 已删除 |
| 3 | `:787` | 删 `.race_free_access = true` | 5.15 `struct mtk_pin_soc`（`pinctrl-mtk-common-v2.h:193`）已删该字段（4.14 `:205`） |
| 4 | `:788-789` | 加 `.base_names` / `.nbase_names` | 同 #2，写法照 `pinctrl-mt6765.c` 的 `mt6765_data` |
| 5 | `:790` | `mtk_pinconf_drive_set_direct_val` → `mtk_pinconf_drive_set_raw` | 5.15 改名，**函数体逐字相同**：4.14 `pinctrl-mtk-common-v2.c:1036-1044` vs 5.15 `:886-891` |
| 6 | `:791` | `mtk_pinconf_drive_get_direct_val` → `mtk_pinconf_drive_get_raw` | 同上，5.15 `:893-898` |
| 7 | `:808` | `mtk_eint_pm_ops_v2` → `mtk_paris_pinctrl_pm_ops` | 5.15 `pinctrl-paris.c:1002` 定义 / `pinctrl-paris.h:66` 声明；语义相同（`suspend_noirq`/`resume_noirq` → `mtk_eint_do_suspend/resume`） |
| 8 | `:817` | 加 `MODULE_LICENSE("GPL v2")` / `MODULE_DESCRIPTION` | `pinctrl-mt6779.c:783-784` |

**"没有删功能"的证据（逐字未改）**：13 张 `mtk_pin_field_calc` 表 + `mt6785_reg_cals`（`:756-770`）、`mt6785_eint_hw`（`:772-777`，port_mask 7 / ports 6 / ap_num 212 / db_cnt 13）、`.nfuncs = 8`、211 个 pin / 1,005 条 function 的数据头、1,230 行 pinfunc 头。

**已核实等价**：`enum pinctrl_pin_reg` 13 项两版齐全（4.14 `:60-70` / 5.15 `:59-69`，4.14 多一个 mt6785 未用的 `DRV_EH`）；`struct mtk_pin_desc` 逐字段相同（4.14 `:188-194` / 5.15 `:176-182`）；`MTK_PIN`/`MTK_FUNCTION`/`MTK_EINT_FUNCTION`/`MTK_RANGE` 宏逐字相同；`mtk_paris_pinctrl_probe` 签名相同（两版 `pinctrl-paris.h:60-61`）。

---

## 3. 编译验证（真树 + 真构建产物，不是语法检查）

用 GKI 的真实构建输出 `sources/gki/out/cache_A4/last_build/common`（含 `vmlinux`/`Module.symvers`/`include/generated`）作为生成头来源，`clang -c` 产出目标文件：

```bash
clang -c -o sources/p2_port/build/pinctrl-mt6785.o --target=aarch64-linux-gnu \
  -nostdinc -isystem $(clang -print-resource-dir)/include \
  -D__KERNEL__ -DMODULE -DKBUILD_MODNAME='"pinctrl_mt6785"' -DKBUILD_BASENAME='"pinctrl_mt6785"' \
  -DCC_IS_CLANG -march=armv8-a -mlittle-endian -mgeneral-regs-only \
  -I sources/gki/common/arch/arm64/include \
  -I sources/gki/out/cache_A4/last_build/common/arch/arm64/include/generated \
  -I sources/gki/common/include -I sources/gki/out/cache_A4/last_build/common/include \
  -I sources/gki/common/arch/arm64/include/uapi \
  -I sources/gki/out/cache_A4/last_build/common/arch/arm64/include/generated/uapi \
  -I sources/gki/common/include/uapi \
  -I sources/gki/out/cache_A4/last_build/common/include/generated/uapi \
  -I sources/p2_port/pinctrl -I sources/gki/common/drivers/pinctrl/mediatek \
  -include sources/gki/common/include/linux/compiler-version.h \
  -include sources/gki/common/include/linux/kconfig.h \
  -include sources/gki/common/include/linux/compiler_types.h \
  sources/p2_port/pinctrl/pinctrl-mt6785.c
```

| 项 | 结果 |
|---|---|
| 退出码 | **0** |
| warning | **0** |
| 产物 | `ELF 64-bit LSB relocatable, ARM aarch64`，**97,144 B** |
| 关键符号 | `mt6785_data` / `mt6785_pinctrl_driver` / `mt6785_pinctrl_probe` / `mt6785_pinctrl_init` / `mt6785_reg_cals` / `mt6785_eint_hw` / `mt6785_pinctrl_register_base_names` / `mtk_pins_mt6785` 全部存在 |
| `.modinfo` | `license=GPL v2` + `description=MediaTek MT6785 Pinctrl Driver` |
| 日志 | `logs/suzaku/p2_port_build.log`（完整命令 + stderr + 退出码） |

**边界说明**：这是**编译**（`-c` → `.o`），不是 `.ko` 链接；`modpost` / `ld.lld -r` 未执行（当时 bazel 槽位被 full-LTO 构建占用，且任务要求不起 bazel）。**不把"编译通过"说成"模块可加载"。**

**踩坑三连（已记入 PORT_NOTES）**：缺 `--target=aarch64-linux-gnu` 会报 `unsupported option '-mabi='`；`-mabi=lp64` 是 GCC 专用参数，clang 不认；缺 `-I .../drivers/pinctrl/mediatek` 会报 `pinctrl-paris.h not found`。

---

## 4. 链接边界：8 个未定义符号

| 符号 | GKI `Module.symvers` | 说明 |
|---|---|---|
| `__platform_driver_register` | **已导出** | 唯一可直接满足 |
| `__this_module` | 不在 symvers | 正常：`.o` 阶段由 modpost 生成 `.gnu.linkonce.this_module` |
| `mtk_paris_pinctrl_probe` | **未导出** | 5.15 源码 `pinctrl-paris.c:986` 有 `EXPORT_SYMBOL_GPL`，但 GKI 没编 mediatek pinctrl |
| `mtk_paris_pinctrl_pm_ops` | **未导出** | 同上 |
| `mtk_pinconf_bias_set_combo` / `_get_combo` | **未导出** | 同上（`pinctrl-mtk-common-v2.c:768/789`） |
| `mtk_pinconf_drive_set_raw` / `_get_raw` | **未导出** | 同上（`:886/893`） |

**根因（配置级，不是代码级）**：GKI `.config:334` = `# CONFIG_ARCH_MEDIATEK is not set` ⇒ `PINCTRL_MTK_PARIS`（`drivers/pinctrl/mediatek/Kconfig:36`，隐藏 tristate）、`EINT_MTK`（`:5`）、`PINCTRL_MTK_V2` **符号不可见**（不是"未开"），三个 helper 文件从未编译 ⇒ 无导出。

**实测佐证**：单独编译 5.15 的 `mtk-eint.c` 直接报 `redefinition of 'mtk_eint_do_suspend'` 等 4 个错误——`EINT_MTK` 未开时 `mtk-eint.h:85-95` 提供的是 `static inline` 桩（`logs/suzaku/p2_17_selfcontained.log`）。

**出路 A（推荐，配置级）**：GKI 构建里打开 `CONFIG_PINCTRL_MTK_PARIS=y`（连带 `select PINCTRL_MTK_V2`/`EINT_MTK`/`PINMUX`/`GENERIC_PINCONF`/`GPIOLIB`/`OF_GPIO`；这些在 GKI 已是 `=y`：`.config:2978/2980/2983/3024/3026`），helper 层即内建并导出，本驱动可作为普通 vendor module 链接。代价：**不再是纯 GKI 内核**，与 `docs/E1_GKI_CONFIG_DIFF.md` §6 的 B-1 阻断项同源。

**出路 B（自包含模块，未完成验证）**：把 `pinctrl-paris.c` + `pinctrl-mtk-common-v2.c` + `mtk-eint.c` 编进同一 vendor module。已实测障碍：`mtk-eint.c` 需 `CONFIG_EINT_MTK=y` 才能编译（Kconfig 级）；`pinctrl-mtk-common-v2.c` 单独编译有 `-Wpointer-sign` 类告警（`u32 *` 传 `int *`，5.15 上游既有风格，非移植引入）。

---

## 5. 运行期前提：DT 绑定必须改写

5.15 的 paris 用 `devm_platform_ioremap_resource_byname()` 按 `reg-names` 取基址（`pinctrl-paris.c:924-926`）；4.14 begonia 的 DT 用的是 `reg_bases` phandle 列表（`/home/Fog/susfs/ksrc/arch/arm64/boot/dts/mediatek/mt6785.dts:540-556`）。移植时 DT 必须改成 `reg` + `reg-names`（见 `sources/p2_port/patches/0002-dts-mt6785-pinctrl-reg-names.patch`）。

**这是绑定形式变化，不是功能删减**：8 个基址一一对应，`reg-names` 顺序即 `i_base` 索引 0..7（`gpio` / `iocfg_rm` / `iocfg_br` / `iocfg_bl` / `iocfg_lb` / `iocfg_rt` / `iocfg_lt` / `iocfg_tl`）。

---

## 6. 对 P2 的三条结论

1. **代码级移植成本极低**：pinctrl 这类"纯数据 + 薄 probe"驱动，5.15 适配只需 7 处、净 +31 行；`pinctrl-mtk-common-v2.c` 的 helper 改名（`_direct_val`→`_raw`）是唯一"看起来要打补丁、实际不用"的坑。
2. **真正的成本在配置层**：同一个驱动，编译 0 成本、链接被 `ARCH_MEDIATEK` 一刀切断。P2 的可行性判断应以"GKI 是否愿意为非 GKI SoC 打开 `ARCH_MEDIATEK` 及其 select 链"为分水岭，而不是以驱动代码量为准。
3. **DT 绑定是隐藏工作量**：4.14 的 `reg_bases` phandle 风格在 5.15 已不支持，每个多基址外设（pinctrl、m4u、dispsys）都要重写绑定；这部分工作量在矩阵里被低估。

---

## 7. 与 P2 启动阶段的关系（来自 `docs/_parts/p2_boot_baseline.md`）

- pinctrl 属于 **S3（clk/pinctrl/PMIC）** 阶段，但它是 PMIC 中断的前置：PMIC 中断挂在 pio 上 ⇒ **pio 起不来则 PMIC/按键/触摸全挂**，S3 前必须解开这个循环依赖。
- 5.15 的 pio 结构不兼容：4.14 是 `reg_bases` 8 个 syscon + 4-cell 中断，5.15 是 9 段 `reg` + `reg-names` + 2-cell 中断；begonia 的 `iocfg_bl` 与 mt6779 的 `iocfg_lm` 名字不同，需按 5.15 `reg-names` 顺序映射。
- 5.15 有完整 mt6779 启动基线（`mt6779.dtsi` 288 行 / 24 节点），但**全树 `mt6785` 出现 0 次**；begonia `mt6785.dts` 的 577 个 compatible 只有 21 个能命中。

---

## 8. 交付物与证据索引

| 路径 | 内容 |
|---|---|
| `sources/p2_port/pinctrl/pinctrl-mt6785.c` | 适配版驱动（848 行，含 port 说明头） |
| `sources/p2_port/pinctrl/pinctrl-mtk-mt6785.h` | 逐字未改（2,082 行） |
| `sources/p2_port/pinctrl/mt6785-pinfunc.h` | 逐字未改（1,230 行） |
| `sources/p2_port/patches/0001-*.patch` | Kconfig + Makefile 接入（未应用） |
| `sources/p2_port/patches/0002-*.patch` | DT `reg_bases` → `reg`/`reg-names`（未应用） |
| `sources/p2_port/PORT_NOTES.md` | 完整变更台账与复现步骤 |
| `sources/p2_port/build/pinctrl-mt6785.o` | 编译产物（97,144 B） |
| `logs/suzaku/p2_port_build.log` | 完整命令 + stderr + 退出码 |
| `logs/suzaku/p2_11_api_survey.txt` … `p2_19_ksym_scope.txt` | 9 份取证日志（API 差异、生成头、符号导出、ksym 裁剪） |
| `docs/_parts/p2_candidates.md` | 候选选型比较（120 行） |
| `docs/_parts/p2_boot_baseline.md` | 启动阶段与 DT 基线（161 行） |

---

## 9. 合规声明

- 全程**未刷机、未改手机分区、未动现役 Suzaku 内核**。
- `sources/gki/common` 的 `git status --porcelain` = 0、HEAD 未变（`afaaa030ccf4c…`）。
- `/home/Fog/susfs/ksrc` HEAD 仍 `0d2ec0ae…`、47 项脏（31 改 + 16 未跟踪；`KernelSU/` 被 `.git/info/exclude:7` 排除故不计入；无任何受跟踪文件在近 24h 内被改动）。
- 全程无联网、无 bazel、无设备操作。
