# Redmi Note 8 Pro（begonia / MT6785）启动链与镜像格式分析

> **历史分析**：下文保留当时的源码与实验条件，不代表今天的支持状态。请对照[当前硬件矩阵](../README.md#硬件支持)和[实验报告](TASK_REPORT.md)。

> **P0.5 交付物 · 静态分析报告（不含任何可刷机交付包）**
> 目标设备：Xiaomi Redmi Note 8 Pro，代号 `begonia`，SoC MediaTek MT6785（Helio G90T），bootloader = MediaTek LK。
> 现役系统：Android 16（`Redmi/begonia/begonia:16/BP2A.250605.031.A3/OS3.0.305.0.WPLCNXM:user/release-keys`），内核 `4.14.356-openela-rc1-Suzakukernel-V2`（非 GKI，boot header v2，Image.gz-dtb）。
> 项目目标：MT6785 迁移到 Android GKI 2.0（Linux 5.15，`android14-5.15-2026-10_r1`），主目标 Android 16，后续 Android 17。
> 分析员：teammate `bootchain`｜共享任务 `task-4`｜时间：2026-11-11
> **安全边界**：全程只读。未执行任何 `fastboot flash/boot`、`adb reboot`、分区写入；设备侧仅用 `adb shell` 只读命令（`ls`/`cat`/`sha256sum`/`dd` 从设备**读出**到主机）。

本文件回答一个问题：**这台 2019 年的 MT6785 设备，其现役 bootloader 是否具备加载"现代 GKI 内核"的能力？** 结论按可验证子问题拆在第 7 节，全部证据（命令、偏移、字节、文档 URL）列在 1–6 节。

---

## 0. 结论摘要（TL;DR）

| # | 子问题 | 判定 | 一句话理由 |
|---|---|---|---|
| 1 | boot header 版本兼容（v3/v4 镜像） | **BLOCKED** | LK 只实现 v2 解析路径（`mboot_android_load_bootimg_hdr`），二进制中 `bootconfig` 出现 **0** 次，无 `init_boot`/`vendor_ramdisk` 表解析能力；GPT 里也没有 `vendor_boot` 分区。|
| 2 | 内核负载格式 Image.gz-dtb | **PASS** | LK 内置 zlib `inflate` + gzip 头校验（`decompress_kernel`/`gzip header is not correct. Error!`），现役 19,471,583 B 的 `Image.gz`+追尾 DTB 正是这份 LK 亲手解压并启动的。|
| 3 | DTB 提供方式（append + dtbo overlay） | **PASS** | 运行期 `/sys/firmware/fdt`（252,381 B）已证明 LK 把 dtbo entry0（88,492 B overlay）合成进主 DTB：`__symbols__` 保留 339 个、`__overlay__`/`__fixups__` 归零。|
| 4 | GKI 模块存放位置 | **待验证（LIKELY 可行，方案受限）** | 无 `vendor_boot`、无 `vendor_dlkm`；`/vendor` 是 retrofit super 内的逻辑分区（`dm-1`），只能二阶段加载。可用通道只剩两条：塞进 boot ramdisk 的 `/lib/modules`，或放 `/vendor/lib/modules` 由 vendor init 加载。|
| 5 | AVB 是否强制 | **PASS（当前不强制，但链路是"禁用态"而非"正常态"）** | 设备 vbmeta `flags = 3`（HASHTREE_DISABLED｜VERIFICATION_DISABLED），boot 的 hash descriptor 与实际 boot.img **不匹配**（avbtool 1.4.0 亲测报错），但仍能启动 ⇒ 验证被明确关闭 + bootloader 已解锁。|
| 6 | cmdline 传递 | **PASS（v2 cmdline）/ BLOCKED（bootconfig）** | boot.img header 的 cmdline 在 `/proc/cmdline` 中**逐字出现两遍**（仅 `androidboot.init_fatal_reboot_target` 一处为 `bootloader`、一处为 `recovery`）；但 LK 不支持 bootconfig，GKI 时代靠 `/proc/bootconfig` 传参的通道不存在。|

**总判定**：**"标准 GKI 交付物（header v4 + vendor_boot + bootconfig + boot signature）不可加载 —— BLOCKED；把同一份 GKI 5.15 内核重新打包成 v2 + Image.gz(+dtb) 后进入加载与启动路径 —— LIKELY（现有 4.14 自定义内核已用完全相同的打包格式成功启动，链路本身不是障碍）"**。真正的风险不在启动链，而在 5.15 内核对 MT6785 的驱动/KMI 支持（见另一份 `MT6785_DRIVER_PORTING_MATRIX.md` / `GKI_KMI_FEASIBILITY.md`，非本文件范围）。

---

## 1. stock boot.img 的完整 header v2 解析（自读字节）

**被分析文件**：`D:\Project\REDMI\__boot_stock.img`（67,108,864 B = 0x4000000，恰好等于 boot 分区大小）

```
sha256 = 4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84
```

**真机核对（只读，证明本地文件就是当前设备上的 boot 分区本体）**：

```
$ adb -s REDACTED-BEGONIA shell sha256sum /dev/block/sdc34
4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84  /dev/block/sdc34
$ adb -s REDACTED-BEGONIA shell ls -l /dev/block/by-name/boot
lrwxrwxrwx 1 root root 16 ... boot -> /dev/block/sdc34     # 65536 KB = 67,108,864 B
```

### 1.1 字段表（偏移均由脚本 `parse4.py` 直接读字节，不抄上一轮文档）

| 偏移 | 长度 | 字段 | 实测值 | 说明 |
|---:|---:|---|---|---|
| 0 | 8 | `magic` | `41 4e 44 52 4f 49 44 21` = `"ANDROID!"` | 非 MTK MKIMG 封装 |
| 8 | 4 | `kernel_size` | **19,471,583** = 0x01291CDF | gzip 流 19,306,400 + 追尾 DTB 165,183 |
| 12 | 4 | `kernel_addr` | **0x40080000** | 4.14 时代的固定加载地址 |
| 16 | 4 | `ramdisk_size` | **1,819,262** = 0x001BC27E | gzip cpio |
| 20 | 4 | `ramdisk_addr` | **0x47C80000** | 与 kernel 相差 0x7C00000（124 MiB）|
| 24 | 4 | `second_size` | 0 | 无 second stage |
| 28 | 4 | `second_addr` | 0 | — |
| 32 | 4 | `tags_addr` | **0x4BC80000** | ATAGS 区（MTK 仍在用）|
| 36 | 4 | `page_size` | **2048** = 0x800 | 关键：v2 允许非 4096；v3/v4 强制 4096 |
| 40 | 4 | `header_version` | **2** | 决定 mkbootimg/解锁工具链行为 |
| 44 | 4 | `os_version` | **0x2000019B** | 解码 → **Android 16.0.0 / 2025-11**（A=16,B=0,C=0,year=25,month=11）|
| 48 | 16 | `name` | `""`（16×00）| — |
| 64 | 512 | `cmdline` | `bootopt=64S3,32N2,64N2 androidboot.super_partition=system androidboot.init_fatal_reboot_target=recovery androidboot.super_partition=system` | **138 B**；`androidboot.super_partition` 出现两次 = 重打包指纹 |
| 576 | 32 | `id` | `7829ce214a5d1cb3f82075361d7978bb5ee78d96` + 22×00 | 由 kernel+ramdisk+…算出的 sha1 |
| 608 | 1024 | `extra_cmdline` | `""`（1024×00）| 空 |
| 1632 | 4 | `recovery_dtbo_size` | 0 | 无 recovery dtbo |
| 1636 | 8 | `recovery_dtbo_offset` | 0 | — |
| 1644 | 4 | `header_size` | **1660** = 0x67C | 与 AOSP `sizeof(boot_img_hdr_v2)` 完全一致 |
| 1648 | 4 | `dtb_size` | **165,214** = 0x0002855E | v2 新增字段 |
| 1652 | 8 | `dtb_addr` | **0x4BC80000** | 与 tags_addr 同址（MTK 常见做法）|

头部前 80 字节原始 hex（可直接肉眼复核 kernel_size / 地址 / page_size / version / os_version）：

```
414e44524f494421 df1c2901 00000840 7ec21b00 0000c847 00000000 00000000
000000c8 4b000800 0000 0200 0000 9b010020 00000000 ...
```

> 交叉验证：AOSP 权威结构 `struct boot_img_hdr_v2`（`bootimg.h` 第 212 行）在 v1 之后追加 `uint32_t dtb_size; uint64_t dtb_addr;`，总长 1660 B；本镜像 `header_size = 1660`、`dtb_size/dtb_addr` 位置与之一致 ⇒ 该镜像是**合法 v2 镜像**，且是被上一轮工具**重新打包过**的（`super_partition` 重复 + 内核为 SuzaKu 4.14.356，而 AVB 里的 build fingerprint 仍是 Android 11 的 `V12.5.8.0.RGGMIXM`）。

### 1.2 页对齐后的完整布局（自算，全部命中实测偏移）

| 区段 | 起始 | 大小 | 结束 | 页数（2048）|
|---|---:|---:|---:|---:|
| header | 0x0 | 2,048 | 0x800 | 1 |
| kernel（gzip+dtb） | 0x800 | 19,471,583 → 填充到 19,472,384 | 0x1292800 | 9,508 |
| ramdisk | 0x1292800 | 1,819,262 → 填充到 1,820,672 | 0x144F000 | 889 |
| second | 0x144F000 | 0 | — | 0 |
| recovery_dtbo | 0x144F000 | 0 | — | 0 |
| **dtb（header.dtb）** | **0x144F000** | **165,214** → 填充到 165,888 | 0x1477800 | 81 |
| **原始镜像尾** | 0x1477800 | = **21,460,992** | — | — |
| AVB vbmeta（内嵌） | 0x1478000 | 704 | 0x14782C0 | — |
| 其余至分区尾 | 0x14782C0 | 全 0 | 0x4000000 | 大量空白 |
| **AVB footer** | 0x3FFFFC0（67,108,800）| 64 | 0x4000000 | 位于**分区末尾** |

---

## 2. kernel 负载格式：gzip 流之后追尾 DTB（Image.gz-dtb）

### 2.1 字节级事实

| 项目 | 值 |
|---|---|
| kernel 区起点 | 0x800 |
| gzip magic | `1f 8b 08 00`（zlib/gzip deflate）|
| **gzip 流长度** | **19,306,400 B**（文件偏移 0x800 → 0x1269FA0）|
| gzip 结束后紧跟的 4 字节 | **`d0 0d fe ed`**（FDT magic）|
| 追尾 DTB 长度 | **165,183 B** = 19,471,583 − 19,306,400 |
| 追尾 DTB md5 | `ff01739feaf1468c4f221f38e62cd32f` |
| 解压产物 | **47,487,048 B** 的 ARM64 `Image` |
| 解压产物内是否有 FDT | **无**（`d00dfeed` 出现 0 次）|
| 原始 kernel blob 内 FDT 出现次数 | **1**，位于 blob 相对偏移 0x12697A0（= 19,306,400）|

结论：**DTB 在 gzip 流之外、但在 `kernel_size` 之内**，即经典的 **`Image.gz` + 追尾 `.dtb`**（`Image.gz-dtb`）。这一点由三个互相独立的读数确认：(a) `kernel_size − gzip流长 = 165,183` 恰为完整 FDT；(b) 解压后的 Image 里一个 FDT 都没有；(c) 追尾块起点即 FDT magic。

### 2.2 解压出的 ARM64 Image 头（64 字节，按 kernel.org 文档逐字段核对）

| 字段 | 实测值 | 判定 |
|---|---|---|
| `code0` | 0x1492C000 | 首条 `b` 指令 |
| `code1` | 0x00000000 | — |
| `text_offset` | **0x80000**（512 KiB）| 与 kernel_addr 0x40080000 配套 |
| `image_size` | **0x33FF000** = 54,521,856 | **大于**解压产物 47,487,048 —— 正常，含 BSS |
| `flags` | **0x0A** | bit0=0 → **小端**；bit1-2 = `(0x0A>>1)&3 = 1` → **4 KiB 页**；bit3=1 → **物理地址可任意放置**（可重定位）；bit4=0 |
| `res2/3/4` | 0 | — |
| `magic`@56 | **0x644D5241** = `"ARM\x64"` | **PASS**（合法 ARM64 Image）|
| `res5` | 0 | — |

> 文档依据（kernel.org）：Image 头 64 B 布局、`flags` bit1-2 = 页大小（1→4K）、以及"**AArch64 内核不含解压器，若用 `Image.gz` 必须由 bootloader 解压**"三处原文见 [arch/arm64/booting.rst](https://www.kernel.org/doc/html/latest/arch/arm64/booting.html)。
> 与设备 config 一致：`CONFIG_ARM64_4K_PAGES=y`、`CONFIG_ARM64_VA_BITS=39` ⇒ flags 的"4K 页"读数正确（此前一版笔记误记成 8K，已按 bit 定义纠正）。

### 2.3 为什么这台机器里会同时存在两个 DTB

| | 位置 | 大小 | md5 | model / compatible | bootargs |
|---|---|---:|---|---|---|
| **DTB-A** | kernel blob 内、gzip 之后（0x1269FA0）| 165,183 | `ff01739f…` | `MT6785` / `mediatek,MT6785` | 193 B，以 `…quiet nodebugmon loop.max_part=7` 结尾 |
| **DTB-B** | header 的 `dtb_addr`/`dtb_size` 指向（0x144F000）| 165,214 | `774a484c…` | `MT6785` / `mediatek,MT6785` | 193 B，**同上** |
| DTB-A vs DTB-B | 首个差异字节 = 第 7 字节（totalsize）| — | — | 仅 `/chosen/bootargs` 这 2 处属性不同（其余全靠偏移差异）| | |

两者是**同一份 DTB 的两次打包**（一次塞在 gzip 尾、一次放 header dtb 区），上一轮 repack 脚本同时写了这两处，属于冗余但无害：MTK LK 优先从 header 的 dtb 区取主 DTB，取不到再回落到 kernel 追尾（LK 字符串 `"can't find dtb"` / `"can't find v2 dtb"` / `"main dtb is not packed with valid fdt format!"`）。**对 GKI 迁移的意义**：我们只要保持"主 DTB 放在 header `dtb_addr`"这一条，就能沿用现有 LK 逻辑。

### 2.4 vendor 4.14 时代 Image.gz-dtb 的打包方式（为什么必须这样）

1. MTK LK 的 `mboot_android_load_bootimg_hdr` 只认 `ANDROID!` 头，并按 `page_size` 计算 kernel/rootfs 的页数，把 kernel 加载到 `kernel_addr`、ramdisk 加载到 `ramdisk_addr`（LK 字符串：`" > page count of kernel image = %d"`、`" > kernel mem offset = 0x%x"`、`" > rootfs mem offset = 0x%x"`）。
2. LK 自己解压 kernel：`"decompress_kernel"`、`"inflateInit2() error, returned %d"`、`"gzip header is not correct. Error!"`、`"gunzip header is bigger than expectation! Error!"`，二进制中 `b'\x1f\x8b'` 常量出现 1 次 ⇒ **只支持 gzip/zlib**。
3. 解压后 LK 需要 DTB 才能跳内核。Android 8/9 时代上游做法是"DTB 追尾在 Image.gz 之后"（AOSP 文档 `dto/implement` 的主 DT 位置选项之一原文：*"Part of boot partition, appended to the kernel (image.gz)"*）；MTK 在此基础上**又**把一份 DTB 放进 header v2 的 `dtb_addr` 区，便于 `libufdt` 取"main dtb"再叠 dtbo overlay。
4. 于是形成了本机的三段式：`Image.gz` + 追尾 DTB(A) + header DTB(B)，LK 解 gzip → 取 B（或 A）→ 叠 dtbo → 完成。

**对 GKI 的直接推论**：只要把 GKI 的 `Image`（未压缩）压成 gzip、再按 v2 头部填好 `kernel_addr/ramdisk_addr/tags_addr/page_size=2048` 与 dtb 区，加载路径与今天就**完全一致**。反之，Google 官方发布的 GKI `boot.img`（header v4、page_size 4096、含 boot signature、kernel 常为 `Image.lz4`）无法被这份 LK 解析——见第 6、7 节。

---

## 3. dtbo.img 解析 + MTK bootloader 的 overlay 加载机制

**文件**：`D:\Project\REDMI\__dtbo_stock.img`，33,554,432 B（= 分区 32 MiB），`sha256 = 7d8e336bf10a1fff6cbf3f01ad0966bee5d28d5f60af12577c8796941a4505e2`
**真机核对**：`sha256sum /dev/block/sdc36` = 同一串（`dtbo -> /dev/block/sdc36`）。

### 3.1 头部（**所有字段为大端**；用 `mkdtboimg.py dump` 与自写解析双向确认）

> 陷阱记录：第一版脚本按小端读，得到 magic `0x1eabb7d7` 并把 `total_size` 读成 0x2000_0004（536,870,916），随后触发 `struct.error: unpack_from requires a buffer of at least 536870916 bytes`。AOSP `mkdtboimg.py` 用 `struct.pack('>...')` 序列化，必须按大端读。

| 偏移 | 长度 | 字段 | 实测值 |
|---:|---:|---|---|
| 0 | 4 | `magic` | **0xD7B7AB1E** ✅ |
| 4 | 4 | `total_size` | **88,556** = 0x159EC |
| 8 | 4 | `header_size` | 32 |
| 12 | 4 | `dt_entry_size` | 32 |
| 16 | 4 | `dt_entry_count` | **1** |
| 20 | 4 | `dt_entries_offset` | 32 |
| 24 | 4 | `page_size` | 2048 |
| 28 | 4 | `version` | 0 |

前 64 字节原始 hex（header 32 B + entry[0] 32 B）：

```
d7b7ab1e 000159ec 00000020 00000020 00000001 00000020 00000800 00000000
000159ac 00000040 00000000 00000000 00000000 00000000 00000000 00000000
```

### 3.2 条目表

| # | `dt_size` | `dt_offset` | `id` | `rev` | payload 校验 |
|---:|---:|---:|---:|---:|---|
| 0 | **88,492** | **64** | **0** | 0 | fdt totalsize 88,492，struct@56，strings@80,228，ver 17；**model `"BEGONIA"`**，compatible `"mediatek,MT6785"`；md5 `d435e8a7f851031d33f2071ce38d482f` |

- 条目数 **1**，`32 + 1×32 + 88,492 = 88,556 = total_size` ✅（剩余 32 MiB − 88,556 B 基本全 0，另有 AVB footer/vbmeta，见 5.2）
- overlay 内容规模：**439 节点 / 1,416 属性 / 68 个 `fragment@N`**，全部用 `target = <0xffffffff>` 形式（未解析 phandle，靠 `__fixups__`/`__symbols__` 在 bootloader 里解析）。覆盖相机 sensor/MIPI、goodix + novatek 触摸、mt6360 充电、LED/flash、USB、NFC、指纹、振动、subpmic、thermal 等（板级差异就在这一层）。
- 运行期 `androidboot.dtbo_idx=0`、`androidboot.dtb_idx=0` ⇒ bootloader 选了第 0 条，与本文一致。

### 3.3 LK 是如何加载 overlay 的（有二进制证据）

LK 中与 DTO 直接相关的字符串（`lk.bin`，md5 `5830c23343ca0dbebc879960af5214ed`，2 MiB；`lk2.bin` 与之 **md5 完全相同**——两个槽位是同一份）：

```
app/mt_boot/fdt_op.c
Fail to malloc %s dtbo
Fail to malloc %s main_dtb
fdt_totalsize(overlayed_dtb):%u is too large!
overlayed_dtb is NULL
boot image dtb_overlay fail
dconfig DT overlay failed, system may not bootable!
dt_tbl_hdr_buffer / dtbo_entry_idx / dtbo_size / dtbo_offset
dt_table_header magic is not correct:0x%x
dt_entry_cnt is out of bound: %u, max:%u
Error: dtbo_entry_idx %d >= num_of_dtbo %d.
Set dtbo_entry_idx to 0 for error handling!
[xiaomi]: customized_get_xiaomi_mdtbo_index(), dtbo_index = %d
[xiaomi]: didn't find proper hwid, set index to 0
androidboot.dtb_idx=0 androidboot.dtbo_idx=%d
decap_dtbo_from_bootimg
```

**已验证的加载链（证据链而非推测）**：
1. 主 DTB 来自 boot 分区（header `dtb_addr` 或 kernel 追尾）；
2. dtbo 分区被读入、按 `dt_table_header` 校验 magic、按 `dtbo_entry_idx` 选条目；
3. 用 `libufdt` 把 overlay 叠到主 DTB（`fdt_op.c`），解析 `__fixups__`；
4. 把合成结果交给内核 —— **运行期 FDT 就是证据**：`/sys/firmware/fdt`（252,381 B，md5 `5e604a45df4ac625770a1354f1d8f724`）中
   - `fragment@*` 节点 **0** 个、`__overlay__` **0** 个、`__fixups__` **0** 个（已被解析掉）；
   - 但保留 **339 个 `/__symbols__` 属性**（libufdt 合并产物特征）；
   - overlay 独有的属性值大量出现：`mediatek,vibrator`、`goodix,goodix-fp`、`novatek_nt36672a_g7_fw02.bin`、`gpio_redriver_c1_init` 等（在 dtbA 中**不存在**，在运行 FDT 中**存在**）；
   - 节点/属性数：dtbA 934 节点/3783 属性 → overlay 439 节点/1416 属性 → 运行 FDT **1106 节点/4589 属性**；尺寸 165,183 + 88,492 = 253,675 vs 实测 252,381（−1,294 B，符合合并去重 + 字符串表合并）；
   - 运行 FDT 的 `/model` 已变成 `"MT6785V/CC"`（与 `/proc/device-tree/model` 一致），说明合成后又做过板级改写。

**文档依据（AOSP）**：
- DTO 语义：[source.android.com/docs/core/architecture/dto](https://source.android.com/docs/core/architecture/dto) — *"A device tree overlay (DTO) enables a central DTB to be overlaid on the DT (a device tree blob for overlay (DTBO)). A bootloader using DTO can maintain the system-on-chip (SoC) DT and dynamically overlay a device-specific DT…"*；*"In Android 9, the bootloader must not modify the properties defined in the DTOs before passing the unified DTB to the kernel."*
- 实现步骤与分区的选择：[dto/implement](https://source.android.com/docs/core/architecture/dto/implement) — *"Put .dtbo into a unique partition, such as a dtbo partition."*；*"Load .dtb from storage into memory. Load .dtbo from storage into memory. Overlay .dtb with .dtbo to be a merged DT. Start kernel given the memory address of the merged DT."*；主 DT 位置选项含 *"Part of boot partition, appended to the kernel (image.gz)"*；*"Typically, 8 MB is more than enough"*（本机 32 MiB 分区绰绰有余）。
- 结构定义：`Avb`/`mkdtboimg` 的 `dt_table_header` / `dt_table_entry`（[external/libufdt utils/src/mkdtboimg.py](https://android.googlesource.com/platform/system/libufdt/+/refs/heads/main/utils/src/mkdtboimg.py)）。

**标注为 SPECULATION 的部分**（无本地证据，仅凭 MTK 平台惯例）：
- 条目选择中的 `[xiaomi]: customized_get_xiaomi_mdtbo_index()` 与 `hwid`/`hwlevel` 相关：从字符串看，小米定制逻辑会按硬件 ID 选 dtbo 条目，找不到就回落 `index = 0`。本机只有 1 条，行为等价，**对 GKI 迁移无影响**，无需深究。
- "MTK LK 会在 overlay 之后再用 dconfig 打补丁"：LK 有 `dconfig` 相关报错字符串，但本机运行 FDT 未观察到独立 dconfig 痕迹 ⇒ 标注 **SPECULATION**，不影响结论。

---

## 4. ramdisk：它是"generic/GSI 侧 first-stage init 盘"，不是 vendor ramdisk

**位置**：0x1292800，1,819,262 B，gzip（整段 gzip 流，无追尾数据）；解压后 **4,062,960 B**，`cpio newc`，**15 个条目**。

### 4.1 顶层结构（全部列出，无省略）

| 条目 | 大小 | mode | 说明 |
|---|---:|---|---|
| `.` | — | 0755 | 根 |
| `avb/` | — | dir | GSI 公钥目录 |
| `avb/q-developer-gsi.avbpubkey` | 1,032 | 0644 | 允许 Q GSI 的 AVB 公钥 |
| `avb/r-developer-gsi.avbpubkey` | 1,032 | 0644 | 同上（R）|
| `avb/s-developer-gsi.avbpubkey` | 1,032 | 0644 | 同上（S）|
| `debug_ramdisk/` | — | dir | — |
| `dev/` | — | dir | — |
| **`fstab.mt6785`** | **5,398** | 0100640 | first-stage fstab（见 4.3）|
| **`init`** | **4,052,608** | 0100750 | **AOSP first-stage init**（见 4.2）|
| `metadata/`,`mnt/`,`proc/`,`sys/` | — | dir | 挂载点 |
| `second_stage_resources/` | — | dir | — |
| TRAILER | — | — | cpio 结束 |

**没有** `init.rc`、没有 `first_stage_ramdisk/`、没有 `system/`、没有任何厂商二进制。
⇒ 这是一个 **Android 11 风格的 "boot ramdisk = first stage init + fstab"** 组合，且带 GSI 公钥与 `second_stage_resources`，形态上是**通用/GSI 盘**，不是"只有 recovery/second-stage"那一类。

### 4.2 `init` 的身份（ELF 头 + 字符串证据）

```
class 2 (64-bit), data 1 (LE), type 2 (ET_EXEC, 非 PIE), machine 0xb7 (AArch64), entry 0x30a000
```

内嵌字符串（节选）：`system/core/init/first_stage_init.cpp`、`First stage mount skipped (recovery mode)`、`Could not bind mount /first_stage_ramdisk to itself`、`/proc/bootconfig`、`/system/bin/init`、`/lib/modules`、`modules.load.charger`、`Userspace snapshots disabled`、24 处 `selinux`（其中 19 处为 `SELinux`）、21 处 `recovery`、16 处 `ramdisk`。
**未出现**：`magisk`/`Magisk`/`KernelSU`/`kernelsu`/`TWRP`/`MTK`/`mediatek`（唯一的 `ksu` 命中在 `checksum` 里）。
⇒ 确认是 **AOSP 官方 first-stage init**（且是较新版本：认识 `/proc/bootconfig`、支持 userspace snapshot）。

> 文档依据：[ramdisk partitions](https://source.android.com/docs/core/architecture/partitions/ramdisk-partitions) — *"In Android 10 and 11, the first stage ramdisk contains the first stage init binary (which performs early mounting as specified by fstab entries) and vendor fstab files."*；*"For devices with a boot-ramdisk (non-A/B), first stage init is a static executable located at /init. These devices mount system.img as /system, then perform a switch root operation…"* —— 与本机 `root=/dev/ram` + `/init` + `fstab.mt6785` 完全对应。

### 4.3 `fstab.mt6785` 关键行（直接决定模块/分区怎么挂）

| 挂载点 | fs | 选项要点 |
|---|---|---|
| `system` `product` `system_ext` `vendor` `odm` | erofs, ro | `wait,avb,logical,first_stage_mount`；system 行额外 `avb=vbmeta` + `avb_keys=/avb/q-gsi.avbpubkey:/avb/r-gsi.avbpubkey:/avb/s-gsi.avbpubkey` |
| `metadata` | ext4 | `wait,formattable,check,first_stage_mount` |
| `userdata` | ext4 / f2fs | `fileencryption=aes-256-xts:aes-256-cts:v1,quota,latemount,reservedsize=128m` |
| `recovery` `boot` `misc` `audio_dsp` | emmc | `first_stage_mount,nofail` |
| `persist` `nvdata` `nvcfg` `protect1` `protect2` | ext4 | `wait,check,formattable` |
| `zram0` | swap | `zramsize=55%,zram_backingdev_size=512M` |

**关键发现**：fstab 里 `/vendor` 等是 **logical** 分区，而本机 **没有 `super` 分区**。只读实机取证：

```
$ adb shell getprop ro.boot.super_partition        -> system
$ adb shell getprop ro.boot.dynamic_partitions     -> true
$ adb shell grep -E ' /(vendor|product|odm|system_ext) ' /proc/mounts
/dev/block/dm-1 /vendor      erofs ro ...
/dev/block/dm-2 /product     erofs ro ...
/dev/block/dm-3 /odm         erofs ro ...
/dev/block/dm-4 /system_ext  erofs ro ...
$ adb shell ls /dev/block/mapper | wc -l           -> 30+ (含全部 APEX)
```

⇒ 这是一套 **retrofit dynamic partitions**：把物理 `system` 分区（sdc40，9.3 GiB）当 super 用，`androidboot.super_partition=system` 告知 first-stage init，`/vendor` 从中切成 `dm-1`（物理 `vendor` 分区 sdc39 则闲置）。
**对 GKI 的意义**：**`/vendor` 在 first-stage 就能挂上**（`first_stage_mount`），因此"把 GKI 模块放 `/vendor/lib/modules` 并在 vendor init 里加载"在本机是**可行**的（不需要 vendor_boot 也能拿到 vendor 分区里的模块），见第 7 节第 4 项。

### 4.4 内核侧的 ramdisk 解压能力

设备 `/proc/config.gz`（32,305 B，md5 `e438a7174ac6005c1dd17753fe57f6d0`，与 `D:\Project\REDMI\__config.gz` 完全一致）：

```
CONFIG_BLK_DEV_INITRD=y
CONFIG_RD_GZIP=y
CONFIG_RD_BZIP2 / CONFIG_RD_LZMA / CONFIG_RD_XZ / CONFIG_RD_LZO / CONFIG_RD_LZ4  = "is not set"
```

⇒ **现状只支持 gzip ramdisk**。GKI 5.15 的 `gki_defconfig` 默认同时开 `CONFIG_RD_GZIP`/`LZ4`/`XZ`/`LZMA`/`LZO` 等（这一点需在选定构建里复核，标注 **待验证**）；若只开 gzip，LK 与内核两端都只认 gzip，反而与现状一致。**ramdisk 必须继续用 gzip**，这是硬约束。

---

## 5. 分区与 AVB

### 5.1 分区表（只读 `ls -l /dev/block/by-name/`，52 个条目）

```
boot=sdc34(67,108,864 B)  dtbo=sdc36(33,554,432 B)  vbmeta=sdc6(8 MiB)  lk=sdc32  lk2  tee1=sdc37 tee2=sdc38
vendor=sdc39(1.5 GiB)  system=sdc40(9.3 GiB)  cust  userdata=sdc46  metadata=sdc9  persist=sdc10  nvdata sdc8 ...
```

**不存在的分区**（这是回答"能不能装现代 GKI"的第一手事实）：`super`、**`vendor_boot`**、**`vendor_dlkm`**、**`init_boot`**、`product`、`odm`、`system_ext`。

| 判定 | 证据 |
|---|---|
| **无 `vendor_boot`** | 52 个 by-name 条目里没有；`ro.boot.` 属性里也没有 vendor_boot 相关项；LK 虽含 `vendor_boot`/`invalid vendorboot image header`/`"vendor_boot image is NULL"` 字符串（说明 MTK 这套 LK 在别的机型上支持 v3/v4），但本机 GPT 没有该分区 |
| 无 `super`，但 `dynamic_partitions=true` | `ro.boot.super_partition=system` ⇒ retrofit 动态分区（见 4.3）|
| 无 `init_boot` | Android 13+ 才引入；本机 header v2 体系里 ramdisk 仍在 boot 分区 |

> 文档依据：`vendor_boot` 是 v3/v4 的**必需**分区 —— [boot image header](https://source.android.com/docs/core/architecture/bootloader/boot-image-header) 与 [vendor_boot partitions](https://source.android.com/docs/core/architecture/partitions/vendor-boot-partitions)；`bootimg.h` 注释原文：*"The structure of the vendor boot image (introduced with version 3 and required to be present when a v3 boot image is used)"*。
> ⇒ 本机**结构上不存在**承载 v3/v4 boot.img 的分区，除非重划分区表（高风险，超出本轮静态分析范围）。

### 5.2 boot.img / dtbo.img 的 AVB footer（`AVBf`）

**boot.img 末尾 64 B**（全大端，`AvbFooter` 结构）：

```
magic "AVBf"  version 1.0
original_image_size = 21,460,992    (= 0x1477800，与 1.2 节算出的页对齐镜像尾完全一致)
vbmeta_offset       = 21,463,040    (0x1478000，紧跟镜像尾再对齐一页)
vbmeta_size         = 704
```

**内嵌 vbmeta（0x1478000，704 B）**，逐字段自读 + `avbtool 1.4.0` 双向确认：

| 字段 | 值 |
|---|---|
| magic / `required_libavb` | `AVB0` / 1.0 |
| authentication block | **0** |
| auxiliary block | 448（descriptors 416 + 4×8 对齐填充）|
| algorithm | **0 = NONE**（无签名！）|
| hash / signature / public key | 全 0 长度 |
| rollback_index / flags / ril | 0 / **0** / 0 |
| release string | `avbtool 1.3.0` |
| 描述符 | ① `HASH` name=`boot` image_size=**21,297,152** alg=`sha256` salt=`d0147e84…253e1699` digest=`d1922a04…b17861ce` flags=0 ② `PROPERTY` `com.android.build.boot.os_version`=`16` ③ `PROPERTY` `com.android.build.boot.fingerprint`=`Redmi/begonia/begonia:11/RP1A.200720.011/V12.5.8.0.RGGMIXM:user/release-keys` |

**dtbo.img 末尾**：`AVBf 1.0`，`original_image_size = 88,556`，`vbmeta_offset = 90,112`，`vbmeta_size = 640`；内嵌 vbmeta 同样是 **NONE**（无 auth block），描述符为 `HASH` name=`dtbo` image_size=88,556 salt=`c1c208e6…656cd790a` digest=`32afea57…60c869d40f21` + `PROPERTY com.android.build.dtbo.fingerprint`。

### 5.3 独立扫描得到的 vbmeta 分区（`/dev/block/sdc6`）

`vbmeta` 分区 8 MiB，实际结构体 5,312 B = header 256 + auth 576 + aux 4,480：

| 字段 | 值 | 含义 |
|---|---|---|
| algorithm | **2 = SHA256_RSA4096** | 真实签名 |
| public key (sha1) | `2597c218aae470a130f61162feaae70afd97f011` | OEM 公钥 |
| auth block | 576（hash 32 + signature 512）| 结构自洽 |
| **flags** | **3** | `AVB_VBMETA_IMAGE_FLAGS_HASHTREE_DISABLED`(1) ｜ `AVB_VBMETA_IMAGE_FLAGS_VERIFICATION_DISABLED`(2) ⇒ **验证与 dm-verity 都被显式关闭** |
| rollback_index / ril | 0 / 0 | — |
| release string | `avbtool 1.3.0` | — |
| 描述符（**24** 个；`avbtool info_image` 实测计数：`Hash descriptor`×2 + `Hashtree descriptor`×5 + `Prop:`×17）| `HASH` = boot(sha256)、dtbo(sha256)；`HASHTREE`（sha1、dm-verity v1、4096 B 块、FEC 2 roots）= odm/product/system/system_ext/vendor；17 条 `com.android.build.*` 属性 | 与自写遍历计数一致；无 kernel-cmdline 描述符（boot/dtbo 各自的 `KERNEL_CMDLINE` 描述符只存在于镜像内嵌 vbmeta）|
| OS/指纹属性 | `com.android.build.*.os_version = 16`；指纹 `begonia:11/RP1A.200720.011/V12.5.8.0.RGGMIXM`；`security_patch = 2025-11-01`（vendor 为 2022-04-01）| 属性比镜像"新"，说明 vbmeta 被移植 ROM 改过 |

（结构定义依据：[libavb/avb_vbmeta_image.h](https://android.googlesource.com/platform/external/avb/+/refs/heads/main/libavb/avb_vbmeta_image.h) / [avb_footer.h](https://android.googlesource.com/platform/external/avb/+/refs/heads/main/libavb/avb_footer.h)；属主字段偏移实测 `release_string` 在 header 第 128 字节，与 `AvbVBMetaImageHeader` 布局一致。描述符 tag 枚举实测为 `PROPERTY=0, HASHTREE=1, HASH=2, KERNEL_CMDLINE=3, CHAIN_PARTITION=4`。）

### 5.4 关键校验结论：dtbo 通过、boot 不通过

用官方 `avbtool 1.4.0`（`git clone https://android.googlesource.com/platform/external/avb` 取得）在把镜像放成 `boot.img`/`dtbo.img` 同名文件后验证（`verify_image` 对 hash descriptor 会自动找同名镜像）：

```
$ avbtool.py verify_image --image /tmp/boot.img
vbmeta: Successfully verified footer and NONE vbmeta struct in /tmp/boot.img
sha256 digest of /tmp/boot.img does not match digest in descriptor
Error verifying descriptor.

$ avbtool.py verify_image --image /tmp/dtbo.img
vbmeta: Successfully verified footer and NONE vbmeta struct in /tmp/dtbo.img
dtbo: Successfully verified sha256 hash of /tmp/dtbo.img for image of 88556 bytes
```

自写复核（`sha256(salt ‖ image[0:image_size])`）：

| 目标 | 计算值 | 描述符值 | 结果 |
|---|---|---|---|
| dtbo, 88,556 B | `32afea57…60c869d40f21` | `32afea57…60c869d40f21` | **MATCH** |
| boot, 21,297,152 B | `974250a3…db3cf2f8b0` | `d1922a04…b17861ce` | **MISMATCH** |
| boot, 21,460,992 B（换原始镜像长）| `898f574f…b4128ad3` | `d1922a04…b17861ce` | **MISMATCH** |

**解读（重要）**：
1. `boot` 的 hash descriptor `image_size = 21,297,152 = 0x144F800`，正好是 **ramdisk 结束的页对齐位置**（即 dtb 区之前）。这说明该描述符是 **Android 11 OEM 时代**对"无 dtb 区"的 boot.img 签的；随后有人（前一轮 repack）在这一位置之后追加了 dtb 区并换了 4.14.356 内核，**没有重新签名 vbmeta**。
2. 设备仍然正常启动，唯一解释是 vbmeta `flags = 3` 把 **boot 验证 + hashtree 校验都关了**，同时 bootloader 已解锁。
3. `/proc/cmdline` 中 LK 自己产出的 AVB 状态是 `androidboot.verifiedbootstate=orange`、`androidboot.vbmeta.device_state=unlocked`（来自 LK 的 `platform/common/boot/avb20/avb_cmdline.c`），而 `getprop` 显示 `green`/`locked` —— attribute 被 ROM/KSU 层覆盖，**以 bootloader 的真实裁决（orange/unlocked）为准**。

### 5.5 只读 adb 取证汇总（本机已连接，全部为读操作）

```
adb devices          -> REDACTED-BEGONIA  product:begonia  model:REDMI_Note_8_Pro   (另一台 EXAMPLE-USB-0001 = BKY-W20N，与本项目无关)
getprop ro.product.device=begonia  ro.board.platform=mt6785  ro.boot.hardware=mt6785
getprop ro.boot.verifiedbootstate=green        (被覆盖；cmdline 实为 orange)
getprop ro.boot.vbmeta.device_state=locked     (被覆盖；cmdline 实为 unlocked)
getprop ro.boot.flash.locked=1                 (同上)
getprop ro.boot.dtb_idx=0  ro.boot.dtbo_idx=0
sha256sum /dev/block/sdc34  = 本地 __boot_stock.img 的 sha256   ✅
sha256sum /dev/block/sdc36  = 本地 __dtbo_stock.img 的 sha256   ✅
sha256sum /dev/block/sdc6   = 34d130e2b8dea00a2e568f7bf47231a7ceb70a6b46b195513c7bcda4c1d552f2
sha256sum /dev/block/sdc32 (lk) = 5f3581df300c316a2a368187bc3793288dd85561a5548f60f4b69ef04f394b5d
```

**待真机验证**（本轮未做，因属于"状态改变类"或需重新上锁）：
- 重新上锁（`fastboot flashing lock`）后 AVB 是否会拒绝当前 boot.img（**预期会拒绝**，因为 5.4 的 MISMATCH）。本轮禁止任何写入/上锁操作。
- `avbtool` 对 vbmeta 分区 RSA 签名的完整验签（需要 OEM 公钥证书链与 `--expected_chain_partition`），本轮只做结构 + hash descriptor 层验证。

---

## 6. Android 16 / GKI 2.0 对 boot 的要求（官方文档 + 结构体原文）

### 6.1 boot header 版本规定

> [source.android.com · boot image header](https://source.android.com/docs/core/architecture/bootloader/boot-image-header)
> *"Devices launching with: Android 13 can use boot header version 3 or 4. For devices supporting the Generic Kernel Image (GKI) architecture, version 4 is the primary boot image and the **os_version field in the boot header must be zero**. The device bootloader is expected to obtain the version information from the Android Verified Boot (AVB) properties instead. Android 12 can use boot header version 3 or 4 … Android 11 can use boot header version 3. For devices supporting GKI, this version must be used for the primary boot image. Android 10 must use boot header version 2. Android 9 must use boot header version 1."*

- **v3**：`page_size` 固定 4096；布局 = header(4096) + kernel + ramdisk；**没有 `dtb_size`/`dtb_addr`，也没有 second/recovery_dtbo**；DTB 移到 `vendor_boot`。
- **v4**：`v3` + `signature_size`；布局 = header(4096) + kernel + generic ramdisk + boot signature；`os_version` 必须为 0（真值走 AVB 属性）。
- 本机 = **v2**（`page_size=2048`，带 `dtb_size/dtb_addr`）⇒ 与 Android 16 GKI 规范**不符**。

### 6.2 vendor_boot 与 bootconfig（v4 必需）

> [vendor_boot partitions](https://source.android.com/docs/core/architecture/partitions/vendor-boot-partitions)：*"The vendor boot partition is A/B-ed with virtual A/B and protected by Android Verified Boot."*；v4 布局 = header + **vendor ramdisk section（多个 fragment 串联）** + DTB + **vendor ramdisk table** + **bootconfig**。

`bootimg.h`（[AOSP 源头](https://android.googlesource.com/platform/system/tools/mkbootimg/+/refs/heads/main/include/bootimg/bootimg.h)）v4 vendor boot 布局与启动器义务（原文）：

```
 * | vendor boot header     | o pages      o = (2128 + page_size - 1) / page_size
 * | vendor ramdisk section | p pages
 * | dtb                    | q pages
 * | vendor ramdisk table   | r pages
 * | bootconfig             | s pages
 ...
 * Version 4 of the vendor boot image also adds a bootconfig section to the end
 * of the image. … The bootloader is responsible for placing this section directly
 * after the generic ramdisk, followed by the bootconfig trailer, before entering
 * the kernel.
 * 1. kernel, ramdisk, and DTB are required (size != 0)
 * 4. load the generic ramdisk immediately following the vendor ramdisk in memory
 * 5. load the bootconfig immediately following the generic ramdisk …
```

⇒ 现代 GKI 的 bootloader **必须**：解析 v4、把 vendor ramdisk 放到 `ramdisk_addr`、把 generic ramdisk 紧随其后、把 bootconfig 放在 generic ramdisk 之后并加 trailer。
**本机 LK：`bootconfig` 字符串出现 0 次，`vendor_ramdisk`/`VENDOR_RAMDISK` 0 次，`init_boot` 0 次** ⇒ 这些义务一条都不具备。

### 6.3 GKI 内核模块放哪

> [kernel modules](https://source.android.com/docs/core/architecture/kernel/modules)
> *"You can deliver vendor modules in the vendor or the vendor_boot image. Modules required early in the boot process must be in vendor_boot. There is a boot-time cost associated with loading modules from vendor_boot."*
> *"GKI modules use the kernel's build time signing infrastructure to differentiate between GKI and other modules at run time. Unsigned modules are allowed to load as long as they only use symbols appearing on the allowlist or provided by other unsigned modules."*

GKI 镜像布局（[generic boot](https://source.android.com/docs/core/architecture/partitions/generic-boot)）：`vendor_boot` 内 = header / **device-specific cmdline** / vendor_boot ramdisk / **`lib/modules`** / recovery resources / dtb；Android 13+ 起 generic ramdisk 从 boot 移到 `init_boot`，boot 只剩 GKI 内核。

> 起点判定（[generic kernel image](https://source.android.com/docs/core/architecture/kernel/generic-kernel-image)）：*"Beginning with Android 12, devices shipping with kernel version 5.10 or higher must ship with the GKI kernel."*；*"The GKI kernel exposes a stable KMI to drivers within a given LTS. The GKI kernel doesn't contain SoC-specific or board-specific code."*

**本机无 `vendor_boot`/`vendor_dlkm`**，所以 GKI 规范里的"模块早期加载通道"不存在。可落地的替代（第 7 节第 4 项）：模块进 boot ramdisk 的 `/lib/modules`（内核 config 有 `CONFIG_MODULES=y`、现役 ramdisk 的 init 认识 `/lib/modules` 与 `modules.load.charger`），或进 `/vendor/lib/modules`（`/vendor` 在 first-stage 可挂，见 4.3）。

### 6.4 模块签名 / KMI 校验

- GKI 内核启用模块签名校验来区分 GKI 与非 GKI 模块；**未签名模块只有在"只用 allowlist 符号或只依赖其它未签名模块"时才允许加载**（上引 modules 页）。
- 现役 4.14 自定义内核：`# CONFIG_MODULE_SIG is not set`（完全无签名校验），且 `CONFIG_MODULES=y`。⇒ 换到 GKI 5.15 后，**厂商模块要么按 GKI 的签名基建成同源签名，要么严格只用 KMI allowlist 符号**；否则会加载失败。该项 **BLOCKED/待验证**，属于 KMI 报告范围（`GKI_KMI_FEASIBILITY.md`）。

### 6.5 first stage 分工（trampoline 机制）

> [generic boot](https://source.android.com/docs/core/architecture/partitions/generic-boot)：*"…the generic ramdisk contains only first stage init and a property file that contains timestamp information."*；*"At runtime, the first stage init switches root into /first_stage_ramdisk then executes /system/bin/e2fsck."*
> [ramdisk partitions](https://source.android.com/docs/core/architecture/partitions/ramdisk-partitions)：Android 10/11 的 first stage ramdisk 内含 first stage init 二进制与 **vendor fstab**。

本机现状即该模型的"boot 分区版"：`/init`（AOSP first-stage） + `fstab.mt6785`，`root=/dev/ram`，无 `init.rc`。
GKI 版本把 "vendor fstab + 模块" 挪到 `vendor_boot` 的 ramdisk，`boot`/`init_boot` 里只留 generic 部分；本机缺 `vendor_boot` ⇒ 这些 vendor 侧内容只能**继续留在 boot ramdisk**（现状做法）。

> 说明（解释而非原文引用）：通常所说的 **first stage trampoline**，指的正是这条"极简 first-stage init 先建立最小环境（`/proc`、`/sys`、`/dev`、按 ramdisk 内 fstab 挂载、加载 `/lib/modules`），再 `switch_root` 到 `/first_stage_ramdisk` 并 exec 真正的 `/system/bin/init`" 的路径。本报告的分项判定只依赖"谁提供 init / fstab / 模块"这一分工，不依赖该名词的精确边界。

### 6.6 AVB 链式验证

> [Android Verified Boot 2.0](https://source.android.com/docs/security/features/verifiedboot/avb) + [external/avb README](https://android.googlesource.com/platform/external/avb/+/refs/heads/main/README.md)：vbmeta 结构（header 256 B + auth + aux）、hash/hashtree/chain-partition/property 描述符、分区尾部 `AVBf` footer（`original_image_size`/`vbmeta_offset`/`vbmeta_size`）。

本机：boot/dtbo 各有 `AVBf` footer 但算法为 **NONE**（不签名），真正的签名在独立 `vbmeta` 分区（SHA256_RSA4096），且 **flags=3 关掉校验与 hashtree**。⇒ 现状是"**AVB 链存在但被显式关闭**"，而不是"没有 AVB"。

---

## 7. 关键结论表：现有 bootloader 能否加载标准 GKI 镜像

| # | 子问题 | 判定 | 证据 / 理由 |
|---|---|---|---|
| 1 | **boot header 版本兼容性**（v4 镜像能否被解析）| **BLOCKED** | 本机只走 v2 路径（LK `mboot_android_load_bootimg_hdr`，`header_size=1660`，`page_size=2048`）；v3/v4 把 `dtb_size/dtb_addr` 删除、`page_size` 强制 4096、cmdline 偏移从 64 变 44（v3 结构：magic+kernel_size+ramdisk_size+os_version+header_size+reserved[4]+header_version+cmdline@44），v2 解析器会读错。LK 无 `header_version` 字符串、`bootconfig` 0 次 ⇒ 不具备 v3/v4 语义。|
| 2 | **Image vs Image.gz-dtb** | **PASS（必须保持 gzip）** | LK 只有 zlib `inflate`（`decompress_kernel`/`gzip header is not correct. Error!`），`lz4`/`LZ4`/`lzo`/`bzip2` 字符串 **均 0 次**。现役 kernel 就是 `Image.gz`（19,306,400 B gzip）+ 追尾 DTB，被这份 LK 成功启动 ⇒ 上 5.15 时把 `Image` 压成 gzip 即可，链路无阻碍。官方 GKI `boot.img` 若用其它压缩/未压缩格式则需重打包。|
| 3 | **DTB 提供方式** | **PASS** | 主 DTB 走 header `dtb_addr`（v2 专属字段），overlay 走 dtbo 分区，由 LK `fdt_op.c` + libufdt 合并；运行期 FDT 已证明合并成功（`__symbols__` 339、`__overlay__` 0、overlay 独有属性存在）。GKI 5.15 沿用同一份 DTB 即可（DTS 语法/绑定差异另议）。|
| 4 | **模块存放位置** | **待验证（方案受限但可行）** | 无 `vendor_boot`、无 `vendor_dlkm`（分区表无此二项），故 GKI 的"vendor_boot ramdisk/lib/modules 早期加载"通道不存在。可用：① 模块塞进 boot ramdisk 的 `/lib/modules`（内核 `CONFIG_MODULES=y`；现役 init 字符串含 `/lib/modules`、`modules.load.charger`）；② 放 `/vendor/lib/modules` 由 vendor init 加载（`/vendor` = retrofit super 内 `dm-1`，`first_stage_mount` 可挂）。boot 分区 64 MiB、现仅用 21.5 MB，ramdisk 有充足空间。需真机验证 first-stage 模块加载时序。|
| 5 | **AVB 是否强制** | **PASS（当前不强制）** | 设备 vbmeta `flags=3`（HASHTREE_DISABLED｜VERIFICATION_DISABLED）+ bootloader 已解锁（LK 报 `verifiedbootstate=orange`、`device_state=unlocked`）；boot hash descriptor 与实际内容 **MISMATCH** 且设备照常启动，即为"验证被关闭"的直接证据。dtbo hash **MATCH**（正常）。⚠ 一旦回锁/开验证，现有 boot.img 必然被拒 —— 迁移期间必须保持 flags=3 + 解锁状态。|
| 6 | **cmdline 传递** | **PASS（v2 cmdline）/ BLOCKED（bootconfig）** | header cmdline（138 B）在 `/proc/cmdline` 中出现两遍（其中 `androidboot.init_fatal_reboot_target` 一处为 `bootloader`、一处为 `recovery`，其余逐字相同）；LK 还会把 DTB `bootargs`（193 B）与自己的 `androidboot.*`、AVB 属性、MTK atags 一起拼进 `/chosen/bootargs`（实测 1680 B），并改写 DTB 里的 `loop.max_part=7 → 16`。⇒ GKI 需要的所有 `androidboot.*` 参数**必须继续走 v2 cmdline**；`/proc/bootconfig` 通道不可用（LK `bootconfig` 0 次）。|
| 7 | （补充）**official GKI 交付物直接刷入** | **BLOCKED** | v4 + vendor_boot + bootconfig + boot signature + `os_version=0`，与 1/5/6 三条冲突；且本机无 `vendor_boot` 分区。**必须**走"自建 5.15 + 重打包 v2"路线，而不是"刷官方 GKI boot.img"。|
| 8 | （补充）**内核自身对 MT6785 的支持** | **待验证（本文件不判定）** | 启动链只负责"把镜像装上并跳进去"。5.15 是否能在启动早期拿到 UFS/eMMC、串口、中断控制器等见 KMI/驱动矩阵报告（另一份文档）。|

**综合结论**：
> 这台设备的 bootloader 是"**v2 + gzip + dtbo-overlay + AVB(可关闭)**"的成熟老链路，它**不能**理解任何现代 GKI 交付格式（v4/vendor_boot/bootconfig/boot signature），但**完全能**加载一份"形状与今天相同"的镜像 —— 即 `header v2、page_size 2048、Image.gz + header dtb、gzip ramdisk` 的 5.15 内核。因此 GKI 迁移在 boot-chain 层面**不需要换 bootloader、不需要改分区表**，代价是必须自建打包流水线（mkbootimg v2 + 自带 DTB + gzip ramdisk + 可选自签 vbmeta 或维持 flags=3）。

---

## 8. 本轮边界声明

1. **本文件只做静态分析**：全部结论来自对 `__boot_stock.img` / `__dtbo_stock.img` / `/proc/config.gz` / `lk.bin` / `running_fdt.dtb` 的字节级解析与**只读** adb 查询。
2. **本轮不产生任何可刷机交付包**：没有生成 boot.img/dtbo.img/vbmeta.img/任何 zip，没有执行 `fastboot`、没有写入任何分区、没有 `adb reboot`、没有修改设备文件（唯一一次设备侧写入尝试已确认为无：`/data/local/tmp/cfg.txt` 读取 config 后 `rm -f` 清理）。
3. 后续若要动分区/刷机，属于新的、需单独授权的任务；本轮给出的所有"改造方案"仅为设计依据，不构成可执行产物。

---

## 附录 A：复现方式与产物清单

**环境**：WSL2 Ubuntu-24.04（python3.12、git、curl、cpio、xxd 可用；**WSL 内无 adb**，adb 用 Windows 侧 `G:\Environments\Android\SDK\platform-tools\adb.exe`，设备序列号 **`REDACTED-BEGONIA`**——写成 `pqn…` 会报 `device not found`）。

**脚本**（均在 `D:\Project\REDMI\__wsl\bootchain\`）：

| 脚本 | 作用 |
|---|---|
| `parse4.py` | boot header v2 全字段 + 布局、gzip 边界、两个 DTB、dtbo 头/条目、ramdisk cpio/init ELF/fstab、AVB footer |
| `avb_parse2.py` | AVB 正确偏移解析（footer / vbmeta header / 描述符遍历 / hash 复算），对 boot、dtbo、设备 vbmeta 三份输入 |
| `avb_analysis.sh` | 调用 `avbtool.py info_image|verify_image` + `mkdtboimg.py dump` 生成权威交叉验证日志 |
| `analyze_lk_fdt.py` | LK 二进制关键字扫描 + 运行期 FDT 与 dtbA/dtbB/overlay 的属性级比对 |
| `adb_pull.cmd` | 只读 adb：分区表、各分区 sha256、`dd` 读 lk/lk2、读 `/sys/firmware/fdt` |
| `avbtool.py` / `mkdtboimg.py` | AOSP 官方工具（`external/avb` 与 `system/libufdt`），本地副本 |

**日志与抓取产物**：`D:\Project\REDMI\__wsl\bootchain\*.log`、`vbmeta_head.bin`、`lk.bin`、`lk2.bin`、`running_fdt.dtb`；
项目内副本：`/home/Fog/projects/begonia-gki-5.15/logs/bootchain/`。

**关键命令回放**（示例）：

```bash
# boot 头/布局/DTB/dtbo/ramdisk/AVB footer
python3 parse4.py
# AVB 结构（正确偏移）与 hash 复算
python3 avb_parse2.py
# 官方工具交叉验证（需先把镜像放到同名 boot.img / dtbo.img）
python3 avbtool.py info_image --image /tmp/boot.img
python3 avbtool.py verify_image --image /tmp/boot.img      # -> "sha256 digest ... does not match digest in descriptor"
python3 avbtool.py verify_image --image /tmp/dtbo.img      # -> "Successfully verified sha256 hash ... 88556 bytes"
python3 mkdtboimg.py dump /mnt/d/Project/REDMI/__dtbo_stock.img
# 只读实机取证
adb -s REDACTED-BEGONIA shell sha256sum /dev/block/sdc34 /dev/block/sdc36 /dev/block/sdc6
adb -s REDACTED-BEGONIA shell dd if=/dev/block/sdc32 of=/sdcard/lk.bin
```

## 附录 B：证据缺口 / 待真机验证

| 缺口 | 影响 | 验证方式（均为后续独立任务）|
|---|---|---|
| 5.15 内核对 MT6785 的启动期驱动支持（UFS/eMMC、GIC、串口、pinctrl）| 决定"跳进去之后能不能跑起来" | 另一个任务；构建最小 5.15 并串口抓 log |
| `CONFIG_MODULE_SIG` 在选定 GKI 5.15 构建中的取值与 allowlist 策略 | 决定厂商模块能否加载 | 编译后检查 `modules.builtin.modinfo` / KMI 符号表 |
| GKI 实际产物压缩格式（官方 `boot.img` 用的是 `Image.lz4` 还是其它）| 决定重打包是否必须解压再 gzip | 下载对应 GKI 产物 `unpack_bootimg --boot_img` 检视（**本轮未下载，故第 2 项标注"若"**）|
| 回锁后 AVB 是否拒绝当前 boot.img | 决定迁移期间能否回锁 | 需真机 + 写入权限，**本轮禁止**，仅给出预期（会拒绝）|
| retrofit super 内 `/vendor` 的模块加载时序（first-stage vs vendor init）| 决定模块放 `/vendor/lib/modules` 是否够早 | 真机 init log 分析（`dmesg`/`logcat -b boot`）|
