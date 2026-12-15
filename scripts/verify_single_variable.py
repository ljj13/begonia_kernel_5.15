#!/usr/bin/env python3
"""verify_single_variable.py

Prove that two offline boot images differ ONLY in the kernel cmdline
(and, if the packer derives it from the cmdline, the id field).
Every payload (kernel, ramdisk, second, recovery, dtb) and every
geometry/header field must be byte-for-byte identical.

Usage:
  python3 scripts/verify_single_variable.py --base A.img --new B.img \
      --expected-append "clk_ignore_unused" --json out.json
"""
import argparse
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import pack_boot_offline as P  # noqa: E402


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--new", required=True)
    ap.add_argument("--expected-append", default="")
    ap.add_argument("--image-gz", default="")
    ap.add_argument("--dtb", default="")
    ap.add_argument("--json", default="")
    args = ap.parse_args()

    a = P.parse_boot(args.base)
    b = P.parse_boot(args.new)

    pl_keys = ["kernel", "ramdisk", "second", "recovery", "dtb"]
    payloads = {
        "base": {k: {"size": len(a["payloads"][k]), "sha256": sha(a["payloads"][k])} for k in pl_keys},
        "new": {k: {"size": len(b["payloads"][k]), "sha256": sha(b["payloads"][k])} for k in pl_keys},
    }
    payload_equal = all(
        payloads["base"][k]["sha256"] == payloads["new"][k]["sha256"] for k in pl_keys
    )

    fields = [
        "file_size", "kernel_size", "kernel_addr", "ramdisk_size", "ramdisk_addr",
        "second_size", "second_addr", "tags_addr", "page_size", "header_version",
        "os_version_raw", "name", "extra_cmdline", "recovery_dtbo_size",
        "recovery_dtbo_offset", "header_size", "dtb_size", "dtb_addr", "id",
    ]
    field_diffs = {}
    for f in fields:
        if a[f] != b[f]:
            field_diffs[f] = {"base": a[f] if f != "id" else a[f][:16] + "…",
                              "new": b[f] if f != "id" else b[f][:16] + "…"}

    base_tokens = a["cmdline"].split()
    new_tokens = b["cmdline"].split()
    added = [t for t in new_tokens if t not in base_tokens]
    removed = [t for t in base_tokens if t not in new_tokens]
    expected = args.expected_append.split()
    cmdline_ok = (not removed) and set(added) == set(expected) and " ".join(base_tokens) + " " + " ".join(added) == " ".join(new_tokens) if expected else True
    # positional exact check: new == base + " " + expected
    exact_append = (" ".join(new_tokens) == " ".join(base_tokens + expected)) if expected else True

    # optional kernel payload composition check against dist artifacts
    compose = {}
    if args.image_gz and args.dtb:
        with open(args.image_gz, "rb") as fh:
            gz = fh.read()
        with open(args.dtb, "rb") as fh:
            dtb = fh.read()
        expect = gz + dtb
        compose = {
            "image_gz_bytes": len(gz),
            "image_gz_sha256": sha(gz),
            "dtb_bytes": len(dtb),
            "dtb_sha256": sha(dtb),
            "expected_kernel_payload_bytes": len(expect),
            "expected_kernel_payload_sha256": sha(expect),
            "base_matches": a["payloads"]["kernel"] == expect,
            "new_matches": b["payloads"]["kernel"] == expect,
        }

    structural_ok = True
    for f in fields:
        if f == "id":
            continue  # allowed derived field; reported, not failed
        if f in ("file_size",) and a[f] != b[f]:
            structural_ok = False
        if f in field_diffs and f not in ("id",):
            structural_ok = False
    id_diff = "id" in field_diffs
    verdict = "PASS" if (payload_equal and structural_ok and cmdline_ok and exact_append
                         and all(compose.get(x, True) for x in ("base_matches", "new_matches"))) else "FAIL"

    out = {
        "base": os.path.abspath(args.base),
        "new": os.path.abspath(args.new),
        "verdict": verdict,
        "image": {
            "base": {"file_size": len(a["raw_data"]), "sha256": sha(a["raw_data"])},
            "new": {"file_size": len(b["raw_data"]), "sha256": sha(b["raw_data"])},
        },
        "payloads": payloads,
        "payload_equal": payload_equal,
        "cmdline": {"base": a["cmdline"], "new": b["cmdline"],
                    "tokens_added": added, "tokens_removed": removed,
                    "expected_append": expected, "exact_append": exact_append,
                    "cmdline_equal": a["cmdline"] == b["cmdline"]},
        "field_diffs": field_diffs,
        "id_changed": id_diff,
        "structural_ok": structural_ok,
        "kernel_payload_composition": compose,
    }
    print("VERDICT=%s" % verdict)
    print("PAYLOADS_EQUAL=%s" % payload_equal)
    for k in pl_keys:
        print("PAYLOAD %s base=%s new=%s sha=%s" % (
            k, payloads["base"][k]["size"], payloads["new"][k]["size"],
            payloads["base"][k]["sha256"]))
    print("CMD_BASE=%s" % a["cmdline"])
    print("CMD_NEW=%s" % b["cmdline"])
    print("CMD_TOKENS_ADDED=%s" % added)
    print("CMD_TOKENS_REMOVED=%s" % removed)
    print("CMD_EXACT_APPEND=%s" % exact_append)
    print("FIELD_DIFFS=%s" % json.dumps(field_diffs, ensure_ascii=False))
    print("KERNEL_PAYLOAD_COMPOSITION=%s" % json.dumps(compose, ensure_ascii=False))
    print("IMAGE_BASE_SIZE=%d IMAGE_BASE_SHA256=%s" % (len(a["raw_data"]), sha(a["raw_data"])))
    print("IMAGE_NEW_SIZE=%d IMAGE_NEW_SHA256=%s" % (len(b["raw_data"]), sha(b["raw_data"])))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(out, fh, ensure_ascii=False, indent=2)
        print("JSON=%s" % os.path.abspath(args.json))
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
