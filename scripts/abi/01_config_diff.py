#!/usr/bin/env python3
"""P2.16 step 1: full Kconfig delta between official GKI and Begonia build.

Baseline : artifacts/dist_full.config   (official GKI kernel_aarch64, solved .config)
Target   : artifacts/dist_begonia/.config (Begonia kernel_aarch64_begonia, solved .config)

Two accounts are emitted on purpose:
  raw       - line-level accounting (what `# CONFIG_X is not set` markers do to a
              naive text diff: <absent> -> n shows up as an "addition")
  effective - Kconfig semantics: absent and explicit n are the same value.

Outputs (logs/abi/):
  config_diff_all.tsv
  config_diff_summary.txt
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "artifacts" / "dist_full.config"
NEW = ROOT / "artifacts" / "dist_begonia" / ".config"
OUT = ROOT / "logs" / "abi"
OUT.mkdir(parents=True, exist_ok=True)

RE_SET = re.compile(r"^(CONFIG_[A-Za-z0-9_]+)=(.*)$")
RE_NS = re.compile(r"^# (CONFIG_[A-Za-z0-9_]+) is not set$")


def parse(path):
    vals, raw = {}, {}
    for line in path.read_text(errors="replace").splitlines():
        line = line.strip()
        m = RE_SET.match(line)
        if m:
            vals[m.group(1)] = m.group(2)
            raw[m.group(1)] = "="
            continue
        m = RE_NS.match(line)
        if m:
            vals[m.group(1)] = "n"
            raw[m.group(1)] = "notset"
    return vals, raw


def eff(v):
    return "n" if v is None or v == "n" else v


def kind(v):
    if v in (None, "n"):
        return "n"
    if v == "y":
        return "bool_y"
    if v == "m":
        return "tristate_m"
    return "value"


def main():
    bval, braw = parse(BASE)
    nval, nraw = parse(NEW)
    keys = sorted(set(bval) | set(nval))
    rows = []
    counts = {
        "raw": {"added_absent": 0, "added_marker": 0, "removed": 0,
                "changed": 0, "same": 0},
        "eff": {"added": 0, "added_y": 0, "added_m": 0, "added_val": 0,
                "removed": 0, "changed": 0, "same": 0},
    }
    for k in keys:
        bv, nv = bval.get(k), nval.get(k)
        br, nr = braw.get(k), nraw.get(k)
        if bv is None and nr == "notset":
            rstat = "added_marker"
        elif bv is None:
            rstat = "added_absent"
        elif nv is None:
            rstat = "removed"
        elif br == "=" and nr == "=" and bv != nv:
            rstat = "changed"
        elif br == "=" and nr == "notset":
            rstat = "changed"
        elif br == "notset" and nr == "=":
            rstat = "changed"
        else:
            rstat = "same"

        be, ne = eff(bv), eff(nv)
        if be == "n" and ne != "n":
            estat = "added"
        elif be != "n" and ne == "n":
            estat = "removed"
        elif be != ne:
            estat = "changed"
        else:
            estat = "same"

        counts["raw"][rstat] += 1
        counts["eff"][estat] += 1
        if estat == "added":
            kk = kind(nv)
            counts["eff"]["added_y" if kk == "bool_y" else
                        ("added_m" if kk == "tristate_m" else "added_val")] += 1
        rows.append((k, rstat, estat, bv, nv, br, nr))

    with (OUT / "config_diff_all.tsv").open("w") as f:
        f.write("config\traw_status\teff_status\tbase_value\tnew_value\tbase_raw\tnew_raw\n")
        for r in rows:
            f.write("\t".join("" if x is None else str(x) for x in r) + "\n")

    lines = []
    lines.append("P2.16 config delta: dist_full.config (official GKI) -> dist_begonia/.config")
    lines.append("baseline entries: %d | target entries: %d" % (len(bval), len(nval)))
    lines.append("")
    lines.append("[raw line diff]")
    for k, v in counts["raw"].items():
        lines.append("  %-16s %d" % (k, v))
    lines.append("")
    lines.append("[effective diff: absent == n]")
    for k, v in counts["eff"].items():
        lines.append("  %-16s %d" % (k, v))
    lines.append("")
    lines.append("effective added (enabled) entries:")
    for r in rows:
        if r[2] == "added":
            lines.append("  + %-40s %s -> %s" % (r[0], r[3] if r[3] is not None else "<absent>", r[4]))
    lines.append("")
    lines.append("effective changed entries:")
    for r in rows:
        if r[2] == "changed":
            lines.append("  ~ %-40s %s -> %s" % (r[0], r[3], r[4]))
    lines.append("")
    lines.append("effective removed entries:")
    for r in rows:
        if r[2] == "removed":
            lines.append("  - %-40s %s -> %s" % (r[0], r[3], r[4]))
    txt = "\n".join(lines) + "\n"
    (OUT / "config_diff_summary.txt").write_text(txt)
    print(txt)


if __name__ == "__main__":
    sys.exit(main())
