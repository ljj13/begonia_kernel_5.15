# P3.0 首次启动准备报告

- **版本**：2026-12-13
- **工程位置**：`/home/Fog/projects/begonia-gki-5.15`（WSL，Ubuntu 24.04）；Windows 交付目录 `D:\Project\REDMI\__gki_deliver`
- **GitHub**：`https://github.com/ljj13/begonia_kernel_5.15`，分支 `port/begonia-5.15-bringup`
- **上一冻结点**：tag `p2-closure-20261213`（不修改）；本轮 HEAD 起点 `2a77112`
- **内核树**：`sources/gki/common` @ `49b2f247c4262620e65480eb2ee826ad552da50b`（`port/begonia-5.15-bringup`，工作树 clean，0 dirty；基于 `android14-5.15-2026-10_r1` 的 10 个移植提交）
- **阶段声明**：本轮为 **P3.0（首次启动准备）**，只做离线验证、只读检查、方案评估与 CI 建设；**未刷写设备、未启动实验内核、未改 bootloader/AVB/安全世界**。

---

## 0. 本轮范围与判定边界

| 线 | 主题 | 本轮产出 | 结论等级 |
|---|---|---|---|
| A | 首次启动恢复能力与启动兼容性 | `docs/parts/p3_0_a.md` + evidence | **UNVERIFIED**（工具具备、零演练） |
| B | 实验镜像身份与结构复核 | `docs/parts/p3_0_b.md` + v2 镜像 | v1 **FAIL**；v2 **PASS**（仅离线结构） |
| C | 最早期日志与诊断 | `docs/parts/p3_0_c.md` | **UNVERIFIED**（UART/pstore 未实机） |
| D | ThinLTO `.llvm.<n>` 可复现性纠偏 | `docs/parts/p3_0_d.md` + evidence | 机制已定；整树修复 **NOT_APPLIED** |
| E | ABI 证据链一致性 | `docs/parts/p3_0_e.md` + evidence | 静态**一致**；官方 target **ABORTED** |
| F | GitHub Actions 完整内核构建 | `.github/workflows/*` + 运行记录 | **PASS**（run `49059011152` success，752 s） |

判定规则（沿用上一轮）：只有**看到证据**才可写 PASS/STABLE；"工具存在""命令字符串存在""配置项存在"均不作为通过依据；任何未验证项显式标 `UNVERIFIED`。

---

## 1. P3-A：首次启动恢复能力与启动兼容性

### 1.1 设备与恢复工具现状

| 项 | 事实 | 证据 |
|---|---|---|
| 系统 | SuzaKu OS `OS3.0.305.0.WPLCNXM`（第三方 Android 16，内核 4.14） | `docs/parts/p0_5.md`、`BOOT_CHAIN_ANALYSIS.md:40-43` |
| 解锁状态 | 已解锁（`orange state`） | 用户提供截图；`P2_CLOSURE_REPORT.md` §9 |
| 当前 boot 分区镜像 | `__boot_stock.img`，sha256 `4fe9e846…`，与当前 `sdc34` 同 hash | 注入 A/B 复算 |
| 该镜像性质 | **不是 OEM 原厂 boot**，是第三方 ROM 已改过的 boot；其 AVB 期望 `d1922a04…` vs 复算 `974250a3…` mismatch | A 线 §2 |
| 已备份 | boot(4fe9e846…)、dtbo(7d8e336b…)、lk(5f3581df…)、fdt(f158f0af…) 哈希全部复算一致 | A 线 §3 |
| 备份缺口 | `vbmeta_head` 仅 64 KiB；**无 userdata/persist/nvdata 备份**；无 recovery 镜像 | A 线 §3 |
| Windows 工具 | adb/fastboot 36.0.0/37.0.0、MiFlash、SP Flash Tool 均在 | 工具存在性检查 |
| 官方回退包 | 仅 `V12.5.8.0`（Android 11）可用且需用户自行下载；**无官方 Android 16 包** | A 线 §5 |

### 1.2 非持久化启动途径（上一轮结论已纠正）

上一轮"设备 LK 不支持 `fastboot boot`"的结论**方法错误**：当时按冒号串 `boot:` 检索，而 LK 注册名是字面 `"boot"`（`fastboot.c:509-519`）。设备 LK 中确有唯一 handler 串 `cmd_boot,boot_hdr = NULL`（0x105b14）与 `flashing unlock`（0x9b16c），`cmd_boot` 直接调用 `boot_linux`、不写分区。

但**不能因此认定该途径可用**：参考实现（begonia-dev_14.0）的 `cmd_boot` 在 fastboot 路径**没有设置** `g_is_64bit_kernel`（默认 0；该标志只在 `bldr_load_dtb` 里经 `platform_parse_bootopt` 置 1），arm64 镜像会走 32 位分支，**大概率失败或 hang**。设备 LK 是否打补丁无证据。

→ **`BOOT_PATH_READY=UNVERIFIED`**：`fastboot boot` 只是"可能存在的非持久化探针"，不是已证实的恢复通路。

### 1.3 恢复等级与阻断项

- 恢复等级：**tool-present（工具具备）**，不写 `READY`。`RECOVERY_READY / DATA_SAFE / OBSERVE_READY / BOOT_PATH_READY` 四项全部 `UNVERIFIED`。
- 唯一现实回退：`fastboot flash boot __boot_stock.img`（只写 sdc34、**持久化**、有条件恢复）。
- 阻断项：
  - **B1** 恢复动作未演练（零次）；
  - **B2** 非持久化启动路径未证实（见 §1.2）；
  - **B3** 无真正 OEM 回退件（现存 boot 本身是第三方改版）；
  - **B4** 备份不完整（无 userdata/persist/nvdata）；
  - **B5** EDL/SP Flash 需 scatter/授权且可能清数据，不可作为常规路径；
  - **B6** UART/pstore 未实机验证（见 §3）；
  - **B7** **禁止回锁**（回锁即拒 boot/AVB 校验）。

---

## 2. P3-A 实验镜像复核

### 2.1 旧 P3-A 镜像：结构 FAIL

| 项 | 旧镜像 | 判定 |
|---|---|---|
| 文件 | `artifacts/bootimg_p3a/begonia-p3a-boot.img`，40,052,736 B | — |
| boot header | v2，`header_size=1660`，`page_size=2048`，`ANDROID!` | PASS |
| 段布局 | kernel off 2048 / ramdisk / dtb / end，无重叠 | PASS |
| **kernel 段** | **39,881,216 B raw `Image`（`ARMd`）** | **FAIL**：LK 只链 zlib/inflate/gzip（`lz4/LZ4/lzo/bzip2/zstd` 全 0 命中），stock 也是 `gzip(Image)`，故该段不能按 LK 约定启动 |
| **dtb 段** | **stock 的 165,214 B（`11196c44…`）** | **FAIL**：未打入构建 DTB（`e0e50297…`，14,510 B） |
| cmdline | 与 stock 逐字相同 138 B | PASS（继承） |
| 分区占用 | boot 分区 67,108,864 B（64 MiB，`sdc34`），旧镜像占 **59.7%** | PASS（在容量内） |
| AVB | 旧镜像无 `AVBf` footer；设备 `vbmeta` flags=3（验证禁用）+ 已解锁，故当前不拦截；**回锁必拒** | 记录 |

### 2.2 修正镜像 v2：离线结构 PASS

- 文件：`artifacts/bootimg_p3a_v2/begonia-p3a-boot-v2.img`（WSL + Windows 各一份，未覆盖旧目录）
- 大小 **15,554,560 B**，sha256 **`55937354605f8818111e194d4ec641b35a0d1b6f23dee8ffa99b239e879e44c7`**
- 结构：`gzip(Image)` 15,518,434 B + **DTB 14,510 B 追尾（在 gzip 之外）**，与 stock 实测结构一致（stock = `gzip(Image)`+raw DTB，`gzip -dc` 尾 4 B 为 `80ffffff` 而非 `d00dfeed`）
- 正确性交叉验证：`gzip -dc` 输出 39,881,216 B；zlib `unused_data` 恰 14,510 B 且以 `d00dfeed` 开头；AOSP `mkbootimg.py` 重建 **byte-identical**；header id 规则复核一致
- 占 boot 分区 **23.2%**，余 51,554,304 B
- kernel payload 解压 sha256 `733c95ba…` = `artifacts/dist_begonia_n1_stab/Image`（构建日志 `logs/device_build_20261213_031042.log`，HEAD `49b2f247c`，dirty=0，BUILD_OK）
- `-maybe-dirty` 后缀来自 `sources/gki/build/kernel/kleaf/impl/stamp.bzl:62` 的默认 stamp，**不是源码脏**

**边界**：只证明"像 stock 一样合法封装的 v2 容器"，**不证明设备可启动**；v2 尚未真机验证，ramdisk 仍是 798 B 探针而非 Android init。

### 2.3 "md5 21,981,710 / 21,526,584" 的处置

两个数是十进制整数，**不是合法 MD5**（MD5 为 32 位十六进制）；工程内没有任何文件或字段等于它们（全盘 grep、按大小搜索均 0 命中），也不是 Image/Image.gz/kernel/解压 Image 的任何长度。**来源不可复原**，报告与旧稿一律不采用，改为 SHA-256 清单（stock `4fe9e846…`、旧 P3-A `aa198329…`、v2 `55937354…`）。

---

## 3. P3.0-C：最早期日志与诊断

### 3.1 观察通路（结论：设计完备、实机未验证）

| 通路 | 结论 | 依据 |
|---|---|---|
| UART0 | **`ttyS0` + 裸 `earlycon`**，921600 8N1 | `8250_mtk.c`、`8250_core.c:672-673/700-707`、`serial_core.c:2962-2963`；`ttyMSM0` 是高通命名，**必须改为 ttyS0** |
| earlycon 参数 | **禁止** `earlycon=mtk8250,0x11002000`：旧 8250_early 会强制 `uartclk=1843200` → 乱码 | `earlycon.c:142`、`8250_early.c:147-153` |
| 驱动配置 | `CONFIG_SERIAL_8250_MT6577=y`（`8250_mtk.c` 对应符号，Kconfig:449）；不存在 `SERIAL_8250_MTK` | 内核 Kconfig |
| pstore/ramoops | `PSTORE_RAM/CONSOLE/PMSG=y`；stock 实测 console-ramoops 120,262 B、首行 `[0.214302]`；5.15 静态 DTS **无** ramoops 节点（依赖 LK 注入 `ramoops.mem_address=0x4d010000 mem_size=0xe0000 ...`） | C 线 §3-§4 |
| `/proc/last_kmsg` | 5.15 已移除，不可依赖 | 主线历史 |
| 其他 | `.config:529 CONFIG_CMDLINE="console=ttynull ..."` 但 `CONFIG_NULL_TTY` 未开 | 配置核对 |

### 3.2 C 级判定

**`C 级 = UNVERIFIED`**：以上均为设计/源码证据，**没有一次实机 UART 或 pstore 抓取**。首次实验若没有 UART，只能依赖 pstore 回读，而 pstore 是否被 LK 注入、是否与 no-map 冲突**未验证**。

最小启动实验设计（观察目标/失败判据/退出条件）与用户需准备项（3.3V USB-TTL 接 UART0 测试点、921600 8N1、确认 LK 是否清 pstore、确认 `fastboot oem lkmsg`）已写入 `docs/parts/p3_0_c.md`；**硬件不在本轮可获取范围内**，故 C 级不能晋级。

---

## 4. P3.0-D：ThinLTO `.llvm.<n>` 可复现性纠偏

### 4.1 机制（已定论）

- `.llvm.<n>` 的 `<n>` **不是随机数**，是该模块最终 bitcode 的 **SHA-1 前 8 字节**（大端拼 uint64 的十进制）。
- 证据：`BitcodeWriter.cpp:4609-4622`（module block 结束时哈希 `[BlockStartPos, Buffer.size())` 写入 `MODULE_CODE_HASH`）、`ModuleSummaryIndex.h:1700-1710`（`getGlobalNameForLocal` 取 `(hash[0]<<32)|hash[1]`）、`FunctionImportUtils.cpp:105-122`（ThinLTO 必须提升的 local linkage 符号用该名）。
- 哈希覆盖 IR、ThinLTO 摘要、`source_filename`、调试元数据（含 `DW_AT_comp_dir`），不含 HASH 记录本身。上游引用已固化到 `docs/parts/p3_0_d.md`。

### 4.2 上一轮 P2 报告的两处错误

1. **"随机后缀"**：不成立（见 §4.1）。
2. **"P1 是 full-LTO/GKI、共享 output_base"**：不成立。P1 的 bit-reproducible 来自 **thin-LTO** 的 `//repro:kernel_aarch64_repro`（固定测试证书 + 固定 `--cache_dir`/cwd），`dist_thin.config: CONFIG_LTO_CLANG_THIN=y`；P1 的 `artifacts/dist_full` 是 full-LTO 官方目标，使用每次新证书，**并未达成逐位一致**。

### 4.3 本轮新证据：差异来自证书，不是 comp_dir

n1/n2/n3 三次构建（同 cwd、同 cache 目录族）`System.map` 全同 `46d0a7d8…`；45 个非 NOBITS 段中 **43 个相等、2 个不同**：

- `.notes` = GNU build-id（Image 偏移 `0x1a44390`，段内 `0x40` 起）——由内容派生；
- `.init.data` = **模块签名证书**（`system_certificate_list` 段内 `0xa300`，20 B 序列号：n1 `56b77874…`、n2 `4d4b6b70…`、n3 `305dcf0d…`）。

→ **Image 级不一致的根因是每次构建生成的临时签名证书（及其派生的 build-id）**；跨不同 `--output_root` 时另有 `DW_AT_comp_dir` 差异（P2 的 65/77 差异即两者叠加）。

### 4.4 修复方案与验证状态

| 方案 | 状态 |
|---|---|
| A：固定 cwd/cache + **固定签名证书** | **已实证**（P1 三次 clean 构建 9 产物 + 174 个 `.ko` 全同） |
| B：注入 `-fdebug-compilation-dir=.` | 小规模已实证；**整树 NOT_APPLIED**——`KCFLAGS` 环境变量在 Kleaf 下不生效（`kernel_aarch64_begonia_env.sh:52` 仍写默认值；`--action_env` 重跑后仍不变），A/B 哈希相同只是 action-cache 复制，**不能当作 B 成功** |
| C：按 cwd `-ffile-prefix-map` | 小规模已实证，真实内核未验证 |
| `-frandom-seed` | **无效**（实测） |
| full-LTO | **非充分修复** |

**可复现性口径（最终）**：`固定证书 + 固定 cwd/cache` 下可做到 Image/模块级逐位一致；使用"每次随机证书"时，可复现标准只能是"除 `.notes`(build-id) 与 `.init.data`(证书) 外全部一致"，并须在报告中显式列出这两个例外。整树方案 B 需要改 `build.config` 并 clean 重建，本轮**未执行**（会触发真实整树编译，且宿主 Commit 裕度不足）。

---

## 5. P3.0-E：ABI 证据链一致性

### 5.1 结论

- **静态比对成立**：用官方 7,032 个 KMI 符号（`abi_symbollist` 30,108 行去重后 7,032）过滤 r7 全量 STG 得到的 KMI STG 与 `common/android/abi_gki_aarch64.stg` **逐字节相同**（6,535,455 B，sha256 `a98e5ab1…`，`cmp` rc=0）；`stgdiff` rc=0、报告 0 B。
- 全量 STG：9,952,952 B，sha256 `1fe12f8f…`；r8 未 strip cache 用 59/59 模块复跑，与归档 **逐字节相同**；dist 的 59 个 `.ko` 与 `MANIFEST.txt` 前缀 **59/59** 匹配。
- **输入归属需更正**：原始命令引用的 `cache_prev_20261212_r7` 的 vmlinux 实为 r6（`e214b883…` = `dist_begonia_r6_j6/vmlinux`），59 个模块中 48 个 BuildID 匹配、11 个不匹配；真 r7 未 strip cache 是 `cache_prev_20261212_r8`（`cfbea267…`，59/59）。复跑结果字节相同，**结论内容等价，但"同一次构建"的陈述必须改**（已在 E 线列出 10 处待改，含 `p2_31_abi.md:91`、`P2_CLOSURE_REPORT.md:186/188`）。
- **dist `.ko` 0/59 含 `.debug_info`**：STG 必须取未 strip 的 cache 模块；报告若写"dist 的 59 个带 DWARF 模块"即为错误（已列入待改）。
- **stgdiff 语义**：rc=0 + 0 B 仅表示"合法非空 STG 的 ABI 等价"，**不表示文件相同**（尾随空格样本 rc=0/0 B；空输入实测 rc=1，不是"无差异"）。判定须同时看 rc、0 B、`cmp`。负样本自检：改 bytesize 1 字节 → rc=4/11,552,745 B；改 `elf_symbol.crc` 1 字节 → rc=4/114 B；改名 `I_BDEV→I_BDEVX` → rc=4/156 B。
- **官方 Kleaf ABI target：未完成**。`//common:kernel_aarch64_abi_diff` 于 04:08 发起，analysis PASS 后触发 `kbuild_symtypes;with_vmlinux` 完整重建，04:14 在编译 281 s 时按 16 GB 预算终止 → 状态 **`ABORTED_FULL_REBUILD_16GB`**，**既不是 PASS 也不是 FAIL**，无 rc、无 `abi.report`。

### 5.2 判定

**ABI 静态一致性：成立（有逐字节证据）**；**官方 target 验收：未执行（ABORTED）**。两者都是"不违反"的负证据，不能互相替代；需在报告中按此表述，不得写成"官方 ABI 已通过"。

---

## 6. P3.0-F：GitHub Actions 完整内核构建

### 6.1 新增内容

| 文件 | 作用 |
|---|---|
| `.github/workflows/full-build.yml`（345 行） | **手动触发**（`workflow_dispatch`）的完整内核构建；无 `schedule`、无 `push` 触发；固定 `JOBS=8`、`LTO=thin`；分 `preflight` 与 `build` 两个 job |
| `.github/manifests/begonia_5.15_pinned.xml`（27 行） | 固定 AOSP manifest，避免 `repo init` 漂移 |
| `scripts/ci_full_provenance.sh`（119 行） | CI 侧 provenance：commit/config/toolchain/环境/日志/产物 SHA-256 |

### 6.2 实际运行结果

| run | 结果 | 说明 |
|---|---|---|
| `49056596328` | **failure** | `repo init` 前未创建 GKI 工作目录；已修复 |
| `49056741991` | success | 产物遗漏隐藏文件 `.config`；已修复 |
| **`49059011152`** | **success** | `preflight` + `build` 全成功；**build 752 s**；峰值 **9,856 MiB**；runner 4 vCPU / ~15.3 GiB 内存 / `/mnt` 79 GiB 可用 |

运行地址：<https://github.com/ljj13/begonia_kernel_5.15/actions/runs/49059011152>

- 产物：artifact `begonia-full-build-49059011152`（322,510,652 B，`dist/` 78 文件 635,623,863 B，含 `Image` 40,012,288 B、`.config` 194,319 B、`SHA256SUMS`、59 个 `.ko`）与 `begonia-full-build-logs-49059011152`；`verify_artifacts.sh` **PASS=21 / FAIL=0**；provenance `BUILD_OK`（17 个 project HEAD、10 个补丁 hash）。
- 轻量 `ci.yml` 未受影响：run `49059002042` / `49060729012` / `49060970423` 均 4/4 job success。

### 6.3 成本与边界

- 未使用付费 runner；公开仓库标准 runner 免费额度内，无费用产生；
- 仅手动触发，不会因日常 push 自动消耗配额；
- **不产生设备镜像**：CI 只克隆构建并产出 dist 与 provenance，不签名、不打包、不刷写；
- 不上传私钥/私人日志/闭源文件（provenance 只收录公开构建信息）。

---

## 7. 必答问题

### Q1：当前恢复能力具体处于什么等级？

**`tool-present`（工具具备），不是 `ready`。** `RECOVERY_READY / DATA_SAFE / OBSERVE_READY / BOOT_PATH_READY` 四项全部 `UNVERIFIED`（`docs/parts/p3_0_a.md`）：

- 工具在：Windows `adb`/`fastboot` 36.0.0/37.0.0、MiFlash、SP Flash Tool；
- 备份在但不完整：boot(`4fe9e846…`)、dtbo(`7d8e336b…`)、lk(`5f3581df…`)、fdt(`f158f0af…`) 哈希复算一致；`vbmeta_head` 仅 64 KiB；**无 userdata/persist/nvdata 备份、无 recovery 镜像**；
- **零演练**：没有任何一次恢复动作被真正执行过；
- 现存 boot 是第三方改版（AVB 期望 `d1922a04…` vs 复算 `974250a3…`），**不是 OEM 原厂镜像**；
- 官方回退包只有 `V12.5.8.0`（Android 11），无官方 Android 16 包。

### Q2：首次实验最可靠的观察通路是什么？

**UART0 + `ttyS0` + 裸 `earlycon`，921600 8N1**，这是唯一能覆盖 "LK→kernel 解压→earlycon→8250 注册→console 接管" 全过程的通路：

- `ttyMSM0` 是高通命名，必须改为 `ttyS0`；`earlycon=mtk8250,...` 会强制 `uartclk=1843200` 导致乱码，必须用裸 `earlycon`；
- 兜底通路是 pstore/ramoops：驱动与配置齐（`PSTORE_RAM/CONSOLE/PMSG=y`），stock 实测可用（console-ramoops 120,262 B，首行 `[0.214302]`），但 5.15 静态 DTS 无 ramoops 节点，依赖 LK 注入且与 no-map 的关系**未验证**；
- `/proc/last_kmsg` 在 5.15 已移除，不可依赖。

**C 级 = `UNVERIFIED`**：本轮没有实机串口、没有 pstore 回读，只有源码/配置/参考实测证据。未获得硬件前不能晋级。

### Q3：实验镜像是什么状态？

**旧 P3-A：结构 FAIL**（kernel 段是 39,881,216 B **raw `Image`**，LK 只支持 gzip；dtb 段是 stock 的 165,214 B，未打入构建 DTB）。

**修正 v2：离线结构 PASS**（15,554,560 B，sha256 `55937354605f8818111e194d4ec641b35a0d1b6f23dee8ffa99b239e879e44c7`；`gzip(Image)` + 14,510 B DTB 追尾，与 stock 结构一致；AOSP `mkbootimg` 重建 byte-identical；占 64 MiB boot 分区 23.2%）。

**边界**：v2 **未真机验证**，ramdisk 仍是 798 B 探针而非 Android init；AVB footer 未加（依赖设备 `vbmeta` flags=3 + 已解锁，回锁必拒）。原稿 "40 MB / md5 21,981,710/21,526,584" 中的两个数**不是合法 MD5 且不对应工程内任何字段**，已弃用改为 SHA-256。

### Q4：是否存在非持久化启动路径或最小备份恢复方案？

**非持久化路径：`UNVERIFIED`。** 设备 LK 确实注册了 fastboot `boot` handler（`"boot"` 不带冒号，`fastboot.c:509-519`；设备串 `cmd_boot,boot_hdr = NULL` @0x105b14），但参考实现 `cmd_boot` 在 fastboot 路径**未设置** `g_is_64bit_kernel`，arm64 镜像会走 32 位分支，**大概率失败/hang**；设备是否打补丁无证据。上一轮 "LK 无 fastboot boot" 结论已撤回（方法错误）。

**最小备份恢复方案：有条件成立。** 唯一现实回退是 `fastboot flash boot __boot_stock.img`（只写 `sdc34`、**持久化**、依赖该镜像本身完好）；SP Flash/MiFlash 需 scatter/授权且可能清数据，不可作常规路径；**禁止回锁**。

### Q5：`.llvm.<n>` 与 ThinLTO 可复现性纠偏结论？

- `.llvm.<n>` 的 `<n>` 是**模块最终 bitcode 的 SHA-1 前 8 字节的十进制**，由内容决定（`BitcodeWriter.cpp:4609-4622`、`ModuleSummaryIndex.h:1700-1710`、`FunctionImportUtils.cpp:105-122`），**不是随机数**。
- 上一轮 "P1 是 full-LTO" 错误：P1 的 bit-reproducible 来自 **thin-LTO** 的 `//repro:kernel_aarch64_repro`（固定测试证书 + 固定 cache/cwd）。
- 本轮定位新的根因：n1/n2/n3 的 `System.map` 全同、45 段中 43 段相同，差异只在 `.notes`（build-id）与 `.init.data`（**每次构建新生成的模块签名证书**）→ **Image 级不一致的首因是临时签名证书**；跨不同 `--output_root` 时再叠加 `DW_AT_comp_dir` 差异。
- 修复：**固定证书 + 固定 cwd/cache 已实证可逐位一致**（P1）；方案 B（`-fdebug-compilation-dir=.`）整树 **NOT_APPLIED**（`KCFLAGS` 在 Kleaf 下被覆盖，A/B 相同哈希只是 action-cache 复制，不能算成功）；`-frandom-seed` 无效；full-LTO 不是修复。
- 可复现口径：不固定证书时，只能宣称 "除 `.notes` 与 `.init.data` 外全部一致"，并显式列出两个例外。

### Q6：ABI 与 KMI 证据是否成立？

- **静态成立**：官方 7,032 个 KMI 符号过滤后与 `abi_gki_aarch64.stg` **逐字节相同**（6,535,455 B，`a98e5ab1…`，`cmp` rc=0，`stgdiff` rc=0/0 B）；全量 STG 9,952,952 B（`1fe12f8f…`）；用真 r7 未 strip cache `cache_prev_20261212_r8`（59/59 BuildID）复跑与归档逐字节相同；dist 59 个 `.ko` 与 MANIFEST 前缀 59/59 匹配。
- **语义更正**：`rc=0+0 B` 只表示"合法非空 STG 的 ABI 等价"，不表示文件相同（尾随空格样本 rc=0/0 B）；空输入是 **rc=1** 而不是"无差异"；默认 `stgdiff` 对 interface 可达符号 crc 改 1 字节是 rc=4/114 B。
- **官方 target 未完成**：`//common:kernel_aarch64_abi_diff` 在 16 GB 预算下触发完整重建，编译到 281 s 主动终止 → `ABORTED_FULL_REBUILD_16GB`，**不是 PASS 也不是 FAIL**。
- 已在 `docs/P2_CLOSURE_REPORT.md` §10 与 `docs/parts/p2_31_abi.md` 落盘 5 处更正（含 "59 个带 DWARF 模块"、"同一次构建"、"约 13 分钟/9–10 GB 估算"、"rc=0 边界"）。

### Q7：GitHub Actions 是否能独立完成完整内核构建？

**能。** 新增的 `.github/workflows/full-build.yml` 在 GitHub 标准 runner 上完成了一次完整内核构建：run `49059011152` success，构建 752 s、峰值 9,856 MiB、4 vCPU。早期两次失败（工作目录未创建、隐藏 `.config` 未收集）已修复并重跑，当前 workflow 可独立复现完整构建。

**边界**：
- CI 构建产物**不是设备镜像**，也不做签名/打包/刷写；
- 免费额度仅覆盖公开仓库标准 runner，未使用付费 runner；
- CI 无本地 action cache，每次都是全量构建，时长以 752 s 为参考基线；
- 因此"本地宿主难恢复、构建风险高"这一前提被削弱：**后续重构建可以转由免费 CI 承担**，本地只做小规模验证。

### Q8：当前整体准备等级是什么？

**`P3-A CONDITIONAL_READY`（有条件可授权）**。理由：

- 本轮能离线做的准备项已完成且可复核（v2 镜像、恢复盘点、观察通路设计、可复现性机制、ABI 证据链、CI）；
- 但**恢复能力零演练、非持久化路径未证实、观察通路未实机、v2 未真机验证**，这些都不属于"代码没准备好"，而是"需要用户物理资源/授权"才能推进；
- 阻断项明确、可逐条解除，不存在方向性错误或需重做的技术路线。

### Q9：我是否确认已具备可授权进行首次真机实验的条件？

**确认：在有条件下具备。** 以下条件全部满足后，才可授权一次首次启动实验；缺任一条，我不认为具备条件：

1. **数据备份**：用户完成全量备份（照片/微信/文件/账号）或书面确认接受数据丢失风险；当前无 userdata/persist/nvdata 备份（B4）。
2. **观察手段**：提供 3.3V USB-TTL 接 UART0，921600 8N1；或明确接受"无串口盲试"（此时只能靠 pstore 回读，且 pstore 未验证，B6）。
3. **启动方式确认**：用户确认接受 `fastboot boot` 探针（非持久化，但按 §1.2 大概率失败）**或**接受 `fastboot flash boot`（持久化，依赖 `__boot_stock.img` 回刷）。
4. **镜像确认**：用户核对 v2 镜像 sha256 `55937354…`（或等价构建）后再使用。
5. **授权范围**：仅授权单次启动实验，不含刷写其他分区、不含回锁、不含改 AVB/安全世界。
6. **回退演练**：至少完成一次"回退到 `__boot_stock.img`"的流程确认（不必真刷，但需用户理解并确认命令）。

**我不会把"具备可授权条件"说成"会成功"。** 首次启动实验最可能的结果是失败（无日志/早期 hang），本轮已把"失败也能退出"的路径列清；若条件 1-3 不满足，建议继续停在离线阶段。

---

## 8. 最终判定

**`P3-A CONDITIONAL_READY`**

| 维度 | 状态 | 依据 |
|---|---|---|
| 镜像可构造性 | **PASS（离线）** | v2 与 stock 同构，逐字节可重建 |
| 镜像可启动性 | **UNVERIFIED** | 未真机 |
| 恢复能力 | **tool-present / 零演练** | A 线 B1–B7 |
| 非持久化路径 | **UNVERIFIED** | LK 存疑（64 位标志） |
| 观察通路 | **UNVERIFIED（设计完备）** | C 线 |
| 可复现性 | **机制明确**（固定证书+cwd 已实证；整树 B NOT_APPLIED） | D 线 |
| ABI/KMI | **静态一致；官方 target ABORTED** | E 线 |
| CI | **PASS**（run 49059011152 success；手动触发、零费用） | F 线 |
| 本轮写入设备 | **无**（0 次刷写/0 次启动） | 全程只读/离线 |

---

### 8.1 与机械 gate 判定的一致性说明

`scripts/p3_gate.py` 在末次运行给出 **`P3-A=GO`、`P3-B=GO`、`P3-C=NOT_READY`、`P3-D=NOT_READY`、`FINAL_VERDICT=BLOCKED`**（日志 `logs/p3_gate_20261213_114055.log`）。差异原因：

- gate 只认**显式 PASS 标记**：A 线四项标记都是 `UNVERIFIED`，`ARTIFACT_READY` 又因 §9.1 的 `vmlinux` 覆盖而 FAIL，故 gate 判 BLOCKED；
- 本报告的人工判定是"**P3-A 阶段工作已完成、只差用户侧条件**"，即 `CONDITIONAL_READY`；
- 两者并不冲突：**只要 §7 Q9 的 6 项条件未满足，就不应执行真机实验**——这一点与 gate 的 BLOCKED 结论一致。若用户要求"以 gate 为准"，则当前应视为 BLOCKED，直到条件满足且 A/E 线在真机后补出 PASS 标记。

## 9. 产物与校验清单

### 9.1 产物完整性异常（本轮发现，未修复）

`scripts/p3_gate.py` 的 `ARTIFACT_READY` 在本轮末次运行中为 **FAIL**：

```
[FAIL] ARTIFACT_READY 构建产物身份与完整性（provenance + SHA 清单）
  evidence: 1 个 SHA 不匹配，例如 vmlinux: size/sha16 mismatch
            manifest=artifacts/dist_begonia_n3_indep/MANIFEST.txt checked=75 missing=0 mismatch=1
```

排查结果（只读）：

| 项 | 记录值（MANIFEST） | 当前实际 | 结论 |
|---|---|---|---|
| `dist_begonia_n3_indep/vmlinux` | 537,182,736 B / `48baaa6c526794c2` | 533,895,576 B / `9674dfc4…`，BuildID `a7354a16…`，mtime `2026-12-13 10:48` | **被覆盖** |
| `dist_begonia_n1_stab/vmlinux`、`dist_begonia_n2_indep/vmlinux` | 同上 | 同为 533,895,576 B、mtime 10:48 | **同样被覆盖** |
| `Image` / `Image.gz` / `.config` / 59 个 `.ko` | — | 未变（n1/n3 的 `Image` 仍为 `3f3ce025…` / `733c95ba…`，mtime 03:56） | 完好 |

- 触发时间与 P3.0-D 的整树 A/B 构建窗口（10:39–10:51）重合；`build_device.sh` 复用了同一 Bazel 输出与 dist 拷贝路径，三个 dist 的 `vmlinux` 被同一动作重写。**根因未完全定位**（未保留当时的 shell 历史），已按"未解释的产物覆盖"记录。
- **影响范围**：仅 `vmlinux` 这一类产物；P2/P3 的 `Image` 级结论、v2 启动镜像（来源 `n1_stab/Image`，未变）、`.config`、模块均不受影响。
- **未修复**：恢复需要重跑一次 clean 构建（约 13 分钟、峰值 ~9.5 GiB，宿主当前 Commit 96%）；本轮按"如实披露、不掩盖"处理，留作下一步修复项。
- **对 `ARTIFACT_READY` 与最终判定的影响**：该 gate 项因此为 FAIL，机械判定 `FINAL_VERDICT=BLOCKED`；本报告人工判定仍为 `P3-A CONDITIONAL_READY`（见 §8 的口径说明）。

见 `docs/P3_PREPARATION_REPORT.md` 同目录 `docs/parts/p3_0_*.md` 与对应 `*_evidence.txt`；镜像与日志：

- `artifacts/bootimg_p3a_v2/begonia-p3a-boot-v2.img`（sha256 `55937354…`，15,554,560 B）
- `artifacts/bootimg_p3a/begonia-p3a-boot.img`（旧，FAIL，保留对比）
- `logs/device_build_20261213_031042.log`（v2 kernel 来源构建）
- `docs/parts/p3_0_a.md` / `p3_0_b.md` / `p3_0_c.md` / `p3_0_d.md` / `p3_0_e.md` / `p3_0_f.md`
- 宿主监控：`D:\Project\REDMI\__wsl\p5\host_monitor_p3.csv`（183 样本，Commit p50 96%、max 99%、可用内存最低 269 MB、crash 文件 9→9）
