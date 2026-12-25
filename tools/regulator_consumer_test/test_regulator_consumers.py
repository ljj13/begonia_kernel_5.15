#!/usr/bin/env python3
"""P4 host-side oracle: regulator supply relations in live vendor FDT vs
compiled common begonia DTB, reconciled against consumer_map.md.

No device access. DTC is used to decompile the two binaries; this test
never edits either tree.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from p4_dts import cells_of, decompile, parse_dts, walk  # noqa: E402

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else HERE.parent.parent
COMMON = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "sources/gki/common"
EVID = Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / "evidence/p3c28/p4_regulator"
DTB = Path(sys.argv[4]) if len(sys.argv) > 4 else HERE / "build/mt6785-begonia.dtb"
DTC = os.environ.get("DTC", "dtc")

LIVE_BIN = EVID / "live_fdt.bin"
LIVE_DTS = EVID / "live_fdt.dts"
MAP = EVID / "consumer_map.md"
# Frozen-device raw FDT, 252389 bytes; sha256 also recorded in consumer_map.md.
LIVE_BIN_SHA = "cb5a163aa9fb456736059766079b81242f3af4e04401a1c8117131d1ba57975a"
LIVE_DTS_SHA = "93657371a947479ae8ea72fd1892e0ddae9b89b4bf07fc0c380fd60a3435caff"
# First P4 compile, identical to p3c28 dist artifact; unchanged by P4.
DTB_SHA = "32150709d151547c51eea3d5654042b0ba0e81dac56fdf13ce7382c35def71f4"

checks = 0


def check(cond, what):
    global checks
    checks += 1
    if not cond:
        raise AssertionError(what)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def markdown_rows(text, marker):
    lines = text.splitlines()
    try:
        pos = next(i for i, l in enumerate(lines) if l.strip() == "<!-- P4:%s -->" % marker)
    except StopIteration:
        raise AssertionError("missing marker <!-- P4:%s -->" % marker)
    rows = []
    seen_header = False
    for line in lines[pos + 1:]:
        s = line.strip()
        if not s:
            if seen_header:
                break
            continue
        if not s.startswith("|"):
            break
        cells = [c.strip() for c in s.strip("|").split("|")]
        if not seen_header:
            seen_header = True
            header = cells
            continue
        if all(re.fullmatch(r":?-+:?", c) for c in cells):
            continue
        if len(cells) != len(header):
            raise AssertionError("P4:%s malformed row: %r" % (marker, s))
        rows.append(dict(zip(header, cells)))
    if not seen_header:
        raise AssertionError("P4:%s has no table header" % marker)
    return rows


def phandle_map(root):
    by = {}
    for n in walk(root):
        ph = n.phandle()
        if ph is not None:
            if ph in by:
                raise AssertionError("duplicate phandle 0x%x: %s, %s" % (ph, by[ph].path, n.path))
            by[ph] = n
    return by


def actual_supplies(root):
    """All *-supply properties carrying phandle cells, resolved via phandle."""
    by = phandle_map(root)
    rows = []
    for n in walk(root):
        for prop, value in n.props.items():
            if not prop.endswith("-supply") or not isinstance(value, str):
                continue
            for ph in cells_of(value):
                t = by.get(ph)
                rows.append((n.path, prop, "0x%x" % ph,
                             t.path if t is not None else "<dangling>",
                             t.string("regulator-name", "<missing>") if t is not None else "<missing>"))
    return rows


def validate_expected(label, rows, root, actual):
    """Check every expected row and exact equality with actual DT supplies."""
    by = phandle_map(root)
    nodes = {n.path: n for n in walk(root)}
    errors = []
    got = []
    keys = set()
    for row in rows:
        cp, prop, ph_s, rp, rn = (row["consumer_path"], row["supply_prop"], row["phandle"],
                                  row["regulator_path"], row["regulator_name"])
        try:
            ph = int(ph_s, 0)
        except ValueError:
            errors.append("%s: non-integer phandle %r" % (label, ph_s))
            continue
        t = by.get(ph)
        if t is None:
            errors.append("%s: %s/%s phandle %s does not exist" % (label, cp, prop, ph_s))
        else:
            if t.path != rp:
                errors.append("%s: %s/%s phandle %s resolves to %s, table says %s" % (label, cp, prop, ph_s, t.path, rp))
            if t.prop("regulator-name") is None:
                errors.append("%s: %s phandle %s is not a regulator provider node" % (label, rp, ph_s))
            elif t.string("regulator-name") != rn:
                errors.append("%s: %s regulator-name is %r, table says %r" % (label, rp, t.string("regulator-name"), rn))
        n = nodes.get(cp)
        if n is None:
            errors.append("%s: consumer node %s missing" % (label, cp))
        else:
            val = n.prop(prop)
            if not isinstance(val, str) or ph not in cells_of(val):
                errors.append("%s: %s/%s does not contain phandle %s" % (label, cp, prop, ph_s))
        key = (cp, prop)
        if key in keys:
            errors.append("%s: duplicate consumer relation %s/%s" % (label, cp, prop))
        keys.add(key)
        got.append((cp, prop, "0x%x" % ph, rp, rn))
    if sorted(got) != sorted(actual):
        for x in sorted(set(got) - set(actual)):
            errors.append("%s: table row does not exist in DT: %r" % (label, x))
        for x in sorted(set(actual) - set(got)):
            errors.append("%s: DT supply missing from table: %r" % (label, x))
        if sorted(got) != sorted(actual) and set(got) == set(actual):
            errors.append("%s: duplicate actual supply cells" % label)
    if errors:
        raise AssertionError("\n".join(errors))
    return got


def main():
    for path in (COMMON, EVID, LIVE_BIN, LIVE_DTS, MAP, DTB):
        check(Path(path).exists(), "required input exists: %s" % path)
    md = MAP.read_text(encoding="utf-8")
    live_bin = LIVE_BIN.read_bytes()
    check(len(live_bin) == 252389, "raw live FDT size 252389")
    check(sha256(live_bin) == LIVE_BIN_SHA, "raw live FDT sha256")
    live_dts = decompile(str(LIVE_BIN), DTC).encode("utf-8")
    check(sha256(live_dts) == LIVE_DTS_SHA, "regenerated live DTS sha256")
    check(live_dts == LIVE_DTS.read_bytes(), "stored live DTS equals fresh dtc output")
    check(sha256(DTB.read_bytes()) == DTB_SHA, "compiled common begonia DTB unchanged from P4 baseline")
    check(not Path(str(DTB) + ".after").exists(), "after DTB is a separate output, not replacing baseline")

    live = parse_dts(live_dts.decode("utf-8"))
    check(live.string("compatible") == "mediatek,MT6785", "raw live FDT is unnormalised vendor root MT6785")
    actual_live = actual_supplies(live)
    expected_live = markdown_rows(md, "live-supplies")
    got_live = validate_expected("live", expected_live, live, actual_live)
    check(len(got_live) == 17, "live raw FDT has 17 supply relations")
    check(len(set(r[:2] for r in got_live)) == 17, "17 unique live consumer/supply pairs")
    live_consumers = sorted(set(r[0] for r in got_live))
    check(live_consumers == sorted(["/i2c0@11007000/gt9886@5d", "/msdc@11230000", "/msdc@11240000",
                                   "/ufshci@11270000", "/kd_camera_hw1@1a040000", "/touch"]),
          "live consumer node set (6 distinct nodes)")
    check(sorted(set(r[4] for r in got_live)) == sorted(["vtp", "vemc", "VMCH", "VMC", "vcamio"]),
          "live target rail-name set (5 distinct rails)")

    static = parse_dts(decompile(str(DTB), DTC))
    actual_static = actual_supplies(static)
    expected_static = markdown_rows(md, "static-supplies")
    got_static = validate_expected("static", expected_static, static, actual_static)
    check(len(got_static) == 2, "common begonia DTB has 2 supply relations")
    check(sorted(got_static) == sorted([
        ("/mmc@11230000", "vmmc-supply", "0x11", "/pwrap@1000d000/mt6359/regulators/ldo_vemc", "vemc"),
        ("/ufshci@11270000", "vcc-supply", "0x11", "/pwrap@1000d000/mt6359/regulators/ldo_vemc", "vemc")]),
        "static before relations both point to MT6359 vemc")
    for cp, prop, st in [("/mmc@11230000", "vmmc-supply", "disabled"),
                         ("/ufshci@11270000", "vcc-supply", "okay")]:
        row = next(r for r in got_static if r[0] == cp and r[1] == prop)
        check(row[3].endswith("/ldo_vemc"), "%s %s targets vemc" % (cp, prop))
        check(next(n for n in walk(static) if n.path == cp).string("status") == st,
              "%s status remains %s" % (cp, st))

    # P4 added zero phandles. The same validator would reject dangling or
    # non-provider targets, exercised below with synthetic mutations.
    added = markdown_rows(md, "added")
    check(added == [], "P4:added is empty (no phandle was added)")
    check(actual_static == sorted(actual_static) or len(actual_static) == len(set(actual_static)),
          "no duplicate actual static supply relations")
    # Also accept rows there if a future patch populates this table: each
    # added consumer/property must already be present with a valid target.
    if added:
        raise AssertionError("this P4 baseline records zero added consumers; unexpected rows: %r" % added)
    bad = dict(expected_static[0])
    bad["phandle"] = "0xdead"
    rejected = False
    try:
        validate_expected("negative-dangling", [bad], static, actual_static)
    except AssertionError as exc:
        rejected = "does not exist" in str(exc)
    check(rejected, "negative self-test: dangling 0xdead phandle is rejected")
    bad = dict(expected_static[0])
    nonreg = next(n for n in walk(static)
                  if n.phandle() is not None and n.prop("regulator-name") is None)
    bad.update(phandle="0x%x" % nonreg.phandle(), regulator_path=nonreg.path, regulator_name="not-a-rail")
    rejected = False
    try:
        validate_expected("negative-nonreg", [bad], static, actual_static)
    except AssertionError as exc:
        rejected = "not a regulator provider" in str(exc)
    check(rejected, "negative self-test: phandle to a non-regulator node is rejected")

    # Provider parity: all compiled common MT6359 rail names match the raw
    # vendor FDT provider, even though only referenced rails keep phandles.
    def mt6359_rails(root):
        provs = [n for n in walk(root) if n.string("compatible") == "mediatek,mt6359-regulator"]
        check(len(provs) == 1, "one MT6359 regulator provider node")
        names = [c.string("regulator-name") for c in provs[0].children if c.prop("regulator-name") is not None]
        check(len(names) == len(set(names)), "MT6359 rail names unique")
        return provs[0].path, names

    static_prov, static_rails = mt6359_rails(static)
    live_prov, live_rails = mt6359_rails(live)
    check(len(static_rails) == 41 and len(live_rails) == 41, "MT6359 provider parity count 41/41")
    check(set(static_rails) == set(live_rails), "compiled common and raw live MT6359 rail-name sets equal")
    power = {"vproc1", "vproc2", "vsram_proc1", "vsram_proc2", "vgpu11", "vpu", "vcore",
             "vs1", "vs2", "vusb", "va09", "vemc", "vcamio"}
    check(power <= set(static_rails), "relevant CPU/GPU/USB/storage/camera rails exist as providers")

    # Absences are evidence too: optional lookups without a DT phandle are
    # driver-side gaps, never invented consumers.
    absent_rows = markdown_rows(md, "absent-supplies")
    live_nodes = {n.path: n for n in walk(live)}
    for row in absent_rows:
        path, prop = row["node_path"], row["supply_prop"]
        check(path in live_nodes, "absent-supplies node exists: %s" % path)
        check(prop not in live_nodes[path].props, "%s has no %s in raw live FDT" % (path, prop))
    check(len(absent_rows) >= 10, "absent-supply evidence rows present")
    i2c_nodes = [n for n in walk(live) if n.string("compatible") == "mediatek,i2c"]
    check(len(i2c_nodes) == 11, "raw live FDT has 11 vendor mediatek,i2c controllers")
    for n in i2c_nodes:
        check(not any(p.endswith("-supply") for p in n.props), "I2C %s exposes no supply" % n.path)

    # Driver-side lookup evidence: every row is checked against source.
    lookups = markdown_rows(md, "driver-lookups")
    check(len(lookups) >= 15, "driver lookup evidence rows present")
    for row in lookups:
        src = COMMON / row["driver_file"]
        check(src.is_file(), "driver source exists: %s" % row["driver_file"])
        check(bool(re.search(row["lookup_regex"], src.read_text(encoding="utf-8", errors="replace"))),
              "lookup present: %s :: %s :: %s" % (row["driver_file"], row["supply_name"], row["lookup_regex"]))
    # RTC is a deliberate negative: the driver contains no regulator API call.
    rtc = (COMMON / "drivers/rtc/rtc-mt6397.c").read_text(encoding="utf-8")
    check("regulator_" not in rtc and "devm_regulator_" not in rtc, "rtc-mt6397 has no regulator lookup")
    # Our MT6360 VBUS diagnostic is not a regulator consumer.
    vbus_diag = (COMMON / "drivers/power/supply/begonia_mt6360_vbus.c").read_text(encoding="utf-8", errors="replace")
    check("regulator_" not in vbus_diag, "begonia_mt6360_vbus owns no regulator API call")

    print("[P4-CONSUMER] live raw FDT: %d relations, %d consumer nodes, %d rails" %
          (len(got_live), len(live_consumers), len(set(r[4] for r in got_live))))
    print("[P4-CONSUMER] common begonia DTB before: %d relations, %d consumer nodes, %d rail" %
          (len(got_static), len(set(r[0] for r in got_static)), len(set(r[4] for r in got_static))))
    print("[P4-CONSUMER] added by P4: 0; common begonia DTB after: %d relations, %d consumer nodes, %d rail" %
          (len(got_static), len(set(r[0] for r in got_static)), len(set(r[4] for r in got_static))))
    print("[P4-CONSUMER] MT6359 providers: %s and %s, 41/41 rail names equal" % (static_prov, live_prov))
    print("[P4-CONSUMER] driver lookups checked: %d; raw absent-supply assertions: %d; I2C nodes: %d" %
          (len(lookups), len(absent_rows), len(i2c_nodes)))
    print("REGCONSUMERTEST checks=%d failures=0" % checks)


if __name__ == "__main__":
    try:
        main()
    except AssertionError as exc:
        print("[P4-CONSUMER] FAIL: %s" % exc, file=sys.stderr)
        sys.exit(1)
