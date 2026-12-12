# P1 产物验证报告（P1.4）

> 工程：begonia-gki-5.15 ｜ 目标 GKI：`android14-5.15-2026-10_r1`（Linux 5.15.216）
> 构建产物目录：`artifacts/dist_thin/` ｜ 证据时间：2026-11-12 15:54–15:58（本地 WSL2）
> 结论摘要：**产物为本机 Kleaf 真实编译所得**，架构/版本/符号契约逐项验证通过；**LTO 模式为 thin，不是官方模板默认的 full-LTO**（受 15 GiB 内存限制，见 §7 与 R23）。本地编译成功 **不等于** 获得 Google GKI 认证，也不等于 Redmi Note 8 Pro 已适配或能启动该内核。

---

## 1. 构建身份（可追溯到具体源码）

| 项 | 值 | 证据 |
|---|---|---|
| 目标 tag | `android14-5.15-2026-10_r1` | `git ls-remote --tags` 的 `^{}` 行 |
| tag 对象 | `d27d302768fb6f8fc21251f4d2b44119406effe8` | gitiles `?format=JSON` 的 `tag` 字段 |
| **实际 commit（Y）** | **`afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`** | `sources/gki/common` 的 `git rev-parse HEAD` |
| 内核版本 | 5.15.216（`Makefile` VERSION/PATCHLEVEL/SUBLEVEL；NAME="Trick or Treat"） | `sources/gki/common/Makefile` |
| kernel_release | `5.15.216-android14-11-maybe-dirty` | `artifacts/dist_thin/gki-info.txt`、`vmlinux` 内字符串 |
| Kleaf 版本 | `build/kernel` @ `ccc31488bfbfe383b42a5538de70cebfddad693e` | `sources/gki/build/kernel` `git rev-parse HEAD` |
| Clang/LLD | clang 17.0.2（r487747c）+ LLD 17.0.2 | `artifacts/dist_thin/toolchain_version` = `r487747c`；`vmlinux` 字符串 |
| 构建命令 | `tools/bazel run //common:kernel_aarch64_dist -- --dist_dir=<DIST> --jobs=16 --config=local --cache_dir=$PWD/out/cache --lto=thin` | `logs/build_20261112_004947.log` 第 1 段 |
| 构建耗时 | 459 s（16 jobs / 32 vCPU），峰值 RSS 8,131,264 KB = **7.75 GiB**（换算公式 KiB/1048576）、clang/lld 并发峰值 32 | `logs/build_20261112_004947_peak.txt` |
| 退出码 | 0（`BUILD_OK`） | 同上日志末段 |

> 说明：`--lto=thin` 是本项目因内存受限加的参数（官方模板默认 `full`）。除此之外**未修改任何内核源码、未关闭任何加固选项**（见 §4）。

---

## 2. 产物清单与哈希（SHA-256）

清单文件：`configs/artifacts_sha256_20261112_155401.txt`（66 条）。**覆盖范围（复核后修正）**：该清单由 `verify_artifacts.sh` §6 的文件名模式生成；dist 共 **94** 个条目，第一版清单覆盖 **66/94**，`kernel_aarch64_Module.symvers`、`vmlinux.symvers`、`boot*.img`、`system_dlkm*`、`*-headers.tar.gz`、`abi_symbollist*`、`gki-info.txt`、`toolchain_version` 均不在旧模式内。2026-11-12 16:58 已把 §6 模式扩至含 `*symvers`/`boot*`/`system_dlkm*`/`*.tar.gz`/`gki-info.txt`/`toolchain_version`/`abi_symbollist*`/`*.json`，并重新生成清单（见本节末『复核补丁后重生成的清单』）。

| 产物 | 大小 (B) | SHA-256 | 说明 |
|---|---:|---|---|
| `Image` | 38,246,912 | `b16c858fafbda8f1b93237c604bdbec4c7b6df07d25898935525841187599043` | ARM64 boot Image，`file` = *Linux kernel ARM64 boot executable Image, little-endian, 4K pages* |
| `Image.gz` | 14,835,292 | `23a619435b30b87fcd53767a541c86dc25b07b0cd0f85052a3839783d1bf1c96` | gzip max compression，解压后 38,246,912 B（与 Image 完全一致） |
| `Image.lz4` | 17,719,598 | `9337a926d1ba0498424140d23ac56e470869219ec9f2b1d7b34852672b8074a2` | lz4 压缩（**LK 不支持**，见 BOOT_CHAIN_ANALYSIS，仅作产物完整性） |
| `vmlinux` | 528,758,088 | `e7d0b37af0352d135f0ae31e4cea133de60e47196b1b0bf0691e33ccea026a96` | `ELF 64-bit LSB pie, ARM aarch64, statically linked` |
| `System.map` | 8,932,838 | `0ebde322032be3c9e21351a972a621fbbf6490c17bf912ba543ee5530ef75a30` | 168,737 行 |
| `kernel_aarch64_Module.symvers` | 436,076 | `a1aa79203ed0ca64683aa7fb0513384b1dae1d45429b0908f8f08c07ae6ad74b` | 7,268 行（模块导出符号） |
| `vmlinux.symvers` | 412,261 | `c25eb51d1f6c25f2ffcaa738c3968e10634fbd87766cb76c1d700385432d4a21` | vmlinux 导出符号 6,927 条 |
| `.config`（归档副本） | 191,290 | 见 `artifacts/dist_thin.config` | Kleaf 生成配置，**不在 dist 内**（GKI 约定），已单独归档 |

dist 共 **94** 个条目（58 个 `.ko` + 36 个元数据/镜像/ABI 文件）。其余关键条目：`gki-info.txt`、`toolchain_version`、`kernel-headers.tar.gz`(15,337,910 B)、`modules.builtin`(618 行)、`modules.builtin.modinfo`、`system_dlkm.{img,erofs.img}`、`system_dlkm.flatten.{erofs,ext4}.img`、`system_dlkm.modules.load`、`kmi_symbol_list_strict_mode_checked`(0 B ⇒ 通过)、`kernel_aarch64_kmi_symbol_list_violations_checked`(0 B ⇒ 通过)、`gki_aarch64_protected_modules`、`abi_symbollist`、`abi_symbollist.report`、`boot.img`/`boot-gz.img`/`boot-lz4.img`/`boot-img.tar.gz`、`unstripped_modules.tar.gz`、`kernel_sbom.spdx.json`。

---

## 2.2 复核时点说明（full-LTO 产物）

`artifacts/dist_full/` 的验证在 **2026-11-13 01:34** 完成，当时 `verify_artifacts.sh` 报 **PASS=21 / FAIL=0 / VERIFY_OK**（日志 `logs/verify_20261113_013415.log`），其中第 7.5 项"归档 `.config` 与本地中间树一致"为 **PASS**，绑定哈希 `732179307b3e0171b9879fb7b004644b8935e1c65bc577f8b2b130c521752959`（归档文件 `artifacts/dist_full.config`，191,290 B）。

随后为做逐位可复现实验（`docs/P1_REPRODUCIBILITY_FINAL.md`），执行了三次 `tools/bazel clean` + repro 目标构建，**本地中间树被 repro 配置覆盖**（现为 `cd50d82edae8b0955357d0cf36a82fe9ea949b8e0f33dd0a5295ef1b023d06da`）。因此现在再跑 `verify_artifacts.sh artifacts/dist_full` 会得到 **PASS=20 / FAIL=0**，第 7.5 项降为 **WARN**（脚本原文："归档 .config 在本机 out/cache 中无同哈希副本（缓存已清理或该缓存被其它 LTO 配置覆盖）；不是伪造证据"）。

**这不影响产物真实性**：

- 归档的 `artifacts/dist_full.config` 哈希 `7321793…` 与 01:34 的 PASS 日志一致，是构建当时的权威记录；
- 产物本身（94 个文件）的 SHA-256 清单 `configs/artifacts_sha256_20261113_013415.txt` 未变，`sha256sum -c` 94/94 OK；
- 7.5 项的设计目的是"证明产物绑定到本地构建而非官方预编译镜像"，该目的已由 01:34 的 PASS 记录 + 归档配置 + 构建日志 `logs/build_20261113_010911.log` 三者共同满足。

> 若要恢复 21/21，只需用官方目标重跑一次构建（`JOBS=8 DIST_DIR=$PWD/artifacts/dist_full2 bash scripts/build_gki.sh`，约 24 分钟），使中间树重新持有 full-LTO 配置。

---

## 3. 验证项逐条结果

自动化脚本：`bash scripts/verify_artifacts.sh artifacts/dist_thin` → **PASS=16 / FAIL=0 / VERIFY_OK**。

| # | 验证项 | 方法 | 结果 |
|---|---|---|---|
| 1 | 退出码 0 | 构建日志末行 `BUILD_OK` + `--- 退出码: 0` | PASS |
| 2 | Image 存在且非空 | `-s` + 尺寸 38,246,912 B > 5 MB | PASS |
| 3 | Image 架构正确 | ARM64 Image magic `41524d64`（offset 0x38）+ `file` 判定 ARM64 4K pages | PASS |
| 4 | vmlinux 架构正确 | `file` = ELF 64-bit ARM aarch64；`readelf -h` e_machine=AArch64 | PASS |
| 5 | System.map 完整 | 含 `_text`，168,737 行 | PASS |
| 6 | 内核版本与目标一致 | `vmlinux` 内 `Linux version 5.15.216-android14-11-maybe-dirty` | PASS |
| 7 | 源码 commit 与 tag 一致 | `sources/gki/common` HEAD == `afaaa030…`（脚本 `EXPECT_COMMIT` 强校验） | PASS |
| 8 | 模块架构正确 | 58 个 `.ko` 全部 `ARM aarch64` | PASS |
| 9 | 模块版本与符号可读 | `modules.builtin` 618 行；`kernel_aarch64_Module.symvers` 7,268 行可解析 | PASS |
| 10 | 压缩镜像一致性 | `Image.gz` 解压尺寸 == `Image` 尺寸 | PASS |
| 11 | SHA-256 已记录 | 66 条清单落盘 `configs/artifacts_sha256_20261112_155401.txt` | PASS |
| 12 | 未用官方预编译镜像冒充 | **§7 六项加固检查全部 PASS**（复核后由存在性检查升级）：7.1 Image+vmlinux 共存；7.2a vmlinux 横幅 `Linux version 5.15.216-android14-11-maybe-dirty`；7.2b Image 内 release 串；7.3 mtime 在 30 天内；7.4 Image 晚于 `common/Makefile`；7.5 归档 `.config` 与本地 `out/cache/<hash>/common/.config` 哈希一致（`f2f8bc3ce323…`）；7.6 无残留孤儿构建进程 | PASS |

### 3.1 KMI 符号契约（关键结论，独立复算）

| 口径 | 数值 |
|---|---:|
| `.stg` 中 FUNCTION | 6,430 |
| `.stg` 中 OBJECT | 602 |
| **KMI 唯一符号** | **7,032**（`.stg` 顶层 `elf_symbol` 7,032 条、`is_defined: true` 7,032、`crc` 7,032、唯一名字 7,032，五者自洽；早期一次解析得到 7,031 属解析器少计一个 FUNCTION，已更正） |
| `vmlinux.symvers` 导出 | 6,927 |
| 仅由 GKI 模块导出 | 341（并集 7,268；其中 113 条属 KMI） |
| **KMI 在产物中的缺失数** | **0** |
| 产物中非 KMI 的额外导出 | **236** = `7,268 − 7,032`（`bt_*`/`hci_*` 等模块私有导出 + protected exports 项；与 `scripts/verify_kmi.sh` 的 `extra=236` 一致。复核补强：这 236 条里 **227 条**命中 `common/android/abi_gki_protected_exports_aarch64`（330 条），可用 `comm -12 <(sort logs/gki/kmi_verify_20261112_155742/extra_vs_ref.txt) <(sort sources/gki/common/android/abi_gki_protected_exports_aarch64) | wc -l` 复算） |
| `TRIM_UNUSED_KSYMS` | `=y`（GKI 的 trim 机制 + KMI 白名单保证 7,032 条不被裁掉） |

### 2.1 复核补丁后重生成的清单与加固检查（2026-11-12 17:00）

复核（`docs/_parts/p1_review.md`）指出：`verify_artifacts.sh` §6 的 `find` 模式**天然不含 `*symvers`**，因此第一版 66 条清单无法覆盖最关键的符号表。已修复并重跑：

- §6 模式扩展：新增 `*symvers`、`boot*`、`system_dlkm*`、`*.tar.gz`、`gki-info.txt`、`toolchain_version`、`abi_symbollist*`、`*.json`。
- 重生成的清单：
  - `artifacts/dist_thin`（Image = `b16c858f…`）→ `configs/artifacts_sha256_20261113_005921.txt`（**94 条 = dist 全部普通文件**，`sha256sum -c` 94/94 OK）
  - `artifacts/dist_thin_clean2`（Image = `af0c8f9b…`）→ `configs/artifacts_sha256_20261113_005923.txt`（**94 条**，94/94 OK）
  - **勘误（2026-11-13 01:05，复核发现）**：早期 91 条版本里，`…_170005.txt` 实际对应 **dist_thin**、`…_170008.txt` 实际对应 **dist_thin_clean2**，本文档此前把二者**写反了**；这两份及 `…_005701/005611/005617` 均已作废，仅保留可追溯。
  - 91 条版本漏掉的 3 个条目（**都是普通文件，不是目录**，但性质各不相同）：`kernel_aarch64_kmi_symbol_list_violations_checked`（0 B 校验标记，空文件 = 无违规）、`gki_aarch64_protected_modules`（1,415 B 文本清单，受保护模块路径逐行）、`kernel_aarch64_modules`（1,475 B 文本清单，内建模块列表）。已在 §6 的 `find` 模式补 `-name 'kernel_aarch64_*' -o -name 'gki_*'` 后纳入，覆盖率达 94/94。
  - 关键符号表已入清单：`kernel_aarch64_Module.symvers`（**436,076 B**，`a1aa79203ed0ca64683aa7fb0513384b1dae1d45429b0908f8f08c07ae6ad74b`）、`vmlinux.symvers`（412,261 B，`c25eb51d1f6c25f2ffcaa738c3968e10634fbd87766cb76c1d700385432d4a21`）、`gki-info.txt`（`15e8b08e…`）、`toolchain_version`（`35409e17…`）。
- 加固后的验证结论：两个 dist 均 **PASS=21 / FAIL=0 / VERIFY_OK**（最新一轮日志 `logs/verify_20261113_005921.log`、`logs/verify_20261113_005923.log`；早前 `logs/verify_20261112_170111.log`/`_170113.log` 亦为 PASS=21）。
- 过程中发现并修掉的一个真实脚本缺陷：`set -o pipefail` 下 `strings … | grep -q` 会因 grep 提前退出触发 **SIGPIPE(141)** 而被判为失败（本次 7.2 误报的直接原因），已改为「赋值 + 判空（`|| true` 吸收 SIGPIPE）」写法。任何用 `| grep -q` 做门禁的脚本都有这个陷阱。

复算脚本：`D:\Project\REDMI\__wsl\p1\kmi_diff2.py`（解析 `.stg` protobuf 文本 + 两个 symvers）。
`scripts/verify_kmi.sh artifacts/dist_thin`（gki-kmi 维护）交叉结果：`result=PASS symsrc=tier1 missing=0 extra=236`，日志 `logs/gki/kmi_verify_20261112_155742.log`。

**判定**：本次构建的 ABI 表面**完整覆盖**目标 tag 的 KMI（0 缺失），说明「同一 tag 源码 + 官方 prebuilts」在本机能复现 GKI 的 **KMI 符号集合与 CRC 一致性**（7,268/6,927 及其归属）；这**不等价于**复现官方产物——ABI 二进制、build-id、模块签名均不同（见 `P1_REPRODUCIBILITY.md`），措辞按复核意见收紧。

---

## 4. 加固/配置未被弱化（反驳"为了过编译关掉保护"）

从 `artifacts/dist_thin.config` 实录：

| 选项 | 值 | 说明 |
|---|---|---|
| `CONFIG_LTO_CLANG_THIN` | `=y` | **唯一偏离官方模板的项**（官方为 FULL） |
| `CONFIG_LTO_CLANG_FULL` | `is not set` | 同上 |
| `CONFIG_LTO_NONE` | `is not set` | 未彻底关 LTO |
| `CONFIG_CFI_CLANG` / `CONFIG_CFI_CLANG_SHADOW` | `=y` / `=y` | KCFI 阴影调用检查保留 |
| `CONFIG_SHADOW_CALL_STACK` | `=y` | 保留 |
| `CONFIG_MODULE_SIG` | `=y` | 模块签名机制保留 |
| `CONFIG_MODVERSIONS` | `=y` | 符号版本（CRC）保留 |
| `CONFIG_KALLSYMS_ALL` | `=y` | 保留 |
| `CONFIG_DEBUG_INFO_BTF` | `=y` | BTF 保留 |
| `CONFIG_ARCH_MEDIATEK` | `is not set` | **GKI 默认**（MTK 支持不在 GKI 内，与 P0 结论一致） |

---

## 5. "不是官方预编译镜像"的额外证据链

1. `configs/manifest_pinned_*.xml` / `docs/P1_SOURCE_IDENTITY.md` 记录了 15 个 repo 项目的完整 commit 表，本次构建树与 tag 一一对应。
2. 构建日志含 Kleaf 自己的动作序列：`Creating kernel config (lto=default;trim)` → `kernel_aarch64_modules_prepare` → `Building kernel (lto=default;trim) @//common:kernel_aarch64` → `ninja: build stopped`（仅在失败时）→ 本次为 `BUILD_OK`。
3. `out/cache/dbe34385/common/` 下存在 `.config`、`Module.symvers`、`include/generated/autoconf.h` 等中间产物（构建后可复查），这是本地实际编译的直接痕迹。
| **未验证（NOT_FOUND）** | 本仓库未保存官方预编译产物或其哈希，**无法做哈希对照**，故不声称「与官方产物不同/相同」；本项可复算性依赖外部下载，本轮不做。 |

---

## 6. 与「能装到手机」的严格区分

- 本次产物是 **arm64 GKI 内核（thin-LTO 变体）**，`Image` 尺寸 38.2 MB、`Image.gz` 14.8 MB，满足 boot 分区 64 MiB 容量约束（余量 45.6 MB，见 `P0_BOOT_PACKAGING_PLAN.md`）。
- 但**该内核不含任何 MT6785 驱动**（`CONFIG_ARCH_MEDIATEK` 未开、5.15 树内无 mt6785 DT/clk/pinctrl），因此**不可能在 begonia 上启动**。它是 P1 的「GKI 构建链验证产物」，不是 bring-up 镜像。
- 本轮**未执行**：fastboot 刷写、boot/dtbo/vbmeta 修改、真机测试。安全边界遵守情况见 `docs/PROGRESS.md`。

---

## 7. 已知偏差与未达成项（诚实记录）

| 项 | 状态 | 原因/证据 |
|---|---|---|
| 官方 full-LTO 构建 | **BLOCKED** | `budget/default` 配置为 `CONFIG_LTO_CLANG_FULL=y`，实测在 15,200,524 KB / 15,282,744 KB（14.5/14.6 GiB）处被 OOM 杀死；**20 GB 是估计值，非实测**；本机 WSL 15 GiB + 4 GiB swap 被 OOM Killer 杀三次（`Error 137`），峰值实测 15,200,524 / 15,282,744 KB。降并行（`--jobs=8`）、`taskset -c 0-7`、`--config=local` 均无效 ⇒ 已有方案均归档（见 `P1_BUILD_TROUBLESHOOTING.md` F10–F12）。 |
| 厂商/私有驱动模块 | NOT_APPLICABLE | GKI 只构建默认 58 个模块（`modules.builtin` 618 行内建），MTK 驱动不在其中（`ARCH_MEDIATEK` 未开） |
| GKI 认证 | NOT_CLAIMED | 本地构建≠Google 认证；且 LTO 模式已偏离 |
| MT6785 适配 | NOT_STARTED | 属 P2；本轮无真机、无刷写 |

---

## 8. 复现命令（最小集）

```bash
cd /home/Fog/projects/begonia-gki-5.15
# 1) 产物存在性与架构/版本校验（只读）
bash scripts/verify_artifacts.sh artifacts/dist_thin
# 2) KMI 符号契约校验（只读）
bash scripts/verify_kmi.sh artifacts/dist_thin
# 3) 重新构建（同配置，增量）
JOBS=16 LOCAL=1 BAZEL_FLAGS='--lto=thin' \
  DIST_DIR=$PWD/artifacts/dist_thin_inc bash scripts/build_gki.sh
# 4) 哈希对比
sha256sum artifacts/dist_thin/{Image,Image.gz,vmlinux} artifacts/dist_thin_inc/{Image,Image.gz,vmlinux}
```

> 注意：不带 `BAZEL_FLAGS='--lto=thin'` 就是官方 full-LTO，本机会 OOM（见 F-series 第 12 条）。

---

## 补充（2026-11-12 16:20）：干净重建产物与 A/B 校验

- 第二个独立产物目录 `artifacts/dist_thin_clean2/`（干净重建，525 s / 8.9 GiB / 32 job）已通过同一套 `verify_artifacts.sh` 的全部结构性检查（架构、magic、版本串、`.ko` 架构、符号可读），即**结构与版本可重复**。
- 哈希层面：`System.map`、`Module.symvers`、`vmlinux.symvers`、`modules.builtin`、`gki-info.txt`、`toolchain_version`、`.config` 两次**完全一致**；`Image`/`Image.gz`/`Image.lz4`/`vmlinux`/58 个 `.ko` 不一致。
- 差异被精确定位到两处：`.notes` 的 20 B `NT_GNU_BUILD_ID` 与 `.init.data` 的 `system_certificate_list`（1,095 B）。根因＝构建期自动生成的模块签名证书（详见 `docs/P1_REPRODUCIBILITY.md`）。
- 结论：**产物"可验证、可结构复现、不可逐位复现"**；对外表述必须使用该口径，不得写成"完全可复现"。
