"""PF08: explicitly generated toolkit pin, static version/capability inspection, hash verification.

No artifact digest is hardcoded in this module.  `build_toolkit` hashes the files the operator
names; the lead reruns it after tool authors freeze.  Runtime executables are pinned by path and
hash too and are never launched by this module.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Any

from .common import (E5Error, canonical_sha256, format_utc, is_int, is_sha256, parse_utc, read_json, refuse,
                     require, require_exact_keys, require_sha, require_str, sha256_file)

TOOLKIT_SCHEMA = "e5-toolkit-manifest/1"
SEMVER = re.compile(r"^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$")
# Minimum reviewed contracts, not current artifact digests.
MIN_VERSIONS = {"collector": (1, 5, 0), "dashboard": (3, 1, 0), "capture_runner": (1, 0, 2)}
REQUIRED_CAPS = {
    "collector": {"active_duration", "live_status", "latest_telemetry", "detail_protocol",
                  "simulated_marking", "periodic_detail_samples", "bounded_detail_backpressure",
                  "detail_freshness"},
    "dashboard": {"latest-telemetry", "session-summary", "live-status", "simulated-marking", "dump-api"},
    "capture_runner": {"cdp-screenshot", "evidence-manifest", "bounded-duration", "hello-timeout",
                       "late-grace", "simulated-marking"},
}
SOLO_DASHBOARD_SENTINELS = {
    # Dashboard consumes Collector's usb_event_summary.json (live/synthetic summary view).
    "latest-telemetry": '"latest_telemetry.json"', "session-summary": '"usb_event_summary.json"',
    "live-status": '"live_status.json"', "simulated-marking": '"--simulated"', "dump-api": '"--dump"',
}
CAPTURE_SENTINELS = {
    "cdp-screenshot": '"Page.captureScreenshot"', "evidence-manifest": '"capture-manifest.json"',
    "bounded-duration": '"--max-duration-s"', "hello-timeout": '"--max-wait-hello-s"',
    "late-grace": '"--late-grace-s"', "simulated-marking": '"--simulated"',
}
ROLES = {"collector", "dashboard", "capture_runner", "support", "node", "fastboot", "chrome"}


def parse_semver(value: Any, code: str = "toolkit_version") -> tuple[int, int, int]:
    require(isinstance(value, str) and SEMVER.fullmatch(value) is not None, code, repr(value))
    return tuple(int(x) for x in value.split("."))  # type: ignore[return-value]


def _python_literal(source: str, name: str) -> Any:
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    refuse("toolkit_source_contract", f"missing module literal {name}")


def inspect_tool(kind: str, path: Path) -> dict:
    """Read source as text and AST only; never import or execute the production tool."""
    path = Path(path)
    try:
        source = path.read_text(encoding="utf-8", errors="strict")
    except (OSError, UnicodeError) as exc:
        refuse("toolkit_source_unreadable", f"{path}: {exc}")
    if kind == "collector":
        version = _python_literal(source, "VERSION")
        caps = _python_literal(source, "COLLECTOR_CAPABILITIES")
        tool = _python_literal(source, "TOOL")
        require(tool == "begonia-usbdiag-collector", "toolkit_source_contract", f"unexpected collector TOOL {tool}")
    elif kind == "dashboard":
        version = _python_literal(source, "VERSION")
        caps = [cap for cap, needle in SOLO_DASHBOARD_SENTINELS.items() if needle in source]
        require('DASHBOARD_VERSION = VERSION' in source, "toolkit_source_contract", "dashboard version alias absent")
    elif kind == "capture_runner":
        match = re.search(r'^export const RUNNER_VERSION = "([0-9]+\.[0-9]+\.[0-9]+)";\s*$', source, re.MULTILINE)
        require(match is not None, "toolkit_source_contract", "RUNNER_VERSION export absent")
        version = match.group(1)
        caps = [cap for cap, needle in CAPTURE_SENTINELS.items() if needle in source]
    else:
        refuse("toolkit_kind", kind)
    parse_semver(version)
    require(isinstance(caps, (list, tuple)) and all(isinstance(c, str) for c in caps), "toolkit_source_contract", "caps")
    return {"version": version, "capabilities": sorted(set(caps))}


def build_toolkit(*, created_utc: str, collector: Path, dashboard: Path, capture_runner: Path,
                  support: list[Path] | None = None, binaries: dict[str, Path] | None = None) -> dict:
    """Explicit input builder. The only automatic values are hashes, byte counts and static readings."""
    stamp = format_utc(parse_utc(created_utc, "toolkit_created"))
    components: dict[str, dict] = {}
    inputs = [("collector", "collector", Path(collector)), ("dashboard", "dashboard", Path(dashboard)),
              ("capture_runner", "capture_runner", Path(capture_runner))]
    for index, path in enumerate(support or [], 1):
        inputs.append((f"support:{path.name}:{index}", "support", Path(path)))
    for name, path in sorted((binaries or {}).items()):
        require(name in {"node", "fastboot", "chrome"}, "toolkit_binary_kind", name)
        inputs.append((name, name, Path(path)))
    for name, kind, path in inputs:
        try:
            digest, size = sha256_file(path)
        except (OSError, E5Error) as exc:
            refuse("toolkit_input_unreadable", f"{path}: {exc}")
        require(size > 0, "toolkit_input_empty", str(path))
        if kind in ("collector", "dashboard", "capture_runner"):
            facts = inspect_tool(kind, path)
        elif kind == "support":
            require(path.suffix.lower() in {".py", ".js", ".mjs", ".html", ".css", ".json", ".dll"}, "toolkit_support_kind", str(path))
            facts = {"version": None, "capabilities": []}
        else:
            facts = {"version": None, "capabilities": ["pinned-executable"]}
        components[name] = {"kind": kind, "path": str(path.resolve()), "sha256": digest, "bytes": size,
                            "version": facts["version"], "capabilities": facts["capabilities"]}
    doc = {"schema": TOOLKIT_SCHEMA, "created_utc": stamp, "components": components}
    # Never emit a generated pin that its own strict verifier would reject (hash the explicit inputs again).
    verify_toolkit_doc(doc, rehash=True)
    return doc


def verify_toolkit_doc(doc: Any, *, rehash: bool = True) -> dict:
    """Return a copy with manifest_sha256.  Hash drift, missing deps or weak contracts refuse."""
    require_exact_keys(doc, {"schema", "created_utc", "components"}, "toolkit_schema", "toolkit")
    require(doc["schema"] == TOOLKIT_SCHEMA, "toolkit_schema", "schema")
    parse_utc(doc["created_utc"], "toolkit_schema")
    comps = doc["components"]
    require(isinstance(comps, dict) and comps, "toolkit_schema", "components")
    for name, c in comps.items():
        require_str(name, "toolkit_schema", "component name")
        require_exact_keys(c, {"kind", "path", "sha256", "bytes", "version", "capabilities"}, "toolkit_component", name)
        require(c["kind"] in ROLES, "toolkit_component", f"{name}: kind")
        require_str(c["path"], "toolkit_component", f"{name}: path")
        require(isinstance(c["path"], str) and Path(c["path"]).is_absolute(), "toolkit_component", "absolute path required")
        require_sha(c["sha256"], "toolkit_component", f"{name}: sha256")
        require(is_int(c["bytes"]) and c["bytes"] > 0, "toolkit_component", f"{name}: bytes")
        require(isinstance(c["capabilities"], list) and all(isinstance(x, str) for x in c["capabilities"]),
                "toolkit_component", f"{name}: capabilities list[str]")
        require(len(set(c["capabilities"])) == len(c["capabilities"]), "toolkit_component", "duplicate capability")
        if c["kind"] in ("collector", "dashboard", "capture_runner"):
            parsed = parse_semver(c["version"], "toolkit_version")
            require(parsed >= MIN_VERSIONS[c["kind"]], "toolkit_version_too_old",
                    f"{name}: {c['version']} < {MIN_VERSIONS[c['kind']]}")
            missing = REQUIRED_CAPS[c["kind"]] - set(c["capabilities"])
            require(not missing, "toolkit_capability_missing", f"{name}: missing {sorted(missing)}")
        elif c["kind"] != "support":
            require(c["version"] is None, "toolkit_component", f"{name}: binary version must be null (not probed)")
            require(c["capabilities"] == ["pinned-executable"], "toolkit_component", f"{name}: binary capability")
        else:
            require(c["version"] is None, "toolkit_component", f"{name}: support version")
        if c["kind"] == "capture_runner":
            require(any(x["kind"] == "node" for x in comps.values()), "toolkit_dependency_missing", "node runtime")
        if c["kind"] in ("collector", "dashboard") and c["path"].lower().endswith(".py"):
            require(any(x["kind"] == "support" for x in comps.values()), "toolkit_dependency_missing",
                    f"{name}: local support modules must be explicit components")
        if rehash:
            actual_sha, actual_size = sha256_file(Path(c["path"]))
            require(actual_sha == c["sha256"] and actual_size == c["bytes"], "toolkit_hash_drift",
                    f"{name}: bytes differ from generated manifest; regenerate explicitly")
            if c["kind"] in ("collector", "dashboard", "capture_runner"):
                facts = inspect_tool(c["kind"], Path(c["path"]))
                require(facts["version"] == c["version"], "toolkit_version_drift", name)
                require(set(facts["capabilities"]) == set(c["capabilities"]), "toolkit_capability_drift", name)
    for name in ("collector", "dashboard", "capture_runner"):
        require(name in comps and comps[name]["kind"] == name, "toolkit_dependency_missing", name)
    out = {"schema": TOOLKIT_SCHEMA, "manifest_sha256": canonical_sha256(doc), "components": comps}
    return out


def verify_toolkit_file(path: Path) -> dict:
    doc = read_json(Path(path), "toolkit_schema")
    return verify_toolkit_doc(doc, rehash=True)


def component_path(verified: dict, name: str, kind: str) -> Path:
    c = verified["components"].get(name)
    require(c is not None and c["kind"] == kind, "toolkit_dependency_missing", f"{name}/{kind}")
    return Path(c["path"])


RECOVERY_SCHEMA = 'e5-recovery-toolkit/1'


def build_recovery_toolkit(*, watcher: Path, runtime: Path, fastboot: Path, dependencies: list[Path]) -> dict:
    files = {'watcher': watcher, 'runtime': runtime, 'fastboot': fastboot}
    files.update({f'support:{i}': p for i, p in enumerate(dependencies)})
    components = {}
    for key, path in files.items():
        digest, size = sha256_file(path)
        components[key] = dict(kind=key.split(':')[0], path=str(path.resolve(strict=True)),
                               sha256=digest, bytes=size)
    doc = dict(schema=RECOVERY_SCHEMA, components=components)
    _verify_recovery(doc)
    return doc


def _verify_recovery(doc: dict) -> dict:
    code = 'recovery_toolkit_invalid'
    require_exact_keys(doc, {'schema', 'components'}, code, 'manifest')
    comps = doc['components']
    require(doc['schema'] == RECOVERY_SCHEMA and isinstance(comps, dict), code, 'schema')
    required = {'watcher', 'runtime', 'fastboot'}
    require_exact_keys(comps, required | {f'support:{i}' for i in range(len(comps)-3)}, code, 'roles')
    seen = set()
    for key, item in comps.items():
        require_exact_keys(item, {'kind', 'path', 'sha256', 'bytes'}, code, key)
        require_str(item['path'], code, key)
        p = Path(item['path'])
        require(p.is_absolute() and p.resolve() == p and p not in seen, code, key)
        seen.add(p)
        require(item['kind'] == key.split(':')[0] and is_int(item['bytes']) and item['bytes'] > 0, code, key)
        require(sha256_file(p) == (item['sha256'], item['bytes']), 'recovery_toolkit_drift', key)
    return {**doc, 'manifest_sha256': canonical_sha256(doc)}


def verify_recovery_toolkit_file(path: Path) -> dict:
    return _verify_recovery(read_json(path, 'recovery_toolkit_invalid'))
