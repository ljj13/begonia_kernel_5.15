# begonia_kernel_5.15

[![ci](https://github.com/ljj13/begonia_kernel_5.15/actions/workflows/ci.yml/badge.svg)](https://github.com/ljj13/begonia_kernel_5.15/actions/workflows/ci.yml)

Redmi Note 8 Pro（`begonia`，MediaTek MT6785 / Helio G90T）内核移植工程：把原厂 Android 4.14 内核移植到
ACK/GKI `5.15.216-android14-11`（Kleaf 构建）。

仓库同时承担**源码管理、补丁体系、构建与验收脚本、全部技术报告**的职责。内核代码以「固定上游 base commit +
可逐位复现的补丁序列」方式管理，克隆本仓库即可完整重建移植成果，而不只是拿到报告。

---

## 当前状态（截至 2026-12-21 17:15 +08:00，P3-C.17 轮：内核持续运行与 Android 启动授权实验 / 授权门禁 / v23 离线候选 / D 已恢复）

| 项 | 状态 |
|----|------|
| 授权门禁 | ✅ 脚本级 fail-closed 门禁（授权文档 + 账本 + 预占消耗 + 恢复独立权限）主机测试 30/30 PASS；无绕开门禁路径；授权/账本含真实序列号仅本地保存 |
| 真机实验 A–E（v22 镜像，每项最多一次） | A `v22-control` 稳定 >330 s（用户屏幕确认；TBOOT→恢复门约 414.6 s），已恢复 stock；B `v22-android-control` 界内约 239.9 s，用户报告无 Android 动画/重启循环，已恢复 stock；C `v22-power` TBOOT→恢复门约 608.6 s，用户报告无 Android 动画/重启循环，已恢复 stock（pstore 损坏 176,410 B，无法解析数值）；D `v22-android-power` 已写入 1 次，host 观察 189.2 s 无 adb/fastboot、等待手动 FASTBOOT 1800 s 超时，用户后手动进 FASTBOOT（报告 600+ 秒），13:26:32 恢复 stock、13:27:47 验证正常（post pstore 空），16:45/17:08 复查仍正常；E `v22-combined` **未执行** |
| Android 用户态 | **UNVERIFIED**：A–D 无 ADB/干净 Android 日志，不能确认是否越过 32 s 或到达 Keymaster/Zygote/system_server/SurfaceFlinger；仅 B/C 用户确认无 Android 动画、无可见重启循环 |
| 电池 / RTC / 触摸 / 唤醒 | C 损坏 pstore 可辨 BEGONIA-BAT/Novatek/rtc 片段，电池注册倾向成功但读数不可靠；RTC probe/时间、触摸输入、唤醒诊断真机均 UNVERIFIED |
| v23 离线候选 | ✅ 4 个 clean kernel 目标（control/power/usb/combined）构建成功；6 个 boot 镜像（v23-control/android/power/android-power/usb/combined）打包与校验全 PASS；**0 次设备写入**，不继承 v22 授权 |
| v23 驱动进展 | 新增 Novatek 触摸被动诊断 hook + `/proc/begonia_touch_diag`、Dashboard 2.0 `08 TOUCH` 区块、MT6359 电池 NTC 温度换算/health、只读 `/proc/begonia_wakeup_diag`、USB 主机只读 PnP/COM 工具；I2C/MT6360 未启用；GPU 仍 13 个 stub（0 消除）；TEEI/Keymaster 与原生显示未改 |
| 最新内核代码 | common `57c1481ff52791150f3f80986ed15d3de0fd3301`（tree `e9719ba25b020bbcf10cc750d7fd4251c0ecbf0e`），补丁 0001–0061，`kernel/src` 快照 218 个文件 |
| CI / 交付 | v23 离线构建/验证证据与 §39 报告已提交并推送；CI/full-build 与交付同步记录见 `docs/TASK_REPORT.md` §39.10 |

> 本轮（P3-C.17）严格按授权门禁执行 A–D（各一次写入）；A/B/C/D 均已恢复 stock 4.14.356 `boot_completed=1`（D 恢复门禁清单绑定事故已本地修复，未改配额/实验/镜像）；E 未执行，v23 未刷机。B 线保持冻结；未改 WSL 资源与 Windows 虚拟内存。详细证据、日志、边界与 25 问逐条答复见 [`docs/TASK_REPORT.md`](docs/TASK_REPORT.md) §39。

---

## 仓库结构

```
patches/          内核移植补丁 0001–0061（基于固定上游 base commit 的连续补丁序列）
kernel/src/       补丁涉及的 214 个文件在 HEAD 的完整快照（便于直接阅读/比对）
scripts/          构建、校验、打包、溯源、CI 门禁脚本（bash + python3），含 build_device.sh、build_usbdiag.sh、
                  build_combined_diag.sh、verify_diag_boot_image.py、usbdiag_attest.py、check_usbdiag_provenance.py
tools/            Host 测试与配套工具（dt_compat_test、boot_state_test、ion_compat_test、usb_diag_initramfs、
                  combined_diag_initramfs、usb_diag_collector、battery_test、dash2_test、v201_control_initramfs、example_module）
configs/          各候选配置片段/最终 .config 的快照
docs/             TASK_REPORT.md（唯一主报告）+ PROGRESS.md 等历史/阶段文档
evidence/         离线验证证据（如 p28_diag_verify、本轮 host 测试与镜像验证/符号审计 JSON）
identities/       base/head commit、tree hash、provenance、SHA-256 清单等身份证据
.github/workflows/ CI：身份复现、DTS/Kconfig 检查、源码溯源、静态门禁、完整 Kleaf 构建
```

## 复现源码树

```bash
# 拉取固定 base commit（浅克隆）并依次应用 patches/*.patch，最后校验 tree hash
bash scripts/fetch_base.sh /tmp/begonia-5.15
# 期望：EXPECTED_TREE = 6654c5f0f151c1a2060581938d01e60f9466e8a1，TREE_IDENTICAL
```

CI 的 `identity` 作业每次提交都会执行同一校验。

## 构建（Linux，Kleaf，Thin-LTO）

依赖：Ubuntu 22.04/24.04 x86_64、≥16 GB 内存、≥50 GB 空闲磁盘；`repo` 工具与网络（首次拉取工具链预构建）；`clang`/`lld` 由 Kleaf hermetic toolchain 提供。

```bash
cd <kernel-tree>
bash scripts/build_device.sh TARGET=//common:kernel_aarch64_begonia_diag_dist JOBS=4 LTO=thin LOCAL=1
# 产出 artifacts/dist_<目标>_<时间戳>/：Image、Image.gz、mt6785-begonia.dtb、.config、System.map、vmlinux、全部 .ko
```

### 构建目标

| Bazel target（`//common:` 前缀） | 配置片段（叠加在 `begonia_gki_defconfig` 上） | 用途 |
|----|----|----|
| `kernel_aarch64_begonia_dist` | 仅 defconfig | 发布主线目标（workflow 默认 target） |
| `kernel_aarch64_begonia_diag_dist` | + `begonia_gki_diag.config` | 主线诊断候选（v20-main 构建来源；含 Boot State 框架、patch 0038 watchdog core、早期时间基准修复 0050） |
| `kernel_aarch64_begonia_v19_minimal_dist` | + `begonia_gki_diag_noboot.config` + `begonia_gki_v19_minimal.config` | 最小基线（v20-minimal 构建来源）：在 diag 基础上完全编译掉 P3-C.9 统一 Boot State 框架（stub 路径） |
| `kernel_aarch64_begonia_usb_diag_dist` | + `begonia_gki_usb.config` | USB Device（MT6785 PHY + MTU3 + UDC + Gadget/ConfigFS/FunctionFS）；v20-usb-diagnostic 构建来源（诊断 initramfs 打包） |
| `kernel_aarch64_begonia_combined_dist` | + `begonia_gki_usb.config` + `begonia_gki_dashboard_safe.config` + `begonia_gki_combined.config` | 历史综合调试目标（v20-combined 使用 `combined_v20_dist` 以启用电量计/重启诊断） |
| `kernel_aarch64_begonia_dashboard_safe_dist` | + `begonia_gki_dashboard_safe.config` | 安全 Dashboard（v20-dashboard 构建来源）：simpledrm + fbcon + Boot State dashboard；原生 DRM/panel/PHY/backlight 未编译、DT 归一化未链接 |
| `kernel_aarch64_begonia_heartbeat_dist` | + `begonia_gki_diag_noboot.config` + `begonia_gki_heartbeat.config` | P3-E.6.2 低依赖心屏：simpledrm + fbcon + fbtest + BEGONIA_HEARTBEAT；Boot State/Boot UI/diag 全部关闭 |
| `kernel_aarch64_begonia_display_dist` | + `begonia_gki_display.config` | 历史 Route A simpleDRM + 实时启动 Dashboard（`begonia_boot_ui`）；保留原生显示 DT 归一化（`BEGONIA_DISPLAY_DT_NATIVE=y`） |
| `kernel_aarch64_begonia_native_drm_dist` | + `begonia_gki_native_drm.config` | 原生 MT6785 DRM/KMS（mmsys/mutex/OVL/RDMA/DSI/PHY/panel/LM36273），不含 simpledrm；未获真机验证 |
| `kernel_aarch64_begonia_vendor_dist` | + `begonia_gki_vendor.config` | vendor 兼容（legacy `/dev/ion` shim、DMA-BUF heaps、Microtrust TEEI vendor 驱动） |
| `kernel_aarch64_begonia_touch_dist` | + `begonia_gki_touch.config` | Novatek NVT-ts SPI 触摸驱动（MT6785 SPI5） |
| `kernel_aarch64_begonia_power_dist` | + `begonia_gki_power.config` | MT6359 AUXADC 只读电源/温度监测 |
| `kernel_aarch64_begonia_power_v20_dist` | + `begonia_gki_diag.config` + `begonia_gki_power.config` + `begonia_gki_power_v20.config` | P3-C.12 v20-power：只读 MT6359 电量计 `begonia_battery` + 重启原因诊断 `begonia_reboot_diag` + AUXADC 监测 + Boot State/diag |
| `kernel_aarch64_begonia_combined_v20_dist` | + `begonia_gki_diag.config` + `begonia_gki_usb.config` + `begonia_gki_dashboard_safe.config` + `begonia_gki_combined.config` + `begonia_gki_combined_v20.config` | P3-C.12 v20-combined：安全显示 Route A + USB gadget/诊断 initramfs + Boot State + MT6359 电量计 + 重启原因诊断（无原生 DRM/TEEI/ION/touch/GPU） |
| `kernel_aarch64_begonia_v201_control_dist` | + `begonia_gki_dash2.config` | P3-E.8 v20.1-control：Safe Dashboard 2.0（simpledrm）+ Heartbeat + watchdog 诊断 + reboot 诊断 + pstore；配套独立静态 AArch64 initramfs（不带 USB/Android/healthd） |
| `kernel_aarch64_begonia_v201_power_dist` | + `begonia_gki_diag.config` + `begonia_gki_dash2.config` + `begonia_gki_v201_power.config` | P3-G.4 v20.1-power：MT6359 电量计修复（BAT00–BAT10 + regmap owner 链）+ 重启原因取证 + 电源监测 |
| `kernel_aarch64_begonia_v201_usb_dist` | + `begonia_gki_diag.config` + `begonia_gki_dash2.config` + `begonia_gki_v201_usb.config` | P3-D.10 v20.1-usb：Dashboard 2.0 + USB Device（PHY/MTU3/UDC/ConfigFS/ACM）+ D00–D14 上屏 |
| `kernel_aarch64_begonia_v201_combined_dist` | + `begonia_gki_diag.config` + `begonia_gki_dash2.config` + `begonia_gki_v201_power.config` + `begonia_gki_v201_usb.config` | P3-C.13 v20.1-combined：安全显示 Dashboard 2.0 + USB 诊断 + 只读电量计/重启取证 |
| `kernel_aarch64_begonia_v21_control_dist` | + `begonia_gki_dash2.config` + `begonia_gki_v21_drivers.config` | P3-C.14 v21-control：Dashboard 2.0 + RTC MT6359 + SPI_MT65XX + Novatek NVT-ts + 电量计 defer 修复 |
| `kernel_aarch64_begonia_v21_power_dist` | + `begonia_gki_diag.config` + `begonia_gki_dash2.config` + `begonia_gki_v21_drivers.config` + `begonia_gki_v201_power.config` | P3-C.14 v21-power：control + 只读电量计/重启取证/电源监测 |
| `kernel_aarch64_begonia_v21_usb_dist` | + `begonia_gki_diag.config` + `begonia_gki_dash2.config` + `begonia_gki_v21_drivers.config` + `begonia_gki_v201_usb.config` | P3-C.14 v21-usb：control + USB Device/诊断 initramfs |
| `kernel_aarch64_begonia_v21_combined_dist` | + `begonia_gki_diag.config` + `begonia_gki_dash2.config` + `begonia_gki_v21_drivers.config` + `begonia_gki_v201_power.config` + `begonia_gki_v201_usb.config` | P3-C.14 v21-combined：control + 电量计/重启取证 + USB 诊断 |
| `kernel_aarch64_begonia_v22_control_dist` | + `begonia_gki_diag.config` + `begonia_gki_dash2.config` + `begonia_gki_v21_drivers.config` + `begonia_gki_v22_reg_audit.config` | P3-C.16 v22-control：audit 模式 regulator 诊断（REG00–REG07 + Dashboard REGULATOR）+ Dashboard 2.0 + RTC/SPI/Novatek + battery defer |
| `kernel_aarch64_begonia_v22_power_dist` | + `begonia_gki_diag.config` + `begonia_gki_dash2.config` + `begonia_gki_v21_drivers.config` + `begonia_gki_v201_power.config` + `begonia_gki_v22_reg_audit.config` | P3-C.16 v22-power：v22-control + 只读 MT6359 电量计/重启取证/电源监测 |
| `kernel_aarch64_begonia_v22_usb_dist` | + `begonia_gki_diag.config` + `begonia_gki_dash2.config` + `begonia_gki_v21_drivers.config` + `begonia_gki_v201_usb.config` + `begonia_gki_v22_reg_audit.config` | P3-C.16 v22-usb：v22-control + USB Device/诊断 initramfs |
| `kernel_aarch64_begonia_v22_combined_dist` | + `begonia_gki_diag.config` + `begonia_gki_dash2.config` + `begonia_gki_v21_drivers.config` + `begonia_gki_v201_power.config` + `begonia_gki_v201_usb.config` + `begonia_gki_v22_reg_audit.config` | P3-C.16 v22-combined：v22-control + 电量计/重启取证 + USB 诊断 |

### Host 测试

```bash
# DT 兼容层（71 项：UFS/regulator/USB/display/early marker 归一化 + dashboard-safe 门控）
make -C tools/dt_compat_test LIVE_DTB=logs/p3c3_fdt_live_now.bin run
make -C tools/dt_compat_test LIVE_DTB=logs/p3c3_fdt_live_now.bin run_safe_display
# v21 电量计纯计算 59 项 / Dashboard 2.0 渲染 16 项 / control initramfs 模拟 32 项
make -C tools/battery_test && tools/battery_test/battery_test
make -C tools/dash2_test && tools/dash2_test/dash2_test
make -C tools/v201_control_initramfs test
# 统一启动状态框架（含早期时间基准、boot-state 禁用 stub 编译）
make -C tools/boot_state_test test
# ION/dmabuf heaps 兼容层（x86_64 与 qemu-aarch64）
make -C tools/ion_compat_test self-test
# USB 诊断 initramfs（QEMU 用户态模拟 + 协议测试）
make -C tools/usb_diag_initramfs sim protocol
# 综合调试 initramfs（Route A/Boot State/USB + SCREEN 帧）
make -C tools/combined_diag_initramfs clean all init.sim sim protocol
# 配套 Windows 采集工具自测
python tools/usb_diag_collector/collector.py self-test
# TEEI 移植对象 host 编译检查
bash scripts/tee_host_check.sh
```

## 持续集成

`.github/workflows/ci.yml`（每次 push / PR）：`identity`（补丁重放 + tree hash）、`static`（DTS 编译 + Kconfig 检查）、`gate`（静态准入报告）、`source-archive`（SHA-256 清单）。

`.github/workflows/full-build.yml`（`workflow_dispatch`：`target` / `lto` / `jobs`）：在 `ubuntu-latest` 上执行真实 Kleaf 构建，
产出版本化 dist、`SHA256SUMS`、provenance 与 artifacts；`concurrency` 保证同一分支串行。

### v20 六个候选（P3-C.12 本轮全新构建）

- **v20-minimal** = `v19_minimal_dist`（无 Boot State/diag；最小恢复基线）
- **v20-main** = `diag_dist`（Boot State + watchdog core + 早期时间修复）
- **v20-dashboard** = `dashboard_safe_dist`（+ 安全 simpledrm Dashboard）
- **v20-power** = `power_v20_dist`（+ MT6359 只读电量计 + 重启诊断 + AUXADC 监测）
- **v20-usb-diagnostic** = `usb_diag_dist`（+ USB gadget/ConfigFS 与 USB 诊断 initramfs）
- **v20-combined** = `combined_v20_dist`（安全显示 + USB gadget/组合诊断 initramfs + 电量计 + 重启诊断）

### v20.1 五个候选（P3-C.13 本轮离线构建）

- **v20.1-control** = `v201_control_dist` + `tools/v201_control_initramfs`（独立静态 initramfs：Safe Dashboard 2.0 + Heartbeat + watchdog/reboot diag + pstore；默认 600 s 受控观察期限，到期 clean poweroff）
- **v20.1-android-control** = 同 `v201_control_dist` 内核 + 原厂 Android ramdisk（仅改 ramdisk；kernel payload 与 control 逐字节相同）
- **v20.1-power** = `v201_power_dist` + control initramfs（真实 MT6359 电量计 + 电源/重启诊断）
- **v20.1-usb** = `v201_usb_dist` + `tools/usb_diag_initramfs`（Dashboard 2.0 USB 诊断 D00–D14 上屏，协议兼容 collector）
- **v20.1-combined** = `v201_combined_dist` + `tools/combined_diag_initramfs`（Dashboard 2.0 + USB + 电量计/重启取证）

### v21 六个候选（P3-C.14 本轮离线构建，未刷写）

- **v21-control** = `v21_control_dist` + v201 control initramfs（Dashboard 2.0 + RTC/SPI/Novatek + defer 修复），16,338,944 B，`668b55a3…`，verify 57/57 PASS
- **v21-android-control** = 同 control 内核 + 原厂 Android ramdisk（kernel payload 逐字节相同），17,901,568 B，`9884d360…`，verify 15/15 PASS
- **v21-power** = `v21_power_dist` + control initramfs，16,347,136 B，`1b1236ed…`，verify 57/57 PASS
- **v21-android-power** = 同 power 内核 + 原厂 Android ramdisk（strict 校验 PASS），17,909,760 B，`b90ea7b8…`，verify 15/15 PASS
- **v21-usb** = `v21_usb_dist` + USB 诊断 initramfs，16,455,680 B，`6eb4cdbe…`，verify 60/60 PASS
- **v21-combined** = `v21_combined_dist` + combined 诊断 initramfs，16,465,920 B，`d62b55e2…`，verify 60/60 PASS


## 身份

| 项 | 值 |
|----|----|
| 上游 base | `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`（GKI `android14-5.15`） |
| 移植 HEAD（common） | `2c6746b690fdcf6d9b94da99443fc92f07148dd5` |
| tree hash | `6654c5f0f151c1a2060581938d01e60f9466e8a1` |
| 补丁 | `patches/0001`–`0059`（60 个补丁，214 个文件快照） |
| 工具链 | Kleaf hermetic clang（见 `identities/` 内 provenance） |

## 边界与声明

- 本仓库不包含 MTK 闭源固件、vendor blobs、分区镜像、签名私钥、设备序列号或任何个人数据。
- 所有硬件寄存器/中断/时钟数值均以 `文件:行号` 或日志行为出处；无法确认的硬件控制保持 disabled。
- 不绕过 verified boot / AVB / TEE / Keymaster / Gatekeeper / 文件加密；不读取或导出密钥；不修改用户凭据。
- 真机实验须在具备恢复路径与明确授权的前提下进行；离线候选镜像不构成可刷写承诺。

## 许可

内核派生代码与补丁：GPL-2.0（与上游 kernel/common 一致，保留原作者与版权声明）。本仓库文档：CC BY 4.0。详见 `LICENSE`。
