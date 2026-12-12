状态：PASS — 四项要求均已按「文件/API/节点」计数落地（4.19→5.15 需动代码的调用点 899 处、其中真实失效 892 处；依赖私有 API 的目录 70 个；需重写 binding/补 SoC 数据的 DTS 节点 68 个），工作量估算给出区间并单列 3 个必须从零写的子系统；估算人日部分属 SPECULATION。

# 4.19 → 5.15 迁移面量化（MT6785 / begonia）

> 本文只谈"迁移工作量"，不复述 `refsrc.md` 的仓库清点与 begonia≠rosemary 硬件差异。
> 编写：refsrc-audit（task-8）。全部结论带 `文件:行` 证据，标注 CONFIRMED / LIKELY / SPECULATION / NOT_FOUND。
> 全程零 git 网络操作（仅本地 grep/读文件）。

## 0. 三个关键数字与一句话结论

| 指标 | 数字 | 口径 |
|---|---|---|
| 需改的内核 API 调用点 | **899** 处（340 文件） | 4.19 MT6785 可达范围（排除其它 SoC 变体目录），注释剥离后计数 |
| 依赖 MTK 私有跨模块 API 的目录 | **70** 个（B3 29 + B4 41） | `drivers/misc/mediatek` 114 目录，排除其它 SoC 子目录后 115 个扫描单元 |
| 需重写 binding / 补 SoC 数据的 DTS 节点 | **68** 个（B 类） | 4.19 `mt6785.dts` 链 701 节点 + 4.14 `begonia.dts` 链 24 节点 |
| 5.15 完全无对应驱动的 DTS 节点 | **593** 个（C 类） | 同上 |
| 可直接使用的 DTS 节点 | **64** 个（A 类，其中 46 个是通用 DT 设施） | 同上 |
| 全 MTK 子树 API 命中（含其它 SoC 变体） | 1,345 处 / 569 文件 | 若整棵树照搬则多出 446 处纯开销 |

**一句话结论**：这不是"打补丁级"迁移。5.15 上游对 MT6785 的支持面是 **零**（全树 `mt6785`/`mt6853` 命中数 = 0，CONFIRMED），必须把 4.19 的 MTK 私有路径整体搬过来并对 899 个必失效 API 调用点做机械改造，同时为显示、连接、GPU 三个子系统重写/重新导入——这三块在上游 5.15 没有任何可复用的对应实现。

### 0.1 对 Lead 任务清单的四处纠正（重要，避免误估工作量）

| Lead 清单中的项 | 实测结论 | 证据 |
|---|---|---|
| `file_operations.ioctl` 在 5.15 被移除 | **不成立**：4.19 根本没有 `.ioctl`（4.14 也没有），5.15 也没有。MTK 树里的 87 处 `.ioctl =` 全是别的结构体（`tty_operations`/`rtc_class_ops`/私有 ops）| 4.19 `include/linux/fs.h:1818-1819`；4.14 `:1740-1741`；5.15 `:2114-2115`（三版均只有 `unlocked_ioctl`/`compat_ioctl`）。样本 `uart/uart.c:2337`、`rtc/mtk_rtc_common.c:915` |
| `class_create` 5.15 起单参 | **不成立**：5.15 仍是两参，单参是 6.4+ | 5.15 `include/linux/device/class.h:279-283 #define class_create(owner, name)` |
| `get_user_pages` 需迁移 | **不成立**：两版签名相同（5 参，含 `vmas`）；只有 `get_user_pages_remote` 少了 `tsk` 参 | 4.19 `include/linux/mm.h:1539`；5.15 `:1905`；remote 4.19 `:1535-1541` vs 5.15 `:1897-1903` |
| `DEFINE_SEMAPHORE`/`spi_master`/`kernel_read`/`kmap_atomic`/`pwm_*`/`regulator_*`/`clk_*`/`dma_alloc_coherent`/`copy_from_user`/`timespec64` 需迁移 | 均**非阻塞**（5.15 仍有同名或兼容别名）| `include/linux/semaphore.h:29`(4.19)/`:28`(5.15)；`include/linux/spi/spi.h:1541 #define spi_master spi_controller`；`include/linux/highmem.h:110 kmap_atomic`；`include/linux/pwm.h:347/373/392` |

另有两条口径警告：
- **grep 数会高估**：4.19 MTK 子树有 55 个 .c 调用 `init_timer/setup_timer`，但**只有 1 个**被同目录 Makefile 引用，其余 54 个是未编译死代码（`logs/refsrc/gap_timer_built.txt`，CONFIRMED）。
- **口径差异**：`1,345` 是整棵 4.19 MTK 子树（含 mt6893/mt6873/mt6853 等 18 类其它 SoC 目录），`899` 才是 begonia 会走到的范围。

## 1. API 迁移清单（逐项计数）

### 1.1 数据来源与口径

- 源树：`sources/ref/xiaomi-mt6785-dev_lineage-24.0`（4.19.325，`30485853fa89e394dbc3852b1e79c11a8b74f28c`）。
- 目标树：`/home/Fog/gki-common-ref`（5.15.216，`afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`，shallow）。
- 范围：`drivers/misc/mediatek/**` + `drivers/power/supply/mediatek/**`，`.c/.h` 共 **8,590 文件 / 155.2 MB**；`drivers/misc/mediatek` **114 目录**。
- 计数：先剥离 `/* */` 与 `//` 注释，再按正则出现次数计数（`logs/refsrc/gap_counts_authoritative.txt`，脚本 70）。
- 范围一致性校验（CONFIRMED）：`begonia_user_defconfig` 里 `CONFIG_(MTK|MEDIATEK)*[ym]` 共 **129 项**；`rosemary_defconfig` 同口径 **123 项**；4.19 MTK 子树 `Makefile` 有 **118 个 obj- 条目**。即"配置的 129 项 ↔ 118 个编译单元 ↔ 114 个目录"三者同一量级。

### 1.2 真的会编译失败/必须改的 13 类（按 MT6785 可达范围排序）

| # | 机制 | 4.19（MT6785 范围） | 5.15 状态 | 替代写法 | 结论 |
|---|---|---|---|---|---|
| 1 | `proc_create` / `proc_create_data` | 177 文件/384 处 + 38/78 | 第 4 参从 `const struct file_operations *` 改为 `const struct proc_ops *` | 为每个 proc 用户包一层 `struct proc_ops`（`.proc_read/.proc_write/.proc_open`） | CONFIRMED |
| 2 | `do_gettimeofday` | 78 文件/135 处 | **已删**（5.15 include/kernel 全 0 命中） | `ktime_get_real_ts64(&ts64)`（`include/linux/timekeeping.h:43`） | CONFIRMED |
| 3 | `set_fs()` | 16 文件/84 处 | arm64 **已删**（仅 `include/asm-generic/uaccess.h:113` 留给非 arm64） | 删除"地址空间门控"，改用 `copy_to_user`/`uaccess_*` 直通 | CONFIRMED |
| 4 | `debugfs_create_*` 返回值 | 4 文件/67 处赋给变量 | 返回类型 `struct dentry *` → **`void`** | 去掉赋值与判空 | CONFIRMED |
| 5 | `access_ok()` 3 参 | 22 文件/42 处 | 3 参 → **2 参** | `access_ok(addr, size)`（`arch/arm64/include/asm/uaccess.h:71`） | CONFIRMED |
| 6 | `getnstimeofday` | 19 文件/26 处 | **已删** | `ktime_get_ts64` | CONFIRMED |
| 7 | `init_timer` / `setup_timer` / `init_timer_deferrable` | 13/15 + 2/2 + 3/11 | 宏**已删**（5.15 `include/linux/timer.h` 只剩 `timer_setup:145`、`from_timer:157`） | `timer_setup(&t, cb, flags)` | CONFIRMED |
| 8 | `rtc_time_to_tm` | 10 文件/15 处 | **已删** | `rtc_time64_to_tm(time, &tm)`（`include/linux/rtc.h:26`） | CONFIRMED |
| 9 | `ksys_open` / `ksys_lseek` / `ksys_close` | 2 文件/27 处 | **已删**（`ksys_read/ksys_write` 仍在） | `filp_open`/`vfs_llseek`/`filp_close` | CONFIRMED |
| 10 | `get_user_pages_remote` | 3 文件/3 处 | 去掉 `tsk` 参数 | 删第 1 参 | CONFIRMED |
| 11 | `get_user_pages` | 5 文件/7 处 | 签名未变，但 5.15 对 `FOLL_*`/`vmas` 语义更严 | 逐个复核，多数可直接用 | LIKELY |
| 12 | `->mmap_sem` | 1 文件/2 处（`pseudo_m4u/pseudo_m4u.c:1004/:1074`） | 改名 `mmap_lock` | `mmap_read_lock/…_unlock` | CONFIRMED |
| 13 | `current_kernel_time` | 1 文件/1 处 | **已删** | `ktime_get_real_ts64` / `ktime_get_coarse_real_ts64` | CONFIRMED |
| 附 | `flush_cache_all` | 0 处（8 处全是注释） | arm64 无该符号 | 无需动作 | CONFIRMED（NOT a blocker） |
| 附 | `class_create` 155 文件/161 处 | 两版同签名 | — | 无需动作 | CONFIRMED |

**合计（MT6785 范围）= 899 站点 / 340 文件**；其中注释剥离后的分布见 `logs/refsrc/gap_scope_filter.txt`。

### 1.3 5.15 头文件证据（可直接引用的声明行）

- 时间：4.19 `include/linux/timekeeping32.h:9 do_gettimeofday(struct timeval *)`、`:23 current_kernel_time(void)`、`:43 getnstimeofday(struct timespec *)`；5.15 `include/linux/timekeeping.h:42 ktime_get_ts64(struct timespec64 *)`、`:43 ktime_get_real_ts64(struct timespec64 *)`。
- RTC：4.19 `include/linux/rtc.h:37 rtc_time_to_tm(unsigned long, struct rtc_time *)`；5.15 `include/linux/rtc.h:25 rtc_tm_to_time64`、`:26 rtc_time64_to_tm`。
- uaccess：4.19 `arch/arm64/include/asm/uaccess.h:38 get_ds()`、`:39 get_fs()`、`:41 set_fs(mm_segment_t)`、`:108 #define access_ok(type, addr, size)`；5.15 同文件 `:71 #define access_ok(addr, size)`，`set_fs/get_fs/get_ds` 全无。
- procfs：4.19 `include/linux/proc_fs.h:50 proc_create(...const struct file_operations *...)`；5.15 `:113 proc_create(...const struct proc_ops *...)`。
- debugfs：4.19 `include/linux/debugfs.h:116 struct dentry *debugfs_create_u32(...)`；5.15 `:121 void debugfs_create_u32(...)`。
- timer：4.19 `include/linux/timer.h:133 #define timer_setup`；5.15 `:145`；两版均无 `#define init_timer` / `#define setup_timer`（这也是为什么 54/55 个调用点从来没编译过）。
- gup：4.19 `include/linux/mm.h:1539 get_user_pages(...)`；5.15 `:1905` 同签名；`get_user_pages_remote` 4.19 `:1535-1541`（带 `tsk`）vs 5.15 `:1897-1903`（无 `tsk`）。

### 1.4 调用点样本（改造时按此模式批量处理）

| 机制 | 样本（`文件:行`） |
|---|---|
| `do_gettimeofday` | `drivers/misc/mediatek/base/power/spm_v4/mtk_spm_dpidle.c:397`、`:557`；`base/power/hps_v3/mtk_hps_core.c:58` |
| `getnstimeofday` | `drivers/misc/mediatek/ccmni/ccmni.c:254`、`:259`、`:422` |
| `set_fs(KERNEL_DS)` | `elliptic/elliptic.c:668`、`:682`；`apusys/midware/1.1/mdw_sched.c:597`、`:616` |
| `proc_create` | `thermal/…`（187 处，最大户）、`iommu/m4u_secure.c:583`、`freqhopping/mtk_freqhopping_drv.c:485`、`:494` |
| `init_timer/setup_timer` | `timer/timesync/archcounter_timesync.c:206`、`timer/timesync/mtk_sys_timer.c:424`、`mdp/cmdq_test.c:285` |
| `access_ok` | `sspm/sspm_sysfs.c:39`、`sspm/v2/sspm_sysfs.c:42`、`devinfo/devinfo.c:201` |
| `debugfs` 赋值 | `mdla/1.0/mdla_debug.c:264`、`:266`、`:268`、`:270` |
| `ksys_open/close` | `sensors-1.0/sensor_cal/sensor_cal_file_io.c:149`、`:173`、`:184`、`:197` |

### 1.5 补充：Lead 清单里"形态未变"的 API（计数已给，结论是**不必批量改**）

| API 族 | 4.19 命中（文件/处，全树口径） | 5.15 状态（已逐个查头文件） | 是否需要改 |
|---|---|---|---|
| `tasklet` / `DECLARE_TASKLET` | 51 / 128 | 仍在：`include/linux/interrupt.h:607 DECLARE_TASKLET`、`:706 tasklet_init`、`:708 tasklet_setup` | 否（可选现代化为 `tasklet_setup`） |
| legacy GPIO（`gpio_request`/`gpio_direction_*`） | 59 / 330 | 仍在：`include/linux/gpio.h`（5,423 B，含 `gpio_request` 声明） | 否 |
| `gpiod_*` | 3 / 12 | 仍在（`include/linux/gpio/consumer.h`） | 否 |
| `ktime_get_*` | 152 / 686 | 仍在：`include/linux/timekeeping.h:42 ktime_get_ts64`、`:43 ktime_get_real_ts64`、`:177 ktime_get_mono_fast_ns` | 否 |
| `timespec64` | 34 / 79 | 仍在；且 4.19 树里 `struct timespec`（非 64 位）**0 处** | 否 |
| `dma_alloc_coherent` | 52 / 99 | 同签名：5.15 `include/linux/dma-mapping.h:432` vs 4.19 `:704` | 否 |
| `platform_driver.probe`（`int (*)(struct platform_device *)`） | 514 / 571 | 同签名：5.15 `include/linux/platform_device.h:215` vs 4.19 `:187` | 否（但 i2c/spi 的 `probe_new` 形态要单独看） |
| `DEFINE_SEMAPHORE` | 113 / 136 | 单参同名：`include/linux/semaphore.h:28`(5.15) / `:29`(4.19) | 否 |
| `struct file_operations` 定义 | 518 文件 / 986 处；`.unlocked_ioctl =` 201/206、`.compat_ioctl =` 185/187、`.llseek =` 296/647 | 三个回调签名两版相同 | 否 |

> 结论：Lead 清单里"`tasklet`/`gpiod_*`/`probe`/`ktime`/`timespec64`/`dma_alloc_coherent`/`DEFINE_SEMAPHORE` 要迁移"这几项**不构成工作量**；真正的工作量集中在 §1.2 的 13 类（892 个必须改的站点）+ 表外 7 处 `get_user_pages` 复核。

## 2. 私有框架可移植性分级（`drivers/misc/mediatek` 114 目录）

### 2.1 判据

- **B1 纯数据/表，无 .c**：可直接搬（多为 dtsi/寄存器表）。
- **B2 只依赖公共内核 API**：判定为"不 include 私有头"（引号本地 include 或 `<mt-plat/…>` 均算私有；`<linux/soc/mediatek/…>` 算公共）。
- **B3 依赖 MTK 私有跨模块 API**：必须整包搬（A 目录 call B 目录，`EXPORT_SYMBOL` 2,798 处、跨目录私有 include 11,117 处）。
- **B4 还命中 5.15 已删机制**：在 B3 基础上必须重写 API 层。
- 范围：排除 18 类其它 SoC 子目录（mt6739/6765/6768/6771/6779/6781/6833/6853/6873/6885/6893/2701/2712/8167/8173/8183/8192/8195）。过滤后 **5,038 文件**在范围内，**3,552 文件**被排除（`logs/refsrc/gap_scope_filter.txt`）。

### 2.2 结果（MT6785 口径，`logs/refsrc/gap_tiers_scope.txt`）

| 档 | 判定 | 目录数 | 文件数 | 行数 | 已删机制站点 | 处理动作 |
|---|---|---|---|---|---|---|
| B1 | 无 .c，纯数据/表 | **11** | 136 | 107,227 | 0 | 直接搬 |
| B2 | 无私有头，只用公共 API | **34** | 534 | 180,387 | 114 | 改 114 处 API 后可搬 |
| B3 | 私有 API，无已删机制 | **29** | 559 | 638,033 | 0 | 整包搬 + 头文件打通 |
| B4 | 私有 API + 已删机制 | **41** | 3,809 | 2,360,209 | 778 | 先改 API 层，再整包搬 |

- B1：`cache, camera_security, chip, dws, emi_bwl, gpu, hdmi, include, mmp, mu3phy, otp`
- B2：`accdet, atf, btif, cam_cal, conn_md, debug_latch, devapc, elliptic, ext_gic, flashlight, gate_ic, hifi4dsp_spi, iommu, leakage_table_v2, lens, log_store, mboot_params, mddp, memory-amms, mmqos, nfc, performance, power_throttling, ppm_v3, qos, rps, sensor, sensors-1.0, spi_slave_drv, srclken_rc, sync, tee_sanity, twam, videocodec`
- B3（29 个目录 / 559 文件 / 638,033 行，无已删机制但依赖私有头；整包搬即可，不必改 API）：
  `pmic`（228 文件/479,055 行，最大户，94 个私有头）、`lcm`（121/81,262）、`adsp`（40/7,873）、`smi`（29/10,658）、`dvfsrc`（17/3,357）、`cm_mgr`（16/5,447）、`dcm`（15/7,661）、`leds`（14/5,790）、`mmdvfs`（12/7,007）、`clkbuf`（8/2,874）、`power`（6/2,009）、`vdec_fmt`（6/1,701）、`devmpu`（5/777）、`pwm`（5/3,387）、`uart`（5/3,488）、`c2k_usb`（4/2,929）、`subpmic`（4/930）、`vibrator`（4/619）、`dfd`（3/281）、`pmic_wrap`（3/3,931）、`sda`（3/1,445）、`cirq`（2/1,344）、`dbgtop`（2/559）、`extcon`（2/799）、`cqdma`（1/773）、`emi_mpu`（1/94）、`irtx`（1/280）、`rt-regmap`（1/1,646）、`usb2jtag`（1/57）。
- B4（41）：`apusys audio_ipi auxadc base cameraisp ccci_util ccmni ccu cmdq connectivity devinfo dramc eccci emi ext_disp freqhopping geniezone gud imgsensor jpeg lpm m4u masp mcupm mdla mdp pseudo_m4u rtc scp slbc sspm thermal timer trusted_mem typec upower_v2 usb20 video vow vpu` + `drivers/power/supply/mediatek`

B4 站点密度（top，`文件:行` 级证据在 `gap_tiers_scope.txt`）：

| 目录 | 站点 | 文件 | 行数 | 主要机制 |
|---|---|---|---|---|
| thermal | 210 | 160 | 90,352 | `proc_create` 187、`do_gettimeofday` 19 |
| base | 76 | 605 | 204,797 | `proc_create` 31 + 18、`do_gettimeofday` 20 |
| apusys | 71 | 252 | 60,056 | `debugfs` 赋值 39、`getnstimeofday` 9 |
| imgsensor | 52 | 392 | 375,919 | `do_gettimeofday` 34、`proc_create` 18 |
| connectivity | 44 | 883 | 759,989 | `proc_create` 26、`init_timer` 9、`access_ok` 5 |
| m4u | 34 | 52 | 33,046 | `proc_create_data` 31 |
| cameraisp | 30 | 73 | 140,968 | `proc_create` 30 |
| mdla | 28 | 16 | 6,473 | `debugfs` 赋值 28 |
| audio_ipi | 23 | 58 | 16,718 | `set_fs` 20 |
| video | 20 | 157 | 121,642 | `proc_create` 9、`set_fs` 6 |
| power/supply/mediatek | 17 | 82 | 98,301 | `proc_create` 14 |

> 注：B2 的 114 个站点 + B4 的 778 个站点 = **892**，而 §1 的 headline 是 **899**：差的 7 处是 `get_user_pages()`（签名两版相同、只需复核、不必须改）。即 **真正必须改的调用点 = 892**，899 是「必须动代码」的含余量口径。

> 与"全树口径"（不排其它 SoC：B1 6 / B2 5 / B3 42 / B4 61，B4 7,561 文件、4,528,109 行）相比，过滤后 B4 从 61 降到 41：另外 20 个目录（`btif, cam_cal, conn_md, devapc, elliptic, iommu, log_store, mddp, mu3phy, nfc, performance, pmic, ppm_v3, rt-regmap, sensor, sensors-1.0, smi, subpmic, twam, vdec_fmt, videocodec`）的已删站点**全部落在其它 SoC 子目录内**，因此在 MT6785 口径下退回 B2/B3；它们仍要整包搬，但**不必为 API 改造花时间**。

### 2.3 跨模块耦合规模（决定"整包搬"而非"挑着搬"）

- `EXPORT_SYMBOL*` **2,798 处**；跨目录私有 include **11,117 处**（全树口径）。
- 因此 B3/B4 共 70 个目录只能作为整体移植，无法"按驱动裁片"。CONFIRMED（`gap_dirs.csv` 的 priv_hdr/exports 列）。

## 3. DTS 迁移面

### 3.1 解析链与节点计数

| 链 | 文件数 | compatible 节点 | 备注 |
|---|---|---|---|
| 4.19 `arch/arm64/boot/dts/mediatek/mt6785.dts` | 9 | **701** | 含 `bat_setting/mt6785_battery_prop{,_dim2_ext,_table}.dtsi`、`v1/mt6359.dtsi`、`v1/mt6360{,_pd}.dtsi`、`cust_mt6785_msdc.dtsi`、`trusty.dtsi` |
| 4.14 `arch/arm64/boot/dts/mediatek/begonia.dts` | 6 | **24** | begonia.dts / begonia-mt6785.dtsi / xiaomi-mt6785-common.dtsi / cust_mt6785_touch_1080x2160.dtsi / novatek-nt36xxx-spi.dtsi / cust_mt6785_camera.dtsi |

合计 **725 个 compatible 节点**（4.19 链 701 + begonia 链 24），两条链各自全量参与分类；按 unique compatible 去重后为 **635** 个（CSV 里 14 行是同一 compatible 同时出现在两条链、节点数只记一次的统计口径差异，不影响下面的分链计数）。

### 3.2 三类计数（严格口径，`logs/refsrc/gap_dts_strict.txt`）

| 类 | 含义 | unique | 节点 | 处理 |
|---|---|---|---|---|
| **A 能直搬** | 5.15 的 of_match/`of_device_is_compatible` 里能精确匹配 | 23 | **64** | 直接搬；其中 46 个是通用 DT 设施（`syscon` 18、`arm,cpu/idle-state/clock/pool/opp` 等），18 个是真实驱动匹配（sysirq 1、mt6765-spi 8、mt6577-uart 2、mt6577-uart-dma 1、mt8183-ufshci 1、mt8183-ufsphy 1、mtk-xhci 1、mtu3 1、generic-tphy-v2 1、goodix,gt1151 1） |
| **B 需重写 binding / 补 SoC 数据** | 5.15 有驱动，但无 mt6785 数据或 binding 语义不同 | 48 | **68** | 见 3.3 |
| **C 5.15 无对应驱动** | 5.15 全树无该 compatible 的驱动 | 564 | **593** | 随 B3/B4 目录整体搬；绑定可沿用，但驱动必须带过来 |

分链：4.19 链 A/B/C = 63/67/571；4.14 begonia 链 A/B/C = 1/1/22。

### 3.3 B 类 68 节点明细（按子系统）

| 组 | unique | 节点 | B 的理由（5.15 证据） |
|---|---|---|---|
| smi / memory | 26 | 26 | `drivers/memory/mtk-smi.c` 存在，但 larb 表无 mt6785（`smi_larb0-11`、`smi_common`、`smi_common_ao`、`axi2acp_smi_common`、`fmem_smi`、`mm_vpu_m*_smi_common`） |
| iommu / smi-iommu | 11 | 14 | `drivers/iommu/mtk_iommu.c` of_match 仅 mt2712/mt6779/mt8167/mt8173/mt8183/mt8192-m4u；4.19 用 `mediatek,iommu_v0`（2 节点）+ `mm_iommu`/`vpu_iommu` 各 5 节点 |
| mmc / storage | 4 | 4 | `drivers/mmc/host/mtk-sd.c:597` 的 of_match 只有 mt6779-mmc，**无 mt6785-mmc**；4.19 `mt6785.dts:3257/:3269` 用 `mediatek,mt6785-mmc`，`:3252 msdc0_top` |
| i2c | 3 | 13 | `drivers/i2c/busses/i2c-mt65xx.c:410-416` of_match 无 mt6785（4.19 用 `mediatek,i2c` ×10、`i2c1_imm`、`i2c_common`） |
| mt6360 / pmic | 6 | 6 | 5.15 有 `mfd/mt6360-core.c:615`（`mediatek,mt6360`）、`power/supply/mt6360_charger.c`（`mt6360-chg`）、`usb/typec/tcpm/tcpci_mt6360.c`（`mt6360-tcpc`）、`regulator/mt6360-regulator.c`；**无** `leds/flash/leds-mt6360.c`，且 4.19 的 `mt6360_pmu_core/chg/fled/rgbled/adc` 五个 child 节点需按 upstream MFD cell 重写 |
| pinctrl | 2 | 2 | `drivers/pinctrl/mediatek/` 有 mt6765/mt6779，**无 mt6785**（4.19 `mt6785.dts:750`）；`usb_c_pinctrl` 同理 |
| 其它 | 3 | 3 | `md_auxadc`（`mt6577_auxadc.c` 无 mt6785）、`cmdq-bdg-test`（`mailbox/mtk-cmdq-mailbox.c` 有通用驱动）、`mt-cpufreq`（`cpufreq/mediatek-cpufreq.c:532-542` of_match 无 mt6785，`:561` 直接报 "Machine is not compatible with mtk-cpufreq"） |

### 3.4 Lead 点名的四项 binding 实测

| 项 | 实测 | 证据 | 结论 |
|---|---|---|---|
| `interrupt-parent = <&sysirq>` | 5.15 **有** 对应驱动 | `drivers/irqchip/irq-mtk-sysirq.c:235 IRQCHIP_DECLARE(mtk_sysirq, "mediatek,mt6577-sysirq", mtk_sysirq_of_init)`；4.19 dts 用 `sysirq` 3 处，全在 `mt6785.dts` | 归 A（能直搬），CONFIRMED |
| `mtkfb` 私有 panel binding | 5.15 **完全不存在** | 5.15 全树 `mtkfb` 命中 0；显示只剩 `drivers/gpu/drm/mediatek` 26 文件/9,926 行（mt2701/mt8167/mt8173/mt8183 数据） | 归 C（21 节点：`mt6785.dts` 2 + `xiaomi-mt6785-common.dtsi` 19），CONFIRMED |
| `mediatek,mt8183-ufshci` | 5.15 **已有驱动** | `drivers/ufs/host/ufs-mediatek.c:45`；4.19 用 `mt6785.dts:3281`；UFS phy `mt8183-ufsphy` → `drivers/phy/mediatek/phy-mtk-ufs.c:205` | 归 A，但需给 ufs-mediatek 补 mt6785 的 ufshci version/quirk 数据 → 实际按 B 备料（LIKELY） |
| `mediatek,iommu_v0` vs 5.15 `mtk_iommu` | binding 语义不同，5.15 用 `mediatek,mtXXXX-m4u` + `mediatek,larb` | `drivers/iommu/mtk_iommu.c` of_match 无 mt6785；4.19 `mt6785.dts` 的 14 个 `mediatek,larb` 节点需改造成 upstream larb 描述 | 归 B（14+2 节点），CONFIRMED |

### 3.5 构建机制缺口（会阻塞整条 DTB 流水线）

- 4.19/4.14 都用 `CONFIG_BUILD_ARM64_APPENDED_DTB_IMAGE=y` + `CONFIG_BUILD_ARM64_DTB_OVERLAY_IMAGE_NAMES="mediatek/rosemary"|"mediatek/begonia"`（`rosemary_defconfig:1-4`、`begonia_user_defconfig:654-655`）。
- 5.15 的 `scripts/Makefile.lib` 与 `arch/arm64/boot/dts/mediatek/Makefile` 对 `DTB_OVERLAY`/`APPENDED_DTB` **均 0 命中**（CONFIRMED）→ 该 Android/MTK 构建扩展必须自己补（估 3–5 人日，且影响所有设备树变体）。

## 4. 工作量估算

### 4.1 子系统 × 文件 × 人日（粗表）

估算依据：① 该系统在 4.19 MT6785 范围内的文件/LOC（`logs/refsrc/gap_subsys*.txt`、`gap_tiers_scope.txt`）；② 已删 API 站点密度；③ 5.15 有没有可复用的上游对应实现（有 → 按"改造+接线"，无 → 按"整包搬"，注明）。人日按"1 人熟悉 MTK 私有框架、每天有效产出 300–800 行等效代码"折算，含调试与返工；**全部属 SPECULATION**，误差 ±50%。

| 子系统 | 4.19 MT6785 范围体量 | 5.15 可复用性 | 估算人日 |
|---|---|---|---|
| 显示（DDP/DSI + mtkfb + LCM 面板） | video 157 文件/121,642 行（`video/mt6785` 119/92,123）+ lcm 121/81,262 + ext_disp 27/10,000 ≈ **305 文件/212,904 行** | **零**（`mtkfb` 0 命中；DRM 无 mt6785；无 LCM 框架） | 90–150（必须从零写/重写） |
| 连接（connsys/WMT：WiFi/BT/FM/GPS） | connectivity 883 文件/**759,989 行**（wlan 483/583,828、gps 162/25,343、bt 47/32,423、fm 57/32,380、common 119/81,357、connfem 15/3,926） | **零**（5.15 `drivers/net/wireless/mediatek` 只有 mt76/mt7601u；`drivers/bluetooth/btmtk.c` 不存在） | 70–120（必须从零写/重写） |
| GPU（Mali-G76 kbase） | 4.14 `gpu_mali/mali_bifrost` 1,961 文件/728,951 行 | **零**（5.15 无 `drivers/gpu/arm`；panfrost 不支持 G76/0x908x） | 30–60（外部导入 + 适配，非自研） |
| 相机（imgsensor + cameraisp + cam_cal） | imgsensor 392/375,919 + cameraisp 73/140,968 + cam_cal | 部分（v4l2 框架在，MTK ISP 私有） | 80–140 |
| PMIC / 充电 / TypeC | pmic 228/**479,055** + typec 74/45,878 + upower_v2 + power/supply 82/98,301 ≈ 380 文件/620,000 行 | **较好**（mt6359 MFD+regulator+RTC+codec、mt6360 MFD/ADC/chg/reg/tcpc 上游已有；缺 leds-mt6360、无 mt6785-pwrap） | 50–90 |
| 电源管理（SPM/LPM/DVFS） | base 605/204,797（MT6785 范围）+ lpm 334/79,747（含其它 SoC 子目录） | 无（`mtk-scpsys`/thermal 无 mt6785） | 50–90 |
| 音频 | sound/soc/mediatek 375/264,611 + audio_ipi 58/16,718 + adsp 40/7,873（MT6785 范围） | 部分（`sound/soc/codecs/mt6359.c`、`mt6359-accdet.c` 上游有，机器驱动无 mt6785） | 40–70 |
| 触控/指纹 | input/touchscreen/mediatek 218/205,814（含 focaltech/goodix 多套） | 部分（`goodix.c:1390` 有 gt1151；begonia 用 focaltech `mediatek,ts_focal` 私有） | 40–70 |
| Modem（CCCI/ECCCI/CCMNI） | eccci 112/48,587 + ccmni + ccci_util | 无（CCCI 私有，需 MTK 5.15 分支） | 40–70 |
| 视频编解码 | videocodec 31/15,863 + vdec_fmt 8/1,935 + video/…/videox | 无（上游是 venus/vdec 私有） | 25–45 |
| 热管理 | thermal 160/90,352 | 无（`mtk_thermal` 无 mt6785） | 25–40 |
| 存储（eMMC/UFS） | MTK 主机控制器（`drivers/mmc/host/mtk-sd.c` 等）+ `scsi/ufs` 38/32,606；4.19 侧 eMMC/UFS 主要由 dts 描述，控制器驱动与上游同源 | **好**（mtk-sd 有 mt6779、ufs-mediatek 有 mt8183，补数据即可） | 12–22 |
| 核心基础设施（clk/pinctrl/irqchip/devapc/smi/iommu/pwrap） | `drivers/clk/mediatek` 241/143,176 + `drivers/pinctrl/mediatek` 55/60,546 + `drivers/irqchip`（含 MTK sysirq/cirq，全目录 98/33,342） | 部分（clk-mt6779/mt6765 在、`clk-mt6785.c` 不在；pinctrl mt6785 不在；pwrap 有 mt6873） | 30–60 |
| NFC | nfc 4/2,555 + `drivers/p73-spi`（4.14 有 4 个 SoC 目录）+ st21nfc | 无（`drivers/nfc/nxp-nci` 不匹配 P61/P73） | 10–20 |
| 传感器/杂项（sensors-1.0 等） | sensors-1.0 + sensor + log_store 等 ≈ 140 文件/60,000 行 | 部分（IIO 框架在，MTK 私有校准/工厂模式不在） | 20–35 |
| 构建/DTS/GKI 集成 | 725 dts 节点 + overlay 机制 + GKI ABI/KMI + 模块分组 | 无（DTB_OVERLAY 扩展缺失；GKI 5.15 模块列表需重写） | 25–45 |
| **机械 API 改造**（13 类，899 站点） | 340 文件 | — | 15–25 |
| **合计** | — | — | **≈ 650–1,150 人日（30–53 人月）** |

### 4.2 三个"不可复用、必须从零写"的子系统

1. **显示**：5.15 完全没有 MTK fbdev（`mtkfb` 0 命中）也没有 LCM 面板框架；`drivers/gpu/drm/mediatek` 只覆盖到 mt8183，且 MT6785 的 DDP/DSI 必须新写 DRM bridge/panel 驱动或整体保留 mtkfb。证据：`mtkfb` 全树 0；`drm/mediatek` 26 文件；4.14 `video/mt6785/videox/mtkfb.c` 系列。
2. **连接（connsys/WMT 栈）**：5.15 无任何 mediatek 无线/蓝牙/连接子系统驱动（`drivers/net/wireless/mediatek` 只有 mt76 系列、无 `btmtk.c`、无 `drivers/misc/mediatek/connectivity`）。4.19 侧该子系统 883 文件/759,989 行、44 个已删站点，只能整体搬 + 对接 5.15 的 cfg80211/bluez。
3. **GPU（Mali-G76）**：5.15 无 kbase，panfrost 无 G76 GPU id（0x908x）支持。必须从 ARM 取 5.15 兼容的 kbase 导入并与 begonia 的 GPU 电源/时钟/thermal 节点对接。

> 备选第 4 个：**Modem（CCCI）**——私有度同样高，若 MTK 不为 MT6785 提供 5.15 分支，也需重写。

## 5. 不确定项与未取证（避免误用）

| 项 | 状态 | 说明 |
|---|---|---|
| 上表人日估算 | SPECULATION | 没有同类"MTK 4.19→GKI 5.15 全量移植"的公开工时基线；按 LOC 与 API 密度折算，±50% |
| MTK 是否有 MT6785 的 5.15 BSP 可用 | NOT_FOUND | 本任务禁止 git 网络操作，未检索厂商 5.15 分支；若存在（如某些 mt6853/mt6873 5.15 分支），工作量可下降 30–50% |
| `ufs-mediatek` 能否直接吃 MT6785 | LIKELY | binding 对得上（`mt8183-ufshci`），但需补 MT6785 的 version/limit 数据，未在硬件上验证 |
| mt6359 上游 regulator 表是否覆盖 begonia 的 12+ 路 LDO/BUCK | LIKELY | `drivers/regulator/mt6359-regulator.c` 用的是 `regulators` 子节点通用表，具体轨数需逐条比对（本轮未做） |
| `init_timer` 那 54 个死文件是否真的不参与编译 | LIKELY | 判据是"同目录 Makefile 未引用"；若通过上层 Makefile 的 `obj-y += dir/` 间接引用则仍会编译，需在真编译时确认（未做编译验证） |
| 899 站点里有多少是 `#if 0` 或死分支 | NOT_FOUND | 只剥离了整行注释，未做预处理求值 |
| DTS 里 C 类 593 节点是否全部必要 | NOT_FOUND | 例如 `trusty.dtsi` 的节点在 5.15 可能整段不需要；需在 begonia 板上逐项验收 |

## 6. 复现方式（全部本地，无网络）

```bash
# 脚本原件在 Windows 侧 D:\Project\REDMI\__wsl\refsrc\，WSL 内路径 /mnt/d/Project/REDMI/__wsl/refsrc/
# 统一执行方式（脚本带 CRLF，必须先 sed 去掉再跑）：
run() { wsl -d Ubuntu-24.04 -- bash -lc "sed 's/\r$//' /mnt/d/Project/REDMI/__wsl/refsrc/$1 > /tmp/x.py; python3 /tmp/x.py"; }

# 1) API 计数（4.19 MTK 子树，注释剥离）→ logs/refsrc/gap_counts_authoritative.txt
run 70_authoritative_counts.py
# 2) 范围过滤（排除 18 类其它 SoC 目录）→ logs/refsrc/gap_scope_filter.txt（899 vs 446）
run 81_scope_filter.py
# 3) 目录四档分级（过滤后）→ logs/refsrc/gap_tiers_scope.txt
run 82_tiers_scope.py
# 4) DTS 严格分类 → logs/refsrc/gap_dts_strict.txt / gap_dts_compat_final.csv
run 60_strict_classes.py
# 5) B 类清单 / binding 支撑 / SoC 覆盖 / 声明行
run 61_b_list.py ; run 50_binding_checks.py ; run 55_socdata.py ; run 54_extra_checks.py
```

## 7. 日志清单

| 文件 | 内容 |
|---|---|
| `logs/refsrc/gap_trees.txt` | 两棵树版本/哈希/规模校验 |
| `logs/refsrc/gap_counts_authoritative.txt` | 全树 API 计数（1,345 站点） |
| `logs/refsrc/gap_scope_filter.txt` | 作用域过滤（899 vs 446） |
| `logs/refsrc/gap_tiers_scope.txt` | 过滤后四档分级 + B3/B4 明细 |
| `logs/refsrc/gap_dts_strict.txt` | DTS 严格分类（A/B/C）+ A 类全表 |
| `logs/refsrc/gap_dts_compat_final.csv` | 635 个 compatible 的逐条分类与证据行 |
| `logs/refsrc/gap_decl_lines.txt` / `gap_more_decl.txt` / `gap_decl.txt` | 4.19/5.15 声明行对比 |
| `logs/refsrc/gap_samples.txt` | 调用点样本（文件:行） |
| `logs/refsrc/gap_bindings.txt` | 具体 binding 的 4.19 用量与 5.15 支撑 |
| `logs/refsrc/gap_socdata.txt` | 5.15 各驱动 of_match 的 SoC 覆盖面 |
| `logs/refsrc/gap_audio_misc.txt` | 音频/杂项上游覆盖 |
| `logs/refsrc/gap_timer_built.txt` | 计时器死代码判定（54/55 未编译） |
| `logs/refsrc/gap_subsys2.txt` / `gap_subsys3.txt` | 各子系统文件/LOC |
| `logs/refsrc/gap_dirs.csv` | 114 目录逐条统计 |

## 8. 给 Lead 的三个数字（摘要用）

1. **899** 个需动代码的 API 调用点（MT6785 可达范围，340 文件；其中 892 处真实失效、7 处仅需复核；若整树照搬则 1,345）。
2. **70** 个目录依赖 MTK 私有跨模块 API 必须整包搬（其中 41 个还要先重写 API 层）。
3. **68** 个 DTS 节点需重写 binding/补 SoC 数据（另有 593 节点 5.15 无对应驱动、64 节点可直接搬）。
