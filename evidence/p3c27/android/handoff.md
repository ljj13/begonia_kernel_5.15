# P6 Android independent observation — implementation handoff

日期：2026-12-25。范围：仅离线源码与主机测试；**未运行 adb/fastboot/串口/runner/真实设备/QEMU**，未改冻结 v24.2、公共 `BUILD.bazel`、`modules.bzl`、Kconfig、Makefile、arch config、DT compat 或其他 agent 文件。未提交 git。父树在开工时已有其他未提交改动，以下仅列本任务文件。

## 变更文件（真实树 `/home/Fog/projects/begonia-gki-5.15`）

| 文件 | 说明 |
|---|---|
| `sources/gki/common/drivers/soc/mediatek/begonia_android_diag.c` | 增强现有观测器，271 → 509 行 |
| `sources/gki/common/drivers/soc/mediatek/begonia_android_diag_core.h` | 新增纯证据状态/归因/隐私白名单/UDC 策略头，494 行；内核与主机 C 测试共用 |
| `tools/android_diag_bridge/parse_persistent_diag.py` | 新增 pstore console v2 记录离线解码器：FNV-1a 校验、boot 隔离、缺口/截断识别 |
| `tools/android_diag_bridge/tests/test_p6_core.c` | 新增针对实际共享头的 C 主机断言 |
| `tools/android_diag_bridge/tests/test_persistent_diag.py` | 新增 Python 重启持久记录/截断/状态语义测试 |

旧 `parse_boot_observer.py`、旧测试和其他工具未改。旧解析器回归 12/12 通过。

## 实际新增观测与归因

1. **保留并收窄现役内核原始观测**：`sched_process_exec`、`sched_process_exit` 保持注册；`path_mount` kretprobe 保持。原驱动记录所有 exec/exit/mount 的原始路径；现在只对启动白名单对象落记录：exec 仅在 exact allowlist 路径/comm 通过后保存固定 token，exit 仅对先前匹配的候选 PID，mount 仅对 PID1 `comm == init` 且处于边界前。任意用户命令/路径、argv、env、mount 源设备、挂载点、data/options 不采集。mount type 仅固定允许词（ext4/f2fs/erofs 等），否则 `other`。comm 仅固定允许词，其他 `unclassified`/固定角色名，防止换名夹带数据或日志注入。
2. **新增真实只读正证据 SELinux READY**：使用现有 GKI restricted vendor hook `android_rvh_selinux_is_initialized`（`include/trace/hooks/selinux.h`，GKI 调用点在 `security/selinux/ss/services.c` 的 `selinux_mark_initialized()` 之后，只有首次策略 commit 进入）。仅 `register_trace_android_rvh_selinux_is_initialized(...)` 返回 0 才为 REGISTERED；收到回调才将 `selinux_init` 原子更新 READY。`CONFIG_ANDROID_VENDOR_HOOKS` 或 SELinux 未开/注册失败时 `UNKNOWN`，不把“没收到”当未初始化或成功。回调晚于首次初始化的场景无回放，保持 UNKNOWN。
3. **first_stage_mount 的窄 READY/BLOCKED**：仅当 `path_mount` 真正返回时 PID 为 1、comm 为 init、未观察到 second-stage init、未收到 SELinux READY，才处理该次 mount。ret==0 给该**单次挂载操作** READY 正证据（`ready_evidence++`），ret!=0 给 BLOCKED 负证据（含 errno）。任一次负证据令聚合状态保持 BLOCKED，即使后来某次 mount 成功也不覆盖首次拒绝的证据；ready/blocked 原始计数同时保留。**不表示 first-stage init 结束、全部 fstab 挂载完成或系统可用**；未观测到的 mount/stage 仍 UNKNOWN。
4. **阶段状态**：13 个里程碑全部在核心模型和 proc 快照列出。`first_stage_init` 以 exec `/init` 为启发候选，`second_stage_init` 以 `/system/bin/init` 为启发候选；路径/comm 不能严格证明阶段身份，basis 明示 heuristic，EXEC 仅 EXECUTED。servicemanager/hwservicemanager/vold/keystore2/zygote/system_server/surfaceflinger 的匹配是 allowlist exec/路径+comm 归因，只有 EXECUTED/EXITED。`app_process64` 但 comm 非已识别 `system_server` 不宣称 system_server；`system_server` 必须是内核报告 comm 且允许的 app_process 路径。Keymaster HAL 仅对 allowlisted basename `android.hardware.security.keymaster-service[-…]` / `android.hardware.keymaster@…` 的 exec 候选，不证明 binder 注册、TEE、Keymaster 操作就绪。APEX 仅观察 `apexd` exec，不证明 APEX 激活/全部挂载。`REGISTERED` 仅是观察探针注册健康，不是服务注册；服务注册在本驱动中不可观测，service readiness 永远不输出 READY。EXITED 由 tracked PID 真实 exit 得出，退出码非零计数 `exited_nonzero`，不把它冒充 BLOCKED。当前活跃候选容量 8/里程碑；溢出计数，之后若无法判定是否全退出则状态 UNKNOWN，不伪造 EXITED。同 PID re-exec 不重复活跃计数。
5. **同 PID1 re-exec 与退出**：init re-exec 替换镜像不产生 exit；真实 exit 时同 PID 属于的里程碑各自记 EXIT。SELinux READY 属已初始化内核事实，后续进程 exit 不降级。
6. **现有 kernel boot_state**：当 `CONFIG_BEGONIA_BOOT_STATE` 启用，late init 仅向 `BEGONIA_BOOT_SUBSYS_ANDROID_INIT` 写观察器 `UNVERIFIED`（proc 失败时 FAILED/-ENOENT），摘要 incl probe rc 并明确 `observation only, not init/service READY`；从不因 exec/单次 mount/SELinux 把 Android init 写 READY。属于状态展示、非持久化/非启动证明。需 lead 确认不覆盖其他 Android init 发布者。

## 持久化：已实现范围与硬边界

- **已实现**：扩展 ring 为 512 条带 `seq, mono_ns(kernel mono), pid, old_pid, ret, flags, comm, kind, milestone,state` 的真实事件；原有 seq/drop 语义保留，记录每个内核观察后的阶段状态。每次新增事件排队单个 `system_wq` worker，从独立 `persist_next` 追踪未输出记录，有界栈逐条格式化，经 **现有 `pr_info` printk console 路径**即时尽力输出 v2 记录。记录带每次启动随机 `boot_id`、递增 seq、单调 nano 时间、状态、固定 token、32-bit FNV-1a。平台保留配置中原有 PSTORE/RAMOOPS console 可将 console 留存到重启后；本驱动只是使用已有 console sink，不注册 pstore/ramoops 后端、不写 reserved RAM、不保证某个硬件/启动模式的 ramoops 真在工作。若 console 未持久化，输出即丢失，重启后无记录=UNKNOWN。
- **丢失/覆盖计数**：原 `adiag_dropped` 计 ring 覆盖；`persist_overwritten_before_printk` 数 worker 尚未输出就被 ring 覆盖的 seq 缺口；`persist_emitted` 数尝试经 printk 发出的有效记录。Pstore/console 环之后的真实擦除/撕裂驱动无法计数，只能读回验证。v2 行格式固定长度上界 320+hash；worker 无动态分配失败路径。延迟 30s/180s 的旧 `BEGONIA_ANDROID_DIAG_DUMP_*` 原始记录保留，仅旧三类；新立即 v2 记录是另一持久路径，不把旧 timer dump 当 evidence READY。
- **读回**：`/proc/begonia_android_diag` 旧头部/META/11 列 EVENT 保持；新增 `META` 键、`#ADIAG2` 注释行（旧解析器忽略注释不会误当 EVENT）。`PRODUCER … REGISTERED|FAILED`、13 个 `STATE` 行及 v2 REC 可见；只读 0444，无 sysfs。proc 是内存快照，不跨重启。`#ADIAG2` 的 proc 快照可用新 Python 的低层/未来扩展解析；本次自动测试主要覆盖 pstore v2 完整行。
- **离线解码器**：只接受完整正则结构+校验和匹配行，未知/非法 kind-state/comm 拒绝；按 boot_id 分开旧/新启动记录，不复用旧启动 READY。检测起始 seq>1、中段缺号、重复/乱序、前后截断、payload/校验和变化。有效但序号缺失的记录仍是已证实事实，但聚合状态标 `STALE_OR_UNKNOWN_GAPS`，缺失记录绝不晋升 READY；尾部如果整行被环截掉但无后续编号，无法从算法上知道丢了多少，`tail_absence_detectable=false`。`whole_boot_complete=true` 仅表示保留记录无检测到的缺口/重复，不证明尾部完整或全部系统就绪。重启持久性验证是**合成 console 文本模拟**，不是设备 pstore 实测。

## UDC 仲裁：策略代码/测试有，运行接线没有

- 通用 `udc-core` 现成保证已静态确认：`usb_gadget_probe_driver()` 用全局 `udc_lock`，指定 `udc_name` 已绑定 `udc->driver` 返回 `-EBUSY`，不会让两个 gadget driver 同时绑定一个 UDC；configfs 的 `g1/UDC` store 同一 gadget 再次写也 `-EBUSY`。这**不等于**诊断不会先抢占 Android 所需 UDC，也不提供“Android 优先、诊断让路”的原子预留。
- `begonia_android_diag_core.h` 的 `adiag_udc_decide()` 是实际可编译的纯策略：仅诊断 configfs requester、UDC 明确等于专用预留名、当前 owner UNKNOWN、configfs 自身 UDC 属性为空才 `ALLOW_DIAG_BIND`；任何已有 Android gadget/UDC driver owner→`REJECT_OCCUPIED`；无预留→`REJECT_NOT_RESERVED`；Android/未知 requester→NOOP。永不返回解除/替换/抢占动作。设计目标：优先让原 Android gadget 独占，诊断只允许在独立预留 UDC，失败/被占用就 UNKNOWN/BLOCKED 而不能回退抢 Android UDC。
- **未实现运行裁决/未接线**：未找到不改公共 configfs/gadget 归属就能拦截或预留的明确接口；驱动不调用策略，旧 USB userspace init 也没改（不属于本任务可改范围），因此实际运行时仍是原 g1/configfs + udc-core 的 EBUSY 行为，不是上述意图级仲裁。`/proc` 明示 `udc_runtime_arbitration=NOT_WIRED_policy_model_only`。需 lead 协调 configfs gadget/Android init/ramdisk USB diagnostic 所有权，在原子“预留并绑定”处接入策略并做 QEMU/真机验收；在此之前只能报告“代码级策略和主机测试完成，运行时未接线”。

## 测试与验证状态

- C 主机编译命令：`gcc -std=c11 -Wall -Wextra -Werror -I sources/gki/common/drivers/soc/mediatek tools/android_diag_bridge/tests/test_p6_core.c -o evidence/p3c27/android/tests/test_p6_core`；运行全部断言通过。覆盖 UNKNOWN→EXECUTED→EXITED/重跑、同 PID reexec、非法/错误 PID exit、非零退出单独计数、READY 仅可信证据、BLOCKED sticky、PID/阶段边界、active 容量溢出 UNKNOWN、分类 allowlist/Keymaster 窄前缀/隐私 token 无空白、UDC occupied/unreserved/configfs 非空/Android requester 拒绝。日志 `evidence/p3c27/android/tests/test_p6_core.log`。
- Python：`python3 -m unittest -v tools/android_diag_bridge/tests/test_persistent_diag.py tools/android_diag_bridge/tests/test_producer_semantics.py tools/android_diag_bridge/tests/test_boot_observer.py`，**17/17 OK**。新 8 项覆盖 EXEC 非 READY/非法组合、受信 SELinux 与单次 mount、多 boot 隔离、checksum/截断、序号起点和中段缺口、重复证据、BLOCKED。日志 `evidence/p3c27/android/tests/python.log`。
- **未完成/阻塞**：清理后的真实树没有可直接用的配置输出/生成头，未进行整内核或单对象 `begonia_android_diag.o` 编译，也未跑 QEMU/真机。`CONFIG_BEGONIA_ANDROID_DIAG` 在先前保留的配置证据里为 unset，本任务禁改公共 Kconfig/configs；需 lead 集成启用并做实际内核编译、GKI hook 注册/首策略回调真实验证、console-ramoops 读回验证。若实际编译器报告需调整内核 API 签名，应以实际构建为准；主机 C 仅验证共享核心头，不冒充内核目标编译成功。

## 需 lead 集成/决策

1. 在允许的配置轨道启用 `BEGONIA_ANDROID_DIAG`，核验本驱动对精确 5.15 GKI vendor hook API 的目标编译和链接（`CONFIG_ANDROID_VENDOR_HOOKS=y`、`CONFIG_SECURITY_SELINUX=y`；addition guarded，不改变原安全策略）。保留 SELinux/AVB/TEE/Keymaster/FBE 原语义：只读回调，不绕过、不写其状态。
2. 旧解析器继续可用，但只识别原始 EXEC/EXIT/MOUNT 并仍标 host heuristic、不承认新 READY。若主报告要消费新结构化状态，需合并/调用新解码器，勿把旧 `ready_observed=false` 解读为没有 SELinux 新证据；也勿把 unsupported 新 producer 当成功。
3. boot_state 写观察器 UNVERIFIED 的语义请确认；不把它并入 Android init 成功链。
4. UDC intent 仲裁须由 configfs/UDC 或 ramdisk diagnostic 所有者接线；当前无运行保证，报告须写“未接线/仅策略与测试”。
5. 真机/保留 QEMU 实测 evidence 另行获取；本目录仅有代码/静态/合成测试证据，无真实启动成功或 pstore 持久成功声明。
