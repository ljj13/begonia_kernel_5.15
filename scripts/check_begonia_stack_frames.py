#!/usr/bin/env python3
"""P3-C.28 P0 regression gate: no begonia-owned function may exceed the
kernel's per-function stack-frame limit.

v30 linked with four ld.lld "stack frame size (N) exceeds limit (2048)"
warnings, all in begonia code:
    dash2_refresh                 2720  drivers/gpu/drm/tiny/begonia_dash2.c
    begonia_reg_diag_proc_show    3440  drivers/regulator/begonia_regulator_diag.c
    begonia_reg_diag_get         13440  drivers/regulator/begonia_regulator_diag.c
    begonia_i2c_normalize        3184  drivers/soc/mediatek/begonia_dt_compat.c
Those frames were the in-kernel equivalent of a 13 KB alloca on a 16 KB arm64
kernel stack with IRQs nested on top.

Checks (each one is a gate on its own):
  --log BUILD_LOG   every ld.lld "stack frame size ... exceeds limit" line
                    fails.  The kernel passes -Wno-frame-larger-than to clang
                    for third-party code, so a surviving lld warning means
                    a frame above the arch limit (2048 on arm64).
  --vmlinux ELF     measure the frame the compiler actually emitted for every
                    begonia_* / dash2_* FUNC in .text by decoding the AArch64
                    prologue (sub sp / stp-preindex), and fail anything above
                    --limit.  This catches a frame lld was not warned about
                    (e.g. a future function built without -Wframe-larger-than).
  --selftest        gcc/aarch64 fixture proves the decoder flags a 4096-byte
                    frame and passes a 64-byte one.
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

WARN_RE = re.compile(r"stack frame size \((\d+)\) exceeds limit \((\d+)\) in function '([^']+)'")
DEFAULT_LIMIT = 2048
BEGONIA_PREFIXES = ("begonia_", "dash2_", "btd_", "bwd_", "reg_diag_")
MAX_PROLOGUE_INSNS = 48


def _binutils_for(elf: Path):
    """Host binutils may not recognise a foreign ELF; pick the cross prefix
    that matches the file's e_machine."""
    with elf.open("rb") as f:
        hdr = f.read(20)
    machine = int.from_bytes(hdr[18:20], "little") if len(hdr) >= 20 else None
    prefix = "aarch64-linux-gnu-" if machine == 183 else ""
    for tool in ("readelf", "objcopy"):
        if shutil.which(prefix + tool) is None:
            return ""
    return prefix


def scan_log(path: Path):
    hits = []
    with path.open("r", errors="replace") as f:
        for n, line in enumerate(f, 1):
            m = WARN_RE.search(line)
            if m:
                hits.append((n, int(m.group(1)), int(m.group(2)), m.group(3)))
    return hits


def _section(elf: Path, name: str, prefix: str = ""):
    """(bytes, vaddr) of an ELF section, or (None, None)."""
    out = subprocess.run([prefix + "readelf", "-S", "-W", str(elf)], capture_output=True, text=True)
    if out.returncode != 0:
        return None, None
    vaddr = None
    pat = re.compile(r"\]\s+%s\s+\S+\s+([0-9a-f]+)\s+([0-9a-f]+)\s+([0-9a-f]+)" % re.escape(name))
    for line in out.stdout.splitlines():
        m = pat.search(line)
        if m:
            vaddr = int(m.group(1), 16)   # group 1 = Address, group 2 = file Offset
            break
    if vaddr is None:
        return None, None
    with tempfile.TemporaryDirectory() as td:
        binp = Path(td) / "sec.bin"
        r = subprocess.run([prefix + "objcopy", "-O", "binary", "--only-section=%s" % name,
                            str(elf), str(binp)], capture_output=True, text=True)
        if r.returncode != 0 or not binp.exists():
            return None, None
        return binp.read_bytes(), vaddr


def list_functions(elf: Path, prefix: str = ""):
    """[(name, addr, size)] for begonia-owned FUNC symbols, one per address.

    CFI and LTO emit duplicate symbols for the same address
    (foo, foo.<hash>, foo.<hash>.cfi_jt); counting each would report the same
    frame several times, so keep the shortest name per address.
    """
    out = subprocess.run([prefix + "readelf", "-s", "-W", str(elf)], capture_output=True, text=True)
    if out.returncode != 0:
        return []
    by_addr = {}
    for line in out.stdout.splitlines():
        parts = line.split()
        if len(parts) < 8 or parts[3] != "FUNC":
            continue
        name = parts[7].split("@")[0]
        if not name.startswith(BEGONIA_PREFIXES):
            continue
        try:
            addr = int(parts[1], 16)
            size = int(parts[2])
        except ValueError:
            continue
        if size > 0 and (addr not in by_addr or len(name) < len(by_addr[addr][0])):
            by_addr[addr] = (name.split(".")[0], addr, size)
    return list(by_addr.values())


def decode_arm64_frame(code: bytes, vaddr: int, addr: int, size: int):
    """Frame bytes the AArch64 prologue reserves below the entry SP, or None.

    Kernel clang emits, in order, some subset of:
      paciasp                              (no sp change)
      stp x29, x30, [sp, #-N]!             pre-index writeback  (0xA9Bxxxxx)
      stp x19..x28, [sp, #...]             no sp change
      sub sp, sp, #imm{, lsl #12}          0xD10xxxxx
    GCC may instead do `mov xN, #imm ; sub sp, sp, xN` for variable-looking
    frames; the register form is resolved from a preceding movz/mov imm.
    The scan stops at the first branch/ret/bl (a prologue never has one) and
    sums every sp-lowering instruction: that is what lld reports as the
    "stack frame size".
    """
    if size <= 0 or size % 4 or (addr - vaddr) + size > len(code):
        return None
    base = addr - vaddr
    frame = 0
    regs = {}
    for off in range(0, min(size, MAX_PROLOGUE_INSNS * 4), 4):
        ins = int.from_bytes(code[base + off: base + off + 4], "little")
        # sub sp, sp, #imm{, lsl #12}  : 1 1 0 100010 sh imm12 11111 11111
        if (ins & 0xFF8003FF) == 0xD10003FF:
            imm12 = (ins >> 10) & 0xFFF
            frame += imm12 << (12 if (ins >> 22) & 1 else 0)
            continue
        # sub sp, sp, xN  (extended register, sxtx, imm3=0): 1 1 0 01011 0 0 Rm 011 000 11111 11111
        #   = 0xCB2003FF | Rm<<16   (GCC emits this for `sub sp, sp, xN`)
        if (ins & 0xFFE003FF) == 0xCB2003FF:
            rm = (ins >> 16) & 0x1F
            frame += regs.get(rm, 0)
            continue
        # sub sp, sp, xN, lsl #0  (shifted register): 1 1 0 01011 00 0 Rm 000000 11111 11111
        #   = 0xCB0003FF | Rm<<16
        if (ins & 0xFFE003FF) == 0xCB0003FF:
            rm = (ins >> 16) & 0x1F
            frame += regs.get(rm, 0)
            continue
        # stp xA, xB, [sp, #-N]!  : 1x101001 10 imm7 xB 11111 xA  (Rn=sp)
        if (ins & 0xFFC00000) == 0xA9800000 and ((ins >> 5) & 0x1F) == 31:
            imm7 = (ins >> 15) & 0x7F
            if imm7 & 0x40:
                imm7 -= 0x80
            if imm7 < 0:
                frame += -imm7 * 8
            continue
        # stp wA, wB, [sp, #-N]!  : 0x101001 10 imm7 wB 11111 wA
        if (ins & 0xFFC00000) == 0x29800000 and ((ins >> 5) & 0x1F) == 31:
            imm7 = (ins >> 15) & 0x7F
            if imm7 & 0x40:
                imm7 -= 0x80
            if imm7 < 0:
                frame += -imm7 * 4
            continue
        # movz xN, #imm{, lsl #16}  : 1 1 0 100101 hw imm16 xN
        if (ins & 0xFF800000) == 0xD2800000:
            hw = (ins >> 21) & 3
            rd = ins & 0x1F
            regs[rd] = ((ins >> 5) & 0xFFFF) << (16 * hw)
            continue
        # mov (register) xN, xM  : 0 0 0 11010110 00000 000000 xm 000000 xN = 0xAA0003E0 | rm<<16 | rd
        if (ins & 0xFFE0FFE0) == 0xAA0003E0:
            regs[ins & 0x1F] = regs.get((ins >> 16) & 0x1F, 0)
            continue
        # b / bl / br / blr / ret / b.cond / cbz / tbz end the prologue scan
        if (ins & 0x7C000000) == 0x14000000 or (ins & 0xFF000010) in (0x54000000, 0x34000000, 0x36000000) \
                or (ins & 0xFFFFFC1F) in (0xD65F0000, 0xD61F0000, 0xD63F0000):
            break
    return frame


def scan_elf(elf: Path, limit: int):
    prefix = _binutils_for(elf)
    sections = [".text", ".init.text", ".exit.text"]
    funcs = list_functions(elf, prefix)
    if not funcs:
        return {"measured": 0, "skipped": 0, "over_limit": [], "largest": None,
                "sections": [], "note": "no begonia FUNC symbols in %s" % elf}
    bad, measured, skipped, largest = [], 0, 0, (None, 0)
    used = []
    for sec in sections:
        code, vaddr = _section(elf, sec, prefix)
        if code is None:
            continue
        used.append(sec)
        for name, addr, size in funcs:
            if not (vaddr <= addr < vaddr + len(code)):
                continue
            frame = decode_arm64_frame(code, vaddr, addr, size)
            if frame is None:
                skipped += 1
                continue
            measured += 1
            if frame > largest[1]:
                largest = (name, frame)
            if frame > limit:
                bad.append((name, frame))
    return {"measured": measured, "skipped": skipped, "over_limit": bad,
            "largest": {"function": largest[0], "frame": largest[1]}, "sections": used}


def selftest(limit: int = DEFAULT_LIMIT):
    cc = shutil.which("aarch64-linux-gnu-gcc")
    if cc is None:
        return True, "no aarch64 cross compiler; decoder selftest skipped"
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "f.c"
        obj = Path(td) / "f.o"
        src.write_text(
            "int begonia_big(int x){volatile char b[4096]; b[x]=1; return b[0];}\n"
            "int begonia_small(int x){volatile char b[64]; b[x]=1; return b[0];}\n")
        r = subprocess.run([cc, "-O2", "-c", str(src), "-o", str(obj)], capture_output=True, text=True)
        if r.returncode != 0:
            return False, "fixture compile failed: %s" % r.stderr.strip()
        res = scan_elf(obj, limit)
        if res is None or not res.get("measured"):
            return False, "could not read .text of fixture: %s" % res
        names = {n for n, _ in res["over_limit"]}
        if "begonia_big" not in names or "begonia_small" in names or res["measured"] != 2:
            return False, "decoder mismatch: over=%s measured=%d largest=%s" % (
                sorted(names), res["measured"], res.get("largest"))
        return True, "decoder ok: big=%d small=%d" % (
            dict(res["over_limit"]).get("begonia_big", 0), 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", type=Path)
    ap.add_argument("--vmlinux", type=Path)
    ap.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    ap.add_argument("--json", type=Path)
    ap.add_argument("--selftest", action="store_true")
    a = ap.parse_args()

    if a.selftest:
        ok, msg = selftest(a.limit)
        print(("SELFTEST_PASS " if ok else "SELFTEST_FAIL ") + msg)
        return 0 if ok else 1

    report = {"gate": "begonia_stack_frames", "limit": a.limit,
              "log": None, "elf": None, "failures": []}
    if a.log is not None:
        hits = scan_log(a.log)
        report["log"] = {"path": str(a.log), "warnings": [
            {"line": n, "frame": f, "limit": l, "function": fn} for n, f, l, fn in hits]}
        for n, f, l, fn in hits:
            report["failures"].append("lld %s:%d stack frame size (%d) exceeds limit (%d) in %s"
                                      % (a.log.name, n, f, l, fn))
    if a.vmlinux is not None:
        res = scan_elf(a.vmlinux, a.limit)
        if res is None:
            report["failures"].append("elf could not read .text of %s" % a.vmlinux)
        else:
            report["elf"] = {"path": str(a.vmlinux), "measured": res["measured"],
                             "skipped": res["skipped"],
                             "largest": res.get("largest"),
                             "sections": res.get("sections"),
                             "over_limit": [{"function": n, "frame": f} for n, f in res["over_limit"]]}
            for n, f in res["over_limit"]:
                report["failures"].append("elf %s stack frame %d exceeds limit %d" % (n, f, a.limit))
    if a.json is not None:
        a.json.parent.mkdir(parents=True, exist_ok=True)
        a.json.write_text(json.dumps(report, indent=2) + "\n")
    for f in report["failures"]:
        print("STACK_FRAME_FAIL " + f)
    if not report["failures"]:
        print("STACK_FRAME_ACCEPTANCE_PASS limit=%d log=%s elf=%s" % (
            a.limit,
            "scanned" if a.log else "skipped",
            ("measured=%d" % report["elf"]["measured"]) if a.vmlinux and report["elf"] else "skipped"))
        return 0
    print("STACK_FRAME_ACCEPTANCE_FAIL count=%d" % len(report["failures"]))
    return 1


if __name__ == "__main__":
    sys.exit(main())
