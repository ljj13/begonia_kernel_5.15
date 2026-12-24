#!/usr/bin/env python3
"""P3-C.24 regression: every begonia-owned proc callback must stay in
permanent kernel text.

The E3 experiment proved that fixing only btd_proc_open was not enough:
PID 1 later opened /proc/begonia_wakeup_diag and crashed in bwd_proc_open,
which still carried __init and had been freed from .init.text.

Checks:
  * source --tree ROOT: scan begonia-owned C files for `struct proc_ops`
    callbacks. Any callback defined in those files must not carry
    __init/__exit/__ref/__initdata/__initconst/__exitdata qualifiers or an
    explicit init/exit section attribute. btd_proc_open and bwd_proc_open must
    be present and qualified correctly; module init functions may keep __init.
  * dist/ELF: btd_proc_open, bwd_proc_open, btd_proc_ops, bwd_proc_ops (and
    begonia_mt6360_proc_open when built in) must be FUNC/OBJECT symbols in
    allocated non-init sections; FUNC sections executable; System.map agrees.
  * --selftest: gcc fixture positive and negative (init-section) ELF checks.
"""
import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_btd_lifecycle as base  # noqa: E402

REQUIRED_FUNCS = ("btd_proc_open", "bwd_proc_open")
REQUIRED_OBJECTS = ("btd_proc_ops", "bwd_proc_ops")
OPTIONAL_FUNCS = ("begonia_mt6360_proc_open",)
QUAL_RE = re.compile(r"\b(__init|__exit|__ref|__initdata|__initconst|__exitdata|__meminit|__memexit)\b")
SECTION_ATTR_RE = re.compile(r"__attribute__\s*\(\([^)]*section\s*\(\s*\"\.(init|exit)", re.I)


def _funcs_in(text):
    out = {}
    for m in re.finditer(r"^\s*(?:static\s+)?([^\n;{}=]*?)\b([A-Za-z_]\w*)\s*\([^;{]*\)\s*\{", text, re.M):
        out.setdefault(m.group(2), []).append(m.group(1).strip())
    return out


def scan_source_tree(tree: Path):
    errors = []
    files = {}
    for pat in ("drivers/power/supply/*begonia*.c", "drivers/input/touchscreen/*begonia*.c",
                "drivers/misc/mediatek/begonia/*.c", "drivers/usb/**/*begonia*.c"):
        for p in tree.glob(pat):
            files[str(p.relative_to(tree))] = p
    if not files:
        errors.append("source: no begonia-owned C files found under " + str(tree))
    callbacks = {}
    proc_ops = {}
    for rel, path in sorted(files.items()):
        text = path.read_text(encoding="utf-8", errors="replace")
        funcs = _funcs_in(text)
        for m in re.finditer(r"struct\s+proc_ops\s+([A-Za-z_]\w*)\s*=\s*\{(.*?)\};", text, re.S):
            body = m.group(2)
            for fm in re.finditer(r"\.(proc_\w+)\s*=\s*([A-Za-z_]\w*)", body):
                field, sym = fm.group(1), fm.group(2)
                cb = {"file": rel, "proc_ops": m.group(1), "field": field, "symbol": sym}
                if sym in funcs:
                    quals = " ".join(funcs[sym])
                    cb["quals"] = quals
                    if QUAL_RE.search(quals) or SECTION_ATTR_RE.search(quals):
                        errors.append(f"source: {rel}: {m.group(1)}.{field}={sym} carries init/exit qualifier: {quals}")
                    # recover explicit section attribute on the function line
                    dm = re.search(r"^[^\n]*\b" + re.escape(sym) + r"\s*\([^;{]*\)\s*\{[^\n]*", text, re.M)
                    if dm and SECTION_ATTR_RE.search(dm.group(0)):
                        errors.append(f"source: {rel}: {sym} placed in init/exit section by attribute")
                callbacks[sym] = cb
            proc_ops[m.group(1)] = rel
        # explicit required callback definitions
        for fn in REQUIRED_FUNCS + OPTIONAL_FUNCS:
            if fn in funcs:
                for quals in funcs[fn]:
                    if QUAL_RE.search(quals) or SECTION_ATTR_RE.search(quals):
                        errors.append(f"source: {rel}: required proc callback {fn} carries init/exit qualifier: {quals}")
    for fn in REQUIRED_FUNCS:
        if fn not in callbacks:
            errors.append(f"source: required proc callback {fn} not assigned by any begonia struct proc_ops")
    for obj in REQUIRED_OBJECTS:
        if obj not in proc_ops:
            errors.append(f"source: required object {obj} definition not found")
    if "bwd_proc_open" in callbacks and callbacks["bwd_proc_open"]["proc_ops"] != "bwd_proc_ops":
        errors.append(f"source: bwd_proc_open assigned in unexpected proc_ops {callbacks['bwd_proc_open']['proc_ops']}")
    if "btd_proc_open" in callbacks and callbacks["btd_proc_open"]["proc_ops"] != "btd_proc_ops":
        errors.append(f"source: btd_proc_open assigned in unexpected proc_ops {callbacks['btd_proc_open']['proc_ops']}")
    return {
        "tree": str(tree),
        "files_scanned": sorted(files),
        "proc_ops": proc_ops,
        "callbacks_defined_here": callbacks,
        "required_funcs": list(REQUIRED_FUNCS),
        "required_objects": list(REQUIRED_OBJECTS),
        "errors": errors,
        "verdict": "PASS" if not errors else "FAIL",
    }


def check_elf_generic(vmlinux: Path, mapfile: Path):
    errors = []
    readelf = shutil.which("readelf")
    if not readelf:
        return {"verdict": "ERROR", "errors": ["readelf not found"], "symbols": []}
    sec_out = subprocess.run([readelf, "-SW", str(vmlinux)], check=True, capture_output=True, text=True).stdout
    sym_out = subprocess.run([readelf, "-sW", str(vmlinux)], check=True, capture_output=True, text=True).stdout
    sections = base.parse_sections(sec_out)
    syms = base.parse_symbols(sym_out)
    if not sections or not syms:
        return {"verdict": "ERROR", "errors": ["ELF sections/symbols not parsed"], "symbols": []}
    by_name = {}
    for s in syms:
        by_name.setdefault(s["name"], []).append(s)
    map_syms = {}
    for line in mapfile.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) >= 3:
            try:
                addr = int(parts[0], 16)
            except ValueError:
                continue
            map_syms.setdefault(parts[2], []).append((addr, parts[1], line.strip()))
    init_ranges = [(sec["name"], sec["addr"], sec["addr"] + sec["size"]) for sec in sections.values()
                   if base.is_init_section(sec["name"]) and sec["size"] > 0]
    symbols = []
    names = list(REQUIRED_FUNCS) + list(REQUIRED_OBJECTS) + list(OPTIONAL_FUNCS)
    for name in names:
        entries = by_name.get(name, [])
        required = name in REQUIRED_FUNCS or name in REQUIRED_OBJECTS
        if not entries:
            if required:
                errors.append("ELF: required symbol missing: " + name)
            continue
        for s in entries:
            rec = {"name": name, "value_hex": hex(s["value"]), "size": s["size"], "type": s["type"], "bind": s["bind"]}
            if s["shndx"] in ("UND", "ABS", "COM"):
                errors.append(f"ELF: {name} has invalid section index {s['shndx']}")
                symbols.append(rec)
                continue
            sec = sections.get(int(s["shndx"])) if s["shndx"].isdigit() else None
            if not sec:
                errors.append(f"ELF: {name} section index {s['shndx']} not found")
                symbols.append(rec)
                continue
            rec.update({"section": sec["name"], "section_addr_hex": hex(sec["addr"]), "section_size_hex": hex(sec["size"]), "section_flags": sec["raw_flags"]})
            if base.is_init_section(sec["name"]):
                errors.append(f"ELF: {name} is in init/exit section {sec['name']} (value {hex(s['value'])})")
            if "A" not in sec["raw_flags"]:
                errors.append(f"ELF: {name} section {sec['name']} is not allocated (flags {sec['raw_flags']})")
            if s["type"] == "FUNC" and "X" not in sec["raw_flags"]:
                errors.append(f"ELF: {name} FUNC section {sec['name']} is not executable (flags {sec['raw_flags']})")
            if not (sec["addr"] <= s["value"] < sec["addr"] + max(sec["size"], 1)):
                errors.append(f"ELF: {name} value {hex(s['value'])} outside section {sec['name']}")
            if name in REQUIRED_FUNCS or name in REQUIRED_OBJECTS or name in OPTIONAL_FUNCS:
                ms = map_syms.get(name, [])
                if len(ms) != 1:
                    errors.append(f"System.map: expected exactly one {name}, found {len(ms)}")
                else:
                    maddr, mtype, _ = ms[0]
                    rec["system_map_addr_hex"] = hex(maddr)
                    rec["system_map_type"] = mtype
                    if maddr != s["value"]:
                        errors.append(f"System.map: {name} addr {hex(maddr)} != ELF {hex(s['value'])}")
                    want_lower = s["bind"] == "LOCAL"
                    if mtype.islower() != want_lower:
                        errors.append(f"System.map: {name} type {mtype} inconsistent with ELF bind {s['bind']}")
            symbols.append(rec)
    for name in REQUIRED_FUNCS:
        for addr, typ, raw in map_syms.get(name, []):
            for sn, lo, hi in init_ranges:
                if lo <= addr < hi:
                    errors.append(f"System.map: {name} addr {hex(addr)} falls inside {sn}")
    return {"vmlinux": str(vmlinux), "system_map": str(mapfile), "symbols": symbols,
            "init_sections_checked": sorted({sn for sn, _, _ in init_ranges}), "errors": errors,
            "verdict": "PASS" if not errors else "FAIL"}


def selftest():
    gcc = shutil.which("gcc")
    if not gcc:
        return {"verdict": "ERROR", "errors": ["gcc not found for selftest"]}
    src = r'''
#ifdef NEG_BTD
#define WH_BTD __attribute__((section(".init.text")))
#else
#define WH_BTD
#endif
#ifdef NEG_BWD
#define WH_BWD __attribute__((section(".init.text")))
#else
#define WH_BWD
#endif
struct proc_ops { int (*proc_open)(int); };
int WH_BTD btd_proc_open(int x) { return x; }
static int btd_show(int x) { return x; }
int WH_BWD bwd_proc_open(int x) { return x; }
static int bwd_show(int x) { return x; }
struct proc_ops btd_proc_ops = { .proc_open = btd_proc_open };
struct proc_ops bwd_proc_ops = { .proc_open = bwd_proc_open };
'''
    results = {}
    with tempfile.TemporaryDirectory(prefix="begonia_proc_lifecycle_") as td:
        td = Path(td)
        c = td / "fixture.c"
        c.write_text(src, encoding="utf-8")
        for case, flags in (("positive", []), ("neg_btd", ["-DNEG_BTD"]), ("neg_bwd", ["-DNEG_BWD"])):
            obj = td / (case + ".o")
            cmd = [gcc, "-c", "-O0", "-fno-pie", "-o", str(obj), *flags, str(c)]
            p = subprocess.run(cmd, capture_output=True, text=True)
            if p.returncode != 0:
                return {"verdict": "ERROR", "errors": ["selftest gcc failed: " + p.stderr[:400]]}
            sym_out = subprocess.run(["readelf", "-sW", str(obj)], check=True, capture_output=True, text=True).stdout
            lines = []
            for s in base.parse_symbols(sym_out):
                if s["name"] in ("btd_proc_open", "bwd_proc_open", "btd_show", "bwd_show", "btd_proc_ops", "bwd_proc_ops") and s["shndx"] not in ("UND", "ABS"):
                    lines.append(f"{s['value']:016x} {'t' if s['bind']=='LOCAL' else 'T'} {s['name']}")
            mp = td / (case + ".map")
            mp.write_text("\n".join(lines) + "\n", encoding="utf-8")
            r = check_elf_generic(obj, mp)
            results[case] = r
            expect = "PASS" if case == "positive" else "FAIL"
            if r["verdict"] != expect:
                return {"verdict": "FAIL", "errors": [f"selftest {case}: expected {expect}, got {r['verdict']}: {r['errors']}"], "cases": results}
    return {"verdict": "PASS", "errors": [], "cases": results}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tree")
    ap.add_argument("--source")
    ap.add_argument("--dist")
    ap.add_argument("--vmlinux")
    ap.add_argument("--map")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--json")
    args = ap.parse_args()
    out = {"schema": "begonia-p3c24-proc-lifecycle/1", "checks": []}
    errors = []
    if args.tree or args.source:
        tree = Path(args.tree or args.source)
        r = scan_source_tree(tree)
        out["source"] = r
        errors += ["source: " + e for e in r["errors"]]
    if args.selftest:
        r = selftest()
        out["selftest"] = r
        errors += ["selftest: " + e for e in r.get("errors", [])]
    if args.dist:
        d = Path(args.dist)
        r = check_elf_generic(d / "vmlinux", d / "System.map")
        out["elf"] = r
        errors += ["elf: " + e for e in r.get("errors", [])]
    elif args.vmlinux:
        if not args.map:
            errors.append("--vmlinux requires --map")
        else:
            r = check_elf_generic(Path(args.vmlinux), Path(args.map))
            out["elf"] = r
            errors += ["elf: " + e for e in r.get("errors", [])]
    if not (args.tree or args.source or args.selftest or args.dist or args.vmlinux):
        ap.error("nothing to do")
    out["errors"] = errors
    out["verdict"] = "PASS" if not errors and any(k in out for k in ("source", "selftest", "elf")) else "FAIL"
    if args.json:
        Path(args.json).write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"verdict": out["verdict"], "errors": errors}, ensure_ascii=False))
    return 0 if out["verdict"] == "PASS" else (1 if out["verdict"] == "FAIL" else 2)


if __name__ == "__main__":
    sys.exit(main())
