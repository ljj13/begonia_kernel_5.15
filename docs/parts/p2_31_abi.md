# P2.31-5 ABI 检查可信度报告（Begonia 5.15 / r7）

> 采集：2026-12-13 03:09–03:45（Asia/Singapore）。证据：`logs/abi/`、`artifacts/p2_31/`、`scripts/abi_check.sh`。
> 口径：只把“工具 rc + 报告内容 + 产物 hash”都拿到的结论写成 PASS；官方 target 未运行的项写 TODO，不伪造 PASS。

## 0. 结论

1. **静态 STG 比对通过**：r7 全量 STG（9,952,952 B）用官方 7,032 个 KMI 符号过滤后为 6,535,455 B，与 `sources/gki/common/android/abi_gki_aarch64.stg` **逐字节相同**（sha256 `a98e5ab1f6a8dc41d83663cbe4c2c1d116db5f6f5e50b9a79b1f204c78e5d08f`）；stgdiff **rc=0，plain/short 报告均 0 B**。
2. **Begonia 5.15 KMI 与官方 GKI ABI 一致：是**。依据不是“rc=0”，而是 6,535,455 B 的逐字节相同 STG + 0 B 的 `plain` 报告 + 7,032 个 KMI 符号 0 缺失。
3. 这满足“GKI 模块可加载”的**必要非充分前提**：KMI 类型/符号/布局等价是必要条件；是否真能 insmod/运行仍取决于 vermagic、签名、模块依赖、厂商 GKI 约束和真机验证。本任务**无真机加载验证**，不能写成“已验证可加载”。
4. **负样本证明 rc 语义可靠**：改 STG `bytesize`→rc=4/9,247,827 B；删 `interface.symbol_id`→rc=4/74 B；llvm-objcopy 改 `module_layout` 名→rc=4/163 B。三个都是真实 ABI 负样本。
5. **官方 Bazel ABI target 尝试后按内存约束终止，未执行**：`//common:kernel_aarch64_abi_diff` 的 analysis 成功，但随后触发 `kernel_aarch64` 完整重建；按 lead 的 16GB 内存预算在编译 281s 时 kill，未到 stgdiff，无 rc/`abi.report`。**不是 PASS，也不是 FAIL**；**Bazel build SUCCESS ≠ ABI PASS**。
6. “静态 STG 等价”与“官方 ABI target 验收”是两件事：前者已 PASS；后者验证官方构建管线/KMI 强制/报告链路，状态 **ABORTED**（会触发完整重建，16GB 预算下未执行），二者不能互相替代。

## 0.1 P2.31 三问直答

1. **是否存在 ABI/KMI 名称冲突、符号缺失或类型变化？** **否**。r7 过滤后 STG 与官方逐字节相同；7,032 个 KMI 符号 0 缺失、0 新增、0 删除；stgdiff rc=0、plain 报告 0 B；名称冲突/类型变化的证据均为 0。
2. **是否满足 GKI 模块可加载的前提？** **是（仅限 KMI 静态前提）**：KMI ABI 与官方一致，满足必要非充分条件；**无真机模块加载验证**，不能据此保证 insmod/运行成功。
3. **哪些仍无法离线验证？** 运行期 vendor 模块兼容性；冻结符号表之外的私有符号/未导出接口；模块签名、vermagic、依赖与厂商 GKI 策略；真实设备上的加载/卸载/回归；官方 Bazel ABI target 本身（会触发完整重建，16GB 预算下与可复现构建互斥，未执行）。

## 1. 工具与版本

本工程无 libabigail（`abidiff`/`abidw`/`abi-dumper` 均不存在）。可用工具是 Kleaf prebuilt：

| 工具 | 路径 | 大小 | sha256（前 16） | 用途 |
|---|---|---|---|---|
| `stg` | `sources/gki/prebuilts/kernel-build-tools/linux-x86/bin/stg` | 4,286,288 | `b87809484340a07a` | dump/filter STG |
| `stgdiff` | `sources/gki/prebuilts/kernel-build-tools/linux-x86/bin/stgdiff` | 4,386,752 | `6785f96415c6597e` | ABI 比较 |
| `llvm-objcopy` | `sources/gki/prebuilts/clang/host/linux-x86/clang-r487747c/bin/llvm-objcopy` | 4,823,320 | `ec175b6a8568fbde` | 负样本改符号 |

- `stg`/`stgdiff` 不支持 `--version`（`--help` 也只打印 usage），版本只能以路径 + sha256 固定；二者为 x86-64 静态 ELF，无 BuildID 字段。
- 系统 GNU `objcopy` 2.42 的 BFD 未编入 aarch64 target，`objcopy --redefine-sym` 会报 `Unable to recognise the format`；必须用上面的 `llvm-objcopy`。
- 官方描述文件：`common/android/abi_gki_aarch64.stg` 6,535,455 B（sha256 同上）；`common/android/abi_gki_aarch64` 仅 4 行（`[abi_symbol_list]` + `module_layout` + `__put_task_struct`）；另有 23 个 `abi_gki_aarch64_*` vendor 列表。`abi_gki_aarch64.stg.allowed_breaks` 8,977 B。**本任务未修改任何官方 ABI 参考文件**。

## 2. 退出码语义与正/负样本自检

判定规则（`scripts/abi_check.sh` 实现）：
- `rc=0` 且报告 0 B → `IDENTICAL`；
- `rc=4` 且报告非空 → `DIFFERENCES`（plain 报告列具体变更）；
- `rc=0` 但报告非空，或 `rc=4` 但报告 0 B → `ANOMALY`，不得下结论；
- 其他 rc → `TOOL_ERROR`（缺文件/格式/用法错误），不是 ABI 判定。

| 样本 | 构造 | rc | 报告 | 判定 |
|---|---|---|---|---|
| 正样本 | 官方 `.stg` 与自身比较 | 0 | 0 B | IDENTICAL |
| 负样本 A | 首个 `bytesize: 40` 改为 `41`（结构布局变化） | 4 | 9,247,827 B | DIFFERENCES |
| 负样本 B | 从 `interface` 删除一个 `symbol_id`（删符号） | 4 | 74 B | DIFFERENCES |
| 负样本 C | 复制 r7 vmlinux，`llvm-objcopy --redefine-sym module_layout=module_layout_abi_neg`，再 `stg` 导出并比较 | 4 | 163 B | DIFFERENCES |
| 元数据样本 | 只改首个 `elf_symbol.crc` | 0 | 0 B | ABI 等价，但字节不同 |
| 空输入 | 空 `.stg`、文件不存在、无参数 | 1 | — | TOOL_ERROR |

负样本 C 的原文：`function symbol 'void module_layout(...)' was removed`。负样本 B 的原文：`function symbol 'struct block_device* I_BDEV(struct inode*)' was removed`。负样本 A 报告以 `I_BDEV` 的 `struct block_device` → `bd_inode` → ... 类型链展开，证明改的是一个 interface 可达类型，而不是无关元数据。

**关键限定（回应上一轮“rc=0 不可信”）：**
- 对**合法非空 STG**，`stgdiff` 的 `rc=0 + 0 B` 是真实“无 ABI 差异”；本次正样本和 r7 KMI 比较都是这个结果。
- “rc=0 不算通过”只成立于两类场景：① 包装脚本吞掉/覆盖了真实 rc；② 负样本没有触及 interface。**更正（P3.0-E）**：默认 `stgdiff` 对 interface 可达符号的 `elf_symbol.crc` 改 1 字节实测 **rc=4 / 114 B**；只有显式加 `--ignore linux_symbol_crc` 才会 0/0，故不能把“只改 crc→0/0”当作默认行为。
- 上一轮 `scripts/abi/04_stg_filter_diff.sh:61` 最后一行是**无条件 `exit 0`**，它记录的真实 rc 不能作为证据；本次 `abi_check.sh` 直接捕获 `stgdiff` rc，并把报告大小/首行一起记录。
- 空 `.stg`/缺失文件并不会假 PASS：`stgdiff` 返回 1（`undefined node: <0>` / `error opening file`），见 `artifacts/p2_31/edge_cases.txt`。
- 另：对已 strip 的 `.ko`，`stg` 报 `No DWARF information found` 并 rc=1；因此全量 STG 必须用 vmlinux + 未 strip 模块，不能拿 `dist` 里的 `.ko` 直接做 ABI dump。

**r7 KMI 原始输出可复查（注意：没有“差异 0 条”这行）**：`stgdiff` 在无差异时不打印任何行，`short` 报告就是 0 B 空文件；因此不存在“差异 0 条”的原文。2026-12-13 04:38 用官方 STG 与 `r7_kmi_20261213T032841.stg` 复跑，原文如下（完整文件 `artifacts/p2_31/r7_kmi_raw_output.txt`）：

```text
$ stgdiff --stg .../abi_gki_aarch64.stg .../r7_kmi_20261213T032841.stg --format short --output ...
rc=0
short_bytes=0
short_sha256=e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855
```

（空文件 = 无 ABI 差异；判定依赖 rc=0 + 0 B + 过滤后 STG 逐字节相同，而不是某行文字。）

## 3. 官方 GKI ABI target（尝试后按内存约束终止，未执行）

> 互斥性：该 target 的 Bazel 分析阶段需数十秒到数分钟，且要求同一 workspace 独占；**实际验证它还会触发 `kernel_aarch64` 完整重建**，在 16GB 预算下与可复现构建互斥，必须排队。N2/N3 构建期间未抢跑。

目标名（源码确认）：`//common:kernel_aarch64_abi`（filegroup）、`//common:kernel_aarch64_abi_diff`（stgdiff 可执行目标，Kleaf 内部名 `kernel_aarch64_abi` + `_diff`，见 `build/kernel/kleaf/impl/abi/kernel_abi.bzl:369`）。

运行命令：

```bash
cd sources/gki
./tools/bazel run --config=local --lto=thin --jobs=6 //common:kernel_aarch64_abi_diff
```

**实际尝试（2026-12-13 04:08:02–04:14:20，约 6m18）**：analysis 成功（`Analyzed target //common:kernel_aarch64_abi_diff ... 800 targets configured`），随后开始 `Building kernel (kbuild_symtypes;lto=thin;trim;with_vmlinux) @//common:kernel_aarch64`，日志最后进度 `281s local`；按 lead 的 16GB 内存预算约束在编译阶段终止，**未到 stgdiff**。因此 **rc 不存在、`abi.report` 不存在、耗时只到编译阶段**。结论：**官方 target 会触发完整重建，在 16GB 预算下与可复现构建互斥，未执行**（不是 PASS，也不是 FAIL）。原始日志：`logs/abi/official_abi_diff_20261213T0408.log`；最后 20 行与终止说明：`artifacts/p2_31/official_abi_target_aborted.txt`。

为什么不能看 `bazel build` 成功：`build/kernel/kleaf/impl/abi/abi_stgdiff.bzl:25` 定义 `STGDIFF_CHANGE_CODE = 4`；构建 action 只把 rc 写入 `exit_code_file.txt`，自身不失败（同文件 `:82` 还提示 “exit code is not checked”）。`print_results.sh` 仅在 `kmi_enforced` 时 `exit $rc`（`:127-129`）；官方 `kernel_aarch64` 因存在 `abi_gki_aarch64.stg` 而 `kmi_enforced=True`（`build/kernel/kleaf/common_kernels.bzl:92-93,123`），所以只有 `bazel run` 的 executable rc 有效：0=PASS，4=DIFF，其他=构建/工具失败。

## 4. Begonia r7 独立 ABI 分析

- 输入：`artifacts/dist_begonia_r7_final/vmlinux`（537,182,736 B，带 DWARF，BuildID `8b92a698...`）+ 59 个 `.ko`。dist 内 `.ko` 已 strip；按 basename 从 `out/cache_prev_20261212_r7/fc05eded/common/` 匹配到 59/59 个未 strip 模块（带 debug_info）。**更正（P3.0-E）**：该 cache 的 vmlinux 实为 r6（`e214b883…` = `dist_begonia_r6_j6/vmlinux`），59 个模块仅 48 个 BuildID 与 r7 dist 匹配；真 r7 未 strip cache 为 `cache_prev_20261212_r8`（vmlinux `cfbea267…`，59/59）。用 r8 复跑 full/KMI STG 与归档逐字节相同，故结论内容不变，但“同一次构建”的表述撤回。
- 全量 dump：`stg --abi --output r7_full.stg --elf vmlinux <59 ko>` → 9,952,952 B（sha256 `1fe12f8f...`），rc=0，峰值 RSS 约 4.16 GB。
- KMI 过滤：KMI 列表取自 `artifacts/dist_full/abi_symbollist`（7,032 个唯一符号）；`stg --symbols ":$LIST" --stg r7_full.stg` → 6,535,455 B。与官方逐字节相同（`cmp` rc=0），见 `artifacts/p2_31/r7_kmi_identity.txt`。
- `stgdiff --stg 官方 r7_kmi`：rc=0，`plain` 0 B，`short` 0 B。**KMI 新增符号=0、删除符号=0、结构/类型变更=0**；7,032 个 KMI 符号全部存在（`kmi_missing_in_r7.txt` 0 行）。
- 非 KMI（仅作参考，不参与官方验收）：r7 全量导出符号名 14,948 个，同源 stock GKI 控制构建 `artifacts/dist_full` 为 7,268 个；集合差为 **新增 7,680、删除 0**（`r7_added_vs_stock.txt` / `r7_removed_vs_stock.txt`）。新增示例：`LZ4_compress_HC_continue`、`ZSTD_compressCCtx`、`PageMovable`。这些是 vendor/module 导出，不是 KMI；不能反过来当成 KMI 回归。
- 结构变更清单（KMI 相关）：**空**。全量非 KMI 类型未逐项展开；任务允许只列 KMI 相关部分。

**结论句**：Begonia 5.15 的 KMI 与官方 GKI ABI **一致（是）**，依据是 6,535,455 B 过滤后 STG 与官方逐字节相同、stgdiff rc=0/0 B、7,032 KMI 符号 0 缺失。该结果满足 GKI 模块可加载的**必要非充分条件**，仍无真机验证。

## 5. 复现与证据

- 自检 + r7 分析：`bash scripts/abi_check.sh`（默认只做静态；`RUN_OFFICIAL=1` 才跑官方 target）。
- 原始 STG：`logs/abi/r7_full_20261213T032841.stg`、`logs/abi/r7_kmi_20261213T032841.stg`。
- 报告/哈希/符号表：`artifacts/p2_31/summary.tsv`、`facts_20261213T032841.txt`、`selftest_neg_*.report`、`r7_kmi_vs_official.plain|short`。
- 负样本 objcopy：`logs/abi/r7_vmlinux_neg_objcopy_20261213T032841.stg` 与 `...objcopy_diff2...report`。

## 6. 限制

- 官方 ABI target 未运行，§3 是 TODO，不是 PASS；`bazel build` 成功也不能替代 `bazel run` 的 rc。
- 无真机加载/insmod/厂商 GKI 校验；KMI 等价只是必要条件。
- `stg`/`stgdiff` 无版本号，只能锁路径与 sha256；工具行为以本报告 6 类样本为准。
- 全量非 KMI 类型差异未做逐项 triage；若后续需要，可对 `r7_full.stg` 与 `stock_full.stg` 跑全量 `stgdiff` 并按 interface 可达性归因。
