# begonia_kernel_5.15

[![ci](https://github.com/ljj13/begonia_kernel_5.15/actions/workflows/ci.yml/badge.svg)](https://github.com/ljj13/begonia_kernel_5.15/actions/workflows/ci.yml)

Redmi Note 8 Pro（`begonia`，MediaTek MT6785 / Helio G90T）内核移植工程：把原厂 Android 4.14 内核移植到
ACK/GKI `5.15.216-android14-11`（Kleaf 构建）。

仓库同时承担**源码管理、补丁体系、构建与验收脚本、全部技术报告**的职责。内核代码以「固定上游 base commit +
可逐位复现的补丁序列」方式管理，克隆本仓库即可完整重建移植成果，而不只是拿到报告。

---

## 当前状态（截至 2026-12-19，P3-C.9 收口）

| 项 | 状态 |
|----|------|
| 真机启动（授权实验，v16 / 原厂 Suzaku 启动镜像） | ⚠️ 内核日志到 **31.72 s**：first-stage mount、second-stage `init`、`servicemanager` / `hwservicemanager` / `vold` / `vdc` 已启动；随后被 TOPRGU 看门狗硬件复位 |
| 最长真机内核日志证据 | **31.722750 s**（v16，pstore console 88,306 B）；v17（内核喂狗）真机观察 ~68 s 无自动复位，但恢复后 pstore 为空（NOT_CAPTURED，未证明突破 31 s） |
| Android 用户态 | ❌ 受阻于 vendor Keymaster：`android.hardware.keymaster@4.0::IKeymasterDevice/default` 未注册（vendor beanpod HAL + Microtrust TEE），`vold` 等待 `android.security.maintenance`，Zygote / system_server / SurfaceFlinger 未启动 |
| UFS 2.1 | ✅ 真机 link_startup / probe_hba / scsi_add_host / 3 LUN 成功（v13–v16 日志）；偶发 refclk ack 告警，无 I/O 错误 |
| 显示 | ✅ p3e2 真机 simpledrm Route A 彩条 + 阶段号可见（VERIFIED）；实时 Dashboard 与原生 MT6785 DRM/KMS DT 归一化仅离线构建 |
| USB Device | ✅ p3d3 真机 PHY power_on / MTU3 probe / `musb-hdrc` UDC 注册成功；Gadget 枚举未真机到达；本轮已用最新源码重建 USB 诊断 initramfs 与内核（离线） |
| 触摸 / 电源监测 / TEEI / ION / HWRNG | 🟡 代码、Kconfig、host 测试与离线构建完成；真机运行均 **UNVERIFIED**（本轮禁止新镜像上机） |
| 看门狗 | ✅ 根因已证：bootloader 使能的 TOPRGU 31 s 强制复位；patch 0032 接入 `mtk_wdt`，0038 改用 watchdog core 对齐喂狗并输出 TOPRGU 诊断 |
| 最新内核代码 | common HEAD `75f51ade0d418306b7394b684b8fc34806aacc00`，tree `0472f369fcf2168bff2e6cb4c50aa5b1af1fbe24`，补丁 0001–0049 |
| CI | ✅ `.github/workflows/ci.yml` 4/4 jobs success；`full-build.yml` 在 `ubuntu-latest` 托管 Runner 上真实完成 Kleaf Thin-LTO 全量构建（约 12–15 分钟） |

> 真机实验仅在用户显式授权的实验轮进行，每次实验后恢复已验证的原厂 Suzaku boot。本轮（P3-C.9）所有新候选镜像**仅离线交付**，未刷写设备。
> 详细证据、命令、日志摘录与遗留问题全部集中在 [`docs/TASK_REPORT.md`](docs/TASK_REPORT.md)（头部为当前状态，§30/§31 为本轮与上一轮）。

---

## 仓库结构

```
patches/          内核移植补丁 0001–0049（基于固定上游 base commit 的连续补丁序列）
kernel/src/       补丁涉及的 181 个文件在 HEAD 的完整快照（便于直接阅读/比对）
scripts/          构建、校验、打包、溯源、CI 门禁脚本（bash + python3）
tools/            Host 测试与配套工具（dt_compat_test、boot_state_test、ion_compat_test、
                  usb_diag_initramfs、usb_diag_collector、example_module）
configs/          各候选配置片段的快照
docs/             TASK_REPORT.md（唯一主报告）+ PROGRESS.md 等历史/阶段文档
identities/       base/head commit、tree hash、provenance、SHA-256 清单等身份证据
.github/workflows/ CI：身份复现、DTS/Kconfig 检查、源码溯源、静态门禁、完整 Kleaf 构建
```

## 复现源码树

```bash
# 拉取固定 base commit（浅克隆）并依次应用 patches/*.patch，最后校验 tree hash
bash scripts/fetch_base.sh /tmp/begonia-5.15
# 期望：EXPECTED_TREE = 0472f369fcf2168bff2e6cb4c50aa5b1af1fbe24，TREE_IDENTICAL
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
| `kernel_aarch64_begonia_diag_dist` | + `begonia_gki_diag.config` | 带早期诊断/统一启动状态的 v18 主线候选（本轮主线 full-build 目标） |
| `kernel_aarch64_begonia_usb_diag_dist` | + `begonia_gki_usb.config` | USB Device（MT6785 PHY + MTU3 + UDC + Gadget/ConfigFS/FunctionFS）；普通与诊断镜像共用 |
| `kernel_aarch64_begonia_display_dist` | + `begonia_gki_display.config` | Route A simpleDRM + 实时启动 Dashboard（`begonia_boot_ui`） |
| `kernel_aarch64_begonia_native_drm_dist` | + `begonia_gki_native_drm.config` | 原生 MT6785 DRM/KMS（mmsys/mutex/OVL/RDMA/DSI/PHY/panel/LM36273），不含 simpledrm |
| `kernel_aarch64_begonia_vendor_dist` | + `begonia_gki_vendor.config` | vendor 兼容（legacy `/dev/ion` shim、DMA-BUF heaps、Microtrust TEEI vendor 驱动） |
| `kernel_aarch64_begonia_touch_dist` | + `begonia_gki_touch.config` | Novatek NVT-ts SPI 触摸驱动（MT6785 SPI5） |
| `kernel_aarch64_begonia_power_dist` | + `begonia_gki_power.config` | MT6359 AUXADC 只读电源/温度监测 |

### Host 测试

```bash
# DT 兼容层（48→65 项，含 UFS/regulator/USB/display/early marker 归一化）
make -C tools/dt_compat_test LIVE_DTB=logs/p3c3_fdt_live_now.bin run
# 统一启动状态框架
make -C tools/boot_state_test test
# ION/dmabuf heaps 兼容层（x86_64 与 qemu-aarch64）
make -C tools/ion_compat_test self-test
# USB 诊断 initramfs（QEMU 用户态模拟 + 协议测试）
make -C tools/usb_diag_initramfs sim protocol
# 配套 Windows 采集工具自测
python tools/usb_diag_collector/collector.py self-test
# TEEI 移植对象 host 编译检查
bash scripts/tee_host_check.sh
```

## 持续集成

`.github/workflows/ci.yml`（每次 push / PR）：`identity`（补丁重放 + tree hash）、`static`（DTS 编译 + Kconfig 检查）、`gate`（静态准入报告）、`source-archive`（SHA-256 清单）。

`.github/workflows/full-build.yml`（`workflow_dispatch`：`target` / `lto` / `jobs`）：在 `ubuntu-latest` 上执行真实 Kleaf 构建，
产出版本化 dist、`SHA256SUMS`、provenance 与 artifacts；`concurrency` 保证同一分支串行。

## 身份

| 项 | 值 |
|----|----|
| 上游 base | `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`（GKI `android14-5.15`） |
| 移植 HEAD（common） | `75f51ade0d418306b7394b684b8fc34806aacc00` |
| tree hash | `0472f369fcf2168bff2e6cb4c50aa5b1af1fbe24` |
| 补丁 | `patches/0001`–`0049`（49 个补丁，181 个文件快照） |
| 工具链 | Kleaf hermetic clang（见 `identities/` 内 provenance） |

## 边界与声明

- 本仓库不包含 MTK 闭源固件、vendor blobs、分区镜像、签名私钥、设备序列号或任何个人数据。
- 所有硬件寄存器/中断/时钟数值均以 `文件:行号` 或日志行为出处；无法确认的硬件控制保持 disabled。
- 不绕过 verified boot / AVB / TEE / Keymaster / Gatekeeper / 文件加密；不读取或导出密钥；不修改用户凭据。
- 真机实验须在具备恢复路径与明确授权的前提下进行；离线候选镜像不构成可刷写承诺。

## 许可

内核派生代码与补丁：GPL-2.0（与上游 kernel/common 一致，保留原作者与版权声明）。本仓库文档：CC BY 4.0。详见 `LICENSE`。