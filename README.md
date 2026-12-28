# Redmi Note 8 Pro · GKI 5.15

[![CI](https://github.com/ljj13/begonia_kernel_5.15/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ljj13/begonia_kernel_5.15/actions/workflows/ci.yml) [![Kleaf](https://github.com/ljj13/begonia_kernel_5.15/actions/workflows/full-build.yml/badge.svg?branch=main)](https://github.com/ljj13/begonia_kernel_5.15/actions/workflows/full-build.yml) ![Kernel 5.15.216](https://img.shields.io/badge/kernel-5.15.216-2463a5) ![ARM64](https://img.shields.io/badge/arch-arm64-526479) ![Experimental](https://img.shields.io/badge/status-experimental-b45309)

Experimental Android GKI 5.15 kernel port for Xiaomi Redmi Note 8 Pro (begonia) — MediaTek MT6785 / Helio G90T. Real-device bring-up, hardware driver porting, USB diagnostics and reproducible Kleaf builds.

**5.15 内核已在真机启动，并通过 USB 连续采集超过 15 分钟。** 目前验证的是诊断环境，尚未验证 5.15 能启动完整 Android 桌面。本仓库提供源码、补丁和测试工具，不提供日用刷机包。

[真机记录](#真机记录) · [硬件支持](#硬件支持) · [构建](#构建) · [路线图](#路线图) · [技术报告](docs/TASK_REPORT.md)

## 真机记录

![Redmi Note 8 Pro 真机 USB Dashboard：5.15.216，连接 901.1 秒，73 次 PONG，1 次 CRC 错误，零重连](docs/images/begonia-live.png)

*Windows Dashboard 实时截图，裁切自 E5 采集过程。图中是第 901.1 秒的状态，并非最终统计。*

- **长时采集**：同一次连接累计活跃 **948.196 秒**，收到 78 次 PONG，23 项命令中 22 项响应。早期出现 1 次 CRC 错误、序号缺口 290，`VERSION` 超时。连接持续不等于零丢帧。
- **最近一次真机实验**：E6 启动后 USB 串口已枚举，Windows 采集器解码失败，没有取得 LIVE 会话。重启后从持久化内核日志确认，SPI5 以 5 MHz 访问触摸芯片时读到全 `FF`，驱动停止固件下载。实验后已恢复原系统。
- **当前进度**：P3-C.52 已完成 E9 Android 启动观测候选的离线构建。保留原 HyperOS Android 16 ramdisk，尚未完成签名验证或真机启动。下一次硬件验证优先使用独立的 E7.1 识别诊断目标。

完整实验条件、故障和恢复记录见[技术报告](docs/TASK_REPORT.md) §48、§54、§86；新候选见 §88–91。

## 硬件支持

目标设备为小米 Redmi Note 8 Pro（`begonia`），采用 MediaTek MT6785 / Helio G90T，配备 ARM64 八核 CPU、Mali-G76 GPU、UFS 存储和 1080 × 2340 屏幕。下表只评价本项目的 **5.15** 路径，不把原厂系统表现或模拟器结果算作真机通过。

| 子系统 | 状态 | 已有证据与限制 |
| --- | --- | --- |
| 内核启动、持久化日志 | 真机验证 | 诊断环境启动，能从 ramoops 回读启动故障 |
| USB PHY、MTU3、CDC ACM | 真机验证 | 枚举、双向命令、保活和实时 Dashboard；不等同于 Android ADB |
| UFS、RTC、看门狗 | 部分可用 | 已观察到 UFS 主机和看门狗绑定、RTC 读数；动态分区挂载另需验证 |
| 电池、PMIC、充电芯片 | 部分可用 | 可读部分电压和电流；MT6360 通信仍有错误，主动 FGADC 的校准和独占权未确认 |
| Novatek NT36672A 触摸 | 开发中 | SPI 识别仍受阻；SRAM、IRQ、多点输入路径已编译，尚无真机坐标 |
| 原生 DRM、DSI 与 Mali GPU | 编译通过 | 有独立显示和 Panfrost 目标，未验证硬件加速或完整显示链 |
| Android 启动与兼容层 | 编译通过 | 已接入启动观测和接口统计，未证明 HAL、解密或图形服务就绪 |
| 完整通话、相机成像及日用系统 | 未实现 | 部分外围实验不能替代端到端功能 |

## 从 4.14 到 5.15

原厂 **4.14** 内核与设备树描述板级接线、供电时序和厂商接口。项目以 **Android Common Kernel `android14-5.15`** 为新基线，逐项适配这些硬件依赖，不直接加载 4.14 的二进制驱动。GKI 是工程基线，不代表已取得 GKI 认证。

两种启动路径回答不同的问题：

- **诊断路径**：独立 initramfs → USB Gadget → Windows Collector → 浏览器 Dashboard。在 Android 服务启动前也能定位硬件问题。
- **Android 路径**：原系统 ramdisk → Android init → 挂载与服务启动。利用内核事件和持久化日志观测，不把进程执行当作服务就绪，也不绕过 AVB、SELinux、加密或认证。

## 构建

### 复现内核源码

在 Linux 或 WSL2 中准备 Git、Bash 和可访问 Android 上游的网络。以下命令将固定的 ACK 基线与[有序补丁](patches/)组合，并校验生成的 Git tree。

```bash
git clone https://github.com/ljj13/begonia_kernel_5.15.git
cd begonia_kernel_5.15
work=$(mktemp -d)
bash scripts/fetch_base.sh "$work/common"
```

**只使用新建目录。** [重建脚本](scripts/fetch_base.sh)会强制检出并清理目标目录。这里只重建 `common`，不包含完整 Kleaf 工具链。

### 完整 Kleaf 构建

在有 Actions 权限的仓库中，可通过 [Full build](.github/workflows/full-build.yml) 手动运行，或使用已登录的 GitHub CLI。下面显式指定触摸识别目标，不使用工作流默认值：

```bash
gh workflow run full-build.yml --ref main \
  -f target=//common:kernel_aarch64_begonia_p349_e71_dist \
  -f lto=thin -f jobs=4 -f dry_run=false
```

在已按工作流准备好匹配工具链和补丁树的 GKI 工作区根目录，可直接运行：

```bash
tools/bazel run --lto=thin --jobs=4 \
  //common:kernel_aarch64_begonia_p349_e71_dist -- --dist_dir="$PWD/out/begonia"
```

其他目标在 [BUILD.bazel](kernel/src/BUILD.bazel) 中定义。普通 CI 检查源码与补丁一致性；完整构建验证指定目标的编译和链接。两者都不能替代设备测试。

| 目录 | 用途 |
| --- | --- |
| [kernel/src](kernel/src/) | 移植相关文件快照，供阅读和比对，并非完整内核树 |
| [patches](patches/) | 从固定上游重建移植树的补丁序列 |
| [scripts](scripts/) | 构建、静态检查、镜像验证和溯源 |
| [tools](tools/) | 主机测试、[采集器](tools/usb_diag_collector/)、[Dashboard](tools/usb_diag_web/) 与离线分析 |
| [docs](docs/) | [主报告](docs/TASK_REPORT.md)与分阶段历史资料 |

## 路线图

1. 用只读识别目标核对 SPI5 引脚、片选时序、状态字节与完整芯片 ID，同时定位 MT6360 应答失败原因。
2. 在芯片和面板身份均可信后，验证触摸固件、IRQ 及多指坐标；独立校准电量计与热敏电阻。
3. 在签名和恢复条件满足后，验证 Android 两阶段 init、UFS 与动态分区、APEX、服务启动、SystemUI 和 `boot_completed`。

## 参考与贡献

基于 [Android Common Kernel](https://android.googlesource.com/kernel/common/) 和 [Kleaf](https://android.googlesource.com/kernel/build/+/refs/heads/main/kleaf/)，板级移植参考 [Xiaomi 内核源码](https://github.com/MiCode/Xiaomi_Kernel_OpenSource)、[Dinolek / mt6785-mainline](https://github.com/Dinolek/mt6785-mainline) 和 [mkukuruza / mt6785-linux](https://github.com/mkukuruza/mt6785-linux)。感谢[本仓库贡献者](https://github.com/ljj13/begonia_kernel_5.15/graphs/contributors)及上游维护者。

欢迎通过 [Issues](https://github.com/ljj13/begonia_kernel_5.15/issues) 提交可复现的问题。请说明目标、构建环境、预期与实际结果，区分主机测试和真机证据。提交补丁时同步更新源码快照和重建校验；请勿上传序列号、凭据、分区镜像或未脱敏日志。

**许可**：内核派生代码及补丁采用 GPL-2.0；文档、脚本及身份记录按 CC BY 4.0 授权。详见 [LICENSE](LICENSE)。
