#!/usr/bin/env python3
"""P2.30 host stability analysis: summarize the host_monitor.csv sample series.

Usage:
    monitor_analysis.py [--csv PATH] [--start ISO] [--end ISO] [--build L,H ...]

Reads the 10-column CSV written by monitor_host.ps1:
    timestamp, commit_limit_gb, committed_gb, pct_commit, avail_mb,
    vmmem_commit_mb, vmmem_ws_mb, free_phys_mb, pagefile_used_mb, pagefile_peak_mb, crash_files

Reports the memory-pressure distribution inside the observation window and the
crash-dump counter transitions (a new dump file means the WSL VM panicked).
"""
import argparse
import csv
import datetime as dt
import sys

TS_RE = __import__("re").compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")

COLS = ["ts", "commit_limit_gb", "committed_gb", "pct_commit", "avail_mb",
        "vmmem_commit_mb", "vmmem_ws_mb", "free_phys_mb", "pagefile_used_mb",
        "pagefile_peak_mb", "crash_files"]


def load(path):
    rows = []
    with open(path, newline="", encoding="utf-8", errors="replace") as fh:
        reader = csv.reader(fh)
        for raw in reader:
            if not raw or raw[0].startswith("timestamp"):
                continue
            if len(raw) < len(COLS):
                raw += [""] * (len(COLS) - len(raw))
            rec = {}
            for name, val in zip(COLS, raw):
                if name == "ts":
                    rec[name] = val.strip()
                else:
                    try:
                        rec[name] = float(val)
                    except ValueError:
                        rec[name] = None
            rows.append(rec)
    return rows


def within(ts, start, end):
    if start and ts < start:
        return False
    if end and ts > end:
        return False
    return True


def pct(seq, q):
    if not seq:
        return None
    s = sorted(seq)
    k = max(0, min(len(s) - 1, int(round(q * (len(s) - 1)))))
    return s[k]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--csv", default="/mnt/d/Project/REDMI/__wsl/p3/host_monitor.csv")
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--build", action="append", default=[],
                    help="build interval as START,END local HH:MM:SS")
    args = ap.parse_args()

    rows = [r for r in load(args.csv)
            if TS_RE.match(str(r["ts"])) and within(r["ts"], args.start, args.end)]
    if not rows:
        print("NO_SAMPLES")
        return 1

    pcts = [r["pct_commit"] for r in rows if r["pct_commit"] is not None]
    pg = [r["pagefile_peak_mb"] for r in rows if r["pagefile_peak_mb"] is not None]
    vm_commit = [r["vmmem_commit_mb"] for r in rows if r["vmmem_commit_mb"] is not None]
    avail = [r["avail_mb"] for r in rows if r["avail_mb"] is not None]

    gaps, prev = [], None
    for r in rows:
        try:
            t = dt.datetime.strptime(r["ts"], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if prev and (t - prev).total_seconds() > 30:
            gaps.append((prev.strftime("%H:%M:%S"),
                         t.strftime("%H:%M:%S"),
                         int((t - prev).total_seconds())))
        prev = t

    print(f"SAMPLES={len(rows)}  WINDOW={rows[0]['ts']} .. {rows[-1]['ts']}")
    print(f"DURATION_MIN={(dt.datetime.strptime(rows[-1]['ts'],'%Y-%m-%d %H:%M:%S') - dt.datetime.strptime(rows[0]['ts'],'%Y-%m-%d %H:%M:%S')).total_seconds()/60:.1f}")
    print(f"PCT_COMMIT min={min(pcts):.1f} p50={pct(pcts,0.5):.1f} p95={pct(pcts,0.95):.1f} max={max(pcts):.1f}")
    print(f"PCT>90={sum(1 for p in pcts if p>90)}/{len(pcts)}  PCT>95={sum(1 for p in pcts if p > 95)}/{len(pcts)}")
    print(f"PAGEFILE_PEAK max={max(pg):.0f}MB" if pg else "PAGEFILE_PEAK n/a")
    print(f"VMMEM_COMMIT max={max(vm_commit):.0f}MB p95={pct(vm_commit,0.95):.0f}MB")
    print(f"AVAIL_MB min={min(avail):.0f} p05={pct(avail,0.05):.0f}")
    if gaps:
        print("SAMPLE_GAPS:")
        for a, b, s in gaps:
            print(f"  {a} -> {b} ({s}s)")
    else:
        print("SAMPLE_GAPS: none > 30s")

    crashes = [r["crash_files"] for r in rows if r["crash_files"] is not None]
    transitions = []
    for i in range(1, len(rows)):
        a, b = rows[i - 1]["crash_files"], rows[i]["crash_files"]
        if a is not None and b is not None and b > a:
            transitions.append((rows[i]["ts"], int(b - a)))
    print(f"CRASH_FILES start={crashes[0]:.0f} end={crashes[-1]:.0f} transitions={len(transitions)}")
    for ts, n in transitions:
        print(f"  PANIC_SUSPECT {ts} +{n} dump(s)")

    for spec in args.build:
        try:
            a, b = spec.split(",")
        except ValueError:
            continue
        sel = [r["pct_commit"] for r in rows
               if r["pct_commit"] is not None and a <= r["ts"].split(" ")[1] <= b]
        if sel:
            print(f"BUILD {a}-{b}: samples={len(sel)} p50={pct(sel,0.5):.1f} max={max(sel):.1f}")
        else:
            print(f"BUILD {a}-{b}: no samples")
    return 0


if __name__ == "__main__":
    sys.exit(main())
