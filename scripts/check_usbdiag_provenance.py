#!/usr/bin/env python3
"""Fail-closed provenance gate for the P3-D.6 USB diagnostic boot image.

Twelve required checks (stable ids):
  common_tree, patch_count, image_sha256, image_gz_sha256, config_sha256,
  ramdisk_sha256, dtb_sha256, boot_img_sha256, udc_config_present,
  watchdog_config_present, key_driver_symbols_present,
  embedded_kernel_byte_identical

Inputs are independently re-read from disk.  The attestation only supplies
the build-time expectations produced by usbdiag_attest.py; every hash is
recomputed and source identities are checked against the live tree.  Any
missing/malformed input, wrong dist, wrong target, dirty source identity,
missing marker, or changed byte fails the verdict and exits nonzero.

Exit codes: 0 = all 12 checks and all guards PASS (production only);
1 = provenance FAIL.  --synthetic-test exists solely for the hermetic unit
tests and can never produce a production PASS.
"""
import argparse
import datetime as dt
import gzip
import hashlib
import json
import mmap
import os
from pathlib import Path
import struct
import subprocess
import sys

SCHEMA = "begonia-usbdiag-attestation/1"
DEFAULT_TARGET = "//common:kernel_aarch64_begonia_usb_diag_dist"
PROFILES = {
    "usbdiag": {
        "target": DEFAULT_TARGET,
        "dirty_paths": ("tools/usb_diag_initramfs", "tools/usb_diag_collector",
                        "scripts/build_usbdiag.sh", "scripts/check_usbdiag_provenance.py",
                        "scripts/usbdiag_attest.py", "patches"),
    },
    "combined": {
        "target": "//common:kernel_aarch64_begonia_combined_v20_dist",
        "dirty_paths": ("tools/combined_diag_initramfs", "tools/usb_diag_collector",
                        "scripts/build_combined_diag.sh", "scripts/build_usbdiag.sh",
                        "scripts/check_usbdiag_provenance.py", "scripts/usbdiag_attest.py",
                        "scripts/verify_diag_boot_image.py", "patches"),
    },
}
# P3-D.8.2 combined debug image: safe framebuffer route A + Boot State UI +
# USB gadget, and none of the native display / TEEI / ION-shim stacks.
COMBINED_REQUIRED_CONFIGS = [
    "BEGONIA_BOOT_STATE", "BEGONIA_BOOT_UI", "DRM_SIMPLEDRM",
    "DRM_SIMPLEDRM_BEGONIA_FBTEST", "FRAMEBUFFER_CONSOLE", "FB", "VT",
]
COMBINED_FORBIDDEN_CONFIGS = [
    "DRM_MEDIATEK", "PHY_MTK_MIPI_DSI_MT6785", "DRM_PANEL_CSOT_NT36672A",
    "BACKLIGHT_LM36273", "BEGONIA_DISPLAY_DT_NATIVE", "BEGONIA_TEEI",
    "BEGONIA_ION_COMPAT",
]
REQUIRED_IDS = [
    "common_tree", "patch_count", "image_sha256", "image_gz_sha256",
    "config_sha256", "ramdisk_sha256", "dtb_sha256", "boot_img_sha256",
    "udc_config_present", "watchdog_config_present",
    "key_driver_symbols_present", "embedded_kernel_byte_identical",
]
UDC_CONFIGS = [
    "PHY_MTK_MT6785_USB", "USB_MTU3", "USB_GADGET", "USB_LIBCOMPOSITE",
    "USB_F_ACM", "USB_F_FS", "USB_CONFIGFS", "USB_CONFIGFS_SERIAL",
    "USB_CONFIGFS_ACM", "USB_CONFIGFS_F_FS",
]
WATCHDOG_CONFIGS = [
    "WATCHDOG", "WATCHDOG_CORE", "WATCHDOG_HANDLE_BOOT_ENABLED",
    "MEDIATEK_WATCHDOG", "HW_RANDOM_MT67XX", "HW_RANDOM_MTK",
]
OTHER_REQUIRED_CONFIGS = ["SCSI_UFS_MEDIATEK", "BEGONIA_BOOT_DIAG", "BEGONIA_USB_DT_COMPAT"]
BASE_SYMBOLS = [
    "mt6785_usb_phy_probe", "mtu3_probe", "ssusb_gadget_init", "mtu3_gadget_setup",
    "configfs_register_subsystem", "acm_alloc_func", "ffs_func_bind",
    "usb_get_function_instance", "mtk_wdt_probe", "mtk_wdt_ping",
    "mtk_wdt_restart", "mtk_rng_probe", "ufshcd_probe_hba",
    "ufshcd_pltfrm_init",
]
REQUIRED_PATCH_PREFIXES = ("0031", "0032", "0033", "0034")


def sha256_file(path, chunk=4 * 1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def git(cwd, *args):
    r = subprocess.run(["git", "-C", str(cwd), *args], text=True,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if r.returncode != 0:
        raise RuntimeError("git %s: %s" % (" ".join(args), r.stderr.strip()))
    return r.stdout.strip()


def patch_inventory(repo):
    pdir = Path(repo) / "patches"
    patches = sorted(pdir.glob("*.patch"), key=lambda p: p.name)
    entries, lines, by_prefix = [], [], {}
    for p in patches:
        d = sha256_file(p)
        entries.append({"name": p.name, "sha256": d})
        lines.append("%s  patches/%s\n" % (d, p.name))
        pre = p.name.split("-", 1)[0]
        by_prefix.setdefault(pre, []).append(p.name)
    series = hashlib.sha256("".join(lines).encode()).hexdigest()
    wdt = "0038-core-diag" if "0038" in by_prefix else ("0037-keepalive" if "0037" in by_prefix else "missing")
    return {"count": len(entries), "series_sha256": series, "patches": entries,
            "by_prefix": by_prefix, "watchdog_revision": wdt}


def config_map(text):
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.startswith("CONFIG_"):
            out[k[len("CONFIG_"):]] = v.strip()
    return out


def parse_boot(data):
    """AOSP boot header v2.  Returns geometry and payload slices."""
    if len(data) < 2048 or data[:8] != b"ANDROID!":
        raise ValueError("not an ANDROID! boot image")
    page, hv = struct.unpack_from("<II", data, 36)
    ksz, = struct.unpack_from("<I", data, 8)
    rsz, = struct.unpack_from("<I", data, 16)
    ssz, = struct.unpack_from("<I", data, 24)
    dtb_sz, = struct.unpack_from("<I", data, 1648)
    if page < 2048 or page > 65536 or page & (page - 1):
        raise ValueError("invalid page size %d" % page)
    al = lambda n: (n + page - 1) // page * page
    koff = page
    roff = koff + al(ksz)
    soff = roff + al(rsz)
    doff = soff + al(ssz)
    dend = doff + dtb_sz
    if dend > len(data):
        raise ValueError("segments exceed file size")
    return {"page": page, "header_version": hv, "kernel_size": ksz,
            "ramdisk_size": rsz, "second_size": ssz, "dtb_size": dtb_sz,
            "kernel_off": koff, "ramdisk_off": roff, "dtb_off": doff,
            "tail_end": dend, "size": len(data),
            "kernel": data[koff:koff + ksz], "ramdisk": data[roff:roff + rsz],
            "dtb": data[doff:dend], "tail": data[dend:]}


def contains_marker(path, marker):
    with open(path, "rb") as fh:
        with mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            return mm.find(marker) != -1


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    root = Path(__file__).resolve().parent.parent
    ap.add_argument("--image", required=True)
    ap.add_argument("--dist", required=True)
    ap.add_argument("--attestation", required=True)
    ap.add_argument("--ramdisk", default=None, help="optional on-disk cpio.gz to also match")
    ap.add_argument("--repo", default=str(root))
    ap.add_argument("--common", default=os.environ.get("BEGONIA_COMMON", "/home/Fog/projects/begonia-gki-5.15/sources/gki/common"))
    ap.add_argument("--report", default=None, help="JSON report output path")
    ap.add_argument("--expected-attestation-sha256", default=None)
    ap.add_argument("--profile", default="usbdiag", choices=sorted(PROFILES),
                    help="diagnostic profile: usbdiag (P3-D.6) or combined (P3-D.8.2)")
    ap.add_argument("--synthetic-test", action="store_true",
                    help="hermetic unit test mode; never valid as a production PASS")
    a = ap.parse_args()
    prof = PROFILES[a.profile]
    checks, guards = {}, []
    for cid in REQUIRED_IDS:
        checks[cid] = {"id": cid, "result": "FAIL", "detail": "not evaluated"}

    def chk(cid, ok, detail="", **ev):
        checks[cid] = {"id": cid, "result": "PASS" if ok else "FAIL",
                       "detail": detail, **ev}
        return bool(ok)

    def guard(name, ok, detail="", **ev):
        guards.append({"name": name, "result": "PASS" if ok else "FAIL",
                       "detail": detail, **ev})
        return bool(ok)

    att, att_sha, image_p, dist, repo = None, None, Path(a.image), Path(a.dist), Path(a.repo)
    try:
        att_p = Path(a.attestation)
        att_sha = sha256_file(att_p)
        att = json.loads(att_p.read_text(encoding="utf-8"))
        guard("attestation_schema", att.get("schema") == SCHEMA,
              "expected %s got %r" % (SCHEMA, att.get("schema")))
        if a.expected_attestation_sha256:
            guard("attestation_sha256", att_sha == a.expected_attestation_sha256.lower(),
                  "attestation file digest mismatch")
        is_syn = bool(att.get("synthetic_test_only"))
        guard("attestation_not_synthetic", a.synthetic_test or not is_syn,
              "synthetic attestation is valid for unit tests only")
        guard("label_final_candidate", a.synthetic_test or att.get("label") == "FINAL_CANDIDATE",
              "label=%r (INVALID_FOR_DEVICE_TEST / candidate cannot pass)" % att.get("label"))
        guard("target_exact", att.get("target") == prof["target"],
              "expected %s got %r" % (prof["target"], att.get("target")))
        guard("profile_matches", att.get("profile", "usbdiag") == a.profile,
              "expected profile %r got %r" % (a.profile, att.get("profile", "usbdiag")))
        # Build-log evidence: exact target line, last marker BUILD_OK, unchanged bytes.
        bl = att.get("build_log") or {}
        if a.synthetic_test:
            guard("build_log_evidence", True, "synthetic unit-test fixture (not a build)")
        else:
            blp = Path(str(bl.get("path", "")))
            ok = (bl.get("synthetic") is False and bl.get("target_line_found") is True and
                  bl.get("success_marker") == "BUILD_OK" and blp.is_file() and
                  sha256_file(blp) == bl.get("sha256"))
            marker_ok = False
            if ok:
                txt = blp.read_text(encoding="utf-8", errors="replace")
                marks = [x.strip() for x in txt.splitlines() if x.strip() in ("BUILD_OK", "BUILD_FAILED")]
                marker_ok = ("TARGET=" + prof["target"]) in [x.strip() for x in txt.splitlines()] \
                    and bool(marks) and marks[-1] == "BUILD_OK"
            guard("build_log_evidence", ok and marker_ok,
                  "log must exist with attested sha256, exact TARGET=%s, last marker BUILD_OK" % prof["target"],
                  build_log=str(blp))
    except Exception as exc:
        guard("attestation_readable", False, "%s: %s" % (type(exc).__name__, exc))

    # ---- 1 common_tree / 2 patch_count --------------------------------------
    try:
        live_head = git(a.common, "rev-parse", "HEAD")
        live_tree = git(a.common, "rev-parse", "HEAD^{tree}")
        live_status = git(a.common, "status", "--porcelain", "--untracked-files=normal")
        ac = att["common"]
        ok = (live_head == ac["head"] and live_tree == ac["tree"] and
              len(live_status.splitlines()) == 0 and ac.get("dirty_entries") == 0)
        chk("common_tree", ok, "live common HEAD/tree must equal attested build-time tree and be clean",
            live_head=live_head, live_tree=live_tree, attested_head=ac["head"],
            attested_tree=ac["tree"], dirty_entries=len(live_status.splitlines()))
    except Exception as exc:
        chk("common_tree", False, "error: %s" % exc)
    try:
        inv = patch_inventory(repo)
        ap_ = att["patches"]
        live_names = [p["name"] for p in inv["patches"]]
        att_names = [p["name"] for p in ap_["patches"]]
        missing_req = [p for p in REQUIRED_PATCH_PREFIXES if p not in inv["by_prefix"]]
        ok = (inv["count"] == ap_["count"] and inv["series_sha256"] == ap_["series_sha256"] and
              live_names == att_names and not missing_req and inv["watchdog_revision"] != "missing")
        chk("patch_count", ok, "live series must match attested count/series sha; 0031-0034 and verified watchdog required",
            live_count=inv["count"], attested_count=ap_["count"],
            live_series_sha256=inv["series_sha256"], attested_series_sha256=ap_["series_sha256"],
            missing_required=missing_req, watchdog_revision=inv["watchdog_revision"])
        guard("required_watchdog_patch", inv["watchdog_revision"] in ("0037-keepalive", "0038-core-diag"),
              "revision=%s" % inv["watchdog_revision"])
        if att.get("project"):
            ph = git(repo, "rev-parse", "HEAD")
            pd = [x for x in git(repo, "status", "--porcelain", "--untracked-files=all",
                                 "--", *prof["dirty_paths"]).splitlines() if x]
            guard("project_source_provenance",
                  a.synthetic_test or (ph == att["project"]["head"] and not pd),
                  "project HEAD must equal attested commit and diag sources/patches must be clean",
                  live_head=ph, attested_head=att["project"]["head"], dirty_paths=pd[:20])
    except Exception as exc:
        chk("patch_count", False, "error: %s" % exc)

    # ---- dist artifacts 3/4/5/7 + DTB segment -------------------------------
    art = (att or {}).get("artifacts", {})
    cfg = {}
    try:
        p = dist / "Image"
        got = sha256_file(p)
        chk("image_sha256", got == art["Image"]["sha256"], "dist Image bytes vs attested SHA256",
            actual=got, expected=art["Image"]["sha256"])
    except Exception as exc:
        chk("image_sha256", False, "error: %s" % exc)
    try:
        p = dist / "Image.gz"
        got = sha256_file(p)
        chk("image_gz_sha256", got == art["Image.gz"]["sha256"], "dist Image.gz bytes vs attested SHA256",
            actual=got, expected=art["Image.gz"]["sha256"])
    except Exception as exc:
        chk("image_gz_sha256", False, "error: %s" % exc)
    try:
        p = dist / ".config"
        got = sha256_file(p)
        chk("config_sha256", got == art[".config"]["sha256"], "dist .config bytes vs attested SHA256",
            actual=got, expected=art[".config"]["sha256"])
        cfg = config_map(p.read_text(encoding="utf-8", errors="replace"))
        if cfg:
            req_cfgs = list(OTHER_REQUIRED_CONFIGS)
            if a.profile == "combined":
                req_cfgs += COMBINED_REQUIRED_CONFIGS
            miss = [k for k in req_cfgs if cfg.get(k) != "y"]
            guard("diag_ufs_hwrng_target_configs", not miss, "required =y configs: %s" % req_cfgs,
                  missing_or_not_y=miss)
            if a.profile == "combined":
                bad = [k for k in COMBINED_FORBIDDEN_CONFIGS if cfg.get(k) == "y"]
                guard("combined_no_native_display_tee_ion", not bad,
                      "combined debug image must not enable native DRM/DSI/panel/backlight/TEEI/ION shim",
                      forbidden_present=bad)
    except Exception as exc:
        chk("config_sha256", False, "error: %s" % exc)
    boot, dtb_bytes = None, None
    try:
        dtbp = dist / "mt6785-begonia.dtb"
        if not dtbp.is_file():
            dtbp = dist / "dtb/mt6785-begonia.dtb"
        actual = sha256_file(dtbp)
        dtb_bytes = dtbp.read_bytes()
        ok = actual == art["dtb"]["sha256"]
        chk("dtb_sha256", ok, "dist mt6785-begonia.dtb vs attested SHA256",
            actual=actual, expected=art["dtb"]["sha256"])
    except Exception as exc:
        chk("dtb_sha256", False, "error: %s" % exc)

    # ---- boot image parse and 8 boot_img_sha256 -----------------------------
    try:
        if image_p.is_file():
            actual = sha256_file(image_p)
            chk("boot_img_sha256", actual == art["boot_image"]["sha256"],
                "packed boot image vs SHA256 recorded at attestation",
                actual=actual, expected=art["boot_image"]["sha256"])
            boot = parse_boot(image_p.read_bytes())
            guard("boot_header_magic", True, "ANDROID! magic present")
            guard("boot_header_version_2", boot["header_version"] == 2,
                  "header_version=%d" % boot["header_version"])
            guard("boot_page_2048", boot["page"] == 2048, "page=%d" % boot["page"])
            guard("boot_fits_64MiB", boot["size"] <= 64 * 1024 * 1024,
                  "bytes=%d" % boot["size"])
            guard("boot_no_avb_footer", b"AVBf" not in image_p.read_bytes()[-64:],
                  "no fake AVB signature footer")
        else:
            chk("boot_img_sha256", False, "boot image missing: %s" % image_p)
    except Exception as exc:
        chk("boot_img_sha256", False, "error: %s" % exc)

    # ---- 6 ramdisk_sha256 ----------------------------------------------------
    try:
        expected = art["ramdisk"]["sha256"]
        embedded = hashlib.sha256(boot["ramdisk"]).hexdigest()
        ok = embedded == expected and boot["ramdisk_size"] == art["ramdisk"]["bytes"]
        detail = {"embedded_sha256": embedded, "expected_sha256": expected,
                  "embedded_bytes": boot["ramdisk_size"], "expected_bytes": art["ramdisk"]["bytes"]}
        ondisk = Path(art["ramdisk"]["path"])
        # The build staging area may be archived after the image is packed;
        # the boot image and the attested hash remain the primary evidence.
        if ondisk.is_file() and not a.synthetic_test:
            ds = sha256_file(ondisk)
            detail["attested_ramdisk_path_sha256"] = ds
            ok = ok and ds == expected
        if a.ramdisk:
            ds = sha256_file(Path(a.ramdisk))
            detail["cli_ramdisk_sha256"] = ds
            ok = ok and ds == expected
            detail["cli_ramdisk"] = str(Path(a.ramdisk).resolve())
        chk("ramdisk_sha256", ok, "boot ramdisk payload must equal attested deterministic cpio.gz", **detail)
    except Exception as exc:
        chk("ramdisk_sha256", False, "error: %s" % exc)

    # ---- 9 UDC config / 10 watchdog config ----------------------------------
    try:
        miss = [k for k in UDC_CONFIGS if cfg.get(k) != "y"]
        chk("udc_config_present", bool(cfg) and not miss,
            "MT6785 USB PHY + MTU3 UDC + Gadget + ConfigFS + ACM + FunctionFS must be =y",
            required=UDC_CONFIGS, missing_or_not_y=miss)
    except Exception as exc:
        chk("udc_config_present", False, "error: %s" % exc)
    try:
        miss = [k for k in WATCHDOG_CONFIGS if cfg.get(k) != "y"]
        chk("watchdog_config_present", bool(cfg) and not miss,
            "watchdog core/boot handling/MediaTek WDT + MT67XX/MTK HWRNG must be =y",
            required=WATCHDOG_CONFIGS, missing_or_not_y=miss)
    except Exception as exc:
        chk("watchdog_config_present", False, "error: %s" % exc)

    # ---- 11 key driver symbols + revision markers ----------------------------
    try:
        sm = (dist / "System.map").read_text(encoding="utf-8", errors="replace")
        syms = {ln.split()[-1] for ln in sm.splitlines() if ln.strip()}
        missing_syms = [s for s in BASE_SYMBOLS if s not in syms]
        rev = inv["watchdog_revision"] if 'inv' in locals() else (att or {}).get("patches", {}).get("watchdog_revision")
        vmlinux = dist / "vmlinux"
        markers = [("MT6785 forensic mode", "UFS diagnostics (patch 0034)"),
                   ("mt67xx-rng", "MT67XX HWRNG diagnostics (patch 0033)")]
        if rev == "0038-core-diag":
            markers.append(("BEGONIA-WDT-DIAG", "reviewed core-aligned WDT diagnostics (patch 0038)"))
        elif rev == "0037-keepalive":
            markers.append(("BEGONIA-WDT", "verified WDT keepalive (patch 0037)"))
            if "begonia_wdt_keepalive" not in syms:
                missing_syms.append("begonia_wdt_keepalive")
        marker_res = {}
        for m, why in markers:
            present = vmlinux.is_file() and contains_marker(vmlinux, m.encode())
            marker_res[m] = {"present": present, "why": why}
        missing_markers = [m for m, r in marker_res.items() if not r["present"]]
        ok = bool(syms) and not missing_syms and not missing_markers and rev in ("0037-keepalive", "0038-core-diag")
        chk("key_driver_symbols_present", ok,
            "PHY/MTU3/UDC/Gadget/ConfigFS/ACM/FunctionFS/UFS/WDT/HWRNG symbols and revision markers",
            watchdog_revision=rev, missing_symbols=missing_syms, markers=marker_res)
    except Exception as exc:
        chk("key_driver_symbols_present", False, "error: %s" % exc)

    # ---- 12 embedded kernel byte-identical -----------------------------------
    try:
        gz = (dist / "Image.gz").read_bytes()
        img = (dist / "Image").read_bytes()
        k = boot["kernel"]
        prefix_ok = k[:len(gz)] == gz
        trailing_ok = dtb_bytes is not None and k[len(gz):] == dtb_bytes
        dtbseg_ok = dtb_bytes is not None and boot["dtb"] == dtb_bytes
        decomp_sha = hashlib.sha256(gzip.decompress(k[:len(gz)])).hexdigest() if prefix_ok else None
        decomp_ok = decomp_sha == hashlib.sha256(img).hexdigest()
        tail_ok = set(boot["tail"]) <= {0}
        ok = prefix_ok and trailing_ok and dtbseg_ok and decomp_ok and tail_ok
        chk("embedded_kernel_byte_identical", ok,
            "boot kernel prefix == dist Image.gz bytes, decompresses byte-identically to dist Image; trailing DTB and dtb segment match dist DTB",
            kernel_payload_bytes=len(k), image_gz_bytes=len(gz),
            prefix_byte_identical=prefix_ok, trailing_dtb_matches=trailing_ok,
            boot_dtb_segment_matches=dtbseg_ok,
            decompressed_sha256=decomp_sha, dist_image_sha256=hashlib.sha256(img).hexdigest(),
            decompressed_matches=decomp_ok, tail_zero=tail_ok)
    except Exception as exc:
        chk("embedded_kernel_byte_identical", False, "error: %s" % exc)

    ordered = [checks[i] for i in REQUIRED_IDS]
    failed_req = [c["id"] for c in ordered if c["result"] != "PASS"]
    failed_guards = [g["name"] for g in guards if g["result"] != "PASS"]
    passed = (not failed_req and not failed_guards)
    vbase = "COMBINED_DIAG_PROVENANCE" if a.profile == "combined" else "USB_DIAG_PROVENANCE"
    verdict = (vbase + "_PASS") if passed else (vbase + "_FAIL")
    report = {
        "schema": "begonia-usbdiag-provenance-report/1",
        "profile": a.profile,
        "generated_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "verdict": verdict, "passed": passed,
        "synthetic_test_mode": bool(a.synthetic_test),
        "image": str(image_p.resolve()), "dist": str(dist.resolve()),
        "attestation": {"path": str(Path(a.attestation).resolve()), "sha256": att_sha,
                        "label": (att or {}).get("label"),
                        "synthetic_test_only": (att or {}).get("synthetic_test_only")},
        "required_checks": ordered,
        "required_passed": len(ordered) - len(failed_req), "required_total": len(ordered),
        "failed_required": failed_req,
        "guards": guards, "failed_guards": failed_guards,
        "note": "synthetic test mode is NOT a production provenance pass" if a.synthetic_test else "production fail-closed gate",
    }
    for g in guards:
        print("[GUARD %s] %s%s" % (g["result"], g["name"], "" if g["result"] == "PASS" else " :: " + g["detail"]))
    for c in ordered:
        print("[%s] %-32s %s" % (c["result"], c["id"], c["detail"] if c["result"] != "PASS" else ""))
    print("%s required=%d/%d guards_failed=%s" % (verdict, report["required_passed"], len(ordered), failed_guards))
    if a.report:
        rp = Path(a.report)
        rp.parent.mkdir(parents=True, exist_ok=True)
        rp.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print("REPORT=%s" % rp.resolve())
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
