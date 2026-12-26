"""No platform-tools invocation: inert files + mocked process boundary; native control is cmd.exe."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from e5_experiment import windows_fastboot as fb
from e5_experiment.common import E5Error, canonical_sha256, write_json_exclusive

SERIAL = 'OFFLINE000'
DONE = 'Finished. Total time: 0.525s'
FLASH = "Sending 'boot' (16092 KB)   OKAY [  0.446s]\nWriting 'boot'   OKAY [  0.034s]\n" + DONE
REBOOT = 'Rebooting    OKAY [  0.001s]\n' + DONE


class Reports(unittest.TestCase):
    def test_e4_shapes(self):
        self.assertEqual(fb._result(0, FLASH, 16478208).status, 'success')
        self.assertEqual(fb._result(0, FLASH.replace('16092', '65536'), 67108864).status, 'success')
        self.assertEqual(fb._result(0, REBOOT).status, 'success')
        for rc, text in [(1, FLASH), (0, DONE), (0, FLASH + '\nFAILED'), (0, FLASH.replace('boot', 'boot_a')),
                         (0, FLASH.replace('16092', '65536')), (0, FLASH.replace('Writing', 'Erasing'))]:
            self.assertEqual(fb._result(rc, text, 16478208).status, 'result_unknown')
        reject = "Sending 'boot' (16092 KB)  FAILED (remote: 'not allowed')\nfastboot: error: Command failed"
        self.assertEqual(fb._result(1, reject, 16478208).status, 'failed_known')
        self.assertEqual(fb._result(1, reject.replace('Sending', 'Writing'), 16478208).status, 'result_unknown')

    def test_no_transport_alias(self):
        for bad in ('', '*', 'tcp:localhost', 'usb:123', '-s', ' serial ', '设备123456', 'serial\n'):
            with self.assertRaises(E5Error):
                fb.WindowsFastbootAdapter(serial=bad, toolkit_path=Path('unused'), toolkit_sha256='a'*64,
                                          boot_sha256='b'*64)


@unittest.skipUnless(os.name == 'nt' and sys.version_info >= (3, 13), 'Windows CPython 3.13+')
class Native(unittest.TestCase):
    def test_job_control(self):
        # Standalone host-only process: exercise real stdout/stderr, exit and deadline handling.
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'cmd.exe'
            shutil.copyfile(Path(os.environ['SystemRoot']) / 'System32' / 'cmd.exe', exe)
            self.assertEqual(fb._child(exe, ['/d', '/c', 'echo CONTROL'], 5), (0, b'CONTROL\r\n'))
            with self.assertRaises(subprocess.TimeoutExpired):
                fb._child(exe, ['/d', '/c', 'for /L %i in (1,1,2147483647) do @rem noop'], .4)
            exe.unlink()


@unittest.skipUnless(os.name == 'nt' and sys.version_info >= (3, 13), 'Windows CPython 3.13+')
class Adapter(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.components = {}
        for i, name in enumerate(fb._FILES):
            p = self.root / name
            data = b'not a PE file: ' + name.encode()
            p.write_bytes(data)
            self.components[f'support:{i}' if i else 'fastboot'] = {
                'kind': 'support' if i else 'fastboot', 'path': str(p),
                'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data)}
        self.doc = {'components': self.components, 'manifest_sha256': 'a'*64}
        self.stack.enter_context(patch.object(fb.toolkit, 'verify_toolkit_file', return_value=self.doc))
        self.data = b'B'*2048
        self.image_sha = hashlib.sha256(self.data).hexdigest()
        source = self.root / 'source'
        source.write_bytes(self.data)
        self.image = fb.PinnedImage(source, self.root / 'pin', self.image_sha, len(self.data))
        self.stack.callback(self.image.close)
        self.answers = {'serialno': SERIAL, 'product': 'begonia', 'unlocked': 'yes',
                        'partition-size:boot': '0x0000000004000000'}
        self.child = self.stack.enter_context(patch.object(fb, '_child', side_effect=self.reply))
        self.stack.enter_context(patch.object(fb, '_idle'))

    def new(self, recovery=False):
        return fb.WindowsFastbootAdapter(serial=SERIAL, toolkit_path=self.root / 'manifest',
                                         toolkit_sha256='a'*64, boot_sha256=self.image_sha, recovery=recovery)

    def reply(self, exe, args, timeout):
        self.assertEqual(args[:2], ['-s', SERIAL])
        self.assertGreater(timeout, 0)
        self.assertTrue(exe.read_bytes().startswith(b'not a PE'))
        if args[2] == 'getvar':
            text = args[3] + ': ' + self.answers[args[3]] + '\n' + DONE
        elif args[2] == 'flash':
            self.assertEqual(args[3], 'boot')
            copy = Path(args[4])
            self.assertEqual(copy, exe.parent / 'boot.img')
            self.assertEqual(copy.read_bytes(), self.data)
            self.locked(copy)
            text = FLASH.replace('16092', '2')
        else:
            self.assertEqual(args[2:], ['reboot'])
            text = REBOOT
        return 0, (text + '\n').replace('\n', '\r\n').encode()

    def locked(self, path):
        with self.assertRaises(PermissionError):
            path.write_bytes(b'x')
        with self.assertRaises(PermissionError):
            path.unlink()

    def write(self, a):
        return a.write_boot(self.image, serial=SERIAL, timeout_s=10)

    def test_begonia_lk_bare_hex(self):
        for value in ('4000000', '4000001', '4000000 MB', '4000000\npartition-size:boot: 0'):
            self.answers['partition-size:boot'] = value
            with self.new() as a:
                if value == '4000000':
                    a.preflight(SERIAL)
                else:
                    with self.assertRaises(E5Error):
                        a.preflight(SERIAL)

    def test_lock_scope_and_explicit_reboot(self):
        with self.new() as a:
            self.child.assert_not_called()
            a.preflight(SERIAL)
            self.assertEqual([c.args[1][3] for c in self.child.call_args_list], list(self.answers))
            for name in fb._FILES:
                self.locked(a._dir / name)
                self.locked(self.root / name)
            with self.assertRaises(PermissionError):
                a._dir.rename(a._dir.with_suffix('.swapped'))
            with self.new() as other, self.assertRaises(E5Error):
                other.preflight(SERIAL)
            self.image.path = self.root / 'not-the-pin'
            self.assertEqual(self.write(a).status, 'success')
            self.assertEqual(self.child.call_count, 5)
            self.assertEqual(a.reboot(SERIAL).status, 'success')
            with self.assertRaises(E5Error):
                a.reboot(SERIAL)
            with self.assertRaises(E5Error):
                self.write(a)
            self.assertEqual(self.child.call_count, 6)
        self.assertFalse(a._dir.exists())
        with self.assertRaises(E5Error):
            a.__enter__()

    def test_drift_or_dependency_missing(self):
        self.doc['manifest_sha256'] = 'b'*64
        with self.assertRaises(E5Error), self.new():
            self.fail()
        self.doc['manifest_sha256'] = 'a'*64
        self.components.pop('support:2')
        with self.assertRaises(E5Error), self.new():
            self.fail()
        (self.root / 'fastboot.exe').write_bytes(b'changed')
        with self.assertRaisesRegex(E5Error, 'fastboot_stage_drift'), self.new():
            self.fail()
        self.child.assert_not_called()

    def test_preflight_refusals(self):
        with self.new() as a, self.assertRaises(E5Error):
            a.preflight('OTHER00')
        self.child.assert_not_called()
        for key, value in [('serialno', 'other'), ('product', 'not-begonia'), ('unlocked', 'no'),
                           ('product', 'begonia\nproduct: other'), ('partition-size:boot', '0x8000000')]:
            with patch.dict(self.answers, {key: value}), self.new() as a:
                with self.assertRaises(E5Error):
                    a.preflight(SERIAL)
                with self.assertRaises(E5Error):
                    self.write(a)
        self.assertTrue(all(c.args[1][2] == 'getvar' for c in self.child.call_args_list))

    def test_recovery_separate_pin(self):
        watcher = self.root / 'watcher.py'
        watcher.write_bytes(b'# inert')
        doc = fb.toolkit.build_recovery_toolkit(watcher=watcher, runtime=Path(sys.executable),
                                                fastboot=self.root / fb._FILES[0],
                                                dependencies=[self.root / n for n in fb._FILES[1:]])
        path = self.root / 'recovery.json'
        write_json_exclusive(path, doc)
        args = dict(serial=SERIAL, toolkit_path=path, toolkit_sha256=canonical_sha256(doc),
                    boot_sha256=self.image_sha, recovery=True)
        with fb.WindowsFastbootAdapter(**args) as a:
            a.preflight(SERIAL)
            with self.assertRaises(E5Error):
                self.write(a)  # short stock refused
        watcher.write_bytes(b'# drift')
        with self.assertRaisesRegex(E5Error, 'recovery_toolkit_drift'), fb.WindowsFastbootAdapter(**args):
            self.fail()
        self.assertEqual(self.child.call_count, 4)

    def test_conflict_or_wrong_binding(self):
        with self.new() as a, patch.object(fb, '_idle', side_effect=OSError('snapshot failed')):
            with self.assertRaises(OSError):
                a.preflight(SERIAL)
        self.child.assert_not_called()
        with self.new() as a:
            a.preflight(SERIAL)
            with self.assertRaises(E5Error):
                a.write_boot(self.image, serial='OTHER00', timeout_s=1)
            with self.assertRaises(E5Error):
                self.write(a)
        with self.new() as a:
            a.preflight(SERIAL)
            self.image.sha256 = 'c'*64
            with self.assertRaises(E5Error):
                self.write(a)
        self.assertEqual(self.child.call_count, 8)

    def test_timeout_no_retry(self):
        with self.new() as a:
            a.preflight(SERIAL)
            self.child.side_effect = subprocess.TimeoutExpired('fake', 10)
            result = self.write(a)
            self.assertEqual(result.status, 'result_unknown')
            self.assertTrue(result.timed_out)
            with self.assertRaises(E5Error):
                self.write(a)
            with self.assertRaises(E5Error):
                a.reboot(SERIAL)
            self.assertEqual(self.child.call_count, 5)

    def test_unexpected_dll_blocks_launch(self):
        with self.new() as a:
            a.preflight(SERIAL)
            (a._dir / 'unexpected.dll').write_bytes(b'inert')
            self.assertEqual(self.write(a).status, 'result_unknown')
            self.assertEqual(self.child.call_count, 4)
