#!/usr/bin/env python3
"""Independent offline verifier for the P3-D.4.3 diagnostic boot image.

This tool does not import the packer and does not trust its report.  It
parses the Android boot v2 header, computes payload boundaries and the AOSP
v2 SHA-1 header ID, decompresses the gzip kernel, parses the FDT header,
unpacks the ramdisk gzip, parses every newc cpio record, and inspects the
init ELF program headers.  No device, adb, fastboot, or kernel is touched.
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
    name_raw = data[0x30:0x40]
    cmdline_raw = data[0x40:0x240]
    id_raw = data[0x240:0x260]
    extra_raw = data[0x260:0x660]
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
        "name_raw": name_raw,
        "cmdline_raw": cmdline_raw,
        "id_raw": id_raw,
        "extra_raw": extra_raw,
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
        entry = {
            "name": name, "ino": fields[0], "mode": fields[1],
            "uid": fields[2], "gid": fields[3], "nlink": fields[4],
            "mtime": fields[5], "size": size, "devmajor": fields[7],
            "devminor": fields[8], "rdevmajor": fields[9],
            "rdevminor": fields[10], "checksum": fields[12],
            "data": blob,
        }
        entries.append(entry)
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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--image", required=True)
    ap.add_argument("--ramdisk", required=True)
    ap.add_argument("--kernel-gz", required=True)
    ap.add_argument("--dtb", required=True)
    ap.add_argument("--stock", default="/mnt/d/Project/REDMI/__boot_stock.img")
    ap.add_argument("--init", required=True)
    ap.add_argument("--kernel-image", default=None,
                    help="optional raw decompressed ARM64 Image to compare")
    ap.add_argument("--append-cmdline", default="",
                    help="exact string passed to pack_boot_offline.py")
    ap.add_argument("--sim-results", default=None)
    ap.add_argument("--json", default=None)
    args = ap.parse_args()
    R = Report()

    with open(args.image, "rb") as fh:
        image = fh.read()
    with open(args.stock, "rb") as fh:
        stock_data = fh.read()
    with open(args.ramdisk, "rb") as fh:
        ramdisk_file = fh.read()
    with open(args.kernel_gz, "rb") as fh:
        kernel_gz = fh.read()
    with open(args.dtb, "rb") as fh:
        dtb_file = fh.read()
    with open(args.init, "rb") as fh:
        init_file = fh.read()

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
    R.check("ramdisk_segment_matches_built_initramfs",
            ramdisk_payload == ramdisk_file,
            "bytes=%d sha256=%s" % (len(ramdisk_payload), sha256(ramdisk_payload)))
    R.check("dtb_segment_matches_board_dtb", dtb_payload == dtb_file,
            "bytes=%d sha256=%s" % (len(dtb_payload), sha256(dtb_payload)))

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
        kernel_info["arm64_text_offset"] = u64(raw_kernel, 8)
        kernel_info["arm64_image_size"] = u64(raw_kernel, 16)
        kernel_info["arm64_flags"] = u64(raw_kernel, 24)
        if args.kernel_image:
            with open(args.kernel_image, "rb") as fh:
                raw_ref = fh.read()
            R.check("decompressed_kernel_equals_raw_artifact",
                    raw_kernel == raw_ref,
                    "raw_bytes=%d raw_sha256=%s" %
                    (len(raw_ref), sha256(raw_ref)))
            kernel_info["raw_artifact"] = os.path.abspath(args.kernel_image)
            kernel_info["raw_artifact_sha256"] = sha256(raw_ref)
    except (OSError, EOFError, gzip.BadGzipFile) as exc:
        R.check("kernel_gzip_crc_ok", False, repr(exc))
        raw_kernel = b""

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
        "gzip_bytes": len(ramdisk_file), "gzip_sha256": sha256(ramdisk_file)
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
        R.check("ramdisk_gzip_crc_ok", False, repr(exc))
        cpio_entries = []

    names = [e["name"] for e in cpio_entries]
    real_entries = [e for e in cpio_entries if e["name"] != "TRAILER!!!"]
    R.check("cpio_names_unique", len(names) == len(set(names)),
            "records=%d" % len(cpio_entries))
    R.check("cpio_names_relative_and_safe",
            all(not n.startswith("/") and not n.startswith("../") and
                "/../" not in ("/" + n) for n in names))
    by_name = {e["name"]: e for e in real_entries}
    expected_names = EXPECTED_DIRS | set(EXPECTED_CHAR) | {"init"}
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
                for n in EXPECTED_DIRS if n in by_name),
            "directories=%d" % len(EXPECTED_DIRS))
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
                 e["name"] == "init") for e in real_entries),
            "only init + directories + character devices")

    # ---------------- static AArch64 init ELF (from archive and disk) ----------------
    elf_info: Dict[str, Any] = {}
    try:
        elf = parse_elf64(init_file)
        elf_from_cpio = parse_elf64(init_entry["data"]) if init_entry else None
        types = [p["type"] for p in elf["program_headers"]]
        # PT_DYNAMIC=2, PT_INTERP=3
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
        R.check("init_elf_entry_inside_executable_PT_LOAD",
                elf_info["entry_in_executable_load"])
        R.check("init_elf_GNU_STACK_non_executable",
                elf_info["gnu_stack_non_executable"])
        R.check("init_in_cpio_identical_to_disk_ELF",
                elf_from_cpio is not None and
                init_entry["data"] == init_file)
        R.check("init_binary_is_production_build",
                b"production-pid1" in init_file and
                b"qemu-user-simulation" not in init_file,
                "production marker present; simulation marker absent")
        R.check("init_binary_contains_diag_version",
                b"p3d4-usbdiag-1.0" in init_file)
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

    # ---------------- command line ----------------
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
    R.check("cmdline_enables_unratelimited_devkmsg",
            "printk.devkmsg=on" in candidate_cmd)
    R.check("cmdline_sets_rdinit_and_usbdiag_options",
            "rdinit=/init" in candidate_cmd and
            "usbdiag.timeout=180" in candidate_cmd and
            "usbdiag.action=poweroff" in candidate_cmd)

    # ---------------- optional behavioural evidence ----------------
    sim_info: Dict[str, Any] = {}
    if args.sim_results:
        with open(args.sim_results, "r", encoding="utf-8") as fh:
            sim_info = json.load(fh)
        R.check("qemu_user_sim_suite_all_passed",
                sim_info.get("failed") == 0 and
                sim_info.get("passed") == len(sim_info.get("tests", [])) and
                sim_info.get("passed", 0) >= 4,
                "passed=%s failed=%s" %
                (sim_info.get("passed"), sim_info.get("failed")))

    osv = h["os_version_raw"]
    ver = ((osv >> 25) & 0x7F, (osv >> 18) & 0x7F, (osv >> 11) & 0x7F)
    patch_year = 2000 + ((osv >> 4) & 0x7F)
    patch_month = osv & 0xF
    result: Dict[str, Any] = {
        "schema": "p3d4-usbdiag-offline-verify-v1",
        "tool": "tools/verify_usbdiag.py (independent of packer)",
        "verdict": ("USB_DIAGNOSTIC_IMAGE_VERIFY_PASS"
                    if R.failed == 0 else "USB_DIAGNOSTIC_IMAGE_VERIFY_FAIL"),
        "passed": R.passed,
        "failed": R.failed,
        "checks_total": len(R.checks),
        "image": {
            "path": os.path.abspath(args.image), "bytes": len(image),
            "sha256": sha256(image), "sha1_boot_id": computed_id.hex(),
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
                      "bytes": len(stock_data), "sha256": sha256(stock_data)},
            "kernel_gz": {"path": os.path.abspath(args.kernel_gz),
                          "bytes": len(kernel_gz), "sha256": sha256(kernel_gz)},
            "board_dtb": {"path": os.path.abspath(args.dtb),
                          "bytes": len(dtb_file), "sha256": sha256(dtb_file)},
            "ramdisk": {"path": os.path.abspath(args.ramdisk),
                        "bytes": len(ramdisk_file),
                        "sha256": sha256(ramdisk_file)},
            "init_source_binary": {"path": os.path.abspath(args.init),
                                   "bytes": len(init_file),
                                   "sha256": sha256(init_file)},
        },
        "kernel": kernel_info,
        "dtb": dtb_info,
        "ramdisk": ram_info,
        "init_elf": elf_info,
        "simulation": sim_info,
        "checks": R.checks,
    }
    print("layout=%s" % json.dumps(result["layout"], separators=(",", ":")))
    print("image_sha256=%s image_bytes=%d" % (sha256(image), len(image)))
    print("boot_id_sha1=%s" % computed_id.hex())
    print("cmdline=%s" % candidate_cmd)
    print("ramdisk_entries=%d cpio_bytes=%s" %
          (len(real_entries), ram_info.get("cpio_bytes")))
    print("verdict=%s passed=%d/%d failed=%d" %
          (result["verdict"], R.passed, len(R.checks), R.failed))
    if args.json:
        os.makedirs(os.path.dirname(os.path.abspath(args.json)), exist_ok=True)
        with open(args.json, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(result, fh, indent=2, ensure_ascii=True)
            fh.write("\n")
        print("json=%s" % os.path.abspath(args.json))
    return 0 if R.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
