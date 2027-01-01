"""Offline source-contract checks for the E7.2 touch firmware handoff."""
import re
import unittest
from pathlib import Path


DRIVER = (Path(__file__).resolve().parents[2] / 'kernel/src/drivers/input'
          / 'touchscreen/novatek/nvt_ts_spi.c').read_text(encoding='utf-8')


def body(name):
    start = DRIVER.index(' ' + name + '(')
    return DRIVER[start:DRIVER.index('\n}', start)]


class LockdownContract(unittest.TestCase):
    def test_live_selection_and_lk_veto(self):
        match = body('nvt_match_panel')
        self.assertRegex(match, r'nvt_panel_read\([^;]+;\s*if \(ret\)\s*return ret;')
        checks = ['if (seen != 3)', 'if (!nvt_e72_csot(tag, tag_len))',
                  'len != sizeof(measured)', 'ret = nvt_panel_read(',
                  'memcmp(lockdown, measured, sizeof(measured))', 'lockdown = measured;',
                  'index = nvt_panel_index(lockdown, len);',
                  'if (index != 0)',
                  'memcpy(ts->measured_panel, measured, sizeof(measured));',
                  'ts->cfg_index = index;']
        positions = [match.index(check) for check in checks]
        self.assertEqual(positions, sorted(positions))

    def test_every_attempt_rechecks_before_reset_write_and_boot(self):
        download = body('nvt_download_firmware_locked')
        loop = download.split('for (retry = 0; retry < 3; retry++) {', 1)[1]
        guard = re.compile(r'if \(!nvt_panel_current\(ts\)\)\s*return -ESTALE;')
        for action in ('nvt_bootloader_reset_locked', 'nvt_write_firmware_locked',
                       'nvt_boot_ready_locked'):
            before, loop = loop.split('ret = ' + action + '(', 1)
            self.assertRegex(before, guard, action)
        self.assertIn('msleep(20);', loop)

    def test_read_failure_or_any_byte_changed_is_stale(self):
        check = body('nvt_panel_current')
        self.assertIn('u8 now[BEGONIA_LOCKDOWN_SIZE];', check)
        self.assertRegex(check, r'return !begonia_panel_get_lockdown\(now, sizeof\(now\)\) &&'
                                r'\s*!memcmp\(now, ts->measured_panel, sizeof\(now\)\);')


if __name__ == '__main__':
    unittest.main()
