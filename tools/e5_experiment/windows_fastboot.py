"""One gate invocation per WindowsFastbootAdapter context. No CLI, discovery or fallback.

Trust boundary: reviewed toolkit digests, local Windows system libraries and the
operator account. CPython 3.13+ on Windows creates owner/admin-only 0700 directories.
Only the three reviewed platform-tools files enter the child search directory;
AdbWinUsbApi is loaded dynamically, not visible in fastboot's static imports.
"""
from __future__ import annotations

import ctypes
import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from ctypes import wintypes as w
from pathlib import Path

from . import toolkit
from .common import is_num, refuse, require, require_sha
from .gate import AdapterResult, MAX_GATE_TIMEOUT_S, PinnedImage, _WindowsReadHandle

_FILES = ('fastboot.exe', 'AdbWinApi.dll', 'AdbWinUsbApi.dll')
_SIZE = 67108864
_DONE = r'Finished\. Total time: [0-9]+\.[0-9]+s'
_OK = r' +OKAY \[ *[0-9]+\.[0-9]+s\]'
_INVALID = ctypes.c_void_p(-1).value


def _api(name, result, *args):
    f = getattr(ctypes.WinDLL('kernel32', use_last_error=True), name)
    f.restype, f.argtypes = result, args
    return f


def _keep(stack, handle):
    require(handle not in (None, 0, _INVALID), 'fastboot_lock', str(ctypes.get_last_error()))
    stack.callback(_api('CloseHandle', w.BOOL, w.HANDLE), handle)
    return handle


def _lock_dirs(stack, directory):
    # Deny rename/delete of every ancestor, not just replacement of the leaf.
    require(directory.is_absolute() and re.fullmatch('[A-Za-z]:', directory.drive),
            'fastboot_private_path', 'local drive required')
    create = _api('CreateFileW', w.HANDLE, w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID,
                  w.DWORD, w.DWORD, w.HANDLE)
    for d in (*reversed(directory.parents), directory):
        if d == Path(d.anchor):
            continue
        _keep(stack, create(str(d), 0x80, 3, None, 3, 0x02200000, None))  # BACKUP_SEMANTICS | OPEN_REPARSE_POINT
        info = d.lstat()
        require(stat.S_ISDIR(info.st_mode) and not info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                'fastboot_private_path', 'directory must not redirect')


def _exclusive(stack):
    # Creation itself owns the name until the last handle closes (also on crash).
    create = _api('CreateMutexW', w.HANDLE, w.LPVOID, w.BOOL, w.LPCWSTR)
    ctypes.set_last_error(0)
    mutex = create(None, False, r'Global\Begonia-E5-fastboot-boot')
    err = ctypes.get_last_error()
    _keep(stack, mutex)
    require(not err, 'fastboot_busy', 'another gate owns the host lock')


def _idle():
    class Entry(ctypes.Structure):
        _fields_ = [('size', w.DWORD), ('usage', w.DWORD), ('pid', w.DWORD), ('heap', ctypes.c_size_t),
                    ('module', w.DWORD), ('threads', w.DWORD), ('parent', w.DWORD), ('priority', w.LONG),
                    ('flags', w.DWORD), ('exe', w.WCHAR * 260)]

    with ExitStack() as stack:
        snap = _keep(stack, _api('CreateToolhelp32Snapshot', w.HANDLE, w.DWORD, w.DWORD)(2, 0))
        entry = Entry(ctypes.sizeof(Entry))
        first, advance = (_api('Process32' + name + 'W', w.BOOL, w.HANDLE, ctypes.POINTER(Entry))
                          for name in ('First', 'Next'))
        require(first(snap, ctypes.byref(entry)), 'fastboot_process_query', 'empty snapshot')
        while True:
            require(entry.exe.casefold() != 'fastboot.exe', 'fastboot_busy', 'conflicting fastboot process')
            if not advance(snap, ctypes.byref(entry)):
                require(ctypes.get_last_error() == 18, 'fastboot_process_query', 'incomplete snapshot')
                return


def _job(stack):
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION; all fields except LimitFlags are zero.
    class Basic(ctypes.Structure):
        _fields_ = [('times', ctypes.c_int64 * 2), ('flags', w.DWORD), ('sizes', ctypes.c_size_t * 2),
                    ('active', w.DWORD), ('affinity', ctypes.c_size_t), ('priority', w.DWORD), ('sched', w.DWORD)]

    class Limits(ctypes.Structure):
        _fields_ = [('basic', Basic), ('io', ctypes.c_uint64 * 6), ('memory', ctypes.c_size_t * 4)]

    job = _keep(stack, _api('CreateJobObjectW', w.HANDLE, w.LPVOID, w.LPCWSTR)(None, None))
    limits = Limits()
    limits.basic.flags = 0x2008  # KILL_ON_JOB_CLOSE | ACTIVE_PROCESS (no descendants)
    limits.basic.active = 1
    set_limits = _api('SetInformationJobObject', w.BOOL, w.HANDLE, w.INT, w.LPVOID, w.DWORD)
    require(set_limits(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)), 'fastboot_job', 'limits')
    return job


def _child(exe: Path, args: list[str], timeout_s: float) -> tuple[int, bytes]:
    """Start suspended. No code runs outside the kill-on-close single-process job."""
    import _winapi as win
    import msvcrt

    until = time.monotonic() + timeout_s
    root = ctypes.create_unicode_buffer(32768)
    n = _api('GetSystemWindowsDirectoryW', w.UINT, w.LPWSTR, w.UINT)(root, len(root))
    require(0 < n < len(root), 'fastboot_windows', 'system root unavailable')
    env = {'SystemRoot': root.value, 'PATH': str(Path(root.value) / 'System32'),
           'TEMP': str(exe.parent), 'TMP': str(exe.parent)}
    with ExitStack() as stack:
        job = _job(stack)
        output = stack.enter_context(tempfile.TemporaryFile(dir=exe.parent))
        stdin = stack.enter_context(open(os.devnull, 'rb'))
        with ExitStack() as inherit:
            me = win.GetCurrentProcess()
            handles = [_keep(inherit, win.DuplicateHandle(me, msvcrt.get_osfhandle(f.fileno()), me, 0, True,
                                                           win.DUPLICATE_SAME_ACCESS)) for f in (stdin, output)]
            si = subprocess.STARTUPINFO(dwFlags=subprocess.STARTF_USESTDHANDLES, hStdInput=handles[0],
                                        hStdOutput=handles[1], hStdError=handles[1],
                                        lpAttributeList={'handle_list': handles})
            cmd = subprocess.list2cmdline([str(exe), *args])
            proc, thread, _, _ = win.CreateProcess(str(exe), cmd, None, None, True, 4 | subprocess.CREATE_NO_WINDOW,
                                                   env, str(exe.parent), si)
            _keep(stack, proc)
            _keep(stack, thread)
        try:
            assign = _api('AssignProcessToJobObject', w.BOOL, w.HANDLE, w.HANDLE)
            require(assign(job, proc), 'fastboot_job', 'cannot contain child')
            require(time.monotonic() < until, 'fastboot_timeout', 'deadline before resume')
            require(_api('ResumeThread', w.DWORD, w.HANDLE)(thread) == 1, 'fastboot_job', 'resume')
            if win.WaitForSingleObject(proc, max(0, int((until - time.monotonic()) * 1000))) != 0:
                raise subprocess.TimeoutExpired('fastboot', timeout_s)
        except BaseException:
            win.TerminateProcess(proc, 1)
            win.WaitForSingleObject(proc, 2000)
            raise
        output.seek(0)
        return win.GetExitCodeProcess(proc), output.read(8193)


def _stage(stack, directory, name, source, digest, size):
    """Copy from a locked handle; hash the new file under another no-write/no-delete lock."""
    source.rewind()
    path = directory / name
    with path.open('xb') as out:
        while data := source.read(1024 * 1024):
            require(out.tell() + len(data) <= size, 'fastboot_stage_size', name)
            out.write(data)
    locked = _WindowsReadHandle(path)
    stack.callback(locked.close)
    h = hashlib.sha256()
    total = 0
    while data := locked.read(1024 * 1024):
        h.update(data)
        total += len(data)
    require(total == size and h.hexdigest() == digest and path.stat().st_nlink == 1,
            'fastboot_stage_drift', name)
    return path


def _result(rc, text, size=None):
    expected = (rf"Sending 'boot' \({size // 1024} KB\){_OK}\nWriting 'boot'{_OK}" if size is not None
                else rf'Rebooting{_OK}')
    if rc == 0 and re.fullmatch(expected + '\n' + _DONE, text):
        return AdapterResult('success', 'explicit OKAY and Finished')
    if size is not None and rc == 1 and re.fullmatch(
            rf"Sending 'boot' \({size // 1024} KB\) +FAILED \(remote: '[^'\n]+'\)\nfastboot: error: Command failed", text):
        return AdapterResult('failed_known', 'download explicitly rejected before Writing; no retry')
    return AdapterResult('result_unknown', 'ambiguous fastboot result; no retry')


class WindowsFastbootAdapter:
    def __init__(self, *, serial: str, toolkit_path: Path, toolkit_sha256: str, boot_sha256: str,
                 recovery: bool = False):
        require(type(serial) is str and re.fullmatch('[A-Za-z0-9]{6,64}', serial), 'fastboot_serial', 'explicit USB serial')
        require_sha(toolkit_sha256, 'fastboot_manifest')
        require_sha(boot_sha256, 'fastboot_image')
        require(type(recovery) is bool, 'fastboot_mode', '')
        self._serial = serial
        self._manifest = Path(toolkit_path)
        self._manifest_sha = toolkit_sha256
        self._image_sha = boot_sha256
        self._recovery = recovery
        self._phase = 'new'
        self._stack = ExitStack()

    def __enter__(self):
        require(self._phase == 'new' and os.name == 'nt' and sys.version_info >= (3, 13),
                'fastboot_context', 'fresh Windows Python 3.13+ context required')
        self._phase = 'closed'
        self._owner = (os.getpid(), threading.get_ident())
        with ExitStack() as stack:
            verifier = toolkit.verify_recovery_toolkit_file if self._recovery else toolkit.verify_toolkit_file
            verified = verifier(self._manifest)
            require(verified['manifest_sha256'] == self._manifest_sha, 'fastboot_manifest', 'unexpected toolkit')
            comps = verified['components']
            exe = toolkit.component_path(verified, 'fastboot', 'fastboot')
            require(exe.name == _FILES[0], 'fastboot_executable', 'unexpected filename')
            self._dir = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix='e5-fb-')))
            _lock_dirs(stack, self._dir)
            self._names = set(_FILES)
            for name in _FILES:
                p = exe.parent / name
                matches = [c for c in comps.values() if Path(c['path']) == p]
                require(len(matches) == 1 and matches[0]['kind'] == ('fastboot' if p == exe else 'support'),
                        'fastboot_dependency', name)
                pin = matches[0]
                handle = _WindowsReadHandle(p)
                stack.callback(handle.close)
                _stage(stack, self._dir, name, handle, pin['sha256'], pin['bytes'])
            self._stack = stack.pop_all()
            self._phase = 'open'
            return self

    def __exit__(self, *exc):
        self._phase = 'closed'
        self._stack.close()

    def _check(self, serial, phase):
        require(self._phase == phase and self._owner == (os.getpid(), threading.get_ident()),
                'fastboot_context', 'wrong owner or already consumed')
        self._phase = 'spent'
        require(type(serial) is str and serial == self._serial, 'fastboot_serial', 'serial mismatch')

    def _run(self, args, timeout):
        _idle()
        require(set(os.listdir(self._dir)) == self._names, 'fastboot_private_path', 'unexpected file')
        rc, data = _child(self._dir / _FILES[0], ['-s', self._serial, *args], timeout)
        require(len(data) <= 8192 and data.isascii(), 'fastboot_output', 'invalid response')
        return rc, data.decode('ascii').replace('\r\n', '\n').removesuffix('\n')

    def preflight(self, serial: str) -> None:
        self._check(serial, 'open')
        _exclusive(self._stack)
        for key, value in [('serialno', serial), ('product', 'begonia'), ('unlocked', 'yes'),
                           # Begonia LK emits bare hex 4000000. Independently matched
                           # against stock blockdev --getsize64 and full boot readback.
                           ('partition-size:boot', '(?:0[xX]0*4000000|4000000|67108864)')]:
            rc, text = self._run(['getvar', key], 5.0)
            require(rc == 0 and re.fullmatch(key + ': +' + value + '\n' + _DONE, text),
                    'fastboot_preflight', 'missing, conflicting or unexpected ' + key)
        self._phase = 'verified'

    def write_boot(self, pinned: PinnedImage, *, serial: str, timeout_s: float) -> AdapterResult:
        self._check(serial, 'verified')
        require(is_num(timeout_s) and 0 < timeout_s <= MAX_GATE_TIMEOUT_S, 'fastboot_timeout', '')
        require(type(pinned) is PinnedImage and type(pinned._handle) is _WindowsReadHandle
                and pinned.sha256 == self._image_sha and 0 < pinned.size <= _SIZE
                and (not self._recovery or pinned.size == _SIZE), 'fastboot_image', 'wrong gate image')
        pinned.reverify()
        image = _stage(self._stack, self._dir, 'boot.img', pinned._handle, self._image_sha, pinned.size)
        self._names.add(image.name)
        try:
            result = _result(*self._run(['flash', 'boot', str(image)], timeout_s), size=pinned.size)
        except subprocess.TimeoutExpired:
            return AdapterResult('result_unknown', 'write timeout; no retry', timed_out=True)
        except Exception:
            return AdapterResult('result_unknown', 'write exception; no retry')
        if result.status == 'success':
            self._phase = 'written'
        return result

    def reboot(self, serial: str) -> AdapterResult:
        self._check(serial, 'written')
        try:
            return _result(*self._run(['reboot'], 10.0))
        except subprocess.TimeoutExpired:
            return AdapterResult('result_unknown', 'reboot timeout; no retry', timed_out=True)
        except Exception:
            return AdapterResult('result_unknown', 'reboot exception; no retry')
