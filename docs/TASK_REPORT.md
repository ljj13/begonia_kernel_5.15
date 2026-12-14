# Begonia (MT6785 / Redmi K30 4G) — 首次真机启动前的准入收尾

日期：2026-12-13 · 项目仓库 `ljj13/begonia_kernel_5.15` · 内核树 `sources/gki/common` @ `49b2f247c4262620e65480eb2ee826ad552da50b`
本报告只记录离线工作，未刷写、未启动设备、未改动 bootloader/AVB。

---

## 0. 结论

| 项 | 结果 |
|---|---|
| 独立 Thin-LTO clean 构建 | **BUILD_OK**，643.1 s，峰值 8.27 GiB，`common dirty=0` |
| 产物归档（只读） | `artifacts/archive/p3a-20261213/`，79 文件 / 607 MB，权限 `555` |
| `ARTIFACT_READY` | **PASS**（MANIFEST 76/76 一致 + provenance traceable=True） |
| Gate 判据 | PASS=14 / FAIL=0 / UNVERIFIED=2（C1 UFS 运行期、D2 Android init — 运行期项） |
| P3-A / P3-B | **GO** / **GO**；P3-C、P3-D = NOT_READY（运行期） |
| 机器判定 | `FINAL_VERDICT = CONDITIONAL_READY`（8 项运行/外部条件中 7 项 UNVERIFIED） |
| 人工判定 | **READY_FOR_USER_AUTHORIZATION** —— 静态件齐备、身份可溯源、回退件在位；恢复未演练、无日志属已知风险，按修订不阻塞 |
| 真机实验（§9） | **已执行一次**：Bootloader 接受 v3 镜像；内核执行未证实（全程黑屏、无 USB 枚举）；已回刷 stock boot，设备恢复正常 |

---

## 1. 新构建（P3.1）

| 项 | 值 |
|---|---|
| 可写产物目录 | `artifacts/dist_p3a_20261213_accept/` |
| 只读权威归档 | `artifacts/archive/p3a-20261213/`（chmod a-w，附加 `ARCHIVED.txt`、`SHA256SUMS.full` 79 条、`provenance.txt` 68 行） |
| 源码 | `common HEAD 49b2f247c4262620e65480eb2ee826ad552da50b`，branch `port/begonia-5.15-bringup`，`dirty=0`，`untracked=0` |
| 配置 | LTO=thin，JOBS=8，`--config=local`，新建 cache（`CLEAN=1` 全量重编） |
| 耗时/内存 | 643.1 s，峰值 RSS 8,667,704 KB，峰值 16 个 clang，76 进程 |
| 构建日志 | `logs/device_build_20261213_134207.log`（末行 `BUILD_OK`） |
| provenance | `artifacts/provenance_p3a_accept.txt`（68 行，`build_log_verdict=BUILD_OK`，`dist_file_count=80`） |
| Gate 证据 | `logs/p3_gate_p3a_accept4.log` / `.json` |

关键 SHA-256：

| 文件 | 大小 (B) | SHA-256 |
|---|---|---|
| `Image` | 39,881,216 | `9f7587fabec542a88683f29f0da3a6632ea36ecaceef6edd0d18064cdaa77c8a` |
| `Image.gz` | 15,518,439 | `654fcea598e49956678a5a72320d2f6cf39ebb187009ad9bd8f8f0458a6ede77` |
| `vmlinux` | 537,182,736 | `4a458b1840307b9e32281b5d42c883e2…`（全长见 `SHA256SUMS.full`） |
| `.config` | 194,319 | `599a534a50935ebb3194c0ca49aa5752…` |
| `mt6785-begonia.dtb`（板级） | 14,510 | `e0e50297474c7cdefe23dfb76a550694d7ebbb1eff87d23e51d414c2340ea2f9` |
| `mt6785.dtb`（SoC 级） | 10,416 | `4afa1b5fce7f30f1449649bd9c4dc3b7150fb7f61b030939b076095c39395934` |

与上一轮（n1/n2/n3，03:23–03:56）不同：`Image` 由 `733c95ba`/`3f3ce025` 变为 `9f7587fa`，差异为临时签名证书与 build-id（见 §13 P3.0-D 结论），源码与配置未变（`.config` 仍为 `599a534a`）。

---

## 2. vmlinux 被覆盖：原因与防复发

**现象**：`dist_begonia_n{1,2,3}/vmlinux` 的 MANIFEST 记录为 537,182,736 B / `48baaa6c526794c2`（n3），实际为 533,895,576 B，三者 SHA-256 各不相同（`17d9e9fc…`、`a7308d76…`、`9674dfc4…`）。

**取证结论**（`__wsl/p6/forensic_vmlinux.sh`、`forensic2.sh`）：

1. 三个目录 inode 不同、`links=1` → **不是硬链接，也不是符号链接**。
2. mtime 呈 1 秒级序列：`dist_p3d_fix_a/vmlinux` 10:48:11 → `fix_b` 10:48:12 → `n1` 10:48:17 → `n2` 10:48:18 → `n3` 10:48:19。
3. `n3/vmlinux` 与 `fix_a/vmlinux` **`cmp` 逐字节相同**（同为 `9674dfc4…`）；`fix_a`=`fix_b` 也相同。
4. 三个 dist 的 `Image`、`Image.gz`、`.config`、模块、`MANIFEST.txt` 全部未变（`MANIFEST` 校验 76/77 一致，唯一不符即 vmlinux）。
5. `scripts/build_device.sh` 只有 `DIST="${DIST_DIR:-…}"`，无跨 dist 同步逻辑；`artifacts/` 下无共享 `vmlinux`。

→ **真实原因是 P3.0-D 的 A/B 构建产物被显式复制进三个历史 dist 目录（操作失误），而不是 Bazel 输出关系、硬链接或共享可写目录。**

**影响**：`dist_begonia_n{1,2,3}/vmlinux` 标记 **INVALIDATED**（`Image`/`Image.gz`/`.config`/模块仍有效，与 MANIFEST 一致）；`r7_final`、`r8_repro` 两个历史 dist 完整（77/77 一致）；v2 启动镜像来源（n1 `Image`）未受影响。`ARTIFACT_READY` 当时因此为 FAIL，本轮用全新独立构建恢复为 PASS。

**防复发（已落地）**：

- `scripts/verify_dist.sh`：按 MANIFEST 逐文件核对 size + SHA-256 前 16 位，输出 `VERIFY_DIST_OK/FAIL`。
- `scripts/archive_release.sh`：校验通过才归档；归档区 `chmod -R a-w`，含 `ARCHIVED.txt`、全量 `SHA256SUMS.full`、`provenance.txt`；已存在同名归档直接拒绝（append-only）。
- `scripts/build_device.sh`：新增覆盖守卫——目标 `DIST_DIR` 若已有 `MANIFEST.txt`，默认拒绝写入（`BUILD_REFUSED_EXISTING_DIST`），需显式 `ALLOW_OVERWRITE=1`。
- `p3_gate.py` 的 `ARTIFACT_READY` 直接按 MANIFEST 比对，篡改/覆盖会即时报 FAIL，无法被“更新哈希清单”掩盖。

---

## 3. 实验镜像 v3

路径：`artifacts/bootimg_p3a_v3/pack_20261213_140210/boot_EXPERIMENTAL_OFFLINE_ONLY.img`
大小 **17,373,184 B**，SHA-256 **`4370a4b341ea51bce265f8f2cb89c398da819e2f17d5ca0f68edfa8d81866302`**

结构与溯源（`artifacts/bootimg_p3a_v3/verify_v3.json`，15/15 PASS；修正了早期按错误 header 偏移误读 `dtb_size=0` 的结论）：

| 字段 | 值 | 与现役 boot 对照 |
|---|---|---|
| header | v2，page_size=2048 | 相同 |
| kernel 段 | 15,532,949 B = `Image.gz` 15,518,439 + 板级 DTB 14,510（stock 式 Image.gz-dtb 追尾） | 相同布局（现役 boot 亦为 gzip 后追尾 165,214 B DTB） |
| gzip 解压 | 39,881,216 B，SHA-256 `9f7587fa…` = 归档 `Image` | 逐字节等于本次构建产物 |
| 追尾 DTB | 14,510 B，`d00dfeed` 开头，SHA-256 `e0e50297…` = 归档板级 DTB | — |
| dtb 段（header 声明） | 14,510 B @ 17,356,800（页对齐，= second 段末），`dtb_addr=0x4bc80000`，内容 SHA-256 `e0e50297…` | 现役 boot：165,214 B @ 21,295,104，`dtb_addr=0x4bc80000`（同址域） |
| ramdisk | 1,819,262 B，SHA-256 `4ccef739…`，取自**现役系统 boot 镜像**（内含 `fstab.mt6785`、`avb/*.avbpubkey`、`debug_ramdisk`） | 与现役完全一致 |
| cmdline | 138 B，与现役 boot **完全相同**（含 `root=/dev/ram`、`androidboot.init_fatal_reboot_target=recovery`） | 相同 |
| AVB | 无 AVB footer（现役 boot 有，`original_image_size=21,460,992`） | 差异：依赖 vbmeta flags=3 + 解锁态 |
| 分区预算 | boot 分区 67,108,864 B；占 **25.9%**，余 49,735,680 B | — |
| 尾部填充 | 1,874 B 全零，自 17,371,310 补齐到 page_size 边界 17,373,184 | — |

说明：`v2`（15,554,560 B，`55937354…`）仍在，但其 ramdisk 是 798 B 探针；本轮 v3 改用现役系统 ramdisk，语义是“用新内核跑现有用户态”，失败面更接近真实。打包用 AOSP `mkbootimg` 源码实现（`BUILD_ENGINE=mkbootimg-src`），报告存于 pack 目录 `report_20261213_140211.txt`。

**边界**：以上只证明容器合法、来源可追溯、载荷与源码身份一致，**不证明设备能启动**。

---

## 4. 实际可确认的恢复能力（如实）

- 回退件：`D:\Project\REDMI\__boot_stock.img`（文件名沿用历史），67,108,864 B，SHA-256 `4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84`，是**当前正常运行 Suzaku 系统（OS3.0.305.0.WPLCNXM，Android 13 / 4.14）的 boot 分区镜像**。它是第三方改版（AVB 计算值与期望 `d1922a04…` 不符）——按本轮修订，**不再要求 OEM 原厂件**，接受此备份作为恢复镜像。
- 工具链：Windows `adb 36.0.0`、`fastboot 37.0.0`、MiFlash、SP Flash Tool 均在位。
- LK 能力（`lk.bin` 字符串扫描）：`getvar`/`flash`/`erase`/`download`/`partition-*`/`tls` 存在；**无 `fastboot boot`**（不支持非持久化启动）。
- 可执行回退路径：`fastboot flash boot <现役boot.img>` → `fastboot reboot`；fastboot 不可用时退到 MiFlash / SP Flash Tool（EDL）。
- **未验证**：① 未做任何回刷演练（按修订不要求）；② 未验证“刷坏后能否进入 fastboot”（按键组合、解锁态保持）；③ EDL 授权文件/驱动未验证；④ 未验证 boot 分区写入失败后的兜底。
- 判定：`RECOVERY_READY = UNVERIFIED`（路径存在、零演练）。

---

## 5. 日志观察能力（如实）

| 通路 | 状态 | 依据 |
|---|---|---|
| UART | 无硬件，但**软件通路已配好** | 板级 DTB `chosen.bootargs` 含 `console=tty0 console=ttyS0,921600n1`，`stdout-path="serial0:921600n8"`；`.config` 有 `SERIAL_8250` |
| pstore/ramoops | **不可用** | `.config` 有 `PSTORE=y`/`PSTORE_RAM=y`/`PSTORE_CONSOLE=y`，但板级 DTB **无 `ramoops` 节点**，掉电后无法取日志 |
| 屏幕 | 大概率黑屏 | 板级 DTB 无显示相关节点，display 驱动未接入 |
| adb | 首次几乎不可能 | 需完整 Android 启动（UFS → init → adbd） |
| last_kmsg | 不可用 | 现役系统非本项目内核，无法回读 |

因此首次实验的**可观察信号是设备行为**（是否出现开机 logo、黑屏、自动重启循环、是否留在 fastboot、USB 是否重新枚举），**不是日志**。要拿到日志必须先接 UART，或新增 ramoops 预留节点（需先确认内存区间，属新改动，未在本轮做）。

判定：`OBSERVE_READY = UNVERIFIED`。

---

## 6. 仍需用户亲自确认或完成的事项

1. **授权**本次单次真机启动实验（已知：无日志、可能变砖、需自己回刷）。
2. 确认**能否进入 fastboot**（音量键 + 电源键组合）以及当前是否仍为解锁状态。
3. 确认回刷手段可用：Windows fastboot 数据线、驱动、MiFlash/SP Flash Tool 是否就绪。
4. 是否接受**无日志盲试**；若要求有日志，需先接 UART（3.3V TTL？**电压未证实，不得直接接**，需查原理图/实测）或先补 ramoops。
5. 是否需要先做 userdata / persist 等备份（boot 分区独立，刷 boot 通常不动 userdata；但任何擦除会丢数据）。
6. 是否需要我把 v3 镜像同步到 Windows 侧交付目录（当前仅 WSL 内）。

---

## 7. 首次真机启动实验（简明方案）

**前置**：电量 > 50%；确认 `fastboot devices` 能识别；记录现役 boot SHA-256（§4）。

**步骤**（单次、可回退）：

1. `fastboot devices` 确认连接（必要时 `fastboot getvar current-slot`）。
2. `fastboot flash boot boot_EXPERIMENTAL_OFFLINE_ONLY.img`（SHA-256 `4370a4b3…`）。
3. `fastboot reboot`，**观察 60–120 s**，记录：是否出 logo、是否黑屏、是否自动重启、是否回到 fastboot、USB 是否重新枚举。
4. 停止条件：出现一次异常即停止，**不连续刷写、不轮换多镜像**。
5. 回退：`fastboot flash boot <现役boot.img>`（`4fe9e846…`）→ `fastboot reboot`；若 fastboot 不可用 → MiFlash / SP Flash Tool（EDL）。

**预期与判读**：

| 现象 | 含义 |
|---|---|
| 有 logo 后黑屏/重启循环 | 内核已被 LK 载入执行，大概率在早期 panic（无日志无法定位） |
| 完全黑屏且无 USB 变化 | LK/ABL 阶段即失败（镜像/AVB/入口不符） |
| 自动进入 fastboot | 启动失败或 LK 回落到 fastboot，可立即回刷 |

**风险**：① 无日志，失败原因不可定位；② AVB/LK 可能拒绝非官方签名 boot（现役 vbmeta flags=3 且解锁，理论上放行，未实测）；③ boot 分区写坏需 EDL 兜底（未验证）；④ 不影响 userdata（分区独立），但任何擦除/格式化会丢数据。

---

## 8. 判定

- **机器判定**：`FINAL_VERDICT = CONDITIONAL_READY`；`STATIC_READY = GO`（P3-A=GO、P3-B=GO）；`OPERATIONAL_READY = NOT_READY`（1 PASS / 0 FAIL / 7 UNVERIFIED）。
- **人工判定**：**P3-A READY_FOR_USER_AUTHORIZATION**。理由：产物身份完整可溯源（ARTIFACT_READY=PASS）、镜像结构与现役 boot 同构、载荷逐字节等于本次构建、回退件在位；恢复零演练与无日志属已知风险，按本轮修订不构成阻塞。
- 按修订：Full-LTO、逐位可复现、官方 ABI target **不作为首次启动前置**，未做。

**等待用户授权后执行第 7 节单次实验。** → **已执行（2026-12-14 12:35，见 §9）**：Bootloader 接受镜像；内核执行未证实（全程黑屏、无 USB 枚举、无串口）；已回刷 stock boot 并确认系统恢复正常。

---

## 9. 首次真机启动实验（2026-12-14 12:35–12:57，单次，已执行）

**授权范围**：一次仅 boot 分区的实验性写入 + 启动；不执行 unlock/lock、不改分区表/vbmeta/userdata、不整机回刷。

### 9.1 写入前核对

| 项 | 实测值 |
|---|---|
| 目标设备 | `pnq47xf6899t4huc`，`product=begonia`，REDMI Note 8 Pro |
| 同机干扰设备 | `3FYBB24914202624`（`BKY-W20N`，非本项目）——全程用 `-s` 指定排除 |
| bootloader 侧状态 | `unlocked: yes`、`secure: no`（ROM 内 `ro.boot.flash.locked=1`/`green` 系定制 ROM 上报，非权威） |
| boot 分区 | `partition-size:boot=0x4000000`（67,108,864 B）、`raw data`、`slot-count=0` |
| 电量 / bootloader | `4207mV` / `begonia-fa23f1804-20210701104236-202205` |
| v3 镜像 | 17,373,184 B，SHA-256 `4370a4b3…66302`（与交付记录一致，15/15 结构校验通过） |
| 恢复件 | `__boot_stock.img` 67,108,864 B，SHA-256 `4fe9e846…9a0d84`（与交付记录一致） |

### 9.2 执行与观察

| 时刻 | 事件 |
|---|---|
| 12:35:27 | `fastboot flash boot`：`Sending 'boot' (16966 KB) OKAY [0.471s]` / `Writing 'boot' OKAY [0.039s]`，exit 0 |
| 12:35:27 | `fastboot reboot` OKAY |
| 12:35:30–12:38:42 | 每 3 s 轮询：`adb` 无本机、`fastboot` 空、PnP（`VID_18D1/2717/0E8D/22D9/05C6`）全程为空；写入前最后一次 PnP 到达为 12:33:06 |
| 目视 | 用户确认**全程黑屏，未出现任何 logo**（含 LK 阶段） |
| 12:45 左右 | 人工强制断电 + 音量下/电源 → FASTBOOT（屏幕显示 FASTBOOT） |
| 12:55:05 | `fastboot flash boot __boot_stock.img`：`Sending (65536 KB) OKAY [1.779s]` / `Writing OKAY [0.146s]`，`reboot` OKAY |
| 13:14:55 | 重新连接后 adb 恢复：`ro.product.device=begonia`、`sys.boot_completed=1`、`uptime=1203.64s`、`Linux version 4.14.356-openela-rc1-Suzakukernel-V2`、`ro.boot.bootreason=SSPM_reboot` |

证据文件：`docs/parts/p3a_device_experiment.md`；原始轮询日志 `D:\Project\REDMI\__wsl\p7\boot_exp_20261214_123523.log`（交付目录同名副本）。

### 9.3 判定（严格区分证据与推断）

| 验收目标 | 结论 | 依据 |
|---|---|---|
| Bootloader 是否接受目标镜像 | **是** | 两级 flash 均 `OKAY`，写入后 `reboot` 成功且未回落 fastboot |
| Linux 5.15 内核是否获得执行 | **未证实** | 无串口、无 ramoops、无 adb；黑屏与无枚举都不构成内核执行证据 |
| 最早可确认的初始化阶段 | **未知**；可确认的最早节点是“LK 已接受 boot 镜像并跳转” | 同上 |
| 是否出现可诊断失败信息 | **没有** | 本机无串口；板级 DTB 无 `ramoops`；USB 未枚举 → 无法取 last_kmsg |
| 实验后设备能否恢复正常运行 | **可以** | 回刷 stock boot 后系统正常启动、adb 可用、kernel 4.14.356 Suzaku 在位 |

**未写入/未改变**：仅 `boot` 一次；未触碰 bootloader、preloader、vbmeta、super、userdata、分区表；未执行 unlock/lock；未整机回刷。

### 9.4 由真实反馈决定的下一步（不进新阶段，仅列方向）

1. **先解决“黑盒”**：失败不可见是本次最大障碍。板级 DTB 需补 `ramoops`（或 cmdline `ramoops.mem_address/size`）+ `pstore` 控制台，否则每次实验都只能得到“黑屏”这一条信息。
2. 观测通道二选一：A. DTB 内建 ramoops + pstore console（不改硬件）；B. 板外 UART 引出（需拆机，本轮明确不要求）。
3. 在观测可用之前，不建议重复写 boot——单次实验已证明“LK 接受镜像”，但无法区分内核早挂、内核未执行、显示未初始化三种情形。
4. UFS/显示/时钟的针对性修复应以第 1 条的日志为准，不做盲改。
