"""Passive Windows return observation. No flash, command, reboot or grant path.

An observed USB round trip is evidence of enumeration only. D00D alone cannot
exclude fastbootd or prove that the running LK consumes a watchdog marker.
"""
from __future__ import annotations

import ctypes
import os
import re
import time
from ctypes import wintypes as w
from dataclasses import dataclass, field

from .windows_fastboot import WindowsFastbootAdapter, _DONE
from .common import require

FAST = '18D1&D00D'
MODES = (FAST, '18D1&4EE7', '2717&FF48')


def windows_sample(serial: str) -> str:
    """Query exact parent IDs, never enumerate or open unrelated interfaces."""
    require(os.name == 'nt' and type(serial) is str and re.fullmatch('[a-zA-Z0-9]{6,64}', serial),
            'observer_target', 'explicit USB serial required')
    cm = ctypes.WinDLL('cfgmgr32.dll', winmode=0x800)
    locate, status = cm.CM_Locate_DevNodeW, cm.CM_Get_DevNode_Status
    ptr = ctypes.POINTER(w.DWORD)
    locate.argtypes = (ptr, w.LPWSTR, w.DWORD)
    status.argtypes = (ptr, ptr, w.DWORD, w.DWORD)
    locate.restype = status.restype = w.DWORD
    seen = []
    for mode in MODES:
        vid, pid = mode.split('&')
        dev, flags, problem = w.DWORD(), w.DWORD(), w.DWORD()
        path = ctypes.create_unicode_buffer(f'USB\\VID_{vid}&PID_{pid}\\{serial}')
        rc = locate(ctypes.byref(dev), path, 0)  # NORMAL: no phantom nodes
        if rc == 0x0d:  # CR_NO_SUCH_DEVNODE
            continue
        require(rc == 0 and status(ctypes.byref(flags), ctypes.byref(problem), dev, 0) == 0,
                'observer_query', 'configuration manager error')
        require(not problem.value and flags.value & 8 and not flags.value & 0x400,
                'observer_node', 'not started or has a problem')
        seen.append(mode)
    require(len(seen) <= 1, 'observer_ambiguous', 'overlapping USB modes')
    return seen[0] if seen else 'not_visible'


@dataclass
class RoundTrip:
    """Require baseline, sustained absence, then stable new arrival before probing."""
    origin: str
    start_ns: int
    budget_s: int
    phase: str = field(init=False, default='baseline')
    last_ns: int = field(init=False, default=-1)
    since: int = field(init=False, default=-1)

    def __post_init__(self):
        if (self.origin not in MODES or type(self.start_ns) is not int or self.start_ns < 0
                or type(self.budget_s) is not int or not 1 <= self.budget_s <= 2100):
            raise ValueError('invalid observation limits')

    def feed(self, now: int, mode: str) -> str:
        if (self.phase in ('stop', 'arrival') or type(now) is not int or now <= self.last_ns
                or not 0 <= now - self.start_ns < self.budget_s * 10**9
                or now - (self.last_ns if self.last_ns >= 0 else self.start_ns) > 2 * 10**9):
            self.phase = 'stop'
            return self.phase
        self.last_ns = now
        if self.phase == 'baseline' and mode == self.origin:
            self.phase = 'present'
        elif self.phase == 'present' and mode == self.origin:
            pass
        elif self.phase == 'present' and mode == 'not_visible':
            self.phase, self.since = 'gap', now
        elif self.phase == 'gap' and mode == 'not_visible':
            if now - self.since >= 750_000_000:
                self.phase = 'absent'
        elif self.phase == 'absent' and mode == 'not_visible':
            pass
        elif self.phase == 'absent' and mode == FAST:
            self.phase, self.since = 'candidate', now
        elif self.phase == 'candidate' and mode == FAST:
            if now - self.since >= 500_000_000:
                self.phase = 'arrival'
        else:
            self.phase = 'stop'
        return self.phase


def _bootloader_answer(rc, text):
    return rc == 0 and re.fullmatch(r'is-userspace: +no\n' + _DONE, text) is not None


def observe(serial, origin, budget_s, *, toolkit_path, toolkit_sha256, stock_sha256):
    """Bounded read-only observation. No automatic recovery even after success."""
    state = RoundTrip(origin, time.monotonic_ns(), budget_s)
    deadline = state.start_ns + budget_s * 10**9
    events = []
    while True:
        mode = windows_sample(serial)
        now = time.monotonic_ns()
        phase = state.feed(now, mode)
        if not events or events[-1][1] != phase:
            events.append(((now - state.start_ns) // 10**6, phase))
        if phase == 'stop':
            return {'events_ms': events, 'result': 'unproven'}
        if phase == 'arrival':
            break
        time.sleep(0.2)
    for _ in range(2):
        with WindowsFastbootAdapter(serial=serial, toolkit_path=toolkit_path,
                                    toolkit_sha256=toolkit_sha256, boot_sha256=stock_sha256,
                                    recovery=True) as reader:
            require(windows_sample(serial) == FAST and deadline - time.monotonic_ns() > 26 * 10**9,
                    'observer_budget', 'identity or deadline')
            reader.preflight(serial)
            require(_bootloader_answer(*reader._run(['getvar', 'is-userspace'], 5.0)),
                    'observer_mode', 'unknown, unsupported or userspace fastboot')
            require(windows_sample(serial) == FAST and time.monotonic_ns() < deadline,
                    'observer_lost', 'candidate vanished or expired')
        time.sleep(0.25)
    require(time.monotonic_ns() < deadline and windows_sample(serial) == FAST,
            'observer_lost', 'final observation expired')
    return {'events_ms': events, 'result': 'bootloader_observed_only'}
