# Begonia / MT6785 on GKI 5.15.216 —— 宿主稳定性、UFS 存储路线与 P3 准入（本轮最终报告）

> 项目：Redmi Note 8 Pro / `begonia` / MediaTek MT6785（Helio G90T）从 4.14 移植到 ACK/GKI `5.15.216-android14-11`
> 树：`/home/Fog/projects/begonia-gki-5.15/sources/gki/common`，分支 `port/begonia-5.15-bringup`
> 基线：`afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`（22 个未提交改动 = 11 修改 + 11 新增；`common_patch_sha=a4c2c081…`）

> **勘误（2026-12-13，P2.27–P2.32 收尾轮追加）**：本文首行原写作 "Redmi K30 4G"，属设备名错误，
> 已更正为 Redmi Note 8 Pro / `begonia` / MediaTek MT6785。另有三点为本轮复核结论，正文按历史记录保留：
> ① 文中"`.wslconfig` memory=24GB / swap=8GB"是**当时**的配置，本轮已改为 `memory=16GB`、`processors=16`
> （swap=8GB、swapFile、mirrored、autoProxy 保留），见 `docs/P2_CLOSURE_REPORT.md` §P2.28；
> ② 文中 22 个未提交改动已在本轮按子系统拆成 10 个本地提交（HEAD `49b2f247c4262620e65480eb2ee826ad552da50b`），
> 历史产物 `dist_begonia*` 全部保留并冻结 SHA-256，见 `artifacts/p2_27/`；
> ③ 崩溃材料的计数口径：**6 份内核 panic 文本 + 3 份二进制 crash dump = 9 个崩溃文件**，
> 它们**不等于 9 次已确认的 UC MCE**；其中 6 份 panic 文本内部记录的是 6 次 MCE 报告，
> 3 份 dmp 只能证明确实发生过 guest 崩溃，不能独立证明 MCE 次数。
> 报告日期：2026-12-12；上一份报告：`docs/P2_FINAL_REPORT.md`（P2.11–P2.18）
> 本报告只覆盖本轮：**P2.19–P2.25 + 十二问 + P3 重评**

---

## 0. 本轮结论摘要（先看这 8 条）

1. **WSL2 的 6 次 Machine Check 不是"编译太猛"造成的单点问题**：9 个崩溃文件（3 个 dmp + 6 个文本）里 6 份 panic 文本逐字同构（`b200000080060001`、Bank 0、MCACOD 0x0001、UC=1+PCC=1、ADDRV=0、microcode `ffffffff`），与三个公开 WSL 案例同款 status 字。证据等级：**宿主资源/虚拟化层 LIKELY，硬件故障未 CONFIRMED**（P2.19）。
2. **本机页面文件本来就是系统托管**（`Win32_PageFileSetting` 为空、`C:\pagefile.sys` 9,079 MB 可自动增长），所以三个公开案例的"最佳修复"在本机**已无操作空间**；但构建峰值 commit 到 45.5 GB(**97%**)、页面文件峰值 6.8 GB，提交压力确实存在（P2.19 / Q2）。
3. **Begonia 的系统盘是 UFS 2.1，不是 eMMC**：`ufshcd bootdevice` 绑定、`/proc/partitions` 只有 `sda/sdb/sdc`、全系统无 `mmcblk`、`by-name/boot -> sdc34`。`mmc0` 只是 **SD 卡槽**（MSDC1），eMMC 控制器 MSDC0 在 UFS 启动时被 `boot_type` 拦成 `-ENODEV`（P2.20）。
4. **存储移植主线已切到 UFS**：5.15 内核树本来就带 `drivers/ufs/host/ufs-mediatek.c` 与 `drivers/phy/mediatek/phy-mtk-ufs.c`，`clk-mt6785.c` 也已注册全部 UFS 时钟门；缺的是 DTS 节点、defconfig 开关与 `bootdevice` 命名兼容（P2.21）。
5. **UFS 启动仍有内核外阻断**：host 的 `reset` 三件套、EL3 的 SMC（`0x276`）/TF-A 实现、以及 ROM `fstab` 写死的 `platform/bootdevice/by-name/*`，其中至少一项不是改内核能解决的（P2.22）。
6. **构建完成（含 UFS 与配置清理），但整包不可逐位复现**：r4/r5（旧配置）、r6（UFS 落盘后）、r7（配置清理后，**验收构建** `artifacts/dist_begonia_r7_final`）、r8（r7 同输入第二次独立构建）全部 `BUILD_OK`、各 266 个 action；`System.map`、全部 DTB 逐位一致，`Image` 差异 100% 来自**每次构建重新生成的模块签名密钥**（`.notes` build-id + `.init.data` 1,085 B + 59 个 `.ko` 尾部签名块）；r1（`dist_begonia`）的 65,536 B 差异已定位为**热缓存增量构建**，不再作为独立证据（P2.24）。
7. **ABI：KMI 7,032 符号与官方 `abi_gki_aarch64.stg` 逐字节一致、缺失 0**；导出面多出 7,916 条但"新增 KMI 导出 = 0"（根因 `TRIM_UNUSED_KSYMS` 未开）；官方 bazel ABI target **未实跑**（Q11）。
8. **P3 门禁实跑 = `PASS 14 / FAIL 0 / UNVERIFIED 2`**，分级 `P3-A=GO P3-B=GO P3-C=NOT_READY P3-D=NOT_READY`，总体 `NO-GO`：静态可构建、静态 bringup 就绪，但 UFS 运行时识别与首阶段启动仍无证据；**本轮没有、也不应该做任何上机操作**（Q12）。

---

## 1. 证据等级与口径

| 等级 | 含义 |
|------|------|
| `CONFIRMED` | 有直接证据（日志/文件/命令输出），可复核 |
| `LIKELY` | 多条一致证据支持，但缺一环直接证明 |
| `EVIDENCE_MISSING` | 明确写出"缺什么证据、怎么补" |
| `DISPROVED` | 已被证据否定（保留原文，另列更正条目） |

本报告所有 `文件:行号` 均可在 `sources/gki/common`、`sources/ref/*`、`logs/*`、`artifacts/*` 中复核；不含任何"推测即结论"的表述。

---

## 2. 本轮章节索引

| 章节 | 主题 | 结论等级 |
|------|------|----------|
| P2.19 | 宿主机 MCE 只读取证与研判 | 宿主资源/虚拟化 LIKELY |
| P2.20 | 系统存储判定（UFS vs eMMC） | CONFIRMED = UFS |
| P2.21 | MT6785 UFS 真实移植（DTS/config/驱动对接） | 见 §P2.21 |
| P2.22 | UFS 启动依赖图与阻断 | 见 §P2.22 |
| P2.23 | 配置污染（35 条 D 类）复审 | 见 §P2.23 |
| P2.24 | 重建可复现性实验（r4/r5、r6/r7、r7/r8、r1 异常） | 代码与布局可复现 / 整包不可复现 |
| P2.25 | P3 门禁四级重构 | 见 §P2.25 |
| P2.26 | 十二个必答问题 | — |

---
## P2.19 宿主机 Machine Check 只读取证与研判

### P2.19 宿主机稳定性：MCE 归因与低提交余量验证

#### P2.19.1 观测到的事实（2026-12-12 当天）

WSL 的 panic 捕获位于 `%LOCALAPPDATA%\Temp\wsl-crashes`，当天共 9 个文件，分两类：

| # | 时间 | 文件类型 | 大小 | 内容 |
|---|------|---------|------|------|
| 1 | 03:56:47 | `wsl-crash-*.dmp` | 188,416 B | 二进制 core dump（可执行体 `/tmp/tmp.jQVuxHMfK1`），无内核日志 |
| 2 | 03:57:26 | `wsl-crash-*.dmp` | 188,416 B | 同上 |
| 3 | 03:58:00 | `wsl-crash-*.dmp` | 188,416 B | 同上 |
| 4 | 04:02:50 | `kernel-panic-*.txt` | 4 KB | `Kernel panic - not syncing: Fatal machine check`，uptime 1955.8 s |
| 5 | 04:21:13 | `kernel-panic-*.txt` | 4 KB | 同上，uptime 1092.9 s |
| 6 | 04:28:46 | `kernel-panic-*.txt` | 4 KB | 同上，uptime 439.1 s |
| 7 | 04:38:44 | `kernel-panic-*.txt` | 4 KB | 同上，uptime 588.9 s |
| 8 | 14:12:54 | `kernel-panic-*.txt` | 4 KB | 同上，uptime 404.7 s |
| 9 | 14:14:40 | `kernel-panic-*.txt` | 4 KB | 同上，uptime 90.7 s |

六份 `kernel-panic-*.txt` 的 MCE 记录逐字一致，以最晚一份（14:14:40）为例：

```
[   90.724799] mce: [Hardware Error]: Machine check events logged
[   90.725488] mce: [Hardware Error]: CPU 1: Machine Check Exception: 4 Bank 0: b200000080060001
[   90.725507] mce: [Hardware Error]: TSC 33593f44ca
[   90.725636] mce: [Hardware Error]: PROCESSOR 0:b0671 TIME 1797056081 SOCKET 0 APIC 1 microcode ffffffff
[   90.725641] mce: [Hardware Error]: Run the above through 'mcelog --ascii'
[   90.726177] mce: [Hardware Error]: Machine check: Processor context corrupt
[   90.726183] Kernel panic - not syncing: Fatal machine check
```

关键点：**`4` = MCE 编号 4（可恢复性不可判定），Bank 0，status `b200000080060001`，microcode `ffffffff`**。注意这是 guest 侧内核打印，不是宿主 WHEA 记录。

#### P2.19.2 status 字解码（`b200000080060001`）

| 域 | 值 | 含义 |
|----|----|------|
| VAL | 1 | 状态有效 |
| UC | 1 | 不可纠正 |
| EN | 1 | 已使能错误上报 |
| MISCV | 0 | MISC 无有效值 |
| ADDRV | 0 | **无有效故障地址**（与 `ADDR 0` 一致） |
| PCC | 1 | 处理器上下文被污染（这正是触发 panic 的原因） |
| S | 0 | 非 SMM/scrub |
| AR | 0 | 非动作必需 |
| MCACOD | `0x0001` | Intel 定义中为 **unclassified（未分类）**，非内存/缓存/TLB/总线具名类别 |
| MSCOD | `0x0006` | 模型相关扩展码 |

`PROCESSOR 0:b0671` = family 6 model 0xB7（Raptor Lake），与本机 i9-13980HX 一致；但 **microcode 显示 `ffffffff`**。真实硬件 MCE 一定携带可读的微码版本号，`ffffffff`（全 1）是虚拟化环境下 MSR 未被拦截/未实现时读回的典型占位值。换言之，这条记录是**以 guest 可见信息"合成"出来的 MCE**，而不是从真实硅片错误引脚上原样转录的。

#### P2.19.3 Windows 侧同步证据（只读采集）

| 项目 | 实测值 | 判读 |
|------|--------|------|
| `AutomaticManagedPagefile` | `True` | 页面文件由系统托管 |
| `C:\pagefile.sys` | AllocatedBaseSize 8999 MB，CurrentUsage 1430 MB，PeakUsage 3520 MB | 非固定小页面文件，峰值后已自动增长 |
| `TempPageFile` | `False` | 未启用临时页面文件 |
| CommitLimit | 43,396,128,768 B（40.42 GiB） | 物理 31.6 GiB + 页面文件 |
| CommittedBytes | 28.3 GB（66%） | 常态占用 |
| PhysicalInUse / NonPagedPool | 16.1 GiB / 1.47 GiB | — |
| WHEA-Logger（System 日志，2026-11-04 起，38 天） | **仅 1 条**，2026-**11-12** 04:30:51，ID 17，**PCIe AER 已纠正错误**（`VEN_8086&DEV_A70D` 根端口） | 无任何 CPU/Memory/Bus 类不可纠正 WHEA；该条早于 12-12 崩溃一个月，**与本次无关** |
| `Volsnap` Event 25 | 2026-12-12 **03:42:28**（距首次崩溃 14 分钟）：「卷影副本存储无法按时增长，卷 C: 的卷影复制被删除，请减少 IO 负荷」 | 宿主 C: 在首次崩溃前已处于 IO/空间压力（C: 仅剩 16.7 GB） |
| `HAL` Event 21 ×3 | 2026-12-12 00:31:43/44：「未设置硬件实时时钟，因为评估 ACPI 时间和警报设备方法失败」 | RTC/ACPI 问题，**非**硬件错误 |
| `Hyper-V-Hypervisor` Event 167 ×2 | 2026-12-12 19:08/19:18：因启用超线程而未启用侧信道缓解 | 提示性告警，与崩溃无因果 |
| 宿主微码 | `Update Revision = 0x0000012B`（Intel64 Family 6 Model 183 Stepping 1） | 宿主微码正常，反证 guest 的 `ffffffff` 是虚拟化占位值 |
| 页面文件峰值 | `PeakUsage = 6,830 MB`（分配 9,079 MB） | 一天内确实被压到 6.8 GB |
| Resource-Exhaustion-Detector (2004) | **0 条** | Windows 未报告提交内存耗尽 |
| Kernel-Power 41 | 3 条（11-16、11-28、11-29） | 与 12-12 的崩溃窗口无关 |
| 崩溃时刻的 System 事件 | 03:56/03:57/04:21/04:28/04:38 均为 **0 条** | 宿主对 guest panic 几乎无感知 |
| Hyper-V-Worker-Admin 通道 | 查询被拒（`Attempted to perform an unauthorized operation`） | 未提权，按授权约束未读取 |

补充：`.wslconfig` 实测为 `memory=24GB`、`swap=8GB`、`swapFile=G:\WSL\swap.vhdx`、`networkingMode=mirrored`、`autoProxy=true`。本轮构建期 WSL 实际 commit 峰值 18.8 GB、WS 13.6 GB，宿主 Commit 峰值 40.84 GB / 91%，随后 CommitLimit 自动从 40.42 GiB 涨到 44.44 GiB。

#### P2.19.4 与三个公开案例的比对

| 案例 | CPU | microcode | status 字 | 宿主页文件 | 关闭原因 |
|------|-----|-----------|-----------|-----------|----------|
| microsoft/WSL#41649 | Core Ultra 7 165H（0xA06A4），64 GB | — | 同款 `b200000080060001` | 手动固定 12288 MB | 作者改为**系统托管页面文件**后 18 天零复现（2026-09-29 关闭） |
| microsoft/WSL#41659 | 同本机 0xB0671 | — | 同款 | 固定 16 GB | 作者结论：**底层 Windows 页面文件配置错误**，恢复默认后正常 |
| microsoft/WSL#13258 | Alder Lake 0x906A3，32 GB | — | 同款 | 仅 2 GB | 恢复系统托管页面文件后消失 |
| **本机** | 0xB0671 | **ffffffff** | **同款** | **自动托管（8999 MB，可增长）** | — |

四个案例的共同点是：**同一 status 字、Bank 0、MCACOD 0x0001、UC+PCC 组合、无地址、无宿主 WHEA**；三个公开案例的修复动作都指向 Windows 页面文件/提交内存配置，且**没有一例最终被确认为 CPU 硬件故障**。#41649 中有协作者提出 "The log shows many hyper-V allocation failures. Meaning the VM was promised memory that the host cannot provide."，另一名协作者（AMD 5800H）在同一 panic 前后数秒观察到 Event 2004 与 `vmmemWSL` 16.6 GB。

#### P2.19.5 归因判定（分层，不越证据）

**已被证据支持：**
1. 六次 panic 的 MCE 记录是完全同构的：同 status 字、同 Bank 0、同 MCACOD、同 PCC，且**均无故障地址**（ADDRV=0）。
2. 本机显著区别于三个公开案例的一点是：**页面文件已是系统托管**，且实测 commit 只到 66%（空载）/ 95%（构建峰值）就发生 panic，不存在"页面文件被固定成小尺寸"的配置缺陷。也就是说，公开案例里那条最有效的修复动作在本机**已经处于正确状态**。
3. 38 天内宿主没有任何不可纠正的 CPU/内存 WHEA 记录；唯一的 WHEA 是一条 PCIe 可纠正错误，且发生在 **2026-11-12**（早于 12-12 崩溃一个月，与本次无关）。12-12 当天宿主无 WHEA、无 BugCheck、无 `Kernel-Power 41`。
4. `microcode ffffffff` 说明该记录不是从真实 MSR 原样读出，而是虚拟化路径合成的。

**已被证据削弱：**
- "宿主机物理 CPU 已损坏"：缺乏任何宿主侧不可纠正错误或 CPU 类 WHEA 支持。
- "Windows 提交内存耗尽"：无 Event 2004，无 commit 触顶，panic 时 WSL 提交量远低于 24 GB 限额。
- "我们自己的构建负载触发"：panic 发生在 uptime 90 s 到 1955 s 之间，其中 14:14 那次在空载 90 s 内即发生；而本轮 10 次构建（含 95% commit 峰值）一次都没触发。

**仍未决：**
- 该 MCE 究竟由 Hyper-V 的哪条路径注入（guest 侧 `__mcheck_cpu_clear`、`msr` 透传、还是 vPCI/AER 的转发）——guest 内核只能看到最终结果。
- 是否存在与宿主内存压力耦合的时序窗口：三次公开案例都把"内存承诺失败"当作触发条件，本机也有 `hv_balloon: Max. dynamic memory size: 24576 MB` 在 panic 前 36–41 秒出现的记录（14:14 与 04:21 两次），但同样的 balloon 事件在多数 panic 中缺失。

#### P2.19.6 结论

本机的 MCE 与 #41649/#41659/#13258 **属于同一故障模式**；该模式在公开案例中从未被确认为硬件损坏，且其已知修复项（页面文件交由系统托管）本机已满足。因此现阶段**不能**把 P3 阻断归因于"CPU 硬件故障"，也不能宣称"已定位根因"。可继续执行的行动是：限制提交内存峰值、保持页面文件托管、监控再做若干次高负载构建，并用"是否复发"来区分环境耦合与硬件退化。

#### P2.19.7 建议的宿主配置变更（**未执行，等待授权**）

按 m04932 的约束，任何 Windows 侧配置改动都必须"先出变更+恢复方案并等待授权"。当前拟定的最小变更集：

| 变更 | 现值 | 建议值 | 收益 | 恢复方式 |
|------|------|--------|------|----------|
| `[wsl2] memory` | 24GB | 16GB | 把 guest 内存承诺压到物理内存 50%，降低 balloon/承诺失败窗口 | 改回 `memory=24GB` |
| `[wsl2] processors` | 未设置（=全部 32） | 16 | 降低 guest vCPU 数与 host 调度压力 | 删除该行 |
| 页面文件 | 系统托管 8999 MB | **保持不变** | 公开案例的最优配置 | 无需恢复 |

裁定依据：r4/r5 两次全量构建在 commit 91%/95%、vmmemWSL 19 GB 的峰值下均未触发 MCE，说明"当前构建负载 + 当前配置"尚未进入可复现的触发区；因此变更应定位为**降低风险**而非**修复已证实的根因**，且必须可一键回滚。若用户在授权时刻选择"暂不改动"，则改为纯监控模式并记录复发次数，同样成立。

---

## P2.20 Begonia 系统存储判定（UFS vs eMMC）

### P2.20 存储判定：Begonia 的系统盘是 UFS 2.1，不是 eMMC

#### P2.20.1 结论先行

| 问题 | 答案 | 决定性证据 |
|------|------|-----------|
| 系统存储是 UFS 还是 eMMC？ | **UFS 2.1**（host `0x11270000`，IRQ GIC_SPI 104，1 lane，HS-G3） | 真机启动日志 `ufshcd bootdevice` 已绑定并协商 gear=[3,3]/lane=[1,1]/rate=2（`logs/bootchain/stage/dev/console_ramoops.txt:31,36-37`） |
| `mmc0` 是什么？ | **MSDC1 的 SD 卡槽**（基址 `0x11240000`，重命名 `externdevice`），不是 eMMC | `/sys/class/mmc_host/mmc0 -> devices/platform/externdevice/mmc_host/mmc0`（`class_detail.txt:34-36`）；`mmc.txt:1-4` 中无 `mmc0:0001`（无卡） |
| eMMC（MSDC0，`0x11230000`）呢？ | 设计上存在，但**运行期被驱动主动拒绝**：`boot_type != SDMMC` 时返回 `-ENODEV` | `drivers/mmc/host/mediatek/ComboA/mt6785/msdc_cust.c:1432-1435`（调用点 `:1589-1592`） |
| 系统分区在哪？ | UFS LUN 上的 SCSI 盘：`sda`/`sdb` 各 4 MB（boot LUN），`sdc` 124,960,768 KB（用户 LUN，含 sdc1…sdc47） | `/proc/partitions`（`proc_partitions.txt:36-38`）；`by-name/boot -> /dev/block/sdc34`（`docs/BOOT_CHAIN_ANALYSIS.md:40-43`，sha256 与出厂 boot.img 一致） |
| `mmcblk0boot0/1` 是什么？ | 指向 `sda`/`sdb` 的**兼容符号链接**，底层块设备是 SCSI | `devnodes.txt:1-3` |

一句话：**此前"mmc0 是系统存储 / eMMC HS400 是启动关键路径"的假设是错的**；真正必须打通的是 UFS host + M-PHY。

#### P2.20.2 两条假设都做过检验

不是"看到规格就改结论"，而是用真机取证推翻了旧假设：

| 假设 | 判定 | 反证/正证 |
|------|------|----------|
| 系统存储 = UFS | 成立 | 启动日志有 `ufshcd` 绑定；`/proc/partitions` 有 sda/sdb/sdc；`androidboot.boot_devices` 含 `soc/11270000.ufshci`（`cmdline_raw.txt:1`） |
| 系统存储 = eMMC | 不成立 | 全系统无 `mmcblk` 设备；`mmc0` 属 `externdevice`（SD）；MSDC0 probe 返回 `-ENODEV` |
| 两者都编进内核、靠 boot_type 二选一 | 成立 | 4.14 配置同时开 UFS 与 eMMC（`begonia_user_defconfig:266-269` 与 `:415-419`），运行期由 `get_boot_type()` 分流 |

#### P2.20.3 UFS 节点参数（4.14 实测 → 4.19 模板 → 5.15 目标）

| 参数 | 4.14 begonia（出厂 DTB 一致） | 4.19 参考树 | 5.15 需要 |
|------|------------------------------|-------------|-----------|
| compatible | `mediatek,ufshci`（`mt6785.dts:2924`） | `mediatek,mt8183-ufshci`（`mt6785.dts:3281`） | 抄 4.19（5.15 驱动只匹配 mt8183，`ufs-mediatek.c:45`） |
| reg | `0x11270000` + `0x2300` | 同 | 同 |
| interrupts | GIC_SPI 104，LEVEL_LOW | 同 | 同 |
| clocks | `ufs0-clock`、`ufs0-unipro-clk`、`ufs0-mp-clk`、`ufs0-aes-clk` | 同 | 同（驱动按名 `clk_get`，`ufs-mediatek.c:465`） |
| vcc | `<&mt_pmic_vemc_ldo_reg>`，3.0 V（vemc 范围 2.9–3.3 V） | 同 | 同（`ufshcd-pltfrm.c:180` 按 "vcc" 取） |
| vccq / vccq2 | 硬件不接（注释明示 VCCQ2 走外部 LDO） | 无 | 无需 |
| resets | 无（私有驱动自己复位） | 3 路：`hci_rst`/`unipro_rst`/`crypto_rst`（`:3301-3303`） | **必须补**（`ufs-mediatek.c:194-199` 取 3 路） |
| refclk | 无属性 | `mediatek,refclk_ctrl = <1>`（`:3306-3307`） | 抄 4.19 |
| PHY | `ufs_mphy@11fa0000`，`mediatek,ufs_mphy`（私有裸 iomap） | `phy@11fa0000` + `mediatek,mt8183-ufsphy` + `phys=<&ufsphy>` | 抄 4.19 |
| lanes | `lanes-per-direction = <1>` | 未写 | 保留 1 lane |
| status | 无（默认启用） | 无 | 保持启用 |

#### P2.20.4 4.14 / 4.19 / 5.15 的框架差异（决定 P2.21 策略）

- **4.14（出厂）**：MTK 私有 `drivers/scsi/ufs/ufs-mtk.c` + `mediatek/mt6785/ufs-mtk-platform.c`，仍然复用 `ufshcd-core`；**没有 reset/PHY 框架**，PHY 由平台文件直接 iomap 私有寄存器（`ufs-mtk-platform.c:560-572,630-693`）；probe 先看 `get_boot_type()`（`ufs-mtk.c:2706-2713`）；成功后把自己 `device_rename` 成 `bootdevice`（`:833,877`）。
- **4.19（参考树，同 SoC）**：改用上游 `drivers/ufs/host/ufs-mediatek.c` + `drivers/phy/mediatek/phy-mtk-ufs.c`，DTS 增加 `phys`、3 路 `resets`、`refclk_ctrl`。**这就是 MT6785 上跑通的模板**。
- **5.15（AKI/GKI）**：同一族上游驱动已在树内（`ufs-mediatek.c:45` 只 match mt8183），核心在 `drivers/ufs/core/`；但**没有** `boot_type` 门控，也**没有** `bootdevice` 重命名。

#### P2.20.5 5.15 的可复用与缺口

**可直接复用**：`drivers/ufs/core/*`（GKI 已 `CONFIG_SCSI_UFSHCD=y`）、`drivers/ufs/host/ufs-mediatek.c`、`drivers/phy/mediatek/phy-mtk-ufs.c`（`mediatek,mt8183-ufsphy`）、4.19 的 DTS 段落、以及 5.15 已有的 `mtk-sd`（只用于 SD 卡槽）。

**必须新增**：
1. DTS：5.15 `mt6785.dtsi` **完全没有** ufshci/ufsphy 节点（`:567-586` 只有被 disable 的 mmc0）。
2. 配置：`begonia_gki_defconfig` 缺 `CONFIG_SCSI_UFS_MEDIATEK`（`drivers/ufs/host/Kconfig:71-75`，会自动 select `PHY_MTK_UFS`）。
3. 启动路径兼容：ROM 的 `fstab.mt6785:12-13` 写死 `platform/bootdevice/by-name/*`，而 5.15 无 `device_rename`。三个方案：DT 节点名 `bootdevice@11270000`、驱动内改名、改 fstab（ROM 只读，否决）。当前倾向前两者之一，需实测确认 `ufshcd` 是否按 DT 节点名生成 `platform/bootdevice`。

#### P2.20.6 需要修正的既有结论（保留历史，不静默改写）

| 位置 | 原结论 | 更正 |
|------|--------|------|
| `docs/P0_SOURCE_AUDIT.md:167,189,265,301` | "UFS 控制器存在但板上不用""内部存储=eMMC/HS400 bootable" | **错**：系统盘是 UFS；msdc0 的 `okay/bootable` 只是平台共用 DTS，运行期被 `boot_type` 拦掉 |
| `docs/P0_SOURCE_AUDIT.md:593,876` | UFS probe 的 `boot_type` 检查仅为"待实机确认" | 该检查正是判定依据，实机已确认 UFS 启动 |
| `docs/_parts/matrix_review.md:151,158` | "UFS 可以彻底不做" | **错且危险**：删 UFS 将无根文件系统 |
| `docs/_parts/refsrc.md:124,146,222,258` | 同 eMMC 结论 | 同上更正 |
| `docs/_parts/p2_mmc2.md`（全篇前提） | mmc0=系统存储、HS400/vmmc 为启动关键路径 | mmc0=SD host；eMMC/HS400 降级为**非启动关键路径** |
| `docs/_parts/p2_bringup_boot_stage.md:137,283,322` | 判据含 `mmc0:0001` | 改为 `ufshcd`/`scsi host` 出现、`/proc/partitions` 有 sda/sdb/sdc、`sdc34` 首 8 字节 `ANDROID!` |
| `docs/MT6785_DRIVER_PORTING_MATRIX.md:218` | "UFS 是否在板上：待实机 dmesg" | **CONFIRMED：是** |

#### P2.20.7 仍缺证据（EVIDENCE_MISSING）

1. 5.15 上游 `ufs-mediatek` + `phy-mtk-ufs` 能否在 MT6785 上一次点亮——4.19 同 SoC 同 compatible 给了较高把握，但 4.14 私有 Mphy 校准序列（`ufs-mtk-platform.c:630-693`）是否被上游 PHY 驱动完全覆盖，**未上机无法确认**。
2. `bootdevice` 命名兼容方案未定，影响 first-stage 挂 `/data`。
3. `mmcblk0boot0/1 -> sda/sdb` 的符号链由谁创建（ROM 的 ueventd 规则？）未知。
4. UFS LUN 布局（sda/sdb=4 MB boot LUN、sdc=用户 LUN）来自 LK 配置，内核树内无出处。
5. 单 lane 是否硬件如此，无原理图佐证。

---

## P2.20-A 存储判定的逐条取证记录（附录）

### P2.20 系统存储判定：UFS，不是 eMMC（只读调查）

**一句话结论**：begonia 的系统存储是 **UFS 2.1**，host 基址 `0x11270000`（IRQ GIC_SPI 104、1 lane、HS-G3），M-PHY 基址 `0x11fa0000`；`mmc0` **不是 eMMC**，而是 SD 控制器 MSDC1（`0x11240000`，重命名 `externdevice`）；eMMC 控制器 MSDC0（`0x11230000`）在 UFS 启动时被驱动按 `boot_type` 主动 `-ENODEV`，根本没有注册块设备。

#### 0. 两个假设都检验过

| 假设 | 判定 | 决定性证据 |
|---|---|---|
| 系统存储 = UFS | **成立** | 真机启动日志 `ufshcd bootdevice`（`logs/bootchain/stage/dev/console_ramoops.txt:31,36`）；`/proc/partitions` 只有 sda/sdb/sdc、**无 mmcblk**（同目录 `proc_partitions.txt:36-38`）；`by-name/boot -> /dev/block/sdc34`（`docs/BOOT_CHAIN_ANALYSIS.md:40-43`） |
| 系统存储 = eMMC | **不成立** | 无 mmcblk 设备；`/sys/class/mmc_host/mmc0 -> devices/platform/externdevice/...`（`class_detail.txt:34-36`）；MSDC0 在非 SDMMC 启动时返回 `-ENODEV`（`cust_mt6785_msdc.dtsi` 同源驱动 `mt6785/msdc_cust.c:1432-1435`） |

#### 1. 证据表

| # | 结论 | 证据（文件:行号） |
|---|---|---|
| 1 | 4.14 begonia 构建配置启用 UFS：UFSHCD + PLATFORM + 私有 MTK 框架 + crypto | `arch/arm64/configs/begonia_user_defconfig:266-269` |
| 2 | 同一配置也启用私有 eMMC 驱动（两套同时编入，靠 boot_type 二选一） | `begonia_user_defconfig:415-419`（MMC_MTK_PRO / MTK_EMMC_SUPPORT / HW_CQ） |
| 3 | 出厂 4.14.186 内核同样启用 UFS 与 eMMC | `D:\Project\REDMI\__config.gz:2025-2032`；MMC 段 `:3643-3667` |
| 4 | 4.14 UFS = MTK 私有框架叠在 `ufshcd-core` 上，**不是**上游 `ufs-mediatek.c` | `drivers/scsi/ufs/Kconfig:105`；`Makefile:23-24`（ufshcd-core）、`:32-35`（ufs-mtk/平台/dbg） |
| 5 | 驱动 of_match 只有 `"mediatek,ufshci"` | `drivers/scsi/ufs/ufs-mtk.c:2746-2747` |
| 6 | probe 仅在 `get_boot_type()==BOOTDEV_UFS` 时继续，否则 `-ENODEV` | `ufs-mtk.c:2706-2713`；枚举 `drivers/misc/mediatek/include/mt-plat/mtk_boot_common.h:35-36` |
| 7 | 4.14 无独立 UFS PHY 驱动，PHY 由平台文件直接 iomap 私有寄存器（0x008C/0xB044/0xA0AC…） | `mediatek/mt6785/ufs-mtk-platform.c:560-572,630-693`；`drivers/phy/mediatek/` 下无 ufs 源文件 |
| 8 | SoC dts 的 ufshci **没有 status 属性（默认启用）**，出厂 DTB 亦然 | `mt6785.dts:2923-2989`；`stock.dts:3756-3774`；`logs/suzaku/15_final.txt:2` |
| 9 | UFS PHY 节点 `ufs_mphy@11fa0000`（compatible `mediatek,ufs_mphy`） | `mt6785.dts:2993-2996`；`stock.dts:3776-3779` |
| 10 | MSDC0（eMMC host）节点与板级参数：8-bit、HS400、`bootable`、`status=okay` | `mt6785.dts:2901-2905`；`cust_mt6785_msdc.dtsi:15-36`（index/bus-width/non-removable/host_function/bootable） |
| 11 | MSDC1（microSD）：4-bit、`MSDC_SD`、`no-mmc`、`cd-gpios=<&pio 8>`、VMCH/VMC | `mt6785.dts:2907-2911`；`cust_mt6785_msdc.dtsi:45-74` |
| 12 | MSDC 侧同款 boot_type 门控：`id==0 && boot_type!=SDMMC → -ENODEV` | `drivers/mmc/host/mediatek/ComboA/mt6785/msdc_cust.c:1432-1435`（调用链 `:1589-1592`） |
| 13 | msdc0→`bootdevice`、msdc1→`externdevice` 重命名 | `mt6785/msdc_cust.c:1541-1544` |
| 14 | UFS 把自己也重命名为 `bootdevice`，统一 ROM 的 fstab 路径 | `ufs-mtk.c:833,877` |
| 15 | LK 的 `/proc/cmdline` 同时列出两种 boot device，UFS 在列 | `logs/bootchain/stage/dev/cmdline_raw.txt:1`（`androidboot.boot_devices=bootdevice,soc/11230000.mmc,...,soc/11270000.ufshci,11270000.ufshci`） |
| 16 | 真机启动日志：UFS 以 `bootdevice` 绑定，协商 gear=3/1 lane/FAST MODE rate=2 | `console_ramoops.txt:31,36-37` |
| 17 | 真机分区：sda 4096K、sdb 4096K、sdc 124,960,768K（+sdc1…sdc47），无 mmcblk | `proc_partitions.txt:36-38` 起 |
| 18 | sda/sdb 被兼容命名成 `mmcblk0boot0/1`（只是符号链接，block 设备仍是 SCSI） | `devnodes.txt:1-3` |
| 19 | `mmc0` 是全系统唯一 mmc host，属于 `externdevice`（MSDC1/SD），且无卡 | `class_detail.txt:34-36`；`mmc.txt:1-4`（`mmc0:0001` 不存在） |
| 20 | boot 分区实为 UFS LUN 上的 sdc34（sha256 与出厂 boot.img 相同） | `docs/BOOT_CHAIN_ANALYSIS.md:40-43`（另 `:316-317` 分区表） |
| 21 | ROM fstab 用 `platform/bootdevice/by-name/*`；`emmc` 只是 fstype 标签 | boot.img ramdisk `fstab.mt6785:11-17,22`（`/tmp/p2_ufs20/rd/` 提取件） |
| 22 | 4.19 参考树换成上游 `ufs-mediatek`+`phy-mtk-ufs`，并删掉私有 msdc 节点 | `mt6785.dts:3280-3321`、`:3227-3244`（msdc0/1 整段注释）、`:3256/:3268`（mmc0/mmc1 disabled）；`ufs-mediatek.c:89`；`phy-mtk-ufs.c:241` |
| 23 | 5.15 已有上游驱动可直接复用 | `drivers/ufs/host/ufs-mediatek.c:45`；`drivers/phy/mediatek/Kconfig:19`、`Makefile:7`、`phy-mtk-ufs.c:205`；GKI `gki_defconfig:544-549` |
| 24 | 5.15 begonia 现状：未开 UFS、dts 无 ufshci/ufsphy，只有 disabled 的 eMMC mmc0 | `arch/arm64/configs/begonia_gki_defconfig:55`（仅 `CONFIG_MMC_MTK=y`）；`mt6785.dtsi:567-586`；`mt6785-begonia.dts:70-71` |

#### 2. UFS 节点参数表（4.14 实测 / 4.19 模板 / 5.15 目标）

| 参数 | 4.14 begonia（出厂 DTB 同） | 4.19 参考树（模板） | 5.15 需要 |
|---|---|---|---|
| compatible | `mediatek,ufshci`（`mt6785.dts:2924`） | `mediatek,mt8183-ufshci`（`:3281`） | 抄 4.19；5.15 驱动只匹配 mt8183（`ufs-mediatek.c:45`） |
| reg | `0x11270000` + `0x2300`（`:2925`） | 同（`:3282`） | 同 |
| interrupts | GIC_SPI 104, LEVEL_LOW（`:2926`） | 同（`:3283`） | 同 |
| clocks | `ufs0-clock`/`ufs0-unipro-clk`/`ufs0-mp-clk`/`ufs0-aes-clk`（`:2929-2938`） | 同（`:3285-3297`） | 同（驱动 `ufs-mediatek.c:465` 按名取） |
| vcc | `<&mt_pmic_vemc_ldo_reg>`，`vcc-voltage=<3000000>`（`:2946,2956`）；vemc 范围 2.9-3.3V（`mt6359.dtsi:426-431`） | `vcc-supply=<&mt_pmic_vemc_ldo_reg>`（`:3299`） | 同（5.15 由 `ufshcd-pltfrm.c:180` 按 "vcc" 取） |
| vccq/vccq2 | 硬件不接；注释明说 VCCQ2 由外部 LDO、VCCQ 当前 UFS 器件不支持（`:2945-2954`） | 无 vccq 属性 | 无需 |
| resets | 无（私有驱动自己做复位） | 3 路：`hci_rst`/`unipro_rst`/`crypto_rst`（`:3301-3303`） | **必须补**，5.15 驱动 `reset_control_get` 3 路（`ufs-mediatek.c:194-199`） |
| refclk | 无属性 | `mediatek,refclk_ctrl=<1>`（`:3306-3307`） | 抄 4.19（5.15 驱动读同一 binding） |
| PHY | `ufs_mphy@11fa0000`，`mediatek,ufs_mphy`，驱动裸 iomap（`:2993-2996`） | `phys=<&ufsphy>` + `phy@11fa0000`，`mediatek,mt8183-ufsphy`（`:3284,3314-3320`） | 抄 4.19；PHY 驱动 `phy-mtk-ufs.c:205` |
| lanes / 低功耗 | `lanes-per-direction=<1>`；hibern8=10；spm=3；rpm=1/2000/3（`:2971-2988`） | lanes 未写；有 refclk_ctrl | 同 4.14 即可 |
| status | **无**（默认启用） | 无（默认启用） | 保持启用 |

#### 3. MSDC 用途表

| 控制器 | 基址/IRQ | DTS 状态 | 实际接什么 | 本机运行结果 |
|---|---|---|---|---|
| MSDC0 | `0x11230000`/101（`mt6785.dts:2901-2905`） | `status=okay`、`bootable`、8-bit HS400（`cust_msdc:15-36`） | 设计为 eMMC（平台共用 DTS） | **probe 被 `-ENODEV` 拒绝**（`msdc_cust.c:1434-1435`），无 mmcblk、无 host 注册 |
| MSDC1 | `0x11240000`/102（`:2907-2911`） | `status=okay`、`MSDC_SD`、`cd-gpios` GPIO8（`cust_msdc:45-74`） | microSD 卡槽 | 注册为 **mmc0**（经 `externdevice` 重命名），无卡时 `mmc0:0001` 不存在 |
| MSDC2/3 | 仅 GCE 基址 `0x17020000`/`0x18000000`（`mt6785.dts:1684,1686`） | 无节点 | 无 | 不参与 |

**mmc0 结论**：`mmc0` = MSDC1/SD 槽的 host（`/sys/class/mmc_host/mmc0 -> devices/platform/externdevice/mmc_host/mmc0`），不是 eMMC，也不是系统盘。所谓“mmc0 是系统启动存储”不成立。

#### 4. 4.14 / 4.19 / 5.15 实现差异（决定 P2.21 策略）

- **4.14**：私有 `ufs-mtk.c` + `mediatek/mt6785/ufs-mtk-platform.c`，核心仍复用 `ufshcd-core`（`Makefile:23-24`）。无 reset/phy 框架；PHY 寄存器裸写；`get_boot_type()` 决定是否 probe（`ufs-mtk.c:2707`）；成功后 `device_rename(...,"bootdevice")`（`:877`）。⇒ 是 **MTK 私有框架**，不是主线 `ufs-mediatek`。
- **4.19**：改用上游 `ufs-mediatek.c`（`mt8183-ufshci`）+ `phy-mtk-ufs.c`，dts 增加 `phys`、3 路 `resets`、`refclk_ctrl=1`；同时把私有 msdc0/1 节点注释掉、换 upstream 风格 `mmc0/mmc1`（disabled）。⇒ **4.19 的 dts 就是 MT6785 上 UFS 的可用模板**。
- **5.15**：同一族上游驱动（`drivers/ufs/host/ufs-mediatek.c`，只 match mt8183），核心在 `drivers/ufs/core/`。无 `get_boot_type` 门控、无 bootdevice 重命名 ⇒ 需要在 DTS/驱动侧补“bootdevice”路径兼容（见 §7）。

#### 5. 5.15 可复用 / 缺失清单

**可直接复用**
- `drivers/ufs/core/*`（ufshcd 核心、crypto、bsg、debugfs；GKI 已 `CONFIG_SCSI_UFSHCD=y`，`gki_defconfig:544-549`）
- `drivers/ufs/host/ufs-mediatek.c`/`.h`/`-trace.h`（`:45` mt8183 匹配，`:1566` 走 `ufshcd_pltfrm_init`）
- `drivers/phy/mediatek/phy-mtk-ufs.c`（`:205` 支持 `mediatek,mt8183-ufsphy`）+ `Kconfig:19`/`Makefile:7`
- 4.19 `mt6785.dts:3280-3321` 作为 DTS 蓝本；4.14 `cust_mt6785_msdc.dtsi` 的 SD(msdc1) 参数可继续用
- 5.15 已就绪的 `mtk-sd`（`:604` mt6785_compat、`:629` 匹配 `mediatek,mt6785-mmc`）

**缺失 / 必须新增**
- DTS：5.15 `mt6785.dtsi` **完全没有** ufshci/ufsphy 节点（grep 仅命中 mmc 注释 `:552`）；需按 4.19 模板新增
- 配置：`begonia_gki_defconfig` 缺 `CONFIG_SCSI_UFS_MEDIATEK`（`drivers/ufs/host/Kconfig:71-75`，会自动 select `PHY_MTK_UFS`）
- 启动路径兼容：5.15 无 `device_rename→bootdevice`，而 ROM `fstab.mt6785:12-13` 写死 `platform/bootdevice/by-name/userdata`；需选“DT 节点名 `bootdevice@11270000`”或驱动内改名或改 fstab（ROM 只读，建议前两者）
- 4.14 私有 `ufs-mtk-platform.c` 的 Mphy 校准序列（`mt6785/ufs-mtk-platform.c:630-693`）在 5.15 无对应；依赖 `phy-mtk-ufs` 是否覆盖，未上机验证（`EVIDENCE_MISSING`）

#### 6. 待修正的既有结论（只列错在哪/应改成什么）

| 位置 | 现结论 | 应改为 |
|---|---|---|
| `docs/P0_SOURCE_AUDIT.md:167,189,265,301` | “UFS 控制器存在但板上不用”“begonia 内部存储=eMMC/HS400 bootable” | **错**：begonia 系统盘=UFS；msdc0 的 `okay/bootable` 只是平台共用 DTS，运行期被 `boot_type` 门控（`msdc_cust.c:1434`）。证据见 §1-#16~#20 |
| `docs/P0_SOURCE_AUDIT.md:593,876` | 只把 UFS probe 的 `boot_type` 检查当备注、列为“待实机确认” | 该检查正是判定依据；实机已确认 UFS 启动（`console_ramoops.txt:31`、`proc_partitions.txt:36-38`） |
| `docs/_parts/matrix_review.md:151,158` | “UFS 可以彻底不做”“5.15 直接删 ufshci/ufs_mphy 节点” | **错且危险**：删 UFS 将无根文件系统；UFS 是 P0 关键路径 |
| `docs/_parts/refsrc.md:124,146,222,258` | 同 P0 审计的 eMMC 结论 | 同第 1 行修正 |
| `docs/_parts/p2_mmc2.md`（全篇前提，如 `:11`） | 把 mmc0 当系统存储、HS400/vmmc 当启动关键路径 | mmc0=SD host；eMMC/HS400 工作降级为**非启动关键路径**（可延后或删除）。真机 mmc0 连卡都没有 |
| `docs/_parts/p2_bringup_boot_stage.md:137,283,322` | 判据含“`/sys/class/mmc_host/mmc0` 等 `mmc0:0001`” | 应改为：`ufshcd`/`scsi host` 出现、`/proc/partitions` 有 `sda/sdb/sdc`、`dd if=/dev/block/sdc34 bs=8 count=1` 得 `ANDROID!`；`mmc0:0001` 只在插 SD 卡时才有 |
| `docs/MT6785_DRIVER_PORTING_MATRIX.md:218` | “UFS 是否在板上：待实机 dmesg” | 改为 **CONFIRMED：是**（证据 §1-#16~#20） |
| 5.15 DTS/配置（`mt6785.dtsi:567-586`、`mt6785-begonia.dts:70-71`、`begonia_gki_defconfig:55`） | 只准备了 eMMC mmc0 | 保留 mmc0 但保持 disabled；新增 ufshci/ufsphy 节点 + `CONFIG_SCSI_UFS_MEDIATEK=y`；把 UFS 加入 bring-up 依赖图 |

#### 7. 未解决问题 / EVIDENCE_MISSING

1. **5.15 上游 `ufs-mediatek` 能否在 MT6785 上一次点亮**：4.19 lineage 同 SoC 有可用实现（同一 compatible），`LIKELY`；但 4.14 私有 Mphy 校准（`ufs-mtk-platform.c:630-693`）是否被 `phy-mtk-ufs` 完全覆盖，**未上机前无法确认**。
2. `bootdevice` 路径在 5.15 的兼容方案未定（DT 节点名 vs 驱动 `device_rename` vs 改 fstab），影响 first-stage 挂 `/data`。
3. `/dev/block/mmcblk0boot0|1 -> sda|sdb` 这两个兼容符号链由谁创建（ROM init/ueventd 规则？）**EVIDENCE_MISSING**；但底层块设备确为 SCSI（`devnodes.txt:1-3`、`proc_partitions.txt:36-37`）。
4. UFS LUN 布局（sda/sdb=4MB boot LUN、sdc=用户 LUN）来自 LK/厂商配置，内核树内无出处，**EVIDENCE_MISSING**。
5. 链路速率：日志 `gear=[3,3] lane=[1,1] rate=2` 与 DT `lanes-per-direction=<1>` 一致；是否硬件只布 1 lane 无原理图佐证，**EVIDENCE_MISSING**。

---

## P2.21-A 5.15 树 UFS 存量清点

### P2.21 UFS 存量清点（Linux 5.15 ACK / MT6785 begonia）

- 目标树：`sources/gki/common`，Linux 5.15.216（`Makefile:3-5`），分支 `port/begonia-5.15-bringup`，tag `android14-5.15-2026-10_r1`。
- 约定：未特别注明的路径均相对目标树；参考树写 `sources/ref/<tree>/...`。只读清点，未改源码/defconfig，未构建。
- 判定口径：`NOT_FOUND` 表示该路径/符号/配置在目标树中确实不存在；`未设置` 表示 Kconfig 存在但 defconfig 未写（取默认 n）。

#### 0. 关键总表
| 文件/符号 | 状态 | 位置 |
|---|---|---|
| 5.15 UFS 核心+MTK host+PHY | 存量齐全；MT6785 缺 compatible/DTS/defconfig（旧 `drivers/scsi/ufs/` 已迁走） | `drivers/ufs/core/ufshcd.c:1`；`drivers/ufs/host/ufs-mediatek.c:1`；`drivers/phy/mediatek/phy-mtk-ufs.c:1`；`arch/arm64/configs/begonia_gki_defconfig:1-55` |
#### 1. UFS 核心框架

5.15 没有 `drivers/scsi/ufs/`；核心在 `drivers/ufs/core/`，平台层在 `drivers/ufs/host/`，公共头在 `include/ufs/`（接线：`drivers/ufs/Makefile:6`，`drivers/ufs/core/Makefile:3-10`，`drivers/ufs/host/Makefile:1-25`）。

| 文件 | 状态/作用 | 位置 |
|---|---|---|
| `drivers/ufs/core/ufshcd.c` | 核心 10667 行 | `drivers/ufs/core/ufshcd.c:1` |
| `drivers/ufs/core/ufshcd-priv.h` | 核心私有头 400 行 | `drivers/ufs/core/ufshcd-priv.h:1` |
| `drivers/ufs/core/ufs_bsg.c` | BSG 271 行 | `drivers/ufs/core/ufs_bsg.c:1` |
| `drivers/ufs/core/ufshpb.c` | HPB 2662 行 | `drivers/ufs/core/ufshpb.c:1` |
| `drivers/ufs/core/ufshcd-crypto.c` | 内联加密 261 行 | `drivers/ufs/core/ufshcd-crypto.c:1` |
| `include/ufs/ufs_quirks.h` | dev quirk 定义 | `include/ufs/ufs_quirks.h:1` |
| `include/ufs/ufshci.h` | HCI 寄存器 | `include/ufs/ufshci.h:1` |
| `include/ufs/unipro.h` | UniPro 属性 | `include/ufs/unipro.h:1` |
| `include/uapi/scsi/scsi_bsg_ufs.h` | 唯一 UFS uapi 头 | `include/uapi/scsi/scsi_bsg_ufs.h:1` |

Kconfig（全部无显式 `default`，故默认 n；除被 select）：`SCSI_UFSHCD` 见 `drivers/ufs/Kconfig:6`；`SCSI_UFSHCD_PLATFORM` 见 `drivers/ufs/host/Kconfig:30`；`SCSI_UFS_DWC_TC_PLATFORM` 见 `drivers/ufs/host/Kconfig:49`；`SCSI_UFS_BSG` 见 `drivers/ufs/core/Kconfig:11`；`SCSI_UFS_CRYPTO` 见 `drivers/ufs/core/Kconfig:29`；`SCSI_UFS_HWMON` 见 `drivers/ufs/core/Kconfig:53`；`SCSI_UFS_FAULT_INJECTION` 见 `drivers/ufs/core/Kconfig:46`。

#### 2. MediaTek 专属支持

| 文件/符号 | 状态 | 位置 |
|---|---|---|
| `drivers/ufs/host/ufs-mediatek.c` | 存在，1664 行 | `drivers/ufs/host/ufs-mediatek.c:1` |
| `drivers/ufs/host/ufs-mediatek.h` | 存在，226 行 | `drivers/ufs/host/ufs-mediatek.h:1` |
| `drivers/ufs/host/ufs-mediatek-trace.h` | 存在，59 行 | `drivers/ufs/host/ufs-mediatek-trace.h:1` |
| `ufs-mediatek-sip.h` | **NOT_FOUND** | 该文件在 5.15 不存在 |
| `CONFIG_SCSI_UFS_MEDIATEK` | 定义；depends `SCSI_UFSHCD_PLATFORM && ARCH_MEDIATEK`；select `PHY_MTK_UFS`、`RESET_TI_SYSCON` | `drivers/ufs/host/Kconfig:71-75` |
| `CONFIG_SCSI_UFS_MTK` | **NOT_FOUND** | 全树 grep 0 命中 |
| 驱动 compatible | 仅 `"mediatek,mt8183-ufshci"` | `drivers/ufs/host/ufs-mediatek.c:44-47` |

`of_device_id` 表只有 MT8183，无 MT6785/MT8192；最接近 MT6785 的 SoC 是 **MT8183**。4.19 参考树已把 MT6785 的 UFS 节点写成 `"mediatek,mt8183-ufshci"`（`sources/ref/xiaomi-mt6785-dev_lineage-24.0/arch/arm64/boot/dts/mediatek/mt6785.dts:3281`），说明用 MT8183 compatible 绑定 MT6785 有先例，但 5.15 驱动并未声明 mt6785。

- vops：`ufs_hba_mtk_vops` `drivers/ufs/host/ufs-mediatek.c:1507-1524`，含 `init/get_ufs_hci_version/setup_clocks/hce_enable_notify/link_startup_notify/pwr_change_notify/apply_dev_quirks/fixup_dev_quirks/suspend/resume/dbg_register_dump/device_reset/event_notify/config_scaling_param/clk_scale_notify`。
- `ufs_mtk_init_*` 清单（8 个）：`init_reset_control`(:178)、`init_reset`(:190)、`init_host_clk`(:530)、`init_boost_crypt`(:544)、`init_va09_pwr_ctrl`(:591)、`init_host_caps`(:602)、`init_clocks`(:744)、`init`(:856)；`init` 主体在 `drivers/ufs/host/ufs-mediatek.c:856-933`。
- SIP：`MTK_SIP_UFS_CONTROL = MTK_SIP_SMC_CMD(0x276)` 及 7 个 bit 在 `drivers/ufs/host/ufs-mediatek.h:83-90`（`include/ufs/ufs_quirks.h` 中无这些宏）；`_ufs_mtk_smc` 用 `arm_smccc_smc` 发 SMC（同文件 `:193-200`）。
- **编译依赖判断**：5.15 驱动只 include 主线头 `<linux/soc/mediatek/mtk_sip_svc.h>`（`drivers/ufs/host/ufs-mediatek.c:22`），该头只做 `ARM_SMCCC_*` 宏拼装（`include/linux/soc/mediatek/mtk_sip_svc.h:15-23`），**不依赖 Android vendor 头/符号**，可在纯 ACK 树编译。运行时需要 EL3/TF-A 实现 SMC 0x276，否则 probe/初始化会失败；这是运行合同，不是编译依赖。

#### 3. PHY

| 项目 | 内容 | 位置 |
|---|---|---|
| PHY 驱动 | `phy-mtk-ufs.c` 存在，`phy_ops` 只有 power_on/off | `drivers/phy/mediatek/phy-mtk-ufs.c:137-170` |
| Kconfig | `PHY_MTK_UFS`，depends `ARCH_MEDIATEK || COMPILE_TEST`、`OF`，select `GENERIC_PHY` | `drivers/phy/mediatek/Kconfig:19-28` |
| compatible | 仅 `"mediatek,mt8183-ufsphy"` | `drivers/phy/mediatek/phy-mtk-ufs.c:204-206` |
| 时钟 | `clk_bulk_data clks[2]`；名字必须是 `"unipro"`、`"mp"`；`devm_clk_bulk_get` 强制两项都存在 | `drivers/phy/mediatek/phy-mtk-ufs.c:78-82` |
| 寄存器 | `MP_GLB_DIG_8C 0x008C`、`MP_LN_DIG_RX_9C 0xA09C`、`MP_LN_DIG_RX_AC 0xA0AC`、`MP_LN_RX_44 0xB044` | `drivers/phy/mediatek/phy-mtk-ufs.c:15-28` |
| 资源 | 单 `reg` 窗口，`devm_platform_ioremap_resource(pdev,0)` | `drivers/phy/mediatek/phy-mtk-ufs.c:184` |

与 4.19 的关键差异：4.19 用两个可选 `struct clk *`，缺时钟可用；5.15 改成 `clk_bulk_get` 强制两项（`drivers/phy/mediatek/phy-mtk-ufs.c:78-82`）。4.19 MT6785 DTS 的 phy 节点没有 clocks（`sources/ref/xiaomi-mt6785-dev_lineage-24.0/arch/arm64/boot/dts/mediatek/mt6785.dts:3314-3316`），直接搬到 5.15 会 probe 失败。

#### 4. SCSI 依赖链

| 项目 | 状态 | 位置 |
|---|---|---|
| `CONFIG_SCSI` | `=y`（built-in） | `arch/arm64/configs/gki_defconfig:329` |
| `CONFIG_BLK_DEV_SD` | `=y`（`sd_mod` built-in） | `arch/arm64/configs/gki_defconfig:331` |
| `CONFIG_SCSI_MQ_DEFAULT` | **NOT_FOUND**；5.15 无条件 blk-mq | 全树 Kconfig/defconfig 0 命中 |
| `scsi_mod` / `sd_mod` | 非模块（对应 `SCSI=y` / `BLK_DEV_SD=y`） | 同上 |
| `SCSI_UFSHCD` | `=y` | `arch/arm64/configs/gki_defconfig:544` |
| `SCSI_UFSHCD_PLATFORM` | `=y` | `arch/arm64/configs/gki_defconfig:549` |
| `SCSI_UFS_DWC_TC_PLATFORM` | `=y`（与本移植无关的 test-chip 平台） | `arch/arm64/configs/gki_defconfig:550` |
| KMI 导出 | `ufshcd.c` 中 `EXPORT_SYMBOL*` 共 **44** 个 | `grep -c EXPORT_SYMBOL drivers/ufs/core/ufshcd.c` |
| ABI 清单 | `android/abi_gki_aarch64` 中 `ufshcd` 命中 **0** | `grep -c ufshcd android/abi_gki_aarch64` |

44 个导出中多数是 `EXPORT_SYMBOL_GPL`；例如 `ufshcd_alloc_host`、`ufshcd_system_suspend` 等。KMI 清单没有 UFS 符号，但 `SCSI_UFSHCD=y` 使这些导出本来就在 vmlinux 中，打开 MTK host 不会新增导出。

#### 5. 当前实际配置

| 符号/类别 | gki_defconfig | begonia_gki_defconfig |
|---|---|---|
| `SCSI` | `=y`（:329） | 未设置（继承 gki） |
| `BLK_DEV_SD` | `=y`（:331） | 未设置（继承 gki） |
| `SCSI_UFSHCD` | `=y`（:544） | 未设置（继承 gki） |
| `SCSI_UFS_BSG` | `=y`（:545） | 未设置 |
| `SCSI_UFS_CRYPTO` | `=y`（:546） | 未设置 |
| `SCSI_UFS_HPB` | `=y`（:547） | 未设置 |
| `SCSI_UFSHCD_PLATFORM` | `=y`（:549） | 未设置 |
| `SCSI_UFS_MEDIATEK` | 未设置 | **未设置**（全文无 UFS） |
| `PHY_MTK_UFS` | 未设置 | **未设置** |
| `MMC` | `=y`（:538） | 未设置 |
| `MMC_MTK` | 未设置 | `=y`（:55） |
| `ARCH_MEDIATEK` | 未设置 | `=y`（:14） |
| 其他 MTK | 无任何 `MTK` 条目 | `PINCTRL_MT6785=y`(:20)、`MEDIATEK_WATCHDOG=y`(:41)、`MTK_PMIC_WRAP=y`(:47)、`MFD_MT6397=y`(:48)、`REGULATOR_MT6359=y`(:49) |
| `SCSI_UFS_HWMON` / `SCSI_UFS_FAULT_INJECTION` | 未设置 | 未设置 |

begonia fragment 共 55 行（`arch/arm64/configs/begonia_gki_defconfig:1-55`），全文无 `UFS`、`SCSI_UFS_MEDIATEK`、`PHY_MTK_UFS`。`CONFIG_MTK_SIP` 在目标树 **NOT_FOUND**（无此 Kconfig 符号）。

#### 6. DTS binding 合同

| 合同 | 必须/可选 | 位置 |
|---|---|---|
| host compatible | 必须；文档列 `mediatek,mt8183-ufshci`、`mediatek,mt8192-ufshci`；驱动只实现 mt8183 | `Documentation/devicetree/bindings/ufs/ufs-mediatek.txt:9-14`；驱动 `drivers/ufs/host/ufs-mediatek.c:44-47` |
| host `reg` / `interrupts` | 必须（controller 寄存器 + IRQ） | 同 txt `:15`；示例 `:34-45` |
| `phys` | 必须，phandle 指向 M-PHY | 同 txt `:16` |
| `clocks` / `clock-names` | 必须；`clock-names` 至少含 `"ufs"`（core clock） | 同 txt `:17-22` |
| `freq-table-hz` | 必须；长度必须为 `2 × clock-names 数` | 同 txt `:21-25`；`drivers/ufs/host/ufshcd-pltfrm.c:38-105` |
| `vcc-supply` | 必须（文档 required）；驱动还读 `vdd-hba/vcc/vccq/vccq2` | 同 txt `:26`；`drivers/ufs/host/ufshcd-pltfrm.c:142-154` |
| phy compatible | 必须；`mediatek,mt8183-ufsphy`（可带 mt8195 fallback） | `Documentation/devicetree/bindings/phy/mediatek,ufs-phy.yaml:24-30` |
| phy `reg` / `#phy-cells` | 必须；单 reg，`#phy-cells = <0>` | 同 yaml `:32-47` |
| phy `clocks` / `clock-names` | 必须；2 项，名字 `"unipro"`、`"mp"` | 同 yaml `:35-43`；驱动 `drivers/phy/mediatek/phy-mtk-ufs.c:78-82` |

驱动额外消费（不写也能 probe，但会关闭对应特性）：`resets` 三项 `hci_rst/unipro_rst/crypto_rst`（`drivers/ufs/host/ufs-mediatek.c:190-200`）；`mediatek,ufs-boost-crypt`、`mediatek,ufs-support-va09`、`mediatek,ufs-broken-vcc`、`mediatek,ufs-pmc-via-fastauto`（同文件 `:607-619`）；`mediatek,ufs-vcc-by-num`/`-by-ver`（`:792-798`）；可选 `ti,syscon-reset`（`:1557`）；`lanes-per-direction`（`drivers/ufs/host/ufshcd-pltfrm.c:170`）。

目标树 DTS **没有 UFS 节点**：`arch/arm64/boot/dts/mediatek/mt6785.dtsi` 与 `mt6785.dts` 中 grep `ufs/unipro/mphy` 均 0 命中；仅 `mt6785-begonia.dts` 存在（2830 B）。4.19 参考节点（供 P2.21 抄地址/时钟）：host `ufshci@11270000`（compatible mt8183、reg 0x11270000+0x2300、IRQ 104、phys、4 路 clock、resets、`mediatek,refclk_ctrl=<1>`）在 `sources/ref/xiaomi-mt6785-dev_lineage-24.0/arch/arm64/boot/dts/mediatek/mt6785.dts:3280-3311`；phy `phy@11fa0000`（reg 0xc000、`#phy-cells=0`）在 `:3314-3316`。

#### 7. 与旧树差异

| 版本 | 文件/符号 | 规模/状态 | 位置 |
|---|---|---|---|
| 4.14 | `ufs-mtk.c` / `ufs-mtk.h` | 2772 / 262 行；vendor fork | `sources/ref/begonia-dev_14.0/drivers/scsi/ufs/ufs-mtk.c:1` |
| 4.14 | `mediatek/mt6785/ufs-mtk-platform.c` / `.h` | 760 / 108 行；MT6785 平台 glue | 同树 `drivers/scsi/ufs/mediatek/mt6785/ufs-mtk-platform.c:1` |
| 4.14 | `CONFIG_MTK_UFS_SUPPORT` | 定义，default n，depends `SCSI_UFSHCD_PLATFORM` | `sources/ref/begonia-dev_14.0/drivers/scsi/ufs/Kconfig:105-117` |
| 4.19 | `ufs-mediatek.c` / `.h` | 2084 / 212 行；已主线化 | `sources/ref/xiaomi-mt6785-dev_lineage-24.0/drivers/scsi/ufs/ufs-mediatek.c:1` |
| 5.15 | `ufs-mediatek.c` / `.h` / `-trace.h` | 1664 / 226 / 59 行 | `drivers/ufs/host/ufs-mediatek.c:1` |

- vops：4.14 在 `ufs-mtk.c:2645-2675`，含 `exit/auto_hibern8/res_ctrl/deepidle_lock/scsi_dev_cfg/program_key/abort_handler` 等 vendor 操作；4.19 在 `ufs-mediatek.c:1927-1949`，去掉 vendor 操作但仍有 `setup_xfer_req/compl_xfer_req/setup_task_mgmt/compl_task_mgmt/auto_hibern8/has_vcc_always_on/has_ufshci_perf_heuristic`；5.15 只剩 `drivers/ufs/host/ufs-mediatek.c:1507-1524` 的通用字段，老回调需重写。
- init/quirks：4.14 init `:833`、init_mphy `:1045`；4.19 reset_control `:641`、reset `:656`、init `:1281`；5.15 init `:856`（8 个见 §2）。4.14 quirk 在 `ufs-mtk.c:449,454,458,462,466`；4.19 host cfg 在 `ufs-mediatek.c:77-83`、`.h:102,108,113`；5.15 dev fixups 在 `ufs-mediatek.c:33-42`，另有 WB quirk `:903`。
- 寄存器：4.14 定义在 `drivers/scsi/ufs/ufshci.h:84,87-97`（含 `XOUFS_ST 0x144`、`MTK_START 0x2100`、`OCS_ERR 0x2244`、`COMMAND_MON 0x2288`、`DATAOUT_MON 0x2290`、`RTT_MON 0x22A0` 等）；4.19 仅 6 个在 `ufs-mediatek.h:19-24`；5.15 在 `drivers/ufs/host/ufs-mediatek.h:16-27`（含 `XOUFS_CTRL 0x140`、`REFCLK 0x144`、`MTK_IP_VER 0x2240`、`DEBUG_SEL_B0..B3`），**偏移宏不能整段照抄**。
- SIP：4.14 用 `mt_secure_call` + 私有 `mtk_secure_api.h`（`sources/ref/begonia-dev_14.0/drivers/scsi/ufs/mediatek/mt6785/ufs-mtk-platform.c:22-24,318,328,348,627,731`；`ufs-mtk.c:507,1053,1063,1277,1382,2204,2211`）；4.19/5.15 改为 `arm_smccc_smc`（5.15 `ufs-mediatek.h:193-200`），FID 0x276 保留。4.14 的 `MTK_SIP_KERNEL_UFS_CTL`/`HW_FDE_UFS_CTL`/`CRYPTO_HIE_CFG_REQUEST` 是 Android 私有调用，**纯 ACK 不可编译**，必须重写。
- DTS：4.14 用通用 `"mediatek,ufshci"` + `"mediatek,ufs_mphy"`（`sources/ref/begonia-dev_14.0/arch/arm64/boot/dts/mediatek/mt6785.dts:2923-2924,2993-2994`）；4.19 改用 `"mediatek,mt8183-ufshci"`/`"mediatek,mt8183-ufsphy"` 并增加 `resets`、`refclk_ctrl`；5.15 沿用 4.19 的 compatible 方案，但 phy 强制 clocks、host 的 `clock-names` 合同更严。

| 可直接复用 | 需适配 | 必须重写/新增 |
|---|---|---|
| 5.15 `drivers/ufs/core`、`ufshcd-pltfrm.c`、`include/ufs/*`；gki 的 `SCSI_UFSHCD/PLATFORM/BSG/CRYPTO=y`；4.19 的 MT6785 地址/IRQ/四路时钟/resets/refclk_ctrl 值；5.15 `ufs-mediatek.c` 主体与 PHY 驱动骨架；SIP FID 0x276 与 bit 语义 | 在 host/phy `of_device_id` 增加 mt6785（或确认沿用 mt8183）；DTS 补 phy 的 `"unipro"/"mp"` 时钟、host 的 `"ufs"` 时钟合同、resets、`phys`、`vcc-supply`；按 5.15 的 vops/clock 框架裁剪 4.19 回调；核对 MT6785 的 refclk/va09/vcc 配置 | 4.14 `ufs-mtk.c` + `mt6785/ufs-mtk-platform.c`（`mt_secure_call`、`mtk_idle`、`mtk_spm_resource_req`、`mtk_secure_api`、FDE 私有调用）；MT6785 专属 SIP 服务端合同（TF-A/EL3）；目标树新增 UFS DTS 节点与 defconfig 开关 |

#### 8. 构建可行性 / 最小编译改动

- **无 KMI 冲突**：`SCSI_UFSHCD=y` 已把 44 个 `ufshcd` 导出编进 vmlinux（`drivers/ufs/core/ufshcd.c` 统计），MTK host/PHY 自身 **0 个** `EXPORT_SYMBOL`（两文件 grep 0）；`android/abi_gki_aarch64` 没有 UFS 符号，`build.config.begonia:5` 明确“device kernel is not KMI-compliant by design”。
- **无需 `TRIM_UNUSED_KSYMS` 处理**：gki 未设置该符号，`init/Kconfig:2351-2352` 默认 n；44 个导出不会被裁。
- **无 `MTK_SIP`/`arm-smmu` 编译依赖**：`CONFIG_MTK_SIP` NOT_FOUND；`mtk_sip_svc.h` 只用 ARM SMCCC（`include/linux/soc/mediatek/mtk_sip_svc.h:15-23`）；host 驱动不引用 arm-smmu，binding 也不要求 `iommus`。
- **依赖已满足**：`ARCH_MEDIATEK=y`（fragment :14）、`SCSI_UFSHCD_PLATFORM=y`（gki :549）、`SCSI_UFSHCD=y`（gki :544）、`OF=y`（arm64 默认）。`SCSI_UFS_MEDIATEK=y` 会选择 `PHY_MTK_UFS` 与 `RESET_TI_SYSCON`（`drivers/ufs/host/Kconfig:74-75`），后者只是多编一个 reset 驱动，无 DT 节点时空转。
- **模块 vs 内建**：内建最省事（无 module_outs 变更）；若做模块，需把 `drivers/ufs/host/ufs-mediatek.ko`、`drivers/phy/mediatek/phy-mtk-ufs.ko` 加进 `BUILD.bazel:836-839` 的 `_BEGONIA_MODULE_OUTS`，并确认 GKI 内建 `ufshcd` 的导出可链接。当前 begonia 非 KMI 约束下不阻断。
- **运行时风险**：SMC 0x276 的 7 个功能（VA09/device reset/crypto/refclk/host pwr/get vcc num/device pwr）必须由 TF-A/EL3 实现；否则 `ufs_mtk_init` 的 PHY/时钟/复位序列会失败。4.14 的 vendor SIP 编号不能直接假定 5.15 的 TF-A 已实现，需在 P2.21 先做 SMC 探测。

**打开 UFS 的最小编译改动（仅清单，未执行）**：

1. `arch/arm64/configs/begonia_gki_defconfig` 追加 `CONFIG_SCSI_UFS_MEDIATEK=y`；`CONFIG_PHY_MTK_UFS=y` 可显式写（已被 select，非必须）。
2. DTS 增加 host 节点：`compatible="mediatek,mt8183-ufshci"`、`reg=<0x0 0x11270000 0x0 0x2300>`、`interrupts=<GIC_SPI 104 IRQ_TYPE_LEVEL_LOW>`、`phys=<&ufsphy>`、`clocks`/`clock-names`（至少 `"ufs"`，建议保留 4.19 的 4 路并补 `ufs_sel*` 以启用 clock scaling）、`freq-table-hz`（长度 2×clock-names）、`vcc-supply`、`resets`/`reset-names`（hci/unipro/crypto）、`mediatek,refclk_ctrl=<1>`。
3. DTS 增加 phy 节点：`compatible="mediatek,mt8183-ufsphy"`、`reg=<0x0 0x11fa0000 0x0 0xc000>`、`#phy-cells=<0>`、`clocks=<&...>`、`clock-names="unipro","mp"`。
4. 不改 `drivers/ufs/core`；host/phy 是否加 `mt6785` compatible 由 P2.21 实测决定（4.19 已证明 mt8183 compatible 可绑定 MT6785）；不新增 KMI 清单、不启用 `TRIM_UNUSED_KSYMS`、不改 `android/abi_gki_aarch64`。

---

## P2.21-B MT6785 UFS 实际移植（DTS/config/驱动对接）

### P2.21 — MT6785 / begonia UFS 2.1 移植（host + PHY + reset + defconfig + bootdevice）

状态：代码已落盘（2026-12-12 22:16–22:17，早于 r6 构建启动；按 lead 指示未回滚），dtc/checkpatch 静态通过，**未上机验证**。硬件数值均带 `文件:行号`；无依据项见 §7，未编造属性。

#### 1. 改动清单（4 个文件）

| 文件 | 行 | 改动 |
|---|---|---|
| `arch/arm64/boot/dts/mediatek/mt6785.dtsi` | 34 | `+ #include <dt-bindings/reset/ti-syscon.h>`（ASSERT_SET/DEASSERT_SET/STATUS_NONE） |
| 同上 | 299-332 | `infracfg_ao` 兼容串追加 `"simple-mfd"`；新增 `infracfg_rst: reset-controller`（`ti,syscon-reset`，3 条 UFS reset 位） |
| 同上 | 636-670 | 新增 `ufshci@11270000`（636）与 `ufs-phy@11fa0000`（662），dtsi 内 `status="disabled"` |
| `arch/arm64/boot/dts/mediatek/mt6785-begonia.dts` | 75-88 | `&ufsphy { status="okay"; };`、`&ufshci { vcc-supply=<&mt_pmic_vemc_ldo_reg>; status="okay"; };` |
| `arch/arm64/configs/begonia_gki_defconfig` | 57-62 | UFS 分组注释 + `CONFIG_SCSI_UFS_MEDIATEK=y` |
| `drivers/ufs/host/ufs-mediatek.c` | 1564-1578 | `skip_reset:` 后 `device_rename(dev,"bootdevice")` + `pdev->name` 同步 |

`git diff --stat`（DTS/defconfig 在本树是 `??` untracked，P2.15 新建，diff 不显示；唯一 tracked 改动）：
```
 drivers/ufs/host/ufs-mediatek.c | 13 +++++++++++++
```
driver 片段：`1572: err = device_rename(dev, "bootdevice");` / `1576: to_platform_device(dev)->name = dev->kobj.name;`（1573-1575 为 -ENODEV 时 dev_warn）。

#### 2. DTS 最终节点（注释行省略，正文见文件）

##### 2.1 infracfg_ao + reset（mt6785.dtsi:299-332；模板 4.19 `mt6785.dts:597-623`）
```dts
infracfg_ao: syscon@10001000 {
	compatible = "mediatek,mt6785-infracfg_ao", "syscon", "simple-mfd";
	reg = <0 0x10001000 0 0x1000>;		/* mt6785.dts:451-455 */
	#clock-cells = <1>;
	infracfg_rst: reset-controller {
		compatible = "ti,syscon-reset";
		#reset-cells = <1>;
		ti,reset-bits = <
			0x130 15 0x134 15 0 0 (ASSERT_SET | DEASSERT_SET | STATUS_NONE) /* 0 hci_rst */
			0x140  7 0x144  7 0 0 (ASSERT_SET | DEASSERT_SET | STATUS_NONE) /* 1 unipro_rst */
			0x150 21 0x154 21 0 0 (ASSERT_SET | DEASSERT_SET | STATUS_NONE) /* 2 crypto_rst */
		>;
	};
};
```

##### 2.2 host（mt6785.dtsi:636-654）
```dts
ufshci: ufshci@11270000 {
	compatible = "mediatek,mt8183-ufshci";
	reg = <0 0x11270000 0 0x2300>;
	interrupts = <GIC_SPI 104 IRQ_TYPE_LEVEL_LOW>;
	phys = <&ufsphy>;
	clocks = <&infracfg_ao INFRACFG_AO_UFS_CG>,
		 <&infracfg_ao INFRACFG_AO_UNIPRO_SCK_CG>,
		 <&infracfg_ao INFRACFG_AO_UFS_MP_SAP_BCLK_CG>,
		 <&infracfg_ao INFRACFG_AO_AES_UFSFDE_CG>;
	clock-names = "ufs", "unipro", "mp", "aes";
	freq-table-hz = <0 0>, <0 0>, <0 0>, <0 0>;
	resets = <&infracfg_rst 0>, <&infracfg_rst 1>, <&infracfg_rst 2>;
	reset-names = "hci_rst", "unipro_rst", "crypto_rst";
	status = "disabled";
};
```

##### 2.3 PHY（mt6785.dtsi:662-670；窗口 4.19 `mt6785.dts:3314-3318`）
```dts
ufsphy: ufs-phy@11fa0000 {
	compatible = "mediatek,mt8183-ufsphy";
	reg = <0 0x11fa0000 0 0xc000>;
	clocks = <&infracfg_ao INFRACFG_AO_UNIPRO_SCK_CG>,
		 <&infracfg_ao INFRACFG_AO_UFS_MP_SAP_BCLK_CG>;
	clock-names = "unipro", "mp";
	#phy-cells = <0>;
	status = "disabled";
};
```
begonia.dts:81-88 置 `okay` 并补 `vcc-supply = <&mt_pmic_vemc_ldo_reg>`（label 在 `mt6359.dtsi:223`，generic `mt6785.dts` 不含 mt6359.dtsi，故不放 dtsi）。

#### 3. 驱动名 ↔ DTS 对照表

| 驱动侧（文件:行号，字符串） | DTS 侧 | 4.14/4.19 依据 |
|---|---|---|
| `ufs-mediatek.c:45` of_match `"mediatek,mt8183-ufshci"` | dtsi:637 `compatible` | 4.19:3282；4.14:2925 |
| `ufs-mediatek.c:244` `devm_of_phy_get_by_index(dev,np,0)` | dtsi:640 `phys=<&ufsphy>`（单 phy） | 4.19:3284 |
| `ufs-mediatek.c:182/195-199` `hci_rst`/`unipro_rst`/`crypto_rst` | dtsi:649-651 `resets=<&infracfg_rst 0/1/2>` + 同名 `reset-names` | 4.19:3288-3290；4.14 位定义 `ufs-mtk-platform.h:47-66` |
| `phy-mtk-ufs.c:80-81` clk_bulk `"unipro"`,`"mp"` | dtsi:665-667 | 4.19 phy 无 clocks（host 代管），5.15 必须自带 |
| `ufshcd-pltfrm.c:38/51/61/73` 按 `clock-names` 数解析 `freq-table-hz`（2 cell/项，缺/数不对 -EINVAL） | dtsi:642-647（4 时钟 ↔ **4 组** `<0 0>`） | 4.19:3285-3301（4 组） |
| `ufshcd-pltfrm.c:176-188` `vdd-hba`/`vcc`/`vccq`/`vccq2` 可选（缺省 info "assuming enabled"） | begonia.dts:86 `vcc-supply`（binding required） | 4.19:3303；4.14:2947 `vcc-voltage=<3000000>` |
| `ufs-mediatek.c:1530-1565` 找 `ti,syscon-reset` + device_link 等 supplier | dtsi:316-331（`syscon`+`simple-mfd` 父节点下的子设备） | 4.19:597-623 |

##### 3.1 clock-names ↔ 5.15 clk-mt6785.c ↔ 4.14 宏/ID

| clock-names | 5.15 宏 / id | 5.15 gate 注册（clk-mt6785.c） | 4.14 宏 / id（同值） |
|---|---|---|---|
| `"ufs"` | `INFRACFG_AO_UFS_CG` 79 | `"infra_ufs"`，parent `fufs_sel`（:1739） | 同宏 79（4.14 mt6785-clk.h:294） |
| `"unipro"` | `INFRACFG_AO_UNIPRO_SCK_CG` 62 | `"infra_unipro_sck"`，parent `fufs_sel`（:1705） | 同宏 62（:277） |
| `"mp"` | `INFRACFG_AO_UFS_MP_SAP_BCLK_CG` 64 | `"infra_ufs_mp_sap_bck"`，parent `fufs_sel`（:1709） | 同宏 64（:279） |
| `"aes"` | `INFRACFG_AO_AES_UFSFDE_CG` 80 | `"infra_aes_ufsfde"`，parent `faes_ufsfde_sel`（:1741） | 同宏 80（:295） |

注：4.14 的 `ufs_0_clk/ufs_1_clk/ufs_2_clk/ufs_mbck_clk` 命名在 4.14 树 `drivers/` 内 grep 0 命中（§7.1），故以上表用 4.14 dt-bindings 宏/ID 作映射，不用查不到的字符串。

#### 4. freq-table-hz 结论
写了 **4 组** `<0 0>`，与 4 个 `clock-names` 严格一一对应（dtsi:642-647）。依据：`ufshcd-pltfrm.c:38` 取 `clock-names` 项数 N，`:51-63` 要求 `freq-table-hz` 存在且长度 = 2N，否则 `:61 dev_err("%s len mismatch")` 后失败 → HBA 初始化中止、时钟不 enable。dtc 反编译确认 8 cell（4 对）。

#### 5. device_rename 位置与理由
`ufs-mediatek.c:1564 skip_reset:` 之后、`ufshcd_pltfrm_init()`（:1579）之前，即 **pinctrl/PHY/时钟任何操作之前**（均在 `ufshcd_pltfrm_init → ufshcd_init → ufs_mtk_init` 内）。理由：`drivers/of/platform.c:88-93` 用 `dev_set_name("%llx.%pOFn")` 生成 `11270000.ufshci`，而 ROM `fstab.mt6785:12-16` 写死 `/dev/block/platform/bootdevice/by-name/*`；DT 改名无法生成该平台设备名，只能 probe 早期 rename，SCSI host/block 设备创建后才继承 `bootdevice` 路径。4.14 `ufs-mtk.c:877`、4.19 `mtk-sd.c:3047` 同法。

#### 6. 静态校验（原文）
```
$ cpp -nostdinc ... mt6785-begonia.dts && dtc -I dts -O dtb -o /tmp/begonia.dtb /tmp/begonia.dts; echo DTC_EXIT=$?
DTC_EXIT=0
$ cpp ... mt6785.dts ... && dtc ...; echo DTC_EXIT2=$?
DTC_EXIT2=0
$ dtc -I dtb -O dts /tmp/begonia.dtb | grep -A12 ufshci@11270000
	clocks = <0x0d 0x4f 0x0d 0x3e 0x0d 0x40 0x0d 0x50>;  /* 79/62/64/80 */
	clock-names = "ufs\0unipro\0mp\0aes";
	freq-table-hz = <0x00 0x00 0x00 0x00 0x00 0x00 0x00 0x00>;
	resets = <0x13 0x00 0x13 0x01 0x13 0x02>; status = "okay"; vcc-supply = <0x11>;
$ git diff drivers/ufs/host/ufs-mediatek.c | perl scripts/checkpatch.pl --no-tree -
total: 0 errors, 0 warnings, 19 lines checked
Your patch has no obvious style problems and is ready for submission.
```
`make dt_binding_check` 未跑（全树 schema 成本高、且会与 r6 构建抢 IO），按要求只做局部 dtc。

#### 7. EVIDENCE_MISSING / 未添加的属性
1. **4.14 gate 字符串名**（`ufs_0_clk…ufs_mbck_clk`）：4.14 树 `drivers/` grep 0 命中 ⇒ 无法证明其位号；改用 4.14 dt-bindings 宏/ID（§3.1）。
2. **reset 条目号 0/1/2 的 SoC 文档出处**：仅 4.19 dts 顺序 + 4.14 `ufs-mtk-platform.h:47-66` 位号，间接证据。
3. **PHY 校准/tuning**：5.15 `phy-mtk-ufs` 无 DT 校准属性（binding 只有 clocks），4.14/4.19 dts 也无；link 不稳需另找 MTK 参数。
4. **TF-A refclk bit3**：5.15 走 `arm_smccc`/`mtk_sip_svc`（ufs-mediatek.c:275-318），DTS 无 `mediatek,refclk_ctrl`（4.19:3306 有、5.15 0 命中），refclk 模式由 SMC/固件决定；bit3 语义树内无据 ⇒ 未添加属性。
5. **`vcc-supply` 是否真有 regulator 可用**：`mt6359.dtsi:223` 有 ldo_vemc，但须该板 regulator probe 后才可用；未上机 ⇒ EVIDENCE_MISSING（binding 侧已满足）。
6. **未做实例运行验证**：无设备，所有"能启动"结论未证实。
7. `begin -1`：本任务 dtc/checkpatch 未产生该标记，推测属 P2.22 构建日志，未处理。

#### 8. 风险 / 复杂度
- `"aes"` 时钟 5.15 驱动从不 enable（树内 0 引用），保留依据是 4.19:3285-3287；上机 inline crypto 异常时首个怀疑点。
- `simple-mfd` 来自 4.19:599-602；不加则 `of_platform` 不 populate reset 子设备（of/platform.c:24-32、:392-404），`ti,syscon-reset` 不 probe，UFS 永久 -EPROBE_DEFER。
- 4.14 私有 `mt_secure_call`/`mtk_idle`（UFS 与 SPM/idle 交互）**未迁移**（BLOCKED）：5.15 无对应调用；suspend/idle 冲突需单独评估。
- defconfig:58 注释写 `Kconfig:69-75`，实际 `drivers/ufs/host/Kconfig:71-75`；仅注释偏差，构建窗口结束后修（不改逻辑）。

#### 9. cfg-review 18 条清理建议
**未落盘**。当前 defconfig 只有 5 条 `# ... is not set`（pinctrl 3 + COMMON_CLK 2，:26-30），与 UFS 改动无交集；`:62 CONFIG_SCSI_UFS_MEDIATEK=y` 是纯新增，不依赖也不冲突那 18 条清理。

#### 10. 上机验证清单（boot 后）
- `dmesg | grep -iE "ufs|mphy|bootdevice"`：ufs_mtk probe、PHY power on、rename 无 warn。
- `ls -l /sys/devices/platform/bootdevice`、`ls /sys/bus/platform/drivers/ufshcd-mtk`。
- `ls -l /dev/block/platform/bootdevice/by-name/`（system/vendor/userdata…）。
- 失败先看 `dmesg | grep -i "refclk\|hci_rst\|probe failed"`。

#### 11. 回滚
- tracked：`git checkout -- drivers/ufs/host/ufs-mediatek.c`（只回滚本任务 13 行）。
- untracked（无 git 基线）：按 §1 行号删除 mt6785.dtsi 的 34/299-332/636-670 三块、begonia.dts:75-88、defconfig:57-62，或从构建机 P2 备份恢复；**不要** 对这 3 个文件用 `git checkout`。

---

## P2.22 UFS 启动依赖图与阻断

### P2.22 UFS 依赖图（begonia / MT6785 / 5.15 GKI）

> 只读调查；证据均为 `文件:行号`（5.15 树 = `sources/gki/common`，4.14 = `sources/ref/begonia-dev_14.0`，4.19 = `sources/ref/xiaomi-mt6785-dev_lineage-24.0`）。
> 状态口径：DONE=5.15 已具备；MISSING=需新增（写明落点）；BLOCKED=依赖内核外（TF-A/ROM/LK）；UNKNOWN=需上机验证。

#### 0. 两个直接决定 P3 的结论

**TF-A/EL3（SMC 0x276）= 部分 DONE，关键位 BLOCKED。**
- 5.15 只用 `arm_smccc_smc` 走 `MTK_SIP_UFS_CONTROL`（FID 0x276）：`drivers/ufs/host/ufs-mediatek.h:83-90`（bit0 VA09、bit1 DEVICE_RESET、bit2 CRYPTO、bit3 REF_CLK、bit5 HOST_PWR、bit6 GET_VCC_NUM、bit7 DEVICE_PWR），封装见 `:193-200`；FID 编码 `include/linux/soc/mediatek/mtk_sip_svc.h:15-23`。
- 原厂 4.14 已可见 cmd=1（VA09，`.../mediatek/mt6785/ufs-mtk-platform.c:627,731`）与 cmd=2（device reset，`:318-328`），与 5.15 bit0=1/bit1=2 数值一致 → 原厂 TF-A 至少实现这两位，**bit0/bit1 = DONE（间接证据）**。
- 5.15 的 refclk 走 SMC bit3：`ufs-mediatek.c:285,309,318` 且无 `mediatek,refclk_ctrl` 属性解析（grep 0）；4.14 却用 `clk_buf_ctrl(CLK_BUF_UFS,...)`（`ufs-mtk-platform.c:245-286,612,738`），**从未用过 cmd=3** → 原厂 TF-A 对 bit3 无证据，而 5.15 无 clk-buf 驱动，**refclk 使能 = BLOCKED（TF-A）**（首启若 26M 默认常开可侥幸过，休眠/门控必现）。
- bit2/5/6/7 无任何 4.14 对应调用 → **UNKNOWN**；其中 crypto 失败只降级（`ufs-mediatek.c:156-160`），host/device pwr 只影响 LPM。

**bootdevice 命名 = MISSING（可改内核），不是 BLOCKED。**
- 4.14 在 probe 里 `device_rename(hba->dev,"bootdevice")`（`drivers/scsi/ufs/ufs-mtk.c:860-885`，调用在 :877），sysfs 变 `/devices/platform/bootdevice`，fstab 才能用 `/dev/block/platform/bootdevice/by-name/*`（`/tmp/p2_ufs20/rd/fstab.mt6785:12-16`）。
- 5.15 全树无 "bootdevice"；DT 平台设备名由 `of_device_make_bus_id` 生成 `%llx.%pOFn`（`drivers/of/platform.c:67-95`，reg 基址+节点名）→ 实际会是 `11270000.ufshci`，路径为 `/dev/block/platform/11270000.ufshci`，fstab 全部找不到。
- 5.15 `device_rename` 已导出（`drivers/base/core.c:4297`，EXPORT_SYMBOL_GPL）→ 在 5.15 `ufs-mediatek.c` probe 早期补一行即可，**MISSING**；只有"内核完全冻结"时才退化为 BLOCKED（改 ROM fstab/ramdisk）。

#### 1. 依赖表

##### A. 时钟（provider 全部已注册）
| 节点 | 5.15 状态 | 证据 / 说明 |
|---|---|---|
| TOP_MUX_FUFS (fufs_sel) | DONE | `drivers/clk/mediatek/clk-mt6785.c:1225-1229`；ID `include/dt-bindings/clock/mt6785-clk.h:52`；5 个 infra gate 的 parent（见下）。 |
| APMIXED_UFS26M | DONE（gate 已注册） | `clk-mt6785.c:1871`（"apmixed_ufs26m", parent f_f26m_ck, shift9）；ID `mt6785-clk.h:193`。 |
| 26M 消费/使能（clk-buf/ref_clk） | **UNKNOWN** | 5.15 无 `clk_buf_ctrl` 调用（drivers/arch grep 0）、`APMIXED_UFS26M` 无 DT 消费者；4.14 用 `clk_buf_ctrl(CLK_BUF_UFS,...)`（`ufs-mtk-platform.c:284-286,612,738`）。**上机验证见 §4-2**。 |
| INFRACFG_AO_UFS_CG | DONE | `clk-mt6785.c:1739-1740`（"infra_ufs", fufs_sel, shift28）；ID `:294`。 |
| UFS_AXI_CG | DONE | `clk-mt6785.c:1758-1759`（"infra_ufs_axi", axi_sel, shift5）；ID `:302`。 |
| UFS_TICK_CG | DONE | `clk-mt6785.c:1743-1744`（shift30）；ID `:296`。 |
| UFS_MP_SAP_BCLK_CG | DONE | `clk-mt6785.c:1709-1710`（shift13）；ID `:279`。 |
| AES_UFSFDE_CG | DONE | `clk-mt6785.c:1741-1742`（parent faes_ufsfde_sel, shift29）；ID `:295`。 |
| TOP_MUX_FAES_UFSFDE | DONE | `clk-mt6785.c:1218-1222`（"faes_ufsfde_sel"）；ID `:51`。 |
| DTS 时钟消费（clock-names + freq-table-hz） | **MISSING** | 5.15 `mt6785.dtsi` 无 UFS 节点。`ufshcd-pltfrm.c:43-51`：无 `freq-table-hz` 直接返回且 **不建 clock 列表**；`ufs-mediatek.c:747-777` 只按名识别 "ufs_sel"/"ufs_sel_max_src"/"ufs_sel_min_src"（缺则仅关 clk-scaling）。落点：`mt6785.dtsi` 新增 UFS 节点，照 4.19 `mt6785.dts:3285-3300`（clocks/names/freq-table）写 4 组 `<0 0>`。 |
| provider 节点 | DONE | `mt6785.dtsi:292-308` topckgen/infracfg_ao/apmixed 均注册；`clk-mt6785.c:3464-3470` CLK_OF_DECLARE。 |

##### B. 复位
| 节点 | 状态 | 证据 |
|---|---|---|
| 驱动侧 reset 名/数量 | DONE | `ufs-mediatek.c:182`（devm_reset_control_get）、`:190-200` 取 hci_rst/unipro_rst/crypto_rst、`:163-175` assert/deassert；取不到只置 NULL（软可选）。 |
| RESET_TI_SYSCON 驱动/Kconfig | DONE | `drivers/reset/reset-ti-syscon.c:221`（"ti,syscon-reset"）；`drivers/reset/Kconfig:242-251`；`drivers/ufs/host/Kconfig:71-75` select。 |
| reset 控制器 DTS（MT6785 bit 表） | **MISSING** | 5.15 `mt6785.dtsi` 无 reset 节点。4.19 模板：`mt6785.dts:603-624` infracfg_ao 加 "simple-mfd"（:603）+ 子节点 `infracfg_rst`（:607，`ti,reset-bits` :611：0x130/15、0x140/7、0x150/21，ASSERT/DEASSERT/STATUS_NONE）；UFS `resets=<&infracfg_rst 0..2>` 见 `:3305-3307`。必须加 "simple-mfd"：`drivers/of/platform.c:24-32`、`:392-398` 只对 bus-match 节点递归建子设备。 |

##### C. 电源
| 节点 | 状态 | 证据 |
|---|---|---|
| VEMC (vcc) regulator | DONE | `mt6359.dtsi:223-228`（`mt_pmic_vemc_ldo_reg: ldo_vemc`，2.9–3.3V）；`drivers/regulator/mt6359-regulator.c:635-638`；pwrap okay `mt6359.dtsi:36`；配置 `begonia_gki_defconfig:47,49`。 |
| UFS vcc-supply 接线 | **MISSING** | 5.15 无 UFS 节点；`ufshcd-pltfrm.c:176-188` 按名取 "vdd-hba"/"vcc"/"vccq"/"vccq2"，`:130-153` 缺省视为 always-on。落点：UFS 节点 `vcc-supply = <&mt_pmic_vemc_ldo_reg>`（4.19 同，`:3303`）。 |
| vccq/vccq2 | DONE（无需接） | 4.14 注释 VCCQ 不支持、VCCQ2 外部 LDO（4.14 `mt6785.dts:2949-2952`）；`ufs_mtk_vreg_fix_vccqx` 会关 vccq2（`ufs-mediatek.c:822-843`）。 |

##### D. PHY
| 节点 | 状态 | 证据 |
|---|---|---|
| phy-mtk-ufs 驱动 | DONE | `drivers/phy/mediatek/phy-mtk-ufs.c:137-170`（power_on/off）、`:204-206` 只 match "mediatek,mt8183-ufsphy"；M-PHY 0x11fa0000 事实见 `p2_ufs20.md`。 |
| UFS PHY 双时钟 | **MISSING**（DTS） | `phy-mtk-ufs.c:78-82` 强制 `devm_clk_bulk_get` "unipro"+"mp"，缺一 probe 失败；binding `.../phy/mediatek,ufs-phy.yaml:40-53`。落点：`ufsphy@11fa0000 { clocks=<&infracfg_ao UNIPRO_SCK_CG>,<&...UFS_MP_SAP_BCLK_CG>; }`（4.19 `mt6785.dts:3314-3317` 无 clocks，不能照抄）。 |
| ufsphy 节点本身 | **MISSING** | 5.15 `mt6785.dtsi` 无节点；host `ufs-mediatek.c:237-274` 用 `devm_of_phy_get_by_index(dev,np,0)`，-EPROBE_DEFER 永久 defer。落点：`reg=<0 0x11fa0000 0 0xc000>; #phy-cells=<0>;`。 |

##### E. 总线/DMA/IOMMU
| 节点 | 状态 | 证据 |
|---|---|---|
| IOMMU/SMMU、dma-coherent | DONE（非依赖） | UFS binding 无 iommus（`.../ufs/ufs-mediatek.txt:8-26`）；驱动无 iommu/dma-coherent 调用（grep 0）；5.15 `mt6785.dtsi` 无 iommu 节点；`drivers/iommu/mtk_iommu.c:1107-1112` 无 mt6785。→ 直接 DMA，P3 不要为 UFS 引 IOMMU。 |

##### F. 安全/EL3（SMC 0x276）
| 节点 | 状态 | 证据 |
|---|---|---|
| VA09 上/下电（bit0）+ device reset（bit1） | DONE（间接） | 4.14 cmd=1/2 调用见 `ufs-mtk-platform.c:627,731`、`:318-328` → 原厂 TF-A 已实现；5.15 调用点 `ufs-mediatek.c` 的 `ufs_mtk_va09_pwr_ctrl`/`ufs_mtk_device_reset`（宏 `ufs-mediatek.h:205-226`）。 |
| refclk notify（bit3） | **BLOCKED** | 5.15 无条件调 `ufs_mtk_ref_clk_notify`（`:285,309,318`）并等 REG_UFS_REFCLK_CTRL ACK（`:292-312`，超时打印 "missing ack of refclk req"）；4.14 用 clk_buf 而非 SMC（`ufs-mtk-platform.c:245-286`），5.15 无 clk-buf 驱动（全树 grep 0）→ 需 TF-A 补 bit3，否则 link start 失败。 |
| crypto/host_pwr/device_pwr（bit2/5/6/7） | UNKNOWN | 无 4.14 对应调用证据；crypto 失败可降级（`ufs-mediatek.c:156-160`），bit5/7 仅 LPM。 |

##### G. 启动路径
| 节点 | 状态 | 证据 |
|---|---|---|
| bootdevice 命名 | **MISSING** | 见 §0；落点 `drivers/ufs/host/ufs-mediatek.c` probe 中 `device_rename(dev,"bootdevice")`（4.14 还修 `pdev->name`，`ufs-mtk.c:881-884`）。 |
| LUN 布局 | DONE（外部已配） | LK/TF-A 分区表决定，内核只枚举；4.14 实测 `logs/bootchain/stage/dev/proc_partitions.txt:36-38`：sda 4096K、sdb 4096K、sdc 124960768K（sdc1..36）。 |
| ROM fstab 依赖 | DONE（只读事实） | `/dev/block/platform/bootdevice/by-name/{userdata,cache,recovery,boot}`（`fstab.mt6785:12-16`）；/metadata 用 `/dev/block/by-name`（`:11`）。 |

##### H. 配置/驱动存量
| 节点 | 状态 | 证据 |
|---|---|---|
| 5.15 host 驱动 | DONE | `drivers/ufs/host/ufs-mediatek.c:44-47` 只 match "mediatek,mt8183-ufshci"（4.19 已这样绑 MT6785）。 |
| Kconfig | **MISSING** | `begonia_gki_defconfig` 无任何 UFS 行；需 `CONFIG_SCSI_UFS_MEDIATEK=y`（`drivers/ufs/host/Kconfig:69-75`，会 select PHY/RESET）。`gki_defconfig:544-549` 只有 UFSHCD 核心。 |
| UFS host 节点（reg/IRQ/phys/resets） | **MISSING** | 5.15 `mt6785.dtsi` grep ufshci/ufsphy 均 0；最小属性：`reg=<0 0x11270000 0 0x2300>; interrupts=<GIC_SPI 104 IRQ_TYPE_LEVEL_LOW>; phys=<&ufsphy>; resets=...; reset-names=...;`（地址/IRQ 事实见 `p2_ufs20.md`）。 |

#### 2. 拓扑最小打通顺序

1. **配置**：`begonia_gki_defconfig` 加 `CONFIG_SCSI_UFS_MEDIATEK=y`（自动带 PHY/RESET）。
2. **reset 控制器**：`mt6785.dtsi` 给 infracfg_ao 加 `"simple-mfd"`，加 `infracfg_rst` 子节点（3 组 ti,reset-bits）。
3. **PHY 节点**：`ufsphy@11fa0000`（reg 0xc000、#phy-cells=0、unipro/mp 两时钟）。
4. **host 节点**：`ufshci@11270000`（reg/IRQ、phys、resets、clock-names + freq-table-hz 4 组、vcc-supply）。
5. **bootdevice**：5.15 `ufs-mediatek.c` probe 早期 `device_rename("bootdevice")`（替代 4.14 `ufs-mtk.c:877`）。
6. **首启验证**：earlycon 看 probe 到 "link start"；若卡 refclk 则先验证 TF-A bit3 / 26M 常开。
7. **挂载验证**：确认 `/dev/block/platform/bootdevice/by-name/` 与 LUN（sda/sdb/sdc）出现，再验证 /data。

依赖关系：1→2→3→4；4 的 phys 依赖 3、resets 依赖 2；5 与 4 无编译依赖但启动顺序必须在挂载前；6 依赖 1-5，7 依赖 6。

**如果只能先做三件事**：① 加 Kconfig；② DTS 三节点（reset+phy+host，含 freq-table-hz 和 PHY 双时钟）；③ 补 `device_rename("bootdevice")`。这三件做完即可拿到"第一个 probe 日志"，其余（TF-A/26M）由日志定位。

#### 3. 三个最可能卡点

1. **时钟 enable 链断了（最高概率，纯 DTS 错）**：`freq-table-hz` 缺失/组数不为 2×clock-names 时 `ufshcd-pltfrm.c:43-60` 直接返回，`clk_list_head` 为空，`ufshcd_init_clocks`（`ufshcd.c:9119-9127`）不会 enable 任何时钟 → 读 UFS 寄存器可能 0xffffffff/挂死。4.19 模板的 4 组 `<0 0>` 必须原样带上。
2. **refclk/26M（BLOCKED）**：5.15 只走 SMC bit3 + REQ/ACK（`ufs-mediatek.c:275-321`），4.14 是 clk_buf 路径（`ufs-mtk-platform.c:245-286`），5.15 又无 clk-buf 驱动 → 极易 "missing ack of refclk req" 后 link start 失败。这是 P3 最可能被判 BLOCKED 的点。
3. **bootdevice 路径（MISSING）**：不改名则 fstab 的 `/dev/block/platform/bootdevice/by-name/*` 全不存在，kernel 起来也挂不上 /data；改名位置/时机（必须在 pinctrl 操作前，4.14 注释 `ufs-mtk.c:860-876`）也要照抄。

#### 4. EVIDENCE_MISSING（附验证命令）

1. TF-A 0x276 handler 的 bit2/3/5/6/7 实现：`grep -a "276" bootloader.img` 不可靠；上机 `dmesg | grep -i "refclk\|missing ack"`，或反汇编 TF-A 的 `plat_sip_handler`。
2. 26M 是否默认常开（能否绕过 clk-buf）：4.14 上 `cat /sys/kernel/debug/clk/apmixed_ufs26m/clk_enable_count`，或读 APMIXED gate/REG_UFS_REFCLK_CTRL ACK 位。
3. LUN 布局来源（LK 分区表）：对比 `cat /proc/partitions` 与 LK `partition_table`；当前仅 4.14 日志 `proc_partitions.txt:36-38`。
4. UFS 设备厂商/型号（影响 refclk gating 延时）：`cat /sys/class/scsi_device/*/device/{vendor,model}`。
5. 5.15 PHY 对 MT6785 M-PHY 校准是否完整：4.14 的 resume 手写 0x8C/0xB044 序列（`ufs-mtk-platform.c:620-700`）与 5.15 `phy-mtk-ufs.c:90-170` 对照，仍需实测 link start。
6. P3 是否允许改内核（决定 bootdevice 是 MISSING 还是 BLOCKED）：项目策略问题，需 lead 确认。

#### 5. 节点统计

DONE **19** ｜ MISSING **8**（DTS 时钟表、reset 节点、vcc 接线、ufsphy 节点、PHY 双时钟、host 节点、Kconfig、bootdevice）｜ BLOCKED **1**（SMC bit3 refclk）｜ UNKNOWN **2**（SMC bit2/5/6/7、26M 消费/默认常开）。

> 备注：APMIXED_UFS26M gate 本身已注册（DONE），但其"由谁消费/使能"5.15 无代码（4.14 走 clk-buf），归入 UNKNOWN/卡点 2，不重复计数。

---

## P2.23 配置污染 35 条 D 类复审

### P2.23 配置复审：35 条 D 类逐条落实（只读调查）

树：`sources/gki/common` @ `port/begonia-5.15-bringup`（5.15.216）；基线 `gki_defconfig`；当前 fragment `arch/arm64/configs/begonia_gki_defconfig`（55 行）。

> 输入校正：任务书中的 `docs/_parts/p2_config_abi.md` 不存在；P2.16 实际产出为 `docs/_parts/p2_cfg.md`，D 清单以 `logs/abi/config_classes.tsv` 的 35 行为准。

**结论摘要**

- 35 条全部应关：18 条父符号 NEED_ADD，17 条 clk 子符号 DROP（父关后由 dep/default 自动 n，实测 0 条残留）。
- 最小 diff 19 行：18 条 not-set（§3）+ `CONFIG_SCSI_UFS_MEDIATEK=y` 1 条；现 proposal patch 35 行可保留，但含 17 行冗余。
- UFS：GKI 已 y 的 4 项 KEEP，只差 MEDIATEK；PHY/RESET 由 select 自动 y，实测仅 3 个 config delta。
- eMMC 私有符号在 5.15 全部不存在，DROP；`MMC_MTK` 保留只因 SD 槽（mmc0 是 eMMC 且 disabled，SD 为 MSDC1，5.15 DTS 尚无节点）。
- Kconfig 求解：`gki_defconfig` + fragment + 18 行 → 7106 行，35/35 为 n，10 个关键 KEEP 全 y。

#### 一、35 条逐条表

`frag`=`begonia_gki_defconfig` 现值（—=未写）；`gki`=`gki_defconfig`（—=未写；GKI 侧 `ARCH_MEDIATEK` 未开，见 `artifacts/dist_full.config:334`，D 全 n）。`clk`=`drivers/clk/mediatek/Kconfig`，`pin`=`drivers/pinctrl/mediatek/Kconfig`，dep/default/select 后为行号。`dist_begonia` 中 D 均 y（pinctrl 3043-3056、clk 5350-5403 区块）。

| # | 符号 | frag | gki | Kconfig 依赖/默认/select | 判定 | 证据 |
|---|---|---|---|---|---|---|
| 1 | `COMMON_CLK_MT2712` | — | — | clk:70 dep72 dflt74 sel73 | NEED_ADD | 默认 y、无 select；DTS 无 mt2712 |
| 2 | `COMMON_CLK_MT6797` | — | — | clk:270 dep272 dflt274 sel273 | NEED_ADD | 无 select；DTS 无 mt6797 |
| 3 | `COMMON_CLK_MT7622` | — | — | clk:302 dep304 dflt306 sel305 | NEED_ADD | 无 select；其 select 带出 MOORE(pin:133) |
| 4 | `COMMON_CLK_MT8167` | — | — | clk:363 dep365 dflt367 sel366 | NEED_ADD | 无 select；DTS 无 mt8167 |
| 5 | `COMMON_CLK_MT8167_AUDSYS` | — | — | clk:371 dep373 dflt374 | DROP | 父 8167 关→自动 n |
| 6 | `COMMON_CLK_MT8167_IMGSYS` | — | — | clk:378 dep380 dflt381 | DROP | 父 8167 关→自动 n |
| 7 | `COMMON_CLK_MT8167_MFGCFG` | — | — | clk:385 dep387 dflt388 | DROP | 父 8167 关→自动 n |
| 8 | `COMMON_CLK_MT8167_MMSYS` | — | — | clk:392 dep394 dflt395 | DROP | 父 8167 关→自动 n |
| 9 | `COMMON_CLK_MT8167_VDECSYS` | — | — | clk:399 dep401 dflt402 | DROP | 父 8167 关→自动 n |
| 10 | `COMMON_CLK_MT8173` | — | — | clk:406 dep408 dflt410 sel409 | NEED_ADD | 无 select；DTS 无 mt8173 |
| 11 | `COMMON_CLK_MT8173_MMSYS` | — | — | clk:414 dep416 dflt417 | DROP | 父 8173 关→自动 n |
| 12 | `COMMON_CLK_MT8183` | — | — | clk:421 dep423 dflt425 sel424 | NEED_ADD | 无 select；DTS 无 mt8183 |
| 13 | `COMMON_CLK_MT8183_AUDIOSYS` | — | — | clk:429 dep431 dflt432 | DROP | 父 8183 关→自动 n |
| 14 | `COMMON_CLK_MT8183_CAMSYS` | — | — | clk:436 dep438 dflt439 | DROP | 父 8183 关→自动 n |
| 15 | `COMMON_CLK_MT8183_IMGSYS` | — | — | clk:443 dep445 dflt446 | DROP | 父 8183 关→自动 n |
| 16 | `COMMON_CLK_MT8183_IPU_ADL` | — | — | clk:464 dep466 dflt467 | DROP | 父 8183 关→自动 n |
| 17 | `COMMON_CLK_MT8183_IPU_CONN` | — | — | clk:471 dep473 dflt474 | DROP | 父 8183 关→自动 n |
| 18 | `COMMON_CLK_MT8183_IPU_CORE0` | — | — | clk:450 dep452 dflt453 | DROP | 父 8183 关→自动 n |
| 19 | `COMMON_CLK_MT8183_IPU_CORE1` | — | — | clk:457 dep459 dflt460 | DROP | 父 8183 关→自动 n |
| 20 | `COMMON_CLK_MT8183_MFGCFG` | — | — | clk:478 dep480 dflt481 | DROP | 父 8183 关→自动 n |
| 21 | `COMMON_CLK_MT8183_MMSYS` | — | — | clk:485 dep487 dflt488 | DROP | 父 8183 关→自动 n |
| 22 | `COMMON_CLK_MT8183_VDECSYS` | — | — | clk:492 dep494 dflt495 | DROP | 父 8183 关→自动 n |
| 23 | `COMMON_CLK_MT8183_VENCSYS` | — | — | clk:499 dep501 dflt502 | DROP | 父 8183 关→自动 n |
| 24 | `COMMON_CLK_MT8192` | — | — | clk:506 dep508 dflt510(ARM64) sel509 | NEED_ADD | 仅 ARM64 时默认 y；DTS 无 mt8192 |
| 25 | `COMMON_CLK_MT8516` | — | — | clk:586 dep588 dflt590 sel589 | NEED_ADD | 无 select；DTS 无 mt8516 |
| 26 | `PINCTRL_MT2712` | — | — | pin:83 dep85/86 dflt87 sel88 | NEED_ADD | 默认 y、无 select；DTS 无 mt2712 |
| 27 | `PINCTRL_MT6397` | — | — | pin:185 dep187/188 dflt189(MFD_MT6397) sel190 | NEED_ADD | MFD_MT6397 已 y(frag:48)→默认 y；必须显式关 |
| 28 | `PINCTRL_MT7622` | — | — | pin:128 dep130/131 dflt132 sel133 | NEED_ADD | 默认 y；select 出 MOORE |
| 29 | `PINCTRL_MT8167` | — | — | pin:135 dep137/138 dflt139 sel140 | NEED_ADD | 默认 y；DTS 无 mt8167 |
| 30 | `PINCTRL_MT8173` | — | — | pin:142 dep144/145 dflt146 sel147 | NEED_ADD | 默认 y；DTS 无 mt8173 |
| 31 | `PINCTRL_MT8183` | — | — | pin:149 dep151/152 dflt153 sel154(PARIS) | NEED_ADD | 默认 y；DTS 无 mt8183 |
| 32 | `PINCTRL_MT8192` | — | — | pin:156 dep158/159 dflt160 sel161 | NEED_ADD | 默认 y；DTS 无 mt8192 |
| 33 | `PINCTRL_MT8195` | — | — | pin:163 dep165/166 dflt167 sel168 | NEED_ADD | 默认 y；DTS 无 mt8195 |
| 34 | `PINCTRL_MT8365` | — | — | pin:170 dep172/173 dflt174 sel175 | NEED_ADD | 默认 y；DTS 无 mt8365 |
| 35 | `PINCTRL_MT8516` | — | — | pin:177 dep179/180 dflt181 sel182 | NEED_ADD | 默认 y；DTS 无 mt8516 |

判定统计：KEEP_Y 0 / NEED_ADD 18 / DROP 17 / DEFER 0。NEED_ADD = 8 个 clk 父项 + 9 个直接 pinctrl + `PINCTRL_MT6397`；DROP 的 17 条均为 clk 子项，父项关闭后自动 n，实测 35/35 n。

#### 二、专项复核

##### 2.1 MMC / eMMC

| 符号 | 5.15 现状 | frag / gki | 判定 | 证据 |
|---|---|---|---|---|
| `MMC_MTK` | 存在 `drivers/mmc/host/Kconfig:1013`（dep HAS_DMA:1014、COMMON_CLK:1015，select REGULATOR:1016、MMC_CQHCI:1017） | `y:55` / — | KEEP_Y | `dtsi:568` mt6785-mmc、`mtk-sd.c:604,629`；eMMC 节点 `dtsi:586` disabled；SD=MSDC1（`p2_ufs20` #12/#13） |
| `MMC_MTK_PRO` | 不存在（grep 0 文件） | — | DROP | 4.14:415=y；4.19 `Kconfig:16`（dep `!MMC_MTK`:18）；5.15 无 |
| `MTK_EMMC_SUPPORT` | 不存在 | — | DROP | 4.14:416；4.19:27 |
| `MTK_EMMC_HW_CQ` | 不存在 | — | DROP | 4.14:419；4.19 仅 `MTK_EMMC_CQ_SUPPORT`；5.15 用 MMC_CQHCI（1017 select） |

**结论**：eMMC 组按“降级/删除”处理 = 3 DROP + 1 KEEP_Y；`MMC_MTK` 的 SD 用途当前无 DTS 消费方（5.15 无 mmc1 节点），仅保编译面。

##### 2.2 UFS

| 符号 | 5.15 Kconfig | frag / gki | 判定 | 证据 |
|---|---|---|---|---|
| `SCSI_UFSHCD` | `drivers/ufs/Kconfig:6` | — / `y:544` | KEEP_Y | GKI 核心；distbeg y |
| `SCSI_UFSHCD_PLATFORM` | `drivers/ufs/host/Kconfig:30` | — / `y:549` | KEEP_Y | 平台 host 框架 |
| `SCSI_UFS_MEDIATEK` | `drivers/ufs/host/Kconfig:71` | — / — | NEED_ADD | dep73 `ARCH_MEDIATEK`；select PHY:74、RESET_TI_SYSCON:75 |
| `PHY_MTK_UFS` | `drivers/phy/mediatek/Kconfig:19` | — / — | NEED_ADD(auto) | select 自动 y；显式写可选 |
| `SCSI_UFS_BSG` | `drivers/ufs/core/Kconfig:11` | — / `y:545` | KEEP_Y | 用户态 bsg |
| `SCSI_UFS_CRYPTO` | `drivers/ufs/core/Kconfig:29` | — / `y:546` | KEEP_Y | dep `BLK_INLINE_ENCRYPTION`:31；4.14:269、4.19 gki:238 均 y |

**结论**：只需 `CONFIG_SCSI_UFS_MEDIATEK=y` 一行，自动带出 `PHY_MTK_UFS`、`RESET_TI_SYSCON`（实测 1 行 → +3 delta）。FDE 有 4.14/4.19 两代配置与 crypto hooks（`ufs-mediatek.c:151-159/:215`）支撑，但 MT6785 运行时协商未验证。gap：5.15 DTS 无 ufs 节点，driver/phy 仅 match mt8183（`:44-45`；`phy-mtk-ufs.c:204-205`）。

##### 2.3 PMIC / clk / pinctrl 真名与依赖

| 符号 | 5.15 Kconfig | frag / gki | 判定 | 证据 |
|---|---|---|---|---|
| `MTK_PMIC_WRAP` | `drivers/soc/mediatek/Kconfig:37` | `y:47` / — | KEEP_Y | dep RESET_CONTROLLER:39；select REGMAP:40；节点 `dtsi:516-524`，status disabled:523 |
| `MTK_PMIC_WRAP_HAL` | 不存在（0 文件） | — | DROP | 4.14 HAL 功能由 pwrap+regmap+regulator 取代（`p2_pmic2`） |
| `REGULATOR_MT6359` | `drivers/regulator/Kconfig:780` | `y:49` / — | KEEP_Y | dep MFD_MT6397:782 |
| `MFD_MT6397` | `drivers/mfd/Kconfig:931` | `y:48` / — | KEEP_Y | select MFD_CORE:933、IRQ_DOMAIN:934 |
| `COMMON_CLK_MT6785` | `drivers/clk/mediatek/Kconfig:262` | — / — | KEEP_Y | dep264、dflt266、select COMMON_CLK_MEDIATEK:265；默认 y；必须 builtin（`clk-mt6785.c:3436/3486`） |
| `PINCTRL_MT6785` | `drivers/pinctrl/mediatek/Kconfig:109` | `y:20` / — | KEEP_Y | dep OF:111、ARM64:112；dflt113；select PARIS:114 |

真名核对：除 `MTK_PMIC_WRAP_HAL` 外均存在且名称正确；KEEP 项在 `gki_defconfig` 均为 —，靠 fragment 显式 y（`COMMON_CLK_MT6785` 靠 ARCH_MEDIATEK 默认）。

##### 2.4 45 处污染与 ABI/KMI

- 45 名单（`p2_module_boundary.md:109`）逐项核对：35 属 D；1 个 `PINCTRL_MTK_MOORE` 是 MT7622 的 select 副作用（pin:133）；`PINCTRL_MTK_V2` 由 PARIS 保留（pin:44）；余 8 个是真实硬件/必要 select。可清的是 36 条，不是 45。
- 实测：18 行落地后 MOORE 消失、V2 仍 y，D 35/35 n，有效差异 64→31（−35 D −1 MOORE +3 UFS）。
- UFS 引入 3 个新 config delta（`SCSI_UFS_MEDIATEK`/`PHY_MTK_UFS`/`RESET_TI_SYSCON`），不在 45 名单内。
- ABI/KMI：三驱动 0 个 `EXPORT_SYMBOL*`（`p2_ufs21_inventory.md:72-75`；`reset-ti-syscon.c` 无导出），KMI 清单 0 个 `ufshcd` → 无新增 ABI 污染、无 KMI 冲突；extra 7916 不变（`p2_cfg.md:87/93`，根因 TRIM=n）。

#### 三、与现状差异与建议最小 diff

##### 3.1 差异清单

- frag 仅 26-30 关了 3 个非 D 兄弟项（`PINCTRL_MT6765/6779/6797`、`CLK_MT6765/6779`）；D 35 全未关，`dist_begonia` 全 y。
- UFS：frag 缺 `SCSI_UFS_MEDIATEK`（grep 无），gki 已有 UFSHCD/PLATFORM/BSG/CRYPTO 4 项。
- `MMC_MTK=y`（frag:55）与官方 n 不同但有意；`MMC_CQHCI` 由 select 带入，无需写行。
- PMIC/clk/pinctrl 6 项已 y；`COMMON_CLK_MT6785` 无显式行、靠 default y，建议加显式 `=y` 防默认变动（非必需）。
- 现 proposal patch（`docs/_parts/proposal_p2_cfg_defconfig.patch.txt`，35 行）dry-run exit 0，且不含 `PINCTRL_MT6797`、无重复；但 17 条子符号冗余。

##### 3.2 建议最小 diff（仅建议，未改文件；frag:30 后插 18 行，UFS 行追加文件尾）

```
+# CONFIG_COMMON_CLK_MT2712 is not set
+# CONFIG_COMMON_CLK_MT6797 is not set
+# CONFIG_COMMON_CLK_MT7622 is not set
+# CONFIG_COMMON_CLK_MT8167 is not set
+# CONFIG_COMMON_CLK_MT8173 is not set
+# CONFIG_COMMON_CLK_MT8183 is not set
+# CONFIG_COMMON_CLK_MT8192 is not set
+# CONFIG_COMMON_CLK_MT8516 is not set
+# CONFIG_PINCTRL_MT2712 is not set
+# CONFIG_PINCTRL_MT6397 is not set
+# CONFIG_PINCTRL_MT7622 is not set
+# CONFIG_PINCTRL_MT8167 is not set
+# CONFIG_PINCTRL_MT8173 is not set
+# CONFIG_PINCTRL_MT8183 is not set
+# CONFIG_PINCTRL_MT8192 is not set
+# CONFIG_PINCTRL_MT8195 is not set
+# CONFIG_PINCTRL_MT8365 is not set
+# CONFIG_PINCTRL_MT8516 is not set
+CONFIG_SCSI_UFS_MEDIATEK=y
```

17 条子符号不写；`PINCTRL_MT6797` 已在 frag:28，不要再加；`MMC_MTK` 不动；UFS 若同时上 DTS，还需 ufs 节点与 mt6785 compatible（另案）。

#### 四、EVIDENCE_MISSING

1. MT6785 UFS 运行时：5.15 driver/phy 仅 mt8183 compatible，DTS 无 ufs 节点；验证＝补节点后抓 `ufshcd` probe 日志。
2. UFS FDE/inline crypto 运行时：配置 y，但 keyslot/硬件密钥协商未验证；验证＝fscrypt + UFS debugfs。
3. SD 槽：5.15 DTS 无 mmc1/MSDC1 节点，`MMC_MTK` 当前无消费方；验证＝补 mmc1 节点后插卡。
4. eMMC boot path（若存在 eMMC 变体）：5.15 无 vendor 驱动；“boot_type 拦截”证据来自 4.14（`p2_ufs20` #19）。
5. pwrap/PMIC 运行时：`dtsi:523` status disabled，board `&pwrap` 有覆盖但 mt6359 child 绑定未验证。
6. `MTK_PMIC_WRAP_HAL` 移除后的 charger/ADC 覆盖：无 5.15 对应驱动清单。
7. 未做内核编译验证（仅 Kconfig 求解）；验证＝按 `build.config.begonia` 全量 build。
8. 4.19 无 begonia 专用 defconfig，`k79v1_64`/`k85v1_64` 仅代理证据。

#### 五、证据索引

- `logs/abi/config_classes.tsv`（D 35 原始）、`logs/abi/config_diff_all.tsv`
- `artifacts/dist_begonia/.config`、`artifacts/dist_full.config`
- `docs/_parts/proposal_p2_cfg_defconfig.patch.txt`
- `docs/_parts/p2_cfg.md`、`p2_module_boundary.md`、`p2_ufs20.md`、`p2_ufs21_inventory.md`、`p2_pmic2.md`、`p2_mmc2.md`

---

## P2.24 独立重建与可复现性实验

### P2.24 重建可复现性：代码逐位一致，但产物**不是**逐位可复现（签名材料导致）

#### P2.24.1 实验设计

目的：在**同一个宿主机、同一份源码、同一份 `.config`、同一个工具链**下做两次**完全独立**的干净构建，检查产物是否逐位一致。

| 项 | r4 | r5 |
|----|----|----|
| 触发条件 | 先 `mv sources/gki/out/cache` 移走 Bazel 磁盘缓存，再 `CLEAN=1`（内部执行 `bazel clean --expunge`） | 同上，缓存再次移走 |
| 命令 | `CLEAN=1 LTO=thin JOBS=8 DIST_DIR=…/dist_begonia_r4_indep bash scripts/build_device.sh` | 同，`DIST_DIR=…/dist_begonia_r5_indep` |
| 开始/结束 | 21:11:02 → 21:20:46 `BUILD_OK` | 21:22:02 → 21:33 `BUILD_OK` |
| 源码状态 | `afaaa030ccf4…`，21 个 dirty 文件，最后修改 20:10:23 | 完全相同（构建前后 `git status` 一致） |
| `.config` | `7385676b0fdce7085dcc0a53421f8cb2…` | **完全相同** |
| 宿主峰值 | commit 40.84 GB(91%)、vmmemWSL 18.8 GB | commit 45.45 GB(97%)、vmmemWSL 20.5 GB |

两次都**没有触发 MCE**（说明 97% commit 下也不是必崩，详见 P2.19）。

#### P2.24.2 结果：哈希不一致，但差异高度局部化

| 产物 | r4 | r5 | 是否一致 |
|------|----|----|----------|
| `Image`（40,356,352 B） | `ffb9266d80828d37669f33f5a375ea1a…` | `52697028ae78172adbf4de6e75995e2c…` | **否**（尺寸相同） |
| `vmlinux` | `7737a8c188f9ebc63d002fd53db37b85…` | `5968e24e609664e8d295bfed2853ea48…` | **否** |
| `.config` | `7385676b…` | `7385676b…` | 是 |
| `System.map`（10,651,279 B） | — | — | **是（`diff` 无差异，符号地址 0 条不同）** |
| `mt6785.dtb` | `abcd35c1ef234580bab61fe4b5afb572…` | 同左 | 是 |
| `mt6785-begonia.dtb` | `dddf5f3a352586ca80b3c7fc925e821a…` | 同左 | 是 |
| 59 个 `.ko` | — | — | **全部不同**（每个尾部约 500 B） |

进一步做段级比对（逐段 SHA-256）：

- `vmlinux` 46 个段中 **44 个逐位一致**，只有 **`.notes`（84 B，GNU build-id）** 与 **`.init.data`（159,525 B 中的 1,085 B）** 不同；
- `Image` 40.3 MB 中只有 **1,105 字节**不同（26 MB 处 20 B、35 MB 处 1,085 B），与 vmlinux 的两处差异对应；
- 每个 `.ko` 的差异都在**文件尾部**，内容是模块签名块——上下文可见明文 `"generated kernel key"` 与 PKCS#7 DER 签名。

#### P2.24.3 根因：每次构建重新生成模块签名密钥

```
CONFIG_MODULE_SIG=y
CONFIG_MODULE_SIG_ALL=y        ← 给所有模块签名
CONFIG_MODULE_SIG_FORMAT=y
CONFIG_MODULE_SIG_HASH="sha1"
CONFIG_MODULE_SIG_KEY="certs/signing_key.pem"   ← 该文件不在源码树里
CONFIG_SYSTEM_TRUSTED_KEYS=""                   ← 无固定预置证书
CONFIG_DEBUG_INFO_BTF=y / BTF_MODULES=y
```

- 源码树 `sources/gki/common/certs/` 下**没有** 持久的 `signing_key.pem`；每次构建由 Kleaf 在输出目录重新生成（r5 构建后可见 `bazel-out/.../kernel_aarch64_begonia/certs/signing_key.pem` 与签名产物，缓存目录键 `fc05eded` 与 r4 不同）。
- PKCS#7 `signedData` 携带签名时间属性，且每次密钥不同 ⇒ **59 个 `.ko` 的签名块必然逐字节不同**。
- 内核侧 `.init.data` 中嵌入的证书/信任锚随之变化 ⇒ 那 1,085 B 差异；`.notes` 的 build-id 由内容派生 ⇒ 20 B 差异。

**结论（可复现性判定）**：
1. **按"整包逐位一致"口径：不具备可复现性** —— 同一输入两次构建得到不同 `Image`/`vmlinux`/`.ko` 哈希。
2. **按"代码与布局逐位一致"口径：具备可复现性** —— `.text`/`.rodata`/`.data`/DTB/`System.map`/全部符号地址两次构建完全相同，差异 100% 来自**构建期生成的签名材料**，不是编译器并行/时间戳/路径非确定性。
3. 因此**不能**把"缓存命中"或"某次哈希"当作可复现证据；对外发布产物时必须声明"含构建期随机签名材料"。

#### P2.24.4 若要真正做到逐位可复现，需要（尚未执行，属可选改进）

> 前置说明：P1 已经完成过方案 A 的一个受限版本——新增 additive 的 `//repro` 目标、传 `module_signing_key`、用固定测试证书 pem ⇒ 两次 `bazel clean` 独立构建得到 `IDENTICAL_ALL_ARTIFACTS`（`docs/P1_REPRODUCIBILITY_FINAL.md`）。本轮 device target 走的是**生产形态**（`CONFIG_MODULE_SIG_KEY` 保持默认、证书现场生成），因此没有沿用该方案。下表是通用选项与代价：

| 方案 | 做法 | 代价/风险 |
|------|------|-----------|
| A. 固定签名密钥 | 提供持久 `certs/signing_key.pem` 并从构建参数注入，禁止自动生成 | 私钥进仓库有供应链风险，需放 CI 密钥库 |
| B. 关闭自动签名 | 构建时 `CONFIG_MODULE_SIG_ALL=n`（仅做**可复现性验证**用） | 产物与正式发布不一致，仅用于验证结论 |
| C. 冻结签名时间属性 | 需要改 `scripts/sign-file`/PKCS#7 生成，加 `-ts` 固定时间 | 触碰内核脚本，需评估 GKI 兼容 |

另外记录一个**未被采纳但仍成立**的观察：`dist_begonia`（20:13）与 `r2`（04:25）、`r3`（13:32）三个目录里 `Image` 的 mtime 都是 20:12–20:14，说明它们是**同一次构建产物的三份拷贝**，此前把它们当作"三次独立构建相互印证"是不成立的——这也是本轮必须做 r4/r5 独立实验的原因。

#### P2.24.5 本轮结论的适用边界

- 只验证了 `LTO=thin` + `JOBS=8` + `--config=local`；**Full LTO 未做**（full-LTO 需要更长时间与更稳定的宿主机）。
- 未验证跨宿主机、跨工具链版本、跨路径的可复现性。
- r4/r5 期间宿主机 commit 峰值为 97%，但**没有**发生 MCE；不能据此断言"高 commit 无害"，只能说"高 commit 不是充分条件"。

---

## P2.24（续）输入变化后的构建、溯源工具化与 r1 异常

#### P2.24.6 输入变化后的两次构建：r6（UFS 落盘）与 r7（配置清理）

UFS 移植与配置复审落盘后各做了一次**全量**构建（都先移走 Bazel 磁盘缓存、再 `CLEAN=1` = `bazel clean --expunge`，266 个 action 全跑）：

| 项 | r6（UFS 落盘后） | r7（配置清理后，**验收构建**） |
|----|----|----|
| 构建日志 | `logs/device_build_20261212_221801.log` | `logs/device_build_20261212_223054.log` |
| 参数 | `JOBS=6 LTO=thin`，266 actions，**703 s** | `JOBS=8 LTO=thin`，266 actions，**603 s** |
| 产物目录 | `artifacts/dist_begonia_r6_ufs` | `artifacts/dist_begonia_r7_final` |
| `Image` | 40,425,984 B，sha `0bbc9a65…` | **39,881,216 B**，sha `f0ea50da…` |
| `vmlinux` | 540,532,352 B | **537,182,736 B** |
| `.config` | sha `d165edc8…` | **sha `599a534a…`**（194,319 B） |
| 关键内容 | +UFS host/PHY/DTS/reset，defconfig 62 行 | +18 条 `# ... is not set`，defconfig 86 行 |

两者**不是可复现性配对**（输入不同：r7 多了配置清理），因此不用于判定可复现性；它们的作用是证明"UFS 代码与配置改动都能通过全量构建"。

r7 关键符号已复核（`artifacts/dist_begonia_r7_final/System.map`）：`ufs_mtk_probe`、`ufs_mtk_phy_probe`、`ufshcd_pltfrm_init`、`device_rename`、`ti_syscon_reset_probe` 各 1 条；`.config` 中 `CONFIG_SCSI_UFS_MEDIATEK=y`、`CONFIG_PHY_MTK_UFS=y`、`CONFIG_RESET_TI_SYSCON=y`、`CONFIG_COMMON_CLK_MT6785=y`、`CONFIG_PINCTRL_MT6785=y`、`CONFIG_MMC_MTK=y` 全为 `y`。

#### P2.24.7 溯源工具化：`scripts/gen_provenance.sh`

本轮之前"溯源清单"是 P2.0 期间的一次性产物，`build_device.sh` **不生成** provenance。本轮补了工具 `scripts/gen_provenance.sh DIST LOG LTO JOBS OUT`，7 节格式与 P2.0 一致，并修掉两个真实缺陷：工具链路径写错（原来指向 `${WS}/toolchain/prebuilts/...`，实际在 `${WS}/sources/gki/prebuilts/clang/host/linux-x86/clang-r487747c`）、以及 `DIST/OUT` 传相对路径时会被脚本内部的 `cd` 带跑。

r7 的 `artifacts/provenance_20261212_2242_r7final.txt` 现在包含真实工具链与全量哈希：

```
common_head       = afaaa030ccf44c4ee1b97f22b8e463db7257ee7c
common_patch_sha  = 4a2c0815811741fc539d54d245bda39d734fdc09e1c02cdb88e49c9fd0ba5c4e
dist_config_sha   = 599a534a50935ebb3194c0ca49aa5752a3878bb8dc73cb932c30fce015c1700f
clang_dir         = clang-r487747c
clang_version     = Android (10087095, ...) clang version 17.0.2
bazel_binary_sha  = 7609071f33346f87c113a09eda47808740fed92e8716168dcf385ac8aa35bc89
build_log_verdict = BUILD_OK      mce_in_log = 0    oom_in_log = 0
dist_file_count   = 77            dist_total_bytes = 635,388,761
sha256 Image      f0ea50daea4f1c81f948002a5b9efcd00e5f8f612e6eb1bec56a608682650433
sha256 vmlinux    cfbea26795e9745b6b55f6b20533a8ce9bd59f9f1b82b3f5ae4f30f8192dddaf
sha256 System.map 46d0a7d8c1a898667c2d0c9230b4e1c184555f2199319625d720196158a97298
sha256 .config    599a534a50935ebb3194c0ca49aa5752a3878bb8dc73cb932c30fce015c1700f
```

门禁的 A1 判据正是"dist 必须与某份 provenance 的 `Image` size+sha256 完全一致"，因此 r7 是**唯一**被门禁自动选中为验收产物的目录；r4/r5/r6 因未生成 provenance（或输入不同）不会被误选。

#### P2.24.8 `dist_begonia`（r1，20:13）的 65,536 B 差异：已定位为"热缓存增量构建"，不作证据

早先的 `artifacts/dist_begonia`（20:13:50）`Image` 是 40,421,888 B，比 r4/r5（40,356,352 B）大 **65,536 B（64 KiB）**，两者前缀从偏移 5 起就不同，`Image` 头 `image_size` 分别是 41,091,072 与 41,025,536（同样差 64 KiB）。此前一度把它当成"第三次独立构建相互印证"，本轮查清了：

| 构建 | 日志 | action 数 | 耗时 | 缓存状态 |
|------|------|-----------|------|----------|
| r1 / `dist_begonia` | `logs/device_build_20261212_201350.log` | **134 / 134** | **40 s** | **热**（磁盘缓存命中 132 个 action） |
| r4 | `logs/device_build_20261212_211102.log` | 266 / 266 | 584 s | 冷（缓存目录已移走） |
| r5 | `logs/device_build_20261212_212202.log` | 266 / 266 | 687 s | 冷 |
| r6 | `logs/device_build_20261212_221801.log` | 266 / 266 | 703 s | 冷 |
| r7 | `logs/device_build_20261212_223054.log` | 266 / 266 | 603 s | 冷 |

`bazel extra` 参数、target label（`begonia_gki;lto=thin;notrim`）与 `.config` sha 在 r1 与 r4 之间完全相同，唯一实质差别是：r1 只跑了 134 个 action（其余直接吃磁盘缓存，缓存来自更早、配置不同的构建），40 秒就结束；r4/r5/r6/r7 都是 266 个 action 的冷构建。

**结论**：r1 是 `LIKELY` 级的"热缓存 + 部分缓存产物"混合构建，其 64 KiB 差异来自缓存产物与当前源码/配置不一致，**不能作为可复现性证据，也不能作为"另一份独立构建"引用**；同时它反证了"比较哈希前必须清空 Bazel 磁盘缓存"这条纪律——后续所有验收构建都执行了 `mv sources/gki/out/cache …` + `CLEAN=1`。

---

## P2.24（续）最终树上的第二次独立构建 r7 vs r8

#### P2.24.9 最终树上的第二次独立构建（r7 vs r8）

r4/r5 比较的是"含 UFS 之前"的树。配置清理（P2.23）落盘、`dist_begonia_r7_final` 出包之后，我在**完全相同的输入**上又做了一次独立干净构建 r8，用来回答 Q11"最终产物是否可复现"。

#### 输入一致性（先证明两次构建输入相同，再谈输出）

| 检查 | r7 | r8 |
|------|----|----|
| `git -C common rev-parse HEAD` | `afaaa030ccf4…` | `afaaa030ccf4…` |
| `common_patch_sha`（含未跟踪文件） | `4a2c0815811741fc…` | `4a2c0815811741fc…` |
| `git status --porcelain` 条目数 | 22（11 修改 + 11 新增） | 22（同左） |
| Bazel target label | `begonia_gki;lto=thin;notrim` | 同左 |
| 构建参数 | `--jobs=6 --make_jobs=6 --lto=thin --config=local --cache_dir=…` | 同左 |
| 干净度 | `CLEAN=1`（`bazel clean --expunge`）+ 空磁盘缓存 | `CLEAN=1` + 空磁盘缓存（`cache → cache_prev2_20261212`） |

r7 与 r8 之间的唯一动作是 `mv sources/gki/out/cache sources/gki/out/cache_prev2_20261212`，**没有任何源码、DTS、配置改动**（`docs/_parts/p2_config_review.md` 的 18 行清理在 r7 之前就已落盘）。

#### 构建结果

| 项 | r7（验收构建） | r8（复现构建） |
|----|----------------|----------------|
| 日志 | `logs/device_build_20261212_223054.log` | `logs/device_build_20261212_224721.log` |
| 结果 | `BUILD_OK` | `BUILD_OK` |
| 耗时 | 603 s | 634 s（bazel `Elapsed time: 632.046s`） |
| action | 266/266 | 266/266（255 internal + 9 sandbox + 2 local） |
| 产物目录 | `artifacts/dist_begonia_r7_final`（77 文件 / 635,388,761 B） | `artifacts/dist_begonia_r8_repro`（77 文件 / 同左） |
| 溯源 | `artifacts/provenance_20261212_2242_r7final.txt` | `artifacts/provenance_20261212_225907.txt`（68 行） |

#### r7 ↔ r8 逐文件比对（`logs/cmp_r7_r8_20261212_225838.txt`）

| 文件 | 大小 | 结论 |
|------|------|------|
| `System.map` | 10,539,252 | **IDENTICAL** `46d0a7d8c1a89866…` |
| `.config` | 194,319 | **IDENTICAL** `599a534a50935ebb…` |
| `dtb/mt6785.dtb` | — | **IDENTICAL** |
| `dtb/mt6785-begonia.dtb` | — | **IDENTICAL** |
| `Image` | 39,881,216 | DIFF（同尺寸） |
| `vmlinux` | 537,182,736 | DIFF（同尺寸） |
| 59 个 `.ko` | — | **59/59 全 DIFF** |
| 全量文件清单 | 76 vs 76 | `FILELIST_IDENTICAL` |
| 统计 | `COMMON_SAME=13 COMMON_DIFF=63 ONLY_ONE_SIDE=0` | 差异文件 = 59 `.ko` + `Image` + `Image.gz` + `Image.lz4` + `vmlinux` |

#### 差异定位（不是"大概一样"，是逐字节定位）

`Image` 两个版本共 **1,107 字节不同，落在 13 个连续区间**：

| 区间（`Image` 内偏移） | 长度 | 归属（已用 vmlinux 段表核实） |
|-------------------|------|------|
| `0x01a443d0–0x01a443e3` | 20 B | **`.notes`**（vmlinux 偏移 `0x01a54390`，段长 84 B，差异 20 B）= ELF build-id（r7=`8b92a6984c345f1a…`、r8=`7f8102beb7ec20d9…`） |
| `0x023aa30f–0x023aa84c`（11 段） | 1,087 B | **`.init.data`**（vmlinux 偏移 `0x023b0000`，段长 118,589 B，差异 1,087 B）= 内建模块的签名材料 |
| **合计** | **1,107 B** | 占 `Image` 的 0.00278% |

**证据链（逐层收敛，不靠推测）**：

1. 对 `vmlinux` 的 40 个 `PROGBITS/NOTE` 段逐一做 sha256：**只有 2 个段不同** —— `.notes`（20 B）与 `.init.data`（1,087 B），其余 38 段（含 `.text`、`.rodata`、`.data`、`__ksymtab_strings`）全部逐位一致；
2. 两个段内差异字节数合计 20 + 1,087 = **1,107 B**，与 `Image` 的差异字节数**精确相等**；
3. `.init.data` 差异区首字节序列含 DER 结构 `30 82 …` ×2 与 OID `2a 86 48 86 f7 0d 01 01 01`（`1.2.840.113549.1.1.1` = rsaEncryption）——即 **X.509 证书 + PKCS#7 签名块**，与 `CONFIG_MODULE_SIG_ALL=y` 每次构建重新生成 `scripts/signing_key.pem` 的行为一致；
4. `Image` 头 `magic=0x644d5241`（"ARMd"）、`text_offset=0`、`image_size=0x26b0000`（40,566,784）两个版本相同，排除布局变化。

这与 P2.24.6 的结论完全一致，并且**原因可验证**：`scripts/build_device.sh` 的构建路径会触发 Kleaf 的模块签名（`CONFIG_MODULE_SIG_ALL=y`），每次构建重新生成 `signing_key.pem`/`signing_key.x509`（`out/key` 每次重建），因此：

- 每次构建的 `.ko` 尾部 PKCS#7 签名块不同 ⇒ 59/59 `.ko` 必然不同；
- 内建模块的签名材料被编进 `vmlinux` 的 `.init.data` ⇒ `vmlinux`、`Image` 必然不同；
- `vmlinux` 的 build-id 是**链接输出内容的哈希**，因此必然不同。

**代码与布局是可复现的**：`System.map`（10.5 MB 全部符号地址）、`.config`、全部 DTB 逐位相同，证明链接结果、段布局、符号解析完全确定；差异只来自"非确定性的构建期密钥"这一外部输入。

#### 判定（严格口径）

| 断言 | 结论 | 依据 |
|------|------|------|
| 同一输入、同一命令 → 同一份**可用的内核** | **成立** | 两次 `BUILD_OK`，`System.map`/DTB/`.config` 逐位一致 |
| 同一输入、同一命令 → **逐位相同**的产物 | **不成立** | 63/76 文件不同，差异 1,107 B（Image）全在签名材料 |
| 差异可归因、非随机 | **成立** | 13 个区间全部落在 build-id + 签名材料；`System.map` 完全一致 |
| 是否满足"可复现构建"（reproducible builds）定义 | **不满足** | 定义要求逐位相同；本轮只能声明"**布局可复现 / 签名材料可解释**" |

#### 与 P1 结论的关系（为什么 P1 说"能"、这里说"不能"）

P1（2026-11-13）确实达成过逐位复现，方法在 `docs/P1_REPRODUCIBILITY_FINAL.md`：新增一个 **additive 的 `//repro` 目标**（`sources/gki/repro/BUILD.bazel`），显式传 `module_signing_key = "certs/signing_key.pem"`，并在 `implicit_outs` 里**去掉**自动生成的 pem，改用预先准备好的 **key+cert 合一 pem**（`repro/certs/signing_key.pem`，5,191 B，自签 36,500 天，指纹 `28:3F:CB:15:…`）；两次 `bazel clean` 后独立构建 ⇒ `IDENTICAL_ALL_ARTIFACTS`。

本轮 r4–r8 用的是**生产形态目标** `//common:kernel_aarch64_begonia_dist`，`CONFIG_MODULE_SIG_KEY` 仍是默认的 `certs/signing_key.pem`，而这个文件由 `common/certs/Makefile` 的规则在每次构建时用 `openssl req -x509` **现场生成**（`notBefore` 取当前时间，私钥相同证书也不同）⇒ 每次都有新证书 ⇒ 59 个 `.ko` 的签名块与 `.init.data` 里的 `system_certificate_list` 必然变化。

所以两句话都对、且不矛盾：**"P1 基线可逐位复现"成立（固定证书）**；**"本轮 P2 验收产物不可逐位复现"也成立（未固定证书）**。这是**构建配置的选择**，不是"内核本身不可复现"。

要把设备构建也做成逐位复现，最小工作量是把 P1 的 `//repro` 方案扩到 device target（新增 `module_signing_key` 透传，产出 `//repro:kernel_aarch64_begonia_repro`）；**本轮未做**——它等于用**测试证书**给验收产物签名，属于"改变验收产物形态"的决定，需要用户点头。

> 对外口径：**不要把 r7 产物说成"逐位可复现"**；应当说"布局与符号逐位一致、差异全部来自构建期签名证书（1,107 B / 13 段），P1 已证明固定证书可达逐位复现，设备构建尚未采用该方案"。

---

## P2.25 P3 门禁四级重构

### P2.25 P3 准入判据（begonia / MT6785 / Linux 5.15）

脚本：`scripts/p3_gate.py`；本次实测日志：`logs/p3_gate_20261212_2200.log` / `.json`。
判据日期：2026-12-12。所有结论仅代表**离线静态证据**，不冒充实机运行验证。

#### 1. 铁律

- `UNVERIFIED` 永远不计 PASS；需要上机才能确认的项（运行时识别、驱动绑定、分区可见性）只能是 `unverified`。
- DTB round-trip、符号存在、compatible 匹配、静态配置检查都**不是**硬件运行验证。
- 结构缺失/与本轮证据矛盾判 `fail`；有确定性证据判 `pass`；不能因为“代码写了”就判 `pass`。
- 任一级不是 GO，整体即 `P3 OVERALL: NO-GO`；输出末尾固定 `VERDICT: P3-A=… P3-B=… P3-C=… P3-D=…`。
- 16 项计数只统计 `criteria`；`auxiliary` 单列，不计入 16，也绝不渲染成 PASS。

#### 2. 四级定义与判据

| 级别 | 目标 | GO 条件 | 非 GO 口径 |
|---|---|---|---|
| P3-A | 最早期内核执行与可观察日志（buildable） | A1–A6 全 pass | 有 fail=NO_GO；仅 unverified=NOT_READY |
| P3-B | SoC 基础驱动 + UFS host/PHY 静态就绪（bringup-ready） | B1–B7 全 pass | B5–B7 缺 DT/配置即 NO_GO |
| P3-C | 目标内核实际识别 UFS 系统存储（storage/runtime） | C1 pass，且 P3-B=GO | C1 需上机=NOT_READY；B 非 GO 也阻断 |
| P3-D | Android init 与 platform/bootdevice 分区挂载（first-stage-boot） | D1、D2 全 pass，且 P3-C=GO | D1 结构矛盾=NO_GO；D2 无实机日志=NOT_READY |

逐级阻断：前级非 GO 时，后级即使自身通过也不能判 GO（`build_levels()` 追加“前置 … 不能判 GO”阻断项）。

#### 3. 16 项 criteria（A1–A6 / B1–B7 / C1 / D1–D2）

| ID | 判据 | 主要证据 | 本次 state |
|---|---|---|---|
| A1 | 构建退出码与产物可溯源 | provenance sha256 + BUILD_OK | pass |
| A2 | 产物齐全 + 架构/版本自洽 | Image/Image.gz/vmlinux/.config；ELF/ARMd | pass |
| A3 | DTS 可编译 | dtc/cpp 2/2，0 warning | pass |
| A4 | 串口/早期日志通路 | serial@11002000 okay、stdout-path、console=ttyS0 | pass |
| A5 | boot 头/载荷/压缩/装载预算 | boot header、gz/lz4、load budget | pass |
| A6 | DTB round-trip 一致 | dtc 反编译再编译一致 | pass |
| B1 | SoC 基础节点 | psci/timer/gic/cpus | pass |
| B2 | clock provider/consumer | topckgen/infracfg、uart0 clocks | pass |
| B3 | pinctrl/eint 表与节点 | pinctrl@10005000、13/211/1005 | pass |
| B4 | pwrap/PMIC regulator | pwrap okay、mt6359、41 rails | pass |
| B5 | UFS host DT（ufshci@11270000） | DTS+DTB；缺失即 fail | **fail** |
| B6 | UFS PHY DT（ufs_mphy@11fa0000） | DTS+DTB；reg/#phy-cells/clocks | **fail** |
| B7 | MediaTek UFS host/PHY 配置 | `CONFIG_SCSI_UFS_MEDIATEK`、`CONFIG_PHY_MTK_UFS` | **fail** |
| C1 | 目标内核 UFS 运行时识别 | scsi_host、ufshcd 绑定、sda/sdb/sdc、boot→sdc34+ANDROID! | **unverified** |
| D1 | platform/bootdevice/by-name 路径兼容 | `ufs-mediatek.c` device_rename、DTS bootdevice、ROM fstab | **fail** |
| D2 | 启动到 Android init 并挂载 | 串口/dmesg/init mount 日志 | **unverified** |

`auxiliary` 5 项（不计入 16）：G01 宿主稳定性、G10 reserved-memory、G14 AVB、G15 恢复路径、G16 userdata 策略；本次分别 `fail/unverified/unverified/unverified/unverified`。

#### 4. 存储探测（数据驱动，禁止硬编码 mmc0）

`probe_storage()` 汇总以下来源，每项写入 `storage.topology.evidence`：

- `arch/arm64/boot/dts/mediatek/mt6785*.dts*` 的 `ufshci`/`ufs_mphy`/`sdhci`/`msdc` 节点与 `status`；
- 内核 cmdline 的 `bootdevice=`、`androidboot.boot_devices=`；
- stock 串口/ramoops 的 `ufshcd`、`mmc`、SCSI 磁盘枚举；
- `/sys/module`、`/proc/interrupts`、`/proc/mounts`、`/sys/class/mmc_host`；
- fstab 的 `platform/bootdevice/by-name/boot` 来源；
- `by-name/boot -> sdc34` 及 stock boot sha256 对照。

判定规则：UFS 票数 `>=5` 且领先 EMMC `>=3` → `UFS`；EMMC 对称；否则 `UNKNOWN`。**证据不足必须 UNKNOWN，绝不默认 eMMC。**
本次实测：`primary=UFS votes={'UFS': 15, 'EMMC': 0}`。关键证据：cmdline 同时列 `11230000.mmc`/`11270000.ufshci`；stock `ufshcd bootdevice` 与 sdc；`/dev/block/sdc9/11/12` 挂载；`boot -> sdc34`；`mmc0` 挂在 `externdevice`（外置 SD），`mmcblk0boot0/1 -> sda/sdb` 只是 UFS boot LUN 别名；`mt6785.dtsi:567` 的 `mmc@11230000` 是 MSDC0 候选且 `:586 status="disabled"`，不能当系统存储。

#### 5. 与旧版差异

- 旧版固定 `artifacts/dist_begonia` 并把 `mmc0` 当系统存储；新版数据驱动拓扑，UFS 时检查 host/PHY/依赖，eMMC 时检查 MSDC，UNKNOWN 时 C 级 NOT_READY。
- 旧版 16 项是平铺检查；新版拆成 A/B/C/D 四级 + 16 项 criteria，旧 G 检查映射为 evidence；G01/G10/G14/G15/G16 降为 auxiliary。
- 旧版 `G08`（mmc0 预设）不再作为判据，降为 support 证据（`[support:FAIL]`，不阻断），替换为 B5/B6/B7+C1。旧检查 O05/O06/O07/O10/O11/O12/O13/O14、G02 也以 support 保留；JSON 有 `checks`/`supporting_checks`，均不计 16 项。
- 新增 `--level`、`--json`、`--expect`、`--no-write`；`--json` 分 `criteria`/`auxiliary`/`counts`/`all_counts`；退出码：整体 GO=0，NO-GO=1，expect 不匹配=2。
- 默认选**最新且可溯源**的正式 dist；r4/r5_indep 是并发独立构建、无 provenance，列入 `ignored_newer`，不静默采信。强制 `--dist artifacts/dist_begonia_r5_indep` 时 A1/A5 会降为 unverified（实测 8/4/4），而不是伪装 PASS。

#### 6. 本次实测输出（关键行）

```
DIST=artifacts/dist_begonia_r3
DIST_SELECTION: traceable=True provenance=artifacts/provenance_20261212_201924.txt
STORAGE TOPOLOGY: primary=UFS votes={'UFS': 15, 'EMMC': 0}
LEVEL P3-A: GO - buildable（可构建、可装载）
LEVEL P3-B: NO_GO - bringup-ready（SoC 基础驱动 + UFS host/PHY 静态就绪）
LEVEL P3-C: NOT_READY - storage/runtime（UFS 系统存储的目标内核运行时识别）
LEVEL P3-D: NO_GO - first-stage-boot（Android init 与 platform/bootdevice 挂载）
CRITERIA COUNTS: PASS=10 FAIL=4 UNVERIFIED=2 total=16
AUXILIARY COUNTS: {'fail': 1, 'unverified': 4}
P3 OVERALL: NO-GO
VERDICT: P3-A=GO P3-B=NO_GO P3-C=NOT_READY P3-D=NO_GO
```

失败项：B5/B6（本树无 `ufshci@11270000`、`ufs_mphy@11fa0000` 节点）、B7（`.config:4914` 与 `:6153` 均为 not set）、D1（`ufs-mediatek.c:45` 只有 compatible，无 `device_rename`/bootdevice；ROM fstab 的 `platform/bootdevice` 路径不成立）。
`--level B --json` 实测：`counts={'PASS':4,'FAIL':3,'UNVERIFIED':0,'total':7}`；`--level` 只裁剪展示/统计，顶层 VERDICT 仍给四级全量。

#### 7. 仍为 UNVERIFIED 的项

- **C1**：需要目标内核 `/sys/class/scsi_host/*/proc_name=ufshcd`、`/sys/bus/platform/drivers/ufshcd*` 绑定、`/proc/partitions` 出现 sda/sdb/sdc、`by-name/boot -> sdc34` 首 8 字节 `ANDROID!`；stock 日志只证明硬件可用。
- **D2**：需要本内核启动到 Android init、解析 fstab 并挂载 `/system` `/vendor` `/data` 的串口/dmesg 证据；当前无。
- **G10**：reserved-memory 静态表不能证明与 kernel/DTB 不冲突，需实机 memblock/dmesg。
- **G14**：自编 boot 未重签，AVB footer/vbmeta 校验会失败；未实机验证。
- **G15**：stock boot 备份、fastboot/串口恢复路径未演练。
- **G16**：userdata 格式化/加密/首次启动策略未验证。

#### 8. 复现

```bash
cd /home/Fog/projects/begonia-gki-5.15
python3 -m py_compile scripts/p3_gate.py
python3 scripts/p3_gate.py --level P3-B --json --no-write
python3 scripts/p3_gate.py --expect PASS=10,FAIL=4,UNVERIFIED=2 \
  --out logs/p3_gate_20261212_2200.log --json-out logs/p3_gate_20261212_2200.json
```

写入范围：本文件、`scripts/p3_gate.py`、`logs/p3_gate_*`；未改 `sources/`、`docs/P2_REPORT.md`、`docs/PROGRESS.md`。

#### P2.25-A 本轮修订与最终实跑（补充，2026-12-12 22:5x）

门禁首版按"eMMC 口径 + 单 dtb"实现，接入真实 UFS 改动后暴露了三处**判据缺陷**（不是代码缺陷），本轮已修正并重跑：

| 缺陷 | 表现 | 根因 | 修法 |
|------|------|------|------|
| ① 用错 DTB | `B5_ufs_host_dt=FAIL`，报 `status=disabled`、`missing=vcc-supply` | `_decompile_dtb()` 只解一个 dtb，实际解的是通用 `mt6785.dtb`；`status=okay`/`vcc-supply` 写在 board dts 里 | 新增 `decompile_sidecar_dtb()`（`p3_gate.py:370`）解 `mt6785-begonia.dtb`，UFS 检查改用 `eff_text`（E1–E3） |
| ② PHY 节点名写死 | `B6_ufs_phy_dt=FAIL`，报 `ufs_mphy@11fa0000 source=missing` | 候选名只有 `ufs_mphy@…`/`ufsphy@…`，实际节点名是 `ufs-phy@11fa0000` | 候选名补 `ufs-phy@11fa0000`（E4），并把 `#phy-cells` 判据从字符串比较改为按 cell 值解析（`dtc -O dts` 输出是 `<0x00>`） |
| ③ 误判 select 配置 | `B7_ufs_config=UNVERIFIED`，报 `CONFIG_PHY_MTK_UFS source=n dist=y` | `PHY_MTK_UFS` 由 `SCSI_UFS_MEDIATEK` select，defconfig 里不会显式出现 | 判据改为"src 显式 y/m **或** （host 在 src 为 y/m 且 dist 中 phy=y）"（E6） |

另外两处非功能性修正：`D1_bootdevice_path` 的证据文案原先写"5.15 原厂无 `device_rename`"，已更新为本轮**已增补**（`ufs-mediatek.c:1572`）；`G09_dtb_roundtrip` 证据里曾带随机临时目录名（`/tmp/p3_gate_dtb_XXXX/a.dts`），已替换为 `<tmp>`，使**两次运行输出逐字节一致**。

**门禁抓到的第一类"真问题"（值得记录）**：修好上述三处后，门禁在 23:01 那次实跑把 `A1_build` 从 PASS 打回 **UNVERIFIED**。原因不是代码缺陷，而是**我自己生成的溯源清单不可追溯**：`scripts/gen_provenance.sh` 的签名是 `DIST_DIR BUILD_LOG LTO JOBS OUT_FILE`，我误把输出路径传给了 `BUILD_LOG` 槽位，导致清单里 `build_log=artifacts/provenance_…r8.txt`、`build_log_verdict=`（空）。门禁的判据要求"provenance 的 `build_log_verdict=BUILD_OK` **且** `Image` 的 sha256 与所选 dist 一致 **且** 该 build log 文件存在并含 `BUILD_OK`"，三条缺一即 UNVERIFIED——**这是判据在正确工作**（否则"可溯源"就是空话）。按正确参数重生成 `provenance_20261212_2230_r7final_v2.txt` / `provenance_20261212_2259_r8_v2.txt` 后，`A1_build` 恢复 PASS，并回显 `image_sha_match=yes`。

**最终实跑**（验收 dist 固定为 `artifacts/dist_begonia_r7_final`，避免被更新的 r8 目录抢选）：

```
python3 scripts/p3_gate.py --dist artifacts/dist_begonia_r7_final
→ PROVENANCE=artifacts/provenance_20261212_2230_r7final_v2.txt
→ CRITERIA COUNTS: PASS=14 FAIL=0 UNVERIFIED=2 total=16
→ AUXILIARY COUNTS: {'fail': 1, 'unverified': 4}
→ P3 OVERALL: NO-GO
→ VERDICT: P3-A=GO P3-B=GO P3-C=NOT_READY P3-D=NOT_READY
→ REPORT_LOG=logs/p3_gate_20261212_230308.log
```

`A5_boot_image` 由 UNVERIFIED 转 PASS 的唯一原因：用 r7 的 `Image.gz` 重做了离线重打包（`logs/offline/boot/pack_20261212_224703/`，15,518,426 B 载荷与 dist 逐字节一致），旧的那份 pack（`…201528`）载荷来自更早的 `Image`，所以此前判 UNVERIFIED 是正确的。

**确定性**：在最终产物上连续两次运行（`logs/p3_gate_20261212_230353.log` vs `logs/p3_gate_20261212_230354.log`），`diff` 只有 **2 行**不同（`TIME=` 与 `REPORT_LOG/REPORT_JSON` 路径），其余 200+ 行逐字节相同；同一判据、同一输入得到同一结论，`PASS=14/FAIL=0/UNVERIFIED=2` 可重复。

**门禁不能替代什么**：`PASS` 只代表"可离线复核的确定性判据成立"，`P3-C/P3-D` 的 `UNVERIFIED` 是**目标内核运行时**证据缺失，只有上机才能改判；`G01_host_reliability=FAIL` 是环境旁证，不进入 16 项计数。

---

## P2.26 十二个必答问题

### P2.26 十二个必答问题

> 每个答案都给"结论 + 证据"，避免只给立场。

#### Q1 本次 WSL2 `b200000080060001 Bank 0` 是否与已知 WSL Machine Check 故障匹配？

**匹配，而且是最接近的一组公开案例。**

| 维度 | 本机 | #41649 | #41659 | #13258 |
|------|------|--------|--------|--------|
| status 字 | `b200000080060001` | 同 | 同 | 同 |
| CPU | i9-13980HX (`0xB0671`) | Core Ultra 7 165H (`0xA06A4`) | 同族 `0xB0671` | Alder Lake `0x906a3` |
| 触发场景 | WSL2 内高负载构建 | WSL2 | WSL2 | WSL2 |
| 宿主 WHEA | 崩溃时 0 条 | 0 条 | 0 条 | 0 条 |
| 修复手段 | 页面文件已系统托管（未修复） | 改回系统托管后消失 | 页面文件改默认后消失 | 恢复自动管理后消失 |
| 结论 | 未确认硬件故障 | 未确认硬件故障 | 未确认硬件故障 | 未确认硬件故障 |

差异点（必须写明）：三例公开案例的根因都被指向**页面文件固定大小 / 提交内存配置**，而本机 `AutomaticManagedPagefile=True`、`C:\pagefile.sys` 由系统托管（`Win32_PageFileSetting` 为空），**因此"照抄那三例的修复"在本机已无操作空间**，需要另找触发条件或改 `.wslconfig`（见 Q12 待授权项）。

#### Q2 本机页面文件与 CommitLimit 的实际配置是什么？

| 项 | 实测值 | 说明 |
|----|--------|------|
| `AutomaticManagedPagefile` | `True` | 系统托管 |
| `Win32_PageFileSetting` | 空 | 没有任何手工固定大小 |
| `C:\pagefile.sys` 分配 | 8,999 MB（早）→ 9,079 MB（晚，系统自动增长） | `TempPageFile=False` |
| 页面文件当前/峰值使用 | 1,430–1,568 MB / **6,830 MB** | 峰值出现在本轮构建期 |
| 物理内存 | 31.6 GiB（`33,959,821,312 B`） | i9-13980HX 24C/32T |
| CommitLimit | **40.5 GiB**（`42,461,412 KB`） | = 物理 + 页面文件 |
| Committed 实测 | 空载 28.3 GB(66%) → 构建峰值 **45.5 GB(97%)** | 12-12 21:22–21:33 采样 |
| WSL swap | `G:\WSL\swap.vhdx` 8 GB | `.wslconfig` 指定 |
| `memory=` | `24GB` | `.wslconfig` |

关键点：**系统托管并不等于"提交压力低"**——构建峰值时 commit 已到 97%，页面文件在一天内被用到 6.8 GB。也就是说"托管"解决了"配置错误"，但没有解决"峰值提交接近上限"。

#### Q3 六次 MCE 是否有对应的资源耗尽事件？

**没有找到直接对应的事件，但有间接压力证据。**

- `Microsoft-Windows-Resource-Exhaustion-Detector`（Event 2004）：**38 天内 0 条**（System 日志最早 2026-11-04 12:14）。
- BugCheck 1001：0 条；`Kernel-Power` 41：只有 2026-11-16/11-28/11-29 三条，与 12-12 无关。
- 崩溃时刻（03:56:47 / 03:57:26 / 03:58:00 / 04:02:50 / 04:21:13 / 04:28:46 / 04:38:44 / 14:12:54 / 14:14:40）在 System 日志里**没有任何告警/错误事件**。
- **间接证据**：`Volsnap` Event 25（2026-12-12 03:42:28，距第一次崩溃 14 分钟）："由于卷影副本存储无法按时增长，卷 C: 的卷影复制被删除。请减少这个系统上的 IO 负荷"——宿主 C: 在第一次崩溃前已处于 IO/空间压力下（C: 仅剩 16.7 GB）。
- 另有两处 `hv_balloon: Max. dynamic memory size: 24576 MB` 出现在 panic 前 41 s（14:14:40 那次：49.52 s 打印、90.72 s panic；04:21:13 那次：48.75 s 打印）。

**诚实边界**：`Microsoft-Windows-Hyper-V-Worker-Admin` 日志需要管理员权限，本会话在"未经授权不得提权/改配置"约束下**未读取**；因此"没有资源耗尽事件"只覆盖 System 日志与 WHEA 日志，不能覆盖 Hyper-V Worker 日志。

#### Q4 是否仍有物理硬件故障证据？

**没有直接证据，但也不能 100% 排除。**

- WHEA-Logger 全历史**只有 1 条**：2026-**11-12** 04:30:51 ID 17（PCIe AER 已纠正，`VEN_8086&DEV_A70D`），比 12-12 早一个月，与本次崩溃无关。
- 崩溃当天宿主无 WHEA、无 BugCheck、无 `Kernel-Power 41`。
- `Win32_Processor.Status = OK`，24C/32T 全可见，主频未降级；宿主微码 `Update Revision = 0x0000012B`（正常），而**guest 报的 `microcode ffffffff` 是虚拟化路径下未暴露该 MSR 的占位值**——这正说明该 MCE 记录是 hypervisor 合成写入的，而不是 guest 直读硬件 MSR 的原始结果。
- 支持"资源/虚拟化层问题"的旁证：三次公开案例同 status 字且都靠页面文件/提交内存配置解决；`PROCESSOR 0:b0671` 与宿主 CPUID 完全一致，说明记录由 Hyper-V 依据真实 CPU 信息合成。
- **反向风险**：本机在 commit 97%、FreePhysical 接近 0 时**没有**崩溃（r4/r5 两次构建都成功），说明"高提交"不是充分条件；同时六次崩溃里两次紧跟在 `hv_balloon` 调整内存后 41 s，指向**动态内存气球（balloon）扩张/收缩路径**。

**判定**：证据等级 **LIKELY(虚拟化层/宿主资源路径)，非 CONFIRMED(硬件无故障)**。要升级到 CONFIRMED 需要：读取 Hyper-V-Worker-Admin 日志、开宿主 WHEA 详单、或在"内存上限降到 16 GB + processors 固定 16"下连续复跑。

#### Q5 Begonia 的实际启动存储是 UFS 还是 eMMC？

**UFS 2.1。** 三条独立证据：启动日志 `ufshcd bootdevice` 绑定并协商 gear=[3,3]/1 lane/rate=2（`logs/bootchain/stage/dev/console_ramoops.txt:31,36-37`）；`/proc/partitions` 只有 `sda/sdb/sdc`、**全系统无 mmcblk**（`proc_partitions.txt:36-38`）；`/dev/block/by-name/boot -> sdc34`，`sha256` 与出厂 boot.img 一致（`docs/BOOT_CHAIN_ANALYSIS.md:40-43`）。

#### Q6 `mmc0` 在本机是什么用途？

**SD 卡槽（MSDC1/MSDC），不是系统存储。** `/sys/class/mmc_host/mmc0 -> devices/platform/externdevice/mmc_host/mmc0`（`class_detail.txt:34-36`），无卡时不存在 `mmc0:0001`（`mmc.txt:1-4`）。eMMC 控制器 MSDC0 在 UFS 启动时被 `boot_type` 门控返回 `-ENODEV`（`mt6785/msdc_cust.c:1432-1435`），根本没有注册块设备。

#### Q7 此前的存储路线是否需要修正？

**需要，且是路线级修正。** 原路线把"eMMC/HS400 + mmc0"当作启动关键路径（`docs/_parts/p2_mmc2.md` 全篇前提），而真实启动路径是 UFS。修正内容：

1. 存储主线改为 **UFS host + M-PHY**（P2.21）。
2. eMMC/HS400 工作降级为**非启动关键路径**（保留，不阻塞）。
3. bring-up 判据从 `mmc0:0001` 改为 `ufshcd` 主机 + `sda/sdb/sdc` + `sdc34` 首 8 字节 `ANDROID!`（P2.25 已改）。
4. `docs/P0_SOURCE_AUDIT.md`、`matrix_review.md`、`refsrc.md`、`MT6785_DRIVER_PORTING_MATRIX.md` 中的 eMMC 结论已在 P2.20 §6 列出更正条目（保留原文，不静默改写）。

#### Q8 MT6785 的 UFS 具体完成哪些实际移植？

**做了 4 个文件的真实改动（不是"只做研究"），静态校验通过，运行时未验证。**

| 文件 | 改动 | 关键行 |
|------|------|--------|
| `arch/arm64/boot/dts/mediatek/mt6785.dtsi` | ①`infracfg_ao` 加 `"simple-mfd"`（`ti-syscon-reset` 要求父节点是 syscon/simple-mfd）②子节点 `infracfg_rst: reset-controller`（`ti,syscon-reset`、`#reset-cells=1`、3 条 UFS 复位 0x130/15、0x140/7、0x150/21）③`ufshci@11270000` ④`ufsphy@11fa0000` | 299-332 / 636-654 / 662-670 |
| `arch/arm64/boot/dts/mediatek/mt6785-begonia.dts` | `&ufsphy {status="okay"}`、`&ufshci {vcc-supply=<&mt_pmic_vemc_ldo_reg>; status="okay"}` | 74-88 |
| `arch/arm64/configs/begonia_gki_defconfig` | `CONFIG_SCSI_UFS_MEDIATEK=y`（它 select `PHY_MTK_UFS`/`RESET_TI_SYSCON`，故只写这一行） | 57-62 |
| `drivers/ufs/host/ufs-mediatek.c` | `skip_reset:` 之后 `device_rename(dev,"bootdevice")` + 同步 `pdev->name`，再 `ufshcd_pltfrm_init()` | 1564-1579（rename 在 1572） |

**名字对接（4.14 → 5.15，逐项有出处）**

| 5.15 `clock-names` | 5.15 gate 宏/ID | 4.14 等价 | 依据 |
|---|---|---|---|
| `ufs` | `INFRACFG_AO_UFS_CG` = 79 | 4.14 同宏同值 | `clk-mt6785.c:1739`、`include/dt-bindings/clock/mt6785-clk.h:294` |
| `unipro` | `INFRACFG_AO_UNIPRO_SCK_CG` = 62 | 同值 | `clk-mt6785.c:1705`、`mt6785-clk.h:277` |
| `mp` | `INFRACFG_AO_UFS_MP_SAP_BCLK_CG` = 64 | 同值 | `clk-mt6785.c:1709`、`mt6785-clk.h:279` |
| `aes` | `INFRACFG_AO_AES_UFSFDE_CG` = 80 | 同值 | `clk-mt6785.c:1741`、`mt6785-clk.h:295` |
| PHY `unipro`/`mp` | 62 / 64 | 同 | `phy-mtk-ufs.c:78-82` 强制两个时钟名 |

- **`freq-table-hz` 写了 4 组 `<0 0>` 且与 `clock-names` 一一对应**：`ufshcd-pltfrm.c:38` 先数 `clock-names` 得 N，`:51-63` 要求 `freq-table-hz` 恰好 2N 个 cell，否则 `dev_err("freq-table-hz len mismatch")` 直接失败——这是最容易"配置全对却读 0xffffffff"的坑，已按 4.19 模板照抄。
- **`resets` 三件套**：`hci_rst`/`unipro_rst`/`crypto_rst` 对应 `ufs-mediatek.c:195/197/199` 的 `devm_reset_control_get` 名字。
- **`device_rename` 为什么必须有**：5.15 `of_device_make_bus_id()` 用 `dev_set_name("%llx.%pOFn")` 生成 `11270000.ufshci`（`drivers/of/platform.c:88-93`），而 ROM 的 `fstab.mt6785:12-16` 写死 `/dev/block/platform/bootdevice/by-name/*`。把 DT 节点改名为 `bootdevice@…` **无效**（结果只会是 `11270000.bootdevice`）。4.14 原厂就在 probe 里 `device_rename(hba->dev,"bootdevice")`（`sources/ref/begonia-dev_14.0/drivers/scsi/ufs/ufs-mtk.c:877`），并紧跟 `pdev->name = pdev->dev.kobj.name` 修 **use-after-free**（`device_rename` 会释放旧名字，pinctrl 仍持有旧指针，`:867-885` 有完整注释）。本轮按原厂语义 1:1 移植，位置仍在 `skip_reset` 之后、任何子设备创建之前。
- **静态校验**：`dtc` 编译 `mt6785.dts` 与 `mt6785-begonia.dts` 均 `exit 0`、无 warning；`dtc -I dtb -O dts` 反编译确认 4 个 clock handle（79/62/64/80）、`clock-names` 四串、`freq-table-hz` 8 个 cell、`resets` 三个 phandle、PHY 两个时钟与 `#phy-cells=0`；`checkpatch.pl`：`0 errors, 0 warnings, 19 lines checked`。
- **明确没做的事**：没有伪造 reset 条目号以外的手册值（reset 条目顺序只有 4.19 模板作为间接证据，已在 `EVIDENCE_MISSING` 标注）；没有添加 5.15 根本不解析的 `mediatek,refclk_ctrl`（全树 0 命中）；没有写任何 PHY tuning 属性（binding 里不存在）。

#### Q9 UFS 启动还有哪些依赖阻断？

**依赖图 30 个节点：DONE 19 / MISSING 8 / BLOCKED 1 / UNKNOWN 2。内核侧 MISSING 已在 Q8 里补掉 5 个，剩下 3 个真阻断。**

1. **`BLOCKED`：TF-A/EL3 的 `MTK_SIP_UFS_CONTROL` bit3（refclk notify）——这是唯一"改内核解决不了"的阻断。**
   5.15 `ufs-mediatek.c:275-321` 在 link start 前**无条件**发 SMC bit3，并轮询 `REG_UFS_REFCLK_CTRL` 等 ACK，失败即 `"missing ack of refclk req"`。4.14 原厂走的是 `clk_buf_ctrl(CLK_BUF_UFS, ...)`（`ufs-mtk-platform.c:284-286,612,738`），**从未用过 cmd=3**，而 5.15 没有 clk-buf 驱动。也就是说：如果本机 TF-A 的 `plat_sip_handler` 没实现 bit3，首启就会卡在 refclk；唯一的侥幸是 26M 默认常开（`REG_UFS_REFCLK_CTRL` ACK 位可能本来就是 1）。
   验证办法只有两个：反汇编设备上的 TF-A `plat_sip_handler`，或上机看 `dmesg | grep -i "refclk"`。
2. **`UNKNOWN`：SMC bit2/5/6/7**（crypto、host power、get vcc num、device power）。crypto 失败只降级不影响启动（`ufs-mediatek.c:156-160`），其余三位无任何证据。
3. **`MISSING`：LUN 布局 / `bootdevice` 下的 by-name 表**。已知 sda/sdb 各 4 MB（boot LUN）、sdc 124,960,768 KB（userdata 等），但 LUN 数量与分区表由 LK/分区表决定，5.15 侧只能"跟着枚举"，无法反推。
4. **`MISSING`：MT6785 的 UFS host/PHY 只有 mt8183 的 compatible**。5.15 的 `ufs-mediatek.c:44-45` 与 `phy-mtk-ufs.c:204-205` 只 match `mediatek,mt8183-ufshci` / `mediatek,mt8183-ufsphy`；用 mt8183 兼容串是**近似**，MT6785 的 M-PHY 校准/tuning 是否有差异没有证据（4.14 的 `ufs-mtk-platform.c:620-700` 有额外校准代码）。
5. **`MISSING`（旁路依赖，不影响 UFS 首启但影响挂载）**：PMIC/regulator 的 `vcc-supply = <&mt_pmic_vemc_ldo_reg>` 是否真的注册成功、pwrap 是否 probe 成功，都还没有运行时证据；`mt6359` 子节点绑定在 5.15 DTS 里也未经实机验证。
6. **不需要 SMMU/IOMMU 才能启动**：UFS 在 5.15 走 dma-direct，SMMU 缺失不会阻断 bringup（但会让后续 DMA 受限），这一点已在依赖图里标 DONE/非阻断。

**结论**：内核侧能补的依赖已经在 Q8 补齐；剩下的是"EL3 固件 + 上机验证"这一类**内核外**阻断，所以 P2.22 的判定是 **UFS 通路"可编译、可静态校验、不可宣称可启动"**。

#### Q10 是否完成可靠、独立的内核构建？

**构建本身完成且可复核，但"逐位可复现"不成立（原因是构建期签名材料）。**

- r4（21:11→21:20）与 r5（21:22→21:33）都是**独立干净构建**：移走 Bazel 磁盘缓存 + `bazel clean --expunge`，产物分别在 `artifacts/dist_begonia_r4_indep`、`artifacts/dist_begonia_r5_indep`，两次都 `BUILD_OK`，各 266 个 action，`.config` 哈希一致（`7385676b…`）。
- 两次构建 `Image` 尺寸相同（40,356,352 B）但哈希不同；段级比对显示 **44/46 个段逐位一致**，只有 `.notes`（build-id）与 `.init.data` 中 1,085 B 不同；59 个 `.ko` 的差异全部落在文件尾部的**模块签名块**（可见 `"generated kernel key"` + PKCS#7 DER）；`System.map` 10,651,279 B **完全相同**，全部 DTB 完全相同。
- 根因：`CONFIG_MODULE_SIG_ALL=y` + `CONFIG_MODULE_SIG_KEY="certs/signing_key.pem"` 且该密钥**每次构建在输出目录重新生成**（源码树无持久 pem），PKCS#7 又带签名时间属性。
- 因此：**代码/布局可复现，整包不可复现**；对外发布必须声明这一点。真要逐位可复现需固定签名密钥或临时关 `MODULE_SIG_ALL`（P2.24 §4）。
- 本轮最终树上又做了两次全量构建：**r7**（配置清理后，603 s / 266 actions，`artifacts/dist_begonia_r7_final`，`Image` 39,881,216 B、sha `f0ea50da…`，溯源 `artifacts/provenance_20261212_2242_r7final.txt`）与 **r8**（r7 同输入、再清一次缓存的第二次独立构建，结论见 §P2.24.9）。另有一次 r6（UFS 落盘后，703 s / 266 actions）。
- 早先 `artifacts/dist_begonia`（r1，20:13:50）的 `Image` 比 r4/r5 大 65,536 B，已定位为**热缓存增量构建**（只执行 134 个 action、40 秒完成，其余吃磁盘缓存），**不再当作独立构建证据**。
- 限制：只验证了 `LTO=thin`、`JOBS=8`、`--config=local`；**Full LTO 未做**；未做跨机/跨工具链验证。

#### Q11 官方 ABI 检查结果如何？

**KMI 层面与官方基线逐字节一致；官方 bazel ABI target 未实跑；导出面膨胀 7,916 条但"新增 KMI 导出 = 0"。**

| 项 | 结果 |
|----|------|
| 官方 KMI 清单 | 23 个 `android/abi_gki_aarch64_*` 并集去重 **7,032** 符号 |
| KMI 缺失 | **0**（设备导出面 ⊇ 官方 KMI） |
| 静态 stg 等价复现 | 用官方同款 `stg` 对 vmlinux + 全部 unstripped `.ko` dump → 9,952,952 B；按 7,032 清单过滤 → 6,535,455 B；与 `android/abi_gki_aarch64.stg` **sha256 相同、`cmp` 逐字节一致**，`stgdiff` plain/short 报告 **0 字节** |
| 导出面 extra | **7,916**（14,948 − 7,032；含 vmlinux 7,688 + 模块 228），**全部不是 KMI 符号**，根因 `CONFIG_TRIM_UNUSED_KSYMS` 未开 |
| 官方 `//common:kernel_aarch64_abi*` target | **本轮未实跑**（需要完整 kernel_aarch64 构建链；r7 产物已具备条件，但会额外触发一次构建，按当前宿主稳定性策略暂缓） |
| 工具缺陷（实测） | 本树 `stgdiff` **退出码恒 0**（负样本仍 rc=0），而 Kleaf 以 `rc==4` 判差异 ⇒ 若实跑官方 target，真差异会被静默判 PASS；**判据必须读报告文件，不能看退出码** |

结论：不能声称"通过 GKI 认证"（官方 target 未跑），但可以声称"7,032 个 KMI 符号的类型层与官方 `abi_gki_aarch64.stg` 逐字节一致、KMI 缺失 0"。

#### Q12 当前具备哪一级 P3 准入？

| 准入级 | 判定 | 依据 |
|--------|------|------|
| **P3-A 可构建** | **GO** | 门禁 A1–A6 全 PASS：dist 与 provenance 的 `Image` size+sha256 一致、ELF/ARMd 头自洽、DTS 两个 dtb 编译 0 warning、DTB round-trip 一致、boot 载荷与 `Image.gz` 逐字节一致、装载预算 17 MB/124 MB |
| **P3-B bringup-ready（静态口径）** | **GO** | B1–B7 全 PASS：SoC 基础节点、clock provider、pinctrl 211 pins/1005 functions、pwrap+41 条 regulator、UFS host/PHY DT（status=okay、vcc/clocks/resets 齐）、UFS host/PHY 驱动 `=y`；**但这是静态判据，不等于硬件已跑通** |
| **P3-C 存储/运行时** | **NOT_READY** | C1 运行时识别 UNVERIFIED：无目标内核 `scsi_host`/`/proc/partitions`/`by-name` 日志；静态侧 17 票全判 UFS、`bootdevice` 命名已实现（`ufs-mediatek.c:1572`） |
| **P3-D 首阶段启动** | **NOT_READY** | D1 `platform/bootdevice/by-name` 路径兼容 PASS；D2 "启动到 Android init 并挂载" UNVERIFIED；TF-A/EL3 SMC `0x276` 属内核外阻断 |

门禁实跑（`logs/p3_gate_20261212_224706.log`，验收 dist = `artifacts/dist_begonia_r7_final`）：**16 项 = PASS 14 / FAIL 0 / UNVERIFIED 2**（UNVERIFIED = C1_ufs_runtime、D2_android_init），auxiliary 5 项中 `G01_host_reliability=FAIL`（宿主 MCE）、其余 4 项 UNVERIFIED。

**总判定：`P3 OVERALL: NO-GO`，分级 `P3-A=GO P3-B=GO P3-C=NOT_READY P3-D=NOT_READY`。** 允许的工作：源码移植、离线验证、静态 ABI、报告与资产整理；**禁止**：任何 flash/boot/重启操作（与用户约束一致）。

---

