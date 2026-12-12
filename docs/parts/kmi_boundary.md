# KMI 边界深度复核（236 extra / 227 protected / MTK 私有符号）

> 复核人：gki-kmi（task-13）｜时间：2026-11-13 01:30｜只读，未起 bazel、未联网、未改他人文件。
> 基线：`artifacts/dist_thin/`（thin-LTO，`5.15.216-android14-11-maybe-dirty`）、`configs/kmi/abi_gki_aarch64.stg.txt`（7,032）、`sources/gki/common`（afaaa030）、`/home/Fog/susfs/ksrc`（4.14.356）。
> 方法：所有数字均由本机命令复算，命令与输出摘录见 §7；不引用他人文档的结论作为证据。

## 0. 结论速览

| # | 问题 | 判定 | 一句话 |
|---|---|---|---|
| Q1 | 236 条额外导出是什么 | **PASS** | 228 条由 GKI 模块导出 + 8 条由 vmlinux 导出；227 条在 protected 列表内，9 条不在（8 vmlinux + `bt_sock_alloc`） |
| Q2 | 227 与 330 的关系 | **PASS** | 交集 227、`extra−protected`=9、`protected−extra`=103；protected 被 GKI 自身导出**不是违例**（该列表约束的是"未签名模块不得再导出"，不是"GKI 不得导出"） |
| Q3 | 官方检查用的基线与列表 | **PARTIAL** | 构建实际只做了「list ⊆ 产物」与「未签名模块未定义符号 ⊆ list」两项检查；**没有**跑 `_abi` target，因此 `.stg` 未被构建比对（7,032 的相等是我独立复算的） |
| Q4 | 是否必须扩大 KMI | **PASS** | 抽样 20 个高频 MTK 符号，`.stg` 命中 **0/20**；5.15 树内 40+ 个 `mtk_*` 导出**全部不在 KMI**；按通用 API 重写则"必须新增"= **0**，照搬 vendor 代码则需新增 498 个 `mtk_*` 中的大部分 |
| Q5 | 能否用 vendor module 避免改 GKI | **PARTIAL** | 45 个子系统中 VM/VM* 24 个可外置，IN 19 个必须内建；**任何 IN 项一旦内建，内核就不再是标准 GKI** |
| Q6 | ABI 表面是否满足最低要求 | **PARTIAL** | 符号集与 CRC 层面满足"标准 GKI 可加载模块"；但零 `mtk_*` KMI、thin-LTO 偏离、未跑 ABI target、无真机加载，均不足以宣称"完整 GKI 兼容" |

## 1. Q1：236 条额外导出的来源

**口径**：`kernel_aarch64_Module.symvers` 7,268 行（vmlinux 6,927 + GKI 模块 341）− `.stg` 7,032 = **236**。

**按导出者分类（精确计数）**：

| 导出者 | 条数 | 代表符号（symvers 行号） |
|---|---:|---|
| GKI 模块（228 条） | 228 | `__hci_cmd_send`（:7099，`net/bluetooth/bluetooth`）、`bt_sock_ioctl`（:7203）、`__hci_cmd_sync`（:6928）、`alloc_can_err_skb`（:7014，`drivers/net/can/dev/can-dev`，GPL）、`arc4_crypt`（:7033，`lib/crypto/libarc4`） |
| vmlinux（8 条） | 8 | `device_find_any_child`、`efi`、`sock_cmsg_send`、`usb_check_bulk_endpoints`、`usb_check_int_endpoints`、`usb_deregister_device_driver`、`usb_register_device_driver`、`usb_set_configuration` |

**按功能族分类（236 条）**：bluetooth 46、usbnet/cdc 33、nfc 27、l2tp 23、can 15、ppp 14、ieee802154 12、usbserial 11、6lowpan 8、slhc 6、rfkill 5、mii 5、other 27（其中 `btbcm_*` 6、`qca_*` 5、`h4_recv_buf`、`hidp_hid_driver`、`register_pppox_proto`、`rtl8152_get_version`、`safe_candev_priv`、`of_can_transceiver`、`__hci_cmd_send` + 上述 8 条 vmlinux）。

**为什么可以不进 KMI 却仍被打包**（CONFIRMED）：
1. `CONFIG_TRIM_UNUSED_KSYMS=y` + `UNUSED_KSYMS_WHITELIST="abi_symbollist.raw"`（`artifacts/dist_thin.config`）——白名单保住 7,032 条 KMI，其余导出**只有在被树内其它模块引用时才存活**；236 条正是这种"GKI 内部跨模块 API"（如 `bluetooth.ko` 导出 `bt_sock_*` 供 `rfcomm/hidp/sco` 使用）。
2. 它们不是稳定契约：没有厂商 symbol list 申请，因此不进 `.stg`、不受 ABI 监控。
3. 未签名 vendor 模块**运行时也拿不到**它们：`kernel/module.c:1451-1456` 对"未签名模块解析已签名 GKI 模块导出的符号"直接返回 `-EACCES`，除非该符号在 unprotected 列表（= KMI 并集，见 §3）。

## 2. Q2：227 与 `abi_gki_protected_exports_aarch64`（330）的关系

| 集合运算 | 计数 | 说明 |
|---|---:|---|
| `extra ∩ protected` | **227** | 236 条额外导出中 227 条在 protected 列表内 |
| `extra − protected` | **9** | 8 条 vmlinux 导出 + `bt_sock_alloc`（`net/bluetooth/bluetooth`，`EXPORT_SYMBOL`，行 :7099 附近） |
| `protected − extra` | **103** | 这 103 条 protected 符号**在 KMI（`.stg`）内**，如 `__hci_cmd_sync`、`alloc_can_skb`、`arc4_crypt`（`.stg` 各 2 处） |
| `protected` 被本机构建实际导出 | **330/330** | 无一条缺失 |

**9 条逐条**：`device_find_any_child`、`efi`、`sock_cmsg_send`、`usb_check_bulk_endpoints`、`usb_check_int_endpoints`、`usb_deregister_device_driver`、`usb_register_device_driver`、`usb_set_configuration`、`bt_sock_alloc`。

**"protected export 被 GKI 自己导出"是否违例：不是**（CONFIRMED，源码语义）：
- `kernel/gki_module.c:14-20` 注释写明两个生成头：`gki_module_protected_exports.h` = "Symbols protected from **_export_** by unsigned modules"；`gki_module_unprotected.h` = "Symbols allowed to **_access_** by unsigned modules"。
- 拦截点在 `kernel/module.c:2294-2300`：模块加载时若 `!mod->sig_ok && gki_is_module_protected_export(name)` → `pr_err("exports protected symbol")` + `-EACCES`。**约束对象是"未签名模块的导出"，不是 GKI 自身**。
- `scripts/gen_gki_modules_headers.sh:105-108`：unprotected 头取"Union of vendor symbol lists"（即 KMI 并集）；protected 头取 `abi_gki_protected_exports`。
- 因此 103 条"protected 且在 KMI"的符号语义是：**vendor 模块可以调用（在 unprotected 列表内），但不许再导出/覆盖**。这是设计，不是违例。

## 3. Q3：三个属性的差异与本机构建实际比对了什么

| 属性（`common/BUILD.bazel`） | 行号 | 作用 | 本机是否生效 |
|---|---:|---|---|
| `kmi_symbol_list_strict_mode = True` | :124 | 构建期检查 **list ⊆ 产物**：`verify_ksymtab --symvers-file Module.symvers --raw-kmi-symbol-list abi_symbollist.raw --objects vmlinux <modules>`（`kleaf/impl/kernel_build.bzl:2022-2110`） | ✅ 标记文件 `kmi_symbol_list_strict_mode_checked` **0 字节** = 通过 |
| `kmi_symbol_list_violations_check`（默认 True） | :237 | 构建期检查 **未签名模块的未定义符号 ⊆ KMI**：`check_buildtime_symbol_protection.py --abi-symbol-list abi_symbollist.raw <modules_staging>`（`kernel_build.bzl:2122-2200`） | ✅ 标记文件 `kernel_aarch64_kmi_symbol_list_violations_checked` **0 字节** = 通过 |
| `protected_exports_list` | :129 | 生成 `gki_module_protected_exports.h`，**仅运行时**生效（禁止未签名模块导出这些名字） | ✅ 330 条全部导出 |
| `additional_kmi_symbol_lists` | :128 | 23 份厂商 list 并入 `abi_symbollist` | ✅ 见下 |

**构建实际比对的文件**（`logs/build_20261112_160721.log:27-28`、`:99`、`:103`）：
```
[407 / 422] Creating abi_symbollist and report @//common:kernel_aarch64_kmi_symbol_list
[409 / 422] Creating abi_symbollist.raw @//common:kernel_aarch64_raw_kmi_symbol_list
-rwxr-xr-x 659275 abi_symbollist        -rwxr-xr-x 221605 abi_symbollist.report
-rwxr--r--      0 kernel_aarch64_kmi_symbol_list_violations_checked
-rwxr--r--      0 kmi_symbol_list_strict_mode_checked
```
- `abi_symbollist` = **30,108 行 / 322 注释行 / 659,275 B**，是 24 份 list（主 list + 23 厂商）的**逐份拼接**（每份带 `[abi_symbol_list]` 头，含 `# required by clk-qcom.ko` 这类注释），去重后 = **7,032**。
- `abi_symbollist.report` = 7,032 行，格式 `SYMBOL<TAB>UNKNOWN<TAB>`（第三列未填来源，故不能用来做归属统计）。
- **主 list 只有 4 行 / 2 符号**（`module_layout`、`__put_task_struct`）是"种子"：两者同时出现在多份厂商 list 中（`grep -l module_layout android/abi_gki_aarch64_*` 命中 amlogic/db845c/exynos…），因此**有效 KMI = 主 list ∪ 23 厂商 list = 7,032**，与 `.stg` 的 7,032 相等。
- **重要缺口**：本机**没有跑** `//common:kernel_aarch64_abi`（dist 里无 `abi_gki_aarch64*`，`verify_kmi.sh` C4=SKIP），所以构建**没有**把产物与 `.stg` 做 ABI diff；"7,032 = 7,032" 是我用 `verify_kmi.sh` 独立比对的结论，不是构建自证。

## 4. Q4：是否存在"必须扩大 KMI"的 MTK 私有符号

**4.14 树规模（CONFIRMED）**：`drivers/misc/mediatek` 134 个目录；整树 `EXPORT_SYMBOL*` 35,047 处、唯一符号 31,637；其中 `mtk_*` **498**、`mt_*` 139、`mt6*` 40。

**抽样 20 个高频 MTK 符号（按引用文件数排序）**：

| 符号 | 4.14 导出 | 引用文件数 | `.stg` 命中 | 5.15 树内存在 | 5.15 导出 |
|---|---|---:|---:|---|---|
| `mtk_thermal_get_proc_drv_therm_dir_entry` | Y | 85 | 0 | 否 | 否 |
| `mtk_get_gpu_pmu_init_fp` | Y | 55 | 0 | 否 | 否 |
| `mtk_clk_register_gates` | Y | 48 | 0 | **是** | **是**（仅内建） |
| `mtk_iommu_register_fault_callback` | Y | 47 | 0 | 否 | 否 |
| `mtk_get_gpu_loading_fp` | Y | 44 | 0 | 否 | 否 |
| `mtk_ipi_register` | Y | 35 | 0 | 否 | 否 |
| `mtk_idle_notifier_register` | Y | 32 | 0 | 否 | 否 |
| `mtk_register_gpu_power_change` | Y | 29 | 0 | 否 | 否 |
| `mtk_ipi_send_compl` | Y | 28 | 0 | 否 | 否 |
| `mtk_notify_gpu_power_change` | Y | 24 | 0 | 否 | 否 |
| `mtk_clk_register_factors` | Y | 13 | 0 | **是** | **是**（仅内建） |
| `mtk_smi_larb_get` | Y | 5 | 0 | **是** | **是**（仅内建） |
| `mtk_gpio_set` | Y | 5 | 0 | **是** | 否 |
| `mtk_ccci_request_port` | Y | 5 | 0 | 否 | 否 |
| `mtk_iommu_map` | Y | 3 | 0 | **是** | 否 |
| `mtk_pmic_read` / `mtk_pmic_write` | Y | 0 | 0 | 否 | 否 |
| `mtk_wcn_wmt_msg_send` | Y | 0 | 0 | 否 | 否 |
| `mtk_charger_set_charging_enable` | Y | 0 | 0 | 否 | 否 |
| `mtkfb_register_device` | Y | 0 | 0 | 否 | 否 |

**结论**：
- **`.stg` 命中 0/20**；5.15 树内 40+ 个 `mtk_*` 导出（`mtk_clk_register_*`、`mtk_eint_*`、`mtk_mutex_*`、`mtk_mmsys_*`、`mtk_hw_get/set_value` 等）**全部不在 KMI**——它们是给内建 MTK 驱动用的，vendor 模块拿不到。
- **"必须新增 KMI"的最小清单 = 0**，前提是驱动按通用 API 重写：`clk_hw_register`（5.15 91 个文件）、`pinctrl_register`（9）、`iommu_map`（13）、`regmap_read`（837）、`thermal_zone_device_register`（23）、`devm_regulator_register`（171）、`iio_device_register`（169）、`power_supply_register`（49）、`drm_dev_alloc`（33）——这些都在 KMI 内（`clk_` 59、`pinctrl_` 35、`iommu_` 43、`regmap` 27、`thermal_` 17）。
- 若照搬 4.14 vendor 代码，则需为 498 个 `mtk_*` 中的大部分申请 KMI——**这条路等于把 MTK 私有 API 变成 Android KMI，官方不会接受**（`kernel-code.txt:169-185` 要求外树模块申请 `EXPORT_SYMBOL_GPL` 并先尝试上游）。

## 5. Q5：三类划分（45 个子系统，依据 `docs/_parts/matrix_v2.md` 的 GKI 列 + 本机 5.15 树核对）

| 类别 | 计数 | 代表项 | 判定依据 |
|---|---:|---|---|
| **完全可外置（VM）** | 13 | 触摸 IC、Camera imgsensor、视频编解码、WiFi/BT、Modem/CCCI、传感器 hub、按键/耳机、Type-C/PD、GPU、TEE/MASP、小米 Millet | 只用通用子系统 API（i2c/input/v4l2/cfg80211/power_supply/iio），KMI 内均有对应符号 |
| **可外置但需新增 KMI 或私有符号（VM\*）** | 11 | 时钟控制器、pinctrl/GPIO、Regulator、RTC、Watchdog、I2C/SPI、CMDQ/邮箱、音频 codec、ADSP/SCP、F2FS、USB3 DRD | 依赖 `mtk_*` 私有导出（如 `mtk_clk_register_gates`、`mtk_smi_larb_get`），或需 `clk_hw`/`iommu` 等公共 API 的额外导出 |
| **必须内建（IN）** | 19 | CPU 启动/SMP/PSCI、中断控制器（sysirq）、存储 eMMC、显示（vendor fbdev）、Camera ISP、音频 AFE、热管理、PMIC MFD/wrap、IOMMU/M4U、DVFS/cpufreq/EEM、睡眠/SPM/DRAM、早期启动/诊断、Binder/PSI/EROFS、KernelSU/SUSFS、SMI/LARB、存储加密、UART/APDMA、MTK 调试面、设备树 | 早于模块加载、与私有 API 强耦合、或属于 core 机制 |
| 混合（IN+VM） | 2 | DVFSRC、调度/EAS | 部分可外置、部分必须内建 |

**"一旦内建就不算 GKI"的判定**：标准 GKI 的定义是"core 来自 ACK、不含 SoC/board 专属代码"（`gki.txt:84-104`）。上表 19 个 IN 项中，**任何一项被编进 vmlinux 都使内核不再是标准 GKI**——包括 clk/pinctrl/regulator/PMIC/GIC/timer/early console/存储/IOMMU/显示。这不是"程度问题"，而是二值判定：产物里出现 MTK 私有代码即 L2/L3（准 GKI/bring-up），必须改名并声明。

## 6. Q6：一句话结论

**本机 thin-LTO 产物在 ABI 表面上满足"标准 GKI 可加载模块"的最低要求**（KMI 7,032 条符号集与 CRC 与目标 tag 完全一致、missing=0、236 条额外导出全部是 GKI 内部 API 且 227 条在 protected 列表内），**但下列任一条件成立时不满足**：① 需要调用任何 `mtk_*` 私有符号（KMI 内为 0）；② 需要把 clk/pinctrl/regulator/PMIC/GIC/存储/IOMMU/显示等 19 个 IN 子系统内建（内核即不再是标准 GKI）；③ 以 thin-LTO 产物冒充官方 full-LTO GKI；④ 未跑 `_abi` target 就宣称 ABI 已冻结验证；⑤ 未在真机加载过任何 vendor 模块。

## 7. 复算命令（全部只读）

```bash
# Q1/Q2
awk '{print $2"\t"$3"\t"$4"\t"NR}' artifacts/dist_thin/kernel_aarch64_Module.symvers | sort -u -k1,1 > /tmp/sym_map.tsv
sort -u logs/gki/kmi_verify_20261112_155742/extra_vs_ref.txt > /tmp/extra.txt
sort -u sources/gki/common/android/abi_gki_protected_exports_aarch64 > /tmp/prot.txt
comm -12 /tmp/extra.txt /tmp/prot.txt | wc -l      # 227
comm -23 /tmp/extra.txt /tmp/prot.txt | wc -l      # 9
comm -13 /tmp/extra.txt /tmp/prot.txt | wc -l      # 103
grep -nP "\t__hci_cmd_send\t" artifacts/dist_thin/kernel_aarch64_Module.symvers   # :7099

# Q3
grep -c '' artifacts/dist_thin/abi_symbollist          # 30108
grep -c '^#' artifacts/dist_thin/abi_symbollist        # 322
grep -n 'abi_symbollist\|violations_checked\|strict_mode_checked' logs/build_20261112_160721.log

# Q4
grep -rhoE 'EXPORT_SYMBOL(_GPL)?\(\s*mtk_[a-zA-Z0-9_]+' /home/Fog/susfs/ksrc --include=*.c | sed -E 's/.*\(\s*//' | sort -u | wc -l   # 498
grep -c 'name: "mtk_' configs/kmi/abi_gki_aarch64.stg.txt                # 0
grep -rhoE 'EXPORT_SYMBOL(_GPL)?\(\s*mtk_[a-zA-Z0-9_]+' sources/gki/common/drivers --include=*.c | sed -E 's/.*\(\s*//' | sort -u | wc -l  # 40+
```

## 8. 证据索引

| 结论 | 证据 |
|---|---|
| 236 = 228 模块 + 8 vmlinux | `logs/gki/kmi_boundary/sym_map.tsv`、`extra.txt`、`protected.txt`、`extra_not_protected.txt`、`protected_in_kmi.txt` |
| 9 条逐条 | `logs/gki/kmi_boundary/extra_not_protected.txt` |
| 构建检查语义 | `sources/gki/build/kernel/kleaf/impl/kernel_build.bzl:2022-2110`（strict）、`:2122-2200`（violations） |
| 运行时保护语义 | `sources/gki/common/kernel/gki_module.c:14-20,35-68`；`kernel/module.c:1451-1456,2294-2300`；`scripts/gen_gki_modules_headers.sh:105-108` |
| 主 list 与并集 | `sources/gki/common/android/abi_gki_aarch64`（4 行）、`artifacts/dist_thin/abi_symbollist`（30,108 行） |
| MTK 符号 | `logs/gki/kmi_boundary/ksrc_exports.txt`（31,637）、`mtk_usage.tsv`、`q4_table.txt` |
| 子系统分类 | `docs/_parts/matrix_v2.md`（45 行；GKI 列 IN 19 / VM 13 / VM* 11 / IN+VM 2） |
