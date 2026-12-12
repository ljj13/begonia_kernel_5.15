# begonia_kernel_5.15

[![ci](https://github.com/ljj13/begonia_kernel_5.15/actions/workflows/ci.yml/badge.svg)](https://github.com/ljj13/begonia_kernel_5.15/actions/workflows/ci.yml)

Redmi Note 8 Pro（`begonia`，MediaTek MT6785 / Helio G90T）内核移植工程：把原厂 Android 4.14 内核移植到
ACK/GKI `5.15.216-android14-11`（Kleaf 构建）。

仓库同时承担**源码管理、补丁体系、构建与验收脚本、P0–P2 全部技术报告**的职责。
内核代码以「固定上游 base commit + 可逐位复现的补丁序列」方式管理，克隆本仓库即可完整重建移植成果，
而不只是拿到报告。

---

## 当前状态（截至 P2 收尾）

| 项 | 状态 |
|----|------|
| MT6785 内核源码移植（clk / pinctrl / pmic-wrap / mfd / regulator / mmc / ufs / dts / kleaf） | ✅ P2 完成，10 个补丁，22 个文件 |
| Thin-LTO 干净构建 | ✅ 多次成功（见 `docs/P2_STORAGE_HOST_FINAL.md`、`docs/P2_FINAL_REPORT.md`） |
| Device Repro（bow 的 device 专属可复现构建） | ✅ 已建立，产物逐位一致 |
| UFS 2.1 在真机上完成初始化 / 分区识别 | ❌ 未验证（宿主 MCE 阻断真机实验） |
| 首次真机启动 | ❌ 未执行（P3 门禁 NO-GO） |
| 宿主环境（WSL2）UC MCE 根因 | ⚠️ UNRESOLVED，资源/虚拟化路径 LIKELY |

> **本仓库的内核产物从未在真实设备上运行过。** 任何 `Image`/DTB 都只经过离线构建、静态检查与打包验证，
> 不构成可启动或可刷写的承诺。

---

## 仓库结构

```
docs/             P0–P2 全部技术报告（P2_CLOSURE_REPORT.md 为阶段总报告）
docs/parts/       各章节原始草稿（由 docs 汇总生成，保留以供审计）
scripts/          构建、校验、打包、门禁脚本（bash + python3）
patches/          0001–0010 内核移植补丁（基于固定 base commit）
kernel/src/       补丁涉及的 22 个文件在 HEAD 的完整快照，便于直接阅读
identities/       base/head commit、tree hash、provenance、SHA-256 清单等身份证据
.github/workflows/ CI：身份复现、DTS 编译、静态门禁、ABI 差异、完整构建（需自托管 runner）
```

## 复现源码树（3 条命令）

```bash
# 1. 拉取固定 base commit（浅克隆，约 220 MB）
bash scripts/fetch_base.sh /tmp/begonia-5.15

# 2. 脚本会自动应用 patches/*.patch

# 3. 校验 tree hash 必须等于
#    e1329be5c492256992a5f0d44769e252435e6a8e
```

`scripts/fetch_base.sh` 在结束后会打印 `TREE_IDENTICAL` 或 `TREE_MISMATCH`。
CI 的 `identity` 工作流每次提交都会执行同一校验。

## 构建（Linux，Kleaf）

依赖：Ubuntu 22.04/24.04 x86_64、≥16 GB 内存、≥50 GB 空闲磁盘、`git`/`bazel`（由 `tools/bazel` 自动引导）、
`clang`/`lld`（由 Kleaf hermetic toolchain 提供）。

```bash
cd <kernel-tree>
bash scripts/build_device.sh          # 产出 artifacts/dist_begonia
bash scripts/build_device.sh CLEAN=1  # 强制干净重建
bash scripts/build_device.sh JOBS=6 LTO=thin DIST_DIR=$PWD/artifacts/dist_x
```

产物包含 `Image`、两棵 DTB、全部 `.ko`、`.config`、`System.map`、模块依赖清单与 `MANIFEST.txt`。

## 门禁

```bash
python3 scripts/p3_gate.py            # 生成 P3 准入判定
```

门禁把「静态技术进度」（P3-A/B/C/D）与「实际操作许可」（宿主稳定性、产物身份、恢复路径、用户授权）
分开评估，未满足实际操作许可时不会给出可执行结论。

## 持续集成

`.github/workflows/ci.yml` 在每次 push / PR 上运行 4 个作业（实测全绿耗时约 **3 分 16 秒**）：

| 作业 | 内容 | 实测 |
|------|------|------|
| `identity` | 秘密扫描、补丁清单、从固定 base 拉取并重放补丁、比对 tree hash | `VERDICT: TREE_IDENTICAL` |
| `static` | `cpp`+`dtc` 直接编译两棵 DTS、Kconfig 片段一致性检查 | `DTS_CHECK: PASS`（14,510 / 10,416 B）、`CONFIG_CHECK: PASS` |
| `gate` | 运行 `p3_gate.py` 产出静态准入报告（不据此判定成败） | 通过 |
| `source-archive` | 溯源记录 + 全仓库 SHA-256 清单并归档 | 通过 |

**完整 GKI 构建无法在托管 Runner 上完成**：`ubuntu-latest` 约 4 vCPU / 16 GiB 内存 / 14 GiB 可用磁盘，
而一次 Kleaf Thin-LTO 构建实测需要约 50 GiB 磁盘、峰值 8.6 GiB 内存（宿主侧 vmmemWSL 提交峰值 16.4 GiB）、约 10–13 分钟。
因此 `.github/workflows/kernel-build.yml` 只在带 `gki-build` 标签的**自托管 Linux Runner** 上执行，
托管 Runner 会在 preflight 阶段实测并打印资源缺口后主动跳过（不会假装构建成功）。

实验性产物（**从未在真机运行**）见 [Releases](https://github.com/ljj13/begonia_kernel_5.15/releases)。

## 身份

| 项 | 值 |
|----|----|
| 上游 base | `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`（GKI `android14-5.15` 2026-10） |
| 移植 HEAD | `49b2f247c4262620e65480eb2ee826ad552da50b` |
| tree hash | `e1329be5c492256992a5f0d44769e252435e6a8e` |
| 补丁 | `patches/0001`–`0010`，22 文件，+9735 / −8 |
| 工具链 | Kleaf hermetic clang（见 `identities/` 内 provenance） |

## 免责声明与边界

- 本仓库不包含 MTK 闭源固件、vendor blobs、分区镜像、签名私钥或任何设备个人数据。
- 不提供刷机教程；真机实验须在具备恢复路径与明确授权的前提下进行。
- 所有硬件寄存器/中断/时钟数值均以 `文件:行号` 形式在报告中给出出处，禁止凭猜测填写。

## 许可

内核派生代码与补丁：GPL-2.0（与上游 kernel/common 一致，保留原作者与版权声明）。
本仓库文档：CC BY 4.0。详见 `LICENSE`。
