#!/usr/bin/env python3
"""P2.16 / step 3: re-derive the "7916 extra symbols" number and split it.

Definitions (all reproducible from frozen artifacts, no build):
  ELF ordinary symbol : any symbol in the ELF symbol table (incl. local, not exported)
  kernel export       : a name in Module.symvers / vmlinux.symvers (EXPORT_SYMBOL*)
  KMI symbol          : a name in the official GKI symbol list
                        (artifacts/dist_full/abi_symbollist, 23 device lists concatenated,
                         deduplicated -- this is exactly the list Kleaf filters stg with)
  protected export    : android/abi_gki_protected_exports_aarch64 (330 names)
  device export       : export coming from a .ko (module column != vmlinux)

Outputs: logs/abi/symbol_audit_summary.txt, logs/abi/symbol_extra_7916.tsv,
         logs/abi/symbol_buckets.tsv
"""
import os
import re
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.chdir(ROOT)
LOG = "logs/abi"
os.makedirs(LOG, exist_ok=True)

NM = "sources/gki/prebuilts/clang/host/linux-x86/clang-r487747c/bin/llvm-nm"
BEG_VMLINUX_SYMVERS = "artifacts/dist_begonia/vmlinux.symvers"
BEG_MODULE_SYMVERS = "artifacts/dist_begonia/Module.symvers"
FULL_VMLINUX_SYMVERS = "artifacts/dist_full/vmlinux.symvers"
FULL_MODULE_SYMVERS = "artifacts/dist_full/kernel_aarch64_Module.symvers"
ABI_SYMBOLLIST = "artifacts/dist_full/abi_symbollist"
PROTECTED = "sources/gki/common/android/abi_gki_protected_exports_aarch64"
STG_TXT = "configs/kmi/abi_gki_aarch64.stg.txt"
BEG_VMLINUX = "artifacts/dist_begonia/vmlinux"


def parse_symvers(path):
    """-> list of (name, module, export_type)"""
    out = []
    if not os.path.exists(path):
        return out
    with open(path, "r", errors="replace") as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) < 4:
                continue
            name = parts[1].strip()
            module = parts[2].strip()
            etype = parts[3].strip()
            if name:
                out.append((name, module, etype))
    return out


def parse_symbollist(path):
    """-> set of symbol names from a [abi_symbol_list] file."""
    syms = set()
    with open(path, "r", errors="replace") as f:
        for line in f:
            s = line.strip()
            if not s or s.startswith("#") or s.startswith("["):
                continue
            syms.add(s)
    return syms


def parse_protected(path):
    syms = set()
    with open(path, "r", errors="replace") as f:
        for line in f:
            s = line.strip()
            if s and not s.startswith("#"):
                syms.add(s)
    return syms


def parse_stg_txt_symbols(path):
    """Count elf_symbol records and their names from the STG text proto."""
    names = set()
    n_blocks = 0
    in_block = False
    cur = None
    with open(path, "r", errors="replace") as f:
        for line in f:
            if line.startswith("elf_symbol {"):
                in_block = True
                n_blocks += 1
                cur = None
                continue
            if in_block:
                m = re.match(r'\s+name: "([^"]+)"', line)
                if m and cur is None:
                    cur = m.group(1)
                if line.startswith("}"):
                    if cur:
                        names.add(cur)
                    in_block = False
    return n_blocks, names


def nm_counts(path):
    r = subprocess.run([NM, "--defined-only", path], capture_output=True, text=True)
    defined = [l for l in r.stdout.splitlines() if l.strip()]
    r2 = subprocess.run([NM, path], capture_output=True, text=True)
    allsym = [l for l in r2.stdout.splitlines() if l.strip()]
    r3 = subprocess.run([NM, "-g", "--defined-only", path], capture_output=True, text=True)
    glob = [l for l in r3.stdout.splitlines() if l.strip()]
    undef = 0
    for l in allsym:
        parts = l.split()
        if len(parts) >= 2 and parts[0] == "U":
            undef += 1
    return {"total": len(allsym), "defined": len(defined), "global_defined": len(glob),
            "undefined": undef}


def main():
    beg_all = parse_symvers(BEG_MODULE_SYMVERS)
    beg_vml = parse_symvers(BEG_VMLINUX_SYMVERS)
    full_vml = parse_symvers(FULL_VMLINUX_SYMVERS)
    full_mod = parse_symvers(FULL_MODULE_SYMVERS)
    kmi = parse_symbollist(ABI_SYMBOLLIST)
    prot = parse_protected(PROTECTED)
    stg_blocks, stg_names = parse_stg_txt_symbols(STG_TXT)

    beg_names = {n for n, m, t in beg_all}
    beg_vml_names = {n for n, m, t in beg_vml}
    full_names = {n for n, m, t in full_vml} | {n for n, m, t in full_mod}

    extra = beg_names - kmi
    missing = kmi - beg_names
    extra_vml = extra & beg_vml_names
    extra_mod = extra - beg_vml_names
    extra_prot = extra & prot
    kmi_not_full = kmi - full_names

    lines = []
    w = lines.append
    w("== inputs ==")
    w(f"begonia Module.symvers        : {len(beg_all)} lines / {len(beg_names)} unique exports")
    w(f"begonia vmlinux.symvers       : {len(beg_vml)} lines / {len(beg_vml_names)} unique")
    w(f"official vmlinux.symvers      : {len(full_vml)} unique")
    w(f"official kernel_aarch64_Module.symvers: {len(full_mod)} unique")
    w(f"official export union         : {len(full_names)} unique")
    w(f"KMI list (abi_symbollist dedup): {len(kmi)}")
    w(f"protected exports list        : {len(prot)}")
    w(f"STG text proto                : {stg_blocks} elf_symbol blocks / {len(stg_names)} unique names")
    w("")
    w("== the 7916 number ==")
    w(f"begonia exports NOT in KMI list = {len(extra)}")
    w(f"  of which from vmlinux        = {len(extra_vml)}")
    w(f"  of which from .ko modules    = {len(extra_mod)}")
    w(f"  of which in protected exports= {len(extra_prot)}")
    w(f"KMI symbols missing from build = {len(missing)}")
    w(f"KMI symbols not in official export union = {len(kmi_not_full)}")
    w("")
    nm = nm_counts(BEG_VMLINUX)
    w("== ELF symbol table of dist_begonia/vmlinux (llvm-nm) ==")
    w(f"total symbols={nm['total']} defined={nm['defined']} "
      f"global_defined={nm['global_defined']} undefined={nm['undefined']}")
    w("")
    w("== reconciliation ==")
    w(f"vmlinux exports {len(beg_vml_names)} of {nm['global_defined']} global defined "
      f"({100.0*len(beg_vml_names)/max(1,nm['global_defined']):.2f}%)")
    w(f"previous metric: build_syms={len(beg_vml)} (vmlinux.symvers lines), "
      f"ref_syms={len(kmi)} (abi_symbollist dedup), "
      f"extra = {len(beg_all)} - {len(kmi)} = {len(beg_names) - len(kmi)}")
    w(f"recomputed extra = {len(beg_all)} unique exports - {len(kmi)} KMI = {len(beg_names)-len(kmi)}"
      f"  (matches 7916: {len(beg_names)-len(kmi) == 7916})")

    with open(f"{LOG}/symbol_audit_summary.txt", "w") as f:
        f.write("\n".join(lines) + "\n")
    print("\n".join(lines))

    # buckets table
    with open(f"{LOG}/symbol_buckets.tsv", "w") as f:
        f.write("bucket\tcount\tdefinition\n")
        f.write(f"elf_ordinary_total\t{nm['total']}\tall ELF symbols incl local (nm vmlinux)\n")
        f.write(f"elf_global_defined\t{nm['global_defined']}\tglobal defined ELF symbols\n")
        f.write(f"begonia_exports_total\t{len(beg_names)}\tunique EXPORT_SYMBOL* names (vmlinux+ko)\n")
        f.write(f"kmi_list\t{len(kmi)}\tofficial GKI KMI symbol list\n")
        f.write(f"kmi_covered\t{len(kmi & beg_names)}\tKMI names exported by begonia build\n")
        f.write(f"kmi_missing\t{len(missing)}\tKMI names not exported by begonia build\n")
        f.write(f"export_not_kmi\t{len(extra)}\texports outside KMI list (=7916)\n")
        f.write(f"export_not_kmi_vmlinux\t{len(extra_vml)}\t  from vmlinux\n")
        f.write(f"export_not_kmi_module\t{len(extra_mod)}\t  from .ko modules (device exports)\n")
        f.write(f"export_not_kmi_protected\t{len(extra_prot)}\t  also in protected-exports list\n")
        f.write(f"protected_exports\t{len(prot)}\tprotected export list size\n")

    # per-symbol table
    bmod = {n: (m, t) for n, m, t in beg_all}
    with open(f"{LOG}/symbol_extra_7916.tsv", "w") as f:
        f.write("symbol\tmodule\texport_type\tin_vmlinux\tin_protected_exports\tin_official_export_union\n")
        for n in sorted(extra):
            m, t = bmod[n]
            f.write(f"{n}\t{m}\t{t}\t{int(n in beg_vml_names)}\t{int(n in prot)}\t{int(n in full_names)}\n")

    extra_sorted = sorted(extra)
    with open(f"{LOG}/symbol_extra_samples.txt", "w") as f:
        f.write("first 40:\n" + "\n".join(extra_sorted[:40]) +
                "\n\nlast 40:\n" + "\n".join(extra_sorted[-40:]) + "\n")


if __name__ == "__main__":
    main()
