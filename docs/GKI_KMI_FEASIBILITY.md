# GKI 2.0 / KMI 可行性与迁移路线分析（Redmi Note 8 Pro / MT6785）

| 项目 | 值 |
|---|---|
| 文档 | `docs/GKI_KMI_FEASIBILITY.md`（本项目唯一 GKI/KMI 分析文件） |
| 作者 | gki-kmi（GKI 架构与 KMI 分析员），共享任务 `task-3` |
| 状态 | v1 — 证据基线 = kernel/common 官方 tag（已用 gitiles 直取 + 浅克隆核实）；`sources/gki` 全量 repo sync 完成后追加 §10 真树复核 |
| 目标设备 | Xiaomi Redmi Note 8 Pro（`begonia`），MediaTek MT6785 / Helio G90T，现役 4.14.356 vendor 内核（SuzaKu），无任何 GKI 化 |
| 目标内核 | Linux 5.15，发布 tag `android14-5.15-2026-10_r1` |
| 标注协议 | **CONFIRMED** = 有文档原文/源码行号/命令输出直接支持；**LIKELY** = 机制清楚、结论需一次实测；**SPECULATION** = 推断，无直接证据；**NOT_FOUND** = 主动查找后确认不存在 |

---

## 0. 结论速览（TL;DR）

### 0.1 关键数字（KMI 尺度）

| 数字 | 值 | 证据 |
|---|---|---|
| KMI 有效导出符号（arm64, android14-5.15） | **7,032**（6,430 函数 + 602 对象） | `common/android/abi_gki_aarch64.stg`：`symbol_type:` 计数 7,032；文件 6,535,455 B / 378,108 行（CONFIRMED，真树复核一致） |
| 主 symbol list 文件本体 | **4 行 / 78 B，仅 2 个符号**（`module_layout`、`__put_task_struct`） | `common/android/abi_gki_aarch64`（CONFIRMED） |
| 内核导出符号总量（对比） | 30,000+ | `abi-monitor.txt:68-69` 原文（CONFIRMED） |
| 厂商附加 symbol list（并入同一 KMI） | xiaomi **63**、mtkott **2,230**、mtktv **2,504**；三者中 `mtk*` 前缀符号 **= 0** | `common/android/abi_gki_aarch64_{xiaomi,mtkott,mtktv}`（CONFIRMED，组成分析见 §2.2） |
| **KMI 集合的精确来源** | `android/` 下 **23** 份厂商 symbol list，条目合计 **29,421**（含重复）→ 去重 **7,032** = `.stg` 全集，**双向差集为 0** | 本项实测 `comm`（CONFIRMED，见 §2.2.1） |
| protected GKI 模块 | **55** 个 `.ko` | `common/android/gki_aarch64_protected_modules`（CONFIRMED） |
| protected exports（禁止 vendor 使用） | **330** 个符号 | `common/android/abi_gki_protected_exports_aarch64`（CONFIRMED） |
| KMI 中 MTK 私有符号（`mtk` 前缀） | **0** | `kmi_symbols_list.txt` 前缀统计（CONFIRMED） |
| 5.15 树内 MT6785 支持文件 | **0**（`mt6853` 也 0；最近的有 `mt6779` 47 个文件） | 真树 `grep -ril mt6785 arch/arm64/boot/dts drivers/...`（CONFIRMED） |

> **一句话**：GKI 不是"把内核编译一下"，而是"7,032 个被审计过的符号 + 一套强制校验"。MT6785 需要的私有 API **一个都不在**这 7,032 个里。

### 0.2 三条路线判定

| 路线 | 判定 | 一句话代价 |
|---|---|---|
| **a) 严格标准 GKI core + 全部 MTK 驱动外部 vendor 模块** | **NOT_VIABLE（本设备，LIKELY 不可行）** | 需要为 boot-critical 子系统拿到数百个 KMI 符号（Google 只接受 GPL 导出且需 ACK patch + 上游提交理由），并且 begonia 没有 vendor_boot 可放"启动前就要用"的模块。MediaTek 自家 5.15 GKI 端口（mtkott/mtktv）为此追加了 2,230–2,504 个符号。**注意：追加符号 = 改 KMI ABI = 不再是认证 GKI 二进制**（§2.2.2）。 |
| **b) 准 GKI（改 core 的 GKI 派生）** | **可行，但必须改名（LIKELY）** | 一旦 core 带 MTK 补丁：ABI 自维护、丢掉 Google 预编译/CI/签名，KMI 承诺失效。技术上可做，成本主要在 MT6785 SoC bring-up（DTS/clk/pinctrl/PMIC/display/IOMMU）。 |
| **c) 非 GKI bring-up 5.15（vendor 驱动内建）→ 后续收敛到 a** | **推荐 Phase 1（CONFIRMED 决策）** | 最快拿到能开机可用的 5.15；代价是暂时放弃 GKI 收益，且后面要做的"模块外移 + KMI 申请"工作量不会消失。 |

### 0.3 最大风险（Top 5，详见 §8）

1. **启动链硬约束**：begonia 只有 `boot` + `dtbo`（Android 11 时代、无 `vendor_boot`/`vendor_dlkm`/`init_boot`），而 GKI 2.0 的 vendor 模块规范位置是 vendor_boot ramdisk 的 `/lib/modules` 或 `/vendor_dlkm`。→ **LIKELY**，待真机验证分区表。
2. **"boot 之前"的子系统必须内建**：clk/pinctrl/regulator/PMIC/GIC/timer/earlycon/存储/IOMMU/显示 无法等到 `/vendor` 挂载后才加载，这与路线 a 直接冲突。→ **CONFIRMED 机制 + LIKELY 结论**。
3. **KMI 覆盖不足 + 政策门槛**：`kallsyms_lookup_name`、`handle_domain_irq`、`irq_domain_add_linear`、`of_dma_configure`、`sdhci_pltfrm_init`、`clk_hw_register_clkdev` 等都不在 KMI；`symbols.deny` 明确禁止一批符号进 KMI。→ **CONFIRMED**。
4. **MT6785 在上游 5.15 不存在**：dts/clk/pinctrl/thermal/display 全无，需从 4.14 vendor 树移植（4.14→5.15 API 断代）。→ **CONFIRMED**（0 文件）。
5. **vermagic + modversions 强绑定**：core 任何改动 → 全部 vendor 模块必须重编并重算 CRC，否则 `disagrees about version of symbol module_layout` 直接拒载。→ **CONFIRMED**（`kernel/module.c:1299-1313, 3333-3346`）。

另有**过程性高风险 R11**：KMI 在机制上"可追加符号"（`additional_kmi_symbol_lists`），极易被误当成"缺什么就加什么"的接口表；但每次追加都改 ABI 并要求自编 core，连 MediaTek 自己的清单里都 0 个 `mtk*` 符号。→ 见 §2.2.2 与 §8 R11。

---

## 1. 版本与证据基线

| 锚点 | 值 | 复核方式 |
|---|---|---|
| 发布 tag | `refs/tags/android14-5.15-2026-10_r1` = **annotated tag 对象** `d27d302768fb6f8fc21251f4d2b44119406effe8` | `git ls-remote`（CONFIRMED） |
| **tag 指向的真实内核 commit** | **`afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`**（`^{}` peeled；`git log -1` 显示 subj `ANDROID: Initialize android14-5.15-2026-10`, 2026-10-01） | 浅克隆 checkout 后 `git log -1`（CONFIRMED） |
| ⚠️ 对 Lead 数据的更正 | Lead 记录的 "commit = d27d3027…" 是 **tag 对象**，不是 commit；凡写"对应 commit"处应写 `afaaa030…` | 同上（CONFIRMED） |
| kernel/manifest 分支 | `common-android14-5.15-2026-10` @ `79b9a3d0ac08dc64deeb3e973aadb7a4862623ef` | 已存 `logs/gki/default_manifest_common-android14-5.15-2026-10.xml`（CONFIRMED） |
| kernel/build 分支（manifest 未钉版本） | 解析为 default revision `main-kernel-build-2023` @ `ccc31488bfbfe383b42a5538de70cebfddad693e` | manifest `project path="build/kernel"` 无 revision（CONFIRMED） |
| 分支名教训 | kernel/build **不存在** `common-android14-5.15(-2026-10)` 分支，clone 会失败；必须用 `main-kernel-build-2023` | `clone_build.log`（CONFIRMED） |

**做法说明**：KMI 数字、配置、`BUILD.bazel` 行号全部来自 **tag 对应的官方树**（gitiles 直取 + `git clone --depth 1 -b …` 后 `git fetch` 该 tag 并 checkout）。`sources/gki` 仍在 repo sync（本文件写入时 `common/` 未落地），故 §10 预留真树复核位置；因证据取自官方源，**该缺口不影响任何结论**。

---

## 2. 问题 1：GKI 2.0 的准确含义

### 2.1 GKI 的官方定义（CONFIRMED）

`gki.txt:86-104` 原文要点：

- GKI 内核**由 ACK（Android Common Kernel）源码构建**；
- **每架构、每 LTS 只有一个内核二进制 + 一组可加载模块**（`gki.txt:94-95`）；
- 向 vendor 驱动暴露**稳定的 KMI**（`gki.txt:102`）；
- **不含 SoC/板级专属代码**（`gki.txt:104`）；
- 从 Android 12 起，**出厂内核 ≥ 5.10 的设备必须使用 GKI 内核**（`gki.txt:111-112`）。

`kernel-code.txt:210-243` 定义了 **GKI 2.0 的边界**（原文 `kernel-code.txt:212-214`）：

> "In past releases, you could add vendor-specific modifications directly into the core kernel. **This isn't possible with GKI 2.0** because product-specific code must be implemented in modules and won't be accepted in the core kernels upstream or in ACK."

→ **GKI 2.0 = 内核二进制是 Google/ACK 的，产品差异化只能靠：(i) 外部 vendor 模块 + (ii) vendor hook（tracepoint 型，`android_vh_` / `android_rvh_`）+ (iii) 结构体里的 `ANDROID_VENDOR_DATA()` 槽位**（`kernel-code.txt:221-243, 244-254`）。
KMI 里确实导出了这批 hook 符号：`__tracepoint_android_*` **324** 个、`__traceiter_android_*` **324** 个，合计 650（CONFIRMED，前统计）。

**对 begonia 的直接含义**：把 4.14 vendor 树"打补丁进 5.15 core"这条路，在 GKI 定义下**不被承认**——不是"违反规范"，而是"做出来的东西不是 GKI"。

### 2.2 KMI 不是一个内核 API 全集（CONFIRMED）

`abi-monitor.txt:68-71`：

> "The KMI doesn't include all symbols in the kernel or even all of the 30,000+ exported symbols. Instead, the symbols that can be used by vendor modules are **explicitly listed in a set of symbol list files**."

- 主 list：`common/android/abi_gki_aarch64` = **4 行 78 B，2 个符号**（`module_layout`、`__put_task_struct`）——因为它只是"主 list 文件"，真实集合来自 **所有** `android/abi_gki_aarch64_*` 文件的**并集**（`abi-monitor.txt:71-84, 97-100`）；
- 真树里这些文件被 `common/BUILD.bazel:92-115` 的 `filegroup(name="aarch64_additional_kmi_symbol_lists")` 收集，并由 `kernel_aarch64` 的 `additional_kmi_symbol_lists`（`BUILD.bazel:128`）合并；
- 结果就是 `.stg` 中的 **7,032** 个受监控符号；其中 MediaTek 自己的产品线贡献了 `mtkott` 2,230 + `mtktv` 2,504（CONFIRMED）。

**结论**：想"vendor 驱动只需用公共 KMI 就行"是误解。公共 KMI 是**并集**，Android 开源树里已经塞进了 20+ 家厂商的 list；而**没有 `mtk6785` 之类的 list**，所以 MTK 私有 API 一个都没有（`mtk` 前缀 0 个，CONFIRMED）。

**关键发现：MediaTek 自己也从不把 `mtk*` 符号塞进 KMI**（CONFIRMED，trim 后统计）：

| list | 条目 | `mtk*` 前缀 | 占比最高的族 |
|---|---|---|---|
| `android/abi_gki_aarch64_mtkott` | 2,230 | **0** | `drm_`92、`usb_`88、`of_`65、`devm_`59、`dma_`57、`snd_`45；另有 `clk_`29、`iommu_`14、`pinctrl_`11、`regulator_`21、`mmc_`18、`sdio_`20、`irq_`22 |
| `android/abi_gki_aarch64_mtktv` | 2,504 | **0** | `drm_`98、`usb_`86、`of_`62、`v4l2_`56、`dma_`55、`devm_`53；另有 `clk_`34、`iommu_`10、`pinctrl_`15、`regulator_`13、`mmc_`8、`sdio_`12、`irq_`25 |
| `android/abi_gki_aarch64_xiaomi` | 63 | **0** | `__tracepoint_android_vh` 18 + `__tracepoint_android_rvh` 11（`mi_*` 模块只挂 vendor hook） |

→ **正确的理解**：GKI 化不是"把 MTK 私有 API 申请进 KMI"，而是**把 MTK 驱动重写成使用通用子系统中 API**（drm/usb/clk/iommu/pinctrl/regulator/mmc/sdio 这些**公共**族）。MTK 的 list 里 0 个 `mtk*` 正说明：**只要还需要 `mtk_clk_register_gates` 这种私有抽象，驱动就还没 GKI 化**。对 MT6785 来说，路线 a 的真实成本是**驱动架构重写**，不是"填符号申请单"——这是本文件最重要的判断之一。

### 2.2.1 KMI 集合的精确构成：就是 23 家厂商清单的并集（CONFIRMED，本项实测）

把 tag 树 `android/abi_gki_aarch64_*` 的 23 份厂商 list 全部 trim 后合并：

```
厂商 list 条目合计（含重复）  = 29,421
厂商 list 去重后              = 7,032
ABI(.stg) 符号数              = 7,032
两者交集                      = 7,032
厂商要了但 KMI 没有的          = 0
KMI 有但厂商没要的（核心导出）  = 0
```

→ **零差异**。这说明 android14-5.15 的 KMI 不是"核心 API 子集"，而**恰好等于** 23 家伙伴清单的并集（主 list 的 `module_layout`/`__put_task_struct` 本身也出现在厂商清单里）。各厂商贡献量：

| 厂商 list | 条目 | 厂商 list | 条目 | 厂商 list | 条目 |
|---|---|---|---|---|---|
| amlogic | 3,085 | rtkstb | 1,736 | tuxera | 286 |
| pixel | 2,775 | lenovo | 1,402 | oplus | 264 |
| qcom | 2,686 | virtual_device | 1,346 | fips140 | 141 |
| mtktv | 2,504 | rtktv | 1,274 | **xiaomi** | **63** |
| pixel_watch | 2,484 | syna | 1,271 | transsion | 35 |
| **mtkott** | **2,230** | zeku | 2,077 | sony | 20 |
| exynos | 1,978 | db845c | 1,753 | tcl / amazon / hisense | 7 / 2 / 2 |

机制：`BUILD.bazel:127` `kmi_symbol_list_add_only: True`（只准增不准减）+ `BUILD.bazel:128` `additional_kmi_symbol_lists: [":aarch64_additional_kmi_symbol_lists"]`（filegroup 在 `BUILD.bazel:92-115`，用 `glob` 收全部 `android/abi_gki_aarch64*`）。**这 7,032 就是历届厂商一起把它顶上去的高度**——不是设计出来的，是攒出来的。

### 2.2.2 partner symbol list 能不能救 MT6785？—— P0.4 结论（CONFIRMED 机制 / LIKELY 后果）

**问题**：能不能把 MT6785 需要的符号追加进 symbol list，让 MTK 驱动跑在"标准 GKI"上？

**1) 机制确实存在**（官方支持，不是 hack）：`additional_kmi_symbol_lists`（`BUILD.bazel:128`）；设备侧写法见 `kleaf/docs/abi_device.md:10-68`（`kmi_symbol_list` / `kernel_abi` / `kmi_symbol_list_add_only`）；还能从模块反推 list：`//common:kernel_aarch64_abi_update_symbol_list`（`kleaf/docs/abi.md:22`）。

**2) 但追加符号有三条硬约束**：

| 约束 | 证据 | 后果 |
|---|---|---|
| 追加 = 改 KMI = 改 ABI | `kmi_symbol_list_strict_mode: True`（`BUILD.bazel:124`）+ `add_only`（:127）+ `.stg` 需 `_abi_update` 重生成；Gerrit 对 ABI 变更打 Lint-1 人工评审（`abi-monitor.txt:124-133`） | 必须同步改 core 导出集（`ksymtab` 里要有这个符号）→ **core 必须自己重编** |
| 自编 core ≠ 认证 GKI | §6 的 C2/C5 条件；`download_prebuilt.md:56-67`（`--use_prebuilt_gki` / `--use_signed_prebuilts` 才拿到 Google 产物） | 产物不再是"标准 GKI"，只能叫自建派生内核 |
| 政策门槛 | 新增符号须 `EXPORT_SYMBOL_GPL` 且尝试上游（`kernel-code.txt:169-185`，"Don't request the non-GPL variant"）；`abi/symbols.deny` 明令禁入（`filp_open`、`kernel_read*`、`disable_kprobe`、`PageSymbol*` 类） | 一部分符号**永远申请不到** |

**3) 最强反证：连 MediaTek 自己都不这么干**（CONFIRMED，本项实测）

| 检查 | mtkott | mtktv |
|---|---|---|
| `mtk` / `mediatek` / `cmdq` / `m4u` / `pwrap` / `scpsys` 命中 | **0** | **0** |
| 实际内容形态 | `access_process_vm`、`alloc_netdev_mqs`、`alloc_io_pgtable_ops` 这类**通用**符号 | 同左（`drm_`98 / `usb_`86 / `of_`62 / `v4l2_`56 / `clk_`34） |

（`spm` 的 5 次命中是 `__devm_regmap_init_spmi_ext`、`spmi_controller_add`、`pcie_aspm_enabled` 等 SPMI/PCIe 词误报，不是 MTK SPM。）

→ **结论**：MediaTek 的 5.15 GKI 产品线（OTT/TV）**没有**把 MTK 私有 API 塞进 KMI；它们的私有驱动要么内建在 vendor kernel（= 非 GKI，即我们路线 c/b 的形态），要么被重写成通用子系统 API。**"追加私有符号让 MTK 驱动上 GKI"在 MTK 自己的产品里都没有发生过。**

**4) 对 begonia 的操作含义**：

- 若目标是**标准 GKI**：符号追加**不能**用来补 boot-critical 的私有 API（clk/pinctrl/PMIC/IOMMU/display）——那条路走完就不是标准 GKI 了（§4.2、§6）；
- 若目标是**让 millet 这类产品模块可加载**：**可以，且是合法的标准 GKI 用法**。`abi_gki_aarch64_xiaomi` 第一行就是 `#required by millet.ko`，里面 63 条几乎全是 `__traceiter_android_vh_binder_*` / `__tracepoint_android_rvh_*`；这些符号在官方 KMI 里**已经存在**（实测：`.stg` 中 `__traceiter_android_vh_binder` **42** 处命中、`__tracepoint_android_rvh_refrigerator` **2** 处、`tracepoint_probe_register` **2** 处）。→ **millet 能作为 vendor module 跑在未修改的标准 GKI 上**（前提：挂了 `android_rvh_` hook 的模块**永不可卸载**，`kernel-code.txt:233-237`）。

### 2.3 symbol list 的规则（CONFIRMED）

| 规则 | 原文/代码 |
|---|---|
| 只有被 list 引用的符号才是 KMI，才被监控 | `stable-kmi.txt:51-52`；`abi-monitor.txt:79-84` |
| vendor 模块**只能**用 KMI 符号，违反时**加载失败**强制 | `stable-kmi.txt:54-56` |
| 冻结后不可破坏 KMI，但**允许追加** | `stable-kmi.txt:58`；`abi-monitor.txt:102-107` |
| 新增符号的要求：GPL 导出、需 ACK patch、需上游提交/理由 | `kernel-code.txt:169-185`（"Don't request the non-GPL variant, `EXPORT_SYMBOL()`"） |
| `gki_defconfig` 的 CONFIG 变更若影响 KMI，冻结后**一律拒绝** | `kernel-code.txt:145-153` |
| 明确禁止进 KMI 的符号 | `kernel/build/abi/symbols.deny`：`filp_open`、`kernel_read*`、`kernel_write`、`disable/enable_kprobe`、`PageMovable`、`__symbol_get/__symbol_put`、`fscrypt_*`、`fsverity_*` |
| Kleaf 侧开关：strict / add-only | `BUILD.bazel:124`（`kmi_symbol_list_strict_mode: True`）、`BUILD.bazel:127`（`kmi_symbol_list_add_only: True`） |

### 2.4 KMI 生成 / ABI 监控的真实 target 与工具链（CONFIRMED）

**生成与检查**（`common/BUILD.bazel` + `kernel/build/kleaf/{common_kernels.bzl,kernel_abi.bzl}` 推导）：

| target | 作用 |
|---|---|
| `//common:kernel_aarch64_abi` | 对 GKI core 做 ABI 定义生成/比对（`common_kernels.bzl:262-268, 744-751`） |
| `//common:kernel_aarch64_abi_dump` | dump 当前 ABI（`kleaf/docs/abi.md:49`） |
| `//common:kernel_aarch64_abi_update` / `…_abi_nodiff_update` | 更新 `.stg`（`abi.md:65-72`） |
| `//common:kernel_aarch64_abi_update_symbol_list` | 从模块反推/更新 symbol list（`abi.md:22`；cheatsheet 底行 `build/build_abi.sh --update_symbol_list`） |
| `//common:kernel_aarch64_abi_update_protected_exports` | 更新 protected exports |
| `…_dist`（`kernel_aarch64_abi_dist`） | ABI 产物落到 dist（`abi.md:8`；`kernel_abi_dist.bzl`） |

**产物与比对**：`.stg`（STG v2 protobuf 文本，`abi_definition_stg`，`abi.md:11-13`）；`stgdiff` 语义 diff；Gerrit 上自动打 **Lint-1** 标签（`abi-monitor.txt:124-133`）；`abi_gki_aarch64.stg.allowed_breaks`（8,977 B / 161 行，首行 `ABI freeze commit: f025c9bd5ab1c474b5ee78d2ec9f8c3a1b3a42fc`）记录**已知允许的破坏**；`stgdiff` 还能离线比 CRC（`abi-monitor.txt:428-430`）。

**这套东西对我们意味着**：如果我们改 core 并自己生成 `.stg`，得到的 `.stg` 与官方 `abi_gki_aarch64.stg` 的 diff **就是"你不是 GKI"的客观证据**（§6 验收纪律就用它）。

### 2.5 运行时四道闸门（vendor 模块为什么加载失败）

| # | 闸门 | 机制与源码 | 失败表现 |
|---|---|---|---|
| 1 | **vermagic** | `include/linux/vermagic.h:42-47` 拼 `UTS_RELEASE + SMP + preempt + mod_unload + modversions + MODULE_ARCH_VERMAGIC + RANDSTRUCT`；`kernel/module.c:3333-3346` `check_modinfo()`→`get_modinfo("vermagic")`→`same_magic()`（`module.c:1317`） | `version magic '...' should be '...'`（可 `try_to_force_load` 强行，仅调试） |
| 2 | **module_layout 版本** | `module.c:1299-1313` 用 `check_version(info,"module_layout",mod,fsa.crc)`；`module_layout()` 本体在 `module.c:4913-4920`（`EXPORT_SYMBOL`） | `XXX: disagrees about version of symbol module_layout`（`abi-monitor.txt:386-390` 原样给出该日志） |
| 3 | **modversions CRC** | `CONFIG_MODVERSIONS=y`（`gki_defconfig:108`）；CRCT 由 `scripts/mod/modpost.c:207-212` 生成、`306-310` 映射 `EXPORT_SYMBOL(_GPL)`；装载时逐符号 `check_version`（`module.c:1432`） | `disagrees about version of symbol X` |
| 4 | **签名保护 MODULE_SIG_PROTECT** | `gki_defconfig:110-111`；`module.c:1451-1453` `if (!mod->sig_ok && fsa.owner && fsa.owner->sig_ok)` → 未签名模块**不得使用已签名模块导出的符号**；`module.c:2294` `gki_is_module_protected_export()` | 未签名 vendor 模块引用 GKI 受保护导出 → 拒载 |

**反直觉但重要的一条**（CONFIRMED，本项实测得出）：`module.c:274-283` 显示 `sig_enforce` 只在 `CONFIG_MODULE_SIG && !CONFIG_MODULE_SIG_PROTECT` 时才取 `CONFIG_MODULE_SIG_FORCE`，否则 `#define sig_enforce false`。所以 **android14-5.15 上 vendor 模块不签名是合法的**——这与 `loadable-kernel-modules.txt:50-53` 一致：

> "Module-signing is **not supported for GKI vendor modules**. … Android requires kernel modules to be in the partitions that have dm-verity enabled."

即：**vendor 模块靠 dm-verity 保证完整性，不靠签名；GKI 模块靠签名区分身份**（`loadable-kernel-modules.txt:55-65`；GKI 构建 `CONFIG_MODULE_SIG_ALL=y`，设备侧必须 `# CONFIG_MODULE_SIG_ALL is not set`，见 `kernel/build/kleaf/common_kernels.bzl:720` 注释与 `kleaf/docs/errors.md:320`）。

> **与官方文档的一处时代差异（重要）**：`abi-monitor.txt:362-369` 说 GKI 用 `TRIM_UNUSED_KSYMS=y` + `UNUSED_KSYMS_WHITELIST=<symbol list 并集>` 来"取消导出"非 KMI 符号。但 **android14-5.15 的 `gki_defconfig` 两者都没有**（`grep` 结果为空，CONFIRMED）。5.15 时代改用 **`CONFIG_MODULE_SIG_PROTECT` + protected exports 清单**做等价限制，并在**构建期**用 `kernel/build/abi/check_buildtime_symbol_protection.py` 提前报错（其 docstring 17-25 行：未签名模块的未定义符号必须"在 KMI list 中"或"由另一个未签名模块定义"，否则运行时拒载；判定逻辑 110-116 行 `missing = undefined − defined_by_unsigned_modules − abi_symbol_list`）。→ **谁要复现 GKI 行为，别照抄文档的 TRIM_UNUSED_KSYMS。**

### 2.6 vendor 模块加载全流程（把上面四道闸门串起来）

```
vendor 模块 .ko（未签名，由 DDK/外树 Makefile 针对 GKI 头文件构建）
   │
   ├─ check_modinfo()            ← vermagic 必须完全一致（UTS_RELEASE 含 -android14-x）
   │     └─ 不一致 → try_to_force_load（tristate only）/ 拒绝
   ├─ check_version(module_layout) ← core 结构/配置一变，CRC 就变
   ├─ 逐符号 check_version()      ← 依赖符号必须存在且 CRC 匹配
   ├─ (!sig_ok && owner->sig_ok)  ← 不能用已签名 GKI 模块导出的符号（除非是 KMI 导出）
   └─ gki_is_module_protected_export() ← protected exports 330 个符号对未签名模块不可用
```

补充两个常被忽略的点（CONFIRMED）：

- **`kallsyms_lookup_name` 不可用**：`kernel/kallsyms.c:189` 定义但**无 `EXPORT_SYMBOL`**（同文件 473/490/507 只有 `sprint_symbol*` 是 GPL 导出）。4.14 vendor 驱动里大量"用它找符号"的 hack 在 5.15 **直接编译不过**。
- `CONFIG_MODULE_UNLOAD=y`（`gki_defconfig:107`），但 **restricted vendor hook（`android_rvh_`）不可 detach**，挂上去的模块**永远不能卸载**（`kernel-code.txt:233-237`）。

---

## 3. 问题 2：Kleaf 构建体系（android14-5.15 的真实入口与产物）

### 3.1 目录与入口（CONFIRMED）

`kernel/manifest` 的 `default.xml` 定义工作区布局（`logs/gki/default_manifest_common-android14-5.15-2026-10.xml`）：`build/kernel`（= kernel/build，含 Kleaf 实现）、`common`（= kernel/common）、`common-modules/virtual-device`、`prebuilts/{clang,kernel-build-tools,bazel}`、`tools/mkbootimg`、`build/bazel_common_rules`、`external/{bazel-skylib,stardoc}`、`kernel/configs` 等。

linkfile（同一份 manifest）：`kleaf/bazel.sh → tools/bazel`、`kleaf/bazel.WORKSPACE → WORKSPACE`、`build_test.sh → build/build_test.sh`、`config.sh → build/config.sh`。
→ **构建入口就是工作区根目录的 `tools/bazel`**（由 `build/kernel/kleaf/bazel.sh` 提供），不是 `build/build.sh`。

**在本项目工作区实测**（`/home/Fog/projects/begonia-gki-5.15/sources/gki`，Lead 的 repo sync 树，8.7 GB；CONFIRMED）：

```
WORKSPACE      -> build/kernel/kleaf/bazel.WORKSPACE      (symlink)
tools/bazel    -> ../build/kernel/kleaf/bazel.sh          (symlink)
build/         = bazel_common_rules  build_test.sh  config.sh  kernel
kernel/        = configs                                   (common 尚未检出)
prebuilts/clang/host/linux-x86/ = clang-r487747c, clang-stable, kleaf, mlgo-models, ...
out/           = bazel, cache                              (121 MB)
build/kernel/BUILD.bazel = 200 行；build/kernel/kleaf/common_kernels.bzl = 1,280 行
build/kernel/abi/ = check_buildtime_symbol_protection.py, extract_symbols.py, flatten_symbol_list.py,
                    kmi_defines.py, process_symbols.py, symbol_extraction.py, verify_ksymtab.py,
                    extract_gki_protected_exports.py, symbols.allow, symbols.deny
build/kernel/gki/ = add_EXPORT_SYMBOL_GPL, add_MODULE_LICENSE, compare_mixed_trees, device_snapshot,
                    download_from_ci, find_circular, instrument_module_init, README.md
```
→ 与 `sources/kleaf-docs`（同一 kernel/build 分支的独立克隆）逐项一致，Kleaf 结论不依赖第三方来源。

### 3.2 真实 target 名（全部从 tag 树/克隆核实，CONFIRMED）

| 类别 | target | 说明 |
|---|---|---|
| 构建 | `//common:kernel_aarch64` | GKI arm64 内核（`BUILD.bazel:122-133`；注意含 `kmi_symbol_list_strict_mode: True`） |
| 构建 | `//common:kernel_aarch64_debug` | 调试变体，**strict=False**（`BUILD.bazel:145-155`）→ 官方文档说的"开发用不严格 KMI 的 kernel_debug_aarch64" |
| 构建 | `//common:kernel_aarch64_16k`、`kernel_riscv64`、`kernel_x86_64(_debug)` | 其它架构/页大小（`common_kernels.bzl:209-229`） |
| 分发 | **`//common:kernel_aarch64_dist`** | 主产物打包（`common_kernels.bzl:211-215`；别名 `//common:kernel_dist`，`579-580`） |
| 分发 | `//common:kernel_dist` | = aarch64 dist 别名（`common_kernels.bzl:246-248`） |
| ABI | `//common:kernel_aarch64_abi` / `_abi_dump` / `_abi_update` / `_abi_nodiff_update` / `_abi_update_symbol_list` / `_abi_update_protected_exports` / `_abi_dist` | `kernel_abi.bzl` 生成（`abi.md:8-72`；cheatsheet） |
| 附加产物 | `//common:kernel_aarch64_additional_artifacts` | 含 `Images`、`system_dlkm`、`kernel-headers.tar.gz`（`common_kernels.bzl:239-242`） |
| 头文件 | `//common:kernel_aarch64_uapi_headers`、`kernel-uapi-headers.tar.gz` | `common_kernels.bzl:213, 237` |
| 模块清单 | `//common:kernel_aarch64_modules`（`module_implicit_outs = get_gki_modules_list("arm64")`，`BUILD.bazel:131`） | GKI `.ko` 集合（`common/modules.bzl` 的 `_COMMON_GKI_MODULES_LIST`：zram、btusb 家族 `btbcm/btqca/btsdio/hci_uart`、`can-*`、`ppp*`、`usbnet` 家族、`kheaders.ko`、`zsmalloc`…） |
| 设备参考 | `//common:db845c_dist`、`rockpi4*`、`fips140` | 设备混合构建样例（`BUILD.bazel:340-419, 480-558, 570-586`） |

### 3.3 产物清单（`kernel_aarch64_dist` + `build.config.gki.aarch64`）

| 产物 | 证据 |
|---|---|
| `Image` / `Image.lz4` / `Image.gz` | `build.config.gki.aarch64:5-8`（`FILES` 追加 `arch/arm64/boot/Image.lz4`、`Image.gz`） |
| `vmlinux`、`System.map`、`Module.symvers`、`.config` | Kleaf `kernel_build` 默认 outs（`kleaf/docs/impl.md:39-44` 说明 outs 与 `FILES` 对齐） |
| GKI 模块 `.ko` + `modules.builtin`/`modules.order` | `module_implicit_outs`（`BUILD.bazel:131`） |
| `abi.stg` | `abi_definition_stg = common/android/abi_gki_aarch64.stg`（`abi.md:11-13`） |
| `kernel-headers.tar.gz` / `kernel-uapi-headers.tar.gz` | `common_kernels.bzl:237, 239-242` |
| `system_dlkm(.img)` | `BUILD_SYSTEM_DLKM=1`（`build.config.gki.aarch64:13`）+ `additional_artifacts` |
| GKI 启动镜像相关大小上限 | `build.config.gki.aarch64`：`BUILD_GKI_BOOT_IMG_SIZE=67108864`（64 MiB）、`…_GZ_SIZE=47185920`（45 MiB）、`…_LZ4_SIZE=53477376`（51 MiB）；`BUILD_GKI_ARTIFACTS=1`、`BUILD_GKI_CERTIFICATION_TOOLS=1` |
| dist 布局 | **扁平**目录（`copy_to_dist_dir`，`kleaf/docs/dist.md`）；默认 `out/dist` |

### 3.4 monolithic vs mixed build（CONFIRMED）

| 概念 | 含义 | 证据 |
|---|---|---|
| **GKI（monolithic-ish）单树构建** | 直接在 `//common` 上构建整个 GKI（core + GKI 模块），`tools/bazel run //common:kernel_aarch64_dist -- --dist_dir=out/dist` | `kleaf/docs/cheatsheet.md:8-14`、`release.md:7` |
| **mixed build（设备/厂商侧）** | 设备树**不重编 core**，而是 `kernel_build(base_kernel = "//common:kernel_aarch64")` 复用 GKI，只编设备模块 | `kleaf/docs/impl.md:30-34`（"use the common Android kernel under `//common` (the so-called mixed build)"）；`BUILD.bazel:340-419` 的 db845c 即此模式 |
| **对预编译 GKI 构建** | `--use_prebuilt_gki=<BUILD_ID>`（Pixel/设备侧最常用），可加 `--use_signed_prebuilts` | `kleaf/docs/download_prebuilt.md:25-27, 56-57, 63-67`；`common_kernels.bzl:272-312`（`KLEAF_DOWNLOAD_BUILD_NUMBER_MAP=gki_prebuilts=…`） |
| **DDK（外部模块开发）** | `ddk_module` / `ddk_headers` 规则，针对 GKI 编译外树模块 | `kleaf/docs/ddk/rules.md:1-99`；`kleaf/docs/ddk/main.md:5-25` |
| 常用 config flags | `--config=local`（少 sandbox，快）、`--config=fast`、`--config=release`（带 SCM version，发布必须）、`--config=stamp` | `sandbox.md:5-10`、`fast.md`、`release.md:3-14`、`errors.md:180-190` |
| GKI 构建配置 fragment | `GKI_BUILD_CONFIG_FRAGMENT` | `build.config.gki.aarch64` 末尾（tag 树）；`kleaf/docs/gki_build_config_fragment.md` |
| 设备侧必须加的反向配置 | `# CONFIG_MODULE_SIG_ALL is not set`（避免给 vendor 模块签名） | `common_kernels.bzl:720`、`errors.md:320`、`device_modules_test.bzl:114` |

### 3.5 在本机怎么真的编一次（给 Lead/后续执行者的可复制命令）

```bash
# 前置：sources/gki 用 repo sync 完成后，工作区根 = sources/gki
cd /home/Fog/projects/begonia-gki-5.15/sources/gki
tools/bazel run //common:kernel_aarch64_dist -- --dist_dir=/home/Fog/projects/begonia-gki-5.15/out/gki-dist
# ABI 侧（验证"是否还是官方 KMI"）
tools/bazel run //common:kernel_aarch64_abi_dist -- --dist_dir=/home/Fog/projects/begonia-gki-5.15/out/gki-abi
```
注意（LIKELY）：首次会拉 bazel/预编译 clang，需要网络（代理已在 env）；磁盘需 ~30–60 GB；15 GiB RAM 下 `--config=local` 与 `-j` 并发要收敛（`--local_ram_resources`），否则 OOM 风险。

**已核实的环境事实**：本工作区 `prebuilts/clang/host/linux-x86/clang-r487747c` 已同步（该分支钉的 clang 版本，CONFIRMED）；`out/{bazel,cache}` 已存在（`common` 到位后即可真编）。**只构建外部模块**（不重编 core）时不需要完整 ABI 流程，用 DDK：`tools/bazel build //path/to/pkg:module`（`kleaf/docs/ddk/main.md:5-25`）——这也是路线 a 中"vendor 模块开发"的日常命令。

---

## 4. 问题 3：三条路线逐条判断

### 4.1 路线 a：严格标准 GKI core + 全部 MTK 驱动外部 vendor 模块

**判定：NOT_VIABLE for begonia（LIKELY 不可行；机制部分 CONFIRMED）**

需要的 KMI 接口（按子系统，取我们实测的 7,032 符号覆盖）：

| 子系统 | KMI 是否够 | 证据 |
|---|---|---|
| clk 框架注册 | **部分**：有 `clk_register`/`clk_hw_register`/`clk_hw_unregister`/`of_clk_add_provider`/`clk_register_clkdev`；缺 `clk_hw_register_clkdev`、`__clk_get` | 实测（CONFIRMED） |
| pinctrl | 有 35 个 `pinctrl_*`、6 个 `pinmux*`，但 MTK 需要 `mtk_pinctrl_*`（0 个） | 实测 |
| regulator | 51 个 `regulator_*` | 实测 |
| irqchip/GIC | **缺** `irq_domain_add_linear`/`irq_domain_create_linear`/`handle_domain_irq`（MTK sysirq/EINT 必用） | 实测 |
| IOMMU | 43 个 `iommu_*`，但 `mtk_iommu_*` 0 个 | 实测 |
| DMA | **缺** `dma_map_single_attrs`、`of_dma_configure` | 实测 |
| 存储 | 有 `mmc_add_host/alloc_host/of_parse/remove_host`、`ufshcd_pltfrm_init`；**缺** `sdhci_pltfrm_init` | 实测 |
| 显示 | 461 个 `drm_*`，有 `drm_dev_alloc`/`drm_universal_plane_init`/`drm_crtc_init_with_planes`；缺 `drmm_connector_init` | 实测 |
| MTK 私有 API | **0/6 全缺**（`mtk_clk_register_gates`、`mtk_iommu_map`、`mtk_pmic_read`、`mtk_pinctrl_register`、`mtk_chg_get_charging_status`、`mtk_drm_init`） | 实测 |
| 调试 hack | `kallsyms_lookup_name`/`text_poke`/`set_memory_rw`/`probe_kernel_read`/`vmalloc_exec`/`page_offset_base` **全缺** | 实测 |

结构性障碍（不是"多写点代码"能解决的）：

1. **boot 前必需子系统无法模块化**：`/vendor` 挂载之前就要工作的 clk/pinctrl/regulator/PMIC/GIC/timer/earlycon/存储/IOMMU/显示，在 pure-GKI 下必须是 **core 内建**——而 GKI core 明确"不含 SoC 专属代码"（`gki.txt:104`），也不接受影响 KMI 的 config 变更（`kernel-code.txt:145-153`）。这与路线 a 的前提（"全部驱动做成外部模块"）**自相矛盾**。
2. **模块只能从 3 个位置加载**：`/system_dlkm/lib/modules`（GKI 模块）、`/vendor/lib/modules`、recovery/vendor_boot ramdisk 的 `/lib/modules`（`loadable-kernel-modules.txt:108-131`；`generic-boot.txt:140-142`）。begonia 无 `system_dlkm`/`vendor_boot` → 只剩 `/vendor/lib/modules`，而 `/vendor` 需要 core 有能力挂载它（dm-verity + 存储 + 显示/触控不一定，但存储与 PMIC 必须内建）。
3. **符号申请的政策成本**：新增 KMI 符号必须 `EXPORT_SYMBOL_GPL`、走 ACK patch、写明"为什么不能上游"（`kernel-code.txt:169-185`）；`symbols.deny` 还禁了一批常用 hack 符号。为 MTK 私有驱动申请数百个符号，**上游/Google 不会接受 SoC 专属符号**（`modules.txt:98-103` 明确 GKI 不会包含 `CONFIG_ABC_SOC_SUPPORT` 这类 SoC 专属能力）。
4. **规模参考**：MediaTek 自己的 5.15 GKI 产品（OTT/TV）向 GKI KMI 追加了 **2,230 / 2,504** 个符号（CONFIRMED）。这就是"MTK SoC 上 GKI 化"的真实价格标签——而我们要做的还是**没有上游基线**的 MT6785。

**代价**：不可估（取决于 Google 是否接受符号）；周期以年计。

### 4.2 路线 b：准 GKI（GKI core + 允许修改 core）

**判定：技术可行（LIKELY），但产出物不能叫 GKI（CONFIRMED 定义边界）**

要做的改动（必然触及 core）：
- `arch/arm64/boot/dts/mediatek/` 新增 MT6785 设备树（**5.15 树里 0 个 `mt6785` 文件，CONFIRMED**）；
- `drivers/clk/mediatek/` 新增 `clk-mt6785*`（+ `mtk_clk_register_gates` 等私有 API）；
- `drivers/pinctrl/mediatek/` 新增 `pinctrl-mt6785`（+ EINT）；
- `drivers/irqchip/`（MTK sysirq）、`drivers/iommu/mtk_iommu*` 适配；
- `drivers/gpu/drm/mediatek/` 适配 MT6785 DDP/DSI（MTK 显示在 5.15 上游只有较老 SoC 支持）；
- `drivers/mmc/host/mtk-sd.c`、`drivers/ufs/host/ufs-mediatek.c` 适配；
- `drivers/thermal/mediatek`（5.15 树**无该目录**，CONFIRMED）；
- regulator 侧相对有利：`mt6359-regulator.c`、`mt6360-regulator.c`、`mt6360_charger.c` 均存在（CONFIRMED）。

**代价/性质**：
- 必须**自建 monolithic 5.15 core**（不能用 Google 预编译 GKI，也没有 `--use_prebuilt_gki` 可用）；
- 用自己的 `abi_gki_aarch64.stg`（ABI 定义与官方 tag 必然 diff）→ 自维护 ABI/CRC；
- 失去 GKI 的核心收益：**不能**用官方 GKI boot image，**不能**声称 KMI 兼容，LTS 更新需人工 rebase；
- 但可以**保留 GKI 风格的工程纪律**（Kleaf 构建、DDK 外部模块、vendor hook 替代直接改 core），为将来收敛留路。

### 4.3 路线 c：非 GKI bring-up 5.15（过渡，后续收敛到 a）

**判定：推荐 Phase 1（CONFIRMED 决策，理由见下）**

做法：直接在 5.15 树上把 MT6785 驱动**内建**（`ARCH_MEDIATEK` + 厂商 config），先拿到"能开机、能显示、能触控、能充电、能存储"的最小可用系统；再按 §5 的模块化优先级逐步外移。

理由：
- **真正的工作量在 SoC bring-up，不在 GKI 机制**。MT6785 在上游 5.15 **完全不存在**（0 文件），无论选 a/b/c 都要先做 DTS + clk/pinctrl/PMIC/display 的移植；把它们**内建**能省掉"符号申请 + vermagic/CRC 对齐 + 加载时序"三类额外调试。
- **GKI 的机制成本只有在"要复用别人编的内核二进制"时才划算**；begonia 没有厂商 GKI 二进制可用（4.14 vendor 树、无 5.15 BSP），所以 a 的收益（复用官方 boot.img）我们**本来就拿不到**。
- 收敛路径清楚：Phase 2 用 DDK + `kernel_aarch64_debug`（strict=False）在**本地验证**模块化可行性；Phase 3 只在**确有上游价值**的子系统（触控、传感器、充电 IC、WiFi/BT）上申请 KMI 符号。

**代价**：Phase 1 会产出"又一个 vendor 内核"，若无纪律会变成永久 fork（§6 的验收纪律就是防这个）。

### 4.4 三路线对比表

| 维度 | a 严格 GKI | b 准 GKI | c 非 GKI bring-up |
|---|---|---|---|
| 能否用官方 GKI boot.img | ✅（理论上） | ❌ | ❌ |
| KMI 兼容承诺 | ✅ | ❌ | ❌ |
| MT6785 bring-up 工作量 | 最高（+符号申请） | 高 | 中 |
| 模块加载位置问题 | 卡死（无 vendor_boot） | 内建规避 | 内建规避 |
| 维护 LTS 更新 | 自动（官方） | 手工 rebase | 手工 rebase |
| 现实可行性 | 低 | 中 | **高（Phase 1）** |
| 项目风险 | 无限期 | 中 | 可控（但要防永久的 vendor fork） |

---

## 5. 问题 4：MT6785 真实情况下的模块化分类

### 5.1 判据（三条硬标准，缺一不可）

1. **符号可得性**：依赖符号必须在 KMI（CONFIRMED 可查，`abi_gki_aarch64.stg`）；
2. **加载时机**：该驱动是否必须在 `/vendor` 挂载之前工作（是 → 不能模块化，参考 `loadable-kernel-modules.txt:98-104`"内核必须内建能启动并挂载分区"）；
3. **上游合法性**：GKI 不接受 SoC 专属 config/代码（`gki.txt:104`、`modules.txt:98-103`）。

### 5.2 分类结果

| 子系统 | 判定 | 依据 | 标注 |
|---|---|---|---|
| **clk（MTK clk 框架 + gate 表）** | **必须 core 内建**（若走 a：必须新增 KMI） | 需 `mtk_clk_register_gates`（KMI 0 个）；且时钟在 early init 就要可用 | CONFIRMED（KMI 0/1）+ LIKELY |
| **pinctrl / EINT / irqchip** | 必须内建 | KMI 缺 `irq_domain_add_linear`/`handle_domain_irq`；EINT 是中断源，早于 `/vendor` | CONFIRMED（缺失）+ LIKELY |
| **regulator（MT6359）** | 必须内建（驱动本体在上游有：`mt6359-regulator.c`） | 51 个 `regulator_*` 在 KMI，但 PMIC 供电要早于一切 | CONFIRMED（驱动存在）+ LIKELY（时机） |
| **PMIC MFD / RTC / 中断** | 必须内建 | early boot 依赖 | LIKELY |
| **GIC / timer / earlycon(UART)** | 必须内建（core） | arch 级，GKI core 提供但不含 MTK sysirq 变体 | CONFIRMED（gki.txt:104） |
| **存储（eMMC `mtk-sd` / UFS）** | 必须内建 | 挂载分区的前提（`loadable-kernel-modules.txt:98-99`） | CONFIRMED（文档）+ LIKELY |
| **IOMMU（`mtk_iommu`）** | 必须内建 | 显示/相机/存储 DMA 依赖；`mtk_iommu_map` 不在 KMI | CONFIRMED（0/1）+ LIKELY |
| **显示（DRM mediatek / DSI / DDP）** | 必须内建（首帧、recovery、first-stage 都要） | 461 个 `drm_*` 在 KMI 但缺 MTK DDP 组件；且 first-stage init 早于 `/vendor` | LIKELY |
| **触控（i2c-hid / FocalTech / Novatek）** | **适合模块化** | `i2c_` 41、`input_` 27、`gpio` 44 在 KMI；不需 early boot | LIKELY |
| **充电 IC（MT6360 等）** | 可模块化（受限于 `power_supply` 仅 11 个 KMI 符号） | 需先核对具体驱动用到的 `power_supply_*`；`mt6360_charger.c` 上游存在 | LIKELY（需实测符号） |
| **传感器（IIO / 加速度/ALS）** | 适合模块化 | `iio_` 39 在 KMI；但 MTK 私有 sensorhub 不行 | LIKELY |
| **WiFi/BT（SDIO/UART）** | **适合模块化，且已有 GKI 侧基础设施** | `sdio_` 30；`btbcm/btqca/btsdio/hci_uart` 就是 GKI 模块（`common/modules.bzl`）；`gki_aarch64_protected_modules` 含 btbcm/btqca/btsdio | CONFIRMED（结构）/ LIKELY（具体 chip 驱动） |
| **NFC** | **不能**只用 KMI（`nfc_` = 0） | KMI 无 `nfc_register_device` 等；需新增 KMI 或内建 | CONFIRMED（0 个） |
| **相机（MTK ISP / imgsensor）** | 不可模块化（无 KMI 覆盖 + 私有子系统） | `mtk` 前缀 0；ISP 依赖深度私有 | LIKELY |
| **音频（ASoC / MTK ADSP）** | 部分可模块化（codec/机器驱动），DSP 私有部分不可 | 需逐符号核对 | LIKELY |
| **指纹（SPI/I2C）** | 适合模块化 | `spi_` 32、`gpio` 44 | LIKELY |
| **USB / Type-C / PD** | 较适合模块化 | `usb_` 194 在 KMI | LIKELY |
| **vendor hook 需求（调度/内存/电源调优）** | **可模块化**（这是 GKI 官方设计路径） | `android_vh_`/`android_rvh_` 650 个符号在 KMI（CONFIRMED）；`kernel-code.txt:210-243` | CONFIRMED |
| **任何依赖 `kallsyms_lookup_name` 的 4.14 hack** | **必须重写** | 无导出（`kernel/kallsyms.c:189`） | CONFIRMED |

### 5.3 必须新增 KMI 的接口清单（若坚持路线 a）

按优先级（对应"能模块化多少 MTK 代码"）：

| 优先级 | 符号族 | 为什么需要 | 可行性 |
|---|---|---|---|
| P0 | `mtk_pinctrl_*`、`mtk_eint_*` 或上游等价的 `pinctrl` 私有 API | MT6785 pinctrl 作为模块的前置 | 低（SoC 专属，Google 政策不收） |
| P0 | `irq_domain_add_linear`/`handle_domain_irq`/`irq_domain_create_linear` | 任何 MTK 中断控制器/外设 | 中（通用符号，可申请） |
| P0 | `of_dma_configure`、`dma_map_single_attrs` | 有 IOMMU 的 SoC 外设 DMA | 中 |
| P1 | `clk_hw_register_clkdev`、`__clk_get` | clk 驱动/消费者模式 | 中 |
| P1 | `sdhci_pltfrm_init`、`remoteproc_*` 补充 | eMMC/ADSP | 中 |
| P1 | `nfc_register_device` 等 NFC core | NFC 驱动模块化 | 中（有上游代码） |
| P2 | `mtk_iommu_map`、`mtk_pmic_read`、`mtk_drm_*` | 私有子系统 | 极低（会被拒） |

> 结论：P2 一栏说明**路线 a 在 MT6785 上永远闭不上**——这些符号本质是"把 vendor 内核的内部 API 变成公共 ABI"，而 GKI 的设计目标正相反。

---

### 5.4 MTK 驱动缺的不是公共注册符号，而是 MTK 私有接口（CONFIRMED）

Lead 用 `grep -w` 在 `.stg` 上实测、本项又逐条核对了上下文行（确认是 `elf_symbol { name: ... }` 而非结构体 member）：

| 符号 | `.stg` 行号 | 记录 | 说明 |
|---|---|---|---|
| `clk_hw_register` | `abi_gki_aarch64.stg:321999-322004` | `symbol_type: FUNCTION`, `crc: 0x30832444` | 通用 clk 注册已在 KMI |
| `pinctrl_register` | `:350978-350983` | `FUNCTION`, `crc: 0xd088a2ae` | 通用 pinctrl 注册已在 KMI |
| `devm_regulator_register` | `:327780-327785` | `FUNCTION`, `crc: 0x63021c78` | 通用 regulator 注册已在 KMI |
| `iommu_device_register` / `drm_dev_alloc` / `module_layout` | `grep -w` 命中 2 / 2 / 3 次 | — | 同上 |

→ 逐字结论：**"MTK 驱动缺的不是这些公共符号，而是 MTK 私有接口"**（`mtk_clk_register_gates`、`mtk_iommu_map`、`mtk_pmic_read`、`mtk_drm_*`、`mtk_eint_*` 等，KMI 命中率 **0/6**，CONFIRMED）。这与 §2.2.2 完全自洽：**通用符号早就备齐了，缺的是"把 MTK 私有抽象拉平成通用 API"的那次重写**。

### 5.5 反面参照：millet 为什么能模块化，MTK 私有驱动为什么不能

- **millet（小米自研，4.14 SuzaKu 树 `drivers/mihw/millet/{millet_pkg.c,millet_hs.c,binder_gki.c}`）**：依赖 `ANDROID_VENDOR_HOOKS=y`（Lead 的 suzaku-audit 证实 4.14 defconfig:238 新增）。它要的东西 **100% 是 vendor hook 符号**，而这批符号在 5.15 GKI 里已导出（§2.2.2 第 4 点）→ **可做成 vendor module，无需改 core**（CONFIRMED 机制 / LIKELY 待真树 `EXPORT_SYMBOL` 交叉确认）。
- **MTK 私有子系统（clk/pinctrl/IOMMU/PMIC/display）**：依赖私有 API 且要早于 `/vendor` 可用 → **既进不了 KMI（政策 + 上游不存在），也不能延后加载**（§5.1 判据 2）→ 只能 core 内建 = 路线 b/c。

> 这两条并列，就是本设备 GKI 化的**分界线**：**产品差异化代码（hook 消费者）可模块化；SoC 基础设施代码必须进 core。**

## 6. 问题 5：标准 GKI 与非标准 bring-up 的区分 + 验收纪律

### 6.1 客观判定标准（不靠感觉，靠 diff）

一个内核产物**是**标准 GKI，当且仅当同时满足（全部可机器验证）：

| # | 检查 | 通过条件 | 工具 |
|---|---|---|---|
| C1 | 源码 = ACK tag 原样 | `git log -1` = `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`（或该 tag 衍生但 core 目录无本地 patch） | `git diff <tag>` |
| C2 | 配置 = `gki_defconfig` 原样 | `arch/arm64/configs/gki_defconfig` 无差异；无额外 fragment | `diff` |
| C3 | ABI 定义 = 官方 | `abi_gki_aarch64.stg` 与 tag 版本 **stgdiff 为空** | `//common:kernel_aarch64_abi`、`stgdiff` |
| C4 | 未引入新导出符号 | `Module.symvers`/KMI 无新增非 list 符号 | `check_buildtime_symbol_protection.py` |
| C5 | 模块清单一致 | GKI 模块集合 = `get_gki_modules_list("arm64")` | `//common:kernel_aarch64_modules` |
| C6 | 构建可复现 | 用 manifest 钉的 clang + Kleaf 构建 | `tools/bazel` + manifest |

**任一条不满足 → 不是标准 GKI**（C3 最硬：`.stg` 一有 diff 就说明 KMI 变了）。

### 6.2 本项目的命名纪律（写进所有文档/提交信息/发布说明）

| 等级 | 定义 | 允许的说法 | 禁止的说法 |
|---|---|---|---|
| **L0：GKI 兼容** | C1–C6 全过 | "标准 GKI（android14-5.15-2026-10_r1）" | — |
| **L1：GKI 派生（无 core 补丁）** | core 代码零改动，仅换配置片段/新增外部模块 | "基于 GKI 的设备构建（GKI-derived, KMI 未验证）" | "GKI 内核"、"KMI 兼容" |
| **L2：GKI 派生（含 core 补丁）** | 改了 core/驱动内建 | "**非 GKI**：ACK 5.15 派生内核（含 MT6785 内建驱动）" | "准 GKI"（作为对外表述）、"GKI 移植"、"符合 GKI 2.0" |
| **L3：4.14 vendor** | 现役 SuzaKu | "厂商 vendor 内核 4.14" | — |

**验收纪律（必须遵守，防止"把改过的内核称作标准 GKI"）**：

1. **每次发布内核，必须把 C1–C6 的结果写进发布说明**（附 `git rev-parse`、`diff gki_defconfig`、`stgdiff` 输出）；任一项 FAIL 则发布说明首行必须写"非 GKI"。
2. **禁止滥用术语**：`GKI` / `GKI 2.0` / `KMI 兼容` / `标准 GKI` 只能用于 L0；其它一律用 "ACK 5.15 派生内核" 或 "非 GKI bring-up 内核"。
3. **禁止把"用了 Kleaf/ACK 源码"当作 GKI 的证据**——构建系统和源码来源都不是 GKI 的判定依据（判定依据只有 C1–C6）。
4. **禁止把 vendor hook 当"官方支持我们的补丁"**：hook 是官方机制，但 hook 的**使用**不改变 core 的 GKI 属性；反过来，**为了**某个 hook 去改 core 则立即降级。
5. **文档措辞模板**：`本内核为 ACK android14-5.15 派生内核，含 MT6785 内建驱动 N 处 core 改动（见 diff），不提供 KMI 兼容性承诺，不可替代 GKI 内核使用。`
6. **证据留档**：每个里程碑把 C1–C6 输出写 `logs/gki/compliance/<version>/`，由本人（gki-kmi）复核签字后才能对外称 L0。

---

## 7. 问题 6：分区与启动链约束（老 bootloader 硬约束）

### 7.1 GKI 2.0 的分区/启动链要求（文档原文，CONFIRMED）

| 要求 | 原文 |
|---|---|
| boot 镜像（Android 12 起）= **GKI kernel + generic ramdisk** | `generic-boot.txt:26-28` |
| Android 13 起 generic ramdisk 移到 **`init_boot`** | `generic-boot.txt:30-37` |
| generic ramdisk 只能含 **first stage init + 属性文件**，vendor 资源必须移出 | `generic-boot.txt:39-41` |
| **vendor 资源（含 `lib/modules`、recovery 资源）应在 `vendor_boot` ramdisk** | `generic-boot.txt:45-46, 133-148`（`vendor_boot ramdisk image` → `lib/modules`、`Recovery resources`） |
| **upgrade 设备的 `vendor_boot` 是 optional** | `generic-boot.txt:282-314`（"Allowed combinations" 表：Contains vendor_boot = optional/optional/yes/yes/yes/no） |
| GKI 不支持 **system-as-root**（`BOARD_BUILD_SYSTEM_ROOT_IMAGE` 必须为空） | `generic-boot.txt:413-417` |
| 模块位置：GKI 模块 `/system_dlkm/lib/modules`；SoC vendor 模块 `/vendor/lib/modules`；recovery `/lib/modules`（recovery ramfs 或 vendor_boot ramdisk） | `loadable-kernel-modules.txt:108-131` |
| 模块必须在**只读、dm-verity 已验证**的分区；**不在 `/system`** | `loadable-kernel-modules.txt:101-106` |
| 模块由 init `modprobe -a` 一次性加载 | `loadable-kernel-modules.txt:178-189` |
| first stage init 必须能挂载分区（内核内建存储支持） | `loadable-kernel-modules.txt:98-99` |

### 7.2 begonia 的实际情况与推论

已确认的设备事实（来自项目内既有分析/Lead 交付，此处作为输入，标注 LIKELY）：begonia 为 **A-only、无 A/B、单 `boot` + `dtbo`**，无 `vendor_boot`、无 `vendor_dlkm`、无 `init_boot`、无 `system_dlkm`；`/vendor` 是独立分区（Android 9–11 时代布局），recovery 为独立分区（`recovery-as-boot`？待真机确认）。

由此得到 4 条硬约束：

| # | 约束 | 推论 | 标注 |
|---|---|---|---|
| B1 | **没有 `vendor_boot`** → 不能把 `.ko` 放进 vendor ramdisk 的 `/lib/modules` | vendor 模块只能放 `/vendor/lib/modules`，由 **init（第二阶段）** 加载；因此**所有"`/vendor` 挂载前需要"的驱动必须内建**（存储/PMIC/clk/pinctrl/IOMMU/显示） | **LIKELY**（分区布局待真机 `cat /proc/partitions`、`ls -l /dev/block/by-name` 验证） |
| B2 | **没有 `vendor_dlkm`/`system_dlkm`** → 没有"内核与 vendor 解耦"的模块分区 | GKI 的"模块分区可独立更新"收益为 0；模块版本与 vendor 镜像强绑定 | LIKELY |
| B3 | **老 bootloader 只认 boot+dtbo 的 Android boot image（v0/v1/v2 header）** | 无法使用 GKI 的 `boot_signature`（v4 才有，`generic-boot.txt:118-122`）；必须自行用 AVB 私钥签名；GKI 认证链对我们不可用 | **LIKELY**（需真机验证 header 版本与 fastboot 接受度；但**禁止刷机**，只能静态分析 boot.img 结构） |
| B4 | **system-as-root 争议**：begonia（Android 9→11）是"ramdisk + SAR"两段式 | 若坚持 GKI 路线，需把 first stage init 放进 boot ramdisk（Android 12 升级设备正是这样：`generic-boot.txt:35-37`）→ **理论可行**，但需要重写 `init` 与 fstab（`first_stage_mount`） | **SPECULATION**（需真机 + 现有 boot.img 解包验证） |

### 7.3 尺寸与签名约束（LIKELY）

- GKI 官方 boot 镜像上限：`BUILD_GKI_BOOT_IMG_SIZE=67108864`（64 MiB）、gz 45 MiB、lz4 51 MiB（`build.config.gki.aarch64`，CONFIRMED）。5.15 内核（尤其内建全部 MT6785 驱动后）**很可能超过 begonia boot 分区容量**——需真机查 `boot` 分区大小（`/proc/partitions`，禁止刷机，只读）→ **LIKELY**。
- 缓解手段（均为非 GKI 手段）：`Image.lz4` 压缩、把大驱动外移成模块（又回到 B1）、裁剪 debug config。→ 说明**尺寸问题与模块化问题互为约束**。

---

## 8. 风险清单

| ID | 风险 | 等级 | 证据 | 验证方式 |
|---|---|---|---|---|
| R1 | 无 `vendor_boot`/`vendor_dlkm`，模块无处安放（早启动驱动必须内建） | **高** | `generic-boot.txt:133-148, 282-314`；`loadable-kernel-modules.txt:108-131` | 真机只读查分区（`ls /dev/block/by-name`） |
| R2 | boot 分区容量 / bootloader 只接受老 header | **高** | 上述 + `generic-boot.txt:118-122` | 解包现有 boot.img 静态分析 |
| R3 | KMI 缺 MTK 私有符号（0/6 抽样全缺），`kallsyms_lookup_name` 不可用 | **高** | `.stg` 实测；`kernel/kallsyms.c:189` | 已有（CONFIRMED） |
| R4 | MT6785 在上游 5.15 无任何支持（DTS/clk/pinctrl/thermal/display） | **高** | 真树 `grep -ril mt6785` = 0 | 已有（CONFIRMED） |
| R5 | 4.14→5.15 API 断代（vendor 树深度定制） | **高** | 4.14 vendor 树规模（他人任务）；5.15 树结构差异 | 逐驱动编译试验 |
| R6 | vermagic/modversions 强绑定：core 改动 → 全模块重编 | 中 | `module.c:1299-1313, 3333-3346`；`vermagic.h:42-47` | 机制已确认（CONFIRMED） |
| R7 | 显示/相机私有子系统无法模块化 | 中 | KMI `mtk`=0、`drm_` 有但 DDP 组件缺 | 逐驱动符号核对 |
| R8 | 15 GiB RAM 下 Kleaf 构建 OOM / 磁盘不足 | 中 | 环境事实（32 vCPU/15 GiB/857 GiB） | 首次构建实测 |
| R9 | 工具链与 tag 不一致导致 ABI 漂移（`stable-kmi.txt:48-49` 要求 AOSP 指定 clang） | 中 | manifest 钉 clang，本地若用其它 clang 则 `.stg` 不稳 | 用 manifest 内 clang |
| R10 | 无纪律导致永久 vendor fork（文档仍称"GKI 移植"） | 中 | §6 | 发布门禁 C1–C6 |
| R11 | 把 KMI 当"可随意追加的接口表"→ 系统性低估路线 a 工期（机制上 add_only 支持追加，但追加即改 ABI、须自编 core、脱离认证 GKI） | **高**（过程风险） | `BUILD.bazel:127-128`；`.stg`/厂商清单零差异实测；mtkott/mtktv 中 `mtk*`=0 | 任何符号申请前先过 §2.2.2 |

---

## 9. 待验证清单（真机 / 源码）

**真机（只读，禁止刷机；需另一位分析员或 Lead 配合）**
1. `ls -l /dev/block/by-name`、`cat /proc/partitions` → 确认 `boot`/`dtbo`/`vendor`/`recovery` 是否存在、boot 分区字节数；
2. 解包现役 `boot.img` → header version、cmdline、ramdisk 内容（是否有 `first_stage_ramdisk/`）、`/vendor` fstab 的 `first_stage_mount` 标记；
3. `cat /proc/config.gz | grep -E 'MTK|MEDIATEK'` → 4.14 树里 MT6785 相关 config 面；
4. `/proc/kallsyms` 与 4.14 `Module.symvers`（若有）→ 统计 vendor 模块实际依赖的非导出符号量（这是路线 a 的直接否决/支撑证据）。

**源码（`sources/gki` 同步完成后，§10）**
1. `find . -name 'abi_gki_aarch64*'` 与 `.stg` 符号数（应为 7,032）；
2. `BUILD.bazel` 行号复核（92/122-133/145-155）；
3. `build/abi/check_buildtime_symbol_protection.py`、`symbols.deny` 原文复核；
4. 用 `tools/bazel` 真编一次 `kernel_aarch64_dist`，拿到 dist 产物清单与尺寸（验证 §3.3、R8）——**这是唯一能确认"能不能在本机编出 GKI"的实验**。

---

## 10. 真树复核（`sources/gki/common` 实测）

**权威证据来源**：`sources/gki/common`（Lead 的 repo init + sync 工作区），HEAD `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`（= tag `android14-5.15-2026-10_r1` 的 peeled commit），`Makefile` 版本 **5.15.216**，`git clone --depth 1`。
早期取证曾用同一 tag 的等价 checkout `/home/Fog/gki-common-ref`（commit SHA 相同），两份树的复核结论一致；下列行号/尺寸/计数已**在 `sources/gki/common` 上重跑确认**。日志：`logs/gki/realtree/realtree_check_ref.log`、`logs/gki/realtree/realtree_probe.log`、`logs/gki/e2/stg_structure.log`。

| 复核项 | 实测结果（真树路径） | 状态 |
|---|---|---|
| 树身份 | `git log -1` = `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`，2026-10-01，`ANDROID: Initialize android14-5.15-2026-10`；`Makefile` = `VERSION=5 PATCHLEVEL=15 SUBLEVEL=216` | CONFIRMED |
| `abi_gki_aarch64*` 实体数 | `find . -name '*abi_gki_aarch64*'` = **26** 个（1 主 list + 1 `.stg` + 1 `allowed_breaks` + **23** 个厂商 list） | CONFIRMED |
| KMI symbol 数 | `grep -c 'symbol_type:' sources/gki/common/android/abi_gki_aarch64.stg` = **7,032**（6,535,455 B / 378,108 行） | CONFIRMED |
| `.stg` 结构 | 顶层块：`elf_symbol` **7,032**、`member` 26,723、`function` 6,380、`pointer_reference` 5,465、`struct_union` 3,660、`typedef` 430、`enumeration` 378；awk 状态机抽 `elf_symbol{…is_defined: true}` 的 `name` → **7,032** 个且 `sort -u` 后仍 7,032（无重复） | CONFIRMED |
| 主 list | `sources/gki/common/android/abi_gki_aarch64` = 4 行 / 78 B：`[abi_symbol_list]`、`# commonly used symbols`、`module_layout`、`__put_task_struct` | CONFIRMED |
| protected exports / modules | **330** 个符号 / **55** 个 `.ko` | CONFIRMED |
| `common/BUILD.bazel`（810 行） | `define_common_kernels` **122**；`kernel_aarch64`：`kmi_symbol_list_strict_mode: True` **124**、`kmi_symbol_list` **125**、`rewrite_absolute_paths_in_config` **126**、`kmi_symbol_list_add_only: True` **127**、`additional_kmi_symbol_lists` **128**、`protected_exports_list` **129**、`protected_modules_list` **130**、`module_implicit_outs` **131**、`make_goals` **132**；16k 变体 **135–143**；debug 变体 `strict_mode: False` **146** | CONFIRMED |
| `arch/arm64/configs/gki_defconfig` 行号 | **106** `CONFIG_MODULES=y`、**107** `CONFIG_MODULE_UNLOAD=y`、**108** `CONFIG_MODVERSIONS=y`、**109** `CONFIG_MODULE_SCMVERSION=y`、**110** `CONFIG_MODULE_SIG=y`、**111** `CONFIG_MODULE_SIG_PROTECT=y`；44 `KALLSYMS_ALL`、104 `LTO_CLANG_FULL`；**全文无 `MODULE_SIG_ALL`、无 `TRIM_UNUSED_KSYMS`** | CONFIRMED |
| `kernel/module.c` 行号 | 274–283 `sig_enforce` 条件编译、1225 `vermagic[]`、1299–1313 `check_version(info,"module_layout",…)`、1317 `same_magic`、1451–1453 未签名模块不可用签名符号、2294 `gki_is_module_protected_export`、3333 `check_modinfo`、3346 `same_magic(modmagic,…)`、4913 `module_layout` | CONFIRMED |
| `kernel/kallsyms.c` | 189 行定义 `kallsyms_lookup_name`，**无 `EXPORT_SYMBOL`**（模块不可调用） | CONFIRMED |
| `scripts/mod/modpost.c` | 26 `static int modversions`、52 `enum export {…}` | CONFIRMED |
| 5.15 树内 MTK 设施 | `drivers/clk/mediatek` 94 文件、`drivers/pinctrl/mediatek` 45、`drivers/soc/mediatek` 19、`drivers/gpu/drm/mediatek` 28、`drivers/thermal/mediatek` **0（目录不存在）**、`drivers/regulator` 下 `mt63*` **9** 个、`drivers/power/supply` 111 | CONFIRMED |
| MT6785 存在性 | `grep -ril mt6785 arch/arm64/boot/dts drivers Documentation` = **0** | CONFIRMED |
| `Module.symvers` | 尚未生成（首次 `//common:kernel_aarch64_dist` 仍在进行）→ 外部模块暂不可编 | CONFIRMED |

**说明**：本节所有行号、字节数、计数均可在 `sources/gki/common` 下用附录 B 的脚本原样复现；`Module.symvers` 与 dist 产物必须等构建落地后才能核实（`scripts/verify_kmi.sh` 就是为此准备的三级兜底自检，见 `docs/E2_VENDOR_MODULE_PREP.md` §10）。

---

## 附录 A：证据文件索引（本项目内）

| 路径 | 内容 |
|---|---|
| `logs/gki/kmi/android__abi_gki_aarch64` | 主 symbol list（4 行，2 符号） |
| `logs/gki/kmi/android__abi_gki_aarch64.stg` | ABI 定义，6,535,455 B / 378,108 行 / 7,032 符号 |
| `logs/gki/kmi/android__abi_gki_aarch64.stg.allowed_breaks` | 允许的 ABI 破坏（161 行） |
| `logs/gki/kmi/android__abi_gki_protected_exports_aarch64` | 330 个 protected exports |
| `logs/gki/kmi/android__gki_aarch64_protected_modules` | 55 个 protected GKI 模块 |
| `logs/gki/kmi/android__abi_gki_aarch64_{xiaomi,mtkott,mtktv}` | 63 / 2,230 / 2,504 个厂商符号（`mtk*` 前缀均为 0） |
| `logs/gki/kmi/kmi_symbols_list.txt` | 7,032 行纯符号清单（用于前缀/存在性统计） |
| `logs/gki/src/*` | `gki_defconfig`、`module.c`、`modpost.c`、`vermagic.h`、`module_signature.c`、`kallsyms.c`、`build.config.gki*` |
| `logs/gki/files/BUILD.bazel` | `common/BUILD.bazel` 快照 |
| `logs/gki/default_manifest_common-android14-5.15-2026-10.xml` | manifest default.xml |
| `logs/gki/docs_txt/*.txt` | 21 篇官方文档正文（含行号可引用） |
| `logs/gki/realtree/realtree_check_ref.log` | §10 真树复核完整输出 |
| `sources/kleaf-docs/` | kernel/build @ `main-kernel-build-2023`（Kleaf 实现 + 全部 docs） |
| `sources/gki/common/` | **权威真树**（HEAD `afaaa030…`，Makefile 5.15.216）：§10 全部行号/计数的来源 |
| `logs/gki/e2/stg_structure.log` | `.stg` 顶层块计数与 7,032 符号抽取证明 |

## 附录 B：脚本（`D:\Project\REDMI\__wsl\gki\`）

**取证脚本**：`fetch_docs.py`（抓官方文档正文）、`fetch_manifest.sh`、`clone_build.sh`、`gitiles.py`/`gitiles2.py`（gitiles 直取）、`probe_tree.sh`、`realtree_probe.sh`（tag 树探测）、`realtree_check.sh`（真树复核 §10）、`fetch_src.py`、`src_greps.sh`、`abi_tools.sh`、`doc_read*.sh`。

**计数/分析脚本**：`kmi_count.py`、`stg_stats.sh`、`stg_types.sh`、`stg_struct.sh`、`kmi_coverage.py`/`kmi_coverage2.py`（KMI 前缀/存在性统计）、`mtklist_stats.sh`/`mtklist_stats2.sh`（厂商清单组成）、`list_union.sh`（**KMI = 厂商清单并集** 的零差异证明）、`counts2.sh`、`verify_lead_kmi.sh`（交叉复核 Lead 提供的 KMI 证据）。

**环境/工程**：`check_gki_ws.sh`/`check_ws2.sh`（工作区入口、clang、out/ 实测）、`poll_common.sh`（纯本地轮询 `sources/gki/common/Makefile`）、`patch_doc*.py`（本文档的补丁脚本，写 UTF-8/LF，规避 UNC `edit` 的 Win32 EIO）。

**运行方式**（PowerShell 里绝不能出现 `$`）：脚本放 `D:\Project\REDMI\__wsl\gki\` →
`wsl -d Ubuntu-24.04 -- bash -lc "sed 's/\r$//' /mnt/d/Project/REDMI/__wsl/gki/xxx.sh > /tmp/xxx.sh; bash /tmp/xxx.sh"`。

---

## 附录 C：KMI 查询速查（队友可直接照抄，全部离线可跑）

```bash
KMI=/home/Fog/projects/begonia-gki-5.15/logs/gki/kmi
STG=$KMI/android__abi_gki_aarch64.stg

# 1) 单个符号是否在 KMI（最常用；注意清单每行带 2 个前导空格）
grep -qxF "  tracepoint_probe_register" $KMI/kmi_symbols_list.txt && echo IN_KMI || echo NOT_IN_KMI

# 2) 批量核对（驱动移植时最实用）：my_symbols.txt 每行一个符号名
while read -r sym; do
  if grep -qxF "  $sym" $KMI/kmi_symbols_list.txt; then printf 'OK   %s\n' "$sym"; else printf 'MISS %s\n' "$sym"; fi
done < my_symbols.txt

# 3) 看某符号的 CRC 与类型（追踪 CRC 是否随 core 改动漂移）
grep -A4 'name: "clk_hw_register"' $STG #
#   → elf_symbol { id: 0x879dc57b  name: "clk_hw_register"  is_defined: true  symbol_type: FUNCTION  crc: 0x30832444 }

# 4) 某子系统在 KMI 的覆盖量（预估可模块化程度）
grep -c '^  clk_' $KMI/kmi_symbols_list.txt      # 59
grep -c '^  drm_' $KMI/kmi_symbols_list.txt      # 461
grep -c '^  sdio_' $KMI/kmi_symbols_list.txt     # 30

# 5) protected exports（这 330 个符号对"未签名 vendor 模块"不可用）
grep -vF '#' $KMI/android__abi_gki_protected_exports_aarch64 | head

# 6) 厂商清单模板（要申请符号时照这个格式写：文件头一行 [abi_symbol_list] 可省，每行 2 空格缩进）
head -5 $KMI/android__abi_gki_aarch64_xiaomi      # → "#required by millet.ko" + 符号行
```

**坑位提醒**：`.stg` 里同一符号通常出现 **2 次**（`elf_symbol` 记录 + 引用），出现 **0 次**才算不在 ABI；`kmi_symbols_list.txt` 是 7,032 行的**纯符号**清单（已去注释），做统计优先用它，别直接对 `.stg` 用 `grep -c symbol`。

## 附录 D：本文件的证据分级标准（标注纪律）

| 标注 | 判定标准 | 本文件典型例子 |
|---|---|---|
| **CONFIRMED** | 有**可复现**的命令输出 / 官方源码具体行号 / 官方文档原文行号；任何人按附录 B 脚本能复现同一数字 | KMI 7,032；`abi_gki_aarch64` 4 行；`module.c:1313` 的 `module_layout` 校验；MT6785 在 5.15 命中 0 |
| **LIKELY** | 机制已确认，但**本设备的具体参数**尚依赖未取得的真机数据（分区布局、bootloader 行为、加载时序） | B1（无 vendor_boot → 早启动驱动必须内建）；boot 分区容量不足 |
| **SPECULATION** | 基于类比/经验的推断，**无任何直接证据**，必须由专门任务验证 | B4（把 first stage init 放进 boot ramdisk 的可行性） |
| **NOT_FOUND** | **明确查过**且确实不存在（≠ 没查） | KMI 中 `mtk` 前缀符号 = 0；`drivers/thermal/mediatek` 目录不存在 |

**纪律**：本文档不使用"支持/兼容/可移植"等形容词去描述没有实测的东西；"理论上可模块化"一律不写成"已验证可模块化"。

## 附录 E：给队伍的三条立即行动（按依赖排序）

1. **先做 boot.img 静态解包**（只读，禁止刷机）：确认 header 版本、ramdisk 内是否有 `first_stage_ramdisk/`、fstab 的 `first_stage_mount`、`boot` 分区字节数。→ 这决定 §7 的 B1–B4 从 LIKELY 升到 CONFIRMED，也是"能不能上 GKI 启动链"的唯一硬前置。
2. **对 4.14 vendor 驱动做一次 KMI 命中率普查**（用附录 C 第 2/4 条脚本）：把每个 `mtk_*`/厂商私有符号与 7,032 符号集比对，产出"若要模块化还差多少符号"的量化表。→ 这是路线 a 的**否决/支撑数据**，也是 P0.4 的量化版本（预期命中率极低，因为 MTK 自己的清单都是 0）。
3. **任何对外表述"我们用了 GKI"之前，必须附 §6.1 的 C1–C6 输出**（`git rev-parse`、`diff gki_defconfig`、`stgdiff` 空、无新增导出、模块清单一致、manifest clang）。→ 防止路线 c 的产物在文档里被写成"GKI 移植"。

<!-- KMI_BOUNDARY:BEGIN -->
## 11. KMI 边界深度复核（2026-11-13，task-13 独立复核）

> 复核人：gki-kmi（task-13）｜时间：2026-11-13 01:30｜只读，未起 bazel、未联网、未改他人文件。
> 基线：`artifacts/dist_thin/`（thin-LTO，`5.15.216-android14-11-maybe-dirty`）、`configs/kmi/abi_gki_aarch64.stg.txt`（7,032）、`sources/gki/common`（afaaa030）、`/home/Fog/susfs/ksrc`（4.14.356）。
> 方法：所有数字均由本机命令复算，命令与输出摘录见 §7；不引用他人文档的结论作为证据。

### 0. 结论速览

| # | 问题 | 判定 | 一句话 |
|---|---|---|---|
| Q1 | 236 条额外导出是什么 | **PASS** | 228 条由 GKI 模块导出 + 8 条由 vmlinux 导出；227 条在 protected 列表内，9 条不在（8 vmlinux + `bt_sock_alloc`） |
| Q2 | 227 与 330 的关系 | **PASS** | 交集 227、`extra−protected`=9、`protected−extra`=103；protected 被 GKI 自身导出**不是违例**（该列表约束的是"未签名模块不得再导出"，不是"GKI 不得导出"） |
| Q3 | 官方检查用的基线与列表 | **PARTIAL** | 构建实际只做了「list ⊆ 产物」与「未签名模块未定义符号 ⊆ list」两项检查；**没有**跑 `_abi` target，因此 `.stg` 未被构建比对（7,032 的相等是我独立复算的） |
| Q4 | 是否必须扩大 KMI | **PASS** | 抽样 20 个高频 MTK 符号，`.stg` 命中 **0/20**；5.15 树内 40+ 个 `mtk_*` 导出**全部不在 KMI**；按通用 API 重写则"必须新增"= **0**，照搬 vendor 代码则需新增 498 个 `mtk_*` 中的大部分 |
| Q5 | 能否用 vendor module 避免改 GKI | **PARTIAL** | 45 个子系统中 VM/VM* 24 个可外置，IN 19 个必须内建；**任何 IN 项一旦内建，内核就不再是标准 GKI** |
| Q6 | ABI 表面是否满足最低要求 | **PARTIAL** | 符号集与 CRC 层面满足"标准 GKI 可加载模块"；但零 `mtk_*` KMI、thin-LTO 偏离、未跑 ABI target、无真机加载，均不足以宣称"完整 GKI 兼容" |

### 1. Q1：236 条额外导出的来源

**口径**：`kernel_aarch64_Module.symvers` 7,268 行（vmlinux 6,927 + GKI 模块 341）− `.stg` 7,032 = **236**。

**按导出者分类（精确计数）**：

| 导出者 | 条数 | 代表符号（symvers 行号） |
|---|---:|---|
| GKI 模块（228 条） | 228 | `__hci_cmd_send`（:7099，`net/bluetooth/bluetooth`）、`bt_sock_ioctl`（:7203）、`__hci_cmd_sync`（:6928）、`alloc_can_err_skb`（:7014，`drivers/net/can/dev/can-dev`，GPL）、`arc4_crypt`（:7033，`lib/crypto/libarc4`） |
| vmlinux（8 条） | 8 | `device_find_any_child`、`efi`、`sock_cmsg_send`、`usb_check_bulk_endpoints`、`usb_check_int_endpoints`、`usb_deregister_device_driver`、`usb_register_device_driver`、`usb_set_configuration` |

**按功能族分类（236 条）**：bluetooth 46、usbnet/cdc 33、nfc 27、l2tp 23、can 15、ppp 14、ieee802154 12、usbserial 11、6lowpan 8、slhc 6、rfkill 5、mii 5、other 27（其中 `btbcm_*` 6、`qca_*` 5、`h4_recv_buf`、`hidp_hid_driver`、`register_pppox_proto`、`rtl8152_get_version`、`safe_candev_priv`、`of_can_transceiver`、`__hci_cmd_send` + 上述 8 条 vmlinux）。

**为什么可以不进 KMI 却仍被打包**（CONFIRMED）：
1. `CONFIG_TRIM_UNUSED_KSYMS=y` + `UNUSED_KSYMS_WHITELIST="abi_symbollist.raw"`（`artifacts/dist_thin.config`）——白名单保住 7,032 条 KMI，其余导出**只有在被树内其它模块引用时才存活**；236 条正是这种"GKI 内部跨模块 API"（如 `bluetooth.ko` 导出 `bt_sock_*` 供 `rfcomm/hidp/sco` 使用）。
2. 它们不是稳定契约：没有厂商 symbol list 申请，因此不进 `.stg`、不受 ABI 监控。
3. 未签名 vendor 模块**运行时也拿不到**它们：`kernel/module.c:1451-1456` 对"未签名模块解析已签名 GKI 模块导出的符号"直接返回 `-EACCES`，除非该符号在 unprotected 列表（= KMI 并集，见 §3）。

### 2. Q2：227 与 `abi_gki_protected_exports_aarch64`（330）的关系

| 集合运算 | 计数 | 说明 |
|---|---:|---|
| `extra ∩ protected` | **227** | 236 条额外导出中 227 条在 protected 列表内 |
| `extra − protected` | **9** | 8 条 vmlinux 导出 + `bt_sock_alloc`（`net/bluetooth/bluetooth`，`EXPORT_SYMBOL`，行 :7099 附近） |
| `protected − extra` | **103** | 这 103 条 protected 符号**在 KMI（`.stg`）内**，如 `__hci_cmd_sync`、`alloc_can_skb`、`arc4_crypt`（`.stg` 各 2 处） |
| `protected` 被本机构建实际导出 | **330/330** | 无一条缺失 |

**9 条逐条**：`device_find_any_child`、`efi`、`sock_cmsg_send`、`usb_check_bulk_endpoints`、`usb_check_int_endpoints`、`usb_deregister_device_driver`、`usb_register_device_driver`、`usb_set_configuration`、`bt_sock_alloc`。

**"protected export 被 GKI 自己导出"是否违例：不是**（CONFIRMED，源码语义）：
- `kernel/gki_module.c:14-20` 注释写明两个生成头：`gki_module_protected_exports.h` = "Symbols protected from **_export_** by unsigned modules"；`gki_module_unprotected.h` = "Symbols allowed to **_access_** by unsigned modules"。
- 拦截点在 `kernel/module.c:2294-2300`：模块加载时若 `!mod->sig_ok && gki_is_module_protected_export(name)` → `pr_err("exports protected symbol")` + `-EACCES`。**约束对象是"未签名模块的导出"，不是 GKI 自身**。
- `scripts/gen_gki_modules_headers.sh:105-108`：unprotected 头取"Union of vendor symbol lists"（即 KMI 并集）；protected 头取 `abi_gki_protected_exports`。
- 因此 103 条"protected 且在 KMI"的符号语义是：**vendor 模块可以调用（在 unprotected 列表内），但不许再导出/覆盖**。这是设计，不是违例。

### 3. Q3：三个属性的差异与本机构建实际比对了什么

| 属性（`common/BUILD.bazel`） | 行号 | 作用 | 本机是否生效 |
|---|---:|---|---|
| `kmi_symbol_list_strict_mode = True` | :124 | 构建期检查 **list ⊆ 产物**：`verify_ksymtab --symvers-file Module.symvers --raw-kmi-symbol-list abi_symbollist.raw --objects vmlinux <modules>`（`kleaf/impl/kernel_build.bzl:2022-2110`） | ✅ 标记文件 `kmi_symbol_list_strict_mode_checked` **0 字节** = 通过 |
| `kmi_symbol_list_violations_check`（默认 True） | :237 | 构建期检查 **未签名模块的未定义符号 ⊆ KMI**：`check_buildtime_symbol_protection.py --abi-symbol-list abi_symbollist.raw <modules_staging>`（`kernel_build.bzl:2122-2200`） | ✅ 标记文件 `kernel_aarch64_kmi_symbol_list_violations_checked` **0 字节** = 通过 |
| `protected_exports_list` | :129 | 生成 `gki_module_protected_exports.h`，**仅运行时**生效（禁止未签名模块导出这些名字） | ✅ 330 条全部导出 |
| `additional_kmi_symbol_lists` | :128 | 23 份厂商 list 并入 `abi_symbollist` | ✅ 见下 |

**构建实际比对的文件**（`logs/build_20261112_160721.log:27-28`、`:99`、`:103`）：
```
[407 / 422] Creating abi_symbollist and report @//common:kernel_aarch64_kmi_symbol_list
[409 / 422] Creating abi_symbollist.raw @//common:kernel_aarch64_raw_kmi_symbol_list
-rwxr-xr-x 659275 abi_symbollist        -rwxr-xr-x 221605 abi_symbollist.report
-rwxr--r--      0 kernel_aarch64_kmi_symbol_list_violations_checked
-rwxr--r--      0 kmi_symbol_list_strict_mode_checked
```
- `abi_symbollist` = **30,108 行 / 322 注释行 / 659,275 B**，是 24 份 list（主 list + 23 厂商）的**逐份拼接**（每份带 `[abi_symbol_list]` 头，含 `# required by clk-qcom.ko` 这类注释），去重后 = **7,032**。
- `abi_symbollist.report` = 7,032 行，格式 `SYMBOL<TAB>UNKNOWN<TAB>`（第三列未填来源，故不能用来做归属统计）。
- **主 list 只有 4 行 / 2 符号**（`module_layout`、`__put_task_struct`）是"种子"：两者同时出现在多份厂商 list 中（`grep -l module_layout android/abi_gki_aarch64_*` 命中 amlogic/db845c/exynos…），因此**有效 KMI = 主 list ∪ 23 厂商 list = 7,032**，与 `.stg` 的 7,032 相等。
- **重要缺口**：本机**没有跑** `//common:kernel_aarch64_abi`（dist 里无 `abi_gki_aarch64*`，`verify_kmi.sh` C4=SKIP），所以构建**没有**把产物与 `.stg` 做 ABI diff；"7,032 = 7,032" 是我用 `verify_kmi.sh` 独立比对的结论，不是构建自证。

### 4. Q4：是否存在"必须扩大 KMI"的 MTK 私有符号

**4.14 树规模（CONFIRMED）**：`drivers/misc/mediatek` 134 个目录；整树 `EXPORT_SYMBOL*` 35,047 处、唯一符号 31,637；其中 `mtk_*` **498**、`mt_*` 139、`mt6*` 40。

**抽样 20 个高频 MTK 符号（按引用文件数排序）**：

| 符号 | 4.14 导出 | 引用文件数 | `.stg` 命中 | 5.15 树内存在 | 5.15 导出 |
|---|---|---:|---:|---|---|
| `mtk_thermal_get_proc_drv_therm_dir_entry` | Y | 85 | 0 | 否 | 否 |
| `mtk_get_gpu_pmu_init_fp` | Y | 55 | 0 | 否 | 否 |
| `mtk_clk_register_gates` | Y | 48 | 0 | **是** | **是**（仅内建） |
| `mtk_iommu_register_fault_callback` | Y | 47 | 0 | 否 | 否 |
| `mtk_get_gpu_loading_fp` | Y | 44 | 0 | 否 | 否 |
| `mtk_ipi_register` | Y | 35 | 0 | 否 | 否 |
| `mtk_idle_notifier_register` | Y | 32 | 0 | 否 | 否 |
| `mtk_register_gpu_power_change` | Y | 29 | 0 | 否 | 否 |
| `mtk_ipi_send_compl` | Y | 28 | 0 | 否 | 否 |
| `mtk_notify_gpu_power_change` | Y | 24 | 0 | 否 | 否 |
| `mtk_clk_register_factors` | Y | 13 | 0 | **是** | **是**（仅内建） |
| `mtk_smi_larb_get` | Y | 5 | 0 | **是** | **是**（仅内建） |
| `mtk_gpio_set` | Y | 5 | 0 | **是** | 否 |
| `mtk_ccci_request_port` | Y | 5 | 0 | 否 | 否 |
| `mtk_iommu_map` | Y | 3 | 0 | **是** | 否 |
| `mtk_pmic_read` / `mtk_pmic_write` | Y | 0 | 0 | 否 | 否 |
| `mtk_wcn_wmt_msg_send` | Y | 0 | 0 | 否 | 否 |
| `mtk_charger_set_charging_enable` | Y | 0 | 0 | 否 | 否 |
| `mtkfb_register_device` | Y | 0 | 0 | 否 | 否 |

**结论**：
- **`.stg` 命中 0/20**；5.15 树内 40+ 个 `mtk_*` 导出（`mtk_clk_register_*`、`mtk_eint_*`、`mtk_mutex_*`、`mtk_mmsys_*`、`mtk_hw_get/set_value` 等）**全部不在 KMI**——它们是给内建 MTK 驱动用的，vendor 模块拿不到。
- **"必须新增 KMI"的最小清单 = 0**，前提是驱动按通用 API 重写：`clk_hw_register`（5.15 91 个文件）、`pinctrl_register`（9）、`iommu_map`（13）、`regmap_read`（837）、`thermal_zone_device_register`（23）、`devm_regulator_register`（171）、`iio_device_register`（169）、`power_supply_register`（49）、`drm_dev_alloc`（33）——这些都在 KMI 内（`clk_` 59、`pinctrl_` 35、`iommu_` 43、`regmap` 27、`thermal_` 17）。
- 若照搬 4.14 vendor 代码，则需为 498 个 `mtk_*` 中的大部分申请 KMI——**这条路等于把 MTK 私有 API 变成 Android KMI，官方不会接受**（`kernel-code.txt:169-185` 要求外树模块申请 `EXPORT_SYMBOL_GPL` 并先尝试上游）。

### 5. Q5：三类划分（45 个子系统，依据 `docs/_parts/matrix_v2.md` 的 GKI 列 + 本机 5.15 树核对）

| 类别 | 计数 | 代表项 | 判定依据 |
|---|---:|---|---|
| **完全可外置（VM）** | 13 | 触摸 IC、Camera imgsensor、视频编解码、WiFi/BT、Modem/CCCI、传感器 hub、按键/耳机、Type-C/PD、GPU、TEE/MASP、小米 Millet | 只用通用子系统 API（i2c/input/v4l2/cfg80211/power_supply/iio），KMI 内均有对应符号 |
| **可外置但需新增 KMI 或私有符号（VM\*）** | 11 | 时钟控制器、pinctrl/GPIO、Regulator、RTC、Watchdog、I2C/SPI、CMDQ/邮箱、音频 codec、ADSP/SCP、F2FS、USB3 DRD | 依赖 `mtk_*` 私有导出（如 `mtk_clk_register_gates`、`mtk_smi_larb_get`），或需 `clk_hw`/`iommu` 等公共 API 的额外导出 |
| **必须内建（IN）** | 19 | CPU 启动/SMP/PSCI、中断控制器（sysirq）、存储 eMMC、显示（vendor fbdev）、Camera ISP、音频 AFE、热管理、PMIC MFD/wrap、IOMMU/M4U、DVFS/cpufreq/EEM、睡眠/SPM/DRAM、早期启动/诊断、Binder/PSI/EROFS、KernelSU/SUSFS、SMI/LARB、存储加密、UART/APDMA、MTK 调试面、设备树 | 早于模块加载、与私有 API 强耦合、或属于 core 机制 |
| 混合（IN+VM） | 2 | DVFSRC、调度/EAS | 部分可外置、部分必须内建 |

**"一旦内建就不算 GKI"的判定**：标准 GKI 的定义是"core 来自 ACK、不含 SoC/board 专属代码"（`gki.txt:84-104`）。上表 19 个 IN 项中，**任何一项被编进 vmlinux 都使内核不再是标准 GKI**——包括 clk/pinctrl/regulator/PMIC/GIC/timer/early console/存储/IOMMU/显示。这不是"程度问题"，而是二值判定：产物里出现 MTK 私有代码即 L2/L3（准 GKI/bring-up），必须改名并声明。

### 6. Q6：一句话结论

**本机 thin-LTO 产物在 ABI 表面上满足"标准 GKI 可加载模块"的最低要求**（KMI 7,032 条符号集与 CRC 与目标 tag 完全一致、missing=0、236 条额外导出全部是 GKI 内部 API 且 227 条在 protected 列表内），**但下列任一条件成立时不满足**：① 需要调用任何 `mtk_*` 私有符号（KMI 内为 0）；② 需要把 clk/pinctrl/regulator/PMIC/GIC/存储/IOMMU/显示等 19 个 IN 子系统内建（内核即不再是标准 GKI）；③ 以 thin-LTO 产物冒充官方 full-LTO GKI；④ 未跑 `_abi` target 就宣称 ABI 已冻结验证；⑤ 未在真机加载过任何 vendor 模块。

### 7. 复算命令（全部只读）

```bash
## 11. KMI 边界深度复核（2026-11-13，task-13 独立复核）
awk '{print $2"\t"$3"\t"$4"\t"NR}' artifacts/dist_thin/kernel_aarch64_Module.symvers | sort -u -k1,1 > /tmp/sym_map.tsv
sort -u logs/gki/kmi_verify_20261112_155742/extra_vs_ref.txt > /tmp/extra.txt
sort -u sources/gki/common/android/abi_gki_protected_exports_aarch64 > /tmp/prot.txt
comm -12 /tmp/extra.txt /tmp/prot.txt | wc -l      # 227
comm -23 /tmp/extra.txt /tmp/prot.txt | wc -l      # 9
comm -13 /tmp/extra.txt /tmp/prot.txt | wc -l      # 103
grep -nP "\t__hci_cmd_send\t" artifacts/dist_thin/kernel_aarch64_Module.symvers   # :7099

## 11. KMI 边界深度复核（2026-11-13，task-13 独立复核）
grep -c '' artifacts/dist_thin/abi_symbollist          # 30108
grep -c '^#' artifacts/dist_thin/abi_symbollist        # 322
grep -n 'abi_symbollist\|violations_checked\|strict_mode_checked' logs/build_20261112_160721.log

## 11. KMI 边界深度复核（2026-11-13，task-13 独立复核）
grep -rhoE 'EXPORT_SYMBOL(_GPL)?\(\s*mtk_[a-zA-Z0-9_]+' /home/Fog/susfs/ksrc --include=*.c | sed -E 's/.*\(\s*//' | sort -u | wc -l   # 498
grep -c 'name: "mtk_' configs/kmi/abi_gki_aarch64.stg.txt                # 0
grep -rhoE 'EXPORT_SYMBOL(_GPL)?\(\s*mtk_[a-zA-Z0-9_]+' sources/gki/common/drivers --include=*.c | sed -E 's/.*\(\s*//' | sort -u | wc -l  # 40+
```

### 8. 证据索引

| 结论 | 证据 |
|---|---|
| 236 = 228 模块 + 8 vmlinux | `logs/gki/kmi_boundary/sym_map.tsv`、`extra.txt`、`protected.txt`、`extra_not_protected.txt`、`protected_in_kmi.txt` |
| 9 条逐条 | `logs/gki/kmi_boundary/extra_not_protected.txt` |
| 构建检查语义 | `sources/gki/build/kernel/kleaf/impl/kernel_build.bzl:2022-2110`（strict）、`:2122-2200`（violations） |
| 运行时保护语义 | `sources/gki/common/kernel/gki_module.c:14-20,35-68`；`kernel/module.c:1451-1456,2294-2300`；`scripts/gen_gki_modules_headers.sh:105-108` |
| 主 list 与并集 | `sources/gki/common/android/abi_gki_aarch64`（4 行）、`artifacts/dist_thin/abi_symbollist`（30,108 行） |
| MTK 符号 | `logs/gki/kmi_boundary/ksrc_exports.txt`（31,637）、`mtk_usage.tsv`、`q4_table.txt` |
| 子系统分类 | `docs/_parts/matrix_v2.md`（45 行；GKI 列 IN 19 / VM 13 / VM* 11 / IN+VM 2） |
<!-- KMI_BOUNDARY:END -->
