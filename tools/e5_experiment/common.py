"""Small, auditable primitives shared by the E5 tools. No hardware or shell access."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class E5Error(Exception):
    """A deliberate, machine-readable refusal (never a reason to retry hardware)."""

    def __init__(self, code: str, detail: str = ""):
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}" if detail else code)


def refuse(code: str, detail: str = "") -> None:
    raise E5Error(code, detail)


def require(condition: bool, code: str, detail: str = "") -> None:
    if not condition:
        refuse(code, detail)


HEX64 = re.compile(r"^[0-9a-f]{64}$")
HEX32 = re.compile(r"^[0-9a-f]{32}$")


def is_sha256(v: Any) -> bool:
    return isinstance(v, str) and HEX64.fullmatch(v) is not None


def is_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def require_sha(v: Any, code: str, what: str = "sha256") -> str:
    require(is_sha256(v), code, f"{what} must be lower-case 64-hex")
    return v


def require_str(v: Any, code: str, what: str = "value", nonempty: bool = True) -> str:
    require(isinstance(v, str) and (not nonempty or bool(v)), code, f"{what} must be a string")
    require("\x00" not in v, code, f"{what} contains NUL")
    return v


def require_exact_keys(obj: Any, keys: set[str], code: str, what: str) -> dict:
    require(isinstance(obj, dict), code, f"{what} must be an object")
    missing = sorted(keys - obj.keys())
    extra = sorted(obj.keys() - keys)
    require(not missing and not extra, code, f"{what} keys missing={missing} extra={extra}")
    return obj


def require_keys(obj: Any, keys: set[str], code: str, what: str) -> dict:
    require(isinstance(obj, dict), code, f"{what} must be an object")
    missing = sorted(k for k in keys if k not in obj)
    require(not missing, code, f"{what} missing keys={missing}")
    return obj


def canonical_bytes(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("ascii")


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def sha256_file(path: Path) -> tuple[str, int]:
    """Hash a regular, non-reparse file without following a final symlink."""
    info = os.lstat(path)
    require(stat.S_ISREG(info.st_mode) and not getattr(info, "st_file_attributes", 0) & 0x400,
            "not_regular_file", str(path))
    h = hashlib.sha256()
    size = 0
    with open(path, "rb") as stream:
        while chunk := stream.read(1024 * 1024):
            h.update(chunk)
            size += len(chunk)
    return h.hexdigest(), size


def parse_utc(value: Any, code: str = "bad_utc", what: str = "timestamp") -> datetime:
    require(isinstance(value, str) and value.endswith("Z") and "T" in value, code, f"{what} must be UTC ...Z")
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00")
    except ValueError as exc:
        raise E5Error(code, f"{what}: {exc}") from None
    require(parsed.tzinfo == timezone.utc, code, what)
    # Canonical UTC spelling prevents two textual forms of one instant in signed documents.
    require(format_utc(parsed) == value, code, f"{what} must be canonical millisecond UTC")
    return parsed


def format_utc(value: datetime) -> str:
    value = value.astimezone(timezone.utc)
    return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}Z"


def now_utc() -> str:
    return format_utc(datetime.now(timezone.utc))


def read_json(path: Path, code: str = "bad_json", limit: int = 64 * 1024 * 1024) -> Any:
    """Read one bounded UTF-8 JSON file; duplicate keys and non-finite numbers are errors."""
    try:
        info = os.lstat(path)
    except OSError as exc:
        raise E5Error(code, f"cannot stat {path}: {exc}") from None
    require(stat.S_ISREG(info.st_mode), code, f"not a regular file: {path}")
    require(0 < info.st_size <= limit, code, f"empty or oversized ({info.st_size}): {path}")

    def unique(pairs: list[tuple[str, Any]]) -> dict:
        out = {}
        for key, value in pairs:
            require(key not in out, code, f"duplicate JSON key {key!r} in {path}")
            out[key] = value
        return out

    def finite(token: str) -> Any:
        raise E5Error(code, f"non-finite JSON number {token} in {path}")

    try:
        with open(path, "rb") as stream:
            raw = stream.read(limit + 1)
        require(len(raw) <= limit, code, f"oversized JSON {path}")
        return json.loads(raw.decode("utf-8", errors="strict"), object_pairs_hook=unique, parse_constant=finite)
    except E5Error:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise E5Error(code, f"{path}: {exc}") from None


def write_json_new(path: Path, value: Any) -> None:
    """Atomically publish a complete document, refusing every existing directory entry.

    A same-directory temp is fsynced then hard-linked.  The link is atomic and never replaces
    an existing file, unlike os.replace.  The temp is removed only when it is our own name.
    """
    path = Path(path)
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8") + b"\n"
    token = os.urandom(12).hex()
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}-{token}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            refuse("already_exists", str(path))
        except OSError as exc:
            # Filesystems without hard links: an exclusive create still cannot replace a file.
            if getattr(exc, "winerror", None) not in (1, 50) and exc.errno not in (1, 95):
                raise
            try:
                target = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
            except FileExistsError:
                refuse("already_exists", str(path))
            with os.fdopen(target, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def write_json_exclusive(path: Path, value: Any) -> None:
    """Single open O_EXCL writer for ownership/arm control records (no temp rename)."""
    data = json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False).encode("ascii") + b"\n"
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        refuse("already_exists", str(path))
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def ensure_real_dir(path: Path) -> Path:
    """Create a missing directory; reject a symlink/junction at the leaf."""
    path = Path(path)
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = os.lstat(path)
    require(stat.S_ISDIR(info.st_mode), "not_directory", str(path))
    return path


def safe_relative_posix(name: str) -> bool:
    if not isinstance(name, str) or not name or "\\" in name or "\x00" in name:
        return False
    parts = name.split("/")
    return all(p not in ("", ".", "..") and ":" not in p for p in parts)
