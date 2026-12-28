"""Run from copied source tree: python3 tests/tx_reopen.py ./init.sim"""
import sys
import tempfile
from pathlib import Path

import protocol_tests as p


def main(init):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / 'b3-reopen'
        root = p.make_root(base, p.BASE_CMD + 'usbdiag.timeout=5 usbdiag.proto=3')
        offline = base / 'offline'
        sim = p.Sim('qemu-aarch64-static', init, root,
                    extra_env={'USBDIAG_SIM_ACM_OFFLINE': str(offline)})
        sim.wait_for(lambda: '|HEARTBEAT|' in p.acm_text(root), 2, 'live B3')
        p.write(offline, 'disconnected')
        sim.wait_for(lambda: 'ACM_SERIAL_CLOSED' in p.klog(root), 2, 'closed')
        # Simulate loss *after* tty accepted the last frame, as at E71.
        data = p.acm_text(root)
        assert data.startswith('B3|') and data.endswith('\n')
        prefix, last = data.rstrip('\n').rsplit('\n', 1)
        torn = prefix + '\n' + last[:2]
        p.write(root / 'dev/ttyGS0', torn)
        offline.unlink()
        sim.ok(timeout=8)
        raw = p.acm_text(root)
        assert raw.startswith(torn + '\nB3|')
        frames = p._decode_b3(raw[len(torn) + 1:])
        seq, typ, text, _, _ = frames[0]
        assert typ == 'HELLO' and 'session=2 ' in text
        assert seq > int(last.split('|')[3]) and any(f[1] == 'END' for f in frames)
        print('PASS B3 reconnect after queued suffix loss, HELLO seq', seq)


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve())
