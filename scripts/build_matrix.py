#!/usr/bin/env python3
"""Generate the P2.28 build-matrix table from build logs."""
import glob
import os
import re
import sys

WS = "/home/Fog/projects/begonia-gki-5.15"
LOGS = sorted(glob.glob(os.path.join(WS, "logs/device_build_*.log") + glob.glob(os.path.join(WS, "logs/repro_*.log"))))
PAT_ELAPSED = re.compile(r"elapsed: (\d+) s")
PAT_RSS = re.compile(r"RSS total (\d+) KB")
PAT_OK = re.compile(r"^(BUILD_OK|REPRO_BUILD_OK)$", re.M)


def summarize(path):
    text = open(path, encoding="utf-8", errors="replace").read()
    name = os.path.basename(path)
    m = re.search(r"remote-exec", text)
    elapsed = PAT_ELAPSED.findall(text)
    rss = PAT_RSS.findall(text)
    ok = "OK" if PAT_OK.search(text) else "FAIL/INCOMPLETE"
    return name, (elapsed[-1] if elapsed else "?"), (rss[-1] if rss else "?"), ok


def main():
    want = sys.argv[1:] or []
    rows = []
    for p in LOGS:
        name = os.path.basename(p)
        if want and not any(w in name for w in want):
            continue
        rows.append(summarize(p))
    print("| 构建 | 日志 | 耗时 | 峰值 RSS | 结果 |")
    print("|------|------|------|----------|------|")
    for name, elapsed, rss, ok in rows[-8:]:
        try:
            rss_mb = f"{int(rss)/1024:.0f} MiB"
        except ValueError:
            rss_mb = rss
        print(f"| {name} | `logs/{name}` | {elapsed} s | {rss_mb} | {ok} |")


if __name__ == "__main__":
    main()
