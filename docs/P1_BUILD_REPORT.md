# P1 构建报告（P1.1–P1.3）

> 目标：在本机用 **官方 GKI 源码 + 官方 Kleaf/Bazel 工具链** 真正编译出 Linux 5.15.216 ARM64 内核，并留下可复现证据。
> 结论：**已取得本机编译的 5.15.216 ARM64 GKI 内核产物**（`Image`/`Image.gz`/`vmlinux`/58 个 `.ko`/ABI 元数据），但 **LTO 模式为 thin**（官方模板默认 full-LTO，本机内存不足，见 §6）；**未获得 Google GKI 认证**，**未在 Redmi Note 8 Pro 上做任何刷写/启动测试**。

---

## 1. 构建环境（实测）

| 项 | 值 |
|---|---|
| 宿主 | Windows 11（31.6 GB 物理内存，构建时 WSL 上限 15 GiB） |
| WSL | Ubuntu 24.04.4 LTS，WSL2 内核 6.18.58.1-microsoft-standard-WSL2，ext4 根分区 857 GB 可用 |
| CPU | 32 vCPU（i9-13980HX，16C32T），构建用 `--jobs=16` |
| 内存 | 15 GiB RAM + 4 GiB swap（`free -g` 实测；`.wslconfig` 未设 memory/swap） |
| 工具链 | 全部来自 repo 同步的 prebuilts：clang **17.0.2 (r487747c)**、LLD 17.0.2、Bazel（`prebuilts/bazel/linux-x86_64`）、JDK 11.0.15、mkbootimg/dtc 等 |
| 网络 | `http_proxy/https_proxy=http://127.0.0.1:7897`（mirrored 模式下仍显式导出） |
| 源码树 | `/home/Fog/projects/begonia-gki-5.15/sources/gki`（repo 工作区，`common` 为浅克隆独立仓库） |
| 构建输出 | `sources/gki/out/`（bazel output_base + `out/cache/<hash>/` 内核中间树） |
| 发行目录 | `artifacts/dist_thin/`（thin-LTO 成功产物）、`artifacts/dist_thin_inc/`（增量重建） |

---

## 2. 源码获取（P1.1）—— 过程与踩坑

目标：`kernel/manifest` 分支 `common-android14-5.15-2026-10`（79b9a3d0…）+ `kernel/common` tag `android14-5.15-2026-10_r1`。

| 步骤 | 结果 | 备注 |
|---|---|---|
| `repo init -b refs/tags/android14-5.15-2026-10_r1` | **失败/卡死** | manifest 仓**没有**该 tag（`git ls-remote` 只有分支），init 挂在 hrtimer 休眠 |
| `repo init -b common-android14-5.15-2026-10` | 成功（3 次退避后） | 分支 tip 79b9a3d0…，superproject 指向 `common` 的**分支**而非 tag |
| `repo sync -c -j8` | **三次全部失败 rc=1** | `HTTP 429 curl 22`、`curl 56 GnuTLS recv error (-110)`，失败项恒定是 `common` |
| 单项目 `repo sync -c -j1 --fail-fast kernel/common` | 0 字节假死 | `/proc/<pid>/io` rchar 10 s 不变；`ss` 显示 ESTAB 但无数据 |
| 镜像探测 | USTC `mirrors.ustc.edu.cn/aosp/kernel/common.git` **200**（`info/refs` 1,007,551 B / 0.8 s）；TUNA 404；GitHub `aosp-mirror/kernel_common` 无该 tag | 用 USTC 的 refs advertisement 把 tag/commit 身份钉死 |
| 最终方案 | **其余项目 repo sync + common 单仓库浅克隆**：`git clone --depth=1 --branch android14-5.15-2026-10_r1 https://android.googlesource.com/kernel/common`（1.5 GB / 78,501 objects，约 200 MB 传输）→ 校验 HEAD → `mv -T` 进 `sources/gki/common` | 脚本 `clone_common_v4.sh`，日志 `logs/clone_common_v4.log`，23:48:26 完成 |

**身份钉死**（这是后续一切验证的锚点）：
- tag 对象 = `d27d302768fb6f8fc21251f4d2b44119406effe8`
- peeled **commit = `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`**（`^{}` 行、gitiles JSON `commit` 字段、clone 后 `rev-parse HEAD` 三处一致）
- 分支 `android14-5.15-2026-10` 已前移到 `7394b2464d370a18c5f8e914def5505b8dc942d1`（**该值记录于 2026-11-11 22:58；分支 tip 会移动**，交付与复现一律以 tag/commit `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c` 为准，`git ls-remote` 与本文不一致属正常）。

---

## 3. 构建尝试完整时间线（含失败）

| # | 时间 | 配置 | 结果 | 耗时 | 峰值 RSS | 日志 |
|---|---|---|---:|---:|---:|---|
| A1 | 11-11 23:48:39 | 默认（=full LTO）、`--jobs` 未限、`--dist_dir` | **FAILED**（`Killed` / `Error 137`） | ~1,100 s | 14.59 GB | `logs/build_20261111_234839.log` |
| A2 | 11-12 00:11:15 | `JOBS=8`、`--lto` 默认 | **FAILED**（`make[1]: *** [.../Makefile:1309: vmlinux] Error 137`） | 1,155 s | 15,200,524 KB | `logs/build_20261112_001115.log` |
| A3 | 11-12 00:34:53 | `JOBS=8 AFFINITY=0-7`（`taskset` 限核）+ full LTO | **FAILED**（同上） | 779 s | 15,282,744 KB（clang/lld 并发峰值仅 3） | `logs/build_20261112_003453.log` |
| A4 | 11-12 00:49:47 | **`BAZEL_FLAGS='--lto=thin'`**、`JOBS=16 LOCAL=1` | **BUILD_OK** | **459 s** | 8,131,264 KB（7.75 GiB） | `logs/build_20261112_004947.log` |
| A5 | 11-12 15:55:31 | 误漏 `--lto=thin`（脚本默认=官方 full） | 人工终止（避免再 OOM） | — | 峰值 7.3 GB 时被 kill | `logs/build_20261112_155531.log`（留作反例） |
| A6 | 11-12 16:07:21 | A4 同配置、`DIST_DIR=artifacts/dist_thin_inc` | **BUILD_OK**（增量） | **65 s** | 1,641,324 KB（1.57 GiB） | `logs/build_20261112_160721.log` |

**首次成功的完整命令**（`scripts/build_gki.sh` 内部等价）：

```bash
cd /home/Fog/projects/begonia-gki-5.15/sources/gki
tools/bazel run //common:kernel_aarch64_dist -- \
  --dist_dir=/home/Fog/projects/begonia-gki-5.15/artifacts/dist_thin \
  --jobs=16 --config=local --cache_dir=$PWD/out/cache --lto=thin
```

（`--dist_dir` 与 `--destdir` 的差异脚本已做自动回退；本树认 `--dist_dir`。）

### 3.1 失败根因（P1.3 分类）

- **类别：资源（内存）**。`default` 配置在 `build.config.gki.aarch64` → `gki_defconfig` 里是 `CONFIG_LTO_CLANG_FULL=y`（生成配置实测），vmlinux 的 full-LTO 链接峰值 >20 GB。
- 排除项：不是并行度过高（降到 `-j8` 仍 OOM，`taskset -c 0-7` 后 clang/lld 并发峰值只有 3 仍 OOM）、不是磁盘（`/` 857 GB 可用）、不是源码损坏（同树换 `--lto=thin` 一次过）、不是 header check 噪声（`usr/include/linux/fuse.h:926 ... without #include <linux/types.h>` 只是 warn）。
- 结论：**15 GiB WSL 装不下官方 full-LTO 链接**，属环境硬限制，已登记 `docs/P0_RISK_REGISTER.md` **R23**。

---

## 4. 构建流程自动化（P1.6 覆盖范围）

| 脚本 | 作用 | 实测 |
|---|---|---|
| `scripts/check_env.sh` | 只读环境自检（工具/磁盘/网络/源码状态），输出 PASS/WARN/FAIL | 27 PASS / 10 WARN / 0 FAIL |
| `scripts/sync_sources.sh` | repo init（幂等+退避）→ sync（重试）→ `repo manifest -r` 固化 → `common` 校验 | 前半成功、`common` 走 v4 浅克隆（已写入脚本注释） |
| `scripts/clone_common_v4.sh` | 双通道浅克隆 `common` 并原子安装 | 成功，`logs/clone_common_v4.log` |
| `scripts/build_gki.sh` | 校验 EXPECT_COMMIT、记录身份/主机/磁盘、3 s 内存采样、跑 Kleaf、失败自动回退 `--destdir`、写 `BUILD_OK`/`BUILD_FAILED` | A4/A6 成功；A1–A3 正确报 FAILED |
| `scripts/verify_artifacts.sh` | 架构/版本/尺寸/符号/SHA-256 全套校验 | PASS=16 / FAIL=0 |
| `scripts/resume.sh` | 依据**真实状态**（.repo/common/Image/进程）决定下一步 | 已验证四种分支 |
| `scripts/verify_kmi.sh` | KMI 契约校验（C0–C6） | PASS，`missing=0` |
| `scripts/e2_build_example.sh` | 外部模块示例构建（带 LTO 对齐 + 并发护栏） | 由 gki-kmi 执行，见 E2 文档 |

---

## 5. 产物（详细验证见 `P1_ARTIFACT_VERIFICATION.md`）

`artifacts/dist_thin/`（94 项 / 917 MB）关键项：

| 文件 | 大小 (B) | SHA-256（前 16） |
|---|---:|---|
| `Image` | 38,246,912 | `b16c858fafbda8f1` |
| `Image.gz` | 14,835,292 | `23a619435b30b87f` |
| `Image.lz4` | 17,719,598 | `9337a926d1ba0498` |
| `vmlinux` | 528,758,088 | `e7d0b37af0352d13` |
| `System.map` | 8,932,838 | `0ebde322032be3c9` |
| `kernel_aarch64_Module.symvers` | 436,076 | `a1aa79203ed0ca64` |
| `vmlinux.symvers` | 412,261 | `c25eb51d1f6c25f2` |

完整清单：`configs/artifacts_sha256_20261112_155401.txt`（66 条）。

---

## 6. 与官方 GKI 的偏差（必须如实声明）

1. **LTO 模式**：官方 `android14-5.15` 模板默认 `CONFIG_LTO_CLANG_FULL=y`；本产物为 `CONFIG_LTO_CLANG_THIN=y`（唯一偏离项）。CFI/SCS/MODULE_SIG/MODVERSIONS/KALLSYMS_ALL/BTF 全部保持官方值。
2. **版本串**：`5.15.216-android14-11-maybe-dirty`（Kleaf `local` 模式的 `-dirty` 后缀来自工作区状态标记，非源码修改；源码 HEAD 与 tag 完全一致）。
3. **未获得认证**：Google GKI 认证需要官方构建流水线与签名，本地复现不具备该效力。
4. **不可启动**：产物不含任何 MT6785 驱动（`ARCH_MEDIATEK` 未开、5.15 树内无 mt6785 DT/clk/pinctrl），**不能用于手机**。

---

## 7. 后续（P1.5 / P2）

- 可复现性：增量重建 65 s、哈希全同（见 `P1_REPRODUCIBILITY.md`）；干净重建（清 `out/cache`）按同一脚本复跑中。
- 若要把 full-LTO 补上：需要把 WSL 内存提到 ≥24 GB（宿主 31.6 GB 物理内存支撑得起），属外部环境变更，**需用户授权**（见 `P1_BUILD_TROUBLESHOOTING.md` F13）。
- P2：MT6785 bring-up 依赖 `docs/P2_BRINGUP_PLAN.md`，第一阶段止于 S4（eMMC 可见），不涉及刷机。

---

## 8. 补充：干净重建（A7，2026-11-12 16:13）

| 项 | 值 |
|---|---|
| 前置 | `cd sources/gki && tools/bazel clean`（清除 `out/cache` 5.0 GB；保留 `common/` 源码与 `out/bazel`） |
| 命令 | `JOBS=16 LOCAL=1 BAZEL_FLAGS='--lto=thin' DIST_DIR=$PWD/artifacts/dist_thin_clean2 bash scripts/build_gki.sh` |
| 日志 | `logs/build_20261112_161300.log` |
| 结果 | **BUILD_OK**，**525 s**，峰值 RSS **9,072,004 KB（8.65 GiB）**，clang/lld 并发峰值 **32** |
| 与首建（A4）对比 | 19 个文件相同 / 75 个不同：`System.map`、`kernel_aarch64_Module.symvers`、`vmlinux.symvers`、`modules.builtin`、`gki-info.txt`、`toolchain_version`、`.config` **SAME**；`Image`/`Image.gz`/`Image.lz4`/`vmlinux`/58 个 `.ko` **DIFF** |

**根因（已在 `docs/P1_REPRODUCIBILITY.md` 逐节证明）**：vmlinux 仅两个节不同 —— `.notes` 的 20 B（`NT_GNU_BUILD_ID`）与 `.init.data` 中 `system_certificate_list`（0xffffffc00a22a300..0xffffffc00a22a84d）内的 1,095 B。该证书由 Kleaf 每次构建**自动生成**（`out/cache/*/common/certs/signing_key.x509`，subject `CN = Build time autogenerated kernel key`，1,357 B），因为 `common/BUILD.bazel` 的 `define_common_kernels()` 未传 `module_signing_key`（`build/kernel/kleaf/impl/kernel_config.bzl:94-100` 只在该属性存在时才覆盖 `MODULE_SIG_KEY`）。证书变 ⇒ 内建证书表变 ⇒ build-id 变 ⇒ Image/`.ko` 哈希变。

**因此**：L1 配置确定性 ✅、L2 增量确定性 ✅（A6 65 s 全同）、**L3 逐位可复现 ❌**；P1.5 记 PARTIAL，不宣称"可复现构建"。
