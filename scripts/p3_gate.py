#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""p3_gate.py - begonia (MT6785 / Redmi Note 8 Pro) P3 admission gate.

P2.25 rework:
  * storage topology is probed from real device evidence, never from the
    old "mmc0 is eMMC" assumption; insufficient evidence => UNKNOWN;
  * P3 is split into P3-A / P3-B / P3-C / P3-D (P3_LEVELS);
  * static checks are evidence only, never proof of on-device execution;
  * anything not verified on hardware stays UNVERIFIED and can never be PASS.

Read-only with respect to sources/ and artifacts/.  External commands are
restricted to a tiny whitelist (dtc / cpp) and only ever read sources or a
temporary directory.  The script writes its own reports under logs/.
"""

from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ART = ROOT / "artifacts"
LOGS = ROOT / "logs"
OFFLINE_DIR = LOGS / "offline"
DEV_STAGE = LOGS / "bootchain" / "stage" / "dev"
DTS_DIR = ROOT / "sources/gki/common/arch/arm64/boot/dts/mediatek"
SAFE_TOOLS = {"dtc", "cpp"}

# ---------------------------------------------------------------------------
# Four P3 levels.  "check_ids" is documentation for humans; the actual
# mapping lives on each registered check (Gate.add(..., level=...)).
# ---------------------------------------------------------------------------
P3_LEVELS = [
    {
        "level": "P3-A",
        "title": "buildable（可构建、可装载）",
        "requirements": [
            "可构建且可溯源的 Image/DTB（provenance + BUILD_OK）",
            "DTB 编译、round-trip 与 boot 头/压缩/装载预算自洽",
            "串口 earlycon 通路（DT chosen/stdout-path + console 参数）",
            "失败可恢复手段（stock boot 备份/fastboot/串口），未实机演练只记 UNVERIFIED",
        ],
    },
    {
        "level": "P3-B",
        "title": "bringup-ready（SoC 基础驱动 + UFS host/PHY 静态就绪）",
        "requirements": [
            "clock/pinctrl/eint/pwrap/regulator 最小集合与依赖自洽",
            "UFS host DT（ufshci@11270000）与 PHY DT（ufs_mphy@11fa0000）静态有效",
            "MediaTek UFS host/PHY 驱动配置进树（SCSI_UFS_MEDIATEK / PHY_MTK_UFS）",
            "MMC/MSDC 在 UFS 启动路径下降级为非关键旁证",
        ],
    },
    {
        "level": "P3-C",
        "title": "storage/runtime（UFS 系统存储的目标内核运行时识别）",
        "requirements": [
            "storage.topology 必须由真机证据判定为 UFS，不得默认 eMMC",
            "目标内核出现 ufshcd scsi_host、platform driver 绑定、sda/sdb/sdc",
            "/dev/block/by-name/boot 可读且首 8 字节为 ANDROID!",
            "以上均为目标内核运行时条件；stock 日志不能替代",
        ],
    },
    {
        "level": "P3-D",
        "title": "first-stage-boot（Android init 与 platform/bootdevice 挂载）",
        "requirements": [
            "ROM fstab 的 platform/bootdevice/by-name/* 路径必须被 5.15 内核满足",
            "AVB 只读检查（自编 boot 需重签或关闭验证）",
            "目标内核启动到 Android init 并完成 /system /vendor /data 挂载",
            "userdata 格式化/加密策略明确；未实机验证不得记 PASS",
        ],
    },
]

# 16 counted policy criteria.  Every criterion carries source/severity/blocks.
# state rule: structural contradiction => fail; target-runtime evidence absent
# or stock-only evidence => unverified; deterministic static evidence => pass.
CRITERIA = [
    {
        "id": "A1_build",
        "level": "P3-A",
        "title": "构建退出码与产物可溯源",
        "source": ["artifacts/provenance_*.txt", "logs/device_build_*.log", "artifacts/dist_begonia/Image"],
        "severity": "blocker",
        "blocks": ["O01_build_exit"],
    },
    {
        "id": "A2_artifacts_arch",
        "level": "P3-A",
        "title": "产物齐全 + 架构/版本自洽",
        "source": ["dist/Image", "dist/.config", "dist/vmlinux", "dist/System.map"],
        "severity": "blocker",
        "blocks": ["O02_artifacts_present", "O03_arch_check", "O04_version_check"],
    },
    {
        "id": "A3_dts_compile",
        "level": "P3-A",
        "title": "DTS 可编译（dtc/cpp）",
        "source": ["sources/gki/common/arch/arm64/boot/dts/mediatek/mt6785*.dts*"],
        "severity": "blocker",
        "blocks": ["O08_dts_compile"],
    },
    {
        "id": "A4_uart_early",
        "level": "P3-A",
        "title": "串口/早期日志通路",
        "source": ["DTB chosen/stdout-path", "DTB serial@11002000", "cmdline console="],
        "severity": "blocker",
        "blocks": ["G05_uart_early"],
    },
    {
        "id": "A5_boot_image",
        "level": "P3-A",
        "title": "boot 头/载荷/压缩/装载预算自洽",
        "source": ["logs/offline/boot/pack_*/boot*.img", "dist/Image*", "boot_roundtrip_*.txt"],
        "severity": "blocker",
        "blocks": ["G11_boot_header", "G12_compression", "G13_load_budget"],
    },
    {
        "id": "A6_dtb_roundtrip",
        "level": "P3-A",
        "title": "DTB round-trip 一致",
        "source": ["dist/mt6785-begonia.dtb", "dtc -I dtb -O dts"],
        "severity": "blocker",
        "blocks": ["G09_dtb_roundtrip"],
    },
    {
        "id": "B1_soc_basic",
        "level": "P3-B",
        "title": "SoC 基础节点集合",
        "source": ["DTB topckgen/infracfg/apmix/pwrap/serial"],
        "severity": "blocker",
        "blocks": ["G03_soc_basic"],
    },
    {
        "id": "B2_clock",
        "level": "P3-B",
        "title": "clock provider 与消费关系",
        "source": ["DTB clock-controller", "drivers/clk/mediatek/clk-mt6785.c"],
        "severity": "blocker",
        "blocks": ["G04_clock_provider"],
    },
    {
        "id": "B3_pinctrl_eint",
        "level": "P3-B",
        "title": "pinctrl/eint 表与节点",
        "source": ["DTB pinctrl/eint", "pinctrl-mt6785.c/.h"],
        "severity": "blocker",
        "blocks": ["G06_pinctrl_eint", "O09_pinctrl_tables"],
    },
    {
        "id": "B4_pwrap",
        "level": "P3-B",
        "title": "pwrap/PMIC regulator",
        "source": ["DTB pwrap", "mt6359.dtsi", "CONFIG_MTK_PMIC_WRAP"],
        "severity": "blocker",
        "blocks": ["G07_pmic_regulator"],
    },
    {
        "id": "B5_ufs_host_dt",
        "level": "P3-B",
        "title": "UFS host DT（ufshci@11270000）",
        "source": ["DTS ufshci@11270000", "drivers/ufs/host/ufs-mediatek.c binding"],
        "severity": "blocker",
        "blocks": ["C02_ufs_host_dt", "C06_ufs_supplies"],
    },
    {
        "id": "B6_ufs_phy_dt",
        "level": "P3-B",
        "title": "UFS PHY DT（ufs-phy@11fa0000）",
        "source": ["DTS ufs_mphy@11fa0000", "drivers/phy/mediatek/phy-mtk-ufs.c binding"],
        "severity": "blocker",
        "blocks": ["C03_ufs_phy_dt"],
    },
    {
        "id": "B7_ufs_config",
        "level": "P3-B",
        "title": "MediaTek UFS host/PHY 驱动配置",
        "source": [".config", "arch/arm64/configs/*begonia*defconfig"],
        "severity": "blocker",
        "blocks": ["C04_ufs_host_driver", "C05_ufs_phy_driver"],
    },
    {
        "id": "C1_ufs_runtime",
        "level": "P3-C",
        "title": "目标内核 UFS 运行时识别",
        "source": ["/sys/class/scsi_host/", "/sys/bus/platform/drivers/ufshcd*", "/proc/partitions", "/dev/block/by-name/boot"],
        "severity": "blocker",
        "runtime": True,
        "blocks": [
            "C01_storage_topology", "C08_ufs_host_sysfs", "C09_ufs_driver_bound",
            "C10_ufs_partitions", "C11_boot_android_magic", "HW03_storage_probe_log",
        ],
    },
    {
        "id": "D1_bootdevice_path",
        "level": "P3-D",
        "title": "platform/bootdevice/by-name 路径兼容",
        "source": ["drivers/ufs/host/ufs-mediatek.c", "DTS bootdevice", "logs/bootchain/parse4.log"],
        "severity": "blocker",
        "blocks": ["D03_bootdevice_path"],
    },
    {
        "id": "D2_android_init",
        "level": "P3-D",
        "title": "目标内核启动到 Android init 并挂载",
        "source": ["serial/earlycon/dmesg", "init mount logs", "AVB/userdata 策略"],
        "severity": "blocker",
        "runtime": True,
        "blocks": ["HW04_android_init_log"],
    },
]

# These five are displayed, carry state/evidence, but are NEVER counted and
# are NEVER rendered as PASS (even if the underlying check says PASS).
AUXILIARY = [
    {"id": "G01_host_reliability", "level": "P3-A", "title": "构建主机稳定性（环境旁证）",
     "source": ["docs/parts/p2_host.md"], "severity": "info"},
    {"id": "G10_reserved_mem", "level": "P3-A", "title": "reserved-memory 冲突（需目标内核日志）",
     "source": ["DTB reserved-memory", "target dmesg"], "severity": "warn"},
    {"id": "G14_avb", "level": "P3-D", "title": "AVB 只读检查（自编 boot 未重签）",
     "source": ["boot_roundtrip AVB_FOOTER", "vbmeta"], "severity": "warn"},
    {"id": "G15_recovery", "level": "P3-A", "title": "失败恢复路径（未实机演练）",
     "source": ["stock boot 备份", "fastboot/串口"], "severity": "warn"},
    {"id": "G16_user_data", "level": "P3-D", "title": "userdata 格式化/加密策略",
     "source": ["fstab", "stock 分区表"], "severity": "warn"},
]

STATUS = ("PASS", "FAIL", "UNVERIFIED")
STATE = ("pass", "fail", "unverified")

# ---------------------------------------------------------------------------
# P2.32 operational admission gates.  STATIC_READY only answers "does the
# artifact look like the intended build"; these eight gates answer "is it
# responsible to touch the real phone".  They are intentionally independent
# of the P3-A..D level chain so that missing runtime evidence for P3-C/P3-D
# cannot create a circular dependency that blocks P3-A user authorization.
# ---------------------------------------------------------------------------
OPERATIONAL_GATES = [
    {
        "id": "HOST_READY",
        "title": "宿主稳定性（构建/日志主机可连续工作）",
        "requirement": "logs/ 下稳定性验证结果文件给出 HOST_READY=PASS/FAIL；未见到结果文件=UNVERIFIED",
        "source": ["logs/**/*stability*", "logs/**/HOST_READY*", "docs/parts/p2_host.md（旁证）"],
    },
    {
        "id": "ARTIFACT_READY",
        "title": "构建产物身份与完整性（provenance + SHA 清单）",
        "requirement": "dist 与 provenance 可追溯，且 SHA 清单逐项匹配；不匹配=FAIL，无清单=UNVERIFIED",
        "source": ["artifacts/p2_27/<dist>.sha256", "artifacts/<dist>/{SHA256SUMS,MANIFEST.txt}"],
    },
    {
        "id": "RESMEM_READY",
        "title": "reserved-memory 风险复核（目标内核证据）",
        "requirement": "docs/parts 证据给出 RESMEM_READY=PASS/FAIL；未见到显式结论=UNVERIFIED",
        "source": ["docs/parts/p2_32_resmem.md", "docs/parts/p2_32_recovery.md", "docs/parts/p2_dts*.md"],
    },
    {
        "id": "OBSERVE_READY",
        "title": "启动验证机制与早期日志可观察性",
        "requirement": "docs/parts/p2_32_recovery.md 给出 OBSERVE_READY=PASS/FAIL；未见到=UNVERIFIED",
        "source": ["docs/parts/p2_32_recovery.md"],
    },
    {
        "id": "RECOVERY_READY",
        "title": "失败恢复路径（stock boot / fastboot / 串口）",
        "requirement": "docs/parts/p2_32_recovery.md 给出 RECOVERY_READY=PASS/FAIL；未见到=UNVERIFIED",
        "source": ["docs/parts/p2_32_recovery.md"],
    },
    {
        "id": "DATA_SAFE",
        "title": "用户数据保护方案（不格式化/不清 userdata）",
        "requirement": "docs/parts/p2_32_recovery.md 给出 DATA_SAFE=PASS/FAIL；未见到=UNVERIFIED",
        "source": ["docs/parts/p2_32_recovery.md"],
    },
    {
        "id": "AUTHORIZED",
        "title": "用户是否已明确授权真机启动",
        "requirement": "默认 UNVERIFIED；仅环境变量或授权文件显式 AUTHORIZED=YES 才 PASS",
        "source": ["env BEGONIA*_AUTHORIZED", "docs/parts/p2_32_authorization.txt"],
    },
    {
        "id": "RUNTIME_VERIFIED",
        "title": "目标内核运行期验证状态",
        "requirement": "P3-C 与 P3-D 均 GO，或存在目标内核运行验证记录；否则 UNVERIFIED",
        "source": ["P3-C/P3-D level status", "logs/p2_32_runtime_verified.txt"],
    },
]

AUTH_ENV_NAMES = (
    "BEGONIA_DEVICE_AUTHORIZED",
    "BEGONIA_DEVICE_BOOT_AUTHORIZED",
    "BEGONIA_P2_32_AUTHORIZED",
    "BEGONIA_AUTHORIZED",
    "P2_32_AUTHORIZED",
    "P2_32_DEVICE_AUTHORIZED",
    "DEVICE_BOOT_AUTHORIZED",
    "REAL_DEVICE_BOOT_AUTHORIZED",
)
AUTH_FILE_CANDIDATES = (
    "docs/parts/p2_32_authorization.txt",
    "docs/parts/p2_32_authorization.md",
    "docs/parts/p2_32_authorized.txt",
    "artifacts/p2_32_authorization.txt",
    "artifacts/p2_32_authorization.md",
    "logs/p2_32_authorization.txt",
    "logs/p2_32_authorization.md",
)
RUNTIME_ENV_NAMES = (
    "BEGONIA_RUNTIME_VERIFIED",
    "P2_32_RUNTIME_VERIFIED",
    "RUNTIME_VERIFIED",
)
RUNTIME_FILE_CANDIDATES = (
    "logs/p2_32_runtime_verified.txt",
    "logs/p2_32_runtime_verified.md",
    "logs/runtime_verified.txt",
)


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------
def now_iso() -> str:
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def rel(path: Path | None) -> str:
    if path is None:
        return "-"
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


PARTS_DIRS = [ROOT / "docs/parts", ROOT / "docs/parts"]


def part_path(name: str) -> Path:
    """parts 文档目录双兼容：repo 现用 docs/parts，旧脚本写 docs/parts。"""
    for d in PARTS_DIRS:
        cand = d / name
        if cand.is_file():
            return cand
    return PARTS_DIRS[0] / name


def read_text(path: Path, limit: int | None = None) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            return fh.read(limit) if limit else fh.read()
    except OSError:
        return ""


def read_tail(path: Path, limit: int = 200_000) -> str:
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            if size > limit:
                fh.seek(size - limit)
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


def sha256_file(path: Path, limit: int | None = None) -> str:
    h = hashlib.sha256()
    try:
        with path.open("rb") as fh:
            left = limit
            while True:
                chunk_size = 1 << 20 if left is None else min(1 << 20, left)
                if chunk_size <= 0:
                    break
                chunk = fh.read(chunk_size)
                if not chunk:
                    break
                h.update(chunk)
                if left is not None:
                    left -= len(chunk)
    except OSError:
        return ""
    return h.hexdigest()


def latest(paths, key=None):
    paths = [p for p in paths if p]
    if not paths:
        return None
    return max(paths, key=key or (lambda p: p.stat().st_mtime))


def run_safe(argv, timeout=120, input_data=None):
    """Run one of the whitelisted read-only tools.  Returns (rc, out, err)."""
    name = Path(argv[0]).name
    if name not in SAFE_TOOLS:
        return 127, "", f"blocked: '{name}' not in safe-tool whitelist {sorted(SAFE_TOOLS)}"
    try:
        cp = subprocess.run(
            [str(a) for a in argv],
            input=input_data,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
            check=False,
        )
        return (
            cp.returncode,
            cp.stdout.decode("utf-8", "replace"),
            cp.stderr.decode("utf-8", "replace"),
        )
    except FileNotFoundError:
        return 127, "", f"tool not found: {name}"
    except subprocess.TimeoutExpired:
        return 124, "", f"tool timeout after {timeout}s: {name}"


def block_span(text: str, label: str) -> str | None:
    """Return the brace-balanced body of a DT node identified by its label."""
    m = re.search(r"(?m)^\s*(?:[\w-]+:\s*)?" + re.escape(label) + r"\s*\{", text)
    if not m:
        return None
    start = m.start()
    i = text.find("{", m.start())
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                return text[start : j + 1]
    return None


def node_status(span: str | None) -> str | None:
    if span is None:
        return None
    m = re.search(r'status\s*=\s*"([^"]+)"', span)
    return m.group(1) if m else "okay"


def prop(span: str | None, name: str) -> str | None:
    if span is None:
        return None
    m = re.search(re.escape(name) + r"\s*=\s*(.+?);", span, re.S)
    return m.group(1).strip() if m else None


def shorten(text: str, limit: int = 420) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def decompile_sidecar_dtb(dtb: Path | None) -> str:
    """Decompile the board DTB that sits next to the SoC DTB.

    The SoC dtsi keeps ufshci/ufs-phy disabled; status/vcc-supply live in
    the board dts, so only the board DTB carries the effective tree.
    """
    if not dtb:
        return ""
    for cand in ("mt6785-begonia.dtb", "mt6785-evb.dtb"):
        p = dtb.parent / cand
        if not p.is_file():
            continue
        rc, out, _err = run_safe(["dtc", "-I", "dtb", "-O", "dts", str(p)], timeout=60)
        if rc == 0 and out.strip():
            return out
    return ""


# ---------------------------------------------------------------------------
# Gate
# ---------------------------------------------------------------------------
class Gate:
    def __init__(self, args):
        self.args = args
        self.notes: list[str] = []
        self.checks: list[dict] = []
        self.criteria: list[dict] = []
        self.auxiliary: list[dict] = []
        self.storage: dict = {}
        self.levels: list[dict] = []
        self.level_filter: set[str] = set()
        self.expect_result: dict = {}
        self.dist_selection: dict = {}
        self.operational: list[dict] = []
        self.readiness: dict = {}
        self._src_dts_cache: str | None = None
        self.dist = self._select_dist()
        self.dtb = self._select_dtb()
        self.boot = self._select_boot()
        self.dtb_text = self._decompile_dtb()
        self.board_dtb_text = decompile_sidecar_dtb(self.dtb)
        self.config = self._read_config()
        self.prov_path, self.prov = self._find_provenance()
        self.offline = self._read_offline_summary()
        self.build_logs = self._scan_build_logs()

    # ---------------------------------------------------------------- select
    @staticmethod
    def _dist_traceable(p: Path) -> tuple[bool, str]:
        """True only when dist/Image matches a provenance sha256 and size."""
        image = p / "Image"
        if not image.is_file() or not image.stat().st_size:
            return False, "no Image"
        size = image.stat().st_size
        sha = sha256_file(image)
        for prov in sorted(ART.glob("provenance_*.txt"), key=lambda x: x.stat().st_mtime, reverse=True):
            fields = parse_provenance(prov)
            if fields.get("size", {}).get("Image") != size:
                continue
            if fields.get("sha256", {}).get("Image") == sha:
                return True, rel(prov)
        return False, "no provenance match"

    def _select_dist(self) -> Path | None:
        if self.args.dist:
            p = Path(self.args.dist)
            p = p if p.is_absolute() else (ROOT / p)
            ok, why = self._dist_traceable(p)
            self.dist_selection = {
                "selected": rel(p), "explicit": True, "traceable": ok,
                "provenance": why, "ignored_newer": [],
            }
            return p

        cands = [p for p in ART.glob("dist_begonia*") if p.is_dir()]
        usable = []
        for p in cands:
            missing = [
                n
                for n in ("Image", ".config")
                if not (p / n).is_file() or (p / n).stat().st_size == 0
            ]
            dtb = (p / "mt6785-begonia.dtb").is_file() or (p / "mt6785.dtb").is_file()
            if not missing and dtb:
                usable.append(p)
        pool = usable or cands
        if not pool:
            self.dist_selection = {"selected": "", "explicit": False, "traceable": False,
                                   "provenance": "", "ignored_newer": []}
            return None

        # P3 admission trusts traceable artifacts first.  A newer indep build
        # without provenance is recorded but cannot displace the canonical
        # traceable dist for admission evidence.
        traceable = []
        for p in pool:
            ok, why = self._dist_traceable(p)
            if ok:
                traceable.append((p, why))
        if traceable:
            selected, why = max(traceable, key=lambda item: (item[0].stat().st_mtime, item[0].name))
            ignored = [
                rel(p) for p in sorted(pool, key=lambda x: x.stat().st_mtime, reverse=True)
                if p != selected and p.stat().st_mtime > selected.stat().st_mtime
            ]
            self.dist_selection = {
                "selected": rel(selected), "explicit": False, "traceable": True,
                "provenance": why, "ignored_newer": ignored,
                "rule": "latest traceable dist wins; newer untraced dists recorded but not used",
            }
            return selected

        selected = max(
            pool,
            key=lambda p: (
                p.stat().st_mtime,
                1 if p.name == "dist_begonia" else 0,
                p.name,
            ),
        )
        self.dist_selection = {
            "selected": rel(selected), "explicit": False, "traceable": False,
            "provenance": "no traceable dist; fell back to latest usable",
            "ignored_newer": [],
            "rule": "no traceable dist: latest usable, provenance checks will be UNVERIFIED",
        }
        return selected

    def _select_dtb(self) -> Path | None:
        if self.args.dtb:
            p = Path(self.args.dtb)
            return p if p.is_absolute() else (ROOT / p)
        if self.dist:
            for name in ("mt6785-begonia.dtb", "mt6785.dtb"):
                p = self.dist / name
                if p.is_file() and p.stat().st_size:
                    return p
        cands = list((LOGS / "offline").glob("dts_*/mt6785-begonia.dtb"))
        return latest(cands)

    def _select_boot(self) -> Path | None:
        if self.args.boot:
            p = Path(self.args.boot)
            return p if p.is_absolute() else (ROOT / p)
        if self.dist:
            for p in sorted(self.dist.glob("boot*.img")):
                if p.stat().st_size:
                    return p
        cands = list((LOGS / "offline" / "boot").glob("pack_*/boot*.img"))
        return latest(cands)

    def _decompile_dtb(self) -> str:
        if not self.dtb or not self.dtb.is_file():
            self.notes.append("DTB 不存在，所有 DT 派生判据只能 UNVERIFIED")
            return ""
        rc, out, err = run_safe(["dtc", "-I", "dtb", "-O", "dts", str(self.dtb)], timeout=60)
        if rc != 0 or not out:
            self.notes.append(f"DTB 反编译失败: {shorten(err, 200)}")
            return ""
        return out

    def _read_config(self) -> dict:
        cfg = self.dist / ".config" if self.dist else None
        values = {}
        if not cfg or not cfg.is_file():
            return values
        for raw in read_text(cfg).splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.startswith("# CONFIG_") and line.endswith(" is not set"):
                values[line[2:].split(" ", 1)[0]] = "n"
            elif line.startswith("CONFIG_") and "=" in line:
                key, _, value = line.partition("=")
                values[key] = value
        return values

    def source_dts_text(self) -> str:
        """Concatenated mt6785*.dts* source tree (not the built DTB)."""
        if self._src_dts_cache is not None:
            return self._src_dts_cache
        chunks = []
        if DTS_DIR.is_dir():
            for p in sorted(DTS_DIR.glob("mt6785*.dts*")):
                if p.is_file():
                    chunks.append(f"\n// ---- {rel(p)} ----\n" + read_text(p))
        self._src_dts_cache = "\n".join(chunks)
        return self._src_dts_cache

    @staticmethod
    def _parse_config_text(text: str) -> dict:
        values = {}
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.startswith("# CONFIG_") and line.endswith(" is not set"):
                values[line[2:].split(" ", 1)[0]] = "n"
            elif line.startswith("CONFIG_") and "=" in line:
                key, _, value = line.partition("=")
                values[key] = value
        return values

    def source_config(self) -> dict:
        values = {}
        cfg_dir = ROOT / "sources/gki/common/arch/arm64/configs"
        if cfg_dir.is_dir():
            for p in sorted(cfg_dir.glob("*begonia*defconfig")):
                values.update(self._parse_config_text(read_text(p)))
        return values

    def source_config_files(self) -> list[str]:
        cfg_dir = ROOT / "sources/gki/common/arch/arm64/configs"
        if not cfg_dir.is_dir():
            return []
        return [rel(p) for p in sorted(cfg_dir.glob("*begonia*defconfig"))]

    def source_node(self, names) -> tuple[str | None, str, str]:
        """Find a DT node in the source tree; return (span, file:line, name)."""
        for p in sorted(DTS_DIR.glob("mt6785*.dts*")):
            text = read_text(p)
            for name in names:
                m = re.search(r"(?m)^\s*(?:[\w-]+:\s*)?" + re.escape(name) + r"\s*\{", text)
                if not m:
                    continue
                span = block_span(text, name)
                if span:
                    line = text[: m.start()].count("\n") + 1
                    return span, f"{rel(p)}:{line}", name
        return None, "", ""

    def _find_provenance(self):
        cands = sorted(ART.glob("provenance_*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not cands:
            return None, {}
        image_sha = sha256_file(self.dist / "Image") if self.dist else ""
        fallback = None
        for p in cands:
            fields = parse_provenance(p)
            if fallback is None:
                fallback = (p, fields)
            if image_sha and fields.get("sha256", {}).get("Image") == image_sha:
                return p, fields
        return fallback

    def _read_offline_summary(self) -> dict:
        path = OFFLINE_DIR / "last_summary.txt"
        text = read_text(path)
        if not text:
            return {"path": None, "fresh": False, "dist": "", "lines": {}}
        lines = {}
        for raw in text.splitlines():
            m = re.match(r"^(PASS|FAIL|SKIP)\s+(\S+)\s+(.*)$", raw)
            if m:
                lines[m.group(2)] = {"status": m.group(1), "detail": m.group(3)}
        dist_field = ""
        for raw in text.splitlines():
            if raw.startswith("DIST="):
                dist_field = raw.split("=", 1)[1].strip()
        fresh = False
        if dist_field and self.dist:
            sdist = Path(dist_field)
            try:
                same = os.path.samefile(sdist, self.dist)
            except OSError:
                same = False
            if same or self._same_dist_content(sdist, self.dist):
                fresh = path.stat().st_mtime >= (self.dist / "Image").stat().st_mtime - 1
        return {
            "path": path,
            "fresh": fresh,
            "dist": dist_field,
            "lines": lines,
            "mtime": path.stat().st_mtime if path.exists() else 0,
        }

    @staticmethod
    def _same_dist_content(a: Path, b: Path) -> bool:
        for name in ("Image", ".config"):
            pa, pb = a / name, b / name
            if not pa.is_file() or not pb.is_file():
                return False
            if sha256_file(pa) != sha256_file(pb):
                return False
        return True

    def _scan_build_logs(self) -> list[dict]:
        rows = []
        for p in sorted(LOGS.glob("device_build_*.log"), key=lambda x: x.stat().st_mtime, reverse=True):
            text = read_tail(p, 120_000)
            if "BUILD_OK" in text:
                st = "OK"
            elif "BUILD_FAILED" in text:
                st = "FAILED"
            else:
                st = "IN_PROGRESS"
            rc = ""
            m = re.findall(r"^--- exit code: (\d+)", text, re.M)
            if m:
                rc = m[-1]
            rows.append({"path": p, "status": st, "rc": rc, "mtime": p.stat().st_mtime})
        return rows

    # ---------------------------------------------------------------- add
    def add(self, cid, level, status, evidence, blocking=True):
        if status not in STATUS:
            raise ValueError(status)
        self.checks.append(
            {
                "id": cid,
                "level": level,
                "status": status,
                "blocking": bool(blocking),
                "evidence": shorten(evidence),
            }
        )

    def get(self, cid):
        for c in self.checks:
            if c["id"] == cid:
                return c
        return None

    # ---------------------------------------------------------------- storage
    def probe_storage(self):
        ev: list[str] = []
        roles: list[str] = []
        votes = {"UFS": 0, "EMMC": 0}
        dts = self.dtb_text

        # 1) DT nodes: describes what this build supports, not hardware truth.
        ufs_span = block_span(dts, "ufshci@11270000") if dts else None
        ufsphy_span = block_span(dts, "ufs_mphy@11fa0000") if dts else None
        mmc_span = block_span(dts, "mmc@11230000") if dts else None
        if not ufs_span:
            ev.append("DTB: 无 ufshci@11270000 节点（本 5.15 树的缺口，不等于硬件没有 UFS）")
        elif node_status(ufs_span) == "okay":
            votes["UFS"] += 2
            ev.append("DTB: ufshci@11270000 status=okay")
        if not ufsphy_span:
            ev.append("DTB: 无 ufs_mphy@11fa0000 节点（同样只是本构建缺描述）")
        elif node_status(ufsphy_span) == "okay":
            votes["UFS"] += 1
            ev.append("DTB: ufs_mphy@11fa0000 status=okay")
        if mmc_span:
            st = node_status(mmc_span)
            roles.append(f"mmc@11230000 是本 5.15 DT 的 MSDC0 候选（status={st}），不是系统存储证据")
            ev.append(
                f"DTB: mmc@11230000 status={st}；源码注释称 msdc0=eMMC，但这是移植假设，"
                "旧版把它当系统存储正是本次要修掉的口径"
            )

        # 2) stock cmdline: boot_devices lists BOTH mmc and ufshci.
        cmdline = ""
        for p in (DEV_STAGE / "cmdline_raw.txt", DEV_STAGE / "proc_cmdline.txt"):
            if p.is_file():
                cmdline = read_text(p).strip()
                break
        if cmdline:
            m = re.search(r"androidboot\.boot_devices=([^\s]+)", cmdline)
            bd = m.group(1) if m else ""
            if bd:
                has_ufs = "ufshci" in bd or "11270000" in bd
                has_mmc = bool(re.search(r"(?:^|,)\d*\.?mmc(?:,|$)", bd))
                ev.append(f"cmdline: androidboot.boot_devices={bd}")
                if has_ufs and not has_mmc:
                    votes["UFS"] += 3
                elif has_mmc and not has_ufs:
                    votes["EMMC"] += 3
        if "bootdevice" in cmdline:
            ev.append("cmdline: 出现 bootdevice 路径前缀（by-name 挂载约定，不单独定性）")

        # 3) stock kernel early log: ufshcd bootdevice is the strongest signal.
        ramoops = read_text(DEV_STAGE / "console_ramoops.txt")
        if ramoops:
            if re.search(r"ufshcd bootdevice", ramoops):
                votes["UFS"] += 4
                lines = [ln for ln in ramoops.splitlines() if "ufshcd bootdevice" in ln]
                ev.append(f"console_ramoops: {shorten(lines[0], 160)}")
            if re.search(r"\bvufs\b.*regulator|regulator.*\bvufs\b", ramoops, re.I):
                votes["UFS"] += 1
                ev.append("console_ramoops: vufs regulator 被 UFS 链路引用")
            if re.search(r"\[sdc\]|sd 0:0:0:2", ramoops):
                votes["UFS"] += 2
                ev.append("console_ramoops: SCSI 磁盘 sdc 由 stock 内核枚举")

        # 4) modules / interrupts: stock kernel loaded UFS stack.
        modules = read_text(DEV_STAGE / "sys_module.txt")
        if modules and ("ufshcd_core" in modules or "ufshcd_pltfrm" in modules):
            votes["UFS"] += 1
            ev.append("sys_module.txt: stock 内核加载 ufshcd_core / ufshcd_pltfrm")
        irqs = read_text(DEV_STAGE / "proc_interrupts.txt")
        if irqs and re.search(r"(?m)^\s*\d+:.*ufshcd", irqs):
            votes["UFS"] += 1
            ev.append("proc_interrupts.txt: ufshcd 中断已注册")

        # 5) mounted internal partitions: sdc* => SCSI/UFS LUN, not mmcblk.
        mounts = read_text(DEV_STAGE / "proc_mounts.txt")
        if mounts:
            mounted = re.findall(
                r"^(/dev/block/(?:sd[a-z]+\d*|mmcblk\d+(?:p\d+)?))\s+"
                r"(/data|/metadata|/mnt/vendor/\S+)\s+",
                mounts,
                re.M,
            )
            if mounted:
                kinds = {m[0].split("/")[-1][:2] for m in mounted}
                sample = "; ".join(f"{src}->{mp}" for src, mp in mounted[:4])
                ev.append(f"proc_mounts: 内部分区 {sample}")
                if "sd" in kinds and "mm" not in kinds:
                    votes["UFS"] += 3
                elif "mm" in kinds and "sd" not in kinds:
                    votes["EMMC"] += 4

        # 6) by-name boot source from the real-device boot-chain read.
        bootdoc = read_text(ROOT / "docs" / "BOOT_CHAIN_ANALYSIS.md")
        if bootdoc:
            m = re.search(r"boot\s*->\s*/dev/block/(sd[a-z]+\d+|mmcblk\d+(?:p\d+)?)", bootdoc)
            if m:
                src = m.group(1)
                ev.append(f"BOOT_CHAIN_ANALYSIS.md: boot -> /dev/block/{src}")
                if src.startswith("sd"):
                    votes["UFS"] += 4
                elif src.startswith("mmcblk"):
                    votes["EMMC"] += 4
                if "sha256" in bootdoc.lower() and "stock" in bootdoc.lower():
                    ev.append("BOOT_CHAIN_ANALYSIS.md: by-name boot 的 sha256 与 stock boot 一致")
            cnt = len(set(re.findall(r"by-name/([A-Za-z0-9_.-]+)", bootdoc)))
            if cnt >= 10:
                ev.append(f"BOOT_CHAIN_ANALYSIS.md: 记录 {cnt} 个 by-name 分区")

        # 7) fstab: by-name is topology-neutral; the 'emmc' fs_type label is not evidence.
        parse4 = read_text(LOGS / "bootchain" / "parse4.log")
        if parse4:
            if "/dev/block/platform/bootdevice/by-name/boot" in parse4:
                ev.append("fstab(parse4.log): boot 使用 /dev/block/platform/bootdevice/by-name/boot")
            if re.search(r"\bemmc\b", parse4):
                ev.append("fstab(parse4.log): 原始分区 fs_type=emmc 是 MTK 旧标签，不能据此判 eMMC")

        # 8) mmc roles: make the old mmc0 assumption explicit and harmless.
        class_detail = read_text(DEV_STAGE / "class_detail.txt")
        if "platform/externdevice/mmc_host/mmc0" in class_detail:
            roles.append("mmc0 -> platform/externdevice/mmc_host/mmc0：外置 SD 控制器（无卡信息），不是系统存储")
            ev.append("class_detail.txt: mmc0 挂在 externdevice/mmc_host，属外置 SD 槽")
        elif "mmc_host/mmc0" in class_detail:
            roles.append("mmc0 存在，但缺少 controller 路径，无法定位角色")
        devnodes = read_text(DEV_STAGE / "devnodes.txt")
        if re.search(r"mmcblk0boot[01]\s*->\s*/dev/block/sd[a-z]", devnodes):
            roles.append("mmcblk0boot0/1 -> sda/sdb：4MiB 级 boot LUN 别名，不能当数据存储")
            ev.append("devnodes.txt: mmcblk0boot0/1 实际指向 sda/sdb（UFS boot LUN 别名）")
        if cmdline and re.search(r"(?:^|,)\d+\.mmc(?:,|$)", cmdline):
            roles.append("cmdline boot_devices 同时列出 11230000.mmc 与 11270000.ufshci（兼容项，不能单独定性）")

        ufs, emmc = votes["UFS"], votes["EMMC"]
        if ufs >= 5 and ufs - emmc >= 3:
            primary = "UFS"
        elif emmc >= 5 and emmc - ufs >= 3:
            primary = "EMMC"
        else:
            primary = "UNKNOWN"
        if not ev:
            ev.append("无任何可用证据，按规则必须为 UNKNOWN（不得默认 eMMC）")
        self.storage = {
            "primary": primary,
            "evidence": ev,
            "mmc_roles": roles,
            "votes": votes,
            "rule": "UFS>=5 且领先>=3 => UFS；EMMC>=5 且领先>=3 => EMMC；否则 UNKNOWN",
        }

    # ---------------------------------------------------------------- checks
    def run_checks(self):
        self._check_artifacts()
        self._check_build()
        self._check_arch()
        self._check_version()
        self._check_config_diff()
        self._check_module_deps()
        self._check_dts_compile()
        self._check_pinctrl_tables()
        self._check_image_budget()
        self._check_warnings()
        self._check_kmi()
        self._check_link_symbols()
        self._check_boot_roundtrip()
        self._check_g01()
        self._check_g02()
        self._check_g03()
        self._check_g04()
        self._check_g05()
        self._check_g06()
        self._check_g07()
        self._check_g08()
        self._check_g09()
        self._check_g10()
        self._check_g11()
        self._check_g12()
        self._check_g13()
        self._check_g14()
        self._check_g15()
        self._check_g16()
        self._check_storage_level()
        self._check_d01()
        self._check_d02()
        self._check_d03()
        self._check_hw()

    # --- O01/O14 build -----------------------------------------------------
    def _check_build(self):
        if self.prov and self.prov_path:
            verdict = self.prov.get("build_log_verdict", "")
            log = self.prov.get("build_log", "")
            logp = Path(log) if log else None
            image_sha = sha256_file(self.dist / "Image") if self.dist else ""
            match = image_sha and self.prov.get("sha256", {}).get("Image") == image_sha
            ok = (
                verdict == "BUILD_OK"
                and match
                and logp is not None
                and logp.is_file()
                and "BUILD_OK" in read_tail(logp)
            )
            ev = (
                f"provenance={rel(self.prov_path)} build_log_verdict={verdict or '?'} "
                f"image_sha_match={'yes' if match else 'no'} build_log={rel(logp)}"
            )
            self.add("O01_build_exit", "P3-A", "PASS" if ok else "UNVERIFIED", ev)
        else:
            self.add("O01_build_exit", "P3-A", "UNVERIFIED", "无 provenance 能把 dist 追溯到一次 BUILD_OK")

        recent = self.build_logs[:3]
        if not recent:
            self.add("O14_build_current", "P3-A", "UNVERIFIED",
                     "logs/device_build_*.log 不存在", blocking=False)
            return
        top = recent[0]
        if top["status"] == "IN_PROGRESS":
            st = "UNVERIFIED"
        elif top["status"] == "FAILED":
            st = "FAIL"
        else:
            st = "PASS"
        detail = "; ".join(
            f"{r['path'].name}={r['status']}(rc={r['rc'] or '?'})" for r in recent
        )
        self.add("O14_build_current", "P3-A", st,
                 f"最新构建尝试: {detail}；最新完成≠dist 溯源，仅作并行构建状态提示",
                 blocking=False)

    # --- O02 artifacts -----------------------------------------------------
    def _check_artifacts(self):
        names = ["Image", "Image.gz", "Image.lz4", "vmlinux", "System.map", "Module.symvers", ".config"]
        if not self.dist or not self.dist.is_dir():
            self.add("O02_artifacts_present", "P3-A", "FAIL", f"dist 目录不存在: {rel(self.dist)}")
            return
        missing, parts = [], []
        for name in names:
            p = self.dist / name
            if p.is_file() and p.stat().st_size:
                parts.append(f"{name}={p.stat().st_size}B")
            else:
                missing.append(name)
        dtb_ok = bool(self.dtb and self.dtb.is_file() and self.dtb.stat().st_size)
        if not dtb_ok:
            missing.append("mt6785-begonia.dtb")
        st = "PASS" if not missing else "FAIL"
        ev = f"dist={rel(self.dist)} " + " ".join(parts)
        if missing:
            ev += f" missing={','.join(missing)}"
        ev += f" dtb={rel(self.dtb) if dtb_ok else 'MISSING'}"
        self.add("O02_artifacts_present", "P3-A", st, ev)

    # --- O03 arch ----------------------------------------------------------
    def _check_arch(self):
        if not self.dist:
            self.add("O03_arch_check", "P3-A", "UNVERIFIED", "无 dist")
            return
        vmlinux, image = self.dist / "vmlinux", self.dist / "Image"
        errs, parts = [], []
        if vmlinux.is_file():
            try:
                with vmlinux.open("rb") as fh:
                    head = fh.read(64)
                cls = {1: "ELF32", 2: "ELF64"}.get(head[4], "ELF?")
                endian = {1: "LSB", 2: "MSB"}.get(head[5], "?")
                machine = struct.unpack_from("<H", head, 18)[0]
                parts.append(f"vmlinux={cls}/{endian}/e_machine={machine}")
                if not (cls == "ELF64" and endian == "LSB" and machine == 183):
                    errs.append("vmlinux 非 aarch64 ELF64/LSB")
            except OSError as exc:
                errs.append(f"vmlinux 读取失败: {exc}")
        else:
            errs.append("vmlinux 缺失")
        if image.is_file():
            try:
                with image.open("rb") as fh:
                    fh.seek(56)
                    magic = fh.read(4)
                    fh.seek(16)
                    size = struct.unpack("<Q", fh.read(8))[0]
                parts.append(f"Image magic={magic!r} image_size={size}")
                if magic != b"ARM\x64":
                    errs.append("Image 缺 ARM64 magic")
            except OSError as exc:
                errs.append(f"Image 读取失败: {exc}")
        else:
            errs.append("Image 缺失")
        self.add("O03_arch_check", "P3-A", "PASS" if not errs else "FAIL",
                 "; ".join(parts) + (f" | {'; '.join(errs)}" if errs else ""))

    # --- O04 version -------------------------------------------------------
    def _check_version(self):
        ver, src = "", ""
        if self.dist and (self.dist / "vmlinux").is_file():
            try:
                with (self.dist / "vmlinux").open("rb") as fh:
                    data = fh.read(64 << 20)
                m = re.search(rb"Linux version (\S+)", data)
                if m:
                    ver = m.group(1).decode("ascii", "replace")
                    src = f"vmlinux@{m.start()}"
            except OSError:
                pass
        if not ver and self.prov:
            ver = self.prov.get("kernel_version", "")
            src = rel(self.prov_path)
        if not ver:
            self.add("O04_version_check", "P3-A", "UNVERIFIED", "无法从 vmlinux/provenance 取版本")
            return
        if ver.startswith("5.15.216"):
            st = "PASS"
        elif ver.startswith("5.15."):
            st = "FAIL"
        else:
            st = "FAIL"
        self.add("O04_version_check", "P3-A", st, f"version={ver} source={src} expected=5.15.216*")

    # --- O05 config diff ---------------------------------------------------
    def _check_config_diff(self):
        ref = ROOT / "configs/defconfigs/gki_defconfig.515tag"
        if not ref.is_file():
            ref = ROOT / "sources/gki/common/arch/arm64/configs/gki_defconfig"
        cfg = self.dist / ".config" if self.dist else None
        if not cfg or not cfg.is_file():
            self.add("O05_config_diff", "P3-B", "UNVERIFIED", "dist .config 缺失")
            return
        if not ref.is_file():
            self.add("O05_config_diff", "P3-B", "UNVERIFIED", "无参考 defconfig")
            return
        try:
            a, b = parse_kconfig(ref), parse_kconfig(cfg)
            added = sorted(set(b) - set(a))
            removed = sorted(set(a) - set(b))
            changed = sorted(k for k in set(a) & set(b) if a[k] != b[k])
            same = len(set(a) & set(b)) - len(changed)
            self.add("O05_config_diff", "P3-B", "PASS",
                     f"added={len(added)} removed={len(removed)} changed={len(changed)} "
                     f"same={same} ref={rel(ref)} dist={rel(cfg)}（仅统计差异，不代表配置正确）")
        except OSError as exc:
            self.add("O05_config_diff", "P3-B", "FAIL", f"config diff failed: {exc}")

    # --- O06 kmi -----------------------------------------------------------
    def _check_kmi(self):
        cands = sorted((LOGS / "gki").glob("kmi_verify_*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not cands:
            self.add("O06_kmi_symbols", "P3-B", "UNVERIFIED", "无 logs/gki/kmi_verify_*.log")
            return
        p = cands[0]
        text = read_text(p)
        m = re.search(r"(?m)^SUMMARY\s+(.*)$", text)
        if not m:
            self.add("O06_kmi_symbols", "P3-B", "UNVERIFIED", f"{rel(p)} 无 SUMMARY")
            return
        fields = dict(re.findall(r"(\w+)=(\S*)", m.group(1)))
        result = fields.get("result", "?")
        dist_field = fields.get("dist", "")
        fresh = False
        if dist_field and self.dist:
            sd = Path(dist_field)
            try:
                same = os.path.samefile(sd, self.dist)
            except OSError:
                same = self._same_dist_content(sd, self.dist)
            fresh = same and p.stat().st_mtime >= (self.dist / "Image").stat().st_mtime - 1
        if not fresh:
            st = "UNVERIFIED"
            why = "KMI 报告不是当前 dist 的新鲜证据"
        elif result == "PASS":
            st, why = "PASS", ""
        elif result == "NOT_READY":
            st, why = "UNVERIFIED", "result=NOT_READY"
        else:
            st, why = "FAIL", f"result={result}"
        self.add("O06_kmi_symbols", "P3-B", st,
                 f"result={result} missing={fields.get('missing','?')} extra={fields.get('extra','?')} "
                 f"log={rel(p)} {why}".strip() + "（符号自洽≠硬件验证）")

    # --- O07 module deps ---------------------------------------------------
    def _check_module_deps(self):
        if not self.dist:
            self.add("O07_module_deps", "P3-B", "UNVERIFIED", "无 dist")
            return
        dep = latest(list(self.dist.glob("modules.dep")))
        if not dep:
            self.add("O07_module_deps", "P3-B", "UNVERIFIED", "dist 无 modules.dep")
            return
        entries = missing = 0
        miss = []
        for line in read_text(dep).splitlines():
            if not line.strip():
                continue
            entries += 1
            if ":" not in line:
                continue
            for d in line.split(":", 1)[1].split():
                if not (dep.parent / d).is_file():
                    missing += 1
                    if len(miss) < 8:
                        miss.append(d)
        ko = len(list(self.dist.rglob("*.ko")))
        self.add("O07_module_deps", "P3-B", "PASS" if missing == 0 else "FAIL",
                 f"entries={entries} deps_missing={missing} ko={ko}" + (f" missing={miss}" if miss else ""))

    # --- O08 dts compile ---------------------------------------------------
    def _check_dts_compile(self):
        if not DTS_DIR.is_dir():
            self.add("O08_dts_compile", "P3-A", "UNVERIFIED", f"无 {rel(DTS_DIR)}")
            return
        dts_list = sorted(DTS_DIR.glob("mt6785*.dts"))
        if not dts_list:
            self.add("O08_dts_compile", "P3-A", "UNVERIFIED", "无 mt6785*.dts")
            return
        if not shutil.which("cpp") or not shutil.which("dtc"):
            self.add("O08_dts_compile", "P3-A", "UNVERIFIED", "cpp/dtc 不在 PATH")
            return
        inc = [
            ROOT / "sources/gki/common/scripts/dtc/include-prefixes",
            ROOT / "sources/gki/common/include",
            ROOT / "sources/gki/common/arch/arm64/include",
            DTS_DIR,
            ROOT / "sources/gki/common/arch/arm64/boot/dts",
        ]
        work = Path(tempfile.mkdtemp(prefix="p3_gate_dts_"))
        fails, done, warns, details = 0, 0, 0, []
        try:
            for dts in dts_list:
                base = dts.stem
                pre = work / f"{base}.pre.dts"
                out = work / f"{base}.dtb"
                rev = work / f"{base}.re.dts"
                revd = work / f"{base}.re.dtb"
                cmd = ["cpp", "-nostdinc"]
                for i in inc:
                    cmd += ["-I", str(i)]
                cmd += ["-undef", "-D__DTS__", "-x", "assembler-with-cpp", str(dts), "-o", str(pre)]
                rc, _, err = run_safe(cmd, timeout=120)
                if rc != 0:
                    fails += 1
                    details.append(f"{base}:cpp")
                    continue
                rc, _, err = run_safe(["dtc", "-I", "dts", "-O", "dtb", "-o", str(out), str(pre)], 120)
                if rc != 0:
                    fails += 1
                    details.append(f"{base}:dtc")
                    continue
                warns += err.count("Warning")
                rc, _, _ = run_safe(["dtc", "-I", "dtb", "-O", "dts", "-o", str(rev), str(out)], 120)
                rc2, _, _ = run_safe(["dtc", "-I", "dts", "-O", "dtb", "-o", str(revd), str(rev)], 120)
                if rc != 0 or rc2 != 0 or sha256_file(out) != sha256_file(revd):
                    fails += 1
                    details.append(f"{base}:roundtrip")
                    continue
                done += 1
        finally:
            shutil.rmtree(work, ignore_errors=True)
        st = "PASS" if fails == 0 and done == len(dts_list) else "FAIL"
        self.add("O08_dts_compile", "P3-A", st,
                 f"compiled={done}/{len(dts_list)} failures={fails} dtc_warnings={warns} "
                 f"roundtrip=identical details={','.join(details) or 'none'}（编译≠硬件启动）")

    # --- O09 pinctrl -------------------------------------------------------
    def _check_pinctrl_tables(self):
        c = ROOT / "sources/gki/common/drivers/pinctrl/mediatek/pinctrl-mt6785.c"
        h = ROOT / "sources/gki/common/drivers/pinctrl/mediatek/pinctrl-mtk-mt6785.h"
        if not c.is_file() or not h.is_file():
            self.add("O09_pinctrl_tables", "P3-B", "UNVERIFIED", "pinctrl-mt6785.c/.h 不存在")
            return
        ct, ht = read_text(c), read_text(h)
        regs = len(re.findall(r"(?m)^\s*\[PINCTRL_PIN_REG_", ct))
        pins = ht.count("MTK_PIN(")
        funcs = ht.count("MTK_FUNCTION(")
        eints = ht.count("MTK_EINT_FUNCTION(")
        ok = regs == 13 and pins == 211 and funcs == 1005
        self.add("O09_pinctrl_tables", "P3-B", "PASS" if ok else "FAIL",
                 f"reg_cals={regs}(expect 13) pins={pins}(expect 211) "
                 f"functions={funcs}(expect 1005) eint_functions={eints}（表完整≠pinctrl probe 成功）")

    # --- O10 image budget --------------------------------------------------
    def _check_image_budget(self):
        if not self.dist:
            self.add("O10_image_budget", "P3-A", "UNVERIFIED", "无 dist")
            return
        limits = [("Image.gz", 47_185_920), ("Image.lz4", 53_477_376), ("Image", 67_108_864)]
        parts, over, found = [], [], 0
        for name, limit in limits:
            p = self.dist / name
            if not p.is_file() or not p.stat().st_size:
                parts.append(f"{name}=absent")
                continue
            found += 1
            size = p.stat().st_size
            parts.append(f"{name}={size}/{limit}")
            if size > limit:
                over.append(name)
        st = "UNVERIFIED" if found == 0 else ("PASS" if not over else "FAIL")
        self.add("O10_image_budget", "P3-A", st,
                 " ".join(parts) + (f" over={over}" if over else " all_within_GKI_budget"))

    # --- O11 boot roundtrip ------------------------------------------------
    def _check_boot_roundtrip(self):
        cands = sorted(OFFLINE_DIR.glob("boot_roundtrip_*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not cands:
            self.add("O11_boot_roundtrip", "P3-A", "UNVERIFIED", "无 logs/offline/boot_roundtrip_*.txt")
            return
        p = cands[0]
        text = read_text(p)
        fields = {}
        for key in ("ROUNDTRIP_STATUS", "ROUNDTRIP_VERDICT", "ROUNDTRIP_FIELDS", "ROUNDTRIP_BYTES"):
            m = re.search(rf"(?m)^{key}=(\S+)", text)
            if m:
                fields[key] = m.group(1)
        fresh = True
        if self.dist and (self.dist / "Image.gz").is_file():
            fresh = p.stat().st_mtime >= (self.dist / "Image.gz").stat().st_mtime - 1
        status = fields.get("ROUNDTRIP_STATUS", "?")
        verdict = fields.get("ROUNDTRIP_VERDICT", "?")
        if not fresh:
            st, why = "UNVERIFIED", "报告早于当前 Image.gz"
        elif status == "PASS" and verdict == "ROUNDTRIP_IDENTICAL":
            st, why = "PASS", ""
        elif status == "SKIP":
            st, why = "UNVERIFIED", "SKIP"
        else:
            st, why = "FAIL", f"status={status} verdict={verdict}"
        self.add("O11_boot_roundtrip", "P3-A", st,
                 f"verdict={verdict} fields={fields.get('ROUNDTRIP_FIELDS','?')} "
                 f"bytes={fields.get('ROUNDTRIP_BYTES','?')} log={rel(p)} {why}".strip()
                 + "（只证明 v2 头离线重打包一致，不证明设备可启动）")

    # --- O12 warnings ------------------------------------------------------
    def _check_warnings(self):
        log = None
        if self.prov and self.prov.get("build_log"):
            p = Path(self.prov["build_log"])
            if p.is_file():
                log = p
        if log is None:
            cands = [r["path"] for r in self.build_logs if r["status"] != "IN_PROGRESS"]
            log = cands[0] if cands else None
        if log is None:
            self.add("O12_warnings", "P3-A", "UNVERIFIED", "无完成的 device_build 日志", blocking=False)
            return
        total = read_tail(log, 2_000_000).count("warning:")
        self.add("O12_warnings", "P3-A", "PASS" if total == 0 else "FAIL",
                 f"total={total} source={rel(log)}（0 warning 也只是编译静态结果）", blocking=False)

    # --- O13 link symbols --------------------------------------------------
    def _check_link_symbols(self):
        cands = sorted(OFFLINE_DIR.glob("link_symbols_*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
        if not cands:
            self.add("O13_link_symbols", "P3-B", "UNVERIFIED", "无 link_symbols 报告")
            return
        p = cands[0]
        text = read_text(p)
        ok_req = len(re.findall(r"(?m)^OK\s+\S+", text))
        m_clk = re.search(r"clk of_match tables:\s*(\d+)", text)
        m_und = re.search(r"undefined mt6785 symbols:\s*(\d+)", text)
        clk = int(m_clk.group(1)) if m_clk else -1
        und = int(m_und.group(1)) if m_und else -1
        fresh = True
        vm = self.dist / "vmlinux" if self.dist else None
        if vm and vm.is_file():
            fresh = p.stat().st_mtime >= vm.stat().st_mtime - 1
        if not fresh:
            st, why = "UNVERIFIED", "报告早于当前 vmlinux"
        elif ok_req >= 12 and clk >= 10 and und == 0:
            st, why = "PASS", ""
        else:
            st, why = "FAIL", ""
        self.add("O13_link_symbols", "P3-B", st,
                 f"required_ok={ok_req}/12 clk_of_tables={clk}(>=10) undef_mt6785={und} "
                 f"report={rel(p)} {why}".strip()
                 + "（链接存在≠驱动 probe 成功）")

    # --- G01 host ----------------------------------------------------------
    def _check_g01(self):
        p = part_path("p2_host.md")
        if not p.is_file():
            self.add("G01_host_reliability", "P3-A", "UNVERIFIED", "p2_host.md 缺失")
            return
        text = read_text(p)
        m = re.search(r"HOST_VERDICT=(\w+)", text)
        reason = re.search(r"HOST_VERDICT_REASON=(.+)", text)
        if not m:
            self.add("G01_host_reliability", "P3-A", "UNVERIFIED", "p2_host.md 无 HOST_VERDICT")
            return
        verdict = m.group(1).upper()
        st = "PASS" if verdict == "STABLE" else "FAIL"
        self.add("G01_host_reliability", "P3-A", st,
                 f"HOST_VERDICT={verdict} reason={shorten(reason.group(1), 260) if reason else '?'}")

    # --- G02 provenance ----------------------------------------------------
    def _check_g02(self):
        if not self.prov or not self.prov_path:
            self.add("G02_artifact_trace", "P3-A", "UNVERIFIED", "无 provenance")
            return
        image_sha = sha256_file(self.dist / "Image") if self.dist else ""
        match = bool(image_sha) and self.prov.get("sha256", {}).get("Image") == image_sha
        complete = self.prov.get("provenance_complete", "").upper() == "YES"
        st = "PASS" if complete and match else "UNVERIFIED"
        self.add("G02_artifact_trace", "P3-A", st,
                 f"provenance={rel(self.prov_path)} complete={'YES' if complete else 'NO'} "
                 f"dist_files={self.prov.get('dist_file_count','?')} image_sha_match={'yes' if match else 'no'}")

    # --- G03 SoC -----------------------------------------------------------
    def _check_g03(self):
        d = self.dtb_text
        if not d:
            self.add("G03_soc_basic", "P3-B", "UNVERIFIED", "无 DTB")
            return
        missing = []
        if 'compatible = "arm,psci-1.0"' not in d:
            missing.append("psci-1.0")
        if "arm,armv8-timer" not in d:
            missing.append("armv8-timer")
        if "arm,gic-v3" not in d:
            missing.append("gic-v3")
        a55 = d.count('compatible = "arm,cortex-a55"')
        a75 = d.count('compatible = "arm,cortex-a75"')
        em = d.count('enable-method = "psci"')
        if a55 != 6 or a75 != 2 or em < 8:
            missing.append(f"cpus(a55={a55},a75={a75},psci={em})")
        self.add("G03_soc_basic", "P3-B", "PASS" if not missing else "FAIL",
                 f"psci/timer/gic/cpus={'ok' if not missing else 'missing=' + ','.join(missing)}"
                 "（DT 静态拓扑，不等于 CPU 已起）")

    # --- G04 clock ---------------------------------------------------------
    def _check_g04(self):
        d = self.dtb_text
        if not d:
            self.add("G04_clock_provider", "P3-B", "UNVERIFIED", "无 DTB")
            return
        need = {
            "topckgen": 'compatible = "mediatek,mt6785-topckgen',
            "infracfg": 'compatible = "mediatek,mt6785-infracfg_ao',
            "apmixed": 'compatible = "mediatek,mt6785-apmixed',
        }
        missing = [k for k, s in need.items() if s not in d]
        uart = block_span(d, "serial@11002000")
        if not uart or not prop(uart, "clocks"):
            missing.append("uart0-clocks")
        self.add("G04_clock_provider", "P3-B", "PASS" if not missing else "FAIL",
                 f"providers={'ok' if not missing else 'missing=' + ','.join(missing)} "
                 f"uart0={shorten(prop(uart, 'clocks') or 'none', 120)}（provider 存在≠clock probe 成功）")

    # --- G05 uart ----------------------------------------------------------
    def _check_g05(self):
        d = self.dtb_text
        if not d:
            self.add("G05_uart_early", "P3-A", "UNVERIFIED", "无 DTB")
            return
        uart = block_span(d, "serial@11002000")
        st = node_status(uart)
        bootargs = prop(block_span(d, "chosen"), "bootargs") or ""
        stdout = prop(block_span(d, "chosen"), "stdout-path") or ""
        has_console = "console=ttyS0" in bootargs
        ok = st == "okay" and has_console and bool(stdout)
        self.add("G05_uart_early", "P3-A", "PASS" if ok else "FAIL",
                 f"serial@11002000 status={st} stdout-path={stdout or 'none'} "
                 f"console=ttyS0={has_console}（仅 DT 通路，无串口实机日志）")

    # --- G06 pinctrl/eint --------------------------------------------------
    def _check_g06(self):
        d = self.dtb_text
        if not d:
            self.add("G06_pinctrl_eint", "P3-B", "UNVERIFIED", "无 DTB")
            return
        p = block_span(d, "pinctrl@10005000")
        names = prop(p, "reg-names") or ""
        ok = (
            p is not None
            and "eint" in names
            and prop(p, "gpio-ranges") is not None
            and "interrupt-controller;" in p
        )
        self.add("G06_pinctrl_eint", "P3-B", "PASS" if ok else "FAIL",
                 f"pinctrl@10005000 present={p is not None} reg-names_has_eint={'eint' in names} "
                 f"gpio-ranges={prop(p, 'gpio-ranges') or 'none'}（静态节点，未验证 eint probe）")

    # --- G07 pwrap ---------------------------------------------------------
    def _check_g07(self):
        d = self.dtb_text
        if not d:
            self.add("G07_pmic_regulator", "P3-B", "UNVERIFIED", "无 DTB")
            return
        p = block_span(d, "pwrap@1000d000")
        st = node_status(p)
        has_mt6359 = p is not None and "mediatek,mt6359" in p
        rails = p.count("regulator-name") if p else 0
        ok = st == "okay" and has_mt6359 and rails >= 20
        self.add("G07_pmic_regulator", "P3-B", "PASS" if ok else "FAIL",
                 f"pwrap status={st} mt6359={has_mt6359} rails={rails}（静态 regulator 表，未验证 pwrap 读写）")

    # --- G08 mmc legacy ----------------------------------------------------
    def _check_g08(self):
        d = self.dtb_text
        p = block_span(d, "mmc@11230000") if d else None
        st = node_status(p)
        vmmc = prop(p, "vmmc-supply") if p else None
        vqmmc = prop(p, "vqmmc-supply") if p else None
        names = prop(p, "pinctrl-names") if p else None
        blocking = self.storage.get("primary") == "EMMC"
        ok = st == "okay" and bool(vmmc) and bool(vqmmc) and bool(names)
        self.add("G08_mmc_deps", "P3-C", "PASS" if ok else "FAIL",
                 f"mmc@11230000 status={st} vmmc={'yes' if vmmc else 'no'} "
                 f"vqmmc={'yes' if vqmmc else 'no'} pinctrl-names={names or 'none'} "
                 f"topology={self.storage.get('primary')} -> "
                 f"{'eMMC 分支阻断' if blocking else '仅旧口径证据，UFS/UNKNOWN 下不阻断'}",
                 blocking=blocking)

    # --- G09 dtb roundtrip -------------------------------------------------
    def _check_g09(self):
        if not self.dtb or not self.dtb.is_file():
            self.add("G09_dtb_roundtrip", "P3-A", "UNVERIFIED", "无 DTB")
            return
        if not shutil.which("dtc"):
            self.add("G09_dtb_roundtrip", "P3-A", "UNVERIFIED", "dtc 不在 PATH")
            return
        work = Path(tempfile.mkdtemp(prefix="p3_gate_dtb_"))
        try:
            dts, dtb2 = work / "a.dts", work / "b.dtb"
            rc1, _, e1 = run_safe(["dtc", "-I", "dtb", "-O", "dts", "-o", str(dts), str(self.dtb)], 60)
            rc2, _, e2 = run_safe(["dtc", "-I", "dts", "-O", "dtb", "-o", str(dtb2), str(dts)], 60)
            same = sha256_file(self.dtb) == sha256_file(dtb2)
            st = "PASS" if rc1 == 0 and rc2 == 0 and same else "FAIL"
            self.add("G09_dtb_roundtrip", "P3-A", st,
                     f"dtb={rel(self.dtb)} recompile_same={same} rc={rc1}/{rc2} "
                     f"err={shorten(re.sub(r'/tmp/p3_gate_dtb_[A-Za-z0-9_]+', '<tmp>', e1 + e2), 140)}"
                     "（只证明序列化稳定，不是硬件验证）")
        finally:
            shutil.rmtree(work, ignore_errors=True)

    # --- G10 reserved memory ----------------------------------------------
    def _check_g10(self):
        d = self.dtb_text
        span = block_span(d, "reserved-memory") if d else None
        if not span:
            self.add("G10_reserved_mem", "P3-A", "UNVERIFIED", "DT 无 reserved-memory", blocking=True)
            return
        nodes = len(re.findall(r"(?m)^\s+[\w-]+\s*\{", span)) - 1
        sizes = len(re.findall(r"\bsize\s*=", span))
        self.add("G10_reserved_mem", "P3-A", "UNVERIFIED",
                 f"reserved-memory children≈{nodes} size_props={sizes}；静态 DT 不能证明"
                 " 启动后保留区不与 kernel/DTB 冲突，需实机 memblock/dmesg 核对")

    # --- G11 boot header ---------------------------------------------------
    def _check_g11(self):
        if not self.boot or not self.boot.is_file():
            self.add("G11_boot_header", "P3-A", "UNVERIFIED", "无可用 boot*.img")
            return
        try:
            with self.boot.open("rb") as fh:
                data = fh.read(4096)
        except OSError as exc:
            self.add("G11_boot_header", "P3-A", "UNVERIFIED", f"读取失败: {exc}")
            return
        ok_magic = data[:8] == b"ANDROID!"
        if not ok_magic:
            self.add("G11_boot_header", "P3-A", "FAIL", f"{rel(self.boot)} 无 ANDROID! magic")
            return
        page = struct.unpack_from("<I", data, 36)[0] or 2048
        ksize = struct.unpack_from("<I", data, 8)[0]
        rsize = struct.unpack_from("<I", data, 16)[0]
        ssize = struct.unpack_from("<I", data, 24)[0]
        hv = struct.unpack_from("<I", data, 40)[0]
        with self.boot.open("rb") as fh:
            fh.seek(page)
            payload = fh.read(ksize)
        kgz = self.dist / "Image.gz" if self.dist else None
        gz = kgz.read_bytes() if (kgz and kgz.is_file()) else b""
        prefix_ok = bool(gz) and payload[:len(gz)] == gz
        trail = payload[len(gz):] if prefix_ok else b""
        trail_is_dtb = trail[:4] == b"\xd0\x0d\xfe\xed"
        trail_sha_ok = bool(trail_is_dtb and self.dtb and self.dtb.is_file()
                            and hashlib.sha256(trail).hexdigest() == sha256_file(self.dtb))
        # stock MTK layout: kernel blob = gzip(Image) + raw board DTB (Image.gz-dtb)
        if not prefix_ok:
            layout, sha_ok, size_ok = "no_match", False, False
        elif not trail:
            layout, sha_ok, size_ok = "pure_Image.gz", True, True
        elif trail_is_dtb:
            layout = "stock_style_Image.gz+DTB"
            sha_ok = trail_sha_ok
            size_ok = bool(self.dtb and self.dtb.is_file()
                           and trail == self.dtb.read_bytes())
        else:
            layout, sha_ok, size_ok = "unknown_trailing", False, False
        st = "PASS" if page >= 2048 and hv in (0, 1, 2) and sha_ok and size_ok else "UNVERIFIED"
        self.add("G11_boot_header", "P3-A", st,
                 f"boot={rel(self.boot)} page={page} hv={hv} kernel={ksize} ramdisk={rsize} "
                 f"second={ssize} layout={layout} trailing={len(trail)}B "
                 f"payload_prefix_matches_Image.gz={prefix_ok} payload_tail_matches_board_dtb={trail_sha_ok}"
                 "（只验证离线容器结构，不是设备启动）")

    # --- G12 compression ---------------------------------------------------
    def _check_g12(self):
        if not self.dist:
            self.add("G12_compression", "P3-A", "UNVERIFIED", "无 dist")
            return
        img, gz, lz4 = self.dist / "Image", self.dist / "Image.gz", self.dist / "Image.lz4"
        if not img.is_file():
            self.add("G12_compression", "P3-A", "UNVERIFIED", "Image 缺失")
            return
        parts, errs = [], []
        size = img.stat().st_size
        if gz.is_file():
            head = gz.open("rb").read(2)
            try:
                dec = gzip.decompress(gz.read_bytes())
                same = len(dec) == size
            except OSError:
                same = False
            parts.append(f"gz_magic={head.hex()} decompressed_equal={same}")
            if head != b"\x1f\x8b" or not same:
                errs.append("gz")
        else:
            errs.append("Image.gz 缺失")
        if lz4.is_file():
            magic = lz4.open("rb").read(4)
            # Modern LZ4 frame is 04 22 4d 18; MTK's packer emits the
            # legacy frame 02 21 4c 18 (0x184C2102, little-endian).
            lz4_ok = magic in (b"\x04\x22\x4d\x18", b"\x02\x21\x4c\x18")
            legacy = magic == b"\x02\x21\x4c\x18"
            parts.append(f"lz4_magic={magic.hex()} legacy={legacy}")
            if not lz4_ok:
                errs.append("lz4")
        else:
            errs.append("Image.lz4 缺失")
        self.add("G12_compression", "P3-A", "PASS" if not errs else "FAIL",
                 " ".join(parts) + (f" bad={errs}" if errs else ""))

    # --- G13 load budget ---------------------------------------------------
    def _check_g13(self):
        img = self.dist / "Image" if self.dist else None
        if not img or not img.is_file():
            self.add("G13_load_budget", "P3-A", "UNVERIFIED", "Image 缺失")
            return
        size = img.stat().st_size
        load, limit = 0x40080000, 0x47C80000
        end = load + size
        ok = size <= 0x7C00000 and end <= limit
        self.add("G13_load_budget", "P3-A", "PASS" if ok else "FAIL",
                 f"Image={size}B load=0x{load:x} end=0x{end:x} load_limit=0x{limit:x} "
                 f"budget=0x7c00000 ok={ok}")

    # --- G14 AVB -----------------------------------------------------------
    def _check_g14(self):
        cands = sorted(OFFLINE_DIR.glob("boot_roundtrip_*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
        line = ""
        if cands:
            m = re.search(r"(?m)^AVB_FOOTER=.*$", read_text(cands[0]))
            if m:
                line = m.group(0)
        self.add("G14_avb", "P3-D", "UNVERIFIED",
                 (line or "未找到 AVB_FOOTER 证据") +
                 "；结论：自编 boot 未重签，AVB 校验会失败，需重签 vbmeta 或关闭验证；未实机验证")

    # --- G15 recovery ------------------------------------------------------
    def _check_g15(self):
        self.add("G15_recovery", "P3-A", "UNVERIFIED",
                 "未发现本项目的实机恢复记录；离线规则禁止 fastboot/刷机，恢复路径（stock boot 备份、"
                 "fastboot 回刷、串口中断）均未在设备上演练")

    # --- G16 user data -----------------------------------------------------
    def _check_g16(self):
        self.add("G16_user_data", "P3-D", "UNVERIFIED",
                 "userdata 分区与 f2fs 挂载只在 stock 日志/分区表中可见；本内核的格式化、加密与首次启动策略未验证")

    # --- C storage ---------------------------------------------------------
    def _check_storage_level(self):
        primary = self.storage.get("primary", "UNKNOWN")
        votes = self.storage.get("votes", {})
        if primary in ("UFS", "EMMC"):
            self.add("C01_storage_topology", "P3-C", "PASS",
                     f"primary={primary} votes={votes} rule={self.storage.get('rule')}")
        else:
            self.add("C01_storage_topology", "P3-C", "UNVERIFIED",
                     f"primary=UNKNOWN votes={votes}；证据不足，按规则不得默认 eMMC，P3-C 只能 NOT_READY")

        if primary == "UFS":
            eff_text = self.board_dtb_text or self.dtb_text
            # B5: UFS host DT. Source-tree node is authoritative; the built
            # DTB must agree before this can be a static PASS.
            host_name = "ufshci@11270000"
            host_src, host_loc, _ = self.source_node([host_name])
            host_dtb = block_span(eff_text, host_name) if eff_text else None
            host = host_dtb or host_src
            h_status = node_status(host) if host else None
            h_compat = prop(host, "compatible") if host else None
            h_missing = [
                k for k in ("reg", "interrupts", "phys", "clocks", "clock-names", "vcc-supply")
                if not prop(host, k)
            ] if host else ["all"]
            host_ok = bool(
                host and h_status == "okay" and h_compat and "mt8183-ufshci" in h_compat
                and not h_missing and host_dtb is not None
            )
            h_state = "PASS" if host_ok else ("UNVERIFIED" if host_src and host_dtb is None else "FAIL")
            self.add("C02_ufs_host_dt", "P3-C", h_state,
                     f"{host_name} source={host_loc or 'missing'} dtb={'present' if host_dtb else 'missing'} "
                     f"status={h_status or '?'} compatible={shorten(h_compat or '?', 90)} "
                     f"missing={','.join(h_missing) or 'none'}")

            # B6: UFS PHY DT.
            phy_name = ""
            phy_src = phy_dtb = None
            for cand in ("ufs-phy@11fa0000", "ufs_mphy@11fa0000", "ufsphy@11fa0000", "ufshci_phy@11fa0000"):
                s, loc, _n = self.source_node([cand])
                if s:
                    phy_name, phy_src, phy_loc = cand, s, loc
                d = block_span(eff_text, cand) if eff_text else None
                if d:
                    phy_name, phy_dtb = cand, d
                if phy_src or phy_dtb:
                    break
            phy = phy_dtb or phy_src
            p_status = node_status(phy) if phy else None
            cells = prop(phy, "#phy-cells") if phy else None
            cnames = prop(phy, "clock-names") if phy else ""
            p_missing = []
            if not prop(phy, "reg"):
                p_missing.append("reg")
            cell_val = None
            if cells is not None:
                mc = re.fullmatch(r"<\s*(0x[0-9a-fA-F]+|\d+)\s*>", cells.strip())
                cell_val = int(mc.group(1), 0) if mc else None
            if cell_val != 0:
                p_missing.append("#phy-cells=<0>")
            if not cnames or "unipro" not in cnames or "mp" not in cnames:
                p_missing.append("clock-names=unipro,mp")
            phy_ok = bool(phy and p_status == "okay" and not p_missing and phy_dtb is not None)
            p_state = "PASS" if phy_ok else ("UNVERIFIED" if phy_src and phy_dtb is None else "FAIL")
            self.add("C03_ufs_phy_dt", "P3-C", p_state,
                     f"{phy_name or 'ufs_mphy@11fa0000'} source={phy_loc if 'phy_loc' in locals() else 'missing'} "
                     f"dtb={'present' if phy_dtb else 'missing'} status={p_status or '?'} "
                     f"missing={','.join(p_missing) or 'none'}")

            # B7: config in source tree and in the built dist.
            src_cfg = self.source_config()
            host_src_cfg = src_cfg.get("CONFIG_SCSI_UFS_MEDIATEK", "n")
            phy_src_cfg = src_cfg.get("CONFIG_PHY_MTK_UFS", "n")
            host_cfg = self.config.get("CONFIG_SCSI_UFS_MEDIATEK", "n")
            phy_cfg = self.config.get("CONFIG_PHY_MTK_UFS", "n")
            cfg_files = ",".join(self.source_config_files()) or "no begonia defconfig"
            host_static = host_src_cfg in ("y", "m") and host_cfg in ("y", "m")
            phy_selected = phy_src_cfg in ("y", "m") or (
                host_src_cfg in ("y", "m") and phy_cfg in ("y", "m"))
            phy_static = phy_selected and phy_cfg in ("y", "m")
            host_state = "PASS" if host_static else (
                "UNVERIFIED" if host_src_cfg in ("y", "m") or host_cfg in ("y", "m") else "FAIL")
            phy_state = "PASS" if phy_static else (
                "UNVERIFIED" if phy_cfg in ("y", "m") else "FAIL")
            self.add("C04_ufs_host_driver", "P3-C", host_state,
                     f"CONFIG_SCSI_UFS_MEDIATEK source={host_src_cfg} dist={host_cfg} "
                     f"source_files={cfg_files}")
            self.add("C05_ufs_phy_driver", "P3-C", phy_state,
                     f"CONFIG_PHY_MTK_UFS source={phy_src_cfg} dist={phy_cfg} "
                     "(selected by SCSI_UFS_MEDIATEK, verified in dist)")
            supply = prop(host, "vcc-supply") if host else None
            clocks = prop(host, "clocks") if host else None
            resets = prop(host, "resets") if host else None
            self.add("C06_ufs_supplies", "P3-C",
                     "PASS" if supply and clocks and resets else "FAIL",
                     f"vcc-supply={'yes' if supply else 'no'} clocks={'yes' if clocks else 'no'} "
                     f"resets={'yes' if resets else 'no'}"
                     + ("" if host else "（ufshci 节点缺失，vcc/clocks/resets 无法核对）"))

            scsi_ok = all(self.config.get(k, "n") in ("y", "m") for k in (
                "CONFIG_SCSI", "CONFIG_BLK_DEV_SD", "CONFIG_SCSI_UFSHCD", "CONFIG_SCSI_UFSHCD_PLATFORM"))
            self.add("C07_scsi_block", "P3-C", "PASS" if scsi_ok else "FAIL",
                     "SCSI/BLK_DEV_SD/SCSI_UFSHCD/PLATFORM="
                     + ",".join(f"{k.split('_', 1)[1]}={self.config.get(k, 'n')}" for k in (
                         "CONFIG_SCSI", "CONFIG_BLK_DEV_SD", "CONFIG_SCSI_UFSHCD",
                         "CONFIG_SCSI_UFSHCD_PLATFORM")))

            # C1 runtime: these four are ONLY satisfiable on the target.
            self.add("C08_ufs_host_sysfs", "P3-C", "UNVERIFIED",
                     "需要目标内核 /sys/class/scsi_host/*/proc_name=ufshcd；当前无目标内核运行日志")
            self.add("C09_ufs_driver_bound", "P3-C", "UNVERIFIED",
                     "需要目标内核 /sys/bus/platform/drivers/ufshcd* 有绑定；静态 DT/配置不能替代")
            self.add("C10_ufs_partitions", "P3-C", "UNVERIFIED",
                     "需要目标内核 /proc/partitions 出现 sda/sdb/sdc；stock proc_partitions 只证明硬件")
            self.add("C11_boot_android_magic", "P3-C", "UNVERIFIED",
                     "需要目标内核 /dev/block/by-name/boot -> sdc34 可读且首 8 字节 ANDROID!；"
                     "stock by-name 只作拓扑证据")
        elif primary == "EMMC":
            mmc = block_span(self.dtb_text, "mmc@11230000") if self.dtb_text else None
            self.add("C02_emmc_host_dt", "P3-C",
                     "PASS" if mmc and node_status(mmc) == "okay" else "FAIL",
                     f"mmc@11230000 status={node_status(mmc)}")
            mc = self.config.get("CONFIG_MMC_MTK", "n")
            self.add("C03_emmc_driver", "P3-C", "PASS" if mc in ("y", "m") else "FAIL",
                     f"CONFIG_MMC_MTK={mc}")
            self.add("C04_emmc_supplies", "P3-C",
                     "PASS" if prop(mmc, "vmmc-supply") and prop(mmc, "vqmmc-supply") else "FAIL",
                     f"vmmc={bool(prop(mmc, 'vmmc-supply'))} vqmmc={bool(prop(mmc, 'vqmmc-supply'))}")
        else:
            self.add("C02_storage_basis", "P3-C", "UNVERIFIED",
                     "storage.topology=UNKNOWN；无法选择 UFS 或 MSDC 判据")

    # --- D fstab / partition table ----------------------------------------
    def _check_d01(self):
        text = read_text(LOGS / "bootchain" / "parse4.log")
        if not text:
            self.add("D01_fstab", "P3-D", "UNVERIFIED", "无 logs/bootchain/parse4.log")
            return
        # 原厂 fstab 的行首有缩进，且 metadata 走 /dev/block/by-name/，
        # data/boot 等走 /dev/block/platform/bootdevice/by-name/。
        entries = len(
            re.findall(
                r"(?m)^\s*/dev/block/(?:platform/bootdevice/)?by-name/\S+\s+/\S+",
                text,
            )
        )
        has = all(s in text for s in ("by-name/boot", "by-name/userdata", "by-name/metadata"))
        self.add("D01_fstab", "P3-D", "PASS" if entries >= 5 and has else "FAIL",
                 f"stock fstab entries={entries} boot/userdata/metadata={has}；"
                 "fs_type=emmc 是旧标签，不作存储类型证据")

    def _check_d02(self):
        text = read_text(ROOT / "docs" / "BOOT_CHAIN_ANALYSIS.md")
        if not text:
            self.add("D02_partition_table", "P3-D", "UNVERIFIED", "无 BOOT_CHAIN_ANALYSIS.md")
            return
        names = set(re.findall(r"/dev/block/by-name/([A-Za-z0-9_.-]+)", text))
        table = set(re.findall(r"(?m)\b([a-z0-9_]+)=sdc\d+\b", text))
        boot = re.search(r"boot\s*->\s*/dev/block/(sd[a-z]+\d+|mmcblk\d+(?:p\d+)?)", text)
        listed = "52 个条目" in text
        ok = boot is not None and (listed or len(table) >= 10)
        self.add("D02_partition_table", "P3-D", "PASS" if ok else "FAIL",
                 f"by-name_names={len(names)} table_entries={len(table)} "
                 f"boot_source={boot.group(1) if boot else '?'} doc_says_52={listed}"
                 "（stock 真机读取，只作静态输入）")

    # --- D03 bootdevice compatibility ------------------------------------
    def _check_d03(self):
        drv = ROOT / "sources/gki/common/drivers/ufs/host/ufs-mediatek.c"
        drv_text = read_text(drv)
        has_rename = "device_rename" in drv_text or "bootdevice" in drv_text
        dt_src, dt_loc, _ = self.source_node(["bootdevice", "bootdevice@0"])
        # A /chosen/bootargs or alias property is enough; node is stronger.
        chosen = ""
        for p in sorted(DTS_DIR.glob("mt6785*.dts*")):
            t = read_text(p)
            m = re.search(r"(?s)chosen\s*\{(.*?)\}", t)
            if m:
                chosen = m.group(1)
                break
        has_alias = bool(re.search(r"(?m)^\s*bootdevice\s*=", self.source_dts_text()))
        parse4 = read_text(LOGS / "bootchain" / "parse4.log")
        rom_needs = "/dev/block/platform/bootdevice/by-name/" in parse4
        ok = bool(has_rename or dt_src or has_alias)
        ev = (
            f"stock fstab platform/bootdevice path={'yes' if rom_needs else 'no'}; "
            f"ufs-mediatek.c device_rename/bootdevice={'yes' if has_rename else 'no'}; "
            f"DTS bootdevice={'yes(' + dt_loc + ')' if dt_src else ('alias' if has_alias else 'no')}; "
            "5.15 原厂 ufs-mediatek 无 device_rename，本项目已按 4.14 ref 增补 (ufs-mediatek.c:1572；device_rename 在 core.c:4297 导出)"
        )
        self.add("D03_bootdevice_path", "P3-D", "PASS" if ok else "FAIL",
                 ev + ("；满足 platform/bootdevice 命名" if ok else "；ROM fstab 的 platform/bootdevice 路径不成立"))

    # --- HW runtime evidence ----------------------------------------------
    def _check_hw(self):
        self.add("HW01_boot_attempt", "P3-A", "UNVERIFIED",
                 "未发现本内核的串口/earlycon/ramoops 实机日志；logs/bootchain 下的 ufshcd/sd 日志来自"
                 "原厂内核，不能当作本内核已启动的证据")
        self.add("HW02_soc_probe_log", "P3-B", "UNVERIFIED",
                 "未发现本内核 dmesg 中 clk/pinctrl/pwrap 的 probe 成功记录；DT 节点和链接符号都不是运行时验证")
        self.add("HW03_storage_probe_log", "P3-C", "UNVERIFIED",
                 "未发现本内核 UFS/MSDC 枚举与块设备注册日志；stock 内核能挂载 /data 只证明硬件可用，"
                 "不证明本内核能识别")
        self.add("HW04_android_init_log", "P3-D", "UNVERIFIED",
                 "未发现本内核启动到 Android init、解析 fstab 并挂载 /system /vendor /data 的日志")

    # ------------------------------------------------------- operational gates
    # These gates are *not* P3 criteria.  They answer the separate question
    # "may we ask the user to authorize a real-device boot?" and are kept out
    # of the 16 counted criteria and out of build_levels().
    @staticmethod
    def _op_spec(gid: str) -> dict:
        for spec in OPERATIONAL_GATES:
            if spec["id"] == gid:
                return spec
        raise KeyError(gid)

    def add_operational(self, gid: str, status: str, evidence: str, source=None):
        if status not in STATUS:
            raise ValueError(f"bad operational status {status!r}")
        spec = self._op_spec(gid)
        self.operational.append({
            "id": gid,
            "title": spec["title"],
            "status": status,
            "state": status.lower(),
            "counted": True,
            "requirement": spec["requirement"],
            "source": list(source or spec["source"]),
            "evidence": shorten(str(evidence), 700),
        })

    @staticmethod
    def _marker_state(text: str, keys) -> tuple[str | None, str]:
        """Find an explicit KEY=PASS/FAIL/UNVERIFIED statement in a text file.

        Accepted shapes include `KEY=PASS`, `KEY: FAIL`, `| KEY | PASS |`,
        `### KEY — PASS`, `- [x] KEY 通过`.  The last statement is normally
        authoritative, but any FAIL wins so a contradiction cannot be hidden.
        """
        if not text:
            return None, ""
        key_re = "|".join(re.escape(k) for k in keys)
        pat = re.compile(
            r"(?im)^[ \t]*(?:#{1,6}[ \t]+)?(?:[-*][ \t]+)?(?:\[[ xX]\][ \t]+)?"
            r"\|?[ \t]*(" + key_re + r")\b[^A-Za-z0-9\n]{0,16}"
            r"(PASS|FAIL|UNVERIFIED|GO|NO_GO|STABLE|UNSTABLE|READY|NOT_READY|"
            r"CONDITIONAL_READY|BLOCKED|YES|TRUE|1|APPROVED|ALLOW|通过|已通过|"
            r"未通过|失败|未验证|允许|授权)(?:\b|$)"
        )
        states: list[tuple[str, str]] = []
        for m in pat.finditer(text):
            val = m.group(2).upper()
            if val in ("PASS", "GO", "STABLE", "READY", "YES", "TRUE", "1",
                       "APPROVED", "ALLOW", "通过", "已通过", "允许", "授权"):
                st = "PASS"
            elif val in ("FAIL", "NO_GO", "UNSTABLE", "BLOCKED", "失败", "未通过"):
                st = "FAIL"
            else:
                st = "UNVERIFIED"
            states.append((st, " ".join(m.group(0).split())))
        if not states:
            return None, ""
        if any(st == "FAIL" for st, _ in states):
            return "FAIL", states[-1][1]
        return states[-1]

    def _op_doc_gate(self, gid: str, keys, primary: str = "docs/parts/p2_32_recovery.md",
                     fallbacks=()):
        paths = [part_path(Path(primary).name)] + [part_path(n) for n in fallbacks]
        seen: list[Path] = []
        for p in paths:
            if p in seen:
                continue
            seen.append(p)
            if not p.is_file():
                continue
            state, line = self._marker_state(read_text(p, limit=500_000), keys)
            if state:
                self.add_operational(gid, state, f"{rel(p)}: {line}")
                return
        existing = [rel(p) for p in seen if p.is_file()]
        if existing:
            ev = f"{' / '.join(existing)} 存在，但未找到 {'/'.join(keys)} 的显式结论"
        else:
            ev = f"未见证据文件 {' / '.join(rel(p) for p in seen)}"
        self.add_operational(gid, "UNVERIFIED", ev)

    def _op_host_ready(self):
        candidates: list[Path] = []
        for pattern in ("stability/*", "*stability*", "*STABILITY*", "HOST_READY*", "host_ready*",
                        "HOST_STABILITY*", "host_stability*"):
            candidates.extend(p for p in LOGS.rglob(pattern) if p.is_file())
        host_dir = LOGS / "host"
        if host_dir.is_dir():
            candidates.extend(p for p in host_dir.glob("*") if p.is_file())
        candidates = sorted(
            set(candidates),
            key=lambda p: p.stat().st_mtime if p.exists() else 0.0,
            reverse=True,
        )
        for p in candidates[:12]:
            try:
                text = read_tail(p, 400_000) if p.stat().st_size > 2_000_000 else read_text(p, limit=400_000)
            except OSError:
                continue
            state, line = self._marker_state(
                text, ("HOST_READY", "STABILITY_VERDICT", "HOST_VERDICT", "HOST_STABILITY")
            )
            if state:
                self.add_operational("HOST_READY", state, f"{rel(p)}: {line}")
                return
        context = ""
        host_doc = part_path("p2_host.md")
        if host_doc.is_file():
            m = re.search(r"(?im)^\s*HOST_VERDICT\s*=\s*(\S+)", read_text(host_doc, limit=200_000))
            if m:
                context = f"；旁证 {rel(host_doc)}: HOST_VERDICT={m.group(1)}"
        cand_desc = "、".join(rel(p) for p in candidates[:8])
        if candidates:
            ev = f"{len(candidates)} 个候选结果文件（{cand_desc}）均无 HOST_READY/STABILITY_VERDICT 结论" + context
        else:
            ev = "logs/ 下未见稳定性验证结果文件（*stability*、HOST_READY*、stability/*）" + context
        self.add_operational("HOST_READY", "UNVERIFIED", ev)

    @staticmethod
    def _find_sha_manifest(dist: Path) -> Path | None:
        name = dist.name
        cands = [
            ART / "p2_27" / f"{name}.sha256",
            ART / f"{name}.sha256",
            ART / f"{name}.SHA256SUMS",
            dist / f"{name}.sha256",
            dist / "SHA256SUMS",
            dist / "SHA256SUMS.txt",
            dist / "sha256sum.txt",
            dist / "sha256.txt",
            dist / "MANIFEST.txt",
        ]
        cands.extend(sorted(ART.glob(f"*/{name}.sha256")))
        for p in cands:
            if p.is_file() and p.stat().st_size:
                return p
        return None

    @staticmethod
    def _verify_sha_manifest(manifest: Path, dist: Path) -> dict:
        entries = []
        for raw in read_text(manifest, limit=4_000_000).splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            m = re.match(r"^([0-9a-fA-F]{64})\s+\*?\.?/?(.+)$", line)
            if m:
                entries.append((m.group(2).strip(), m.group(1).lower(), None))
                continue
            # MANIFEST.txt: name<TAB>size<TAB>sha256[:16]
            m = re.match(r"^(\S+)\s+(\d+)\s+([0-9a-fA-F]{16})$", line)
            if m:
                entries.append((m.group(1), None, (int(m.group(2)), m.group(3).lower())))
        if not entries:
            return {
                "checked": 0, "missing": [], "mismatch": [], "image_seen": False,
                "error": "清单格式未识别（需要 sha256sum 或 name<TAB>size<TAB>sha16）",
            }
        missing: list[str] = []
        mismatch: list[str] = []
        checked = 0
        image_seen = False
        for name, want_sha, man in entries:
            p = dist / name
            if not p.is_file():
                missing.append(name)
                continue
            got = sha256_file(p)
            if want_sha is not None:
                if got != want_sha:
                    mismatch.append(f"{name}: expected={want_sha[:16]}… actual={got[:16]}…")
                else:
                    checked += 1
            else:
                size, short = man
                if p.stat().st_size != size or not got.startswith(short):
                    mismatch.append(f"{name}: size/sha16 mismatch")
                else:
                    checked += 1
            if name == "Image":
                image_seen = True
        return {
            "checked": checked, "missing": missing, "mismatch": mismatch,
            "image_seen": image_seen, "error": "",
        }

    def _op_artifact_ready(self):
        if not self.dist:
            self.add_operational("ARTIFACT_READY", "UNVERIFIED", "未选中 dist（无构建产物）")
            return
        issues: list[str] = []
        parts: list[str] = []
        traceable = bool(self.dist_selection.get("traceable"))
        prov = self.dist_selection.get("provenance") or rel(self.prov_path)
        if traceable:
            parts.append(f"identity OK: provenance={prov}")
        else:
            issues.append(f"dist 与 provenance 不匹配（traceable=False, provenance={prov or 'none'}）")
        manifest = self._find_sha_manifest(self.dist)
        manifest_state = "UNVERIFIED"
        if manifest is None:
            parts.append("未找到该 dist 的 SHA 清单")
        else:
            chk = self._verify_sha_manifest(manifest, self.dist)
            parts.append(
                f"manifest={rel(manifest)} checked={chk['checked']} "
                f"missing={len(chk['missing'])} mismatch={len(chk['mismatch'])}"
            )
            if chk["error"]:
                parts.append(chk["error"])
            if chk["mismatch"]:
                issues.append(f"{len(chk['mismatch'])} 个 SHA 不匹配，例如 {chk['mismatch'][0]}")
                manifest_state = "FAIL"
            elif chk["missing"]:
                issues.append(f"{len(chk['missing'])} 个清单文件缺失，例如 {chk['missing'][0]}")
                manifest_state = "FAIL"
            elif chk["checked"] < 2 or not chk["image_seen"]:
                parts.append("清单覆盖不足（需要至少 2 项且包含 Image）")
            else:
                manifest_state = "PASS"
        if issues:
            status = "FAIL"
        elif traceable and manifest_state == "PASS":
            status = "PASS"
        else:
            status = "UNVERIFIED"
        self.add_operational("ARTIFACT_READY", status, "；".join(issues + parts))

    def _op_resmem_ready(self):
        keys = ("RESMEM_READY", "RESMEM_VERDICT", "RESERVED_MEMORY_READY", "RESERVED_MEMORY_VERDICT")
        paths = [part_path(n) for n in (
            "p2_32_resmem.md", "p2_32_recovery.md", "p2_boot_baseline.md",
            "p2_bringup_boot_stage.md", "p2_dts.md", "p2_dts2.md", "p2_gate.md",
        )]
        mentions: list[str] = []
        for p in paths:
            if not p.is_file():
                continue
            text = read_text(p, limit=400_000)
            if "reserved-memory" in text.lower() or "reserved_memory" in text.lower():
                mentions.append(rel(p))
            state, line = self._marker_state(text, keys)
            if state:
                self.add_operational("RESMEM_READY", state, f"{rel(p)}: {line}")
                return
        ev = "未找到 RESMEM_READY/RESMEM_VERDICT 显式结论"
        if mentions:
            ev += f"；docs/parts 下提及 reserved-memory 的旁证：{', '.join(mentions)}"
        self.add_operational("RESMEM_READY", "UNVERIFIED", ev)

    def _op_observe_ready(self):
        self._op_doc_gate(
            "OBSERVE_READY",
            ("OBSERVE_READY", "OBSERVE_VERDICT", "OBSERVABILITY_READY", "OBSERVABILITY_VERDICT"),
        )

    def _op_recovery_ready(self):
        self._op_doc_gate(
            "RECOVERY_READY",
            ("RECOVERY_READY", "RECOVERY_VERDICT", "RECOVERY_PATH_READY"),
        )

    def _op_data_safe(self):
        self._op_doc_gate(
            "DATA_SAFE",
            ("DATA_SAFE", "DATA_SAFE_VERDICT", "USER_DATA_SAFE", "USERDATA_SAFE"),
        )

    def _op_authorized(self):
        checked_env = [f"{n}={os.environ.get(n)}" for n in AUTH_ENV_NAMES if os.environ.get(n)]
        for name in AUTH_ENV_NAMES:
            val = (os.environ.get(name) or "").strip().upper()
            if val in ("1", "YES", "TRUE", "PASS", "AUTHORIZED"):
                self.add_operational(
                    "AUTHORIZED", "PASS",
                    f"环境变量 {name}={os.environ.get(name)} 显式授权真机启动",
                    source=[f"env {name}"],
                )
                return
        denied: list[str] = []
        for relpath in AUTH_FILE_CANDIDATES:
            p = ROOT / relpath
            if not p.is_file():
                continue
            text = read_text(p, limit=100_000)
            state, line = self._marker_state(
                text, ("AUTHORIZED", "DEVICE_BOOT_AUTHORIZED", "P2_32_AUTHORIZED",
                       "REAL_DEVICE_BOOT_AUTHORIZED")
            )
            if state == "PASS":
                self.add_operational("AUTHORIZED", "PASS", f"{rel(p)}: {line}", source=[rel(p)])
                return
            m = re.search(
                r"(?im)^\s*(?:AUTHORIZED|DEVICE_BOOT_AUTHORIZED|P2_32_AUTHORIZED|"
                r"REAL_DEVICE_BOOT_AUTHORIZED)\s*[=:]\s*(NO|DENY|DENIED|FALSE|0|拒绝)\b",
                text,
            )
            if m:
                denied.append(f"{rel(p)}: {m.group(0).strip()}")
        if denied:
            self.add_operational(
                "AUTHORIZED", "UNVERIFIED",
                "存在显式未授权记录（" + "；".join(denied) + "），不启动真机",
            )
            return
        env_desc = ", ".join(checked_env) if checked_env else "未设置"
        self.add_operational(
            "AUTHORIZED", "UNVERIFIED",
            f"默认 UNVERIFIED；env 已检查 {env_desc}；文件未发现 AUTHORIZED=YES "
            f"（{' / '.join(AUTH_FILE_CANDIDATES)}）",
        )

    def _op_runtime_verified(self):
        lev = {l["level"]: l["status"] for l in self.levels}
        if lev.get("P3-C") == "GO" and lev.get("P3-D") == "GO":
            self.add_operational(
                "RUNTIME_VERIFIED", "PASS",
                "P3-C 与 P3-D 均为 GO（目标内核运行期证据已满足）",
            )
            return
        for name in RUNTIME_ENV_NAMES:
            val = (os.environ.get(name) or "").strip().upper()
            if val in ("1", "YES", "TRUE", "PASS", "VERIFIED"):
                self.add_operational(
                    "RUNTIME_VERIFIED", "PASS",
                    f"环境变量 {name}={os.environ.get(name)} 标记运行期已验证",
                    source=[f"env {name}"],
                )
                return
        for relpath in RUNTIME_FILE_CANDIDATES:
            p = ROOT / relpath
            if not p.is_file():
                continue
            state, line = self._marker_state(
                read_text(p, limit=200_000),
                ("RUNTIME_VERIFIED", "RUNTIME_VERDICT", "DEVICE_BOOT_VERIFIED"),
            )
            if state:
                self.add_operational("RUNTIME_VERIFIED", state, f"{rel(p)}: {line}", source=[rel(p)])
                return
        self.add_operational(
            "RUNTIME_VERIFIED", "UNVERIFIED",
            f"P3-C={lev.get('P3-C')} P3-D={lev.get('P3-D')}；"
            "未发现目标内核启动后的运行验证记录（stock 内核日志不算）",
        )

    def _compute_readiness(self) -> dict:
        lev = {l["level"]: l["status"] for l in self.levels}
        op_counts = {s: sum(1 for o in self.operational if o["status"] == s) for s in STATUS}
        op_counts["total"] = len(self.operational)
        if any(o["status"] == "FAIL" for o in self.operational):
            operational_ready = "NO_GO"
        elif self.operational and all(o["status"] == "PASS" for o in self.operational):
            operational_ready = "GO"
        else:
            operational_ready = "NOT_READY"

        static_fail_ids = [
            c["id"] for c in self.criteria
            if c["level"] in ("P3-A", "P3-B") and c["state"] == "fail"
        ]
        static_unv_ids = [
            c["id"] for c in self.criteria
            if c["level"] in ("P3-A", "P3-B") and c["state"] == "unverified"
        ]
        if lev.get("P3-A") == "NO_GO" or lev.get("P3-B") == "NO_GO" or static_fail_ids:
            static_ready = "NO_GO"
        elif lev.get("P3-A") == "GO" and lev.get("P3-B") == "GO":
            static_ready = "GO"
        else:
            static_ready = "NOT_READY"

        blockers: list[str] = []
        for cid in static_fail_ids:
            blockers.append(f"STATIC {cid}: FAIL")
        if static_ready == "NO_GO" and not static_fail_ids:
            blockers.append("STATIC_READY=NO_GO")
        for op in self.operational:
            if op["status"] == "FAIL":
                blockers.append(f"{op['id']}: FAIL - {op['evidence']}")

        conditions: list[str] = []
        if lev.get("P3-A") != "GO":
            conditions.append(f"STATIC P3-A={lev.get('P3-A')}")
        if lev.get("P3-B") != "GO":
            conditions.append(f"STATIC P3-B={lev.get('P3-B')}")
        for cid in static_unv_ids:
            conditions.append(f"STATIC {cid}: UNVERIFIED")
        for op in self.operational:
            if op["status"] == "UNVERIFIED":
                conditions.append(f"{op['id']}: UNVERIFIED")

        if static_ready == "NO_GO" or operational_ready == "NO_GO":
            final = "BLOCKED"
        elif static_ready == "GO" and all(
            o["status"] == "PASS"
            for o in self.operational
            if o["id"] not in ("AUTHORIZED", "RUNTIME_VERIFIED")
        ):
            final = "READY_FOR_USER_AUTHORIZATION"
        else:
            final = "CONDITIONAL_READY"

        return {
            "static_ready": static_ready,
            "operational_ready": operational_ready,
            "final_verdict": final,
            "static_levels": {k: lev.get(k) for k in ("P3-A", "P3-B")},
            "runtime_levels_excluded": {k: lev.get(k) for k in ("P3-C", "P3-D")},
            "operational_counts": op_counts,
            "blockers": blockers,
            "conditions": conditions,
            "rules": [
                "STATIC_READY 只覆盖 P3-A/P3-B；STATIC_READY=GO 不得单独推出可执行/可上机。",
                "P3-C/P3-D 是运行期级别，未 PASS 不阻断 P3-A 用户授权（避免循环依赖），"
                "但会使 RUNTIME_VERIFIED 保持 UNVERIFIED。",
                "任一操作门禁 FAIL 或 STATIC_READY=NO_GO -> BLOCKED。",
                "STATIC_READY=GO 且除 AUTHORIZED、RUNTIME_VERIFIED 外 6 项操作门禁全 PASS"
                " -> READY_FOR_USER_AUTHORIZATION。",
                "RUNTIME_VERIFIED 属运行期状态；P3-C/P3-D 未 PASS 只会使其保持 UNVERIFIED，"
                "不阻断 P3-A 授权（避免循环依赖）。",
                "其余 -> CONDITIONAL_READY。",
            ],
        }

    def run_operational(self):
        self.operational = []
        self._op_host_ready()
        self._op_artifact_ready()
        self._op_resmem_ready()
        self._op_observe_ready()
        self._op_recovery_ready()
        self._op_data_safe()
        self._op_authorized()
        self._op_runtime_verified()
        self.readiness = self._compute_readiness()

    # ---------------------------------------------------------------- criteria
    def _check_statuses(self, ids):
        return [(cid, (self.get(cid) or {}).get("status", "UNVERIFIED")) for cid in ids]

    def _criterion_state(self, spec):
        pairs = self._check_statuses(spec["blocks"])
        if any(st == "FAIL" for _cid, st in pairs):
            return "fail"
        if any(st == "UNVERIFIED" for _cid, st in pairs):
            return "unverified"
        return "pass"

    def build_criteria(self):
        """16 counted policy criteria + 5 auxiliary observations."""
        self.criteria = []
        for spec in CRITERIA:
            state = self._criterion_state(spec)
            if spec.get("runtime") and state != "fail":
                state = "unverified"
            ev = []
            for cid, st in self._check_statuses(spec["blocks"]):
                c = self.get(cid) or {}
                ev.append(f"[{st}] {cid}: {c.get('evidence', 'missing')}")
            item = dict(spec)
            item["state"] = state
            item["status"] = state.upper()
            item["evidence"] = [shorten(e, 500) for e in ev]
            item["counted"] = True
            self.criteria.append(item)

        self.auxiliary = []
        for spec in AUXILIARY:
            c = self.get(spec["id"]) or {}
            st = c.get("status", "UNVERIFIED")
            state = "observed" if st == "PASS" else st.lower()
            item = dict(spec)
            item["state"] = state
            item["status"] = st
            item["evidence"] = [shorten(c.get("evidence", "missing"), 500)]
            item["counted"] = False
            item["note"] = "auxiliary only; never counted and never rendered as PASS"
            self.auxiliary.append(item)

    # ---------------------------------------------------------------- levels
    def build_levels(self):
        result = []
        prev = None
        used_blocks = {b for spec in CRITERIA for b in spec["blocks"]}
        aux_ids = {a["id"] for a in AUXILIARY}
        for spec in P3_LEVELS:
            own = [c for c in self.criteria if c["level"] == spec["level"]]
            fails = [c for c in own if c["state"] == "fail"]
            unv = [c for c in own if c["state"] == "unverified"]
            if fails:
                status = "NO_GO"
            elif unv:
                status = "NOT_READY"
            else:
                status = "GO"
            blockers = []
            for c in fails:
                blockers.append(f"{c['id']}: fail - {c['evidence'][0] if c['evidence'] else ''}")
            for c in unv:
                blockers.append(f"{c['id']}: unverified - {c['evidence'][0] if c['evidence'] else ''}")
            if prev is not None and prev != "GO":
                if status == "GO":
                    status = "NOT_READY"
                blockers.append(f"前置 {result[-1]['level']} 状态为 {prev}，本级不能判 GO")
            evidence = [
                f"[{c['state']}] {c['id']} {c['title']}: "
                + (c["evidence"][0] if c["evidence"] else "")
                for c in own
            ]
            for c in self.checks:
                if c["id"] in used_blocks or c["id"] in aux_ids:
                    continue
                if c["level"] != spec["level"]:
                    continue
                evidence.append(f"[support:{c['status']}] {c['id']}: {c['evidence']}")
            result.append(
                {
                    "level": spec["level"],
                    "title": spec["title"],
                    "status": status,
                    "counted_criteria": [c["id"] for c in own],
                    "blockers": blockers,
                    "evidence": evidence,
                }
            )
            prev = status
        self.levels = result

    # ---------------------------------------------------------------- output
    def summary(self):
        counts = {s: sum(1 for c in self.criteria if c["state"] == s.lower()) for s in STATUS}
        counts["total"] = len(self.criteria)
        level_status = {l["level"]: l["status"] for l in self.levels}
        overall = "GO" if all(s == "GO" for s in level_status.values()) else "NO-GO"
        verdict_line = (
            f"P3 LEVELS: P3-A={level_status.get('P3-A')} P3-B={level_status.get('P3-B')} "
            f"P3-C={level_status.get('P3-C')} P3-D={level_status.get('P3-D')}"
        )
        return counts, level_status, overall, verdict_line

    def result(self):
        counts, level_status, overall, verdict_line = self.summary()
        scope = sorted(self.level_filter)
        selected_criteria = [
            c for c in self.criteria if not scope or c["level"] in scope
        ]
        selected_levels = [
            l for l in self.levels if not scope or l["level"] in scope
        ]
        scope_counts = {
            s: sum(1 for c in selected_criteria if c["state"] == s.lower()) for s in STATUS
        }
        scope_counts["total"] = len(selected_criteria)
        aux_counts = {}
        for c in self.auxiliary:
            aux_counts[c["state"]] = aux_counts.get(c["state"], 0) + 1
        used_blocks = {b for spec in CRITERIA for b in spec["blocks"]}
        aux_ids = {a["id"] for a in AUXILIARY}
        supporting = [
            c for c in self.checks
            if c["id"] not in used_blocks and c["id"] not in aux_ids
        ]
        return {
            "schema": "begonia-p3-gate/2.32",
            "generated_at": now_iso(),
            "STATIC_READY": self.readiness.get("static_ready"),
            "OPERATIONAL_READY": self.readiness.get("operational_ready"),
            "FINAL_VERDICT": self.readiness.get("final_verdict"),
            "root": str(ROOT),
            "dist": rel(self.dist),
            "dist_abs": str(self.dist) if self.dist else "",
            "dist_selection": self.dist_selection,
            "dist_candidates": [
                {
                    "path": rel(p),
                    "mtime": dt.datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds"),
                    "usable": (p / "Image").is_file() and (p / ".config").is_file(),
                }
                for p in sorted(ART.glob("dist_begonia*"))
                if p.is_dir()
            ],
            "dtb": rel(self.dtb),
            "boot": rel(self.boot),
            "storage": {"topology": self.storage},
            "offline_verify": {
                "summary": rel(self.offline.get("path")) if self.offline.get("path") else "",
                "fresh_for_selected_dist": bool(self.offline.get("fresh")),
                "dist_field": self.offline.get("dist", ""),
            },
            "levels": selected_levels,
            "all_levels": self.levels,
            "criteria": selected_criteria,
            "all_criteria": self.criteria,
            "auxiliary": self.auxiliary,
            "operational": self.operational,
            "operational_counts": self.readiness.get("operational_counts", {}),
            "readiness": self.readiness,
            "checks": self.checks,
            "supporting_checks": supporting,
            "counts": scope_counts,
            "all_counts": counts,
            "auxiliary_counts": aux_counts,
            "expect": self.expect_result,
            "verdict": {
                "levels": level_status,
                "overall": overall,
                "line": verdict_line,
                "static_ready": self.readiness.get("static_ready"),
                "operational_ready": self.readiness.get("operational_ready"),
                "final_verdict": self.readiness.get("final_verdict"),
                "blockers": self.readiness.get("blockers", []),
                "conditions": self.readiness.get("conditions", []),
                "hardware_verified": False,
                "note": "任何 UNVERIFIED 都不计 PASS；auxiliary 不计入 16 项；"
                        "static_ready/operational_ready/final_verdict 才是准入结论；"
                        "overall 是旧的“四级全 GO”聚合值，仅为兼容保留，不再用于准入。",
            },
            "notes": self.notes,
        }


# ---------------------------------------------------------------------------
# parsing helpers used by Gate
# ---------------------------------------------------------------------------
def parse_kconfig(path: Path) -> dict:
    values = {}
    for raw in read_text(path).splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("# CONFIG_") and line.endswith(" is not set"):
            values[line[2:].split(" ", 1)[0]] = "n"
        elif line.startswith("CONFIG_") and "=" in line:
            key, _, value = line.partition("=")
            values[key] = value
    return values


def parse_provenance(path: Path) -> dict:
    text = read_text(path)
    fields = {}
    sha = {}
    size = {}
    for raw in text.splitlines():
        line = raw.strip()
        m = re.match(r"sha256\s+(\S+)\s+([0-9a-f]{64})$", line)
        if m:
            sha[m.group(1)] = m.group(2)
            continue
        m = re.match(r"size\s+(\S+)\s+(\d+)$", line)
        if m:
            size[m.group(1)] = int(m.group(2))
            continue
        if "=" in line and not line.startswith("#"):
            key, _, value = line.partition("=")
            fields[key.strip()] = value.strip()
    fields["sha256"] = sha
    fields["size"] = size
    return fields


# ---------------------------------------------------------------------------
# human / json output
# ---------------------------------------------------------------------------
def parse_level_filter(values) -> set[str]:
    selected = set()
    for value in values or []:
        for part in str(value).split(","):
            part = part.strip().upper()
            if not part or part == "ALL":
                continue
            if re.fullmatch(r"[ABCD]", part):
                part = "P3-" + part
            if part not in ("P3-A", "P3-B", "P3-C", "P3-D"):
                raise SystemExit(f"unknown --level {value!r}; use P3-A/P3-B/P3-C/P3-D or A/B/C/D")
            selected.add(part)
    return selected


def evaluate_expect(spec: str, gate: Gate, level_status, overall) -> dict:
    if not spec:
        return {"spec": "", "matched": True, "checked": [], "mismatches": [], "skipped": True}
    scope = gate.level_filter
    counts = {
        s: sum(1 for c in gate.criteria if (not scope or c["level"] in scope) and c["state"] == s.lower())
        for s in STATUS
    }
    by_id = {c["id"].lower(): c for c in gate.criteria}
    checked, mismatches = [], []
    for raw in spec.split(","):
        raw = raw.strip()
        if not raw:
            continue
        if "=" not in raw:
            mismatches.append(f"bad token {raw!r} (need key=value)")
            continue
        key, _, expected = raw.partition("=")
        key, expected = key.strip(), expected.strip()
        ku = key.upper()
        if ku in ("PASS", "FAIL", "UNVERIFIED"):
            actual = str(counts[ku])
            checked.append({"key": ku, "expected": expected, "actual": actual})
            if expected.upper() != actual.upper():
                mismatches.append(f"{ku}: expected={expected} actual={actual}")
            continue
        if ku in ("P3-A", "P3-B", "P3-C", "P3-D"):
            actual = level_status.get(ku, "?")
            checked.append({"key": ku, "expected": expected, "actual": actual})
            if expected.upper() != actual.upper():
                mismatches.append(f"{ku}: expected={expected} actual={actual}")
            continue
        if ku in ("STATIC_READY", "OPERATIONAL_READY", "FINAL_VERDICT"):
            actual = str((gate.readiness or {}).get(ku.lower(), "?"))
            checked.append({"key": ku, "expected": expected, "actual": actual})
            if expected.upper() != actual.upper():
                mismatches.append(f"{ku}: expected={expected} actual={actual}")
            continue
        if ku == "OVERALL":
            checked.append({"key": "OVERALL", "expected": expected, "actual": overall})
            if expected.upper() != overall.upper():
                mismatches.append(f"OVERALL: expected={expected} actual={overall}")
            continue
        c = by_id.get(key.lower())
        if c is None:
            mismatches.append(f"unknown criterion/level {key!r}")
            continue
        actual = c["state"].upper()
        checked.append({"key": c["id"], "expected": expected, "actual": actual})
        if expected.upper() != actual:
            mismatches.append(f"{c['id']}: expected={expected} actual={actual}")
    return {
        "spec": spec,
        "matched": not mismatches,
        "checked": checked,
        "mismatches": mismatches,
        "skipped": False,
    }


def human_report(gate: Gate, result, overall, verdict_line) -> str:
    out = []
    out.append("=== begonia P3 admission gate (P2.32, OFFLINE ONLY) ===")
    out.append(f"TIME={now_iso()}")
    out.append(f"ROOT={ROOT}")
    out.append(f"DIST={rel(gate.dist)}")
    sel = gate.dist_selection or {}
    out.append(
        f"DIST_SELECTION: traceable={sel.get('traceable')} provenance={sel.get('provenance', '')} "
        f"ignored_newer={','.join(sel.get('ignored_newer', [])) or 'none'}"
    )
    out.append(f"DTB={rel(gate.dtb)}")
    out.append(f"BOOT={rel(gate.boot)}")
    out.append(f"PROVENANCE={rel(gate.prov_path)}")
    out.append(
        "OFFLINE_VERIFY="
        + (rel(gate.offline.get("path")) if gate.offline.get("path") else "none")
        + f" fresh={gate.offline.get('fresh')}"
    )
    out.append("")
    topo = gate.storage
    out.append(f"STORAGE TOPOLOGY: primary={topo.get('primary')} votes={topo.get('votes')}")
    out.append(f"  rule: {topo.get('rule')}")
    for e in topo.get("evidence", []):
        out.append(f"  evidence: {e}")
    for r in topo.get("mmc_roles", []):
        out.append(f"  mmc_role: {r}")
    out.append("")
    scope = sorted(gate.level_filter)
    out.append(f"LEVELS ({'all' if not scope else ','.join(scope)}):")
    for lev in result["levels"]:
        out.append(f"LEVEL {lev['level']}: {lev['status']} - {lev['title']}")
        if lev["blockers"]:
            out.append("  blockers:")
            for b in lev["blockers"]:
                out.append(f"    - {b}")
        else:
            out.append("  blockers: none")
        out.append("  evidence:")
        for e in lev["evidence"]:
            out.append(f"    - {e}")
        out.append("")
    _total = result["counts"]["total"]
    out.append(f"CRITERIA ({_total} counted in scope; state rule: contradiction=fail, target-runtime=unverified, deterministic=pass):")
    for c in result["criteria"]:
        out.append(f"  [{c['state'].upper()}] {c['id']} {c['title']}")
        out.append(f"    source: {'; '.join(c['source'])}")
        out.append(f"    severity={c['severity']} blocks={','.join(c['blocks'])}")
        for e in c["evidence"]:
            out.append(f"    evidence: {e}")
    out.append("")
    out.append("AUXILIARY (5; NOT counted, NEVER rendered as PASS):")
    for c in result["auxiliary"]:
        out.append(f"  [{c['state'].upper()}] {c['id']} {c['title']}")
        out.append(f"    source: {'; '.join(c['source'])} severity={c['severity']}")
        for e in c["evidence"]:
            out.append(f"    evidence: {e}")
    out.append("")
    out.append("OPERATIONAL_GATES (8; independent of P3-A..D, never counted as P3 criteria):")
    for op in result.get("operational", []):
        out.append(f"  [{op['status']}] {op['id']} {op['title']}")
        out.append(f"    source: {'; '.join(op['source'])}")
        out.append(f"    evidence: {op['evidence']}")
    out.append("")
    sc = result["counts"]
    ac = result["all_counts"]
    out.append(
        f"CRITERIA COUNTS: PASS={sc['PASS']} FAIL={sc['FAIL']} "
        f"UNVERIFIED={sc['UNVERIFIED']} total={sc['total']}"
    )
    if scope:
        out.append(
            f"ALL 16 COUNTS: PASS={ac['PASS']} FAIL={ac['FAIL']} "
            f"UNVERIFIED={ac['UNVERIFIED']} total={ac['total']}"
        )
    out.append(f"AUXILIARY COUNTS: {result['auxiliary_counts']}")
    ex = result.get("expect") or {}
    if not ex.get("skipped"):
        out.append(f"EXPECT: matched={ex.get('matched')} spec={ex.get('spec')}")
        for m in ex.get("mismatches", []):
            out.append(f"  mismatch: {m}")
    out.append("NOTE: UNVERIFIED 永远不计 PASS；DTB/符号/配置/链接均不是硬件运行验证。")
    out.append(f"LEGACY P3 OVERALL (all four levels GO; NOT used for admission): {overall}")
    out.append(verdict_line)
    rd = result.get("readiness") or {}
    opc = rd.get("operational_counts") or {}
    out.append("")
    out.append(
        f"STATIC_READY: {rd.get('static_ready')} "
        f"(P3-A={rd.get('static_levels', {}).get('P3-A')}, "
        f"P3-B={rd.get('static_levels', {}).get('P3-B')}; "
        f"P3-C/P3-D runtime excluded: "
        f"P3-C={rd.get('runtime_levels_excluded', {}).get('P3-C')}, "
        f"P3-D={rd.get('runtime_levels_excluded', {}).get('P3-D')})"
    )
    out.append(
        f"OPERATIONAL_READY: {rd.get('operational_ready')} "
        f"(PASS={opc.get('PASS', 0)} FAIL={opc.get('FAIL', 0)} "
        f"UNVERIFIED={opc.get('UNVERIFIED', 0)} total={opc.get('total', 0)})"
    )
    out.append("BLOCKERS:")
    if rd.get("blockers"):
        for b in rd["blockers"]:
            out.append(f"  - {b}")
    else:
        out.append("  none")
    out.append("CONDITIONS (UNVERIFIED / not yet proven; non-hard-blocking):")
    if rd.get("conditions"):
        for c in rd["conditions"]:
            out.append(f"  - {c}")
    else:
        out.append("  none")
    out.append(f"FINAL_VERDICT: {rd.get('final_verdict')}")
    return "\n".join(out) + "\n"


def parse_args(argv=None):
    ap = argparse.ArgumentParser(
        description="begonia P3 admission gate: UFS storage-topology-aware four-level P3 gate."
    )
    ap.add_argument("--dist", help="dist directory (default: latest traceable dist_begonia*)")
    ap.add_argument("--dtb", help="DTB path (default: <dist>/mt6785-begonia.dtb)")
    ap.add_argument("--boot", help="boot image path (default: newest offline pack)")
    ap.add_argument("--level", action="append",
                    help="only report these levels (P3-A/P3-B/P3-C/P3-D or A/B/C/D; repeat/comma)")
    ap.add_argument("--expect",
                    help="expected counts/states, e.g. PASS=10,FAIL=4,UNVERIFIED=2 or P3-A=GO,A1_build=pass")
    ap.add_argument("--json", action="store_true", help="print machine-readable JSON to stdout")
    ap.add_argument("--out", help="human log path (default: logs/p3_gate_<ts>.log)")
    ap.add_argument("--json-out", help="JSON report path (default: logs/p3_gate_<ts>.json)")
    ap.add_argument("--no-write", action="store_true", help="do not write report files")
    return ap.parse_args(argv)


def main(argv=None) -> int:
    args = parse_args(argv)
    gate = Gate(args)
    gate.level_filter = parse_level_filter(args.level)
    gate.probe_storage()
    gate.run_checks()
    gate.build_criteria()
    gate.build_levels()
    gate.run_operational()
    counts, level_status, overall, verdict_line = gate.summary()
    gate.expect_result = evaluate_expect(args.expect, gate, level_status, overall)
    if args.no_write:
        pass
    result = gate.result()
    human = human_report(gate, result, overall, verdict_line)

    ts = dt.datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = Path(args.out) if args.out else LOGS / f"p3_gate_{ts}.log"
    json_path = Path(args.json_out) if args.json_out else LOGS / f"p3_gate_{ts}.json"
    if not args.no_write:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        json_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(human, encoding="utf-8")
        json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(human, end="")
        if not args.no_write:
            print(f"REPORT_LOG={log_path}")
            print(f"REPORT_JSON={json_path}")

    if args.expect and not gate.expect_result.get("matched"):
        return 2
    final = (gate.readiness or {}).get("final_verdict")
    return 0 if final in ("READY_FOR_USER_AUTHORIZATION", "CONDITIONAL_READY") else 1


if __name__ == "__main__":
    sys.exit(main())
