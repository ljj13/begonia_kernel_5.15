# P2.11 宿主机 MCE 深度调查（只读）

> 结论口径：只写"有证据/无证据"，不把"没查到"写成"不存在"。
> 采集时间：2026-12-12 14:19–14:36（Singapore +08:00，与 WSL 同时区）。

## 0. 结论摘要

1. **不是"四次"，是 6 次同签名致命 MCE**：04:02:50、04:21:13、04:28:46、04:38:44（上午四次）+ **14:12:54、14:14:40（下午两次，最近一次距采集仅 20 分钟）**。六次全部是 WSL2 客户机内核因 `Fatal machine check` panic，随后 WSL 重建虚拟机。
2. **根因指向宿主机 CPU/内存子系统的硬件级不可恢复机器检查**，而不是编译错误/源码问题；但**具体故障单元无法从公开信息定位**（MSCOD 0x8006 客户端产品未公开，Bank 映射 Intel 不公开）。
3. 宿主机 WHEA 在 12-12 **无任何记录**（WHEA-Logger 最近一条是 2026-11-12 的"已更正 PCIe 根端口错误"）。**WHEA 无记录不能单独排除硬件问题**（理由见 §4.3）。
4. BIOS `G614JV.333`（2025-10-01）**不是最新**：ASUS 已发布 **334（2026-06-22）**；微码 **0x143 已满足 Intel 建议的 0x12F+ 下限**，但 ASUS 更新说明从未提及微码/电压修正，无法确认 334 是否携带更新微码。
5. **宿主机是否具备可靠构建条件 → 不具备**（当前状态）。修复路径见 §7，转化条件见 §8。

## 1. 崩溃时间线与对应关系（硬证据）

WSL crash-dump 文件（`logs/host/wsl-crash-panics/kernel-panic-<epoch>-<guid>.txt`，WSL 在 VM panic 时自动生成）与 `journalctl --list-boots`、Hyper-V VmSwitch 233/234 风暴三者**逐秒吻合**：

| # | panic 时间(+08) | guest CPU | APIC | 开机→崩溃 | panic 文件 epoch | WSL 重建 | VmSwitch 风暴 |
|---|---|---|---|---|---|---|---|
| 1 | 04:02:50 | 8 | 8 | 1955.8 s | 1797019370 | 04:03:11 | 04:02:50 |
| 2 | 04:21:13 | 19 | 13 | 1092.9 s | 1797020473 | 04:21:38 | 04:21:13 |
| 3 | 04:28:46 | 5 | 5 | 439.1 s | 1797020926 | 04:29:04 | 04:28:46 |
| 4 | 04:38:44 | 8 | 8 | 588.9 s | 1797021524 | 04:39:06 | 04:38:44 |
| 5 | 14:12:54 | 7 | 7 | 404.7 s | 1797055974 | 14:13:19 | 14:13:11 |
| 6 | 14:14:40 | 1 | 1 | **90.7 s** | 1797056080 | 14:14:59 | 14:14:40 |

每条 panic 尾部均为同一模板（CPU 编号 6 次均不同，签名完全相同）：

```
mce: [Hardware Error]: Machine check events logged
mce: [Hardware Error]: CPU N: Machine Check Exception: 4 Bank 0: b200000080060001
mce: [Hardware Error]: TSC ...
mce: [Hardware Error]: PROCESSOR 0:b0671 TIME <epoch> SOCKET 0 APIC <n> microcode ffffffff
mce: [Hardware Error]: Machine check: Processor context corrupt
Kernel panic - not syncing: Fatal machine check
```

- 同一 VM 内 CPU 编号 8/19/5/8/7/1 变化，APIC 多数与 CPU 号相同（#2 为 CPU19/APIC13），说明**不是固定某一核损坏**，而是全片共享域（缓存/内存/电源）或片内多处随机出错。
- panic 后 Windows **没有蓝屏/重启**（LastBootUpTime=12/10 20:02:36，至今未重启；12-12 无 Kernel-Power 41、无 6008、Minidump 为空、无 MEMORY.DMP）。这是**客户机内 MCE**，Windows 只看到 VM 被终止并重建。
- 上午 #1 的 dump 在 MCE 前 5 分钟内有 3 个 `/tmp/tmp.*` 临时可执行文件以同一模式 SIGSEGV（RIP=页首地址、`error 15` 含 RSVD 位、各在不同 CPU 0/10/30），随后同一 VM 报 MCE。**该现象与"代码页/内存被破坏"一致，但单一现象不足以定罪**，作为宿主内存子系统可疑的旁证记录。

## 2. `0xB200000080060001` 位域解码

值按 Intel SDM Vol.3B 第 15 章 MCA 定义展开（VAL=63 … PCC=57，MCACOD=bits15:0，MSCOD=bits31:16）：

| 字段 | 位 | 值 | 含义 |
|---|---|---|---|
| VAL | 63 | **1** | 本 bank 状态有效 |
| OVER | 62 | 0 | 未溢出（单次事件） |
| UC | 61 | **1** | 不可纠正（Uncorrected） |
| EN | 60 | 1 | 错误使能 |
| MISCV | 59 | 0 | MISC 寄存器无效 |
| ADDRV | 58 | 0 | 地址寄存器无效 |
| PCC | 57 | **1** | Processor Context Corrupt：处理器上下文已损坏，OS 无法安全恢复 |
| S/AR | 56/55 | 0 | 非"其它核已报告"，非动作必需 |
| **MCACOD** | 15:0 | **0x0001** | MCA 错误码 = 0x0001（Unclassified / 通用未分类） |
| **MSCOD** | 31:16 | **0x8006** | 型号特定错误码，Raptor Lake 客户端未公开 |

解读：CPU 在 **Bank 0**（Linux/行业惯例为 IFU 指令取指单元，但 Intel 官方不公开客户端 bank 映射，属推断）报告了一次**不可纠正、无法恢复上下文**的机器检查，且错误码是"未分类"——即硬件只告诉 OS "这一核的上下文已不可信"，不提供可定位到具体结构的信息。`PCC=1` 是 Linux 直接 `panic` 的原因。**能确定的只有：这是处理器/缓存/内存路径上的硬件级不可恢复错误；不能确定是哪一个功能单元。**

## 3. 为什么 guest panic 会表现为"WSL 被打死又自动重启"

Hyper-V 对客户机内核 panic 的处理是终止 VM；WSL 服务（wslservice）随后自动重建 VM，并在 Windows 侧留下 VmSwitch 网卡/Direct3D 设备拆除+重建事件（Id 233/234 交替爆发 + 67/102/232/291/292）。因此"04:02:50/04:21:13/04:28:46/04:38:44 四组风暴 + 16~20 秒后新 boot"与"四次 MCE、panic 后自动重启"是同一件事的两种观测。**不是 WSL/Hyper-V 先出故障再拖死内核**——panic 文本先出现，重建在 16~20 秒之后。

## 4. 宿主机 WHEA 检查

### 4.1 已采事实
- `Microsoft-Windows-WHEA-Logger`（System 日志）最近一条：**2026-11-12 04:30:51，Id=17，警告，"发生了已更正的硬件错误 / PCI Express Root Port / AER"**，设备 `PCI\VEN_8086&DEV_A70D&SUBSYS_20BD1043`（Raptor Lake PCIe 根端口，ASUS 子系统 ID）。**12-12 当天 0 条**。
- `Microsoft-Windows-Kernel-WHEA/Errors` 通道**共 3 条、全为信息级 Id=20**，最新 2026-11-12 04:30:50（与上一条同一次事件）。CPER 解析：2 条为"已更正"的 **PCIe AER**（含 Processor Generic 元数据段，其 ProcessorErrorType=Unknown，`CPUVersion=0x40000001000B0671`，非处理器错误），1 条为信息级固件设备路径记录（VenHw GUID），**无内存段、无处理器错误段**。
- 12-12 03:00–05:00、14:08–14:18 的 System 全量关键词排查：无 WHEA/BugCheck/机器检查事件，只有 VmSwitch 重建序列；04:02:46 另有一条 `Application Popup Id=26`："虚拟内存太低，Windows 正在增加分页文件大小"。
- 崩溃转储：`C:\Windows\Minidump` 空、`C:\Windows\MEMORY.DMP` 不存在、CrashControl `CrashDumpEnabled=3, AutoReboot=1`。**宿主未蓝屏，故没有 dump。**

### 4.2 为什么"宿主无 WHEA"与"客户机有 MCE"不矛盾
guest 的 MCE 是 Hyper-V 向客户机投递的合成机器检查（synthetic MCA）；宿主 Hyper-V 是否把该事件再写进 WHEA-Logger，取决于 hypervisor 的错误吸收策略与日志配置。`Microsoft-Windows-Hyper-V-Hypervisor` 通道在本机**不存在/未启用**（`Get-WinEvent -ListLog *Hyper-V*` 只有 VmSwitch、VMSP-Admin、Guest-Drivers 等），因此 hypervisor 层是否记录过 MCE **无从审计**。

### 4.3 关键问题：WHEA 没记录，能否排除硬件问题？**不能。**
1. **固件优先/屏蔽**：BIOS 可通过 `IA32_MCG_CTL`/`MCG_CAP` 与 SMM 固件优先（firmware-first）处理 MCE，OS 可能永远看不到；日志缺失恰恰可能说明错误被固件吞掉。
2. **Hyper-V 层吸收**：错误发生在客户机 vCPU 上下文，hypervisor 可终止 VM 而不向宿主 OS 报 WHEA；本机 Hyper-V-Hypervisor 通道未启用，无法证明"没发生"。
3. **WHEA 只记录"OS 感知且能处理"的错误**：本机 WHEA 管线本身是好的（11-12 记录过 PCIe 已更正错误），但这只证明"有记录能力"，不证明"记录了全部"。
4. **日志范围有限**：System 日志会滚动；Kernel-WHEA/Errors 仅保留 3 条；本次调查无法回溯 12-12 之前被覆盖的内容。
5. **"没查到"≠"不存在"**（任务纪律）：本报告一律按"无证据"表述，不据此宣布硬件正常。

## 5. 官方来源核查（仅 ASUS / Intel）

### 5.1 ASUS G614JV BIOS
`https://www.asus.com/pe/supportonly/g614jv/helpdesk_bios/`（2026-12 抓取）：最新 **Version 334 / 15.78 MB / 2026-06-22**，说明仅 **"Optimize system performance"**；次新 **333 / 15.75 MB / 2025-12-12**（"Improvements to overall system responsiveness"）；331（2024-12-11，标记 Crítico）等更早版本说明同样只有"优化系统性能"套话。**结论：本机 333 落后一个版本；但 ASUS 说明中没有任何 13/14 代稳定性、微码版本或电压/功耗修正的明确描述**，不能据说明判断 334 是否携带比 0x143 更新的微码。

### 5.2 Intel 13/14 代 Vmin Shift 与微码
- Support Article **000102331**（Last Reviewed 2026-07-21，intel.com/content/www/us/en/support/articles/000102331/processors.html）：确认 Vmin Shift 影响 **desktop** 13/14 代；要求 BIOS 使用 Intel Default Settings 且微码 **≥ 0x12F**；受影响处理器保修延长至 5 年。
- Intel Community 官方帖（2025-05-01，0x12F 微码补充说明）：0x12F 是 0x12B 的补充，进一步改善 **desktop** Vmin Shift 的触发条件；依据是"连续运行数天、低负载"系统的少量报告；无可测性能影响。
- 本机微码 **0x143**（注册表 Update/Previous 均 0x143）**高于 0x12F 下限**。但两点必须说明：① Intel 的 Vmin Shift 官方口径是 **desktop**，笔记本 HX 无同等官方声明；② **微码只能预防/缓解，不能修复已退化的硅**。若 CPU 已有物理退化，0x143 也挡不住 MCE。

### 5.3 Intel MCA 与 Raptor Lake 勘误
- Support Article **000087653**：x86 处理器实现 MCA，机器检查经 MSR 记录；指向 Intel SDM 第 15.1 章。
- Raptor Lake-S **Specification Update**（edc.intel.com，ID 740518，v033，2026-11-01）中与 MCE 相关的公开勘误：**RPL008**（BIOS 初始化热复位，MCACOD=0x0400/MSCOD=0x0080）、**RPL023**（L2 prefetch MCE 报错 MCACOD 0x101 应为 0x165）、**RPL038/RPL044**（Package C6/C8 进出，MCACOD=0x0402、MSCOD=0x0409/0x0441/0x0462/0x0485/0x046C）、**RPL067**（Machine Check Bank 的 cache level 报错）、**RPL069**（Package C8/C10 internal timeout MCE）。**均与 Bank0/MCACOD=0x0001/MSCOD=0x8006 不匹配**——即"不能归因于已知公开勘误"。
- Intel 社区官方答复（community.intel.com/t/.../7720）：**bank↔硬件单元的映射只由 FAE 提供，公开文档不给**。故"Bank 0=IFU"仅作行业惯例引用，不作为官方结论。
- 限制：web_fetch 不支持 PDF，Intel SDM 15.1 与 MCA 增强文档无法抓正文；位域定义按 SDM 第 15 章通用定义引用，未能逐字核对 PDF。

## 6. 逐项排查（有证据 / 无证据）

| 假设 | 证据 | 判定 |
|---|---|---|
| **真硬件 MCE** | 6 次同签名 guest MCE（UC=1、PCC=1、Bank0）、跨 6 个不同 vCPU、6 次不同 uptime（90s~1955s）、panic 文本先于 VM 重建、宿主机 24h 无重启 | **有证据（主因）**；具体损坏单元无证据 |
| 普通编译失败 | 9 份构建日志无 MCE 字样（进程瞬杀未 flush）；guest panic 是内核 MCE 而非编译器错误；无编译错误堆栈佐证 | 无证据（不是编译错误） |
| OOM Kill | 04:02:46 宿主弹窗"虚拟内存太低"；宿主 Commit 余量仅 4.6 GB/44 GB、页面文件 12.7 GB、C: 仅剩 5.8 GB；WSL 配置 memory=24GB/32 线程 | **有压力证据，但不是 MCE 根因**：OOM kill 不会产生 MCE/PCC，guest 侧也无 OOM-killer 记录；属并发放大因素 |
| Hyper-V/WSL 自身异常 | panic 后 WSL 才重建；Hyper-V-Hypervisor 通道未启用无法审计；"合成 MCE 注入"无法从 guest 侧证伪 | 无直接证据；无法完全排除（观测盲区） |
| 并发源码修改 | 与 MCE 无因果链；但会放大 CPU/内存负载 | 无证据 |
| 构建系统错误 | 6 次崩溃都发生在内核 MCE 层，非用户态构建报错；构建日志无对应失败链路 | 无证据 |

## 7. 宿主机是否具备可靠构建条件 → **不具备**

依据：
1. **故障仍在活跃复现**：最近两次 14:12:54、14:14:40，其中 #6 在 VM 启动 **90.7 秒**即 fatal MCE；上午四次均在构建负载期间。同一签名 6/6，无收敛迹象。
2. **根因未定位、未缓解**：BIOS 仍是 333（334 未装）、未做内存测试、未限制 WSL vCPU（`~/.wslconfig` 无 `processors=`，guest `nr_cpus=32`）、ASUS 性能服务全开。任何"再编译一次"都可能再次触发硬件级崩溃并丢失未落盘产物。
3. **结构性资源风险叠加**：C: 仅剩 5.8 GB、宿主 Commit 余量 4.6 GB，而 WSL 配置独占 24 GB 内存 + 32 线程；这会让长时间构建更容易触发内存压力与 VM 回收（独立于 MCE 的第二类风险）。
4. 当前 WSL 实例仅存活约 16 分钟（14:14:59 起），期间已无新 panic，但**观察窗口不足以支撑"可靠"**。

施工建议（不改变本判定）：在修复前只做**短、可断点续跑**的构建，产物即时落盘；避免多任务并行压满 32 线程；每次构建前确认 `logs/host/wsl-crash-panics/` 无新增 panic 文件。

## 8. 待用户批准的硬件/配置操作清单（**只列不做**）

> 以下全部需要用户批准后由用户执行；本报告未执行任何一项。

1. **升级 BIOS 333 → 334**（ASUS 官网 EZ Flash，接市电、电量充足），升级后 **Load Optimized Defaults（F5）** 并保存重启。
2. **清 CMOS**（断电、拔电池/短接 CLR_CMOS）后重新加载默认值——用于排除旧超频/电压残留。
3. **恢复 BIOS 默认并显式确认**：Intel Default Settings、内存 JEDEC 5600（关闭 XMP/EXPO，本机目前无 XMP 证据，仍建议复核）。
4. **内存稳定性测试**：MemTest86 至少 4 个完整 pass（建议过夜），或 Windows 内存诊断扩展测试；若报错则换槽/单条交叉复测。
5. **关闭/改为手动的 ASUS 超频与性能服务**：Armoury Crate 的 CPU 超频/性能模式、`ASUSSwitch`、`ASUSOptimization`、`AsusAppService`、`ASUSSystemAnalysis` 等（当前均为 Running/Automatic）——逐个确认作用后再决定禁用，避免误关风扇控制。
6. **WSL 资源配置变更**（需批准）：在 `~/.wslconfig` 增加 `[wsl2] processors=16`（或更低）以降低全核并发压力；**在根因未明前不建议** 继续 32 vCPU 满配构建。
7. **启用完整错误观测**（需批准，只读性配置）：开启 `Microsoft-Windows-Hyper-V-Hypervisor` 分析/调试通道、提高 WHEA 日志级别、保持 Small/Kernel dump 设置，以便下次复现时抓到宿主侧证据。
8. **硬件保修路径**：若 BIOS 334 + 默认设置 + 内存测试后仍复现同签名 MCE，按"CPU/主板硬件故障"走 ASUS 保修（i9-13980HX 为 BGA，需整机送修）；可附带本报告的 6 份 panic dump 作为证据。
9. **（禁止项，仅记录）** 不刷非官方 BIOS、不改电压/倍频/PL1/PL2/内存时序、不禁用 MCE、不改电源计划、不重启 Windows、不跑长时间压力测试——本次调查全程未执行。

## 9. 方法与局限

- 只读采集：`Get-WinEvent`/`Get-CimInstance`/`Get-Counter`/`bcdedit /enum`/文件列举；未改任何注册表、BIOS、电源、WSL 配置，未重启。
- 未取得：guest `dmesg`/`journal` 崩溃前全文（需 root，`sudo -n` 无密码）；WSL crash-dump 每份仅约 4 KB 尾部；`MSAcpi_ThermalZoneTemperature` 拒绝访问（改用性能计数器 `\_tz.tz00`=**27.85 ℃**，即 3010×0.1 K）；Hyper-V-Hypervisor 通道未启用。
- 瞬时性能计数器（14:30）：`% of Maximum Frequency`=87%，`Processor Frequency`=2005 MHz（MaxClockSpeed=2200），Load=76%——**无降频/热节流证据**，但仅瞬时值，不能代表崩溃时刻。
- 证据文件（均在 `logs/host/`）：`01_whea_errors_channel.xml.txt`（3 条 BootErrorRecordTable 原始 XML）、`02_whea_rawdata_hex.txt`、`03_cper_parse.txt`（CPER 段解析）、`04_system_state.txt`（WHEA-Logger/通道/页面文件/内存/服务/计数器）、`05_whea_events_xml.txt`（含 WHEA-Logger Id17 完整 XML）、`06_boot_and_dump.txt`（bcdedit/转储/通道）、`07_mce_window_systemlog.txt`（六个崩溃窗口 System 关键词排查）、`wsl-crash-panics/`（6 份内核 panic 原文，核心证据）。

---

## 机器可读结论（Lead 追加，供 `scripts/p3_gate.py` 的 G01 读取）

HOST_VERDICT=UNSTABLE
HOST_VERDICT_REASON=2026-12-12 共 6 次 UC MCE（04:02:50 / 04:21:13 / 04:28:46 / 04:38:44 / 14:12:54 / 14:14:40），WHEA 通道无对应记录，其中 14:14:40 那次 uptime 仅 90.7 s 即复现 ⇒ 判定当前宿主机不具备可靠构建条件（保守判定）。
HOST_VERDICT_SCOPE=仅影响构建可靠性判定；不影响已完成的离线静态分析结论。
