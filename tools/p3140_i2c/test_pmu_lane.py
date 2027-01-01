#!/usr/bin/env python3
"""Offline tests using only the extracted four-line public fixture."""
from pathlib import Path
import unittest

if __package__:
    from .pmu_lane import analyze
else:
    from pmu_lane import analyze


DATA = Path(__file__).with_name('c139_lane3.txt').read_bytes().replace(b'\r\n', b'\n')
HEADER, PLAN, READBACK, ATTEMPT = DATA.splitlines(keepends=True)


def single(stage, rc, irq):
    fields = ATTEMPT.decode().split()
    changes = dict(seq=1, rc=rc, op=3, len='1/1', start=1, irq=hex(irq),
                   done=irq & 1, ackerr=irq >> 1 & 1, hs_nack=irq >> 2 & 1,
                   arb_lost=irq >> 3 & 1)
    row = ' '.join(f'{k}={changes[k]}' if k in changes else f
                   for f in fields for k in [f.partition('=')[0]])
    return HEADER.replace(b'retained=3', b'retained=1') + row.replace('pre_dma', stage).encode() + b'\n'


class LaneTest(unittest.TestCase):
    def check(self, data, status):
        result = analyze(data)
        self.assertEqual(result['status'], status, result['reason'])
        return result

    def test_real_match_and_lossless_extraction(self):
        for data in (DATA, DATA.replace(b'\n', b'\r\n')):
            r = self.check(b'bus_trace lane=2 retained=0 lost=0\n' + data +
                           b'bus_trace lane=4 retained=0 lost=0\n', 'c102_match')
            self.assertEqual(''.join(r['raw']).encode(), data)
            self.assertEqual([row['kind'] for row in r['records']], ['plan', 'pre_dma', 'controller'])
            self.assertEqual(r['records'][1]['diff'], 0x28)
            self.assertEqual(r['records'][2]['start'], 0)
            self.assertEqual(r['records'][2]['addr'], 0x34)

    def test_incomplete(self):
        for data in (b'', b'PROBE_FAILED -5\n', PLAN + READBACK + ATTEMPT,
                     HEADER + PLAN + READBACK, DATA[:-1], DATA.replace(b' lost=0', b' lost=1'),
                     DATA.replace(b'addr=34', b'addr=35'), HEADER.replace(b'retained=3', b'retained=0')):
            with self.subTest(data=data):
                self.check(data, 'insufficient')

    def test_malformed(self):
        self.check(DATA * 2, 'malformed')
        for old, new in ((b'seq=2', b'seq=1'), (b'ns=4337333845', b'ns=1'),
                         (b'stage=pmu', b'stage=spi'), (b'start=0', b'start=1'),
                         (b'irq=0x0', b'irq=0x2'), (b'diff=0x28', b'diff=0x8'),
                         (b'hs=0x8000', b'hs=0x8000 hs=0x8000'), (b'h=0x19', b'h=\xff'),
                         (b'pp=1', b''), (b'retained=3', b'retained=17')):
            with self.subTest(old=old):
                self.check(DATA.replace(old, new), 'malformed')

    def test_not_same_fault(self):
        for data in (DATA.replace(b'hs=0x8000', b'hs=0x4000'),
                     DATA.replace(b'sda=0x9', b'sda=0x1009').replace(b'diff=0x28', b'diff=0x8'),
                     DATA.replace(b'main_ref=', b'pmic_ref='),
                     DATA.replace(b'rc=-5', b'rc=-116').replace(b'/124800000', b'/124800001'),
                     single('nack', -6, 3), single('timeout', -110, 0), single('ok', 0, 9)):
            with self.subTest(data=data):
                self.check(data, 'other_fault')

    def test_completed_does_not_prove_identity(self):
        self.check(single('ok', 0, 1), 'no_fault_observed')


if __name__ == '__main__':
    unittest.main()
