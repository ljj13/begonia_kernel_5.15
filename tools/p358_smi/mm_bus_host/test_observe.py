#!/usr/bin/env python3
"""Host-only checks for release gating on the actual MM hold/bus diagnostic format."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from dis_sample import (SMI_OFFSETS, bus_observation, clk_observation, hold_observation,
                        power_observation, smi_observation)

HOLD = (b'dis_pin_v1 rc=0\n'
        b'mm_hold_v1 rc=0 phase=held before=00000e0d after=00000e0d '
        b'sta=0007df4d/0000004d\n')
# Verbatim shape observed on hardware in C174, with only the corrected rc and
# phase names from the C175 BUS_PROT_WR_IGN semantics.
BUS = (b'mm_bus_v1 rc=0 phase=issued writes=5\n'
       b'mm_bus_way ctl=00000060/00000060 sta=01004000/01004000\n'
       b'mm_bus_clamp=00000000/00000000 mm=00000000/0000003b/00000000/0000003b\n'
       b'mm_bus_axi=00000000/00000000/00000000/00000000 '
       b'ext=00000000/00000000/00000000/00000000\n')

assert hold_observation(HOLD).startswith('held request-bits=0xd before=0x00000e0d')
assert hold_observation(HOLD + HOLD.splitlines(keepends=True)[1]).startswith('invalid-or-missing')
assert hold_observation(b'').startswith('invalid-or-missing')
assert hold_observation(HOLD.replace(b'phase=held', b'phase=error')).startswith('mm-hold-not-held')
assert hold_observation(HOLD.replace(b'rc=0', b'rc=-5')).startswith('mm-hold-error=-5')
assert hold_observation(HOLD.replace(b'after=00000e0d', b'after=00000e09')) != hold_observation(HOLD)
assert hold_observation(HOLD.replace(b'0000004d', b'00000045')) != hold_observation(HOLD)

good = bus_observation(BUS)
assert good.startswith('issued-no-clear-ack writes=5 way=0x60/0x60 way-sta=0x1004000/0x1004000')
assert 'clamp-cleared' in good and 'mm=0x0/0x3b->0x0/0x3b' in good
assert bus_observation(BUS + b'mm_bus_extra=0\n').startswith('invalid-or-missing')
assert bus_observation(BUS + b'mm_bus_way ctl=00000060/00000060 sta=01004000/01004000\n').startswith('invalid-or-missing')
for old, new, prefix in [
    (b'rc=0 phase=issued writes=5', b'rc=-110 phase=error writes=5', 'mm-bus-error=-110'),
    (b'phase=issued writes=5', b'phase=verifying writes=5', 'mm-bus-not-issued'),
    (b'phase=issued writes=5', b'phase=released writes=5', 'mm-bus-not-issued'),
    (b'phase=issued writes=5', b'phase=issued writes=4', 'mm-bus-not-issued'),
    (b'ctl=00000060/00000060', b'ctl=00000060/00000020', 'mm-bus-way-changed'),
    (b'sta=01004000/01004000', b'sta=01004000/01000000', 'mm-bus-way-changed'),
    (b'clamp=00000000/00000000', b'clamp=00000100/00000000', 'mm-bus-clamp-unexpected-bits'),
    (b'mm=00000000/0000003b/00000000/0000003b', b'mm=00000000/0000003b/00000010/0000003b', 'mm-bus-active-request'),
    (b'mm=00000000/0000003b/00000000/0000003b', b'mm=00000010/0000003b/00000000/0000003b', 'mm-bus-precondition-request'),
    (b'mm=00000000/0000003b/00000000/0000003b', b'mm=00000000/0000003b/00000000/00000020', 'mm-bus-mm-ack-unexpected'),
    (b'mm=00000000/0000003b/00000000/0000003b', b'mm=00000000/00000020/00000000/00000020', 'mm-bus-mm-mismatch'),
    (b'ext=00000000/00000000/00000000/00000000', b'ext=00000000/00000000/00010000/00000000', 'mm-bus-active-request'),
    (b'axi=00000000/00000000/00000000/00000000', b'axi=00000000/00000000/00000000/00000400', 'mm-bus-new-ack'),
]:
    assert bus_observation(BUS.replace(old, new, 1)).startswith(prefix), (old, new)

# An implementation that actually clears STA1 is accepted but not mislabeled
# as hardware-provided clear acknowledgment. Sticky clamp is reported as-is.
cleared = BUS.replace(b'phase=issued writes=5', b'phase=issued writes=5', 1).replace(
    b'clamp=00000000/00000000 mm=00000000/0000003b/00000000/0000003b',
    b'clamp=000000df/00000000 mm=00000000/0000003b/00000000/00000000')
assert bus_observation(cleared).startswith('issued-ack-cleared ')
sticky = BUS.replace(b'clamp=00000000/00000000', b'clamp=000000df/00000008')
assert 'clamp-unconfirmed=0x8' in bus_observation(sticky)

# C176: all five CCF votes and the masked clear evidence are reported together.
CLK = (b'mm_clk_v1 rc=0 phase=on attempted=5 owned=5 '
       b'con0=0000001f/00000000 con1=00000000/00000000\n'
       b'mm_clk_gate name=mm_smi_common id=1 before=0 rc=0 after=1\n'
       b'mm_clk_gate name=mm_smi_larb0 id=2 before=0 rc=0 after=1\n'
       b'mm_clk_gate name=mm_smi_larb1 id=3 before=0 rc=0 after=1\n'
       b'mm_clk_gate name=mm_gals_comm0 id=4 before=0 rc=0 after=1\n'
       b'mm_clk_gate name=mm_gals_comm1 id=5 before=0 rc=0 after=1\n')
assert clk_observation(CLK).startswith('on clear-bits-observed attempted=5 owned=5')
assert clk_observation(b'').startswith('invalid-or-missing')
assert clk_observation(CLK + b'mm_clk_gate extra\n').startswith('invalid-or-missing')
assert clk_observation(CLK.replace(b'id=2', b'id=1', 1)).startswith('invalid-or-missing')
assert clk_observation(CLK.replace(b'0000001f/00000000', b'0000001f/00000001')).startswith('mm-clk-incomplete')
assert clk_observation(CLK.replace(b'0000001f/00000000', b'0000001f/00000020')).startswith('mm-clk-inconsistent')
assert clk_observation(CLK.replace(b'rc=0 phase=on', b'rc=-5 phase=error', 1)).startswith('mm-clk-error=-5')
assert clk_observation(CLK.replace(b'after=1', b'after=0', 1)).startswith('mm-clk-incomplete')

# C177: every configured register must be present, ordered and identical in
# both captures. These are host fixtures, not evidence that hardware ran them.
SMI_VALUES = [((i * 0x1020304 + 0x11) & 0xffffffff) for i in range(len(SMI_OFFSETS))]
SMI = (b'mm_smi_v1 rc=0 phase=verified maps=14019000/14017000/14018000 '
       b'reads=49/49 expected=49 mismatches=0 stable=1\n' + b''.join(
           b'mm_smi_reg map=%s offset=%03x before=%08x after=%08x same=1\n' %
           (name, offset, value, value)
           for (name, offset), value in zip(SMI_OFFSETS, SMI_VALUES)))
assert len(SMI_OFFSETS) == 49
assert smi_observation(SMI) == 'verified reads=49/49 stable=1 maps=14019000/14017000/14018000'
assert smi_observation(b'').startswith('invalid-or-missing')
assert smi_observation(SMI + b'mm_smi_reg extra\n').startswith('invalid-or-missing')
assert smi_observation(SMI.replace(b'phase=verified', b'phase=reading', 1)).startswith('mm-smi-incomplete')
assert smi_observation(SMI.replace(b'stable=1', b'stable=0', 1)).startswith('mm-smi-incomplete')
assert smi_observation(SMI.replace(b'reads=49/49', b'reads=48/49', 1)).startswith('mm-smi-incomplete')
assert smi_observation(SMI.replace(b'maps=14019000', b'maps=14018000', 1)).startswith('mm-smi-incomplete')
assert smi_observation(SMI.replace(b'rc=0 phase=verified', b'rc=-5 phase=error', 1)).startswith('mm-smi-error=-5')
assert smi_observation(SMI.replace(b'offset=100 ', b'offset=101 ', 1)).startswith('mm-smi-reg-invalid-or-unstable')
assert smi_observation(SMI.replace(b'map=common', b'map=larb0', 1)).startswith('mm-smi-reg-invalid-or-unstable')
first_value = b'before=%08x' % SMI_VALUES[0]
assert smi_observation(SMI.replace(first_value, first_value[:-8] + b'deadbeef', 1)).startswith('mm-smi-reg-invalid-or-unstable')
assert smi_observation(SMI.replace(b'same=1', b'same=0', 1)).startswith('mm-smi-reg-invalid-or-unstable')
# C181: a terminal isolated state must account for all seven guard writes;
# early returns, error phases and released guards cannot pass as isolation.
POWER = (b'mm_power_v1 rc=0 phase=isolated writes=7 asserted=0000007f released=00000000\n'
         b'mm_power_ctl before=00000e0d off=0 on=0 sta=0007df4d/0/0/0\n')
assert power_observation(POWER) == 'isolated writes=7 asserted=0x0000007f released=0x00000000'
assert power_observation(b'').startswith('invalid-or-missing')
assert power_observation(POWER + POWER.splitlines(keepends=True)[0]).startswith('invalid-or-missing')
assert power_observation(POWER.replace(b'rc=0 phase=isolated', b'rc=-5 phase=error', 1)).startswith('mm-power-error=-5')
assert power_observation(POWER.replace(b'phase=isolated', b'phase=protecting', 1)).startswith('mm-power-not-isolated')
assert power_observation(POWER.replace(b'phase=isolated', b'phase=on', 1)).startswith('mm-power-not-isolated')
assert power_observation(POWER.replace(b'writes=7', b'writes=6', 1)).startswith('mm-power-incomplete')
assert power_observation(POWER.replace(b'asserted=0000007f', b'asserted=0000003f', 1)).startswith('mm-power-incomplete')
assert power_observation(POWER.replace(b'released=00000000', b'released=00000001', 1)).startswith('mm-power-incomplete')
print('PASS mm_bus_observe: hold, BUS_PROT_WR_IGN, C177 SMI snapshot and C181 isolation gates cover positive and negative evidence')
