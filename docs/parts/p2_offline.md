# P2.9+P2.10 离线启动镜像 round-trip 与离线验证套件

> 编写：offline-test（task-22）｜2026-12-12｜宿主：Windows + WSL Ubuntu-24.04｜工程：`/home/Fog/projects/begonia-gki-5.15`
> 状态：**SCRIPTS_READY / COMPLETE**。首轮（产物未就绪）PASS 4 / FAIL 1 / SKIP 7；第二轮（产物就绪）**13/13 PASS，0 FAIL，0 SKIP**（`logs/offline/offline_verify_20261212_051831.log`）。

## 0. 边界
- 纯离线：不联网、不刷机、不 `fastboot`、不写设备分区、不 `adb push`。
- 只读：不改 `sources/**`、defconfig、`BUILD.bazel`、`build.config`、DTS、`drivers/**`、正式 docs；落盘仅 `logs/offline/`。
- 检查项：任务书正文枚举 12 项；Lead 于第二轮定口径保留原 12 项编号、新增第 13 项 `link_symbols`（Kbuild 已把驱动编进 vmlinux 的机器判据，V3 与 P1 基线的区别）。

## 1. 脚本
### 1.1 `scripts/offline_verify.sh`
    scripts/offline_verify.sh [--dist DIR] [--log FILE] [--out DIR]
- 默认 `--dist artifacts/dist_begonia`、`--out logs/offline`；日志 `logs/offline/offline_verify_<ts>.log`，摘要 `<out>/last_summary.txt`。
- 缺输入记 `SKIP` 并写明原因；每项独立；全程只读；末行 `OFFLINE_VERIFY PASS=n FAIL=n SKIP=n`（13 项）；退出码 0=无 FAIL、1=有 FAIL、2=用法错误。

### 1.2 `scripts/pack_boot_offline.py`
- Round-trip：`python3 scripts/pack_boot_offline.py --roundtrip --stock /mnt/d/Project/REDMI/__boot_stock.img --out logs/offline/boot`。解析 v2 header → 用 `logs/bootchain/packaging/mkbootimg-src/mkbootimg.py` 按解析参数重打包 → 再解析逐字段/逐 payload 比对；关键行 `ROUNDTRIP_FIELDS/ROUNDTRIP_BYTES/ROUNDTRIP_VERDICT=ROUNDTRIP_IDENTICAL`。
- 实验打包：`--pack --kernel <dist>/Image.gz --dtb <dist>/mt6785-begonia.dtb`；输出 `logs/offline/boot/pack_<ts>/boot_EXPERIMENTAL_OFFLINE_ONLY.img` + `report_<ts>.txt` + `README_OFFLINE.md`（明确 OFFLINE_ONLY/UNTESTED/不得刷入设备），**不含任何 fastboot 命令或刷机脚本**。缺产物 → `PACK_STATUS=SKIP`。
- 纯 stdlib；`mkbootimg.py` 缺失时退回内置 v2 writer（`REBUILD_ENGINE=internal`）；`MBOOTIMG=` 可覆盖引擎。

## 2. 13 项检查（判定口径）
| # | 检查 | PASS 条件 | 缺输入 |
|---|------|-----------|--------|
| 1 | build_exit | 最新 `logs/device_build_*.log` exit=0 且末行 `BUILD_OK` | 无日志 → SKIP |
| 2 | artifacts_present | 7 个核心产物齐全非空；`modules.builtin(.modinfo)` 为可选项（Kleaf 该 target 未声明时 SKIP 不计 FAIL） | 核心全缺 → SKIP；部分 → FAIL |
| 3 | arch_check | vmlinux ELF64+LSB+`e_machine=183`；Image 偏移 56 魔数 `ARM\x64` | 无产物 → SKIP |
| 4 | version_check | vmlinux 内嵌版本或 `include/config/kernel.release` 含 `5.15.216` | 无来源 → SKIP |
| 5 | config_diff | 能生成 dist `.config` vs `configs/defconfigs/gki_defconfig.515tag`（缺失则源码 gki_defconfig）的 added/removed/changed 报告 | 无 .config → SKIP |
| 6 | kmi_symbols | `scripts/verify_kmi.sh "$DIST"` 的 `SUMMARY result=PASS` | `NOT_READY` → SKIP；其它 → FAIL |
| 7 | module_deps | `modules.dep` 每条依赖都在同目录；统计 .ko | 无 modules.dep → SKIP |
| 8 | dts_compile | `mt6785*.dts` 全部 cpp+dtc 通过、反向 dtb→dts→dtb 字节一致 | 无 dts → SKIP |
| 9 | pinctrl_tables | reg_cals=13、pins=211、functions=1005 | 无 .c → SKIP |
| 10 | image_budget | Image ≤67,108,864 / Image.gz ≤47,185,920 / Image.lz4 ≤53,477,376 B | 全缺 → SKIP |
| 11 | boot_roundtrip | `ROUNDTRIP_STATUS=PASS`、19/19 字段一致、字节 IDENTICAL | 镜像缺 → SKIP |
| 12 | warnings | 能统计最新构建日志 `warning:` 并写 top10 报告（数量只记录） | 无日志 → SKIP |
| 13 | link_symbols | vmlinux 中 12 个必需符号全在、`__of_table_mtk_*_mt6785` ≥10、`nm -u` 中 mt6785/mtk6785 为 0 | 无 vmlinux/nm → SKIP |

## 3. 首轮实测（2026-12-12 04:09，产物未就绪）
- `logs/offline/offline_verify_20261212_040925.log`：PASS 4 / FAIL 1 / SKIP 7（当时 12 项；第 13 项尚未加入）。
- PASS：`dts_compile`（2/2，对 04:00 落地的 mt6785.dts / mt6785-begonia.dts）、`pinctrl_tables`（13/211/1005）、`boot_roundtrip`（19/19、字节一致）、`warnings`（0）。
- FAIL：`build_exit` 为**过期日志** `device_build_20261212_034156.log`（DTS 落地前，`No rule to make target mt6785.dtb`）；非套件缺陷，第二轮已被 `device_build_20261212_050124.log`（BUILD_OK）覆盖。
- SKIP：artifacts_present / arch_check / version_check / config_diff / image_budget（dist 空）、kmi_symbols（NOT_READY ref_syms=7032 build_syms=0）、module_deps（无 modules.dep）。

## 4. 第二轮实测（2026-12-12 05:18，产物就绪）——13/13 PASS
- 日志：`logs/offline/offline_verify_20261212_051831.log`；`OFFLINE_VERIFY PASS=13 FAIL=0 SKIP=0`。
- `build_exit` PASS：`device_build_20261212_050124.log` exit=0 + `BUILD_OK`（thin-LTO）。
- `artifacts_present` PASS：7/7 核心产物（Image 40,421,888 / Image.gz 15,644,606 / Image.lz4 18,757,532 / vmlinux 539,792,136 / System.map 10,650,871 / Module.symvers 901,361 / .config 196,018 B）；optional `modules.builtin` 22,069、`modules.builtin.modinfo` 139,569 实测均在（2/2）。
- `arch_check` PASS（ELF64/LSB/e_machine=183；Image magic ok）；`version_check` PASS：`5.15.216-android14-11-maybe-dirty`，`-maybe-dirty` 来自 Kleaf `--config=nogit`，判定按 `5.15.216` 子串。
- `config_diff` PASS：added=5025 removed=0 changed=1 same=742（ref 743 symbols，dist 5,768）；`configs/defconfigs/gki_defconfig.515tag` 与源码 `gki_defconfig` 均 743 条、结果一致。报告 `logs/offline/config_diff_20261212_051831.txt`。注：Lead 给的 task-23 数字（13 条指令/+60/−80）是 fragment 求解视角，与本项 dist `.config` 对比口径不同，未强行对齐。
- `kmi_symbols` PASS：`result=PASS missing=0 extra=7916`，build_syms=14,607 / build_all_syms=14,948 / ref_syms=7,032（tier1 Module.symvers）。
- `module_deps` PASS：entries=59、deps_missing=0、ko=59。
- `dts_compile` PASS：2/2、dtc warnings=0、反向 roundtrip identical（mt6785-begonia.dtb 7,403 B、mt6785.dtb 7,383 B）。
- `pinctrl_tables` PASS：13/211/1005（eint_functions=211）。
- `image_budget` PASS：Image margin=26,686,976；Image.gz margin=31,541,314；Image.lz4 margin=34,719,844 B。
- `boot_roundtrip` PASS：`ROUNDTRIP_IDENTICAL`，19/19 字段、字节完全一致；声明镜像 21,460,992 B sha256 `8c29c747…35b47fb`；AVB footer 704 B vbmeta 正常；64 MiB 分区除末尾 footer 外全零。
- `warnings` PASS：最新构建日志 `warning:` 计数 0（top10 报告为空）。
- `link_symbols` PASS：required=12/12、clk_of_tables=14（≥10）、undefined_mt6785=0、clean mt6785 定义符号 68 个。报告 `logs/offline/link_symbols_20261212_051833.txt`。
  - 实测必需符号：`mt6785_pinctrl_probe`、`mt6785_pinctrl_driver`、`mt6785_pinctrl_of_match`、`mtk_pins_mt6785`；`clk_mt6785_init`、`mt6785_clk_lock`、`mtk_topckgen_mt6785_of_clk_init_driver`；`mt_msdc_driver`、`mt_msdc_ops`；`pwrap_init`、`pwrap_mt6785`、`pwrap_drv`。
  - 候选名以实测为准：`mtk_paris_pinctrl_probe` 仅存在 `__crc_*`（CRC，非可调用符号）→ 用 `mt6785_pinctrl_probe`；`mtk_sd_probe` 未出现 → 用 `mt_msdc_driver`/`mt_msdc_ops` + initcall `kmod_mtk_sd`；pwrap 用 `pwrap_init`/`pwrap_drv`/`pwrap_mt6785`。
  - clk 侧 14 个 `__of_table_mtk_*_mt6785`（apmixedsys/apu0/apu1/apu_conn/apu_vcore/audio/camsys/imgsys/infracfg_ao/mfg_cfg/mmsys_config/topckgen/vdec_top_global_con/venc_global_con）。
- 实验打包 PASS：`logs/offline/boot/pack_20261212_051759/boot_EXPERIMENTAL_OFFLINE_ONLY.img`，17,475,584 B，sha256 `9cf7c595…4360a`，`PACK_GEOMETRY_MATCH=6/6`，`PACK_BUDGET=OK` margin 49,633,280 B；README 无 fastboot 字样。

## 5. 覆盖与不覆盖
覆盖：构建状态 / 产物完整性 / 架构与版本 / 配置差异 / KMI 符号 / module 依赖 / DTS 可编译与 dtb round-trip / pinctrl 表 / image 体积 / boot header+payload round-trip / 构建告警 / **vmlinux 链接符号证据**。
不覆盖：
- QEMU `virt` ≠ MT6785 真机启动：套件不启动任何内核，不证明能 boot。
- DTS 编译通过 ≠ DTS 在 MT6785 上语义正确（时钟/电源/中断/pinctrl 仅静态表，未上电验证）。
- 离线 round-trip 通过 ≠ bootloader/AVB 能加载：`boot_EXPERIMENTAL_OFFLINE_ONLY.img` 未签名、未替换 vbmeta，真机必然 AVB 校验失败，**禁止刷写**。
- `link_symbols` 只证明符号进了 vmlinux，不证明 probe 成功或驱动初始化顺序正确。
- 未在设备上跑任何二进制；未做 fastboot/分区写；不验证 modem/DRM/显示等 vendor 二进制。

## 6. 遗留缺口
1. KMI `extra=7916`：GKI 列表外仍多出 7,916 个导出符号（含唯一非 GKI 模块 `mediatek-cpufreq-hw.ko`），是否收口由 Lead/ABI 评审决定。
2. `config_diff` 与 task-23 的 fragment 求解数字口径不同，需 Lead 确认是否另设专项对比。
3. 内核 dtb 是否并入 Image.gz 尾部（MTK 惯例）未定论；`--pack` 默认不拼，`--mtk-image-gz-dtb` 可显式拼。
4. 真机侧验证（fastboot boot / dmesg 首屏）不在本任务范围，需另有设备实验窗口与 Lead 授权。
