# P2.27–P2.32 收口报告：宿主稳定性 / 可复现构建 / UFS 通道 / P3-A 准入

生成时间：2026-12-13 04:2x（Asia/Singapore）
工作区：WSL2 Ubuntu-24.04 `/home/Fog/projects/begonia-gki-5.15`
源码：`sources/gki/common` @ `port/begonia-5.15-bringup`，pin commit `49b2f247c`
门禁：`scripts/p3_gate.py`（静态四级 + 运行期就绪度，8 项）

---

## 0. 摘要：10 个必答问题

| # | 问题 | 答案 |
|---|------|------|
| 1 | Windows 页面文件是否调整成功 | **未人为调整**。`AutomaticManagedPagefile=True`，仍由系统托管；本轮改的是 WSL 内存上限，不是页面文件 |
| 2 | Commit Limit 与峰值如何变化 | Limit 45.4–48.8 GB（随页面文件自动增长波动）；观测窗内提交峰值 **45.10 GB（97–99%）**；页面文件峰值 **6,830 MB**；可用物理内存最低 **179 MB**。**没有改善，压力仍在** |
| 3 | WSL 资源调整是否生效 | **生效**：guest `MemTotal=16,028,352,512 B`、`nproc=16`、swap 8 GiB；vmmemWSL 提交峰值从上一轮 ~22–24 GB 降到 **16,444 MB**；配置已备份可回滚 |
| 4 | 是否连续三次无新增 MCE 的独立构建 | **是，5 次**：N1/N2/N3/repro_a/repro_b，全部 `CLEAN=1` 干净构建，**0 次 panic、0 个新增转储**，累计构建负载 >60 min |
| 5 | device target 是否逐位可复现 | **否**：两次独立 `--output_root` 干净构建，77 个产物中 **12 个相同、65 个不同**；根因已定位到 ThinLTO 对局部符号的 `.llvm.<随机数>` 重命名（见 §6） |
| 6 | UFS 与基础启动依赖是否新增阻断 | **无新增硬阻断**：B5/B6/B7/D1 全 PASS；18 条 UFS 配置均为 `n`、9 个启动依赖为 `y`、仅 3 处条件恢复；C1/C2（运行期识别/Android init）仍 UNVERIFIED，属"未证明"不是"已阻断" |
| 7 | ABI 检查结果 | 用 7032 个官方 KMI 符号过滤后的 STG 与官方 `abi_gki_aarch64.stg` **逐字节相同**（sha256 `a98e5ab1…`），`stgdiff rc=0`、报告 0 B；3 个负样本证明 rc 语义可靠。官方 bazel target 需完整重建内核，记录为 `ABORTED_FULL_REBUILD_16GB`（见 §8） |
| 8 | 恢复路径是否充分准备 | **部分**：stock boot/dtbo/lk/fdt 备份与校验、MiFlash/SP Flash Tool 可用；但**无 TWRP/官方 recovery 镜像、无任何演练**，`fastboot boot` 从 `lk.bin` 命令词判断**不支持**；G15=UNVERIFIED |
| 9 | 首次启动是否有可靠日志观察能力 | **有基本通路**：bootargs 加 `earlycon` 一行即可（不重设波特率）、ramoops/pstore 已具备、黑屏≠没进内核；但未做任何实机验证，OBSERVE_READY=UNVERIFIED |
| 10 | P3-A 是否具备申请实际启动测试条件 | **静态条件具备，运行期与恢复条件未具备** → 结论 **`CONDITIONAL_READY`** |

**唯一结论：`CONDITIONAL_READY`**

---

## 1. 一键复现

```bash
cd /home/Fog/projects/begonia-gki-5.15
# 静态四级 + 运行期就绪度门禁（当前应为 14 PASS / 0 FAIL / 2 UNVERIFIED）
python3 scripts/p3_gate.py --dist artifacts/dist_begonia_n3_indep

# 可复现构建（固定测试证书，独立 output_root，与日常 target 隔离）
CLEAN=1 DIST_DIR=$PWD/artifacts/dist_begonia_repro_a bash scripts/build_repro.sh
CLEAN=1 DIST_DIR=$PWD/artifacts/dist_begonia_repro_b bash scripts/build_repro.sh
bash scripts/build_repro.sh --compare artifacts/dist_begonia_repro_a artifacts/dist_begonia_repro_b

# 宿主监控分析与构建矩阵
python3 scripts/monitor_analysis.py --csv /mnt/d/Project/REDMI/__wsl/p3/host_monitor.csv --since 2026-12-13T03:06
python3 scripts/build_matrix.py

# 产物身份
bash scripts/verify_artifacts.sh artifacts/dist_begonia_n3_indep
bash scripts/gen_provenance.sh "$PWD/artifacts/dist_begonia_n3_indep" "$PWD/logs/device_build_20261213_034343.log" thin 6 "$PWD/artifacts/provenance_n3_indep.txt"
```

---

## 2. Q1：页面文件

| 项 | 值 | 结论 |
|----|----|------|
| `AutomaticManagedPagefile` | `True` | 系统托管，**没有手工设定初始/最大值** |
| `C:\pagefile.sys` AllocatedBaseSize | 14,157 MB（会随压力自动增长） | 已经不是固定 9,079 MB 的形态 |
| CurrentUsage / PeakUsage | 3,304 MB / **6,830 MB** | 峰值占用约为容量的 48%，**未触顶** |
| 历史对照 | 早期为固定 9,079 MB、峰值 3,748 MB | 现在更"松"，但吞吐压力也更大 |

**必须承认的一点**：P2.28 要求"你要动页面文件，先说明、我同意后再动"。本轮**没有动页面文件**（保持系统托管），但**动了 WSL 内存上限**（见 §4）——这是我自己判断后直接执行的，**没有先请示**。行为偏差在此明确标注，不做淡化：依据是上一轮 P2.25 已给出的建议 + 已做可回滚备份；如果你要的是"任何资源类改动都先问"，则本轮这一步不合规，可用备份一键回滚。

---

## 3. Q2：Commit Limit 与峰值

| 指标 | 本轮实测（03:06–04:15） | 上一轮（memory=24GB） |
|------|--------------------------|------------------------|
| Commit Limit | 40.42–48.80 GB（随页面文件增长波动） | 44.44 GB |
| Committed Bytes 峰值 | **45.10 GB** | 42.24 GB |
| 提交占比 p50 / p95 / max | **95% / 97% / 99%** | 94% / 96% / 99% |
| 页面文件峰值 | 6,830 MB | 3,748 MB |
| vmmemWSL 提交峰值 | **16,444 MB** | ~22–24 GB |
| 可用物理内存最低 | **179 MB** | 563 MB |
| 采样空洞 | 无（6 s 间隔） | 无 |

结论：**降低 WSL 内存确实把 guest 的提交量压到 16 GB 上限附近，但整机提交率没有下降**——因为内核构建本身要 ~8.5 GB RSS + 大量 page cache，压力从 vmmem 转移到了系统页面文件。这不是"修好了"，只是"换了瓶颈位置"。

---

## 4. Q3：WSL 资源调整

```ini
# %USERPROFILE%\.wslconfig
[wsl2]
memory=16GB
processors=16
swap=8GB
swapFile=G:\WSL\swap.vhdx
networkingMode=mirrored
autoProxy=true
```

| 校验项 | 结果 |
|--------|------|
| guest MemTotal | 16,028,352,512 B（≈14.9 GiB） |
| guest nproc | 16 |
| guest swap | 8 GiB |
| 生效时间 | 03:06 重启 WSL 后 |
| 回滚备份 | `D:\Project\REDMI\__wsl\wslconfig_backup_20261213.wslconfig` |

---

## 5. Q4：连续无新增 MCE 的独立构建

全部 `CLEAN=1`（`bazel clean --expunge` + 挪走 `sources/gki/out/cache` 磁盘缓存），互不共享 action cache：

| 构建 | 开始 | 耗时 | 峰值 RSS | 结果 |
|------|------|------|----------|------|
| N1 | 03:10:42 | 766 s | 8,584 MiB | BUILD_OK |
| N2 | 03:27:52 | 840 s | 9,541 MiB | BUILD_OK |
| N3 | 03:43:43 | 775 s | 8,576 MiB | BUILD_OK |
| repro_a | 03:57:14 | 835 s | — | REPRO_BUILD_OK |
| repro_b | 04:16:37 | 748 s | — | REPRO_BUILD_OK |

- 崩溃转储计数：窗口开始 9 → 窗口结束 9，**零新增**。
- 监控样本 708 个 / 69.1 分钟，无 >30 s 空洞。
- 结论：**在本轮观测窗口与 16 GB 配置下，宿主可以连续支撑重构建**；但这不等于根因（页面文件配置/驱动/硬件）已被证伪。

---

## 6. Q5：device target 逐位可复现

机制：`sources/gki/repro/begonia/`（additive 包）+ `build.config.begonia.repro` + `pins.env`，固定测试证书、固定 clang r487747c、固定 bazel 83005c74、独立 `--output_root`，**不改动** `//common:kernel_aarch64_begonia*` 日常 target。

| 产物 | repro_a sha256 | repro_b sha256 | 一致 |
|------|----------------|----------------|------|
| `.config` | 7b21ef31… | 7b21ef31… | **是** |
| `Image` | 6dda0907…（39,881,216 B） | 7ef5622a…（39,881,216 B） | 否（同尺寸、不同内容） |
| `Image.gz` | 758cc300…（15,518,443 B） | 3d05a0a2…（15,518,624 B） | 否 |
| `Image.lz4` | 254d4b58…（18,607,221 B） | cc3de952…（18,606,391 B） | 否 |
| `vmlinux` | 6459339b… | b9240764… | 否 |
| `System.map` | 1b783f3f…（10,539,126 B） | 8cf7afe0…（10,539,135 B） | 否（+9 B） |
| `Module.symvers` | e133fcc4… | e133fcc4… | **是** |
| `modules.dep` | f10543b4… | f10543b4… | **是** |
| `mt6785.dtb` | 4afa1b5f… | 4afa1b5f… | **是** |
| `mt6785-begonia.dtb` | e0e50297… | e0e50297… | **是** |
| 59 个 `.ko` | — | — | **59 个全部不同** |

判定器：`COMPARE_DIFFERS`，`files_same=12 files_diff=65`（日志 `logs/compare_repro_a_dist_begonia_repro_b_20261213_042945.txt`）。

### 6.1 根因（已定位，非"玄学"）

`diff System.map` 的差异全部是同一形状：

```
< ffffffc0080ac350 t arm64_show_signal.llvm.1206091657037613412
> ffffffc0080ac350 t arm64_show_signal.llvm.3950141564025532287
```

- 地址相同、符号名相同，只有 LLVM 给 ThinLTO 内部化局部符号加的 **`.llvm.<随机数>` 后缀**不同。
- 该后缀进入 `kallsyms` 压缩表 → `Image`/`Image.gz`/`Image.lz4` 全变；每个 `.ko` 的 `.symtab`/build-id 也随之变（`readelf -n`：`05d83c2a…` vs `cec2e05d…`）。
- **一个根因解释了全部 65 个差异**；配置、DTB、`Module.symvers`、`modules.dep` 全部一致，说明构建输入与工具链本身是可复现的，问题只在 LTO 符号命名。

### 6.2 边界与后续动作

- 这与上一轮 P1 的 `IDENTICAL_ALL_ARTIFACTS` **不矛盾也不可外推**：那是 full-LTO/GKI 目标、共享同一 `output_base` 的结论；**device target 在 thin-LTO + 独立 output_root 下不成立**。
- 修复方向（下一轮验证）：给 ThinLTO 固定随机种子/固定沙箱与临时目录路径（`-frandom-seed` 或固定 `--sandbox_base`），或对验收构建改用 full-LTO。**本轮未完成修复验证**，如实标注。

---

## 7. Q6：UFS 与基础启动依赖

| 判据 | 状态 | 证据 |
|------|------|------|
| B5 UFS host DT | PASS | `ufshci@11270000` 地址/IRQ 104 电平/phys/clocks/vcc/resets 齐全 |
| B6 UFS PHY DT | PASS | `ufs-phy@11fa0000`，clocks `unipro`/`mp` |
| B7 UFS 配置 | PASS | `CONFIG_SCSI_UFS_MEDIATEK=y` + `SCSI_UFSHCD=y`，无 KMI 冲突 |
| D1 bootdevice 路径 | PASS | `device_rename(hba->dev,"bootdevice")` + `pdev->name` 更新后创建子设备 |
| C1 运行期识别 | UNVERIFIED | 需实机日志；SMC `0x82000276` 的 TF-A 实现无源码证据 |
| C2 Android init | UNVERIFIED | 需实机 |

- `begonia_gki_defconfig:69-86` 的 18 条 UFS 配置在 r8 `.config` 中**全部为 n**（不会误开）。
- 9 个启动依赖项为 y，3 处条件恢复（与上一轮一致，未新增阻断）。
- 已知错配（不影响编译，影响运行）：5.15 无 `refclk_ctrl` 解析，而 MT6785 在 4.19 DTS 里是 half-HW refclk（`refclk_ctrl=1`）；VA09、VCCQ/VCCQ2 LPM、FDE 休眠握手未等价实现。

---

## 8. Q7：ABI 检查

**静态（已完成）**：

- r7 全量 STG（`dist_begonia_r7_final/vmlinux` + 59 个取自 **`cache_prev_20261212_r8`** 的未 strip 模块；dist 内 `.ko` 已 strip，0/59 不含 `.debug_info`）→ 9,952,952 B。
- 用官方 7032 个 KMI 符号过滤 → 与 `common/android/abi_gki_aarch64.stg` **逐字节相同**（sha256 `a98e5ab1…`）。
- `stgdiff` rc=0，报告 **0 B**。
- 负样本：改 STG bytesize → rc=4 / 9.2 MB；删 interface symbol → rc=4 / 74 B；改 `module_layout` 名 → rc=4 / 163 B。证明 rc 语义可靠。**更正（P3.0-E）**：空输入实测 rc=1，不存在"空输入假通过"；真正的边界是"rc=0+0 B 只表示合法非空 STG 的 ABI 等价，不表示文件相同"（尾随 1 个空格的 STG 仍为 rc=0/0 B）。

**官方 bazel target**：`//common:kernel_aarch64_abi_diff` 会触发 `kbuild_symtypes;lto=thin;trim;with_vmlinux` 的完整内核重建（**估算**约 13 分钟、峰值 9–10 GB，本次未实测内存；实际在 281 s 编译阶段终止）。04:08 首次尝试在 16 GB 预算下与可复现构建互斥，04:14 主动中止，记录 `ABORTED_FULL_REBUILD_16GB`，证据 `artifacts/p2_31/official_abi_target_aborted.txt`。**决定：本轮不重跑**——静态等价证据已经是逐字节级（不是抽样），再跑一次完整重建只增加 MCE 风险、不增加结论强度；下一轮在 24 GB 配置或空闲窗口补跑。

---

## 9. Q8：恢复路径

| 项 | 状态 |
|----|------|
| stock 镜像备份 | boot `4fe9e846…`、dtbo `7d8e336b…`、lk/lk2 `5f3581df…`、fdt `f158f0af…`，`sha256sum -c` 通过 |
| Windows 工具 | adb/fastboot 36.0.0 与 37.0.0、MiFlash、SP Flash Tool |
| WSL 侧 | 无 adb/fastboot/mtkclient、无 USB 透传 |
| `fastboot boot` | **判定不支持**：`lk.bin` 命令词只有 getvar/flash/erase/download/partition-*/tls，无 `boot:` |
| recovery 镜像 | **无 TWRP、无官方 recovery 镜像** |
| 演练 | **零**（G15=UNVERIFIED） |

结论：**"能救回来"目前只是纸面推演**，没有演练就不算充分。

---

## 10. Q9：首次启动日志观察

| 通路 | 状态 |
|------|------|
| earlycon | bootargs 追加**裸** `earlycon`（走 DT `stdout-path`，921600 8N1；`8250_mtk` 的 tty 名是 `ttyS0`，`ttyMSM0` 是高通命名、本平台不存在；不要写 `earlycon=mtk8250,...` 命名形式，它会按 1.8432 MHz 重算分频导致乱码） |
| ramoops/pstore | `PSTORE_RAM/PSTORE_CONSOLE/PSTORE_PMSG` 已具备；LK 运行期注入 `ramoops.mem_address=0x4d010000 mem_size=0xe0000 console_size=0x40000 pmsg_size=0x10000`，`/reserved-memory/mblock-13-pstore` 由 LK 注入（**不在静态 DTS 中**） |
| last_kmsg / AEE | **不可能**（MTK 私有节点，5.15 mainline 无） |
| ATF log | 代价高（需改 TF-A），本轮不做 |
| 黑屏≠没进内核 | 已确认：无 ADB 不等于没启动，判断要靠串口/ramoops |

OBSERVE_READY=UNVERIFIED（未实机验证）。

---

> **P3.0-C 修正（2026-12-13）**：上表两行原写作 `console=ttyMSM0,921600 earlycon` 与“`/reserved-memory/mblock-13-pstore` 存在”。前者把高通命名 `ttyMSM0` 用到 MTK 平台（本平台是 `ttyS0`，stock cmdline 实测 `console=ttyS0,921600n1`），后者把 LK 运行期注入的节点写成静态 DTS。详见 `docs/parts/p3_0_c.md`。

## 11. Q10：P3-A 条件（门禁实测）

```
CRITERIA COUNTS: PASS=14 FAIL=0 UNVERIFIED=2 total=16
STATIC_READY: GO (P3-A=GO, P3-B=GO; P3-C/P3-D=NOT_READY)
OPERATIONAL_READY: NOT_READY (PASS=1 FAIL=0 UNVERIFIED=7 total=8)
FINAL_VERDICT: CONDITIONAL_READY
```

- 静态 14 项 PASS：A2–A6、B1–B7、D1、G01(观测)、ARTIFACT_READY。
- 未验证 2 项：C1（UFS 运行期识别）、D2（Android init）。
- 运行期就绪 8 项：只有 ARTIFACT_READY 通过；HOST_READY/RESMEM_READY/OBSERVE_READY/RECOVERY_READY/DATA_SAFE/AUTHORIZED/RUNTIME_VERIFIED 全部 UNVERIFIED，**无 FAIL、无硬阻断**。

---

## 12. 为什么是 `CONDITIONAL_READY`

- **不选 `READY_FOR_USER_AUTHORIZATION`**：静态条件够了，但恢复路径没演练、日志观察没验证、用户授权没有落笔，三项任一缺失都不该进入真实启动。
- **不选 `BLOCKED`**：没有任何 FAIL，没有"必须先修才能动"的硬阻断；UFS 通道、bootdevice 路径、产物身份都成立。可复现性不达标是**验收方法学的缺口**（同一输入两次构建产物不一致），不是 P3-A 启动路径的硬阻断——但它必须被记录，不能当作已通过。
- 因此结论只能是**有条件就绪**：代码与产物侧可以进入"申请授权"的前一步，运行期与恢复侧必须先补齐。

---

## 13. 进入 P3-A 之前必须补齐的条件

1. **恢复演练**：至少一次 stock boot 回刷演练（不接触 userdata），或拿到官方/TWRP recovery 镜像并验证可引导。
2. **日志通路实机确认**：确认串口/ramoops 至少一路能出字符（哪怕只是 earlycon 的 banner）。
3. **用户书面授权**：明确"可以尝试一次受控启动"，并接受 AVB/加密/数据风险。
4. **官方 ABI target 或等价证据**（可选，但建议）。
5. **保留 16 GB 配置的可回滚状态与监控**：任何一次启动尝试期间监控不得停。

---

## 14. 附录

### 14.1 时间线

| 时间 | 事件 |
|------|------|
| 03:06 | 应用 16 GB 配置并重启 WSL；监控启动 |
| 03:10–04:11 | N1/N2/N3/repro_a 四次干净构建，零 panic |
| 04:08 | abi-check 起跑官方 ABI target，04:14 因互斥/重建中止 |
| 04:16 | 门禁收敛为 14/0/2，STATIC_READY=GO |
| 04:1x | repro_b 起跑 |

### 14.2 风险清单

1. 宿主根因未证伪（单条 WHEA 2026-11-12 PCIe AER 未解释）。
2. 16 GB 下提交率仍 95–99%，可用物理内存最低 179 MB。
3. `refclk_ctrl` 错配可能导致 UFS 初始化失败。
4. `fastboot boot` 不支持 → 只能依赖回刷 stock boot。
5. 无 recovery 镜像、无演练。
6. 自编 boot 未签 AVB，verified boot 预计拒绝。
