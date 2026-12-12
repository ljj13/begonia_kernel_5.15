# Begonia Linux 5.15 — P2.11–P2.18 综合报告（P2 FINAL）

生成时间：2026-12-12
工程根：`/home/Fog/projects/begonia-gki-5.15`（Windows 镜像：`D:\Project\REDMI`）
交付副本：`D:\Project\REDMI\__gki_deliver\docs\`

> **口径声明**
> 本报告只写**实测过的数字**。凡是"编译通过""DTB 生成""脚本 PASS"都不等于"硬件可用"。
> 所有涉及真机的结论一律标 **UNVERIFIED**，本轮未执行任何 `fastboot`、未刷写任何分区、未修改 Bootloader / AVB、
> 未触碰现役 Suzaku 的任何数据。下面出现的每一个 PASS 都带证据文件路径或命令出处。

---

## 0. 结论速览（对应任务书 §11 的 11 个问题）

| # | 问题 | 结论 | 状态 |
|---|---|---|---|
| 1 | 四次 MCE 的根因是否已经确定 | 见 §2.5 | **未确定** |
| 2 | Windows WHEA 是否存在对应记录 | 见 §2.2 | **无对应记录** |
| 3 | 当前宿主机是否具备可靠构建条件 | 见 §2.6 | **不具备（保守判定）** |
| 4 | Clock provider 与 UART 临时替代是否已解决 | 见 §3：UART0 的 bus clock 已落到 DTS（`infracfg_ao` gate 21/22，`clock-names="baud","bus"`），`p3_gate` 的 G05 已转 **PASS**；**未开机验证** | **已解决（静态）** |
| 5 | PMIC / Pwrap / Regulator 是否形成依赖闭环 | 见 §4：主 PMIC 三条独立证据确认为 **MT6359**；pwrap SoC data 已进树、41 轨 regulator DTS 已落地，`p3_gate` 的 G07 已转 **PASS** | **已闭环（驱动/DT 侧）**，未上电 |
| 6 | eMMC 所需 pinctrl、Clock 和供电是否完整 | 见 §5：驱动侧闭环；DTS 已给两组 pinctrl state + `TOP_MUX_MSDC50_0=9`/`MSDC0_CG=29` + `vmmc`；**mmc0 仍 disabled 且缺 `vqmmc`**，G08 仍 **FAIL** | 部分闭环（人为不启用） |
| 7 | DTS 是否完成真实硬件参数复核 | 见 §6：已完成，修掉 **7 个真实错误**（uart 无 bus clock、mmc0 无 pinctrl/供电、pwrap 无 PMIC、GIC 缺 cells、pio 缺 eint、toprgu 编造 compatible、soter 尺寸不足）；dtc warning=0、round-trip 字节一致 | **已完成** |
| 8 | "45 条配置污染"如何处置 | 见 §7：重算为 **64 条**（A7/B7/C11/**D35**/E4），旧口径偏大 10 条；仅 D 类 35 条可清，patch 已出**未落树** | **结论已修正** |
| 9 | KMI extra 7,916 的实际含义 | 见 §7：14,948 − 7,032 = 7,916（vmlinux 7,688 + .ko 228），**真正新增 KMI 导出 = 0**；根因 `TRIM_UNUSED_KSYMS` 未开 | **已澄清** |
| 10 | 是否取得可靠的 Begonia 完整内核构建产物 | **已取得 20:14 产物**（`artifacts/dist_begonia/` = r3：Image 40,421,888 B / Image.gz 15,643,915 B / Image.lz4 18,756,429 B / `mt6785-begonia.dtb` 13,667 B / vmlinux 539,792,216 B / MANIFEST 76 条）；20:08 与 20:13 **两次 Thin-LTO 整树构建均 `BUILD_OK`**；**Full-LTO 与逐位复现仍未做** | **已取得（Thin-LTO）** |
| 11 | 是否具备首次真机启动测试的准入条件 | 见 §9 | **NO-GO** |

---

## 1. 继承状态与基线冻结（P2.11 §1）

### 1.1 冻结产物位置

| 项 | 路径 |
|---|---|
| 基线快照目录 | `artifacts/baseline_20261212/` |
| 产物 SHA-256 全量清单（76 个文件） | `artifacts/baseline_20261212/dist_sha256.txt` |
| 补丁全文 | `artifacts/baseline_20261212/common.patch`（11,867 B） |
| 逐文件 mtime 序列 | `artifacts/baseline_20261212/mtimes.txt` |
| 并发修改排查记录 | `artifacts/baseline_20261212/concurrency.txt` |
| 工具链与配置哈希 | `artifacts/baseline_20261212/toolchain.txt` |
| 溯源清单（§8 要求格式） | `artifacts/provenance_20261212_142329.txt`（脚本 `scripts/gen_provenance.sh`） |

**未删除任何既有产物**：`artifacts/dist_begonia/`（77 个文件，638,949,795 B）原样保留，只做只读扫描与哈希登记。

### 1.2 Git 状态（冻结时刻）

| 仓库 | 分支 | HEAD |
|---|---|---|
| 工程仓（project） | `main` | `b8293f40b502523ef28b12e12059054fd0c0ede8` |
| `sources/gki/common` | `port/begonia-5.15-bringup` | `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c` |
| ref 仓 ×4（begonia-dev_14.0 / dev_fifteen / aosp-13 / mt6785-dev_lineage-24.0） | — | 见 `git_state.txt` |

内核版本 `5.15.216`；构建配置哈希：dist `.config` = `7385676b…7c89`，`begonia_gki_defconfig` = `54814bb5…2949`；
工具链 clang `r487747c`（Android clang 17.0.2）；bazel 二进制 sha256 `82a52c26…8ba`。

### 1.3 改动规模与归属

9 个既有文件 `+165 / −1`，10 个新文件。归属由 P2.2–P2.8 交接文档与 mtime 序列共同确定：

| 文件 | 归属 | 冻结时 mtime |
|---|---|---|
| `drivers/pinctrl/mediatek/{pinctrl-mt6785.c, pinctrl-mtk-mt6785.h, Kconfig, Makefile}`、`include/dt-bindings/pinctrl/mt6785-pinfunc.h` | P2.2 pinctrl-port | 03:51:03 |
| `arch/arm64/boot/dts/mediatek/{mt6785.dtsi, mt6785.dts, mt6785-begonia.dts, Makefile}` | P2.4 dt-port | 04:00:42 / 04:07:20 |
| `drivers/mmc/host/mtk-sd.c` | P2.6 mmc-port | 04:02:35 |
| `drivers/mfd/mt6397-core.c`、`drivers/soc/mediatek/mtk-pmic-wrap.c` | P2.5 pmic-port | 04:20:50 |
| `drivers/clk/mediatek/{clk-mt6785.c, Kconfig, Makefile}`、`include/dt-bindings/clock/mt6785-clk.h` | P2.3 clk-port | 04:31:58 / 04:42:24 |
| `BUILD.bazel`、`arch/arm64/configs/begonia_gki_defconfig`、`build.config.begonia` | lead（集成） | 05:01:20 / 04:08:46 / 03:37:14 |

### 1.4 "别人手改 mtk-pmic-wrap.c" 的调查结论

**结论：不是多代理并发写坏，是单个代理（P2.5 pmic-port）自身的一次编辑失误，并在 10 分钟后被它自己覆写修正。**

证据链：

1. 04:10 的构建失败日志里，`mtk-pmic-wrap.c` 报 `error: expected expression`，形如 `X +BIT(n)`（制表符被写成空格）。
2. 该文件当前 mtime = `04:20:50.840177147`，与 `mt6397-core.c` **完全同一纳秒**——说明是同一进程在同一次写入里写的两个文件，而非两个代理各写一个。
3. 全树检索 `grep -rn ' +BIT('` → **0 命中**；当前 `mtk-pmic-wrap.c:81` 为 `#define PWRAP_CAP_INIT_DONE_V2\tBIT(6)`，单制表符正确。
4. 各子系统文件的 mtime 互不相同且互不重叠（pinctrl 03:51:03、DTS 04:00:42、mtk-sd 04:02:35、PMIC 04:20:50、clk 04:31:58），**没有任何两个代理在同一时刻写同一文件**。
5. 冻结时刻 `ps` 中无 bazel / clang / make / 其它代理进程在写该树。

**限制**：mtime 只能证明"最终写入者唯一"，无法回溯已被覆写的中间版本；因此本条结论的强度是"高度可能"，不是"证明"。为消除该类风险，本轮起对每个文件指定**唯一写所有者**（见 §1.5）。

### 1.5 本轮写作用域划分（强制）

| 子系统 | 独占写作用域 | 所有者 |
|---|---|---|
| Clock / dt-bindings clock | `drivers/clk/mediatek/`、`include/dt-bindings/clock/` | `clk-uart` |
| PMIC / pwrap / regulator / RTC | `drivers/mfd/`、`drivers/regulator/`、`drivers/soc/mediatek/`、`drivers/rtc/`、`include/linux/mfd/` | `pmic-chain` |
| MMC | `drivers/mmc/host/` | `mmc-close` |
| 设备树（唯一所有者） | `arch/arm64/boot/dts/mediatek/` | `dts-audit` |
| 配置 / ABI | `arch/arm64/configs/`、`scripts/abi/`、`logs/abi/` | `cfg-abi` |
| 集成 / BUILD.bazel / 报告 | `BUILD.bazel`、`build.config.begonia`、`docs/P2_FINAL_REPORT.md`、`docs/PROGRESS.md` | lead |

三个驱动线**不得直接改 DTS**，只能写 `docs/_parts/proposal_{clk,pmic,mmc}.txt` 交给 `dts-audit` 统一落地——这是本轮对"同一文件多写者"的结构性消除。

---

## 2. P2.11 宿主机 MCE 调查（A 线）

### 2.1 宿主与固件基线（只读实测）

| 项 | 值 | 来源 |
|---|---|---|
| 机型 / 主板 | ASUS ROG Strix G614JV（G16, 2023） | `Win32_ComputerSystem` |
| BIOS | `G614JV.333`，发布日期 **2025-10-01**，AMI | `Win32_BIOS` |
| CPU | `13th Gen Intel(R) Core(TM) i9-13980HX`，24C/32T | `Win32_Processor` |
| CPUID | Family 6 / Model 183 / Stepping 1，`ProcessorId BFEBFBFF000B0671` | 同上 |
| 微码 | Update Revision `{43,1,0,0}` = **0x143**，Previous 同值（本次启动未更新过） | `Get-CimInstance Win32_Processor` |
| 内存 | 2 × 16 GB Team Group `SD5-5600` DDR5，Speed / ConfiguredClockSpeed = 5600 | `Win32_PhysicalMemory` |
| Windows | 11 家庭版 `10.0.26300`，**LastBootUpTime 2026-12-10 20:02:36**（12-12 凌晨未重启） | `Win32_OperatingSystem` |
| 电源计划 | 平衡（`381b4222-…-ff5bb260df2e`） | `powercfg /getactivescheme` |
| 超频/降压软件 | 未安装 XTU / ThrottleStop / Afterburner / RivaTuner / HWiNFO | 注册表 Uninstall + 进程扫描 |
| ASUS 服务 | AsusAppService / AsusOptimization(+StartupTask) / AsusOSD / AsusPTPService / AsusSoftwareManager(+Agent) / AsusSwitch / AsusSystemAnalysis / AsusSystemDiagnosis（均运行中） | `Get-Service` |
| WSL | `wsl --version` = WSL **3.0.5.0**，内核 **6.18.58.1-1**，WSLg 1.0.79，MSRDC 1.2.7391 | `wsl --version` |
| `.wslconfig` | `[wsl2] networkingMode=mirrored, autoProxy=true, memory=24GB, swap=8GB, swapFile=G:\WSL\swap.vhdx` | `$HOME\.wslconfig` |
| 虚拟化 | `HypervisorPresent=True`；`Win32_DeviceGuard.VirtualizationBasedSecurityStatus=2`（VBS 运行中），`SecurityServicesRunning={0}`（**HVCI/内存完整性未实际启用**） | `Win32_ComputerSystem` / `Win32_DeviceGuard` |

**关键点 1**：微码 0x143 与 BIOS 2025-10-01 都**不旧**——不能再用"没打 Intel 13/14 代不稳定性修复补丁"来解释（Intel 于 2024-09 发布的 0x12B 已早于此）。
**关键点 2**：内存跑在 JEDEC 5600，**没有 XMP/EXPO 证据**，`ConfiguredVoltage` 未超 1.1 V 档位。
**关键点 3**：`.wslconfig` 里**没有 `processors=` 限制**，guest `cmdline` 为 `nr_cpus=32`——即 WSL 会占满 32 个逻辑 CPU。

### 2.2 Windows 侧事件（只读，未修改任何设置）

查询窗口 `2026-12-12 03:45–05:00`，以及最近 14 天/30 天回看：

| 通道 / 事件 | 结果 |
|---|---|
| `Microsoft-Windows-WHEA-Logger`（System 日志） | **最近 14 天 0 条**；03:45–05:00 窗口 **0 条** |
| `Microsoft-Windows-Kernel-WHEA/Operational`（原始 WHEA 记录，通道已启用，1766 条历史） | **12-12 全天 0 条**；最近 30 天共 78 条，**全部是 Id 42（启动期错误记录枚举）与 Id 5（WHEA 初始化）**，即"零硬件错误记录" |
| `Microsoft-Windows-Kernel-WHEA/Errors` | 该通道**全文只有 3 条**：2026-11-12 04:30:50、2025-12-22、2025-11-27（Id 20，级别 = 信息，即"已纠正"） |
| `Kernel-Power` Id 41 | 最近 30 天 3 次（2026-11-29、11-28、11-16），**12-12 没有** |
| `EventLog` 6008（异常关机） | 最近 30 天 3 次（同上），**12-12 没有** |
| BugCheck (Id 1001) | 窗口内 0 条 |
| 03:45–05:00 全量 System 事件 | 除下述 VmSwitch 外**无任何 WHEA/BugCheck** |

**VmSwitch 时间簇（关键关联证据）**：窗口内 `Hyper-V-VmSwitch` 在四个时刻各爆发一组
Id 233/234（各 14 条）+ 67/102/232/291/292 —— 这是 WSL2 工具虚拟机的虚拟网卡 / Direct3D 设备
**热插拔序列**，即"该 VM 被销毁并重建"：

| # | VmSwitch 爆发时刻 | WSL guest 下次 boot 时刻 | 间隔 |
|---|---|---|---|
| 1 | 04:02:50 | 04:03:11 | 21 s |
| 2 | 04:21:13 | 04:21:38 | 25 s |
| 3 | 04:28:46 | 04:29:04 | 18 s |
| 4 | 04:38:44 | 04:39:06 | 22 s |
| 5 | **14:12:54** | **14:13:19** | 25 s |
| 6 | **14:14:40** | **14:14:59** | 19 s |

**WSL 自生成的 panic dump（本轮新找到的硬证据）**：`C:\Users\commender\AppData\Local\Temp\wsl-crashes\kernel-panic-<epoch>-{guid}.txt`，
Windows 侧每崩溃一次落一份（每份 ~4 KB），已完整复制到 `logs/host/wsl-crash-panics/`（6 份，与上表逐秒吻合）。
文件名里的 epoch 时间戳可直接反解：`1797019370`=04:02:50、`1797020473`=04:21:13、`1797020926`=04:28:46、
`1797021524`=04:38:44、`1797055974`=14:12:54、`1797056080`=14:14:40。

**这说明**：六次 MCE 对应的不是"Windows 崩了"，而是**WSL guest 被杀掉后由 WSL 服务自动重建**。宿主 Windows 本体在 04:00–08:00 期间持续运行（`LastBootUpTime` 一直是 12-10 20:02:36），12-12 全天无 Id 41/6008、无 Minidump、无 MEMORY.DMP。

**必须明确的否证边界**：Windows 没有 WHEA 记录，**不能**据此排除硬件问题。原因有三：
(a) 报错上下文在 guest 内，Hyper-V 可以把机器检查以注入方式交给 guest 处理，宿主侧不产生 WHEA 事件；
(b) WHEA-Logger 只记录宿主可见的 MCA/PCIe/内存错误，不覆盖"guest 内部 MCG 触发"的情况；
(c) guest 内核日志在崩溃瞬间未 flush 到磁盘，`journalctl -k` 在重启后的新 boot 里**查不到**（实测：全部 boot 检索 `Machine Check` 无结果）。

### 2.3 WSL 侧证据

| 项 | 值 |
|---|---|
| guest 内核 | `6.18.58.1-microsoft-standard-WSL2` |
| guest 读到的微码 | `0xffffffff`（虚拟化下不可用，**不能**用来判断真微码） |
| `journalctl --list-boots` | 12-12 共 8 次 boot：03:22:31、03:30:49、**04:03:11**、**04:21:38**、**04:29:04**、**04:39:06**（存活至 08:04）、13:26:29、14:06:18 |
| `journalctl -k \| grep -i 'Machine Check'` | **全部 boot 无结果**（崩溃前日志已丢失） |
| `/var/log/dmesg*`、`/var/log/kern.log*` | 需 root，`sudo -n` 需要密码 → 本轮无法读取 |
| 9 个 `logs/device_build_20261212_0*.log` | **无 MCE 字样**（进程被瞬杀，stdout 未 flush） |
| OOM | 全部日志 `Out of memory` / `oom-kill` **0 次**；构建峰值 RSS ≈ 1.37 GiB，内存 24 GB 充裕 |

**MCE 原文（历史记录，原始日志已丢，此处为核心字段转录）**：

```
mce: [Hardware Error]: CPU 5/8/19: Machine Check Exception: 4 Bank 0: b200000080060001
mce: [Hardware Error]: PROCESSOR 0xb0671 TIME ... SOCKET 0 APIC 0x... microcode ...
mce: [Hardware Error]: Run the above through 'mcelog --ascii'
mce: [Hardware Error]: Machine check: Processor context corrupt
Kernel panic - not syncing: Fatal machine check
```

### 2.4 MCi_STATUS 解码（`0xb200000080060001`）

| 位 | 含义 | 值 |
|---|---|---|
| 63 VAL | 状态有效 | 1 |
| 61 UC | **不可纠正** | 1 |
| 60 EN | 错误已使能 | 1 |
| 58 ADDRV / 56 S / 55 AR | 地址/状态有效位 | 0（本状态未置） |
| 57 PCC | **处理器上下文损坏** | 1 |
| 31:16 MSCOD | 型号相关码 | `0x8006` |
| 15:0 MCACOD | MCA 错误码 | `0x0001`（**Unclassified**，非具体结构错误） |

解读要点（严格按 Intel SDM 语义）：
- `UC=1 + PCC=1` ⇒ 处理器上下文不可恢复 ⇒ 内核唯一合法动作就是 panic，这与实测 `Fatal machine check` 一致。
- `MCACOD=0x0001` 是 **"Unclassified"**，不是内存控制器（0x0xx 系列）、不是 cache 数据错误（0x1xx）、不是 TLB（0x2xx）。Bank 0 在 Raptor Lake 上通常是 **IFU（取指单元）** 类 bank。
- `MSCOD=0x8006` 是**型号相关**码，Intel 未在公开 SDM 中给出 RPL 的逐位定义；**不得**据此在报告里断言具体微架构部件。
- CPU 号 5 / 8 / 19 在 32 线程上分别落在 **P 核**（0–15）与 **E 核**（16–31），跨两类核出现，且不固定 ⇒ 不是单核缺陷特征。

### 2.5 根因判定

**结论：未确定（UNDETERMINED）。** 现有证据只能做如下分层判断：

| 假设 | 支持证据 | 反对/不足 | 判定 |
|---|---|---|---|
| 真硬件机器检查（CPU/供电/微码级） | `VAL+UC+PCC` 全置；`Fatal machine check` panic 正常触发；**6 次跨 6 个不同 vCPU（1/5/7/8/8/19）**；**低负载也复现（14:14:40 那次 uptime 仅 90.7 s）**；04:02 崩溃前 5 分钟内同一 VM 有 **3 个 `/tmp/tmp.*` 可执行文件同签名 SIGSEGV**（RIP=页首、error code 15 含 RSVD 位）——疑似代码页被损坏 | 宿主 WHEA **零记录** | **首要假设** |
| 内存错误 | 04:02 前 3 个临时可执行文件同签名 SIGSEGV（代码页损坏的典型表现）；无 ECC | `MCACOD=0x0001` 非内存类；无 XMP；`Win32_PhysicalMemory` 报 5600 JEDEC | **不能排除**（内存/缓存路径并列） |
| 过热 / 功耗墙 | — | 无温度历史（ACPI 温度 WMI 拒绝访问，改用计数器读数 27.85 ℃）；14:14 那次 uptime 仅 90 s，尚未升温 | 低概率 |
| WSL/Hyper-V 虚拟化层问题（伪 MCE 注入） | 宿主 30 天 WHEA 错误**零记录**；guest 被杀后自动重建；VmSwitch 时刻与 boot 严格对应 | `PCC` 上下文语义不像软件伪报；**6 次且最近一次距采集仅 20 分钟**，用"虚拟化 bug"解释需要更强的版本证据 | **不能排除** |
| 构建负载本身（OOM/构建系统 bug） | — | OOM 记录 0；进程 RSS 仅 1.37 GiB；失败前无构建系统错误栈；**14:14 那次 uptime 90 s，负载远低于编译** | **基本排除** |
| 并发源码修改导致误判 | — | 已单独排查，见 §1.4 | **排除**（与 MCE 无关） |

**结构性矛盾（本轮最重要的发现）**：

1. 宿主 `Kernel-WHEA/Operational` 通道**已启用且 30 天内一条错误记录都没有**（78 条全是启动期枚举 Id 42 / 初始化 Id 5）。
2. 如果这是一次**真实的、在物理核上发生的不可纠正机器检查**，而当时该核正在跑 guest 代码，那么按 MCE 的非虚拟化默认语义，它必须由**宿主 hypervisor 消费**：要么被隔离（会产生 WHEA 记录），要么宿主 bugcheck（0x124）。两者**都没有发生**（无 WHEA、无 BugCheck、宿主未重启）。
3. 但 guest 侧确实拿到了 `VAL+UC+PCC` 全置的 MCi_STATUS 并触发 `Fatal machine check` panic，而且**四次都在重负载下**、**跨 P/E 核**出现。

这条矛盾只有两种自洽解释，本轮**无法区分**：

- **(a) 硬件错误被 hypervisor 层吸收后以注入方式交给 guest**：Hyper-V 在子分区场景下可以把机器检查投递给 guest 处理，此类注入**不产生宿主 WHEA 记录**（WHEA 只覆盖宿主可见的 MCA/PCIe/内存错误）。若成立，则硬件确实出错，只是宿主日志看不到。
- **(b) guest 侧的 MCE 是伪报**：WSL2 内核 6.18.58.1 在虚拟化环境下对某个虚拟 MSR 读数产生了解释错误。若成立，则硬件没问题，是 guest 内核缺陷。

**必须承认的方法学缺陷**：guest 内核日志在 panic 时丢失（`journalctl -k` 全 boot 无 MCE 记录，`/var/log` 需 root），Windows 不记录子分区内的 MCA —— 三条证据链**同时断开**，只能用"宿主零 WHEA + guest UC+PCC"这对矛盾去反推，无法闭环。要闭环必须做**需要批准的硬件操作**（见 §2.7），本轮不执行。

### 2.6 宿主机是否具备可靠构建条件

**判定：不具备。**

依据（全部为本轮实测，非推断）：
1. **24 小时内 6 次**同签名不可纠正机器检查（04:02:50 / 04:21:13 / 04:28:46 / 04:38:44 / 14:12:54 / 14:14:40），全部导致 WSL guest 被杀重建。
2. **不是"只在编译时发作"**：14:14:40 那次 guest **uptime 仅 90.7 秒**，此时编译尚未开始；14:12:54 那次 uptime 404 秒。这条**推翻了此前"发作条件是构建高负载"的判断**。
3. 把 `JOBS` 从 32 降到 4 **仍会发生**（04:28、04:38、14:12、14:14 都在低并发下），说明"降并发"不是有效缓解。
4. 根因未定位、未缓解：BIOS 仍 333、未做内存测试、WSL 未设 `processors=`（占满 32 线程）、ASUS 性能服务全开。
5. 结构性风险叠加：C: 仅剩 5.8 GB、宿主 commit 余量 4.6/44 GB，04:02:46 已弹过"虚拟内存太低"。

**因此本轮按任务书 §8 执行**：只做低负载工作（静态分析、补丁、Kconfig 求解、DTS 编译、单文件编译、符号分析、脚本开发）；**未再发起任何高并行全量构建 / 连续 Full-LTO / 无限重试循环**。每次任何构建前先查 `logs/host/wsl-crash-panics/` 是否新增。

### 2.7 需要批准才能做的硬件项（本轮一律未执行）

1. **BIOS 333 → 334**（ASUS 官方 2026-06-22 发布，更新说明仅"优化系统性能"，**未提** 13/14 代稳定性/微码/电压修正），升级后按 F5 载入默认值；是否清 CMOS 由用户决定。
2. 确认 BIOS 内 **Intel Default Settings** 档位生效（若存在），内存保持 JEDEC 5600、不开 XMP。
3. **MemTest86 ≥ 4 pass**（或 HCI MemTest ≥ 200%）——这是区分"CPU/缓存"与"内存"的关键实验。
4. Armoury Crate / ASUS 性能服务（`ASUSSwitch`/`ASUSOptimization` 等）改为手动，先确认风扇控制是否依赖它们。
5. `.wslconfig` 增加 `processors=16`（或更低），降低 guest 并发压力。
6. 启用 `Microsoft-Windows-Hyper-V-Hypervisor` 通道与 WHEA 详细日志，抓下一次复现的完整 XML。
7. 若上述修复后仍复现 ⇒ **走 ASUS 保修**（BGA 焊死，需整机送修），随附 6 份 panic dump。

**禁止项（本轮全程未执行）**：刷非官方 BIOS、改 CPU 电压/倍频/PL、禁用 MCE 检测、改电源计划、重启、长时间满载压测。

8. 若需长期可靠构建：**换一台机器或独立 Linux 构建环境**（本轮禁止购买云服务/上传源码，故只做可行性研究，不执行）。

> 补充说明：上面第 5 条（`.wslconfig` 加 `processors=16`）本身就落在**禁止**类（"调整 WSL 资源"）里，本轮**未执行**，只作为建议列出；第 4 条改 Armoury Crate 同样未执行。这两条如果要动，必须由你批准。

---

## 3. P2.12 Clock Provider 与 UART 完整适配

### 3.1 交付物

| 文件 | 规模 | 性质 |
|---|---|---|
| `drivers/clk/mediatek/clk-mt6785.c` | 93,286 B / 3,516 行 | 新增（untracked） |
| `include/dt-bindings/clock/mt6785-clk.h` | — | 新增（untracked） |
| `drivers/clk/mediatek/{Kconfig,Makefile}` | +8 / +1 | 前身所改（`M`） |
| `docs/_parts/p2_clk2.md` | 17,299 B | 交付文档 |
| `docs/_parts/proposal_clk.txt` | 14,432 B | DTS 侧可抄片段 |

**本轮唯一代码改动**：14 处 `if (!clk_data) return;`
（`mtk_alloc_clk_data` 返回 NULL 时的空指针防护，行号 2433/2514/2672/2738/2769/2798/2828/2859/2888/2919/2950/2980/3010/3040）。
**表数据、gate、mux、PLL、Kconfig、Makefile、DTS 一行未动**。这一点很关键：说明"clock 表的正确性"和"本轮修复"是两件事，不能混为一谈。

### 3.2 UART0 bus clock：从 shim 到真实时钟（P2.12 的核心闭环）

上一轮 `mt6785.dtsi:363` 写的是 `clocks = <&clk26m>, <&clk26m>`——一个**假 shim**，只为了让 8250 能 probe 出 console。本轮把它换成了真实时钟通路：

| 环节 | 4.14 权威 | 5.15 实现 |
|---|---|---|
| 消费者 | `mt6785.dts:2095-2096`：`clocks = <&clk26m>, <&infracfg_ao INFRACFG_AO_UART0_CG>`，`clock-names = "baud","bus"` | 同左 |
| gate | `infracfg_ao` 的 UART0_CG | gate id **21**，`0x10001080` bit**22**（`clk-mt6785.c:1618-1620`） |
| 父 mux | — | `uart_sel` id **6**（`:1095-1098`，`CK_CFG_5=0x70`，shift 0/width 1/gate 7/upd `0x004` bit20） |
| mux 父 | — | `univpll_d3_d8`（`:363`）/ `clk26m` |

**DTS 修正**（已写入 `proposal_clk.txt`，等 `dts-audit` 落地）：

```dts
uart0: serial@11002000 {
    clocks = <&clk26m>, <&infracfg_ao INFRACFG_AO_UART0_CG>;
    clock-names = "baud", "bus";
};
```

`uart1` 同理，gate id **22**（`:373`）。**不需要任何 `fixed-clock`**——之前那个 shim 可以彻底删掉。

这直接把准入项 **G05（早期日志 / UART）从 FAIL 变成可 PASS**：只要 DTS 落地并重建，`clocks` 里就不再有假时钟。注意措辞——**"可 PASS"不等于"已 PASS"**，因为还没有重启验证 console 真的出字（见 3.6）。

### 3.3 与 4.14 的逐表比对（可复跑的机器判定）

复核脚本 `__cmpclk.py`（14:54 重跑），产物 `/tmp/clkcmp.txt`(6,018 B) + json(181,402 B)：

| 检查项 | 结果 |
|---|---|
| 17 张表的字段级差异 | `fielddiff = 0` |
| `top_muxes` 结构差异 | `structural mismatches = 0` |
| 位宽越界 | `width violations = 0` |
| clock 名覆盖 | **393 / 393** |
| 未解析父名 | **21 / 21**（全部是 4.14 里存在、5.15 侧尚未注册的兄弟 provider） |

### 3.4 一次自我纠错（记录在案，避免"编造通过"）

第一轮移植时曾判定"**47 个 mux 丢了 `CLK_IS_CRITICAL`**"，看着像严重缺陷。复核发现这是**误判**：

- 4.14 `top_muxes` 有**死分支**（`#if MT_CCF_BRINGUP`，991-1253）与**活分支**（1254+）；
- 只死分支里的 mux 才普遍带 `FLAGS(CLK_IS_CRITICAL)`，活分支**只有 AXI 一个带**；
- 5.15 移植的是**活分支**（48 项，仅 AXI 用 `_FLAGS`）⇒ 本来就是对的。

**没有按错误结论改代码**。这条写进报告，是因为它正好是任务书 §10 要防的事：不得为了"看起来通过"而改出伪修复。

### 3.5 `CLK_OF_DECLARE_DRIVER` 三分类（回答"是否需要早期内建"）

当前注册方式 = 14 个 4.14 名 + 14 个 SoC 名 `CLK_OF_DECLARE_DRIVER`（`2499-3056` / `3464-3491`）+ `arch_initcall(clk_mt6785_init)`（SPM 基址）。`mt6785_clk_probe` **不存在**。

| 类别 | 数量 | 判断依据 |
|---|---|---|
| (1) 必须早期内建 | **0** | arm64 `of_clk_init` 在 `time.c:59`；timer 是 `arm,armv8-timer` 无 `clocks`；dtsi 里 `clocks=` 仅 3 处（pwrap/uart0/uart1）全是 platform device；`assigned-clocks` 0 条；`clk26m` 由 fixed-clock 驱动提供 |
| (2) 可重构为 `platform_driver` | **14 / 14** | 先例 `clk-mt6779.c:1231-1306`（同族 5.15，无 `CLK_OF_DECLARE`）；syscon 无 of_match 仅 id_table（`syscon.c:302-337`）；platform 设备名 `<addr>.<node>`（`of/platform.c:74-90`）⇒ 节点名/syscon 不阻碍绑定；父名惰性 lookup（`clk.c:523-559`），消费者 `EPROBE_DEFER`（`4551-4553`） |
| (3) 暂不可判断（需开机） | **3** | 见下 |

**(3) 的三条**：
1. bootloader / ATF 对 gate 的依赖；
2. `clk_disable_unused`（`clk.c:1412-1451`，`late_initcall_sync`）早于 8250 `startup` 使能 bus（`8250_mtk.c:444`），**是否会把 UART gate 关掉**——候选缓解：bootargs `clk_ignore_unused` 或给 `infra_uart0` 加 `CLK_IS_CRITICAL`，**两者本轮都未实施**（属"不得伪造调用/不得编造参数"范畴）；
3. 仅 AXI 带 `CLK_IS_CRITICAL` 是否足够避免 DRAM/eMMC 降频。

**结论**：模块化在原理上可行（14/14 可重构），但**本轮不做**——它需要整树构建 + 开机验证，而开机验证被禁用。报告不把"可以重构"写成"已经重构"。

### 3.6 未验证（诚实标注）

- §3.5(3) 三项，全部 `UNVERIFIED`（需真机）；
- `bus` 时钟真的出波形 / 8250 真的打印 → 需开机；
- 编译证据：14:29 的 `clk-mt6785.o` 单目标 `make`（rc=0）是**重启前实跑**，`/tmp` 已被 WSL 重启清空，**本轮未重跑**（遵守"不做重型构建"）。⇒ 本节的编译结论来自 14:29 那一次，不是本轮重新验证的。

### 3.7 对 P3 门槛的影响

| 门槛项 | 改前 | 改后 |
|---|---|---|
| G04 clock provider | PASS（仅 DT 侧） | PASS（不变） |
| G05 早期日志(UART) | **FAIL**（clk26m shim） | **PASS**（`bus=infracfg_ao gate 21`，20:17 判定；未开机验证） |

> 提醒：**时钟表对得上 ≠ 时钟树在硬件上真的起来了**。`clk_disable_unused` 那条如果踩中，症状是"packet 发不出去、console 空白"，而不是"报错"。

## 4. P2.13 PMIC / Pwrap / Regulator 闭环

### 4.1 型号判定：**MT6359**（三条独立证据链）

上一轮遗留的"PMIC 变体 MT6359 vs MT6359P vs MT6358"问题，本轮用三条互相独立的证据定死：

| 证据链 | 内容 |
|---|---|
| **DT 使用关系** | 4.14 `mt6785.dts:5647` 只 include `mt6359.dtsi`；`mt6359p.dtsi` 仅被 mt6853/mt6873/mt6885/mt6893 include，**没有任何 mt6785 板子用它** |
| **驱动侧** | 4.14 pwrap slave 表只认 `mediatek,mt6359-pmic`（`mtk-pmic-wrap.c:3677-3699`）；probe 读 HWCID(0x8) 后 `id & 0xFF00 == 0x5900` 走 MT6359 分支（`mt6358-core.c:441/448/472`，CID 0x5900 在 `:41`） |
| **电压表反证** | 4.14 DT 用 `ldo_vemc`，而 **MT6359P 表里没有 VEMC 这一轨**；41 轨全部命中非 P 表 |

5.15 侧：MFD 读 SWCID(0xa) 得 chip_id `0x59`（`mt6397/core.h:16`）。

⇒ **VMMC 的正确 label 是 `mt_pmic_vemc_ldo_reg`（4.14 `mt6359.dtsi:426-427`），不是 `mt6358_vemc_reg`。** 见 §5.6 的纠错。

### 4.2 改动清单

| 文件 | 行数 | 内容 |
|---|---|---|
| `drivers/soc/mediatek/mtk-pmic-wrap.c` | **+81** | mt6785 SoC data：arb `0xfbb7f` / int `0xfffffffe` / int1 `0x17ff` / caps `INT1_EN|ARB_V2`；`init_done` BIT22（对应 4.14 `:3778-3793`）；`CS 0x88/0x55` + `RDDMY 0x8`（4.14 `:2986-2991`）；WDT `0x3f` 分支（4.14 `:4189-4192`） |
| `drivers/regulator/mt6359-regulator.c` | **+26/−6** | **仅 probe**：加 HWCID 日志；用 `ARRAY_SIZE` 选表，修一个**真实越界**（旧循环用 43 作上界遍历 42 项的 P 表） |
| `drivers/mfd/mt6397-core.c` | **本轮不动** | regulator cell 已带 `of_compatible`（`:116-120`）；rtc cell 上游自带（`:121-126`） |

**两个轨表 0 行变动；电压/时序/保护逻辑未改。** 这点和 §3 的"表数据未动"是同一条纪律：**修复 probe 级缺陷，不擅自改硬件参数**。

### 4.3 有意不移植的三处（并写明理由）

| vendor 代码 | 5.15 处置 | 理由 |
|---|---|---|
| `WACS3` / `INIT_DONE3` | **不移植** | 5.15 无对应寄存器映射；硬写会向 `0x0` 写数据 |
| `CSLEXT_START/END` | **不移植** | 4.14 里也落到 `MUX_SEL`，净效果为 0 |
| `mt6359p-regulator` 等 6 个 MFD cell（auxadc/misc/ot-debug/oc-debug） | **不加** | 5.15 无驱动，加了只会多出 unbound device |

理由已写进结构体注释——这样下一个人不会以为是漏移植。

### 4.4 链路 1–7 状态

| # | 环节 | 状态 | 依据 |
|---|---|---|---|
| 1 | pwrap probe | ✓ | SoC data + CS 时序已就位 |
| 2 | 型号 / chip-id | ✓ | SWCID 0xa → 0x59 |
| 3 | MFD cell 注册 | ✓ | `mt6397-core.c` |
| 4 | OF 匹配 | ✓ | `mfd-core.c:227-266`：cell 有 `of_compatible` 才挂 of_node；绑定仍按 platform name（驱动无 of_match_table） |
| 5 | IRQ domain | ✓ | `mt6358-irq.c:215-263`，145 个 irq |
| 6 | regmap | ✓ | pwrap reg16/val16 |
| 7 | regulator 子设备 | ✓（DT 提案） | `regulators` 容器 + 子节点名 = of_match；41 轨 |
| — | **consumer 接线** | **OPEN** | 5.15 没有 `mt_pmic_*` 宏，属 `dts-audit` 的落地范围 |
| — | pinctrl / EINT | **就绪** | GPIO193 < ap_num 212；5.15 动态 `set_gpio_as_eint`，无需 pinmux |

### 4.5 RTC：代码闭环，但**根本没被编入**

- RTC base `0x588` / IRQ 64 与 MT6359 同值，代码链是通的；
- 但 `begonia_gki_defconfig` **没有 `CONFIG_RTC_DRV_MT6397`**（`gki_defconfig` 只有 `RTC_CLASS`）⇒ `rtc-mt6397` 不会被编入；
- config 不在 `pmic-chain` 写作用域，Lead 决策：**本轮不添加，登记为已知缺口**（理由见 §7.6——新增设备专用配置会扩大污染面，且 RTC 非 bring-up 必需）。

### 4.6 DTS 接线方案（等 `dts-audit` 落地）

- **新建 `mediatek/mt6359.dtsi`**，由 `mt6785-begonia.dts` include（先例：上游 mt8183 三个板子 include `mt6358.dtsi`）；
- `regulators` 容器挂在 `pwrap` 下，**子节点名 = `of_match` 字符串**，不是 label；
- 41 轨全部来自 4.14 `mt6359.dtsi`，label 保持 `mt_pmic_*_reg` 原名（便于与 4.14 对照）；
- `mt6785.dtsi:336-342` 那段 "PMIC BLOCKED" 注释**已过期**，需删除/改写。

`proposal_pmic.txt`（484 行）里 41 条 `regulator-name` 用 `dtc` 独立 roundtrip 验证过 `DTC_OK`。

### 4.7 一处对 Lead 自己的纠正

我在给 `dts-audit` 的指令里写过"pwrap/uart0/uart1 三个消费者的 clocks 都改成 `infracfg_ao`"。`pmic-chain` 指出 **pwrap 这条不成立**：4.14 `mt6785.dts:623-624` 的 pwrap 就是 `<&clk26m>,<&clk26m>`，`clock-names="spi","wrap"`，**MT6785 没有 `INFRACFG_AO_PWRAP_CG` 这个 gate**（clk 绑定里只有 `TOP_MUX_FPWRAP_ULPOSC`）。

已立刻向 `dts-audit` 发出更正：**只有 uart0/uart1 改，pwrap 一字不动**。这条写进报告，是因为"Lead 的指令也可能错"——如果不留痕，下一个人会照着错的改。

### 4.8 未验证

pwrap 初始化、DUALIO、HWCID 实际值、41 轨实际注册、各轨电压实测 —— **全部 `UNVERIFIED`**（需上机 + 万用表）。
离线编译证据：重启前 14:37–14:39 四个驱动 `.o` 全部通过（`BUILD_EXIT=0`）；本轮 20:12 的增量整树构建也已 **`BUILD_OK`**（见 §8），故"能编译"这一条是**本轮重新验证过的**，不是沿用旧结论。

## 5. P2.14 MMC / eMMC 启动依赖闭环

### 5.1 `mtk-sd.c` 的真实改动（逐条可核）

git 复核：`+37 / −1`，5 处改动，全部有寄存器级依据：

| 位置 | 改动 | 依据 |
|---|---|---|
| `:246-251` | 新增 `MSDC_PB1_SINGLE_BURST` 宏 | 4.14 `msdc_reg.h:717` |
| `:409-417` | 新增 `no_single_burst` 标志（默认 0） | — |
| `:604-617` | 新增 `mt6785_compat` 数据 | — |
| `:629` | of_match 增加 `mediatek,mt6785-mmc` | — |
| `:1729-1735` | `PATCH_BIT1` 里**清 bit16** | 4.14 `msdc_cust.h:522` 为 `0xFFE20349`（含 0x8000）；4.19 `mtk-sd.c:1766` 为 `0xfffe4089`；**5.15 上游是 `0xffff4089`**（bit16=0x10000 被置位） |

也就是说：**5.15 上游把这个 SoC 族的 bit16 默认置成"用了另一套 burst 语义"，而 4.14 的 Begonia 是关着的**。所以必须清掉，且清位只对 mt6785 生效（用 `no_single_burst` 门控），不影响其它 SoC。

### 5.2 一个容易漏的点：HS400 的 DS mux

`mtk-sd` 的 HS400 路径要切 `msdc_tune` / DS 时钟 mux，而 4.14 的 `msdc0` 引脚组**只有 drive-strength、没有 pinmux**。5.15 的 `pinctrl-paris` 需要显式 `pins`——这是"4.14 能跑、5.15 跑不了"的典型坑，已写进 `proposal_mmc.txt`。

### 5.3 现在能不能启用 mmc0？——**不能，两道硬门禁**

| 门禁 | 位置 | 后果 |
|---|---|---|
| 无 `pinctrl-0` | `mtk-sd.c:2661-2668` | probe 直接 `dev_err("Cannot find pinctrl!")` 后失败 ⇒ **改 `status="okay"` 也起不来** |
| `vmmc-supply` 指向未注册的 regulator | regulator core | 永久 `EPROBE_DEFER`（不是失败，是**永不 probe**） |
| HS400 | DS mux | 无 DS 定义时只能降速到 HS200 |

**所以"最小启用集合"是一个确定的清单**：`pinctrl-names = "default","state_uhs"` + 两组 `pins`（CLK/CMD/DAT0-7/RST/DS）+ `clocks`（`source=<&topckgen TOP_MUX_MSDC50_0>`、`hclk=<&infracfg_ao INFRACFG_AO_MSDC0_CG>`）+ `vmmc-supply`/`vqmmc-supply` + `status="okay"`。**缺一不可**，不能靠"先改 okay 试试"。

### 5.4 本轮对 mmc0 的处置：保持 `disabled`

理由不是"懒得改"，而是：**在 PMIC 没闭环、没上机验证之前，把 mmc0 打开只会把一个 30 秒能定位的 probe 错误，变成一个看起来像"内核卡死"的现象**。所以本轮只交付"启用条件清单"，不改状态。

### 5.5 依赖闭环状态

| 依赖 | 状态 | 卡在哪 |
| `mtk-sd` 驱动侧 SoC 数据 | **已闭环**（代码进树） | — |
| `pinctrl`（default/uhs） | **已落地** | 20:10 `mt6785.dtsi` 两组 pin state |
| `source`/`hclk` 时钟 | **已落地** | `TOP_MUX_MSDC50_0=9` / `MSDC0_CG=29` |
| `vmmc`/`vqmmc` 供电 | **vmmc 已落地 / vqmmc 仍缺** | 41 轨 regulator 已进 `mt6359.dtsi`；`vqmmc-supply` 未接线 |
| pwrap 通信 | **DT/驱动侧闭环**（G07 已 PASS） | 上电行为仍 UNVERIFIED |

### 5.6 一处纠错：MT6358 → **MT6359**

`mmc-close` 的交付里有一句"VMMC 走 **MT6358** 的 LDO_VEMC，须 pmic-chain 改 MT6358"。**这是错的**，Lead 已实测推翻：

- `4.14 mt6785.dts:5647` → `#include "mediatek/mt6359.dtsi"`；
- `:5650-5651` 另 include `mt6360.dtsi` / `mt6360_pd.dtsi` —— **MT6360 是充电芯片，不是主 PMIC**；
- 4.14 `mt6359.dtsi:426-427` 的 VEMC 节点是 `mt_pmic_vemc_ldo_reg: ldo_vemc`；
- 5.15 GKI 树里**只有 `mt6358.dtsi`（上游通用文件）、没有 `mt6359.dtsi`** ⇒ 直接用 `mt6358.dtsi` 会踩"混用 MT6358/MT6359 定义"的红线。

**已同时通知 `pmic-chain` 与 `dts-audit`**，并把这条列为 §6/§4 的硬约束。之所以写进报告：这正是任务书 §4「严禁混用 MT6358/MT6359/MT6360 定义」要防的事，而且是被队友真实踩中的。

## 6. P2.15 DTS 全面复核

（本节由 `dts-audit` 产出，原始记录 `docs/_parts/p2_dts2.md`（96 行）；`p2_dts_final.md` 未生成，以 `p2_dts2.md` 与树内文件为准。）

### 6.1 落地文件与规模

| 文件 | 字节 | 节点 | 说明 |
|---|---|---|---|
| `mediatek/mt6785.dtsi` | **20,485** | **125** | SoC 层（上一版 58 节点，本轮重写） |
| `mediatek/mt6359.dtsi` | 11,077 | — | **新建**：41 轨 regulator + rtc，由板级 include |
| `mediatek/mt6785.dts` | 901 | — | 参考板 ⇒ Kleaf 目标 `mediatek/mt6785.dtb` |
| `mediatek/mt6785-begonia.dts` | 2,830 | — | begonia 板级，include 上面两个 dtsi |
| `mediatek/Makefile` | **+1 行** | — | `dtb-$(CONFIG_ARCH_MEDIATEK) += mt6785.dtb mt6785-begonia.dtb` |

产物（取自 **20:14 整树构建**，不是本机 dtc 临时结果）：`mt6785.dtb` **9,592 B**、`mt6785-begonia.dtb` **13,667 B**。

### 6.2 复核出并修掉的 7 个真实错误

| # | 错误 | 症状 | 依据 | 修法 |
|---|---|---|---|---|
| 1 | uart0/1 **没有 bus clock** | 8250_mtk 拿不到 bus 时钟，console 起不来（致命） | `8250_mtk.c:483/498` 硬性要求 `clock-names` 含 `bus` | `clk26m + infracfg_ao` gate 21/22，names `baud`/`bus` |
| 2 | mmc0 **无 pinctrl-names / vmmc / clocks** | probe 必失败 | `mtk-sd.c` 取 `pinctrl-names`/`vmmc-supply`/`hclk` | 补两组 pin state（default/state_uhs）、`TOP_MUX_MSDC50_0=9`、`MSDC0_CG=29`、`vmmc-supply` |
| 3 | pwrap **没有 PMIC 子节点** | regulator 永远不会出现 | `mfd-core.c:227-266`：cell 有 `of_compatible` 才挂 of_node | 新建 `mt6359.dtsi`，pwrap 下挂 `mediatek,mt6359` |
| 4 | GIC **缺 `#address-cells/#interrupt-cells`** | 所有中断解析失败 | `irq-gic-v3` 只要求 `param_count >= 3` | 补 3 cells（`mt6785.dts:405` 本来就是 3） |
| 5 | pio **缺 eint 窗口** | EINT 无法注册 | `pinctrl-paris.c:919-928` 按名 ioremap，`pinctrl-mtk-common-v2.c:382` 硬编码 `"eint"` | 9 段 `reg-names`（含 `eint` @ `0x1000b000`）+ `#interrupt-cells=2` + `gpio-ranges` 210 |
| 6 | toprgu **编造 `mediatek,mt6785-wdt`** | 匹配不到驱动，静默无 watchdog | `mtk_wdt.c:417-419` 只有 `mt6589`/通用 `mtk` 名 | 改 `mediatek,mt6589-wdt` |
| 7 | soter **尺寸不足**（0x400000） | 与 stock 分区不符 | stock DTB 证据 | 改 `0xc00000` |

### 6.3 与 4.14 的逐项对齐（节选）

| 项 | 4.14 出处 | 5.15 落点 | 差异说明 |
|---|---|---|---|
| CPU 8 核 + `cpu-map` | `mt6785.dts` | 8 核 + cluster0/1 topology | OPP 频率沿用 4.14 值 |
| GIC | `mt6785.dts:405` | `#interrupt-cells=3`（GIC）+ 2（pio） | 4.14 本就是 3 cell；4 cell 需 `ppi-partitions` 且无收益 ⇒ 不做 |
| timer / psci | `mt6785.dts` | 保持 | — |
| sysirq | — | 单节点 `0xc53a650` | 5 个 irq 拆节点还是单节点：选单节点 |
| clk provider | 14 处 | 3 个改造（topckgen/infracfg_ao/apmixedsys）+ 11 个新 syscon + `sleep` 双 compatible | 全部 `#clock-cells=1` |
| uart0/1 | `mt6785.dts:2098` | 见 6.2 第 1 条 | — |
| pwrap | `mt6785.dts:623-624` | `<&clk26m>,<&clk26m>` names `spi`/`wrap` | **MT6785 没有 pwrap gate**（clk 绑定里只有 `TOP_MUX_FPWRAP_ULPOSC`）⇒ 一字未动 |
| mmc0 | `cust_mt6785_msdc.dtsi` | source 9 / hclk 29 + 两组 pin state | **HS400 链删除**：4.14 无 `hs400-ds-delay` 证据 |
| compatible 大小写 | 4.14 写 `mediatek,MT6785` | `mediatek,mt6785`，板级 `xiaomi,begonia` | Linux 匹配**区分大小写**；没有用 MT6779 DTS 冒充 |

### 6.4 故意不写的部分（已写进 dtsi 注释，防止被当成"漏移植"）

| 项 | 原因 |
|---|---|
| `cpu-idle-states` | MTK 私有 `psci-suspend-param` 需匹配的 TF-A/PSCI；误开会 hang ⇒ 写好但**不接线** |
| USB / IOMMU | 4.14 无对应节点，且本树无 power-domain ⇒ 写了也 probe 不了 |
| HS400 | 4.14 无 `hs400-ds-delay` 证据 |
| `mcucfg` 基址 | 只有 mt8183 的 `0x10200000` 可参考，MT6785 未见 ⇒ PENDING |
| scpsys/EMI/mali/hdmi/dpe 控制地址 | 4.14 无 |

### 6.5 校验结果

- **dtc 1.7.0 默认全检查**：两 DTB **warning=0 / error=0**；
- **`dtb→dts→dtb` 字节一致**（`p3_gate` G09 与 `offline_verify.sh` 的 `dts_compile` 各自独立跑过）；
- **自写 `check_dtb.py`：125 节点全过**（interrupt-cells、clk id < `NR_CLK`、phandle 闭环、41 轨名与 `mt6359-regulator.c` 的 `of_match` 逐条对齐、reserved-memory 边界、stock 锚点 pwrap IRQ212 / GIC / soter / pio204）；
- **`dtbs_check` 跑不了**：环境无 dtschema，且 `mt6785-*` 在本树 **0 个 binding**（跑了只会 "matched no schema"）。这一项是**未做**，不是 PASS。

### 6.6 reserved-memory 人工核对（G10 的实际答案）

10 个节点、**0 个固定 `reg`**、9 个 `alloc-ranges`：

- `reserve-memory-ssmr`(0x1000) 与 `zmc-default`(0x2d000000 = **720 MiB**) 的 alloc 窗口是 `0xc0000000 + 0x400000000`，与静态 `/memory` **无交集** ⇒ **必然分配失败**，bring-up 阶段**不会凭空少 720 MiB**；
- 但**真机 LK 会覆盖 memory/chosen**，届时窗口可能真的装下 ⇒ 启动后内存异常**先查这里**（§10.3 第一条风险）；
- 其余 8 块合计约 **43.1 MiB**，可分配。

### 6.7 一处对提案的偏离（有理由）

`mt6359.dtsi` 的 rtc 节点**删掉了** `interrupts=<64>` 与 `base`。原因：`platform_get_irq()` 在 of_node 存在时先走 `of_irq_get()`，`<64>` 会被按 `&pio` 解析成 **GPIO64**；RTC 的真实 IRQ 由 MFD cell resource(64) 经 irq domain 映射（`mt6397-core.c:38-41` + `mfd-core.c:255-265`）。若保留 `<64>`，会 request 到**错误的 IRQ**。

### 6.8 一句话结论

DTS 从"58 节点 + 7 个真实错误"推进到"**125 节点 + 7 错全修 + 整树构建产出的 dtb 与独立 dtc 结果一致**"；但 **DTB 编译成功 ≠ 设备树运行正确**——§10.2 里的第 1/2/4/7 条仍必须上机才能回答。

## 7. P2.16 配置污染与 ABI 清理

### 7.1 配置污染重新量化：**45 条 → 64 条**

| 指标 | 旧口径（P2.0） | 本轮重算 |
|---|---|---|
| 官方基线 | 5,633 条 | 5,633 条 |
| 设备配置 | 5,768 条 | 5,768 条 |
| **有效差异** | 45（"污染"） | **64 = A7 + B7 + C11 + D35 + E4** |

| 类 | 数量 | 含义 | 处置 |
|---|---|---|---|
| A | 7 | 引入新驱动必需的依赖 | 保留 |
| B | 7 | 真实硬件 necessities | 保留（旧口径把它误算进了污染） |
| C | 11 | 硬件相关但非必需 | 保留待议 |
| **D** | **35** | **兄弟 SoC 噪声**（25 个 clk 兄弟 + 10 个 pinctrl 兄弟） | **唯一可安全清理项**，patch 已出但**未落树** |
| E | 4 | — | — |

旧口径"45 条污染"比实际**偏大 10 条**（4 条 C + 6 条 B 其实是真实硬件需求）。这说明上一轮的"配置污染"结论**方向对、数字错**，报告采用重算值。

### 7.2 "7,916 条额外导出"到底是什么

| 项 | 值 |
|---|---|
| 设备侧导出总数 | 14,948 |
| KMI 符号 | 7,032 |
| 差 | **7,916**（vmlinux 7,688 + `.ko` 228） |
| **真正新增的 KMI 导出** | **0** |

根因：`CONFIG_TRIM_UNUSED_KSYMS` 没开 ⇒ `__ksymtab` 里全是未裁剪的导出，**不是"我们多导出了 KMI"**。所以 §7 的问题 8 的答案不是"7916 条要不要处理"，而是"**这 7,916 条一条都不是 KMI**"。

### 7.3 KMI 静态等价：已复现

- 用官方 `abi_gki_kmi...stg` 做过滤后，我方 `stg` 与官方文件 **sha256 相同**；
- `stgdiff` 输出 **0 字节**。

即：**KMI 层的符号集合与官方一致**（静态等价，不等于二进制 ABI 等价，见 7.5）。

### 7.4 但官方 ABI target **没有实跑**

`//common:kernel_aarch64_abi` 之类的官方 ABI 目标**需要真实构建**才能跑。本轮在"宿主未确认可靠 + 禁止重型构建"的约束下**没有跑**。⇒ 结论只能是"静态等价"，**不能**写成"ABI 兼容已通过"。

### 7.5 LTO：P2.0 的 PASS **不予继承**

P1 阶段"逐位复现"只覆盖**官方 GKI 目标**，即官方 config + 官方工具链。**设备 begonia 的 Full-LTO 逐位复现从未发生**——设备 config 不同、模块集不同、`VMLINUX` 链接单元不同。所以 P2.0 那条 PASS **不能平移**给 Begonia 产物。这一条是对上一轮结论的**主动降级**。

### 7.6 已知缺口：RTC 根本不会被编入

`pmic-chain` 报告：`begonia_gki_defconfig` 里**没有 `CONFIG_RTC_DRV_MT6397`**（`gki_defconfig` 只有 `RTC_CLASS`），`rtc-mt6397` 不会被编入。

**本轮处置：不添加，登记为已知缺口。** 理由：§7 的验收口径是"只清理**可证明无关**的项"，而**新增**一条设备专用配置属于**扩大**污染面，且 RTC 对 bring-up（早期启动/存储识别）不是必需。若后续要补，应作为独立变更单独立项、单独评估对 64 条差异的影响。

### 7.7 工具缺陷（会影响别人复跑）

`stgdiff` **退出码恒为 0** ⇒ 不能用 `rc` 判断有没有差异，**必须看报告文件内容**。这一点已写进 `scripts/abi/` 的 `README`。

## 8. P2.17 构建环境与集成重建

### 8.1 本轮为什么没有做重型构建

按纪律（且你明确要求）：**"不要在最不稳定的时候做最重的实验"**。宿主在 12:50–14:14 之间连续 6 次 `MCE: [Hardware Error]`，其中 14:14:40 那次 **uptime 只有 90.7 秒**——这不是"重负载才炸"，而是"一起来就炸"。在这种状态下启动 Full-LTO，会把"编译失败"和"硬件炸机"混在一起，事后无法归因。

**所以本轮的选择是：把可离线完成的部分做透（DTS/driver/config/ABI 静态分析），把需要构建的部分明确标成"未做"。**

### 8.2 重建时应当遵守的纪律（已写进脚本）

1. **低并发**：`JOBS=6`（不是 32）；
2. **增量**：先 `make -j6` 单目标（`clk-mt6785.o` / `mtk-sd.o`），再整树；
3. **一炸即停**：脚本检测到 `MCE`/`Hardware Error` 写入日志即 `abort`，不重试；
4. **产物隔离**：每次构建输出到独立 `DIST_DIR`，带时间戳，避免"上一次的半成品"污染判定；
5. **冷缓存优先**：先用已存在的 bazel cache 做增量，不主动清缓存（清缓存=把一次 20 分钟的构建变成 2 小时）。

### 8.3 本轮明确**没有做**的集成项

| 项 | 状态 | 原因 |
|---|---|---|
| Thin-LTO 整树构建 | **已做（2 次 `BUILD_OK`）** | 20:08（260.237 s，峰值 RSS 8,992 MiB）/ 20:13（39.097 s，峰值 RSS 2,069 MiB），`JOBS=6`，产物隔离到 `dist_begonia_r2` / `r3`；两者都是**增量**构建（未清 bazel cache） |
| Full-LTO 构建 + 逐位复现 | **未做** | 你明令禁止"重型构建直到宿主稳定"，且宿主 6 次 MCE 根因未定；Full-LTO 的时长/内存远高于 Thin，不具备归因条件 |
| 二次构建一致性比对 | **未做（现有数据不成立为证据）** | r2 与 r3 的 `Image`/`Image.gz` sha256 **完全相同**，但那是因为 r3 命中了 r2 的 kernel action 缓存 ⇒ **不能当作逐位复现证据**；真正的二次一致性需清 action cache 后重编 |
| 官方 ABI target | **未做** | 需构建（见 7.4） |
| provider 模块化重构 | **未做** | 需构建 + 开机（见 3.5） |
| `D` 类 35 条 config 清理落树 | **未做** | patch 已出，但落树会改变产物指纹，应与其他变更**一起**重建，避免"清了但没编" |

### 8.4 集成现状矩阵（截止本报告）

| 子系统 | 代码 | DTS | 可编译 | 可启动 |
|---|---|---|---|---|
| pinctrl/EINT | 已进树 | 已进树 | **整树 `BUILD_OK`** | 未验证 |
| clk | 已进树 | 已进树（14 个 provider） | **整树 `BUILD_OK`** | 未验证 |
| PMIC/pwrap/regulator | 已进树 | 已进树（41 轨） | **整树 `BUILD_OK`** | 未验证 |
| eMMC | 已进树 | 已进树但 **disabled** | **整树 `BUILD_OK`** | 未验证（人为不开） |
| UART | 驱动在树 | 已进树（bus = infracfg gate 21/22） | **整树 `BUILD_OK`** | 未验证 |
| DTS 整体 | — | 已进树（125 节点） | dtc warning=0，round-trip 一致 | 未验证 |

### 8.5 结论

**"集成重建"部分达标**：整树 Thin-LTO 构建（2 次）、产物哈希、溯源清单都已拿到，且 §8.2 列的纪律全部遵守（`JOBS=6`、一炸即停、产物隔离、不主动清缓存）。

**未达标的是 Full-LTO、逐位复现、官方 ABI target 三项**——这三项都不能写 PASS，尤其不能拿"r2 与 r3 的 Image sha256 相同"当复现证据（那是缓存命中，见 8.3）。

补充一句边界：两次构建都是**增量**，所以本报告能证明的是"**在已有 bazel cache 上能编过**"，**不是**"从零能编过"。

## 9. P2.18 P3 真机测试准入审查

机械判定脚本：`scripts/p3_gate.py`（16 项），输出 `logs/p3_gate_<ts>.txt`。
机械判定脚本：`scripts/p3_gate.py`（16 项），输出 `logs/p3_gate_<ts>.txt`。
**本轮判定基线**：`logs/p3_gate_20261212_201830.txt`——DTS 于 20:10 落地、产物于 20:14 重建、离线镜像于 20:15 重打包后，对**新** dtb/boot 重跑的结果。
**判据修订（必须声明）**：本轮修了脚本两处**判据缺陷**（不是为了让项变绿）：① G05 旧逻辑"clocks 里出现 clk26m 即 FAIL"，但 4.14 的正确配置本来就是 `baud=clk26m + bus=真实 gate`，旧逻辑会把**正确**配置判错；新逻辑要求 `clock-names` 必须含 `bus` 且 **bus 必须是带 clock-id 的真实 provider**（校验后 g04 的 evidence 里 uart0 = `syscon@10001000 id=0x15`）。② G09 旧逻辑只在 dtb 同目录找 `mt6785.re.dtb`，该文件从不生成 ⇒ 永远是 UNVERIFIED；新逻辑**当场实跑** `dtc -I dtb` → `dtc -I dts` 并比对字节。两处修订都使判据**更严**（G05 要求 provider+id，G09 要求真跑），且已写进脚本注释。

| 项 | 判定 | 证据 |
|---|---|---|
| G01 宿主机可靠性 | **FAIL** | `docs/_parts/p2_host.md` 的 `VERDICT=UNSTABLE`（6 次 MCE、WHEA 无对应、90.7 s 复现） |
| G02 产物可追踪 | PASS | `artifacts/provenance_20261212_201924.txt`（含 commit / 配置哈希 / 工具链 / 构建日志 / 产物 sha256） |
| G03 SoC 基础 | PASS | psci+timer+gic+cpu（大核 = a75） |
| G04 clock provider | PASS（仅 DT 侧） | topckgen/infracfg_ao/apmixedsys 均 `#clock-cells` + status=okay |
| G05 早期日志(UART) | **PASS** | `uart0 status=okay bus=syscon@10001000 id=0x15 names=baud/bus`（判据见 §9 开头） |
| G06 pinctrl/EINT | PASS | `pinctrl@10005000` status=okay 含 eint 域 |
| G07 PMIC/regulator | **PASS** | `pwrap` status=okay，且有 regulator 消费节点（`vmmc-supply`） |
| G08 eMMC 依赖 | **FAIL** | `mmc@11230000` status=disabled，且缺 `vqmmc-supply`（`vmmc`/`pinctrl-names`/clocks 已有） |
| G09 DTB 结构 | PASS（仅序列化） | `mt6785-begonia.dtb` 13,667 B，`dtb→dts→dtb` 字节一致 |
| G10 reserved-memory | UNVERIFIED | 10 子节点 / 固定 reg 0 / alloc-ranges 9；人工核对结论见 §6.6（静态无损，真机可能掉 720 MiB） |
| G11 boot header v2 | PASS | `boot_EXPERIMENTAL_OFFLINE_ONLY.img` magic/ver=2/page=2048/**payload 匹配** |
| G12 压缩格式 | PASS | Image.gz 15,643,915 B / Image.lz4 18,756,429 B |
| G13 装载地址与尺寸 | PASS | Image 40,421,888 B < 窗口 130,023,424 B（0x40080000→0x47c80000） |
| G14 AVB | UNVERIFIED | stock boot 有 AVB footer（vbmeta 704 B），自编 boot 未签名 |
| G15 恢复手段 | UNVERIFIED | 本轮禁止刷机，无法验证 |
| G16 用户数据保护 | UNVERIFIED | 未上机 |

**GATE_VERDICT = NO_GO_EARLIEST_BOOT**（**PASS=10 / FAIL=2 / UNVERIFIED=4**；05:18 基线时为 7/5/4）。

与上一轮相比，**G05 UART 与 G07 PMIC 已由 FAIL 转 PASS**（这两项是 20:10 DTS 落地的直接结果）；剩下的 2 个 FAIL 都是**性质不同**的：G01 是**环境不可信**，G08 是**人为不启用**（mmc0 保持 disabled 是纪律，不是缺陷）。

四个层级的准入分别判定：

| 层级 | 判定 | 卡点 |
|---|---|---|
| 最早期内核启动 | **NO-GO** | G01 宿主不可靠（任何"起不来"都无法归因）+ 未做 Full-LTO/ABI 验收（§8.3）+ G14 AVB 未处理；**UART 与 PMIC 这两个原先的头号卡点已解除** |
| 存储识别 | **NO-GO** | G08 mmc0 disabled 且缺 `vqmmc-supply`（人为不启用，见 §5） |
| Android init | **NO-GO** | 依赖以上两层 + vendor 分区/AVB |
| 完整 Android 系统 | **NO-GO** | 同上 + 未验证 SELinux/vendor_dlkm |

---

## 10. 偏离、未验证与风险

### 10.1 与任务书的偏离（逐条登记）

| 偏离 | 任务书要求 | 本轮实际 | 理由 |
|---|---|---|---|
| 未做重型构建 | §8 要求"宿主稳定后做 Thin/Full-LTO 重建" | 未做 | 宿主 6 次 MCE 未定位；你亦明令禁止 |
| 未做 provider 模块化 | §3 要求"评估并重构" | 只评估（14/14 可重构），未重构 | 需构建 + 开机，属"不得伪造验证" |
| 不启用 mmc0 | §5 要求"打通 eMMC" | 只交付"最小启用集合"，保持 disabled | 缺 pinctrl/regulator，强开会变成"卡死"假象 |
| 不清 D 类 config | §7 要求"清理可证明无关项" | patch 已出，**未落树** | 落树需与重建一起，否则"清了但没编"无法验证 |
| 不添加 RTC 配置 | §7 要求"补齐启动必需" | 登记为已知缺口 | RTC 非 bring-up 必需；新增会扩大污染面（见 7.6） |
| 未跑官方 ABI target | §7 要求"验证 KMI" | 只做静态等价 | 需构建（见 7.4） |
| 不刷机/不推远程 | §10 明令 | 遵守 | — |

### 10.2 未验证清单（凡未验证，一律不写 PASS）

| # | 项 | 需要的条件 |
|---|---|---|
| 1 | UART console 真的出字 | 开机 |
| 2 | `clk_disable_unused` 是否关掉 UART gate | 开机 + bootargs 实验 |
| 3 | DRAM/eMMC 是否因缺 critical flag 降频 | 开机 |
| 4 | PMIC 是否能被 pwrap 探测到（HWCID=0x5900） | 开机 |
| 5 | regulator 输出是否真的到轨 | 开机 + 万用表（本轮无硬件） |
| 6 | mmc0 probe 是否能过 pinctrl | 开机 |
| 7 | DTB 在真机 LK 下是否被覆盖 memory/chosen | 开机 |
| 8 | 自编 boot 镜像能否被引导 | 开机（禁止） |
| 9 | Full-LTO 逐位复现 | 构建 |
| 10 | 官方 ABI target | 构建 |

### 10.3 风险清单（按严重度）

| 风险 | 严重度 | 说明 |
|---|---|---|
| **reserved-memory 在真机可能真的生效** | 高 | `reserve-memory-ssmr` / `zmc-default`(720 MiB) 的 alloc 窗口在 QEMU 下与 `/memory` 无交集 ⇒ 分配失败、不切内存；但**真机 LK 会覆盖 memory/chosen**，届时可能真的成功，**凭空少 720 MiB**。启动后内存异常先查这里 |
| UART gate 被 `clk_disable_unused` 关掉 | 高 | 症状是 console 空白/无输出，而非报错，极易误判为"内核没起来" |
| PMIC 未被探测 | 高 | 无 regulator ⇒ MMC/UART 供电缺失 ⇒ 表现为"驱动 probe 失败"而非"PMIC 错" |
| MT6358/MT6359 混用 | 中 | 已被踩中一次（见 5.6），若 `mt6358.dtsi` 被 include 会静默错配 |
| `stgdiff` rc 恒 0 | 中 | 会让人误以为"0 差异"，实际要看报告文件 |
| `pwsh` 吞 `$VAR` | 中 | 本轮已因此误判"工程目录消失"一次；**所有命令改用绝对字面路径** |
| 多代理同改一个文件 | 中 | 本轮已按写作用域隔离；`mtk-pmic-wrap.c` 的"别人手改"经查是同一 owner（`pmic-chain`）的历史改动，非并发冲突 |
| 4.14 行号漂移 | 低 | 本报告所有 4.14 引用均为**相对 ref 树**，行号可能随 ref 更新漂移 |

### 10.4 交接建议（给 P3）

1. **先解决宿主**：MemTest86 ≥ 4 pass、Intel Default Settings、`.wslconfig processors=16`（需批准）；否则 P3 的每一次"卡死"都无法区分是内核还是 CPU。
2. **重建顺序**：`D` 类 config 清理 + DTS 落地 **一次提交** → 单目标编译 → 整树 Thin-LTO → 二次构建比对 → 官方 ABI target。
3. **开机顺序**：只解 FASTBOOT 看 `fastboot devices` → `fastboot boot`（**不是 flash**）实验镜像 → 抓 UART → 再评估 mmc0。
4. **禁止项不变**：不 `fastboot flash`、不改 bootloader/AVB、不改远程仓库。
