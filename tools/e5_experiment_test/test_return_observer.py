import unittest
from unittest.mock import patch, call
from e5_experiment import return_observer as ro


class TestObserver(unittest.TestCase):
    def test_only_after_gap(self):
        f, a, n = ro.FAST, ro.MODES[1], 'not_visible'
        for origin in (a, f):
            for trace, expect in [([origin, n, n, f, f], 'arrival'),
                                  ([origin, n, f, f, f], 'stop'),
                                  ([origin, n, n, f, a], 'stop'),
                                  ([origin, n, n, a, f], 'stop'),
                                  ([origin, n, n, f, n], 'stop'),
                                  ([origin] * 5, 'present'),
                                  ([n, origin, n, n, f], 'stop')]:
                s = ro.RoundTrip(origin, 0, 60)
                for i, mode in enumerate(trace):
                    result = s.feed(i * 10**9, mode)
                self.assertEqual(result, expect)
                if expect == 'arrival':
                    self.assertEqual(s.feed(5 * 10**9, f), 'stop')

    def test_time(self):
        for t in [0, -1, True, 2_000_000_001, 5_000_000_000]:
            s = ro.RoundTrip(ro.FAST, 0, 5)
            s.feed(0, ro.FAST)
            self.assertEqual(s.feed(t, ro.FAST), 'stop')
        for budget in [True, -1, 2101, 1.5]:
            with self.assertRaises(ValueError):
                ro.RoundTrip(ro.FAST, 0, budget)

    def test_mode(self):
        yes = 'is-userspace: no\nFinished. Total time: 0.001s'
        self.assertTrue(ro._bootloader_answer(0, yes))
        for text in ['', yes + '\n', yes + yes, yes.replace('no', 'yes'), 'unknown', 'FAILED']:
            self.assertFalse(ro._bootloader_answer(0, text))
        self.assertFalse(ro._bootloader_answer(1, yes))

    def test_reader(self):
        a, f, n = ro.MODES[1], ro.FAST, 'not_visible'
        with patch.object(ro, 'windows_sample', side_effect=[a, n, n, f, f] + [f]*5), \
             patch.object(ro, 'WindowsFastbootAdapter') as factory, patch.object(ro, 'time') as clock:
            clock.monotonic_ns.side_effect = range(0, 30_000_000_000, 10**9)
            reader = factory.return_value.__enter__.return_value
            reader._run.return_value = (0, 'is-userspace: no\nFinished. Total time: 0.001s')
            result = ro.observe('FAKE000', a, 120, toolkit_path='x', toolkit_sha256='y', stock_sha256='z')
            self.assertEqual(result['result'], 'bootloader_observed_only')
            self.assertEqual(reader.method_calls, [call.preflight('FAKE000'),
                             call._run(['getvar', 'is-userspace'], 5.0)] * 2)
            self.assertEqual(factory.call_count, 2)


if __name__ == '__main__':
    unittest.main()
