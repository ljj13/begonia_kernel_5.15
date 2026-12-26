"""PF01/PF07: independent E5 candidate profile, authorization and coding checks.

Nothing here generates a nonce, chooses a serial, arms a watcher, or talks to hardware.
An authorization is an operator-supplied grant bound to one profile and toolkit manifest.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from .toolkit import verify_toolkit_file, verify_recovery_toolkit_file

from .common import (E5Error, canonical_sha256, format_utc, is_int, is_num, is_sha256, parse_utc,
                     read_json, refuse, require, require_exact_keys, require_sha, require_str, sha256_file)

PROFILE_SCHEMA = "e5-candidate-profile/1"
AUTH_SCHEMA = "e5-experiment-authorization/1"
RECOVERY_AUTH_SCHEMA = "e5-recovery-authorization/1"
EXPERIMENT_ID = "E5"
PRODUCT = "begonia"
PARTITION = "boot"
DEVICE_TIMEOUT_S = 1800
HOST_INACTIVITY_S = 900
CMDLINE_REQUIRED = ("usbdiag.timeout=1800", "usbdiag.interval=5", "usbdiag.action=poweroff",
                    "usbdiag.host_timeout=900", "usbdiag.proto=3", "begonia.diag_level=2")


def _file_ref(path: Path, code: str = "artifact_invalid") -> dict:
    require_str(str(path), code, "artifact path")
    try:
        digest, size = sha256_file(Path(path))
    except E5Error:
        raise
    except OSError as exc:
        refuse(code, f"{path}: {exc}")
    require(size > 0, code, f"empty artifact {path}")
    return {"path": str(Path(path).resolve()), "sha256": digest, "bytes": size}


def verify_cmdline(cmdline: str) -> None:
    require(isinstance(cmdline, str), "profile_cmdline", "cmdline must be text")
    tokens = cmdline.split()
    for needed in CMDLINE_REQUIRED:
        require(needed in tokens, "profile_cmdline", f"missing {needed}")
    require("rdinit=/init" in tokens, "profile_cmdline", "missing rdinit=/init")
    require("printk.devkmsg=on" in tokens, "profile_cmdline", "missing printk.devkmsg=on")
    require("ignore_loglevel" in tokens, "profile_cmdline", "missing ignore_loglevel")


def build_profile(*, profile_id: str, boot: Path, vmlinux: Path | None, vmlinux_declared: dict | None,
                  verification_report: Path, created_utc: str, cmdline: str,
                  intermediates: list[Path] | None = None) -> dict:
    """Explicit-input builder. Exactly one of a local vmlinux or a reviewed declared value."""
    require_str(profile_id, "profile_id", "profile_id")
    require((vmlinux is None) != (vmlinux_declared is None), "profile_vmlinux", "give exactly one vmlinux source")
    verify_cmdline(cmdline)
    stamp = parse_utc(created_utc, "profile_created_utc")
    report_ref = _file_ref(verification_report)
    report = read_json(Path(verification_report), "profile_verifier_report")
    require(report.get("verdict") == "DIAGNOSTIC_IMAGE_VERIFY_PASS" and report.get("passed") == report.get("checks_total")
            and is_int(report.get("passed")) and report.get("failed") == 0, "profile_verifier_not_pass", str(verification_report))
    boot_ref = _file_ref(boot)
    image = report.get("image")
    require(isinstance(image, dict), "profile_verifier_report", "report has no image evidence")
    for key in ("sha256", "bytes"):
        if key in image:
            observed = boot_ref["sha256" if key == "sha256" else "bytes"]
            require(observed == image[key], "profile_verifier_mismatch", f"report image.{key} != boot")
    if vmlinux is not None:
        kernel = _file_ref(vmlinux)
        kernel["basis"] = "hashed-file"
    else:
        require_exact_keys(vmlinux_declared, {"sha256", "bytes", "evidence"}, "profile_vmlinux", "vmlinux_declared")
        require_sha(vmlinux_declared["sha256"], "profile_vmlinux")
        require(is_int(vmlinux_declared["bytes"]) and vmlinux_declared["bytes"] > 0, "profile_vmlinux")
        require_str(vmlinux_declared["evidence"], "profile_vmlinux", "declared evidence")
        kernel = {"sha256": vmlinux_declared["sha256"], "bytes": vmlinux_declared["bytes"],
                  "basis": "declared-by-reviewed-verifier-report", "evidence": vmlinux_declared["evidence"]}
    header = report.get("boot_header", {})
    if isinstance(header, dict) and isinstance(header.get("cmdline"), str):
        require(header["cmdline"] == cmdline, "profile_cmdline_mismatch", "report header cmdline != explicit")
    items = [_file_ref(p) for p in (intermediates or [])]
    return {
        "schema": PROFILE_SCHEMA, "experiment_id": EXPERIMENT_ID, "product": PRODUCT,
        "profile_id": profile_id, "created_utc": format_utc(stamp), "partition": PARTITION,
        "boot": boot_ref, "vmlinux": kernel, "cmdline": cmdline, "cmdline_sha256": canonical_sha256(cmdline),
        "intermediates": items, "verification_report": report_ref,
        "verifier": {"verdict": report["verdict"], "passed": report["passed"], "total": report["checks_total"]},
        "timeouts": {"device_s": DEVICE_TIMEOUT_S, "host_inactivity_s": HOST_INACTIVITY_S},
        "flash_count": 1, "auto_retry": False,
    }


def verify_profile(doc: Any) -> dict:
    keys = {"schema", "experiment_id", "product", "profile_id", "created_utc", "partition", "boot",
            "vmlinux", "cmdline", "cmdline_sha256", "intermediates", "verification_report", "verifier",
            "timeouts", "flash_count", "auto_retry"}
    require_exact_keys(doc, keys, "profile_schema", "profile")
    require(doc["schema"] == PROFILE_SCHEMA and doc["experiment_id"] == EXPERIMENT_ID
            and doc["product"] == PRODUCT and doc["partition"] == PARTITION, "profile_identity", "")
    require_str(doc["profile_id"], "profile_id")
    parse_utc(doc["created_utc"], "profile_created")
    verify_cmdline(doc["cmdline"])
    require(canonical_sha256(doc["cmdline"]) == doc["cmdline_sha256"], "profile_cmdline_hash", "")
    for name in ("boot", "verification_report"):
        ref = doc[name]
        require_exact_keys(ref, {"path", "sha256", "bytes"}, "profile_ref", name)
        require_str(ref["path"], "profile_ref")
        require_sha(ref["sha256"], "profile_ref")
        require(is_int(ref["bytes"]) and ref["bytes"] > 0, "profile_ref")
    k = doc["vmlinux"]
    require(isinstance(k, dict), "profile_vmlinux", "")
    if k.get("basis") == "hashed-file":
        require_exact_keys(k, {"path", "sha256", "bytes", "basis"}, "profile_vmlinux", "")
        require_str(k["path"], "profile_vmlinux")
    else:
        require(k.get("basis") == "declared-by-reviewed-verifier-report", "profile_vmlinux", "unknown basis")
        require_exact_keys(k, {"sha256", "bytes", "basis", "evidence"}, "profile_vmlinux", "")
        require_str(k["evidence"], "profile_vmlinux")
    require_sha(k["sha256"], "profile_vmlinux")
    require(is_int(k["bytes"]) and k["bytes"] > 0, "profile_vmlinux")
    require(isinstance(doc["intermediates"], list), "profile_intermediates", "")
    for ref in doc["intermediates"]:
        require_exact_keys(ref, {"path", "sha256", "bytes"}, "profile_ref", "intermediate")
        require_sha(ref["sha256"], "profile_ref")
        require(is_int(ref["bytes"]) and ref["bytes"] > 0, "profile_ref")
        require_str(ref["path"], "profile_ref")
    require(doc["verifier"] == {"verdict": "DIAGNOSTIC_IMAGE_VERIFY_PASS",
                               "passed": doc["verifier"].get("total") if isinstance(doc.get("verifier"), dict) else None,
                               "total": doc["verifier"].get("total") if isinstance(doc.get("verifier"), dict) else None}
            and is_int(doc["verifier"]["passed"]) and doc["verifier"]["passed"] > 0, "profile_verifier", "")
    require(doc["timeouts"] == {"device_s": DEVICE_TIMEOUT_S, "host_inactivity_s": HOST_INACTIVITY_S},
            "profile_timeout_policy", "must be exactly 1800 device / 900 host")
    require(doc["flash_count"] == 1 and not isinstance(doc["flash_count"], bool) and doc["auto_retry"] is False,
            "profile_write_policy", "")
    return doc


def verify_profile_file(path: Path) -> tuple[dict, str]:
    doc = verify_profile(read_json(Path(path), "profile_read"))
    return doc, canonical_sha256(doc)


def build_authorization(*, profile_path: Path, toolkit_manifest_path: Path, serial: str,
                        authorization_nonce: str, issued_utc: str, expires_utc: str) -> dict:
    """Build from explicit inputs only. Never invent an identity, nonce, validity period or digest."""
    profile, profile_sha = verify_profile_file(profile_path)
    require_str(serial, "auth_serial", "explicit target serial")
    require(len(serial) >= 4 and all(c.isalnum() or c in "-_" for c in serial),
            "auth_serial", "A-Z/a-z/0-9/-/_ only; no whitespace or shell syntax")
    require_sha(authorization_nonce, "auth_nonce", "operator-supplied random 256-bit nonce")
    issued = parse_utc(issued_utc, "auth_issued_utc")
    expires = parse_utc(expires_utc, "auth_expires_utc")
    require(expires > issued, "auth_validity", "expiry must be later than issue")
    toolkit = verify_toolkit_file(Path(toolkit_manifest_path))
    boot = profile["boot"]
    kernel = profile["vmlinux"]
    return {
        "schema": AUTH_SCHEMA, "experiment_id": EXPERIMENT_ID, "product": PRODUCT,
        "target": {"serial": serial, "transport": "usb"},
        "authorization_nonce": authorization_nonce,
        "issued_utc": format_utc(issued), "expires_utc": format_utc(expires),
        "candidate": {"profile_id": profile["profile_id"], "profile_sha256": profile_sha,
                      "boot_sha256": boot["sha256"], "boot_size": boot["bytes"],
                      "vmlinux_sha256": kernel["sha256"], "vmlinux_size": kernel["bytes"],
                      "cmdline_sha256": profile["cmdline_sha256"],
                      "device_timeout_s": DEVICE_TIMEOUT_S, "host_inactivity_s": HOST_INACTIVITY_S},
        "toolkit": {"manifest_sha256": toolkit["manifest_sha256"]},
        "policy": {"partition": PARTITION, "flash_count": 1, "auto_retry": False,
                   "serial_explicit": True, "recovery_independent": True},
    }


def verify_authorization(doc: Any, *, expected_sha256: str, now: str) -> dict:
    keys = {"schema", "experiment_id", "product", "target", "authorization_nonce", "issued_utc", "expires_utc",
            "candidate", "toolkit", "policy"}
    require_exact_keys(doc, keys, "auth_schema", "authorization")
    require(doc["schema"] == AUTH_SCHEMA and doc["experiment_id"] == EXPERIMENT_ID and doc["product"] == PRODUCT,
            "auth_identity", "not an independent E5 begonia authorization")
    require_sha(expected_sha256, "auth_pin", "expected authorization canonical digest")
    require(canonical_sha256(doc) == expected_sha256, "auth_pin_mismatch", "authorization was altered or from another grant")
    require_exact_keys(doc["target"], {"serial", "transport"}, "auth_target", "")
    require_str(doc["target"]["serial"], "auth_target", "serial")
    require(doc["target"]["transport"] == "usb", "auth_target", "usb explicit serial only")
    require_sha(doc["authorization_nonce"], "auth_nonce", "authorization nonce")
    issued = parse_utc(doc["issued_utc"], "auth_issued")
    expires = parse_utc(doc["expires_utc"], "auth_expires")
    instant = parse_utc(now, "auth_now")
    require(instant >= issued, "auth_not_yet_valid", "")
    require(instant < expires, "auth_expired", "")
    c = require_exact_keys(doc["candidate"], {"profile_id", "profile_sha256", "boot_sha256", "boot_size",
                                              "vmlinux_sha256", "vmlinux_size", "cmdline_sha256",
                                              "device_timeout_s", "host_inactivity_s"}, "auth_candidate", "")
    require_str(c["profile_id"], "auth_candidate")
    for k in ("profile_sha256", "boot_sha256", "vmlinux_sha256", "cmdline_sha256"):
        require_sha(c[k], "auth_candidate", k)
    for k in ("boot_size", "vmlinux_size", "device_timeout_s", "host_inactivity_s"):
        require(is_int(c[k]) and c[k] > 0, "auth_candidate", k)
    require(c["device_timeout_s"] == DEVICE_TIMEOUT_S and c["host_inactivity_s"] == HOST_INACTIVITY_S,
            "auth_timeout_policy", "must be exactly 1800 device / 900 host")
    require_exact_keys(doc["toolkit"], {"manifest_sha256"}, "auth_toolkit", "")
    require_sha(doc["toolkit"]["manifest_sha256"], "auth_toolkit")
    require(doc["policy"] == {"partition": PARTITION, "flash_count": 1, "auto_retry": False,
                              "serial_explicit": True, "recovery_independent": True}, "auth_policy", "")
    return doc


def verify_candidate(profile: dict, *, boot_path: Path, vmlinux_path: Path | None,
                     expected_sha256: str | None = None) -> dict:
    """Rehash the actual candidate bytes; a changed/missing artifact is a loud refusal."""
    digest, size = sha256_file(Path(boot_path))
    require(digest == profile["boot"]["sha256"] and size == profile["boot"]["bytes"],
            "candidate_boot_mismatch", "boot bytes differ from frozen profile")
    require(expected_sha256 is None or digest == expected_sha256, "candidate_auth_mismatch", "")
    kernel_digest = None
    if vmlinux_path is not None:
        kernel_digest, kernel_size = sha256_file(Path(vmlinux_path))
        require(kernel_digest == profile["vmlinux"]["sha256"] and kernel_size == profile["vmlinux"]["bytes"],
                "candidate_vmlinux_mismatch", "")
    elif profile["vmlinux"]["basis"] == "hashed-file":
        refuse("candidate_vmlinux_required", "profile requires actual vmlinux verification for live gate")
    return {"boot_sha256": digest, "boot_size": size, "vmlinux_sha256": kernel_digest}


def verify_authorized_candidate(auth: dict, profile: dict, toolkit: dict, *, now: str) -> None:
    require_auth = auth["candidate"]
    require(canonical_sha256(profile) == require_auth["profile_sha256"], "auth_profile_mismatch", "")
    require(profile["boot"]["sha256"] == require_auth["boot_sha256"]
            and profile["boot"]["bytes"] == require_auth["boot_size"], "auth_boot_mismatch", "")
    require(profile["vmlinux"]["sha256"] == require_auth["vmlinux_sha256"]
            and profile["vmlinux"]["bytes"] == require_auth["vmlinux_size"], "auth_vmlinux_mismatch", "")
    require(profile["cmdline_sha256"] == require_auth["cmdline_sha256"], "auth_cmdline_mismatch", "")
    require(toolkit["manifest_sha256"] == auth["toolkit"]["manifest_sha256"], "auth_toolkit_mismatch", "")


def build_recovery_authorization(*, stock_path: Path, toolkit_manifest_path: Path, serial: str,
                                 authorization_nonce: str, issued_utc: str, expires_utc: str) -> dict:
    """Separate stock-boot grant. It can never authorize the experiment candidate."""
    require_str(serial, "auth_serial", "explicit target serial")
    require(len(serial) >= 4 and all(c.isalnum() or c in "-_" for c in serial), "auth_serial", "")
    require_sha(authorization_nonce, "auth_nonce", "operator-supplied random 256-bit nonce")
    issued = parse_utc(issued_utc, "auth_issued_utc")
    expires = parse_utc(expires_utc, "auth_expires_utc")
    require(expires > issued, "auth_validity", "expiry must be later than issue")
    digest, size = sha256_file(Path(stock_path))
    require(size > 0, "stock_empty", "")
    toolkit = verify_recovery_toolkit_file(Path(toolkit_manifest_path))
    return {"schema": RECOVERY_AUTH_SCHEMA, "purpose": "independent-stock-recovery", "product": PRODUCT,
            "target": {"serial": serial, "transport": "usb"}, "authorization_nonce": authorization_nonce,
            "issued_utc": format_utc(issued), "expires_utc": format_utc(expires),
            "stock": {"sha256": digest, "bytes": size},
            "toolkit": {"manifest_sha256": toolkit["manifest_sha256"]},
            "policy": {"partition": PARTITION, "flash_count": 1, "auto_retry": False, "recovery_only": True}}


def verify_recovery_authorization(doc: Any, *, expected_sha256: str, toolkit_sha256: str, now: str) -> dict:
    keys = {"schema", "purpose", "product", "target", "authorization_nonce", "issued_utc", "expires_utc",
            "stock", "toolkit", "policy"}
    require_exact_keys(doc, keys, "recovery_auth_schema", "recovery authorization")
    require(doc["schema"] == RECOVERY_AUTH_SCHEMA and doc["purpose"] == "independent-stock-recovery"
            and doc["product"] == PRODUCT, "recovery_auth_identity", "")
    require_sha(expected_sha256, "auth_pin", "recovery authorization digest")
    require(canonical_sha256(doc) == expected_sha256, "auth_pin_mismatch", "recovery grant altered")
    require_exact_keys(doc["target"], {"serial", "transport"}, "recovery_auth_schema", "target")
    require_str(doc["target"]["serial"], "recovery_auth_schema", "serial")
    require(doc["target"]["transport"] == "usb", "recovery_auth_schema", "transport")
    require_sha(doc["authorization_nonce"], "auth_nonce", "authorization nonce")
    issued = parse_utc(doc["issued_utc"], "auth_issued")
    expires = parse_utc(doc["expires_utc"], "auth_expires")
    instant = parse_utc(now, "auth_now")
    require(issued <= instant < expires, "recovery_auth_outside_validity", "")
    stock = require_exact_keys(doc["stock"], {"sha256", "bytes"}, "recovery_auth_schema", "stock")
    require_sha(stock["sha256"], "recovery_auth_schema", "stock sha")
    require(is_int(stock["bytes"]) and stock["bytes"] > 0, "recovery_auth_schema", "stock bytes")
    require_exact_keys(doc["toolkit"], {"manifest_sha256"}, "recovery_auth_schema", "toolkit")
    require(toolkit_sha256 == doc["toolkit"]["manifest_sha256"], "auth_toolkit_mismatch", "")
    require(doc["policy"] == {"partition": PARTITION, "flash_count": 1, "auto_retry": False, "recovery_only": True},
            "recovery_auth_policy", "")
    return doc
