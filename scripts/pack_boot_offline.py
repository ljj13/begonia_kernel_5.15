#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0
"""P2.9 / P2.10 offline boot-image round-trip and experimental packer.

This tool is OFFLINE ONLY. It reads a real stock boot image from the host
mirror (/mnt/d/Project/REDMI/__boot_stock.img), reproduces it byte-for-byte
through the AOSP mkbootimg reference implementation (falling back to a small
self-contained header-v2 writer), and can pack an experimental image that is
explicitly marked OFFLINE_ONLY / UNTESTED.

It never touches a device, never writes to artifacts/, never invokes fastboot
and never emits flashing instructions.

Usage:
  scripts/pack_boot_offline.py --roundtrip [--stock IMG] [--out DIR]
  scripts/pack_boot_offline.py --pack --kernel FILE [--ramdisk FILE]
                               [--dtb FILE] [--out DIR]
                               [--mtk-image-gz-dtb]

Exit codes: 0 = OK / PASS, 1 = verification failure or error,
            3 = SKIP (required input artifacts are absent).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import struct
import subprocess
import sys
import tempfile
from datetime import datetime

MAGIC = b"ANDROID!"
BOOT_NAME_SIZE = 16
BOOT_ARGS_SIZE = 512
BOOT_EXTRA_ARGS_SIZE = 1024
V0_SIZE = 1632  # sizeof(struct boot_img_hdr) without v1/v2 extensions
V1_SIZE = 1648
V2_SIZE = 1660

STOCK_DEFAULT = "/mnt/d/Project/REDMI/__boot_stock.img"
WS = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
OUT_DEFAULT = os.path.join(WS, "logs", "offline", "boot")
DIST_DEFAULT = os.path.join(WS, "artifacts", "dist_begonia")
PARTITION_LIMIT = 64 * 1024 * 1024

# Field order used for the header comparison table.
FIELDS = [
    "kernel_size", "kernel_addr",
    "ramdisk_size", "ramdisk_addr",
    "second_size", "second_addr",
    "tags_addr", "page_size",
    "header_version", "os_version_raw",
    "name", "cmdline", "id", "extra_cmdline",
    "recovery_dtbo_size", "recovery_dtbo_offset", "header_size",
    "dtb_size", "dtb_addr",
]


def align(n: int, page: int) -> int:
    return (n + page - 1) // page * page


def u32(buf: bytes, off: int) -> int:
    return struct.unpack_from("<I", buf, off)[0]


def u64(buf: bytes, off: int) -> int:
    return struct.unpack_from("<Q", buf, off)[0]


def sha256b(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hexs(value: int) -> str:
    return "0x%08x" % value if value <= 0xFFFFFFFF else "0x%016x" % value


def parse_os_version(raw: int):
    a = (raw >> 25) & 0x7F
    b = (raw >> 18) & 0x7F
    c = (raw >> 11) & 0x7F
    return a, b, c


def parse_os_patch(raw: int):
    year = 2000 + ((raw >> 4) & 0x7F)
    month = raw & 0x0F
    return year, month


def boot_field_count(page: int, sizes: list) -> int:
    """Header pages + one page per non-zero payload (used for recovery offset)."""
    pages = 1
    for size in sizes:
        pages += (size + page - 1) // page
    return pages


def parse_boot(path: str) -> dict:
    with open(path, "rb") as fh:
        data = fh.read()
    if len(data) < V0_SIZE or data[:8] != MAGIC:
        raise ValueError(f"{path}: not an Android boot image (magic/length)")
    h = {
        "path": path,
        "file_size": len(data),
        "kernel_size": u32(data, 0x08),
        "kernel_addr": u32(data, 0x0C),
        "ramdisk_size": u32(data, 0x10),
        "ramdisk_addr": u32(data, 0x14),
        "second_size": u32(data, 0x18),
        "second_addr": u32(data, 0x1C),
        "tags_addr": u32(data, 0x20),
        "page_size": u32(data, 0x24),
        "header_version": u32(data, 0x28),
        "os_version_raw": u32(data, 0x2C),
        "name": data[0x30:0x40].split(b"\0", 1)[0].decode("latin-1", "replace"),
        "cmdline": data[0x40:0x240].split(b"\0", 1)[0].decode("latin-1", "replace"),
        "id": data[0x240:0x260].hex(),
        "extra_cmdline": data[0x260:0x660].split(b"\0", 1)[0].decode("latin-1", "replace"),
        "recovery_dtbo_size": 0,
        "recovery_dtbo_offset": 0,
        "header_size": V0_SIZE,
        "dtb_size": 0,
        "dtb_addr": 0,
    }
    hv = h["header_version"]
    if hv > 2:
        raise ValueError(f"{path}: unsupported boot header version {hv}")
    if hv >= 1:
        if len(data) < V1_SIZE:
            raise ValueError(f"{path}: truncated v1 header")
        h["recovery_dtbo_size"] = u32(data, 0x660)
        h["recovery_dtbo_offset"] = u64(data, 0x664)
        h["header_size"] = u32(data, 0x66C)
    if hv >= 2:
        if len(data) < V2_SIZE:
            raise ValueError(f"{path}: truncated v2 header")
        h["dtb_size"] = u32(data, 0x670)
        h["dtb_addr"] = u64(data, 0x674)

    page = h["page_size"]
    if page <= 0 or (page & (page - 1)) != 0:
        raise ValueError(f"{path}: bogus page_size {page}")
    h["page_size"] = page

    o_kernel = page
    o_ramdisk = o_kernel + align(h["kernel_size"], page)
    o_second = o_ramdisk + align(h["ramdisk_size"], page)
    o_recovery = o_second + align(h["second_size"], page)
    o_dtb = o_recovery + align(h["recovery_dtbo_size"], page)
    end = o_dtb + align(h["dtb_size"], page)
    if end > len(data):
        raise ValueError(
            f"{path}: header declares {end} bytes but file has {len(data)}"
        )

    h["offsets"] = {
        "kernel": o_kernel,
        "ramdisk": o_ramdisk,
        "second": o_second,
        "recovery_dtbo": o_recovery,
        "dtb": o_dtb,
        "end": end,
    }

    def cut(start, size):
        return data[start:start + size]

    pl = {
        "kernel": cut(o_kernel, h["kernel_size"]),
        "ramdisk": cut(o_ramdisk, h["ramdisk_size"]),
        "second": cut(o_second, h["second_size"]),
        "recovery": cut(o_recovery, h["recovery_dtbo_size"]),
        "dtb": cut(o_dtb, h["dtb_size"]),
    }
    h["payloads"] = pl
    h["image"] = data[:end]
    h["raw_data"] = data
    return h


def os_strings(h: dict):
    a, b, c = parse_os_version(h["os_version_raw"])
    year, month = parse_os_patch(h["os_version_raw"])
    return f"{a}.{b}.{c}", f"{year:04d}-{month:02d}"


def parse_avb_footer(data: bytes):
    if len(data) < 64:
        return None
    tail = data[-64:]
    if tail[:4] != b"AVBf":
        return None
    # avbtool writes the footer in network byte order ('!4s2L3Q').
    major, minor, orig, vb_off, vb_size = struct.unpack_from("!IIQQQ", tail, 4)
    return {
        "version_major": major,
        "version_minor": minor,
        "original_image_size": orig,
        "vbmeta_offset": vb_off,
        "vbmeta_size": vb_size,
    }


def print_fields(h: dict) -> None:
    a, b, c = parse_os_version(h["os_version_raw"])
    year, month = parse_os_patch(h["os_version_raw"])
    print(f"HEADER_VERSION={h['header_version']}")
    print(f"HEADER_SIZE_FIELD={h['header_size']}")
    print(f"PAGE_SIZE={h['page_size']}")
    for name in FIELDS:
        value = h[name]
        if name in ("kernel_addr", "ramdisk_addr", "second_addr", "tags_addr",
                    "dtb_addr"):
            shown = hexs(value)
        elif name == "os_version_raw":
            shown = f"{hexs(value)} (Android {a}.{b}.{c}, patch {year:04d}-{month:02d})"
        elif name in ("id",):
            shown = value
        else:
            shown = value
        print(f"FIELD {name}={shown}")
    print(f"FIELD cmdline_len={len(h['cmdline'])}")
    print(f"IMAGE_DECLARED_BYTES={h['offsets']['end']}")
    for key in ("kernel", "ramdisk", "second", "recovery_dtbo", "dtb"):
        if key == "recovery_dtbo":
            off = h["offsets"]["recovery_dtbo"]
            size = h["recovery_dtbo_size"]
            digest = sha256b(h["payloads"]["recovery"])
        elif key == "dtb":
            off = h["offsets"]["dtb"]
            size = h["dtb_size"]
            digest = sha256b(h["payloads"]["dtb"])
        else:
            off = h["offsets"][key]
            size = h[f"{key}_size"]
            digest = sha256b(h["payloads"][key])
        print(
            f"PAYLOAD {key} offset={hexs(off)} size={size} sha256={digest}"
        )


def find_mkbootimg() -> str | None:
    env = os.environ.get("MBOOTIMG")
    candidates = [
        os.path.join(WS, "logs", "bootchain", "packaging", "mkbootimg-src", "mkbootimg.py"),
        os.path.join(WS, "logs", "bootchain", "packaging", "mkbootimg.py"),
    ]
    if env:
        candidates.insert(0, env)
    for path in candidates:
        if os.path.isfile(path):
            return path
    return None


def derive_geometry(h: dict) -> dict:
    """Pick a base address and offsets that reproduce every header address."""
    kernel_addr = h["kernel_addr"]
    base = kernel_addr - 0x80000 if kernel_addr >= 0x80000 else 0
    page = h["page_size"]
    geom = {
        "base": base,
        "kernel_offset": kernel_addr - base,
        "ramdisk_offset": (h["ramdisk_addr"] - base) if h["ramdisk_addr"] else 0x07C80000,
        "second_offset": 0x00F00000,
        "tags_offset": (h["tags_addr"] - base) if h["tags_addr"] else 0x0BC80000,
        "dtb_offset": (h["dtb_addr"] - base) if h["dtb_addr"] else 0x0BC80000,
        "page": page,
    }
    for key in ("kernel_offset", "ramdisk_offset", "tags_offset", "dtb_offset"):
        if geom[key] < 0:
            raise ValueError(f"cannot derive {key} from header addresses")
    return geom


def repack_with_mkbootimg(h: dict, payloads: dict, mkbootimg: str,
                          workdir: str, out_path: str) -> None:
    if h["extra_cmdline"]:
        raise ValueError("stock extra_cmdline is not empty; mkbootimg CLI cannot set it")
    geom = derive_geometry(h)
    paths = {}
    for key in ("kernel", "ramdisk", "second", "recovery", "dtb"):
        name = "recovery_dtbo" if key == "recovery" else key
        path = os.path.join(workdir, name + ".bin")
        with open(path, "wb") as fh:
            fh.write(payloads[key])
        paths[key] = path
    osv, patch = os_strings(h)
    cmd = [
        sys.executable, mkbootimg,
        "--kernel", paths["kernel"],
        "--ramdisk", paths["ramdisk"],
        "--base", hex(geom["base"]),
        "--kernel_offset", hex(geom["kernel_offset"]),
        "--ramdisk_offset", hex(geom["ramdisk_offset"]),
        "--second_offset", hex(geom["second_offset"]),
        "--tags_offset", hex(geom["tags_offset"]),
        "--dtb_offset", hex(geom["dtb_offset"]),
        "--pagesize", str(geom["page"]),
        "--header_version", str(h["header_version"]),
        "--os_version", osv,
        "--os_patch_level", patch,
        "-o", out_path,
    ]
    if h["name"]:
        cmd += ["--board", h["name"]]
    if h["cmdline"]:
        cmd += ["--cmdline", h["cmdline"]]
    if h["second_size"]:
        cmd += ["--second", paths["second"]]
    if h["header_version"] >= 1 and h["recovery_dtbo_size"]:
        cmd += ["--recovery_dtbo", paths["recovery"]]
    if h["header_version"] >= 2:
        cmd += ["--dtb", paths["dtb"]]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise RuntimeError(
            "mkbootimg failed: " + (tail[-1] if tail else f"rc={proc.returncode}")
        )


def build_v2_bytes(payloads: dict, h: dict, geometry: dict,
                   cmdline: str = None, name: str = None,
                   extra_cmdline: str = None,
                   os_raw: int = None) -> bytes:
    """Self-contained boot header v2 writer mirroring AOSP mkbootimg."""
    kernel = payloads["kernel"]
    ramdisk = payloads["ramdisk"]
    second = payloads["second"]
    recovery = payloads["recovery"]
    dtb = payloads["dtb"]
    page = geometry["page"]
    if page <= 0 or (page & (page - 1)) != 0:
        raise ValueError("invalid page size")
    if h["header_version"] != 2:
        raise ValueError("internal writer only supports header v2")
    name_s = h["name"] if name is None else name
    cmdline_s = h["cmdline"] if cmdline is None else cmdline
    extra_s = h["extra_cmdline"] if extra_cmdline is None else extra_cmdline
    osv = h["os_version_raw"] if os_raw is None else os_raw

    sha = hashlib.sha1()
    for blob in (kernel, ramdisk, second, recovery, dtb):
        if blob:
            sha.update(blob)
            sha.update(struct.pack("<I", len(blob)))
        else:
            sha.update(struct.pack("<I", 0))
    img_id = sha.digest()

    hdr = bytearray()
    hdr += MAGIC
    hdr += struct.pack(
        "<10I",
        len(kernel),
        geometry["base"] + geometry["kernel_offset"],
        len(ramdisk),
        (geometry["base"] + geometry["ramdisk_offset"]) if ramdisk else 0,
        len(second),
        (geometry["base"] + geometry["second_offset"]) if second else 0,
        geometry["base"] + geometry["tags_offset"],
        page,
        h["header_version"],
        osv,
    )
    hdr += name_s.encode("latin-1", "replace")[:BOOT_NAME_SIZE].ljust(BOOT_NAME_SIZE, b"\0")
    hdr += cmdline_s.encode("latin-1", "replace")[:BOOT_ARGS_SIZE - 1].ljust(BOOT_ARGS_SIZE, b"\0")
    hdr += img_id + b"\0" * 12
    hdr += extra_s.encode("latin-1", "replace")[:BOOT_EXTRA_ARGS_SIZE - 1].ljust(BOOT_EXTRA_ARGS_SIZE, b"\0")
    if recovery:
        recovery_off = page * boot_field_count(page, [len(kernel), len(ramdisk), len(second)])
        hdr += struct.pack("<I", len(recovery))
        hdr += struct.pack("<Q", recovery_off)
    else:
        hdr += struct.pack("<I", 0)
        hdr += struct.pack("<Q", 0)
    hdr += struct.pack("<I", V2_SIZE)
    hdr += struct.pack("<I", len(dtb))
    hdr += struct.pack("<Q", geometry["base"] + geometry["dtb_offset"])
    assert len(hdr) == V2_SIZE, len(hdr)

    out = bytearray(hdr)
    out += b"\0" * (align(len(out), page) - len(out))
    for blob in (kernel, ramdisk, second, recovery, dtb):
        out += blob
        out += b"\0" * (align(len(blob), page) - len(blob))
    return bytes(out)


def write_report(outdir: str, lines: list) -> str:
    os.makedirs(outdir, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = os.path.join(outdir, f"report_{stamp}.txt")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


def compare_images(stock: dict, rebuilt: dict):
    diffs = []
    for name in FIELDS:
        if stock[name] != rebuilt[name]:
            diffs.append((name, stock[name], rebuilt[name]))
    payload_diffs = []
    for key in ("kernel", "ramdisk", "second", "recovery", "dtb"):
        if sha256b(stock["payloads"][key]) != sha256b(rebuilt["payloads"][key]):
            payload_diffs.append(key)
    bytes_equal = stock["image"] == rebuilt["image"]
    first_diff = None
    if not bytes_equal:
        limit = min(len(stock["image"]), len(rebuilt["image"]))
        for i in range(limit):
            if stock["image"][i] != rebuilt["image"][i]:
                first_diff = i
                break
        if first_diff is None:
            first_diff = limit
    return diffs, payload_diffs, bytes_equal, first_diff


def cmd_roundtrip(args) -> int:
    stock_path = os.path.abspath(args.stock)
    if not os.path.isfile(stock_path):
        print("MODE=roundtrip")
        print(f"ROUNDTRIP_STATUS=SKIP")
        print(f"ROUNDTRIP_REASON=stock image not found: {stock_path}")
        return 3
    try:
        stock = parse_boot(stock_path)
    except ValueError as exc:
        print("MODE=roundtrip")
        print("ROUNDTRIP_STATUS=FAIL")
        print(f"ROUNDTRIP_REASON={exc}")
        return 1

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    outdir = os.path.join(os.path.abspath(args.out), f"roundtrip_{stamp}")
    os.makedirs(outdir, exist_ok=True)
    lines = [
        "=== pack_boot_offline.py round-trip (OFFLINE ONLY) ===",
        f"DATE={stamp}",
        f"STOCK={stock_path}",
        f"STOCK_BYTES={stock['file_size']}",
        f"STOCK_SHA256={sha256b(stock['raw_data'])}",
        "",
    ]

    def emit(text=""):
        print(text)
        lines.append(text)

    emit("MODE=roundtrip")
    # Capture print_fields output into the report as well.
    from io import StringIO
    import contextlib
    buf = StringIO()
    with contextlib.redirect_stdout(buf):
        print_fields(stock)
    for line in buf.getvalue().splitlines():
        emit(line)

    print(f"IMAGE_SHA256={sha256b(stock['image'])}")
    lines.append(f"IMAGE_SHA256={sha256b(stock['image'])}")

    avb = parse_avb_footer(stock["raw_data"])
    if avb:
        vb_off, vb_size = avb["vbmeta_offset"], avb["vbmeta_size"]
        vb_blob = stock["raw_data"][vb_off:vb_off + vb_size]
        emit(
            "AVB_FOOTER=present magic=AVBf "
            f"version={avb['version_major']}.{avb['version_minor']} "
            f"original_image_size={avb['original_image_size']} "
            f"vbmeta_offset={vb_off} vbmeta_size={vb_size} "
            f"vbmeta_sha256={sha256b(vb_blob)}"
        )
        outside = stock["raw_data"][stock["offsets"]["end"]:vb_off]
        after_vbmeta = stock["raw_data"][vb_off + vb_size:]
        tail_body = after_vbmeta[:-64] if len(after_vbmeta) >= 64 else b""
        emit(f"PARTITION_TOTAL_BYTES={stock['file_size']}")
        emit(f"PARTITION_PADDING_BYTES_BEFORE_VBMETA={len(outside)}")
        emit(f"PARTITION_PADDING_ZERO={outside == bytes(len(outside))}")
        emit(f"PARTITION_TAIL_BYTES_AFTER_VBMETA={len(after_vbmeta)}")
        emit(f"PARTITION_TAIL_BODY_ZERO={tail_body == bytes(len(tail_body))}")
        emit(f"AVB_FOOTER_BYTES=64")
        emit(f"AVB_VBMETA_FILE_OFFSET={vb_off}")
    else:
        emit("AVB_FOOTER=absent")

    rebuilt_path = None
    engine = "internal-v2"
    mk = find_mkbootimg()
    if mk:
        try:
            with tempfile.TemporaryDirectory(prefix="bootrt_") as tmp:
                candidate = os.path.join(tmp, "boot.img")
                repack_with_mkbootimg(stock, stock["payloads"], mk, tmp, candidate)
                built = parse_boot(candidate)
                rebuilt_path = os.path.join(outdir, "rebuilt_boot.img")
                with open(rebuilt_path, "wb") as fh:
                    fh.write(built["raw_data"])
                engine = "mkbootimg-src"
        except Exception as exc:  # fall back to the built-in writer
            emit(f"MKBOOTIMG_FALLBACK_REASON={exc}")
    if rebuilt_path is None:
        geometry = derive_geometry(stock)
        data = build_v2_bytes(stock["payloads"], stock, geometry)
        rebuilt_path = os.path.join(outdir, "rebuilt_boot.img")
        with open(rebuilt_path, "wb") as fh:
            fh.write(data)
    rebuilt = parse_boot(rebuilt_path)

    emit(f"REBUILD_ENGINE={engine}")
    emit(f"REBUILT={rebuilt_path}")
    emit(f"REBUILT_BYTES={rebuilt['file_size']}")

    diffs, payload_diffs, bytes_equal, first_diff = compare_images(stock, rebuilt)
    emit(f"ROUNDTRIP_FIELDS={len(FIELDS) - len(diffs)}/{len(FIELDS)}")
    for name, old, new in diffs:
        emit(f"FIELD_DIFF {name}: stock={old!r} rebuilt={new!r}")
    emit(f"ROUNDTRIP_PAYLOADS_MATCH={'yes' if not payload_diffs else 'no'}")
    if payload_diffs:
        emit(f"PAYLOAD_DIFF={' '.join(payload_diffs)}")
    if bytes_equal:
        emit("ROUNDTRIP_BYTES=IDENTICAL")
    else:
        emit(f"ROUNDTRIP_BYTES=DIFFERS first_diff_offset={hexs(first_diff)}")
    for key in ("kernel", "ramdisk", "second", "recovery", "dtb"):
        emit(f"ROUNDTRIP_{key.upper()}_SHA256_MATCH="
             f"{'yes' if sha256b(stock['payloads'][key]) == sha256b(rebuilt['payloads'][key]) else 'no'}")

    declared_ok = bytes_equal and not diffs and not payload_diffs
    if declared_ok:
        emit("ROUNDTRIP_VERDICT=ROUNDTRIP_IDENTICAL")
        emit("ROUNDTRIP_STATUS=PASS")
    else:
        emit("ROUNDTRIP_VERDICT=ROUNDTRIP_DIFFERS")
        emit("ROUNDTRIP_STATUS=FAIL")

    report = write_report(outdir, lines)
    print(f"REPORT={report}")
    print(f"ROUNDTRIP_STATUS={'PASS' if declared_ok else 'FAIL'}")
    return 0 if declared_ok else 1


def detect_kernel_format(blob: bytes) -> str:
    if blob[:2] == b"\x1f\x8b":
        return "gzip"
    if blob[:4] in (b"\x04\x22\x4d\x18", b"\x02\x21\x4c\x18"):
        return "lz4"
    if len(blob) > 60 and blob[56:60] == b"ARM\x64":
        return "arm64-image"
    if blob[:4] == b"\x7fELF":
        return "elf"
    return "unknown"


def find_kernel_candidate(dist: str) -> str | None:
    names = ["Image.gz", "Image.lz4", "Image"]
    for name in names:
        direct = os.path.join(dist, name)
        if os.path.isfile(direct) and os.path.getsize(direct) > 0:
            return direct
    for root, _dirs, files in os.walk(dist):
        for name in names:
            if name in files:
                path = os.path.join(root, name)
                if os.path.getsize(path) > 0:
                    return path
    return None


def cmd_pack(args) -> int:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    outdir = os.path.join(os.path.abspath(args.out), f"pack_{stamp}")
    lines = ["=== pack_boot_offline.py experimental pack (OFFLINE ONLY / UNTESTED) ===",
             f"DATE={stamp}"]

    def emit(text=""):
        print(text)
        lines.append(text)

    emit("MODE=pack")
    stock_path = os.path.abspath(args.stock)
    if not os.path.isfile(stock_path):
        emit("PACK_STATUS=SKIP")
        emit(f"PACK_MISSING=stock image {stock_path}")
        return 3
    stock = parse_boot(stock_path)
    cmdline_appended = ""
    if args.append_cmdline:
        cmdline_appended = args.append_cmdline.strip()
        base_cmdline = stock["cmdline"].strip()
        new_cmdline = (base_cmdline + " " + cmdline_appended).strip() if base_cmdline else cmdline_appended
        if len(new_cmdline.encode("utf-8")) > BOOT_ARGS_SIZE - 1:
            emit("PACK_STATUS=SKIP")
            emit("PACK_MISSING=cmdline exceeds BOOT_ARGS_SIZE-1 (%d bytes)" % (BOOT_ARGS_SIZE - 1))
            return 3
        stock["cmdline"] = new_cmdline
    if stock["header_version"] != 2:
        emit("PACK_STATUS=SKIP")
        emit(f"PACK_MISSING=stock header_version={stock['header_version']} (only v2 supported)")
        return 3

    kernel_path = args.kernel or find_kernel_candidate(os.path.abspath(args.dist))
    missing = []
    if not kernel_path or not os.path.isfile(kernel_path):
        missing.append("kernel: no Image.gz/Image.lz4/Image in " + os.path.abspath(args.dist))
    ramdisk_path = args.ramdisk
    if ramdisk_path and not os.path.isfile(ramdisk_path):
        missing.append(f"ramdisk: {ramdisk_path} not found")
    dtb_path = args.dtb
    if dtb_path and not os.path.isfile(dtb_path):
        missing.append(f"dtb: {dtb_path} not found")
    if missing:
        emit("PACK_STATUS=SKIP")
        for item in missing:
            emit(f"PACK_MISSING={item}")
        return 3

    with open(kernel_path, "rb") as fh:
        kernel_blob = fh.read()
    kernel_format = detect_kernel_format(kernel_blob)
    if ramdisk_path:
        with open(ramdisk_path, "rb") as fh:
            ramdisk_blob = fh.read()
        ramdisk_src = os.path.abspath(ramdisk_path)
    else:
        ramdisk_blob = stock["payloads"]["ramdisk"]
        ramdisk_src = stock_path + "#ramdisk"
    if dtb_path:
        with open(dtb_path, "rb") as fh:
            dtb_blob = fh.read()
        dtb_src = os.path.abspath(dtb_path)
    else:
        dtb_blob = stock["payloads"]["dtb"]
        dtb_src = stock_path + "#dtb"

    geometry = derive_geometry(stock)
    mtk_append = args.mtk_image_gz_dtb
    kernel_payload = kernel_blob + (dtb_blob if mtk_append else b"")
    payloads = {
        "kernel": kernel_payload,
        "ramdisk": ramdisk_blob,
        "second": b"",
        "recovery": b"",
        "dtb": dtb_blob,
    }
    tmp_dir = tempfile.mkdtemp(prefix="bootpack_")
    image_path = os.path.join(outdir, "boot_EXPERIMENTAL_OFFLINE_ONLY.img")
    os.makedirs(outdir, exist_ok=True)
    engine = "internal-v2"
    try:
        mk = find_mkbootimg()
        if mk:
            try:
                repack_with_mkbootimg(stock, payloads, mk, tmp_dir, image_path)
                engine = "mkbootimg-src"
            except Exception as exc:
                emit(f"MKBOOTIMG_FALLBACK_REASON={exc}")
        if engine == "internal-v2":
            data = build_v2_bytes(payloads, stock, geometry)
            with open(image_path, "wb") as fh:
                fh.write(data)
    finally:
        for name in os.listdir(tmp_dir):
            try:
                os.unlink(os.path.join(tmp_dir, name))
            except OSError:
                pass
        try:
            os.rmdir(tmp_dir)
        except OSError:
            pass

    built = parse_boot(image_path)
    emit(f"STOCK={stock_path}")
    emit(f"KERNEL_SRC={os.path.abspath(kernel_path)}")
    emit(f"KERNEL_FORMAT={kernel_format}")
    emit(f"KERNEL_BYTES={len(kernel_blob)}")
    emit(f"KERNEL_PAYLOAD_BYTES={len(kernel_payload)}")
    emit(f"RAMDISK_SRC={ramdisk_src}")
    emit(f"RAMDISK_BYTES={len(ramdisk_blob)}")
    emit(f"DTB_SRC={dtb_src}")
    emit(f"DTB_BYTES={len(dtb_blob)}")
    emit(f"MTK_TRAILING_DTB_IN_KERNEL={'yes' if mtk_append else 'no'}")
    emit(f"BUILD_ENGINE={engine}")
    emit(f"PACK_IMAGE={image_path}")
    emit(f"PACK_BYTES={os.path.getsize(image_path)}")

    geom_match = 0
    for key in ("page_size", "header_version", "kernel_addr", "ramdisk_addr",
                "tags_addr", "dtb_addr"):
        if stock[key] == built[key]:
            geom_match += 1
        else:
            emit(f"GEOMETRY_DIFF {key}: stock={stock[key]} rebuilt={built[key]}")
    emit(f"PACK_GEOMETRY_MATCH={geom_match}/6")
    emit(f"PACK_OS_VERSION={os_strings(stock)[0]} PACK_OS_PATCH={os_strings(stock)[1]}")
    emit(f"PACK_CMDLINE={stock['cmdline']}")
    emit(f"PACK_CMDLINE_APPENDED={cmdline_appended or '<none>'}")
    limit = PARTITION_LIMIT
    emit(f"PACK_PARTITION_LIMIT={limit}")
    emit(f"PACK_BUDGET={'OK' if built['file_size'] <= limit else 'OVER'}")
    emit(f"PACK_MARGIN_BYTES={limit - built['file_size']}")
    if kernel_format != "gzip":
        emit("PACK_WARN=kernel payload is %s; MTK LK v2 path typically decompresses gzip"
             % kernel_format)
    if mtk_append:
        emit("PACK_WARN=trailing DTB appended to kernel blob (Stock-style Image.gz-dtb)")

    readme = os.path.join(outdir, "README_OFFLINE.md")
    with open(readme, "w", encoding="utf-8") as fh:
        fh.write(README_TEMPLATE.format(
            stamp=stamp,
            stock=stock_path,
            declared=stock["offsets"]["end"],
            kernel=os.path.abspath(kernel_path),
            kfmt=kernel_format,
            kbytes=len(kernel_blob),
            ramdisk=ramdisk_src,
            rbytes=len(ramdisk_blob),
            dtb=dtb_src,
            dbytes=len(dtb_blob),
            image=image_path,
            ibytes=os.path.getsize(image_path),
            geometry=geometry,
            osv=os_strings(stock)[0],
            patch=os_strings(stock)[1],
            cmdline=stock["cmdline"],
            mtk="是" if mtk_append else "否",
        ))
    emit(f"README={readme}")
    emit("PACK_STATUS=OK")
    report = write_report(outdir, lines)
    print(f"REPORT={report}")
    return 0


README_TEMPLATE = """# OFFLINE_ONLY · UNTESTED — 离线实验启动镜像

- 生成时间：{stamp}
- 生成工具：`scripts/pack_boot_offline.py`
- 源镜像：`{stock}`（64 MiB 完整分区镜像；其声明 boot 镜像为前 {declared} 字节）
- 本镜像：`{image}`（{ibytes} 字节）

## 强制警告

本目录内容仅用于离线分析与受控的后续验证，**不得刷入任何设备，也不得写入任何设备分区**。
本目录不提供任何刷机指令或刷机脚本。是否可用于真机，必须由 Lead 在独立评审后决定。

## 输入

| 项目 | 值 |
| --- | --- |
| 内核源文件 | `{kernel}` |
| 内核格式 | {kfmt}（{kbytes} 字节） |
| ramdisk | `{ramdisk}`（{rbytes} 字节） |
| DTB | `{dtb}`（{dbytes} 字节） |
| 内核尾部追加 DTB（Image.gz-dtb 约定） | {mtk} |

## 复用自原镜像的字段

- base=0x{geometry[base]:08x}, kernel_offset=0x{geometry[kernel_offset]:08x},
  ramdisk_offset=0x{geometry[ramdisk_offset]:08x},
  second_offset=0x{geometry[second_offset]:08x},
  tags_offset=0x{geometry[tags_offset]:08x},
  dtb_offset=0x{geometry[dtb_offset]:08x}, page_size={geometry[page]}
- os_version={osv}, os_patch_level={patch}
- cmdline=`{cmdline}`

## 未验证事项

- 未经过任何真机、bootloader 或 fastboot 加载验证（本工具保持离线）。
- 未做 AVB 签名；原分区镜像末尾的 AVB footer/vbmeta 未复制，避免产生"伪签名"镜像。
- 本镜像不包含 vendor_boot / dtbo / vbmeta 分区内容。
"""


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Offline boot-image round-trip / experimental packer (never flashes).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--roundtrip", action="store_true",
                      help="reproduce the stock boot image from extracted fields")
    mode.add_argument("--pack", action="store_true",
                      help="pack an OFFLINE_ONLY experimental boot image")
    parser.add_argument("--stock", default=STOCK_DEFAULT,
                        help=f"stock boot image path (default: {STOCK_DEFAULT})")
    parser.add_argument("--kernel", help="kernel payload (Image.gz/Image.lz4/Image)")
    parser.add_argument("--ramdisk", help="ramdisk payload (default: stock ramdisk)")
    parser.add_argument("--dtb", help="DTB payload (default: stock declared DTB)")
    parser.add_argument("--dist", default=DIST_DEFAULT,
                        help=f"artifact dist dir used to auto-find kernel (default: {DIST_DEFAULT})")
    parser.add_argument("--out", default=OUT_DEFAULT,
                        help=f"output base dir (default: {OUT_DEFAULT})")
    parser.add_argument("--mtk-image-gz-dtb", action="store_true",
                        help="append --dtb to the kernel blob (stock-style Image.gz-dtb)")
    parser.add_argument("--append-cmdline", default=None,
                        help="append space-separated tokens to the stock boot header cmdline")
    args = parser.parse_args()
    if args.roundtrip == args.pack:
        parser.error("choose exactly one of --roundtrip or --pack")
    if args.roundtrip:
        return cmd_roundtrip(args)
    return cmd_pack(args)


if __name__ == "__main__":
    sys.exit(main())
