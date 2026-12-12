# P0.6 · begonia（MT6785 / MTK LK）离线 boot.img 打包流水线设计

> **交付物**：纯分析 + 本地空跑（artifacts/ 下测试文件），**不产生任何可刷机交付包**，**不写设备**。
> 适用对象：P1 编出的 Linux 5.15 GKI 产物（`android14-5.15-2026-10_r1`）→ 本机 LK 可加载的 `boot.img`。
> 证据来源：`docs/BOOT_CHAIN_ANALYSIS.md`（P0.5）+ 本轮脚本与日志 `logs/bootchain/packaging/`。
> 分析员：teammate `bootchain`｜共享任务 `task-7`｜日期：2026-11-11

---

## 0. TL;DR —— 一句话结论与判定表

**结论**：这条"GKI 5.15 内核 → v2 boot.img"的打包路径**已验证为可复现**（空跑一次性复现了现役镜像的全部 19 个 header 字段，连 `id` 摘要都逐字节相同）；**容量不是问题**（64 MiB 分区，最坏情形用掉约 24 MiB）；**唯一真正的技术选择点**是 ①用哪一份 DTB（答案：header 里的 dtbB，不是 gzip 尾部那份）、②dtbo overlay 能否复用（可复用的门禁是可脚本化验证的 50 个符号）、③AVB 要不要重算（不重算依赖 `flags=3`，重算有现成命令）。

| # | 子问题 | 判定 | 关键证据（本文对应节） |
|---|---|---|---|
| 1 | GKI 产物 → `Image.gz-dtb` 的转换 | **PASS（可脚本化）** | 现役镜像就是 `Image` 经 gzip -9（实测 40.66% 压缩率）+ 追尾 DTB 组成；同参数空跑后 `id` 与现役逐字节相同（§1、§2） |
| 2 | 用哪一份 DTB | **CONFIRMED：用 header 块里的 dtbB（165,214 B）** | ① 运行期 `/sys/firmware/fdt` 含 dtbB 独有属性 `/type_c_port0/dpm_caps:local_vconn_supply`，该属性既不在 dtbA、也不在 dtbo overlay 中；② 用 dtbB 重打包能复现现役 `id`，用 dtbA 则不能（§1.3、§1.4） |
| 3 | `dtb_size` 与追尾 DTB 差 31 字节 | **CONFIRMED：dtbB 多一个属性 + 两个属性值不同** | `struct +12 B`、`strings +19 B`（属性名 `local_vconn_supply` 长度 19）= +31 B；`bootargs` 两份**完全一致**（各 192 B）（§1.3） |
| 4 | 完全复刻现役 header 的 mkbootimg v2 参数 | **PASS（空跑 19/19 字段相同）** | `--base 0x40000000 --kernel_offset 0x80000 --ramdisk_offset 0x7c80000 --tags_offset 0xbc80000 --dtb_offset 0xbc80000 --pagesize 2048 --header_version 2 --os_version 16.0.0 --os_patch_level 2025-11`（§2.2） |
| 5 | 64 MiB 分区容量 | **PASS（余量 43.5 MiB）** | 现役 21,460,992 B；最坏估算（55 MiB Image @40.7% gzip）总计 25,436,533 B ≈ 24.3 MiB；真正约束是 LK 只认 gzip，不是容量（§3） |
| 6 | 模块放哪、怎么早加载 | **LIKELY（方案唯一且 init 已支持）** | 无 `vendor_boot`/`vendor_dlkm`；现役 `init` 内置 `libmodprobe`，含字符串 `Unable to open /lib/modules, skipping module loading.`、`modules.load`、`modules.load.charger`、`/modules.dep` ⇒ 放 ramdisk 的 `/lib/modules/<kver>/` 即可被 first-stage init 加载（§4） |
| 7 | dtbo 复用 vs 重新编译 | **可复用（有条件），重编优先** | overlay 68 个 fragment 全用 `target=<0xffffffff>`，需 50 个 `__fixups__` 符号；dtbA/dtB/运行期 FDT 的 `__symbols__` 均 339 条且 50 个全部可解析，68/68 fragment 都能映射到实际节点（§5） |
| 8 | AVB 要不要重算 | **两条路都可行；建议"重算但不签名（alg NONE）"以对齐现状** | 现役 vbmeta `flags=3`、boot 的 hash descriptor 与实际内容 **MISMATCH** 仍能启动；`avbtool add_hash_footer --algorithm NONE --salt <现役 salt>` 空跑成功，footer 落点与现役**完全一致**（orig 21,460,992 / vmoff 21,463,040）（§6） |
| 9 | 失败如何在没有串口的情况下诊断 | **LIKELY** | 现役 config：`CONFIG_PSTORE_RAM=y`、`CONFIG_PSTORE_CONSOLE=y`、`CONFIG_MTK_RAM_CONSOLE=y`、`CONFIG_MTK_AEE_IPANIC=y`；cmdline 已被 LK 注入 `ramoops.mem_address=0x4d010000 ramoops.mem_size=0xe0000`、`console=ttyS0,921600n1`（§7） |

---

## 1. 产物映射：GKI Kleaf 产物 → `Image.gz-dtb`

### 1.1 `kernel_aarch64_dist` 的典型产物清单（**待落地核对**）

Kleaf 的 `//common:kernel_aarch64_dist` 通常产出（**本节按官方 dist 规则书写，实际以 P1 落地后的 `dist/` 目录为准**）：

| 文件 | 用途 | 本机可用性 |
|---|---|---|
| `Image` | 未压缩 ARM64 内核镜像 | ✅ 输入（需要 gzip） |
| `Image.gz` | gzip 压缩的内核 | ⚠️ 若 dist 未生成需自行 `gzip -9` |
| `Image.lz4` | lz4 压缩的内核 | ❌ **不可用**：LK 二进制中 `lz4`/`LZ4` 命中 0 次（P0.5 §7） |
| `boot.img` | GKI 4K 页 + v4 header + bootconfig + boot signature | ❌ **不可用**：本机 LK 无 v3/v4 解析、无 `bootconfig`（P0.5） |
| `dtb.img` / `dtbo.img` | 平台 DTB/DTBO | ⚠️ GKI 自带的是参考平台 DTB，**不是** begonia 的 |
| `system_dlkm/modules` / `vendor_dlkm/modules` | 模块目录 | ✅ 模块来源，但目标位置要改（§4） |
| `System.map` / `vmlinux` / `Module.symvers` | 调试与模块编译 | ✅ 保留在 logs/ 供失败分析 |

> 落地后第一件事：`ls -l <PRODUCT_OUT>/dist/` 并记录每个文件的字节数与本文件的估算表（§3）对照。

### 1.2 转换步骤（`Image` → `Image.gz-dtb` → `boot.img --kernel`）

```bash
# 1) 压内核。必须 gzip：LK 只有 zlib inflate（"gzip header is not correct. Error!"）。
gzip -9 -n -c Image > Image.gz          # -n 去掉 mtime/文件名，保证可复现
# 2) 取 begonia 的 DTB —— 用 header 那份（dtbB），见 §1.4
cp <dtbB.dtb> begonia.dtb
# 3) 拼接：DTB 直接 append 到 gzip 流末尾，不额外对齐（现役镜像即如此，见 §1.5）
cat Image.gz begonia.dtb > Image.gz-dtb
# 4) 打包（--kernel 传 Image.gz-dtb，--dtb 传同一份 begonia.dtb）
python3 mkbootimg.py --kernel Image.gz-dtb --ramdisk ramdisk.gz --dtb begonia.dtb ...（§2.2）
```

关键点：`--dtb` 与"追尾 DTB"应当**用同一份文件**。两者语义不同（header 块 vs kernel 尾部），但本机 LK 只用 header 那份（§1.4）；让二者一致是"避免未来换 bootloader 或被别的工具误解析"的稳妥做法。

### 1.3 现役镜像里那 31 字节的真相（**CONFIRMED，字节级**）

`boot.img` 里其实有**两份 DTB**：

| 名称 | 位置 | 大小 | sha256(前 16 位) | 节点/属性数 |
|---|---|---|---|---|
| **dtbA** | kernel 负载内、gzip 流之后（文件偏移 `19,308,448`＝`0x1269FA0`） | 165,183 B | `9d7d5329a13dad97` | 934 节点 / 3,783 属性 |
| **dtbB** | header `dtb_size=165,214` 指向的块（文件偏移 `0x144F000`） | 165,214 B | `11196c444eb65770` | 934 节点 / **3,784** 属性 |

31 字节差额的完整算术（脚本 `analyze_dtb_pair.py`）：

```
dtbA：40(header)+16(rsv) + struct 147,112 + strings 18,015 = 165,183 = totalsize ✓
dtbB：40(header)+16(rsv) + struct 147,124 + strings 18,034 = 165,214 = totalsize ✓
      Δstruct = +12 B   Δstrings = +19 B   Δtotal = +31 B
```

+12 / +19 的来源是 dtbB 比 dtbA **多一个属性**：

| 差异 | dtbA | dtbB | 说明 |
|---|---|---|---|
| `/type_c_port0/dpm_caps:local_vconn_supply` | **不存在** | 存在 | 新增一条 4 字节属性 ⇒ struct +12 B（len4+nameoff4+data4）；属性名 `local_vconn_supply` 长 19 ⇒ strings +19 B |
| `/type_c_port0:mt-tcpc,role_def` | `2` | `4` | 同名属性不同取值 |
| `/type_c_port0:mt-tcpc,vconn_supply` | `0` | `1` | 同上 |
| `/chosen:bootargs` | 192 B | 192 B | **两份内容完全相同**（`…page_owner=on quiet nodebugmon loop.max_part=7`）⇒ 不能用来区分 |

> 更正记录：P0.5 报告里"两份 DTB 差异主要在 bootargs"的说法不准确 —— 实测 bootargs 完全一致，真差异是上述 3 条 Type-C 属性。

### 1.4 该用哪一份：**dtbB（header 块）** —— 两条独立证据

**证据 A（运行期结果，最强）**：`/sys/firmware/fdt`（252,381 B，启动完成后最终树）中
- `/type_c_port0/dpm_caps:local_vconn_supply` **存在**；
- 该属性**不在 dtbA**，也**不在 dtbo overlay**（在 overlay 里全文搜索 `local_vconn_supply` 命中 0）；
- `/type_c_port0` 的 `mt-tcpc,role_def=4`、`mt-tcpc,vconn_supply=1`，与 dtbB 一致、与 dtbA（2/0）不一致，且这两个属性同样不在 overlay 中。

⇒ 内核启动时看到的主 DTB 只能是 **dtbB**。

**证据 B（构建指纹）**：mkbootimg 的 `id` 字段 = sha1(kernel ‖ ramdisk ‖ dtb ‖ 地址/os_version/page_size/header_version…)。空跑结果：

| 构建变体 | header `dtb_size` | header `id` | 与现役相同？ |
|---|---|---|---|
| 现役 `boot.img` | 165,214 | `7829ce214a5d1cb3f82075361d7978bb5ee78d96` | — |
| 用 **dtbB** 重打包 | 165,214 | `7829ce214a5d1cb3f82075361d7978bb5ee78d96` | ✅ **逐字节相同** |
| 用 **dtbA** 重打包 | 165,183 | `9f50195ed56dfaea80b26626fe56636acb2b47a0` | ❌ 不同 |
| 不给 `--dtb` | — | — | 工具直接拒绝：`ValueError: DTB image must not be empty.` |

⇒ 现役镜像就是用 AOSP `mkbootimg` + `--dtb dtbB` 生成的，`id` 可当作"输入指纹"用于回归。

**流水线规则**：`--dtb` 取 dtbB 这一份（或 P1 重新编译出的、与之等价的 DTB），并把**同一份**同时追尾进 `Image.gz-dtb`；两份不一致时 LK 用 header 那份（已证明），但不要依赖这个巧合。

### 1.5 偏移核算（每次必须重算，不能抄数）

现役几何：

| 段 | 偏移 | 大小 | 说明 |
|---|---|---|---|
| header | `0x0` | 2,048（`page_size` 页对齐，有效 1,660 B） | v2 header |
| kernel | `0x800` | 19,471,583 | = gzip 19,306,400 + dtbA 165,183 |
| ramdisk | `0x1292800` | 1,819,262 | 页对齐起点 |
| second / recovery_dtbo | `0x144F000` | 0 | 本机未用 |
| dtb（dtbB） | `0x144F000` | 165,214 | header `dtb_size` |
| （`original_image_size`） | — | **21,460,992** | = `0x1477800`，4 KiB 对齐后的末尾 |
| 内嵌 vbmeta | `0x1478000` | 704 | AVB footer 指向 |
| 分区尾 | — | 67,108,864 | 余下全 0 |

**为什么必须重算**：把现役 `Image` 用 `gzip -9` 重压得到 19,306,412 B，与镜像内原流 19,306,400 B 相差 **12 B**（首个差异字节在 0 附近，属 gzip 版本/参数差异），任何"沿用旧偏移/旧大小"的做法都会错位。正确做法是让 `mkbootimg` 从实际文件长度计算（它就是这么做的），不要手写偏移。

---

## 2. mkbootimg v2 参数表（可直接运行，已空跑验证）

### 2.1 地址参数是怎么推出来的

现役 header 存的是**绝对物理地址**，mkbootimg 存的是 `base + *_offset`，故：

```
base            = 0x40000000
kernel_offset   = 0x00080000  → kernel_addr  = 0x40080000 ✓（= base + Image text_offset 0x80000）
ramdisk_offset  = 0x07c80000  → ramdisk_addr = 0x47c80000 ✓
second_offset   = 0x00f00000  → second_addr  = 0（mkbootimg 仅在 `--second` 非空时才写 `base+second_offset`，见 `mkbootimg.py` 中 `second_load_address = … if filesize(args.second) > 0 else 0`；本机 second_size=0，故该字段为 0，参数本身对产物无影响）
tags_offset     = 0x0bc80000  → tags_addr    = 0x4bc80000 ✓
dtb_offset      = 0x0bc80000  → dtb_addr     = 0x4bc80000 ✓
```

`kernel_addr = base + text_offset` 与 arm64 启动协议一致（Image 头 `text_offset=0x80000`），说明现役打包是"规矩"的。

### 2.2 完整命令（空跑通过）

```bash
python3 mkbootimg.py \
  --kernel  Image.gz-dtb \
  --ramdisk ramdisk.gz \
  --dtb     begonia.dtb \
  --base 0x40000000 \
  --kernel_offset  0x00080000 \
  --ramdisk_offset 0x07c80000 \
  --second_offset  0x00f00000 \
  --tags_offset    0x0bc80000 \
  --dtb_offset     0x0bc80000 \
  --pagesize 2048 \
  --header_version 2 \
  --os_version 16.0.0 --os_patch_level 2025-11 \
  --cmdline "bootopt=64S3,32N2,64N2 androidboot.super_partition=system androidboot.init_fatal_reboot_target=recovery androidboot.super_partition=system" \
  --output boot.img
```

`--os_version 16.0.0 --os_patch_level 2025-11` 的编码被空跑验证为 `0x2000019b`（与现役 `os_version` 字段相同）：高 7 bit = A(16)、低位 = `(2025−2000)<<4 | 11`。

### 2.3 空跑结果（`drynrun_repack.sh` / `dryrun_repack.log`）

```
identical fields: 19 ; differing: 0
new image size: 21460992 B
```

逐字段比对覆盖：`magic / kernel_size / kernel_addr / ramdisk_size / ramdisk_addr / second_size /
second_addr / tags_addr / page_size / header_version / os_version / name / cmdline / id /
extra_cmdline / recovery_dtbo_size / dtb_size / dtb_addr / header_size` —— **全部相同**，产物大小
21,460,992 B 也与现役 AVB footer 里的 `original_image_size` 完全一致。

> 结论：**现役镜像的打包参数已被 100% 复原**，本流水线的参数表不是猜的。

### 2.4 三个反例实验（说明为什么不能换格式）

| 实验 | 结果 | 含义 |
|---|---|---|
| 用 dtbA 打包 | `dtb_size=165,183`、`id` 变化 | 与现役不符 ⇒ 证明现役用的是 dtbB |
| 不给 `--dtb` | `ValueError: DTB image must not be empty.` | 上游工具认为 v2 **必须**带 DTB；本机 LK 虽有 `decap_dtbo_from_bootimg`/"can't find dtb" 兜底路径，但**不要**走这条未验证路径 |
| 请求 `--header_version 4 --pagesize 4096` | 工具要求 `--vendor_boot/--vendor_ramdisk`；即使生成，本机 LK 也无 v3/v4 解析 | v4/GKI 交付格式对本机 **BLOCKED**（P0.5 §7 已判定） |

---

## 3. boot 分区容量核算（64 MiB）

### 3.1 基本账

| 项 | 字节 | 说明 |
|---|---|---|
| boot 分区 | 67,108,864 | 64 MiB（`sdc34`） |
| 现役 `original_image_size` | 21,460,992 | 20.47 MiB |
| 现役余量 | 45,647,872 | **43.53 MiB** |
| 每镜像固定开销 | 2,048(header) + 165,214(dtb) + 704(vbmeta) | ≈ 0.16 MiB |

### 3.2 GKI `Image` 尺寸扫描（压缩率按实测 40.66%）

`Image` 未压缩尺寸为**待落地核对**项（本机无 5.15 产物）。用现役 4.14 Image 实测压缩率 40.66% 外推：

| GKI `Image`（未压缩） | gzip@40.7% | gzip@35% | gzip@30% | 打包总计@40.7%（含 ramdisk 1.82 MiB） | 是否放得下 |
|---|---|---|---|---|---|
| 30 MiB | 12,790,530 | 11,010,048 | 9,437,184 | 14,777,758 B（14.1 MiB） | ✅ |
| 35 MiB | 14,922,285 | 12,845,056 | 11,010,048 | 16,909,513 B（16.1 MiB） | ✅ |
| 40 MiB | 17,054,040 | 14,680,064 | 12,582,912 | 19,041,268 B（18.2 MiB） | ✅ |
| 45 MiB | 19,185,795 | 16,515,071 | 14,155,776 | 21,173,023 B（20.2 MiB） | ✅ |
| 55 MiB | 23,449,305 | 20,185,088 | 17,301,504 | 25,436,533 B（24.3 MiB） | ✅ |

**结论：即便 GKI Image 高达 55 MiB、压缩率恶化到 40.7%，镜像也只占 24.3 MiB，仍有 39.7 MiB 余量。** 所以"分区放不下"不是本项目的风险。

### 3.3 三种压缩策略对比

| 策略 | 可行性 | 容量/风险 |
|---|---|---|
| **A. `Image.gz`（gzip -9）** | ✅ **唯一可行** | 体积最小且被 LK 支持（`decompress_kernel` + zlib inflate）。P1 必须保证 dist 里有 `Image.gz`，否则用 `gzip -9 -n` 自己压。 |
| **B. `Image.lz4`** | ❌ **BLOCKED** | LK 二进制中 `lz4`/`LZ4` 字符串命中 **0 次**，只有 zlib + gzip 头校验 ⇒ 换 lz4 会直接"gzip header is not correct. Error!"。 |
| **C. 减小 ramdisk / 不塞模块** | ⚠️ 收益有限 | ramdisk 现 1.82 MiB（gz），即使塞 8–12 MiB 的模块也才 ~14 MiB；省下它并不能解决任何容量问题，反而丢掉唯一的模块加载通道（§4）。**不建议**为容量牺牲模块。 |

**另一条硬约束（比分区容量更值得关注）**：`kernel_addr=0x40080000` 与 `ramdisk_addr=0x47c80000` 之间只有
`0x07C00000 = 130 MiB` 的连续窗口；内核解压后的 `image_size`（4.14 实测 `0x33ff000 = 54.5 MiB`，含 bss）
与 ramdisk 必须一起塞进这个窗口。5.15 若 `image_size` 涨到 ~80 MiB，窗口开始吃紧——**这是需要实测的一项，不是容量问题**（标记：待真机/待落地验证）。

---

## 4. ramdisk 与模块（没有 `vendor_boot`/`vendor_dlkm` 的世界）

### 4.1 现役 ramdisk 的构成（15 个 cpio 条目）

```
.  avb/  avb/{q,r,s}-developer-gsi.avbpubkey(1032 each)
debug_ramdisk/  dev/  metadata/  mnt/  proc/  second_stage_resources/  sys/
fstab.mt6785 (5,398 B)   init (4,052,608 B, AArch64 static ELF, strip)
```

无 `init.rc`、无 `first_stage_ramdisk/`、无 `system/`、**无 `/lib/modules`** —— 这解释了为什么现在内核不加载任何模块（4.14 全内建，542 处 `MTK/MEDIATEK` 配置项）。

### 4.2 `init` 已内置模块加载能力（字符串证据）

`logs/bootchain/packaging/init_strings.log`：

```
Unable to open /lib/modules, skipping module loading.
/lib/modules      /lib/modules/      modules.load
modules.load.recovery   modules.load.charger   /modules.dep
system/core/libmodprobe/libmodprobe.cpp / libmodprobe_ext.cpp / exthandler.cpp
```

⇒ 现役 first-stage init（AOSP，含 `switch_root.cpp`/`first_stage_mount.cpp`/`snapuserd_transition.cpp`）**已经具备**：
- 若 `/lib/modules` 不存在 → 打印 "skipping module loading"（当前行为）；
- 若存在 → 按 `modules.load`（以及 charger 模式的 `modules.load.charger`）逐个 `insmod`，依赖信息来自 `/modules.dep`。

### 4.3 推荐方案（唯一可行 + 可被现有 init 消费）

```
boot.img
└── ramdisk.gz
    ├── init                      （沿用现役 AOSP first-stage init）
    ├── fstab.mt6785              （沿用）
    ├── avb/…                     （沿用）
    └── lib/modules/5.15.216-android14-11-gki/
        ├── modules.load          ← first-stage 必需模块（顺序即文件行序）
        ├── modules.load.charger  ← 关机充电模式（可选）
        ├── modules.dep           ← 依赖，由 depmod -b 生成
        └── *.ko                  ← vendor 模块（P1 产物）
```

- **加载顺序**：`init`（first-stage）→ 读 `/lib/modules/modules.load` → `insmod` 每个 .ko → 再 `switch_root /first_stage_ramdisk` → `/system/bin/init`。**`/vendor` 此时尚未挂载**，所以凡"挂载 /vendor 之前就要用"的模块（存储、显示最早期、type-C/充电、看门狗等）必须放这条路径。
- **`/vendor/lib/modules` 作为补充**：`/vendor` 是 retrofit super 里的逻辑分区（运行期 `dm-1`，P0.5 已证），可在 second stage 挂载后再由 vendor init 加载"晚启动模块"。**不能**替代 first-stage 路径。
- **早启动必需模块应 built-in**：这是通用内核启动约束（在 `/lib/modules` 可用之前就要工作的驱动 —— 中断控制器、时钟、UART、UFS/eMMC、pinctrl、regulator、eFuse/nvmem 等），不是 AOSP 文档的原话，属工程判断（标注：**LIKELY/工程判断**）。AOSP 文档的对应原文只到"早期必需模块必须放在 vendor_boot"这一层（[kernel modules](https://source.android.com/docs/core/architecture/kernel/modules)：*"Modules required early in the boot process must be in vendor_boot."*），本机没有 vendor_boot，故等价位置就是 **boot ramdisk 的 `/lib/modules`**。
- **签名**：GKI 用构建期签名区分 GKI/非 GKI 模块；*"Unsigned modules are allowed to load as long as they only use symbols appearing on the allowlist or provided by other unsigned modules."*（同上文档）。本机 4.14 config 是 `# CONFIG_MODULE_SIG is not set`（松），5.15 GKI 会有 `CONFIG_MODULE_SIG=y`；**P1 必须让 vendor 模块走 GKI 的模块签名/allowlist 流程**，否则 first-stage 加载会失败（这是打包侧的硬前置）。

### 4.4 空跑验证（容量影响）

`ramdisk_modules.sh` 在现役 ramdisk 里加了一个 `/lib/modules/5.15.216-android14-11-gki/` 骨架
（`modules.load` + `modules.dep` + 1 个占位 .ko），cpio+gzip 重打包并重新出镜像：

```
ramdisk.cpio  4,062,960 → ramdisk_mod.cpio  4,064,256   (+1,296 B)
ramdisk.gz    1,819,262 → ramdisk_mod.gz    1,829,458   (+10,196 B)
boot.img      21,460,992 → 21,471,232 B（20.48 MiB / 64 MiB）
```

⇒ 机制通、代价小。真实模块（几十 MB 未压缩）按 3:1 压缩估算 gz 约 +8–12 MiB，仍在容量内（§3）。

---

## 5. dtbo overlay 复刻：复用还是重编？

### 5.1 现役 dtbo 的结构（P0.5 已解析，本轮补充 fixup 细节）

| 项 | 值 |
|---|---|
| header（**大端**） | magic `0xD7B7AB1E`、total_size 88,556、header_size 32、entry_size 32、**entry_count 1**、page_size 2048、version 0 |
| entry[0] | size 88,492、offset 64、id 0、rev 0 |
| overlay FDT | 439 节点 / 1,416 属性 / **68 个 `/fragment@N`**，`model="BEGONIA"` |
| 目标引用方式 | 68 个 fragment **全部** `target = <0xffffffff>`（未解析 phandle），`target-path` 使用 **0** 次 |
| `__fixups__` | **50 个符号**，形如 `reserved_memory → ['/fragment@0:target:0']`、`pio → [ … 60+ 条引用 … ]` |
| 基座依赖 | dtbA/dtB/运行期 FDT 的 `__symbols__` 均 **339 条**；50 个 fixup 符号**全部可解析** |

合并结果（`analyze_overlay2.py`）：68/68 fragment 都能映射到运行期实际节点；overlay 属性有 712 条在运行期树中**逐字节相同**；`__overlay__`、`__fixups__` 在运行期树中归零、`__symbols__` 保留 339 条。

### 5.2 判定依据（谁能复用、条件是什么）

DTBO 的复用**不取决于内核版本**，取决于三件事：

1. **基座 DTB 是否导出相同的符号名**（`__fixups__` 需要按名字找 `__symbols__`）——这是**可脚本化门禁**：50 个符号必须全部命中新 DTB 的 `__symbols__`。
2. **目标节点路径/单元地址是否还在**（overlay 内嵌套节点要挂到 `i2c3@1100b000` 之类的具体节点上）。
3. **overlay 的属性与 binding 是否与新内核 driver 的 DT 解析一致**（例：`mediatek,vibrator`、`goodix,*`、`novatek,*` 这些 vendor 私有属性，5.15 的驱动是否还认）。

> 官方立场参考：[DTO 文档](https://source.android.com/docs/core/architecture/dto/implement)：*"Load .dtb from storage into memory. Load .dtbo from storage into memory. Overlay .dtb with .dtbo to be a merged DT."*，并明确 *"In Android 9, the bootloader must not modify the properties defined in the DTOs before passing the unified DTB to the kernel."* —— 本机 LK 的 `fdt_op.c` 行为与之相符（除 `loop.max_part` 这类非 DTO 属性被改写，P0.5 已记录）。

### 5.3 两种做法的风险对比

| 做法 | 步骤 | 风险 | 建议 |
|---|---|---|---|
| **A. 直接复用 4.14 的 dtbo（88,492 B 那一个）** | 原样放进 dtbo 分区（P2 才涉及写分区） | 若 5.15 重编的基座 DTB 丢了那 50 个符号中的任意一个 → bootloader 阶段 overlay 失败，日志会是 LK 的 `"boot image dtb_overlay fail"` / `"dconfig DT overlay failed, system may not bootable!"`，**内核根本起不来**（不是"驱动不工作"，是直接不启动） | 仅在门禁脚本 100% 通过时可用 |
| **B. 用同一套 MTK/begonia DTS 重新编译 overlay** | `cpp -nostdinc -I … | dtc -@ -I dts -O dtb -o begonia-overlay.dtbo`，再 `mkdtboimg create` | 需要 DTS 源可用（`sources/ref` 里有 4.19/4.14 的 DTS 可做起点）；重编后 ID/size 变化，需要同步 vbmeta 的 `dtbo` hash descriptor（若不重算 AVB，见 §6） | **推荐**：可把 overlay 的私有属性改写为新内核的 binding，同时保留 `__symbols__` |

**门禁脚本**（可直接放进 CI，已实现于 `analyze_overlay2.py`）：

```
对每个 fixup 符号 s ∈ dtbo.__fixups__：
    断言 s ∈ new_dtb.__symbols__（新 DTB 必须用 dtc -@ 编译，保留 symbols）
对每个 fragment：断言 target 解析到的节点路径在新 DTB 中存在
```

（本机现役数据：50 个符号全部通过、68/68 fragment 可解析 —— 这是"复用可行"的实测依据，**不是**猜测。）

---

## 6. AVB 处理：不重算 vs 重算

### 6.1 现状（P0.5 结论，本轮复核）

- boot.img 与 dtbo.img 都带 `AVBf` footer；**内嵌 vbmeta 算法 = NONE（未签名）**。
- 设备 `vbmeta` 分区（`sdc6`）算法 = SHA256_RSA4096，但 **`flags = 3`** = `HASHTREE_DISABLED | VERIFICATION_DISABLED`。
- boot 的 hash descriptor 与实际镜像 **MISMATCH**（`sha256(salt‖boot[0:21,297,152]) = 974250a3…` ≠ `d1922a04…`）却照常启动 ⇒ 验证被明确关闭；`/proc/cmdline` 里 `verifiedbootstate=orange`、`device_state=unlocked` 由此而来。

### 6.2 路径 A：**不重算 footer**（只替换镜像内容）

做法：生成的 `boot.img` 直接用 `mkbootimg` 产物（无 footer）+ 4 KiB 对齐 + 零填充到 67,108,864 B（或干脆只写 `original_image_size` 那么长）。

- ✅ 最简单；与"验证已关闭"的现状一致；`avbtool info_image` 会报 `Given image does not look like a vbmeta image.`（本意是"没有 footer"，不是错误）。
- ⚠️ 风险：一旦设备回锁 / 打开验证 / OTA 校验，**必然被拒**；另外某些 MTK 分支会在无 footer 时按"未签名"处理并降级 bootstate（本机已是 orange，无额外影响）。
- 适用：bring-up 阶段（当前阶段）。

### 6.3 路径 B：**重算 footer（alg NONE）**

```bash
cp boot.img boot_avb.img
python3 avbtool.py add_hash_footer \
  --image boot_avb.img \
  --partition_name boot --partition_size 67108864 \
  --algorithm NONE \
  --salt d0147e84546ac0a68b4987f7df74f860f3ab215081870ced6b9a1232253e1699 \
  --internal_release_string "avbtool 1.3.0"
```

空跑结果（`avb_and_id.log`）：

| 字段 | 现役 boot.img | 本流水线重算 |
|---|---|---|
| footer magic / 版本 | `AVBf` / 1.0 | `AVBf` / 1.0 |
| `original_image_size` | 21,460,992 | **21,460,992**（相同） |
| `vbmeta_offset` | 21,463,040 | **21,463,040**（相同） |
| `vbmeta_size` | 704 | 512 |
| 算法 | NONE | NONE |
| hash descriptor `image_size` | 21,297,152（**旧**） | 21,460,992（本次镜像真实长度） |
| hash descriptor `digest` | `d1922a04…`（与实际不符） | `898f574f…`（= `sha256(salt‖image[0:21,460,992])`，已手工复核一致） |

- 512 vs 704 的差：现役多两个 **property descriptor**（`com.android.build.boot.os_version='16'`、`…boot.fingerprint='Redmi/begonia/begonia:11/RP1A.200720.011/V12.5.8.0.RGGMIXM…'`），各约 96 B。要完全对齐可加 `--prop`。
- ✅ 好处：镜像自洽（digest 与内容匹配），未来若需要"临时开验证"可用；不改变"不签名"的事实。
- ⚠️ 风险：**仍然不是可信链**（alg NONE 意味着任何人不改 vbmeta 也能换 boot 内容）；真正的签名需要 RSA4096 + 私钥（不在本项目范围），且要同步设备 `vbmeta` 分区（**属于刷机动作，P2 另议**）。
- 附加：若改用重编 dtbo，必须同步更新设备 `vbmeta` 里的 `dtbo` hash descriptor（否则 `flags=0` 场景会失败）；当前 `flags=3` 不校验，但**不要**把"现在能过"当成"将来也能过"。

### 6.4 建议

**bring-up 阶段用路径 A（不重算）**，把精力放在内核能不能起来；**在生成"可交付镜像"时用路径 B**（自洽、可审计），并对 `vbmeta` 分区保持 `flags=3`。任何回锁/OTA 场景都需要独立任务与私钥，本轮明确不做。

---

## 7. 失败回退：不刷机前提下的最小诊断点

### 7.1 现役可用的"黑匣子"（全部来自设备 config 与 cmdline，已取证）

| 机制 | 证据 | 用法 |
|---|---|---|
| `ramoops` / pstore | cmdline 已注入 `ramoops.mem_address=0x4d010000 ramoops.mem_size=0xe0000`；config `CONFIG_PSTORE=y`、`CONFIG_PSTORE_RAM=y`、`CONFIG_PSTORE_CONSOLE=y` | 起不来时，**下一次**能起来的内核里 `cat /sys/fs/pstore/console-ramoops-0` |
| MTK ram_console | `CONFIG_MTK_RAM_CONSOLE=y`；LK 的 `/chosen` 里有 `ram_console`、`log_store` atags | LK/preloader 阶段的最后日志 |
| AEE/iPanic | `CONFIG_MTK_AEE_FEATURE=y`、`CONFIG_MTK_AEE_IPANIC=y` | 崩溃转储（`/data/aee_exp` 或 expdb 分区） |
| UART 控制台 | cmdline `console=tty0 console=ttyS0,921600n1`；`CONFIG_SERIAL_8250_CONSOLE=y` | 有串口时最直接；无串口时靠上面三项 |
| `earlycon` | 现役 cmdline **未**使用 | 建议 P1 镜像 cmdline **追加** `earlycon=uart8250,mmio32,0x11002000`（MT6785 UART 基址，**待核对**）—— 能在 console 初始化前打印 |
| selinux permissive | 现役 cmdline 已有 `androidboot.selinux=permissive` | bring-up 期间保留，避免 SELinux 挡住 first-stage |
| `init_fatal_reboot_target` | 现役 header cmdline = `recovery`；LK 注入的另一份 = `bootloader` | 明确失败时的落点；bring-up 建议设 `bootloader` 便于直接进 fastboot 重刷（**P2 动作**） |

### 7.2 "不刷机"能验证到哪一步（边界表）

| 验证项 | 能否离线完成 | 手段 |
|---|---|---|
| header 字段/几何完全正确 | ✅ 可以 | `mkbootimg` 重打包 + 本仓库 `parse*.py` 逐字段比对（已做，19/19） |
| gzip 内核可解压、Image 头合法 | ✅ 可以 | `zlib` 解压 + Image 头 `magic 0x644D5241`/`flags`/`image_size` 校验（已做） |
| DTB 合法性、overlay 可合并 | ✅ 可以 | `fdt` 解析 + fixup 门禁脚本（已做：68/68） |
| AVB footer 自洽 | ✅ 可以 | `avbtool info_image` + 手工 `sha256(salt‖img[0:image_size])`（已做，一致） |
| LK 能否解析该镜像 | ❌ 需真机 | LK 有 `invalid boot image version`/`boot image header magic error` 等错误路径；只有真机能给出判定 |
| 内核能否起来 | ❌ 需真机 | 只能靠 §7.1 的黑匣子事后取证 |

**注意**：`fastboot boot`（内存启动、不写分区）在本机是否可用**未知**（MTK LK 的 `fastboot boot` 支持并不普遍，**SPECULATION**）；且本项目安全边界禁止 `fastboot flash/boot`、禁止 `adb reboot`。所以"上机验证"必须由后续任务单独授权。

---

## 8. 本轮边界声明

1. **纯分析 + 本地空跑**：所有产物只在 `logs/bootchain/packaging/artifacts/`（Windows 侧 `D:\Project\REDMI\__wsl\bootchain\packaging\artifacts\`），**没有**生成任何"可刷机交付包"，**没有**执行 `fastboot`/`adb reboot`/任何分区写入。
2. 空跑用的内核与 ramdisk 是**现役 4.14 的负载**（取自只读镜像），不是 5.15 产物；5.15 落地后需按 §1 重跑一遍同样的脚本。
3. `Image` 尺寸、KMI/IEEE 支持面、模块签名流程属 P1 与 KMI 报告的范畴；本文只保证"打包这一层"可复现。

---

## 附录 A：脚本与日志清单（`logs/bootchain/packaging/`）

| 文件 | 作用 |
|---|---|
| `analyze_dtb_pair.py` / `.log` | 拆分 gzip/追尾 DTB、两份 DTB 逐属性比对、31 B 差额归因、overlay fixup 概览 |
| `analyze_overlay2.py` / `.log` | `__fixups__` 50 符号解析、fragment→运行期节点映射、dtbB/dtbA 判别证据 |
| `fetch_mkbootimg.sh` / `.log` | 拉 AOSP `mkbootimg`（`platform/system/tools/mkbootimg`）+ 设备 config 关键项 |
| `drynrun_repack.sh` / `dryrun_repack.log` | 拆分负载 → mkbootimg v2 空跑 → 19 字段逐项比对 → gzip 压缩率实测 |
| `variants.sh` / `.log` | dtbA vs dtbB vs 无 DTB vs v4 的对照实验（含 `id` 指纹） |
| `avb_and_id.sh` / `.log` | `id` 复现、`avbtool add_hash_footer --algorithm NONE` 空跑、容量扫描表 |
| `ramdisk_modules.sh` / `.log` | ramdisk 加 `/lib/modules` 骨架并重出镜像，测容量影响 |
| `init_strings.sh` / `.log` | 从现役 `init` 提取 `libmodprobe`/`modules.load` 字符串证据 |
| `mkbootimg-src/` | AOSP `mkbootimg`/`unpack_bootimg` 源码副本（含 `gki/` 子模块） |
| `artifacts/` | 已入库：`test_boot.img`(21,460,992 B)、`test_boot_modules.img`(21,471,232 B)、`MANIFEST.md`（含 sha256）。未入库：`test_boot_avb.img`(67,108,864 B) 与 `v_*.img` 留在工作目录 `D:\Project\REDMI\__wsl\bootchain\packaging\artifacts\`，可用 `avb_and_id.sh` / `variants.sh` 重跑生成；`work/`（`kernel.gz-dtb`、`ramdisk.gz`、`dtbA/B.dtb`）同为工作目录内产物 |

## 附录 B：待验证项

1. 5.15 `Image` 实际大小与 gzip 后大小（落地后量测，回填 §3.2）。
2. 5.15 `Image` 头的 `image_size`（含 bss）是否仍能塞进 130 MiB 窗口（§3.3）。
3. 5.15 基座 DTB 是否保留那 50 个 `__symbols__`（§5.3 门禁）。
4. MT6785 UART 的 `earlycon` 参数（`0x11002000` 为推测值）。
5. 真机冷启动行为（`init_fatal_reboot_target`、AVB flags、dtbo 合并顺序）。
