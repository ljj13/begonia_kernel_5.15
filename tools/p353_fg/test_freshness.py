"""Offline source regression for the FG temperature publication gate; no build."""
import re
import unittest
from pathlib import Path


SOURCE = (Path(__file__).resolve().parents[2] /
          'kernel/src/drivers/power/supply/begonia_fg_active.c').read_text('utf-8')


class TemperatureFreshness(unittest.TestCase):
    def test_no_direct_publication(self):
        getter = SOURCE.split('static int fg_get_locked(', 1)[1].split('\n}', 1)[0]
        self.assertNotIn('bfg_temperature(', getter)
        self.assertRegex(getter, r'if \(prop == POWER_SUPPLY_PROP_TEMP\)\s+'
                                 r'return fg_read_temp\(g, out\);')

    def test_publish_only_after_success_and_age_check(self):
        body = SOURCE.split('static int fg_read_temp(', 1)[-1].split('\n}', 1)[0]
        self.assertEqual(body.count('*out ='), 1)
        self.assertRegex(' '.join(body.split()),
                         r'start = ktime_get_boottime_ns\(\); '
                         r'ret = bfg_temperature\(&g->adc, g->drift_mv, &temp\); '
                         r'if \(ret\) return ret; '
                         r'end = ktime_get_boottime_ns\(\); '
                         r'if \(end < start \|\| end - start > BFG_TEMP_MAX_NS\) '
                         r'return -ESTALE; \*out = temp; return 0;')

    def test_ns_boundaries(self):
        match = re.search(r'#define BFG_TEMP_MAX_NS\s+\((\d+)ULL \* NSEC_PER_MSEC\)', SOURCE)
        self.assertIsNotNone(match)
        limit = int(match[1]) * 1_000_000
        start = 10**15 + 999_999
        for elapsed, stale in [(-1, True), (0, False), (105_000_000, False),
                               (105_000_001, True), (2**32, True)]:
            end = start + elapsed
            self.assertEqual(end < start or end - start > limit, stale, elapsed)


if __name__ == '__main__':
    unittest.main()
