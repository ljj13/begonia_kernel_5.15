#!/usr/bin/env python3
"""Build a tiny arm64 initramfs (newc) with /init, /qtest and dev nodes.
No root privileges needed: device nodes are encoded directly in the newc stream.
"""
import argparse, gzip, os, stat, sys

def pad4(b):
    return b + b"\x00" * ((4 - len(b) % 4) % 4)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--init", required=True)
    ap.add_argument("--qtest", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    init_data = open(a.init, "rb").read()
    qtest_data = open(a.qtest, "rb").read()
    entries = []
    ino = 1
    def add(name, mode, uid, gid, data=b"", rdev=0):
        nonlocal ino
        entries.append((ino, name, mode, uid, gid, data, os.major(rdev), os.minor(rdev)))
        ino += 1
    add("dev", stat.S_IFDIR | 0o755, 0, 0)
    add("proc", stat.S_IFDIR | 0o555, 0, 0)
    add("sys", stat.S_IFDIR | 0o555, 0, 0)
    add("tmp", stat.S_IFDIR | 0o1777, 0, 0)
    add("init", stat.S_IFREG | 0o755, 0, 0, init_data)
    add("qtest", stat.S_IFREG | 0o755, 0, 0, qtest_data)
    add("dev/console", stat.S_IFCHR | 0o600, 0, 0, rdev=os.makedev(5, 1))
    add("dev/null", stat.S_IFCHR | 0o666, 0, 0, rdev=os.makedev(1, 3))
    add("dev/kmsg", stat.S_IFCHR | 0o600, 0, 0, rdev=os.makedev(1, 11))
    out = bytearray()
    for ino, name, mode, uid, gid, data, rdev_major, rdev_minor in entries:
        nm = name.encode() + b"\x00"
        hdr = ("070701" + "".join(f"{x:08x}" for x in (
            ino, mode, uid, gid, 1, 0, len(data), 0, 0, rdev_major, rdev_minor, len(nm), 0))).encode()
        nm_pad = b"\x00" * ((4 - (len(hdr) + len(nm)) % 4) % 4)
        out += hdr + nm + nm_pad + pad4(data)
    trailer_hdr = "070701" + "".join(f"{x:08x}" for x in (0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 11, 0))
    trailer = trailer_hdr.encode() + b"TRAILER!!!\x00"
    out += trailer + b"\x00" * ((4 - len(trailer) % 4) % 4)
    with open(a.out, "wb") as raw:
        with gzip.GzipFile(filename="", mode="wb", compresslevel=9, mtime=0, fileobj=raw) as f:
            f.write(out)
    print(f"WROTE {a.out} ({os.path.getsize(a.out)} bytes, {len(entries)} entries)")

if __name__ == "__main__":
    main()
