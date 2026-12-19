#!/usr/bin/env python3
"""Build a deterministic, self-contained newc cpio.gz for the P3-D.4.3 init.

The archive carries only:
  * the statically linked AArch64 /init,
  * empty mount-point directories,
  * static character-device nodes, including /dev/console.

Static nodes are essential because the target p3d3 kernel has
CONFIG_DEVTMPFS=n.  Device nodes are encoded directly as newc headers, so
this tool needs no root privileges, mknod, fakeroot, or host /dev access.
Nothing from the host userland (no busybox, libc, modules) is included.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import os
import stat
import struct
import sys
from typing import Dict, List, Tuple

NEWC_MAGIC = b"070701"
DIR = stat.S_IFDIR
REG = stat.S_IFREG
CHR = stat.S_IFCHR


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def align4(data: bytearray) -> None:
    data.extend(b"\0" * ((-len(data)) % 4))


def make_header(name: str, ino: int, mode: int, nlink: int, size: int = 0,
                rdevmajor: int = 0, rdevminor: int = 0) -> bytes:
    raw_name = name.encode("ascii") + b"\0"
    fields = (
        ino, mode, 0, 0, nlink, 0, size,
        0, 0, rdevmajor, rdevminor, len(raw_name), 0,
    )
    if len(fields) != 13:
        raise AssertionError("newc header needs 13 numeric fields")
    header = NEWC_MAGIC + b"".join(b"%08x" % value for value in fields)
    if len(header) != 110:
        raise AssertionError("bad newc header length")
    out = bytearray(header)
    out.extend(raw_name)
    align4(out)
    return bytes(out)


def build_entries(init_path: str) -> List[Dict[str, object]]:
    with open(init_path, "rb") as fh:
        init_blob = fh.read()
    if not init_blob.startswith(b"\x7fELF"):
        raise ValueError("init is not an ELF file: " + init_path)

    entries: List[Dict[str, object]] = []

    def add_dir(path: str, perm: int = 0o755) -> None:
        entries.append(dict(path=path, mode=DIR | perm, kind="dir",
                            nlink=2, size=0, data=b"",
                            rdev=(0, 0)))

    def add_chr(path: str, major: int, minor: int, perm: int) -> None:
        entries.append(dict(path=path, mode=CHR | perm, kind="char",
                            nlink=1, size=0, data=b"",
                            rdev=(major, minor)))

    # Kernel initramfs names are relative and have no leading slash.
    for directory in ("dev", "proc", "sys", "run", "run/usbdiag", "tmp"):
        add_dir(directory)
    entries.append(dict(path="init", mode=REG | 0o755, kind="file",
                        nlink=1, size=len(init_blob), data=init_blob,
                        rdev=(0, 0)))

    # Linux devices(5) and include/uapi/linux/major.h.  These are the same
    # nodes that init.c can recreate with mknod() if one is missing.
    static_nodes: Tuple[Tuple[str, int, int, int], ...] = (
        ("dev/console", 5, 1, 0o600),
        ("dev/null", 1, 3, 0o666),
        ("dev/zero", 1, 5, 0o666),
        ("dev/full", 1, 7, 0o666),
        ("dev/random", 1, 8, 0o666),
        ("dev/urandom", 1, 9, 0o666),
        ("dev/kmsg", 1, 11, 0o600),
        ("dev/ttyS0", 4, 64, 0o600),
        ("dev/ttyS1", 4, 65, 0o600),
    )
    for path, major, minor, perm in static_nodes:
        add_chr(path, major, minor, perm)
    return entries


def make_archive(entries: List[Dict[str, object]]) -> bytes:
    archive = bytearray()
    for ino, entry in enumerate(entries, start=1):
        major, minor = entry["rdev"]  # type: ignore[misc]
        archive.extend(make_header(
            str(entry["path"]), ino, int(entry["mode"]),
            int(entry["nlink"]), int(entry["size"]),
            int(major), int(minor)))
        blob = entry["data"]
        if blob:
            archive.extend(blob)
            align4(archive)
    archive.extend(make_header("TRAILER!!!", 0, 0, 1))
    # Traditional cpio media padding.  Linux stops at TRAILER!!!; GNU cpio
    # also accepts the zero-filled block padding after it.
    archive.extend(b"\0" * ((-len(archive)) % 512))
    return bytes(archive)


def make_gzip(archive: bytes) -> bytes:
    out = io.BytesIO()
    # Fixed timestamp and no embedded original filename make the output
    # reproducible for an unchanged init binary.
    with gzip.GzipFile(filename="", mode="wb", compresslevel=9, fileobj=out,
                       mtime=0) as gz:
        gz.write(archive)
    return out.getvalue()


def inventory(entries: List[Dict[str, object]], archive: bytes,
              gz: bytes) -> str:
    lines = [
        "# P3-D.4.3 begonia USB diagnostic initramfs inventory",
        "# format: newc cpio (SVR4 portable, no CRC) wrapped in gzip",
        "# gzip_bytes=%d gzip_sha256=%s" % (len(gz), sha256(gz)),
        "# cpio_bytes=%d cpio_sha256=%s" % (len(archive), sha256(archive)),
        "# owner uid:gid=0:0 mtime=0 for every entry; paths shown with leading /",
        "# TYPE  MODE    UID GID BYTES RDEV    SHA256                                                            PATH",
    ]
    for entry in entries:
        major, minor = entry["rdev"]  # type: ignore[misc]
        rdev = "%d:%d" % (major, minor) if entry["kind"] == "char" else "-"
        digest = sha256(entry["data"]) if entry["data"] else "-"  # type: ignore[arg-type]
        lines.append("%-5s %06o %5d %3d %7d %-7s %-64s /%s" % (
            entry["kind"], int(entry["mode"]), 0, 0, int(entry["size"]),
            rdev, digest, entry["path"]))
    return "\n".join(lines) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--init", required=True, help="static AArch64 init ELF")
    ap.add_argument("--out", required=True, help="output cpio.gz")
    ap.add_argument("--list", required=True, help="output text inventory")
    args = ap.parse_args()

    entries = build_entries(args.init)
    archive = make_archive(entries)
    gz = make_gzip(archive)
    if gzip.decompress(gz) != archive:
        raise RuntimeError("gzip round-trip mismatch")
    for path, data in ((args.out, gz), (args.list, inventory(entries, archive, gz).encode("utf-8"))):
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
    print("INITRAMFS_OK entries=%d cpio_bytes=%d gzip_bytes=%d" %
          (len(entries), len(archive), len(gz)))
    print("CPIO_SHA256=" + sha256(archive))
    print("GZIP_SHA256=" + sha256(gz))
    print("OUT=" + os.path.abspath(args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
