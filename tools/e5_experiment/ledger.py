"""Machine-local E5 tombstones. No runner, output, environment or grant path selector."""
import ctypes
import os
from pathlib import Path

from .common import require, require_sha, write_json_exclusive


def machine_root() -> Path:
    if os.name != 'nt':
        return Path('/var/lib/begonia-e5')
    path = ctypes.create_unicode_buffer(260)
    # CSIDL_COMMON_APPDATA from Windows, NOT the caller's ProgramData variable.
    require(ctypes.windll.shell32.SHGetFolderPathW(None, 35, None, 0, path) == 0,
            'ledger_root', 'cannot resolve machine state')
    return Path(path.value) / 'Begonia-E5'


def directory(mode: str) -> Path:
    require(mode in ('experiment', 'recovery'), 'ledger_mode', mode)
    root = machine_root()
    for p in (root, root / mode):
        p.mkdir(mode=0o700, exist_ok=True)
        require(p.is_dir() and p.resolve() == p and not getattr(p.lstat(), 'st_file_attributes', 0) & 1024,
                'ledger_redirect', str(p))
    return root / mode


def consume(mode: str, pin: dict, state: dict) -> Path:
    require_sha(pin['nonce'], 'ledger_nonce')
    root = directory(mode)
    path = root / (pin['nonce'] + '.intent')
    intent = dict(schema='e5-intent/2', mode=mode, grant=pin['sha256'], session=state['session_nonce'],
                  boot=state['boot_sha256'], status='result_unknown', retry=False, pid=os.getpid())
    # Even a truncated record after a crash consumes the grant. Never delete or reopen.
    write_json_exclusive(path, intent)
    if state['boot_sha256'] in FROZEN:
        require(FROZEN[state['boot_sha256']] == mode, 'ledger_role', mode)
        # Reissuing the same human grant with another nonce cannot grant a second E5.
        write_json_exclusive(root / 'frozen-E5.intent', intent)
    return path


FROZEN = {
    '0f020d1f25e20de3bbace6dbf2c0351f9bd7a9afc90df2a4886452f9aac88185': 'experiment',
    '4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84': 'recovery',
}
