#!/usr/bin/env python3
"""Decode only masked DIS lines from a private boot-state capture. No device I/O."""
import argparse
from pathlib import Path
import re

ROW = re.compile(rb'dis_ro_v1 n=([01]) sta=([0-9a-f]{8})/([0-9a-f]{8}) ctl=([0-9a-f]{4}) mux=([0-9a-f]{4}) axi=([0-9a-f]+)/([0-9a-f]+) ext=([0-9a-f]+)/([0-9a-f]+) mm=([0-9a-f]+)/([0-9a-f]+) way=([0-9a-f]+)')
PEERS = {25:'CAM', 5:'ISP', 31:'VDEC', 21:'VENC'}
DOMAINS = 8 | sum(1 << b for b in PEERS)
MASKS = (DOMAINS, DOMAINS, 0x111f, 0x8700, 0xc40, 0xc40, 0x30000, 0x30000, 0x3b, 0x3b, 0x60)
ROW2 = re.compile(ROW.pattern.replace(b'dis_ro_v1', b'dis_ro_v2') + rb' sta0=([0-9a-f]+)')
MASKS2 = (DOMAINS | 1 << 27,) * 2 + MASKS[2:8] + (0x3f3b, 0x3f3b, 0x60, 0x3f3b)
# Vendor step 1 masks intersected with DIS. Not evidence of who wrote them.
SHARED = {25:0x30, 5:0x08, 31:0x02, 21:0x01}


def classify(data):
    lines = [line for line in data.splitlines() if line.startswith(b'dis_ro_v')]
    if not lines:
        return 'missing'
    if len(lines) == 1 and re.fullmatch(rb'dis_ro_v[12] error=-[0-9]+', lines[0]):
        return lines[0].decode('ascii')
    if len(lines) != 2:
        return 'incomplete-or-duplicate'
    v2 = lines[0].startswith(b'dis_ro_v2 ')
    pattern, masks = (ROW2, MASKS2) if v2 else (ROW, MASKS)
    rows = []
    for n, line in enumerate(lines):
        match = pattern.fullmatch(line)
        if not match or int(match[1]) != n:
            return 'invalid-row'
        values = tuple(int(item, 16) for item in match.groups()[1:])
        if any(v & ~mask for v, mask in zip(values, masks)):
            return 'unexpected-bits'
        rows.append(values)
    if rows[0] != rows[1]:
        return 'changed-between-reads'
    sta, sta2, ctl, mux, req, ack, ext, ext_ack, mm, mm_ack, way = rows[0][:11]
    if sta != sta2:
        return 'split-power-status'
    # STA1 can remain asserted across separate observations. A single pair
    # cannot distinguish an in-flight transition from shared protection.
    differences = [f'{name}:req-only={r & ~a:#x},sta1-only={a & ~r:#x}'
                   for name, r, a in (('axi', req, ack), ('ext', ext, ext_ack), ('mm', mm, mm_ack))
                   if r != a]
    off_mask = sum(mask for bit, mask in SHARED.items() if not sta & (1 << bit))
    context = f' off-peer-overlap={mm_ack & off_mask:#x} other-dis-sta1={mm_ack & 0x3b & ~off_mask:#x}'
    if v2:
        context += (f' vpu={int(bool(sta & (1 << 27)))}'
                    f' mm-req/sta0/sta1={mm:#x}/{rows[0][-1]:#x}/{mm_ack:#x}')
    if differences:
        return 'protection-mismatch ' + ' '.join(differences) + context
    if v2 and rows[0][-1] != mm_ack:
        return 'mm-status-divergence' + context
    peers = ','.join(name for bit, name in PEERS.items() if sta & (1 << bit)) or 'none'
    if sta & 8 and ctl == 0xd and not (req | ext | mm) and way == 0x60:
        state = 'on-open-axi' if mux < 0x600 else 'on-invalid-or-gated-mux'
    elif not sta & 8 and ctl == 0x1112 and (req, ext, mm, way) == (0xc40, 0x30000, 0x3b, 0):
        state = 'off-isolated-axi'
    else:
        state = 'mixed'
    return f'{state} peers={peers} clamp=unknown ownership=unknown' + (context if v2 else '')


def compare_captures(first, later, version):
    """Require exact masked observations, not just equal descriptive labels."""
    if version not in (1, 2):
        raise ValueError('unsupported DIS protocol')
    prefix = f'dis_ro_v{version} '.encode('ascii')
    pairs = []
    for data in (first, later):
        rows = tuple(line for line in data.splitlines() if line.startswith(b'dis_ro_v'))
        if any(not line.startswith(prefix) for line in rows):
            return 'wrong-version'
        pairs.append(rows)
    if pairs[0] != pairs[1]:
        return 'changed-between-captures'
    state = classify(first)
    return 'stable' if state.startswith(('on-open-axi ', 'off-isolated-axi ')) else state


PLL = re.compile(rb'dis_pll_v1 rc=(-?[0-9]{1,5}) en=([01]) power=([0-3]) pcw=([0-9a-f]{1,6}) '
                 rb'div=([0-9]{1,3}) votes=([0-9]{1,10}) input=([0-9]{1,20}) '
                 rb'programmed=([0-9]{1,20}) ccf=([0-9]{1,20})')


def pll_observation(data):
    lines = [x for x in data.splitlines() if x.startswith(b'dis_pll_')]
    if len(lines) != 1 or not (m := PLL.fullmatch(lines[0])):
        return 'invalid-or-missing-pll'
    rc, en, power, pcw, div, votes, ref, programmed, ccf = (
        int(x, 16 if i == 3 else 10) for i, x in enumerate(m.groups()))
    if rc:
        return f'pll-error={rc} ' + lines[0].decode('ascii')
    if not (en and power == 1 and 0 < pcw < 1 << 22 and ref == 26000000 and
            div in (1,2,4,8,16,32,64,128) and votes < 1 << 32):
        return 'invalid-pll-fields'
    vco = (ref * pcw + 16383) >> 14
    if (vco + div - 1) // div != programmed or programmed != ccf:
        return 'pll-rate-mismatch'
    rows = [ROW2.fullmatch(x) for x in data.splitlines() if x.startswith(b'dis_ro_v')]
    if len(rows) != 2 or any(not row or int(row[1]) != n or row[5] != b'0500'
                             for n, row in enumerate(rows)):
        return 'pll-mux-mismatch'
    return 'consistent ' + lines[0].decode('ascii')


def pin_observation(data):
    """One-shot C169 inherited-clock vote: require rc=0 and a live CCF enable."""
    pins = [x for x in data.splitlines() if x.startswith(b'dis_pin_')]
    if len(pins) != 1 or not (m := re.fullmatch(rb'dis_pin_v1 rc=(-?[0-9]{1,5})', pins[0])):
        return 'invalid-or-missing-pin'
    rc = int(m.group(1))
    if rc:
        return f'pin-error={rc} ' + pins[0].decode('ascii')
    pll = [x for x in data.splitlines() if x.startswith(b'dis_pll_')]
    if len(pll) != 1 or not (p := PLL.fullmatch(pll[0])):
        return 'invalid-or-missing-pll'
    votes = int(p.group(6))
    if votes < 1 or votes >= 1 << 32:
        return f'pin-without-enable votes={votes}'
    return f'pinned votes={votes} ' + pll[0].decode('ascii')


HOLD = re.compile(rb'mm_hold_v1 rc=(-?[0-9]{1,5}) phase=([a-z-]+) '
                  rb'before=([0-9a-f]{8}) after=([0-9a-f]{8}) '
                  rb'sta=([0-9a-f]{8})/([0-9a-f]{8})')


def hold_observation(data):
    """The inherited DIS hold is positive only when it explicitly reached held."""
    lines = [x for x in data.splitlines() if x.startswith(b'mm_hold_')]
    if len(lines) != 1 or not (m := HOLD.fullmatch(lines[0])):
        return 'invalid-or-missing-mm-hold'
    rc = int(m.group(1))
    phase, before, after, sta, sta2 = (
        m.group(2).decode('ascii'), *(int(x, 16) for x in m.groups()[2:]))
    if rc:
        return f'mm-hold-error={rc} phase={phase}'
    if (phase != 'held' or (before & 0x111f) != 0xd or
            (after & 0x111f) != 0xd or not (sta & 8 and sta2 & 8)):
        return f'mm-hold-not-held phase={phase} before={before:#010x} after={after:#010x}'
    return f'held request-bits=0xd before={before:#010x} after={after:#010x}'


BUS = re.compile(rb'mm_bus_v1 rc=(-?[0-9]{1,5}) phase=([a-z-]+) writes=([0-9]{1,3})')
BUS_WAY = re.compile(rb'mm_bus_way ctl=([0-9a-f]{8})/([0-9a-f]{8}) '
                     rb'sta=([0-9a-f]{8})/([0-9a-f]{8})')
BUS_CLAMP = re.compile(rb'mm_bus_clamp=([0-9a-f]{8})/([0-9a-f]{8}) '
                       rb'mm=([0-9a-f]{8})/([0-9a-f]{8})/([0-9a-f]{8})/([0-9a-f]{8})')
BUS_BARRIER = re.compile(rb'mm_bus_axi=([0-9a-f]{8})/([0-9a-f]{8})/([0-9a-f]{8})/([0-9a-f]{8}) '
                         rb'ext=([0-9a-f]{8})/([0-9a-f]{8})/([0-9a-f]{8})/([0-9a-f]{8})')


def bus_observation(data):
    """Validate five BUS_PROT_WR_IGN writes; never invent a clear ACK."""
    def one(prefix, pattern):
        rows = [x for x in data.splitlines() if x.startswith(prefix)]
        return pattern.fullmatch(rows[0]) if len(rows) == 1 else None

    top = one(b'mm_bus_v1 ', BUS)
    way = one(b'mm_bus_way ', BUS_WAY)
    clamp = one(b'mm_bus_clamp=', BUS_CLAMP)
    barrier = one(b'mm_bus_axi=', BUS_BARRIER)
    total = sum(x.startswith(b'mm_bus_') for x in data.splitlines())
    if total != 4 or not all((top, way, clamp, barrier)):
        return 'invalid-or-missing-mm-bus'
    rc, phase, writes = int(top.group(1)), top.group(2).decode('ascii'), int(top.group(3))
    vals = lambda m: tuple(int(x, 16) for x in m.groups())
    wb, wa, wsb, wsa = vals(way)
    cb, ca, mr0, ma0, mr1, ma1 = vals(clamp)
    ar0, aa0, ar1, aa1, er0, ea0, er1, ea1 = vals(barrier)
    if rc:
        return f'mm-bus-error={rc} phase={phase} writes={writes}'
    if phase != 'issued' or writes != 5:
        return f'mm-bus-not-issued phase={phase} writes={writes}'
    if cb & ~0xdf or ca & ~0xdf:
        return f'mm-bus-clamp-unexpected-bits before={cb:#x} after={ca:#x}'
    if not (wb == wa == 0x60 and wsb == wsa == 0x01004000):
        return f'mm-bus-way-changed ctl={wb:#x}/{wa:#x} sta={wsb:#x}/{wsa:#x}'
    if ar0 or er0 or mr0:
        return (f'mm-bus-precondition-request before axi={ar0:#x} ext={er0:#x} mm={mr0:#x}')
    if ma0 != 0x3b:
        return f'mm-bus-mm-mismatch before={mr0:#x}/{ma0:#x} after={mr1:#x}/{ma1:#x}'
    if ma1 not in (0, 0x3b):
        return f'mm-bus-mm-ack-unexpected after={ma1:#x}'
    if ar1 or er1 or mr1:
        return (f'mm-bus-active-request after axi={ar1:#x} ext={er1:#x} mm={mr1:#x}')
    if (aa1 & ~aa0) or (ea1 & ~ea0):
        return (f'mm-bus-new-ack axi={aa0:#x}->{aa1:#x} ext={ea0:#x}->{ea1:#x}')
    sticky = 'issued-no-clear-ack' if ma1 else 'issued-ack-cleared'
    clamp = 'clamp-cleared' if ca == 0 else f'clamp-unconfirmed={ca:#x}'
    return (f'{sticky} writes={writes} way={wb:#x}/{wa:#x} way-sta={wsb:#x}/{wsa:#x} '
            f'{clamp} mm={mr0:#x}/{ma0:#x}->{mr1:#x}/{ma1:#x} '
            f'axi-before={ar0:#x}/{aa0:#x} ext-before={er0:#x}/{ea0:#x} '
            'axi-ext-after=0/0')


CLK = re.compile(rb'mm_clk_v1 rc=(-?[0-9]{1,5}) phase=([a-z]+) '
                 rb'attempted=([0-9]) owned=([0-9]) '
                 rb'con0=([0-9a-f]{8})/([0-9a-f]{8}) con1=([0-9a-f]{8})/([0-9a-f]{8})')
CLK_GATE = re.compile(rb'mm_clk_gate name=(mm_smi_common|mm_smi_larb0|mm_smi_larb1|'
                      rb'mm_gals_comm0|mm_gals_comm1) id=([1-5]) '
                      rb'(?:state=not-attempted|before=([01]) rc=(-?[0-9]{1,5}) after=([01]))')
CLK_GATES = (b'mm_smi_common', b'mm_smi_larb0', b'mm_smi_larb1',
             b'mm_gals_comm0', b'mm_gals_comm1')


def clk_observation(data):
    """Report C176 CCF gate votes and clear-bit evidence without inventing state."""
    lines = [x for x in data.splitlines() if x.startswith(b'mm_clk_')]
    if len(lines) != 6 or not (top := CLK.fullmatch(lines[0])):
        return 'invalid-or-missing-mm-clk'
    rc, attempted, owned = (int(top.group(i)) for i in (1, 3, 4))
    phase = top.group(2).decode('ascii')
    c0b, c0a, c1b, c1a = (int(x, 16) for x in top.groups()[4:])
    gates = []
    for i, line in enumerate(lines[1:]):
        m = CLK_GATE.fullmatch(line)
        if not m or m.group(1) != CLK_GATES[i] or int(m.group(2)) != i + 1:
            return 'invalid-or-missing-mm-clk'
        gates.append(m)
    if attempted > 5 or owned > attempted or ((c0b ^ c0a) & ~0x1f) or c1b != c1a:
        return f'mm-clk-inconsistent phase={phase} attempted={attempted} owned={owned}'
    if rc:
        if phase != 'error':
            return f'mm-clk-inconsistent phase={phase} attempted={attempted} owned={owned}'
        return f'mm-clk-error={rc} phase={phase} attempted={attempted} owned={owned}'
    if (phase != 'on' or attempted != 5 or owned != 5 or (c0a & 0x1f) or
            any(g.group(3) is None or g.group(4) != b'0' or g.group(5) != b'1' for g in gates)):
        return f'mm-clk-incomplete phase={phase} attempted={attempted} owned={owned} con0={c0a:#010x}'
    return (f'on clear-bits-observed attempted=5 owned=5 '
            f'con0={c0b:#010x}/{c0a:#010x} con1={c1b:#010x}/{c1a:#010x}')


SMI = re.compile(rb'mm_smi_v1 rc=(-?[0-9]{1,5}) phase=([a-z]+) '
                 rb'maps=([0-9a-f]{8})/([0-9a-f]{8})/([0-9a-f]{8}) '
                 rb'reads=([0-9]{1,2})/([0-9]{1,2}) expected=([0-9]{1,2}) '
                 rb'mismatches=([0-9]{1,2}) stable=([01])')
SMI_REG = re.compile(rb'mm_smi_reg map=(common|larb0|larb1) offset=([0-9a-f]{3}) '
                     rb'before=([0-9a-f]{8}) after=([0-9a-f]{8}) same=([01])')
SMI_OFFSETS = (
    [(b'common', x) for x in (0x100, 0x104, 0x108, 0x10c, 0x110, 0x114, 0x118,
                              0x11c, 0x120, 0x220, 0x228, 0x22c, 0x230, 0x234,
                              0x238, 0x23c, 0x240, 0x244, 0x300, 0x304, 0x3c0, 0x444)] +
    [(b'larb0', x) for x in (0x024, 0x040, 0x100, 0x104, 0x108, 0x10c, 0x110,
                              0x114, 0x118, 0x11c, 0x120)] +
    [(b'larb1', x) for x in (0x024, 0x040, 0x100, 0x104, 0x108, 0x10c, 0x110,
                              0x114, 0x118, 0x11c, 0x120, 0x124, 0x128, 0x12c,
                              0x130, 0x134)]
)


def smi_observation(data):
    """C177: accept only two identical, complete read-only SMI fingerprints."""
    lines = [x for x in data.splitlines() if x.startswith(b'mm_smi_')]
    if len(lines) != 1 + len(SMI_OFFSETS) or not (top := SMI.fullmatch(lines[0])):
        return 'invalid-or-missing-mm-smi'
    rc = int(top.group(1))
    phase = top.group(2).decode('ascii')
    maps = tuple(int(x, 16) for x in top.groups()[2:5])
    rb, ra, expected, mismatches, stable = (int(x) for x in top.groups()[5:])
    if rc:
        return (f'mm-smi-error={rc} phase={phase} reads={rb}/{ra} '
                f'mismatches={mismatches} stable={stable}')
    if (phase != 'verified' or maps != (0x14019000, 0x14017000, 0x14018000) or
            expected != len(SMI_OFFSETS) or rb != expected or ra != expected or
            mismatches or stable != 1):
        return (f'mm-smi-incomplete phase={phase} reads={rb}/{ra} expected={expected} '
                f'mismatches={mismatches} stable={stable}')
    for i, line in enumerate(lines[1:]):
        m = SMI_REG.fullmatch(line)
        if (not m or (m.group(1), int(m.group(2), 16)) != SMI_OFFSETS[i] or
                m.group(3) != m.group(4) or m.group(5) != b'1'):
            return f'mm-smi-reg-invalid-or-unstable index={i}'
    return 'verified reads=49/49 stable=1 maps=14019000/14017000/14018000'


# C181: the first line is emitted after the transaction returns.  The full
# register rows are retained for forensic review by the private capture; this
# gate deliberately accepts only a terminal, fully asserted isolation.
POWER = re.compile(rb'mm_power_v1 rc=(-?[0-9]{1,5}) phase=([a-z]+) '
                   rb'writes=([0-9]{1,2}) asserted=([0-9a-f]{8}) '
                   rb'released=([0-9a-f]{8})')


def power_observation(data):
    lines = [x for x in data.splitlines() if x.startswith(b'mm_power_v1 ')]
    if len(lines) != 1 or not (m := POWER.fullmatch(lines[0])):
        return 'invalid-or-missing-mm-power'
    rc, phase, writes, asserted, released = m.groups()
    rc, writes = int(rc), int(writes)
    asserted, released = int(asserted, 16), int(released, 16)
    summary = (f'writes={writes} asserted={asserted:#010x} '
               f'released={released:#010x}')
    if rc:
        return f'mm-power-error={rc} phase={phase.decode("ascii")} {summary}'
    if phase == b'isolated':
        if writes != 7 or asserted != 0x7f or released:
            return f'mm-power-incomplete phase=isolated {summary}'
        return f'isolated {summary}'
    return f'mm-power-not-isolated phase={phase.decode("ascii")} {summary}'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    print(classify(parser.parse_args().capture.read_bytes()))
