#!/usr/bin/env python3
"""supplier_audit.py - P3-C.3 full platform supplier audit for Begonia (MT6785).

Reads the live vendor FDT, the Kernel .config and the 5.15 driver tree, resolves
every supplier reference (clocks, resets, power-domains, phys, dmas, interrupts,
pinctrl, iommus, interconnects, gpio, mbox, nvmem, regulators/supplies, syscon)
and evaluates 10 checks per reference.  Emits JSON + CSV + a short summary.

Usage:
  python3 scripts/supplier_audit.py --dtb logs/p3c3_fdt_live_now.bin \
      --config artifacts/dist_p3c3_v12_diag_.../.config \
      --kernel sources/gki/common --out-json docs/parts/p3c3_supplier_audit.json \
      --out-csv docs/parts/p3c3_supplier_audit.csv
"""
import argparse, csv, json, os, re, struct, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from fdt_probe import parse_fdt, walk, dec_str, dec_u32s  # noqa: E402

NORM = {
    "mediatek,mt6359-pmic": ["mediatek,mt6359"],
    "mediatek,ufshci": ["mediatek,mt8183-ufshci"],
    "mediatek,ufs_mphy": ["mediatek,mt8183-ufsphy"],
    "mediatek,mt6359regulator": ["mediatek,mt6359-regulator"],
}

P0_PAT = re.compile(r"ufshci|ufs_mphy|serial|dma-controller|pinctrl|pwrap|mt6359|mt6358|rtc|pmic|infracfg|topckgen|apmixed|fixed-clock|clk26m|interrupt-controller|intpol-controller|gic|timer|hpet|watchdog|cpu|psci|cci|dram|spmi|syscon")
P1_PAT = re.compile(r"mmc|msdc|i2c|spi|thermal|charger|efuse|nvmem|regulator|pmu|xhci|typec")
P2_PAT = re.compile(r"usb|mtu3|tphy|extcon|disp|dsi|dpi|mmsys|ddp|larb|audio|sound|i2s|cam|isp|camsv|seninf|venc|vdec|jpeg|mdla|apu|mali|gpu|drm|wifi|wlan|bluetooth|mipi|hdmi|sensor|nfc|vibrator|led")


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


def build_driver_index(kernel):
    """compat -> list of (driver_file, config_symbols)"""
    idx = {}
    roots = [os.path.join(kernel, d) for d in ("drivers", "sound", "net", "fs")]
    mkmap = {}
    # Makefile symbol map: dir -> {objbasename: [configs]}
    for root in roots:
        if not os.path.isdir(root):
            continue
        for dp, dn, fn in os.walk(root):
            mk = os.path.join(dp, "Makefile")
            if os.path.isfile(mk):
                cur = {}
                try:
                    with open(mk, "r", errors="replace") as f:
                        for line in f:
                            line = line.split("#")[0].strip()
                            m = re.match(r"obj-\$\((\w+)\)\s*\+?=\s*(.*)", line)
                            if m:
                                cfg = [m.group(1)]
                            else:
                                m = re.match(r"obj-y\s*\+?=\s*(.*)", line)
                                if not m:
                                    continue
                                cfg = [""]
                            for tok in m.group(2).split():
                                if tok.endswith(".o"):
                                    cur.setdefault(tok[:-2], []).extend(cfg)
                except Exception:
                    pass
                if cur:
                    mkmap[dp] = cur
    # Capture all compatible-like quoted strings: covers of_device_id tables,
    # CLK_OF_DECLARE_DRIVER(), IRQCHIP_DECLARE(), OF_DECLARE() etc.
    comp_re = re.compile(r'"([A-Za-z0-9][A-Za-z0-9,._+-]*)"')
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
                cfgs = mkmap.get(dp, {}).get(f[:-2], [])
                syms = []
                for c in cfgs:
                    if c == "":
                        syms.append("y")
                    elif c.startswith("CONFIG_"):
                        syms.append(c)
                    else:
                        syms.append("CONFIG_" + c)
                rel = os.path.relpath(p, kernel)
                for c in comp_re.findall(txt):
                    idx.setdefault(c, []).append((rel, syms))
    return idx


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


def load_log(path):
    try:
        with open(path, "rb") as f:
            data = f.read()
        return data
    except Exception:
        return b""


def log_probe_status(log, node_path, unit_name):
    """best-effort probe status from a pstore text log"""
    if not log or not unit_name:
        return "unknown"
    try:
        txt = log.decode("utf-8", "replace")
    except Exception:
        return "unknown"
    u = re.escape(unit_name)
    if re.search(u + r".{0,80}returned 0", txt) or re.search(r"probe of " + u + r" returned 0", txt):
        return "ok"
    if re.search(u + r".{0,80}failed", txt) or re.search(u + r".{0,80}returned -", txt):
        return "failed"
    if re.search(r"probe of " + u, txt):
        return "attempted"
    return "unknown"


def priority_of(text):
    if P0_PAT.search(text):
        return "P0"
    if P1_PAT.search(text):
        return "P1"
    if P2_PAT.search(text):
        return "P2"
    return "P3"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dtb", default="logs/p3c3_fdt_live_now.bin")
    ap.add_argument("--config", default="")
    ap.add_argument("--kernel", default="sources/gki/common")
    ap.add_argument("--log", default="logs/p3c2/console-ramoops-v10.bin")
    ap.add_argument("--out-json", default="docs/parts/p3c3_supplier_audit.json")
    ap.add_argument("--out-csv", default="docs/parts/p3c3_supplier_audit.csv")
    args = ap.parse_args()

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
    log = load_log(args.log)
    print("building driver index ...")
    t0 = time.time()
    drv_idx = build_driver_index(args.kernel)
    print("driver index: %d compat strings (%.1fs)" % (len(drv_idx), time.time() - t0))

    def effective_compat(node):
        cur = node
        while cur is not None:
            c = strings(cur.props.get("compatible"))
            if c:
                return c, cur
            cur = cur.parent
        return [], node

    def driver_for(compat_list):
        res = []
        for c in compat_list:
            cand = [c] + NORM.get(c, [])
            for cc in cand:
                for (f, syms) in drv_idx.get(cc, []):
                    res.append((cc, f, syms))
        return res

    def find_driver(node):
        cl, own = effective_compat(node)
        drv = driver_for(cl)
        if not drv:
            # also try every string individually and raw
            drv = []
        cfg_state = "unknown"
        for (cc, f, syms) in drv:
            if any(s in en_cfg for s in syms) or "y" in syms:
                cfg_state = "enabled"
                break
            if any(s in mod_cfg for s in syms):
                cfg_state = "module"
                break
            if syms:
                cfg_state = "disabled"
        return cl, drv, cfg_state

    def status_of(node):
        st = strings(node.props.get("status"))
        if not st:
            return "okay"
        return st[0]

    entries = []

    def add(consumer, cls, prop, phandle, provider, args_cells, cells_prop, cells_expected, ref_note=""):
        prov_path = provider.path if provider is not None else None
        prov_exist = provider is not None
        prov_status = status_of(provider) if provider is not None else "missing"
        cl, drv, cfg_state = find_driver(provider) if provider is not None else ([], [], "unknown")
        pcl, pdrv, pcfg = find_driver(consumer)
        c_cfg_state = "unknown"
        for (cc, f, syms) in pdrv:
            if any(s in en_cfg for s in syms) or "y" in syms:
                c_cfg_state = "enabled"
                break
            if any(s in mod_cfg for s in syms):
                c_cfg_state = "module"
                break
            if syms:
                c_cfg_state = "disabled"
        cells_check = cls not in ("pinctrl", "regulator", "syscon")
        has_cells = (provider is not None and cells_prop in provider.props) if cells_check else True
        norm_needed = any(c in NORM for c in cl) if cl else False
        ctxt = (consumer.path or "") + " " + " ".join(cl) + " " + (consumer.name or "")
        prio = priority_of(ctxt)
        checks = {
            "provider_node_exists": prov_exist,
            "provider_status_okay": prov_status in ("okay", "ok"),
            "provider_has_compatible": bool(cl),
            "provider_driver_in_tree": bool(drv),
            "provider_config_enabled": cfg_state == "enabled",
            "provider_cells_prop_present": has_cells,
            "specifier_cells_valid": True if not cells_check else (provider is not None and len(args_cells) == cells_expected),
            "consumer_driver_in_tree": bool(pdrv),
            "consumer_config_enabled": c_cfg_state == "enabled",
            "compat_normalization_needed": norm_needed or (cells_check and provider is not None and not has_cells),
        }
        issues = []
        if not prov_exist:
            issues.append("provider_missing")
        if prov_status not in ("okay", "ok"):
            issues.append("provider_status_%s" % prov_status)
        if not drv:
            issues.append("no_5.15_driver_matches_provider_compat")
        if drv and cfg_state == "disabled":
            issues.append("provider_driver_config_disabled")
        if cells_check and not has_cells:
            issues.append("provider_missing_%s" % cells_prop)
        if pdrv and c_cfg_state == "disabled":
            issues.append("consumer_driver_config_disabled")
        if not pdrv:
            issues.append("no_5.15_driver_matches_consumer_compat")
        if norm_needed:
            issues.append("legacy_compat_needed")
        if provider is not None and cls == "dma" and "dma-requests" not in provider.props:
            issues.append("legacy_dma_requests_missing")
        entries.append({
            "id": len(entries) + 1,
            "priority": prio,
            "class": cls,
            "consumer_path": consumer.path,
            "consumer_compatible": "|".join(pcl),
            "property": prop,
            "phandle": phandle,
            "provider_path": prov_path,
            "provider_compatible": "|".join(cl),
            "provider_status": prov_status,
            "driver_in_tree": bool(drv),
            "provider_driver": drv[0][1] if drv else "",
            "provider_config": ",".join(drv[0][2]) if drv else "",
            "provider_config_state": cfg_state,
            "consumer_config_state": c_cfg_state,
            "cells": " ".join("0x%x" % x for x in args_cells),
            "checks": checks,
            "issues": issues,
            "log_probe_status": log_probe_status(log, consumer.path, consumer.name),
        })

    def cells_expected_of(provider, prop, default):
        return config_cells(provider, prop, default)

    for n in nodes:
        # phandle-list properties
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
            i = 0
            while i < len(vals):
                ph = vals[i]
                i += 1
                prov = by_ph.get(ph)
                ncells = cells_expected_of(prov, cprop, cdef) if prov is not None else cdef
                args_cells = vals[i:i + ncells]
                i += ncells
                add(n, cls, prop, ph, prov, args_cells, cprop, ncells)
        # pinctrl-N
        for pk in sorted(n.props):
            if re.match(r"pinctrl-\d+$", pk):
                a = u32s(n.props[pk])
                for j, ph in enumerate(a):
                    prov = by_ph.get(ph)
                    add(n, "pinctrl", pk, ph, prov, [], "#pinctrl-cells", 0)
        # gpios
        for pk in sorted(n.props):
            if pk.endswith("-gpios") or pk in ("gpio", "gpios"):
                vals = u32s(n.props[pk])
                i = 0
                while i < len(vals):
                    ph = vals[i]
                    i += 1
                    prov = by_ph.get(ph)
                    ncells = config_cells(prov, "#gpio-cells", 2)
                    a = vals[i:i + ncells]
                    i += ncells
                    add(n, "gpio", pk, ph, prov, a, "#gpio-cells", ncells)
        # nvmem-cells
        for pk in sorted(n.props):
            if pk == "nvmem-cells":
                for ph in u32s(n.props[pk]):
                    prov = by_ph.get(ph)
                    add(n, "nvmem", pk, ph, prov, [], "#nvmem-cells", 0)
        # supplies
        for pk in sorted(n.props):
            if pk.endswith("-supply"):
                vals = u32s(n.props[pk])
                for ph in vals[:1]:
                    prov = by_ph.get(ph)
                    add(n, "regulator", pk, ph, prov, [], "#supply-cells", 0)
        # interrupts
        if "interrupts" in n.props:
            ip = None
            cur = n
            while cur is not None and ip is None:
                v = u32s(cur.props.get("interrupt-parent"))
                if v:
                    ip = v[0]
                cur = cur.parent
            prov = by_ph.get(ip) if ip else (n.parent or root)
            ncells = config_cells(prov, "#interrupt-cells", 3)
            vals = u32s(n.props["interrupts"])
            cnt = len(vals) // ncells if ncells else 0
            for k in range(cnt):
                add(n, "interrupt", "interrupts", ip or 0, prov, vals[k * ncells:(k + 1) * ncells], "#interrupt-cells", ncells)
        if "interrupts-extended" in n.props:
            vals = u32s(n.props["interrupts-extended"])
            i = 0
            while i < len(vals):
                ph = vals[i]
                i += 1
                prov = by_ph.get(ph)
                ncells = config_cells(prov, "#interrupt-cells", 3)
                a = vals[i:i + ncells]
                i += ncells
                add(n, "interrupt", "interrupts-extended", ph, prov, a, "#interrupt-cells", ncells)
        # syscon-style phandle properties
        for pk in sorted(n.props):
            if "syscon" in pk and pk not in ("compatible",):
                for ph in u32s(n.props[pk]):
                    prov = by_ph.get(ph)
                    if prov is not None:
                        add(n, "syscon", pk, ph, prov, [], "#syscon-cells", 0)

    # summary
    by_class = {}
    open_issues = {}
    for e in entries:
        by_class.setdefault(e["class"], {"refs": 0, "issues": 0})
        by_class[e["class"]]["refs"] += 1
        if e["issues"]:
            by_class[e["class"]]["issues"] += 1
        for it in e["issues"]:
            open_issues.setdefault(it, 0)
            open_issues[it] += 1
    doc = {
        "schema": "p3c3-supplier-audit-v1",
        "task": "P3-C.3.5 legacy vendor DT supplier audit (Begonia/MT6785, 5.15)",
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "sources": {
            "dtb": args.dtb,
            "config": args.config,
            "kernel": args.kernel,
            "log": args.log,
            "dtb_bytes": len(dtb_data),
            "dtb_totalsize": parsed["totalsize"],
            "config_enabled_symbols": len(en_cfg),
        },
        "summary": {
            "supplier_refs": len(entries),
            "by_class": by_class,
            "by_issue": open_issues,
            "priority_counts": {p: sum(1 for e in entries if e["priority"] == p) for p in ("P0", "P1", "P2", "P3")},
            "refs_with_issues": sum(1 for e in entries if e["issues"]),
        },
        "entries": entries,
    }
    os.makedirs(os.path.dirname(args.out_json), exist_ok=True)
    with open(args.out_json, "w") as f:
        json.dump(doc, f, ensure_ascii=False, indent=1)
    cols = ["id", "priority", "class", "consumer_path", "consumer_compatible", "property", "phandle",
            "provider_path", "provider_compatible", "provider_status", "driver_in_tree", "provider_driver",
            "provider_config", "provider_config_state", "consumer_config_state", "cells", "issues", "log_probe_status"]
    with open(args.out_csv, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        for e in entries:
            r = dict(e)
            r["issues"] = ";".join(r["issues"])
            w.writerow(r)
    print("refs=%d classes=%s issues=%s" % (len(entries), {k: v["refs"] for k, v in by_class.items()}, open_issues))
    print("wrote", args.out_json, args.out_csv)


if __name__ == "__main__":
    main()
