#!/usr/bin/env python3
"""P0 regression: btd_proc_open must live in permanent kernel text.

Checks:
  * source: proc_open callback, btd_show, btd_proc_ops and input_handler
    are not annotated __init/__exit/__initdata, while the module init
    function keeps its legitimate __init annotation.
  * ELF + System.map: btd_proc_open is a FUNC in an allocated, executable
    section whose name is not .init.text/.exit.text/.init.* and whose
    section range contains the symbol address; System.map agrees with ELF.

Modes:
  --dist DIR            verify DIR/vmlinux + DIR/System.map
  --vmlinux FILE --map FILE
  --source FILE         source-level guard only
  --selftest            build tiny positive/negative ELF fixtures with gcc
Exit code 0 on PASS, 1 on FAIL, 2 on usage/tool error.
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

LIFECYCLE_FUNCS = ("btd_proc_open", "btd_show")
REQUIRED_FUNCS = ("btd_proc_open",)
REQUIRED_OBJECTS = ("btd_proc_ops",)
INIT_RE = re.compile(r"^\s*static\s+.*\b(btd_proc_open|btd_show|btd_proc_ops|btd_handler|btd_ids|btd|btd_lock)\b")


def fail(errors, msg):
    errors.append(msg)


def check_source(path: Path):
    errors = []
    text = path.read_text(encoding="utf-8", errors="replace")
    # exact callback definition line
    m = re.search(r"^\s*static\s+([^\n;{]*?)\bbtd_proc_open\s*\(\s*struct\s+inode\s*\*\s*\w+\s*,\s*struct\s+file\s*\*\s*\w+\s*\)\s*\{", text, re.M)
    if not m:
        fail(errors, "source: btd_proc_open definition not found")
    else:
        quals = m.group(1)
        if re.search(r"\b(__init|__exit|__initdata|__initconst|__exitdata)\b", quals):
            fail(errors, "source: btd_proc_open carries init/exit qualifier: " + quals.strip())
        if "__attribute__" in quals or "section" in quals:
            fail(errors, "source: btd_proc_open carries explicit attribute/section: " + quals.strip())
    m = re.search(r"^\s*static\s+([^\n;{]*?)\bbtd_show\s*\(", text, re.M)
    if not m:
        fail(errors, "source: btd_show definition not found")
    elif re.search(r"\b(__init|__exit|__initdata|__initconst|__exitdata)\b", m.group(1)):
        fail(errors, "source: btd_show carries init/exit qualifier")
    m = re.search(r"static\s+const\s+struct\s+proc_ops\s+btd_proc_ops\s*=\s*\{(.*?)\};", text, re.S)
    if not m:
        fail(errors, "source: btd_proc_ops definition not found")
    else:
        body = m.group(1)
        for field, sym in (("proc_open", "btd_proc_open"), ("proc_read", "seq_read"), ("proc_lseek", "seq_lseek"), ("proc_release", "single_release")):
            if not re.search(r"\." + field + r"\s*=\s*" + sym + r"\b", body):
                fail(errors, "source: btd_proc_ops." + field + " != " + sym)
    if not re.search(r"static\s+struct\s+input_handler\s+btd_handler\s*=\s*\{", text):
        fail(errors, "source: btd_handler definition not found")
    if not re.search(r"static\s+const\s+struct\s+input_device_id\s+btd_ids\[\]\s*=\s*\{", text):
        fail(errors, "source: btd_ids definition not found")
    if not re.search(r"static\s+struct\s+begonia_touch_ctx\s+btd\s*;", text):
        fail(errors, "source: btd context definition not found")
    if not re.search(r"static\s+DEFINE_SPINLOCK\(btd_lock\)\s*;", text):
        fail(errors, "source: btd_lock definition not found")
    # any assignment to proc_ops callbacks pointing at an init symbol must be rejected
    for sym in ("btd_proc_open", "btd_show"):
        for mm in re.finditer(r"^\s*(?:static\s+)?[^\n;{]*\b" + sym + r"\s*\([^;{]*\)\s*\{", text, re.M):
            head = mm.group(0)
            if re.search(r"\b(__init|__initdata|__initconst|__exit)\b", head):
                fail(errors, "source: init-qualified callback/function definition: " + " ".join(head.split()))
    if not re.search(r"^\s*static\s+int\s+__init\s+begonia_touch_diag_init\s*\(", text, re.M):
        fail(errors, "source: begonia_touch_diag_init lost its legitimate __init annotation")
    if "proc_create(" not in text or '"begonia_touch_diag"' not in text:
        fail(errors, "source: /proc/begonia_touch_diag registration missing")
    if not re.search(r"module_init\s*\(\s*begonia_touch_diag_init\s*\)\s*;", text):
        fail(errors, "source: module_init(begonia_touch_diag_init) missing")
    if "module_exit" in text:
        fail(errors, "source: unexpected module_exit (proc_ops lifecycle must stay built-in/permanent)")
    return {
        "path": str(path),
        "size_bytes": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "errors": errors,
        "verdict": "PASS" if not errors else "FAIL",
    }


def parse_sections(readelf_out):
    sections = {}
    rx = re.compile(r"^\s*\[\s*(\d+)\]\s+(\S+)\s+(\S+)\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+([0-9a-fA-F]+)\s+(\S+)\s+(\S+)\s+(\d+)\s+(\d+)\s+(\d+)\s*$")
    for line in readelf_out.splitlines():
        m = rx.match(line)
        if not m:
            continue
        idx = int(m.group(1))
        sections[idx] = {
            "index": idx,
            "name": m.group(2),
            "type": m.group(3),
            "addr": int(m.group(4), 16),
            "offset": int(m.group(5), 16),
            "size": int(m.group(6), 16),
            "entsize": m.group(7),
            "flags": m.group(8),
            "link": int(m.group(9)),
            "info": int(m.group(10)),
            "align": int(m.group(11)),
            "raw_flags": m.group(8),
        }
    return sections


def parse_symbols(readelf_out):
    syms = []
    rx = re.compile(r"^\s*(\d+):\s+([0-9a-fA-F]+)\s+(\d+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s*$")
    for line in readelf_out.splitlines():
        m = rx.match(line)
        if not m:
            continue
        syms.append({
            "num": int(m.group(1)),
            "value": int(m.group(2), 16),
            "size": int(m.group(3)),
            "type": m.group(4),
            "bind": m.group(5),
            "vis": m.group(6),
            "shndx": m.group(7),
            "name": m.group(8),
        })
    return syms


def is_init_section(name: str) -> bool:
    return name.startswith(".init") or name.startswith(".exit") or name.startswith(".discard") or name in (".text.unlikely",) and False


def check_elf(vmlinux: Path, mapfile: Path):
    errors = []
    readelf = shutil.which("readelf")
    if not readelf:
        return {"verdict": "ERROR", "errors": ["readelf not found"], "symbols": []}
    sec_out = subprocess.run([readelf, "-SW", str(vmlinux)], check=True, capture_output=True, text=True).stdout
    sym_out = subprocess.run([readelf, "-sW", str(vmlinux)], check=True, capture_output=True, text=True).stdout
    sections = parse_sections(sec_out)
    if not sections:
        fail(errors, "ELF: no sections parsed")
    syms = parse_symbols(sym_out)
    if not syms:
        fail(errors, "ELF: no symbols parsed")
    by_name = {}
    for s in syms:
        by_name.setdefault(s["name"], []).append(s)

    map_syms = {}
    map_text = mapfile.read_text(encoding="utf-8", errors="replace")
    for line in map_text.splitlines():
        parts = line.split()
        if len(parts) >= 3:
            try:
                addr = int(parts[0], 16)
            except ValueError:
                continue
            map_syms.setdefault(parts[2], []).append((addr, parts[1], line.strip()))

    symbols = []
    required = list(REQUIRED_FUNCS) + list(REQUIRED_OBJECTS)
    # btd_show is required to be non-init when present (it is a real symbol in vmlinux)
    check_names = required + list(LIFECYCLE_FUNCS)
    seen = set()
    for name in check_names:
        if name in seen:
            continue
        seen.add(name)
        entries = by_name.get(name, [])
        if not entries:
            if name in required or name == "btd_show":
                fail(errors, "ELF: required symbol missing: " + name)
            continue
        for s in entries:
            rec = {"name": name, "value_hex": hex(s["value"]), "size": s["size"], "type": s["type"], "bind": s["bind"]}
            if s["shndx"] in ("UND", "ABS", "COM"):
                fail(errors, f"ELF: {name} has invalid section index {s['shndx']}")
                rec["section"] = s["shndx"]
                symbols.append(rec)
                continue
            try:
                shndx = int(s["shndx"])
            except ValueError:
                shndx = -1
            sec = sections.get(shndx)
            if not sec:
                fail(errors, f"ELF: {name} section index {s['shndx']} not found")
                rec["section_index"] = s["shndx"]
                symbols.append(rec)
                continue
            rec.update({"section_index": shndx, "section": sec["name"], "section_addr_hex": hex(sec["addr"]), "section_size_hex": hex(sec["size"]), "section_flags": sec["raw_flags"]})
            if is_init_section(sec["name"]):
                fail(errors, f"ELF: {name} is in init/exit section {sec['name']} (value {hex(s['value'])})")
            if "A" not in sec["raw_flags"]:
                fail(errors, f"ELF: {name} section {sec['name']} is not allocated (flags {sec['raw_flags']})")
            if s["type"] == "FUNC" and "X" not in sec["raw_flags"]:
                fail(errors, f"ELF: {name} FUNC section {sec['name']} is not executable (flags {sec['raw_flags']})")
            if not (sec["addr"] <= s["value"] < sec["addr"] + max(sec["size"], 1)):
                fail(errors, f"ELF: {name} value {hex(s['value'])} outside section {sec['name']} [{hex(sec['addr'])}, {hex(sec['addr']+sec['size'])})")
            # System.map must agree on address and type
            if name in ("btd_proc_open", "btd_show", "btd_proc_ops"):
                ms = map_syms.get(name, [])
                if len(ms) != 1:
                    fail(errors, f"System.map: expected exactly one {name}, found {len(ms)}")
                else:
                    maddr, mtype, _ = ms[0]
                    rec["system_map_addr_hex"] = hex(maddr)
                    rec["system_map_type"] = mtype
                    if maddr != s["value"]:
                        fail(errors, f"System.map: {name} addr {hex(maddr)} != ELF {hex(s['value'])}")
                    want_lower = s["bind"] == "LOCAL"
                    if mtype.islower() != want_lower:
                        fail(errors, f"System.map: {name} type {mtype} inconsistent with ELF bind {s['bind']}")
            symbols.append(rec)
    # no System.map lifecycle symbol may fall into an init section address range
    init_ranges = [(sec["name"], sec["addr"], sec["addr"] + sec["size"]) for sec in sections.values() if is_init_section(sec["name"]) and sec["size"] > 0]
    for name in ("btd_proc_open", "btd_show", "btd_proc_ops"):
        for addr, typ, raw in map_syms.get(name, []):
            for sn, lo, hi in init_ranges:
                if lo <= addr < hi:
                    fail(errors, f"System.map: {name} addr {hex(addr)} falls inside {sn}")
    return {
        "vmlinux": str(vmlinux),
        "vmlinux_size": vmlinux.stat().st_size,
        "system_map": str(mapfile),
        "system_map_size": mapfile.stat().st_size,
        "symbols": symbols,
        "init_sections_checked": sorted({sec["name"] for sec in sections.values() if is_init_section(sec["name"])}),
        "errors": errors,
        "verdict": "PASS" if not errors else "FAIL",
    }


def selftest():
    gcc = shutil.which("gcc")
    if not gcc:
        return {"verdict": "ERROR", "errors": ["gcc not found for selftest"]}
    src = r'''
#ifdef NEG
#define WHERE __attribute__((section(".init.text")))
#else
#define WHERE
#endif
struct ops { int (*proc_open)(int); };
int WHERE btd_proc_open(int x) { return x; }
static int btd_show(int x) { return x; }
struct ops btd_proc_ops = { .proc_open = btd_proc_open };
'''
    results = {}
    with tempfile.TemporaryDirectory(prefix="btd_lifecycle_") as td:
        td = Path(td)
        c = td / "fixture.c"
        c.write_text(src, encoding="utf-8")
        for case, neg in (("positive", False), ("negative", True)):
            obj = td / (case + ".o")
            cmd = [gcc, "-c", "-O0", "-fno-pie", "-o", str(obj), str(c)]
            if neg:
                cmd.insert(1, "-DNEG")
            p = subprocess.run(cmd, capture_output=True, text=True)
            if p.returncode != 0:
                return {"verdict": "ERROR", "errors": ["selftest gcc failed: " + p.stderr[:400]]}
            # synthesize System.map from ELF symbol table for fixture
            sym_out = subprocess.run(["readelf", "-sW", str(obj)], check=True, capture_output=True, text=True).stdout
            lines = []
            for s in parse_symbols(sym_out):
                if s["name"] in ("btd_proc_open", "btd_show", "btd_proc_ops") and s["shndx"] not in ("UND", "ABS"):
                    lines.append(f"{s['value']:016x} {'t' if s['bind']=='LOCAL' else 'T'} {s['name']}")
            mp = td / (case + ".map")
            mp.write_text("\n".join(lines) + "\n", encoding="utf-8")
            r = check_elf(obj, mp)
            results[case] = r
            expect = "PASS" if not neg else "FAIL"
            if r["verdict"] != expect:
                return {"verdict": "FAIL", "errors": [f"selftest {case}: expected {expect}, got {r['verdict']}"], "cases": results}
    out = {"verdict": "PASS", "errors": [], "cases": results}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dist")
    ap.add_argument("--vmlinux")
    ap.add_argument("--map")
    ap.add_argument("--source")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--json")
    args = ap.parse_args()
    out = {"schema": "begonia-p0-btd-lifecycle/1", "checks": []}
    errors = []
    if args.source:
        r = check_source(Path(args.source))
        out["source"] = r
        errors += ["source: " + e for e in r["errors"]]
    if args.selftest:
        r = selftest()
        out["selftest"] = r
        errors += ["selftest: " + e for e in r.get("errors", [])]
    if args.dist:
        d = Path(args.dist)
        v = d / "vmlinux"
        m = d / "System.map"
        if not v.is_file() or not m.is_file():
            errors.append(f"dist: missing vmlinux/System.map in {d}")
        else:
            r = check_elf(v, m)
            out["elf"] = r
            errors += ["elf: " + e for e in r.get("errors", [])]
    elif args.vmlinux:
        if not args.map:
            errors.append("--vmlinux requires --map")
        else:
            r = check_elf(Path(args.vmlinux), Path(args.map))
            out["elf"] = r
            errors += ["elf: " + e for e in r.get("errors", [])]
    if not (args.source or args.selftest or args.dist or args.vmlinux):
        ap.error("nothing to do")
    out["errors"] = errors
    out["verdict"] = "PASS" if not errors and any(k in out for k in ("source", "selftest", "elf")) else "FAIL"
    if args.json:
        Path(args.json).write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"verdict": out["verdict"], "errors": errors}, ensure_ascii=False))
    return 0 if out["verdict"] == "PASS" else (1 if out["verdict"] == "FAIL" else 2)


if __name__ == "__main__":
    sys.exit(main())
