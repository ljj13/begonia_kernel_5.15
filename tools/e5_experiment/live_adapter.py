"""Live hardware adapter, imported only by an explicitly authorized operator entry.

Production callers import this lazily only through the explicit live operator entry.  Offline tests
may import it solely to check pre-spawn refusals with `_run` replaced by a fail-immediately sentinel.
It is never used by the mock runner and adds no automatic retries.  The executable is supplied by
the verified toolkit manifest, not PATH; its bytes and the gate-owned pinned handle are checked
immediately before constructing the single flash command.
"""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

from .common import E5Error, refuse, require, require_sha, sha256_file
from .gate import AdapterResult, PinnedImage


class FastbootBootAdapter:
    def __init__(self, exe: Path, reviewed_sha256: str, reviewed_version: str):
        self.exe = Path(exe)
        require(self.exe.is_absolute(), "fastboot_tool_unpinned", "an absolute reviewed executable path is required")
        require_sha(reviewed_sha256, "fastboot_tool_unpinned", "reviewed fastboot sha256")
        require(isinstance(reviewed_version, str) and bool(reviewed_version.strip()),
                "fastboot_tool_unpinned", "operator must state the reviewed version label")
        self.reviewed_sha256 = reviewed_sha256
        self.reviewed_version = reviewed_version

    def __checked_exe(self) -> Path:
        digest, _ = sha256_file(self.exe)
        require(digest == self.reviewed_sha256, "fastboot_tool_drift", "reviewed executable hash differs")
        return self.exe

    def _run(self, args: list[str], timeout_s: float) -> subprocess.CompletedProcess[str]:
        # No shell; exact serial; bounded host wait.  Caller maps all ambiguity to result_unknown.
        env = {"PATH": str(self.exe.parent), "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}
        return subprocess.run([str(self.__checked_exe()), *args], shell=False, capture_output=True, text=True,
                              timeout=timeout_s, check=False, env=env)

    def preflight(self, serial: str) -> None:
        require(Path(serial).name == serial and serial not in ("", ".", ".."), "serial_invalid", "")
        r = self._run(["-s", serial, "getvar", "product"], min(30.0, 30.0))
        text = (r.stdout + "\n" + r.stderr).lower()
        require(r.returncode == 0 and "begonia" in text and "finished" in text, "fastboot_preflight",
                "explicit serial did not answer as product begonia")

    def write_boot(self, pinned, *, serial: str, timeout_s: float) -> AdapterResult:
        # pinned is the gate-owned immutable copy; no path supplied by a caller can replace it.
        # Recheck the still-held verified object immediately before constructing the command.
        require(isinstance(pinned, PinnedImage), "fastboot_unverified_image", "gate-owned PinnedImage required")
        pinned.reverify()
        try:
            r = self._run(["-s", serial, "flash", "boot", str(pinned.path)], timeout_s)
        except subprocess.TimeoutExpired:
            return AdapterResult("result_unknown", "fastboot host timeout; outcome unknown", timed_out=True)
        if r.returncode == 0 and "finished" in (r.stdout + r.stderr).lower():
            return AdapterResult("success", "fastboot returned finished")
        if r.returncode != 0 and any(x in (r.stdout + r.stderr).lower()
                                     for x in ("not allowed", "not permitted", "partition not found", "unknown partition")):
            return AdapterResult("failed_known", "fastboot rejected partition before a write could succeed")
        return AdapterResult("result_unknown", "ambiguous fastboot response; no retry")
