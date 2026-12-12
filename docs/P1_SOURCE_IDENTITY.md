# P1 源码身份记录（reproducibility anchor）

> 采集时间：2026-11-11 23:43（WSL 本地）。采集方式：`repo forall -c 'git rev-parse HEAD'`（**完全离线**，未触网）。
> 用途：任何一次构建都必须能回溯到这张表里的 commit；`scripts/build_gki.sh` 会用 `afaaa030…` 校验 `common` 的 HEAD。

## 1. 目标定义

| 项 | 值 |
|---|---|
| 目标 GKI 系列 | Android 14 / kernel 5.15（`android14-5.15-2026-10`） |
| 目标 tag | `refs/tags/android14-5.15-2026-10_r1`（annotated tag） |
| **tag 对象** | `d27d302768fb6f8fc21251f4d2b44119406effe8` |
| **tag 指向的 commit（构建基准）** | **`afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`** |
| commit 日期 | `Thu Oct 1 15:53:30 2026 +0000`（"ANDROID: Initialize android14-5.15-2026-10"） |
| 内核版本 | `VERSION=5 / PATCHLEVEL=15 / SUBLEVEL=216 / EXTRAVERSION=`，`NAME = Trick or Treat` |
| manifest 仓库/分支 | `https://android.googlesource.com/kernel/manifest` @ `common-android14-5.15-2026-10` = `79b9a3d0ac08dc64deeb3e973aadb7a4862623ef` |
| 取源路径 | `repo init -b common-android14-5.15-2026-10` + 其余项目 `repo sync`；`common` 单独 `git clone --depth=1 --branch android14-5.15-2026-10_r1`（manifest 中无该 tag 的 ref，必须单独抓） |

## 2. 已检出项目与其 HEAD（离线采集）

| 项目路径 | HEAD | describe |
|---|---|---|
| `build/bazel_common_rules` | `62c496cd1d821948d2f4a7fcf702e54416e5a754` | `android-15.0.0_r0.82-1-g62c496c` |
| `build/kernel`（Kleaf） | `ccc31488bfbfe383b42a5538de70cebfddad693e` | `android-wear-15.0.0_r0.12-41-gccc3148`（2026-11-03 "kleaf: Follow `<linkfile src=".">` in parse_repo_manifest"） |
| `common-modules/virtual-device` | `3bd713568a58641e2c44c41c796836d0f5454f46` | `3bd7135` |
| `external/bazel-skylib` | `f998e5dc13c03f0eae9e373263d3afff0932c738` | `android-15.0.0_r0.6` |
| `external/python/absl-py` | `2f199605a9875340569e039657f8b4c72d51b84d` | `android-15.0.0_r0.6` |
| `external/stardoc` | `e83f522ee95419e55d2c5654aa6e0143beeef595` | `android-15.0.0_r0.6` |
| `kernel/configs` | `07e726fb7d0dc50ba6d8dcbbbe8def8d5ee9c573` | `android-15.0.0_r0.6` |
| `prebuilts/bazel/linux-x86_64` | `7bfbec9e829bbae6816d5f39aba345df76e627c1` | `7bfbec9` |
| `prebuilts/build-tools` | `4649614b4030ad825f2e94401d04526651f44e88` | `4649614` |
| `prebuilts/clang-tools` | `f08a96e4015aed7c0341b880ccd85500b1b44a26` | `f08a96e` |
| `prebuilts/clang/host/linux-x86` | `382db94fa9597402b69e252c36bf9902cc283b82` | `382db94` |
| `prebuilts/gcc/linux-x86/host/x86_64-linux-glibc2.17-4.8` | `f6d40532273c8bd628b960ecc0970c7294c8d891` | `f6d4053` |
| `prebuilts/jdk/jdk11` | `649eec4416e2ed6298af49a56876772767a0e5ae` | `649eec4` |
| `prebuilts/kernel-build-tools` | `e905be252a53d20c52bd9e59df3ff8fdd46b9eab` | `e905be2` |
| `prebuilts/ndk-r23` | `19ac7e4eded12adb99d4f613490dde6dd0e72664` | `19ac7e4` |
| `tools/mkbootimg` | `615a1fced5f8e2755642d30357674d3bfa21b85e` | `android-15.0.0_r0.6` |
| `kernel/common`（单独浅克隆） | 见 `logs/clone_common_v4.log`，必须 == `afaaa030…` | `android14-5.15-2026-10_r1` |

## 3. 工具链（全部来自 prebuilts，不使用系统工具链）

| 工具 | 版本 / 路径 |
|---|---|
| Clang / LLVM | `prebuilts/clang/host/linux-x86/clang-r487747c/bin/clang` ⇒ `Android (10087095, +pgo, +bolt, +lto, -mlgo, based on r487747c) clang version 17.0.2`（`toolchain/llvm-project d9f89f4d16663d5012e5c09495f3b30ece3d2362`） |
| Bazel | `prebuilts/bazel/linux-x86_64/bazel`（自报 `bazel no_version`，真实版本由 Kleaf 的 `bazel.sh` 包装器与 `.bazelversion` 决定） |
| JDK | `prebuilts/jdk/jdk11/linux-x86` ⇒ `openjdk version "11.0.15" 2022-04-19`（`Android_PDK` build `11.0.15+0-8484286`） |
| Kleaf 入口 | `sources/gki/tools/bazel` → `build/kernel/kleaf/bazel.sh`（801 B 包装脚本）；`WORKSPACE` → `build/kernel/kleaf/bazel.WORKSPACE` |
| Host | WSL2 Ubuntu 24.04.4，32 vCPU，15 GiB RAM + 4 GiB swap，`/` 840 GB 可用 |

## 4. 必须记录但当前**尚不可复现**的项

1. ~~`kernel/common` 的最终 HEAD 尚未落盘~~ → **已落盘（2026-11-11 23:48:26）**：`sources/gki/common` HEAD = `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`，`git describe --tags` = `android14-5.15-2026-10_r1`，Makefile = 5.15.216，工作区 0 改动；`scripts/build_gki.sh` 仍硬校验 `EXPECT_COMMIT`，不匹配直接退出。
2. `repo manifest -r` 仍**无法离线生成**（common 项目对象曾被 repo 清理删除；`repo manifest -r` 需解析全部项目而失败）。替代方案：本表 §2 + `configs/manifest_unpinned.xml`（原始 manifest，可复现「要哪些项目」）+ 逐项目 `git rev-parse HEAD`（§2 表，已全部落盘，可作为事实上的 pinned 清单）。
3. manifest 中 `prebuilts/gcc/linux-x86/host/x86_64-linux-glibc2.17-4.8` 只用于 host 侧（x86_64），aarch64 交叉编译器是 `prebuilts/clang` 内的 LLD，不走 GCC。

## 5. 复现同一份源码的最小步骤

```bash
export http_proxy=http://127.0.0.1:7897 https_proxy=$http_proxy GIT_TERMINAL_PROMPT=0
mkdir -p ~/projects/begonia-gki-5.15/sources/gki && cd $_
repo init -u https://android.googlesource.com/kernel/manifest -b common-android14-5.15-2026-10
repo sync -c -j8 --no-clone-bundle --optimized-fetch      # 本出口会 429，见 P1_BUILD_TROUBLESHOOTING.md
git clone --depth=1 --branch android14-5.15-2026-10_r1 \
  https://android.googlesource.com/kernel/common ./common    # 绕开全历史
git -C common rev-parse HEAD   # 必须 == afaaa030ccf44c4ee1b97f22b8e463db7257ee7c
```
