# P2.32 恢复能力 / Bootloader 能力 / 早期日志 与 P3-A 实验设计

> 任务 P2.32-2/3。环境：Windows 10.0.26300 + WSL2 Ubuntu-24.04；工程 `/home/Fog/projects/begonia-gki-5.15`，5.15 树 `sources/gki/common`，4.14 参考树 `sources/ref/begonia-dev_14.0`，交付 `D:\Project\REDMI\__gki_deliver`。
> **本轮红线**：零真机操作（未执行任何 adb 写/fastboot/分区/AVB/重启动作）。本文所有"设备事实"来自既有只读取证（`__wsl/bootchain/stage/dev/`，2026-11-11 采集）与离线镜像解析。

## 1. 恢复能力盘点（离线）

### 1.1 主机工具（Windows / WSL）

| 工具 | 路径 | 版本 | 大小 / sha256 前缀 | 用途 |
|---|---|---|---|---|
| adb | `G:\Environments\platform-tools\adb.exe` | 1.0.41 / **36.0.0**-13206524 | 6,641,760 B / `1E1C2280B90B3F01` | 只读查询、pstore 取证 |
| adb | `G:\Environments\AndroidSDK\platform-tools\adb.exe` | 1.0.41 / **37.0.0**-14910828 | — | 同上（新版） |
| fastboot | `G:\Environments\platform-tools\fastboot.exe` | **36.0.0**-13206524 | 2,050,144 B / `04A4105ECBD9407E` | getvar / 恢复刷 boot |
| fastboot | `G:\Environments\AndroidSDK\platform-tools\fastboot.exe` | **37.0.0**-14910828 | 2,199,704 B / `DD55FEF77AB2753B` | 同上 |
| fastboot(小米改) | `G:\Environments\platform-tools\Source\ThirdParty\Mi\fastboot.exe` | `-android`（自报） | 1,977,863 B / `1A4EA6B2BD297136` | 仅备用，**不优先** |
| MiFlash | `G:\Environments\platform-tools\XiaoMiFlash.exe` | 1.0.0.0 | 376,832 B / `58B4ECFC61FB97B4` | EDL 兜底（需授权，末选） |
| SP Flash Tool | `...\platform-tools\SP_Download_tool\SP_download_tool.exe` | FlashToolLib **7.2012.00** / 7.1953.00 | 142,336 B | BROM/DA 兜底（末选） |
| MTK DA | `...\platform-tools\da\MTK_AllInOne_DA.bin` 等 | — | — | 与 SP/MiFlash 配套 |
| WSL adb/fastboot/mtkclient | — | **全部缺失**（`command -v` 无输出） | — | 不用；WSL2 无 `/dev/bus/usb` 直通 |

`adb version` 实测：`Android Debug Bridge version 1.0.41 / Version 36.0.0-13206524`（`G:\Environments\platform-tools`）。`mtkclient` 在 `G:\Environments`、`C:\Users\commender` 均未找到。**当前 `adb devices -l` 为空（设备未连接）**；fastboot 两版均可用。

### 1.2 镜像 / 备份清单（路径 + sha256 + 来源）

| 文件 | 大小 | sha256 | 来源标注 |
|---|---|---|---|
| `D:\Project\REDMI\__boot_stock.img` | 67,108,864 | `4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84` | 设备 `/dev/block/sdc34` 的 1:1 dump，与真机 `sha256sum` 一致（`docs/BOOT_CHAIN_ANALYSIS.md:31,40-43`）→ **唯一 stock boot 备份** |
| `D:\Project\REDMI\__dtbo_stock.img` | 33,554,432 | `7d8e336bf10a1fff6cbf3f01ad0966bee5d28d5f60af12577c8796941a4505e2` | `/dev/block/sdc36` 1:1 dump |
| `D:\Project\REDMI\__boot_dbg5.img` | 67,108,864 | `f89e5ff46b5fc5f869d3c567284ffb752787012868e071581eb5ae9b53728424` | 2026-11-10 22:19；**来源不明**（非 5.15：内核 19,140,419 B gzip、cmdline 138 B 同 stock） |
| `D:\Project\REDMI\__boot_dbg6.img` | 67,108,864 | `b0c53d373777181faae35ebc0c34edfa05515e1ce9dfab703175da1e57db62b7` | 2026-11-11 00:04；**来源不明**（同上） |
| `__wsl\bootchain\lk.bin` / `lk2.bin` | 2,097,152 | `5f3581df300c316a2a368187bc3793288dd85561a5548f60f4b69ef04f394b5d`（两者相同） | `sdc32`（lk）；两槽同内容 |
| `__wsl\bootchain\running_fdt.dtb` | 252,381 | `f158f0af306b9bcf54310d835f210f70320800cc981343d8eb84a92604af2550` | 真机 `/sys/firmware/fdt` 导出（运行时 DT） |
| `__wsl\bootchain\stage\dev\dev_config_uncompressed.txt` | 141,857 | — | stock `/proc/config.gz` 解压（4.14.186） |
| `__wsl\bootchain\packaging\artifacts\test_boot.img` | 21,460,992 | `8c29c747fae4a76c2ac24b527e77247329e07af4a754aa87e1eb4eda335b47fb` | **stock 内核重打包**（kernel=19,471,583、dtb=165,214、cmdline 138 B 全同 stock）→ 仅验证打包链路 |
| `...\test_boot_avb.img` | 67,108,864 | `4ed6f26dcb2e303ff3f28e3a4204c0725961d47412633309470fed112a41d402` | 同上 + 分区尺寸对齐填充 |
| `...\test_boot_modules.img` | 21,471,232 | `efaa563716ce3db9ec69650a10d95855e988d3f8a541e641acf7c4ffabe36342` | 同上（ramdisk 多 10 KB，疑似 modules 实验） |
| `__audit\Image.bin` | 47,487,048 | `10e433a7488d6187…` | stock 内核解压后的 raw arm64 Image |
| `__audit\kernel_blob.bin` | 19,471,583 | `ec3959396667f861…` | stock boot 内 gzip 内核原始载荷 |
| `artifacts\dist_begonia_r8_repro\Image` | 39,881,216 | `c9dfb9b1186d547862e7f0e67b2a1cd9ab2c14a72e18dfb9aed1aec1f79a61a5` | 本项目 5.15 构建产物 |
| `artifacts\dist_begonia_r8_repro\Image.gz` | 15,518,425 | `e2ec3e296938be89884f60efa6b335d6b70cdd16023c136bb6ea25127660af25` | 同上（gzip） |
| recovery/TWRP 镜像 | — | — | **不存在**（`find *recovery*`/`*twrp*` 全盘 0 命中） |

### 1.3 现有 recovery 能力

- **无 TWRP、无官方 recovery 镜像、无 recovery 打包脚本**：`docs/BOOT_CHAIN_ANALYSIS.md:265` 明确 ramdisk 字符串里 `TWRP` 未出现；本次全盘检索亦 0 命中。
- 现役 boot ramdisk 是 **Android 11 first-stage init + fstab**（`BOOT_CHAIN_ANALYSIS.md:256,264`），不是 recovery ramdisk；命令行走 `androidboot.init_fatal_reboot_target=recovery`（同文件 `:23,62`）。
- `recovery` 分区**是否存在未核实**：fstab 条目里有 `recovery`（`BOOT_CHAIN_ANALYSIS.md:277`），但 52 条 by-name 完整列表未落盘（`docs/P2_STORAGE_HOST_FINAL.md:236` 亦提"待真机核实"）→ 标注**证据缺失**。
- 有效恢复手段只有：**fastboot 写回 stock boot 备份**（`__boot_stock.img`，已在两处留档），无 EDL 全盘恢复包/演练（`p2_gate.md:95` G15 `unverified`；`:94` G14 自编 boot 未重签 AVB）。

### 1.4 恢复路径与缺口

| 级别 | 动作 | 前置条件 | 缺口/风险 |
|---|---|---|---|
| R1（首选） | `fastboot flash boot __boot_stock.img` | LK fastboot 可用 + 已解锁（`verifiedbootstate=orange`，`BOOT_CHAIN_ANALYSIS.md:33`） | 写 64 MiB boot 分区（sdc34），耗 10–20 s；写前必须重算 sha256 |
| R2 | `fastboot flash dtbo`（当前不改 dtbo，通常不需要） | 同上 | 仅在 dtbo 被改时启用 |
| R3（末选） | MiFlash / `SP_download_tool` + `MTK_AllInOne_DA`（BROM/EDL） | 授权账号/SLA，**可能清数据** | 风险最高，仅"砖机"兜底，本轮明确不碰 |
| R4 | recovery 分区 boot | recovery 分区/镜像存在 | **证据缺失**，不作为方案 |

## 2. Bootloader 非持久化启动（`fastboot boot`）核实

**结论：本机 LK 不支持 `fastboot boot`（结构性强证据）；"支持"一侧证据为零。最终确认仍需一次授权后的非破坏性实测。**

证据（全部来自 `__wsl\bootchain\lk.bin`，2,097,152 B，非 ELF）：
- E1 命令表无 `boot:`：对全镜像匹配 `^[a-z0-9_\-]+:$` 仅命中 `tls:`、`partition-type:`、`partition-size:`、`getvar:`、`flash:`、`erase:`、`download:`（LK 命令是 `{name, handler}` + 前缀匹配，故 `boot:` 缺失即无 handler）。`b'boot:'` 的 3 处命中（0x9acf4/0x9ad15/0x9ae18）全部是单词 `fastboot:` 的子串；`b'boot.img'` 全镜像 0 命中。
- E2 同表内既有 `download:`（0x9b0d0）/`flash:`（0x9afa0）/`erase:`/`continue`/`reboot-bootloader`/`reboot-recovery`/`reboot-fastboot`，以及完整 `oem` 列表（`lkmsg`/`lpmsg`/`p2u`/`cdms`/`dump_pllk_log`/`off-mode-charge`/`key`/`lks`/`unlock`/`lock`/`get_socid`/`scp_status`/`usb2jtag`/`mrdump`）——**列表中同样没有 `boot`/`oem boot`**。
- E3 旁证：`boot_linux_fdt` 符号（@0x99070）只说明 LK 内部有"用 fdt 启动 Linux"的函数，**不能**当作支持 `fastboot boot` 的证据（这正是禁止的"协议存在⇒支持"推定）。历史记录亦为零：`PROGRESS.md:392` 明确"未执行 `fastboot boot/flash`"；`docs/P0_BOOT_PACKAGING_PLAN.md:414` 标注 `SPECULATION`。
- E4 镜像形态约束：LK 只认 v2 + gzip（`BOOT_CHAIN_ANALYSIS.md:495-505`；`header_size=1660`、`page_size=2048`、`Image.gz`）。

残余不确定性：静态字符串不能覆盖运行期条件注册；结论按"**不支持（高置信）**"记录，不写成"绝对不可能"。

**授权后（另开窗口）才可执行的只读核实清单**（每条含副作用）：

| # | 命令 | 副作用评估 |
|---|---|---|
| 1 | `fastboot devices` | 只读；仅 USB 枚举，无写入 |
| 2 | `fastboot getvar all` | 只读；LK 返回变量表（`product`/`unlocked`/`secure`/`crc`/`battery-voltage` 等），无写 |
| 3 | `fastboot getvar unlocked` / `secure` / `variant` / `hw-revision` | 只读 |
| 4 | `fastboot oem lks` | 只读（LK 状态查询） |
| 5 | `fastboot oem lkmsg` | 只读导出 LK 日志；占一次 USB 传输 |
| 6 | `adb shell getprop ro.boot.vbmeta.device_state` 等 | 只读（需系统已启动） |
| 7 | `adb shell sha256sum /dev/block/sdc34 /dev/block/sdc32 /dev/block/sdc36` | 只读但**读满 67 MB 分区**，低电量勿用；不得并发写 |
| 8 | `fastboot boot __boot_stock.img`（用 stock 本体做能力探针） | 非持久化：不写分区；成功≈从 RAM 启动 stock 内核，失败返回 `unknown command`；**风险**：boot 过程 hang 住需硬重启 → 必须有 R1 预案与 Lead 授权 |
| 9 | `adb reboot bootloader` | **会重启手机**（本轮红线），仅授权后使用；不是写操作 |
| 10 | `fastboot oem unlock` / `fastboot flash *` | **禁止**（清数据/写分区），不列入本清单 |

## 3. 早期日志可观察性

| 途径 | 所需 CONFIG（本项目实测 `.config`） | DT 节点 / 参数 | 现状 | 结论 |
|---|---|---|---|---|
| UART0 `earlycon` | `SERIAL_EARLYCON=y:2728`、`SERIAL_8250_CONSOLE=y:2733`、`SERIAL_8250_MT6577=y:2744`（全具备） | `uart0` okay（`mt6785-begonia.dts:60-62`）+ `stdout-path="serial0:921600n8"`（`:50`）；**cmdline 需 `earlycon`**，当前 dts `bootargs` 无（`:49`） | 驱动侧就绪：`OF_EARLYCON_DECLARE(mtk8250,"mediatek,mt6577-uart",…)`（`8250_mtk.c:693`）；但 `early_mtk8250_setup()` 不设 `uartclk`（`:681-688`），`init_port()` 仅在 `uartclk` 非 0 时写分频（`8250_early.c:147-152`）⇒ **与波特率设置无关（不写分频），依赖 LK 已把 UART0 配成 921600** | **【需补】**（dts `bootargs` 末尾加 `earlycon`，重打包即可；不是配置缺失） |
| `ramoops` / pstore | `PSTORE=y:6343`、`PSTORE_CONSOLE=y:6354`、`PSTORE_PMSG=y:6355`、`PSTORE_RAM=y:6356`（全具备） | **不需要 DT 节点**：`ram.c:48` 模块参数 + `ramoops_register_dummy()`（`:918-958`，`postcore_initcall :978`）在 `mem_size!=0` 时用 `ramoops.*` 参数自建 platform device；LK 运行期注入 `ramoops.mem_address=0x4d010000 mem_size=0xe0000 pmsg_size=0x10000 console_size=0x40000`（真机 `cmdline_raw.txt`；boot.img 头 cmdline 与内嵌 DTB 均无此串 → 注入者是 LK） | 区域保护由 LK 注入的 `/reserved-memory/mblock-13-pstore`（`compatible="mediatek,pstore"`、`reg=<0 0x4D010000 0 0xE0000>`、`no-map`）承担；5.15 对 **所有** 带 `reg` 的 reserved-memory 子节点无条件 reserve/nomap（`drivers/of/fdt.c:634-651,500-536`），与是否有驱动无关 | **【已具备】**（0 改动）；真机 stock 侧已证明通道可读：`console-ramoops` 120,262 B + `pmsg-ramoops-0` 65,524 B（`stage/dev/pstore_ls.txt`） |
| `/proc/last_kmsg` | 4.14：`CONFIG_MTK_RAM_CONSOLE=y`（真机 config `:1840`）→ `/proc/last_kmsg` 由 `mtk_ram_console.c:867` 创建 | 5.15 无此驱动 | 5.15 `fs/`、`kernel/` 检索 `last_kmsg` **0 命中**（mainline 已删该接口） | **【不可能】**（需移植 vendor 驱动，P3-A 不做） |
| MTK dram console / `log_store` | 4.14：`MTK_DRAM_LOG_STORE=y`、ADDR `0x0011DF00`、SIZE `0x100`（config `:1972-1974`）；真机 DT 有 `/chosen/log_store`、`ram_console`、`mrdump,cblock` | 5.15 无 `log_store`/`dram_console` 驱动（find 0 命中） | preloader/LK 日志在 5.15 下**读不出来** | **【不可能】**（要 LK 日志只能用授权后的 `fastboot oem lkmsg`） |
| ATF log | 4.14：`CONFIG_MTK_ATF_LOGGER=y`（config `:1726`）+ `atf_logger.c` | 真机 DT 有 `/atf_logger` 与 `mblock-6-atf-log-reserved`(0xBFE00000+0x40000) | 5.15 无 atf_logger 驱动（find 0） | **【需补（高成本）】**：移植 4.14 `drivers/misc/mediatek/atf/atf_logger.c`，P3-A 不做 |
| AEE / iPanic | 4.14 `MTK_AEE_FEATURE/AED/IPANIC=y`（config `:1841-1844`） | — | 5.15 无 | **【不可能】**（同上） |

**"无 ADB ≠ 没启动" / "黑屏 ≠ 进内核"**：adb 需要 (a) USB gadget/UDC 驱动、(b) init 第二阶段拉起 adbd、(c) `/system`、`/vendor` 挂载成功；而本项目 `P3-B=NO_GO`（UFS host/PHY DT 缺失，`p2_gate.md:19-20,77`），5.15 **根本到不了挂载 `/system`**，即使内核完全健康也不会出现 adb。黑屏同理：显示/背光驱动未移植，Android UI 在 init 之后才点亮，内核早期无任何 fb 输出（真机 `fb.txt` 仅 16 B）。唯一有信息量的判据是 **串口 / pstore / LK 状态**（fastboot 是否还在、设备是否自动重启）。

## 4. P3-A 首次启动实验设计（仅设计，不执行）

**目标**：①确认 5.15 内核被 LK 装载并执行（解压成功、CPU 进入内核）；②打通早期日志（`earlycon` + pstore）；③观察 GIC/Timer/CPU 初始化顺序；④把"失败"定位到某一阶段（LK/解压/earlycon 前/驱动 probe）。

**最小测试范围**：v2 重打包镜像 = `Image.gz`（sha `e2ec3e29…`）+ 本树编译 dtb（`bootargs` 加 `earlycon`）+ **自定义最小 initramfs（busybox，不含 Android init/fstab）**；cmdline 沿用 stock 138 B；**不改 dtbo、不碰 vbmeta、不写任何分区**。理由：stock ramdisk 的 first-stage init 会挂 `/metadata`（fstab 标 `formattable`）与 `/userdata`（`fileencryption`，`BOOT_CHAIN_ANALYSIS.md:275-276`），自定义 ramdisk 可保证 `/data` 全程零挂载。

**预期现象分层**：

| 阶段 | 预期现象 | 判据 |
|---|---|---|
| P0 LK 装载/校验 | fastboot 返回错误，或设备复位回 fastboot | 无内核日志 |
| P1 解压 + 早期内核 | earlycon 出现 `Booting Linux on physical CPU`/`Machine model`/内存打印 | 串口或 pstore |
| P2 GIC/Timer/CPU | `GICv3`/`arch_timer`/`smp: Brought up N CPUs` | 同上 |
| P3 失败点 | 打印停在某驱动 probe，最后一行即证据 | pstore 有尾部记录 |

**证据收集**：UART 921600 8N1 全量落盘（若硬件可得）+ 每次实验后重启进 stock 系统 `cat /sys/fs/pstore/console-ramoops-0` 并记录 sha256/长度/时间戳 + `fastboot oem lkmsg`（LK 侧）+ `fastboot getvar all` + 实验镜像 sha256/实验时间/结果分类。

**失败退出条件（任一触发即停）**：3 次重启内无法回到 fastboot/系统；pstore 与串口均无输出且 fastboot 不可用；`/data` 出现异常；单次窗口 >30 min 无新信息。

**恢复方案**：R1 音量下+电源进 fastboot → 校验 sha256 → `fastboot flash boot __boot_stock.img`；R2 若 fastboot 不可用 → 授权后用 MiFlash/SP_download_tool + DA；R3 记录砖机状态立即上报，**禁止**自行 EDL 解锁。

**红线清单**：不 flash 除 boot 外的任何分区；不写 userdata/metadata/persist/nvdata/system/vendor；不改 bootloader/lock/AVB；不 `fastboot oem unlock|lock`；不刷未校验镜像；不在电量 <50% 或 USB 不稳时实验；不并行操作。

## 5. 连接可靠性 / 用户数据保护（只写方案）

- **连接**：原装线直连主板后置 USB2 口、禁用 USB 选择性暂停、`adb devices` 连续 3 次稳定且固定 `-s pnq47xf6899t4huc`；fastboot 模式以 `fastboot devices` 出现为准；不用 hub；当前实测 `adb devices` 为空（设备未接，Windows adb daemon 已起，纯主机侧）。
- **会被触及的分区**：仅 `fastboot boot` 时 **0 个**（纯 RAM）；若必须写，仅 `boot`（sdc34，67,108,864 B）。绝不触及 `userdata(sdc46)`、`metadata(sdc9)`、`persist(sdc10)`、`nvdata(sdc8)`、`system(sdc40)`、`vendor(sdc39)`、`dtbo(sdc36)`、`vbmeta(sdc6)`、`lk(sdc32)`（映射见 `BOOT_CHAIN_ANALYSIS.md:317`）。
- **备份清单**（已有）：boot/dtbo/lk/lk2/running_fdt.dtb/stock config/`proc_partitions.txt`；`vbmeta_head.bin` 仅 64 KiB 头部（`0674267c9ee799a27ead01e35546889ae41726c847e81d84afc5e8573dec9643`）→ **需补 vbmeta 全量 8 MiB dump（授权后只读）**；by-name 52 条完整列表同样待补。
- **用户数据保护**：最小 ramdisk 不挂 `/data`；不做 metadata 格式化；实验前后各查一次 `/data` 可用性；禁 `fastboot -w`/wipe；stock boot 镜像在 D 盘与交付目录各留一份并校验 sha256。

## 6. 证据缺失与未决项

1. `fastboot boot` 最终能力：静态证据判"不支持"，仍需一次授权实测（用 stock 镜像做探针）。
2. UART 焊盘是否引出：本机仅蓝牙 COM 口、无 USB-UART 适配器（`Win32_SerialPort` 实测）→ **硬件缺口**，P3-A 不能把串口当唯一通道。
3. recovery 分区存在性与可写性：52 条 by-name 未全量落盘 → 证据缺失。
4. 5.15 在 LK 装载阶段是否受镜像尺寸/解压限制：未实测。
5. ramoops 在 5.15 的实际注册与回读：依赖 LK 注入，未实测（设计上应可用）。
