#!/usr/bin/env python3
"""P2.16 / step 1+2: classify every effective Kconfig delta of begonia vs official GKI,
and reconstruct the select/depend chain that pulls each of the 45 "pollution" items.

Classes:
  A  current boot requirement (kernel panics / no console / no rootfs without it)
  B  needed by later hardware bring-up (node exists in 4.14 vendor DTS or driver is
     the obvious future consumer, but not part of the current boot path)
  C  automatic dependency (default y / selected by an A or B symbol) -- must not be
     "cleaned": deleting it is either ineffective (select wins) or breaks the parent
  D  provably unrelated to MT6785 (only reachable as a sibling-SoC default) -- safe to
     pin off; this is the only class the proposal disables
  E  undecided / policy (LTO & ksym-trim choices: ABI policy, cannot be proven irrelevant)

Outputs:
  logs/abi/config_classes.tsv           one row per effective delta
  logs/abi/config_class_summary.txt     counts + representative lists
  logs/abi/select_chain_45.txt          reverse-select evidence for the 45 items
  logs/abi/proposed_D_notset_lines.txt  the 35 lines the proposal adds
  docs/_parts/proposal_p2_cfg_defconfig.patch.txt  unified diff (NOT applied to source)
"""
import os
import re
import difflib
from collections import defaultdict, OrderedDict

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(ROOT)
LOG = "logs/abi"
DIFF_TSV = f"{LOG}/config_diff_all.tsv"
EDGES = f"{LOG}/kconfig_select_edges.tsv"
DEFCONFIG = "sources/gki/common/arch/arm64/configs/begonia_gki_defconfig"

A = OrderedDict([
    ("CONFIG_ARCH_MEDIATEK", "arch/arm64/Kconfig.platforms:158-165 selects ARM_GIC/PINCTRL/MTK_TIMER; SoC core"),
    ("CONFIG_PINCTRL_MT6785", "pio node in mt6785.dtsi:299; provides gpio/eint for uart+mmc"),
    ("CONFIG_SERIAL_8250_MT6577", "uart0/uart1 nodes; console + earlycon"),
    ("CONFIG_MTK_PMIC_WRAP", "pwrap node mt6785.dtsi:344; PMIC register access"),
    ("CONFIG_MFD_MT6397", "PMIC MFD, parent of the regulator cells"),
    ("CONFIG_REGULATOR_MT6359", "MT6359 regulators (vcore/vemc/...) power eMMC+IO"),
    ("CONFIG_MMC_MTK", "mmc node mt6785.dtsi:386; rootfs is on eMMC"),
])
B = OrderedDict([
    ("CONFIG_MEDIATEK_WATCHDOG", "toprgu node mt6785.dtsi:326 (status enabled); panic reset, not boot-blocking"),
    ("CONFIG_MTK_SCPSYS", "4.14 mt6785.dts:457 scpsys node exists; needed by display/gpu power domains, node not merged yet"),
    ("CONFIG_MTK_MMSYS", "4.14 mmsys_config; display path not ported"),
    ("CONFIG_MTK_THERMAL", "4.14 thermal zones; thermal not ported"),
    ("CONFIG_HW_RANDOM_MTK", "4.14 mt6785.dts:1382 hwrng node; hwrng not wired"),
    ("CONFIG_MST_IRQ", "display MST irq, only meaningful with mmsys/display"),
    ("CONFIG_ARM_MEDIATEK_CPUFREQ_HW", "=m mediatek-cpufreq-hw.ko; not loaded at boot"),
])
C = OrderedDict([
    ("CONFIG_MTK_TIMER", "selected by ARCH_MEDIATEK (Kconfig.platforms:162)"),
    ("CONFIG_COMMON_CLK_MEDIATEK", "selected by COMMON_CLK_MT6785 (clk/mediatek/Kconfig:265)"),
    ("CONFIG_COMMON_CLK_MT6785", "default y when ARCH_MEDIATEK && ARM64 (clk/mediatek/Kconfig:262-266)"),
    ("CONFIG_PINCTRL_MTK", "selected by PINCTRL_MT6785 (pinctrl/mediatek/Kconfig:114)"),
    ("CONFIG_PINCTRL_MTK_PARIS", "selected by PINCTRL_MT6785 (pinctrl/mediatek/Kconfig:115)"),
    ("CONFIG_PINCTRL_MTK_V2", "selected by PINCTRL_MTK_PARIS (:44) and PINCTRL_MTK_MOORE (:34)"),
    ("CONFIG_EINT_MTK", "selected by PINCTRL_MTK(:19), PINCTRL_MTK_V2(:33), PINCTRL_MTK_PARIS(:42)"),
    ("CONFIG_MMC_CQHCI", "selected by MMC_MTK (mmc/host/Kconfig:1018)"),
    ("CONFIG_MTK_INFRACFG", "selected by MTK_SCPSYS (soc/mediatek/Kconfig:50); infracfg_ao syscon node present"),
    ("CONFIG_MTK_SCPSYS_PM_DOMAINS", "selected by MTK_SCPSYS"),
    ("CONFIG_PINCTRL_MTK_MOORE", "selected only by PINCTRL_MT7622 (Kconfig:27) which is class D"),
])
D_CLK = ["MT2712", "MT6797", "MT7622", "MT8167", "MT8167_AUDSYS", "MT8167_IMGSYS",
         "MT8167_MFGCFG", "MT8167_MMSYS", "MT8167_VDECSYS", "MT8173", "MT8173_MMSYS",
         "MT8183", "MT8183_AUDIOSYS", "MT8183_CAMSYS", "MT8183_IMGSYS", "MT8183_IPU_ADL",
         "MT8183_IPU_CONN", "MT8183_IPU_CORE0", "MT8183_IPU_CORE1", "MT8183_MFGCFG",
         "MT8183_MMSYS", "MT8183_VDECSYS", "MT8183_VENCSYS", "MT8192", "MT8516"]
D_PIN = ["MT2712", "MT6397", "MT7622", "MT8167", "MT8173", "MT8183", "MT8192",
         "MT8195", "MT8365", "MT8516"]
E = OrderedDict([
    ("CONFIG_LTO_CLANG_THIN", "build policy: device kernel built ThinLTO while official GKI baseline uses FullLTO; decision pending"),
])
REMOVED_E = OrderedDict([
    ("CONFIG_LTO_CLANG_FULL", "=y in official GKI, off here: ABI policy, restored only if full-LTO parity is required"),
    ("CONFIG_TRIM_UNUSED_KSYMS", "=y in official GKI, off here: keeps every EXPORT_SYMBOL (root cause of 7,916 extra)"),
    ("CONFIG_UNUSED_KSYMS_WHITELIST", "official whitelist disappears with TRIM; ABI policy item"),
])


def d_symbols():
    syms = {}
    for s in D_CLK:
        syms[f"CONFIG_COMMON_CLK_{s}"] = "sibling SoC clock driver, default y only because ARCH_MEDIATEK; no MT6785 DT node"
    for s in D_PIN:
        syms[f"CONFIG_PINCTRL_{s}"] = "sibling SoC pinctrl driver, default y only because ARCH_MEDIATEK; no MT6785 DT node"
    return syms


def synergy(sym, rev):
    """Evidence string for a C item using reverse select edges."""
    up = rev.get(sym, [])
    if not up:
        return "no upstream select"
    return "; ".join(f"{src} ({loc}:{ln})" for src, loc, ln in up[:4])


def main():
    rows = []
    with open(DIFF_TSV) as f:
        header = f.readline().rstrip("\n").split("\t")
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 5:
                continue
            rows.append(dict(zip(header, parts)))

    rev = defaultdict(list)
    with open(EDGES) as f:
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 4:
                continue
            src, dst, loc, ln = parts[0], parts[1], parts[2], parts[3]
            rev[dst].append((src, loc, ln))

    dmap = d_symbols()
    mapping = {}
    for k in A:
        mapping[k] = ("A", A[k])
    for k in B:
        mapping[k] = ("B", B[k])
    for k in C:
        mapping[k] = ("C", C[k] + (f" [reverse select: {synergy(k, rev)}]" if synergy(k, rev) != "no upstream select" else ""))
    for k, r in dmap.items():
        mapping[k] = ("D", r)
    for k in E:
        mapping[k] = ("E", E[k])
    for k in REMOVED_E:
        mapping[k] = ("E", REMOVED_E[k])

    delta = [r for r in rows if r["eff_status"] != "same"]
    unknown = [r["config"] for r in delta if r["config"] not in mapping]
    extra_map = [k for k in mapping if k not in {r["config"] for r in delta}]

    cls = defaultdict(list)
    with open(f"{LOG}/config_classes.tsv", "w") as f:
        f.write("config\teff_status\tvalue\tclass\treason\n")
        for r in sorted(delta, key=lambda x: x["config"]):
            c, why = mapping.get(r["config"], ("?", "UNMAPPED"))
            cls[c].append(r["config"])
            f.write(f"{r['config']}\t{r['eff_status']}\t{r['new_value']}\t{c}\t{why}\n")

    lines = []
    w = lines.append
    w("config delta classification (begonia vs artifacts/dist_full.config)")
    w(f"effective deltas: {len(delta)} (added={sum(1 for r in delta if r['eff_status']=='added')}, "
      f"removed={sum(1 for r in delta if r['eff_status']=='removed')}, "
      f"changed={sum(1 for r in delta if r['eff_status']=='changed')})")
    w("")
    for c in "ABCDE":
        w(f"{c}: {len(cls[c])}")
    w("")
    for c in "ABCDE":
        w(f"-- {c} ({len(cls[c])}) --")
        for s in cls[c]:
            w(f"   {s}")
        w("")
    if unknown:
        w(f"!! UNMAPPED: {unknown}")
    if extra_map:
        w(f"!! mapped but not in delta: {extra_map}")
    with open(f"{LOG}/config_class_summary.txt", "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))

    # reverse-select evidence for the 45 (D + MOORE/V2/PM_DOMAINS/INFRACFG)
    forty_five = [k for k in cls["D"]] + ["CONFIG_PINCTRL_MTK_MOORE", "CONFIG_PINCTRL_MTK_V2",
                                          "CONFIG_MTK_SCPSYS_PM_DOMAINS", "CONFIG_MTK_INFRACFG"]
    ev = ["reverse-select evidence for the 45 carried-in items (source of each edge)",
          "edge format: <symbol>  <- selected by  <source> (file:line)", ""]
    for k in sorted(set(forty_five)):
        ups = rev.get(k, [])
        if not ups:
            # D siblings are default-y, no select edge: show their default rule instead
            ev.append(f"{k}  <- (no select) default y under ARCH_MEDIATEK && ARM64")
        else:
            ev.append(f"{k}  <- {', '.join(f'{s} ({l}:{n})' for s, l, n in ups)}")
    with open(f"{LOG}/select_chain_45.txt", "w") as f:
        f.write("\n".join(ev) + "\n")

    # proposal: 35 D lines, inserted after the existing auditable not-set block
    d_lines = [f"# CONFIG_{k[7:]} is not set" for k in sorted(cls["D"])]
    with open(f"{LOG}/proposed_D_notset_lines.txt", "w") as f:
        f.write("\n".join(d_lines) + "\n")

    with open(DEFCONFIG) as f:
        old = f.read().splitlines()
    anchor = "# CONFIG_COMMON_CLK_MT6779 is not set"
    try:
        idx = old.index(anchor) + 1
    except ValueError:
        idx = len(old)
    block = ["", "# --- Sibling SoC clock/pinctrl drivers (class D, provably unused) ---",
             "# Only reachable via ARCH_MEDIATEK's default y; no MT6785 DT node in",
             "# arch/arm64/boot/dts/mediatek/. Pinned off so the fragment stays intentional."] + d_lines
    new = old[:idx] + block + old[idx:]
    diff = list(difflib.unified_diff(old, new,
                                     fromfile="a/sources/gki/common/arch/arm64/configs/begonia_gki_defconfig",
                                     tofile="b/sources/gki/common/arch/arm64/configs/begonia_gki_defconfig",
                                     lineterm=""))
    os.makedirs("docs/_parts", exist_ok=True)
    with open("docs/_parts/proposal_p2_cfg_defconfig.patch.txt", "w") as f:
        f.write("# Proposal only - NOT applied to the source tree.\n"
                "# Adds 35 class-D 'is not set' lines; everything else stays untouched.\n"
                "# Apply with: patch -p1 < docs/_parts/proposal_p2_cfg_defconfig.patch.txt\n\n")
        f.write("\n".join(diff) + "\n")
    print(f"\nproposal: {len(d_lines)} D lines, patch written to docs/_parts/proposal_p2_cfg_defconfig.patch.txt")


if __name__ == "__main__":
    main()
