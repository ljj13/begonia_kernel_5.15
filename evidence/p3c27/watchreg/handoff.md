# P3 Watchdog / Regulator 真实只读观测 handoff（watchreg）

时间：2026-12-25 20:06 +08:00；真实树 `/home/Fog/projects/begonia-gki-5.15`，`sources/gki/common` 起始 HEAD `a712b6be6`。仅编辑 WSL 真实树源码/新建 tests/evidence；没有 git commit，没有改冻结 E4/v24.2、docs、configs、BUILD.bazel、modules.bzl、Makefile/Kconfig，也没有任何设备访问或实际供电/看门狗操作。

## 1. 既有证据与源码结论（不冒充本次设备实测）

- E4 v24.2 的既有保留证据 `docs/parts/p3c26_e4_evidence.json`：WDT bound `mtk-wdt`、pings=5/10、timeout/timeleft 为 `?`、keepalive `n/a`；`/sys/kernel/debug/regulator/regulator_summary` present=0/unavailable，REGULATOR 原始流 present=0。本次未重跑真实设备，旧产物未改。
- 前轮只读配置核对：冻结产物 `.config` 与冻结配置检索中 `CONFIG_DEBUG_FS=y`、`CONFIG_DEBUG_FS_ALLOW_ALL=y`、`CONFIG_BEGONIA_BOOT_STATE=y`、`CONFIG_BEGONIA_REGULATOR_DIAG=y`、`CONFIG_BEGONIA_REGULATOR_AUDIT=y`、`CONFIG_WATCHDOG=y`、`CONFIG_WATCHDOG_CORE=y`、`CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED=y`；`CONFIG_WATCHDOG_SYSFS is not set`。因此不能把旧 WDT `?`归因于没有绑定，也不能靠 sysfs watchdog attrs 补字段。debugfs 内核开启不等于旧 E4 的 summary 已注册/已挂载/可读；本实现不依赖该挂载或 `eng_debugfs` regulator_summary 注册。
- 当前 GKI `mtk_wdt.c` 没有 `get_timeleft` 操作；前轮检索 vendor ref `xiaomi-begonia-dev_fifteen` 的旧式 `mtk_wdt.c` 及 `mediatek/wdt/wdt_v1|v2` 也没有找到 `get_timeleft` 实现。watchdog core 的 `watchdog_get_timeleft` 明确要求回调存在，MTK WDT 的 COUNTER/LENGTH 原始值缺少可直接证实的剩余秒语义，不能拿计数器随意换算成 timeleft。因此实际运行时新 WDT 导出在现有 mtk_wdt 上会是 `timeleft=unknown timeleft_source=no_get_timeleft_callback`；这是诚实保留 UNKNOWN，不是 n/a 字符串，也未伪造 0。
- 原 patch `0038-watchdog-mtk_wdt-replace-custom-keepalive-timer-with.patch` 已移除自定义 keepalive timer/参数，改为 watchdog core 的 boot-enabled keepalive 诊断；本改动不再启动 timer/喂狗，不复活旧行为。
- 现有 `begonia_boot_state_get_wdt()` 是 WDT pings/最近一次 ping 的真实驱动侧数据源。本次只消费它，没有扩写/改 `begonia_boot_state.c`、`begonia_diag.c` 或 initramfs 输出解析。新 `/proc` 是独立 provider；原有 `WATCHDOG ...`/`REGULATOR ...` 命令输出不会自动变化，若需呈现在串口诊断/仪表盘，lead 需在允许的调用层读取新 proc 并映射 `UNKNOWN`。

## 2. 实际源码改动与行数

| 文件（common 相对路径） | 行数变化 | 内容 |
|---|---:|---|
| `drivers/watchdog/mtk_wdt.c` | +101 | 驱动拥有的只读 WDT 状态，注册成功后创建 `/proc/begonia_wdt_diag`，devres 清理先于 watchdog unregister 失效边界 |
| `include/linux/begonia_wdt_status.h`（新） | 147 行 | 纯状态映射/双行稳定文本格式；不访问寄存器 |
| `drivers/regulator/core.c` | +111 | 在原有诊断开关下，按 live `regulator_class` 采样真实 rdev 与 `consumer_list` |
| `drivers/regulator/begonia_regulator_diag.c` | +216 / -8 | 审计每轨状态、注销失效、引用保护、独立 `/proc/begonia_regulator_diag` 生产 renderer |
| `include/linux/begonia_regulator_diag.h` | +41 | snapshot/relation 结构、查询原型与 config-off static inline stubs |

未改公共构建/配置。新增 `tools/watchreg_diag_test/`：`Makefile`、`test_wdt.c`、`test_reg.c` 与自包含 host shim；没有遗留测试二进制（`make clean` 已执行）。所有变动仍在工作树，未提交。

### WDT：`/proc/begonia_wdt_diag`（0444，只读）

- 只在 `mtk_wdt_probe()` **成功 devm 注册后**把由驱动拥有的 `mtk_wdt_dev` 指针登记为 bound；注册失败或驱动未加载显示 `binding=unavailable registered_count=0`，其余 `timeout/timeleft/count/last_ping` 均 UNKNOWN，丢弃任何旧/零值输入。驱动仍在但不注册时不会调用任何 WDT 回调。
- `registered_count` 来自驱动证据的绑定状态（当前驱动只绑定自身注册对象），不伪称全局 watchdog class 扫描。`state/active/pretimeout_s`、`timeout_s` 从已绑定 watchdog_device 状态及 `READ_ONCE(wdd->timeout/pretimeout)` 读取；`timeout_sec==0` 映射 UNKNOWN，不用 LENGTH 猜。
- `timeleft` 仅当 `wdd->ops->get_timeleft != NULL` 时调用真实回调；回调返回真实 0 保留 REAL 0；无回调则 UNKNOWN。现有 MTK 路径没有回调。
- `count` 从 `CONFIG_BEGONIA_BOOT_STATE` 下真实 `begonia_boot_state_get_wdt()` 取 `ping_count`；支持该源时 0 也是 REAL。`last_ping_ms` 仅在 boot state 的 `active && ping_count` 时 REAL，否则 UNKNOWN（源语义未证明时宁可 unknown）。
- 输出两条稳定文本：`begonia-wdt-diag v1 ...` 状态/来源，以及 `begonia-wdt-values v1 ... timeout_s=... timeleft_s=... pings=...`。UNKNOWN 有明确后缀 `UNKNOWN:`，不与真实 0 混淆。mtk_wdt 原有 probe/start/stop/ping/set_timeout/suspend/resume 行为未改。
- devres 清理动作在 `devm_watchdog_register_device()` **之前**登记（LIFO），注销时先 watchdog core 退订，再清 bound/proc，然后 devm 内存释放。读取回调只在 bound 且注册有效时由驱动 mutex保护采样。

### Regulator：`/proc/begonia_regulator_diag`（0444，只读）

- `init_scheduled` 实际运行时懒创建独立 proc 文件，不需要 debugfs/regulator_summary；创建失败仅告警，不改变 cleanup/audit/供电。
- `begonia_reg_diag_registered_count()` 用 `class_for_each_device(&regulator_class, ...)` 统计 live 注册设备。`begonia_reg_diag_rdev_snapshot(index)` 采样 rdev：device/class 遍历提供生命周期保护；读取状态时 `regulator_lock(rdev)`；使用既有诊断相同的只读 `_regulator_is_enabled()`，负 rc 输出 `enabled=unknown enabled_rc=<负值>`，0/1 才为真实关闭/开启。不启用、不关闭、不调压。
- `boot_on/always_on/valid_ops_mask` 来自真实的 `rdev->constraints`；没有 constraints 时输出 `constraints=unavailable boot_on=unknown always_on=unknown valid_ops_mask=unknown`，不会打印默认 0 当已证明。另输出真实 `use_count/open_count/bypass_count`、直系 `supply_regulator`、DT lookup `supply_lookup`。
- **实际 consumer 关系**来自 `rdev->consumer_list` 的 `struct regulator` 节点（不是 DT 声明数）：输出 `supply/device/kind/enable_count`，`kind` 区分 `internal_supply`（`consumer->dev->class == &regulator_class`）与 `external_consumer`；同时给总数、external/internal 数、内部/外部实际 handle 数。最多输出 24 条，超过时明确 `relation_truncated ... shown/total`，不静默截断为完整。没有新增 consumer，没有逐轨关电试错。
- 旧 `reg_st.consumers` 只保留为兼容的初始化声明计数，文本明确叫 `legacy_initial_consumer_supplies` 并附 notice，绝不把它当真实 consumer；真实注册/关系以 core snapshot 为准。
- `begonia_reg_diag_get()` 原字段/语义保留；生产路径对复制出来的每个 rdev 在解锁后 `get_device(&rdev->dev)` 引脚，读完 `put_device`。core 注销路径在拿 regulator_list_mutex 之前调用诊断注销钩子失效其裸指针；legacy统计减项。此保护路径编译通过但 host shim 的 get/put 为 no-op，真实内核生命周期正确性仍需冷构建/代码评审。
- Audit 行为不变，仅增加每槽可观测状态：`pending/examined/skipped/disable_requested/disabled/disable_failed/unregistered`，含 skip reason、审计 enabled 状态。proc 头行报 enabled/audit_mode、skipped/disabled/failed/examined、legacy always_on、cleanup pending/started/completed 时间与 last action/rc。逐轨 audit 未查过保持 pending，不制造 skipped 0 掩盖。

## 3. 实际 host 编译与测试结果

均在 Ubuntu-24.04 WSL，`cc (Ubuntu 13.3.0-6ubuntu2~24.04.2) 13.3.0`，只编译/运行 host 程序，不访问设备。

1. `make test` 于新 `tools/watchreg_diag_test` → rc=0。日志 `evidence/p3c27/watchreg/host_make_test.log`。
   - WDT 纯真实头模型实际编译运行：`PASS wdt_host: real/unavailable/unknown mapping; missing callback never fabricated; real callback zero preserved`。覆盖 real timeout=31/pretimeout=15/count=10/timeleft callback=7/last ping=123456；unavailable 时故意喂入陈旧输入全部清除；有 timeout 但无 callback → timeleft UNKNOWN；count 支持且真实 0 保留；未设 timeout UNKNOWN；真实 callback 0 保留 REAL。
   - Reg 生产 renderer 实际编译运行（**故意不定义** `BEGONIA_HOST_TEST`，链接生产 `begonia_regulator_diag.c`；仅 shim proc/seq 与 fixture snapshots）：`PASS regulator_host: live proc snapshot, external/internal relation, unknown hardware status, missing constraints, audit outcomes, unregister accounting`。fixture registered=3→注销后 2；外部 relation `charger-vs1/charger` 与内部 `regulator.3-SUPPLY/regulator.3`；真实 enabled/boot_on/always_on/mask；enabled rc=-95 输出 unknown；缺失 constraints 输出 unavailable/unknown；audit skipped(always_on/audit_mode)/pending/examined 与计数；旧声明计数 3→2。**限制：core.c 的 class 遍历由 stub snapshots 代替，不能把它宣称为实际硬件结果或真实 core.c 已 host 链接。**
   - 产物：`wdt_host_test.log`、`reg_host_test.log`、`host_make_test.log`；`wdt_host_build.log`、`reg_host_build.log` 为空（零诊断）。新 `make clean` 清掉了 `tools/watchreg_diag_test/build`。
2. 旧回归 `make run` 于 `tools/regulator_diag_test` → rc=0。日志 `existing_regdiag_test.log`：audit `33 checks, 0 failures` REGTEST_PASS；normal `33 checks, 0 failures` REGTEST_PASS；stub `audit=0`。中间曾因新生产代码直接引入旧 shim 没有的 slab/proc/seq 头导致旧 host 编译失败；已改为生产专属 include guard 与栈 snapshot 后重跑通过。日志保留部分旧 header 的 unused-parameter 编译告警，无 error。运行后 `make clean` 已清理旧测试二进制。

## 4. 内核构建状态 / 阻塞与集成

- **Lead 报告的真实冷构建错误已修正**：v30_qemu 未启用 `CONFIG_BEGONIA_REGULATOR_DIAG/AUDIT` 时，`core.c` 新增的两个外部函数与头文件 config-off static inline stubs 重定义。现在 `begonia_reg_diag_unregister()` 调用以及整个新 live inventory 区块（collect_ctx/collect_one/registered_count/rdev_snapshot）均用 `#ifdef CONFIG_BEGONIA_REGULATOR_DIAG` 包裹；关闭时没有新增 core 代码生效，只走原头文件 no-op/stub；打开时才编译真实只读实现。位置：core.c 约 5725、6280–6385 行；原 rdev_is_enabled 诊断保持自己的既有 guard。
- 已通过 send_message 通知 lead 修正与 host 结果；**修正后的正式内核冷/热构建、modpost、链接尚待 lead 重跑回报**。本 agent 没有执行正式内核构建，所以不声称内核已全编译/已上机验证。新 WDT 代码还依赖现有 `CONFIG_BEGONIA_BOOT_STATE`/`watchdog_hw_running`/`READ_ONCE`/proc API；需由 lead 的真实构建覆盖。
- 不需要改公共 BUILD/modules.bzl/configs/Makefile/Kconfig：新纯头在 common include；WDT 代码嵌入已构建的 `mtk_wdt.c`，Reg 嵌入已构建的 diag/core 文件；新工具自有 Makefile。若平台将来移除 procfs，`proc_create_single` 可用应作构建配置依赖核对。若只保留纯 mapping 头而不编译 mtk 新代码则不会导出新 WDT proc。
- 剩余交付边界：新 provider 本身已完成；要令旧 initramfs 诊断行自动显示这些字段，需要后续（不在本 agent 修改范围）消费 `/proc/begonia_wdt_diag` 与 `/proc/begonia_regulator_diag` 并识别 UNKNOWN；在未重建并上机前，冻结 E4 旧字段仍保持原样。机器可读清单见同目录 `evidence.json`。
