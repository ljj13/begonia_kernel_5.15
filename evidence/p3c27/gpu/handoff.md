# P3-C.27 / P4 GPU：MT6785 只读 MFG 时钟与未实现项

## 结论

- **实际消除 1 个 compile-only stub：`mt_gpufreq_get_cur_freq`。** 它不再无条件返回 0，而是通过现有 MT6785 通用时钟框架读取 `mfg_sel` 的速率和整条门控状态。没有固定频率、虚拟 OPP 或伪造成功。
- **新增的是 GPU 侧只读时钟观察 API/平台消费胶水，不是新的时钟 provider。** CCF provider 已存在于真实 5.15 common 的 `clk-mt6785.c`；本工作没有注册第二套 provider，也没有修改 common、公共 Kbuild、BUILD、配置、Makefile、Kconfig 或 DT。
- 其余 **3 个仍是 stub**：`mt_gpufreq_power_control_enable`、`mt_gpufreq_power_control_disable`、`ged_dvfs_get_last_commit_idx`。前两个仍是空函数；第三个仍需有效的 DVFS provider、OPP 历史和当前有效 OPP，不能用实际时钟或请求频率替代。
- 得到新的、实际编译并链接了时钟查询代码的 build-only `mali_kbase.ko`。**未上机，未运行任何设备操作，未生成/覆盖设备镜像，未提交 git，未改 TASK_REPORT。**

## 源码与真实依据

仅修改 GPU 外部树 `/home/Fog/projects/kbase_attempt/midgard` 的三个文件：

1. `include/mtk_gpufreq.h:41-58`：保留旧 unsigned 返回值定义，增加 `struct mtk_gpu_clock_status` 和 `int mtk_gpu_clock_read_status(...)`。字段包含 `rate_khz`、`mux_enabled`、`mfgcfg_enabled`、`gate_enabled`（前两项的逻辑与，表示完整路径）。
2. `platform/mtk_platform_common/mtk_vendor_stubs_5_15.c:33-108`：
   - `mtk_gpu_clock_get()` 用 `of_find_compatible_node` 找 `mediatek,mt6785-topckgen` / `mediatek,mt6785-mfgcfg`，构造一个 clock specifier（不需要 GPU 消费端 DT 的 `clocks` 属性），调用内核真实导出 `of_clk_get_from_provider()`。这实际查询已注册 onecell provider；节点不可用/未注册时负 errno 原样成为查询错误。
   - `mtk_gpu_clock_read_status()` 用 `TOP_MUX_MFG` 查询 `mfg_sel` 的 `clk_get_rate()`（CCF Hz），换成最近整数 kHz；用 `MFGCFG_BG3D` 的 `clk_hw_is_enabled(__clk_get_hw(gate))` 查硬件状态位，同时检查 CCF 中 `mfg_sel` 自己的门控模型 `mtk_mux_gate_clr_set_upd_ops`。CCF 对无可用速率/未解析父时钟返回 0 时返回 `-ENODATA`，不把 0 当成功；查找错误则 `-EPROBE_DEFER`/`-ENOENT` 等。NULL 参数为 `-EINVAL`。所有成功路径 `clk_put` 两个 clock，并 `of_node_put` 两个节点。
   - 旧 `mt_gpufreq_get_cur_freq()` 保留 unsigned kHz ABI。只有完整路径真正 enabled 且速率为正才返回 kHz；否则返回 0 表示不可用/门控关闭，不调用任何写时钟/改频/使能 API。旧调用者无法区分“门控关闭”和“错误”，故新 caller 使用 int API。
3. `platform/mtk_platform_common/mtk_mfg_counter.c:517-526`：PMU 活跃周期只能由实际在跑的 GPU 时钟累计。此调用点改用 `mtk_gpu_clock_read_status()`；查找失败、未完整使能或速率无效时置 `PMU_NG` 并跳到既有 `FINISH` 清理，不再拿旧 unsigned 0 猜频率。有效时才把 `clock.rate_khz` 给既有周期算式。

H/w 来源：真实 common `drivers/clk/mediatek/clk-mt6785.c` 的 topckgen/apmixed/mfgcfg 注册；`include/dt-bindings/clock/mt6785-clk.h` 的 `TOP_MUX_MFG=4`、`MFGCFG_BG3D=1`；vendor 4.14 `clk-mt6785.c` 的 `mfg_parents` 顺序/字段和真实 MFG gate。`mali_kbase` 的 `MODULE_LICENSE` 是 GPL，满足所导入 GPL CCF/OF 符号的许可要求。

### 读数的严格含义

- `rate_khz` 是 CCF 缓存的选中 MFG 源速率（不是请求频率、不是 DVFS target、不是最后提交 OPP，也不是电压）。
- `mux_enabled && mfgcfg_enabled` 才把该源速率认作实际交付到 `mfg_cfg_bg3d` 下游的时钟；否则仅保留未门控的源频率诊断值，旧函数返回 0，PMU caller 报 `PMU_NG`。
- 未实现任何改 parent/divider/gate 的写入；未调整 VGPU11、VSRAM_GPU、SCPSYS MTCMOS 或电源电压。

## 剩余阻塞与集成注意

- **`mt_gpufreq_power_control_enable/disable`**：真实 GPU 供电需要 MT6785 SCPSYS MFG domain（async/core power domain、MTCMOS 顺序、SRAM/低漏 GaN 等）以及 DVFSRC/PMIC regulator 安全约束。当前 GKI common/目标 DT 不具备完整可证的这条供电协议；空函数不能当成上电成功。强行写寄存器有破坏设备风险，本次禁止，没有实作。`mt6785.c` MT6785 GPU PM callback 仍会 raw MMIO，随后调用这些空函数并设自己的 on 标志，所以 **产物只证明可编译/链接，不能宣称可在设备上安全上电或运行**。
- **`ged_dvfs_get_last_commit_idx`**：它是 GED 的“最后提交 OPP 索引”语义，不是 MHz/kHz。baseline 没有实际 GED/DVFS provider、可验证有效 OPP 历史或当前有效 OPP；不能把 `mfg_sel` 实测速率当这个 index，也不能返回虚构索引。仍 0。
- 当前 GPU board DT 未包含这些 vendor 的 gpufreq/GED 节点；本实现是已有 CCF provider 的只读消费者，不要求改公共 DT/Kconfig。**运行时是否找到两 provider、读到有效父速率、门控位确切状态，仅静态构建未验证**。
- 真实 common 当前 `mfg_sel` 用的是 `MUX_GATE_CLR_SET_UPD`，vendor production 是 `MUX_CLR_SET_UPD`；这可能是 provider 自身模型的差异。新 API 保守地同时报告 mux 与最终 MFG gate，未改公共 provider。若 mux gate 位23在硬件不表示实际门控，应由 common/CCF provider owner 核对修正，不能在 GPU 外部伪造 is_enabled。
- 公共 BUILD/common/modules.bzl/configs/Makefile/Kconfig 未改，无此类集成需求。外层 M 树的旧输出配置是复用历史 flags，未宣称 fresh v30 kernel/provider 重建。

## 构建与哈希证据（build-only）

工具链真实 clang r487747c，arch arm64，`LLVM=1`；将旧 out 复制到证据目录 `out_build` 后使用，绝不写冻结的 `out_p3c18_v24`。最终命令由 `make -C sources/gki/common O=<evidence>/out_build M=/home/Fog/projects/kbase_attempt/midgard ARCH=arm64 LLVM=1 CONFIG_MTK_PLATFORM=mt6785 CONFIG_MALI_PLATFORM_NAME=mt6785 CONFIG_MALI_MIDGARD=y CONFIG_MALI_PLATFORM_THIRDPARTY=y CONFIG_MALI_MIDGARD_DVFS=y ...` 驱动：

1. 明确目标重编两个修改的 GPU `.o`，确认先前的旧对象被实际替换。
2. 用记录的真实 `llvm-ar cDPrsT mali_kbase.o @mali_kbase.mod` 重建 kbase ThinLTO archive；用记录的真实 `ld.lld ... -r -o mali_kbase.lto.o ... --whole-archive mali_kbase.o` 生成新 LTO native object；最后 `make ... modules` 重新 MODPOST、重编 `.mod.o` 并 `ld.lld` 链接最终 `mali_kbase.ko`。曾出现仅 modpost 导致旧代码仍返回 0 的中间产物，已检查反汇编发现并丢弃，随后强制重建 aggregate/LTO/最终链接；**以最终 `build_final.log` 与 `hashes_symbols.txt` 为准**。
3. 最终 `build_final.log` 有 `CC` 两个修改对象、`MODPOST`、`CC [M] mali_kbase.mod.o`、`LD [M] mali_kbase.ko`；无编译 warning/error。BTF 提示因没有 vmlinux 跳过，不是编译失败。
4. `modinfo`：license GPL，vermagic `5.15.216-00061-g57c1481ff527-dirty SMP preempt mod_unload modversions aarch64`，srcversion `A107726E322467640AB1FDB`。

最终实际产物：

| 产物 | 大小 | SHA-256 |
|---|---:|---|
| `mali_kbase.ko` | 36,471,224 | `c0e8c302bdd56ceeb237bc5d8341b7a71d5ee89a294c933b7872f58bb584b2f3` |
| `mtk_vendor_stubs_5_15.o` | 148,296 | `122cf5e2dbf9a825934403854a78d85ed1282c7211708690243745ec7caa06f6` |
| `mtk_mfg_counter.o` | 未在摘要首三行记录完整字节数 | `8ae5b6535123985ae4fdf8f375f16b24cdbed50320be5097758c0b6a99ed7312` |

修改前 M 树中已存在但非本任务保留哈希的旧产物（仅作为本树 before 对照）：`mali_kbase.ko` 36,344,136 bytes，SHA-256 `3d0559d98159c9d7c63c0c54372fbd6965ebd2002815bb5bf5220d416bb0912f`；旧 stubs `.o` 21,388 bytes `0fbfbcde…fa331`；旧 mfg counter `.o` 92,908 bytes `5af8a460…0c8f`。最终 module SHA 与大小均变化，且符号实现变化，不是仅改注释或字节相同。**现有材料不能把这些旧哈希证明为 v28/v29，故不声称与 v28/v29 字节相同或不同。**

最终 `llvm-nm`（模块内部）：

```
T mt_gpufreq_get_cur_freq      size 0x70
T mtk_gpu_clock_read_status   size 0x248
U __clk_get_hw
U clk_get_rate
U clk_hw_is_enabled
U clk_put
U of_clk_get_from_provider
U of_find_compatible_node
```

完整 LP64 地址、前后 hashes、GPL metadata 见 `hashes_symbols.txt`。`source.diff` 为实际改动的 unified diff；before 文本由当前三文件精确逆向本次编辑重构，仅用于 diff 统计。统计（逆向重构所以归属 GPU 外部源码）：header +15/-0，stubs +91/-3，mfg counter +13/-1，总 +119/-4，非注释有效 C/头文件逻辑。

## 证据索引

- `handoff.md`：本报告。
- `source.diff`、`diffstat.txt`：源码实际改动及统计。
- `build_final.log`：最终成功编译/链接日志（权威）。
- `hashes_symbols.txt`：最终实际哈希/大小、旧产物对照、定义与未定义符号、license/vermagic/srcversion。
- `out_build/`：仅从旧 out 复制的隔离编译输出副本，在证据目录内。
