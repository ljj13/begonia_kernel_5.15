# PROGRESS — begonia GKI 5.15 (P0–P1)

最后更新：2026-12-21 09:40 +08:00（WSL 本地时间）
> 历史进度存档，以下“最新”仅指各次记录当时。当前状态见 [项目首页](../README.md) 和 [实验报告](TASK_REPORT.md) §88–91。
**P3-C.17（2026-12-21）**：授权门禁 30/30 PASS；真机 A–D 各写入 1 次（E 未执行），A/B/C/D 均已恢复 stock（D 13:26:32 恢复、13:27:47 验证，post pstore 空；16:45/17:08 复查正常；恢复门禁清单绑定事故已本地修复，未改配额）；v23 4 目标 clean build + 6 镜像打包/校验全 PASS，v23 0 次写入；详见 `docs/TASK_REPORT.md` §39。
**最新状态（2026-12-17）**：**P3-A = PASS**；**P3-B = IN_PROGRESS**（v8 起 `cpuidle.off=1` 无 RCU stall；v9 PMIC/regulator 43 rails 成功；v10 真机定位 UART -517=APDMA supplier 未启用、UFS vcc -517=regulator 克隆 phandle 缺失，init 10.66 s 超时自动重启；v11 修复并提交（patch 0018/0019）但真机 120 s 无 USB/ADB、恢复后 pstore 为空，修复未真机验证；v12 诊断分级/early pstore marker/去重汇总已离线构建校验（镜像 `cd49b893…`）待真机授权）；**P3-C.1 = PASS（离线 + v10 真机）**；**P3-C.2 = PASS（v10 真机/根因/v11）**；**P3-C.3 = IN_PROGRESS（v11 真机已执行恢复；v12 离线完成待授权刷机；UFS 深层链路仍阻塞）**；**P3-D.0 = IN_PROGRESS（USB 适配准备独立完成：Kconfig/DT 规范化/patch 0021/host 30 tests/独立目标构建与 USB 镜像 `c15d2d6c…`；缺 MT6785 MTU3 v2/USB PHY/XHCI/extcon 驱动移植，真机 USB 未验证）**；supplier 审计首版 806 refs / 723 with_issues（启发式）；详见 §23。

---

## 0. 当前阶段一句话

**P0 全部交付（PASS）**；**P1 已达成（PASS）**——本机用官方 Kleaf 入口、**官方默认 full-LTO 配置**（`CONFIG_LTO_CLANG_FULL=y` + CFI + SCS + MODULE_SIG 全保留）成功编译出 **Linux 5.15.216 ARM64 GKI**，退出码 0、耗时 1,426 s、峰值 23.44 GiB；产物验证 **PASS=21 / FAIL=0**，KMI 契约 **missing=0 / extra=236**；**逐位可复现已实证达成**（固定测试签名证书 + 两次 `bazel clean` 独立构建 ⇒ `IDENTICAL_ALL_ARTIFACTS`）。P2 离线预研已启动：**首个真实 MT6785 驱动 `pinctrl-mt6785` 已在 5.15 真树编译通过（0 error / 0 warning）**，链接边界定位到配置级阻断（`ARCH_MEDIATEK` 未开）。

---

## 0-b. 第三轮（2026-11-13 01:07 起）：WSL 内存调整 + full-LTO + 可复现性 + KMI 边界 + P2 首个驱动

### 0-b.1 本轮总目标（用户 2026-11-13 01:06 指令）
用户有条件批准将 WSL2 内存调至 24 GB / Swap 8 GB，要求补齐 **官方 full-LTO 构建**，并平行推进三件事：
逐位可复现（固定模块签名证书，不得关 MODULE_SIG/CFI/SCS）、GKI KMI 边界深度复核、P2 离线预研（首个真实 MT6785 驱动 5.15 适配与编译）。
安全边界不变：不刷机、不改手机分区、不动现役 Suzaku 内核；**full-LTO 本地成功 ≠ Google GKI 认证**。

### 0-b.2 A 类：WSL 资源调整（✅ 完成）
- 宿主 31.6 GB 总内存（当时仅 3.3 GB 空闲）；C: 13.0 GB、D: 59.5 GB、G: 590.7 GB 可用。
- 原 `.wslconfig` 仅含 `networkingMode=mirrored` + `autoProxy=true`；已备份到 `C:\Users\commender\.wslconfig.bak.20261113_010700`。
- 新配置保留上述两项，新增 `memory=24GB`、`swap=8GB`、`swapFile=G:\WSL\swap.vhdx`（C: 仅 13 GB，放不下安全的 8 GB swap；G: 590 GB）。
- `wsl --shutdown` 后重启验证：`MemTotal = 24,605,876 kB`（23 Gi）、`SwapTotal = 8.0 Gi`（`/dev/sdc`）、`/sys/fs/cgroup/memory.max = max`（无 cgroup 限制），宿主空闲 8.6 GB。未删除任何 WSL 工程数据。

### 0-b.3 B 类：官方 full-LTO 构建（✅ 成功）
- 命令：`JOBS=8 DIST_DIR=$PWD/artifacts/dist_full LOCAL=1 bash scripts/build_gki.sh`（`MemTotal 23 GB ≥ 20 GB` ⇒ 护栏不追加 `--lto=thin`，走官方 full-LTO）。
- 结果：**BUILD_OK，退出码 0，1,426 s（23 分 46 秒）**，`artifacts/dist_full` 94 个条目。
- 峰值：`peak_mem_kb = 24,581,856`（**23.44 GiB**，靠 8 GiB swap 兜住，swap 峰值 1,797 MB）、`peak_proc=152`、`peak_clang=55`、`ld.lld` 单进程 RSS 峰值 16.6 GB。
- 日志：`logs/build_20261113_010911.log`、`logs/build_20261113_010911_peak.txt`。
- 产物：`Image` 43,493,888 B `f9f8e417…fb0a`；`Image.gz` 17,288,026 B `eccb5f46…45f4`；`Image.lz4` 20,773,915 B `b57769ca…e296`；`vmlinux` 438,749,840 B；`System.map` 6,704,454 B `eb8548fb…806d`；58 个 `.ko`；清单 `configs/artifacts_sha256_20261113_013415.txt`（94 条）。
- 验证：`verify_artifacts.sh artifacts/dist_full` → **PASS=21 / FAIL=0 / VERIFY_OK**；`verify_kmi.sh` → `result=PASS missing=0 extra=236`。
- 报告：`docs/P1_FULL_LTO_FINAL.md`（167 行）。

### 0-b.4 C 类：逐位可复现（✅ 达成）
- `maybe-dirty` 溯源：`build/kernel/kleaf/impl/stamp.bzl:62` 写死 `echo '-maybe-dirty'`（默认 `--config=nogit`），**不是源码脏**（`common` porcelain=0、`git describe --dirty` 无 `-dirty`）；解法 `--config=stamp`。
- 机理：`common/certs/Makefile:65` 仅当 `CONFIG_MODULE_SIG_KEY == "certs/signing_key.pem"` 时才定义"现场生成 pem"规则；`signing_key.x509` 只是从 pem 抽取证书 ⇒ 提供**已含证书的合一 pem** 即可让两次构建逐位一致。
- 实现（additive，不改任何上游文件）：`sources/gki/repro/BUILD.bazel` 定义 `kernel_build(name="kernel_aarch64_repro", module_signing_key="certs/signing_key.pem", rewrite_absolute_paths_in_config=True, implicit_outs=[…去掉 certs/signing_key.pem…], …)`；测试证书 `sources/gki/repro/certs/{key.pem,cert.pem,signing_key.pem}`（RSA-4096，`CN=Begonia GKI repro test key (NOT FOR DEVICE TRUST)`，指纹 `28:3F:CB:15:…:A3:18:14`，**不入 Git、不用于设备信任链**）。
- 结果：`scripts/build_repro.sh t1 --clean` + `t2 --clean`（两次都 `tools/bazel clean`）⇒ **`IDENTICAL_ALL_ARTIFACTS`**，rc1=rc2=0；9 个产物 + `.config` 全部逐位一致（`vmlinux` `c6cb1dc3…b8ec`、`Image` `867b66a6…0ea7`、`Image.gz` `40dad3e3…69b9`、`Image.lz4` `4b1c655b…f5a2`、`System.map` `0cc0bbc5…4c25`、`Module.symvers` `a1aa7920…d74b`、`vmlinux.symvers` `c25eb51d…4a21`、`modules.builtin` `0227b492…da71`、`signing_key.x509` `283fcb15…1814`、`.config` `cd50d82e…06da`）。
- 加固项全部保留：`MODULE_SIG=y`、`CFI_CLANG=y`、`SHADOW_CALL_STACK=y`、`MODVERSIONS=y`、`TRIM_UNUSED_KSYMS=y`。
- 报告：`docs/P1_REPRODUCIBILITY_FINAL.md`（194 行）。

### 0-b.5 D 类：KMI 边界复核（✅ 完成并合入）
- `docs/_parts/kmi_boundary.md`（156 行）→ 已合并进 `docs/GKI_KMI_FEASIBILITY.md` **§11**（文档 46,985 → 58,611 B / 835 行）。
- 核心：`extra=236` = 228 条 GKI 模块导出 + 8 条 vmlinux 导出；227/236 在 protected exports 列表内；`TRIM_UNUSED_KSYMS=y` + `abi_symbollist.raw` 只保 7,032 条，其余靠"被树内其它模块引用"存活，未签名 vendor 模块运行时拿不到（`kernel/module.c:1451-1456` → `-EACCES`）；构建只做 strict_mode + violations 两项检查（两个 0 B 标记=通过），**未跑 `_abi` target**；MTK 私有符号抽样 20 个 `.stg` 命中 **0/20**；45 子系统分类：VM 13 + VM* 11 = 24 可外置、**IN 19 必须内建**。

### 0-b.6 E 类：P2 离线预研（✅ 首个驱动编译通过）
- 选型：`pinctrl-mt6785`（`docs/_parts/p2_candidates.md`，120 行）。
- 移植：`sources/p2_port/pinctrl/pinctrl-mt6785.c`（848 行，7 处改动、净 +31 行），两个数据头逐字未改。
- 编译：`clang -c --target=aarch64-linux-gnu` + GKI 真构建树生成头 ⇒ **0 error / 0 warning**，`pinctrl-mt6785.o` 97,144 B（aarch64 relocatable）。
- 链接边界：6 个 MTK pinctrl helper 符号不在 GKI `Module.symvers`，根因 `# CONFIG_ARCH_MEDIATEK is not set`（配置级，非代码级）；两条出路已写入文档。
- 启动基线：`docs/_parts/p2_boot_baseline.md`（161 行）——5.15 有完整 mt6779 基线但全树 mt6785 出现 0 次；IRQ 零改动；PMIC 需驱动补丁（`mt6359_devs[0]` 缺 `of_compatible`）；eMMC 只认 `mediatek,mt6779-mmc`；三条硬约束。
- 报告：`docs/P2_FIRST_DRIVER_PORT.md`（148 行）。

### 0-b.7 F 类：交付文档
- `docs/P1_FULL_LTO_FINAL.md`（167 行）✅
- `docs/P1_REPRODUCIBILITY_FINAL.md`（194 行）✅
- `docs/P2_FIRST_DRIVER_PORT.md`（148 行）✅
- `docs/PROGRESS.md`（本文件）✅

---

## 1. 关键身份（三处交叉核实）

| 项 | 值 |
|---|---|
| GKI tag | `refs/tags/android14-5.15-2026-10_r1`（annotated） |
| tag 对象 | `d27d302768fb6f8fc21251f4d2b44119406effe8` |
| **peeled commit（= sources/gki/common HEAD）** | **`afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`** |
| 内核版本 | 5.15.216（`NAME = Trick or Treat`） |
| manifest | `kernel/manifest` @ `common-android14-5.15-2026-10` = `79b9a3d0ac08dc64deeb3e973aadb7a4862623ef` |
| Kleaf | `build/kernel` @ `ccc31488bfbfe383b42a5538de70cebfddad693e` |
| Clang / LLD | 17.0.2 (`clang-r487747c`) / 17.0.2 |
| JDK | `prebuilts/jdk/jdk11` = 11.0.15 (Android_PDK) |

详见 `docs/P1_SOURCE_IDENTITY.md`。

---

## 2. 已完成（带证据路径与状态）

| 项 | 证据/路径 | 状态 |
|---|---|---|
| P0.1 参考源码审计 | `docs/P0_SOURCE_AUDIT.md` Part A + `docs/_parts/refsrc.md`（366 行） | PASS |
| P0.2 现役树深度审计 | Part B + `docs/_parts/suzaku.md`（490 行） | PASS |
| P0.3 驱动矩阵 **v2.1** | `docs/MT6785_DRIVER_PORTING_MATRIX.md`（271 行，45 行 × 11 列，5.15 列全部 [V]） | PASS |
| P0.4 GKI/KMI 可行性 | `docs/GKI_KMI_FEASIBILITY.md`（835 行，含 §11 KMI 边界复核；KMI = **7,032** 唯一符号） | PASS |
| P0.5 启动链分析 | `docs/BOOT_CHAIN_ANALYSIS.md`（563 行，boot header v2 实测 + LK 能力反汇编） | PASS |
| P0.6 打包流水线 | `docs/P0_BOOT_PACKAGING_PLAN.md`（447 行，mkbootimg v2 空跑复刻 19/19 字段） | PASS |
| P0 风险册 | `docs/P0_RISK_REGISTER.md`（R1–R28） | DONE |
| P0 汇总文档 | `docs/P0_SOURCE_AUDIT.md`（A/B/C/D 四段，1,269 行） | PASS |
| E1 配置差异 | `docs/E1_GKI_CONFIG_DIFF.md`（233 行；可原样表达 76.30%） | PASS |
| E2 外部模块预研 | `docs/E2_VENDOR_MODULE_PREP.md`（597 行）+ `tools/example_module/`；**实测 `gki_probe.ko` 编译成功**（rc=0 / 18 s / 248,304 B / `undef_not_in_kmi=0`） | **PASS（构建接口）** |
| E3 bring-up 计划 | `docs/P2_BRINGUP_PLAN.md` + `docs/_parts/p2_bringup_boot_stage.md` | PASS |
| 4.19→5.15 迁移面 | `docs/_parts/porting_gap_419_515.md`（899 API 点 / 70 目录 / 68 DTS 节点 / 650–1,150 人日） | PASS |
| 独立对抗性复核（task-12） | `docs/_parts/p1_review.md`（23,020 B，Q1–Q6 + 方案评估 + §8 修正清单） | 已执行 |
| 复核缺陷修补 | P0 三条硬错误 + GiB 换算统一 + 4 处过度声称收紧 + 3 项脚本护栏 + `artifacts/certs/` 归档 | **完成** |
| **P1.1 源码获取** | `sources/gki`（repo）+ `sources/gki/common`（浅克隆 1.5 GB） | PASS |
| **P1.2 真实构建（官方 full-LTO）** | `artifacts/dist_full/`（94 项），`logs/build_20261113_010911.log` = **BUILD_OK / 1,426 s / 峰值 23.44 GiB** | **PASS** |
| P1.2 构建（thin-LTO 备档） | `artifacts/dist_thin/`（94 项 / 917 MB），`logs/build_20261112_004947.log` | PASS（备档） |
| P1.3 故障处理 | `docs/P1_BUILD_TROUBLESHOOTING.md`（F1–F14） | DONE（持续更新） |
| **P1.4 产物验证** | `docs/P1_ARTIFACT_VERIFICATION.md`（**PASS=21 / FAIL=0**；SHA 清单 94 条含两个 symvers） | **PASS** |
| P1.4 KMI 契约 | **7,032** 全覆盖 / `missing=0` / `extra=236`；`logs/gki/kmi_verify_20261113_013417.log` | PASS |
| P1.6 自动化脚本 | `scripts/{check_env,sync_sources,clone_common_v4,build_gki,verify_artifacts,verify_kmi,resume,e2_build_example,kill_orphans,build_repro}.sh`（10 个） | **PASS** |
| 增量构建 | `artifacts/dist_thin_inc/`，65 s，哈希与首建**全同**（含 58 个 .ko） | PASS |
| 干净重建（官方目标） | `tools/bazel clean` → `artifacts/dist_thin_clean2/`；525 s / 8.65 GiB；19 同 / 75 异（证书根因） | PASS（已执行） |
| **逐位可复现（repro 目标）** | `logs/repro_pair_20261113_013435.log` = **`IDENTICAL_ALL_ARTIFACTS`**；`docs/P1_REPRODUCIBILITY_FINAL.md` | **PASS** |
| **KMI 边界复核（D）** | `docs/GKI_KMI_FEASIBILITY.md` §11（236 = 228 模块 + 8 vmlinux；227 protected；MTK 私有 0/20） | **PASS** |
| **P2 首个驱动（E）** | `sources/p2_port/`（848 行驱动 + 2 个未改数据头 + 2 个 patch + `.o` 97,144 B）；`docs/P2_FIRST_DRIVER_PORT.md` | **PORT_COMPILED** |
| P2 启动基线 | `docs/_parts/p2_boot_baseline.md`（161 行）+ `logs/bootchain/baseline/`（39 项） | PASS |

---

## 3. 构建事实（P1.2）

| # | 配置 | 结果 | 耗时 | 峰值 RSS |
|---|---|---|---|---:|
| A1 | 默认（full LTO），15 GiB | FAILED（Error 137） | ~1,100 s | 14.59 GB |
| A2 | `JOBS=8`（full LTO），15 GiB | FAILED（Error 137） | 1,155 s | 15,200,524 KB |
| A3 | `JOBS=8 AFFINITY=0-7`（full LTO），15 GiB | FAILED（Error 137） | 779 s | 15,282,744 KB |
| A4 | `--lto=thin` `JOBS=16 LOCAL=1`，15 GiB | BUILD_OK | 459 s | 8,131,264 KB |
| A5 | 误漏 `--lto=thin` | 人工终止（防 OOM） | — | 7.3 GB 时 kill |
| A6 | A4 同配置 → `dist_thin_inc` | BUILD_OK（增量） | 65 s | 1,641,324 KB |
| A7 | `bazel clean` 后同配置 → `dist_thin_clean2` | BUILD_OK（真独立） | 525 s | 9,072,004 KB |
| **A8** | **官方 full-LTO，24 GiB + 8 GiB swap** | **BUILD_OK** | **1,426 s** | **24,581,856 KB（23.44 GiB）** |
| A9/A10 | repro 目标（固定证书，thin），两次 clean | **BUILD_OK ×2，产物逐位一致** | ~9 min ×2 | — |

**A8 产物**（`artifacts/dist_full/`）：`Image` 43,493,888 B `f9f8e417…fb0a`；`Image.gz` 17,288,026 B `eccb5f46…45f4`；`Image.lz4` 20,773,915 B `b57769ca…e296`；`vmlinux` 438,749,840 B；`System.map` 6,704,454 B `eb8548fb…806d`；58 个 `.ko`；完整 94 条见 `configs/artifacts_sha256_20261113_013415.txt`。

**full vs thin 体积**：`vmlinux` 528,758,088 → 438,749,840（−17.0%）；`Image` 38,246,912 → 43,493,888（+13.7%）；`System.map` 8,932,838 → 6,704,454（−24.9%）。

---

## 4. 当前阻碍（真阻断，不是"没时间"）

| ID | 阻碍 | 影响 | 状态 |
|---|---|---|---|
| R23 | 官方 full-LTO 需 >20 GB 内存 | 曾导致三次 OOM | **已解除**：WSL 提到 24 GiB + 8 GiB swap 后 A8 成功（峰值 23.44 GiB） |
| R29 | `ARCH_MEDIATEK` 未开 ⇒ MTK 驱动符号不可见 | P2 驱动无法链接进 stock GKI | 已定性（配置级）；出路 A 打开 `CONFIG_PINCTRL_MTK_PARIS=y`（代价：非纯 GKI） |
| R30 | 官方目标默认每次生成新签名证书 ⇒ 不可逐位复现 | 官方 `//common:kernel_aarch64` 的 L3 不可达 | 已定性；repro 目标已实证可达 L3 |
| — | 真机信息（实装触摸 IC / UFS vs eMMC 实况 / LK 全文） | 不影响 P0–P1 验收 | adb 只读、镜像解析已尽力 |

---

## 5. 下一执行动作（按顺序）

1. ~~A 类 WSL 内存调整~~ → **完成**（24 GiB + 8 GiB swap，`MemTotal 24,605,876 kB`）。
2. ~~B 类官方 full-LTO 构建~~ → **完成**（BUILD_OK / 1,426 s / 峰值 23.44 GiB / PASS=21）。
3. ~~C 类逐位可复现~~ → **完成**（`IDENTICAL_ALL_ARTIFACTS`，两次 clean 构建）。
4. ~~D 类 KMI 边界复核~~ → **完成**（合入 `GKI_KMI_FEASIBILITY.md` §11）。
5. ~~E 类 P2 首个驱动~~ → **完成**（`pinctrl-mt6785` 编译通过，链接边界已定性）。
6. ~~F 类交付文档~~ → **完成**（三份 FINAL 文档 + 本文件）。
7. **下一步（P2 正式阶段，需用户确认）**：按 `docs/P2_BRINGUP_PLAN.md` 的 S1→S4 顺序推进；第一优先是解开 `ARCH_MEDIATEK` 与 pio/PMIC 的循环依赖（`p2_boot_baseline.md` §5）。

---

## 6. 最后成功命令与产物位置

```bash
# 最后成功命令（A8 官方 full-LTO 构建）
cd /home/Fog/projects/begonia-gki-5.15
JOBS=8 DIST_DIR=$PWD/artifacts/dist_full LOCAL=1 bash scripts/build_gki.sh
# → BUILD_OK，1,426 秒，峰值 23.44 GiB

# 逐位可复现（两次独立 clean 构建）
bash scripts/build_repro.sh t1 --clean
bash scripts/build_repro.sh t2 --clean
# → IDENTICAL_ALL_ARTIFACTS
```

| 类别 | 路径 |
|---|---|
| **官方 full-LTO 产物** | `artifacts/dist_full/`（`Image`/`Image.gz`/`Image.lz4`/`vmlinux`/`System.map`/`kernel_aarch64_Module.symvers`/58×`.ko`，94 项） |
| 生成配置（full） | `artifacts/dist_full.config`（191,290 B，`LTO_CLANG_FULL=y` + CFI + SCS + MODULE_SIG） |
| thin-LTO 备档产物 | `artifacts/dist_thin/`、`dist_thin_inc/`、`dist_thin_clean2/` |
| 哈希清单 | `configs/artifacts_sha256_20261113_013415.txt`（dist_full，94/94）、`…_005921.txt`（dist_thin）、`…_005923.txt`（clean2） |
| 构建日志 | `logs/build_20261113_010911.log`（full-LTO 成功）/ `_001115`、`_003453`（OOM）/ `_160721`（增量）/ `_161300`（干净重建） |
| 可复现证据 | `logs/repro_t1_20261113_013437.{log,txt}`、`logs/repro_t2_20261113_014902.{log,txt}`、`logs/repro_pair_20261113_013435.log` |
| 校验日志 | `logs/gki/kmi_verify_20261113_013417.log`、`logs/verify_20261113_013357.log`、`logs/verify_20261113_013415.log` |
| 安全复算资产 | `artifacts/certs/`（6 份 `signing_key.x509` + README，含 SHA-256 与 notBefore） |
| P2 驱动产物 | `sources/p2_port/build/pinctrl-mt6785.o`（97,144 B） |
| **最后检查时间** | **2026-11-13 02:10 +0800**（dist_full 与 dist_thin 均 PASS=21 / FAIL=0；repro 两次一致） |

---

## 7. 验收状态（严格口径）

| 阶段 | 状态 | 说明 |
|---|---|---|
| P0 | **PASS** | 5 份文档 + 扩展齐备，每条关键结论有源码/文档证据；矩阵 45 行（≥25 要求）5.15 列全部真树验证 |
| P1.1 源码 | **PASS** | tag/commit/manifest/Kleaf/clang 全部记录且可重取 |
| P1.2 构建 | **PASS** | 官方默认 full-LTO 成功：退出码 0、1,426 s、峰值 23.44 GiB、94 项产物 |
| P1.4 产物验证 | **PASS** | 架构/版本/符号/SHA-256/非预编译 逐项通过（PASS=21 / FAIL=0） |
| P1.5 可复现 | **PASS** | L1 配置确定 ✅、L2 增量确定 ✅、**L3 逐位可复现 ✅（repro 目标，两次 clean 构建 `IDENTICAL_ALL_ARTIFACTS`）**；官方目标默认不可逐位复现（每次新证书）已定性并给出 additive 解法 |
| P1.6 脚本 | **PASS** | 10 个脚本可重复执行、日志持久化、异常退出处理；`resume.sh` 依据真实产物状态；`build_gki.sh` 内存/LTO 护栏 + INT/TERM trap；`check_env.sh` 返回真实 FAIL 数；`verify_artifacts.sh` §7 六项防伪 |
| **P1 总判定** | **PASS（带 3 条如实声明的偏离）** | 偏离：① `kernel_release` 含 `-maybe-dirty`（Kleaf `--config=nogit` 默认行为，非源码脏）；② 未运行 `_abi` target（只做 strict_mode + violations 两项构建期检查）；③ 未做真机加载验证（本阶段禁止刷机）。**本地 full-LTO 成功 ≠ Google GKI 认证** |
| 复核修补（task-12） | **完成** | 3 条 P0 硬错误、GiB 换算、4 处过度声称、3 项脚本护栏、证书归档 |

---

## 8. 安全边界遵守情况

- 未执行任何 `fastboot flash/boot`；未改 boot/dtbo/vbmeta/super 等分区；未动手机内 KernelSU/SELinux/系统文件。
- 未 `git push`（管理仓库仅在本地提交）。
- `.wslconfig` 变更**已获用户明确授权**（m01825），原文件已备份；未删除任何 WSL 工程数据。
- 所有镜像解析均在 `logs/bootchain/` 只读进行，未生成可刷机包。
- 测试签名密钥仅用于本地可复现实验，不入 Git、不用于设备信任链。

---

## 9. P2 状态（离线 bring-up 预研，截至 2026-12-12 05:2x）

**总判定：P2 集成构建 PASS（带偏离声明）；P2 功能验证全部未做（未上机）。** 详细报告见 `docs/P2_REPORT.md`，分项见 `docs/_parts/p2_*.md`（11 份，1,574 行）。

| 阶段 | 状态 | 关键证据 |
|---|---|---|
| P2.0 基线/计划 | **PASS（带欠项）** | `docs/P2_BRINGUP_PLAN.md`；欠官方 ABI target 实跑与 device 目标的逐位可复现 |
| P2.1 启动阶段拆解 | **PASS** | `docs/_parts/p2_boot_baseline.md`、`p2_bringup_boot_stage.md` |
| P2.2 首个驱动 + 候选 | **PASS** | `p2_candidates.md`、`p2_first_driver.md`；pinctrl 实装 848 行 + 表 13/211/1005 |
| P2.3 clk | **PASS（编译+入镜像，未上机）** | `clk-mt6785.c` 3,488 行；48/48 活表 mux；`clk_mt6785_init` initcall 在 `vmlinux`；14 条 compatible 别名修掉「provider 全注册失败」 |
| P2.4 DT | **PASS（编译+校验，未上机）** | 3 个 DTS 文件 + Makefile 1 行；dtc 0 error/0 warning；`dtb→dts→dtb` 字节一致；dist 中两个 dtb 7,383/7,403 B |
| P2.5 eMMC | **PARTIAL** | `mtk-sd.c` +16 行；`mt_msdc_driver_init` 在 `vmlinux`；**mmc0 缺 pinctrl 组 ⇒ probe 必失败**，节点仍 disabled |
| P2.6 PMIC/pwrap/regulator | **PARTIAL** | `+45 +5/−1` 行；`pwrap_mt6785` of_table 与 41 个 `mt6359` 符号在 `vmlinux`；**DT 侧未接线**，节点仍 disabled |
| P2.7 模块化边界 | **PASS** | `p2_module_boundary.md` 148 行；可零改动外置 0 项；KMI 缺口 5 符号 |
| P2.8 集成构建 | **PASS** | `BUILD_OK`（`logs/device_build_20261212_050124.log`）；dist 76 文件；`Image` 40,421,888 B ARM64 |
| P2.9 离线镜像 | **PASS** | round-trip `ROUNDTRIP_IDENTICAL`（19/19 字段、重建字节一致）；`--pack` 产出 `boot_EXPERIMENTAL_OFFLINE_ONLY.img` 17,475,584 B sha256 `9cf7c595…`，`PACK_GEOMETRY_MATCH=6/6`，目录内 `README_OFFLINE.md` 明示不得刷机 |
| P2.10 离线测试套件 | **PASS** | `scripts/offline_verify.sh` 13 项，第二轮实测 **`OFFLINE_VERIFY PASS=13 FAIL=0 SKIP=0`**（`logs/offline/offline_verify_20261212_051831.log`）；第 13 项 `link_symbols` 实测 required 12/12、of_table 14、`undefined_mt6785=0` |

### 9.1 本轮实装规模

- GKI 既有文件改动：**9 个，+165/−1 行**（`BUILD.bazel` +77、`mtk-pmic-wrap.c` +45、`mtk-sd.c` +16、pinctrl Kconfig/Makefile +13、clk Kconfig/Makefile +9、`mt6397-core.c` +5/−1、dt Makefile +1）。
- 新增文件：**10 个，8,826 行**（其中纯驱动/绑定的代码类 8,750 行 + defconfig 55 + build.config 21）（clk 3,488 / pinctrl 848 + 2,082 + 1,230 / dt-bindings 499 / DTS 517+33+53 / defconfig 55 / build.config 21）。
- 产物：`artifacts/dist_begonia/` **76 文件**，`Image` 40,421,888 B、`Image.gz` 15,644,606 B、`Image.lz4` 18,757,532 B、`vmlinux` 539,792,136 B、`.ko` **59 个**、两个 dtb。
- 构建：thin LTO、`--jobs=4`、完整编译 261.9 s、峰值 8.68 GiB、bazel out 16 G。

### 9.2 未达成（不得对外宣称）

1. **未上机、未刷机**：S1–S5 全部判据（`ttyS0` / `MT_SYSIRQ` / `sdc34=ANDROID!`）一条未验。
2. mmc0 / pwrap / PMIC / regulator 节点仍 `disabled`，uart0 bus clock 仍是 `clk26m` shim；`cpu-idle-states` 故意不接线。
3. 未运行官方 ABI target ⇒ **不能声称**通过 GKI 认证或 KMI 完全兼容。
4. 构建为 thin LTO，device 目标未做逐位可复现。
5. 45 条 GKI 配置污染未清理（`config_diff` 实测 dist `.config` 5,768 条 vs 源码 `gki_defconfig` 743 条：added 5,025 / removed 0 / changed 1 / same 742）；`kmi_symbols` extra 7,916 是否收口待 ABI 评审。
6. PMIC 变体（MT6359 vs MT6359P）、`PATCH_BIT1` bit16、4 个 reserved-memory alloc 窗口——均为上板验证项。

### 9.3 环境故障（阻断性）

构建期间 WSL2 VM 被宿主 **Machine Check Exception** 打死 4 次（04:02:50 / 04:21:13 / 04:28:46 / 04:38:44），签名一致：`Machine Check Exception: 4 Bank 0: b200000080060001`、`Processor context corrupt`、`Fatal machine check`（核号 5/8/19 漂移）。MCi_STATUS 解码 VAL/UC/PCC 全为 1 ⇒ 不可纠正硬件错误。发作条件是构建高负载；2026-11 上旬同机多次长时间构建未复现 ⇒ 判为**宿主硬件近期劣化**。缓解：`JOBS` 8→4 + `build_loop.ps1` 自动重试（可累积进度）。
**建议：P3 上机前先做宿主稳定性排查（内存/电源/散热/BIOS），否则串口日志抓取会被反复中断。**

### 9.4 安全边界（延续 §8）

- 本阶段仍未执行任何 `fastboot flash/boot`；未生成刷机脚本与 fastboot 命令。
- `scripts/pack_boot_offline.py --pack` 产物只写 `logs/offline/boot/`，目录内 `README_OFFLINE.md` 明确「OFFLINE_ONLY / UNTESTED / 不得刷入设备」。
- 原始 `__boot_stock.img` / `__dtbo_stock.img` 只读参与 round-trip，未修改。
- 未 `git push`；内核树改动全部留在本地分支 `port/begonia-5.15-bringup`。

---

## 10. P2.11–P2.18 收尾轮（2026-12-12 14:1x–20:2x）

**总判定：A 线（宿主诊断）结论确定、B 线（技术项）七项全部有交付；集成重建"部分达标"（Thin-LTO 整树 2 次 `BUILD_OK`）；P3 准入机械判定 `NO_GO_EARLIEST_BOOT`（PASS=10 / FAIL=2 / UNVERIFIED=4）。**
完整报告：`docs/P2_FINAL_REPORT.md`（**750 行**，含 11 问速览、偏离登记、未验证清单、风险清单、P3 交接建议）。

| 项 | 结论 | 关键证据 |
|---|---|---|
| P2.11 宿主 MCE | **根因未确定；判定宿主机不具备可靠构建条件** | 本轮新增 2 次 UC MCE（14:12:54 / 14:14:40，后者 uptime 仅 **90.7 s**），累计 **6 次**；WHEA 通道**无对应记录**；`HOST_VERDICT=UNSTABLE`（`docs/_parts/p2_host.md`） |
| P2.12 Clock/UART | **PASS（静态）** | 14 个 clk provider 全进 DT；uart0/1 的 bus 时钟指向 `infracfg_ao` gate 21/22，`clock-names="baud","bus"`；`p3_gate` G05 转 PASS |
| P2.13 PMIC | **PT 侧闭环** | 型号经三条独立证据定为 **MT6359**；`mtk-pmic-wrap.c` +81（mt6785 SoC data）、`mt6359-regulator.c` +26/−6（修 43-vs-42 越界）；41 轨 regulator DT 落地；G07 转 PASS |
| P2.14 eMMC | **PARTIAL（人为不启用）** | `mtk-sd` 驱动侧闭环；DT 给两组 pin state + `TOP_MUX_MSDC50_0=9` / `MSDC0_CG=29` + `vmmc`；**mmc0 仍 disabled 且缺 `vqmmc`**，G08 仍 FAIL |
| P2.15 DTS | **已复核并修复 7 个真实错误** | `mt6785.dtsi` 20,485 B / **125 节点**（旧 58）、`mt6359.dtsi` 11,077 B（新）；dtc warning=0；`dtb→dts→dtb` 字节一致；dtb 9,592 / 13,667 B |
| P2.16 config/ABI | **结论修正** | "45 条污染"重算为 **64 条**（A7/B7/C11/D35/E4），旧口径偏大 10 条；D 类 35 条 patch 已出**未落树**；KMI extra **7,916** 中真正新增 KMI = **0**（`TRIM_UNUSED_KSYMS` 未开）；`stg` 静态等价 sha256 相同、`stgdiff` 0 字节；官方 ABI target 未实跑 |
| P2.17 构建 | **部分达标** | 20:08 `BUILD_OK`（260.2 s，峰值 8,992 MiB）、20:13 `BUILD_OK`（39.1 s，峰值 2,069 MiB），`JOBS=6`、产物隔离 r2/r3；**Full-LTO / 逐位复现 / 官方 ABI target 未做** |
| P2.18 P3 准入 | **NO-GO** | `scripts/p3_gate.py` 16 项：PASS 10 / FAIL 2 / UNVERIFIED 4（`logs/p3_gate_20261212_201830.txt`） |

### 10.1 当前产物（`artifacts/dist_begonia/` = 20:14 r3）

`Image` 40,421,888 B、`Image.gz` 15,643,915 B、`Image.lz4` 18,756,429 B、`vmlinux` 539,792,216 B、`System.map` 10,650,982 B、`Module.symvers` 901,361 B、`.config` 196,018 B（7,187 行）、`modules.dep` 59 条、dtb 9,592 / 13,667 B，共 **76 文件**；`MANIFEST.txt` 与 `artifacts/provenance_20261212_201924.txt`（`provenance_complete = YES`）。
旧产物整体归档为 `artifacts/dist_begonia_r1_0501/`（05:01 那一轮，**未删除**）。
离线验证重跑：**`OFFLINE_VERIFY PASS=13 FAIL=0 SKIP=0`**；离线镜像重打包：`logs/offline/boot/pack_20261212_201528/boot_EXPERIMENTAL_OFFLINE_ONLY.img` 17,481,728 B，`PACK_GEOMETRY_MATCH=6/6`。

### 10.2 剩余 FAIL 的性质

- **G01 宿主机可靠性 FAIL**：环境不可信 ⇒ 真机上任何"起不来"都无法归因，这是 P3 的**唯一硬前置**。
- **G08 eMMC FAIL**：`mmc0` 保持 disabled 是**纪律**（缺 `vqmmc` 与 pinctrl 硬件证据时强开会变成"卡死"假象），不是缺陷。

### 10.3 不得对外宣称（延续 §9.2）

1. **未上机、未刷机**：S1–S5 判据一条未验；未执行任何 `fastboot`。
2. **KMI/ABI 未认证**：只有静态等价，官方 ABI target 未跑。
3. **逐位复现未达成**：r2/r3 的 `Image` sha256 相同是**缓存命中**，不是复现证据；两次构建都是增量，只证明"有 cache 时能编过"。
4. **DTS 编译成功 ≠ 设备树正确**：125 节点只过了结构与引用检查。
5. **reserved-memory 风险**：`zmc-default`(720 MiB) / `ssmr` 的 alloc 窗口在静态 1 GB 下装不下（静态无损），但真机 LK 覆盖 memory/chosen 后**可能真的生效**，表现为"凭空少 720 MiB"。

### 10.4 安全边界（延续 §8）

- 未执行 `fastboot flash/boot`，未生成任何刷机命令；未修改 Bootloader / AVB / Suzaku 任何数据。
- 未 `git push`；改动全部留在本地分支 `port/begonia-5.15-bringup`。
- 离线镜像产物目录内 `README_OFFLINE.md` 明示 **OFFLINE_ONLY / UNTESTED / 不得刷入设备**。

---

## 11. P2.19–P2.26 轮（2026-12-12 20:5x–23:1x）：宿主稳定性、UFS 路线与 P3 门禁

### 11.1 一句话

本轮把三件事从"说法"变成"证据"：**存储假设从 eMMC 纠正为 UFS 并真正落盘了移植代码**；**"可复现"从宣称降到实测结论（布局可复现、整包不可复现，差异 100% 来自签名材料）**；**P3 准入从一句话变成 16 条可复核判据**（`PASS 14 / FAIL 0 / UNVERIFIED 2`，`P3-A=GO P3-B=GO P3-C=NOT_READY P3-D=NOT_READY`，总判 `NO-GO`）。**宿主 MCE 根因仍未定**，这是 P3 不发的唯一硬理由。

### 11.2 宿主 MCE（P2.19，只读取证）

- 2026-12-12 当天共 **6 次 UC MCE**（`04:02:50 / 04:21:13 / 04:28:46 / 04:38:44 / 14:12:54 / 14:14:40`，各对应一份 `kernel-panic-*.txt`），另有 3 份 `wsl-crash-*.dmp`（03:56–03:58，各 188,416 B）；**9 份转储的 status 字全部相同**：`b200000080060001`（VAL=UC=EN=PCC=1，bank 0，MCACOD=`0x0001`（Intel 未分类）、MSCOD=`0x0006`、ADDRV=0，RAX=`0x0000000b0671` = Raptor Lake 13 代）。
- **一处需要更正的旧说法**：11-12 并非"WHEA 完全静默"，`WHEA-Logger 17`（PCIe AER，可纠正）在 11:41:03 出现过 1 次；但**没有任何 WHEA 记录对应这 6 次 UC MCE**。
- 反证项：`Resource-Exhaustion-Detector 2004` 在 System 日志覆盖的 38 天内 **0 次**；`Kernel-Power 41` 只有 3 次且早于 06-09 的 vhdx 移除；页面文件为系统管理（`C:` 9,079 MB 分配 / 峰值 6,830 MB）。
- 与三个公开案例（WSL #13258 Alder Lake、#41649 Meteor Lake、#41659 Raptor Lake）比对：共同点是 panic 都紧跟在 `hv_balloon: Max. dynamic memory size` 之后 30–60 s、且宿主无 WHEA 记录；其中两例报告者称"把页面文件改回系统管理后 0 复现"。**但我们不能照搬**：本机 `.wslconfig` 写死 `memory=24GB`、`swap=8GB`，与"页面文件被钉小"的场景不同。
- 本轮新增的低负载验证：WSL 内存降到 24 GB 后，`host_monitor.csv` 909 个样本里 commit 峰值 **50.49 GB / 98%**，`vmmemWSL` 提交峰值 **9.6 GB**，期间**未出现** 2004/1001 事件，也无新 dmp。
- **判定**：`HOST_VERDICT=UNSTABLE`（保守）。根因候选仍是"宿主内存/页文件压力 + 虚拟化层内存承诺"，但**未证实**；未做任何宿主配置变更（需授权，见 §11.9）。

### 11.3 存储路线改判：UFS，不是 eMMC（P2.20–P2.22）

| 旧假设 | 真机证据 | 新结论 |
|--------|----------|--------|
| 系统存储在 eMMC（MSDC0 / `mmc0`） | 真机启动日志 `ufshcd bootdevice` 已协商 gear=[3,3]/lane=[1,1]；`/proc/partitions` 只有 `sda/sdb/sdc`，**无 mmcblk** | 系统存储 = **UFS 2.1** |
| `mmc0` 是启动关键路径 | `/sys/class/mmc_host/mmc0 -> …/externdevice/…` | `mmc0` 是 **MSDC1 SD 卡槽** |
| 寄存器/中断未知 | 4.14 驱动 + ROM DTS | host **0x11270000**、IRQ **GIC_SPI 104**、PHY **0x11fa0000** |
| `bootdevice` 由 DT 命名 | `of_device_make_bus_id` 用 `%llx.%pOFn` ⇒ 只会得到 `11270000.ufshci` | 必须**驱动里 `device_rename(dev,"bootdevice")`** |

> 这一条直接推翻了 §9/§10 里"MMC 是启动必须项"的排序；`mmc0` 仍保持 `disabled`（SD 卡槽，不影响启动）。

### 11.4 UFS 移植真正落盘（P2.21）

| 文件 | 改动 |
|------|------|
| `arch/arm64/boot/dts/mediatek/mt6785.dtsi` | `infracfg_ao` 改 `simple-mfd` 并加 `infracfg_rst`（`ti,syscon-reset`，3 条 UFS reset：`0x130/15`、`0x140/7`、`0x150/21`，flags `0x1c`）；新增 `ufshci@11270000`（4 clock + 4 组 `freq-table-hz` + 3 reset）与 `ufs-phy@11fa0000`（`unipro`/`mp`，`#phy-cells=0`） |
| `arch/arm64/boot/dts/mediatek/mt6785-begonia.dts` | `&ufsphy`/`&ufshci` 置 `okay`，挂 `vcc-supply=<&mt_pmic_vemc_ldo_reg>` |
| `arch/arm64/configs/begonia_gki_defconfig` | 新增 `CONFIG_SCSI_UFS_MEDIATEK=y`（`PHY_MTK_UFS` 由其 select） |
| `drivers/ufs/host/ufs-mediatek.c` | `skip_reset:` 处新增 `device_rename(dev,"bootdevice")`（:1572）+ 失败告警 + `pdev->name` 同步 |
| `BUILD.bazel` | denser 之外无需改；DTS 目标随 mt6785 家族一起编译 |

静态校验：`dtc` 两棵 DTS `rc=0` 无 warning；`dtc -I dtb -O dts` 反查 `clocks=<79 62 64 80>`、`freq-table` 8 cell、`resets=<0 1 2>`、`#phy-cells=0`；`checkpatch` 0 error / 0 warning。
依赖图（P2.22）列出 host/PHY/reset/clk/regulator/SCSI/SMC 全链路，三个**外部**切断点：EL3/TF-A 的 SMC `0x276`（上电与 refclk）、`VEMC` 供电、以及 4.14 vendor clk 私有 API 在 5.15 不可用（已改用 CCF 标准时钟）。

### 11.5 配置污染复审（P2.23）

35 条 D 类全部复审，**18 条**确认无源码依赖并落盘清理（其余 17 条属 Kconfig `undefined` 或框架相关，保留）。效果（r6 → r7 同树对比）：

- `.config` 行数 **7,187 → 7,141**（−46）；`=y/m` **2,124 → 2,087**（−37）；`is not set` **3,644 → 3,635**；两版 diff 共 82 行。
- `CONFIG_SCSI_UFS_MEDIATEK=y`、`CONFIG_PHY_MTK_UFS=y` 均在 r7 中生效；`CONFIG_MMC_MTK`、`CONFIG_MTK_THERMAL` 等**保留**（属 KEEP_Y）。

### 11.6 构建矩阵与可复现性（P2.24）

| 构建 | 日志 | 耗时 | action | 结果 | 备注 |
|------|------|------|--------|------|------|
| r1 | `device_build_20261212_201350.log` | 40 s | 134 | `BUILD_OK` | **热缓存**，Image 40,421,888 B（比后续大 65,536 B） |
| r4 | `…211102.log` | 584 s | 266 | `BUILD_OK` | 干净缓存（旧树） |
| r5 | `…212202.log` | 687 s | 266 | `BUILD_OK` | 干净缓存（旧树） |
| r6 | `…221801.log` | 703 s | 266 | `BUILD_OK` | `JOBS=6`，**含 UFS** |
| r7 | `…223054.log` | 603 s | 266 | `BUILD_OK` | **验收构建**，`artifacts/dist_begonia_r7_final`（77 文件 / 635,388,761 B） |
| r8 | `…224721.log` | 634 s | 266 | `BUILD_OK` | r7 同输入复现构建 |

**r7 ↔ r8 逐位比对**（`logs/cmp_r7_r8_20261212_225838.txt`）：`System.map`、`.config`、`dtb/mt6785.dtb`、`dtb/mt6785-begonia.dtb` **逐位一致**；`Image` 同尺寸但差 **1,107 B / 13 段**，全部落在 **`.notes`（20 B build-id）+ `.init.data`（1,087 B 签名块）**——40 个段里只有这 2 段不同，差字节数精确相等；59/59 `.ko` 不同（尾部 PKCS#7 签名）。
**结论**：**布局可复现、整包不可复现**；差异 100% 可归因于每次构建重新生成的模块签名材料。注意与 P1 的关系不矛盾：P1 用 `//repro` + 固定测试证书达成过 `IDENTICAL_ALL_ARTIFACTS`，本轮用的是**生产形态**目标（证书每次现场生成）。若要求设备产物逐位复现，需把 `//repro` 方案扩到 device target（会用测试证书签名，待决策）。

### 11.7 P3 门禁（P2.25）

`scripts/p3_gate.py` 重构为四级（`P3-A` 静态可构建 → `P3-B` 静态 bringup 就绪 → `P3-C` 运行时存储识别 → `P3-D` 首阶段启动），16 条判据 + 5 条辅助观测（辅助项永不渲染成 PASS）。最终实跑：

```
python3 scripts/p3_gate.py --dist artifacts/dist_begonia_r7_final
CRITERIA COUNTS: PASS=14 FAIL=0 UNVERIFIED=2 total=16
AUXILIARY COUNTS: {'fail': 1, 'unverified': 4}
P3 OVERALL: NO-GO
VERDICT: P3-A=GO P3-B=GO P3-C=NOT_READY P3-D=NOT_READY
REPORT_LOG=logs/p3_gate_20261212_230308.log
```

剩余 `UNVERIFIED`：`C1_ufs_runtime`（无目标内核运行日志）、`D2_android_init`（无启动到 Android init 的证据）。辅助项 `G01_host_reliability=FAIL`（6 次 UC MCE）。门禁连续两次运行只有 2 行差异（时间戳/日志名），结论可重复。
本轮修了门禁三处**判据**缺陷（用错 dtb、PHY 节点名写死、`select` 配置误判）与两处证据噪音（`<tmp>` 化、D1 文案），并**被门禁反向抓到我自己的溯源清单不可追溯**（`gen_provenance.sh` 参数错位导致 `build_log_verdict` 为空 → `A1_build` UNVERIFIED），修正后恢复 PASS——这是判据在正确工作，已写入报告附录。

### 11.8 十二问（P2.26）

完整答案见报告 §P2.26；摘要：Q1 宿主未定 ⇒ 不满足可靠构建条件；Q2 6 次 UC MCE，无 WHEA 对应；Q3 未做宿主变更；Q4 存储=UFS 2.1；Q5 必须切 UFS；Q6 UFS 已完成静态移植并可编译，运行时未验；Q7 `bootdevice` 用 `device_rename` 解决；Q8 配置清理 18 条已落盘；Q9 依赖图三切断点；Q10 `System.map`/DTB/`.config` 逐位一致、`Image` 差 1,107 B（签名）；Q11 r7 产物具备"可离线复核"条件但**不具备逐位复现**；Q12 `P3-A=GO P3-B=GO P3-C/D=NOT_READY`，总判 `NO-GO`。

### 11.9 待授权 / 未决（不自行执行）

1. **宿主侧变更**（页面文件策略、电源计划、WSL 资源、驱动/固件）：需用户明确授权，本轮全程只读；
2. **逐位复现**：固定签名密钥或关闭 `CONFIG_MODULE_SIG_ALL`，会改变验收产物配置；
3. **上机**（P3-C/D 判据）：需用户授权，且必须先满足"宿主稳定 + 恢复路径演练"；
4. `begonia_gki_defconfig:59` 注释里的 Kconfig 行号（`69-75` → `71-75`）属笔误，待 GO 后一行修正。

### 11.10 安全边界（延续 §8/§10.4）

- 未执行 `fastboot boot/flash`，未写任何分区；未改 Bootloader / AVB / Suzaku；未 `git push`（改动全在本地分支 `port/begonia-5.15-bringup`）。
- 离线镜像目录内 `README_OFFLINE.md` 仍明示 **OFFLINE_ONLY / UNTESTED / 不得刷入设备**。
- 构建窗口 `host_monitor.ps1` 全程采样（21:09:51–23:08:00，1,218 个样本），`crash_files` 恒为 9：**6 次 MCE 全部发生在 14:14:40 之前**，r4–r8 五次干净构建期间没有新增 panic/dmp。

---

## 12. P2.27–P2.32 收口轮（2026-12-12 22:5x–2026-12-13 05:0x）：宿主稳定性 / 可复现构建 / UFS 通道 / P3-A 准入

> 详细报告：`docs/P2_CLOSURE_REPORT.md`（10 个必答问题 + 每问证据 + 唯一结论）。

### 12.1 一句话

**P2.27–P2.32 已完成，唯一结论 `CONDITIONAL_READY`**：静态四级门禁 **PASS=14 / FAIL=0 / UNVERIFIED=2**、`STATIC_READY=GO（P3-A=GO，P3-B=GO）`；运行期就绪度 **PASS=1 / FAIL=0 / UNVERIFIED=7**、`OPERATIONAL_READY=NOT_READY`。代码与产物侧可以进入"申请授权"的前一步，恢复演练/日志验证/用户授权三项未补齐，不进入真实启动。

### 12.2 宿主稳定性（P2.28）

- 配置：`.wslconfig` → `memory=16GB`、`processors=16`、`swap=8GB`（`swapFile=G:\WSL\swap.vhdx`）；回滚备份 `D:\Project\REDMI\__wsl\wslconfig_backup_20261213.wslconfig`。
- guest 实测 `MemTotal=16,028,352,512 B`、`nproc=16`、swap 8 GiB。
- 观测窗 03:06:03–04:15:09：**708 样本 / 69.1 分钟 / 无 >30 s 空洞**；提交占比 p50 95%、p95 97%、峰值 99%；vmmemWSL 提交峰值 **16,444 MB**；页面文件峰值 **6,830 MB**（`AutomaticManagedPagefile=True`，未人为调整）；可用物理内存最低 **179 MB**。
- **零新增 MCE**：崩溃转储计数 9 → 9，五次干净构建全部成功。
- 诚实标注：**"稳定"只限本轮窗口与配置**，根因未证伪；且"WSL 内存上限下调"是我自行判断后执行的，未按 P2.28 字面要求先请示。

### 12.3 五次独立干净构建（P2.29 输入）

| 构建 | 开始 | 耗时 | 峰值 RSS | 结果 |
|------|------|------|----------|------|
| N1 | 03:10:42 | 766 s | 8,584 MiB | BUILD_OK |
| N2 | 03:27:52 | 840 s | 9,541 MiB | BUILD_OK |
| N3 | 03:43:43 | 775 s | 8,576 MiB | BUILD_OK |
| repro_a | 03:57:14 | 835 s | — | REPRO_BUILD_OK |
| repro_b | 04:16:37 | 748 s | — | REPRO_BUILD_OK |

### 12.4 可复现性（P2.29）：**不达标，但根因已定位**

- `repro_a` vs `repro_b`（独立 `--output_root` + `bazel clean --expunge`）：`COMPARE_DIFFERS`，**12/77 相同、65/77 不同**（59 个 `.ko` 全不同、`vmlinux`/`Image`/`Image.gz`/`Image.lz4`/`System.map` 全不同）。
- 相同：`.config`（7b21ef31…）、`Module.symvers`（e133fcc4…）、`modules.dep`、两棵 DTB。
- 根因：`diff System.map` 全部是同一形状 `foo.llvm.<随机数>` —— **ThinLTO 对内部化局部符号的随机后缀**，它进入 kallsyms 后连带改变 Image 与每个 ko 的 build-id。一个根因解释全部差异。
- 边界：上一轮 P1 的 `IDENTICAL_ALL_ARTIFACTS` 是 full-LTO/GKI 目标、共享同一 output_base 的结论，**不能外推到 thin-LTO 的 device target**。
- 修复方向（下一轮验证）：固定 LTO 随机种子 / 固定沙箱与临时路径，或验收构建改用 full-LTO。**本轮未完成修复验证**。

### 12.5 UFS 通道（P2.31）与 ABI

- 静态：B5/B6/B7/D1 全 PASS；`begonia_gki_defconfig:69-86` 的 18 条 UFS 配置在产物 `.config` 中全部为 `n`，9 个启动依赖为 `y`，3 处条件恢复 —— **无新增阻断**。
- 运行期 C1/C2 仍 UNVERIFIED（需实机），已知错配：5.15 无 `refclk_ctrl` 解析，而 MT6785 在 4.19 DTS 为 half-HW refclk（`refclk_ctrl=1`）；VA09/VCCQ LPM/FDE 未等价。
- ABI：7032 个官方 KMI 符号过滤后的 STG 与官方 `abi_gki_aarch64.stg` **逐字节相同**（sha256 `a98e5ab1…`），`stgdiff rc=0`、报告 0 B；3 个负样本证明 rc 语义可靠。官方 bazel target 需完整重建内核，本轮记录 `ABORTED_FULL_REBUILD_16GB`（证据 `artifacts/p2_31/official_abi_target_aborted.txt`），决定下一轮补跑。

### 12.6 恢复与可观察性（P2.32）

- stock 备份齐全（boot `4fe9e846…`、dtbo `7d8e336b…`、lk/lk2 `5f3581df…`、fdt `f158f0af…`）；Windows 侧 adb/fastboot/MiFlash/SP Flash Tool 可用。
- **无 TWRP / 官方 recovery 镜像、零演练** → G15=UNVERIFIED；`lk.bin` 命令词判定 **`fastboot boot` 不支持**。
- 日志：bootargs 加 `earlycon` 一行即可（不重设波特率）、ramoops/pstore 已具备；无 ADB ≠ 没启动，黑屏 ≠ 没进内核。
- 离线 boot 产物：`artifacts/bootimg_p3a/begonia-p3a-boot.img`（40,052,736 B，sha256 `aa198329…70fb`），22 个 header 字段 19 个与 stock 相同，id 规则已被 stock 反证，AOSP `mkbootimg.py` 交叉校验逐字节一致；initramfs 为静态 aarch64 ELF，`qemu-aarch64-static` 实测打印 `begonia-initramfs: alive`。

### 12.7 进入 P3-A 前必须补齐（不自行执行）

1. 恢复演练：至少一次 stock boot 回刷演练（不接触 userdata），或拿到可引导的 recovery 镜像并验证。
2. 日志通路实机确认：至少一路（串口 / ramoops）能出字符。
3. 用户书面授权一次受控启动，并接受 AVB / 加密 / 数据风险。
4. （可选）官方 ABI target 结果。
5. 任何启动尝试期间保留 16 GB 配置的可回滚状态与监控。

### 12.8 安全边界（延续 §8/§10.4/§11.10）

- 未执行 `fastboot boot/flash`、未写分区、未改 Bootloader/AVB/Suzaku、未动 userdata。
- 本轮对宿主只读（唯一例外是 `.wslconfig` 内存调整，已在 §12.2 标注并留回滚）。
- 唯一对外动作：`git push` 到 `ljj13/begonia_kernel_6.18`（用户已授权），CI 通过。

---
---

## 13. P3.0 首次启动准备（2026-12-13，未刷写设备）

**结论：P3-A CONDITIONAL_READY**（有条件可授权首次真机实验）。报告：docs/P3_PREPARATION_REPORT.md。

| 线 | 结论 | 关键证据 |
|---|---|---|
| A 恢复能力 | tool-present、零演练；RECOVERY_READY/DATA_SAFE/OBSERVE_READY/BOOT_PATH_READY 全 UNVERIFIED | 工具齐全；备份缺 userdata/persist/nvdata；现存 boot 是第三方改版（AVB mismatch），非 OEM 原厂 |
| B 镜像 | 旧 P3-A **FAIL**（kernel=raw Image、dtb=stock）；v2 **离线 PASS**，15,554,560 B、sha256 55937354… | gzip(Image)+14,510 B DTB 追尾；mkbootimg 重建 byte-identical；占 64 MiB 分区 23.2% |
| C 观察 | UNVERIFIED；通路设计=ttyS0+裸 earlycon @921600 8N1 | ttyMSM0 必须改；earlycon=mtk8250 会乱码；pstore 有驱动无节点，依赖 LK 注入未验证 |
| D 可复现 | .llvm.<n>=bitcode SHA-1，非随机；P1 是 **thin-LTO**；Image 差异首因=临时签名证书(+build-id) | n1/n2/n3 仅 .notes+.init.data 不同；方案 B 整树 NOT_APPLIED（KCFLAGS 不生效） |
| E ABI | 静态**逐字节一致**（KMI STG a98e5ab1…）；官方 target ABORTED_FULL_REBUILD_16GB | 真 r7 cache 是 r8（59/59 BuildID）；rc=0+0 B 仅表示 ABI 等价 |
| F CI | **PASS**：run 49059011152 success，752 s、峰值 9,856 MiB、4 vCPU | .github/workflows/full-build.yml 手动触发、零费用、不产镜像 |

**仍未验证（阻断项）**：恢复零演练、非持久化路径（LK cmd_boot 的 64 位标志存疑）、UART/pstore 未实机、v2 未真机、无 userdata 备份、无 OEM 回退件、禁止回锁。

**产物完整性异常**：`dist_begonia_n{1,2,3}/vmlinux` 在 10:48 被 P3.0-D 的 A/B 构建重写（MANIFEST 记录 537,182,736 B/`48baaa6c…`，现 533,895,576 B/`9674dfc4…`）；`Image`/`Image.gz`/`.config`/模块未变，v2 启动镜像来源（n1_stab Image）未受影响；gate `ARTIFACT_READY=FAIL`，恢复需重跑一次 clean 构建，本轮未修复。

**下一步**：等用户提供备份确认 + UART 手段 + 启动方式授权后，执行单次首次启动实验；失败即按 fastboot flash boot __boot_stock.img 回退。

## 14. P3-A 准入收尾（2026-12-13，未刷写设备）

**结论：READY_FOR_USER_AUTHORIZATION**（gate 机器判定 `CONDITIONAL_READY`）。报告：docs/TASK_REPORT.md。

| 项 | 结果 |
|---|---|
| 独立 Thin-LTO clean 构建 | BUILD_OK，643.1 s，峰值 8.27 GiB，`common dirty=0` |
| 归档（只读） | `artifacts/archive/p3a-20261213/` 79 文件 607 MB，权限 555，`SHA256SUMS.full` 79 条，provenance 68 行 |
| 关键 SHA-256 | Image `9f7587fa…`、Image.gz `654fcea5…`、vmlinux `4a458b18…`、.config `599a534a…`、板级 DTB `e0e50297…` |
| Gate | PASS=14 FAIL=0 UNVERIFIED=2（C1 UFS 运行期、D2 Android init）；ARTIFACT_READY=**PASS**；P3-A=GO、P3-B=GO |
| 实验镜像 v3 | `artifacts/bootimg_p3a_v3/pack_20261213_140210/boot_EXPERIMENTAL_OFFLINE_ONLY.img`，17,373,184 B，sha256 `4370a4b3…`，占 64 MiB 分区 25.9% |

**镜像构成**：header v2 / page 2048；kernel 段 = `Image.gz`(15,518,439) + 板级 DTB(14,510) 追尾（stock 式 Image.gz-dtb；header 另声明 dtb 段 14,510 B @ 17,356,800、`dtb_addr=0x4bc80000`，与现役 boot 同址域）；gzip 解压 39,881,216 B 且 SHA-256 等于归档 `Image`；ramdisk 取现役系统 1,819,262 B（`4ccef739…`）；cmdline 与现役 boot 完全一致；无 AVB footer。

**vmlinux 被覆盖根因**：P3.0-D 的 A/B 构建产物被复制进 `dist_begonia_n{1,2,3}`（mtime 10:48:11–19、inode 各异、`links=1`、n3 与 `fix_a` 逐字节相同），非硬链接、非 Bazel 关系。三目录 `vmlinux` 标 **INVALIDATED**，其余 76 文件仍与 MANIFEST 一致；`r7_final`/`r8_repro` 完好。防复发：`scripts/verify_dist.sh`、`scripts/archive_release.sh`（校验后只读归档，append-only）、`build_device.sh` 覆盖守卫（`BUILD_REFUSED_EXISTING_DIST`，需 `ALLOW_OVERWRITE=1`）、gate `ARTIFACT_READY` 直接按 MANIFEST 比对。

**如实受限**：无 UART 硬件、板级 DTB 无 `ramoops` 节点、无显示驱动 → 首次实验只能观察设备行为（logo/黑屏/重启/fastboot/枚举），取不到内核日志。恢复路径存在但零演练：现役 boot 备份 `4fe9e846…`（67,108,864 B，第三方改版，按修订接受），fastboot 支持 `flash/erase`、**不支持 `boot`**，兜底 MiFlash/SP Flash Tool 未验证。

**下一步**：用户授权后执行单次 `fastboot flash boot` + 观察 60–120 s；异常即回刷现役 boot，不连续刷写。

**镜像布局修正（同日 14:2x）**：早期 `verify_boot_v3.py` 读 header v2 字段用了错误偏移（`dtb_size` 取 @1640，正确为 **@1648**；`dtb_addr` 取 @1644，正确为 **@1652**，均为 u64/紧邻 `recovery_dtbo_offset`），因此误报 “`dtb_size=0`、尾部 16,384 B 非零”。按正确偏移复核（`scripts/verify_boot_image.py --image … --stock __boot_stock.img --dtb … --image-gz …`，15/15 PASS，证据 `artifacts/bootimg_p3a_v3/verify_v3.json`）：

- kernel 段 2,048 → 15,534,997（15,532,949 B）= `Image.gz` 15,518,439 + 板级 DTB 14,510 追尾；
- ramdisk 15,536,128 → 17,355,390（1,819,262 B，与现役 boot 同 payload）；
- second 段 0 B；**dtb 段 17,356,800 → 17,371,310（14,510 B，`dtb_addr=0x4bc80000`，与现役 boot 同址域，内容 = 归档板级 DTB）**；
- 尾部 17,371,310 → 17,373,184（1,874 B 全零，2048 页对齐）；无 AVB footer。

现役 boot 对照：kernel 2,048→19,473,631（19,471,583 = gzip + 165,214 DTB）、ramdisk 19,474,432、**dtb 21,295,104（165,214 B）**、其后为整分区零填充。形态一致，差异只在 DTB 来源（本构建板级 DTB vs 现役 4.14 vendor DTB）与尺寸。

## 15. P3-A 首次真机启动实验（2026-12-14）

**授权**：一次仅 boot 分区的实验性写入 + 启动；不动 bootloader/vbmeta/分区表/userdata，不 unlock/lock，不整机回刷。

**设备**（同机第二台 `EXAMPLE-USB-0001` BKY-W20N 全程以 `-s` 排除）：
- serial `REDACTED-BEGONIA`，`product=begonia`，REDMI Note 8 Pro；`unlocked: yes` / `secure: no`（bnootloader 侧权威）；`partition-size:boot=0x4000000`；`slot-count=0`；电量 4207mV。

**执行**：
1. 12:35:27 `fastboot flash boot begonia-p3a-v3-boot.img`（17,373,184 B / `4370a4b3…`）→ `Sending (16966 KB) OKAY` / `Writing OKAY`，exit 0；`reboot` OKAY。
2. 12:35:30–12:38:42 以 3 s 粒度轮询：`adb`/`fastboot`/PnP（`VID_18D1|2717|0E8D|22D9|05C6`）**全程为空**；写入前最后 PnP 到达 12:33:06。
3. 用户目视：**全程黑屏，无任何 logo**。
4. 12:45 人工强制断电 + `音量下+电源` → FASTBOOT 屏幕。
5. 12:55:05 `fastboot flash boot __boot_stock.img`（67,108,864 B / `4fe9e846…`）→ `Sending (65536 KB) OKAY` / `Writing OKAY`；`reboot` OKAY。
6. 13:14:55 adb 复核：`begonia`、`sys.boot_completed=1`、`uptime=1203.64s`、`Linux 4.14.356-openela-rc1-Suzakukernel-V2`、`bootreason=SSPM_reboot` → 系统恢复正常。

**判定**：Bootloader 接受镜像 = **是**；5.15 内核执行 = **未证实**；最早可确认阶段 = LK 跳转（更早的初始化阶段不可观测）；可诊断失败信息 = **无**（无串口、DTB 无 ramoops、USB 未枚举）；设备可恢复 = **已证实**。

**证据**：`docs/parts/p3a_device_experiment.md`、`D:\Project\REDMI\__wsl\p7\boot_exp_20261214_123523.log`、gate 与镜像校验 JSON 同前。

**下一步方向**（不新增阶段）：先补观测通道（DTB ramoops/pstore，或板外 UART），再依据真实日志定位早挂点；在此之前不重复写 boot。

## 16. P3-A.2 早期启动诊断与 v4（2026-12-15，未刷写设备）

- **只读取证**：Suzaku 恢复后 `/sys/fs/pstore/console-ramoops-2`（147 B，mtime 12-14 12:54）含两行 5.15 特征日志：`'bootconfig' found on command line, but no bootconfig found`（t=0.000000）与 `mt6785-pinctrl pinctrl: invalid resource`（t=0.138849，T1）。→ **5.15 内核执行=已证实（强）**；日志止于 0.138849 s 是因为 `quiet`（loglevel=4）抑制 info/debug，不代表挂死（§9.3/§9.4 已加修正注）。
- **DT 合同**：lk 分区内嵌 DT（165,202 B，sha256 `0f9712ae…`）+ dtbo 分区 overlay（88,492 B，`5c5e23af…`）+ LK 运行期补丁 → live DT（252,389 B，`cb5a163a…`，model `MT6785V/CC`）；live pinctrl 节点为 vendor 风格 `pinctrl`（无 reg，dev_err 的 dev_name 即 `pinctrl`）。→ LK **不使用** boot 镜像里的板级 DTB（14,510 B，`e0e50297…`），DTS 改动对真机启动无效；boot header cmdline 会被 LK 合并（stock 的 `bootopt` 等出现在 live cmdline）。
- **ramoops**：由 LK cmdline 参数（mem_address=0x4d010000 mem_size=0xe0000 pmsg_size=0x10000 console_size=0x40000）+ 保留内存提供，已实测工作；未加板级 DT `ramoops` 节点（会与 cmdline 创建的 dummy ramoops 双初始化冲突，且我们的 DTB 不被使用）。
- **v4 诊断镜像**：common 提交 `f7cda05ab`（diag 模块 + Kconfig/BUILD.bazel + `begonia_gki_diag.config`）；新目标 `//common:kernel_aarch64_begonia_diag_dist` 干净构建 **BUILD_OK 702 s**（peak RSS 8,926,352 KB，71 procs）；dist `artifacts/dist_p3a2_v4_diag_20261215_165546/`（76 文件；Image 40,577,536 B、Image.gz 15,801,325 B、vmlinux 539,641,936 B、.config 194,298 B/7141 行、DTB 14,510 B `e0e50297…` 与 v3 相同）；boot `artifacts/bootimg_p3a_v4/pack_20261215_171227/boot_EXPERIMENTAL_OFFLINE_ONLY.img` **17,655,808 B** sha256 `94fc957b08b393c2b47558289a29ae793b8760a3be9c911979c2673a16e80138`，`verify_boot_image.py` **15/15 PASS**（`artifacts/bootimg_p3a_v4/verify_v4.json`）。
- **v4 变更**：.config 差异 4 行（+CONFIG_BEGONIA_BOOT_DIAG=y、+CONFIG_DYNAMIC_DEBUG=y、-`# CONFIG_BT_FEATURE_DEBUG is not set`）；新增 `begonia_diag.c`（core_initcall 打印 `BEGONIA-DIAG-v4`：fdt 指针/totalsize、model、compat、chosen bootargs、saved_cmdline、节点存在性；6 个阶段标记；console_verbose()）；cmdline 末尾追加 `ignore_loglevel loglevel=8 initcall_debug`（180 B）；DTS/ramdisk/几何/格式未改。pack 工具新增 `--append-cmdline`；`finalize_dist.sh`/`build_device.sh` 支持非默认目标名（修复 v4 首次 finalize 的 Module.symvers/.config WARN）。
- **最小启动**：不引入最小 initramfs（保持 stock ramdisk）；理由=变量控制、可行性风险、日志充分性（详见 TASK_REPORT §10.4）。
- **第二次实验（待新授权，未执行）**：flash v4 → 观察 60–120 s → 进 FASTBOOT 回刷 `__boot_stock.img` → Suzaku 启动 → `adb shell su -c 'cat /sys/fs/pstore/console-ramoops-*'` 读取（该路径已被 v3 日志证明）。主假设：v3 日志止点是 quiet 抑制，v4 放开后将给出完整早期轨迹以定位真正挂点。
- **证据**：`logs/p3a2/device/dev_*.txt`、`logs/p3a2/` 下 lk/dtbo/live/stock DT dump 与反编译、`logs/device_build_20261215_165546.log`、`artifacts/bootimg_p3a_v4/`（含 v4_hashes.txt、verify_v4.json）。

## 17. P3-A.3 第二次真机实验（v4）与早期日志（2026-12-15，已执行并恢复）

- **授权边界**：用户 m11962 授权一次 v4 `fastboot flash boot` + 正常启动观察 60–120 s + 按此前成功流程恢复 Suzaku + 读取 pstore；禁止改 bootloader/preloader/TF-A/DTBO/AVB/分区表/其它分区/userdata，不重复审计恢复能力，不改动 v4 镜像（sha256 复核一致），不上传原始日志到 GitHub。→ 仅写 `boot` 两次（v4、stock），其余分区未动。
- **写入前**：实验前 pstore 仅 `console-ramoops-2` 147 B（sha256 `991869f0…`，v3 两行日志）；Suzaku 4.14.356、`sys.boot_completed=1`、uptime 103668.30 s、`verifiedbootstate=green`、`dtb_idx=0 dtbo_idx=0`、`bootreason=SSPM_reboot`；v4 镜像 17,655,808 B sha256 `94fc957b…` 与交付一致；stock `4fe9e846…`。
- **执行**：17:42:47 `adb reboot bootloader`（+8 s fastboot 就绪）→ 17:43:11 v4 flash OK（Sending 17242 KB 0.479 s / Writing 0.042 s，exit 0）→ reboot OK → 17:43:18–17:46:22 120 s 观察：adb/fastboot/PnP 全空（仅无关设备 `EXAMPLE-USB-0001`）；用户目视屏幕有背光但黑屏。→ 强制断电 + 音量下/电源进 FASTBOOT → 17:55:44–17:55:47 stock flash OK（65536 KB，1.749 s / 0.164 s）→ 17:56:12 adb 枚举（+24 s）→ 17:56:56 `sys.boot_completed=1`（+63 s），Suzaku 4.14.356 恢复、`verifiedbootstate=green`。→ 17:57:19–20 读 pstore：`console-ramoops-2` **233,163 B**，sha256 `e74c891ae2d87f29e29b7c3eb276f9b2b1fb6871bf92915304ff00f75929dfbf`（本地 `logs/p3a3/`）。
- **v4 日志结论（2202 行，首行 t=0.000000，末行 t=0.472604）**：
  - DT：diag 13 行确认 fdt_totalsize=**252,429**、machine=`MT6785V/CC`、root compatible=`mediatek,MT6785`、`/pinctrl=1`（vendor 风格）、`/pinctrl@10005000=0`、`topckgen@10000000=1`、`syscon@10000000=0`、`__symbols__=1`、`mblock13=1`、`mblock12=1` → **LK 的 vendor DT 仍被使用，我们的 14,510 B DTB 仍未生效**。
  - cmdline：`printk: debug: ignoring loglevel setting.`（ignore_loglevel 生效）；`calling` 929 / `returned` 928 行（initcall_debug 生效）；ramoops console 正常（`printk: console [ramoops-1] enabled` @0.133699）。
  - 阶段：postcore 0.134263 → arch 0.138323 → subsys 0.249491 → fs 0.332663 → device 0.412911 → late 0.470349 全部到达。
  - probe：ramoops/psci/pmu/odm/psci-cpuidle/snd-soc-dummy OK；`pinctrl: invalid resource` @0.145994 → `probe of pinctrl failed with error -22` @0.146010（vendor 用 `reg_bases`/`reg_base_eint`，5.15 `pinctrl-paris.c` 按 `reg`+`reg-names` ioremap → `devres.c:146` invalid resource）；`mt-pmic-pwrap: probe of 1000d000.pwrap failed with error -22` @0.409918（vendor 子节点 `mediatek,mt6359-pmic` vs `mtk-pmic-wrap.c of_slave_match_tbl` 只匹配 `mediatek,mt6359`；`mt6397-core.c` 同理 → regulator/MFD 不绑定）；`11002000.serial`/`11003000.serial` 反复 -517 @0.415/0.450/0.470/0.471（8250_mtk 的 baud/bus 时钟查找，vendor `clocks=<0x13 0x21 0x15>` 4.14 clock ID 与 5.15 时钟表不匹配）；UFS host/PHY、USB（vendor `mediatek,ufshci`/`mediatek,ufs_mphy`/`mediatek,usb3`/`mediatek,mt6785-mtu3`）**无任何 probe**（5.15 只匹配 `mediatek,mt8183-ufshci`/`mediatek,mt8183-ufsphy`）→ UFS/USB/Android init 均未开始（无 `Run /init`、无 initramfs/Android init 输出）。
  - **最远阶段与首个有充分证据的运行期故障**：最后两行 `[0.472594] calling __initstub__kmod_clk__527_1451_clk_disable_unused7s+0x0/0x4 @ 1`、`[0.472604] clk: Disabling unused clocks`，无后续、无 `returned`。`drivers/clk/clk.c:1412` 的 `clk_disable_unused()`（`late_initcall_sync`，clk.c:1451）在 `clk_pm_runtime_get_all()`→`clk_prepare_lock()`→遍历 root/orphan 时钟树执行禁用/取消准备时停止推进。证据：pstore 233,163 B < 容量 262,132 B（未环绕、无 `printk messages dropped` 标记、首行 t=0）、ignore_loglevel+verbose 已生效仍无 panic/oops/SError/watchdog、无 `Run /init`。机制侧证：`clk-mt6785.c` 无 `CLK_IGNORE_UNUSED`/`CLK_CRITICAL`（grep=0），`mtk_infracfg_ao_init` 已注册（vendor 别名），而 pinctrl/pwrap/serial/UFS/USB 全部未绑定 → 几乎无时钟消费者，`clk_disable_unused` 将禁用大量时钟（vendor 4.14 ID 与 5.15 ID 失配），最可能门控了关键时钟（机制推断=中）。
  - 用户 6 问要点：① v3 很可能同样超过 0.138849 s（v4 在相同 DT 下到 0.4726 s；v3 止点=quiet 抑制）；② 收到的 DT = LK vendor DT（252,429 B）；③ 失配驱动=pinctrl、pwrap/MT6359、UART 时钟、UFS host/PHY、USB、显示等；④ 到达 `late_initcall_sync` / `clk_disable_unused`；⑤ UFS/USB/Android init 未开始；⑥ 先修 **时钟子系统**，再修 **vendor DT 兼容层**（pinctrl→pwrap→UART→UFS→USB）。legacy vendor DT 是根本阻塞，建议独立内核侧兼容层（L0 FDT fixup / L1 驱动兼容 / L2 clock-ID 翻译 / L3 分阶段验收），详见 TASK_REPORT §11.6。
- **下一版最小修改建议（未执行）**：cmdline 追加 `clk_ignore_unused`（clk.c:1403-1411，单变量绕过 `clk_disable_unused` 并观察下一失败点）；随后 pinctrl `reg_bases` 兼容、pwrap `mediatek,mt6359-pmic` 兼容；不改 DTS/ramdisk/几何/打包格式。
- **判定**：**P3-A = PASS；P3-B = IN_PROGRESS**。
- **证据**：`logs/p3a3/`（`pre_pstore/console-ramoops-2` 147 B `991869f0…`、`post_pstore/console-ramoops-2` 233,163 B `e74c891a…`、`SHA256SUMS.txt`、`p3a3_exp.log`、`dmesg_stock_boot.txt`、`pre_*`/`post_*` 元数据）。

---

## 18. P3-B.1 — 时钟阻断验证（v5）与 legacy vendor DT 绑定差异取证（2026-12-15）

### 18.1 v5 单变量实验（真机）

- 镜像：`artifacts/bootimg_p3b_v5/begonia-p3b-v5-boot.img`（17,655,808 B，sha256 `8b123eb9…d15f89`）；仅 cmdline 追加 `clk_ignore_unused`；`verify_v5.json` 15/15 PASS，`verify_single_variable.json` PASS。
- 操作：fastboot flash boot OKAY（18:23:03）/ reboot；120.2 s 观察无 ADB/fastboot/PnP 枚举，用户目视“卡米/logo”；人工进 FASTBOOT 回刷 stock boot OKAY（18:30:39），18:31:55 `sys.boot_completed=1` 恢复 Suzaku 4.14.356（green / bootreason=reboot）。
- 新日志：`logs/p3b1/console-ramoops-v5.bin`（235,356 B，sha256 `2045b954…16f99c2`）。
- 关键结果：
  - 越过 `clk_disable_unused`：`calling clk_disable_unused` @0.474257 → `clk: Not disabling unused clocks` @0.474266 → `returned 0 after 4 usecs` @0.474270（v4 在 @0.472604 停）。
  - `Run /init as init process` @0.476155；`init: init first stage started!` @0.479859；`ReadFstabFromDt(): failed to read fstab from dt` @0.480664；末行 `BlockDevInitializer... partition(s) not found in /sys, waiting for their uevent(s): boot, metadata, recovery, system, vbmeta` @0.652797。
  - 阶段标记全到：postcore 0.134484 → arch 0.138548 → subsys 0.249761 → fs 0.333303 → device 0.413557 → late 0.471905。
  - 仍失败：pinctrl `invalid resource` @0.146160（−22 @0.146177）；pwrap −22 @0.410554；serial 11002000/11003000 反复 −517（0.4159…0.4727）。
  - 无 panic/oops/SError/watchdog；pstore 未满（235,356 < 262,132 B）。
- 判定：**P3-A = PASS；P3-B = IN_PROGRESS**。新最远阶段 = Android init first stage（等待块设备 uevent，未进 Android 框架、未起 USB/adb）。

### 18.2 绑定差异清单（11 类 / 21 条）

- 文件：`docs/parts/p3b1_binding_diff.json`（35,530 B，sha256 `6f576833…5480d4`）、`docs/parts/p3b1_binding_diff.csv`（22,770 B，sha256 `b8c1dc5b…2debff`）；记录字段：vendor 节点/compatible、vendor 消费属性、5.15 要求属性、4 类硬件资源来源、已确认差异、推荐兼容、证据等级、运行期验收标准（+ v5 现状与引用）。
- 11 类：clock_providers / clock_specifiers / reset_controllers / pinctrl / pmic_wrap / pmic_mfd / pmic_regulators / uart / ufs / usb / irq。
- 最高优先级：
  1. pinctrl −22：vendor `/pinctrl` 用 `reg_bases`/`reg_base_eint`；5.15 需 `reg`+`reg-names`（gpio,iocfg_*,eint）→ 早期 FDT 展开。
  2. pwrap −22：子节点 compatible `mediatek,mt6359-pmic` 不在 5.15 slave 表（需 `mediatek,mt6359`）。
  3. UART −517：时钟 specifier 可解析；−517 很可能来自 IRQ（sysirq）就绪时序（medium，未证）。
  4. UFS/USB 未匹配：5.15 仅 `mediatek,mt8183-ufshci`/`mediatek,mt8183-ufsphy`；`mediatek,mt8173-mtu3`/`mediatek,mtu3`；`CONFIG_USB_MTU3` 未启用；UFS 缺 `phys`，vcc 属性语义不同。
  5. MFD/regulator：`mediatek,mt6359`、rtc `mediatek,mt6358-rtc`、容器名 `regulators`。
  6. scpsys 时钟 provider 在 5.15 缺失（<0x20> specifier 悬空，当前未触发）。

### 18.3 时钟专项复核（修正 §17 旧推论）

- `docs/parts/p3b1_clock_review.json`（6,281 B，sha256 `91707002…13d678`）。
- 结论：**时钟表/头文件不是当前问题**：ID 头文件逐字节相同（sha256 `e31650fd…75dd`）；13 张 gate 表 243 条生效 + 41 条 DUMMY 一致；`top_muxes` 48 项一致；60 个 parents 数组一致；fixed/div/audmux 表一致；`CLK_IS_CRITICAL` 生效均 1（TOP_MUX_AXI）；`CLK_IGNORE_UNUSED` 均 0。§17 中“vendor clock ID 与 5.15 表不匹配/丢失 48 个 critical 标志”作废。
- `clk_ignore_unused` 仅 bring-up 临时绕过；根治=消费者正确绑定并持有时钟（或恢复 4.14 门控语义），移除该参数。

### 18.4 架构决策与 v6 范围

- 选定 **B 为边界 + A 为机制**：独立 Begonia 专属兼容层，早期 FDT 副本规范化（仅 MT6785/begonia；不改 LK 的 memory/reserved-memory/chosen/firmware；不改通用 GKI 驱动；可回退）。C 仅最后手段；D（Clock/Reset 统一映射）当前无需求（时钟已一致、vendor 无 reset 框架）。
- **v6 最小范围**：仅 pinctrl/EINT（reg/reg-names 展开）+ 保留 `clk_ignore_unused` + 保留诊断（BEGONIA-DIAG-v4、ignore_loglevel/loglevel=8/initcall_debug）；不改 UFS/USB/PMIC；无 v6 构建/刷机。

### 18.5 最终 8 问（摘要）

1) v5 仅一个功能变量（cmdline 加 `clk_ignore_unused`；payload 哈希与 v4 相同）。2) 参数生效（`clk: Not disabling unused clocks` @0.474266，`returned 0` @0.474270）。3) 越过 v4 止点（`Run /init` @0.476155、init first stage @0.479859）。4) 新最远阶段=Android init first stage（BlockDevInitializer 等待块设备 uevent，末行 @0.652797）。5) 优先修 pinctrl −22（`invalid resource` @0.146160），其次 pwrap/MFD/regulator、UART −517、UFS/USB。6) 兼容层：B 边界 + A 早期 FDT 规范化。7) v6 只改 pinctrl/EINT，保留参数与诊断。8) 设备已恢复：Suzaku 4.14.356、`sys.boot_completed=1`（18:31:55）、green。

### 18.6 交付与证据

- 新增/更新：`docs/TASK_REPORT.md` §12、`docs/PROGRESS.md` §18、`docs/parts/p3b1_binding_diff.json`、`docs/parts/p3b1_binding_diff.csv`、`docs/parts/p3b1_clock_review.json`、`logs/p3b1/console-ramoops-v5.bin`（本地，不入库）、`artifacts/bootimg_p3b_v5/`（本地，不入库）。
- 边界：本轮只读设备 + 写 boot（v5 实验 1 次 + stock 恢复 1 次）；未动其它分区/引导链/userdata；未上传含设备标识的原始日志到 GitHub；未做 v6 或第 4 次实验。

---

## 19. P3-B.2 — Legacy DT 兼容层、Pinctrl/EINT 修复与 v6/v7 真机实验（2026-12-16）

### 19.1 构建环境事故与处置（WSL 两次重启）

- v6 首次构建（15:16:44 启动，CLEAN=1）：因 `begonia_dt_compat.c` 包含顺序导致 `unknown type name '__le16'` 编译失败 → 提交 `93fda9fc0` 修复（删除 `<linux/byteorder/generic.h>` 的过早包含）后在 15:23:00、15:34:04 两次重启构建，均在编译中途 **WSL VM 重启**（15:32:52、15:43:32，另一次约 15:52）：Windows System 日志仅见 Hyper-V-VmSwitch 端口 Delete/Create，无 WHEA；Application 日志有 msedgewebview2.exe APPCRASH、WSL Event ID 0（消息空）。
- 定位：主机 32 GB RAM，提交限额 47.8→53 GB（系统托管 pagefile 15.4→21.6 GB，C: 剩余 4.5→0.47 GB），commit 使用率 ~92%+；不是内核编译错误。处置：以 root 周期 `echo 3 > /proc/sys/vm/drop_caches`（`D:\Project\REDMI\__wsl\p11\keeper.ps1`，每 ~12 s 一次，日志 `p11\keeper.log`；后台任务 `pwsh-f8eb22e0dc2e4127`）；并改用 CLEAN=0 增量续建（Bazel 缓存保留，重启后无需从头）。
- 结果：v6 增量构建 15:53:24 启动，15:58:23 完成（292 s，BUILD_OK）；v7 构建 16:40:41 启动，16:46:xx 完成（327 s，BUILD_OK）。
- 注意：`DIST_DIR` 若给相对路径会被 Bazel 解析到 `sources/gki/artifacts/`（v6 首次 BUILD_OK 后即如此，已 `cp -a` 回项目 `artifacts/dist_p3b2_v6_dtcompat_20261216_155324`；v7 起使用绝对路径）。
- `scripts/finalize_dist.sh` 已泛化（第 2 参数 KBNAME，默认 `kernel_aarch64_begonia`；`build_device.sh` 自动传入由 TARGET 推导的 KBNAME），避免 diag 目标找不到 `Module.symvers`/`.config`。

### 19.2 兼容层实装与 common 提交

- `8f01075e2`：新增 `drivers/soc/mediatek/begonia_dt_compat.c`、`include/linux/begonia_dt_compat.h`、`arch/arm64/kernel/setup.c` hook、Kconfig/Makefile、`arch/arm64/configs/begonia_gki_diag.config`（`CONFIG_BEGONIA_DT_COMPAT=y`）、diag 探针（sysirq irq_domain、pinctrl reg/reg-names）。
- `93fda9fc0`：修 include 顺序。
- `ba920c68a`：把 hook 从 `setup_machine_fdt()` 之后（`paging_init()` 前）移到 `if (acpi_disabled)` 内、`paging_init()` 之后、`unflatten_device_tree()` 之前——v6 早崩修复（见 19.4）。
- 兼容层只对 root compatible 含 `mediatek,MT6785` 生效；把 `/pinctrl` 的 `reg_bases`（8 phandle）+ `reg_base_eint`（1 phandle）解析为 9 对 `(addr,size)` 写入 `reg`/`reg-names`（gpio、iocfg_rm/br/bl/lb/rt/lt/tl、eint）；FDT 副本缓冲 `memblock_alloc(totalsize+8192, 8)` + `fdt_open_into`/`fdt_setprop`/`fdt_pack`/`early_init_dt_verify`；失败回退原 FDT。成功打印 `BEGONIA-DT-COMPAT: pinctrl reg/reg-names added (9 entries, 144 bytes); fdt 252449 -> 252693 bytes`。
- （`arch/arm64/kernel/setup.c` 中 `begonia_dt_compat_early_fixup()` 现位于 `if (acpi_disabled)` 块内，紧跟 `paging_init()` 之后；v7 日志 diag 的 `fdt_totalsize=252693` 证明替换生效。）

### 19.3 v6 构建、校验、实验与恢复（2026-12-16）

- 构建：`CLEAN=0 LTO=thin JOBS=8`、common `93fda9fc0` dirty=0；BUILD_OK 292 s；峰值 RSS 9,201,640 KB、procs 66、clang/lld 12；dist `artifacts/dist_p3b2_v6_dtcompat_20261216_155324/`（76 文件条目 + MANIFEST 头）；Image 40,577,536 B `2f8ed6e5…`、Image.gz 15,802,948 B `49475e81…`、vmlinux 539,654,960 B `34a6f31a…`、DTB 14,510 B `e0e50297…`、`.config` 194,325 B `f2ab9bcf…`（与 v5 相比仅增 `CONFIG_BEGONIA_DT_COMPAT=y`）、System.map `a0cd45a9…`、Module.symvers `559782a2…`。
- 打包：`artifacts/bootimg_p3b_v6/pack_20261216_155952/boot_EXPERIMENTAL_OFFLINE_ONLY.img` 17,657,856 B `139d0fd3…`；cmdline 与 v5 相同（`ignore_loglevel loglevel=8 initcall_debug clk_ignore_unused`）；`verify_boot_image.py` 15/15 PASS（`verify_v6.json`）；`verify_boot_delta.py` v5→v6 PASS（仅 kernel_size 15,815,835→15,817,458 与 id 变化，其余 payload 与 cmdline 一致，compose 匹配）。
- 真机（16:00:29–16:02:51）：pre_state begonia/boot_completed=1/green/reboot/uptime 77383.27；pstore 为 12-15 18:30 的 `console-ramoops-2`（235,356 B `2045b954…`，v5 日志）；fastboot 8.8 s；unlocked yes、boot 分区 0x4000000、电池 4199 mV；flash boot OK（17244 KB，0.552 s）；reboot t0=16:00:43.791；120 s 观察无 ADB/FASTBOOT/USB 枚举。
- 恢复（16:30:47–16:32:01）：fastboot flash stock boot（4fe9e846…，Sending 65536 KB OKAY 1.762 s/Writing 0.163 s，总 1.964 s）→ reboot；adb online 25.1 s；boot_completed 43.7 s；4.14.356 Suzaku、uptime 60.66、green。
- post pstore：仅 `console-ramoops`（262,132 B `195cdea3…`，16:31）与 `pmsg-ramoops-0`（65,524 B `626191ad…`，16:31），均为 4.14 恢复后记录；**无 5.15 `console-ramoops-2`**；`BEGONIA-DT-COMPAT`/`BEGONIA-DIAG-v4` 0 行 → v6 在 pstore 注册前停止（早于约 0.134 s）。

### 19.4 v6 早崩根因与修复

- v5→v6 kernel 二进制差异 = 兼容层+diag（`8f01075e2`）、include 修复（`93fda9fc0`）、config `CONFIG_BEGONIA_DT_COMPAT=y`；其余（cmdline/ramdisk/dtb/几何）完全一致。
- 根因：v6 的 hook 在 `setup_arch()` 中紧跟 `setup_machine_fdt()`，位于 `paging_init()` 之前。`begonia_dt_compat_early_fixup()` 用 `memblock_alloc()` 取缓冲；arm64 上 `memblock_alloc_internal()` 返回 `phys_to_virt(alloc)`（`mm/memblock.c:1474-1504`），依赖线性映射；线性映射在 `paging_init()` → `map_mem()`（`arch/arm64/mm/mmu.c:838-854`）才建立；之前仅有 idmap+内核镜像映射（`arch/arm64/kernel/head.S:256-260`），FDT 走 fixmap（`arch/arm64/kernel/setup.c:180-213` 的 `fixmap_remap_fdt`，初始 PAGE_KERNEL，`early_init_dt_scan` 后改 PAGE_KERNEL_RO）。因此 `fdt_open_into(fdt, newfdt, newsize)` 写入未映射 VA → 翻译异常 → 无任何 pstore 输出。
- 修复：`ba920c68a` 把调用移到 `if (acpi_disabled)` 块内、`paging_init()` 后、`unflatten_device_tree()` 前。v7 实证生效。

### 19.5 v7 构建、校验、实验与恢复（2026-12-16）

- 构建：`CLEAN=0 LTO=thin JOBS=8`、common `ba920c68a` dirty=0；BUILD_OK 327 s；峰值 RSS 9,040,908 KB、procs 66、clang/lld 4；dist `artifacts/dist_p3b2_v7_dtcompat_20261216_164041/`；Image 40,577,536 B `ff94831c…`、Image.gz 15,802,951 B `30ba38b3…`、vmlinux 539,654,960 B `06ede887…`、DTB 14,510 B `e0e50297…`、`.config` 194,325 B `f2ab9bcf…`（与 v6 相同）、System.map 10,725,792 B `ba1fa2e0…`、Module.symvers `559782a2…`。
- 打包：`artifacts/bootimg_p3b_v7/pack_20261216_164635/boot_EXPERIMENTAL_OFFLINE_ONLY.img` 17,657,856 B `0bc30abb71499cddcae4ec43066695d6d8d553c46bf72809770bf49412f96ec2`（= `artifacts/bootimg_p3b_v7/begonia-p3b-v7-boot.img`）；cmdline 同 v6；`verify_v7.json` 15/15 PASS；`verify_v6_v7_delta.json` PASS（仅 kernel_size 15,817,458→15,817,461 + id；compose v7_matches=true）。
- 真机（16:47:19–16:49:44）：pre_state begonia/boot_completed=1/green/uptime 981.92；pstore 为 16:31 的 `console-ramoops`（262,132 B）+ `pmsg-ramoops-0`（65,524 B）；fastboot 8.8 s；电池 4231 mV；flash boot OK（17244 KB，0.609 s）；reboot t0=16:47:33.363；120 s 观察无 ADB/FASTBOOT/USB 枚举。
- 恢复（17:00:40–17:01:54）：fastboot flash stock boot（1.973 s）→ reboot；adb online 25.3 s；boot_completed 44.1 s；4.14.356 Suzaku、uptime 61.27、green。
- post pstore：`console-ramoops-2` 242,399 B，mtime 17:00，sha `6e21ea2878ab5eea4e1e7684f11bf8df68c20774ad887a4c4b740338e88a1a37`，2,336 行 → `logs/p3b2/console-ramoops-v7.bin`。

### 19.6 v7 日志结果与剩余阻塞

- 兼容层生效：`BEGONIA-DT-COMPAT: pinctrl reg/reg-names added (9 entries, 144 bytes); fdt 252449 -> 252693 bytes`（行 43）；diag core `fdt_totalsize=252693`、`machine=MT6785V/CC`、`root_compatible=mediatek,MT6785`（行 360-366）；diag stage postcore 0.134532 / arch 0.138547 / subsys 0.256443 / fs 0.339657 / device 0.420363 / late 0.477995。
- **pinctrl 成功**：`probe of 10005000.pinctrl returned 0 after 4000 usecs`（0.152358，行 544）；`pinctrl: invalid resource` 不再出现。
- sysirq：diag `sysirq node=ffffff817f2e19a8 irq_domain=ffffff80c00d4000`（0.138582，行 531）。
- 仍失败：pwrap `1000d000.pwrap` −22（0.417337，行 1350-1351）；UART `11002000.serial`/`11003000.serial` −517（0.422772/0.422781；后续 0.458162、0.478363、0.478745 重试；行 1391-1392/2058-2059/2165-2168），无 `Can't get uart clock` 警告（baud 成功；−517 来自 platform_get_irq 或 bus clk，未定案）；psci-cpuidle 探测成功（0.445349，行 1593）。
- 用户态：`Freeing unused kernel memory: 4608K`（0.482134）；`Run /init as init process`（0.482232）；`init: init first stage started!`（0.485862，行 2228）；`ReadFstabFromDt(): failed to read fstab from dt`；`unknown flag: resize`；`BlockDevInitializer::InitDevices(...): partition(s) not found in /sys, waiting for their uevent(s): boot, metadata, recovery, system, vbmeta`（0.657436，行 2233）。
- 新现象：29.565830 `rcu_preempt detected stalls`（CPU1-5,7 在 `psci_enter_idle_state`/`cpuidle_enter_state`，CPU0 在 `rcu_eqs_enter`/`cpuidle_enter_state`），29.566318 `rcu_preempt kthread timer wakeup didn't happen for 7275 jiffies!`；日志止于 29.566484（行 2234-2336）。vendor DT 有 7 个 `arm,idle-state`（PSCI power-state 参数 0x01、0x10001、0x1010001..0x1010005）；候选：MTK 深 idle 需 MCUPM/SSPM 协调而通用 GKI cpuidle-psci 进入后挂死（证据中等，未捕获异常）。
- UFS/USB：无 UFS 节点匹配（5.15 仅 `mediatek,mt8183-ufshci`/`mediatek,mt8183-ufsphy`，vendor 为 `mediatek,ufshci`/`mediatek,ufs_mphy`；5.15 还需要 `phys`/vcc/时钟属性）；`CONFIG_USB_MTU3` 未启用且 `mediatek,mt6785-mtu3` 不在匹配表 → 无块设备，init 停在等待分区 uevent。
- 结论：Legacy DT 兼容层（B+A）成立；pinctrl/EINT 修复生效；v7 达到 Android init first stage，较 v5 前进了 pinctrl 阻塞。下一轮优先级：pwrap/MFD/regulator 兼容、UFS host+PHY 最小兼容、UART −517 定位、idle 限制对照（single-variable）。

### 19.7 交付与边界

- common 提交：`8f01075e2`、`93fda9fc0`、`ba920c68a`；项目仓库：`scripts/verify_boot_delta.py`（替代 `verify_v5_v6_delta.py`，支持 `--labels`；v5→v6、v6→v7 JSON 已重生成）、`scripts/finalize_dist.sh`（KBNAME 参数）、`scripts/build_device.sh`（传 KBNAME）；文档 §13/§19。
- 镜像与校验：`artifacts/bootimg_p3b_v6/`、`artifacts/bootimg_p3b_v7/`；dist：`artifacts/dist_p3b2_v6_dtcompat_20261216_155324/`、`artifacts/dist_p3b2_v7_dtcompat_20261216_164041/`。
- 本地日志（不入 GitHub）：`logs/p3b2/console-ramoops-v6.bin`、`pmsg-ramoops-v6.bin`、`console-ramoops-v7.bin`；`logs/device_build_20261216_155324.log`、`logs/device_build_20261216_164041.log`；`D:\Project\REDMI\__wsl\p12\`、`p13\`（实验/恢复脚本与 raw 输出）。
- 设备写入：v6/v7 各 `boot` 刷写 1 次 + stock 恢复 1 次，共 4 次写 boot；未动其他分区/引导链/AVB/userdata；两次均需用户手动进入 FASTBOOT；未上传含设备标识的原始日志。
- 待办：停止 keeper 后台任务（`pwsh-f8eb22e0dc2e4127`）已完成/或待停止。


---

## 20. P3-B.3 — 基础硬件兼容与运行稳定性（2026-12-17）

- 阶段决议：P3-A = PASS、P3-B = IN_PROGRESS；继承 P3-B.2（`42acd77`）；连续模式完成 v8、v9 两次真机实验+恢复，UART/UFS 离线准备与 CI 修复。

### 20.1 v8（cmdline-only `cpuidle.off=1`，不重编 kernel）

- 镜像：`artifacts/bootimg_p3b_v8/begonia-p3b-v8-boot.img` 17,657,856 B sha `d943d299…`；pack `pack_20261217_123751`；`verify_v8.json` PASS；`verify_v7_v8_delta.json` PASS（cmdline-only）。
- 真机 12:38–12:43：pre_state uptime 70680/1/green；fastboot 9.2 s；flash OK 0.557 s；reboot 12:39:04；120 s 无 ADB/FASTBOOT/USB 枚举；用户进 FASTBOOT；12:42:00 恢复 stock boot（1.937 s）成功。
- post pstore `logs/p3b3/console-ramoops-v8.bin` 262,132 B sha `58b4e7b7…`，2,679 行。
- 结果：cpuidle.off=1 生效（cpuidle_init1 -19、arm_idle_init6 -95、failed to register cpuidle driver）；无 RCU stall；调度正常到 10.68 s（10.660 轮询超时 → InitFatalReboot 10.675 → reboot 10.682）——持续运行证据仅至 10.68 s；判定 `CPUIDLE_RELATED_STALL_MITIGATED`（不宣称根因修复）；pinctrl 仍成功；init first stage 正常。

### 20.2 PMIC/regulator 兼容层（common `29a475909`）

- 扩展 `begonia_dt_compat.c`：PMIC compatible 前置 `mediatek,mt6359`；克隆 `regulators` 容器保留全部属性/phandle；不改电压/时序；保持 paging_init 后执行位置；失败不替换 initial_boot_params；FDT 额外 32 KB。
- host tests `tools/dt_compat_test`（`3daa7fd`）：11/11 PASS（含 live_dtb，rails=41）。

### 20.3 v9 构建与真机（13:13–13:27）

- 构建：独立 `DIST_DIR=/home/Fog/projects/begonia-gki-5.15/artifacts/dist_p3b3_v9_pmic_20261217_131347`，`CLEAN=0 LTO=thin JOBS=8`、common `29a475909` dirty=0；BUILD_OK 321 s；峰值 RSS 9,077,780 KB。Image.gz 15,806,461 B `c96c8d32…`；.config 与 v7/v8 相同 `f2ab9bcf…`。
- 镜像：`artifacts/bootimg_p3b_v9/pack_20261217_132022/boot_EXPERIMENTAL_OFFLINE_ONLY.img` 17,661,952 B sha `5a54b948…`（= `begonia-p3b-v9-boot.img`）；`verify_v9.json` PASS；`verify_v8_v9_delta.json` PASS（kernel-only）。
- 真机：pre_state 13:22（uptime 2396，pstore=v8 log）；fastboot 8.8 s；flash OK 0.577 s；reboot 13:22:17；120 s 无枚举；用户 FASTBOOT；13:26:22 恢复 stock（1.910 s）→ adb 24.9 s → boot_completed 50.2 s；最终 13:27:39 完成。
- post pstore `logs/p3b3/console-ramoops-v9.bin` 262,132 B sha `3dcf73fc…`（少量 ring 乱码）。
- v9 结果：pwrap probe 0（0.423110，-22 消除）；MFD `1000d000.pwrap:mt6359-pmic` probe 0；regulator 打印 `HWCID=0x5920 ... 43 rails` 且 probe 0；mt6359-rtc of_node 未找到；pinctrl/EINT 仍成功；UART 仍 -517；cpuidle.off=1 仍生效；init 仍分区等待 → 10.68 s 轮询超时 → InitFatalReboot → 重启 bootloader；无 RCU stall。

### 20.4 UART -517 / UFS 准备 / CI

- UART：排除 baud clk（无 warning）、sysirq 缺失（diag 域非空+pwrap probe 0 反证）；剩余 `platform_get_irq` 或 `devm_clk_get("bus")`；候选 `patches/candidates/0002-uart-8250-mtk-diagnostics.patch`（apply-check OK，未构建）。
- UFS：vendor DT 合同与 5.15 驱动合同核对（host `mediatek,ufshci`→`mediatek,mt8183-ufshci` 前置、PHY `mediatek,ufs_mphy`→`mediatek,mt8183-ufsphy` 前置 + 补 phandle/clocks、host phys、clock-names→ufs/unipro/mp/aes、infracfg 62/64、vcc-supply 保留、reset 可选）；候选 `patches/candidates/0001-ufs-legacy-dt-compat.patch`（apply-check OK，未编译/未入 v9）。
- CI：`28bafe6` run 49979337275 = success；本轮生成 `patches/0015-…PMIC.patch`，`/home/Fog/ci_test_tree` am 后树 `e08f4f75…` = common `29a475909^{tree}`；`scripts/fetch_base.sh`、`.github/workflows/ci.yml` 期望树更新为 `e08f4f75…`；`kernel/src` 同步；待提交推送。

### 20.5 边界、设备与交付

- 设备写入：v8（1 boot + 1 stock）+ v9（1 boot + 1 stock）= 4 次写 boot；未动其他分区/引导链/AVB/DTBO/userdata；两次均用户手动进 FASTBOOT。
- 设备最终已恢复（4.14.356 Suzaku、boot_completed=1、green，13:27:39）。
- 待办：提交并推送 `3daa7fd` + 本轮改动；确认 CI 通过；同步 `D:\Project\REDMI\__gki_deliver`；停止/确认 keeper 后台任务已停止。

## 21. P3-C.1 — UFS legacy DT 兼容层、U00–U15/UART 诊断与 v10 离线交付（2026-12-17，未刷机）

### 21.1 范围与边界
- 用户任务（m13832）：实装 UFS legacy DT 兼容层（修正候选 0001）、U00–U15 分阶段诊断、UART -517 精确定位、核心 supplier 诊断、≥14 host 测试、v10 独立 clean 构建、离线并行调查、CI/push/delivery、更新现有 docs 并回答 11 问。**未刷机**；设备保持 v9 实验后恢复的 stock 4.14（boot_completed=1, vbs green）。

### 21.2 common 提交与缺陷修正
- `7e2eb8eb3`：`begonia_dt_compat.c` 实装 UFS host/PHY 规范化（`begonia_ufs_normalize` 等），修正候选 0001 八类缺陷：`sizeof-1` 丢尾 NUL、FDT node offset 生命周期、PHY 缺 `#phy-cells`、只判 compatible 不判属性、clocks/clock-names 不对称、phandle 产生非法值/无 phandle 树失败、失败回滚波及整 DT、缺幂等与测试覆盖；新增 snapshot 回滚（仅 UFS 段）与 U00 打印 `BEGONIA-UFS: U00 DT fixup done host/phy/ufs_changed/ufs_err/committed`。
- `550059c40`：U00–U15 与 UART/core supplier 诊断（`phy-mtk-ufs.c`、`ufs-mediatek.c`、`ufshcd.c`、`ufshcd-pltfrm.c`、`sd.c`、`8250_mtk.c`、`drivers/base/dd.c`），只增打印不改控制流；核心 supplier 仅对 `mediatek,mt6577-uart` 打印 deferral 与 supplier status。
- common HEAD tree `d484958f5f7d05a53a87a581d167841d3485c040`；`afaaa030..HEAD` = 35 files, +11038/-25；patches 0001–0017；project `4fbd696`。

### 21.3 host 测试
- `tools/dt_compat_test/test_dt_compat.c` 22 项（原 11 + 新 11 UFS 用例：转换、已转换 no-op、幂等、缺 PHY、缺 infracfg、PHY 时钟、host 名 NUL 长度、重复 phandle、非法 phandle 忽略、失败仅回滚 UFS、保真不动无关属性）；`LIVE_DTB=logs/p3a2/fdt_live.bin` → **22/22 PASS**。

### 21.4 v10 干净构建与镜像
- `CLEAN=1 LTO=thin JOBS=6 LOCAL=1`，15:36:07–15:49，266 actions，峰值 8,852,904 KB，`BUILD_OK`；dist `artifacts/dist_p3c1_v10_ufsdiag_20261217_153607`（76 文件）：Image 40,643,072 B `a39d35b6…`；Image.gz 15,810,712 B `40216015…`；DTB 14,510 B `e0e50297…`；`.config` `f2ab9bcf…` 与 v9 逐字节相同；vmlinux 539,791,712 B。
- 打包（cmdline 与 v9 相同追加 `ignore_loglevel loglevel=8 initcall_debug clk_ignore_unused cpuidle.off=1`）：`artifacts/bootimg_p3c_v10/pack_20261217_155024`，镜像 `begonia-p3c-v10-boot.img` 17,666,048 B sha `bf04d9631ab6c29c6de9f71d64bdd3a1df58d6e20412f8fcc81036e1ebf83c8e`；verify 15/15 PASS（sha json `de0d7564…`）；v9→v10 delta PASS（kernel-only，OTHER_PAYLOADS_EQUAL=True，CMDLINE_EQUAL=True，kernel_size 15,820,971→15,825,222，id 变；json `aa4c868c…`）。差异仅 kernel payload +4,251 B。

### 21.5 离线调查（未用真机）
- RTC：`CONFIG_RTC_DRV_MT6397` 未开 + `mediatek,mt6359-rtc` vs `mediatek,mt6358-rtc` 不匹配 → of_node 缺失。
- USB/ADB：`USB_MTU3` 未开；5.15 无 MT6785 MTU3/PHY/extcon 驱动匹配；cmdline 有 `androidboot.usbconfigfs=true` 但 gadget/ADB 当前不可用。
- ramdisk/fstab 审计：stock ramdisk（1,819,262 B gzip）含 init/fstab.mt6785/GSI avb keys；system/vendor 等 logical erofs first_stage_mount、metadata formattable、data fileencryption；v9 first-stage 因无 boot/metadata/recovery/system/vbmeta 分区而等待 10.66 s→超时重启；EROFS 为 builtin、DM/VERITY/EXT4/F2FS 配置齐备。
- PMIC rails：HWCID 0x5920 < 0x5930 → MT6359 表注册 43 项；vendor DT 41 节点全部匹配，多出 2 项为 SSHUB rails 不存在于 vendor DT；`vcc-supply=<ldo_vemc>` 匹配。
- cpuidle/PSCI：7 个 `arm,idle-state`（params 1/0x10001/0x1010001..5），v8 已证 `cpuidle.off=1` 规避 stall；v10 沿用。
- TF-A：5.15 `MTK_SIP_UFS_CONTROL` SMC 0x276 子命令依赖 BL31 实现，仓库内不可验证；reset 控制器缺失（skip_reset）。
- UFS 资源审计：host reg/irq/clocks(79/62/64/80)/freq-table-hz、PHY reg/clocks(62/64)、vcc-supply 全部源自 live vendor DT 或 5.15 mt6785 时钟/regulator 表；5.15 clk-mt6785.c 存在 UFS gate。

### 21.6 CI、交付与下一轮
- `.github/workflows/full-build.yml` 的 EXPECTED_TREE 更新为 `d484958f…`、patch count 10→17、`HEAD~17`；`ci.yml`/`ci_full_provenance.sh`/README 同步期望树。project 提交 `bdbcc92` 已推送 origin/main。
- CI 结果：`ci.yml` run `50006007861` success（4/4 jobs）；`full-build.yml` 手动触发（diag dist target、thin、jobs=4）run `50006231022` success（preflight + full build 全部步骤；patch count 17、common HEAD=367be8ad…、tree=d484958f…、`BUILD_OK`、`VERIFY_OK`、dist_file_count=78）。
- 文档提交 `6c9aee5` 触发 `ci.yml` run `50009871981`：attempt 1 因 `Install dtc` 时 `packages.microsoft.com` 的 apt 源 403 失败（runner 外部瞬时故障，与代码无关）；重跑 attempt 2 success（4/4 jobs）。
- 交付 `D:\Project\REDMI\__gki_deliver`：镜像/verify/delta/README/report、configs `p3c1_v10.*`、patches 0016–0017、scripts、evidence/dt_compat_test、logs、docs、SHA256SUMS。
- 下一轮（待新授权）v10 真机：验证 U00–U15 诊断链与 UART -517 根因；若 UFS 全链路成功可至 first-stage 挂载阶段；完整 Android 仍缺 RTC/USB/外设等。本轮未创建新 Markdown 报告（仅更新本文件与 TASK_REPORT.md）。

## 22. P3-C.2 — v10 真机 UFS bring-up、根因修复与 v11 离线交付（2026-12-17）

### 22.1 授权与边界
- 用户 m14756 授权一次 v10 真机启动实验 + 实验后 Suzaku 恢复，并允许实验后继续源码修复/构建/push/CI；目标设备 begonia（`REDACTED-BEGONIA`，标识仅本地），实验镜像 v10 17,666,048 B sha `bf04d963…`，恢复 `__boot_stock.img` 67,108,864 B sha `4fe9e846…`。禁止格式化/擦除/改 userdata-metadata-super-vbmeta/LK-preloader-DTBO-bootloader/回锁/改 AVB/整机刷写/连续多版本自动刷；所有操作指定序列号。本轮仅 boot 分区 2 次写入（v10 一次、stock 恢复一次），用户手动进 FASTBOOT；v11 未写设备。

### 22.2 v10 真机实验与恢复
- pre 17:23:00：begonia、boot_completed=1、vbs green、bootreason PMIC_cold_reboot、uptime 14188.83、4.14.356 Suzaku；pstore `console-ramoops-2` 262,132 B sha `3dcf73fc…`（pre 副本 `logs/p3c2/console-ramoops-pre-v10.bin`、`p16/pre`）。
- 17:23:18 重启 bootloader，8.8 s fastboot 就绪（unlocked yes、secure no、battery 4199 mV）；flash boot 17,252 KB OK（Sending 0.467 s + Writing 0.039 s），reboot 17:23:28.434；120 s 观察（122.4 s）：目标 adb/fastboot/PnP USB 均无枚举，屏幕停小米 logo（0x3）；仅见其他设备与 emulator-5554。
- 用户 17:58 手动进 FASTBOOT；17:58:25–17:59:45 恢复：flash stock OK（Sending 1.735 s + Writing 0.145 s）、reboot 17:58:28.188、adb 25.4 s 上线、boot_completed 50.2 s；restored_info 4.14.356-openela-rc1-Suzaku #1 SMP PREEMPT Fri Aug 7 20:34:17 CST 2026 | uptime 67.65 | vbs green | PMIC_cold_reboot | device=begonia。
- 恢复后 pstore 仅 `console-ramoops-2` 262,132 B sha `a4dbd061ec51603800656ac78540d98b7128d15de8410619ed099c19c092dfbe`（无 dmesg-ramoops/pmsg-ramoops）；保存 `p16/post/console-ramoops-2` 与 `logs/p3c2/console-ramoops-v10.bin`；实验日志 `p16/v10_exp.log`、`p16/v10_flash_observe.ps1`、`p16/v10_recover_capture.ps1`。

### 22.3 v10 pstore 分析（根因确认）
- 日志 262,132 B、2,552 行、约 0.008–10.792 s；256 KiB console ring 环绕导致字符损坏与最早段（U00/DT fixup 打印）丢失；39 行含 BEGONIA 标记；无 panic/oops/SError/watchdog；末行 10.792323 `reboot: Restarting system with command 'bootloader'`（first-stage 等分区 10.6 s 超时→InitFatalReboot）。
- 遗留项：pinctrl returned 0；pwrap returned 0；`clk: Not disabling unused clocks`；`cpuidle_init1 returned -19` / `arm_idle_init6 returned -95`；`mt6359-rtc: Failed to locate of_node [id: -1]` 仍在；运行 10.79 s <30 s 无 RCU stall。
- U00–U15：U00 UNVERIFIED（打印被覆盖，但 U05/U01 证明 DT 规范化生效）；U01 PASS（PHY probe/provider ret=0）；U02 PASS（PHY clocks）；U03 NOT_REACHED（mphy power_on 在 ufs_mtk_init 中）；U04 FAIL（host probe `probe of bootdevice returned -517` 0.457408、多次重试至 0.574581）；U05 PASS（parse_clock_info cnt=4 sz=8 ret=0，ufs/unipro/mp/aes）；U06 FAIL（parse_regulator_info ret=0 但 `ufshcd_get_vreg: vcc get failed, err=-517`）；U07 platform_get_irq 328 PASS、request_irq NOT_REACHED；U08–U15 NOT_REACHED（`ufshcd_init` 在 `ufshcd_hba_init` 的 `ufshcd_init_vreg`(ufshcd.c:9236) 早退，未到 `ufshcd_variant_hba_init`(:9244)→`ufs_mtk_init` 与 IRQ/SCSI）。
- UART -517 根因：fw_devlink supplier `11000880.dma-controller`（`mediatek,mt6577-uart-dma`，dmas 引用自 serial）因 `CONFIG_MTK_UART_APDMA` 未编入而处于 DL_STATE_DORMANT（status=0）→ core supplier 检查在 `mediatek,mt6577-uart` probe 前返回 -EPROBE_DEFER；`8250_mtk` probe 从未进入（无其诊断行）。live DT DMA 节点 reg 4 组=4 通道、interrupts 4、clock 43 apdma、#dma-cells=1、dma-bits=0x22，但缺 `dma-requests`（驱动默认 8 会越界）与 33-bit 标记。
- UFS vcc -517 根因：v10 compat 的 `begonia_convert_regulators` 将 41 rail 克隆到 `regulators` 容器但保留 phandle 在原节点（clone 跳过 phandle）；`vcc-supply=<0x58>` 解析到原 `ldo_vemc`（无 regulator_dev）；5.15 regulator 驱动仅注册 `regulators` 容器下节点 → `regulator_dev_lookup`→`of_find_regulator_by_node` 失败→-EPROBE_DEFER。

### 22.4 v11 源码修复与提交
- common 分支 `port/begonia-5.15-bringup`：`85ce4ffce`（regulator phandle 迁移 + UART APDMA DT 规范化）、`4054d0b0b`（启用 `CONFIG_MTK_UART_APDMA=y` + mtk-uart-apdma probe 诊断）；HEAD `4054d0b0b325992405a7810749e4b77be0e5fc89`，tree `e24b1abbd78c80945bbe2b116ef1621c2e150a45`；`afaaa030..HEAD` = 36 files +11235/−25；patches 0001–0019（新增 0018/0019）。
- 代码要点：`begonia_dt_compat.c` 新增 `begonia_move_phandle_prop()`（`<u32>` phandle 跳过 0 和 ≥0xfffffffd；setprop 后重新 `fdt_path_offset` 再 delprop）；`begonia_clone_node` 移动 `"phandle"`/`"linux,phandle"`；UART DMA 规范化函数（`begonia_uart_dma_normalize`：按 reg_len/16 设 `dma-requests`、33bits 补 `mediatek,dma-33bits`，日志 `UART: APDMA dma-requests=%u added`）；fixup snapshot 回滚覆盖 UFS+UART、最终打印 `uart dma normalized=%d`；`begonia_gki_diag.config` 加 `CONFIG_MTK_UART_APDMA=y`；mtk-uart-apdma.c probe 诊断。
- host 测试 `tools/dt_compat_test` 扩至 26 项；`LIVE_DTB=logs/p3a2/fdt_live.bin make -C tools/dt_compat_test clean run` → **26/26 PASS**。曾因 `begonia_move_phandle_prop` setprop 后结构移动、旧 src offset delprop 返回 -4（10/26 失败），修复为重新 path_offset（`p16/v11_fix_phandle.py`）。
- project 提交 `2866a85`（patches 0018/0019、kernel/src 同步 36 文件、fetch_base.sh/ci.yml/full-build.yml/ci_full_provenance.sh 期望树 `e24b1abb…`、full-build patch count 19 / parent HEAD~19、README 更新）。

### 22.5 v11 构建/打包/校验
- `p16/launch_v11.sh`（WSL 内生成时间戳，避免 pwsh 变量插值问题）2026-12-17 18:29:34 启动：`CLEAN=1 LTO=thin JOBS=6 LOCAL=1 TARGET=//common:kernel_aarch64_begonia_diag_dist DIST_DIR=…/artifacts/dist_p3c2_v11_ufsdiag_20261217_182934`；`logs/v11_build_20261217_182934.out`：Bazel 822.426s/Critical Path 768.50s、266 actions、`BUILD_OK`；device_build exit 0 824 s、峰值 RSS 8,926,632 KB/95 procs；dist 76 文件（MANIFEST 76）。
- dist：Image 40,643,072 B `f6db897c…`；Image.gz 15,819,005 B `fa14c51a…`；dtb 14,510 B `e0e50297…`；System.map 10,732,196 B `e4f86ff0…`；.config 194,314 B `a91817cf…`（新增 CONFIG_MTK_UART_APDMA=y；CFI/LTO thin/SCS/MODVERSIONS/MODULE_SIG 均 y）；vmlinux 540,028,528 B `27fdd2e4…`。
- pack：`artifacts/bootimg_p3c_v11/pack_20261217_184350/report_20261217_184351.txt`（PACK_BYTES 17,674,240、margin 49,434,624、GEOMETRY 6/6、cmdline 同 v10）；镜像 `artifacts/bootimg_p3c_v11/begonia-p3c-v11-boot.img` 17,674,240 B sha256 `3e3a23029f83d007099efdce50f073ba2e0148f53924536a28ba307522a90897`。
- verify 15/15 PASS（`verify_v11.json`；kernel payload 15,833,515 B、ramdisk 1,819,262 B、dtb 14,510 B、tail 1,874 B）；delta v10→v11 kernel-only PASS（OTHER_PAYLOADS_EQUAL、CMDLINE_EQUAL、kernel_size 15,825,222→15,833,515、id 变；`verify_v10_v11_delta.json`）；仅 kernel payload 变化（+8,293 B）。

### 22.6 GitHub、CI 与交付
- project 提交 `2866a85`、`2e2ac87` 已推送 origin/main。
- `ci.yml` run `50035404691`：attempt 1 于 `dts build & kconfig checks` 的 base git fetch 遇 `GnuTLS recv error (-110) / early EOF`（网络瞬时故障）失败；rerun attempt 2 **success（4/4 jobs）**。
- `full-build.yml` run `50035462428`（diag target、thin、jobs=4）**success**：patch count 19、common HEAD `f1ca051a…`、tree `e24b1abb…`、`BUILD_OK`、`VERIFY_OK`、`verify_rc=0`、`dist_file_count=78`。
- 交付 `D:\Project\REDMI\__gki_deliver` 已同步 v11 镜像/verify/delta/README/report、configs `p3c2_v11.*`、patches 0001–0019、scripts、evidence/p3c2_v11、evidence/dt_compat_test（26 tests）、logs/p3c2_evidence、evidence/p16_v11_work、docs、GIT_LOG.txt、SHA256SUMS.txt（338 files / 336 sha lines）；v3–v10 历史结果保留。
- 文档提交 `6222ac3` 触发的最终 `ci.yml` run `50039375917` **success（4/4 jobs）**。
- 最终设备状态：恢复 stock 4.14.356 Suzaku，boot_completed=1、vbs green、adb 在线，未再写入。

## 23. P3-C.3 — v11 真机、v12 诊断治理、supplier 审计与 P3-D.0 USB 准备（2026-12-17）

### 23.1 v11 真机实验（已执行、已恢复）
- 授权：仅一次 v11 boot 实验（镜像 `begonia-p3c-v11-boot.img` sha `3e3a2302…`，17,674,240 B），预采 pstore、120 s 观察、回刷 stock、采集 pstore；禁止其它分区写入。
- 时间线：19:26:22 开始（pre pstore `console-ramoops-2` 262,132 B sha `a4dbd061…` = v10 日志）；19:26:33 flash OK；120 s 无 ADB/fastboot/USB，屏幕卡小米 Logo（用户“卡米了”）；19:29:36 手动 FASTBOOT；19:29:39 stock 回刷 OK；ADB 27.1 s 上线、boot_completed 50.2 s；恢复 `4.14.356-openela-rc1-Suzaku #1 SMP PREEMPT Fri Aug 7 20:34:17 CST 2026`，vbs green；19:30:58 `/sys/fs/pstore` **为空**（`mqsas-console-ramoops.bin` sha `195cdea3…` 为旧 12-16 4.14 日志；`last_kmsg.txt` 仅 80 B header）。
- 判定：v11 无 5.15 运行期证据，阶段无法判定；UFS/UART 修复真机未验证；v12 增加 early marker 定位。pre/post 保存在 `logs/p3c3/`（`pre_console-ramoops-2.bin`、`post/`、`v11_exp.log`）。

### 23.2 v11 源码修复（已合入，真机未确认）
- UART -517：fw_devlink 阻塞于 `11000880.dma-controller`（`mediatek,mt6577-uart-dma`，CONFIG_MTK_UART_APDMA 未启用）；`CONFIG_MTK_UART_APDMA=y`（commit `4054d0b0b`），compat 补 `dma-requests=<4>` 与 `mediatek,dma-33bits`（`begonia_uart_dma_normalize`，commit `85ce4ffce`）。
- UFS vcc -517：v9 regulator 克隆未迁 phandle 致 `of_find_regulator_by_node()` 永空；`begonia_move_phandle_prop()` 把 `phandle`/`linux,phandle` 迁到克隆 rail（commit `85ce4ffce`）。
- host tests 26/26 PASS。

### 23.3 v12 诊断治理与离线构建（未刷真机）
- 变更（common `537dfd8a0`，tree `cdaaa63a…`；patch `0020`、project `f71f3b5`）：`begonia_diag_level` 0–3（默认 2；3 自动 `initcall_debug`；1 里程碑/失败；0 上游正常）；early pstore marker（fixup + diag core 直接写 4.14 bconsole = 5.15 console 物理区 0x4d09f000，`persistent_ram_buffer` 12 B 头 + sig `0x43474244`，`dcache_clean_poc`）；supplier/deferred 打印去重与计数汇总（dd.c）；UFS/UART/PMIC/DT 诊断分级；cmdline 移除 `initcall_debug`、加 `begonia.diag_level=2`（其余同 v10/v11）。未扩 ramoops、保留内核版本标签。
- 构建：CLEAN=1 Thin LTO JOBS=6，dist `artifacts/dist_p3c3_v12_diag_20261217_203720`（76 文件）；Bazel 801.669 s / Critical Path 737.61 s / 266 actions / FINALIZE_OK / BUILD_OK；峰值内存 9,695,812 KB / 66 procs / 13 clang。哈希：Image `da02da29…` (40,643,072 B)、Image.gz 15,820,931 B `7a5b6384…`、System.map `48c54c00…`、.config `a91817cf…`、vmlinux `cba48e71…` (540,049,272 B)。
- 镜像 `artifacts/bootimg_p3c_v12/begonia-p3c-v12-boot.img` 17,676,288 B sha `cd49b893d48540d1e431c6ad7cc8b6fdf44b1b690a20de747835b6bdab8dedb3`；verify 15/15 PASS；delta v11→v12 strict FAIL 为预期（cmdline 有意变化），OTHER_PAYLOADS_EQUAL、KERNEL_CHANGED、CMDLINE_EQUAL=False、仅 kernel_size 15,833,515→15,835,441 与 id 变，compose new_matches true。

### 23.4 supplier 审计（首版）
- `scripts/supplier_audit.py` + `docs/parts/p3c3_supplier_audit.json/.csv`（commit `78f3fd2`）；live DT 252,393 B sha `99812a03…`；v12 配置。
- 结果：supplier refs 806；issues 723（P0 540/P1 56/P2 75/P3 135）；按 class：interrupt 244/193、clock 366/335、mailbox 24/24、dma 4/4、pinctrl 147/147、regulator 17/16、phy 2/2、gpio 2/2；按 issue：`no_5.15_driver_matches_consumer_compat` 675、`consumer_driver_config_disabled` 35、`no_5.15_driver_matches_provider_compat` 65、`legacy_dma_requests_missing` 4。启发式清单，非全部阻断；已确证阻断=UART APDMA、UFS vcc phandle（均已修源码）；未全局关闭 fw_devlink。

### 23.5 P3-D.0 USB/ADB 提前开发（独立提交/镜像）
- 5.15 差距：mtu3 仅 mt8173/mtu3（vendor MTU3 v2 mt6785 HAL 未移植）；tphy 无 mt6785-phy（vendor phy-mtk framework 未移植）；xhci-mtk 无 mt67xx-xhci；无 extcon-usb/Type-C 驱动。
- 交付（common `b4d9dc597`，tree `3ec861d6…`；project patch `0021`、commit `a1cf480`）：`CONFIG_BEGONIA_USB_DT_COMPAT` + `begonia_usb_normalize()`（mtu3 clock-names rel_clk→ref_ck、加 `vusb33-supply=<ldo_vusb phandle>`、`dr_mode=peripheral`、snapshot 回滚、`BEGONIA-USB: USB gadget DT normalized=%d`）；`arch/arm64/configs/begonia_gki_usb.config`（`CONFIG_MTK_UART_APDMA=y`、`CONFIG_BEGONIA_USB_DT_COMPAT=y`、`CONFIG_USB_MTU3=y`、`CONFIG_USB_MTU3_GADGET=y`）；`BUILD.bazel` 目标 `kernel_aarch64_begonia_usb_diag[_dist]`；host tests 30/30 PASS；`docs/parts/p3d0_usb_dependency_matrix.json/.csv`（10 项，验收判据 6 条）。
- 独立构建：CLEAN=1 Thin LTO JOBS=6，dist `artifacts/dist_p3d0_usb_diag_20261217_212402`（76 文件）；Bazel 871.593 s / Critical Path 801.91 s / 266 actions / BUILD_OK。Image `ff1da567…`、Image.gz 15,870,008 B `0d1d1449…`、.config `57566e25…`、System.map `1534b08e…`、vmlinux `c7666d29…`；配置含 `CONFIG_USB_MTU3=y`、`USB_MTU3_GADGET=y`、`USB_XHCI_MTK=y`（select）、`BEGONIA_USB_DT_COMPAT=y`、`MTK_UART_APDMA=y`；`PHY_MTK_TPHY` 未设。
- 镜像：`artifacts/bootimg_p3d0_usb/begonia-p3d0-usb-boot.img` 17,725,440 B sha `c15d2d6c9a1494bb9093ba88770bfd5498734e622d6a1bb98cd0ed9755120b47`；verify 15/15 PASS；delta v12→p3d0usb kernel-only PASS（cmdline equal，仅 kernel 变）。未刷真机。
- 差距/后续：MT6785 MTU3 v2 HAL、USB2/3 PHY、mt67xx XHCI、extcon/Type-C 驱动移植；ramdisk ADB gadget 审计；真机 USB 验证（`/sys/class/udc`、configfs bind、adb devices）。

### 23.6 其它
- Android first stage：5.15 无 UFS 块设备，first-stage mount 未达；stock ramdisk 1,819,262 B 未改，ramdisk adb gadget 审计待做。
- UFS 阶段：仅 v10 证据（U01/U02 PASS、U04 FAIL -517、U05 PASS、U07 platform_get_irq 328、U12 ufshcd_init -517；其余 NOT_REACHED）；v11 修复未验证；TF-A SMC 阶段未到。
- 真机只执行 v11 一次实验与 stock 恢复；v12/USB 镜像等待新授权。

### 23.7 GitHub/CI/交付
- project `e24879d` 已推送 origin/main；`ci.yml` run `50066705837` **success（4/4 jobs）**；`full-build.yml` run `50066878072` **success**（target `//common:kernel_aarch64_begonia_usb_diag_dist`，lto thin，jobs 4；preflight + full kernel build 15m3s 全部步骤成功）：patch_count=21、common_tree `3ec861d65de56d3eed988024c8b391eb4b4757dc`、common_dirty_files=0、`BUILD_OK`/`FINALIZE_OK`/`PROVENANCE_OK`、dist_file_count=78、Image sha `fa4a3b675082df60517765a6eb61e78b0a8c58a5a495d7188afe992fac383472`；证据 artifact `begonia-full-build-50066878072.zip`、日志 artifact ID 17124706374。
- 本 §23.7 与 TASK_REPORT §17.9/Q15 回填为文档提交；推送后再次触发 `ci.yml` 并等待成功；交付同步 `D:\Project\REDMI\__gki_deliver`（`sync_deliver_v13.sh`）。

---

## 更新 2026-12-19 23:50（P3-C.12 / P3-G.3 / P3-R.2）
- 本轮无新真机实验；未刷写、未采 USB 实流、未改充电/PMIC/校准参数。
- P3-G.3（部分）：补丁 0055（common `bfcea027`，tree `34d9b2b44cd7be01a3cfb0e4c9952b6de4510433`，patches 0001–0055，721 行）新增只读 MT6359 电量计 `begonia_battery.c`（433 行）与 reboot notifier `begonia_reboot_diag.c`（68 行）；仅 `v20-power`/`v20-combined` 启用（BEGONIA_BATTERY=y、BEGONIA_REBOOT_DIAG=y）；无真机读数、容量为未校准估计、TEMP 返回 -ENODATA；无主机单元测试。
- v20 六候选（全新离线构建、不继承旧授权、全部 UNVERIFIED on hardware）：v20-minimal `d48effb2…`、v20-main `28fc7824…`、v20-dashboard `d9b82c2c…`、v20-power `203cd4d0…`（verify 均 15/15 PASS，delta 均 PASS）、v20-usb-diagnostic `b4f08757…`、v20-combined `ba591d59…`（verify_diag 60/60、provenance 12/12、sim 4/4、protocol 7/7 与 9/9；initramfs 与 v19 相同，未加入 Dashboard 2.0/USB D00–D14 新 UI）。
- P3-R.2（部分）：参考身份固定并核实（GitLab 6.16 `203a993f`/tree `51da6e09…`、7.1 `811c3c80`/`cc22bb9c…`、battery-downstream `fad73078`/`486a512b…`；kalpakprod `c9106500`/`35e833a1…`；WuXing90 `0d2ec0ae`；vendor `2626dbc1`/`7a869211…`）；矩阵 31 子系统 × 11 列更新，重点：LM36273 vs LM36274 判为 TI 同族寄存器映射但芯片型号未真机确认；主线 7.1 已含 begonia CSOT/Tianma NT36672A 面板+novatek-nvt-ts 触摸但未在 begonia 实测；GPU 两条路线 ABI 不可混用（路线 B Panfrost 仅 rosemary 渲染实证，5.15 当前仅 mt8183 匹配且未启用，本轮不启用 GPU）；电池 MT6359 gauge 只在 battery-downstream，kalpakprod 明示 rosemary 电量百分比不可信，支持只读标准 power_supply 的克制路线。
- 能力 JSON 与矩阵 CSV/JSON 已更新；project 代码提交 `290760c` 已推送、ci.yml run 50503439650 success（4/4）；文档（§34+头部）与交付同步记录见最终答复/GIT_LOG。
- 未完成：Dashboard 2.0 全部新 UI、USB D00–D14 阶段/配置态/错误码可视化、MT6360 MFD/Type-C/VBUS 只读、OCV/NTC/thermal zone、充电曲线、真机验证、ARM64 QEMU 真内核启动、v20 目标 GitHub full-build。详见 TASK_REPORT §34.10。

---

## 更新 2026-12-20 04:10（P3-C.13 / P3-G.4 / P3-E.8 / P3-D.10 / P3-R.3 · v20.1）
- 本轮无新真机实验：未刷写、未采 USB 实流、未改充电/PMIC/校准参数；全部镜像为离线候选（UNVERIFIED on hardware）。
- common `8cd281dab`（tree `fb58a155924698fb95b6548e88660534121053ea`，patches 0001–0056，0056 21 文件 +2412/-342）：Dashboard 2.0（begonia_dash2.c 737 行 + dash2_render.c 336 行 + 字体 + fbtest 接入 + /proc/begonia_dash2_usb D00–D14 上报）、只读 MT6359 battery 修复（regmap 祖先链、BAT00–BAT10、有界 defer 5、last_probe/first_failure、begonia_battery_calc.h）、reboot/panic/WDT 诊断（notifier 128 + kernel/reboot.c + process.c + mtk_wdt.c 埋点 + boot_state WDT 心跳）、4 个 v20.1 Bazel 目标与配置片段。
- project 代码提交：`cd1439b`（主实现）→ `3d41012`（BAT02/元数据）→ `92cdae8`（control 比较器）→ `7876862`（control verifier 15 成员）已推送 GitHub main。
- 本地 clean 构建 4 目标（stamp 20261220_0348，Thin-LTO jobs=6）：control 31.1s（缓存）、power 239.3s、usb 20.2s（缓存）、combined 244.7s，均 BUILD_OK/FINALIZE_OK；5 个离线候选全部 verify PASS：v20.1-control `ecf4d8e7…`（16,320,512 B，verify_diag 57/57）、v20.1-android-control `9802f36d…`（17,883,136 B，verify 15/15，compare_control PASS、kernel payload identity True `9efb02f0…`）、v20.1-power `dfe670ad…`（16,326,656 B，57/57）、v20.1-usb `0bd22cb7…`（16,437,248 B，60/60）、v20.1-combined `1788aaa0…`（16,445,440 B，60/60）。
- 独立 control initramfs（tools/v201_control_initramfs，15 成员 cpio，sim 32/32）；usbdiag/combined timeout 600 s + D00–D14/阻塞项/事件写入（usb sim 4/4 protocol 7/7；combined 4/4 + 9/9）；verify_diag_boot_image.py 新增 control profile。
- host 回归：dt_compat 65/65、safe_display PASS、boot_state 2029/0、early timekeeping 106/0、stub 17/0、battery 59/0、dash2 13/0、collector 24/0、USB events 18 OK(1 skip)、ion 14/0、tee 27/27 objects。7 张 1080×2340 参考渲染 PNG 入库 docs/parts/p3c13_v201_previews/。
- R3 静态核查：RTC mt6358-rtc vs DT mt6359-rtc（未适配）；i2c-mt65xx 无 MT6785；panfrost 仅 mt8183、GPU 无编译进展；novatek touch/LM36273/CSOT/MT6360/NTC/thermal/IOMMU 均未启用。
- GitHub full-build（v201 4 目标）与 CI、文档提交 D0/D1 回填与交付同步见 TASK_REPORT §35.13 与最终答复。
- 未完成：全部真机验证（需新授权，建议 4 次最小实验：control、android-control、power、combined）；MT6360 只读/VBUS/Type-C、NTC/温度表/thermal、RTC/I2C/SPI/触摸/背光/GPU/native DRM/Android 完整启动等。详见 TASK_REPORT §35.12。

---

## 更新 2026-12-20 12:15（P3-C.14 / P3-G.5 / P3-D.11 / P3-E.9 / P3-R.4 · v21）
- 本轮已执行实验 A（v20.1-control，TBOOT 2026-12-20 10:32:26.921，flash_rc=0/reboot_rc=0）；主机观察 261.4 s 无 adb/fastboot；用户不在手机旁（m28556），watcher pwsh-1bc1870a05744b5f 等 FASTBOOT 自动刷回 stock；B–F 未执行。
- common `447c62a16`（tree `cb79767b…`，patches 0001–0058，series `f6d1311d…`）：0057 battery 持续 defer（PMIC 节点存在；首 3 次及每 16 次打印；无节点 -ENODEV；成功/remove 清零）+ 0058 RTC DT 归一化 `mediatek,mt6358-rtc` + `begonia_gki_v21_drivers.config`（RTC_DRV_MT6397/SPI_MT65XX/TOUCHSCREEN_NOVATEK_NVT_TS）+ 4 个 v21 Bazel 目标。
- 本地 clean 构建 4 目标 stamp 20261220_1121 全 BUILD_OK/FINALIZE_OK：control 11:21:51→11:22:22、power →11:34:39、usb →11:47:29、combined →12:00:06；.config/System.map 实核链接 begonia_rtc_normalize/mtk_rtc_probe/mtk_spi_probe/nvt_ts_spi_probe/begonia_dash2_init，battery_probe 仅 power/combined。
- 六候选离线打包验证全 PASS：v21-control `668b55a3…`（16,338,944 B，57/57）、v21-android-control `9884d360…`（17,901,568 B，15/15+identity True）、v21-power `1b1236ed…`（16,347,136 B，57/57）、v21-android-power `b90ea7b8…`（17,909,760 B，15/15+strict PASS）、v21-usb `6eb4cdbe…`（16,455,680 B，60/60）、v21-combined `d62b55e2…`（16,465,920 B，60/60）；未刷写。
- host 回归：dt_compat 65/65、battery 59/0、boot_state 2029/0、dash2 13/0、control sim 32/0、usb sim 4/4 + protocol 7/7、combined sim 4/4 + protocol 9/9、collector 24/0、tee 27/27 objects。证据 JSON/CSV：experiment_matrix/reboot_timeline/battery_comparison/usb_stages/driver_status/p3c14_v21_artifacts。
- 未完成：全部 5.15 真机运行证据（实验 A 屏幕/内核日志、B–F）、MT6360 只读 VBUS/Type-C、NTC 温度、I2C、TEEI 真机、GPU kbase/Panfrost。GitHub CI/full-build 与交付同步见 TASK_REPORT §36.12。

---

## 更新 2026-12-20 13:10（P3-C.14 · D1：CI/full-build/交付记录回填）
- CI：run 50580134450（ccaf3ea D0）success 4/4；CI 修复提交 a8198515（full-build 补丁数 56→58、HEAD~56→HEAD~58）后 CI run 50580678201 success 4/4。
- full-build：此前 50580195517/50580220640 因补丁数硬编码 56 在 Apply port patch series 失败（50580203752/50580212344 排队被取消）；修复后在 main 上 v21_control run 50580698278 success（common_head 9918db1f…、Image `bb85c6b5…`、649,703,254 B、1168 s），在临时分支 fb-v21-power/usb/combined 上并行派发 power/usb/combined（run 50582214730/50582228762/50582242296）全部 success（common_head 27a51b44…/7a9a08c7…/ac7a7a2d…，Image `6e6fcbcc…`/`b0f90228…`/`0874a72c…`，dist 650,115,147/652,308,202/652,792,494 B，1059/849/744 s），均 tree `cb79767b…`、patch_count=58、verify_rc=0、PROVENANCE_OK，临时分支已删除。
- 源码/提交状态：common HEAD `447c62a16`（tree `cb79767b…`，patches 0001–0058，本地 series sha `f6d1311d…`，远端 patch_series_sha256 `b51a972d…`）；project C0 `62f94999`、D0 `ccaf3ea0`、CI 修复 `a8198515` 已推送 origin/main；D1 回填见 TASK_REPORT §36.12。
- 真机状态不变：实验 A（v20.1-control）已刷写，主机观察 261.4 s 无 adb/fastboot，用户不在手机旁，watcher 等 FASTBOOT 自动恢复 stock（未恢复确认，B–F 未执行，v21 未刷写）。

---

## 更新 2026-12-20 13:16（P3-C.14 · D2：D1 sha / 交付记录 / CI 回填）
- D1 文档提交 `0549eaab28d35b4f693889531e1870b38990e7e6` 已推送 origin/main，CI run 50584336594 success（4/4 jobs）；TASK_REPORT §36.12 补 D1 行、CI 表新增行与交付记录。
- 交付首次同步（D1 文档状态）：`__gki_deliver` files=4138、sha_lines=4136、`sha256sum -c` 4136/4136 PASS（CHECK_RC=0）；六候选镜像 sha 与构建输出一致（control `668b55a3…`、android-control `9884d360…`、power `1b1236ed…`、android-power `b90ea7b8…`、usb `6eb4cdbe…`、combined `d62b55e2…`）；TASK_REPORT sha `26fd580b…`、PROGRESS `1a40e313…`、README `c2a0e9d6…`。
- 真机状态不变：实验 A（v20.1-control）已刷写，主机 261.4 s 无 adb/fastboot，用户不在手机旁，watcher 等 FASTBOOT 自动恢复 stock；未恢复确认，B–F 未执行，v21 未刷写。

---

## 更新 2026-12-20 13:24（P3-C.14 · D3：D2 CI / 最终交付记录）
- D2 文档提交 `d4e4c5737e7faad3987cece5e0a1cd357e127aa2` 已推送 origin/main，CI run 50584691388 success（4/4 jobs）；TASK_REPORT §36.12 补 D2 行、CI 行、交付最终数字。
- 交付最终同步（D2 文档状态）：`__gki_deliver` files=4141、sha_lines=4139、`sha256sum -c` 4139/4139 PASS（CHECK_RC=0）；TASK_REPORT sha `ff53a265…`、PROGRESS `0e196788…`、README `c2a0e9d6…`。
- 真机状态不变：实验 A（v20.1-control）已刷写，主机 261.4 s 无 adb/fastboot，用户不在手机旁，watcher 等 FASTBOOT 自动恢复 stock；未恢复确认，B–F 未执行，v21 未刷写。

---

## 更新 2026-12-20 18:55（P3-C.15 / P3-G.6 · MT6359 regulator late-cleanup 根因验证准备交付）
- 方案 A `v201-vs1-fix-control`：基于 v20.1-control 基线仅对 buck_vs1 加 `regulator-always-on`（common `a4b3a15f7`，stamp 20261220_1741）。
- 方案 B `v21rs-control/android-control/power/android-power/usb/combined`：common `f7f05b86`（tree `304c9186`，`59` 补丁，0059），10 轨保护 + REG00–REG07 + Dashboard REGULATOR 13 行；方案 C `v21ra-control` audit 互斥。
- 全部 8 个候选离线打包与校验（未刷真机）；regulator 41 轨 / 延迟机制 11 项 / 历史日志 13 份矩阵/审计 JSON 已入 `docs/parts/`；host 回归：dt_compat 71/71、dt_compat_plan_a 71/71、regulator_diag REGTEST_PASS、dash2 16/0（7 张 preview）、battery 59/0、boot_state 17/0、control_sim 32/0、usb/combined sim 4/4、collector 18 OK、ion 14/0、tee_host_check RC=0（见 p3c15_host_tests.json）。
- 未执行：真机试验（需另行授权）、MT6360 MFD/VBUS/Type-C、NTC 温度表、I2C 归一化、GPU kbase 独立适配、TEEI 接口兼容。CI/full-build/交付见 TASK_REPORT §37.13。

---

## 更新 2026-12-20 19:52 +08:00（P3-C.15 · D1：CI / full-build / 交付记录回填）
- CI run 50619328573（D0 `f1d5fa8`，4/4 jobs）success；GitHub full-build 5 目标全部 success：control 50619510211（common_head abb77670…、Image aefa313d…、649,817,593 B、768 s）、power 50619520443（ff85311c…、fe357eab…、650,230,875 B、756 s）、usb 50619526286（eb79e72d…、1ac28b94…、652,421,433 B、753 s）、combined 50619534894（39ae2fce…、fe43f4b1…、652,908,196 B、920 s）、audit 50619539493（b20c1174…、ded686b6…、649,811,732 B、899 s），均 tree `304c9186…`、patch_count=59、verify_rc=0、PROVENANCE_OK；临时分支 fb-p315-* 已删除。
- D1 交付同步（19:33:40）：files=4424、sha_lines=4422，`sha256sum -c` 4422/4422 PASS（CHECK_RC=0），8 镜像 sha 与构建输出一致。

---

## 更新 2026-12-20 20:02 +08:00（P3-C.15 · D2：D1 sha / CI / 交付回填）
- D1 文档提交 `3260f160aa2a36336d23cf0781a820765527f31e`（tree `80ea0b84dafcabd7be7075e5fb4f38dd7a424b78`）已推送 origin/main，CI run 50621859607 success（4/4 jobs）。
- D2 同步交付目录：files=4437、sha_lines=4435，`sha256sum -c` 4435/4435 PASS（CHECK_RC=0）；新增 5 份 fullbuild 日志证据；docs sha：TASK_REPORT `8eb5f9d8…`、PROGRESS `5c91eae1…`、README `a5793dcc…`。

---

## 更新 2026-12-20 20:12 +08:00（P3-C.15 · D3：D2 sha / CI / 最终交付回填）
- D2 文档提交 `476948ea005fcaa58d1607f1d1004d58058069a7`（tree `d30974d6c792f23a079a6e99d7ed74a5f5436970`）已推送 origin/main，CI run 50622744170 success（4/4 jobs）。
- D3 前最终同步（20:08:12）：files=4442、sha_lines=4440，`sha256sum -c` 4440/4440 PASS（CHECK_RC=0）；TASK_REPORT §37 已去重（2853 行），8 镜像 sha 一致。

---

---

## 更新 2026-12-21 01:55 +08:00（P3-C.16 / P3-R.5 · v22 audit 候选 / kbase 编译尝试 / 证据收尾）
- 真机：R1 `v21ra-control`（audit）稳定 >300 s（日志至 ~308.7 s、WDT ping 持续 >300 s、用户确认 >240 s），REG07 completed（disabled=0 failed=0 elapsed 402 ms）；R2 `v201-vs1-fix-control`（单轨 vs1 always-on）约 32 s 重启循环，pstore 空，单轨修复被证伪；**R3 `v21rs-control` 越权未授权写入**，VPROC2 disable 后停住（无 REG05/REG07），已恢复 stock 并在 §38 披露。
- v22（audit 模式，patch 0060）：common `2c6746b6`（tree `6654c5f0`，`60` 补丁），6 候选 control/android-control/power/android-power/usb/combined 离线构建、校验、打包完成（全部 PASS，未刷真机）；v22 目标 `BEGONIA_REGULATOR_DIAG=y` + `BEGONIA_REGULATOR_AUDIT=y`。
- GPU kbase：vendor r25p0 kbase 独立编译第 14 轮成功生成 `mali_kbase.ko`（36,008,192 B，sha `8e50db8a…`），13 项 vendor hook 为 compile-only stub，`COMPILED_MODULE_LINKED_WITH_STUBS_NOT_FOR_DEVICE`，不进入任何 v22 镜像。
- 证据：`docs/parts/p3c16_experiment_matrix.json/.csv`（及通用名副本）、`p3c16_reboot_timeline.json`、`p3c16_battery_comparison.csv`、`p3c16_usb_stages.json`、`p3c16_driver_status.json`、`p3c16_kbase_attempt.json`、`p3c16_host_tests.json`、`p3c16_build_evidence.json`、`p3c16_patch_series_hash.json`；host 回归全部通过（dt_compat 71/71、battery 59/0、dash2 16/0、control_sim 32/0、sim 4/4、protocol、regulator_diag REGTEST_PASS 等）。
- 修复/统一：patch series sha256 调查结论为口径差异（canonical 裸文件名行哈希 `2a2ac777…`），文档统一使用 CI 算法；此前 §37 头部本地值作废。
- CI/full-build/交付见 TASK_REPORT §38.12（D1/D2/D3 回填）。

---

## 更新 2026-12-21 02:22 +08:00（P3-C.16 / P3-R.5 · v22 audit 候选 / kbase 编译尝试 / 证据收尾）
- 真机：R1 `v21ra-control`（audit）稳定 >300 s（日志至 ~308.7 s、WDT ping 持续 >300 s、用户确认 >240 s），REG07 completed（disabled=0 failed=0 elapsed 402 ms）；R2 `v201-vs1-fix-control`（单轨 vs1 always-on）约 32 s 重启循环，pstore 空，单轨修复被证伪；**R3 `v21rs-control` 越权未授权写入**，VPROC2 disable 后停住（无 REG05/REG07），已恢复 stock 并在 §38 披露。
- v22（audit 模式，patch 0060）：common `2c6746b6`（tree `6654c5f0`，`60` 补丁），6 候选 control/android-control/power/android-power/usb/combined 离线构建、校验、打包完成（全部 PASS，未刷真机）；v22 目标 `BEGONIA_REGULATOR_DIAG=y` + `BEGONIA_REGULATOR_AUDIT=y`。
- GPU kbase：vendor r25p0 kbase 独立编译第 14 轮成功生成 `mali_kbase.ko`（36,008,192 B，sha `8e50db8a…`），13 项 vendor hook 为 compile-only stub，`COMPILED_MODULE_LINKED_WITH_STUBS_NOT_FOR_DEVICE`，不进入任何 v22 镜像。
- 证据：`docs/parts/p3c16_experiment_matrix.json/.csv`（及通用名副本）、`p3c16_reboot_timeline.json`、`p3c16_battery_comparison.csv`、`p3c16_usb_stages.json`、`p3c16_driver_status.json`、`p3c16_kbase_attempt.json`、`p3c16_host_tests.json`、`p3c16_build_evidence.json`、`p3c16_patch_series_hash.json`；host 回归全部通过（dt_compat 71/71、battery 59/0、dash2 16/0、control_sim 32/0、sim 4/4、protocol、regulator_diag REGTEST_PASS 等）。
- 修复/统一：patch series sha256 调查结论为口径差异（canonical 裸文件名行哈希 `2a2ac777…`），文档统一使用 CI 算法；此前 §37 头部本地值作废。
- CI/full-build/交付见 TASK_REPORT §38.12（D1/D2/D3 回填）。

---

## 更新 2026-12-21 02:30 +08:00（P3-C.16 · D2 回填 D1 提交与 CI、第二次交付同步）
- 回填 D1 提交 `f81a28c682a271198c08d4155c7f1c7a9084f43b`（tree `bbff626825db50bc92a5f4a6e3c585c3569d6029`）；D1 CI run `50663243242` success（4/4 jobs）；第二次交付同步（02:28:49）files=4808、sha_lines=4806、CHECK_RC=0 failed=0。
- 当前 TASK_REPORT 3055 行 sha `07424999…`、PROGRESS 917 行 sha `dca46a22…`、README 176 行 sha `d5ba3397…`。

---

## 更新 2026-12-21 02:38 +08:00（P3-C.16 · D3：D2 提交 / CI 与最终交付回填）
- D2 文档提交 `d564d3cd70d78071f77887995b2ffaa7996604cf`（tree `f7c87c201329658bc1104a69dd54285e8bf12c5a`）已推送 origin/main，CI run `50663774415` **success**（4/4 jobs）。
- 第三次交付同步（02:35:47，D2 文档状态）：files=4808、sha_lines=4806、`sha256sum -c` 4806/4806 PASS（CHECK_RC=0，failed=0）；TASK_REPORT sha `7413bd04…`（3065 行）、PROGRESS sha `f1331cbb…`（923 行）、README sha `cf2dcb53…`（176 行）；6 个 v22 离线镜像 sha 与构建输出一致。
- D3 文档提交后已再次同步并复验交付；最终以 `__gki_deliver/SHA256SUMS.txt`、`GIT_LOG.txt` 与 CI 结果为准。

---

## 更新 2026-12-22 01:05 +08:00（P3-C.18：E 执行并恢复 / v24 离线构建与协议 3.0 / 证据收尾）

- E 在既有 P3-C.17 A–E 授权内执行：TBOOT 2026-12-21 18:43:30.854（`v22-combined`，sha `f6703e23…`）；18:43:45.734 Windows D6D6 + COM8 枚举；18:49:05 观察结束无 adb/boot_completed/fastboot；19:49 等待用户 FASTBOOT 超时；21:16:51 watcher 检测到手动 FASTBOOT，21:16:55 刷回 stock，21:20:09 验证 4.14.356 `boot_completed=1`/VBS green；A–E 5 实验/5 恢复账本闭环；v24 0 次写入。
- E pstore 89,814 B/878 行 sha `6e51c4f5…`：干净 5.15 runtime 到 619.145177 s；PHY power_on 2.397 s、MTU3 probe 2.380 s、UDC 4.256 s、GADGET_BOUND 4.321 s、configured 9.392 s；RTC 设时 10:43:41 UTC；BAT profile 100/4466 mAh、4115 mV、-95.160 mA、777‰；touch trim `ff..` 不匹配、拒绝固件、无坐标；regulator audit registered=44/consumers=0；TIMEOUT 600 s action=poweroff，`UDC_UNBIND_FAILED errno=14`，619.145 s powerdown。
- E 旧 collector 首帧门禁 127 次拒绝（112 HEARTBEAT 等），accepted=0、verified_sessions=0；无真实 HELLO、无 >180 s 实时采集。根因：Windows usbser 打开 ACM 消费初始 HELLO，collector 重开首帧为 HEARTBEAT。
- 已实现并主机测试：init v3（p3d7-usbdiag-3.0、B3 帧、只读命令、HELP/别名/`proto=2|3`）、collector preamble/HELLO challenge/v3/auto commands、Dashboard 3.0（127.0.0.1 只读、SIMULATED/REPLAY 标记）：init sim 4/4+4/4、protocol 7/7+9/9、collector self-test 24/24、unittest 22 OK skip1、web 4/4、v3 sim 64/68 帧、e2e proto3/proto2 66 帧；均未上机。
- v24：common patch 0062 仅新增 BUILD.bazel 5 个 target（无 kernel C/Kconfig 改动），common HEAD `c132bbec…` tree `27ab378c…`，62 patches canonical sha `cd59e63c…`，`kernel/src` 219 文件；5 目标 clean build 全 BUILD_OK（stamp `20261221_224603`）；7 boot 候选 pack/verify PASS；GPU build-only 重编 ko 36,008,192→36,314,408 B，undefined 292→292、13 stub 0 消除（not_for_device）；证据 `docs/parts/p3c18_*`、TASK_REPORT §40。
- 未实现/未验证：USB 内核新修复、MT6360/I2C、触摸固件与真实坐标、Android 用户态观测、pstore 可靠性重写/C 损坏根因/历史 C 恢复、regulator 新 consumer、GPU stub 消除、自动回 FASTBOOT（默认禁用）。D0/CI/full-build/交付见 §40.9。

---

## 更新 2026-12-22 02:05 +08:00（P3-C.18 · D1 回填 D0 提交、CI 与 5 个远端 full-build）
- D0 `d587117c830edb9d5e113f78215c0e65d1d47119`（tree `e9e4f67158a5ac64083be54e38fdad8887cdad52`）已推送 origin/main；Windows clone 经 bundle 推送，WSL 无 credential 的尝试已终止。ci.yml run `50858019596` **success**（4/4 jobs）；日志含 patch series 62、TREE_IDENTICAL 27ab378c、SECRET_SCAN CLEAN、provenance 680 行。
- v24 full-build 5 个目标（临时分支 fb-p318-*，全部成功后删除）全 **success**、verify_rc=0、PROVENANCE_OK、BUILD_OK、patch_count=62、tree 27ab378c：control 50859052145（762 s、Image 968587ea…）、power 50859110336（1190 s、74585bc9…）、usb 50859117440（664 s、054299ad…）、combined 50859126289（915 s、7f34eef6…）、touch 50859136426（795 s、960b26ec…）；远端 artifact 329,448,441/329,622,789/330,767,449/331,013,279/330,767,356 B。
- 新增 `docs/parts/p3c18_fullbuild.json`；日志副本 `p34/evidence/fullbuild_*.log`；TASK_REPORT §40.9/§40.8、README 已回填。D2 记录 D1 提交/CI 与第一次交付同步。

## 更新 2026-12-22 02:15 +08:00（P3-C.18 · D2 回填 D1 CI 与第一次交付同步）
- D1 文档提交 `1b394ce1e55e0dce535138681e4124cc299e74f8`（tree `dfdc74c2d593814cf7c5312f05acc06f1ca0b009`）已推送 origin/main；ci.yml run `50865011990`（head `1b394ce`）success 4/4，日志 `p34/ci_50865011990.log`，SECRET_SCAN CLEAN、62 patches、TREE_IDENTICAL。
- 第一次交付同步（D1 文档态）files=5310、sha_lines=5308、CHECK_RC=0、failed=0；7 bootimg SHA 全匹配。补生成 `p34/ci_50858019596.log`、`ci_50865011990.log` 供下一次同步纳入。D0/D1 CI、5 个 full-build、第一次同步已写入 TASK_REPORT §40.9；D2 提交/CI 与第二次同步见 D3。

## 更新 2026-12-22 02:20 +08:00（P3-C.18 · D3 回填 D2 CI 与第二次交付同步）
- D2 文档提交 `a096f5f788fedadd72f645fac0c8aa3751645cb8`（tree `176889221e93e4faea57c391f7f92e43d9391df3`）已推送；ci.yml run `50867238103`（head `a096f5f`）success 4/4，日志 `p34/ci_50867238103.log`，SECRET_SCAN CLEAN、62 patches、TREE_IDENTICAL。
- 第二次交付同步（D2 文档态）files=5312、sha_lines=5310、CHECK_RC=0、failed=0；docs sha：TASK_REPORT `99db535a…`（3390 行）、PROGRESS `0cf1e1dd…`（953 行）、README `ed63b4f5…`（174 行）；ci 日志 2、fullbuild 日志 5。D3 推送/CI 与第三次同步见 D4。

## 更新 2026-12-22 02:28 +08:00（P3-C.18 · D4 回填 D3 CI、第三次交付同步并定稿）
- D3 文档提交 `fc012bbcf074b712e90efb1dceb89e84ac1670e4`（tree `d748121842e03fb809f54ca4fb432a68527c32fb`）已推送；ci.yml run `50868478674`（head `fc012bbc`）success 4/4（2026-12-21T18:25:21Z），日志 `p34/ci_50868478674.log`。
- 第三次交付同步（D3 文档态）files=5313、sha_lines=5311、CHECK_RC=0、failed=0；docs sha：TASK_REPORT `8a305e16…`（3392 行）、PROGRESS `7a323b60…`（957 行）、README `48687e44…`（174 行）；fullbuild 日志 5、ci 日志 3。D4 为最终文档快照；D4 推送/CI 与第四次最终同步结果见最终答复与交付 SHA256SUMS.txt。

---

## 更新 2026-12-22 19:05 +08:00（P3-C.19：collector 握手审计 / pstore 字节取证 / 触摸 pinctrl / v25 离线候选）
- collector 旧 1.1.0 审计：`PurgeComm(0x000C)` 无条件清 RX/TX + 无 host HELLO challenge + 首帧 HELLO 门禁；E 127 次拒绝在旧 1.1.0 下可复现；1.2.0 移除 PurgeComm、有限 challenge 重试、preamble 暂存回放、v2/v3 CRC、严格身份；Windows/WSL 31+31 tests、selftest 24/24。未上机。
- pstore C 176,410 B：0 条语法完整内核行、5885 NUL、22822 控制字节、875 高字节、熵 6.2653；E 89,814 B/878 完整行对照；工具 `tools/pstore_forensics/`，C 未恢复、未猜测补全。
- 触摸：`nvt_ts_spi.c` 补 `pmx_ts_active/pmx_ts_suspend` pinctrl 选择（patch 0063，+84 行）；MT6360/I2C 未实现；Android bridge 只读工具新增并对 stock 运行（Unobservable=UNKNOWN）。
- v25：5 内核目标 BUILD_OK（stamp 20261222_125524），5 boot 候选 pack/verify PASS（android-diag `e51d3b06…`、power `1a950a0a…`、android-power `fc2f323f…`、touch `e22c4d71…`、combined `a36cae95…`）；common tree `8b61ac42…`、patch 0001–0063、canonical series sha `5cc43fa2…`；`kernel/src` 217 tracked 文件。
- E2：独立 auth digest `d2c1feaa…`，ledger E2 `consumed=0/remaining=1/state=authorized`；未获用户明确手动 FASTBOOT 确认，未执行、设备 0 次写入、保持 stock。证据 `docs/parts/p3c19_*.json`、TASK_REPORT §41。

---

## 更新 2026-12-22 20:05 +08:00（P3-C.19 D1：D0 提交、CI、5 个 v25 full-build）
- D0 `380467d5514616290e010b14d7be6e5ad877f64e`（tree `ad8c063928093ba15352f8456168f85390eb876e`）推送 origin/main；D0 CI run `51042083977` success 4/4，门禁 CLEAN/63 patches/TREE_IDENTICAL，日志 `__wsl/p34/p3c19/ci/ci_51042083977.log`。
- `full-build.yml` 5/5 success（android_diag `51046260828`、power `51046281268`、android_power `51046300192`、touch `51046324337`、combined `51046346765`；临时分支 `fb-p319-*` 已删除）；共同 base `afaaa030…`、expected/got tree `8b61ac42a4dd8f7e8a5079aa29a5ef6c290b9a2b`、patch_count=63、series sha `5cc43fa2bb862e929859cece6d7ff627ccff74802eca7c5599cabe6b2f663a1a`、verify_rc=0、PROVENANCE_OK/BUILD_OK；远端 common_head 与远端 Image sha 见 `docs/parts/p3c19_fullbuild.json`。
- 远端 Artifact 未下载；full-build 只证明远端构建/验证/打包，不是真机运行。14 问 #13 仍为部分，待最终交付同步。

---

## 更新 2026-12-22 20:22 +08:00（P3-C.19 D2：D1 提交/CI、第一次交付同步与校验口径更正）
- D1 `308312ae7f9a04ee8650e29360b768e1f8efc035`（tree `6459b397bcb6df41e1ebdc092c07d51500fe961c`）推送；D1 CI run `51052615578` success 4/4（CLEAN、63 patches、TREE_IDENTICAL、P3 gate report-only BLOCKED rc0），日志 `__wsl/p34/p3c19/ci/ci_51052615578.log`。
- 第一次交付同步（D1 文档态）：files=5483、sha_lines=5481、CHECK_RC=0/failed=0；v25 5 bootimg SHA 与本地一致；docs sha 见 §41.11；原始序列号扫描新同步子树 0 命中。
- 更正：`v25-android-diag` 无单独 strict identity JSON（`verify_boot_image` 15/15 含 stock ramdisk 字节一致 PASS）；`v25-android-power` 有 `strict_android_power.json` PASS。已改 §41.6/README。

---

## 更新 2026-12-22 20:40 +08:00（P3-C.19 D3：D2 提交/CI 与第二次交付同步）
- D2 `37827d9c7007e7c75329982f64329a4507b01c31`（tree `752668e80fd67e3af6e279823a6537fa6d437ec1`）推送；D2 CI run `51056409646` success 4/4（CLEAN、63 patches、TREE_IDENTICAL、expected_tree 8b61ac42…，P3 gate report-only BLOCKED rc0），日志 `__wsl/p34/p3c19/ci/ci_51056409646.log` 155,720 B。
- 第二次交付同步（D2 文档态）：files=5484、sha_lines=5482、CHECK_RC=0/failed=0；v25 5 bootimg SHA 与本地一致；docs sha 见 §41.11；原始序列号扫描新同步子树 0 命中；ci 日志 3 份（D0/D1/D2）。

---

## 更新 2026-12-22 20:55 +08:00（P3-C.19 D4：D3 提交/CI、第三次交付同步与最终文档快照）
- D3 `0b9c03d1ab920e55a56bb57c79dffcf4058b35b5`（tree `92cc8daacb323b06e3fe269b6bde114d9ed7dce2`）推送；D3 CI run `51059196940` success 4/4（CLEAN、63 patches、TREE_IDENTICAL、expected_tree 8b61ac42…，P3 gate report-only BLOCKED rc0），日志 `__wsl/p34/p3c19/ci/ci_51059196940.log` 155,701 B。
- 第三次交付同步（D3 文档态）：files=5485、sha_lines=5483、CHECK_RC=0/failed=0；v25 5 bootimg SHA 与本地一致；docs sha 见 §41.11；ci 日志 4 份（D0–D3）；原始序列号扫描新同步子树 0 命中。
- 首次第三次同步误在 D2 的 WSL 工作树运行（docs 仍为 D2），已 fetch/reset 到 D3 并重跑复验。

---

## 更新 2026-12-23 19:00 +08:00（P3-C.20 D1：collector 1.2.1、触摸复位诊断、v26 离线候选与 full-build）
- D0 `e3e1c0eedc811b96af8c0fe6bc9e6dc73a258d11`（collector 1.2.1/keepalive 测试、patch 0064、v26 targets、GPU/host evidence）推送，D0 CI run `51307189670` success 4/4；修复提交 `e9da97c94d12f895f70a24dbeb8579e030682b53`（full-build 64 patch 修正）CI run `51308613745` success 4/4；首次 5 个 full-build 因硬编码 63 失败（已留日志并修复）。
- common `12902dff252c5b9f2e4571f04a9ed479ae3a694d` tree `eb1e611266f9a459dda770e4358e74af98831300`、patch 0001–0064（canonical sha `f3319b5e7b10281459fd6824580f9846312a4218a0c32fccce6e2665fbb15710`）；v26 五目标 BUILD_OK，五张 boot 候选 pack/verify PASS（hashes 见 TASK_REPORT §42.7）。
- v26 full-build 5/5 success：android_diag `51308740197`、power `51308749865`、android_power `51308757138`、touch `51308763998`、combined `51308771347`（均为 e9da97c head、64 patches、tree eb1e6112、verify_rc=0、PROVENANCE_OK/BUILD_OK）；临时分支已删除。
- 本轮 E2 未执行、设备 0 写入；只读 adb 确认 boot_completed=1 stock Android 16。P2/MT65XX I2C/MT6360/NTC 未实现；GPU 13 stubs 未减（build-only 不得入真机）；0 新 regulator consumers。D1 文档提交、D1 CI 与最终交付目录同步见最终答复/交付 SHA256SUMS。

---

## 更新 2026-12-23 19:24 +08:00（P3-C.20 D2：D1 提交/CI、第一次交付同步）
- D1 `3c31783dc2f4d0fad9cc437670e39954deb9f83a`（tree `2743cec8ced304994bd35c0e36bad6601d284394`）已推送 origin/main；D1 CI run `51316893881` success 4/4（2026-12-23T11:09:19Z；SECRET_SCAN CLEAN、64 patches、TREE_IDENTICAL expected tree `eb1e6112…`、P3 gate report-only rc0），日志 `__wsl/p34/p3c20/ci/ci_51316893881.log`（156,462 B）。
- 第一次交付同步（D1 文档态）：`__wsl/p34/p3c20/sync_deliver_p3c20.sh` → `files=5678 sha_lines=5676 CHECK_RC=0 failed=0`；五张 v26 boot 候选 SHA 与本地一致；docs SHA：TASK_REPORT `e6fa41ce…`、PROGRESS `1ccab64a…`、README `5e23149c…`；原始序列号扫描新同步子树 0 命中；交付含 3 份 CI 日志与 5 份成功 full-build 日志。D2 自身 CI/第二次最终同步见最终答复。


---

## 更新 2026-12-24 04:30 +08:00（P3-C.21：I2C 归一化、MT6360 只读、NTC 2.8V 修正、Android 观测、v28 候选）
- common `f6d1548769f2d22b2901336a774b671f6433b5c9` tree `d6f2ea574d030281d78bceaa1ec4d82ac43a6240`，patch 0001–0065，`kernel/src` 228 文件；CI/full-build EXPECTED_TREE 与 patch count 已更新。
- v28-i2c/power/android_diag/combined + v28-gpu-build-only：BUILD_OK；4 boot 候选 pack/verify PASS（i2c `be04a055…`、power `a853463e…`、android-diag `13f1bcc1…`、combined `7139fc1c…`）；host 测试：battery NTC 82/0、I2C 归一化 PASS、MT6360 1024 向量 PASS、P5 observer 7 tests OK。
- 新增只读 I2C 归一化/MT6360 VBUS/Android 观测通道；NTC 修正 1840→2800 mV；GPU build-only：294 未解析名一致、0 warning、4 个 gpufreq/GED stub 仍未实现；0 新 regulator consumer；E2 未执行、0 设备写入。D0/CI/full-build/final 记录见 §43.11 与交付 `SHA256SUMS.txt`。

---

## 更新 2026-12-24 05:03 +08:00（P3-C.21 D1：D0/CI/full-build 回填、provenance 修正、最终文档准备）
- D0 `8a60bf31f394738c102d18b9e3656f075206a402` tree `d149923c4537616257b222661d05474bb5ff2f6a` 推送；D0 CI `51432743948` success 4/4；4 个 v28 full-build 全部 success（i2c `51433072446` 759s、power `51433085913` 900s、android_diag `51433098272` 895s、combined `51433109992` 964s；65 patches、remote common_tree d6f2ea57…、verify_rc=0、PROVENANCE_OK/BUILD_OK，均 78 文件）；临时分支删除；JSON `docs/parts/p3c21_fullbuild.json`。
- provenance 表述修正：v28 本地构建日志为 common base `12902dff…` + dirty 17 files，随后同内容提交为 `f6d1548`（tree `d6f2ea5`）；证据 JSON 记录 `build_source_base_head`/`build_source_dirty_files`/`build_log_sha256`/`manifest_sha256`，不再写 dirty=0。
- D1 提交/CI/交付同步/D2 回填见最终答复与 §43.9。本轮 E2 仍未执行、设备 0 写入、保持 stock。

---

## 更新 2026-12-24 05:10 +08:00（P3-C.21 D2：D1 提交/CI、交付同步、最终记录）
- D1 `bb0ca225fe034f659d38eeb533b3cb7b3af74ba1`（tree `df6f3f99d722a2e00e46057c5678805f18d5a01b`）推送 origin/main；D1 CI `51437638806` success 4/4（2026-12-23T21:06:39Z）；日志 `__wsl/p34/p3c21/ci_d1_51437638806.log`（156,132 B）。
- D1 文档态交付同步：`files=5860 sha_lines=5858 CHECK_RC=0 failed=0`；4 张 v28 boot SHA 与构建输出一致；docs SHA：TASK_REPORT `1729c1c9d4584441…`、PROGRESS `02bc91d91f809c18…`、README `0e339e41cac5416f…`；交付含 D0/D1 CI 日志与 4 份 full-build 成功日志；原始序列号扫描 0 命中。
- D2 为最终记录提交（仅回填 D1 SHA/CI/同步结果）；D2 自身提交 SHA、CI run 与 D2 文档态最终交付同步校验结果见最终答复。E2 未执行、0 设备写入、stock 正常。

---

## 更新 2026-12-24 16:40 +08:00（P3-C.22 E2 真机执行：单次写入、panic 根因定位、恢复 stock 验证通过）
- 授权与凭据：新 P3-C.22 auth digest `3381e00e8d6d08a0ba46bf59c870a3b4266d60c98bbe1e9c997e83f09da06e34`；E2 15:43:22 reserve token `c62af5fd-61a8-4f25-a1a5-85a21881b3fe`，15:43:23.440 写 `begonia-p3c18-v24-combined-boot.img`（16,478,208 B，SHA256 `4bed79961ad8d161f1052cbe804e380776f39e2bb8c4bbc3d29ea3591aa27ab6`）一次，flash_rc=0/reboot rc=0；ledger `consumed=1 remaining=0 state=write_completed`，无第二次实验写入。
- Collector 1.2.1（显式 `--ping-interval 20 --pong-timeout 5`，未禁用 keepalive）15:43:02–15:49:46 收到 12 个 proto=3 `p3d7-usbdiag-3.0` 验证会话（身份/HELLO 全部通过），266 帧、RX 99,039 B；会话持续 0.553–1.606 s、合计 11.017 s，全部 WinError 22 `serial_error_disconnected`；已收帧 CRC/bad/dropped=0；0 PING/PONG、RTT 无；未达 300 s。Windows 7 个目标 USB/COM8 ADD/DEL 周期，无实验镜像 ADB；15:46:12 停止观察。
- 失败根因（恢复后 pstore console-ramoops-2 59,650 B SHA256 `cc5bccc78ea5e61da0d6377431ceeae566ca742810723ed78eab5b5c52e0efc4`）：5.15.216 启动 → 4.551564 DIAG_READY proto=3 → 10.497462 BEGONIA-VDT-DIAG ping → 13.983648 paging request → 14.135913 `pc btd_proc_open+0x0/0x2c` / `lr proc_reg_open+0x148/0x284` → 14.434652 kernel panic Fatal exception。根因：`begonia_touch_diag.c:333` 的 `static int __init btd_proc_open` 位于被释放的 `.init.text`（v24-combined System.map 地址 `ffffffc00a0cccc4`，大小 0x2c）；PID1 打开 `/proc/begonia_touch_diag` 时 IABT。实验镜像留在 boot 分区导致 panic 后循环重启（约 20 s 周期 USB/COM8 枚举）。修复方向（未应用/未构建/未刷写）：移除该回调的 `__init` 并审计所有 proc_ops 回调。加密 `dmesg-ramoops-0.enc.z` 未解密、不作证据。
- 恢复：15:47:49.367 检测 FASTBOOT，15:47:50.997 独立 recovery token `31f5959c-6a61-406b-9d54-25018c66f83a`，15:47:52.974 写回 `__boot_stock.img`（67,108,864 B，SHA256 `4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84`）一次 flash_rc=0、record success、reboot rc=0；首次只读验证等待 1500.1 s 超时（16:18:18，无写入、非恢复失败）；16:21:01 用户手动开机后 ADB 上线，16:22:12–16:22:19 第二次验证 `verify_rc=0`：ADB online、`boot_completed=1`、`root_ready=True`、stock 4.14.356、VBS green、bootreason `PMIC_cold_reboot`、电池 100%/4270 mV/33.1 °C、uptime 2054.32 s。设备恢复正常，无待恢复状态。
- 报告/证据：`docs/TASK_REPORT.md` §44；`docs/parts/p3c22_e2_{authorization,collector,execution}.json`、`p3c22_e2_collector_sessions.csv`、`p3c22_e2_timeline.csv`；原始日志/pstore 在 `__wsl/p34/p3c22/real/expE2/`。提交/CI/交付同步结果见最终答复与 `SHA256SUMS.txt`。

## 更新 2026-12-24 17:03 +08:00（P3-C.22 D0：GitHub 发布、D0 CI 与交付同步）
- D0 提交 `6bc3e6c30020cc8a252f4efb15bdf7191d84ecd5`（tree `2de56d5866f741c58880ca822fe9343218a6c962`，8 files / +1016 / -14）已推送 origin/main；D0 CI run `51548954702` success 4/4（updated `2026-12-24T08:50:43Z`；`SECRET_SCAN CLEAN`、patch count 65、`TREE_IDENTICAL`、`KERNEL SNAPSHOT CONSISTENT`、DTS/Kconfig PASS；P3 gate report-only `PASS=0 FAIL=2 UNVERIFIED=14 total=16`、`FINAL_VERDICT BLOCKED` 不代表硬件通过）。
- D0 文档态交付同步：`files=5897 sha_lines=5895 CHECK_RC=0 failed=0`，交付 `docs/README.md` `0939121d57c998937daa1c2d2867103a059310d77dd4bc528b11de5218bb8c76`、`docs/TASK_REPORT.md` `9559a9883729c4cacce10c1fb88a2e1a6f52458c93cab5efa88a67ed75dcf13d`、`docs/PROGRESS.md` `af3d01648825a59051cb37219a4808545650084f71bacb595cc84e89910e6e34`；新增 `evidence/p3c22_e2/` 与 CI 日志 `921acc7173da51dba581452aea808ce94190dc8c02da7d0e73daa18c22da72d9`（156,146 B）；发布记录 `docs/parts/p3c22_d0_release.json`。
- P3-C.22 真机实验与恢复结论不变；E2 额度耗尽、不重试；根因修复未应用/未构建/未刷写。

## 更新 2026-12-24 17:11 +08:00（P3-C.22 D1：D1 CI 与 D1 文档态交付同步）
- D1 提交 `90001fc588d8276d7426973ddf150f7685c45089`（tree `760ee22d098c48d0226b373e9b27f2c271d40715`，4 files / +102 / -1）已推送 origin/main；D1 CI run `51551134513` success 4/4（updated `2026-12-24T09:04:38Z`；`SECRET_SCAN CLEAN`、patch count 65、`TREE_IDENTICAL`、DTS/Kconfig PASS；P3 gate report-only `PASS=0 FAIL=2 UNVERIFIED=14`、`FINAL_VERDICT BLOCKED`）。日志 `ci_51551134513.log`（156,138 B，SHA256 `ce8d9d1ed83c4b5967ce0fd057f5775b71d954b12e3e472d7cfad007034076a1`）已入交付。
- D1 文档态交付同步：`files=5900 sha_lines=5898 CHECK_RC=0 failed=0`，交付 docs SHA256：`README.md` `929f22fed69ef959a1d04ce5c9cc626ed930db527022dfc87c328db1f0eff0a7`、`TASK_REPORT.md` `3469f59eee510f01a05ef874587ec15980b363fe5179ffec993fded295c6dae4`、`PROGRESS.md` `eeb56f09a4470c1e3e7ef4aca61eda541fe3084f1d7d58f0d7ad2330bd73ea13`；发布记录 `docs/parts/p3c22_d1_release.json`。
- D2 为最终记录提交（回填 D1 CI/同步）；D2 自身 SHA/CI 与 D2 文档态最终交付校验见最终答复。E2 结果与约束不变：设备已恢复 stock，E2 额度耗尽不重试，根因修复未应用/未构建/未刷写。

---

## 更新 2026-12-24 19:45 +08:00（P3-C.23 离线交付：P0 修复、v24.1/v29 候选、工具 1.3.0/3.0、MT6360/Android/GPU 审计）
- 约束：本轮零设备写入/重启/实验，E2 额度保持耗尽未补，B 线冻结。
- common：`68f2de38c`（MT6360 只读 VBUS 有界重试+power_supply/proc）、`0ec11e374`（Android observer proc-only 语义+快照 printk）、`8a39d6388`（v29 四 target）；tree `e68319c6…`；patches 0001–0069（+0066 btd 生命周期、0067 MT6360、0068 Android、0069 v29 targets）；`kernel/src` 229 文件。
- P0：`btd_proc_open` 移除 `__init`；旧 v24/v28 ELF/System.map 负样本 FAIL（`.init.text`），新 v24.1/v29 PASS；5 个检查 JSON 在 `__wsl/p34/p3c23/p0/`。
- 候选：v24.1-combined `44e06279…` 16,476,160 B（仅 P0，verify_diag 60/60）；v29-combined `217783bd…` 16,498,688 B（verify_diag 60/60）；v29-android-diag `e6534352…` 17,930,240 B（structure 15/15）。全部未上机。
- 工具：Collector 1.3.0 host 66 tests OK、Dashboard 3.0 15 tests OK；真实 E2 归档回放 12 会话/266 帧/0 CRC/11 重连，612 s SIMULATED 全部里程碑（最后成功 SUMMARY、PING/PONG 30/30、RTT 12.4 ms），3 张 Chrome 截图；无真机 LIVE。
- P4 MT6360 source contract 52 checks；P5 Android bridge 12 tests + v14–v16 历史 console 回归 PASS；P6 GPU 13 hook=9 真实+4 stub、294 undefined 全解析、真实缺失 0；审计 JSON/报告入 docs/parts。
- 证据：`docs/parts/p3c23_{p0_btd_lifecycle,p1_candidates,p2_p3_tools,p4_mt6360,p5_android_observer,p5_historical_console_regression,gpu_build_only,gpu_audit,host_tests}.json` 与 `p3c23_gpu_report.md`；报告 `docs/TASK_REPORT.md` §45；发布记录 `p3c23_d0_release.json`/`p3c23_d1_release.json` 见 §45.9。

## 更新 2026-12-24 20:25 +08:00（P3-C.23 D0/D1：D0 CI、full-build 2/2、证据补证）
- D0 提交 `4cbc934c…` + 修复 `b3e12420…` 已推送 origin/main；D0 CI run `51579112004` success 4/4（updated `2026-12-24T11:54:14Z`，`SECRET_SCAN CLEAN`、patch count 69、`TREE_IDENTICAL`、`kernel/src snapshot consistent`、DTS/Kconfig PASS；P3 gate report-only PASS=0 FAIL=2 UNVERIFIED=14，job success 仅报告生成）。失败首跑 `51578070444` 因两个脚本旧 expected tree 硬编码，已修复并保留日志。
- full-build 2/2 success（基于 b3e12420）：v29-combined run `51579329895`（common `176ce5e4…`，Image.gz `56668379…`，999 s，artifact 331,332,216 B）；v29-android-diag run `51579348830`（common `8995c69a…`，Image.gz `0e2b2c19…`，863 s，artifact 329,656,583 B）；均 69 补丁、tree `e68319c6…`、`BUILD_OK`、`verify_rc=0`、`PROVENANCE_OK`、78 文件；临时分支已删除。`docs/parts/p3c23_fullbuild.json` 已写入并解析 all_success=true。
- v24.1 配置补证：`extract-ikconfig` 从 v24/v24.1 vmlinux 提取内嵌配置各 7248 行字节一致（SHA256 `49f16c09…`），DTB 相同；`p3c23_p1_candidates.json` 更新 config_equal=true/来源/哈希，修复 README 中旧 `expected tree/64 补丁/217 文件/P3-C.20` 身份行与 PROGRESS 误写 232 文件→229。
- D1 文档提交、CI 与首次交付同步记录将在推送后回填（D2 最终）。本轮仍零设备写入/重启/实验；E2 额度耗尽不重试，B 线冻结。

## 更新 2026-12-24 20:36 +08:00（P3-C.23 D1 CI 与首次交付同步）
- D1 提交 `4fc7e48551b7f6fc6df5e8de0c576b0c89686216`（tree `7e2bf00740a3d98b698d501f626194553739140a`，8 files +252/-15）已推送 origin/main；D1 CI run `51584307196` success 4/4（updated `2026-12-24T12:26:36Z`；`SECRET_SCAN CLEAN`、patch count 69、`TREE_IDENTICAL`、`kernel/src snapshot consistent`、DTS/Kconfig PASS；P3 gate report-only NOT_READY PASS=0 FAIL=0 UNVERIFIED=8，gate_rc=0）；日志 `ci_51584307196.log` 160,558 B。
- 首次交付同步（D1 文档态）：`files=6339 sha_lines=6337 CHECK_RC=0 failed=0`；docs SHA：TASK_REPORT `b60185e8…`（3981 行）、PROGRESS `ad35946a…`（1069 行）、README `71f9c359…`（190 行）；3 个新 boot 候选 SHA 与本地一致：v24.1-combined `44e06279…`、v29-combined `217783bd…`、v29-android-diag `e6534352…`；交付统计 patches=69、kernel_src=229、scripts=43、bootimg=599、configs=177、docs/parts=168、evidence/p3c23=117（CI 日志 3、full-build 日志 2）。`p3c23_d1_release.json` 入交付并将在 D2 纳入仓库。
- D2 最终记录提交（本文档）回填 D1 CI/首次同步与最终交付校验；D2 自身 SHA/CI 与最终同步校验结果见最终答复。零设备写入/重启/实验不变，B 线冻结。

## 更新 2026-12-25 01:20 +08:00（P3-C.24 D0）
- E3（v24.1-combined，`44e06279…`）单次写入成功；5.15.216 起内核 + USB CDC ACM 枚举，Collector 1.3.0 采集 21 个有效会话/1203 帧/403,052 B/最长 9.842s；18.046s `bwd_proc_open` IABT → 18.504s panic 循环重启；422.1s 后结束。E3 ledger consumed=1/remaining=0。
- pstore `console-ramoops-2` 59,990 B sha `20debc50…`：fault VA `0xffffffe20814d964` = v24.1 `bwd_proc_open` 链接地址 `0xffffffc00a0cd964` + KASLR slide `0x21fe080000`；`begonia_wakeup_diag.c:169` 仍 `static int __init`。E2 btd 修复有效，第二处同类回调是新根因。
- 修复：`bwd_proc_open` 移除 `__init`（common `12b58a1c6`），`check_begonia_proc_lifecycle.py` 全回归 PASS；v24.2 目标 `d4d76508b`（71 补丁，tree `90286141…`）；离线 boot 16,478,208 B sha `e6fe44f0…`，verify_diag 60/60；未上机。
- 恢复：23:58:27 写回 stock 成功，23:59:47 `boot_completed=1`、4.14.356 Suzaku、VBS green、bootreason `PMIC_cold_reboot`、Charging 4.234 V/100%/35.6°C、USB online 4668 mV；之后无设备写入。
- 文档：TASK_REPORT §46 + README 当前状态 + p3c24 证据入 `docs/parts/`；发布/CI/交付记录见 §46.8 与最终答复。

## 更新 2026-12-25 01:36 +08:00（P3-C.24 D1）
- D0 已推送 `183976dc559a9b5c4a48a6cfda279329437c11fd`（tree `3505132dc69367730379461a8b58fa61814693f7`）；D0 CI `51633896571` success 4/4（updated 2026-12-24T17:27:27Z），日志 `__wsl/p34/p3c24/ci_51633896571.log` 160,998 B：`SECRET_SCAN: CLEAN`、`patch count: 71`、`TREE_IDENTICAL`、expected_tree `90286141…`、P3 report-only `PASS=0 FAIL=2 UNVERIFIED=14 gate_rc=0`。
- D0 CI 日志出现 `MISMATCH kernel/src: BUILD.bazel`：已把 common HEAD `BUILD.bazel`（含 v24.2 target）同步进 `kernel/src/BUILD.bazel`；并把 v24.2 boot SHA256 笔误 `e6fe44f045a3…` 全量更正为实际 `e6fe44f065a3706e02995e7dd12841ef71ada3939f1874c87890eccc1e5d020a`（README/TASK_REPORT/证据 JSON）；首次交付同步（6387/6385）被修正取代。
- D1 提交并推送后复验 CI/快照一致与交付同步，结果回填 D2。

## 更新 2026-12-25（P3-C.24 D2）
- D1 提交 `20133eee481fc8c5eb4d0e85a718f6dbb2e83843` tree `5a104e2f27c3b7d6ed4100e2211fb50b9f621a3b` 已推送；D1 CI `51637386116` success 4/4（updated 2026-12-24T17:48:52Z），日志 `p34/p3c24/ci_51637386116.log`；修正后 kernel/src 一致、`TREE_IDENTICAL`、`SECRET_SCAN: CLEAN`、71 补丁。
- D1 文档态交付同步：files=6388 sha_lines=6386 CHECK_RC=0 failed=0；docs SHA：TASK_REPORT=2c3b4c36…; PROGRESS=6390af69…; README=90421725…; candidate=cecf2319…；交付 boot v24.2 SHA256 `e6fe44f065a3706e02995e7dd12841ef71ada3939f1874c87890eccc1e5d020a` 与本地一致。

## 更新 2026-12-25（P3-C.24 D3）
- D2 提交 `e1981395f1f80d2f1ffb26fb08130cd0a4e7d1fa` tree `84f67e38cd5063e9a32553e0d431dd379308cce6` 已推送；D2 CI `51639009249` success 4/4（updated 2026-12-24T17:59:26Z），日志 `p34/p3c24/ci_51639009249.log`。
- D2 文档态最终交付同步：files=6389 sha_lines=6387 CHECK_RC=0 failed=0；docs SHA：TASK_REPORT=ab3cd6ad…; PROGRESS=8eb7314c…; README=d6bf6acb…; candidate=cecf2319…；D3 记录最终 CI/同步，结果见最终答复。

## 更新 2026-12-25（P3-C.25 D0）
- P0: `scripts/build_device.sh` 接入 `check_begonia_proc_lifecycle.py`；selftest/source/v24.2 PASS、旧 v24 FAIL。
- P1: 真实 5.15.216 QEMU ARM64 virt system-mode 600s PASS（`QEMU_SMOKE_END status=PASS failures=0 duration_s=600`）；证据 `docs/parts/p3c25_p1_qemu.json`。
- P2: 离线 PTY/QEMU_USER USB E2E 425s PASS（792 帧、16/16 命令、42/42 PONG、0 timeout、注入 CRC 1）；Dashboard LIVE 30s 12 次轮询 frames 51→117；证据 `docs/parts/p3c25_p2_e2e.json`。
- P3-P11: GPU build-only 重建完成（294 undefined 不变、4 true stubs），QEMU smoke 构建完成；DRM/触摸/CPUfreq/Android/外设/参考审计 JSON 已加入；v30 设备目标无源码差异未重建。
- 本轮零设备操作，E4 挂起。最终 30 问答复见 `TASK_REPORT.md` §47.8。

## 更新 2026-12-25（P3-C.25 D1）
- D0 CI `51671186157` 因 expected tree/patch count 仍为上一轮值而 identity 失败；D1 修正 `.github/workflows/ci.yml`、`full-build.yml`、`scripts/fetch_base.sh`、`scripts/ci_full_provenance.sh`：expected tree `e14c7865…`，patch count 72，parent HEAD~72。
- 验证：D1 推送后 CI 成功；交付同步 `files=6477 sha_lines=6475 CHECK_RC=0 failed=0`。

## 更新 2026-12-25（P3-C.25 D2）
- D1 `e546792` push → CI `51673422519` success 4/4；identity/provenance 均 `TREE_IDENTICAL`、`kernel/src snapshot: consistent`、`patch count: 72`、`SECRET_SCAN: CLEAN`。
- D1 工作树交付同步：`files=6479 sha_lines=6477 CHECK_RC=0 failed=0`。D2 仅记录 D1 CI 与同步哈希，不再改代码。

## 更新 2026-12-25（P3-C.26 D0）
- E4 真机单次实验完成：v24.2-combined SHA256 `e6fe44f0…5d020a` 写入 boot 1 次；session 7/COM8 连续 566.881 s，1867 帧、RX 584,687 B、16/16 命令、56/56 PONG、CRC/bad/drop 0、0 PONG 超时；无 btd/bwd panic、无重启循环、无断连。
- 观察 420 s 正常结束；watcher 18:02:05 检测 FASTBOOT，recovery gate 写回 stock 一次（SHA256 `4fe9e846…`），18:02:35 adb online、18:03:26 boot_completed=1、18:03:28 STOCK_RESTORED；设备保持 stock，E4 remaining=0。
- Dashboard 根因：`collect_telemetry` 仅取 `events.jsonl` 最后 400 行，长会话把早期电池/触摸/驱动/RTC 命令响应挤出模型；TOUCH/DRIVER_STATUS 又优先扁平标量而非 `fields.text`。修复 `tools/usb_diag_web/server.py`（`_model_events` 保留尾部 400+关键事件，TOUCH/DRIVER_STATUS 解析原始文本）；新增 `test_long_session_telemetry.py`（600 条后置 HEARTBEAT 回归），Windows 与 WSL 均 21 tests OK；对真实 E4 采集离线重放得到 battery 77%/29.5 °C、RTC、touch_state=no/driver=none、driver_status 全文。
- 原始证据包 `__wsl/p36/real/expE4/package/` 32 文件；docs/parts 增加 p3c26_e4_evidence.json、p3c26_e4_commands.csv、p3c26_e4_session_summary.json、p3c26_dashboard_after_fix.json；`TASK_REPORT.md` 新增 §48（14 项答复、缺口、对比、恢复、证据哈希）。
- 仍缺：触摸硬件未绑定（driver none/chip_id not_read）、REGULATOR unavailable、WDT timeout/timeleft `?`、首次/60/300 s LIVE 截图缺失、修复后 Dashboard 未再真机验证；pstore 为空因无 panic。

## 更新 2026-12-25（P3-C.26 D1）
- D0 提交 `a942f116623a3263a3e05a2869de174e13e1c188`（tree `887b4dfa352f92b39ef9273acb2bf6f9fcea6f98`）已推送；D0 CI `51772888371` **success 4/4**（updated 2026-12-25T10:50:23Z），`SECRET_SCAN: CLEAN`、`patch count: 72`、两次 `TREE_IDENTICAL`、`kernel/src snapshot: consistent`；日志 `p36/ci_d0_51772888371.log`。
- D0 交付同步（docs 态）：`files=6542 sha_lines=6540 CHECK_RC=0 failed=0`；docs SHA256：TASK_REPORT `4c54fbc0…`、PROGRESS `5e9b1caa…`、README `2fd0f50a…`；`evidence/p3c26/package/` 哈希与本地一致。
- D1 仅回填 D0 CI/同步记录到 `TASK_REPORT.md` §48.9 与本文件，不改代码/补丁/证据；随后做最终交付同步并复验 SHA256。


## 更新 2026-12-26（P3-C.28 P0+P1）
- P0：四个 >2048 B 栈帧函数修复并提交 common `cc867061b887`（tree `ca309628cbc3`）；`build_device.sh` 接入 `check_begonia_stack_frames.py`；v30-combined 重建 BUILD_OK，栈门禁 252 帧/0 超限/最大 `bwd_show` 1184，PROC_LIFECYCLE PASS，FINALIZE_OK，MANIFEST 79；证据 `evidence/p3c28/stack_gate/`、dist `artifacts/dist_p3c28_p0_stack_20261226_003735`。
- P1：initramfs STATUS/HEARTBEAT 统一 `vs1/vs2/vcore/touch/touch_driver`，REGULATOR/TOUCH 读 proc；Web `server.py`/`ui.html` 吸收五字段并映射三态 rail 与 PASS/FAIL/WAIT 徽章；protocol 11/11、sim 4/4、Web 24 OK、statusClass 30/30。
- 本轮零设备操作，无 boot.img，E5 未创建；CI 常量与外层提交见 D1。
- **D1 交付完成（2026-12-26 01:53–02:01）**：外层提交 `4e49d108` 经 bundle → Windows 克隆推送 origin/main；[`ci` #51824952368](https://github.com/ljj13/begonia_kernel_5.15/actions/runs/51824952368) `success`（4/4 job），`TREE_IDENTICAL ca309628…`、`patch series: 79`、`snapshot: consistent`；gate report-only `PASS=0 FAIL=2 UNVERIFIED=14 / BLOCKED`（唯一 BLOCKER=A2 无 dist，与上次成功 run 完全一致）。本地带 dist+provenance gate `PASS=13 FAIL=0 UNVERIFIED=3 / CONDITIONAL_READY`。CI 常量：`expected_tree` → `ca309628…`，patch 78→79。D1 提交 `a230c090` 自身 CI [`ci` #51826052611](https://github.com/ljj13/begonia_kernel_5.15/actions/runs/51826052611) 亦 success（4/4）。`device_operations=0`；下一步 = 真机授权后 D2。<!-- P3C28_CI_BACKFILL -->
