#!/usr/bin/env python3
"""supplier_audit.py - P3-C.4.5 normalized supplier audit for Begonia (MT6785, 5.15).

v2 refactor over the P3-C.3 heuristic audit.  Changes:
  * consumer vs provider roles and node kinds (device / bus / MFD subdevice /
    regulator rail / generic provider / early-declared provider);
  * compatible lists, fallback compatibles and the DT compat normalizer mapping;
  * CLK_OF_DECLARE / IRQCHIP_DECLARE / TIMER_OF_DECLARE / OF_DECLARE and early
    platform providers are recognised separately from platform_driver matches;
  * MFD children, regulator rails, fixed-clock/syscon/simple-bus providers are
    not reported as missing drivers;
  * Kconfig `select` closure is applied on top of the .config enabled set;
  * disabled nodes are separated from active ones;
  * raw-DT issues are re-evaluated on the normalized view (compat layer);
  * probe-log evidence is attached;
  * every reference gets a verdict: CONFIRMED_BLOCKER / LIKELY_BLOCKER /
    STATIC_WARNING / EXPECTED_UNBOUND / NOT_APPLICABLE / UNKNOWN (+ OK when no
    issue remains), and the top-20 actionable items are emitted.

Usage:
  python3 scripts/supplier_audit.py --dtb /path/to/retained/fdt_live.bin \
      --config /path/to/dist/.config \
      --kernel sources/gki/common --log /path/to/retained/console-ramoops.bin \
      --out-json docs/parts/p3c4_supplier_audit.json \
      --out-csv docs/parts/p3c4_supplier_audit.csv
"""
import argparse, csv, json, os, re, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from fdt_probe import parse_fdt, walk, dec_str, dec_u32s  # noqa: E402

# Compat strings the in-kernel DT compat layer adds/normalizes at boot.
NORM = {
    "mediatek,mt6359-pmic": ["mediatek,mt6359"],
    "mediatek,ufshci": ["mediatek,mt8183-ufshci"],
    "mediatek,ufs_mphy": ["mediatek,mt8183-ufsphy"],
    "mediatek,mt6359regulator": ["mediatek,mt6359-regulator"],
}
GENERIC_PROVIDERS = {
    "fixed-clock", "syscon", "simple-bus", "simple-mfd", "interrupt-controller",
    "clock-controller", "arm,psci", "arm,psci-1.0", "arm,psci-0.2",
    "arm,cortex-a15-gic", "arm,gic-400", "arm,cortex-a7-timer", "arm,armv8-timer",
}
DMA_NORM = "mediatek,mt6577-uart-dma"

P0_PAT = re.compile(r"ufshci|ufs_mphy|serial|dma-controller|pinctrl|pwrap|mt6359|mt6358|rtc|pmic|infracfg|topckgen|apmixed|fixed-clock|clk26m|interrupt-controller|intpol-controller|gic|timer|hpet|watchdog|cpu|psci|\bcci\b|dram|spmi")
P1_PAT = re.compile(r"mmc|msdc|i2c|spi|thermal|charger|efuse|nvmem|regulator|pmu|xhci|typec")
P2_PAT = re.compile(r"usb|mtu3|tphy|extcon|disp|dsi|dpi|mmsys|ddp|larb|audio|sound|i2s|cam|isp|camsv|seninf|venc|vdec|jpeg|mdla|apu|mali|gpu|drm|wifi|wlan|bluetooth|mipi|hdmi|sensor|nfc|vibrator|led")

BOOT_CLASSES = ("pinctrl", "regulator", "clock", "interrupt", "dma", "phy")
EARLY_KINDS = ("clk_of_declare", "irqchip_declare", "timer_declare", "of_declare", "early_platform")
SEVERITY = {
    "CONFIRMED_BLOCKER": 6, "LIKELY_BLOCKER": 5, "STATIC_WARNING": 4,
    "UNKNOWN": 3, "EXPECTED_UNBOUND": 2, "NOT_APPLICABLE": 1, "OK": 0,
}
DECL_RE = {
    "clk_of_declare": re.compile(r"CLK_OF_DECLARE(?:_DRIVER)?\s*\(\s*\w+\s*,\s*\"([^\"]+)\""),
    "irqchip_declare": re.compile(r"IRQCHIP_DECLARE\s*\(\s*\w+\s*,\s*\"([^\"]+)\""),
    "timer_declare": re.compile(r"TIMER_OF_DECLARE\s*\(\s*\w+\s*,\s*\"([^\"]+)\""),
    "of_declare": re.compile(r"OF_DECLARE(?:_1)?\s*\(\s*\w+\s*,\s*\"([^\"]+)\""),
}


def u32s(raw):
    v = dec_u32s(raw)
    return v if v is not None else []


def strings(raw):
    if raw is None:
        return []
    try:
        return [x.decode("utf-8", "replace") for x in raw.split(b"\0") if x]
    except Exception:
        return []


def config_cells(node, prop, default):
    if node is None:
        return default
    raw = node.props.get(prop)
    if raw is None:
        return default
    v = u32s(raw)
    return v[0] if v else default


def parse_makefile(path):
    """Return {objbase: set(config symbols)} for one Makefile (+ composites)."""
    try:
        txt = open(path, "r", errors="replace").read().replace("\\\n", " ")
    except Exception:
        return {}
    direct, comp, compcfg = {}, {}, {}
    for line in txt.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        m = re.match(r"obj-\$\((\w+)\)\s*\+?[:]?=\s*(.*)", line)
        if m:
            cfg, objs = m.group(1), m.group(2)
            for tok in objs.split():
                if tok.endswith(".o") and "/" not in tok:
                    direct.setdefault(tok[:-2], set()).add(cfg)
            continue
        m = re.match(r"obj-y\s*\+?[:]?=\s*(.*)", line)
        if m:
            for tok in m.group(1).split():
                if tok.endswith(".o") and "/" not in tok:
                    direct.setdefault(tok[:-2], set()).add("y")
            continue
        m = re.match(r"([A-Za-z0-9_.-]+)-(?:y|objs)\s*[:+]?=\s*(.*)", line)
        if m:
            base = m.group(1)
            for tok in m.group(2).split():
                if tok.endswith(".o") and "/" not in tok:
                    comp.setdefault(base, set()).add(tok[:-2])
            continue
        m = re.match(r"([A-Za-z0-9_.-]+)-\$\((\w+)\)\s*\+?[:]?=\s*(.*)", line)
        if m:
            base, cfg = m.group(1), m.group(2)
            for tok in m.group(3).split():
                if tok.endswith(".o") and "/" not in tok:
                    compcfg.setdefault(tok[:-2], set()).add(cfg)
    # expand composite objects one or more levels
    changed = True
    while changed:
        changed = False
        for base, subs in comp.items():
            syms = direct.get(base)
            if not syms:
                continue
            for s in subs:
                before = len(direct.get(s, ()))
                direct.setdefault(s, set()).update(syms)
                if len(direct[s]) != before:
                    changed = True
        for sub, cfgs in compcfg.items():
            for c in cfgs:
                direct.setdefault(sub, set()).add(c)
    return direct


def build_driver_index(kernel):
    """compat -> list of {file, syms, kind}

    Compat strings are taken only from real match tables (struct of_device_id
    initialisers) and early-declaration macros -- not from arbitrary strings
    that merely appear in a .c file (comments, error messages, ...), which
    otherwise attributes unrelated drivers to a compatible.
    """
    idx = {}
    roots = [os.path.join(kernel, d) for d in ("drivers", "sound", "net", "fs", "arch/arm64")]
    mkmap = {}
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dp, dn, fn in os.walk(root):
            mk = os.path.join(dp, "Makefile")
            if os.path.isfile(mk):
                cur = parse_makefile(mk)
                if cur:
                    mkmap[dp] = cur
    table_re = re.compile(r"(?:const\s+)?struct\s+of_device_id[^;{]*\{(.*?)\}\s*;", re.S)
    compat_re = re.compile(r"compatible\s*=\s*\"([^\"]+)\"")
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dp, dn, fn in os.walk(root):
            for f in fn:
                if not f.endswith(".c"):
                    continue
                p = os.path.join(dp, f)
                try:
                    with open(p, "r", errors="replace") as fh:
                        txt = fh.read()
                except Exception:
                    continue
                syms = mkmap.get(dp, {}).get(f[:-2], set())
                symlist = sorted(("y" if s == "y" else (s if s.startswith("CONFIG_") else "CONFIG_" + s)) for s in syms)
                early = {}
                for kind, rx in DECL_RE.items():
                    for c in rx.findall(txt):
                        early.setdefault(c, kind)
                compat_set = set(early)
                for tbl in table_re.finditer(txt):
                    for c in compat_re.findall(tbl.group(1)):
                        compat_set.add(c)
                rel = os.path.relpath(p, kernel)
                for c in compat_set:
                    if "," not in c and c not in GENERIC_PROVIDERS:
                        continue
                    kind = early.get(c) or "platform_driver"
                    idx.setdefault(c, []).append({"file": rel, "syms": symlist, "kind": kind})
    return idx


def scan_mfd_cells(kernel):
    cells = set()
    mfd = os.path.join(kernel, "drivers", "mfd")
    if os.path.isdir(mfd):
        for f in os.listdir(mfd):
            if not f.endswith(".c"):
                continue
            try:
                txt = open(os.path.join(mfd, f), "r", errors="replace").read()
            except Exception:
                continue
            for c in re.findall(r"of_compatible\s*=\s*\"([^\"]+)\"", txt):
                cells.add(c)
    return cells


def build_select_map(kernel):
    """selector symbol -> set(selected symbols) from Kconfig files."""
    sel = {}
    skip = {".git", "out", ".repo", "prebuilts", "tools", "Documentation"}
    for dp, dn, fn in os.walk(kernel):
        dn[:] = [d for d in dn if d not in skip]
        for f in fn:
            if f != "Kconfig" and not f.startswith("Kconfig."):
                continue
            try:
                lines = open(os.path.join(dp, f), "r", errors="replace").read().splitlines()
            except Exception:
                continue
            cur = None
            for line in lines:
                m = re.match(r"^\s*(?:menu)?config\s+(\w+)", line)
                if m:
                    cur = m.group(1)
                    continue
                m = re.match(r"^\s*select\s+(\w+)", line)
                if m and cur:
                    sel.setdefault(cur, set()).add(m.group(1))
    return sel


def parse_config(path):
    en, mod = set(), set()
    if not path or not os.path.isfile(path):
        return en, mod
    with open(path, "r", errors="replace") as f:
        for line in f:
            line = line.strip()
            if line.startswith("CONFIG_") and line.endswith("=y"):
                en.add(line[:-2])
            elif line.startswith("CONFIG_") and line.endswith("=m"):
                mod.add(line[:-2])
    return en, mod


def expand_select(en, mod, sel):
    enabled = set(en) | set(mod)
    changed = True
    while changed:
        changed = False
        for s in list(enabled):
            for t in sel.get(s, ()):
                if t not in enabled:
                    enabled.add(t)
                    changed = True
    return enabled


def load_log(path):
    try:
        return open(path, "rb").read()
    except Exception:
        return b""


def log_probe_status(logtxt, unit_name):
    """Reverse-check a DT node name against the pstore console log.

    Kernel probe-message forms use the unit address first
    (``11002000.serial`` for DT node ``serial@11002000``), so try both the
    literal node name and ``addr.base`` / ``base`` candidates.  The v12.1
    pstore log carries ECC corruption, so only short well-known phrasings
    are matched and an unknown result is reported as "unknown".
    """
    if not logtxt or not unit_name:
        return "unknown"
    if isinstance(logtxt, bytes):
        logtxt = logtxt.decode("latin-1", "replace")
    cands = [unit_name]
    if "@" in unit_name:
        base, addr = unit_name.split("@", 1)
        addr2 = addr[2:] if addr.lower().startswith("0x") else addr
        for a in (addr, addr2):
            if a:
                cands.append(a + "." + base)
        cands.append(base)
    result = "unknown"
    lines = logtxt.splitlines()
    for cand in cands:
        u = re.escape(cand)
        if re.search(r"probe of " + u + r" returned -", logtxt) or re.search(r"probe of " + u + r" failed", logtxt) \
                or re.search(u + r"[^\n]{0,160}probe failed", logtxt):
            return "failed"
        if re.search(r"probe of " + u + r" returned 0", logtxt) or re.search(u + r"[^\n]{0,160}returned 0", logtxt):
            result = "ok"
        elif result == "unknown" and (re.search(r"probe of " + u, logtxt) or re.search(u + r"[^\n]{0,120}probe", logtxt)):
            result = "attempted"
        # Node path printed by diag code (e.g. "U04 host probe enter /ufshci@11270000")
        # followed by a failure line a few lines later that no longer names the node.
        for i, line in enumerate(lines):
            if cand not in line:
                continue
            window = "\n".join(lines[i:i + 6])
            if re.search(r"probe failed|probe of [^\n]{0,80}failed|failed with error|returned -", window):
                return "failed"
            if re.search(r"probe_of ret=0|probe_of ok|probe enter|returned 0", window) and result == "unknown":
                result = "attempted" if "probe enter" in window else "ok"
    return result


def priority_of(text):
    if "usb_c_pinctrl" in text:
        return "P2"
    if P0_PAT.search(text):
        return "P0"
    if P1_PAT.search(text):
        return "P1"
    if P2_PAT.search(text):
        return "P2"
    return "P3"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dtb", default=None, help="real retained live FDT; auto-resolved and SHA256-checked when omitted")
    ap.add_argument("--config", default="")
    ap.add_argument("--kernel", default="sources/gki/common")
    ap.add_argument("--log", default="")
    ap.add_argument("--out-json", default="docs/parts/p3c4_supplier_audit.json")
    ap.add_argument("--out-csv", default="docs/parts/p3c4_supplier_audit.csv")
    args = ap.parse_args()

    if not args.dtb:
        import subprocess
        probe = subprocess.run([os.path.join(HERE, "resolve_retained_fdt.sh")], text=True, capture_output=True)
        if probe.returncode:
            print(probe.stderr.strip() or "BLOCKED: retained live FDT unavailable")
            return probe.returncode if probe.returncode == 77 else 77
        args.dtb = probe.stdout.strip()
    with open(args.dtb, "rb") as f:
        dtb_data = f.read()
    parsed = parse_fdt(dtb_data)
    root = parsed["root"]
    nodes = walk(root, [])
    by_ph = {}
    for n in nodes:
        for pk in ("phandle", "linux,phandle"):
            v = u32s(n.props.get(pk))
            if v:
                by_ph[v[0]] = n
                break

    en_cfg, mod_cfg = parse_config(args.config)
    print("building driver index ...")
    t0 = time.time()
    drv_idx = build_driver_index(args.kernel)
    select_map = build_select_map(args.kernel)
    enabled_all = expand_select(en_cfg, mod_cfg, select_map)
    mfd_cells = scan_mfd_cells(args.kernel)
    logtxt = load_log(args.log).decode("utf-8", "replace")
    print("driver index: %d compat strings, select symbols %d, enabled+selected %d, mfd cells %d (%.1fs)"
          % (len(drv_idx), len(select_map), len(enabled_all), len(mfd_cells), time.time() - t0))

    def own_compat(node):
        return strings(node.props.get("compatible"))

    def status_of(node):
        st = strings(node.props.get("status"))
        return st[0] if st else "okay"

    def effective_compat(node):
        cur = node
        while cur is not None:
            c = own_compat(cur)
            if c:
                return c, cur
            cur = cur.parent
        return [], node

    def is_rail(node):
        p = node.parent
        if p is None:
            return False
        pc = own_compat(p)
        return p.name in ("mt6359regulator", "regulators") or any("regulator" in x for x in pc)

    def mfd_parent(node):
        p = node.parent
        if p is None:
            return False
        return any(c in mfd_cells for c in own_compat(node)) or any(c in mfd_cells for c in own_compat(p))

    def is_bus(node):
        c = own_compat(node)
        if any(x in ("simple-bus", "simple-mfd") for x in c):
            return True
        if node.children and not own_compat(node) and "reg" not in node.props:
            if any(own_compat(ch) for ch in node.children):
                return True
        return False

    def driver_for(compat_list, normalized):
        res, seen = [], set()
        for c in compat_list:
            cand = [c]
            if normalized:
                cand = NORM.get(c, []) + [c]
            for cc in cand:
                for d in drv_idx.get(cc, []):
                    key = (cc, d["file"], tuple(d["syms"]), d["kind"])
                    if key in seen:
                        continue
                    seen.add(key)
                    res.append((cc, d))
        return res

    def cfg_state_of(syms):
        if not syms:
            return "unknown"
        if "y" in syms:
            return "enabled"
        if any(s in enabled_all for s in syms):
            return "enabled"
        return "disabled"

    def node_kind(node):
        if node is None:
            return "missing"
        if is_rail(node):
            return "regulator_rail"
        if mfd_parent(node):
            return "mfd_subdevice"
        if is_bus(node):
            return "bus"
        cl, _ = effective_compat(node)
        if any(x in ("fixed-clock", "syscon", "simple-bus", "simple-mfd") for x in cl):
            return "generic_provider"
        drv = driver_for(cl, True)
        if drv and all(d["kind"] in EARLY_KINDS for _, d in drv):
            return "early_provider"
        if own_compat(node):
            return "device"
        return "container"

    entries = []

    def add(consumer, cls, prop, phandle, provider, args_cells, cells_prop, cells_expected):
        entries.append({
            "id": len(entries) + 1,
            "class": cls,
            "consumer_node": consumer,
            "provider_node": provider,
            "property": prop,
            "phandle": phandle,
            "args_cells": args_cells,
            "cells_prop": cells_prop,
            "cells_expected": cells_expected,
        })

    def cells_expected_of(provider, prop, default):
        return config_cells(provider, prop, default)

    for n in nodes:
        spec_defs = {
            "clocks": ("clock", "#clock-cells", 1),
            "resets": ("reset", "#reset-cells", 1),
            "power-domains": ("power_domain", "#power-domain-cells", 1),
            "phys": ("phy", "#phy-cells", 0),
            "dmas": ("dma", "#dma-cells", 1),
            "iommus": ("iommu", "#iommu-cells", 1),
            "interconnects": ("interconnect", "#interconnect-cells", 1),
            "mboxes": ("mailbox", "#mbox-cells", 1),
        }
        for prop, (cls, cprop, cdef) in spec_defs.items():
            raw = n.props.get(prop)
            if raw is None:
                continue
            vals = u32s(raw)
            i, visited = 0, 0
            while i < len(vals) and visited < 4096:
                visited += 1
                ph = vals[i]
                i += 1
                prov = by_ph.get(ph)
                ncells = cells_expected_of(prov, cprop, cdef) if prov is not None else cdef
                args_cells = vals[i:i + ncells]
                i += ncells
                add(n, cls, prop, ph, prov, args_cells, cprop, ncells)
        for pk in sorted(n.props):
            if re.match(r"pinctrl-\d+$", pk):
                for ph in u32s(n.props[pk]):
                    add(n, "pinctrl", pk, ph, by_ph.get(ph), [], "#pinctrl-cells", 0)
        for pk in sorted(n.props):
            if pk.endswith("-gpios") or pk in ("gpio", "gpios"):
                vals = u32s(n.props[pk])
                i, visited = 0, 0
                while i < len(vals) and visited < 4096:
                    visited += 1
                    ph = vals[i]
                    i += 1
                    prov = by_ph.get(ph)
                    ncells = config_cells(prov, "#gpio-cells", 2)
                    a = vals[i:i + ncells]
                    i += ncells
                    add(n, "gpio", pk, ph, prov, a, "#gpio-cells", ncells)
        for pk in sorted(n.props):
            if pk == "nvmem-cells":
                for ph in u32s(n.props[pk]):
                    add(n, "nvmem", pk, ph, by_ph.get(ph), [], "#nvmem-cells", 0)
        for pk in sorted(n.props):
            if pk.endswith("-supply"):
                for ph in u32s(n.props[pk])[:1]:
                    add(n, "regulator", pk, ph, by_ph.get(ph), [], "#supply-cells", 0)
        if "interrupts" in n.props:
            # Resolve the interrupt parent per DT semantics: start from the
            # node's own interrupt-parent (if any) or its parent; the first
            # candidate that is itself an interrupt controller
            # (#interrupt-cells) wins, otherwise follow the candidate's own
            # interrupt-parent / parent.  This matters for PMIC sub-devices:
            # mt-pmic has no interrupt-parent of its own and its parent
            # mt6359-pmic IS an irqchip, so the PMIC irqchip is the provider
            # (the mt6359-pmic node's own interrupt-parent only describes the
            # PMIC's line to its upstream controller).
            prov = None
            cand = None
            if "interrupt-parent" in n.props:
                v = u32s(n.props.get("interrupt-parent"))
                if v:
                    cand = by_ph.get(v[0])
            else:
                cand = n.parent
            guard = 0
            while cand is not None and prov is None and guard < 24:
                guard += 1
                if "#interrupt-cells" in cand.props:
                    prov = cand
                    break
                if "interrupt-parent" in cand.props:
                    v = u32s(cand.props.get("interrupt-parent"))
                    cand = by_ph.get(v[0]) if v else cand.parent
                else:
                    cand = cand.parent
            if prov is None:
                prov = n.parent or root
            ip = 0
            for pk in ("phandle", "linux,phandle"):
                v = u32s(prov.props.get(pk))
                if v:
                    ip = v[0]
                    break
            ncells = config_cells(prov, "#interrupt-cells", 3)
            vals = u32s(n.props["interrupts"])
            cnt = len(vals) // ncells if ncells else 0
            for k in range(cnt):
                add(n, "interrupt", "interrupts", ip, prov, vals[k * ncells:(k + 1) * ncells], "#interrupt-cells", ncells)
        if "interrupts-extended" in n.props:
            vals = u32s(n.props["interrupts-extended"])
            i, visited = 0, 0
            while i < len(vals) and visited < 4096:
                visited += 1
                ph = vals[i]
                i += 1
                prov = by_ph.get(ph)
                ncells = config_cells(prov, "#interrupt-cells", 3)
                a = vals[i:i + ncells]
                i += ncells
                add(n, "interrupt", "interrupts-extended", ph, prov, a, "#interrupt-cells", ncells)
        for pk in sorted(n.props):
            if "syscon" in pk and pk not in ("compatible",):
                for ph in u32s(n.props[pk]):
                    prov = by_ph.get(ph)
                    if prov is not None:
                        add(n, "syscon", pk, ph, prov, [], "#syscon-cells", 0)

    def pick_driver(drv):
        """Pick the most plausible match: early decl first, then a real
        platform_driver table, preferring an enabled config among ties."""
        if not drv:
            return None

        def rank(item):
            cc, d = item
            k = d["kind"]
            kr = 0 if k in EARLY_KINDS else (1 if k == "platform_driver" else 2)
            cfg = cfg_state_of(d["syms"])
            cr = 0 if cfg == "enabled" else (1 if cfg == "unknown" else 2)
            return (kr, cr, d["file"])

        cc, d = sorted(drv, key=rank)[0]
        return d, cfg_state_of(d["syms"])

    def driver_cfg_brief(drv):
        picked = pick_driver(drv)
        if not picked:
            return "", "unknown"
        d, cfg = picked
        return d["file"], cfg

    # --- evaluate every reference ---
    for e in entries:
        c = e["consumer_node"]
        p = e["provider_node"]
        pcl = own_compat(c)
        cdrv_raw = driver_for(pcl, False)
        cdrv_norm = driver_for(pcl, True)
        cfile, ccfg = driver_cfg_brief(cdrv_norm)
        pcl_eff, _ = effective_compat(p) if p is not None else ([], None)
        pdrv_raw = driver_for(pcl_eff, False) if p is not None else []
        pdrv_norm = driver_for(pcl_eff, True) if p is not None else []
        pfile, pcfg = driver_cfg_brief(pdrv_norm)
        ppicked = pick_driver(pdrv_norm)
        pkind_drv = ppicked[0]["kind"] if ppicked else ""
        psyms = ",".join(ppicked[0]["syms"]) if ppicked else ""
        pkind = node_kind(p) if p is not None else "missing"
        ckind = node_kind(c)
        cells_check = e["class"] not in ("pinctrl", "regulator", "syscon")
        has_cells = (p is not None and e["cells_prop"] in p.props) if cells_check else True
        cells_ok = (not cells_check) or (p is not None and len(e["args_cells"]) == e["cells_expected"])
        consumer_status = status_of(c)
        provider_status = status_of(p) if p is not None else "missing"
        logst = log_probe_status(logtxt, c.name)
        priority = priority_of((c.path or "") + " " + " ".join(pcl) + " " + (c.name or ""))
        self_ref = (p is not None and p is c)

        issues_raw = []
        resolved = []
        if p is None:
            issues_raw.append("provider_missing")
        else:
            if provider_status not in ("okay", "ok"):
                issues_raw.append("provider_status_" + provider_status)
            if not pdrv_norm:
                issues_raw.append("no_5.15_driver_matches_provider_compat")
            elif pdrv_norm and pcfg == "disabled":
                issues_raw.append("provider_driver_config_disabled")
            if cells_check and not has_cells:
                issues_raw.append("provider_missing_%s" % e["cells_prop"])
            if not cells_ok and has_cells:
                issues_raw.append("specifier_cells_mismatch")
            if e["class"] == "dma" and "dma-requests" not in p.props:
                issues_raw.append("legacy_dma_requests_missing")
        # consumer-side driver only for nodes that actually are device nodes
        consumer_needs_driver = bool(pcl) and ckind not in ("bus", "regulator_rail", "mfd_subdevice")
        if consumer_needs_driver:
            if not cdrv_raw and not cdrv_norm:
                issues_raw.append("no_5.15_driver_matches_consumer_compat")
            elif cdrv_norm and ccfg == "disabled":
                issues_raw.append("consumer_driver_config_disabled")
        if consumer_status not in ("okay", "ok"):
            issues_raw.append("consumer_status_" + consumer_status)

        # --- normalization view ---
        rem = [i for i in issues_raw]
        # compat strings added by the in-kernel DT compat layer resolve missing driver matches
        if p is not None:
            if not pdrv_raw and pdrv_norm:
                for i in ("no_5.15_driver_matches_provider_compat",):
                    if i in rem:
                        rem.remove(i)
                        resolved.append("provider_compat_append")
            if pkind in ("regulator_rail", "mfd_subdevice", "container", "bus") and "no_5.15_driver_matches_provider_compat" in rem:
                rem.remove("no_5.15_driver_matches_provider_compat")
                resolved.append("provider_handled_by_parent")
            if pkind == "early_provider" and "no_5.15_driver_matches_provider_compat" in rem:
                rem.remove("no_5.15_driver_matches_provider_compat")
                resolved.append("early_declared_provider")
            if pkind in ("generic_provider", "bus") and "provider_driver_config_disabled" in rem:
                rem.remove("provider_driver_config_disabled")
                resolved.append("generic_provider")
            if "provider_missing_#phy-cells" in rem and p is not None and "mediatek,ufs_mphy" in pcl_eff:
                rem.remove("provider_missing_#phy-cells")
                resolved.append("dt_compat_ufs_phy_cells")
            if "legacy_dma_requests_missing" in rem and any(c2 == DMA_NORM for c2 in pcl_eff):
                rem.remove("legacy_dma_requests_missing")
                resolved.append("dt_compat_uart_dma_requests")
        if consumer_needs_driver and cdrv_norm and not cdrv_raw:
            if "no_5.15_driver_matches_consumer_compat" in rem:
                rem.remove("no_5.15_driver_matches_consumer_compat")
                resolved.append("consumer_compat_append")
        if consumer_status not in ("okay", "ok"):
            if "consumer_status_" + consumer_status in rem:
                rem.remove("consumer_status_" + consumer_status)
                resolved.append("consumer_disabled")
        if self_ref:
            # a node consuming its own provider (e.g. the GIC node's own
            # interrupt specifier) is an internal reference, not a dependency
            rem = []
            resolved.append("self_reference")

        boot = e["class"] in BOOT_CLASSES and (priority == "P0" or priority == "P1")
        kind = "device"
        if self_ref:
            verdict, why = "NOT_APPLICABLE", ["self_reference"] + resolved
        elif consumer_status not in ("okay", "ok"):
            verdict, why = "NOT_APPLICABLE", ["consumer_disabled"]
        elif p is not None and provider_status not in ("okay", "ok"):
            verdict, why = "NOT_APPLICABLE", ["provider_disabled"]
        elif not rem:
            verdict, why = "OK", (resolved if resolved else ["no_issues"])
        elif logst == "failed":
            verdict, why = "CONFIRMED_BLOCKER", ["probe_log_failed"] + rem
        elif "provider_missing" in rem:
            verdict, why = ("CONFIRMED_BLOCKER" if boot else "LIKELY_BLOCKER"), ["provider_missing"]
        elif "provider_driver_config_disabled" in rem:
            verdict, why = ("LIKELY_BLOCKER" if priority in ("P0", "P1") else "STATIC_WARNING"), ["provider_driver_config_disabled"]
        elif "consumer_driver_config_disabled" in rem:
            verdict, why = ("LIKELY_BLOCKER" if priority in ("P0", "P1") else "STATIC_WARNING"), ["consumer_driver_config_disabled"]
        elif any(i.startswith("provider_missing_") or i == "specifier_cells_mismatch" for i in rem):
            verdict, why = "LIKELY_BLOCKER", ["cells"] + rem
        elif "no_5.15_driver_matches_provider_compat" in rem:
            if pkind in ("bus", "container"):
                verdict, why = "EXPECTED_UNBOUND", ["provider_container"] + rem
            elif priority in ("P0", "P1") or boot:
                verdict, why = "LIKELY_BLOCKER", rem
            elif pkind in ("generic_provider", "early_provider"):
                verdict, why = "EXPECTED_UNBOUND", ["provider_kind_" + pkind] + rem
            else:
                verdict, why = "STATIC_WARNING", rem
        elif "no_5.15_driver_matches_consumer_compat" in rem:
            if ckind in ("bus", "container", "regulator_rail", "mfd_subdevice"):
                verdict, why = "EXPECTED_UNBOUND", ["consumer_kind_" + ckind] + rem
            elif priority in ("P0", "P1") or boot:
                verdict, why = "LIKELY_BLOCKER", rem
            else:
                verdict, why = "STATIC_WARNING", rem
        elif "legacy_dma_requests_missing" in rem:
            verdict, why = ("LIKELY_BLOCKER" if priority == "P0" else "STATIC_WARNING"), rem
        else:
            verdict, why = "UNKNOWN", rem

        rec = {
            "id": e["id"],
            "priority": priority,
            "class": e["class"],
            "consumer_path": c.path,
            "consumer_compatible": "|".join(pcl),
            "consumer_kind": ckind,
            "consumer_status": consumer_status,
            "consumer_driver": cfile,
            "consumer_config_state": ccfg,
            "property": e["property"],
            "phandle": e["phandle"],
            "provider_path": p.path if p is not None else None,
            "provider_compatible": "|".join(pcl_eff),
            "provider_kind": pkind,
            "provider_status": provider_status,
            "provider_driver": pfile,
            "provider_driver_kind": pkind_drv,
            "provider_config": psyms,
            "provider_config_state": pcfg,
            "cells": " ".join("0x%x" % x for x in e["args_cells"]),
            "issues_raw": issues_raw,
            "issues": rem,
            "resolved_by_dt_compat": resolved,
            "log_probe_status": logst,
            "verdict": verdict,
            "verdict_reasons": why,
        }
        e["rec"] = rec

    # flatten the per-reference records
    recs = [e["rec"] for e in entries]

    by_class, open_issues, verdict_counts, priority_counts, priority_verdict = {}, {}, {}, {}, {}
    for r in recs:
        by_class.setdefault(r["class"], {"refs": 0, "issues": 0, "resolved_by_dt_compat": 0})
        by_class[r["class"]]["refs"] += 1
        if r["issues"]:
            by_class[r["class"]]["issues"] += 1
        if r["resolved_by_dt_compat"]:
            by_class[r["class"]]["resolved_by_dt_compat"] += 1
        for it in r["issues"]:
            open_issues[it] = open_issues.get(it, 0) + 1
        verdict_counts[r["verdict"]] = verdict_counts.get(r["verdict"], 0) + 1
        priority_counts[r["priority"]] = priority_counts.get(r["priority"], 0) + 1
        pv = priority_verdict.setdefault(r["priority"], {})
        pv[r["verdict"]] = pv.get(r["verdict"], 0) + 1

    # Top20: one row per consumer node (a node may repeat across properties /
    # pinctrl states / providers; count the references instead of duplicating).
    PORD = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}
    groups = {}
    for r in recs:
        if r["verdict"] not in ("CONFIRMED_BLOCKER", "LIKELY_BLOCKER"):
            continue
        g = groups.get(r["consumer_path"])
        if g is None:
            g = groups[r["consumer_path"]] = {
                "verdict": r["verdict"], "priority": r["priority"],
                "consumer_path": r["consumer_path"], "consumer_compatible": r["consumer_compatible"],
                "consumer_kind": r["consumer_kind"], "consumer_driver": r["consumer_driver"],
                "consumer_config_state": r["consumer_config_state"],
                "issues": [], "reasons": [], "providers": [], "classes": [], "properties": [],
                "refs": 0, "log_probe_status": r["log_probe_status"],
            }
        if SEVERITY[r["verdict"]] > SEVERITY[g["verdict"]]:
            g["verdict"] = r["verdict"]
        if PORD[r["priority"]] < PORD[g["priority"]]:
            g["priority"] = r["priority"]
        g["refs"] += 1
        if r["log_probe_status"] == "failed":
            g["log_probe_status"] = "failed"
        elif r["log_probe_status"] == "attempted" and g["log_probe_status"] == "unknown":
            g["log_probe_status"] = "attempted"
        for x in r.get("issues") or []:
            if x not in g["issues"]:
                g["issues"].append(x)
        for x in r.get("verdict_reasons") or []:
            if x not in g["reasons"]:
                g["reasons"].append(x)
        if r.get("class") and r["class"] not in g["classes"]:
            g["classes"].append(r["class"])
        if r["provider_path"] and len(g["providers"]) < 4:
            item = {"path": r["provider_path"], "compatible": r["provider_compatible"]}
            if item not in g["providers"]:
                g["providers"].append(item)
        if r["property"] and len(g["properties"]) < 3 and r["property"] not in g["properties"]:
            g["properties"].append(r["property"])
    gl = sorted(groups.values(),
                key=lambda g: (-SEVERITY[g["verdict"]], PORD[g["priority"]], -g["refs"], g["consumer_path"]))
    top20 = []
    for i, g in enumerate(gl[:20], 1):
        g["rank"] = i
        top20.append(g)

    doc = {
        "schema": "p3c4-supplier-audit-v2",
        "task": "P3-C.4.5 supplier audit refactor (Begonia/MT6785, 5.15)",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "sources": {
            "dtb": args.dtb, "config": args.config, "kernel": args.kernel, "log": args.log,
            "dtb_bytes": len(dtb_data), "dtb_totalsize": parsed["totalsize"],
            "config_enabled_symbols": len(en_cfg),
            "config_enabled_after_select_closure": len(enabled_all),
            "driver_index_compat_strings": len(drv_idx),
            "kconfig_select_symbols": len(select_map),
            "mfd_cells": len(mfd_cells),
        },
        "summary": {
            "supplier_refs": len(recs),
            "by_class": by_class,
            "by_issue_after_norm": open_issues,
            "priority_counts": priority_counts,
            "verdict_counts": verdict_counts,
            "priority_x_verdict": priority_verdict,
            "refs_with_issues_raw": sum(1 for r in recs if r["issues_raw"]),
            "refs_with_issues_after_norm": sum(1 for r in recs if r["issues"]),
            "refs_resolved_by_dt_compat": sum(1 for r in recs if r["resolved_by_dt_compat"]),
            "consumer_kinds": _count(r["consumer_kind"] for r in recs),
            "provider_kinds": _count(r["provider_kind"] for r in recs),
            "consumers": len({r["consumer_path"] for r in recs}),
            "providers": len({r["provider_path"] for r in recs if r["provider_path"]}),
        },
        "top20": top20,
        "entries": recs,
    }
    os.makedirs(os.path.dirname(args.out_json) or ".", exist_ok=True)
    with open(args.out_json, "w", encoding="utf-8") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    cols = ["id", "priority", "verdict", "class", "consumer_path", "consumer_compatible", "consumer_kind",
            "provider_path", "provider_compatible", "provider_kind", "provider_status", "provider_driver",
            "provider_driver_kind", "provider_config", "provider_config_state", "consumer_config_state",
            "cells", "issues_raw", "issues", "resolved_by_dt_compat", "verdict_reasons", "log_probe_status"]
    with open(args.out_csv, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for r in recs:
            row = dict(r)
            for k in ("issues_raw", "issues", "resolved_by_dt_compat", "verdict_reasons"):
                row[k] = ";".join(row[k])
            w.writerow(row)
    print("refs=%d verdicts=%s" % (len(recs), verdict_counts))
    print("raw_issues=%s" % _count(i for r in recs for i in r["issues_raw"]))
    print("issues_after_norm=%s" % open_issues)
    print("TOP20:")
    for t in top20:
        print(" #%d %s %s refs=%d %s | %s | log=%s | drivers=%s" % (
            t["rank"], t["verdict"], t["priority"], t["refs"], t["consumer_path"],
            ",".join(t["issues"]), t["log_probe_status"],
            t["consumer_driver"] or "unknown"))
    print("wrote", args.out_json, args.out_csv)


def _count(it):
    out = {}
    for x in it:
        out[x] = out.get(x, 0) + 1
    return out


if __name__ == "__main__":
    sys.exit(main())
