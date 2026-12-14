# P3-A 首次真机启动实验（第一次尝试）证据记录

时间：2026-12-14 12:35:23 – 12:38:42（+08:00，Asia/Singapore）
执行人：lead（自动化），设备：REDMI Note 8 Pro / begonia（MT6785）

## 0. 结论摘要

- Bootloader **接受**了 v3 镜像：`fastboot flash boot` 返回 `Sending 'boot' (16966 KB) OKAY` / `Writing 'boot' OKAY`，退出码 0。
- 写入后 `fastboot reboot` 正常返回；随后 **120 秒内该设备在 Windows 上没有任何 USB 枚举**（无 adb、无 fastboot、无 MTK preloader/BROM `VID_0E8D`），PnP 日志中最后一次到达是 12:33:06（写入前的 bootloader 接口）。
- 未取得串口日志（无串口硬件），因此**不能**判定内核是否执行、也不能判定停在哪个阶段；只能确认“LK 接受镜像并尝试启动，之后设备再未以 USB 设备身份出现”。
- 恢复：待设备重新进入 fastboot 后回刷 `__boot_stock.img`（尚未完成，见 §6）。

## 1. 设备身份与前置状态（写入前）

| 项 | 值 | 来源 |
|---|---|---|
| adb serial | `pnq47xf6899t4huc` | `adb devices -l` |
| 型号 / 代号 | REDMI Note 8 Pro / `begonia`（vendor device 亦 `begonia`） | `getprop ro.product.*` |
| 另一台干扰设备 | `3FYBB24914202624` `BKY-W20N`（HWBKYN，非本项目） | 已用 `-s` 全程排除 |
| ROM | Android 16 / `BP2A.250605.031.A3`（第三方 Suzaku 系统） | `ro.build.*` |
| `ro.boot.flash.locked` / `verifiedbootstate` | `1` / `green`（ROM 侧属性，判定为定制 ROM 上报，非权威） | `getprop` |
| fastboot `unlocked` / `secure` | **`yes` / `no`**（bootloader 侧权威判定） | `fastboot getvar all` |
| boot 分区 | `partition-size:boot = 0x4000000`（67,108,864 B）、`raw data`、`slot-count=0` | `getvar` |
| 电量 | `battery-voltage: 4207mV`、`battery-soc-ok: yes` | `getvar` |
| bootloader 版本 | `begonia-fa23f1804-20210701104236-202205`，`version 0.5`，`tokenversion 2` | `getvar all` |
| `max-download-size` | `0x8000000`（134,217,728 B）> 镜像 17,373,184 B | `getvar all` |

## 2. 镜像与恢复件哈希（写入前复核）

| 文件 | 字节 | SHA-256 |
|---|---|---|
| v3 实验镜像 `begonia-p3a-v3-boot.img` | 17,373,184 | `4370a4b341ea51bce265f8f2cb89c398da819e2f17d5ca0f68edfa8d81866302` |
| 恢复件 `__boot_stock.img` | 67,108,864 | `4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84` |

两者与 P3-A 报告/交付目录记录一致；v3 已通过 `scripts/verify_boot_image.py` 15/15 结构校验。

## 3. 写入

```
12:35:23  fastboot devices = [pnq47xf6899t4huc  fastboot]
12:35:24  unlocked: yes ; battery 4207mV
12:35:26  pnp_before = USB\VID_18D1&PID_D00D\PNQ47XF6899T4HUC | Android Bootloader Interface
12:35:27  Sending 'boot' (16966 KB)  OKAY [0.471s]
12:35:27  Writing 'boot'              OKAY [0.039s]
12:35:27  Finished. Total time: 0.558s   (exit 0)
12:35:27  Rebooting                   OKAY [0.000s]
```

写入范围：仅 `boot`（`sdc34`）。未触碰 bootloader、preloader、vbmeta、super、userdata、分区表。

## 4. 启动观察（120 s，3 s 粒度）

- 12:35:30 – 12:38:42：`adb devices` 中只有另一台设备 `3FYBB24914202624`；本机 `pnq47xf6899t4huc` **始终未出现**。
- `fastboot devices` 全程为空 → LK **没有**回落到 fastboot 等待。
- PnP 过滤 `VID_18D1|VID_2717|VID_0E8D|VID_22D9|VID_05C6` 全程为空 → 无 Android/小米/联发科 USB 身份出现。
- 写入前最后一次 PnP 到达事件为 12:33:06（`USB\VID_18D1&PID_D00D`，bootloader 接口）；写入后再无任何到达事件。

## 5. 解读（严格区分证据与推断）

**已证实**：LK 校验/接受镜像并跳转（否则会报错或停留 fastboot）；跳转后设备在 120 s 内没有建立任何 USB 连接。

**未证实**：内核是否执行、执行到哪一阶段、是否 panic、屏幕状态。黑屏/无枚举**不能**单独证明内核启动成功，也不能证明内核完全没跑（内核可能已执行但在 USB 初始化前就挂死，或 `console=tty0` 下屏幕无输出且 USB 未初始化）。

**可诊断的失败信息**：本轮 **未取得**。原因：无串口硬件；板级 DTB 无 `ramoops` 节点（P2 已记录），掉电/挂死后无 pstore；USB 未枚举 → 无 adb/last_kmsg。

## 6. 恢复（已完成）

| 时刻 | 事件 |
|---|---|
| 12:45 左右 | 用户人工长按电源强制断电，再按“音量下 + 电源”进入 FASTBOOT（屏幕显示 FASTBOOT） |
| 12:55:05 | `fastboot devices` = `pnq47xf6899t4huc`；`getvar product=begonia`、`unlocked=yes` |
| 12:55:05 | `fastboot flash boot __boot_stock.img` → `Sending 'boot' (65536 KB) OKAY [1.779s]` / `Writing 'boot' OKAY [0.146s]`，exit 0 |
| 12:55:05 | `fastboot reboot` → `Rebooting OKAY` |
| 13:14:55 | 重新连接后 adb 恢复，`getprop` 复核：`ro.product.device=begonia`、`ro.product.model=REDMI Note 8 Pro`、`ro.build.display.id=BP2A.250605.031.A3`、`sys.boot_completed=1`、`uptime=1203.64s`、`/proc/version=Linux 4.14.356-openela-rc1-Suzakukernel-V2 ... Clang 21.0.0 #1 SMP PREEMPT`、`ro.boot.bootreason=SSPM_reboot` |

**结论：恢复成功**——回刷的 stock boot 与实验前同一内容（SHA-256 `4fe9e846…`），设备已正常运行原系统（4.14.356 Suzaku），adb 可用。

## 7. 用户目视现象（补充）

- 实验重启后到人工进 FASTBOOT 之前：**全程黑屏，没有出现任何 logo**。

## 8. 最终判定

| 验收目标 | 结论 |
|---|---|
| Bootloader 是否接受目标镜像 | **是**（flash 两级 OKAY；reboot 后未回落 fastboot） |
| Linux 5.15 内核是否获得执行 | **未证实** |
| 最早可确认的初始化阶段 | **未知**；可确认的最早节点 = “LK 已接受镜像并跳转” |
| 是否出现可诊断的失败信息 | **无**（无串口、DTB 无 ramoops、USB 未枚举） |
| 实验后设备能否恢复正常运行 | **可以** |

## 9. 附：写入边界声明

仅对 `boot`（`sdc34`）执行一次实验写入 + 一次恢复写入；未触碰 bootloader、preloader、vbmeta、super、userdata、分区表；未执行 unlock/lock；未整机回刷。

## 附录 A：原始轮询日志（logs/boot_exp_20261214_123523.log，前 34 行 + 末 6 行）

```text
12:35:23.401 === EXPERIMENT START serial=pnq47xf6899t4huc ===
12:35:23.547 img_sha256=4370a4b341ea51bce265f8f2cb89c398da819e2f17d5ca0f68edfa8d81866302 bytes=17373184
12:35:23.793 stock_sha256=4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84 bytes=67108864
12:35:23.907 fastboot_devices=[pnq47xf6899t4huc	 fastboot]
12:35:23.999 unlocked=unlocked: yes|Finished. Total time: 0.001s
12:35:24.085 battery=battery-voltage: 4207mV|Finished. Total time: 0.001s
12:35:26.520 pnp_before=USB\VID_18D1&PID_D00D\PNQ47XF6899T4HUC|Android Bootloader Interface
12:35:26.527 === FLASH boot ===
12:35:27.175 flash> Sending 'boot' (16966 KB)                          OKAY [  0.471s]
12:35:27.179 flash> Writing 'boot'                                     OKAY [  0.039s]
12:35:27.181 flash> Finished. Total time: 0.558s
12:35:27.185 flash_exit=0
12:35:27.187 === VERIFY slot state after write ===
12:35:27.267 fastboot_devices_after_flash=[pnq47xf6899t4huc	 fastboot]
12:35:27.269 === REBOOT ===
12:35:27.347 reboot> Rebooting                                          OKAY [  0.000s]
12:35:27.349 reboot> Finished. Total time: 0.001s
12:35:32.138 t+  3s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:35:36.942 t+  6s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:35:41.802 t+  9s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:35:46.608 t+ 12s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:35:51.452 t+ 15s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:35:56.176 t+ 18s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:36:00.979 t+ 21s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:36:05.735 t+ 24s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:36:10.431 t+ 27s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:36:15.402 t+ 30s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:36:20.347 t+ 33s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:36:25.281 t+ 36s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:36:30.266 t+ 39s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:36:35.197 t+ 42s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:36:40.111 t+ 45s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:36:45.055 t+ 48s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:36:50.005 t+ 51s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
...
12:38:37.161 t+117s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:38:42.022 t+120s adb_own=[] adb_all=[3FYBB24914202624	device] fb=[] pnp=[]
12:38:42.023 === OBSERVATION WINDOW END ===
12:38:42.090 fastboot_devices_final=[]
12:38:42.151 adb_final=[3FYBB24914202624	device]
12:38:42.152 LOG=D:\Project\REDMI\__wsl\p7\boot_exp_20261214_123523.log
```

## 附录 B：恢复验证输出（原始命令输出节选）

```text
=== devices ===
pnq47xf6899t4huc	 fastboot
=== identity ===
product: begonia
unlocked: yes
=== RESTORE stock boot ===
Sending 'boot' (65536 KB)                          OKAY [  1.779s]
Writing 'boot'                                     OKAY [  0.146s]
Finished. Total time: 1.933s
exit=0
=== reboot ===
Rebooting                                          OKAY [  0.001s]

=== 恢复后 adb 复核（13:14:55）===
begonia
REDMI Note 8 Pro
BP2A.250605.031.A3
1
green
SSPM_reboot
1
1203.64 8672.66
Linux version 4.14.356-openela-rc1-Suzakukernel-V2 (wuxinG90@Wuxin-Builds) (Android (14054515, +pgo, +bolt, +lto, +mlgo, based on r563880c) Clang version 21.0.0) #1 SMP PREEMPT Fri Aug 7 20:34:17 CST 2026
```
