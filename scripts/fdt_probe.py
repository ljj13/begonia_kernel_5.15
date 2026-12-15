#!/usr/bin/env python3
"""fdt_probe.py - read-only FDT / Android DTBO inspector without libfdt.

Modes
-----
  --dtb FILE --summary          node counts, key nodes, memory/chosen/reserved-memory,
                                __symbols__/__fixups__ inventory
  --dtb A --dtb B --diff        node-path and property differences (A = reference)
  --dtbo FILE [--list]          Android dt_table_header / dt_table_entry inventory
  --dtb FILE --dtbo FILE --fixups [--entry N]
                                check that every __fixups__ label of the overlay
                                resolves in the main DTB's __symbols__
  --dtb FILE --dump PATH        dump every property of one node (e.g. /chosen)

Exit codes: 0 = ok, 1 = argument/parse error, 2 = fixups unresolved (--fixups).
No file is ever written except the optional --json report.
"""

import argparse
import json
import struct
import sys

FDT_MAGIC = 0xD00DFEED
FDT_BEGIN_NODE = 1
FDT_END_NODE = 2
FDT_PROP = 3
FDT_NOP = 4
FDT_END = 9

DTBO_MAGIC = 0xD7B7AB1E


# --------------------------------------------------------------------------- FDT
class Node:
    __slots__ = ("name", "props", "children", "parent")

    def __init__(self, name, parent):
        self.name = name
        self.props = {}
        self.children = []
        self.parent = parent

    @property
    def path(self):
        parts = []
        n = self
        while n is not None and n.parent is not None:
            parts.append(n.name)
            n = n.parent
        return "/" + "/".join(reversed(parts))


def parse_fdt(data):
    if len(data) < 40:
        raise ValueError("file too small for an FDT header")
    (magic, totalsize, off_struct, off_strings, off_rsv, version, last_comp,
     boot_cpuid, size_strings, size_struct) = struct.unpack_from(">10I", data, 0)
    if magic != FDT_MAGIC:
        raise ValueError("bad FDT magic 0x%08x (expected 0x%08x)" % (magic, FDT_MAGIC))
    if totalsize > len(data):
        raise ValueError("FDT totalsize %d > file size %d" % (totalsize, len(data)))
    strings = data[off_strings:off_strings + size_strings]

    def sget(off):
        end = strings.index(b"\0", off)
        return strings[off:end].decode("utf-8", "replace")

    root = Node("", None)
    stack = [root]
    p = off_struct
    while True:
        if p + 4 > totalsize:
            raise ValueError("struct block overruns totalsize at %d" % p)
        tok = struct.unpack_from(">I", data, p)[0]
        p += 4
        if tok == FDT_BEGIN_NODE:
            end = data.index(b"\0", p)
            name = data[p:end].decode("utf-8", "replace")
            p = (end + 1 + 3) & ~3
            n = Node(name, stack[-1])
            stack[-1].children.append(n)
            stack.append(n)
        elif tok == FDT_END_NODE:
            if len(stack) == 1:
                raise ValueError("unbalanced FDT_END_NODE")
            stack.pop()
        elif tok == FDT_PROP:
            ln, nameoff = struct.unpack_from(">II", data, p)
            p += 8
            if p + ln > totalsize:
                raise ValueError("property overruns totalsize")
            raw = bytes(data[p:p + ln])
            p = (p + ln + 3) & ~3
            stack[-1].props[sget(nameoff)] = raw
        elif tok == FDT_NOP:
            continue
        elif tok == FDT_END:
            break
        else:
            raise ValueError("unknown FDT token 0x%x at %d" % (tok, p - 4))
    return {
        "header": {
            "magic": "0x%08x" % magic,
            "totalsize": totalsize,
            "off_dt_struct": off_struct,
            "off_dt_strings": off_strings,
            "off_mem_rsvmap": off_rsv,
            "version": version,
            "last_comp_version": last_comp,
            "boot_cpuid_phys": boot_cpuid,
            "size_dt_strings": size_strings,
            "size_dt_struct": size_struct,
        },
        "root": root,
        "file_size": len(data),
        "totalsize": totalsize,
        "eof_padding": len(data) - totalsize,
    }


def walk(node, out):
    out.append(node)
    for c in node.children:
        walk(c, out)
    return out


def find(node, path):
    if path in ("/", ""):
        return node
    cur = node
    for part in path.strip("/").split("/"):
        nxt = None
        for c in cur.children:
            if c.name == part:
                nxt = c
                break
        if nxt is None:
            return None
        cur = nxt
    return cur


# ------------------------------------------------------------------- decoding
def dec_str(raw):
    if raw.endswith(b"\0"):
        parts = raw.split(b"\0")[:-1]
        try:
            return "\0".join(p.decode("utf-8") for p in parts)
        except UnicodeDecodeError:
            return None
    return None


def dec_u32s(raw):
    if raw and len(raw) % 4 == 0:
        return list(struct.unpack(">%dI" % (len(raw) // 4), raw))
    return None


def fmt_prop(raw):
    s = dec_str(raw)
    if s is not None:
        return repr(s)
    u = dec_u32s(raw)
    if u is not None:
        return "[" + " ".join("0x%x" % v for v in u) + "]"
    return raw.hex()


def cells_of(node, which):
    if node is None:
        return 2
    for key in (which,):
        if key in node.props:
            u = dec_u32s(node.props[key])
            if u:
                return u[0]
    return 2


def dec_reg(node):
    raw = node.props.get("reg")
    if raw is None:
        return []
    u = dec_u32s(raw)
    if not u:
        return []
    ac = cells_of(node.parent, "#address-cells")
    sc = cells_of(node.parent, "#size-cells")
    out = []
    i = 0
    while i + ac + sc <= len(u):
        addr = 0
        for k in range(ac):
            addr = (addr << 32) | u[i + k]
        size = 0
        for k in range(sc):
            size = (size << 32) | u[i + ac + k]
        out.append([addr, size])
        i += ac + sc
    return out


def has_compat(node, needle):
    raw = node.props.get("compatible")
    if raw is None:
        return False
    s = dec_str(raw) or ""
    return needle in s


# ------------------------------------------------------------------- summary
KEY_COMPAT_PREFIXES = (
    "arm,psci", "arm,gic", "arm,armv8-timer", "arm,cortex-a", "arm,armv7-timer",
    "mediatek,mt6577-uart", "mediatek,mt6785-mmc", "mediatek,mt8183-ufshci",
    "mediatek,mt8183-ufsphy", "mediatek,usb", "mediatek,mtu3", "mediatek,xhci",
    "mediatek,mtk-pmic", "mediatek,mt6359", "mediatek,mt6360",
    "simple-bus", "syscon",
)


def collect_key_nodes(nodes):
    out = []
    for n in nodes:
        raw = n.props.get("compatible")
        if raw is None:
            continue
        s = dec_str(raw) or ""
        for pfx in KEY_COMPAT_PREFIXES:
            if pfx in s:
                out.append({
                    "path": n.path,
                    "compatible": s,
                    "status": (dec_str(n.props.get("status", b"")) or "okay(absent)"),
                    "reg": dec_reg(n),
                })
                break
    return out


def summary(fdt):
    nodes = walk(fdt["root"], [])
    root = fdt["root"]
    mem = []
    for n in nodes:
        if n.name.startswith("memory@") or n.name == "memory":
            mem.append({"path": n.path, "device_type": dec_str(n.props.get("device_type", b"")),
                        "reg": dec_reg(n)})
    chosen = find(root, "/chosen")
    resv = find(root, "/reserved-memory")
    symbols = find(root, "/__symbols__")
    fixups = find(root, "/__fixups__")
    cpus = find(root, "/cpus")
    gic = [n.path for n in nodes if has_compat(n, "arm,gic-v3") or has_compat(n, "arm,gic-400")
           or has_compat(n, "arm,cortex-a15-gic") or has_compat(n, "arm,gic")]
    serial = [n.path for n in nodes if "serial" in n.name or "uart" in n.name]
    return {
        "file_size": fdt["file_size"],
        "totalsize": fdt["totalsize"],
        "eof_padding": fdt["eof_padding"],
        "node_count": len(nodes),
        "prop_count": sum(len(n.props) for n in nodes),
        "root": {
            "model": dec_str(root.props.get("model", b"")),
            "compatible": dec_str(root.props.get("compatible", b"")),
            "#address-cells": dec_u32s(root.props.get("#address-cells", b"")),
            "#size-cells": dec_u32s(root.props.get("#size-cells", b"")),
            "top_level_children": [c.name for c in root.children],
        },
        "memory": mem,
        "chosen": None if chosen is None else {k: fmt_prop(v) for k, v in chosen.props.items()},
        "reserved_memory": None if resv is None else [c.name for c in resv.children],
        "psci": [n.path for n in nodes if has_compat(n, "arm,psci")],
        "cpus": None if cpus is None else {
            "path": cpus.path,
            "cpu_nodes": [c.name for c in cpus.children if c.name.startswith("cpu@")],
            "enable_method": dec_str(cpus.props.get("enable-method", b"")),
        },
        "timer": [n.path for n in nodes if has_compat(n, "arm,armv8-timer")],
        "interrupt_controllers": gic,
        "serial": serial,
        "mmc": [n.path for n in nodes if "mmc" in (dec_str(n.props.get("compatible", b"")) or "")],
        "ufs": [n.path for n in nodes if "ufs" in (dec_str(n.props.get("compatible", b"")) or "").lower()],
        "usb": [n.path for n in nodes if "usb" in (dec_str(n.props.get("compatible", b"")) or "").lower()],
        "symbols_count": 0 if symbols is None else len(symbols.props),
        "symbols_labels": [] if symbols is None else sorted(symbols.props.keys()),
        "fixups_labels": [] if fixups is None else sorted(fixups.props.keys()),
        "fixups_count": 0 if fixups is None else len(fixups.props),
        "key_nodes": collect_key_nodes(nodes),
    }


def print_summary(s):
    print("FDT totalsize=%d file_size=%d padding=%d nodes=%d props=%d"
          % (s["totalsize"], s["file_size"], s["eof_padding"], s["node_count"], s["prop_count"]))
    print("root.model          = %r" % s["root"]["model"])
    print("root.compatible     = %r" % s["root"]["compatible"])
    print("root.#address-cells = %s" % s["root"]["#address-cells"])
    print("root.#size-cells    = %s" % s["root"]["#size-cells"])
    print("root.children       = %s" % ", ".join(s["root"]["top_level_children"]))
    print("memory nodes        = %s" % json.dumps(s["memory"]))
    print("psci                = %s" % s["psci"])
    print("cpus                = %s" % json.dumps(s["cpus"]))
    print("timer               = %s" % s["timer"])
    print("interrupt ctrl      = %s" % s["interrupt_controllers"])
    print("serial              = %s" % s["serial"])
    print("mmc                 = %s" % s["mmc"])
    print("ufs                 = %s" % s["ufs"])
    print("usb                 = %s" % s["usb"])
    print("chosen              = %s" % (json.dumps(s["chosen"], ensure_ascii=False) if s["chosen"] else None))
    print("reserved-memory(%d)  = %s" % (len(s["reserved_memory"] or []), s["reserved_memory"]))
    print("__symbols__         = %d" % s["symbols_count"])
    print("__fixups__          = %d" % s["fixups_count"])
    print("key nodes:")
    for k in s["key_nodes"]:
        print("  %-52s %-42s status=%-10s reg=%s"
              % (k["path"], k["compatible"].replace("\0", "|"), k["status"], k["reg"][:2]))


# ---------------------------------------------------------------------- diff
WATCHED = ("model", "compatible", "reg", "status", "bootargs", "stdout-path",
           "linux,initrd-start", "linux,initrd-end", "kaslr-seed",
           "device_type", "method", "psci-conduit")


def diff(ref, other):
    a_nodes = {n.path: n for n in walk(ref["root"], [])}
    b_nodes = {n.path: n for n in walk(other["root"], [])}
    only_a = sorted(set(a_nodes) - set(b_nodes))
    only_b = sorted(set(b_nodes) - set(a_nodes))
    common = sorted(set(a_nodes) & set(b_nodes))
    prop_diffs = []
    for path in common:
        pa, pb = a_nodes[path].props, b_nodes[path].props
        for k in sorted(set(pa) | set(pb)):
            va = pa.get(k)
            vb = pb.get(k)
            if va == vb:
                continue
            if k in WATCHED:
                prop_diffs.append((path, k, None if va is None else fmt_prop(va),
                                   None if vb is None else fmt_prop(vb)))
    return {
        "node_count_ref": len(a_nodes),
        "node_count_other": len(b_nodes),
        "only_in_ref": only_a,
        "only_in_other": only_b,
        "watched_prop_diffs": prop_diffs,
    }


def print_diff(d):
    print("nodes: ref=%d other=%d" % (d["node_count_ref"], d["node_count_other"]))
    print("only in REF (%d):" % len(d["only_in_ref"]))
    for p in d["only_in_ref"]:
        print("  - %s" % p)
    print("only in OTHER (%d):" % len(d["only_in_other"]))
    for p in d["only_in_other"]:
        print("  + %s" % p)
    print("watched property diffs (%d):" % len(d["watched_prop_diffs"]))
    for path, k, va, vb in d["watched_prop_diffs"]:
        print("  %s:%s  REF=%s  OTHER=%s" % (path, k, va, vb))


# ---------------------------------------------------------------------- dtbo
def parse_dtbo(data):
    if len(data) < 32:
        raise ValueError("file too small for dt_table_header")
    magic, total_size, header_size, entry_size, entry_count, entries_off, page_size, version = \
        struct.unpack_from("<8I", data, 0)
    if magic != DTBO_MAGIC:
        raise ValueError("bad dtbo magic 0x%08x (expected 0x%08x)" % (magic, DTBO_MAGIC))
    entries = []
    for i in range(entry_count):
        base = entries_off + i * entry_size
        dt_size, dt_offset, dt_id, dt_rev = struct.unpack_from("<4I", data, base)
        custom = list(struct.unpack_from("<4I", data, base + 16))
        blob = None
        if dt_offset + dt_size <= len(data):
            cand = data[dt_offset:dt_offset + dt_size]
            if len(cand) >= 4 and struct.unpack_from(">I", cand, 0)[0] == FDT_MAGIC:
                blob = cand
        if blob is None:
            alt = page_size + dt_offset
            if alt + dt_size <= len(data):
                cand = data[alt:alt + dt_size]
                if len(cand) >= 4 and struct.unpack_from(">I", cand, 0)[0] == FDT_MAGIC:
                    blob = cand
        entries.append({
            "index": i,
            "dt_size": dt_size,
            "dt_offset": dt_offset,
            "id": dt_id,
            "rev": dt_rev,
            "custom": custom,
            "blob": blob,
        })
    return {
        "magic": "0x%08x" % magic,
        "total_size": total_size,
        "header_size": header_size,
        "dt_entry_size": entry_size,
        "dt_entry_count": entry_count,
        "dt_entries_offset": entries_off,
        "page_size": page_size,
        "version": version,
        "file_size": len(data),
        "entries": entries,
    }


def print_dtbo(dtbo):
    print("dtbo magic=%s total=%d file=%d entry_size=%d count=%d entries_off=%d page=%d ver=%d"
          % (dtbo["magic"], dtbo["total_size"], dtbo["file_size"], dtbo["dt_entry_size"],
             dtbo["dt_entry_count"], dtbo["dt_entries_offset"], dtbo["page_size"], dtbo["version"]))
    for e in dtbo["entries"]:
        print("  entry %d: size=%d off=%d id=0x%08x rev=0x%08x parsed=%s"
              % (e["index"], e["dt_size"], e["dt_offset"], e["id"], e["rev"],
                 "yes" if e["blob"] else "NO"))


def fixup_report(main_fdt, overlay_blob):
    ov = parse_fdt(overlay_blob)
    ov_nodes = walk(ov["root"], [])
    fixups = find(ov["root"], "/__fixups__")
    main_syms = find(main_fdt["root"], "/__symbols__")
    syms = set(main_syms.props.keys()) if main_syms else set()
    labels = sorted(fixups.props.keys()) if fixups else []
    resolved, missing = [], []
    for lab in labels:
        raw = fixups.props[lab]
        s = dec_str(raw) or ""
        (resolved if lab in syms else missing).append((lab, s))
    frags = [n for n in ov_nodes if n.name.startswith("fragment@")]
    return {
        "overlay_nodes": len(ov_nodes),
        "overlay_fragments": len(frags),
        "fragments_with_target_path": sum(1 for n in frags if "target-path" in n.props),
        "main_symbols_count": len(syms),
        "fixup_labels": len(labels),
        "resolved": resolved,
        "missing": missing,
    }


def print_fixups(r):
    print("overlay nodes=%d fragments=%d (target-path=%d)"
          % (r["overlay_nodes"], r["overlay_fragments"], r["fragments_with_target_path"]))
    print("main __symbols__ = %d ; overlay __fixups__ labels = %d"
          % (r["main_symbols_count"], r["fixup_labels"]))
    print("resolved = %d" % len(r["resolved"]))
    print("MISSING  = %d" % len(r["missing"]))
    for lab, val in r["missing"]:
        print("  MISSING %-28s %s" % (lab, val))


# ---------------------------------------------------------------------- main
def load(path):
    with open(path, "rb") as f:
        return f.read()


def main(argv):
    ap = argparse.ArgumentParser(description="read-only FDT/DTBO probe")
    ap.add_argument("--dtb", action="append", default=[], metavar="FILE")
    ap.add_argument("--dtbo", metavar="FILE")
    ap.add_argument("--summary", action="store_true")
    ap.add_argument("--diff", action="store_true")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--fixups", action="store_true")
    ap.add_argument("--entry", type=int, default=0)
    ap.add_argument("--dump", metavar="PATH")
    ap.add_argument("--json", metavar="OUT")
    args = ap.parse_args(argv)

    report = {}
    rc = 0

    if args.dtbo and (args.list or not args.dtb):
        dtbo = parse_dtbo(load(args.dtbo))
        print_dtbo(dtbo)
        report["dtbo"] = {k: v for k, v in dtbo.items() if k != "entries"}
        report["dtbo"]["entries"] = [{k: v for k, v in e.items() if k != "blob"} for e in dtbo["entries"]]

    if args.dtb and args.summary:
        for path in args.dtb:
            fdt = parse_fdt(load(path))
            print("== summary %s ==" % path)
            s = summary(fdt)
            print_summary(s)
            report.setdefault("summaries", {})[path] = s
            print()

    if args.dtb and args.diff:
        if len(args.dtb) != 2:
            ap.error("--diff needs exactly two --dtb arguments (REF OTHER)")
        ref = parse_fdt(load(args.dtb[0]))
        oth = parse_fdt(load(args.dtb[1]))
        print("== diff %s (REF) vs %s (OTHER) ==" % (args.dtb[0], args.dtb[1]))
        d = diff(ref, oth)
        print_diff(d)
        report["diff"] = d

    if args.dtb and args.dump:
        fdt = parse_fdt(load(args.dtb[0]))
        n = find(fdt["root"], args.dump)
        if n is None:
            print("node %s not found" % args.dump)
            return 1
        print("== dump %s ==" % n.path)
        for k in sorted(n.props):
            print("  %-28s = %s" % (k, fmt_prop(n.props[k])))
        report["dump"] = {"path": n.path,
                          "props": {k: fmt_prop(v) for k, v in n.props.items()}}

    if args.dtb and args.dtbo and args.fixups:
        main_fdt = parse_fdt(load(args.dtb[0]))
        dtbo = parse_dtbo(load(args.dtbo))
        if args.entry >= len(dtbo["entries"]):
            print("entry %d out of range (%d entries)" % (args.entry, len(dtbo["entries"])))
            return 1
        blob = dtbo["entries"][args.entry]["blob"]
        if not blob:
            print("entry %d could not be extracted as FDT" % args.entry)
            return 1
        print("== fixups: main=%s entry=%d of %s ==" % (args.dtb[0], args.entry, args.dtbo))
        r = fixup_report(main_fdt, blob)
        print_fixups(r)
        report["fixups"] = r
        if r["missing"]:
            rc = 2

    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(report, f, indent=1, ensure_ascii=False)
        print("\n[json] written to %s" % args.json)
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
