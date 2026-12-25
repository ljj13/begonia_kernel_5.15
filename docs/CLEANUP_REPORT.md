# 本地项目清理与空间回收报告

日期：2026-12-25（Asia/Singapore）
范围：Windows `D:\Project\REDMI` 与 WSL2 内与 begonia 5.15 项目相关的构建/暂存/证据目录。全程未执行 adb/fastboot，未写设备，未改 bootloader/AVB/DTBO/userdata。

## 1. 清理结果

| 位置 | 清理前 | 清理后 | 释放 |
|---|---:|---:|---:|
| Windows D: 已用 / 可用 | 142.9 GB / 57.1 GB | 99.4 GB / 100.6 GB | 约 43.5 GB 可用空间增加 |
| WSL `/` 已用 / 可用 | 388 GB / 569 GB | 101 GB / 856 GB | 约 287 GB 可用空间增加 |
| `D:\Project\REDMI` 合计 | 约 92 GB | 约 2.56 GiB | 约 89 GB |
| WSL `begonia-gki-5.15` | 295 GB | 18 GB | 277 GB |
| WSL `/home/Fog` | 313 GB | 26 GB | 287 GB |

Windows 顶层现状：

| 保留项 | 大小 | 文件数 | 用途 |
|---|---:|---:|---|
| `repo` | 99.3 MB | 981 | 主仓库工作副本，HEAD `a56ef9b`，与 `origin/main` 对齐 |
| `__gki_deliver` | 2,373.3 MB | 6,542 | 最终交付包（源码、补丁、脚本、证据、镜像） |
| `__wsl` | 35.7 MB | 738 | `p36` E4 真机证据/脚本与 `cleanup` 清理记录 |
| `HyperOS-Port` | 11.7 MB | 187 | 保留的分析、配置、文档与轻量源码 |
| `__archive` | 0.3 MB | 11 | 旧阶段报告归档 |
| `__boot_stock.img` | 64.0 MB | 1 | 原厂 boot 恢复镜像 |
| `__dtbo_stock.img` | 32.0 MB | 1 | 原厂 DTBO 镜像（未改动） |

WSL 保留项：

- `/home/Fog/projects/begonia-gki-5.15`：18 GB，包含 `sources/gki` 11 GB（`prebuilts` 6.6 GB、`.repo` 2.0 GB、`common` 1.5 GB）、`sources/ref` 6.5 GB、最终 v24.2 构建 `artifacts/dist_p3c24_v242_combined_20261225_003053` 623 MB、`tools` 189 MB、`.git` 96 MB、`docs` 8.4 MB、`patches` 2.0 MB。
- `/home/Fog/projects/kbase_attempt` 130 MB：GPU kbase 尝试代码。
- `/home/Fog/projects/ref_mt6785` 6.3 MB：参考仓。
- `/home/Fog/projects/toolchain-smoke-test` 520 KB：工具链 smoke test。
- `/home/Fog/qemu-local` 60 MB：离线 QEMU 8.2.2 运行环境，`qemu-system-aarch64 --version` 已验证可执行。

## 2. 已删除内容

Windows：

- 名称含 Unicode 损坏字符的旧交付目录约 47.1 GB / 41,082 文件。
- `HyperOS-Port` 下 `raw/`、`work/`、`.venv/` 等约 41 GB 可再生内容。
- `__wsl` 下 `p1`–`p35` 历史暂存、旧 bundle、旧日志与旧临时文件。
- `repo/.ci-artifacts` 旧 CI 产物 1,271,195,766 字节 / 182 文件。
- 旧 artifacts、旧审计/发布/临时目录及 `__wsl` 顶层旧文件。
- 一个名字为单个空格的空目录（删除后确认 `D:\Project\REDMI` 只剩上表 7 项）。

WSL：

- `sources/gki/out`（176 GB）、`out`（9.4 GB）、`sources/gki/artifacts`。
- `artifacts` 下除最终 v24.2 dist 外的全部旧构建与归档（含只读 archived dist，先 `chmod -R u+w` 后删除）。
- `logs`（563 MB）、旧 worktree/构建树 `gki-v241`（7.5 GB）、`wt`（8.5 GB）、`wtp`（87 MB）。
- `/home/Fog/qemu-deb`、`qemu-arm64-deb`、`qemu-x86-deb`、`qemu-local/debs` 下载缓存（约 366 MB）。
- 旧传输包 `p26.bundle`（7 MB）、生成目录 `sources/gki/dts_out`、`__pycache__` 及失效 `git worktree` 元数据。

## 3. 保留完整性验证

- `__boot_stock.img` SHA256 `4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84`（67,108,864 B）。
- `__dtbo_stock.img` SHA256 `7d8e336bf10a1fff6cbf3f01ad0966bee5d28d5f60af12577c8796941a4505e2`（33,554,432 B）。
- 最终交付 boot 镜像 `__gki_deliver/bootimg/begonia-p3c24-v242-combined-boot.img` SHA256 `e6fe44f065a3706e02995e7dd12841ef71ada3939f1874c87890eccc1e5d020a`（16,478,208 B），与冻结记录一致。
- 主仓库与 `sources/gki/common` 在清理后 `git status` 均干净；`git worktree list` 仅剩主工作树。
- 已搜索 `C:\Users\commender`（深度 4）、`D:\Project` 其他项目（深度 3）、`G:\` 顶层：未发现本项目产物；仅保留 DSH 运行时自身的会话记录（`C:\Users\commender\.dsh\sessions`）以及既有个人资料 `G:\Phone-begonia`（非本项目生成，未触碰）。
- 清理脚本与日志留存在 `D:\Project\REDMI\__wsl\cleanup\`。
