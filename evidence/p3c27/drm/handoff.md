# P5 交接：MT6785 SMI / IOMMU native 5.15 data variant（build-only）

## 结论与边界

本次只新增可独立编译的 **MT6785 SMI COMMON、SMI LARB、IOMMU native data variant**，没有新增驱动算法、没有 DT 修改、没有 DRM 代码、没有主机组件图测试。两个真实 ARM64 kernel object 用本仓库 GKI 缓存生成的配置副本和捆绑 clang 17 编译成功（exit 0）。未运行任何设备操作、未加载驱动、未验证寄存器写序列；simpledrm Route A、begonia_dt_compat.c、公共 BUILD/modules/configs/Makefile/Kconfig/docs 均未改，未提交 git。

| 归属文件（common 下） | 新增 | 删除 | 实际内容 |
|---|---:|---:|---|
| `drivers/memory/mtk-smi.c` | 31 | 0 | `mtk_smi_larb_mt6785`、`mtk_smi_common_mt6785` 及两项 OF match |
| `drivers/iommu/mtk_iommu.c` | 29 | 0 | `mt6785_data` 及 `mediatek,mt6785-m4u` OF match |
| `drivers/iommu/mtk_iommu.h` | 1 | 0 | `M4U_MT6785` enum |
| 合计 | **61** | **0** | 仅必要驱动文件；无其他归属改动 |

`diff_stats.txt`、`changes.patch` 为源证据。

## 1. SMI COMMON / LARB（真实新增）

参考 `sources/ref/begonia-dev_14.0` vendor SMI：GEN2 MMU enable word 位于 `NON_SEC_CON(port) = 0x380 + port*4`，common `SMI_BUS_SEL = 0x220`；MT6785 vendor configuration 没有找到可独立于板级启动状态的安全 `SMI_BUS_SEL` 常量。

- LARB：`.config_port = mtk_smi_larb_config_port_gen2_general`，`.larb_direct_to_common_mask = 0`，OF `mediatek,mt6785-smi-larb`。沿用已有 Gen2 general callback（设置 port MMU 位并清 `F_MMU_EN/BANK_SEL`）；不虚构 direct-to-common LARB。vendor 通用路径还写 `COMMAND_GAP_EN`/带宽节流，本 native variant 未实现。
- COMMON：`.gen = MTK_SMI_GEN2`，`.has_gals = false`，`.bus_sel = 0`，OF `mediatek,mt6785-smi-common`。`bus_sel=0` 表示 resume 不重写 BOOT 的 BUS_SEL，不表示硬件上不存在路由配置。未建独立 gals clock；若真实 DT 把 gals 列为必需，native probe 可能不满足。
- 两项 OF match 合起来是实际新增代码，不等价于已验证设备 probe。

## 2. MT6785 IOMMU native data（真实新增，部分 flags 属保守推断）

证据链：vendor `sources/ref/begonia-dev_14.0/drivers/iommu/mtk_iommu_v2.c:4104-4163`（硬件初始化）；`drivers/misc/mediatek/include/mt-plat/mt6785/include/mach/mt_iommu_plat.h:167-168,253`；`.../mt_iommu_port.h:23-55` 及 larb 表。vendor `drivers/iommu/mtk_iommu.c:203` 证实 INV_SEL 0x038（GEN1）。

- 实际新增 `mt6785_data`：`m4u_plat=M4U_MT6785`；`flags=HAS_SUB_COMM|OUT_ORDER_WR_EN|WR_THROT_EN|PGTABLE_PA_35_EN`；`inv_sel_reg=REG_MMU_INV_SEL_GEN1`；`single_domain`；OF `mediatek,mt6785-m4u`。
- **fault TF_ID 解码依据**：vendor TF_ID=`(tf_larb<<7)|(port<<2)`，INT_ID TF 位 `[11:2]`。native 已有 `HAS_SUB_COMM` 取 COMM=`[11:9]`、SUB=`[8:7]`、port=`[6:2]`。MT6785 tf_larb 值：larb0/1/2/3=0/4/8/12，larb4 dummy，larb5=16，larb6=28，larb7(CCU)=24；于是 comm→实际 larb：0→0,1→1,2→2,3→3,4→5,6→7,7→6，sub 均为0。故 `.larbid_remap={{0},{1},{2},{3},{5},{0},{7},{6}}`（comm5 未用，占位0）。没有导入完整 vendor port-name 表；port 号由 native 通用位域解码。larb8(VPU)属于另一 m4u 实例，不在本 decoder 内。
- **flags 证据强弱**：`OUT_ORDER_WR_EN`：vendor 将 MISC_CTRL 的 IN_ORDER_WR 清0，native 同 flag 清 bits1/17；`WR_THROT_EN`：vendor 将 WR_LEN throttle-disable 写0，native 清 bits5/21；`HAS_SUB_COMM`：上述 TF_ID 编码只能由 COMM/SUB 字段覆盖。`PGTABLE_PA_35_EN` 为厂商支持宽 PA 的保守推断，未运行时证实。**刻意未置 `RESET_AXI`**：native RESET_AXI 会把 MISC_CTRL 写0，vendor 初始化却保留/设置 coherence bits0/16；native 非 RESET 路径只清 bits3/19、保留 boot 的 coherence 默认值，未显式置1，这是待验证差异。未置 `IOVA_34_EN`（仍32-bit IOVA）；未声明 HAS_4GB_MODE/BCLK；vendor v2 自己的时钟/PM/secure-bank 机制未迁移。
- 该文件可编译且 OF/data/remap 进入 object，但**不能据此声称可以在真实硬件安全 probe 或接管显示 DMA**。

## 3. 实际编译覆盖

在 `sources/gki/out/cache/0eb9931f/common`（既有 Bazel prepared output，symlink 到 common，原本 `CONFIG_MTK_IOMMU`/`CONFIG_MTK_SMI` 都未启用）复制到隔离的 `/tmp/drm_mt6785_out`；仅此临时 `.config` 用 `scripts/config -e MTK_IOMMU -e MTK_SMI` 后 `olddefconfig`，未改仓内任何 config。使用 `sources/gki/prebuilts/clang/host/linux-x86/clang-r487747c/bin/clang`，`ARCH=arm64 LLVM=1`，V=1 单对象目标：

```
make O=/tmp/drm_mt6785_out ARCH=arm64 CC=clang LLVM=1 \
  drivers/iommu/mtk_iommu.o drivers/memory/mtk-smi.o V=1
```

- **结果 exit 0**；真实 clang CC 两条；无 error/warning。`build_objects.log` 是完整 verbose 成功日志，`compile_summary.log` 摘录两条 CC 及无警告结论；`olddefconfig.log` 保存临时 config 变更。对象已复制到本目录 `mtk_iommu.o`（285308 bytes）、`mtk-smi.o`（195128 bytes）。
- `llvm-nm` 证实本地数据符号：`mt6785_data`、`mtk_iommu_of_ids`、`mtk_smi_common_mt6785`、`mtk_smi_larb_mt6785` 及两项 SMI OF ids（见 `*.nm.log` / `new_symbols.log`）。仅编译，不表示全局链接/导出 ABI；没有 full vmlinux/modules.link。
- 保留两次失败探索日志：`build_objects_attempt1_no_rule.log`（原始 prepared config 两符号未启用，Kbuild 无目标），`build_objects_attempt2_cmdline_only.log`（命令行变量未进入 autoconf，`struct mtk_smi_larb_iommu`/`MTK_SMI_MMU_EN` 不完整）。最终隔离 config 修正后成功。复现脚本 `build_objects.sh`。
- 未编译 `mtk_iommu_v1.o` 的替代实现或其他 vendor out-of-tree 代码；native 文件单对象覆盖不等于完整 IOMMU/SMI 子系统 link/运行。

## 4. 未实现 / 阻塞

- **DRM/KMS 组件全未实现**：没有新增 MMSYS component routing、DISP_MUTEX、OVL、RDMA、CMDQ driver/binding code，也未编译 DRM 单对象。前置证据仍缺 GCE 寄存器基址/事件/时钟、MMSYS/DISP 拓扑与复位/电源域、各组件寄存器描述；不能用上述 SMI/IOMMU variant 冒充显示 bring-up。simpledrm Route A 保持。
- 没有新建独立 dtsi/DT 规范化 source（也未改 begonia_dt_compat.c）；未做 component graph host test、没有新增 `tools/drm_*`。需后续在证实 clocks/power-domains/iommu port links 后写独立 Route B DT，不应把本 data variant 直接接入活 DT。
- Runtime 阻塞：缺 MT6785 SMI gals/总线选路/带宽、IOMMU coherent/时钟/reset/secure bank/完整端口映射的实证；仅 build-only。

## 5. 需要 lead 的精确集成

1. 采用 `changes.patch` 三文件追加片段；它们只增加 OF match/data/enum，不改变已有 MT2712/MT6779/... 行为。未改 BUILD.bazel、modules.bzl、Makefile/Kconfig；native `drivers/iommu/Makefile` 与 `drivers/memory/Makefile` 已按既有 `CONFIG_MTK_IOMMU`/`CONFIG_MTK_SMI` 有文件项时无需新增源文件列表，若完整构建未启用两符号，请在后续获准的 config 集成阶段由 lead 评估 `CONFIG_MTK_IOMMU=y`、`CONFIG_MTK_SMI=y`（本任务没有改 arch configs）。
2. 不把 `mediatek,mt6785-smi-common`/`-smi-larb`/`-m4u` 三个新 compatible 写入当前 Route A 活 DT，直到 lead 确认 Route B 隔離和 runtime 验证条件；build-only OF 表存在本身不会绑定路由。
3. 如需扩展：先审 IOMMU flags（特别 MISC_CTRL coherence/35-bit TTBR）与 SMI bus_sel/gals，再做独立 Route B DT/host graph 和 DRM 组件；不得依据本 handoff 下发设备命令。

## 证据索引（均在本目录）

`handoff.md`、`handoff.json`、`diff_stats.txt`、`changes.patch`、`build_objects.log`、`build_objects.sh`、`olddefconfig.log`、`isolated_config_delta.log`、两次失败尝试日志、`compile_summary.log`、`objects.txt`、`mtk_iommu.nm.log`、`mtk-smi.nm.log`、`new_symbols.log`、两个 `.o`。
