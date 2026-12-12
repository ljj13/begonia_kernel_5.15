# P2.32 门禁重构：STATIC_READY 与 OPERATIONAL_READY 分离

- 日期：2026-12-13
- 脚本：`scripts/p3_gate.py`（schema `begonia-p3-gate/2.32`）
- 本次实跑：2026-12-13T03:40:51+08:00，退出码 0
- 日志：`logs/p3_gate_20261213_034051.log` / `.json`

## 1. 新旧语义对照

| 旧（2.25） | 新（2.32） | 说明 |
|---|---|---|
| P3-A..D 四级 + 16 判据共同决定 `P3 OVERALL` | 16 判据只决定 `STATIC_READY`（P3-A/P3-B） | P3-C/P3-D 保留展示，不参与 P3-A 授权聚合 |
| `P3 OVERALL=NO-GO` 即“不许动” | 另算 `FINAL_VERDICT`：`READY_FOR_USER_AUTHORIZATION` / `CONDITIONAL_READY` / `BLOCKED` | `STATIC_READY=GO` 不得单独推出可执行 |
| 操作风险散落在 G01/G10/G14/G15/G16 辅助项 | 新增 8 项 `OPERATIONAL_READY`，各自 PASS/FAIL/UNVERIFIED | 辅助项仍不计入 16 项 |
| 旧退出码：`overall==GO` 才 0 | 新退出码：BLOCKED=1；READY/CONDITIONAL=0 | 0=无硬阻断，不等于可执行 |
| 旧 JSON 只有 `verdict.levels/overall` | JSON 增 `STATIC_READY`/`OPERATIONAL_READY`/`FINAL_VERDICT` + `operational`/`readiness` | 旧 `overall` 仅兼容保留 |

## 2. 技术进度 STATIC_READY

- 保留 P3-A（最早期内核执行：可构建、可装载）、P3-B（基础 SoC 初始化）、P3-C（UFS 存储识别）、P3-D（Android init）四级。
- 保留 16 条判据及 blocks 映射：A1..A6、B1..B7、C1、D1、D2 的判定实现未改；auxiliary 仍不计入。
- `STATIC_READY` 只看 P3-A、P3-B：两者都 GO→GO；任一 NO_GO→NO_GO；其余→NOT_READY。
- P3-C/P3-D 不参与 `STATIC_READY`，也不阻断 P3-A 授权；它们只影响 `RUNTIME_VERIFIED` 的默认值，避免循环依赖。
- 当前：P3-A=NOT_READY（A5_boot_image UNVERIFIED：boot 载荷/大小与 Image.gz 不匹配），P3-B=NOT_READY（前置），P3-C=NOT_READY（C1），P3-D=NOT_READY（D2）；16 项 PASS=13 FAIL=0 UNVERIFIED=3。

## 3. 操作门禁 8 项

| ID | 定义 | 证据来源（可读文件/可执行命令） | 当前 |
|---|---|---|---|
| HOST_READY | 宿主稳定性（构建/日志主机可连续工作） | `logs/**/*stability*`、`logs/**/HOST_READY*`、`logs/host/*`；`grep -R -E 'HOST_READY' logs`、`grep -R -E 'STABILITY_VERDICT' logs`；`docs/_parts/p2_host.md` 仅旁证 | UNVERIFIED |
| ARTIFACT_READY | 构建产物身份与完整性（provenance + SHA 清单） | `artifacts/provenance_20261212_2259_r8_v2.txt`；`artifacts/p2_27/dist_begonia_r8_repro.sha256`；`artifacts/<dist>.sha256`、`<dist>/SHA256SUMS` 或 `<dist>/MANIFEST.txt`；`sha256sum -c` 等价逐项校验 | PASS |
| RESMEM_READY | reserved-memory 风险复核（目标内核证据） | `docs/_parts/p2_32_resmem.md`、`docs/_parts/p2_32_recovery.md`、`docs/_parts/p2_dts*.md`；`grep -R RESMEM_READY docs/_parts` | UNVERIFIED |
| OBSERVE_READY | 启动验证机制与早期日志可观察性（串口/earlycon/ramoops） | `docs/_parts/p2_32_recovery.md` 中 `OBSERVE_READY=...` | UNVERIFIED |
| RECOVERY_READY | 失败恢复路径（stock boot/fastboot/串口） | `docs/_parts/p2_32_recovery.md` 中 `RECOVERY_READY=...` | UNVERIFIED |
| DATA_SAFE | 用户数据保护方案（不格式化/不清 userdata） | `docs/_parts/p2_32_recovery.md` 中 `DATA_SAFE=...` | UNVERIFIED |
| AUTHORIZED | 用户是否已明确授权真机启动 | 环境变量 `BEGONIA_*_AUTHORIZED` / `P2_32_*_AUTHORIZED` / `*_DEVICE_AUTHORIZED`；`docs/_parts/p2_32_authorization.{txt,md}` 等 | UNVERIFIED |
| RUNTIME_VERIFIED | 目标内核运行期验证状态 | P3-C/P3-D 级别状态；`logs/p2_32_runtime_verified.txt` 或 `.md`；环境变量 `BEGONIA_RUNTIME_VERIFIED` / `P2_32_RUNTIME_VERIFIED` | UNVERIFIED |

补充：`HOST_READY` 只认 `logs/` 下稳定性结果文件，`p2_host.md` 的 `HOST_VERDICT=UNSTABLE` 仅作旁证，不冒充 logs 结果；`ARTIFACT_READY` 当前为 PASS（77/77 SHA 匹配、0 missing、0 mismatch、Image 在清单内）；其余 7 项未见显式结论，保持 UNVERIFIED。

## 4. 判定规则与输出

- `STATIC_READY`：P3-A、P3-B 均 GO → GO；任一 NO_GO → NO_GO；有 UNVERIFIED/前置未 GO → NOT_READY。
- `OPERATIONAL_READY`：8 项全 PASS → GO；任一 FAIL → NO_GO；否则 NOT_READY。
- `FINAL_VERDICT`：`STATIC_READY=NO_GO` 或 `OPERATIONAL_READY=NO_GO` → BLOCKED；`STATIC_READY=GO` 且除 `AUTHORIZED`、`RUNTIME_VERIFIED` 外 6 项全 PASS，且无操作门禁 FAIL → READY_FOR_USER_AUTHORIZATION；其余 → CONDITIONAL_READY。
- `STATIC_READY=GO` 不单独推出可执行；P3-C/P3-D 未 PASS 只使 `RUNTIME_VERIFIED` 保持 UNVERIFIED，不阻断 P3-A 授权（可出现 `OPERATIONAL_READY=NOT_READY` 而 `FINAL_VERDICT=READY_FOR_USER_AUTHORIZATION`）；任一操作门禁 FAIL 不会得到 READY。
- `RUNTIME_VERIFIED` 是运行期状态，`PASS`/`UNVERIFIED` 不改变 READY 判定；只有 `FAIL` 会经 `OPERATIONAL_READY=NO_GO` 触发 BLOCKED，避免 P3-C/P3-D 与 P3-A 授权的循环依赖。
- `BLOCKERS` 只放硬阻断（STATIC_READY=NO_GO 的 FAIL 判据、操作门禁 FAIL）；UNVERIFIED 进 `CONDITIONS`，不伪装成 PASS。
- 退出码：`FINAL_VERDICT=BLOCKED` → 1；`READY_FOR_USER_AUTHORIZATION`/`CONDITIONAL_READY` → 0；`--expect` 不匹配 → 2。`CONDITIONAL_READY` 退出 0 只表示“无硬阻断”，不等于可上机。
- 文件证据的显式写法：`KEY=PASS|FAIL|UNVERIFIED`、`KEY: ...`、Markdown 表格 `| KEY | PASS |`、标题 `### KEY — PASS`；GO/NO_GO/STABLE 等规范化为 PASS/FAIL，NOT_READY 规范化为 UNVERIFIED；同一文件内出现 FAIL 以 FAIL 为准。
- 授权默认 UNVERIFIED；环境变量或授权文件只有显式 `YES/1/TRUE/AUTHORIZED/APPROVED` 才 PASS，显式拒绝仍记 UNVERIFIED 并注明“不启动真机”。

## 5. 当前实跑结果（2026-12-13T03:40:51+08:00）

```text
STATIC_READY: NOT_READY (P3-A=NOT_READY, P3-B=NOT_READY; P3-C/P3-D excluded)
OPERATIONAL_READY: NOT_READY (PASS=1 FAIL=0 UNVERIFIED=7 total=8)
BLOCKERS: none
FINAL_VERDICT: CONDITIONAL_READY
exit 0
```

8 项：HOST_READY=UNVERIFIED、ARTIFACT_READY=PASS、RESMEM_READY=UNVERIFIED、OBSERVE_READY=UNVERIFIED、RECOVERY_READY=UNVERIFIED、DATA_SAFE=UNVERIFIED、AUTHORIZED=UNVERIFIED、RUNTIME_VERIFIED=UNVERIFIED。旧 `P3 OVERALL` 为 NO-GO（四级全 GO 的兼容聚合值，仅展示，不再用于准入）。

## 6. 结论

当前 `FINAL_VERDICT=CONDITIONAL_READY`：没有硬阻断，但还不能向用户申请真机授权。先补齐 `docs/_parts/p2_32_recovery.md`（OBSERVE/RECOVERY/DATA_SAFE）、`logs/` 宿主稳定性结果、reserved-memory 复核结论与授权文件，再重跑；P3-C/P3-D 的运行证据可异步补齐，不阻塞 P3-A 授权流程。
