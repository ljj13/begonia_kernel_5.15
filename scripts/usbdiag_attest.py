#!/usr/bin/env python3
"""Create a fail-closed, machine-readable build attestation for P3-D.6.

This is the *producer* half of the USB diagnostic provenance gate.  Run it in
the same job as the Kleaf build, after the dist and boot image exist.  The
consumer (check_usbdiag_provenance.py) independently re-hashes the live dist,
boot image, source tree and patch series and refuses anything that disagrees.

The attestation is an inventory of build-time facts, not a verdict.  A build
log that names the exact usb_diag dist target and ends in the success marker
is mandatory unless --synthetic-test is given (unit tests only; such an
attestation can never pass the normal checker).
"""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

SCHEMA = "begonia-usbdiag-attestation/1"
DEFAULT_TARGET = "//common:kernel_aarch64_begonia_usb_diag_dist"
REQUIRED_PATCHES = ("0031", "0032", "0033", "0034")
PROFILES = {
    "usbdiag": {
        "target": DEFAULT_TARGET,
        "image_name": "begonia-p3c12-v20-usb-diagnostic-boot.img",
        "dirty_paths": ("tools/usb_diag_initramfs", "tools/usb_diag_collector",
                        "scripts/build_usbdiag.sh", "scripts/check_usbdiag_provenance.py",
                        "scripts/usbdiag_attest.py", "patches"),
        "tracked": ("tools/usb_diag_initramfs/init.c", "tools/usb_diag_initramfs/Makefile",
                    "tools/usb_diag_initramfs/tools/mk_initramfs.py"),
    },
    "combined": {
        "target": "//common:kernel_aarch64_begonia_combined_v20_dist",
        "image_name": "begonia-p3c12-v20-combined-boot.img",
        "dirty_paths": ("tools/combined_diag_initramfs", "tools/usb_diag_collector",
                        "scripts/build_combined_diag.sh", "scripts/build_usbdiag.sh",
                        "scripts/check_usbdiag_provenance.py", "scripts/usbdiag_attest.py",
                        "scripts/verify_diag_boot_image.py", "patches"),
        "tracked": ("tools/combined_diag_initramfs/init.c", "tools/combined_diag_initramfs/Makefile",
                    "tools/combined_diag_initramfs/tools/mk_initramfs.py"),
    },
}


class AttestError(RuntimeError):
    pass


def sha256_file(path, chunk=4 * 1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def file_fact(path):
    p = Path(path)
    if not p.is_file():
        raise AttestError("required file missing: %s" % p)
    st = p.stat()
    return {"path": str(p.resolve()), "bytes": st.st_size,
            "mtime_ns": st.st_mtime_ns, "sha256": sha256_file(p)}


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        raise AttestError("git %s failed in %s: %s" % (" ".join(args), cwd,
                                                        r.stderr.strip()))
    return r.stdout.strip()


def find_dtb(dist):
    for rel in ("mt6785-begonia.dtb", "dtb/mt6785-begonia.dtb", "mt6785.dtb"):
        p = dist / rel
        if p.is_file():
            return p.resolve()
    raise AttestError("no begonia DTB in dist (mt6785-begonia.dtb)")


def patch_inventory(repo):
    pdir = repo / "patches"
    patches = sorted(pdir.glob("*.patch"), key=lambda p: p.name)
    if not patches:
        raise AttestError("no patches/*.patch in %s" % repo)
    entries, lines = [], []
    by_prefix = {}
    for p in patches:
        digest = sha256_file(p)
        entries.append({"name": p.name, "sha256": digest,
                        "bytes": p.stat().st_size})
        lines.append("%s  patches/%s\n" % (digest, p.name))
        prefix = p.name.split("-", 1)[0]
        if prefix in by_prefix:
            raise AttestError("duplicate patch prefix %s" % prefix)
        by_prefix[prefix] = p.name
    missing = [x for x in REQUIRED_PATCHES if x not in by_prefix]
    if missing:
        raise AttestError("required patches missing from series: %s" % missing)
    if "0038" in by_prefix:
        wdt = "0038-core-diag"
    elif "0037" in by_prefix:
        wdt = "0037-keepalive"
    else:
        raise AttestError("no verified watchdog patch (0037 or 0038) in series")
    series_sha = hashlib.sha256("".join(lines).encode()).hexdigest()
    return {"count": len(entries), "series_sha256": series_sha,
            "patches": entries, "required_present": list(REQUIRED_PATCHES),
            "watchdog_patch": by_prefix.get("0038") or by_prefix["0037"],
            "watchdog_revision": wdt}


def validate_build_log(log_path, target, synthetic):
    if synthetic:
        return {"path": str(Path(log_path).resolve()) if log_path else "<synthetic>",
                "synthetic": True, "bytes": 0, "sha256": None,
                "target_line_found": True, "success_marker": "SYNTHETIC_NOT_A_BUILD"}
    if not log_path:
        raise AttestError("--build-log is required (or use --synthetic-test for unit tests)")
    p = Path(log_path).resolve()
    if not p.is_file():
        raise AttestError("build log not found: %s" % p)
    text = p.read_text(encoding="utf-8", errors="replace")
    target_line = "TARGET=" + target
    if target_line not in text.splitlines():
        raise AttestError("build log does not contain exact line %r (wrong target?)" % target_line)
    markers = [ln.strip() for ln in text.splitlines()
               if ln.strip() in ("BUILD_OK", "BUILD_FAILED")]
    if not markers or markers[-1] != "BUILD_OK":
        raise AttestError("build log does not end in BUILD_OK (last marker: %r)" %
                          (markers[-1] if markers else None))
    fact = file_fact(p)
    fact.update({"synthetic": False, "target_line_found": True,
                 "success_marker": "BUILD_OK", "target": target})
    return fact


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    root = Path(__file__).resolve().parent.parent
    ap.add_argument("--dist", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--image", default=None, help="final boot image (required unless --synthetic-test)")
    ap.add_argument("--ramdisk", default=None, help="cpio.gz actually packed into --image")
    ap.add_argument("--common", default=os.environ.get("BEGONIA_COMMON", "/home/Fog/projects/begonia-gki-5.15/sources/gki/common"))
    ap.add_argument("--repo", default=str(root))
    ap.add_argument("--build-log", default=None)
    ap.add_argument("--profile", default="usbdiag", choices=sorted(PROFILES),
                    help="diagnostic profile: usbdiag (P3-D.6) or combined (P3-D.8.2)")
    ap.add_argument("--target", default=None)
    ap.add_argument("--label", default="FINAL_CANDIDATE")
    ap.add_argument("--synthetic-test", action="store_true",
                    help="unit-test fixtures only: skip log and clean-source requirements")
    a = ap.parse_args()
    prof = PROFILES[a.profile]
    if a.target is None:
        a.target = prof["target"]
    try:
        dist = Path(a.dist).resolve()
        repo = Path(a.repo).resolve()
        if not dist.is_dir():
            raise AttestError("dist directory not found: %s" % dist)
        if a.target != prof["target"] and not a.synthetic_test:
            raise AttestError("attestation target must be %s" % prof["target"])
        art = {}
        for name in ("Image", "Image.gz", ".config", "System.map", "vmlinux"):
            art[name] = file_fact(dist / name)
        dtb = find_dtb(dist)
        art["dtb"] = file_fact(dtb)
        art["dtb"]["name"] = "mt6785-begonia.dtb"
        # A dist whose two kernel representations disagree is corrupt/stale.
        h = hashlib.sha256()
        with gzip.open(dist / "Image.gz", "rb") as gz:
            while True:
                b = gz.read(4 * 1024 * 1024)
                if not b:
                    break
                h.update(b)
        if h.hexdigest() != art["Image"]["sha256"]:
            raise AttestError("Image.gz does not decompress to Image in dist")
        if a.synthetic_test:
            image = Path(a.image).resolve() if a.image else None
            rd = Path(a.ramdisk).resolve() if a.ramdisk else None
            if image is None or not image.is_file():
                raise AttestError("--image required for attestation")
            if rd is None or not rd.is_file():
                raise AttestError("--ramdisk required for attestation")
        else:
            if not a.image or not Path(a.image).is_file():
                raise AttestError("--image (existing packed boot image) is required")
            if not a.ramdisk or not Path(a.ramdisk).is_file():
                raise AttestError("--ramdisk (packed cpio.gz) is required")
            image, rd = Path(a.image).resolve(), Path(a.ramdisk).resolve()
        art["ramdisk"] = file_fact(rd)
        art["boot_image"] = file_fact(image)
        art["boot_image"]["name"] = prof["image_name"]
        log = validate_build_log(a.build_log, a.target, a.synthetic_test)

        if not Path(a.common).is_dir():
            raise AttestError("common tree not found: %s" % a.common)
        common_head = git(a.common, "rev-parse", "HEAD")
        common_tree = git(a.common, "rev-parse", "HEAD^{tree}")
        common_status = git(a.common, "status", "--porcelain", "--untracked-files=normal")
        if common_status and not a.synthetic_test:
            raise AttestError("common tree is dirty (%d entries); commit/freeze before attesting:\n%s" %
                              (len(common_status.splitlines()), "\n".join(common_status.splitlines()[:12])))
        project_head = git(repo, "rev-parse", "HEAD")
        project_branch = git(repo, "rev-parse", "--abbrev-ref", "HEAD")
        dirty_paths = [x for x in git(repo, "status", "--porcelain", "--untracked-files=all",
                                      "--", *prof["dirty_paths"]).splitlines() if x]
        if dirty_paths and not a.synthetic_test:
            raise AttestError("USB diagnostic sources/patches are not committed:\n" +
                              "\n".join(dirty_paths[:20]))
        if not a.synthetic_test:
            # Both halves of the initramfs must be tracked at the attested HEAD.
            for rel in prof["tracked"]:
                subprocess.run(["git", "-C", str(repo), "cat-file", "-e", "HEAD:" + rel],
                               check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        patches = patch_inventory(repo)
        record = {
            "schema": SCHEMA,
            "created_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "label": a.label,
            "profile": a.profile,
            "synthetic_test_only": bool(a.synthetic_test),
            "target": a.target,
            "dist": {"path": str(dist), "name": dist.name},
            "common": {"path": str(Path(a.common).resolve()), "head": common_head,
                       "tree": common_tree, "dirty_entries": len(common_status.splitlines())},
            "project": {"path": str(repo), "head": project_head, "branch": project_branch,
                        "dirty_diag_paths": dirty_paths},
            "patches": patches,
            "artifacts": art,
            "build_log": log,
        }
        out = Path(a.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        print("ATTESTATION_WRITTEN=%s" % out.resolve())
        print("ATTESTATION_SHA256=%s" % sha256_file(out))
        print("WATCHDOG_REVISION_EXPECTED=%s PATCH_COUNT=%d" % (patches["watchdog_revision"], patches["count"]))
        print("COMMON_TREE=%s PROJECT_HEAD=%s" % (common_tree, project_head))
        return 0
    except (AttestError, OSError, subprocess.CalledProcessError, gzip.BadGzipFile) as exc:
        print("ATTESTATION_FAILED: %s" % exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
