# gki_probe —— 与设备无关的 GKI 外部模块冒烟测试

这个目录**只证明一件事**：本项目的 Rusty/标准 GKI 5.15 内核（`//common:kernel_aarch64`）
能够接受一个未签名的外部 `.ko`，并让它通过 modpost、vermagic、modversions CRC、
protected-exports 四道闸门加载起来。

**它不证明任何 MT6785 驱动可被外置。** 见文末"边界"。


## 编译期坑：`compiler-version.h` file not found（2026-11-12 实测）

首跑 `tools/bazel build //example_modules:gki_probe` 会在 44 s 后失败：

```
<built-in>:1:10: fatal error: '<execroot>/common/include/linux/compiler-version.h' file not found
#include "<execroot>/common/include/linux/compiler-version.h"
make[3]: *** [.../common/scripts/Makefile.build:287: ../example_modules/gki_probe.o] Error 1
```

**原因**：内核的 `LINUXINCLUDE`（`common/Makefile:528`）带
`-include $(srctree)/include/linux/compiler-version.h`，而沙箱里只有**声明过的输入**；
`ddk_module` 若不声明内核头文件依赖，这个头文件不会进沙箱。

**解法**（与 `build/kernel/kleaf/docs/ddk/errors.md:126-180` 官方排障条目一致）：

```python
ddk_module(
    name = "gki_probe",
    kernel_build = "//common:kernel_aarch64",
    srcs = ["gki_probe.c"],
    out = "gki_probe.ko",
    deps = ["//common:all_headers_aarch64"],   # ← 缺这行就报上面的错
)
```

`//common:all_headers_aarch64` 是 ACK 里的 `ddk_headers`（`common/BUILD.bazel:641`），
提供 `arch/arm64/include`、`arch/arm64/include/uapi`、`include`、`include/uapi`
四个 `linux_includes`，并把头文件登记为输入。

这条属于**项目侧 BUILD 定义缺陷**，不是 Kleaf 环境缺陷，也不是 MT6785 相关结论。

## 文件

| 文件 | 作用 |
|---|---|
| `gki_probe.c` | 唯一的源文件；创建 `/proc/gki_probe`（只读），打印内核 release、magic、nonce、jiffies、ktime |
| `BUILD.bazel` | Kleaf/DDK 定义：`ddk_module` + `kernel_module_group` + `kernel_modules_install` |
| `Makefile` | 只为 legacy `kernel_module()` / 手工 `make M=` 路径存在；DDK 不读它 |
| `README.md` | 本文件 |

## 用到的 KMI 符号（全部已在 `sources/gki/common/android/abi_gki_aarch64.stg` 里核对）

`proc_create`、`proc_remove`、`single_open`、`single_release`、`seq_read`、`seq_lseek`、
`seq_printf`、`seq_puts`、`ktime_get`、`init_uts_ns`、`jiffies_64`、`get_random_u32`（**GPL-only**）、`_printk`。

`get_random_u32` 是刻意挑的：它只对 `MODULE_LICENSE("GPL")` 的模块可见。把 license
改成 `"Proprietary"` 再加载，应当看到 GPL-only 符号拒绝（这是**预期内**的失败，
用它来区分"符号不在 KMI"和"符号 GPL-only"两种错误）。

## 构建

Kleaf 只能构建工作区内的 package，所以先拷进 GKI 工作区：

```bash
cp -r tools/example_module \
      /home/Fog/projects/begonia-gki-5.15/sources/gki/example_modules

cd /home/Fog/projects/begonia-gki-5.15/sources/gki
tools/bazel build //example_modules:gki_probe
# 产物：bazel-bin/example_modules/gki_probe.ko
```

也可直接产出可安装目录：

```bash
tools/bazel run //example_modules:gki_probe_install -- --destdir=$PWD/out/example_modules
```

## 真机/模拟器验证（只读命令，不写分区）

```bash
insmod gki_probe.ko            # 预期 dmesg: "gki_probe: loaded, see /proc/gki_probe (kernel 5.15.x-...)"
cat /proc/gki_probe            # 预期含 uts_release / magic 0x00006785 / nonce / jiffies_64
cat /sys/module/gki_probe/parameters/magic
lsmod | grep gki_probe
dmesg | tail -5
modprobe -r gki_probe          # 或 rmmod gki_probe
```

判定标准（四条全过才算"外部模块通路成立"）：

1. `insmod` 成功，dmesg 无 `disagrees about version of symbol`、无 `module verification failed`；
2. `cat /proc/gki_probe` 能读，`uts_release` 与 `uname -r` 一致；
3. `cat /sys/module/gki_probe/parameters/magic` 返回 `0x6785`；
4. `rmmod` 成功，`/proc/gki_probe` 消失。

失败对照表（爆炸信息 → 结论）：

| 内核报错 | 含义 |
|---|---|
| `disagrees about version of symbol module_layout` | 内核与 `Module.symvers` 不是同一次构建（CRC 不匹配） |
| `disagrees about version of symbol <foo>` | 同上，且 `<foo>` 的 ABI 变了；说明你混用了两棵树 |
| `Unknown symbol foo (err -2)` | `foo` 不在 KMI：要么重写驱动用通用 API，要么走改 core 的非标路线 |
| `Unknown symbol foo (err -22)` / `GPL only symbol` | `foo` 是 GPL-only，license 不是 GPL |
| `module verification failed` | 该内核开了强制签名（GKI 默认不开） |
| `exec format error` | 架构/vermagic 不匹配 |

## 边界（必须读）

**本模块编译并加载成功 ≠ MT6785 适配成功。** 它没有覆盖：

1. 任何 Mediatek 私有 API（`mtk_*` 在 KMI 里命中 **0**，见 `docs/GKI_KMI_FEASIBILITY.md` §5）；
2. 早启动依赖（clk/pinctrl/regulator/PMIC/GIC/timer/early console 都必须在 `/vendor` 挂载前可用，只能内建）；
3. 存储栈（eMMC/UFS 是 init 挂载 `/vendor` 的前提）；
4. IOMMU / 显示 / DRM 的真实符号面（`drm_*` 有 461 个在 KMI，但 MTK 的 `mtk_drm_*` 一个都没有）；
5. DT 绑定与 probe 顺序（本模块不注册 `platform_driver`，不消费 DT）；
6. 一个模块一个 `.ko` 的单体化程度（真实 vendor 驱动常是几十个 `.ko` 互相依赖，需要 `kernel_module_group` + 依赖排序）。

它唯一的价值：把"工具链/符号面/加载通路"从"驱动能不能改好"里**切出来**单独验证。
