# P1 Full-LTO 最终报告（官方 GKI 5.15.216 ARM64，本机编译）

> 生成时间：2026-11-13 01:40（Asia/Singapore）
> 目标 tag：`android14-5.15-2026-10_r1`（tag 对象 `d27d302768fb6f8fc21251f4d2b44119406effe8`，peeled commit `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`）
> 结论一句话：**在本机（WSL2 Ubuntu 24.04，24 GB RAM + 8 GB swap）用官方 Kleaf 入口、官方默认配置（full LTO + CFI + SCS）成功编译出 Linux 5.15.216 ARM64 GKI 内核产物，退出码 0，产物验证 PASS=21 / FAIL=0。这是本机自编译产物，不是 Google 官方预编译镜像，也不等于已获得 Google GKI 认证。**

---

## 1. 为什么之前失败、这次成功

| 轮次 | 时间 | 内存配置 | LTO | 结果 | 峰值 RSS |
|---|---|---|---|---|---|
| A1 | 11-11 23:48 | 15 GiB + 4 GiB swap | full（默认） | `BUILD_FAILED`（4 条 error，无 OOM 记录） | 14.59 GB |
| A2 | 11-12 00:11 | 15 GiB + 4 GiB swap | full | `Killed` / `Error 137`（vmlinux 链接） | 15,200,524 KB |
| A3 | 11-12 00:34 | 15 GiB + 4 GiB swap，`taskset -c 0-7` | full | `Killed` / `Error 137` | 15,282,744 KB |
| A4 | 11-12 00:56 | 15 GiB + 4 GiB swap | **thin**（`--lto=thin`） | `BUILD_OK`（459 s） | 8,131,264 KB |
| **A7** | **11-13 01:09** | **24 GiB + 8 GiB swap** | **full（官方默认）** | **`BUILD_OK`（1,426 s）** | **24,581,856 KB（23.44 GiB）** |

**根因判定（实测，不是推测）**：官方 GKI 默认 `CONFIG_LTO_CLANG_FULL=y`，`ld.lld` 单进程做全量 LTO 链接时 RSS 峰值 **16.6 GB**，整机峰值 **23.44 GiB**；15 GiB 环境下无论怎么降并行（`--jobs`/`--make_jobs`/`taskset`）都会在 vmlinux 链接阶段被 OOM killer 杀掉——A2/A3 的峰值几乎相同（15.20 GB / 15.28 GB）证明**内存需求与并行度无关**，是单进程内在开销。

**A7 期间的内存事实**：`MemTotal 24,605,876 kB`（23.47 GiB）、Swap 8 GiB（`/dev/sdc`，`swapFile=G:\WSL\swap.vhdx`）、cgroup `memory.max = max`（无额外限制）；构建峰值 24,581,856 KB，其中 swap 峰值用量 1,797 MB ⇒ **24 GB 是"刚好够"的配置，不是宽裕配置**。

---

## 2. 构建身份（可复现的最小输入集）

| 项 | 值 |
|---|---|
| 宿主 | Windows 11 + WSL2，内核 `6.18.58.1-microsoft-standard-WSL2`，Ubuntu 24.04.4 LTS |
| CPU / 内存 | 32 vCPU（i9-13980HX）/ 24 GiB + 8 GiB swap |
| 磁盘 | `/` 814 GB 可用（ext4，非 NTFS 挂载点） |
| 源码根 | `/home/Fog/projects/begonia-gki-5.15/sources/gki` |
| manifest 分支 | `common-android14-5.15-2026-10` @ `79b9a3d0ac08dc64deeb3e973aadb7a4862623ef` |
| `common` | `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`（`git status --porcelain` 干净） |
| `build/kernel`（Kleaf） | `ccc31488bfbfe383b42a5538de70cebfddad693e` |
| clang | `prebuilts/clang/host/linux-x86` @ `382db94fa9597402b69e252c36bf9902cc283b82` = **r487747c / clang 17.0.2 / LLD 17.0.2** |
| bazel | `prebuilts/bazel/linux-x86_64` @ `7bfbec9e829bbae6816d5f39aba345df76e627c1` |
| JDK | `prebuilts/jdk/jdk11` @ `649eec4416e2ed6298af49a56876772767a0e5ae` |
| 构建入口 | `tools/bazel run //common:kernel_aarch64_dist -- --dist_dir=<DIST>` |
| 关键参数 | `--lto=default`（= full）、`--jobs=8`、`--make_jobs=8`、`--config=local`、`--cache_dir=$GKI/out/cache` |
| 退出码 / 耗时 | **0 / 1,426 秒（23 分 46 秒）** |
| 日志 | `logs/build_20261113_010911.log`；采样 `logs/build_20261113_010911_peak.txt` |

生成配置（`artifacts/dist_full.config`，191,290 B，SHA-256 `732179307b3e…`）关键项：

```
CONFIG_LTO_CLANG_FULL=y
CONFIG_CFI_CLANG=y
CONFIG_SHADOW_CALL_STACK=y
CONFIG_MODULE_SIG=y
CONFIG_MODVERSIONS=y
CONFIG_TRIM_UNUSED_KSYMS=y
# CONFIG_ARCH_MEDIATEK is not set
```

> 与 thin 轮次相比，**没有关闭任何加固项**：CFI、SCS、MODULE_SIG、MODVERSIONS、TRIM_UNUSED_KSYMS 全部保持官方默认。

---

## 3. 产物清单与 SHA-256（`artifacts/dist_full/`，94 个条目 / 约 1.0 GB）

| 文件 | 大小 (B) | SHA-256 |
|---|---|---|
| `Image` | 43,493,888 | `f9f8e4176ffcb4f7e1b6485c8d32c4aa57d00ed594d76d46898460b8333ffb0a` |
| `Image.gz` | 17,288,026 | `eccb5f46a5dc2bd9d60e4183b78e82a847ce0a163fb4c898f23e31c8971745f4` |
| `Image.lz4` | 20,773,915 | `b57769ca4a90ba70cdd3b4f9c6db8db2445179e175ebd75e26e8b01f6607e296` |
| `vmlinux` | 438,749,840 | 见 `configs/artifacts_sha256_20261113_013415.txt` |
| `System.map` | 6,704,454 | `eb8548fbdeefa780e5a582a2eadd1cd6910576aae557c2f98c86a37d74a8806d` |
| `kernel_aarch64_Module.symvers` | 436,076 | 见清单 |
| `vmlinux.symvers` | 412,261 | 见清单 |
| `abi_symbollist` | 659,275 | `8adaced2bd641453711f96ea910d1f708a39286132825232f5b0d4c25779cd30` |
| `abi_symbollist.report` | — | `e2e46c695993e188306f540606a04305697ae3d8dcff1cd5e10ca1581c17ef96` |
| `.ko` 模块 | 58 个 | 见清单 |
| `boot.img` / `boot-gz.img` / `boot-lz4.img` / `boot-img.tar.gz` | — | 见清单 |

完整 94 条清单：`configs/artifacts_sha256_20261113_013415.txt`（`sha256sum -c` 94/94 OK）。

**full-LTO 与 thin-LTO 的体积差异（同一源码、同一工具链）**：

| 产物 | thin（A4） | full（A7） | 变化 |
|---|---|---|---|
| `vmlinux` | 528,758,088 | 438,749,840 | **−17.0%** |
| `Image` | 38,246,912 | 43,493,888 | +13.7% |
| `System.map` | 8,932,838 | 6,704,454 | −24.9% |

> `vmlinux` 变小符合 full LTO 的跨 TU 内联/去重预期；`Image` 变大与 LTO 后段布局/对齐变化有关，两者不矛盾。

---

## 4. 验证结果

### 4.1 产物验证（`scripts/verify_artifacts.sh artifacts/dist_full`）

```
== 汇总: PASS=21 FAIL=0 ==
VERIFY_OK
```

覆盖项（21 条）：文件存在与非空、`Image` magic `0x644D5241`@0x38、`Image.gz` 解压后与 `Image` 等长、`Image.lz4` 可解、`vmlinux` 为 aarch64 ELF、`System.map` 含 `_text`、58 个 `.ko` 均为 aarch64、版本串 `5.15.216`、`.config` 与本地中间树一致（`732179307b3e…`）、防预编译冒充六项（存在性/版本串/时间窗/中间树绑定）等。

关键判定：

- `file artifacts/dist_full/Image` → `Linux kernel ARM64 boot executable Image, little-endian, 4K pages`
- `file artifacts/dist_full/vmlinux` → `ELF 64-bit LSB pie executable, ARM aarch64, … BuildID[sha1]=9981bfc13c93d0c80cff991d67023267fc07…`
- `strings vmlinux | grep 'Linux version'` → `Linux version 5.15.216-android14-11-maybe-dirty (build-user@build-host) (Android (10087095, +pgo, +bolt, +lto, -mlgo, based on r487747c) clang version 17.0.2 …, LLD 17.0.2) #1 SMP PREEMPT Thu Jan 1 00:00:00 UTC 1970`
- `gki-info.txt` → `kernel_release=5.15.216-android14-11-maybe-dirty`
- `toolchain_version` → `r487747c`

### 4.2 KMI 验证（`scripts/verify_kmi.sh artifacts/dist_full`）

```
SUMMARY result=PASS checks=7 pass=5 fail=0 skip=1 warn=0 info=1
        symsrc=tier1 symfile=kernel_aarch64_Module.symvers
        ref_syms=7032 build_syms=6927 build_all_syms=7268
        missing=0 extra=236 version=5.15.216-android14-11-maybe-dirty
```

- **`missing=0`**：目标 tag 的 KMI（7,032 条）在本产物中全部存在且 CRC 一致。
- **`extra=236`**：产物额外导出 236 条非 KMI 符号，成因与性质见 `docs/GKI_KMI_FEASIBILITY.md` §11（228 条来自 GKI 模块、8 条来自 vmlinux；227 条在 protected exports 列表内；未签名 vendor 模块运行时拿不到，`kernel/module.c:1451-1456` → `-EACCES`）。
- 构建期两项 KMI 检查（`kmi_symbol_list_strict_mode`、`kmi_symbol_list_violations`）标记文件均为 0 B = 通过；但**未运行 `_abi` target**，`.stg` 未被构建流程比对——这一点在 §6 的边界声明中如实保留。

---

## 5. 与"官方 GKI 交付物"的差异（必须如实声明）

| # | 差异 | 影响 |
|---|---|---|
| 1 | `kernel_release` 含 `-maybe-dirty` 后缀 | 来自 Kleaf `stamp.bzl:62` 的 `stable_scmversion_cmd = "echo '-maybe-dirty'"`（默认 `--config=nogit`），**不是源码脏**（`common` 工作树干净、`git describe --dirty` = `android14-5.15-2026-10_r1`）。可用 `--config=stamp` 消除。 |
| 2 | 未运行 ABI 监控 target（`_abi`/`abi_gki_aarch64.stg` 比对） | 只做了 strict_mode + violations 两项构建期检查 |
| 3 | 未做真机加载验证 | 本阶段禁止刷机，且 begonia 的 bootloader 只认 header v2（见 `docs/BOOT_CHAIN_ANALYSIS.md`） |
| 4 | 非 Google 官方构建环境 | 本机 WSL2 + 官方 prebuilts；**不构成 Google GKI 认证** |

**明确回答任务书要求的问题**：本轮**已取得真正由本机编译的 Linux 5.15.216 ARM64 GKI 内核**（full-LTO、官方默认配置、退出码 0、产物验证通过、SHA-256 已记录）。**这不等于 Redmi Note 8 Pro 已适配或能启动该内核**——设备侧适配属于 P2，且当前 bootloader 无法加载标准 GKI 交付物（header v3/v4 BLOCKED）。

---

## 6. 复现命令（最小集）

```bash
cd /home/Fog/projects/begonia-gki-5.15
# 1) 环境自检（只读）
bash scripts/check_env.sh
# 2) 源码同步（幂等；common 走浅克隆通道）
bash scripts/sync_sources.sh
# 3) 官方 full-LTO 构建（24 GB 内存环境；脚本在 MemTotal<20GB 时会自动降级为 thin 并打印偏离声明）
JOBS=8 DIST_DIR=$PWD/artifacts/dist_full bash scripts/build_gki.sh
# 4) 产物验证 + SHA-256 清单
bash scripts/verify_artifacts.sh artifacts/dist_full
# 5) KMI 验证
bash scripts/verify_kmi.sh artifacts/dist_full
```

---

## 7. 证据索引

| 证据 | 路径 |
|---|---|
| 构建日志（1,426 s，退出码 0） | `logs/build_20261113_010911.log` |
| 内存/进程采样（峰值 24,581,856 KB） | `logs/build_20261113_010911_peak.txt` |
| 产物 SHA-256 清单（94 条） | `configs/artifacts_sha256_20261113_013415.txt` |
| 生成配置归档 | `artifacts/dist_full.config` |
| 产物验证日志 | `logs/verify_20261113_013357.log`、`logs/verify_20261113_013415.log` |
| KMI 验证日志 | `logs/gki/kmi_verify_20261113_013417.log` |
| 产物目录 | `artifacts/dist_full/`（94 条目） |
| 源码身份 | `docs/P1_SOURCE_IDENTITY.md` |
| 故障与排障 | `docs/P1_BUILD_TROUBLESHOOTING.md`（F1–F14） |
