# P3-C.28 P0 handoff：栈帧门禁与四个超限函数修复（stack_gate）

时间：2026-12-26 00:45–01:20 +08:00（Asia/Singapore）。真实树 `/home/Fog/projects/begonia-gki-5.15`，common HEAD `cc867061b887a92637ab7f4fa6a496a6d6166033`（tree `ca309628cbc37b9e2fdfc987c5b14d71cb995d69`，parent `68c395154f226fd56cbbe4946a0176df14cdec91`）。P0 构建日志记录的源状态是 common parent `68c395154f22` 加 4 个未提交脏文件（`begonia_dash2.c`、`begonia_regulator_diag.c`、`begonia_dt_compat.c`、`begonia_regulator_diag.h`），随后原样提交为上述 HEAD，提交后 common 工作树干净。离线主机操作；`device_operations=0`；没有刷机、没有 adb/fastboot、没有改 WSL 配置，也没有修改冻结 E4/v24.2 归档。

## 1. 问题与修复

v30-combined 构建在 §49.9 留下 4 条 `ld.lld` >2048 B 栈帧告警，全部是 begonia 自有函数：

| 函数 | 修复前 | 修复后（vmlinux 实测） | 修复手段 |
|---|---|---|---|
| `begonia_reg_diag_get` | 13440 | 464 | 在 `begonia_reg_diag_lock` 下拷贝共享 status，不再为每条 key rail 做完整私有拷贝 |
| `begonia_reg_diag_proc_show` | 3440 | 416 | 从单份静态快照（render mutex 保护）渲染，不再 3 份 on-stack 快照 |
| `dash2_refresh` | 2720 | 256 | 2.7 KB per-refresh vendor snapshot 移入静态 `dash2_refresh_scratch`（刷新由单一 system_wq item 串行化） |
| `begonia_i2c_normalize` | 3184 | 96 | 3 KB scratch 改为 `memblock_alloc()`，不再上栈 |

修复后数值是 P0 提交说明中的声明值；本轮独立 vmlinux 实测的最大 begonia 帧是 `bwd_show` 1184 B，以上四个函数均低于该值，门禁 JSON 的 `largest` 字段可交叉验证。

## 2. 门禁

`scripts/check_begonia_stack_frames.py`（树外主机脚本，不在 common 内）扫描构建日志中的 ld.lld frame 告警，并独立测量链接后 vmlinux 中所有 `begonia_*` 函数的 frame（.text/.init.text/.exit.text），写 `stack_frame_acceptance.json` 进 dist（MANIFEST 覆盖）。失败时 `build_device.sh` 返回 rc=5。

## 3. 本轮结果

- `STACK_FRAME_ACCEPTANCE_PASS limit=2048 log=scanned elf=measured=252`；`over_limit=[]`，`skipped=0`，largest `bwd_show` 1184。
- `PROC_LIFECYCLE_ACCEPTANCE_PASS`；`FINALIZE_OK`；`BUILD_OK`；MANIFEST 79 项。
- vmlinux 551447632 B（MANIFEST sha16 `396668a7a3f1eaca`）；Image 41470464 B（`1f095ee270b674f6`）；Image.gz 16171464 B（`438f583c1127f711`）；`mt6785-begonia.dtb` 14486 B（`32150709d151547c`）。
- dist：`/home/Fog/projects/begonia-gki-5.15/artifacts/dist_p3c28_p0_stack_20261226_003735`；日志：`/home/Fog/projects/begonia-gki-5.15/logs/p0_stack_20261226_003735.log`（sha256 `44272b59685dd3eaf3eadf762f6dd7f095841f8607cd9888d22ba485cabadf8e`）。
- 证据文件：`build_p0_stack.json`、`stack_frame_acceptance.json`（sha256 `742f115d22204e1a…`）、`proc_lifecycle_acceptance.json`（`9e8a37187934985b…`）、`build_log_excerpt.txt`。

## 4. 不宣称

- 没有真机运行验证；栈帧缩小是静态/链接期事实，不等于实时栈深或并发安全已验收。
- dist 中没有 boot.img；没有创建或消耗 E5。
- 没有修改 CI 工作流；expected tree / patch count 在 P1 外层提交时更新。
