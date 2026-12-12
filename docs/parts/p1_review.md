# P1 交付独立复核（对抗性，只读）

> 复核人：gki-kmi（task-12）｜对象：`docs/P1_*.md`（725 行）、`scripts/` 五脚本、`artifacts/dist_thin`（首建）与 `artifacts/dist_thin_clean2`（干净重建）、`configs/artifacts_sha256_20261112_155401.txt`
> 方法：**不信文字，只信产物**——尺寸/哈希/计数一律自己重算；文档里的每个数字都回查来源；无法复算的断言单独列出。
> 结论标注：**PASS** / **PARTIAL** / **FAIL**（FAIL = 验收方据此即可拒绝）。
> **复核版本基线**：`scripts/resume.sh` 以 **v2（113 行，2026-11-12 16:39）** 为准——v1（48 行）是 16:28 误起 full-LTO 的事故版本，已不再使用；文档以工作树当前状态（含 Lead 本地提交 `966a195` 与 `P1_BUILD_TROUBLESHOOTING.md` 的 F14 追记）为准。

## 0. 结论速览

| # | 复核项 | 判定 | 一句话 |
|---|---|---|---|
| Q1 | P1.4 九项验证的证据链可否被第三方复算 | **PARTIAL** | 尺寸/哈希/符号口径多数可复算，但存在 1 处自相矛盾的符号类别数、1 处张冠李戴的体积、1 处"清单含全部产物"的失实主张 |
| Q2 | P1.5 的 L1/L2/L3 判定 | **PARTIAL** | L1、L2 成立且可复算；L3 判未达成属正确，但个别措辞越界（把符号契约说成"可复现"）；**根因链成立但未闭环到修复** |
| Q3 | P1.6 五脚本是否真"依据产物状态而非文字" | **PARTIAL** | `resume.sh` **v2 已具备产物状态分流 + 内存护栏**（v1 缺陷已修），但 `build_gki.sh` 仍默认 full-LTO、`check_env.sh` 恒 `exit 0`、`verify_artifacts.sh` §7 防冒充仅存在性；且**全部脚本都缺中断后的孤儿进程清理**（F14） |
| Q4 | KMI 口径残留混用 | **PARTIAL** | 全项目 7,032 已统一（48 处），仅剩 3 处解释性 7,031；但 `P1_ARTIFACT_VERIFICATION.md:70` 的 `FUNCTION 6,429` 与同行 7,032 自相矛盾，属硬错误 |
| Q5 | 凭据泄漏与过度声称 | **PARTIAL** | 凭据扫描干净（命中全部是 `.stg` 符号名）；过度声称 4 处，其中 2 处涉及"官方/可复现" |
| Q6 | 若我是验收方 | — | 见 §6，给出 3 条可直接拒绝的理由 |

**总体**：`PROGRESS.md:128-133` 自己写的"P1 总判定 PARTIAL"是诚实的，我复核后维持 PARTIAL。**P1 未达到"可直接对外交付"的质量**，但核心结论（thin-LTO 能在本机构建出结构正确的 GKI 内核；干净重建 bit-identical 未达成且根因已定位）**成立**。

## 1. Q1｜P1.4 证据链的"可复算性"

**做得到（我实际重算且一致）**：

| 主张 | 我的复算 | 结果 |
|---|---|---|
| `Image` 38,246,912 B | `stat -c%s` | 一致 |
| `Image.gz` 解压后 = `Image` | `gzip -dc \| wc -c` → 38,246,912 | 一致（证明 gz 不是另一个内核） |
| `Image` 是 ARM64 镜像 | magic@0x38 = `41524d64`（"ARM\x64"） | 一致 |
| 58 个 `.ko` | `find -name '*.ko' \| wc -l` = 58 | 一致 |
| dist 94 个顶层条目 | `ls -1 \| wc -l` = 94 | 一致 |
| `System.map` 168,737 行 / `modules.builtin` 618 行 | `wc -l` | 一致 |
| `vmlinux.symvers` 6,927 行 / `kernel_aarch64_Module.symvers` 7,268 行 | `wc -l` | 一致 |
| 66 条 sha256 清单全部校验通过 | `sha256sum -c` | **OK=66 / FAILED=0** |
| 干净重建日志末尾 `BUILD_OK` | `tail logs/build_20261112_161300.log` | 一致 |
| 中间树 `.config` 存在 | `out/cache/dbe34385/common/.config` | 存在 |

**做不到 / 有缺陷**：

1. **`P1_ARTIFACT_VERIFICATION.md:70` 的 `FUNCTION 6,429` 与同行 `7,032` 自相矛盾**（硬错误）。
   实测三种互证：`grep -c 'symbol_type: FUNCTION'` = **6,430**、`OBJECT` = **602**、6,430+602 = **7,032** = `grep -c '^elf_symbol {'` = 唯一名字数。文档同一张表里 6,429+602=7,031≠7,032，**任何读者都会在这里停下**。
2. **`:39`（及 `P1_BUILD_REPORT.md` §5 表）把 `kernel_aarch64_Module.symvers` 写成 412,261 B**，实为 **436,076 B**；412,261 是 `vmlinux.symvers` 的大小。哈希值 `a1aa7920…` 是对的，只有体积串行。
3. **`:30` 称 66 条清单"含全部被验证产物"——不成立**。清单由 `verify_artifacts.sh` §6 的 `find` 模式生成（`Image*`/`vmlinux`/`System.map`/`*.ko`/`modules.*`/`*.config`/`*.xml`/`kmi*`），**天然不含 `*symvers`**；实测未覆盖 28 个文件，其中包含**最关键的两个符号表**（`kernel_aarch64_Module.symvers`、`vmlinux.symvers`）与**全部 boot 镜像**（`boot.img`/`boot-gz.img`/`boot-lz4.img`/`boot-img.tar.gz`）、`system_dlkm*` 7 个、两个 headers tarball、`abi_symbollist*`、`gki-info.txt`、`toolchain_version`、`sbom`、三个 staging tarball。**"完整性由清单保证"这个论证因此缺一环**。
4. **峰值内存口径三处不一致**：A4 8,131,264 KB = **7.75 GiB**（`P1_ARTIFACT_VERIFICATION.md:21` 写 "~7.9 GiB"、`P1_REPRODUCIBILITY.md:37` 写 8.7 GiB）；A7 9,072,004 KB = **8.65 GiB**（文档写 8.9 GiB）；A6 1.57 GiB（1.6 尚可）。同一份交付内两种换算，**读者无法判断 24 GB 门槛该按哪个数估**（这与 R23 的解除条件直接相关）。
5. `:64` 第 12 项 mtime 窗口写 `00:50–00:57`，实测 `00:56:54–00:57:19`——不算错，但窗口宽松到失去"证明构建时序"的作用。
6. `:110` 称"官方发布的 GKI 产物…与本目录任何文件哈希均不同"——**不可复算**（仓库内无官方产物或其哈希，无对照源）。
7. `:126` 写 full-LTO "vmlinux 链接峰值 >20 GB"——**未实测**。实测数据只有 15.2/15.28 GB 被杀（宿主 15 GiB），"20 GB"是从 OOM 反推的估计，不应写成事实。

**判定：PARTIAL**。9 项里 7 项证据可被第三方重算，但有 3 处会直接击穿信任（符号类别数自相矛盾、清单覆盖失实、体积串行）。

## 2. Q2｜P1.5 的 L1/L2/L3 判定

`P1_REPRODUCIBILITY.md` 的三级定义与结论：L1（配置可复现）✅、L2（增量重建字节一致）✅、L3（干净重建字节一致）❌。**我复核后同意这个分级与结论**，理由：

- **L1 成立**：`.config`（191,290 B，sha256 `f2f8bc3c…d52db`）可由固定源码 + 固定工具链 + 固定 flags 重放；用户态无关。
- **L2 成立**：65 s 增量重建后 58 个 `.ko` 逐一 `cmp` 全同、7 个哈希全同（`logs/lead/compare_inc.txt`）。这是真实且有价值的结论——**它证明了"同一 out/cache 下二次构建可复用签名密钥"**。
- **L3 未达成**：`dist_thin` vs `dist_thin_clean2` = SAME 19 / DIFF 75。差异扩展名分布 **58 `.ko` + 1 `Image` + 1 `vmlinux` + 1 `Image.gz` + 1 `Image.lz4` + 7 `.img` + 1 `.json`**，与"重签名 + build-id 传播"的机理完全吻合（`.img`/`.json` 是签名后的 system_dlkm 与 sbom）。
- **根因链是否闭环**：机理层面**闭环**——`certs/Makefile:65` 的 `ifeq ($(CONFIG_MODULE_SIG_KEY),"certs/signing_key.pem")` 决定了"默认路径就每次现场 `openssl req -x509` 生成一对新密钥"，我实测同一私钥两次生成证书哈希不同（`29e084ea…` vs `94f33195…`，`notBefore` 差 1 秒），因此**证书表每次不同 → `system_certificate_list` 不同 → `.init.data` 不同 → build-id 不同 → 全链传播**。**修复层面未闭环**（§6 只是方案）。
- **措辞越界 1 处**：`:82` "在本机能复现 GKI 的模块符号契约"——thin-LTO 下能复现的是**符号集合**（7,268/6,927 及其归属），不是 ABI/CRC 的全部二进制等价；建议改成"能复现 GKI 的 KMI 符号集合与 CRC 一致性，不等价于复现官方产物"。

**判定：PARTIAL**（结论方向正确，措辞需收紧）。

## 3. Q3｜P1.6 五脚本：是否真"依据产物状态而非文字"

逐脚本看**判定动作**（不是看说明文字）：

| 脚本 | 依据产物状态？ | 问题 |
|---|---|---|
| `verify_artifacts.sh` | ✅ 7 节全部读文件、末行机器可读 `VERIFY_OK/FAILED` | **§7「防预编译冒充」只有 `[ -s Image ] && [ -s vmlinux ]` 两个存在性判断**，任何预编译 dist 都能通过；mtime/中间树证据全靠文档手工补 |
| `check_env.sh` | ✅ 探测工具/版本 | **末尾恒 `exit 0`**（FAIL 也算成功），无法被 CI 当门禁 |
| `resume.sh` **v2** | ✅ 读 `.repo`/`common/Makefile`/`git HEAD`/`$DIST` | v2 已修 v1 两个致命缺陷：`:25` `for d in "$WS"/artifacts/dist*`（自动发现 dist_thin*，实测选中 `dist_thin_clean2` → PASS=16 → "无需构建" 退出 0）；`:93-104` 内存护栏（`MemTotal < 20 GB` 且 `BAZEL_FLAGS` 非 thin/fast ⇒ **exit 4**）。**残留**：①兜底 `exec build_gki.sh` 的默认 LTO 仍取决于环境变量（见下行）；②`EXPECT_COMMIT` 不匹配只告警；③**中断后不清理孤儿进程树** |
| `sync_sources.sh` | ✅ 重试 + 校验落盘 | 硬编码 `/home/Fog/bin/repo`、`/home/Fog` 3 处；`say()` 已 tee 到日志 |
| `build_gki.sh` | ✅ 按 `--dist_dir`/`--destdir` 落产物 | **`BAZEL_FLAGS` 默认空 ⇒ 默认 full-LTO**，这是本轮唯一一次 OOM 事故的直接原因；脚本没有"检测到 15 GiB 宿主却未显式给 LTO 就拒绝执行"的护栏 |

**判定：PARTIAL**。v2 的 `resume.sh` 确实做到了"依据产物状态而非文字"，且内存护栏把事故面从"必 OOM"收窄到"需显式 `ALLOW_FULL_LTO=1`"——这一点应给正面评价。但**门禁语义仍不完整**：`build_gki.sh` 本身没有 LTO 护栏（护栏只在上游 `resume.sh`），任何直接调用 `scripts/build_gki.sh` 的路径仍会默认拉起 full-LTO；`check_env.sh` 恒返回 0；`verify_artifacts.sh` §7 仍是存在性检查。

**新增一条（依据 Lead 的 F14 追记，我判为 P1.6「异常退出处理」的实质缺失）**：`tools/bazel shutdown` + `pkill devtools.build` 返回成功（`Socket closed`）**不等于构建停止**——`--config=local` 下 Kleaf 把编译交给 detached 的 `make -C common` 进程树（`process-wrapper` → 数百 `clang.real`/`ld.lld`），实测**继续跑了 19 分 29 秒、占用约 13 GiB**，直到 16:43 复查 `ps -eo etime,rss` 才发现。**五个脚本里没有任何一个**做中断后的孤儿检测/清理（`grep -n 'devtools.build\|process-wrapper\|clang.real\|ld.lld\|orphan' scripts/*.sh` 只命中 `build_gki.sh:18` 的注释）。后果是**下一位操作者会在内存被占的情况下遇到"莫名其妙的慢/失败"**（正是 F14 描述的现象）。→ 应作为 P1.6 的**未满足项**记录：中断语义必须包含"检测并清理孤儿进程树 + `free -g` 复核"。

**建议最小修法**：①`build_gki.sh` 补与 `resume.sh:93-104` 同款内存护栏（否则护栏可被绕过）；②`check_env.sh` 末尾 `exit $FAIL_COUNT`；③`verify_artifacts.sh` §7 加 mtime 窗口 + `Image`/`.config` 交叉绑定；④**五脚本统一加 `trap` 或前置 `kill_orphans()`**：`pkill -9 -f 'make -C commo[n]'` 连带 `process-wrappe[r]`/`clang[.]real`/`ld[.]lld`，随后 `free -g` 校验。

## 4. Q4｜KMI 数字口径残留

- **主线统一**：`7,032` 全项目 48 处，`236 = 7,268 − 7,032` 在 `P1_ARTIFACT_VERIFICATION.md:76` 与 `PROGRESS.md:51` 两处口径正确。
- **残留 3 处 `7,031`** 全部是"早期解析器少计一个 FUNCTION，已更正"的解释文本（`E2_VENDOR_MODULE_PREP.md:424/428`、`P1_ARTIFACT_VERIFICATION.md:72`），**属正当引用**，不算混用。
- **真错误只有 1 处**：`P1_ARTIFACT_VERIFICATION.md:70` 的 `FUNCTION 6,429`（应为 6,430）。
- **可补强的一处**：`P1_ARTIFACT_VERIFICATION.md:76` 括注"额外导出多为 protected exports"方向对，但没给数。我复算：`extra_vs_ref.txt` 的 236 条与 `common/android/abi_gki_protected_exports_aarch64`（330 条）**交集 227**——把 `227/236` 写死，这条括注就从"推测"升级为"可复算事实"。

**判定：PARTIAL**（口径已统一，剩 1 个硬数字错 + 1 个可补强点）。

## 5. Q5｜凭据泄漏与过度声称

**凭据：无泄漏**。`docs/ scripts/ configs/` 中 password/secret/token/PRIVATE KEY/Bearer 的命中**全部来自 `configs/kmi/abi_gki_aarch64.stg.txt` 的导出符号名**（`budget_token`、`bus_token`、`derive_sw_secret`、`handler_token`、`stable_secret` 等）。仓库内也无 `*.pem`/`*.x509`/`*.keystore` 被提交（`certs/signing_key.pem` 只在构建树的 `out/` 内，未进 `artifacts/`）。

**过度声称 4 处**：

| 位置 | 原文 | 问题 | 建议 |
|---|---|---|---|
| `P1_ARTIFACT_VERIFICATION.md:82` | "在本机能复现 GKI 的模块符号契约" | 把"符号集合层面"说成"契约层面" | 加限定："符号集合与 CRC 可复现，不等价于官方产物" |
| `:110` | "官方发布的 GKI 产物…哈希均不同" | 无对照源 | 删除或标"未验证（NOT_FOUND）" |
| `:126` | full-LTO 峰值 ">20 GB" | 未实测 | 改为"实测在 15.2 GB 处被杀；20 GB 为估计" |
| `P1_SOURCE_IDENTITY.md:53-54` | "common HEAD 尚未落盘""repo manifest -r 无法离线生成" | 与同文件 §1 已写死 `afaaa030…` 矛盾（交付时未更新） | 删除或更新为最终状态 |

另：`P1_BUILD_REPORT.md:40` 记分支 tip = `7394b2464d370a18c5f8e914def5505b8dc942d1`，与我 22:58 实测的 `6d531c0af39efd6cb8a35664c5861fe73020de67`（`logs/gki/probe_tree.log`）**冲突**——分支 tip 会移动，两者可能都对，但**文档必须写"记录时间点 + 说明 tip 会移动，交付以 tag/commit 为准"**，否则第三方 `git ls-remote` 一对就"证伪"。

**判定：PARTIAL**。

## 6. Q6｜如果我是验收方，会拒绝这份 P1 的 3 条理由

**R-1｜同一份交付内的关键数字自相矛盾，且完整性主张与脚本行为不符。**
`P1_ARTIFACT_VERIFICATION.md:70` 的 `FUNCTION 6,429` 与同行 `7,032` 冲突；`:39` 的 symvers 体积串行；`:30` 称 66 条清单"含全部被验证产物"，而清单生成规则（`verify_artifacts.sh` §6 的 `find`）**在构造上不可能包含 `*symvers`**。验收方无法判断"哪一版数字是最终版"，也无法用清单独立验证最关键的两个符号表。→ **可复算性是 P1 的核心卖点，这三处直接击穿它。**

**R-2｜"防预编译冒充"这一项事实上没有实现。**
`verify_artifacts.sh` §7 只有 `Image` 与 `vmlinux` 的存在性检查，任何下载来的 dist 都能通过；真正能区分"本机构建"的证据（mtime 窗口、`out/cache/<hash>/common` 中间树、`.config` 与 `Image` 的 hash 绑定）**只存在于文档叙述里，不在脚本里**。而 P1.6 的验收要求原文就是"依据产物状态而非文字"。

**R-3｜可复现性结论的"未闭环"部分被放在正文而非风险项，且收敛方案未做成本/可行性论证。**
L3 未达成的根因链讲清楚了，但 §6 的方案（`module_signing_key`）在交付时**没有验证过 Kleaf 接口是否支持**（见 §7：`define_common_kernels()` 根本透传不了这个属性，且 `implicit_outs` 声明了 `certs/signing_key.pem`，改钥匙路径会让这个声明产物消失）。把"未验证的方案"写成"推荐路径"，验收方会要求先证明可行再入册。

## 7. 对 `P1_REPRODUCIBILITY.md` §6 方案的评估（Lead 追加项）

### 7.1 方向正确，但"代价最小"被低估

**接线确实存在**（CONFIRMED）：`impl/kernel_build.bzl:117` 有 `module_signing_key = None`、`:407` 有文档、`:573` 透传给 `kernel_config`；`impl/kernel_config.bzl:269-296` 在 `rewrite_absolute_paths_in_config=True` 时把 `CONFIG_MODULE_SIG_KEY` 设成**文件 basename**并 rsync 到 `$OUT_DIR`，同时在 `:607` 把它加进 action inputs。这条通路是真实可用的。

**但有三道硬坎**：

1. **`define_common_kernels()` 透传不了这个属性**（CONFIRMED）。`kleaf/common_kernels.bzl:198` 的签名只有 `branch / target_configs / toolchain_version / visibility`；`target_configs` 的键被 `:640-700` 的 `json_target_config` **写死**（outs/arch/build_config/kmi_symbol_list/… 共 19 个），`_define_common_kernel()` 的形参表里**没有** `module_signing_key`。→ 从 `common/BUILD.bazel` 的 `target_configs` 里加一行是**行不通的**，必须：**要么自建一个 `kernel_build()` 目标**（复制那 19 个属性 + 加 `module_signing_key`），**要么 patch `build/kernel/kleaf/common_kernels.bzl`**（改的是 `kernel/build` 仓库，不是内核源码——影响面小于改内核，但意味着"构建系统不再是 manifest 钉住的原样"）。
2. **`implicit_outs` 声明了 `certs/signing_key.pem` 与 `certs/signing_key.x509`**（`common_kernels.bzl:718-724`）。一旦把 `MODULE_SIG_KEY` 指到别的文件，`certs/Makefile:65` 的 `ifeq` 不成立 → **`certs/signing_key.pem` 不再被生成** → 这个声明产物缺失，且 `build/kernel/build_utils.sh:419-420` 的 system_dlkm 重签名路径（`${OUT_DIR}/certs/signing_key.pem`）也会断。→ 方案必须附带"把 `certs/signing_key.pem` 从 `implicit_outs` 去掉 / 或把固定 pem 就地映射成该路径"的改造，**这一点 §6 没写**。
3. **固定私钥 ≠ 固定证书**（我实测，CONFIRMED）：同一把 RSA key 两次 `openssl req -x509` 生成的证书 SHA-256 完全不同（`notBefore` 差 1 秒）。→ 必须**提交 pem 文件本身**（自签证书+私钥同文件，正是 `certs/Makefile:94` 的生成形态），而不是"提交私钥、构建时再生成证书"。

**好消息**（支撑方案最终可行）：`scripts/sign-file.c:249` 用 `use_signed_attrs = CMS_NOATTR`（`CMS_add1_signer` 于 `:323-327`），**不写 signingTime 属性** ⇒ 同一 (key, cert, 模块字节) 的 PKCS#7 签名是确定性的，不会因为"构建时间不同"而变。所以"固定 pem ⇒ L3"在密码学链路是成立的，**剩下的是 Kleaf 接线与声明产物问题**。

### 7.2 更便宜的做法（按代价递增）

| 方案 | 改动 | 能否达 L3 | 代价/风险 |
|---|---|---|---|
| **A. 预置 `signing_key.pem` 进 `$OUT_DIR`（Lead 提的"更便宜做法"）** | 0 行代码：构建前把 pem 放到 `out/cache/<hash>/common/certs/signing_key.pem` | **不能** | 只对**同一 out/cache 的增量**有效（因为 `make` 仅在目标过期时才重生成）；干净重建会重建 `$OUT_DIR` ⇒ pem 丢失、重生成密钥 ⇒ L3 仍然失败。**本质是把 L2 再证明一次**，不构成收敛路径（`certs/Makefile:65` 的 `ifeq` 决定它在 `$(obj)` 里现场生成，不受 srctree 影响） |
| **B. patch `build/kernel/kleaf/common_kernels.bzl`（2 处 + 1 处 implicit_outs）** | 加参数透传 + 从 `implicit_outs` 移除 `certs/signing_key.pem`（保留 `.x509`） | **可以** | 改的是 `kernel/build` 仓库；须在报告里声明"构建系统含 3 处本地补丁"，并把这些补丁当作 artifact 归档 |
| **C. 自建 `kernel_build` 目标**（在 `//begonia:BUILD.bazel` 里复制那 19 个属性 + `module_signing_key`） | 约 40 行 BUILD | **可以** | 不动任何上游仓库（最干净），但要求**复制**的 19 个属性与官方 `target_configs` 保持同步，否则"标准 GKI"的前提被悄悄破坏；建议加一个脚本比对该目标与 `common/BUILD.bazel:122-133` 的一致性 |
| **D. 只归档 x509、不追求 bit-identical** | 0 行代码 | **不追求** | 官方口径本来就承认"构建期密钥"；代价最低，但 P1.5 只能停在 L2 + 可解释差异 |

**我的建议**：先做 **D（立刻可做，把"差异可解释"写死：除证书表与 build-id 外全等）**，再评估 **C**（不动上游、可审计），最后才考虑 B。A 不解决 L3，不建议写进收敛路径以免误导。

## 8. 必须修正清单（按严重度）

| 严重度 | 位置 | 问题 | 修法 |
|---|---|---|---|
| P0 | `docs/P1_ARTIFACT_VERIFICATION.md:70` | `FUNCTION 6,429` 与 7,032 矛盾 | 改 6,430 |
| P0 | `docs/P1_ARTIFACT_VERIFICATION.md:30` | "66 条含全部产物"失实 | 改为"覆盖 66/94，两个 symvers 与 boot/system_dlkm 由 §x 单独校核" |
| P0 | `docs/P1_ARTIFACT_VERIFICATION.md:39`、`docs/P1_BUILD_REPORT.md` §5 | symvers 体积 412,261 → 436,076 | 改数 |
| P1 | `docs/P1_ARTIFACT_VERIFICATION.md:21`、`docs/P1_REPRODUCIBILITY.md:37` | 峰值 GiB 换算不一致 | 统一用 `KB/1048576` 并写公式 |
| P1 | `docs/P1_REPRODUCIBILITY.md:82` | "复现模块符号契约" | 加限定语 |
| P1 | `docs/P1_SOURCE_IDENTITY.md:53-54` | 交付时未更新（说 HEAD 未落盘） | 删除/更新 |
| P1 | `docs/P1_BUILD_REPORT.md:40` | 分支 tip 与我实测冲突 | 加"记录时间 + tip 会移动"脚注 |
| P1 | `scripts/build_gki.sh` | 默认 full-LTO | `LTO` 必填或按宿主内存自动选 |
| ~~P1~~ → **已修(核验)** | `scripts/resume.sh` | v1 不认 dist_thin*、兜底 OOM | v2 已用 `artifacts/dist*` glob + `exit 4` 内存护栏；**复核确认生效** |
| P1 | 五个脚本（全部） | 中断后孤儿 `make -C common` 进程树存活（F14，实测 19m29s / 13 GiB） | 统一 `kill_orphans()` + `free -g` 复核 |
| P1 | `scripts/build_gki.sh` | 内存护栏只在 resume.sh，直调本脚本仍默认 full-LTO | 同步护栏 |
| P2 | `scripts/check_env.sh` | 恒 exit 0 | `exit $FAIL` |
| P2 | `scripts/verify_artifacts.sh` §7 | 防冒充只有存在性 | 加 mtime 窗口 + `Image` ↔ `.config` hash 绑定 |
| P2 | `scripts/build_gki.sh.bak2` | 遗留备份 | 删除 |
| P2 | `README.md:18` vs `PROGRESS.md:52` | 脚本清单 5 vs 8 | 统一 |

## 9. 我实际执行的复算命令（可复现）

```bash
# 尺寸/哈希
stat -c '%s %n' artifacts/dist_thin/{Image,Image.gz,Image.lz4,vmlinux,System.map,kernel-headers.tar.gz}
sha256sum -c configs/artifacts_sha256_20261112_155401.txt          # OK=66 FAILED=0

# 结构
gzip -dc artifacts/dist_thin/Image.gz | wc -c                       # 38246912
od -An -tx1 -j56 -N4 artifacts/dist_thin/Image                      # 41 52 4d 64
find artifacts/dist_thin -name '*.ko' | wc -l                       # 58
wc -l artifacts/dist_thin/{System.map,vmlinux.symvers,kernel_aarch64_Module.symvers}

# A/B
diff <(cd artifacts/dist_thin && sha256sum * | sort -k2) \
     <(cd artifacts/dist_thin_clean2 && sha256sum * | sort -k2)     # 75 DIFF / 19 SAME

# KMI 口径
grep -c '^elf_symbol {' configs/kmi/abi_gki_aarch64.stg.txt          # 7032
grep -c 'symbol_type: FUNCTION' configs/kmi/abi_gki_aarch64.stg.txt  # 6430
grep -c 'symbol_type: OBJECT'   configs/kmi/abi_gki_aarch64.stg.txt  # 602
comm -12 <(sort logs/gki/kmi_verify_20261112_155742/extra_vs_ref.txt) \
         <(sort sources/gki/common/android/abi_gki_protected_exports_aarch64) | wc -l   # 227

# 签名机制
sed -n '60,100p' sources/gki/common/certs/Makefile                  # ifeq + openssl req -x509
sed -n '240,260p' sources/gki/common/scripts/sign-file.c            # use_signed_attrs = CMS_NOATTR
```

> 复核边界：**未执行任何构建**（Lead 已声明槽位与 OOM 风险）。所有"能否达 L3"的判断基于源码链路与 Kleaf 接口静态分析，标注为 LIKELY；A/B/C 三方案均**未实测**。
