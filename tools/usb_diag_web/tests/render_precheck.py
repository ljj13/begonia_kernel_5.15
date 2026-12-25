#!/usr/bin/env python3
"""Offline render precheck for the read-only Begonia diagnostic Dashboard.

Starts the REAL ``usb_diag_web/server.py`` on an ephemeral loopback port with
a fresh temporary state directory.  No Collector process, USB device, network
access or package installation is involved.  The report is diagnostic evidence
only; the optional Playwright pass is attempted solely when that package is
already importable.

Usage: python3 tests/render_precheck.py [--report-json PATH]
"""
import argparse
import hashlib
import http.client
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections import Counter
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
UI_PATH = ROOT / "ui.html"
POLL_MS = 777


def _load_server():
    spec = importlib.util.spec_from_file_location("usb_diag_web_server_render_precheck", ROOT / "server.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _http_get(port, path, timeout=10.0):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        conn.request("GET", path, headers={"Accept": "*/*", "Connection": "close"})
        resp = conn.getresponse()
        body = resp.read()
        return resp.status, {k.lower(): v for k, v in resp.getheaders()}, body
    finally:
        conn.close()


class _RefParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.refs = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key.lower() in ("src", "href") and value is not None:
                self.refs.append({"tag": tag.lower(), "attr": key.lower(), "ref": value.strip()})

    handle_startendtag = handle_starttag


def _expected_mime(path):
    ext = Path(urlsplit(path).path).suffix.lower()
    families = {
        ".css": {"text/css"},
        ".js": {"application/javascript", "text/javascript", "application/x-javascript"},
        ".mjs": {"application/javascript", "text/javascript"},
        ".json": {"application/json"},
        ".html": {"text/html"},
        ".htm": {"text/html"},
        ".svg": {"image/svg+xml"},
        ".png": {"image/png"}, ".jpg": {"image/jpeg"}, ".jpeg": {"image/jpeg"},
        ".gif": {"image/gif"}, ".webp": {"image/webp"}, ".avif": {"image/avif"},
        ".ico": {"image/x-icon", "image/vnd.microsoft.icon"},
        ".woff": {"font/woff"}, ".woff2": {"font/woff2"}, ".ttf": {"font/ttf"},
        ".otf": {"font/otf"}, ".eot": {"application/vnd.ms-fontobject"},
        ".mp4": {"video/mp4"}, ".webm": {"video/webm"},
    }
    return families.get(ext)


def _check_assets(raw_html, port):
    parser = _RefParser()
    parser.feed(raw_html)
    parser.close()
    report = {"refs_found": len(parser.refs), "checked": [], "external": [], "skipped": [], "failures": []}
    seen = set()
    for item in parser.refs:
        ref = item["ref"]
        low = ref.lower()
        split = urlsplit(ref)
        if not ref or ref.startswith("#"):
            report["skipped"].append(dict(item, reason="empty_or_inline_fragment"))
            continue
        if low.startswith("//") or split.scheme.lower() in ("http", "https"):
            report["external"].append(dict(item, reason="external URL, not served by this process"))
            continue
        if split.scheme.lower() in ("data", "blob", "javascript", "mailto", "tel", "about", "file"):
            report["skipped"].append(dict(item, reason="non-HTTP scheme: " + split.scheme.lower()))
            continue
        if not split.path:
            report["skipped"].append(dict(item, reason="no path component"))
            continue
        path = split.path if split.path.startswith("/") else "/" + split.path
        request_path = path + ("?" + split.query if split.query else "")
        if request_path in seen:
            continue
        seen.add(request_path)
        entry = {"path": request_path, "source": item}
        try:
            status, headers, body = _http_get(port, request_path)
            ctype = headers.get("content-type", "")
            base = ctype.split(";", 1)[0].strip().lower()
            allowed = _expected_mime(path)
            mime_ok = (base in allowed) if allowed is not None else bool(base and base not in ("application/octet-stream", "text/plain"))
            entry.update({"status": status, "content_type": ctype, "bytes": len(body),
                          "expected_mime_family": sorted(allowed) if allowed is not None else "known non-empty asset MIME",
                          "ok": status == 200 and mime_ok and len(body) > 0})
        except Exception as exc:
            entry.update({"status": None, "error": type(exc).__name__ + ": " + str(exc), "ok": False})
        if not entry["ok"]:
            report["failures"].append(dict(entry))
        report["checked"].append(entry)
    report["ok"] = not report["failures"]
    return report


# Server-side placeholders.  ${UPPERCASE} is deliberately limited to uppercase
# so ordinary JavaScript template literals are not mistaken for server markers.
PLACEHOLDER_RE = re.compile(r"__[A-Z][A-Z0-9_]*__|\{\{[^{}\r\n]{0,160}\}\}|<%[^%\r\n]{0,160}%>|\$\{[A-Z][A-Z0-9_]*\}")
RAW_ALLOWED_PLACEHOLDERS = {"__POLL_MS__"}  # resolved by server.py for both HTML routes


def _placeholder_tokens(text):
    return Counter(PLACEHOLDER_RE.findall(text))


def _check_templates(raw_html, root_html, ui_html, root_decoded, ui_decoded):
    raw_tokens = _placeholder_tokens(raw_html)
    unknown_raw = {k: v for k, v in raw_tokens.items() if k not in RAW_ALLOWED_PLACEHOLDERS}
    served_unresolved = {}
    for route, body, decoded in (("/", root_html, root_decoded), ("/ui.html", ui_html, ui_decoded)):
        if not decoded:
            served_unresolved[route] = {"encoding_error": True}
            continue
        tokens = _placeholder_tokens(body)
        if tokens:
            served_unresolved[route] = dict(tokens)
    expected_assignment = "var POLL_MS = %d;" % POLL_MS
    report = {
        "raw_known_placeholders": {k: v for k, v in raw_tokens.items() if k in RAW_ALLOWED_PLACEHOLDERS},
        "raw_unknown_placeholders": unknown_raw,
        "served_unresolved_placeholders": served_unresolved,
        "poll_ms": POLL_MS,
        "expected_substitution": expected_assignment,
        "substitution_present": {
            "/": bool(root_decoded) and expected_assignment in root_decoded,
            "/ui.html": bool(ui_decoded) and expected_assignment in ui_decoded,
        },
        "raw_bytes": len(raw_html.encode("utf-8")),
    }
    report["ok"] = (not unknown_raw and not served_unresolved
                    and all(report["substitution_present"].values()))
    return report


_SCRIPT_RE = re.compile(r"<script\b([^>]*)>(.*?)</script\s*>", re.I | re.S)
JS_TYPES = {"", "text/javascript", "application/javascript", "application/ecmascript",
            "text/ecmascript", "application/x-javascript", "module"}


def _node_check(raw_html):
    report = {"blocks": [], "ok": True}
    node = shutil.which("node")
    if not node:
        report.update({"status": "SKIPPED", "reason": "node executable not found on PATH; inline-JS syntax check skipped"})
        return report
    try:
        version = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10)
        report["node_path"] = node
        report["node_version"] = version.stdout.strip() or version.stderr.strip()
    except Exception as exc:
        report.update({"status": "SKIPPED", "reason": "node --version failed: " + str(exc)})
        return report
    blocks = _SCRIPT_RE.findall(raw_html)
    with tempfile.TemporaryDirectory(prefix="usbdiag-render-js-") as tmp:
        inline_index = 0
        for index, (attrs, body) in enumerate(blocks):
            match = re.search(r"\btype\s*=\s*(['\"])(.*?)\1", attrs, re.I | re.S) or re.search(r"\btype\s*=\s*([^\s>]+)", attrs, re.I)
            typ = (match.group(match.lastindex) if match else "").strip().lower()
            base_type = typ.split(";", 1)[0].strip()
            entry = {"index": index, "inline_index": inline_index, "type": typ or "classic-js-default",
                     "source_attrs": attrs.strip()[:200], "chars": len(body), "bytes": len(body.encode("utf-8"))}
            if not body.strip():
                entry.update({"status": "SKIPPED", "reason": "empty script body (external src is checked as an asset)"})
                report["blocks"].append(entry)
                continue
            if base_type in ("application/json", "application/ld+json", "importmap", "speculationrules"):
                try:
                    json.loads(body)
                    entry.update({"status": "JSON_VALID", "ok": True})
                except Exception as exc:
                    entry.update({"status": "JSON_INVALID", "ok": False, "reason": str(exc)})
                    report["ok"] = False
                report["blocks"].append(entry)
                continue
            if base_type not in JS_TYPES:
                entry.update({"status": "SKIPPED", "reason": "non-JavaScript script type not syntax-checked: " + base_type})
                report["blocks"].append(entry)
                continue
            is_module = base_type == "module"
            file = Path(tmp) / ("inline_%03d.%s" % (inline_index, "mjs" if is_module else "js"))
            inline_index += 1
            file.write_text(body, encoding="utf-8", newline="\n")
            entry["kind"] = "module" if is_module else "classic-js"
            try:
                result = subprocess.run([node, "--check", str(file)], capture_output=True, text=True, timeout=20)
                entry.update({"status": "OK" if result.returncode == 0 else "SYNTAX_ERROR",
                              "node_check_returncode": result.returncode, "ok": result.returncode == 0})
                message = (result.stderr or result.stdout or "").strip()
                if message:
                    entry["node_message_excerpt"] = message[:1200]
                if result.returncode != 0:
                    report["ok"] = False
            except Exception as exc:
                entry.update({"status": "NODE_CHECK_FAILED", "ok": False, "reason": type(exc).__name__ + ": " + str(exc)})
                report["ok"] = False
            report["blocks"].append(entry)
    report["status"] = "OK" if report["ok"] else "FAILED"
    return report


def _optional_playwright(base_url):
    """Best-effort render only if Python Playwright is already installed."""
    if importlib.util.find_spec("playwright") is None:
        return {"status": "SKIPPED", "reason": "python package 'playwright' not installed (optional; precheck installs nothing)"}
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True, args=["--no-sandbox"])
            try:
                page = browser.new_page(viewport={"width": 1440, "height": 900})
                page_errors = []
                page.on("pageerror", lambda exc: page_errors.append(str(exc)))
                response = page.goto(base_url + "/", wait_until="load", timeout=10000)
                page.wait_for_timeout(1200)  # allow the first same-origin /api/status poll
                title = page.title()
                visible = page.locator("body").inner_text()
                status = response.status if response is not None else None
                ok = status == 200 and bool(title) and bool(visible.strip()) and not page_errors
                return {"status": "RENDERED" if ok else "FAILED", "ok": ok, "http_status": status,
                        "title": title, "visible_text_chars": len(visible.strip()), "page_errors": page_errors}
            finally:
                browser.close()
    except Exception as exc:
        return {"status": "UNAVAILABLE", "ok": False,
                "reason": "Playwright importable but Chromium render unavailable: " + type(exc).__name__ + ": " + str(exc)[:400]}


def run_precheck(poll_ms=POLL_MS, report_path=None):
    web = _load_server()
    started_utc = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    raw_html = UI_PATH.read_text(encoding="utf-8")
    report = {
        "schema": "begonia-usbdiag-render-precheck/1",
        "started_utc": started_utc,
        "mode": "OFFLINE precheck against REAL server.py; no USB device or Collector process",
        "server_py": str(ROOT / "server.py"),
        "ui_html": str(UI_PATH),
        "http": {"requests": [], "failures": []},
        "playwright": {"status": "NOT_RUN"},
    }
    failures = []
    with tempfile.TemporaryDirectory(prefix="usbdiag-render-precheck-state-") as state_dir:
        report["temp_state_dir"] = state_dir
        httpd = web.create_server(state_dir, port=0, simulation=True, poll_ms=poll_ms)
        port = int(httpd.server_address[1])
        report["ephemeral_loopback_port"] = port
        thread = threading.Thread(target=httpd.serve_forever, kwargs={"poll_interval": 0.05},
                                  name="render-precheck-http", daemon=True)
        thread.start()
        bodies = {}
        decoded = {}
        try:
            for route in ("/", "/ui.html"):
                entry = {"path": route}
                try:
                    status, headers, body = _http_get(port, route)
                    ctype = headers.get("content-type", "")
                    body_decoded = body.decode("utf-8") if body else ""
                    bodies[route] = body
                    decoded[route] = body_decoded
                    ok = (status == 200 and ctype.split(";", 1)[0].strip().lower() == "text/html"
                          and len(body) > 0 and body_decoded.lstrip().lower().startswith("<!doctype html"))
                    entry.update({"status": status, "content_type": ctype, "bytes": len(body),
                                  "sha256": hashlib.sha256(body).hexdigest(),
                                  "content_type_ok": ctype.split(";", 1)[0].strip().lower() == "text/html",
                                  "nonempty": len(body) > 0, "ok": ok})
                except Exception as exc:
                    entry.update({"status": None, "ok": False, "error": type(exc).__name__ + ": " + str(exc)})
                if not entry["ok"]:
                    failures.append({"check": "http_document", "path": route, "detail": entry.get("error") or "status/content-type/body assertion failed"})
                report["http"]["requests"].append(entry)
            root_status = report["http"]["requests"][0].get("status")
            ui_status = report["http"]["requests"][1].get("status")
            report["http"]["root_equals_ui_html_render"] = bool(bodies.get("/") and bodies.get("/") == bodies.get("/ui.html"))
            if not report["http"]["root_equals_ui_html_render"]:
                failures.append({"check": "http_ui_alias", "detail": "GET / and GET /ui.html did not return identical rendered bytes"})
            asset_report = _check_assets(raw_html, port)
            report["assets"] = asset_report
            failures.extend({"check": "asset", **f} for f in asset_report["failures"])
            template_report = _check_templates(raw_html, decoded.get("/", ""), decoded.get("/ui.html", ""),
                                                decoded.get("/", ""), decoded.get("/ui.html", ""))
            report["templates"] = template_report
            if not template_report["ok"]:
                failures.append({"check": "template", "detail": "unknown raw or unresolved served placeholder, or poll substitution missing"})
            node_report = _node_check(raw_html)
            report["inline_js"] = node_report
            if node_report.get("status") == "FAILED":
                failures.append({"check": "inline_js", "detail": "node --check rejected at least one inline script"})
            report["playwright"] = _optional_playwright("http://127.0.0.1:%d" % port)
            if report["playwright"].get("status") == "FAILED":
                failures.append({"check": "playwright_optional", "detail": report["playwright"]})
        finally:
            httpd.shutdown()
            httpd.server_close()
            thread.join(timeout=5.0)
        report["http"]["server_thread_stopped"] = not thread.is_alive()
        if thread.is_alive():
            failures.append({"check": "server_shutdown", "detail": "HTTP thread still alive after shutdown/join"})
    report["failures"] = failures
    report["ok"] = not failures
    report["finished_utc"] = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    # A deleted temp directory is expected; keep only the path recorded above.
    if report_path:
        Path(report_path).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def _print_summary(report):
    print("Dashboard render precheck: %s (REAL server.py, ephemeral loopback, temporary state dir)" % ("PASS" if report["ok"] else "FAIL"))
    for item in report["http"]["requests"]:
        print("  GET %-10s status=%s content-type=%s bytes=%s ok=%s" % (item["path"], item.get("status"), item.get("content_type"), item.get("bytes", 0), item.get("ok")))
    print("  GET / == GET /ui.html rendered bytes: %s" % report["http"]["root_equals_ui_html_render"])
    assets = report["assets"]
    print("  src/href references raw=%d checked=%d external=%d skipped=%d failures=%d" % (assets["refs_found"], len(assets["checked"]), len(assets["external"]), len(assets["skipped"]), len(assets["failures"])))
    template = report["templates"]
    print("  template raw known=%s unknown=%s served unresolved=%s poll_ms=%d substituted=%s" % (template["raw_known_placeholders"], template["raw_unknown_placeholders"], template["served_unresolved_placeholders"], template["poll_ms"], template["substitution_present"]))
    js = report["inline_js"]
    if js.get("status") == "SKIPPED":
        print("  node inline-JS check: SKIPPED reason=%s" % js["reason"])
    else:
        print("  node %s at %s:" % (js.get("node_version"), js.get("node_path")))
        for block in js["blocks"]:
            print("    script[%d] kind=%s type=%s chars=%d status=%s rc=%s" % (block["index"], block.get("kind", "n/a"), block["type"], block["chars"], block["status"], block.get("node_check_returncode", "n/a")))
    pw = report["playwright"]
    print("  optional Playwright render: %s%s" % (pw["status"], (" reason=" + pw["reason"]) if pw.get("reason") else ""))
    for failure in report["failures"]:
        print("  FAIL %s: %s" % (failure.get("check"), failure.get("detail") or failure.get("path")))
    print("render_precheck_ok=%s" % report["ok"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--report-json", help="optional path to write the full JSON report")
    args = parser.parse_args(argv)
    report = run_precheck(report_path=args.report_json)
    _print_summary(report)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
