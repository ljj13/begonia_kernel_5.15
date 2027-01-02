#!/usr/bin/env python3
"""Independent offline verifier for the begonia independent diagnostic boot image.

Scope: Android boot v2 images whose ramdisk is NOT the stock ramdisk (the
independent diagnostic initramfs).  Ordinary Android boot candidates stay on
the strict `scripts/verify_boot_image.py` path, which requires
`ramdisk_matches_stock_payload`.  This tool is the separate, explicit
validation profile for diagnostic images: it never skips ramdisk validation;
it replaces "ramdisk equals stock" with exact checks on the expected built
diagnostic initramfs (exact SHA256, byte identity, every newc cpio member, the
/init entry, ELF static-linking facts and the declared runtime behaviour).

This tool imports neither the packer nor the initramfs builder and trusts no
report produced by them.  It parses the Android boot v2 header, recomputes the
AOSP v2 SHA-1 header id, the payload boundaries and every payload, unpacks the
gzip ramdisk, parses every newc cpio record, and inspects the /init ELF
program headers plus its embedded identity strings.  No device, adb, fastboot,
network or kernel is touched.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import stat
import struct
import subprocess
import sys
from typing import Any, Dict, List, Tuple

PARTITION_LIMIT = 64 * 1024 * 1024
BOOT_ARGS_SIZE = 512

DIR = stat.S_IFDIR
REG = stat.S_IFREG
CHR = stat.S_IFCHR

# Fixed diagnostic initramfs layout (tools/usb_diag_initramfs/tools/mk_initramfs.py).
EXPECTED_DIRS = {"dev", "proc", "sys", "run", "run/usbdiag", "tmp"}
EXPECTED_CHAR = {
    "dev/console": (0o600, 5, 1),
    "dev/null": (0o666, 1, 3),
    "dev/zero": (0o666, 1, 5),
    "dev/full": (0o666, 1, 7),
    "dev/random": (0o666, 1, 8),
    "dev/urandom": (0o666, 1, 9),
    "dev/kmsg": (0o600, 1, 11),
    "dev/ttyS0": (0o600, 4, 64),
    "dev/ttyS1": (0o600, 4, 65),
}

# Behaviour/identity constraints of the diagnostic init, per profile.
PROFILES: Dict[str, Dict[str, Any]] = {
    "usbdiag": {
        "version_marker": b"p3d6-usbdiag-2.0",
        "serial_marker": b"BEGONIA-P3D6-0001",
        "proto_marker": b"BEGONIA-DIAG",
        "readonly_marker": b"readonly=1",
        "required_cmdline_tokens": (
            "ignore_loglevel", "loglevel=8", "clk_ignore_unused", "cpuidle.off=1",
            "begonia.diag_level=2", "printk.devkmsg=on", "rdinit=/init",
            "usbdiag.timeout=600", "usbdiag.interval=5", "usbdiag.fulllog=60",
            "usbdiag.action=poweroff", "usbdiag.host_timeout=120",
        ),
        "forbidden_cmdline_tokens": ("init=/bin/sh", "androidboot.force_normal_boot"),
        "min_sim_tests": 4,
        "min_protocol_tests": 7,
    },
    # P3-D.8.2 combined debug image (tools/combined_diag_initramfs).  Same
    # wire identity as the USB diagnostic profile, plus the combined profile
    # markers emitted in HELLO/PROFILE lines and the SCREEN frame contract.
    "combined": {
        "version_marker": b"p3d6-usbdiag-2.0",
        "serial_marker": b"BEGONIA-P3D6-0001",
        "proto_marker": b"BEGONIA-DIAG",
        "readonly_marker": b"readonly=1",
        "extra_markers": (b"p3d9-combined", b"BEGONIA-COMBINED-0001",
                          b"SCREEN type=screen", b"dashboard_ready="),
        "required_cmdline_tokens": (
            "ignore_loglevel", "loglevel=8", "clk_ignore_unused", "cpuidle.off=1",
            "begonia.diag_level=2", "printk.devkmsg=on", "rdinit=/init",
            # P3-C.29: combined init now defaults to 1800/900.  Pin the
            # explicit v30.2 command line too: old 600/120 overrides would
            # still win over the new defaults and cut a 600s run short.
            "usbdiag.timeout=1800", "usbdiag.interval=5", "usbdiag.fulllog=60",
            "usbdiag.action=poweroff", "usbdiag.host_timeout=900", "usbdiag.proto=3",
        ),
        "forbidden_cmdline_tokens": ("init=/bin/sh", "androidboot.force_normal_boot"),
        "min_sim_tests": 4,
        "min_protocol_tests": 9,
    },
    # P3-E.8 v20.1 control initramfs (tools/v201_control_initramfs).
    "control": {
        "version_marker": b"p3e8-v201-control-1.0",
        "identity_markers": (b"BEGONIA-V201", b"begonia_dash2_usb",
                             b"begonia_boot_state", b"v201.timeout",
                             b"v201.milestones", b"MILESTONE"),
        "required_cmdline_tokens": (
            "ignore_loglevel", "loglevel=8", "clk_ignore_unused", "cpuidle.off=1",
            "begonia.diag_level=2", "printk.devkmsg=on", "rdinit=/init",
            "v201.timeout=600",
        ),
        "forbidden_cmdline_tokens": ("init=/bin/sh", "androidboot.force_normal_boot"),
        "min_sim_tests": 32,
        "require_usbdiag_action": False,
        "runtime_markers": (b"v201.timeout", b"v201.milestones",
                            b"BEGONIA-V201", b"deadline", b"MILESTONE"),
    },
}


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def u32(data: bytes, off: int) -> int:
    return struct.unpack_from("<I", data, off)[0]


def u64(data: bytes, off: int) -> int:
    return struct.unpack_from("<Q", data, off)[0]


def align(value: int, page: int) -> int:
    return (value + page - 1) // page * page


def hexs(value: int) -> str:
    return "0x%x" % value


class Report:
    def __init__(self) -> None:
        self.checks: List[Dict[str, Any]] = []
        self.passed = 0
        self.failed = 0

    def check(self, name: str, ok: bool, detail: Any = "") -> None:
        result = "PASS" if ok else "FAIL"
        self.checks.append({"name": name, "result": result, "detail": detail})
        if ok:
            self.passed += 1
        else:
            self.failed += 1
        suffix = "" if detail == "" else " " + str(detail)
        print("[%s] %s%s" % (result, name, suffix))


def parse_header(data: bytes) -> Dict[str, Any]:
    if len(data) < 1660 or data[:8] != b"ANDROID!":
        raise ValueError("not an Android boot image or truncated header")
    return {
        "magic": data[:8].decode("ascii"),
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
        "name_raw": data[0x30:0x40],
        "cmdline_raw": data[0x40:0x240],
        "id_raw": data[0x240:0x260],
        "extra_raw": data[0x260:0x660],
        "recovery_dtbo_size": u32(data, 0x660),
        "recovery_dtbo_offset": u64(data, 0x664),
        "header_size": u32(data, 0x66C),
        "dtb_size": u32(data, 0x670),
        "dtb_addr": u64(data, 0x674),
    }


def decode_cstr(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("ascii", "replace")


def header_layout(h: Dict[str, Any]) -> Dict[str, Tuple[int, int]]:
    p = h["page_size"]
    k0 = p
    k1 = k0 + h["kernel_size"]
    r0 = k0 + align(h["kernel_size"], p)
    r1 = r0 + h["ramdisk_size"]
    s0 = r0 + align(h["ramdisk_size"], p)
    s1 = s0 + h["second_size"]
    c0 = s0 + align(h["second_size"], p)
    c1 = c0 + h["recovery_dtbo_size"]
    d0 = c0 + align(h["recovery_dtbo_size"], p)
    d1 = d0 + h["dtb_size"]
    end = d0 + align(h["dtb_size"], p)
    return {
        "header": (0, p), "kernel": (k0, k1), "ramdisk": (r0, r1),
        "second": (s0, s1), "recovery": (c0, c1), "dtb": (d0, d1),
        "declared_end": (end, end),
    }


def parse_cpio_newc(data: bytes) -> Tuple[List[Dict[str, Any]], int]:
    entries: List[Dict[str, Any]] = []
    pos = 0
    seen_trailer = False
    while pos + 110 <= len(data):
        start = pos
        if data[pos:pos + 6] != b"070701":
            raise ValueError("bad newc magic at offset %d: %r" %
                             (pos, data[pos:pos + 6]))
        try:
            fields = [int(data[pos + 6 + 8 * i:pos + 6 + 8 * (i + 1)], 16)
                      for i in range(13)]
        except ValueError as exc:
            raise ValueError("non-hex newc header at %d" % pos) from exc
        pos += 110
        namesize = fields[11]
        if namesize < 1 or pos + namesize > len(data):
            raise ValueError("invalid cpio namesize at %d" % start)
        name_raw = data[pos:pos + namesize]
        if not name_raw.endswith(b"\0") or b"\0" in name_raw[:-1]:
            raise ValueError("bad cpio name terminator at %d" % start)
        name = name_raw[:-1].decode("ascii")
        name_end = pos + namesize
        data_start = align(name_end, 4)
        if data_start > len(data) or any(data[name_end:data_start]):
            raise ValueError("nonzero/missing name padding at %d" % start)
        size = fields[6]
        data_end = data_start + size
        if data_end > len(data):
            raise ValueError("truncated cpio data for %s" % name)
        blob = data[data_start:data_end]
        next_pos = align(data_end, 4)
        if next_pos > len(data) or any(data[data_end:next_pos]):
            raise ValueError("nonzero/missing data padding for %s" % name)
        entries.append({
            "name": name, "ino": fields[0], "mode": fields[1],
            "uid": fields[2], "gid": fields[3], "nlink": fields[4],
            "mtime": fields[5], "size": size, "devmajor": fields[7],
            "devminor": fields[8], "rdevmajor": fields[9],
            "rdevminor": fields[10], "checksum": fields[12],
            "data": blob,
        })
        pos = next_pos
        if name == "TRAILER!!!":
            seen_trailer = True
            break
    if not seen_trailer:
        raise ValueError("newc archive has no TRAILER!!!")
    return entries, pos


def parse_elf64(data: bytes) -> Dict[str, Any]:
    if len(data) < 64 or data[:4] != b"\x7fELF":
        raise ValueError("not an ELF file")
    ident = data[:16]
    (e_type, e_machine, e_version, e_entry, e_phoff, e_shoff, e_flags,
     e_ehsize, e_phentsize, e_phnum, e_shentsize, e_shnum,
     e_shstrndx) = struct.unpack_from("<HHIQQQIHHHHHH", data, 16)
    phdrs: List[Dict[str, Any]] = []
    if e_phentsize != 56:
        raise ValueError("unexpected ELF64 program header size")
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        if off + 56 > len(data):
            raise ValueError("truncated ELF program headers")
        (p_type, p_flags, p_offset, p_vaddr, p_paddr, p_filesz, p_memsz,
         p_align) = struct.unpack_from("<IIQQQQQQ", data, off)
        phdrs.append({
            "type": p_type, "flags": p_flags, "offset": p_offset,
            "vaddr": p_vaddr, "paddr": p_paddr, "filesz": p_filesz,
            "memsz": p_memsz, "align": p_align,
        })
    return {
        "class": "ELF64" if ident[4] == 2 else "other(%d)" % ident[4],
        "data": "little-endian" if ident[5] == 1 else "other(%d)" % ident[5],
        "osabi": ident[7],
        "e_type": e_type, "e_machine": e_machine, "e_entry": e_entry,
        "e_phnum": e_phnum, "e_phoff": e_phoff,
        "program_headers": phdrs,
    }


def cmdline_tokens(raw: bytes) -> List[str]:
    return [t for t in raw.split(b"\0", 1)[0].decode("ascii", "replace").split() if t]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--image", required=True)
    ap.add_argument("--stock", required=True)
    ap.add_argument("--kernel-gz", required=True)
    ap.add_argument("--kernel-image", default=None,
                    help="raw decompressed ARM64 Image artifact to compare")
    ap.add_argument("--dtb", required=True)
    ap.add_argument("--initramfs", required=True,
                    help="expected built diagnostic initramfs (cpio.gz)")
    ap.add_argument("--expected-ramdisk-sha256", required=True,
                    help="ramdisk SHA256 recorded by the deterministic build")
    ap.add_argument("--init", required=True,
                    help="expected built production init binary")
    ap.add_argument("--append-cmdline", required=True,
                    help="exact string appended by the packer to the stock cmdline")
    ap.add_argument("--sim-results", default=None)
    ap.add_argument("--protocol-results", default=None)
    ap.add_argument("--profile", default="usbdiag", choices=sorted(PROFILES))
    ap.add_argument("--adb-mode", choices=("adb", "composite"))
    ap.add_argument("--adb-bin-dir")
    ap.add_argument("--adb-public-key")
    ap.add_argument("--fast-lab", action="store_true")
    ap.add_argument("--c140", choices=('fast', 'touch', 'power', 'display'))
    variant = ap.add_mutually_exclusive_group()
    variant.add_argument('--c141-timeout', action='store_true')
    variant.add_argument('--c148-direct', action='store_true')
    release = ap.add_mutually_exclusive_group()
    for tag in ('c149','c151','c153','c159','c161','c163','c166','c167','c169','c170','c172','c174','c175','c176','c177','c178','c179','c180','c181','c182'):
        release.add_argument('--'+tag, dest='release', action='store_const', const=tag)
    ap.set_defaults(release='c140')
    ap.add_argument("--e72-csot", action="store_true")
    ap.add_argument("--e81-c138", action="store_true")
    ap.add_argument("--e72-c106", action="store_true")
    ap.add_argument("--e72-c119", action="store_true")
    ap.add_argument("--e72-c131", action="store_true")
    ap.add_argument("--e72-c137", action="store_true")
    ap.add_argument("--challenge-first", action="store_true")
    ap.add_argument("--json", default=None)
    args = ap.parse_args()
    if args.adb_mode and (args.profile != 'combined' or not args.adb_bin_dir or not args.adb_public_key):
        ap.error('ADB verification requires combined profile, static binaries and expected public key')
    prof = PROFILES[args.profile]
    expected_mode = {'c153':'display', 'c161':'fast', 'c163':'fast', 'c166':'fast', 'c167':'fast', 'c169':'fast', 'c170':'fast', 'c172':'fast', 'c174':'fast', 'c175':'fast', 'c176':'fast', 'c177':'fast', 'c178':'fast', 'c179':'fast', 'c180':'fast', 'c181':'fast', 'c182':'fast'}.get(args.release, 'touch')
    if args.release != 'c140' and (args.c140 != expected_mode or not args.c148_direct):
        ap.error(f'{args.release} requires integrated {expected_mode} and --c148-direct')
    if (args.c141_timeout or args.c148_direct) and not args.c140:
        ap.error('timeout handling requires an integrated C140 kernel profile')
    if args.c140:
        if (not args.fast_lab or not args.challenge_first or not args.kernel_image or
                args.e72_csot != (args.c140 == 'touch') or args.e81_c138 or
                args.e72_c106 or args.e72_c119 or args.e72_c131 or args.e72_c137):
            ap.error('C140 requires fast composite, challenge-first, raw Image and matching firmware only')
    if args.e81_c138 and (args.fast_lab or args.e72_csot or not args.challenge_first or args.adb_mode != 'composite'):
        ap.error('E81 requires its own challenge-first composite profile')
    if args.e72_c137 and args.e72_c131:
        ap.error("choose a single touch kernel")
    if (args.e72_c137 or args.e72_c131) and (args.e72_c119 or args.e72_c106 or not args.e72_csot or not args.challenge_first):
        ap.error('C131/C137 requires its dedicated CSOT challenge-first profile')
    if args.e72_c119 and (args.e72_c106 or not args.e72_csot or not args.challenge_first):
        ap.error('C119 requires CSOT challenge-first and its own kernel')
    if args.e72_c106 and not args.e72_csot:
        ap.error('C106 requires the E72 CSOT firmware profile')
    if args.e72_csot and ((args.fast_lab and args.c140 != 'touch') or args.adb_mode != 'composite'):
        ap.error('E72 requires composite ADB, not the restart experiment')
    if args.fast_lab:
        if args.adb_mode != 'composite':
            ap.error('fast-lab requires the dedicated composite profile')
        prof = dict(prof, required_cmdline_tokens=tuple(
            'usbdiag.action=bootloader' if t == 'usbdiag.action=poweroff' else t
            for t in prof['required_cmdline_tokens']))
    R = Report()

    def read(path: str) -> bytes:
        with open(path, "rb") as fh:
            return fh.read()

    image = read(args.image)
    stock_data = read(args.stock)
    stock_sha = sha256(stock_data)
    image_sha = sha256(image)
    ramdisk_file = read(args.initramfs)
    kernel_gz = read(args.kernel_gz)
    dtb_file = read(args.dtb)
    init_file = read(args.init)

    h = parse_header(image)
    hs = parse_header(stock_data)
    L = header_layout(h)
    Ls = header_layout(hs)
    page = h["page_size"]

    # ---------------- Android boot v2 header and geometry ----------------
    R.check("magic_ANDROID", h["magic"] == "ANDROID!")
    R.check("header_version_2", h["header_version"] == 2, h["header_version"])
    R.check("page_size_2048", page == 2048, page)
    R.check("header_size_1660", h["header_size"] == 1660, h["header_size"])
    R.check("header_zero_padding", not any(image[1660:page]),
            "bytes[1660:2048] all zero")
    R.check("second_payload_absent", h["second_size"] == 0)
    R.check("recovery_dtbo_absent", h["recovery_dtbo_size"] == 0)
    R.check("extra_cmdline_empty",
            not any(h["extra_raw"]) and hs["extra_raw"] == h["extra_raw"])
    R.check("name_matches_stock", h["name_raw"] == hs["name_raw"],
            repr(decode_cstr(h["name_raw"])))
    geometry_fields = ("page_size", "header_version", "kernel_addr",
                       "ramdisk_addr", "tags_addr", "dtb_addr")
    geom_ok = all(h[k] == hs[k] for k in geometry_fields)
    R.check("geometry_matches_stock_6_of_6", geom_ok,
            " ".join("%s=%s" % (k, hexs(h[k])) for k in geometry_fields))
    R.check("os_version_matches_stock",
            h["os_version_raw"] == hs["os_version_raw"],
            hexs(h["os_version_raw"]))

    # ---------------- payload boundaries and exact contents ----------------
    k0, k1 = L["kernel"]
    r0, r1 = L["ramdisk"]
    d0, d1 = L["dtb"]
    end = L["declared_end"][0]
    kernel_payload = image[k0:k1]
    ramdisk_payload = image[r0:r1]
    dtb_payload = image[d0:d1]
    R.check("file_length_equals_declared_end", len(image) == end,
            "bytes=%d declared_end=%d" % (len(image), end))
    R.check("all_inter_payload_padding_zero",
            not any(image[k1:align(k1, page)]) and
            not any(image[r1:r0 + align(h["ramdisk_size"], page)]) and
            not any(image[d1:end]),
            "kernel/ramdisk/dtb tail padding")
    R.check("fits_partition_64MiB", len(image) <= PARTITION_LIMIT,
            "bytes=%d margin=%d" % (len(image), PARTITION_LIMIT - len(image)))
    R.check("no_avb_footer", b"AVBf" not in image[-64:],
            "AVBf absent from final 64 bytes")

    R.check("kernel_segment_is_gz_plus_dtb",
            kernel_payload == kernel_gz + dtb_file,
            "gzip=%d dtb=%d sum=%d segment=%d" %
            (len(kernel_gz), len(dtb_file), len(kernel_gz) + len(dtb_file),
             len(kernel_payload)))
    R.check("dtb_segment_matches_board_dtb", dtb_payload == dtb_file,
            "bytes=%d sha256=%s" % (len(dtb_payload), sha256(dtb_payload)))

    # Diagnostic ramdisk validation -- never skipped, only made exact.
    expected_rd_sha = args.expected_ramdisk_sha256.strip().lower()
    computed_rd_sha = sha256(ramdisk_payload)
    R.check("ramdisk_segment_matches_expected_initramfs",
            ramdisk_payload == ramdisk_file and len(ramdisk_payload) > 0,
            "bytes=%d sha256=%s" % (len(ramdisk_payload), computed_rd_sha))
    rd_sha = computed_rd_sha if ramdisk_payload == ramdisk_file else sha256(ramdisk_file)
    R.check("ramdisk_sha256_matches_expected_built_file",
            computed_rd_sha == rd_sha,
            "embedded=%s built_file=%s" % (computed_rd_sha, rd_sha))
    R.check("ramdisk_sha256_matches_declared_expected_sha256",
            computed_rd_sha == expected_rd_sha,
            "embedded=%s declared=%s" % (computed_rd_sha, expected_rd_sha))
    R.check("ramdisk_segment_is_not_stock_ramdisk",
            ramdisk_payload != stock_data[Ls["ramdisk"][0]:Ls["ramdisk"][1]],
            "diagnostic profile requires a non-stock ramdisk")

    # AOSP mkbootimg v2 id: SHA1(kernel||u32sz||ramdisk||u32sz||...||dtb||u32sz)
    hID = hashlib.sha1()
    for blob in (kernel_payload, ramdisk_payload, b"", b"", dtb_payload):
        if blob:
            hID.update(blob)
        hID.update(struct.pack("<I", len(blob)))
    computed_id = hID.digest()
    R.check("header_id_matches_v2_sha1",
            h["id_raw"] == computed_id + bytes(12),
            computed_id.hex())

    # ---------------- kernel gzip and ARM64 Image header ----------------
    kernel_info: Dict[str, Any] = {
        "gzip_bytes": len(kernel_gz), "gzip_sha256": sha256(kernel_gz)
    }
    try:
        raw_kernel = gzip.decompress(kernel_gz)
        kernel_info["decompressed_bytes"] = len(raw_kernel)
        kernel_info["decompressed_sha256"] = sha256(raw_kernel)
        R.check("kernel_gzip_crc_ok", True, "decompressed=%d" % len(raw_kernel))
        R.check("decompressed_kernel_is_ARM64_Image",
                len(raw_kernel) > 64 and raw_kernel[56:60] == b"ARM\x64",
                "magic@56=%s" % raw_kernel[56:60].hex())
        kernel_info["arm64_magic_hex"] = raw_kernel[56:60].hex()
        if len(raw_kernel) >= 32:
            kernel_info["arm64_text_offset"] = u64(raw_kernel, 8)
            kernel_info["arm64_image_size"] = u64(raw_kernel, 16)
            kernel_info["arm64_flags"] = u64(raw_kernel, 24)
        if args.kernel_image:
            raw_ref = read(args.kernel_image)
            raw_sha = kernel_info['decompressed_sha256'] if raw_kernel == raw_ref else sha256(raw_ref)
            R.check("decompressed_kernel_equals_raw_artifact",
                    raw_kernel == raw_ref,
                    "raw_bytes=%d raw_sha256=%s" %
                    (len(raw_ref), raw_sha))
            kernel_info["raw_artifact"] = os.path.abspath(args.kernel_image)
            kernel_info["raw_artifact_sha256"] = raw_sha
        R.check("kernel_payload_decompresses_to_ARM64_Image",
                h["kernel_size"] == len(kernel_gz) + len(dtb_file))
    except (OSError, EOFError, gzip.BadGzipFile) as exc:
        raw_kernel = b""
        R.check("kernel_gzip_crc_ok", False, repr(exc))

    # ---------------- FDT / board DTB ----------------
    dtb_info: Dict[str, Any] = {"bytes": len(dtb_file), "sha256": sha256(dtb_file)}
    try:
        if len(dtb_file) < 40:
            raise ValueError("short FDT")
        fdt_magic, fdt_totalsize = struct.unpack_from(">II", dtb_file, 0)
        dtb_info.update({
            "magic": hexs(fdt_magic), "totalsize": fdt_totalsize,
            "version": struct.unpack_from(">I", dtb_file, 20)[0],
            "last_comp_version": struct.unpack_from(">I", dtb_file, 24)[0],
        })
        R.check("dtb_is_FDT", fdt_magic == 0xD00DFEED, hexs(fdt_magic))
        R.check("dtb_totalsize_matches_segment",
                fdt_totalsize == len(dtb_file) == h["dtb_size"],
                fdt_totalsize)
    except (ValueError, struct.error) as exc:
        R.check("dtb_is_FDT", False, repr(exc))

    # ---------------- ramdisk gzip/newc and every entry ----------------
    ram_info: Dict[str, Any] = {
        "gzip_bytes": len(ramdisk_file), "gzip_sha256": rd_sha
    }
    cpio_entries: List[Dict[str, Any]] = []
    try:
        raw_cpio = gzip.decompress(ramdisk_file)
        ram_info.update({
            "cpio_bytes": len(raw_cpio), "cpio_sha256": sha256(raw_cpio),
            "gzip_mtime": u32(ramdisk_file, 4),
        })
        R.check("ramdisk_gzip_crc_ok", True, "cpio_bytes=%d" % len(raw_cpio))
        R.check("ramdisk_gzip_mtime_zero", u32(ramdisk_file, 4) == 0)
        R.check("cpio_newc_magic", raw_cpio[:6] == b"070701")
        cpio_entries, trailer_end = parse_cpio_newc(raw_cpio)
        R.check("cpio_trailer_and_zero_block_padding",
                bool(cpio_entries) and cpio_entries[-1]["name"] == "TRAILER!!!" and
                not any(raw_cpio[trailer_end:]),
                "archive=%d bytes; trailer ends at %d" %
                (len(raw_cpio), trailer_end))
    except (OSError, EOFError, gzip.BadGzipFile, ValueError) as exc:
        cpio_entries = []
        R.check("ramdisk_gzip_crc_ok", False, repr(exc))

    names = [e["name"] for e in cpio_entries]
    real_entries = [e for e in cpio_entries if e["name"] != "TRAILER!!!"]
    R.check("cpio_names_unique", len(names) == len(set(names)),
            "records=%d" % len(cpio_entries))
    R.check("cpio_names_relative_and_safe",
            all(not n.startswith("/") and not n.startswith("../") and
                "/../" not in ("/" + n) for n in names))
    by_name = {e["name"]: e for e in real_entries}
    if args.c140:
        profiles = args.release + '_profiles.json'
        pins = json.loads(read(os.path.join(os.path.dirname(__file__), profiles)))
        expected = pins[args.c140]
        R.check('c140_stock', stock_sha == '4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84')
        R.check('c140_board', dtb_info['sha256'] == '32150709d151547c51eea3d5654042b0ba0e81dac56fdf13ce7382c35def71f4')
        kernel_label = args.release + '_' + args.c140 + '_kernel'
        R.check(kernel_label, kernel_info.get('decompressed_sha256') == expected['Image'])
        init_label, init_digest = 'c140_init', 'a790996aaae193a5b6f85c07d3e13978e9f85dee48add1323fe7a6fcc3005ace'
        if args.c141_timeout:
            init_label, init_digest = 'c141_timeout_init', '59ee7e1af55bb0580035bf20b8158f477bc836f8fa4482479e6024973861ea39'
        if args.c148_direct:
            init_label, init_digest = 'c148_direct_init', '0a081a9d1f6123b9893b233135a6f2a06494e3331bdb91d2423a520782325516'
        for member, digest in {
            'init': init_digest,
            'bin/adbd': '07a29cb770012c56b2c137e8649f5c73675aaad76eea673e4f5631975f57ddfe',
            'bin/diag-service': ('14aed7d08810b5d6b418e4ac4196b383ea8ca279754db06f76f4d7415be534fe'
                                 if args.c140 == 'power' else
                                 '8124bb877bd732d73f34387592f6a37cb9808bf5e0b6011950494a92bbd482ce'),
        }.items():
            label = init_label if member == 'init' else 'c140_' + member
            R.check(label, sha256(by_name.get(member, {}).get('data', b'')) == digest)
    if args.e81_c138:
        R.check('e81_exact_kernel', sha256(raw_kernel) ==
                '1fcae42e001fc691b59322d0fac60e6585ca7bafc4351a09e015bead43e6bbd2')
        R.check('e81_service', sha256(by_name.get('bin/diag-service', {}).get('data', b'')) ==
                '14aed7d08810b5d6b418e4ac4196b383ea8ca279754db06f76f4d7415be534fe')
        R.check('e81_adbd', sha256(by_name.get('bin/adbd', {}).get('data', b'')) ==
                'dd6b476d2ed46d3b1794f65cac3d23b67e84332c342afec3f12fe9110028dfce')
    if args.challenge_first:
        init_data = by_name.get('init', {}).get('data', b'')
        R.check('challenge_first_init_marker', b'ACM_WAIT_FRESH_HELLO proto=3 session=%u' in init_data)
        R.check('challenge_first_proto3', args.append_cmdline.split().count('usbdiag.proto=3') == 1 and
                sum(x.startswith('usbdiag.proto=') for x in args.append_cmdline.split()) == 1)
    expected_dirs = EXPECTED_DIRS
    if args.profile == "control":
        expected_dirs = EXPECTED_DIRS - {"run/usbdiag"}
    expected_files = {"init"}
    if args.e72_csot:
        expected_dirs = expected_dirs | {'lib', 'lib/firmware'}
        name = 'lib/firmware/novatek_nt36672a_g7_fw01.bin'
        expected_files.add(name)
        fw = by_name.get(name, {})
        data = fw.get('data', b'')
        if args.c140 == 'touch':
            R.check('c140_touch_firmware_profile', args.fast_lab and args.challenge_first)
        elif args.e72_c137:
            R.check('e72_c137_exact_kernel', sha256(raw_kernel) ==
                    'c5eedbcd6b4509955f6efa3cb991a31c50ac94bb0f76a2f3744c908ab372fdd6')
            R.check('e72_c137_report_service', sha256(by_name.get('bin/diag-service', {}).get('data', b'')) ==
                    '8124bb877bd732d73f34387592f6a37cb9808bf5e0b6011950494a92bbd482ce')
            R.check('e72_c137_adbd', sha256(by_name.get('bin/adbd', {}).get('data', b'')) ==
                    'dd6b476d2ed46d3b1794f65cac3d23b67e84332c342afec3f12fe9110028dfce')
        elif args.e72_c131:
            R.check('e72_c131_exact_kernel', sha256(raw_kernel) ==
                    'b450426a5587525783b0597970b45b4e7f500ebcca170030376e7e3cb9d3c1de')
            R.check('e72_c131_report_service', sha256(by_name.get('bin/diag-service', {}).get('data', b'')) ==
                    '8124bb877bd732d73f34387592f6a37cb9808bf5e0b6011950494a92bbd482ce')
            R.check('e72_c131_adbd', sha256(by_name.get('bin/adbd', {}).get('data', b'')) ==
                    'dd6b476d2ed46d3b1794f65cac3d23b67e84332c342afec3f12fe9110028dfce')
        elif args.e72_c119:
            R.check('e72_c119_exact_kernel', sha256(raw_kernel) ==
                    '99c9ff9285668ee357c696611924117feaed6234f925b023eebcfa3234e60a10')
        elif args.e72_c106:
            R.check('e72_c106_exact_kernel', sha256(raw_kernel) ==
                    '99d5d6a085bfed1f654ef4aaf8ce567e1042901b7fd8fd88c2502d5c5f1c0bd6')
        else:
            R.check('e72_c88_exact_kernel', sha256(raw_kernel) ==
                    '144fd5cff30a02d18cf2501dceff65df149169d7dbeb8f4bdb5b453933471c87')
        R.check('e72_csot_raw_identity', fw.get('mode') == REG | 0o444 and
                fw.get('nlink') == 1 and len(data) == 118784 and sha256(data) ==
                '0b57dd62863f0f20ea285263a667af3fdd86f48473e23ac638efeba5c8f6ad03')
        R.check('e72_csot_version', data[106496:106498] == bytes([26,229]) and
                data[110589:110592] == b'NVT')
    if args.adb_mode:
        import base64
        from os.path import join
        expected_dirs = expected_dirs | {"bin", "etc"}
        key = base64.b64decode(read(args.adb_public_key).split()[0], validate=True)
        expected_files.add('etc/diag-host.adbpub')
        ke = by_name.get('etc/diag-host.adbpub', {})
        R.check('adb_host_pinned', len(key) == 524 and ke.get('data') == key and
                ke.get('mode') == REG | 0o400 and ke.get('nlink') == 1)
        pid = b'0xd6d7' if args.adb_mode == 'adb' else b'0xd6d8'
        R.check('adb_profile', pid in init_file and b'ADB_READY' in init_file and
                (b'ffs.adb+acm.usb0' in init_file) == (args.adb_mode == 'composite'))
        for app in ('adbd', 'diag-service'):
            expected_files.add('bin/' + app)
            entry = by_name.get('bin/' + app, {})
            binary = read(join(args.adb_bin_dir, app))
            if app == 'adbd':
                R.check('adb_reboot_pair',
                        (b'reboot:bootloader\0' in binary) == args.fast_lab and
                        (b'ADB_PID1_REQUEST' in init_file) == args.fast_lab)
            info = parse_elf64(binary)
            headers = info['program_headers']
            R.check('static_' + app, entry.get('data') == binary and entry.get('nlink') == 1 and
                    entry.get('mode') == REG | 0o755 and info['e_machine'] == 183 and
                    info['e_type'] == 2 and not any(p['type'] in (2, 3) for p in headers) and
                    any(p['type'] == 1 and p['flags'] & 1 and p['vaddr'] <= info['e_entry'] <
                        p['vaddr'] + p['filesz'] for p in headers) and
                    any(p['type'] == 0x6474E551 and not p['flags'] & 1 for p in headers))
    expected_names = expected_dirs | set(EXPECTED_CHAR) | expected_files
    R.check("cpio_exact_expected_member_set",
            set(by_name) == expected_names and
            len(by_name) == len(real_entries),
            "members=%d expected=%d" % (len(by_name), len(expected_names)))
    R.check("cpio_all_owned_by_root_mtime_zero_checksum_zero",
            all(e["uid"] == 0 and e["gid"] == 0 and e["mtime"] == 0 and
                e["checksum"] == 0 for e in real_entries))
    R.check("cpio_directories_are_0755",
            all(by_name[n]["mode"] == DIR | 0o755 and
                by_name[n]["nlink"] == 2 and by_name[n]["size"] == 0
                 for n in expected_dirs if n in by_name),
             "directories=%d" % len(expected_dirs))
    init_entry = by_name.get("init")
    R.check("cpio_init_is_regular_0755_exact_binary",
            init_entry is not None and init_entry["mode"] == REG | 0o755 and
            init_entry["data"] == init_file and init_entry["nlink"] == 1,
            "bytes=%d sha256=%s" % (len(init_file), sha256(init_file)))
    nodes_ok = True
    node_details: List[str] = []
    for name, (perm, major, minor) in EXPECTED_CHAR.items():
        e = by_name.get(name)
        ok = (e is not None and e["mode"] == CHR | perm and
              e["rdevmajor"] == major and e["rdevminor"] == minor and
              e["devmajor"] == 0 and e["devminor"] == 0 and
              e["size"] == 0 and e["nlink"] == 1)
        nodes_ok = nodes_ok and ok
        if e is not None:
            node_details.append("%s=%d:%d/%04o" %
                                (name, e["rdevmajor"], e["rdevminor"],
                                 e["mode"] & 0o7777))
    R.check("cpio_static_char_nodes_exact_types_modes_rdev", nodes_ok,
            " ".join(node_details))
    ram_info["entries"] = [
        {
            "path": "/" + e["name"],
            "type": ("directory" if stat.S_ISDIR(e["mode"]) else
                     "char_device" if stat.S_ISCHR(e["mode"]) else
                     "regular" if stat.S_ISREG(e["mode"]) else "other"),
            "mode": "0%o" % e["mode"], "uid": e["uid"], "gid": e["gid"],
            "bytes": e["size"],
            "rdev": ("%d:%d" % (e["rdevmajor"], e["rdevminor"])
                     if stat.S_ISCHR(e["mode"]) else None),
            "sha256": sha256(e["data"]) if e["data"] else None,
        }
        for e in real_entries
    ]
    R.check("ramdisk_contains_no_shared_libraries_or_modules",
            all((stat.S_ISDIR(e["mode"]) or stat.S_ISCHR(e["mode"]) or
                 e["name"] in expected_files) for e in real_entries),
            "only exact profile files + directories + character devices")

    # ---------------- static AArch64 init ELF (archive + expected binary) -------
    elf_info: Dict[str, Any] = {}
    try:
        elf = parse_elf64(init_file)
        elf_from_cpio = parse_elf64(init_entry["data"]) if init_entry else None
        types = [p["type"] for p in elf["program_headers"]]
        elf_info = dict(elf)
        elf_info["program_header_types"] = types
        elf_info["entry_in_executable_load"] = any(
            p["type"] == 1 and p["flags"] & 1 and
            p["vaddr"] <= elf["e_entry"] < p["vaddr"] + p["filesz"]
            for p in elf["program_headers"])
        elf_info["gnu_stack_non_executable"] = any(
            p["type"] == 0x6474E551 and not (p["flags"] & 1)
            for p in elf["program_headers"])
        R.check("init_elf64_little_endian_AArch64",
                elf["class"] == "ELF64" and elf["data"] == "little-endian" and
                elf["e_machine"] == 183,
                "EM_AARCH64=%d" % elf["e_machine"])
        R.check("init_elf_ET_EXEC_non_PIE", elf["e_type"] == 2,
                "e_type=%d entry=%s" % (elf["e_type"], hexs(elf["e_entry"])))
        R.check("init_elf_no_PT_INTERP", 3 not in types)
        R.check("init_elf_no_PT_DYNAMIC", 2 not in types,
                "PT_LOAD count=%d" % types.count(1))
        R.check("init_elf_no_PT_LOAD_without_executable_code",
                types.count(1) >= 1 and any(
                    p["type"] == 1 and p["flags"] & 1 for p in elf["program_headers"]))
        R.check("init_elf_entry_inside_executable_PT_LOAD",
                elf_info["entry_in_executable_load"])
        R.check("init_elf_GNU_STACK_non_executable",
                elf_info["gnu_stack_non_executable"])
        R.check("init_in_cpio_identical_to_expected_binary",
                elf_from_cpio is not None and
                init_entry["data"] == init_file and
                init_entry["data"] == ramdisk_file_embedded_init(ramdisk_payload),
                "embedded init == expected built production ELF")
        R.check("init_binary_is_production_build",
                b"production-pid1" in init_file and
                b"qemu-user-simulation" not in init_file,
                "production marker present; simulation marker absent")
        if "identity_markers" in prof:
            ident_ok = (prof["version_marker"] in init_file and
                        all(m in init_file for m in prof["identity_markers"]))
            detail = "version=%s identity_markers=%s" % (
                prof["version_marker"].decode(),
                [m.decode() for m in prof.get("identity_markers", ())])
        else:
            extra_ok = all(m in init_file for m in prof.get("extra_markers", ()))
            ident_ok = (prof["version_marker"] in init_file and
                        prof["serial_marker"] in init_file and
                        prof["proto_marker"] in init_file and
                        prof["readonly_marker"] in init_file and extra_ok)
            detail = "version=%s serial=%s proto=%s readonly_marker=%s extra_profile_markers=%s" % (
                prof["version_marker"].decode(), prof["serial_marker"].decode(),
                prof["proto_marker"].decode(), prof["readonly_marker"].decode(),
                [m.decode() for m in prof.get("extra_markers", ())])
        R.check("init_binary_contains_profile_identity", ident_ok, detail)
        rt_markers = prof.get("runtime_markers",
                              (b"usbdiag.", b"host_timeout", b"fulllog", b"poweroff",
                               b"DIAG_READY", b"BEGONIA-P3D6-"))
        R.check("init_binary_contains_runtime_option_names",
                all(m in init_file for m in rt_markers),
                "runtime option/ready/poweroff identity strings present")
    except (ValueError, struct.error) as exc:
        R.check("init_elf64_little_endian_AArch64", False, repr(exc))

    ldd_output = ""
    try:
        proc = subprocess.run(["ldd", args.init], capture_output=True,
                              text=True, timeout=10)
        ldd_output = (proc.stdout + proc.stderr).strip()
        R.check("ldd_not_a_dynamic_executable",
                "not a dynamic executable" in ldd_output or
                "statically linked" in ldd_output,
                repr(ldd_output))
    except (OSError, subprocess.SubprocessError) as exc:
        ldd_output = "ldd unavailable: %r" % (exc,)
        R.check("ldd_not_a_dynamic_executable", False, ldd_output)
    elf_info["ldd"] = ldd_output

    # ---------------- command line and declared behaviour ----------------
    stock_cmd = decode_cstr(hs["cmdline_raw"]).strip()
    candidate_cmd = decode_cstr(h["cmdline_raw"])
    expected_cmd = (stock_cmd + " " + args.append_cmdline.strip()).strip()
    cmd_bytes = h["cmdline_raw"].split(b"\0", 1)[0]
    R.check("cmdline_matches_stock_plus_declared_append",
            candidate_cmd == expected_cmd, "len=%d" % len(cmd_bytes))
    R.check("cmdline_fits_BOOT_ARGS_SIZE_minus_1",
            len(cmd_bytes) <= BOOT_ARGS_SIZE - 1 and
            h["cmdline_raw"][len(cmd_bytes):] == bytes(512 - len(cmd_bytes)),
            "bytes=%d limit=%d" % (len(cmd_bytes), BOOT_ARGS_SIZE - 1))
    toks = cmdline_tokens(h["cmdline_raw"])
    R.check("cmdline_enables_unratelimited_devkmsg",
            "printk.devkmsg=on" in toks)
    missing = [t for t in prof["required_cmdline_tokens"] if t not in toks]
    R.check("cmdline_has_required_diagnostic_boot_contract",
            not missing, "missing=%s" % (missing if missing else "none"))
    forbidden = [t for t in prof["forbidden_cmdline_tokens"] if t in toks]
    R.check("cmdline_has_no_forbidden_debug_shell_tokens",
            not forbidden, "forbidden=%s" % (forbidden if forbidden else "none"))
    if prof.get("require_usbdiag_action", True):
        action_tokens = [t for t in toks if t.startswith("usbdiag.action=")]
        action = 'usbdiag.action=bootloader' if args.fast_lab else 'usbdiag.action=poweroff'
        R.check("cmdline_fast_lab_only" if args.fast_lab else "cmdline_usbdiag_action_is_auto_poweroff_only",
                action_tokens == [action] and not any(t.startswith(('usbdiag.exit=', 'diag.exit=')) for t in toks),
                "actions=%s" % (action_tokens if action_tokens else "none"))

    # ---------------- optional behavioural evidence from host tests ----------------
    sim_info: Dict[str, Any] = {}
    if args.sim_results:
        try:
            with open(args.sim_results, "r", encoding="utf-8") as fh:
                sim_info = json.load(fh)
            tests = sim_info.get("tests", [])
            R.check("qemu_user_sim_suite_all_passed",
                    isinstance(tests, list) and sim_info.get("failed") == 0 and
                    sim_info.get("passed") == len(tests) and
                    sim_info.get("passed", 0) >= prof["min_sim_tests"],
                    "passed=%s failed=%s tests=%s" %
                    (sim_info.get("passed"), sim_info.get("failed"), len(tests)))
        except (OSError, ValueError) as exc:
            R.check("qemu_user_sim_suite_all_passed", False, repr(exc))
    proto_info: Dict[str, Any] = {}
    if args.protocol_results:
        try:
            with open(args.protocol_results, "r", encoding="utf-8") as fh:
                proto_info = json.load(fh)
            tests = proto_info.get("tests", [])
            ok_all = isinstance(tests, list) and all(
                (t.get("ok", True) is True and t.get("exit", 0) == 0) for t in tests
                if isinstance(t, dict))
            R.check("qemu_protocol_suite_all_passed",
                    isinstance(tests, list) and proto_info.get("failed") == 0 and
                    proto_info.get("passed") == len(tests) and
                    proto_info.get("passed", 0) >= prof["min_protocol_tests"] and
                    ok_all,
                    "passed=%s failed=%s tests=%s" %
                    (proto_info.get("passed"), proto_info.get("failed"), len(tests)))
        except (OSError, ValueError) as exc:
            R.check("qemu_protocol_suite_all_passed", False, repr(exc))

    osv = h["os_version_raw"]
    ver = ((osv >> 25) & 0x7F, (osv >> 18) & 0x7F, (osv >> 11) & 0x7F)
    patch_year = 2000 + ((osv >> 4) & 0x7F)
    patch_month = osv & 0xF
    result: Dict[str, Any] = {
        "schema": "begonia-diagnostic-image-verify/1",
        "tool": "scripts/verify_diag_boot_image.py (independent of packer)",
        "profile": args.profile,
        "verdict": ("DIAGNOSTIC_IMAGE_VERIFY_PASS"
                    if R.failed == 0 else "DIAGNOSTIC_IMAGE_VERIFY_FAIL"),
        "validation_profile": {
            "ordinary_boot_image_rule": "ramdisk_matches_stock_payload (unchanged, scripts/verify_boot_image.py)",
            "diagnostic_image_rule": "exact expected diagnostic ramdisk sha256/bytes/cpio/init-ELF/behaviour contract",
            "ramdisk_validation_skipped": False,
        },
        "passed": R.passed,
        "failed": R.failed,
        "checks_total": len(R.checks),
        "expected_ramdisk_sha256": expected_rd_sha,
        "image": {
            "path": os.path.abspath(args.image), "bytes": len(image),
            "sha256": image_sha, "sha1_boot_id": computed_id.hex(),
        },
        "boot_header": {
            "magic": h["magic"], "header_version": h["header_version"],
            "header_size": h["header_size"], "page_size": page,
            "os_version_raw": hexs(osv),
            "os_version": "%d.%d.%d" % ver,
            "os_patch_level": "%04d-%02d" % (patch_year, patch_month),
            "name": decode_cstr(h["name_raw"]),
            "cmdline": candidate_cmd,
            "cmdline_bytes": len(cmd_bytes),
            "cmdline_declared_append": args.append_cmdline.strip(),
            "extra_cmdline": decode_cstr(h["extra_raw"]),
            "kernel_size": h["kernel_size"], "kernel_addr": hexs(h["kernel_addr"]),
            "ramdisk_size": h["ramdisk_size"],
            "ramdisk_addr": hexs(h["ramdisk_addr"]),
            "second_size": h["second_size"], "second_addr": hexs(h["second_addr"]),
            "tags_addr": hexs(h["tags_addr"]),
            "header_id": h["id_raw"].hex(),
            "recovery_dtbo_size": h["recovery_dtbo_size"],
            "recovery_dtbo_offset": h["recovery_dtbo_offset"],
            "dtb_size": h["dtb_size"], "dtb_addr": hexs(h["dtb_addr"]),
            "avb_footer": False,
        },
        "layout": {
            name: {"start": span[0], "end": span[1], "bytes": span[1] - span[0]}
            for name, span in L.items()
        },
        "stock_layout": {
            name: {"start": span[0], "end": span[1], "bytes": span[1] - span[0]}
            for name, span in Ls.items()
        },
        "sources": {
            "stock": {"path": os.path.abspath(args.stock),
                       "bytes": len(stock_data), "sha256": stock_sha},
            "kernel_gz": {"path": os.path.abspath(args.kernel_gz),
                           "bytes": len(kernel_gz), "sha256": kernel_info['gzip_sha256']},
            "board_dtb": {"path": os.path.abspath(args.dtb),
                           "bytes": len(dtb_file), "sha256": dtb_info['sha256']},
            "expected_initramfs": {"path": os.path.abspath(args.initramfs),
                                   "bytes": len(ramdisk_file),
                                    "sha256": rd_sha},
            "expected_init_binary": {"path": os.path.abspath(args.init),
                                     "bytes": len(init_file),
                                     "sha256": sha256(init_file)},
        },
        "kernel": kernel_info,
        "dtb": dtb_info,
        "ramdisk": ram_info,
        "init_elf": elf_info,
        "simulation": sim_info,
        "protocol": proto_info,
        "checks": R.checks,
    }
    print("layout=%s" % json.dumps(result["layout"], separators=(",", ":")))
    print("image_sha256=%s image_bytes=%d" % (image_sha, len(image)))
    print("ramdisk_sha256=%s ramdisk_bytes=%d" % (computed_rd_sha, len(ramdisk_payload)))
    print("boot_id_sha1=%s" % computed_id.hex())
    print("cmdline=%s" % candidate_cmd)
    print("ramdisk_entries=%d cpio_bytes=%s init_sha256=%s" %
          (len(real_entries), ram_info.get("cpio_bytes"), sha256(init_file)))
    print("verdict=%s passed=%d/%d failed=%d" %
          (result["verdict"], R.passed, len(R.checks), R.failed))
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(result, fh, indent=2, ensure_ascii=True)
            fh.write("\n")
        print("json=%s" % os.path.abspath(args.json))
    return 0 if R.failed == 0 else 1


def ramdisk_file_embedded_init(ramdisk_payload: bytes) -> bytes:
    """Return the /init payload bytes found directly inside the ramdisk gzip."""
    try:
        raw = gzip.decompress(ramdisk_payload)
        entries, _ = parse_cpio_newc(raw)
        for e in entries:
            if e["name"] == "init":
                return e["data"]
    except (OSError, EOFError, gzip.BadGzipFile, ValueError):
        pass
    return b""


if __name__ == "__main__":
    sys.exit(main())
