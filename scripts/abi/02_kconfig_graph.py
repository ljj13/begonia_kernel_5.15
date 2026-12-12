#!/usr/bin/env python3
"""P2.16 step 2: minimal Kconfig parser -> select/depend graph.

Walks every `Kconfig*` file under sources/gki/common, records for each symbol:
  type, defaults, depends, selects (target + condition), file:line.
Also writes a reverse-select map (`selected_by`), which is what proves where a
"pollution" symbol comes from.

Usage:
  02_kconfig_graph.py                      # dump graph + edges
  02_kconfig_graph.py SYMBOL [SYMBOL...]   # print evidence/chain for symbols

Outputs (logs/abi/):
  kconfig_symbols.tsv
  kconfig_select_edges.tsv
"""
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMMON = ROOT / "sources" / "gki" / "common"
OUT = ROOT / "logs" / "abi"
OUT.mkdir(parents=True, exist_ok=True)

ATTR = re.compile(
    r"^\s*(bool|tristate|string|int|hex|def_bool|def_tristate|def_int|def_hex)\b\s*(.*)$")
DEPENDS = re.compile(r"^\s*depends\s+on\s+(.+)$")
SELECT = re.compile(r"^\s*select\s+([A-Za-z0-9_]+)(?:\s+if\s+(.+))?$")
DEFAULT = re.compile(r"^\s*default\s+(.+?)(?:\s+if\s+(.+))?$")
PROMPT = re.compile(r"^\s*prompt\s+(.+)$")
CONFIG = re.compile(r"^\s*(?:menu)?config\s+([A-Za-z0-9_]+)\s*$")
IF = re.compile(r"^\s*if\s+(.+)$")
ENDIF = re.compile(r"^\s*endif\b")
MENU = re.compile(r"^\s*menu\s*(.*)$")
ENDMENU = re.compile(r"^\s*endmenu\b")
CHOICE = re.compile(r"^\s*choice\s*$")
ENDCHOICE = re.compile(r"^\s*endchoice\b")
SOURCE = re.compile(r'^\s*source\s+"([^"]+)"')


def logical_lines(path):
    """Yield (lineno, text) joining backslash continuations."""
    buf, start = "", None
    for i, line in enumerate(path.read_text(errors="replace").splitlines(), 1):
        if start is None:
            start = i
        if line.rstrip().endswith("\\"):
            buf += line.rstrip()[:-1] + " "
            continue
        buf += line
        yield start, buf
        buf, start = "", None
    if buf:
        yield start, buf


def strip_quoted(s):
    out, q = [], None
    for ch in s:
        if q:
            if ch == q:
                q = None
            out.append(ch)
        elif ch in "\"'":
            q = ch
            out.append(ch)
        elif ch == "#":
            break
        else:
            out.append(ch)
    return "".join(out).strip()


def parse_file(path, symbols, edges, errors):
    sym = None
    pending = []
    blocks = []  # stack of ('if', cond) / ('menu', cond)
    menu_cond = []
    for lineno, text in logical_lines(path):
        s = text.strip()
        if not s or s.startswith("#"):
            continue
        if IF.match(s):
            blocks.append(("if", IF.match(s).group(1).strip()))
            continue
        if ENDIF.match(s):
            if blocks and blocks[-1][0] == "if":
                blocks.pop()
            continue
        if MENU.match(s) and not s.startswith("menuconfig"):
            m = MENU.match(s).group(1).strip()
            cond = ""
            mm = re.match(r".*depends\s+on\s+(.+)$", m)
            if mm:
                cond = mm.group(1).strip()
            blocks.append(("menu", cond))
            continue
        if ENDMENU.match(s):
            if blocks and blocks[-1][0] == "menu":
                blocks.pop()
            continue
        if CHOICE.match(s):
            blocks.append(("choice", ""))
            continue
        if ENDCHOICE.match(s):
            if blocks and blocks[-1][0] == "choice":
                blocks.pop()
            continue
        m = CONFIG.match(s)
        if m:
            sym = m.group(1)
            ctx = " && ".join(c for t, c in blocks if c)
            if sym in symbols:
                errors.append("duplicate config %s at %s:%d" % (sym, path, lineno))
            symbols[sym] = {
                "file": str(path.relative_to(ROOT)),
                "line": lineno,
                "type": "",
                "prompt": "",
                "depends": [],
                "selects": [],
                "defaults": [],
                "context": ctx,
            }
            pending = []
            continue
        if sym is None:
            continue
        mm = ATTR.match(s)
        if mm:
            symbols[sym]["type"] = mm.group(1)
            rest = strip_quoted(mm.group(2))
            if rest:
                symbols[sym]["prompt"] = rest
            continue
        mm = DEPENDS.match(s)
        if mm:
            val = strip_quoted(mm.group(1))
            symbols[sym]["depends"].append(val)
            continue
        mm = SELECT.match(s)
        if mm:
            tgt, cond = mm.group(1), strip_quoted(mm.group(2) or "")
            symbols[sym]["selects"].append({"target": tgt, "cond": cond,
                                            "line": lineno})
            edges.append((sym, tgt, cond, str(path.relative_to(ROOT)), lineno))
            continue
        mm = DEFAULT.match(s)
        if mm:
            symbols[sym]["defaults"].append(
                {"value": strip_quoted(mm.group(1)), "cond": strip_quoted(mm.group(2) or "")})
            continue
        mm = PROMPT.match(s)
        if mm:
            symbols[sym]["prompt"] = strip_quoted(mm.group(1))
            continue
    return


def main():
    symbols, edges, errors = {}, [], []
    files = sorted(COMMON.rglob("Kconfig*"))
    for p in files:
        if not p.is_file():
            continue
        parse_file(p, symbols, edges, errors)
    with (OUT / "kconfig_symbols.tsv").open("w") as f:
        f.write("symbol\ttype\tfile\tline\tdepends\tselects\tdefaults\tcontext\n")
        for name in sorted(symbols):
            d = symbols[name]
            f.write("\t".join([
                name, d["type"], d["file"], str(d["line"]),
                " && ".join(d["depends"]),
                "; ".join("%s if %s" % (s["target"], s["cond"]) if s["cond"] else s["target"]
                          for s in d["selects"]),
                "; ".join("%s if %s" % (x["value"], x["cond"]) if x["cond"] else x["value"]
                          for x in d["defaults"]),
                d["context"],
            ]) + "\n")
    with (OUT / "kconfig_select_edges.tsv").open("w") as f:
        f.write("source\ttarget\tcondition\tfile\tline\n")
        for e in sorted(edges):
            f.write("\t".join(str(x) for x in e) + "\n")

    rev = defaultdict(list)
    for src, tgt, cond, file, line in edges:
        rev[tgt].append((src, cond, file, line))

    print("parsed %d Kconfig files, %d symbols, %d select edges" %
          (len(files), len(symbols), len(edges)))
    if errors:
        print("WARN duplicates: %d" % len(errors))

    for name in sys.argv[1:]:
        n = name.replace("CONFIG_", "")
        d = symbols.get(n)
        if not d:
            print("\n%s: NOT FOUND as Kconfig symbol" % n)
            continue
        print("\n=== %s ===" % n)
        print("  defined : %s:%d  type=%s" % (d["file"], d["line"], d["type"]))
        if d["prompt"]:
            print("  prompt  : %s" % d["prompt"])
        if d["context"]:
            print("  in-block: %s" % d["context"])
        if d["depends"]:
            print("  depends : %s" % " && ".join(d["depends"]))
        if d["defaults"]:
            print("  default : %s" % "; ".join(
                "%s%s" % (x["value"], " if " + x["cond"] if x["cond"] else "")
                for x in d["defaults"]))
        if d["selects"]:
            print("  selects :")
            for s in d["selects"]:
                print("    -> %-32s %s%s" % (s["target"],
                      "if " + s["cond"] if s["cond"] else "", " (line %d)" % s["line"]))
        if rev.get(n):
            print("  selected by:")
            for src, cond, file, line in rev[n]:
                print("    <- %-30s %s  (%s:%d)" % (src, "if " + cond if cond else "", file, line))
        # transitive select chain upward (who makes it y)
        print("  upward chain (depth<=5):")
        seen = set()

        def walk(cur, depth, prefix):
            if depth > 5:
                return
            for src, cond, file, line in rev.get(cur, []):
                if src in seen:
                    continue
                seen.add(src)
                print("    %s%s  [%s:%d]" % (prefix, src, file, line))
                walk(src, depth + 1, prefix + "  ")
        walk(n, 0, "")


if __name__ == "__main__":
    sys.exit(main())
