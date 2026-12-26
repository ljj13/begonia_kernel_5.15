"""Explicitly test-only mock hardware.  There is no subprocess, USB, network or real-device code."""
from __future__ import annotations

import hashlib
from .common import E5Error, refuse, require
from .gate import AdapterResult


class MockBootAdapter:
    """Inert state machine used only with ``allow_mock=True`` in isolated tests."""
    def __init__(self, *, allow_mock: bool = False, mode: str = "success", expected_serial: str = "E5-MOCK-BEGONIA"):
        require(allow_mock is True, "mock_guard", "MockBootAdapter requires explicit allow_mock=True")
        self.mode = mode
        self.expected_serial = expected_serial
        self.preflights: list[str] = []
        self.writes: list[dict] = []

    def preflight(self, serial: str) -> None:
        self.preflights.append(serial)
        if self.mode == "wrong_device":
            refuse("mock_wrong_device_or_product", serial)
        if serial != self.expected_serial:
            refuse("mock_serial_mismatch", serial)

    def write_boot(self, pinned, *, serial: str, timeout_s: float) -> AdapterResult:
        # Record what the backend sees, including a loopback-independent hash during the held handle.
        observed = hashlib.sha256(pinned.path.read_bytes()).hexdigest()
        self.writes.append({"serial": serial, "sha256": observed, "timeout_s": timeout_s,
                            "pinned_path": str(pinned.path)})
        if self.mode == "success":
            return AdapterResult("success", "mock acknowledged; no hardware touched")
        if self.mode == "known_fail":
            return AdapterResult("failed_known", "mock rejected before erase; no hardware touched")
        if self.mode == "timeout":
            return AdapterResult("result_unknown", "mock timed out; may have written", timed_out=True)
        if self.mode == "exception":
            raise TimeoutError("mock transport exception")
        if self.mode == "forged_success":
            return AdapterResult("success_but_unrecognized")
        refuse("mock_mode", self.mode)
