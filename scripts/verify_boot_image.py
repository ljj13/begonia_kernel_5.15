#!/usr/bin/env python3
"""Structural verification of a packed boot image against the stock image.

Usage:
  verify_boot_image.py --image IMG --stock STOCK --dtb BOARD.dtb --image-gz Image.gz [--json OUT]

Header v2 field offsets used here (the common off-by-4 trap):
  header_size            @1632
  recovery_dtbo_size     @1636
  recovery_dtbo_offset   @1640 (u64)
  dtb_size               @1648
  dtb_addr               @1652 (u64)
AOSP v2 writes dtb_size/dtb_addr only when a dtb payload is passed to mkbootimg,
which is why a "dtb_size=0" reading almost always means a wrong offset.
"""
import argparse, hashlib, json, struct, sys


def sha(b):
    return hashlib.sha256(b).hexdigest()


def head(d):
    page, = struct.unpack_from("<I", d, 36)
    hv, = struct.unpack_from("<I", d, 40)
    ksz, = struct.unpack_from("<I", d, 8)
    rsz, = struct.unpack_from("<I", d, 16)
    ssz, = struct.unpack_from("<I", d, 24)
    dtb_sz, = struct.unpack_from("<I", d, 1648)
    dtb_addr, = struct.unpack_from("<Q", d, 1652)
    return dict(page=page, hv=hv, ksz=ksz, rsz=rsz, ssz=ssz,
                dtb_sz=dtb_sz, dtb_addr=dtb_addr)


def layout(d):
    h = head(d)
    p = h["page"]
    al = lambda n: (n + p - 1) // p * p
    koff = p
    roff = koff + al(h["ksz"])
    soff = roff + al(h["rsz"])
    doff = soff + al(h["ssz"])
    dend = doff + h["dtb_sz"]
    return h, dict(kernel=(koff, koff + h["ksz"]), ramdisk=(roff, roff + h["rsz"]),
                   second=(soff, soff + h["ssz"]), dtb=(doff, dend), tail=(dend, len(d)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--image", required=True)
    ap.add_argument("--stock", required=True)
    ap.add_argument("--dtb", required=True)
    ap.add_argument("--image-gz", required=True)
    ap.add_argument("--json", default=None)
    a = ap.parse_args()

    d = open(a.image, "rb").read()
    s = open(a.stock, "rb").read()
    dtb = open(a.dtb, "rb").read()
    gz = open(a.image_gz, "rb").read()

    h, L = layout(d)
    hs, Ls = layout(s)
    checks = []

    def chk(name, ok, **ev):
        checks.append(dict(check=name, result="PASS" if ok else "FAIL", **ev))

    k = d[L["kernel"][0]:L["kernel"][1]]
    r = d[L["ramdisk"][0]:L["ramdisk"][1]]
    t = d[L["dtb"][0]:L["dtb"][1]]
    tail = d[L["tail"][0]:L["tail"][1]]

    chk("magic_ANDROID", d[:8] == b"ANDROID!")
    chk("header_version_2", h["hv"] == 2, hv=h["hv"])
    chk("page_size_2048", h["page"] == 2048, page=h["page"])
    chk("kernel_is_gzip", k[:2] == b"\x1f\x8b", head=k[:4].hex())
    chk("kernel_prefix_matches_image_gz", k[:len(gz)] == gz, prefix_bytes=len(gz))
    chk("kernel_trailing_is_board_dtb", k[len(gz):] == dtb, trail_bytes=len(dtb))
    chk("dtb_segment_declared", h["dtb_sz"] == len(dtb), dtb_size=h["dtb_sz"], file_dtb=len(dtb))
    chk("dtb_segment_matches_board_dtb", t == dtb, dtb_sha=sha(t)[:32])
    chk("dtb_addr_matches_stock", h["dtb_addr"] == hs["dtb_addr"],
        ours=hex(h["dtb_addr"]), stock=hex(hs["dtb_addr"]))
    chk("dtb_offset_page_aligned", L["dtb"][0] % h["page"] == 0, offset=L["dtb"][0])
    chk("ramdisk_matches_stock_payload",
        r == s[Ls["ramdisk"][0]:Ls["ramdisk"][1]], ramdisk_bytes=len(r), ramdisk_sha=sha(r)[:32])
    chk("tail_is_zero_padding", set(tail) <= {0}, tail_bytes=len(tail))
    # An AVB footer, if present, lives in the last 64 bytes of the image
    # (AvbFooter struct).  Do NOT search the whole file: compressed
    # kernel data can contain the 4 bytes "AVBf" by chance.
    chk("no_avb_footer", b"AVBf" not in d[-64:], note="AVB footer absent")
    chk("fits_partition_64MiB", len(d) <= 67108864, margin=67108864 - len(d))
    chk("stock_layout_same_shape", L["kernel"][0] == Ls["kernel"][0],
        stock_kernel_start=Ls["kernel"][0], stock_ramdisk_start=Ls["ramdisk"][0],
        stock_dtb_start=Ls["dtb"][0])

    res = {"image": a.image, "bytes": len(d), "sha256": sha(d),
           "layout": {n: {"start": v[0], "end": v[1], "bytes": v[1] - v[0]} for n, v in L.items()},
           "stock_layout": {n: {"start": v[0], "end": v[1], "bytes": v[1] - v[0]} for n, v in Ls.items()},
           "checks": checks,
           "passed": sum(1 for c in checks if c["result"] == "PASS"),
           "failed": sum(1 for c in checks if c["result"] == "FAIL")}
    res["verdict"] = "BOOT_IMAGE_STRUCTURE_PASS" if res["failed"] == 0 else "BOOT_IMAGE_STRUCTURE_FAIL"
    for c in checks:
        print(f"[{c['result']}] {c['check']}" + ("" if c["result"] == "PASS" else f" ev={c}"))
    print(f"layout={res['layout']}")
    print(f"stock_layout={res['stock_layout']}")
    print(f"{res['verdict']} passed={res['passed']}/{len(checks)}")
    if a.json:
        json.dump(res, open(a.json, "w"), indent=2)
        print(f"json={a.json}")
    return 0 if res["failed"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
