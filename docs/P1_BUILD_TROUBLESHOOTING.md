# P1 构建故障排查记录（Begonia GKI 5.15）

> 记录所有真实发生过的失败、诊断依据与最终处置。原则：**每条失败都保留原始错误文本**，因为下一次复现时第一件事就是 grep 它。
> 环境固定为：Windows 11 宿主 + WSL2 Ubuntu 24.04.4，32 vCPU / 15 GiB RAM，出口代理 `http://127.0.0.1:7897`。

---

## F1 Googlesource `HTTP 429` 限流（`repo sync` 的杀手）

**现象**
```
error: RPC failed; HTTP 429 curl 22 The requested URL returned error: 429
GitCommandError: 'fetch -f --progress https://android.googlesource.com/kernel/common --tags ...' on kernel/common
error: Unable to fully sync the tree
error: Downloading network changes failed.
Failing repos (network): common
```

**诊断**
- 单文件访问健康：`curl 'https://android.googlesource.com/kernel/common/+/refs/tags/android14-5.15-2026-10_r1?format=TEXT'` 稳定 200/1.2 s。
- `repo sync -c -j8 --no-clone-bundle` 连试 3 次，全部死在 `kernel/common`（其余 15 个项目早已 checkout 完）。
- 同一出口下小仓库 clone 正常（764 K 仓库：googlesource 2.9 s，USTC 39 s）。
- **结论**：不是 TLS/代理不可用，而是"整分支全历史（数 GB）"这一使用模式在该出口被限流/掐断。`-c` 只限制分支、不限制历史深度。

**处置（最终方案）**
1. 其余项目照旧用 `repo sync`（它们都是浅历史小仓库）。
2. `kernel/common` **单独浅克隆**：
   ```bash
   git clone --depth=1 --branch android14-5.15-2026-10_r1 \
     https://android.googlesource.com/kernel/common ./common
   ```
   实测只取单快照：**78,501 objects / 约 175–200 MB**，1 MB/s 左右可完成。
3. 注意：`kernel/manifest` 中**不存在** `refs/tags/android14-5.15-2026-10_r1`（`git ls-remote` 只有分支 `79b9a3d0…`），所以 `repo init -b refs/tags/...` 会直接卡死；`repo init -b common-android14-5.15-2026-10` 才是对的，tag 只能事后在 `common` 里单独取。

---

## F2 `curl 56 GnuTLS recv error (-110)` / TLS 非正常终止

**现象**
```
error: RPC failed; curl 56 GnuTLS recv error (-110): The TLS connection was non-properly terminated.
```
**诊断**：与 F1 同源（大 pack 传输中途被出口切断），不是证书问题——同一时刻其他 HTTPS 请求全程 200。
**处置**：不关闭 TLS 校验、不换不可信源；改用浅克隆把单次传输量降到 200 MB 以内（见 F1）后不再出现。

---

## F3 传输"假死"：连接 ESTAB 但零字节

**现象**：`git fetch` 进程存活、`ss -tnp` 显示到 `127.0.0.1:7897` 的 ESTAB，但 `du` 长时间不变。
**诊断方法（可复用）**
```bash
awk '/rchar|wchar/{print $1,$2}' /proc/<git-pid>/io   # 间隔 10 s 两次采样
ss -tnp | grep 7897                                    # 是代理连接还是本地
du -sh <clone-dir>                                     # 只看得到 .git/.work 的写入量
```
`rchar` 10 秒内完全不变 ⇒ 真卡死（而非慢）；此时换镜像或改成浅克隆，**不要**无限等待。
**处置**：`http.lowSpeedLimit=1000` + `http.lowSpeedTime=300` 让它自己超时重试；配合 `timeout` 外层兜底。

---

## F4 「repo 清理把我的项目目录删了」——最贵的一次事故

**现象**：`kernel/common` 已经浅克隆成功并 `mv` 进 `sources/gki/common`（HEAD 校验通过、1.1 GB 工作树、78,501 objects），随后（先前仍在运行的）`repo sync` 失败退出，repo 自行清理该项目 ⇒ **整个 `sources/gki/common` 连同 `.repo/project-objects/kernel/common.git` 一起被删除**（`git rev-parse` 变 `fatal: cannot change to 'sources/gki/common'`，`.repo/project-objects/kernel/common.git` `in-pack: 0`）。
**根因**：`repo sync` 与手工浅克隆**同时**操作同一个 project 路径；repo 认为该 project 同步失败，按自己的清理逻辑移除目录。
**教训（务必遵守）**
1. 手工浅克隆前，先 `pkill -f 'repo sync'` 并确认 `pgrep -af 'repo sync'` 为空。
2. 安装时用 `mv -T /tmp/xxx/repo "$G/common"`（`--no-target-directory`，避免目标已存在时嵌套成 `common/repo`）。
3. 安装后若还要用 `repo`，先 `rm -rf .repo/projects/common.git .repo/project-objects/kernel/common.git`，让 repo 不再"认领"该目录。
4. 任何"手工放进 repo 工作区"的目录都不要与其他 repo 操作并发。

---

## F5 `repo manifest -r` 在 common 缺失时直接抛 Python traceback

**现象**
```
File ".../.repo/repo/git_command.py", line 480, in _RunCommand
    p = subprocess.Popen(
```
随后 `configs/manifest_pinned_local.xml` 为 **0 字节**。
**根因**：`-r` 要把每个 project 的 revision 钉成 commit，`kernel/common` 的 project 对象不存在 ⇒ 无法解析。
**处置**：改用 `repo forall -c 'echo "$REPO_PATH $(git rev-parse HEAD)"'` 离线采集（结果已固化在 `docs/P1_SOURCE_IDENTITY.md` §2）；待 `common` 落地后再补跑一次 `repo manifest -r`。

---

## F6 repo launcher 自更新损坏 pack

**现象**
```
fatal: could not open '.git/objects/pack/tmp_pack_*.pack' for reading: No such file or directory
fetch-pack: invalid index-pack output
```
**诊断**：`.repo/repo` 自更新时并发写 pack；磁盘与 inode 均正常（`/` 857 GB 可用、`df -i` 用 5%）。
**处置**：重跑即可自愈；如多次复现，加 `--repo-url=https://gerrit.googlesource.com/git-repo` 固定来源并 `rm -rf .repo/repo` 后重来。

---

## F7 镜像可用性（实测，避免再试错）

| 源 | URL | 结果 |
|---|---|---|
| Google gitiles（单文件） | `https://android.googlesource.com/kernel/common/+...?format=TEXT` | 200 / 1.2 s ✅ |
| Google kernel 域 | `https://kernel.googlesource.com/pub/scm/linux/kernel/git/torvalds/linux/` | 200 / 4.3 s ✅ |
| Google git 协议入口 | `https://android.googlesource.com/kernel/common` | 200，大 pack 会被 429（F1） |
| USTC | `https://mirrors.ustc.edu.cn/aosp/kernel/common.git` | `info/refs` 200，1,007,551 B / 0.8 s；但 `clone` 长时间只出 124 K（服务端冷启动）⚠️ |
| TUNA | `https://mirrors.tuna.tsinghua.edu.cn/git/aosp/kernel/common.git` | **404（路径不存在）** ❌ |
| GitHub 镜像 | `https://github.com/aosp-mirror/kernel_common` | 无 `android14-5.15-2026-10` 分支/标签（`gh api` 404）❌ |

**结论**：本环境下唯一稳定可用的是"Googlesource + 浅克隆"。

---

## F8 代理相关环境变量（必须显式设置）

WSL 内 `http_proxy/https_proxy` 默认不一定存在；本次实测在 shell 里**存在**，但脚本仍需显式导出，否则 `repo`/`git` 子进程可能走直连并被墙：
```bash
export http_proxy=http://127.0.0.1:7897
export https_proxy=$http_proxy
export GIT_TERMINAL_PROMPT=0        # 避免任何交互式凭据提示卡死
git config --global http.version HTTP/1.1
git config --global http.postBuffer 524288000
```
**不要**设置 `GIT_SSL_NO_VERIFY` / `git config http.sslVerify false`（任务书禁止削弱 TLS）。

---

## F9 工具使用层面的坑（非构建，但会浪费大量时间）

| 坑 | 现象 | 规避 |
|---|---|---|
| pwsh → `wsl bash -lc "..."` 的 `$` 展开 | `$2`、`$?`、反引号被 PowerShell 先解析，报 `Out-File: Could not find a part of the path 'D:\dev\null'` 之类 | 脚本写到 `D:\Project\REDMI\__wsl\<sub>\x.sh`，再 `wsl ... bash -lc "sed 's/\r$//' /mnt/d/.../x.sh > /tmp/x.sh; bash /tmp/x.sh"` |
| `setsid nohup ... &` 经 `wsl -lc` 启动 | 进程被回收，日志文件根本不生成 | 用 harness 的 `run_in_background` 保持一个前台进程 |
| write/edit 直接写 `\\wsl$\...` | 大 I/O 期间偶发 `GetFileSecurityW EIO (Win32 1)` | 先写到 `/mnt/d/...`，再 `cp` 进 WSL；或全程用 WSL 内的 python 改文件 |
| `repo -C <dir> manifest` | `error: command '<dir>' requires repo to be installed first` | 先 `cd` 进工作区再跑 `repo ...` |

---

## 尚未发生但要预防的（写在这里，出问题时直接查）

| 预期故障 | 判据 | 首选处置 |
|---|---|---|
| OOM（15 GiB RAM） | dmesg `Out of memory: Killed process`, 日志在 "Compiling" 中途截断 | 降低 `--jobs`（`tools/bazel run ... -- --jobs=8`），或 `--local_ram_resources=8192`；**不**关 LTO/CFI 绕过 |
| Bazel 缓存撑爆磁盘 | `df -h /` 掉到 < 50 GB | `bazel clean --expunge` 只清本项目的 `out/bazel`；或设 `--output_user_root=/home/Fog/.cache/bz` |
| Python/host 工具版本不兼容 | `ModuleNotFoundError`、`SyntaxError` 出现在 `build/kernel/kleaf/*.py` | 使用 prebuilts 里的 python（`prebuilts/build-tools/path/linux-x86`），不要 `pip install` |
| Clang 与 Kleaf 版本错配 | `unknown argument`、`-Werror` 新告警 | 确认用的是 `clang-r487747c`；`PATH` 里 prebuilts 优先于系统 clang |
| 源码树被意外修改 | `git -C common status --short` 非空 | 构建前先跑 `scripts/check_env.sh` + `git status`，非空即中止 |

## F10 — 首次构建 `BUILD_FAILED`：vmlinux LTO 链接被 OOM Killer 杀掉（Error 137）

**现象（`logs/build_20261111_234839.log`，第 60–69 行）**

```
ERROR: .../common/BUILD.bazel:122:22: Building kernel (lto=default;trim) @//common:kernel_aarch64 failed: (Exit 2)
usr/include/linux/fuse.h:926: found __[us]{8,16,32,64} type without #include <linux/types.h>
Killed
make[1]: *** [.../common/Makefile:1309: vmlinux] Error 137
make: *** [Makefile:244: __sub-make] Error 2
INFO: Elapsed time: 1049.345s
```

**判读**

- `Killed` + `Error 137` = 进程被 SIGKILL，几乎必然是 OOM Killer（`137 = 128 + 9`）。`make[1]` 指向 `Makefile:1309` 的 `vmlinux` 目标 ⇒ 死在 **vmlinux 的 LTO 链接**，不是编译语法错误。
- `fuse.h:926` 那行是 **header check 的 warn，不是失败原因**（它出现在 `Killed` 之前但不带 `error:`），不要误当作根因去改头文件。
- 宿主 15 GiB RAM + 4 GiB swap：采样显示编译期 RSS 合计冲到 **14.59 GB**，`Mem available` 归零，随后 862 s 处进程消失。WSL2 的 OOM 往往不写进 `dmesg`（宿主侧回收），所以"dmesg 无 OOM"不能作为"没 OOM"的证据。
- 首次构建用 `--config=local`? **没有**。默认是 sandbox 构建 ⇒ 失败时 sandbox 内容被丢弃（`out` 只剩 149 MB），重试等于从头再编一遍；这会让"OOM → 重试 → 再 OOM"的循环成本极高。

**处理（按三次递进原则，均不关 LTO/CFI）**

1. **降并行度**：Kleaf 的内核 `make -j` 默认取 `nproc`（本机 32，内存/核 ≈ 0.47 GiB，远超 LTO 链接所需）。用 `--make_jobs=N`（`tools/bazel` 的 Kleaf 参数，内部转成 `KLEAF_MAKE_JOBS` → `workspace_status_common.sh` 的 `MAKE_JOBS`）与 `--jobs=N` 双管齐下。
   实测取值：`JOBS=8`（≈ 1.9 GiB/核）。
2. **保留中间产物**：加 `--config=local --cache_dir=<abs>`（`build/kernel/kleaf/bazelrc/local.bazelrc` + `impl/cache_dir.bzl`），让失败后重试能复用已编译的 `.o`，避免整树重编。
3. **仍 OOM 再降**：`JOBS=4`；或临时加大 swap（需 root，属 WSL 运行时资源调整，不动持久配置）。**禁止**用 `--lto=none`/关 CFI 来"绕过"——那会改变产物的官方属性。

**复现/验证命令**

```bash
cd /home/Fog/projects/begonia-gki-5.15
JOBS=8 bash scripts/build_gki.sh            # 脚本已内置 --jobs/--make_jobs/--config=local --cache_dir
grep -E 'peak|退出码|BUILD_' logs/build_<ts>.log
```

**脚本自身 bug（同批修掉）**：旧版把峰值统计放在后台采样子 shell 里，父进程读到的 `peak_mem_kb` 恒为 0（日志里"资源峰值: RSS合计 0 KB"就是这个 bug）。新版改为采样器写 `logs/build_<ts>_peak.txt`、结束后读取。

---

## F11 — 降并行与 `taskset` 都救不了 full-LTO：证明瓶颈是"单次链接"而非并发

**现象**：`JOBS=8` 仍 `Error 137`（峰值 15,200,524 KB）；改用 `taskset -c 0-7` 把 bazel 限制在 8 个逻辑核后再跑，**clang/lld 并发峰值只有 3**，却仍被 OOM Killer 杀（峰值 15,282,744 KB，779 s）。

**结论**：`ld.lld` 的 full-LTO 链接是**单进程吃满内存**的，与 `-j` 无关。`--jobs`/`--make_jobs`/`taskset` 只能防"多进程同时爆"，防不了"单进程就要 20 GB"。

**判据**（可复用到其它大内核）：
```bash
grep -E 'clang/lld 并发峰值|RSS合计' logs/build_<ts>_peak.txt
# 若「并发峰值」很小但 RSS 仍顶到物理内存上限 ⇒ 单进程瓶颈，降并行无效
```

**不要做的事**：不要用 `--lto=none`、不要删 `CONFIG_LTO_CLANG_FULL` 后硬改 defconfig——那会让产物彻底失去官方属性，且掩盖真实环境需求。

---

## F12 — 最容易犯的配置陷阱：忘了 `--lto=thin` 就"悄悄"退回 full-LTO

**现象**：`scripts/build_gki.sh` 的默认行为就是**官方配置**（不带 `--lto`），日志显示 `Building kernel (lto=default;trim)`；只要忘了显式传 `BAZEL_FLAGS='--lto=thin'`，就会重演 OOM。本工程实际踩过一次（`logs/build_20261112_155531.log`，跑到 7.3 GB 时人工止损）。

**自检三件套**（构建前 5 秒就能确认）：
```bash
grep -m1 'BAZEL_FLAGS' logs/build_<ts>.log          # 期望 BAZEL_FLAGS=--lto=thin
grep -m1 'Building kernel (lto=' logs/build_<ts>.log # 期望 lto=thin
grep -m1 'CONFIG_LTO_CLANG_THIN=y' artifacts/dist_*/.config 2>/dev/null \
  || grep -m1 'CONFIG_LTO_CLANG_THIN=y' artifacts/dist_*.config
```

**命名纪律**：产物目录必须带 `_thin` 后缀（本工程 `dist_thin` / `dist_thin_inc` / `dist_thin_clean`），避免以后误把 thin 产物当成官方 full-LTO 产物对外陈述。

---

## F13 — 想补上官方 full-LTO 的唯一正路：宿主内存（需用户授权）

**根因**：WSL2 默认按宿主物理内存的 50% 分配（本机 31.6 GB → 15 GiB）。`.wslconfig` 当前内容只有 `[wsl2] networkingMode=mirrored / autoProxy=true`，无 memory/swap 设置。

**可行方案**（**未经用户明确授权不得执行**，因为会中断 WSL 内所有进程）：

```ini
# %USERPROFILE%\.wslconfig
[wsl2]
memory=24GB
swap=8GB
```

然后 `wsl --shutdown`，重开 WSL，`free -g` 应显示 24 GiB；再跑不带 `--lto=thin` 的构建。

**验收标准**：`logs/build_<ts>.log` 出现 `BUILD_OK` 且 `grep CONFIG_LTO_CLANG_FULL=y artifacts/dist/official.config`，产物哈希与 thin 版必然不同（链接产物不同），需单独登记到 `docs/P1_ARTIFACT_VERIFICATION.md`。

**替代（不得冒充官方）**：只能用 thin-LTO 产物做流水线/KMI 验证，文档里必须注明偏离项。

## F14 `resume.sh` 误判"无产物"从而启动 full-LTO 构建（2026-11-12 事故与修复）

**现象**：`bash scripts/resume.sh` 在已有 `artifacts/dist_thin/`（94 项、Image 38 MB、vmlinux 528 MB）的情况下，
仍然打印"执行 build_gki.sh"并开始全量编译；由于脚本默认不带 `--lto=thin`，这是一次官方 full-LTO 构建，
按 A1–A3 的实测必然在链接期 `Error 137`（OOM）。事故在编译阶段被发现并人工终止（clang 计数 0，bazel server `Socket closed`）。

**根因（两处，均为脚本缺陷，不是环境问题）**：
1. `DIST` 默认写死为 `$WS/artifacts/dist`，而实际产物目录是 `artifacts/dist_thin` / `artifacts/dist_thin_clean2`
   ⇒ `[ -s "$DIST/Image" ]` 为假 ⇒ 直接落入构建分支。
2. `resume.sh` 只调用 `build_gki.sh`，没有把宿主内存与 LTO 模式做匹配；`build_gki.sh` 的默认是官方 full-LTO，
   于是"恢复脚本"在本机等于"必然 OOM 的脚本"。

**修复（`scripts/resume.sh` v2，已实测）**：
1. **产物发现**：扫描 `artifacts/dist*`，筛出同时含 `Image` 与 `vmlinux` 的目录，按 mtime 取最新（也支持仍用 `DIST_DIR` 显式指定）；
   启动时先打印所有候选目录及其 `Image`/`vmlinux`/`.ko` 数量，让"真实产物"先于任何判断出现。
2. **幂等校验即结束**：选中目录后直接跑 `verify_artifacts.sh`，`VERIFY_OK` ⇒ 打印"无需构建"并 `exit 0`。
3. **资源护栏**：构建前读取 `/proc/meminfo`；若 `MemTotal < 20 GB` 且 `BAZEL_FLAGS` 不含 `--lto=thin|--lto=fast`
   且未显式 `ALLOW_FULL_LTO=1` ⇒ 拒绝启动并给出两条可执行命令，`exit 4`。
4. **日志持久化**：全部输出 `tee` 到 `logs/resume_<ts>.log`。

**修复验证（本轮实跑）**：
```
$ bash scripts/resume.sh
自动选定最新产物目录: /home/Fog/projects/begonia-gki-5.15/artifacts/dist_thin_clean2
... 汇总: PASS=16 FAIL=0 ==  VERIFY_OK
!! 产物校验通过，无需构建。
```
日志 `logs/resume_20261112_163958.log`；同时重新生成 `configs/artifacts_sha256_20261112_163958.txt`（66 条，针对干净重建产物）。

**教训（写进验收口径）**：恢复脚本必须"以产物文件为唯一事实源"，并且**构建命令的默认值要与本机资源约束对齐**；
否则"自动恢复"会退化成"自动重试必然失败的操作"。

### F14 追记：杀掉 bazel 不等于停止构建（16:43 发现 19 分钟孤儿编译）

第一次"终止"只杀掉了 bazel server（`devtools.build` / `tools/bazel shutdown` 报 `Socket closed`），
但 Kleaf 在 `--config=local` 下把内核编译交给 **detached 的 `make -C common` 进程树**
（`process-wrapper` → `make -C common LLVM=1 ...` → 数百个 `clang.real`/`ld.lld`）。
server 死后这些进程**继续跑**：事后用 `ps -eo etime` 发现一个已运行 **19 分 29 秒**的
`make -C common LLVM=1 DEPMOD=depmod DTC=...`，内存 13 GiB / 可用 2 GiB，日志 `logs/build_20261112_162846.log`
末尾停在 `Building kernel (lto=default;trim) ... 185s local`。

**正确终止姿势（已实测）**：
```bash
pkill -9 -f 'make -C commo[n]'      # 编译主体（括号正则避免匹配到自己的命令行）
pkill -9 -f 'devtools[.]build'      # bazel server (java)
pkill -9 -f 'process-wrappe[r]'     # bazel 进程包装器
pkill -9 -f 'clang[.]real'          # 编译器
pkill -9 -f 'ld[.]lld'              # 链接器
sleep 5; free -g                    # 校验：可用内存应回到 ~14 GiB
```
执行后 `pgrep -c` 各项均为 0、`free -g` 显示 available 14 GiB。

**副作用检查**：孤儿构建用的 `DIST=/…/artifacts/dist` 事后为**空目录**（`total 0`），
`resume.sh` v2 的"必须有 Image+vmlinux"过滤会把空目录排除，不会误选；
`out/cache` 未受影响（clean2 产物 16:21 已完成，孤儿构建 16:28 才开始写同一 cache，只新增了中间对象）。

**教训**：`pkill` 只杀"你看见的那一层"。对分层进程树（bazel→wrapper→make→clang）必须逐层确认，
并且**用 `ps -eo etime,rss` 复查是否还有存活编译**，而不是看 `tools/bazel shutdown` 的返回值。
