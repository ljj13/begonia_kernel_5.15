# E2 — Vendor 外部模块准备（android14-5.15 GKI，begonia / MT6785）

> 本文件回答一个问题：**在"标准 GKI 5.15 core + 外部 vendor 模块"模型下，一个驱动要满足什么条件才能离开内核树、被单独编译并加载。**
> 配套交付：`tools/example_module/`（可编译的最小示例，含 `gki_probe.c` / `BUILD.bazel` / `Makefile` / `README.md`）与 `scripts/verify_kmi.sh`（构建后 KMI 自检）。
>
> 证据基线（全部来自项目内真树，非推测）：
> - 内核树：`sources/gki/common`，HEAD `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`（tag `android14-5.15-2026-10_r1` 的 peeled commit），`Makefile` 5.15.216。
> - 构建系统：`sources/gki/build/kernel/`（kleaf）。
> - KMI 引用集：`configs/kmi/abi_gki_aarch64.stg.txt`（6,535,455 B，顶层 `elf_symbol` **7,032** 条）。
> - 标注纪律：**CONFIRMED**（可复现命令/行号）/ **LIKELY**（强证据但未端到端验证）/ **SPECULATION** / **NOT_FOUND**。

---

## 0. TL;DR — 五句话

1. **示例模块已就绪但未编译**：`tools/example_module/` 用的是 DDK（`ddk_module`），只依赖 8 个已确认在 KMI 内的符号；编译需要 `//common:kernel_aarch64` 这个 `kernel_build` 目标可用，也就是**必须等 Lead 的第一次 `//common:kernel_aarch64_dist` 构建落地**（`sources/gki/common/Module.symvers` 生成）。当前状态：`NO_Module.symvers_yet`（CONFIRMED）。
2. **Kleaf 里有两套外部模块规则**：推荐 **`ddk_module`**（自动生成 makefile、`deps` 自动传递 `Module.symvers`、头文件可见性显式），legacy **`kernel_module`** 需要你自己写 `Makefile` 并在里面设 `KBUILD_EXTRA_SYMBOLS`（两者关系与行号见 §3、§4）。
3. **能否外置的判据是四条硬门**：符号全在 KMI（否则 `Unknown symbol … err -2`）、无私有跨模块 API（否则要么合并成一个 ko、要么在 vendor 树里补 `EXPORT_SYMBOL_GPL`）、**不参与根文件系统挂载与早期启动**（模块只能在内核起来、`/vendor` 挂载之后由 init 加载）、DT 绑定不要求 builtin（GKI Image 里没有 MT6785 的 DTB，必须靠 dtbo）。
4. **对 begonia 而言，"模块化"是第二阶段的事**：5.15 上游 **完全没有 mt6785 代码**（`grep -ril mt6785 arch/arm64/boot/dts drivers/…` = 0 文件，CONFIRMED），所以 E2 的真实工作量是**移植 MTK 驱动**；把移植后的驱动做成 ko 还是内建，是移植完成之后的第二个决定。
5. **⚠️ 示例模块编译成功 ≠ MT6785 适配成功。** 见 §1.2 的三条理由——这条必须写进任何对外汇报。

---

## 1. 目标、边界与"不能声称什么"

### 1.1 本阶段目标
- 建立一个**可重复的外部模块编译通道**（Bazel/DDK 或 legacy kbuild），并配一个**与设备无关**的验证模块（`gki_probe.ko`），用来证明"这条通道能产出可加载的 .ko"。
- 给出一份**判定清单**，让每个 MT6785 驱动在被问"能不能做成 vendor module"时，有客观的四门检查可跑，而不是靠感觉。

### 1.2 示例模块编译成功 ≠ 适配成功（必须保留的边界声明）

| # | 原因 | 证据 |
|---|---|---|
| 1 | `gki_probe` 只用到 8 个 KMI 内符号（`proc_create`/`proc_remove`/`single_open`/`single_release`/`seq_read`/`seq_printf`/`ktime_get`/`init_uts_ns`/`jiffies_64`/`get_random_u32`），**一个私有 API 都不用** | 符号存在性核对，见 §7 表；`.stg` 中均可检索到 |
| 2 | MT6785 的驱动恰恰长在 KMI 的薄弱处：`clk_hw_register_clkdev`、`handle_domain_irq`、`irq_domain_add_linear`、`sdhci_pltfrm_init` **不在 KMI**；`mtk_*`（clk/pinctrl/pmic/iommu/drm/chg）在 KMI 里 **0 条** | `docs/GKI_KMI_FEASIBILITY.md` §2.2、§5.2；本轮复核：mtkott/mtktv 两份厂商 list 中 `mtk|mediatek|cmdq|m4u|pwrap|scpsys` 命中 **全 0** |
| 3 | 示例模块不涉及早启动、不涉及 root 挂载、不需要 DT（`proc_create` 用 NULL parent）；真实驱动全都要 | §6 G3 / G4 |

**一句话**：`gki_probe.ko` 能加载，只证明"通道通"，不证明"MT6785 能上 GKI"。

### 1.3 不在本阶段范围
- 不做任何 git 网络操作（Lead 已因 googlesource 429 下令冻结）。
- 不写 `sources/gki/`（Lead 的同步/构建工作区），示例模块的"入库"动作留给 Lead 决定（§5.3）。
- 不刷机、不 adb 写、不碰他人文档。

---

## 2. 标准 GKI 外部模块需要什么（输入清单）

一个问题：**"从零编译一个 .ko，我要从 GKI 那边拿哪些东西？"**

| # | 输入 | 从哪来 | 缺了会怎样 | 标注 |
|---|---|---|---|---|
| 1 | **`kernel_build` 目标** | `//common:kernel_aarch64`（GKI，arm64） | Bazel 直接报 target 不存在，无法 `load` | CONFIRMED（`sources/gki/common/BUILD.bazel:122-133`，`kernel_aarch64` 由 `define_common_kernels` 生成） |
| 2 | **`Module.symvers`（构建期符号表）** | 构建产物的 `internal_outs`；dist 里也带一份 | modpost 报 `WARNING: Symbol version dump "…/Module.symvers" is missing`，随后全是 `undefined!` | CONFIRMED（`build/kernel/kleaf/impl/kernel_build.bzl:81-82` 把 `Module.symvers` 与 `include/config/kernel.release` 列为 internal outs；`kleaf/docs/errors.md:62-95`） |
| 3 | **内核头文件** | DDK：`deps = ["//common:all_headers_aarch64"]` 或自己 `ddk_headers`；legacy：`kernel-headers.tar.gz` / `KERNEL_SRC` | 头文件找不到，编译直接失败 | CONFIRMED（`sources/gki/common/BUILD.bazel:636,641` `all_headers_aarch64`；`common-modules/virtual-device/BUILD.bazel:154-162` 就是这么用的） |
| 4 | **内核 `.config`（GKI 的）** | DDK：由 `kernel_build` 自动带入并合成 Kconfig；legacy：需 `modules_prepare` 过的构建目录 | 预处理分支走错，编出不该编的代码 | CONFIRMED（`kleaf/docs/ddk/config.md`：模块 Kconfig = kernel_build Kconfig + deps Kconfig + 本模块 Kconfig；defconfig 优先级 本模块 > deps > kernel_build） |
| 5 | **工具链** | Kleaf 自带（hermetic clang，`prebuilts/clang/host/linux-x86/clang-r487747c`，已随 repo sync 落地） | 用宿主 gcc 编出的 ko 与 GKI 的 LTO/clang 产物**不可混用** | CONFIRMED（工作区实测有该 prebuilt；`gki_defconfig:104 CONFIG_LTO_CLANG_FULL=y`） |
| 6 | **运行时版本信息** | 内核自身的 `vermagic` + `__versions`（CRC） | `disagrees about version of symbol module_layout`（CRC 不匹配）或 `version magic … should be …` | CONFIRMED（`include/linux/vermagic.h:42-47`；`kernel/module.c:1225,1246,1299-1313,1317,3333-3346`） |
| 7 | **签名状态** | GKI core 是签名的；vendor 模块**不签** | 不签不是问题（GKI 没开 `MODULE_SIG_FORCE`），但**只能用 KMI 或其它未签名模块导出的符号** | CONFIRMED（`gki_defconfig:110-111` `CONFIG_MODULE_SIG=y` + `CONFIG_MODULE_SIG_PROTECT=y`；`kernel/module.c:274-283` 在该组合下 `sig_enforce` 恒为 false；`:1451-1453` 未签名模块不能使用已签名模块导出的符号） |
| 8 | **产物放置位置** | `/vendor/lib/modules`（SoC 模块）/ `/odm/lib/modules`（ODM） | 放错分区 = 不加载（或违反分区策略） | CONFIRMED（source.android.com `loadable-kernel-modules` §模块放置） — 但对 begonia 有额外硬约束，见 §8 |

> **注（与 §6 G6 呼应）**：`Module.symvers` 只解决"编译期能不能链接"，**运行时还有 CRC 复核**。换 core（哪怕只改一个 EXPORT_SYMBOL 函数体）就得重编模块，这不是洁癖，是 `CONFIG_MODVERSIONS=y` 的强制行为。

---

## 3. Kleaf 规则谱系（谁产生什么、谁依赖谁）

```
kernel_build("kernel_aarch64")            ← GKI core（vmlinux + 内建 ko + Module.symvers + kernel.release）
   │  providers: KernelBuildExtModuleInfo（模块可消费）；ModuleSymversInfo（符号表）
   ├──> kernel_module("foo", kernel_build=…, deps=[…], outs=["foo.ko"])      ← legacy：你自己写 Makefile
   └──> ddk_module("foo", kernel_build=…, deps=[…], out="foo.ko")           ← DDK：自动生成 Makefile（推荐）
              │
              └──> kernel_module_group(srcs=[":foo", ":bar"])                ← 打包成一组（供 install / dist）
                          │
                          └──> kernel_modules_install(kernel_modules=[…])    ← 生成 install 动作（--destdir）
```

**真实行号（全部 CONFIRMED）**：

| 规则 | 定义位置 | 要点 |
|---|---|---|
| `kernel_build` | `build/kernel/kleaf/impl/kernel_build.bzl` | `:81-82` internal outs = `Module.symvers` + `include/config/kernel.release`；`:142-144` `keep_module_symvers` 保留副本；`:1172-1188` 拷贝 `${{OUT_DIR}}/Module.symvers` |
| `kernel_module` | `build/kernel/kleaf/impl/kernel_module.bzl:55` | 签名 `def kernel_module(name, kernel_build, outs=None, srcs=None, deps=None, makefile=None, generate_btf=None, **kwargs)`；`deps` 语义原文：「Before building this target, `Modules.symvers` from the targets in `deps` are restored」；`srcs` 默认 `glob(**/*.c, **/*.h, **/Kbuild, **/Makefile)`；`outs` 默认 `["{name}.ko"]`；底层 rule 在 `:695`，`kernel_build` attr `:271`（mandatory，`providers=[KernelBuildExtModuleInfo]`），`deps` `:275`，`outs` `:278` |
| `ddk_module` | `build/kernel/kleaf/impl/ddk/ddk_module.bzl:24` | `def ddk_module(name, kernel_build, srcs=None, deps=None, hdrs=None, includes=None, conditional_srcs=None, linux_includes=None, out=None, local_defines=None, copts=None, kconfig=None, defconfig=None, generate_btf=None, **kwargs)`；`:378` 内部转调 `kernel_module`；`:386` `internal_ddk_makefiles_dir = ":{name}_makefiles"`（**DDK 自动生成 makefile，不读你手写的 Makefile**） |
| `kernel_module_group` | `build/kernel/kleaf/impl/kernel_module_group.bzl:137` | `srcs` mandatory；产出 `KernelModuleInfo`/`ModuleSymversInfo`/`DdkHeadersInfo` |
| `kernel_modules_install` | `build/kernel/kleaf/impl/kernel_modules_install.bzl:218` | 消费 `kernel_modules` 列表，生成安装动作（`--destdir`） |
| 统一入口 | `build/kernel/kleaf/kernel.bzl:32`（ddk_module）、`:45`（kernel_module_group）、`:46`（kernel_modules_install） | 所以 BUILD.bazel 里统一 `load("//build/kernel/kleaf:kernel.bzl", …)` |

**旁证（官方自己怎么用）**：`common-modules/virtual-device/BUILD.bazel`
- `:232-262` 四个 `ddk_module`：`ddk_module(name="x86_64/goldfish_drivers/goldfish_address_space", srcs=[":goldfish_address_space_sources"], out="goldfish_drivers/goldfish_address_space.ko", kernel_build=":virtual_device_x86_64", deps=[":common_headers_x86_64"])`
- `:264-269` `kernel_module_group(name="virtual_device_x86_64_external_modules", srcs=[…])`
- `:154-162` `ddk_headers(name="common_headers_aarch64", hdrs=[":common_headers", "//common:all_headers_aarch64"])`
- `:430-466` aarch64 版同理

---

## 4. `ddk_module` vs `kernel_module`（选型表）

| 维度 | `ddk_module`（DDK） | `kernel_module`（legacy） |
|---|---|---|
| Makefile | **自动生成**，不读手写 Makefile（`ddk_module.bzl:386`） | 必须提供 `Makefile`/`Kbuild`，默认取 package 内 `Makefile`（`kernel_module.bzl:55` docstring） |
| 符号依赖 | `deps=[…]` 自动恢复对方 `Module.symvers` | 需自己在 Makefile 里 `KBUILD_EXTRA_SYMBOLS += …/Module.symvers`（`kleaf/docs/errors.md:62-95`） |
| 头文件可见性 | 显式：`hdrs`（对外）/`includes`/`linux_includes`；未声明的头**不可见** | 靠 kbuild 的 include 路径，宽松但易"碰巧能编" |
| Kconfig | 支持 `kconfig`/`defconfig`，与 kernel_build 合成（`ddk/docs/config.md`） | 走 kernel 的 Kconfig，模块内条件编译靠 `-D`/`local_defines` |
| 子模块拆分 | `ddk_submodule` **不推荐**（`ddk/docs/rules.md:240-248`：必须被 ddk_module 引用、单建无效、增量构建变慢） | 无此概念 |
| 输出名 | `out=`（单文件，必填语义） | `outs=`（列表，默认 `["{name}.ko"]`） |
| 迁移成本（MTK 驱动） | 中：要把"哪些头是私有"列清楚；跨文件依赖改成 `deps` | 低：vendor 树本来就带 `Makefile`/`Kbuild`，可近乎原样搬 |
| 建议 | **首选**（官方主推、符号依赖可控、错误信息更有指导性） | 只在"vendor 驱动自带复杂 Makefile、短期迁不动"时用 |

**决策建议（LIKELY）**：MT6785 的驱动是 4.14 vendor 树搬来的，自带 `obj-y` 风格的 `Makefile`。短期用 `kernel_module` 快速验证"能不能编、缺哪些符号"，中期把稳定下来的子系统改 `ddk_module` 收口。两者可并存于同一工程。

---

## 5. 可直接照抄的 Bazel 骨架

### 5.1 DDK 主路径（`tools/example_module/BUILD.bazel` 就是这一份）

```python
load("//build/kernel/kleaf:kernel.bzl",
     "ddk_module", "kernel_module_group", "kernel_modules_install")

ddk_module(
    name = "gki_probe",
    kernel_build = "//common:kernel_aarch64",   # GKI core（ARM64）
    srcs = ["gki_probe.c"],
    out = "gki_probe.ko",
    # deps = ["//common:all_headers_aarch64"],  # 需要更多内核头时打开
    # hdrs = ["include/my_mod.h"],              # 对外头（其他模块可用 ddk_headers 消费）
    # includes = ["include"],
    # local_defines = ["MY_FEATURE=1"],
)

kernel_module_group(name = "gki_probe_group", srcs = [":gki_probe"])

kernel_modules_install(
    name = "gki_probe_install",
    kernel_modules = [":gki_probe_group"],
)
```

### 5.2 legacy 备用路径（同一 package 内的注释形态）

```python
# load("//build/kernel/kleaf:kernel.bzl", "kernel_module")
# kernel_module(
#     name = "gki_probe_legacy",
#     kernel_build = "//common:kernel_aarch64",
#     srcs = glob(["*.c", "*.h", "Makefile"]),
#     outs = ["gki_probe_legacy.ko"],   # 实际输出名由你的 Makefile 决定，务必对齐
# )
```
配套 `Makefile`：
```make
obj-m += gki_probe.o
# legacy 路径下，若依赖别的模块的符号，需要（Kleaf 会自动注入，手写时供参考）：
# KBUILD_EXTRA_SYMBOLS += $(abspath $(OUT_DIR)/../foo/Module.symvers)
```

### 5.3 位置纪律（**重要**）

Kleaf 只构建**工作区内的 package**。`tools/example_module/` 在项目仓库里、但不在 `sources/gki/`（Kleaf 工作区根）内，因此首次编译需要先"入库"：

```bash
# 需与 Lead 协调：只新增目录，不改动任何已有文件/目标
cp -r /home/Fog/projects/begonia-gki-5.15/tools/example_module \
      /home/Fog/projects/begonia-gki-5.15/sources/gki/example_modules
cd /home/Fog/projects/begonia-gki-5.15/sources/gki
tools/bazel build //example_modules:gki_probe          # 只编模块
tools/bazel run  //example_modules:gki_probe_install -- --destdir=/tmp/gki_mods
```
> `sources/gki/` 是 Lead 的同步/构建工作区，**本轮我不写它**；上面的 `cp` 与两条 bazel 命令列为"待 Lead 执行或授权后执行"的动作。

### 5.4 Bazel 常用开关
- 沙箱惹麻烦时：`--config=local`（`build/kernel/kleaf/docs/sandbox.md:5-10`）。
- 只编内核（不出 dist）：`tools/bazel build //common:kernel_aarch64`（`docs/cheatsheet.md:8-14`）。
- 出 dist：`tools/bazel run //common:kernel_aarch64_dist -- --dist_dir=out/dist`（同上；发布必须加 `--config=release`，`docs/release.md:3-14`）。
- ABI 相关：`//common:kernel_aarch64_abi_dist`、`_abi_update_symbol_list`（`docs/abi.md:8,22,49`）。

---

## 6. "某驱动能否做成外部模块"判定清单（可执行）

对每个候选驱动按顺序过 8 道门；**G1/G3/G6/G7 任一不过 → 不能做成标准 GKI vendor module**。

> **`undef_not_in_kmi == 0` 是必要条件，不是充分条件。** 它只回答「符号是否全在 KMI 内」（即 G1 通过）。
> 真要作为 vendor module 在设备上跑起来，还必须同时过：
> **G3**（不参与早启动/根挂载）、**G4**（DT 来自 dtbo，内核不内建 mt6785 DTS）、
> **G5**（与 core 用同一次构建的 `Module.symvers`，CRC 一致）、**G7**（只用 KMI 或未签名模块之间的符号），
> 外加 **G8** 的工程判断。现实中的反例形态很常见：符号 100% 在 KMI，但驱动注册时机早于
> `/vendor` 挂载，**依然只能内建**。反过来，`undef_not_in_kmi > 0` 一定不合格（除 §6.1 第 1 条的合并解）。


### G1 符号门（硬门）
- **怎么查**：`nm -u <驱动目标文件/ko> | awk '{print $2}' | sort -u`，与 `configs/kmi/abi_gki_aarch64.stg.txt` 的 7,032 个符号求差集；或直接编一次，看 modpost 的 `undefined!` 清单。**必须用 `nm -u`（看真实未定义符号），不能 grep 源码函数名**——`static inline`/宏（如 `of_property_read_u32_array`、`devm_kzalloc`、`ktime_get_ns`、`class_create`）名字不在 `.stg` 里但完全可用，是假阳性（见 §7.2）。
- **PASS**：差集为空（或差集里的符号都由同一 bundle 内的其它 ko 导出）。
- **不过时结论**：走 §6.1 三条出路（合并成一个 ko / 请 KMI 追加 / 内建）。
- **现实预期**：MTK 驱动**大概率不过**——`mtk_*` 在 KMI 中 0 条（CONFIRMED）。

### G2 私有跨模块 API 门（软门，可解）
- **怎么查**：`grep -rn "EXPORT_SYMBOL" <vendor 驱动目录>` 看驱动之间靠什么互相调用；若调用的是**未导出**函数，说明 4.14 树里它们是同一次编译单元/靠 `obj-y` 顺序。
- **PASS**：驱动自包含，或依赖方都在同一 `kernel_module_group` 里。
- **不过时结论**：在 vendor 树里给被调方补 `EXPORT_SYMBOL_GPL`（**只改 vendor 树，不改 core**），并让 `deps` 或 `modules.dep` 排序正确；否则把两者合成一个 ko。

### G3 早启动 / 根挂载门（硬门）
- 判据：**模块只能在内核启动完成、`/vendor` 分区挂载之后由 init 加载**（模块就放在 `/vendor/lib/modules` 里，见 §2 第 8 项）。
- 所以下列必须在 core 内建（不能外置）：**存储（mmc/ufs）、pinctrl、clk、regulator/PMIC 主干、GIC/中断控制器、arch timer、early console、IOMMU 初始化、display 早期通路**。
- **MT6785 现实**：`drivers/mmc/host/mtk-sd.c`、`drivers/clk/mediatek`、`drivers/pinctrl/mediatek`、`drivers/iommu/mtk_iommu*.c`、`drivers/soc/mediatek/*`（scpsys/mmsys/mutex/cmdq/pwrap/devapc）在 5.15 树内**已存在**（CONFIRMED，文件计数见 `docs/GKI_KMI_FEASIBILITY.md` §5），它们是"内建"的天然候选；`mt6785` 专属补丁要**合入 core**，这就直接把方案推向"准 GKI"（§9）。

### G4 DT / 板级门（硬门，但可绕）
- 判据：GKI `Image` 里**没有** begonia 的 DTB（5.15 上游 mt6785 = 0 文件）；SoC/板级描述必须走 **dtbo**（bootloader 叠加），内核里不得内建 mt6785 DTS。
- **PASS**：驱动只靠 `compatible` 匹配、且 DT 来自 dtbo。
- **不过时结论**：需要 early 匹配（如 early console、根存储）的节点必须内建；其余靠 dtbo。
- **begonia 状态**：有 `dtbo` 分区（项目 boot chain 分析的结论），但"老 bootloader 是否会把 dtbo 应用到 GKI Image 的 FDT" **LIKELY 待真机验证**（§8）。

### G5 版本/CRC 门（硬门，运维性）
- **怎么查**：`modinfo <ko> | grep vermagic`，与 `cat /proc/version` 对比；CRC 不匹配时 dmesg 会打 `disagrees about version of symbol module_layout`。
- **PASS**：模块与 core 由**同一次**构建的 `Module.symvers` 产出。
- **纪律**：core 一升级（哪怕只换 tag/改一个函数体），**所有 ko 必须重编**（`CONFIG_MODVERSIONS=y`，`gki_defconfig:108`）。

### G6 GPL / 许可证门
- 只用 `EXPORT_SYMBOL_GPL` 导出的符号时，`MODULE_LICENSE("GPL")` 必须写对，否则 `err -22`（invalid argument）。
- 政策面：外树模块申请符号要 `EXPORT_SYMBOL_GPL`，**不要申请非 GPL 导出**（source.android.com `kernel-code` §外树模块政策）。

### G7 签名门（对 begonia 反而是"松"的）
- GKI core 开了 `CONFIG_MODULE_SIG=y` + `CONFIG_MODULE_SIG_PROTECT=y`，**没开** `MODULE_SIG_FORCE` → 未签名的 vendor 模块可以加载（CONFIRMED，`kernel/module.c:274-283`）。
- 但代价是：未签名模块**只能用 KMI 符号 + 未签名模块之间的符号**（`kernel/module.c:1451-1453`、`:2294` protected exports）。所以"签名"这条不会挡我们，**符号保护**才是真正的闸门。

### G8 功能面门（工程判断）
- 一个驱动"适合外置"的经验特征：**用户态可触发、可延迟初始化、无跨子系统回调、无 suspend/resume 时序强依赖**。
  - 典型可外置（LIKELY）：触控（I2C/SPI + input）、充电/电量计（power_supply）、部分传感器（IIO）、WiFi/BT 的 SDIO/UART 传输层、NFC、USB 外设模式、LED/背光。
  - 典型不可（CONFIRMED 级理由见 G3）：clk、pinctrl、regulator/PMIC 主干、GIC/timer、early console、存储、IOMMU、display core。

### 6.1 G1 不过时的三条出路（成本递增）
1. **合并**：把互相依赖的驱动合成一个 ko（`kernel_module_group` 只管打包，不解决符号可见性；需要合成同一个 `ddk_module`/`kernel_module` 的 `srcs`）。
2. **请 KMI 追加**：向 symbol list 追加符号（`kmi_symbol_list_add_only`，只能加不能改语义）；对 MTK 私有 API 实际不可行（会破坏"通用 API"原则，且 MTK 自己都没这么干——mtkott/mtktv 两份官方 list 里 `mtk*` 为 0）。
3. **内建（改 core）**：这就是"准 GKI"，必须按 §9 命名纪律标注，不得再称"标准 GKI"。

---

## 7. 示例模块设计说明（`tools/example_module/`）

### 7.1 文件
| 文件 | 作用 |
|---|---|
| `gki_probe.c` | 最小可加载模块：注册 `/proc/gki_probe`（`0444`），打印内核 release、`LINUX_VERSION_CODE`、`jiffies_64`、`ktime_get()`、一次 `get_random_u32()`、以及模块参数 `magic`（默认 `0x6785`） |
| `BUILD.bazel` | DDK 主路径 + 注释好的 legacy 变体 |
| `Makefile` | 仅 legacy 路径用（`obj-m += gki_probe.o`） |
| `README.md` | 构建/加载/验证步骤、失败对照表、边界声明 |

### 7.2 用到的符号（全部 KMI-IN，本轮复核 CONFIRMED）
`proc_create`、`proc_remove`、`single_open`、`single_release`、`seq_read`、`seq_lseek`、`seq_printf`、`seq_puts`、`ktime_get`、`init_uts_ns`、`jiffies_64`、`get_random_u32`、`__put_task_struct`（GKI 自带 list 里的两个之一，用于证明 modversions 通路）、`module_layout`（CRC 锚点）。

**两个必须分清的情形**（本轮真树复核，CONFIRMED）：

1. **"不在 KMI"但其实是 `static inline`/宏**——不需要 KMI 符号，编译期内联到下层符号：
   - `of_property_read_u32_array` 是 `static inline`（`sources/gki/common/include/linux/of.h:1187`），它内联调用 `of_property_read_variable_u32_array`，后者**在 KMI 内**；
   - `devm_kzalloc`（`include/linux/device.h:208`）→ 内联到 `devm_kmalloc`，**在 KMI 内**；
   - `ktime_get_ns`（`include/linux/timekeeping.h:152`）→ 内联到 `ktime_get_mono_fast_ns`/`ktime_get_ts64`，**在 KMI 内**；
   - `class_create` 是宏。→ 这类是**假警报**，看到名字不在 `.stg` 里不要立刻判死。
2. **真·导出但不给 vendor**——最能说明 GKI 闸门形态的例子：
   - `call_usermodehelper` 在 `sources/gki/common/kernel/umh.c:486` 有 `EXPORT_SYMBOL(call_usermodehelper);`，但 `android/abi_gki_aarch64.stg` 中检索该名字 = **0 条** → 内核明明导出了，未签名 vendor 模块**仍然用不了**（`kernel/module.c:1451-1453` 的符号保护）。
   - `linux_banner`（数据符号）同理：不是 KMI，不能读。

> 所以判定必须**用 `nm -u` 看实际未定义符号**，不能 `grep` 源码里的函数名（内联/宏会造成大量假阳性）。

### 7.3 运行时验证（只读命令，不做任何写操作）
```bash
sudo insmod gki_probe.ko magic=0x6785 ; cat /proc/gki_probe
cat /sys/module/gki_probe/parameters/magic ; lsmod | grep gki_probe
dmesg | tail -5 ; sudo rmmod gki_probe
```
判定标准（四条）：①`insmod` 无报错 ②`/proc/gki_probe` 内容里 `release` 与 `uname -r` 一致 ③`dmesg` 无 `disagrees about version` / `Unknown symbol` ④`rmmod` 成功。

**失败对照**：`disagrees about version of symbol module_layout` = CRC 不匹配（模块不是本次 core 编的）；`Unknown symbol foo (err -2)` = 符号不在 KMI；`err -22` = GPL-only 符号但许可证没写对；`module verification failed` = 设备强制签名；`exec format error` = 架构/vermagic 不符。

### 7.4 构建期 / 加载期排障表（本轮实测补充）

| 症状（原文） | 归属 | 原因与解法 | 证据 |
|---|---|---|---|
| `<built-in>:1:10: fatal error: '<execroot>/common/include/linux/compiler-version.h' file not found` | **BUILD 定义缺陷** | `ddk_module` 只写 `kernel_build` 时，内核 `LINUXINCLUDE` 里的 `-include $(srctree)/include/linux/compiler-version.h` 没被声明为沙箱输入；补 `deps = ["//common:all_headers_aarch64"]` 即可 | `sources/gki/common/Makefile:528`；官方排障 `build/kernel/kleaf/docs/ddk/errors.md:126-180`；`common/BUILD.bazel:641` |
| `WARNING: Symbol version dump "[...]/foo/Module.symvers" is missing` | 环境/BUILD | 依赖包的 `Module.symvers` 没进 deps；把依赖方的 `kernel_module`/`ddk_module` 加进 `deps` | `build/kernel/kleaf/docs/errors.md:62-95` |
| `ERROR: modpost: "foo" [.../xxx.ko] undefined!` | **真 GKI 边界** | `foo` 不在 KMI；先确认不是 `static inline`/宏造成的假阳性（§7.2），再按 §6.1 三条出路处理 | `.stg` 检索 + `nm -u` |
| `SSL error:02000002:system library::No such file or directory` 之类 | **无害噪音** | Kleaf 给模块签名时探测 certs 路径的输出，`bazel_rc=0` 不受影响 | `logs/e2_example_20261112_162639.log`（rc=0） |
| `disagrees about version of symbol module_layout` | 真 GKI 边界（CRC） | 模块与 core 不是同一次构建的产物；用**当前 core 的** `Module.symvers` 重编 | `kernel/module.c:1299-1313` |
| `Unknown symbol foo (err -2)` | 真 GKI 边界（符号） | 符号不在 KMI，或依赖的 GKI 模块还没 `modprobe`（113 条 KMI 仅由 GKI 模块导出，见 §11.2） | `kernel/module.c:1432` |
| `err -22` | 许可证 | 用了 `EXPORT_SYMBOL_GPL` 的符号却没过 GPL 断言 | `MODULE_LICENSE("GPL")` |
| `module verification failed` | 设备侧策略 | 该设备核心显式开了 `MODULE_SIG_FORCE`；GKI 默认**没开**（`gki_defconfig:110-111`） | `kernel/module.c:274-283` |
| `exec format error` | 架构/vermagic | 交叉编译目标错（非 aarch64）或 `vermagic` 与核心 `UTS_RELEASE` 不符 | `include/linux/vermagic.h:42-47` |

---

## 8. begonia 特有的硬约束（与模块机制的交界处）

| # | 约束 | 影响 | 标注 |
|---|---|---|---|
| B1 | begonia 只有 `boot` + `dtbo`，**没有** `vendor_boot` | GKI 标准形态里 vendor 模块的"最早落点"是 vendor_boot ramdisk；没有 vendor_boot → 模块只能放 `/vendor/lib/modules`，加载点被推迟到 `/vendor` 挂载之后 | **LIKELY**（待真机 `ls /dev/block/by-name` 与 `fastboot getvar` 只读确认） |
| B2 | 老 bootloader 是否能应用 `dtbo` 到任意 `Image`（非厂商签名/非厂商 FDT 布局） | 决定 GKI core 能否在没有内建 mt6785 DTB 的情况下拿到设备树 | **LIKELY**（需要一次只读的 `fastboot getvar current-slot/…` + 现有 dtbo 实测） |
| B3 | 模块放在只读分区 + `dm-verity` 完整性 | 若 `/vendor` 是只读且校验，注入自己的 ko 需要解锁 bootloader / 关 verity（工程阶段可接受，但属于"改设备状态"，不做） | **LIKELY** |
| B4 | `init.rc` 一次性 `modprobe -a` 全部模块 | 依赖顺序必须靠 `modules.dep` 正确（depmod 由构建/打包生成） | **SPECULATION**（取决于我们最终怎么打 vendor 镜像） |
| B5 | 无 vendor_boot ⇒ 恢复/recovery 相关 ko 必须在 recovery ramfs 的 `/lib/modules`，不是 vendor 分区 | 影响 recovery 功能面 | **LIKELY** |

> 这些约束**不阻塞 E2**（E2 只做编译通道与判定清单），但决定 E3/集成阶段的形态：**"标准 GKI core + /vendor/lib/modules"是 begonia 唯一现实的落点**。

---

## 9. 与"标准 GKI"的关系（纪律重申）

- 只要改动 `sources/gki/common` 里的任何 core 文件（含 `drivers/clk/mediatek`、`drivers/soc/mediatek` 等）来让 MT6785 起来，**产物就不再是标准 GKI**，必须按 `docs/GKI_KMI_FEASIBILITY.md` §6 的 **L0–L3 命名纪律**标注（L0 官方 tag 构建 / L1 官方 config 本地构建 / L2 追加 KMI 符号 / L3 改 core）。
- 外部模块化本身**不改变** L 等级（模块在树外，core 未改）——这是它最大的价值：**把风险留在 vendor 侧**。
- 判定标准（C1–C6）与 6 条验收纪律见 `docs/GKI_KMI_FEASIBILITY.md` §6.1/§6.2；本文不重复，只强调一句：**"改了 core 还叫标准 GKI"是验收禁止项。**

---

## 10. 构建落地后的 5 分钟动作清单

Lead 的第一次 `//common:kernel_aarch64_dist` 完成后（`sources/gki/common/Module.symvers` 出现 / `artifacts/latest` 有产物）：

```bash
# 1) KMI 自检（三级兜底：dist → common/Module.symvers → common/android/abi_gki_aarch64.stg）
#    参数是**位置参数**（dist 目录），默认 artifacts/latest；绝对/~/相对项目根都行
bash scripts/verify_kmi.sh                      # 默认 artifacts/latest
bash scripts/verify_kmi.sh artifacts/dist       # Lead 的主构建产物
bash scripts/verify_kmi.sh --help               # 用法

# 2) 编示例模块（package 已同步到 sources/gki/example_modules，见 §5.3）
bash scripts/e2_build_example.sh --dry-run      # 先看它要执行什么（不调 bazel）
bash scripts/e2_build_example.sh                # 真编：日志 logs/e2_example_<ts>.log，元数据 logs/e2_example_meta.txt
#   内部等价命令：cd sources/gki && tools/bazel build --jobs=4 --make_jobs=4 \
#                 --config=local --cache_dir=$PWD/out/cache //example_modules:gki_probe
#   护栏：找不到已构建的 Module.symvers 时直接 exit 6（防止 OOM 连带编内核）

# 3) 看它到底依赖哪些符号（G1 门的实测方法；脚本已自动做并写入 meta）
nm -u sources/gki/bazel-bin/example_modules/gki_probe.ko | awk '{print $2}' | sort -u
```

`verify_kmi.sh` 的输出契约（一行机器可读）：
```
SUMMARY result=PASS|FAIL|NOT_READY checks=7 pass=… fail=… skip=… warn=… info=… symsrc=tier1|2|3 \
        ref_syms=7032 build_syms=… missing=… extra=… version=… dist=… log=…
```
退出码：`0` PASS / `1` FAIL / `2` NOT_READY（构建未就绪，可随时重跑）。

---

## 11. 编译验证（dist_thin 实跑记录）

> 口径先行：本节所有数字来自 **`artifacts/dist_thin/`（thin-LTO 产物）**。
> 官方模板默认是 **full-LTO**，本机 15 GiB 内被 OOM Killer 杀三次（Error 137，
> 已归档进 P0/P1 风险台账），因此本项目用 `--lto=thin` 完成构建。
> 所以本节能证明的是「Kleaf 流水线与 KMI 符号契约在本机成立」，
> **不是官方认证 GKI，更不是 MT6785 适配证据**。

### 11.1 产物来源（CONFIRMED）

| 项 | 值 |
|---|---|
| dist 目录 | `artifacts/dist_thin/`，94 个文件 / 917 MB |
| 内核版本串 | `Linux version 5.15.216-android14-11-maybe-dirty`（取自 `vmlinux`） |
| 工具链 | Android clang 17.0.2，`clang-r487747c`（dist 内 `toolchain_version`） |
| common HEAD | `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`（tag `android14-5.15-2026-10_r1`），Makefile 5.15.216 |
| 关键镜像 | `Image` 38,246,912 B / `Image.gz` 14,835,292 B / `Image.lz4` 17,719,598 B / `vmlinux` 528,758,088 B / `System.map` 8,932,838 B |
| 符号表 | `kernel_aarch64_Module.symvers` 436,076 B（7,268 行）/ `vmlinux.symvers` 412,261 B（6,927 行） |
| 模块 | 58 个 `.ko`（`modules_staging_dir.tar.gz` 内同为 58） |
| KMI 门禁 | `kmi_symbol_list_strict_mode_checked`、`kernel_aarch64_kmi_symbol_list_violations_checked` 均为 0 B（=通过） |
| 构建命令 | `tools/bazel run --jobs=16 --make_jobs=16 --lto=thin --config=local --cache_dir=$PWD/out/cache //common:kernel_aarch64_dist -- --dist_dir=…` |

注意 dist 里**没有**名为 `Module.symvers` 的文件——Kleaf 的命名是
`kernel_aarch64_Module.symvers`（`kernel_build` 的 internal out，
`build/kernel/kleaf/impl/kernel_build.bzl:81-82`）与 `vmlinux.symvers`。
`verify_kmi.sh` 的 tier1 已按三种真实命名依次探测并在 SUMMARY 里报 `symfile=`。

### 11.2 `scripts/verify_kmi.sh artifacts/dist_thin`（CONFIRMED，实跑）

```
SUMMARY result=PASS checks=7 pass=5 fail=0 skip=1 warn=0 info=1   symsrc=tier1 symfile=kernel_aarch64_Module.symvers   ref_syms=7032 build_syms=6927 build_all_syms=7268 missing=0 extra=236   version=5.15.216-android14-11-maybe-dirty
```

逐项：

| 检查 | 结果 | 证据 |
|---|---|---|
| C0 引用集完整性 | PASS | `configs/kmi/abi_gki_aarch64.stg.txt` 解析出 **7,032** 个 `elf_symbol`，带 `crc:` 的行同为 7,032 |
| C1 dist 目录 | PASS | 94 个文件 |
| C2 内核版本串 | PASS | `Linux version 5.15.216-android14-11-maybe-dirty`（源 `vmlinux`） |
| C3 符号集双向对比 | PASS | 见下表 |
| C4 dist 内 ABI 产物 | SKIP | 只有 `gki_aarch64_protected_modules`；`abi_gki_aarch64*`/`.stg`/`protected_exports` 由 `//common:kernel_aarch64_abi_dist` 产出，本次没跑该 target |
| C5 版本串联 | PASS | 命中 `5.15` + `android14` |
| C6 产物清单 | INFO | vmlinux / System.map / Image / Image.gz / Image.lz4 / `*_Module.symvers` / vmlinux.symvers / kernel-headers.tar.gz / system_dlkm.* 齐全，`.ko` 58 个 |

C3 的三种口径（这是本节最要紧的部分）：

| 口径 | 数量 | 含义 |
|---|---|---|
| 引用集（KMI） | **7,032** | `.stg` 里 `is_defined: true` 的 `elf_symbol` 唯一名字数 |
| 产物侧仅 vmlinux 定义 | 6,927 | `vmlinux.symvers` |
| 产物侧全量（含 58 个 GKI 模块导出） | **7,268** | `kernel_aarch64_Module.symvers` |
| KMI 缺失（在产物全量里都找不到） | **0** | 判定口径 → PASS |
| 其中仅由 GKI 模块导出的 KMI | **113** | 若只看 `vmlinux.symvers` 会误判成"缺失" |
| 产物有、KMI 无（多余导出） | **236** | 内核已开 `CONFIG_TRIM_UNUSED_KSYMS=y`（白名单 `abi_symbollist.raw`）；这 236 条是**仍被已签名 GKI 模块引用的导出**，其中 **227/236 正是 `abi_gki_protected_exports_aarch64` 里的受保护符号**（可复算 `comm -12`），非错误 |

113 条"仅由 GKI 模块导出"的 KMI 按导出模块聚合（CONFIRMED，脚本
`__wsl/gki/inspect_modonly_kmi.sh`）：

| 导出模块 | 条数 | 例子 |
|---|---|---|
| `drivers/net/can/dev/can-dev` | 24 | `alloc_can_skb`、`alloc_candev_mqs` |
| `net/bluetooth/bluetooth` | 21 | `__hci_cmd_sync`、`bt_sock_register`、`bt_procfs_init` |
| `drivers/net/usb/usbnet` | 19 | usbnet 家族 |
| `drivers/usb/serial/usbserial` | 11 | usbserial 家族 |
| `mm/zsmalloc` | 10 | zsmalloc API |
| `net/rfkill/rfkill` | 9 | rfkill 注册 |
| `net/mac802154/mac802154` | 7 | 802.15.4 |
| `drivers/net/mii` | 5 | mii 辅助 |

工程含义（对 begonia 直接相关）：**KMI 不是"vmlinux 导出的子集"这么简单**——
WiFi/BT 这类驱动要用的 `bt_*`/`hci_*`/`usbnet`/`usbserial` 接口，很多是
**GKI 模块**导出的。厂商 .ko 依赖它们时，加载链上要先 `modprobe` 对应 GKI 模块
（`modules.load` 顺序），否则 `Unknown symbol`。这条在 §8 与 §12 的排查表里对应
「依赖链未满足」。

计数口径说明：一次独立复核得到 **7,032**（`grep -c '^elf_symbol {'` = 7,032、
`is_defined: true` = 7,032、`crc: 0x` = 7,032、`symbol_type: FUNCTION` 6,430 +
`OBJECT` 602 = 7,032、唯一名字 7,032，五者自洽）。若某次统计得到 7,031，
差异来自解析器对某一 `FUNCTION` 条目漏计，属口径问题而非数据问题。

**这个 ±1 会传播到 `extra`**：`extra = 产物全量 − 引用集 = 7,268 − 7,032 = 236`；
若引用集按 7,031 计，`extra` 就是 237。所以「我 236 / 对方 237」**不是**谁把
`module_layout` 算进了 `extra`——`module_layout` 在主 symbol list 与 `.stg` 里都有，
本来就在引用集内，不可能落进 `extra`（`extra_vs_ref.txt` 里检索可验证为 0 行）。
两边的 `missing` 都是 0，**PASS 结论不受影响**。关于 `extra` 的成因要说准：本内核**已开** `CONFIG_TRIM_UNUSED_KSYMS=y` 且 `CONFIG_UNUSED_KSYMS_WHITELIST="abi_symbollist.raw"`（见 `artifacts/dist_thin.config`），所以 `extra` **不是**"没开 TRIM 的残留"，而是这些导出仍被 GKI 签名模块引用、必须保留；其 227 条正好落在 `common/android/abi_gki_protected_exports_aarch64`（330 条）内。

### 11.3 示例模块 Kleaf 实跑（`//example_modules:gki_probe`）

**第一轮（失败，已归档）** `logs/e2_example_20261112_160942.log`，43 s：

```
<built-in>:1:10: fatal error: '<execroot>/common/include/linux/compiler-version.h' file not found
make[3]: *** [.../common/scripts/Makefile.build:287: ../example_modules/gki_probe.o] Error 1
```

根因：内核 `LINUXINCLUDE` 带 `-include $(srctree)/include/linux/compiler-version.h`
（`sources/gki/common/Makefile:528`），沙箱只物化**声明输入**；`ddk_module` 当时只写了
`kernel_build`，没声明内核头文件依赖，该头未进沙箱。Kleaf 官方排障条目
`build/kernel/kleaf/docs/ddk/errors.md:126-180` 与本例完全同款，解法即把它加进 `deps`。

修复：`deps = ["//common:all_headers_aarch64"]`（`common/BUILD.bazel:641` 的
`ddk_headers`，提供 `include`、`include/uapi`、`arch/arm64/include`、`arch/arm64/include/uapi`
四个 `linux_includes` 并把头文件登记为输入）。

**结论归属**：这是项目侧 BUILD 定义缺陷，不是 Kleaf/环境缺陷，也不是任何 MT6785 结论。

### 11.4 第二轮（修复后）：编译通过（CONFIRMED）

命令（脚本自动探测 LTO，排除 full-LTO 反例日志）：

```
bash scripts/e2_build_example.sh
→ tools/bazel build --jobs=4 --make_jobs=4 --lto=thin --config=local \
     --cache_dir=$PWD/out/cache //example_modules:gki_probe
```

实测结果速览（本轮唯一一次成功构建，可直接引用）：

| 指标 | 值 |
|---|---|
| `bazel_rc` | **0** |
| 耗时 | **18 s**（缓存复用，未触发 `//common:kernel_aarch64` 全量重建） |
| 产物 | `gki_probe.ko`，**248,304 B** |
| sha256 | `b18f235d0569ef48cbd253fd71fa1506f67d5fed3f43ce8b1752d181b8699152` |
| `undef_not_in_kmi` | **0**（`nm -u` 15 个未定义符号，全部命中 `kmi_ref_count = 7032`） |
| vermagic | `5.15.216-android14-11-maybe-dirty SMP preempt mod_unload modversions aarch64` |
| license / depends | `GPL` / 空 |

日志 `logs/e2_example_20261112_162639.log`，元数据 `logs/e2_example_meta.txt`。

两处使用说明：

- **产物落点**：因为用了 `--config=local --cache_dir=$PWD/out/cache`，`.ko` 落在
  `sources/gki/bazel-bin/example_modules/gki_probe/unstripped/gki_probe.ko`
  （`unstripped/` 是 Kleaf 的原始产物目录；要分发包时用 `kernel_modules_install` 的 `--destdir` 取 strip 版本）。
- **日志里的 `SSL error:02000002 … NO_SUCH_FILE` 是无害噪音**：那是 Kleaf 给模块签名时
  探测 certs 路径的输出，`bazel_rc=0` 不受影响，不必据此排查。

产物：`sources/gki/bazel-bin/example_modules/gki_probe/unstripped/gki_probe.ko`

| 属性 | 值 |
|---|---|
| 大小 | 248,304 B |
| 类型 | `ELF 64-bit LSB relocatable, ARM aarch64, version 1 (SYSV)`，`with debug_info, not stripped` |
| BuildID | `sha1=5ffd5c0bbedca0f48bd39c70f0129d5df8ae348e` |
| sha256（前 32 位） | `b18f235d0569ef48cbd253fd71fa1506…` |
| vermagic | `5.15.216-android14-11-maybe-dirty SMP preempt mod_unload modversions aarch64` |
| license | GPL（`MODULE_LICENSE("GPL")`） |
| depends | 空（无跨模块依赖） |
| parm | `magic`（int，默认 0x6785） |

**四道加载闸门的实测证据**（对照 §7 的设计预期）：

| 闸门 | 机制 | 本模块的实测值 | 判定 |
|---|---|---|---|
| ① vermagic | `same_magic()`（`common/kernel/module.c:3346`） | 与内核 UTS `5.15.216-android14-11-maybe-dirty` **逐字相同** | PASS |
| ② KMI 符号 | `check_version()` 对每个未定义符号查 ksymtab | 未定义符号 **15** 个：`__ubsan_handle_cfi_check_fail_abort`、`_printk`、`get_random_u32`、`init_uts_ns`、`jiffies_64`、`ktime_get`、`param_ops_int`、`proc_create`、`proc_remove`、`seq_lseek`、`seq_printf`、`seq_puts`、`seq_read`、`single_open`、`single_release`；**不在 KMI 的 = 0** | PASS |
| ③ modversions CRC | `__versions` 段逐项比对 | `__versions` 段 **0x400 = 1,024 B = 16 项 × 64 B**（15 个未定义 + `module_layout`）；`module_layout` 的 CRC **三处一致**：模块侧 `0x4bcc9336`、内核侧 `kernel_aarch64_Module.symvers` 的 `0x4bcc9336`、引用集 `.stg` 的 `crc: 0x4bcc9336` | PASS |
| ④ 模块签名 | `mod_check_sig()` | **未签名**（vendor 模块的正常形态：`gki_defconfig` 未设 `CONFIG_MODULE_SIG_FORCE`，`CONFIG_MODULE_SIG_PROTECT=y` 下 `sig_enforce=false`，见 `common/kernel/module.c:274-283`） | 预期行为 |

`__ubsan_handle_cfi_check_fail_abort` 这类 CFI/ubsan 运行时符号在 KMI 内
（`.stg:317700`），说明 CFI 强制的内核也允许外部模块走标准 KMI 路径。

**模板复用结论**：`deps = ["//common:all_headers_aarch64"]` + `kernel_build = "//common:kernel_aarch64"`
是外部模块的最小正确配置；一次 build 即可，不需要"先编内核再编模块"的两步法。

### 11.5 构建可复现性（Lead 实测，引用记录）

| 场景 | 耗时 | 峰值内存 | 产物一致性 |
|---|---|---|---|
| 首建（`--lto=thin`） | 459 s | 7,940 MiB | 基线 |
| 增量重建（不 clean） | **65 s** | 1,601 MiB | **58 个 .ko 逐字节相同**，镜像/符号表哈希全 SAME（`logs/lead/compare_inc.txt`） |
| `tools/bazel clean` 后干净重建 | 525 s | 8.9 GiB（clang-lld 并发峰值 32） | 见下 |

干净重建与首建的差异**只有两处**（Lead 实测）：`vmlinux` 的 `.notes` 段 20 B
（`NT_GNU_BUILD_ID`）与 `.init.data` 段 1,095 B，后者落在
`system_certificate_list`（`0xffffffc00a22a300..0xffffffc00a22a84d`）。

根因**不是时间戳**：Kleaf 每次构建**自动生成模块签名密钥**
（`out/cache/*/common/certs/signing_key.x509`，1,357 B，subject
`CN = Build time autogenerated kernel key`，sha256 `d0225d94…`），
内建证书表随之变化 ⇒ build-id 变 ⇒ `Image`/`.ko` 哈希变。
`System.map` / `Module.symvers` / `.config` 三次构建完全一致。

工程含义：**用哈希比对判断"构建是否等价"在这套工具链下会误报**；
判断等价应比 `System.map`、`Module.symvers`、`.config` 与 `.ko` 的符号表，
而不是 `Image` 的 sha256。

### 11.6 本节不能证明什么（边界）

1. **不是官方 GKI**：thin-LTO 与官方模板默认的 full-LTO 不同，未做过 Google 侧 ABI 认证流程。
2. **不是 MT6785 适配证据**：示例模块刻意只用通用子系统 API（`procfs`/`random`/`utsname`），
   没有触碰任何 MediaTek 私有接口、早启动、IOMMU、存储、显示路径。
3. **不是"所有 MTK 驱动都能外置"的证明**：它只证明"KMI 契约 + Kleaf 流水线在本机可跑通"。
4. 真机 `insmod` 未执行（本项目禁止刷机/adb 写），加载是否成功仍是 **LIKELY**，
   需真机只读验证（§10、§13）。

## 12. 证据索引

| 事实 | 证据位置 | 标注 |
|---|---|---|
| GKI core 的 `kernel_aarch64` / dist target | `sources/gki/common/BUILD.bazel:122-133`；`sources/gki/build/kernel/kleaf/common_kernels.bzl:211-248` | CONFIRMED |
| `Module.symvers` 是 kernel_build 的 internal out | `sources/gki/build/kernel/kleaf/impl/kernel_build.bzl:81-82`、`:1172-1188` | CONFIRMED |
| `kernel_module` 签名与 deps 语义 | `sources/gki/build/kernel/kleaf/impl/kernel_module.bzl:55`、`:271`、`:275`、`:695` | CONFIRMED |
| `ddk_module` 签名与"自动生成 makefile" | `sources/gki/build/kernel/kleaf/impl/ddk/ddk_module.bzl:24`、`:378`、`:386` | CONFIRMED |
| group / install 规则 | `impl/kernel_module_group.bzl:137`；`impl/kernel_modules_install.bzl:218` | CONFIRMED |
| 官方范例（ddk_module + ddk_headers） | `common-modules/virtual-device/BUILD.bazel:232-262`、`:264-269`、`:154-162`、`:430-466` | CONFIRMED |
| legacy 需 `KBUILD_EXTRA_SYMBOLS`、DDK 不需要 | `sources/gki/build/kernel/kleaf/docs/errors.md:62-95` | CONFIRMED |
| `ddk_submodule` 不推荐 | `sources/gki/build/kernel/kleaf/docs/ddk/rules.md:240-248` | CONFIRMED |
| Kconfig/defconfig 合成与优先级 | `sources/gki/build/kernel/kleaf/docs/ddk/config.md` | CONFIRMED |
| 全量内核头 target | `sources/gki/common/BUILD.bazel:636,641` | CONFIRMED |
| `Module.symvers` 未生成（当前） | `[ ! -f sources/gki/common/Module.symvers ]` → NO_Module.symvers_yet | CONFIRMED |
| KMI 符号数 7,032 | `grep -c 'symbol_type:' configs/kmi/abi_gki_aarch64.stg.txt` = 7032 | CONFIRMED |
| `mtk*` 在 KMI 为 0 / 在 mtkott·mtktv 为 0 | 本轮 grep 复核 | CONFIRMED |
| vermagic 组成 | `sources/gki/common/include/linux/vermagic.h:42-47` | CONFIRMED |
| 未签名模块可用 KMI / 不可用签名模块符号 | `sources/gki/common/kernel/module.c:1451-1453`、`:2294`；`gki_defconfig:110-111` | CONFIRMED |
| begonia 无 vendor_boot 的后果 | 本文 §8 | LIKELY / 待真机验证 |
| 模块加载点晚于 `/vendor` 挂载 | `docs/GKI_KMI_FEASIBILITY.md` §7.1 + source.android.com `loadable-kernel-modules` | CONFIRMED（文档）+ LIKELY（begonia 具体实现） |
| 示例模块真实编译通过 | `logs/e2_example_20261112_162639.log`、`logs/e2_example_meta.txt`、`sources/gki/bazel-bin/example_modules/gki_probe/unstripped/gki_probe.ko`（248,304 B） | CONFIRMED（本机 thin-LTO） |
| `module_layout` CRC 三处一致 `0x4bcc9336` | 模块 `__versions` 首项 / `artifacts/dist_thin/kernel_aarch64_Module.symvers` / `configs/kmi/abi_gki_aarch64.stg.txt` | CONFIRMED |
| `__ubsan_handle_cfi_check_fail_abort` 属 KMI | `configs/kmi/abi_gki_aarch64.stg.txt:317700` | CONFIRMED |
| 构建可复现性问题根因=构建期自动签名密钥 | Lead 实测：`out/cache/*/common/certs/signing_key.x509`、`system_certificate_list` 1,095 B | CONFIRMED（Lead 实测，哈希记录 `logs/lead/compare_inc.txt`） |

---

## 13. 待办与阻塞（诚实清单）

**状态更新（2026-11-12 16:27）**：三项阻塞均已解除——①dist 就绪（`artifacts/dist_thin`，**thin-LTO**；官方 full-LTO 在本机 15 GiB 被 OOM Killer 杀三次，`Error 137`）；②`verify_kmi.sh` 对真实 dist 实跑 **PASS**（§11.2）；③示例模块修复 `deps` 后 **18 s 编译通过**（§11.4）。仍未做的只有真机只读加载验证（本项目禁止刷机/adb 写）。

| # | 事项 | 状态 | 阻塞者 |
|---|---|---|---|
| 1 | 示例模块进入 Kleaf 工作区 | ✅ **已完成**（`sources/gki/example_modules/`，Lead 授权） | — |
| 2 | `gki_probe.ko` 实际编译 | ✅ **已完成**（18 s，248,304 B，日志 `logs/e2_example_20261112_162639.log`） | — |
| 3 | `verify_kmi.sh` 对真实 dist 跑一次 | ✅ **已完成**：`result=PASS`，missing=0 / extra=236（§11.2） | — |
| 4 | 判定清单应用到具体 MTK 驱动 | Phase 2 | 需 `docs/MT6785_DRIVER_PORTING_MATRIX.md` 的驱动清单（他人文档，本文件不复制） |
| 5 | begonia B1/B2 真机只读验证 | 未开始 | 需设备只读查询（不做任何写操作） |
| 6 | `gki_probe.ko` 真机 `insmod` 验证 | 未开始（禁止写操作） | 需设备方配合只读流程：`insmod` → `cat /proc/gki_probe` → `rmmod` |

**构建纪律**：Lead 的主构建进行中**不得**运行任何 bazel 命令——8 路 clang 已吃掉大部分内存，再来一次 LTO 链接必两边一起 OOM。`scripts/e2_build_example.sh` 内建该保护：找不到已构建的 `Module.symvers` 时直接 `exit 6`，除非显式 `--allow-kernel-build`。

**失败归因纪律（重要，写报告时逐字遵守）**：若 `gki_probe.ko` 编译失败，必须区分三类，**不得把它写成 MT6785 的适配结论**：

| 类别 | 典型症状 | 归属 |
|---|---|---|
| A. 示例模块自身问题 | `gki_probe.c` 用了不存在的 API；`out=`/`srcs` 写错；`load()` 路径错 | 改模板，与 GKI、MT6785 均无关 |
| B. Kleaf / 环境问题 | `Killed`/`Error 137`/OOM、`no such package`、`Module.symvers missing`、沙箱或 bazel 版本问题 | 环境与工具链问题，需报 Lead 调资源 |
| C. 真正的 GKI 边界问题 | `Unknown symbol foo (err -2)`、`disagrees about version of symbol module_layout` | 才属于"KMI 闸门"范畴；但 `gki_probe` 只用 KMI 内符号，出现此类应先怀疑 A/B |

> `gki_probe` 与 MT6785 **零关系**：它不引用任何 MTK 符号、不涉及早启动/DT/存储。因此**它成功或失败都不能作为 MT6785 能否上 GKI 的证据**。

> **本文件不声称**：示例模块已在真机加载成功、已通过 MT6785 适配验证。已确认的只是「在本机 Kleaf + thin-LTO 内核上编译通过，且符号集/CRC/vermagic 三项契约吻合」（§11.4）。
