"""Exact-parent Windows USB evidence. No enumeration, no commands, no writes."""
import ctypes as c
from ctypes import wintypes as w
import hashlib
import os
import re
import uuid

if __package__:
    from .journal import require, target, token
else:
    from journal import require, target, token

DIAG = 'BEGONIA-P3D6-0001'
IDS = {'stock':'18D1&PID_4EE7', 'fastboot':'18D1&PID_D00D', 'diagnostic':'18D1&PID_D6D8'}


class NodeGone(ValueError):
    """Devnode disappeared after locate. Not a valid absence sample."""


def fingerprint(paths):
    pci = [p for p in paths if p.startswith('PCIROOT(')]
    require(len(pci) == 1 and re.fullmatch(r'PCIROOT\([0-9A-F]+\)(#PCI\([0-9A-F]+\))+#USBROOT\([0-9]+\)(#USB\([0-9]+\))+', pci[0]), 'ambiguous USB port')
    return hashlib.sha256(pci[0].encode('ascii')).hexdigest()


def _read(instance):
    cm = c.WinDLL('cfgmgr32.dll', winmode=0x800)
    locate, status = cm.CM_Locate_DevNodeW, cm.CM_Get_DevNode_Status
    prop = cm.CM_Get_DevNode_PropertyW
    ptr = c.POINTER(w.DWORD)
    locate.argtypes = (ptr, w.LPWSTR, w.DWORD)
    status.argtypes = (ptr, ptr, w.DWORD, w.DWORD)
    prop.argtypes = (w.DWORD, c.c_void_p, ptr, c.c_void_p, ptr, w.DWORD)
    locate.restype = status.restype = prop.restype = w.DWORD
    dev, flags, problem = w.DWORD(), w.DWORD(), w.DWORD()
    rc = locate(c.byref(dev), c.create_unicode_buffer(instance), 0)
    if rc == 0x0d:
        return None
    require(rc == 0, f'USB locate rc={rc}')
    rc = status(c.byref(flags), c.byref(problem), dev, 0)
    if rc == 0x0d:  # CR_NO_SUCH_DEVNODE
        raise NodeGone('USB status rc=13')
    require(rc == 0, f'USB status rc={rc}')
    require(not problem.value and not flags.value & 0x400, 'USB parent problem')
    # DEVPKEY_Device_LocationPaths (DEVPROP_TYPE_STRING_LIST)
    key = c.create_string_buffer(uuid.UUID('a45c254e-df1c-4efd-8020-67d146a850e0').bytes_le + (37).to_bytes(4, 'little'))
    kind, size = w.DWORD(), w.DWORD(8192)
    data = c.create_string_buffer(size.value)
    require(prop(dev, key, c.byref(kind), data, c.byref(size), 0) == 0 and kind.value == 0x2012 and
            4 <= size.value <= len(data) and not size.value % 2, 'USB location property')
    raw = data.raw[:size.value].decode('utf-16-le')
    require(raw.endswith('\0\0'), 'truncated port identity')
    return fingerprint(raw[:-2].split('\0')), bool(flags.value & 8)


def sample(serial):
    require(os.name == 'nt' and target(serial), 'wrong station or target')
    present = []
    for mode, usb in IDS.items():
        identity = DIAG if mode == 'diagnostic' else serial
        node = _read(f'USB\\VID_{usb}\\{identity}')
        if node:
            port, started = node
            present.append((mode if started else 'pending_' + mode,port))
    require(len(present) <= 1, 'overlapping USB states')
    return present[0] if present else ('absent',None)


class Return:
    """Begin after the committed experimental write, never at stock departure.

    A stable diagnostic parent on the original port proves departure from LK.
    The terminal candidate is NOT a flash authorization: need a live watcher,
    journal and fresh four-variable bootloader preflight before recovery.
    """
    def __init__(self, stock_port, started_ns):
        self.port = token(stock_port)
        self.start = started_ns
        self.last = started_ns - 1
        self.phase = 'waiting'
        self.since = None

    def feed(self, now, mode, port):
        prior = self.phase
        self.phase = 'stop'
        require(prior not in ('stop','candidate') and self.last < now < self.start + 2100_000_000_000
                and now - self.last <= 2_000_000_000, 'expired or discontinuous observation')
        require((mode == 'absent' and port is None) or
                (mode in ('fastboot','diagnostic','pending_fastboot','pending_diagnostic')
                 and port == self.port), 'unexpected USB identity')
        self.last = now
        if prior == 'waiting':
            if mode == 'diagnostic':
                self.since, prior = now, 'appearing'
        elif prior == 'appearing':
            require(mode == 'diagnostic', 'unstable diagnostic')
            if now - self.since >= 500_000_000:
                prior = 'online'
        elif prior == 'online':
            require(mode not in ('fastboot','pending_fastboot'), 'no observed departure')
            if mode == 'absent':
                self.since, prior = now, 'gap'
        elif prior == 'gap':
            if mode == 'diagnostic':
                prior = 'online'
            elif mode == 'absent' and now - self.since >= 750_000_000:
                prior = 'absent'
            else:
                require(mode == 'absent', 'insufficient departure evidence')
        elif prior == 'absent':
            if mode in ('diagnostic','pending_diagnostic'):
                prior = 'online'
            elif mode == 'fastboot':
                self.since, prior = now, 'arriving'
        elif prior == 'arriving':
            require(mode == 'fastboot', 'unstable FASTBOOT')
            if now - self.since >= 500_000_000:
                prior = 'candidate'
        self.phase = prior
        return prior
