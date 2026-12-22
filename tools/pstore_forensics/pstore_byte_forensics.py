#!/usr/bin/env python3
"""Byte-level, evidence-preserving pstore/ramoops console forensics.

This tool never "repairs" or guesses missing bytes.  It records hashes and
byte-level damage indicators, then only returns lines that are syntactically
complete (a kernel timestamp prefix and a newline).  Anything else is reported
as unrecoverable evidence instead of being reconstructed.
"""
import argparse
import collections
import hashlib
import json
import math
import re
import sys

LINE_RE = re.compile(rb"^\[\s*\d+\.\d+\]\[[^\]]{1,16}\] .+\n$")
TRACE_RE = re.compile(rb"^\[\s*\d+\.\d+\]")


def analyze(path):
    with open(path, "rb") as f:
        raw = f.read()
    counts = collections.Counter(raw)
    total = max(1, len(raw))
    entropy = 0.0
    for _, n in counts.items():
        p = n / total
        entropy -= p * math.log2(p)
    lines = raw.split(b"\n")
    complete = [ln + b"\n" for ln in lines if LINE_RE.match(ln + b"\n")]
    trace_prefix = sum(1 for ln in lines if TRACE_RE.match(ln))
    ascii_text = bytes(b if 32 <= b < 127 else 32 for b in raw)
    markers = {}
    for marker in (b"Booting Linux", b"Linux version", b"BEGONIA",
                   b"BAT", b"NOVATEK", b"UDC", b"pstore", b"ramoops"):
        markers[marker.decode()] = ascii_text.count(marker)
    sample = ascii_text[:240].decode("ascii")
    return {
        "schema": "begonia-pstore-byte-forensics/1",
        "path": path,
        "size": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "printable_bytes": sum(1 for b in raw if 32 <= b < 127),
        "nul_bytes": counts.get(0, 0),
        "control_bytes": sum(n for b, n in counts.items()
                             if b < 32 and b not in (9, 10, 13)),
        "high_bytes": sum(n for b, n in counts.items() if b >= 128),
        "shannon_entropy_bits_per_byte": round(entropy, 4),
        "total_lines": len(lines) - 1,
        "syntactically_complete_kernel_lines": len(complete),
        "lines_with_timestamp_prefix": trace_prefix,
        "marker_ascii_projection_counts": markers,
        "sample_ascii_projection": sample,
        "recovered_complete_lines": [ln.decode("ascii", "backslashreplace")
                                     for ln in complete],
        "recovered_complete_line_count": len(complete),
        "recovery_conclusion": (
            "complete lines validated" if complete else
            "no syntactically complete kernel lines; bytes are corrupt and "
            "cannot be reconstructed without guessing"
        ),
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("path")
    ap.add_argument("--json")
    args = ap.parse_args(argv)
    report = analyze(args.path)
    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            f.write(text + "\n")
    print(json.dumps({k: v for k, v in report.items()
                      if k != "recovered_complete_lines"}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
