# P1 Novatek touch — Agent A handoff (p3c27)

日期：2026-12-25。范围严格为源码/离线 host 测试；没有 adb/fastboot、串口、实验 runner、授权、设备或分区操作，没有 git 提交，没有改 project docs、公共 BUILD.bazel、common/modules.bzl、arm64 configs、touchscreen 公共 Makefile/Kconfig、DT compat。

## 交付结论

- 真实驱动仅注册一个 `spi_driver`，OF 同时匹配 `xiaomi,spi-for-tp`、`novatek,NVT-ts-spi`、`novatek,nt36672a`。旧 `platform_driver`、`bus_find_device`、「borrowing unbound SPI child」、`spi_dev_put`、双 probe 路径已删除。live 形状下 SPI core 把 `spi5/touch_spi@0` 绑为唯一 transport；probe 再把 `/ts_novatek` 只当只读 vendor 配置源。mainline 风格子节点直接用自己的 Novatek 属性。所有权另有进程内互斥；同一片选已有其他 `spi_device` 所有者时返回 `-EBUSY`，deferred/failed 释放，正常 remove 释放。
- 未实现（明确残留）：「仅 root、没有可绑定 SPI child」的固件 DT 的主动 transport fallback。此形状不能合法交给标准 `spi_driver`，本改动不猜 SPI bus、不借 unbound child、不另建 controller；诊断为 T02/T03/T05 的 `NOT_PRESENT/FAILED`。retained vendor DT（`/ts_novatek` + `touch_spi@0`）不需要它。若 v30 固件证明只存在 root，需 lead 先在 DT compat/overlay 公开合法地产生唯一 `spidev`/Novatek child，或另批专门方案。
- 诊断 append-only 扩展；原输出键保留（`driver:`、`driver_bound:`、`input_registered:`、`firmware:`、`board:`、`power:`、`chip_id:`、`touch:`、`position:`、`trail:`）。新增 registration/ownership/transport/probe/pipeline_error/每阶段行。`board reset_gpio=unset` 不再把零初始化伪装成 GPIO 0；`power` 旧键仍表示 handle/state，不等于证明真实板级供电存在。
- 真实 arm64 单对象编译通过（LLVM=1，O=/tmp/touch-kbuild），见日志/哈希。未做整内核链接、v30 构建或真机验证。

## 实际改动/行数

common 相对 HEAD `a712b6be6`；common 中已有其他 agent 并行改动，以下只列本专项文件。

| 文件（common 相对路径或 project 路径） | 状态 | 行数/统计 |
|---|---|---|
| `sources/gki/common/drivers/input/touchscreen/novatek/nvt_ts_spi.c` | modified | 2068 行；git numstat +633/-383 |
| `sources/gki/common/drivers/input/touchscreen/novatek/nvt_ts_protocol.h` | new | 739 行；驱动和 host 测试共用同一协议/ID/门禁/trace/decoder 内联实现，无 Linux 依赖，故无需公共 Makefile 集成 |
| `sources/gki/common/drivers/input/touchscreen/begonia_touch_diag.c` | modified | 622 行；git numstat +262/-8 |
| `sources/gki/common/include/linux/begonia_touch_diag.h` | modified | 155 行；git numstat +76/-0。任务列 API 头为 drivers/input/touchscreen 下 `.h`，实际仓内公共头在 include/linux，必须在那里扩展才能编译；未改 Kconfig/Makefile |
| `tools/touch_test/Makefile` | new project | 20 行 |
| `tools/touch_test/mock_nvt_spi.h` | new project | 50 行 |
| `tools/touch_test/mock_nvt_spi.c` | new project | 140 行 |
| `tools/touch_test/test_touch.c` | new project | 404 行 |

测试源码在 project `tools/touch_test/`；临时 common/tools/touch_test（含早期 .o/test_touch）已删除；project/tools/touch_test 测试后 make clean。证据在 `evidence/p3c27/touch/`：host_test.log、kernel_compile.log、kernel_defconfig.log、kernel_olddefconfig.log、kernel_flags.txt、kernel_objects.sha256、diff_numstat.txt、line_counts.txt、changed.status、handoff.md。

## 旧实现/AE4 归因（仅静态与 retained evidence）

1. 「未链接」不被 v24.2 冻结产物支持：`artifacts/dist_p3c24_v242_combined_20261225_003053/.config` 有 `CONFIG_BEGONIA_TOUCH_DIAG=y`、`CONFIG_TOUCHSCREEN_NOVATEK_NVT_TS=y`、`CONFIG_SPI_MT65XX=y`、`CONFIG_FW_LOADER=y`、`CONFIG_OF=y`、`CONFIG_SPI_MASTER=y`。冻结 `System.map` 有 `nvt_ts_spi_probe/common/remove`、`nvt_ts_platform_probe` 以及 `__initcall...nvt_ts_init6`；`modules.builtin` 列 nvt_ts_spi.ko 和 diag。符号存在是链接证据，不等于 probe 已跑或绑定成功。
2. 旧匹配有两个入口：`spi_driver.of_match_table` 只有 Novatek compat，故 live `xiaomi,spi-for-tp` child 不会被它匹配；`platform_driver` 匹配 `/ts_novatek` 后 `bus_find_device(&spi_bus_type)` 查「未绑定」child、parent compat（含 mt6768）、有 controller。 若 child 尚未产生、父不匹配/禁用、或已被另一 driver 绑定，直接 `-EPROBE_DEFER`，且当时没有任何阶段记录。成功时仍不把 child 真正绑定，因此 child 仍 unbound，随后 spi_driver 若碰上 Novatek 风格 child可再次 probe；这是重复所有权设计缺陷，静态可证，不能断言 E4 真机发生了第二次 probe。
3. 旧 `platform_driver` 仅匹配 `novatek,NVT-ts-spi`，不匹配 `xiaomi,spi-for-tp` 的 platform root；真正 live child parent `mediatek,mt6765-spi` 在 `drivers/spi/spi-mt65xx.c:172` 有匹配项，`/spi5@11019000` 是通常 spi-mt65xx 注册流程产生的 child。它是否在 E4 probe 时就绪、或被别驱动占用，因 live FDT/运行日志缺失不能定论。
4. 即使进入旧 `nvt_ts_probe_common`，DT parse 返回 -EINVAL（旧 parse 要求 firmware name；live 的 config 在 root，若 child 参数传错就会失败）、pinctrl get/select、reset/irq GPIO claim/map、无中断、regulator 返回 `-EPROBE_DEFER`/enable 失败都发生在旧 `begonia_touch_diag_set_driver` 与 `set_board` 之前，故输出只能看到 `driver none`、`chip not_read`。旧 `set_driver` 仅在 input_register 后调用，不能把 `driver:none` 当作「根本没进入 probe」。
5. `docs/parts/p3c26_e4_evidence.json` 记录旧 `/proc/begonia_touch_diag`: `driver:none driver_bound:no input_registered:no handler registered firmware:not requested yet board reset_gpio=0 claimed=no irq_gpio=0 claimed=no pinctrl not_selected/suspend absent vddi/avdd absent chip_id:not_read`。这是一份历史真机读数，本专项没有重跑设备。`0 claimed=no` 是旧零初始化/仅后置更新，不可说 GPIO 编号 0 不存在或存在；`not_read` 只说明 ID setter 未被调用，不区分未进 probe、DT/GPIO/IRQ/regulator 前置失败或其它。
6. E3「ID 全 FF」来自任务转述，本次未找到可核哈希的原始 E3 记录，不独立证实。旧代码在 reset 后读六字节，对照 trim 表（仅局部 FF 是 vendor wildcard）；全 FF 不匹配并返回 -ENODEV，之后仍尝试注册 input、调度 fw worker，worker 虽检查 `chip_id_valid` 但旧 chip_id/ID 状态诊断不完整，resume 复用旧成功布尔。新代码 fail-closed 逐次 reset+ID，拒绝时不注册 input、不请求 firmware，每阶段列明。
7. live FDT 核哈希 BLOCKED：cleanup 后旧 logs 已删，retained frozen `mt6785-begonia.dtb` 经 `dtc -I dtb -O dts` 只得到约 20KB、没有 `ts_novatek/touch_spi/novatek` 节点（只匹配到 SPI clock-names），不能冒充 live FDT。可核的 vendor ref `sources/ref/begonia-dev_14.0/arch/arm64/boot/dts/mediatek/{begonia-mt6785.dtsi,novatek-nt36xxx-spi.dtsi,cust_mt6853_touch_1080x1920.dtsi}` 与 docs/p3g1_1_touch.md（引用了已删除 logs）支持形状：root Novatek config、spi child xiaomi。实际 E4 live FDT 哈希/内容未独立核实。

## T00..T17 实现

状态码严格分开：0 `NOT_ATTEMPTED`（显式初值；拒绝固件时可回设而不虚增 attempt）、1 `IN_PROGRESS`、2 `READY`、3 `NOT_PRESENT`、4 `DEFERRED`、5 `FAILED`。每 stage：state、最后 rc、最后时间戳 ns、attempts、deferred_count、error_count、first_error/last_error 及各自 ns、detail。全局：probe attempts/active/state/rc/started/finished、deferred total、first/last error stage/rc/ns。`-EPROBE_DEFER` 是 DEFERRED 不算错误；性能最佳努力错误用 note_error 保留但不抹掉 READY；错误历史跨 retry 保留；显式 `nvt_trace_init` magic 防零结构被当有效 trace。`begonia_touch_diag_early_init` 在 postcore_initcall 初始化，driver init/probe 又幂等调用；旧 diag module_init handler 注册不再清 driver/fw 记录。

| 阶段 | 含义/实际门槛 |
|---|---|
| T00 | CONFIG/driver compiled 静态快照；输出 compile flags 需看 kernel_flags/配置，不把未启用说成硬件缺失 |
| T01 | 唯一 spi_driver 注册；`spi_register_driver` rc/注册标志 |
| T02 | `CONFIG_SPI_MT65XX` 风格真实父 controller + child；驱动注册前扫描候选，probe 验证 bound child parent mt6765/mt6785；驱动已绑定后 controller 缺失并不声称真机现状 |
| T03 | 单一 spi_device 所有权 claim；互斥另有 DEFINE_MUTEX；失败释放、remove 释放 |
| T04 | 真实 spi_driver probe 进入与 devm 分配；probe deferred 统计全局 |
| T05 | vendor root fallback 作为配置源 / mainline self；DT parse 与 fw config 选择；无 config node NOT_PRESENT |
| T06 | optional pmx_ts_active/suspend lookup/select；provider defer 传播 |
| T07 | optional reset GPIO claim，存在位 vs claimed 分开 |
| T08 | irq GPIO claim/map 或 child spi->irq；两者皆无 NOT_PRESENT 且 probe 失败 |
| T09 | optional vddi/avdd handles enable；无 handle NOT_PRESENT 不是板级无供电证明 |
| T10 | tx/rx wire buffers、mode0/8bit/speed、spi_setup；注入的 ops 是真实 `spi_sync` 单次回调 |
| T11 | 每次 ID 前真实 reset GPIO low5ms→engineering reset best effort→high10ms；无 GPIO 时只有成功 software eng reset 才 READY；best-effort 写失败留 first/last error |
| T12 | 每次 reset 后读六字节；`nvt_run_id_check` 5 次针对 reset/transport 失败，完整但非法响应立即拒；shared transport 五次 retry，检查 `msg.actual_length` 短传输；valid/FF/00/timeout/short/invalid 明确 result |
| T13 | input_dev alloc、slots、register；ID 未确认不会到这里，probe 失败不制造幽灵 input |
| T14 | threaded IRQ request 后立即 disable，待 firmware active |
| T15 | ordered workqueue、sysfs group/devm action；sysfs failure cleanup |
| T16 | worker 不信任 probe/cached bool：再次 reset+读 ID 后调用 `nvt_firmware_gate`；拒绝时 T16 保持 NOT_ATTEMPTED、不 request、不 download；然后 request/parse/SRAM/info；update 入口二次 gate |
| T17 | 仅 firmware ready/IRQ unmasked 后 IN_PROGRESS；真实 IRQ 包用共用 decoder，经真实 input_mt/input_report 回调发一个 frame 后 READY；suspend/remove 回 NOT_ATTEMPTED。无真机事件故硬件 E4 上仍未证实 |

## Host 测试与 mock transport（通过）

命令：`cd /home/Fog/projects/begonia-gki-5.15/tools/touch_test && make test`。工具 WSL GCC/cc，flags `-O2 -g -std=c11 -Wall -Wextra -Werror -Wshadow -Wconversion -I../.. -I.`。结果 **189 checks，7 组全 PASS**，见 host_test.log。实际编译了 test_touch.o、mock_nvt_spi.o 并链接运行；测试 include 的是驱动同一份 `nvt_ts_protocol.h`，没有另写测试版 framing/gate。

- `stage_contract`: 18 ID/名称、五种状态可区分。
- `trace_init_retry`: 零结构拒绝记录；显式 init；DEFERRED 不计 error；同 stage attempt2 READY、deferred_count=1、时间戳/rc/probe 状态正确；下游仍 NOT_ATTEMPTED。
- `trace_error_history`: 第一次 -EIO、第二次 -ETIMEDOUT 的 first/last 与 ns 保留；后续 READY 不抹除历史；note_error 不伪造 state；重新 init 清零。
- `id_valid`: mock 实际处理 shared wire 的 reset 写、page `0xFF 03 EC`、`0x4E` read；响应六字节从 rx[2] 开始、只接受 page 0x1f600；9 个支持 trim 都通过；attempt1、reset-before-read、3 transfers、bytes3+3+8、gate=0。
- `id_rejections`: all-FF、all-00、invalid `12..BC` 完整响应 attempts1、不 retry、valid=0、rc -ENODEV、gate 非零；追踪实际收到字节。
- `id_transport_failures`: timeout 每 attempt 5 transport retries，5 attempts =25 read 尝试/25 timeout、5 reset、7 transfer/attempt=35；short 实际长度 len-2 同样25/35、最终 -EMSGSIZE（不是当 success）；均 gate 拒绝。max_attempts=0 返回 EINVAL 不 reset。
- `input_real_events`: 共用 decoder 对 66-byte 包（保留点从 data[1] 开始）解出两指 x=0x123/y=0x456/width20/pressure308 与另一指 width0→1/pressure44；重复 id 忽略、id>max忽略、短包 EINVAL；共用 emitter 产生 30 个抽象真实 input 事件（2 active slot/contact+各4 abs=12，8 release slot=16，BTN_TOUCH=1，SYN=1）；全零包释放10 slot/BTN_TOUCH0/一次SYN。kernel adapter 的 `.report_abs` 真正调用 `input_report_abs`，避开了 kernel `abs()` 宏冲突。T17 不因 input 注册而 READY，只有 emit frame 后 READY。

测试没有把抽象 sink 当真实内核 evdev；真实 input API 由单对象编译证明可编译，无硬件 evdev 运行结论。未运行固件下载 mock 全流程（沿用原下载协议，改动仅 gate/阶段），列为未覆盖。

## 真实 arm64 对象编译（通过）

为避开已清理的 generated headers，用 `/tmp/touch-kbuild` 外部 O 目录，不改 common 配置；仅开发验证配置，不是冻结产物/v30 目标。

```
make -C /home/Fog/projects/begonia-gki-5.15/sources/gki/common O=/tmp/touch-kbuild ARCH=arm64 LLVM=1 defconfig
scripts/config --file /tmp/touch-kbuild/.config -e TOUCHSCREEN_NOVATEK_NVT_TS -e BEGONIA_TOUCH_DIAG -e INPUT -e SPI -e SPI_MASTER -e FW_LOADER -e OF -e SPI_MT65XX
make ... O=/tmp/touch-kbuild ARCH=arm64 LLVM=1 olddefconfig
make -C ... O=/tmp/touch-kbuild ARCH=arm64 LLVM=1 drivers/input/touchscreen/novatek/nvt_ts_spi.o drivers/input/touchscreen/begonia_touch_diag.o
```

最终 `kernel_compile.log` 两个 `CC` 后退出 0；kernel_flags.txt 精确显示 ARM64=y MODULES=y FW_LOADER=y OF=y INPUT=y BEGONIA_TOUCH_DIAG=y TOUCHSCREEN_NOVATEK_NVT_TS=y SPI=y SPI_MASTER=y SPI_MT65XX=y。对象 SHA256：nvt_ts_spi.o `24c14cd20e4519c9ff44d7b92503d021c3789efb61b8a293072d01e4d099fca5`；begonia_touch_diag.o `1a032e5f27aee1ce1d8333044da5633a11a5c00c1e46ce63c7e532e16b0cc280` 验收时位于 /tmp/touch-kbuild（非交付二进制）；收尾已核对哈希并清理该临时目录。编译实际先报并修复了：kernel `abs()` 宏与 callback 字段同名；本树 `spi_transfer` 没有 actual_length，短传输由 `spi_message.actual_length` 判定；postcore init 需 `int(void)` 且单独 wrapper；diag 新 info 2.5KB stack 超限，改 kmalloc/free。尝试 W=1 时通用 vDSO clang18 missing-prototypes 报错，是无关文件；去掉 W=1 后本两对象成功。未全内核链接。

## Lead 集成清单/仍阻塞

1. 同步四个 common 文件（driver、novatek/nvt_ts_protocol.h、diag c、include header）和 project tools/touch_test；无需编辑公共 Makefile/Kconfig/BUILD/configs/DT compat（protocol 被头包含，无额外 obj）。不要修改 E4 v24.2 冻结产物；以上对象只 /tmp。
2. v30 目标显式启用 `CONFIG_TOUCHSCREEN_NOVATEK_NVT_TS=y`、`CONFIG_BEGONIA_TOUCH_DIAG=y`、`CONFIG_SPI_MT65XX=y`，并保留 INPUT/SPI_MASTER/FW_LOADER/OF；Kconfig 现有依赖已有。`BEGONIA_TOUCH_DIAG` 若为 module 而 driver built-in 的导出/链接由整体配置保证，本专项未改 Kconfig。新 diag postcore init 与 handler module_init 分层不破坏现有生命周期检查中 `module_init(begonia_touch_diag_init)`/proc 字样。
3. 真机未测/须后续实测：实际 v30 DT 是否完整含唯一 xiaomi child、SPI controller 何时 bind、pinctrl/GPIO/IRQ/regulator 是否 defer、真实 reset 极性与 ID 字节、固件/IRQ/evdev。当前只能说明过去 v24.2 没证实，不把任一候选原因断言为 E4/E3 根因。
4. live FDT 哈希证据 BLOCKED；root-only 固件主动 fallback 未实现（故意 fail closed），如下一固件不是 retained vendor 双节点形状须先解决 DT 绑定。
5. `nvt_ram` 下载协议未重写也未有 mock 全流程；原有潜在固件解析/硬件时序风险仍在，新门禁已阻止 ID 未确认/全FF/全00/timeout/short/invalid 时任何 firmware request 或 SRAM 写。真实成功路径只编译与静态，不声称真机触摸恢复。
