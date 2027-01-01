import unittest
from usb_path import Return, fingerprint

PORT = fingerprint(['PCIROOT(0)#PCI(1400)#USBROOT(0)#USB(5)#USB(3)'])
F, D, A = ('fastboot', PORT), ('diagnostic', PORT), ('absent', None)


class PortTest(unittest.TestCase):
    def test_no_initial_fastboot_or_unobserved_return(self):
        for series in ([F, F, F], [F, A, A, F, F], [D, D, A, A, D, D]):
            observer = Return(PORT, 0)
            for n, sample in enumerate(series):
                self.assertNotEqual(observer.feed(n * 800_000_000, *sample), 'candidate')

    def test_stable_round_trip_once(self):
        obs = Return(PORT, 0)
        states = [obs.feed(n * 800_000_000, *s) for n,s in enumerate([F,A,D,D,A,A,F,F])]
        self.assertEqual(states, ['waiting','waiting','appearing','online','gap','absent','arriving','candidate'])
        with self.assertRaises(ValueError): obs.feed(6_000_000_000, *F)

    def test_denial_latches(self):
        for seq in ([D,F], [D,D,F], [D,D,A,F], [D,D,A,A,F,A], [D, ('diagnostic','f'*64)], [('stock',PORT)]):
            obs = Return(PORT, 0)
            with self.assertRaises(ValueError):
                for i,s in enumerate(seq): obs.feed(i * 800_000_000, *s)
            self.assertEqual(obs.phase, 'stop')
            with self.assertRaises(ValueError): obs.feed(5_000_000_000, *F)

    def test_observer_gap(self):
        obs = Return(PORT, 0)
        obs.feed(1, *D)
        with self.assertRaises(ValueError): obs.feed(2_000_000_002, *D)

    def test_pid1_without_adb(self):
        # Synthetic seconds from observed write. 30s startup; no ADB intent.
        for deadline in (310+900,1800,None):
            obs = Return(PORT,0)
            for sec in range(2100):
                if sec < 30: sample = A
                elif deadline is None or sec < 30+deadline: sample = D
                elif sec < 40+deadline: sample = A
                else: sample = F
                if obs.feed(sec*10**9,*sample)=='candidate':
                    self.assertIsNotNone(deadline)
                    self.assertEqual(sec,41+deadline)
                    break
            else:
                self.assertIsNone(deadline)
                with self.assertRaises(ValueError): obs.feed(2100*10**9,*D)

    def test_driver_start_is_not_presence_or_departure(self):
        obs = Return(PORT, 0)
        seq = [('pending_diagnostic',PORT),D,D,('pending_diagnostic',PORT),A,A,('pending_fastboot',PORT),F,F]
        states = [obs.feed(n * 800_000_000, *s) for n,s in enumerate(seq)]
        self.assertEqual(states, ['waiting','appearing','online','online','gap','absent','absent','arriving','candidate'])


if __name__ == '__main__':
    unittest.main()
