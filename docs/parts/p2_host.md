# P2.28 宿主稳定性记录（WSL2 / 16 GB 配置）

HOST_VERDICT=STABLE
HOST_VERDICT_REASON=16GB 内存上限 + 8GB swap 配置下，03:06–04:45 观测窗口内连续 5 次干净完整构建（累计 >60 分钟构建负载）零 panic、零新增转储、采样无空洞；pagefile 仍为固定 9079 MB，根因未确证，故"稳定"仅限本轮窗口与配置

## 配置

| 项 | 值 |
|----|----|
| `.wslconfig` | `memory=16GB`、`swap=8GB`、`swapFile=G:\WSL\swap.vhdx`、`networkingMode=mirrored`、`autoProxy=true` |
| 回滚备份 | `D:\Project\REDMI\__wsl\wslconfig_backup_20261213.wslconfig` |
| guest 实测 | `MemTotal=16,028,352,512 B`、swap 8 GiB、`nproc=16` |

## 构建矩阵（全部 CLEAN=1 干净构建）

| 构建 | 开始 | 耗时 | 峰值 RSS | 结果 |
|------|------|------|----------|------|
| N1 | 03:10:42 | 766 s | 8,584 MiB | BUILD_OK |
| N2 | 03:27:52 | 840 s | 9,541 MiB | BUILD_OK |
| N3 | 03:43:43 | 775 s | 8,576 MiB | BUILD_OK |
| repro_a | 03:57:14 | 835 s | 见日志 | REPRO_BUILD_OK |
| repro_b | 04:2x | — | 见日志 | 见报告 §3 |

## 监控数据

- 采样：`host_monitor.csv`，6 秒一行，无 >30 秒空洞。
- 崩溃转储计数：窗口开始 9、窗口结束 9 → **零新增**。
- 提交率：构建期间 p50≈94–96%、峰值 99%；vmmemWSL 提交峰值 16,444 MB（贴着 16 GB 上限）。
- pagefile 峰值 6,830 MB（历史 panic 时是 9,079 MB = 固定容量上限）。

## 边界

1. "稳定"是**观测窗口内的统计结论**，不是根因证明；宿主的单条 WHEA（2026-11-12，PCIe AER）仍未解释。
2. pagefile 未改为系统管理，配置改动只有 `memory=16GB` 一处，可随时回滚。
3. 采样间隔 6 秒，理论上可能漏掉亚秒级尖峰。
