# P2.2 pinctrl-mt6785 全链路集成（task-17）

> 状态：**INTEGRATED / LOCAL_BUILT** —— 驱动已进树、Kbuild 必然编译它、6 个外部符号本地闭合到 0；整树结论以 Lead 的 `logs/device_build_*.log` 为准。
> 执行：pinctrl-port ｜ 目标树 `sources/gki/common`（5.15.216，`afaaa030c`）｜ 参考树 `sources/ref/xiaomi-begonia-dev_aosp-13`（4.14.336，`119b3f501476`，只读）

## 1. 一句话结论

pinctrl-mt6785 已是树内一等公民：`Kconfig` 新增 `PINCTRL_MT6785` 并在 `Makefile` 里挂上 `pinctrl-mt6785.o`，`CONFIG_ARCH_MEDIATEK=y` 下 Kconfig 求解自动得到 `CONFIG_PINCTRL_MT6785=y`（无需改 defconfig）；`clang -fsyntax-only -Wall -Wextra` 0 error 0 warning；把 4 个 MTK pinctrl 目标文件一起 `ld.lld -r`，`mtk_*` 未定义符号 **6 → 0**。唯一未闭环项是**运行时**（未刷机）与 Lead 的整树日志。

## 2. 改动清单（5 个文件，全部在写作用域内）

| 文件 | 动作 | 要点 |
|---|---|---|
| `drivers/pinctrl/mediatek/pinctrl-mt6785.c` | 新增（848 行） | sha256 `b662ff8b…`，与 `sources/p2_port/pinctrl/pinctrl-mt6785.c` 逐字节相同 |
| `drivers/pinctrl/mediatek/pinctrl-mtk-mt6785.h` | 新增（2082 行） | sha256 `20117f6c…`，与 4.14 参考树**逐字节相同**（纯数据） |
| `include/dt-bindings/pinctrl/mt6785-pinfunc.h` | 新增（1230 行） | sha256 `16024109…`，与 4.14 参考树**逐字节相同** |
| `drivers/pinctrl/mediatek/Kconfig` | 改 +12 行（`:109-119`） | 新增 `config PINCTRL_MT6785` |
| `drivers/pinctrl/mediatek/Makefile` | 改 +1 行（`:16`） | `obj-$(CONFIG_PINCTRL_MT6785) += pinctrl-mt6785.o` |

未改 `pinctrl-paris.c` / `pinctrl-mtk-common-v2.c` / `mtk-eint.c` 一行：本轮证据显示不需要（见 §5）。

## 3. Kconfig 理由：为什么必须是 SoC 侧 `select`

`PINCTRL_MTK_PARIS` 在 `Kconfig:36-44` 是**无 prompt 的 tristate**（`tristate` 后面没有字符串），Kconfig 语言里这种符号用户不可见、`olddefconfig` 永远不会自己打开它，只能由别的符号 `select`。所以只能照 `PINCTRL_MT6779`（`Kconfig:97-107`）的写法加一层 SoC 符号：

```
config PINCTRL_MT6785
        tristate "Mediatek MT6785 pin control"
        depends on OF
        depends on ARM64 || COMPILE_TEST
        default ARM64 && ARCH_MEDIATEK     # 与 MT6779 一致；begonia 是 ARM64+ARCH_MEDIATEK → 自动 =y
        select PINCTRL_MTK_PARIS           # 连带 select EINT_MTK / PINCTRL_MTK_V2（Kconfig:42,44）
```

`select PINCTRL_MTK_PARIS` 一条就把整条 helper 链拉起来：`Kconfig:42 select EINT_MTK`（→ `Makefile:3 mtk-eint.o`）、`Kconfig:44 select PINCTRL_MTK_V2`（→ `Makefile:5 pinctrl-mtk-common-v2.o`）、`Kconfig:37-44` 本身（→ `Makefile:7 pinctrl-paris.o`）。

## 4. 配置链证据

- Lead 的真实 Kleaf 产物 `sources/gki/out/cache/d7a1d5ea/common/.config`：`:334 CONFIG_ARCH_MEDIATEK=y`、`:3037 CONFIG_EINT_MTK=y`、`:3039 CONFIG_PINCTRL_MTK_V2=y`、`:3041 CONFIG_PINCTRL_MTK_PARIS=y`。
- 隔离求解（1615 个 `Kconfig*` 拷到 `/tmp/kcopy`，用预编译 `conf`，`--olddefconfig`，**不动项目树**）：`conf exit=0`，结果 `.config:3020 CONFIG_PINCTRL_MT6785=y`。即 defconfig 一行不用加。

## 5. 6 个未定义符号：逐个提供者 + 行号

| 符号 | 提供者（定义行 / 导出） | 对应 Makefile 开关 |
|---|---|---|
| `mtk_paris_pinctrl_probe` | `pinctrl-paris.c:898` / `EXPORT_SYMBOL_GPL` `:986` | `CONFIG_PINCTRL_MTK_PARIS` → `Makefile:7` |
| `mtk_paris_pinctrl_pm_ops` | `pinctrl-paris.c:1002` / **无 EXPORT** | 同上 |
| `mtk_pinconf_bias_set_combo` | `pinctrl-mtk-common-v2.c:749` / `:768` | `CONFIG_PINCTRL_MTK_V2` → `Makefile:5` |
| `mtk_pinconf_bias_get_combo` | `pinctrl-mtk-common-v2.c:770` / `:789` | 同上 |
| `mtk_pinconf_drive_set_raw` | `pinctrl-mtk-common-v2.c:886` / `:891` | 同上 |
| `mtk_pinconf_drive_get_raw` | `pinctrl-mtk-common-v2.c:893` / `:898` | 同上 |

本地闭合证据：`pinctrl-mt6785.o` 的 `nm -u` 有 6 个 `mtk_*`；与 `pinctrl-paris.o`+`pinctrl-mtk-common-v2.o`+`mtk-eint.o` 做 `ld.lld -r` 后 exit=0，`mtk_*` 未定义 **0**，仅剩 41 个正常内核核心符号（`gpiochip_*`、`devm_*`、`irq_*` 等）。6 个符号里只有 `mtk_paris_pinctrl_pm_ops` 没有 `EXPORT_SYMBOL_GPL`，=y 链接不需要；万一将来改 =m，用未应用的 `sources/p2_port/patches/0003-PINCTRL-paris-export-mtk_paris_pinctrl_pm_ops.patch`。

## 6. pin / function / 表 计数证据（与 4.14 一致，因为头文件 byte-identical）

| 项 | 值 | 证据 |
|---|---|---|
| pin 数 | **211**（id 0..210，无空洞） | 解析 `pinctrl-mtk-mt6785.h` 的 `MTK_PIN(\d+,`；`.npins = ARRAY_SIZE()` `pinctrl-mt6785.c:809` |
| 每 pin 的 EINT 项 | **211**（`MTK_EINT_FUNCTION` 计数） | `pinctrl-mtk-mt6785.h` |
| mux 功能项总数 | **1005**（`MTK_FUNCTION(` 计数） | `pinctrl-mtk-mt6785.h` |
| function 表 | **8**（`.nfuncs = 8`） | `pinctrl-mt6785.c:811` |
| EINT 硬件参数 | ap_num=**212** / ports=**6** / port_mask=**7** / db_cnt=**13** | `pinctrl-mt6785.c:794-799` |
| 寄存器字段表 | **12** 张（共 882 条 pin-entry）；`mt6785_reg_cals[]` 13 个索引，DIR/SR 共用 `mt6785_pin_dir_range` | `pinctrl-mt6785.c:778-792` |

## 7. 8 段寄存器基址对照（顺序 = `i_base` 索引）

驱动 `mt6785_pinctrl_register_base_names[]`（`pinctrl-mt6785.c:801-804`）与 4.14 DT `mt6785.dts:495-549` 逐项对齐：

| # | reg-name（= i_base） | 地址 | 4.14 DTS |
|---|---|---|---|
| 0 | `gpio` | 0x10005000 | `:535-538` |
| 1 | `iocfg_rm` | 0x11c20000 | `:495` |
| 2 | `iocfg_br` | 0x11d10000 | `:500` |
| 3 | `iocfg_bl` | 0x11e20000 | `:505` |
| 4 | `iocfg_lb` | 0x11e70000 | `:510` |
| 5 | `iocfg_rt` | 0x11ea0000 | `:515` |
| 6 | `iocfg_lt` | 0x11f20000 | `:520` |
| 7 | `iocfg_tl` | 0x11f30000 | `:525` |
| 8 | `eint`（**不在 base_names 里**） | 0x1000b000 | `apirq@1000b000` `:601-605` |

`i_base` 语义见 `pinctrl-mtk-common-v2.h:123`，字段表第三参数即该索引（`pinctrl-mt6785.c:768-776` 一带）。4.14 侧对应的是 `reg_bases = <&gpio>,<&iocfg_rm>,…,<&iocfg_tl>`（`mt6785.dts:542-549`）按 phandle 顺序，外加 `reg_base_eint = <&eint>`（`:550`）——5.15 把前者变成 `reg`+`reg-names` 顺序，把后者变成第 9 段名为 `"eint"` 的 `reg`，语义等价。EINT 硬件参数 4.14 `pinctrl-mt6785.c:772-777` 与 5.15 `:794-799` 完全一致（port_mask=7/ports=6/ap_num=212/db_cnt=13）。

## 8. DT 绑定交接（给 dt-port）

1. **必须 `reg` + `reg-names`，共 9 段**：前 8 段逐字等于上面的 base_names（顺序不可换），第 9 段必须是 `"eint"`。理由：`pinctrl-paris.c:913-917` 在 `nbase_names==0` 直接 `-EINVAL`，4.14 的 `reg_bases` phandle 回退路径在 5.15 已不存在；`mtk_build_eint()` 用 `devm_platform_ioremap_resource_byname(pdev, "eint")`（`pinctrl-mtk-common-v2.c:382`）。
2. **EINT 还需要**：`interrupt-controller;`（缺则 `pinctrl-mtk-common-v2.c:375-376` 返回 `-ENODEV`）、`interrupts`（`irq_of_parse_and_map(np,0)`，`:388`）、`#interrupt-cells = <2>`。
3. **不要**把 `"eint"` 加进 base_names：上游同构写法就是「base_names 少一段 + DTS 多一段 eint」——`mt6779.dtsi:162-177`（9 段）对 `pinctrl-mt6779.c:730-733`（8 个名字）。
4. 缺 `"eint"` 段不是 probe 失败而是**静默降级**：`pinctrl-paris.c:970-973` 只 `dev_warn("Failed to add EINT, but pinctrl still can work")`，GPIO 正常、EINT/唤醒全废。
5. 可选规范项：`gpio-ranges` 当前 210，而 `.npins=211` 且 pin210 确有 `PINMUX_GPIO210__FUNC_GPIO210`。GPIO210 不在 pin_range 时 `pinctrl_gpio_request()` 走 `pinctrl_ready_for_gpio_range()` 返回 0 但不发 pinmux 请求（`drivers/pinctrl/core.c:785-800`）。4.14 生产 DTS 也是 210，非回归；要用 GPIO210 时改成 211。
6. `#interrupt-cells`：4.14 写的是 `<4>`（`mt6785.dts:556`），5.15 paris EINT 走 `irq_domain_add_linear(..., &irq_domain_simple_ops, ...)` 只认 **2**；树内 DTS 已是 `<2>`，正确，不要沿用 4.14 的 4。

## 9. 验证记录（可复现）

- 编译：`clang 18.1.3 --target=aarch64-linux-gnu -fsyntax-only -Wall -Wextra`，`-include <Lead .config>/generated/autoconf.h` → exit 0，diagnostics 0；`-c` 产出 98,000 B `.o`。
- 链接闭合：`ld.lld -r pinctrl_mt6785.o pinctrl_paris.o pinctrl_mtk_common_v2.o mtk_eint.o` → exit 0，`mtk_*` undefined 0。
- 日志在本机 `logs/p2_pinctrl/`（`mt6785_syntax.log`、`pinctrl_bundle.o`、`*.cc.log`）。
- 整树：Lead 最近一次 `logs/device_build_20261212_034156.log` 的失败点是 `No rule to make target 'arch/arm64/boot/dts/mediatek/mt6785.dtb'`（DT 侧），**未触及 pinctrl**；pinctrl 编译结论等下一次整树日志。

## 10. 剩余风险

1. **运行时未验证**（不刷机）：pinmux/EINT 的真实行为只能靠设备侧验证；静态证据只能保证编译、链接、寄存器布局自洽。
2. **`=m` 场景**：6 符号中 `mtk_paris_pinctrl_pm_ops` 无导出，改 =m 会链接失败；补丁已备好但未应用（=y 不需要）。
3. **EINT 静默降级**：见 §8.4，DTS 若漏 `"eint"` 或 `interrupt-controller` 不会报错，只少功能。
4. **gpio-ranges 210/211**：见 §8.5，低风险但与 5.15 的 `npins` 不一致。
5. **`drive_set/get` 语义**：移植件用 5.15 的 `_raw` 版本（`pinctrl-mtk-common-v2.c:886/893`），已逐行核对函数体与 4.14 `_direct_val` 版本一致，非降级替换。
