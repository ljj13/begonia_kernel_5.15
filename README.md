# begonia_kernel_5.15

[![ci](https://github.com/ljj13/begonia_kernel_5.15/actions/workflows/ci.yml/badge.svg)](https://github.com/ljj13/begonia_kernel_5.15/actions/workflows/ci.yml)

Redmi Note 8 Pro（`begonia`，MediaTek MT6785 / Helio G90T）内核移植工程：把原厂 Android 4.14 内核移植到
ACK/GKI `5.15.216-android14-11`（Kleaf 构建）。

仓库同时承担**源码管理、补丁体系、构建与验收脚本、全部技术报告**的职责。内核代码以「固定上游 base commit +
可逐位复现的补丁序列」方式管理，克隆本仓库即可完整重建移植成果，而不只是拿到报告。

---

## 当前状态（截至 2026-12-24 20:36 +08:00，P3-C.23 轮：E2 根因修复、三候选离线构建、Collector 1.3.0、Dashboard 3.0、GPU 审计；设备未操作）

| 项 | 状态 |
|----|------|
| 范围与安全边界 | 本轮只做离线源码、构建、host 测试、GitHub/CI/full-build 与交付同步；**任何设备写入/重启/实验均未执行**，E2 额度仍耗尽且未补/未复用；B 线冻结 |
| 基线→轮末 | project `7e8a2389…`（P3-C.22 D2）→ `b3e12420…`（D0 修复提交）→ `4fc7e485…`（D1 文档提交，D2 见 §45.9）；common `f6d15487…`/tree `d6f2ea57…`（65 补丁）→ `8a39d638…`/tree `e68319c6…`（69 补丁，+2 个 root 提交用于工具/构建目标）；`kernel/src` 229 文件快照 |
| P0 根因修复 | `begonia_touch_diag.c` 的 `btd_proc_open` 去掉 `__init`（保留 `btd_init` 的 `__init`）；旧 v24/v28 产物 ELF/System.map 检出 `.init.text`（FAIL），新 v24.1/v29 产物全部 `.text`（PASS）；独立 patch 0066 |
| v24.1-combined（A） | 隔离 worktree 仅 cherry-pick P0，保留 E2 镜像原配置/DTB/ramdisk/命令/协议；镜像 16,476,160 B SHA256 `44e06279…c2bf9e`；verify_diag 60/60；**未上机** |
| v29-combined（B） | 基于 v28 主线 + P0/P4/P5；含 I2C normalizer、MT6360 只读 VBUS、Android observer、NTC 2800 mV、RTC、Novatek touch、regulator audit、USB v3；diag initramfs 新增只读 `ANDROID` 流式命令；镜像 16,498,688 B SHA256 `217783bd…e23cca`；verify_diag 60/60；**未上机** |
| v29-android-diag（C） | 同批 common `8a39d638…`；`CONFIG_BEGONIA_ANDROID_DIAG=y`、无 `MT6360_VBUS`；使用 stock Android ramdisk；镜像 17,930,240 B SHA256 `e6534352…dc9666`；结构验证 15/15；**未上机** |
| Collector 1.3.0 / Dashboard 3.0 | 有序单飞行队列、逐命令耗时/结果/超时分类、真实连续会话时长、分阶段预设、v2+v3、20 s PING/5 s PONG keepalive、`live_status.json`；Dashboard 仅 127.0.0.1，LIVE/REPLAY/SIMULATED/STALE/DISCONNECTED、里程碑、日志/时间线/异常/来源、缺失显示未记录；host 测试 66 + 15 OK；真实 E2 归档 12 会话/266 帧/0 CRC/11 重连回放，612 s SIMULATED 全部里程碑，3 张真实浏览器截图；**真机 LIVE 未测** |
| P4 MT6360 | 只读四寄存器 `0x300/0x3E7/0x327/0x34A`，i2c5 alias 动态 adapter + 0x34 7-bit，有界 250 ms×80 重试，不写 PMIC/不碰充电校准；只读 `begonia-vbus` + 始终存在的 `/proc/begonia_mt6360_diag`；source contract 52 checks；patch 0067；**无真机 VBUS 读数** |
| P5 Android observer | 真实生产者 `sched_process_exec`/`sched_process_exit`/`kretprobe:path_mount`；只导出 `/proc/begonia_android_diag`（旧 sysfs 描述已更正）；阶段为 host 启发式标记（`exec_observed/mount_ok`），无 producer 阶段 UNKNOWN；v14–v16 历史 console 回归 PASS（v16 second-stage 缺失保持 UNKNOWN）；12 tests OK；patch 0068；**无真机阶段实测** |
| P6 GPU build-only | 13 hook 中 9 真实本地实现/绑定、4 compile-only stub 保留；kbase 294 undefined 全匹配真实 vmlinux、真实缺失 0、无 unresolved hook/modpost warning；不伪造频率/供电/DVFS、不进任何镜像；audit JSON+报告入 `docs/parts/` |
| 交付物共享 | `docs/TASK_REPORT.md` §45（唯一主报告）+ `docs/PROGRESS.md`；`docs/parts/p3c23_*.json`（候选、P0、P4、P5、P2/P3、GPU、host tests、回归）；三张 Dashboard PNG 与原始测试日志在 `__wsl/p34/p3c23/`；GitHub 发布/full-build/交付同步见 §45.9 |
| 未达成/后续 | 无新授权不得真机刷写；v29 所有驱动/观测仅离线验证；v29-android-diag 无 ADB 下无独立实时导出；GPU probe DTS 阻塞未解；v29-i2c/power 未作为本轮独立交付镜像；下一轮 E3 首选 v24.1-combined（唯一 P0 变量）待新授权 |
| 发布/CI/full-build | D0 `4cbc934c` + 修复 `b3e12420`、D1 `4fc7e485` 已推送；D0 CI `51579112004`、D1 CI `51584307196` 均 success 4/4；full-build 2/2 success：v29-combined `51579329895`（common `176ce5e4…`）、v29-android-diag `51579348830`（common `8995c69a…`），均 69 补丁/tree `e68319c6…`/verify_rc=0/PROVENANCE_OK；首次交付同步 `files=6339 sha_lines=6337 CHECK_RC=0 failed=0`，3 个 bootimg SHA 与本地一致；D2 最终记录提交的 CI/最终同步见最终答复与 §45.9 |

---

---

## 仓库结构

```
patches/          内核移植补丁 0001–0069（基于固定上游 base commit 的连续补丁序列）
kernel/src/       补丁涉及的 229 个文件在 HEAD 的完整快照（便于直接阅读/比对）
scripts/          构建、校验、打包、溯源、CI 门禁脚本（bash + python3），含 build_device.sh、build_usbdiag.sh、
                  build_combined_diag.sh、verify_diag_boot_image.py、usbdiag_attest.py、check_usbdiag_provenance.py
tools/            Host 测试与配套工具（dt_compat_test、boot_state_test、ion_compat_test、usb_diag_initramfs、
                  combined_diag_initramfs、usb_diag_collector、usb_diag_web、battery_test、dash2_test、v201_control_initramfs、example_module、pstore_forensics、android_diag_bridge）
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
# 期望：EXPECTED_TREE = e68319c6586c30edc9a1df942e7553890f27e6e6，TREE_IDENTICAL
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
python tools/usb_diag_collector/usb_diag_collector.py self-test
python -m unittest discover -s tools/pstore_forensics/tests
python -m unittest discover -s tools/android_diag_bridge/tests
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

### v26 五个离线候选（P3-C.20，未刷写）

- **v26-android-diag** = `v26_android_diag_dist` + stock Android ramdisk（结构验证 PASS），17,915,904 B，sha256 `888471d374d94d0d5f8c0a02c6eb05f24dc772dcd30faf9c925189ac15f665c9`
- **v26-power** = `v26_power_dist` + control initramfs，16,357,376 B，sha256 `11b79909d8f3be31b2e8a2415601c8c11bd28e1185c68dabccddee28ffabbeb5`
- **v26-android-power** = 同 power 内核 + stock Android ramdisk（strict android-power PASS），17,920,000 B，sha256 `4d960ff8edfb1238baf182bd09d21d06655cd0eda3ead240d10aecc2cb1d7549`
- **v26-touch** = `v26_touch_dist` + control initramfs（含触摸诊断/复位改动），16,406,528 B，sha256 `91203a7e8a943d623db75c7d35ffb39e2965b231b3b0977b04d13370ee84a925`
- **v26-combined** = `v26_combined_dist` + combined initramfs（v26-v25 差分变化），16,478,208 B，sha256 `e866191e7fbe0a0f0792fda809f91f5f8ab27787d14a31533762dda8e6ee9235`

全部 `pack_v26.sh` + `verify_v23_artifacts.py` PASS；common tree `eb1e6112…`、patch 0001–0064；未真机验证，见 TASK_REPORT §42。另 `dist_p3c20_v26_gpu_build_only_20261223_173315` 仅编译产物（13 stub，禁止入真机）。

## 身份

| 项 | 值 |
|----|----|
| 上游 base | `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`（GKI `android14-5.15`） |
| 移植 HEAD（common） | `8a39d63884f81d4246f71b62c914b726c9ddb347`（P3-C.23 v29） |
| tree hash | `e68319c6586c30edc9a1df942e7553890f27e6e6` |
| 补丁 | `patches/0001`–`0069`（69 个补丁；canonical series sha256 `12163eec…`；`kernel/src` 229 个 tracked 文件） |
| 工具链 | Kleaf hermetic clang（见 `identities/` 内 provenance） |

## 边界与声明

- 本仓库不包含 MTK 闭源固件、vendor blobs、分区镜像、签名私钥、设备序列号或任何个人数据。
- 所有硬件寄存器/中断/时钟数值均以 `文件:行号` 或日志行为出处；无法确认的硬件控制保持 disabled。
- 不绕过 verified boot / AVB / TEE / Keymaster / Gatekeeper / 文件加密；不读取或导出密钥；不修改用户凭据。
- 真机实验须在具备恢复路径与明确授权的前提下进行；离线候选镜像不构成可刷写承诺。

## 许可

内核派生代码与补丁：GPL-2.0（与上游 kernel/common 一致，保留原作者与版权声明）。本仓库文档：CC BY 4.0。详见 `LICENSE`。
