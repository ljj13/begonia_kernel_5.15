# P2.29 Begonia「固定测试证书」可复现（验收）构建

- 时间：2026-12-13（WSL2 Ubuntu-24.04，内核树 `sources/gki/common` @ `49b2f247c4262620e65480eb2ee826ad552da50b`，分支 `port/begonia-5.15-bringup`）
- 状态：**机制已实现 + 参数可用性检查通过（`ANALYSIS_OK`）**；两次独立完整构建由父代理串行执行（本轮按要求未跑完整构建）。
- 产物定位：**正常开发产物** = `//common:kernel_aarch64_begonia{,_dist}`（不改动）；**验收产物** = `//repro/begonia:kernel_aarch64_begonia_repro_dist`（新增，additive）。

## 1. 继承自 P1 的机制（文件:行号）

- 根因：`docs/PROGRESS.md:38`（P1 结论）——`common/certs/Makefile:65` 只在 `CONFIG_MODULE_SIG_KEY == "certs/signing_key.pem"` 时定义「现场生成 pem」规则，`signing_key.x509` 只是从该 pem 抽取证书；因此**提供一个已含证书的合一 pem**，两次构建的签名链路即逐位一致。
- P1 实现：`sources/gki/repro/BUILD.bazel:23-31`（`kernel_aarch64_repro_build_config`）、`:33-73`（`kernel_aarch64_repro`），关键 `:66 module_signing_key = "certs/signing_key.pem"`。
- P1 驱动：`scripts/build_repro.sh`（git HEAD 版本，40-60 行）——`tools/bazel build` 后由脚本**手工**从 `bazel-bin` 拷 9 个产物 + `.config`；bazel 参数为 `--config=local --cache_dir="$GKI/out/cache"`（**共享 cache**），`--clean` 只清 bazel。
- P1 结果：`docs/PROGRESS.md:40` 两次 `--clean` 构建 9 产物 + `.config` 全部逐位一致（`IDENTICAL_ALL_ARTIFACTS`）。
- 本次改进：P1 的「独立」依赖 `clean`，且 Kleaf `cache_dir` 仍是工作区共享路径；P2.29 改为**每构建独立 `--output_root`**（cache 随之独立）+ 显式禁用 disk cache，见 §7。

## 2. Begonia 专用 repro 目标（additive，不动官方目标）

- 新包 `sources/gki/repro/begonia/BUILD.bazel`：
  - `:63` `kernel_aarch64_begonia_repro_build_config`（srcs 顺序：`//common:set_kernel_dir_build_config` → `:build.config.begonia.repro` → `//build/kernel/kleaf:gki_build_config_fragment`）；
  - `:73` `kernel_aarch64_begonia_repro`：`build_config` 同上、`:85 defconfig_fragments = ["//common:arch/arm64/configs/begonia_gki_defconfig"]`、`:86 module_signing_key = "certs/signing_key.pem"`、`:76 implicit_outs`（`scripts/sign-file`、`certs/signing_key.x509`，**刻意不含 `certs/signing_key.pem`**，保证用固定密钥）、`collect_unstripped_modules/strip_modules/keep_module_symvers` 与设备目标一致、`make_goals` 含 `Image/Image.gz/Image.lz4/modules` 与两棵 DTB；
  - `:96-101` `kernel_aarch64_begonia_repro_dist`（`copy_to_dist_dir`, `flat = True`）。
- 配置来源：`sources/gki/repro/begonia/build.config.begonia.repro`（26 行）与 `//common:build.config.begonia` 功能等价（同样的 `build.config.{common,aarch64,gki}` 串联 + `FILES` 追加 `Image.lz4/Image.gz`），存在意义是让 repro 包**自有** src，避免构建定义依赖开发者随时会改的文件；两者 sha256 一起 pin。
- 官方目标保持原样：`sources/gki/common/BUILD.bazel:851-859`（build_config）、`:861-878`（kernel_build）、`:880-887`（dist）、`:831-847`（DTBS/module_outs/make_goals）。
- 固定项清单：`sources/gki/repro/begonia/pins.env`（36 行）= 内核 commit/branch、外层仓库 commit、`begonia_gki_defconfig` sha256、`build.config.begonia` sha256、本包 `BUILD.bazel`/`build.config.begonia.repro` sha256、clang 目录与版本串、bazel 二进制 sha256、证书/私钥/合一 PEM sha256 + 证书指纹。

## 3. 与正常构建的完整差异

| 项目 | 正常开发构建 | repro 验收构建 |
|---|---|---|
| bazel 目标 | `//common:kernel_aarch64_begonia_dist` | `//repro/begonia:kernel_aarch64_begonia_repro_dist` |
| 模块签名密钥 | 构建时 `certs/signing_key.pem` 现场生成（随机）→ 不可复现 | 仓库内固定 `repro/begonia/certs/signing_key.pem`，`CONFIG_MODULE_SIG_KEY="signing_key.pem"`（相对名） |
| defconfig | `begonia_gki_defconfig` | 同一文件（sha256 pin 校验，漂移即 FATAL） |
| MODULE_SIG / MODULE_SIG_ALL / CFI / SCS / MODVERSIONS / MODULE_SIG_FORCE | 保持 | **完全保持一致**（同一 build.config 链 + Kleaf 默认值，未加任何关闭项） |
| LTO | 视命令行 | 默认 `thin`（可 `LTO=` 覆盖；不影响可复现性） |
| 源码 | 工作树可脏 | `common` HEAD 必须 == pin 且 `dirty=0`，`sources/gki` 下受跟踪文件无改动，否则 FATAL（`FORCE=1` 可越过并记入 BUILDINFO） |
| 工具链 | 工作区 clang | 同一 kleaf 自带 clang：`sources/gki/prebuilts/clang/host/linux-x86/clang-r487747c/bin/clang` = `Android (10087095, +pgo, +bolt, +lto, -mlgo, based on r487747c) clang version 17.0.2`；bazel = `sources/gki/prebuilts/bazel/linux-x86_64/bazel` sha256 `83005c74…4f8d`（wrapper `tools/bazel` → `build/kernel/kleaf/bazel.sh`），版本串 `development version`（AOSP 预编译） |
| 构建状态 | 复用 `out/` 缓存 | 每次独立 `OUTPUT_ROOT` + `clean --expunge`（见 §7） |
| dist 目录 | 仅产物 | 产物 + `Module.symvers`/`.config`/`modules.dep|alias|symbols` + `BUILDINFO.txt` + `MANIFEST.txt`（逐文件 sha256），并用证书 DER 指纹断言签名链 |
| 用途 | 日常开发/刷机验证 | 只做「验收/对比」，**不用于刷机** |

## 4. 私钥处理（严禁外泄）

- 位置：`sources/gki/repro/begonia/certs/`：`key.pem`(0600)、`signing_key.pem`(0600，私钥+证书合一)、`cert.pem`(0644)、`cert-metadata.txt`。生成方式：`openssl req -new -x509 -newkey rsa:4096 -days 36500`，扩展 = `basicConstraints=critical,CA:TRUE` + `subjectKeyIdentifier` + `authorityKeyIdentifier`（与 P1 证书一致），`CN=Begonia device repro test key (NOT FOR DEVICE TRUST)`。
- git 覆盖（双保险）：仓库根 `.gitignore:2` `/sources/` 已整体忽略工作区；另外 `certs/.gitignore` = `*` + `!.gitignore`，即使将来 un-ignore `sources/` 也不会把私钥纳入。
- 运行时拦截：`scripts/build_repro.sh:203-205` 用 `git ls-files --error-unmatch …/certs/key.pem` 检查，若被跟踪即 `FATAL: PRIVATE KEY IS TRACKED`；`:355-357` 在 `DIST_DIR` 内 `grep 'PRIVATE KEY'`，命中即拒绝收尾。
- 不进交付目录/报告：`DIST_DIR` 由调用者指定（建议 `artifacts/`，本工程 `.gitignore` 已忽略 `/artifacts/`），脚本不会把 `certs/` 拷进 dist；文档只记录证书指纹与 sha256（公钥信息）。本轮**未执行 git add/commit/push**，也未刷机。

## 5. 参数可用性检查（已执行，不编译内核）

命令（在项目根执行）：

```bash
bash scripts/build_repro.sh --check
```

该模式三步：`bazel build --nobuild`（分析阶段）→ `bazel query //repro/begonia:all` → `bazel aquery` 校验配置动作里确实注入了固定密钥，并断言 `bazel-bin` 落在 `OUTPUT_ROOT` 内。实测输出（`logs/repro_analysis_20261213_034332.log`，最后一次运行）：

```text
--- [1/3] bazel build --nobuild //repro/begonia:kernel_aarch64_begonia_repro_dist (analysis only) ---
analysis rc=0
--- [3/3] aquery: fixed signing key is an input of the config action ---
--set-str MODULE_SIG_KEY signing_key.pem
for fragment in common/arch/arm64/configs/begonia_gki_defconfig
evidence: MODULE_SIG_KEY set-str hits=1, defconfig fragment hits=1, env template refs=4
bazel-bin:   /home/Fog/projects/begonia-gki-5.15/out/repro/analysis/bazel/output_user_root/…/execroot/__main__/bazel-out/k8-fastbuild/bin
isolation:   bazel-bin is under OUTPUT_ROOT (ok)
ANALYSIS_OK target=//repro/begonia:kernel_aarch64_begonia_repro_dist kernel_target=//repro/begonia:kernel_aarch64_begonia_repro
```

说明：`--nobuild` 只做 load/analysis，不执行编译，因此不能替代真实构建；`aquery` 证明 Kleaf 生成的 `KernelConfig` 动作包含 `scripts/config --set-str MODULE_SIG_KEY signing_key.pem`，并且 defconfig fragment 走的是 `begonia_gki_defconfig`。脚本定稿后该检查连续 4 次稳定 `ANALYSIS_OK`（日志 `logs/repro_analysis_20261213_0334*.log`、`…_034057.log`）。

## 6. 两次独立构建（父代理执行）

```bash
cd /home/Fog/projects/begonia-gki-5.15
CLEAN=1 DIST_DIR=$PWD/artifacts/repro_a bash scripts/build_repro.sh
CLEAN=1 DIST_DIR=$PWD/artifacts/repro_b bash scripts/build_repro.sh
bash scripts/build_repro.sh --compare artifacts/repro_a artifacts/repro_b | tee logs/compare_repro_ab.log
```

默认 `JOBS=6`、`LTO=thin`、`CLEAN=1`；可 `JOBS=16` 提速（不影响结果）。每个 `DIST_DIR` 必须为空（`FORCE=1` 才允许复用）；成功标志 `REPRO_BUILD_OK`，比较成功标志 `COMPARE_IDENTICAL`。

## 7. 「完全独立」如何保证

1. `scripts/build_repro.sh:219` `KLEAF=(tools/bazel --output_root="$OUTPUT_ROOT")`：`OUTPUT_ROOT` 默认 `out/repro/<dist 名>`，每个构建得到**独立 bazel output_base**（独立 action cache、execroot、`bazel-bin`）。
2. Kleaf 的 `OUT_DIR` cache 随 `output_root` 走：`build/kernel/kleaf/bazel.py:168` 定义 `absolute_cache_dir = <output_root>/cache`，`:322` 把 `cache_dir.bazelrc` 写到 `<output_root>/bazel/`，因此 Kbuild 的 `out/` 中间产物也按构建隔离（§5 的 `bazel-bin` 路径已证明）。
3. `scripts/build_repro.sh:226` 显式 `--disk_cache=`（空）→ 关闭 Bazel 磁盘缓存，两次构建之间零复用；工程内无 remote cache 配置。
4. `CLEAN=1`：`bazel clean --expunge` + `rm -rf $OUTPUT_ROOT`（`scripts/build_repro.sh:268-278`），且拒绝非空 `DIST_DIR`；即「空 output_base + 空 Kleaf cache + 空 dist」。
5. 每次构建前校验源码 commit/干净度 + 4 个构建定义文件 + 3 个密钥文件 sha256（`scripts/build_repro.sh:185-206`），任何漂移 FATAL。
6. 残余共享仅限工具链/源码树（只读）与工作区 `out/` 下的 bazel 便捷符号链接（指向各自 `output_root`），不含任何可被复用的编译产物。

## 8. 逐项比较清单（`--compare A B`）

`MANIFEST.txt` 每行「文件名 TAB 字节数 TAB sha256」，`--compare` 逐文件 join 后判定 SAME/DIFF/ONLY-ONE，并额外按类别汇总：

- `Image`、`Image.gz`、`Image.lz4`、`vmlinux`、`System.map`
- `Module.symvers`、`vmlinux.symvers`
- `.config`（并打印 diff 前 20 行）
- 两棵 DTB：`mt6785.dtb`、`mt6785-begonia.dtb`
- 全部 `*.ko`（逐个 + 计数）
- 模块依赖清单：`modules.dep`、`modules.alias`、`modules.symbols`、`modules.builtin`、`modules.builtin.modinfo`
- 其他：`signing_key.x509`（证书指纹 `07:A9:B7:F6:…:1F:37` 已在构建时断言）
- `BUILDINFO.txt` / `MANIFEST.txt` 含时间戳与主机信息，**已从 MANIFEST 排除**，不参与逐位比较。

判定：`files_diff=0` 且无 `DIFF/ONLY-ONE` → `COMPARE_IDENTICAL`；`.config` 若跨机器构建会因 `ROOT_DIR` 路径不同而 DIFF（本机两次构建不受影响）。

## 9. 风险与未解问题

- **repro 包不在 git 里**：仓库根 `.gitignore:2` `/sources/` 整体忽略 Kleaf 工作区，故 `repro/begonia/*` 与 `build.config.begonia.repro` 只能靠 `pins.env` 的 sha256 自证；交付/交接时必须随包拷贝，若他人改动这些文件不会被 git 发现（pins 校验会 FATAL，属可检出）。建议 P3 把构建定义移到受版本控制的目录或纳入交付清单。
- 完整两次构建未执行（按任务分工由父代理串行跑）；`--nobuild` 不能证明链接期/签名期行为，只能证明 Bazel 接受配置。
- 未上机、未做 ABI/KMI 兼容性校验（设备内核本身非 KMI 合规，`trim_nonlisted_kmi` 未开启）；验收产物仅供比对，**禁止刷机**。
- 证书为一次性测试材料（`notBefore=2026-12-12`，100 年有效期），与任何设备信任链无关；私钥若泄漏只需重新生成并更新 `pins.env`（会改变 `Module.symvers`/`.ko` 签名，故不可与既有验收产物混比）。
