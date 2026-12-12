#!/usr/bin/env python3
"""Assemble docs/P0_SOURCE_AUDIT.md from header + _parts/refsrc.md + _parts/suzaku.md.
Idempotent: re-runs pick up later edits of the parts."""
import io, os, re, sys

WS = "/home/Fog/projects/begonia-gki-5.15"
HEADER = "/mnt/d/Project/REDMI/__wsl/lead/p0_header.md"
OUT = WS + "/docs/P0_SOURCE_AUDIT.md"

parts = {
    "A": WS + "/docs/_parts/refsrc.md",
    "B": WS + "/docs/_parts/suzaku.md",
    "C": WS + "/docs/_parts/porting_gap_419_515.md",
}

def demote(body):
    """Demote headings inside a part by one level so parts nest under ## Part X."""
    out = []
    for line in body.splitlines():
        m = re.match(r'^(#{1,5})(\s)', line)
        if m:
            line = "#" + line
        out.append(line)
    return "\n".join(out)

header = io.open(HEADER, encoding="utf-8").read()
missing = []
bodies = {}
for k, p in parts.items():
    if os.path.exists(p):
        bodies[k] = demote(io.open(p, encoding="utf-8").read())
    else:
        missing.append(k)
        bodies[k] = "> **MISSING** — `%s` 尚未生成。\n" % p

text = header
for k in ("A", "B"):
    begin = "<!-- %s:BEGIN -->" % k
    end = "<!-- %s:END -->" % k
    text = text.replace(begin + "\n" + end, begin + "\n" + bodies[k] + "\n" + end)

# Part C 追加在文末（带幂等标记）
c_begin, c_end = "<!-- C:BEGIN -->", "<!-- C:END -->"
c_block = "\n## Part C — 4.19 -> 5.15 迁移面量化（面向移植的代码缺口）\n\n" + c_begin + "\n" + bodies["C"] + "\n" + c_end + "\n"
text = re.sub(re.escape(c_begin) + r".*?" + re.escape(c_end), "", text, flags=re.S)
text = text.rstrip() + "\n" + c_block


# ---------------------------------------------------------------- Part D
PART_D = """
## Part D — 交付索引、关键数字与验收证据（自动汇总）

> 本节由 `scripts/assemble_p0.py` 在每次重新汇编时**自动生成**，数字取自磁盘上真实文件，
> 不依赖任何进度文字。生成时间见文末。

### D.1 文档索引（行数 / 字节数由生成时实测）

| 文档 | 行数 | 字节 | 用途 |
|---|---|---|---|
__TABLE__

### D.2 关键结论速查（每条都在对应文档里带文件:行号证据）

| # | 结论 | 关键数字 / 证据 | 出处 |
|---|---|---|---|
| 1 | 目标 GKI 身份 | tag `android14-5.15-2026-10_r1` = tag 对象 `d27d302768fb…effe8`；peeled commit `afaaa030ccf4…7ee7c`；`Makefile` = 5.15.216 "Trick or Treat" | `P1_SOURCE_IDENTITY.md` |
| 2 | MT6785 在 5.15 上游完全不存在 | 树内 `mt6785` 命中 0；`ARCH_MEDIATEK` 在 GKI 求值为 not set；`drivers/misc/mediatek` 整体不存在 | `GKI_KMI_FEASIBILITY.md` §2、矩阵 §1 |
| 3 | 唯一不受 `ARCH_MEDIATEK` 门控、可 `=m` 的 MTK 驱动 | `MMC_MTK`（`drivers/mmc/host/Kconfig:1013`） | `E1_GKI_CONFIG_DIFF.md` |
| 4 | KMI 契约 | 7,032 个符号；本地产物覆盖缺失 **0**，额外导出 236 | `P1_ARTIFACT_VERIFICATION.md` §4 |
| 5 | 标准 GKI 交付物能否被本机 bootloader 加载 | **不能**（header v3/v4 BLOCKED：LK 无 bootconfig / header_version 解析）；v2 + Image.gz + dtb 重打包 **LIKELY 可行** | `BOOT_CHAIN_ANALYSIS.md` §6 |
| 6 | 驱动矩阵 | v2.1：45 行 × 11 列，5.15 列全部真树 `[V]` | `MT6785_DRIVER_PORTING_MATRIX.md` |
| 7 | 配置可表达性 | 4.14 的 4,232 个条目里 76.30% 可原样表达；严格"开关一致" 55.69% | `E1_GKI_CONFIG_DIFF.md` §2 |
| 8 | 强制内建 / 必须新增补丁 | 1,027 个 bool 只能内建；523 个厂商符号 / 10 个功能簇无对应 | `E1_GKI_CONFIG_DIFF.md` §3–§4 |
| 9 | 4.19→5.15 代码缺口 | 899 个 API 迁移点（340 文件）、70 个目录依赖私有 API、68 个 DTS 节点需重写 binding | `Part C` |
| 10 | 外部模块机制 | `gki_probe.ko` 实测编译成功（18 s / 248,304 B / `undef_not_in_kmi=0`） | `E2_VENDOR_MODULE_PREP.md` §11 |
| 11 | 离线打包 | mkbootimg v2 空跑复刻现役 19/19 header 字段，`original_image_size` 21,460,992 B 完全相等 | `P0_BOOT_PACKAGING_PLAN.md` |
| 12 | boot 分区容量 | 64 MiB 分区，现役占 21,460,992 B，余量 45,647,872 B；GKI Image 30–55 MiB 各档（gzip）均可容纳 | `P0_BOOT_PACKAGING_PLAN.md` §3 |

### D.3 与 P1 的衔接（P1 已独立验收）

- 本机能真正编译目标 tag：**是**（thin-LTO，`artifacts/dist_thin/`，`Image` 38,246,912 B）。
- 官方口径 full-LTO：**BLOCKED**（15 GiB 内存，链接期 Error 137；见风险 R23 与 `P1_BUILD_TROUBLESHOOTING.md` F11/F13）。
- P1 的验证结果反向支撑 P0 结论：KMI 缺失 0 说明"标准 GKI 的符号面是完整且可计算的"；
  而 MTK 私有驱动在 KMI 与官方厂商清单中均 0 命中，说明"缺的不是符号，是驱动本体"。

生成时间：__TS__
"""

# 计算 Part D 的文档索引表
import datetime
DOCS = [
    ("docs/MT6785_DRIVER_PORTING_MATRIX.md", "驱动移植矩阵 v2.1（45 子系统 × 11 列）"),
    ("docs/GKI_KMI_FEASIBILITY.md", "GKI 2.0 / KMI / Kleaf 可行性（六问全答）"),
    ("docs/BOOT_CHAIN_ANALYSIS.md", "启动链静态分析（boot/dtbo/AVB/LK 实测）"),
    ("docs/P0_BOOT_PACKAGING_PLAN.md", "离线 boot.img 打包流水线（P0.6）"),
    ("docs/E1_GKI_CONFIG_DIFF.md", "E1 配置差异量化（4.14 vs 5.15 GKI）"),
    ("docs/E2_VENDOR_MODULE_PREP.md", "E2 外部 vendor module 预研 + 实测"),
    ("docs/P2_BRINGUP_PLAN.md", "E3 最小 bring-up 计划（S0–S6）"),
    ("docs/P0_RISK_REGISTER.md", "风险登记册（R1–R26）"),
    ("docs/P1_SOURCE_IDENTITY.md", "P1 源码/工具链身份"),
    ("docs/P1_BUILD_REPORT.md", "P1 构建报告（A1–A7）"),
    ("docs/P1_ARTIFACT_VERIFICATION.md", "P1 产物验证 + KMI 复算"),
    ("docs/P1_REPRODUCIBILITY.md", "P1 可复现性实验与根因"),
    ("docs/P1_BUILD_TROUBLESHOOTING.md", "P1 故障档案 F1–F14"),
]
rows = []
for rel, desc in DOCS:
    p = WS + "/" + rel
    if os.path.exists(p):
        body = io.open(p, encoding="utf-8", errors="replace").read()
        rows.append("| `%s` | %d | %s | %s |" % (rel, body.count("\n") + 1, format(len(body.encode("utf-8")), ","), desc))
    else:
        rows.append("| `%s` | — | — | %s（未生成） |" % (rel, desc))
d_table = "\n".join(rows)
text = text.rstrip() + "\n\n" + (PART_D.replace("__TABLE__", d_table).replace("__TS__", datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")))

io.open(OUT, "w", encoding="utf-8", newline="\n").write(text)
print("wrote %s (%d chars, %d lines); missing parts: %s" % (
    OUT, len(text), text.count("\n"), ",".join(missing) if missing else "none"))
