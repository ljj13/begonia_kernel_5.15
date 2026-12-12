# P2.25 P3 准入判据（begonia / MT6785 / Linux 5.15）

脚本：`scripts/p3_gate.py`；本次实测日志：`logs/p3_gate_20261212_2200.log` / `.json`。
判据日期：2026-12-12。所有结论仅代表**离线静态证据**，不冒充实机运行验证。

## 1. 铁律

- `UNVERIFIED` 永远不计 PASS；需要上机才能确认的项（运行时识别、驱动绑定、分区可见性）只能是 `unverified`。
- DTB round-trip、符号存在、compatible 匹配、静态配置检查都**不是**硬件运行验证。
- 结构缺失/与本轮证据矛盾判 `fail`；有确定性证据判 `pass`；不能因为“代码写了”就判 `pass`。
- 任一级不是 GO，整体即 `P3 OVERALL: NO-GO`；输出末尾固定 `VERDICT: P3-A=… P3-B=… P3-C=… P3-D=…`。
- 16 项计数只统计 `criteria`；`auxiliary` 单列，不计入 16，也绝不渲染成 PASS。

## 2. 四级定义与判据

| 级别 | 目标 | GO 条件 | 非 GO 口径 |
|---|---|---|---|
| P3-A | 最早期内核执行与可观察日志（buildable） | A1–A6 全 pass | 有 fail=NO_GO；仅 unverified=NOT_READY |
| P3-B | SoC 基础驱动 + UFS host/PHY 静态就绪（bringup-ready） | B1–B7 全 pass | B5–B7 缺 DT/配置即 NO_GO |
| P3-C | 目标内核实际识别 UFS 系统存储（storage/runtime） | C1 pass，且 P3-B=GO | C1 需上机=NOT_READY；B 非 GO 也阻断 |
| P3-D | Android init 与 platform/bootdevice 分区挂载（first-stage-boot） | D1、D2 全 pass，且 P3-C=GO | D1 结构矛盾=NO_GO；D2 无实机日志=NOT_READY |

逐级阻断：前级非 GO 时，后级即使自身通过也不能判 GO（`build_levels()` 追加“前置 … 不能判 GO”阻断项）。

## 3. 16 项 criteria（A1–A6 / B1–B7 / C1 / D1–D2）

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

## 4. 存储探测（数据驱动，禁止硬编码 mmc0）

`probe_storage()` 汇总以下来源，每项写入 `storage.topology.evidence`：

- `arch/arm64/boot/dts/mediatek/mt6785*.dts*` 的 `ufshci`/`ufs_mphy`/`sdhci`/`msdc` 节点与 `status`；
- 内核 cmdline 的 `bootdevice=`、`androidboot.boot_devices=`；
- stock 串口/ramoops 的 `ufshcd`、`mmc`、SCSI 磁盘枚举；
- `/sys/module`、`/proc/interrupts`、`/proc/mounts`、`/sys/class/mmc_host`；
- fstab 的 `platform/bootdevice/by-name/boot` 来源；
- `by-name/boot -> sdc34` 及 stock boot sha256 对照。

判定规则：UFS 票数 `>=5` 且领先 EMMC `>=3` → `UFS`；EMMC 对称；否则 `UNKNOWN`。**证据不足必须 UNKNOWN，绝不默认 eMMC。**
本次实测：`primary=UFS votes={'UFS': 15, 'EMMC': 0}`。关键证据：cmdline 同时列 `11230000.mmc`/`11270000.ufshci`；stock `ufshcd bootdevice` 与 sdc；`/dev/block/sdc9/11/12` 挂载；`boot -> sdc34`；`mmc0` 挂在 `externdevice`（外置 SD），`mmcblk0boot0/1 -> sda/sdb` 只是 UFS boot LUN 别名；`mt6785.dtsi:567` 的 `mmc@11230000` 是 MSDC0 候选且 `:586 status="disabled"`，不能当系统存储。

## 5. 与旧版差异

- 旧版固定 `artifacts/dist_begonia` 并把 `mmc0` 当系统存储；新版数据驱动拓扑，UFS 时检查 host/PHY/依赖，eMMC 时检查 MSDC，UNKNOWN 时 C 级 NOT_READY。
- 旧版 16 项是平铺检查；新版拆成 A/B/C/D 四级 + 16 项 criteria，旧 G 检查映射为 evidence；G01/G10/G14/G15/G16 降为 auxiliary。
- 旧版 `G08`（mmc0 预设）不再作为判据，降为 support 证据（`[support:FAIL]`，不阻断），替换为 B5/B6/B7+C1。旧检查 O05/O06/O07/O10/O11/O12/O13/O14、G02 也以 support 保留；JSON 有 `checks`/`supporting_checks`，均不计 16 项。
- 新增 `--level`、`--json`、`--expect`、`--no-write`；`--json` 分 `criteria`/`auxiliary`/`counts`/`all_counts`；退出码：整体 GO=0，NO-GO=1，expect 不匹配=2。
- 默认选**最新且可溯源**的正式 dist；r4/r5_indep 是并发独立构建、无 provenance，列入 `ignored_newer`，不静默采信。强制 `--dist artifacts/dist_begonia_r5_indep` 时 A1/A5 会降为 unverified（实测 8/4/4），而不是伪装 PASS。

## 6. 本次实测输出（关键行）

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

## 7. 仍为 UNVERIFIED 的项

- **C1**：需要目标内核 `/sys/class/scsi_host/*/proc_name=ufshcd`、`/sys/bus/platform/drivers/ufshcd*` 绑定、`/proc/partitions` 出现 sda/sdb/sdc、`by-name/boot -> sdc34` 首 8 字节 `ANDROID!`；stock 日志只证明硬件可用。
- **D2**：需要本内核启动到 Android init、解析 fstab 并挂载 `/system` `/vendor` `/data` 的串口/dmesg 证据；当前无。
- **G10**：reserved-memory 静态表不能证明与 kernel/DTB 不冲突，需实机 memblock/dmesg。
- **G14**：自编 boot 未重签，AVB footer/vbmeta 校验会失败；未实机验证。
- **G15**：stock boot 备份、fastboot/串口恢复路径未演练。
- **G16**：userdata 格式化/加密/首次启动策略未验证。

## 8. 复现

```bash
cd /home/Fog/projects/begonia-gki-5.15
python3 -m py_compile scripts/p3_gate.py
python3 scripts/p3_gate.py --level P3-B --json --no-write
python3 scripts/p3_gate.py --expect PASS=10,FAIL=4,UNVERIFIED=2 \
  --out logs/p3_gate_20261212_2200.log --json-out logs/p3_gate_20261212_2200.json
```

写入范围：本文件、`scripts/p3_gate.py`、`logs/p3_gate_*`；未改 `sources/`、`docs/P2_REPORT.md`、`docs/PROGRESS.md`。

## P2.25-A 本轮修订与最终实跑（补充，2026-12-12 22:5x）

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
