"""Source contracts + optional historical FDT checks, offline only. Run with python -B."""
import re
import struct
import sys
from pathlib import Path
from tree import nodes

root = Path(__file__).resolve().parents[2] / 'kernel/src'
s = (root / 'drivers/i2c/busses/i2c-mt65xx.c').read_text(encoding='utf8')
helper = s.split('static inline void mtk_i2c_pmu_trace(', 1)[1].split('static int mtk_i2c_do_transfer(', 1)[0]
inner = s.split('static int mtk_i2c_do_transfer(', 1)[1].split('static int mtk_i2c_transfer(', 1)[0]
outer = s.split('static int mtk_i2c_transfer(', 1)[1].split('static irqreturn_t', 1)[0]
assert s.count('begonia_bus_record(E71_PMU,') == 1
assert not re.search(r'\b(?:readl|writel|mtk_i2c_writew|mtk_i2c_readw|i2c_transfer|clk_get_rate)\(', helper)
for marker in ['"i2c5"', 'for_each_available_child_of_node', '"mediatek,subpmic"', 'addr == msg->addr', 'of_node_put(child)', '"scl-gpio-id"', '"sda-gpio-id"']:
    assert marker in helper
assert s.index('probe_ref_hz = parent_clk') < s.index('parent_clk /= i2c->clk_src_div')
assert inner.split('OFFSET_START);')[0].count('return -ENOMEM;') == 8
assert re.findall(r'return (\S+);', inner) == ['-ENOMEM']*8 + ['-ETIMEDOUT', '-ENXIO', '0']
assert inner.index('stat = READ_ONCE') < inner.index('if (ret == 0)') < inner.index('"timeout", -ETIMEDOUT') < inner.index('if (stat & (I2C_HS_NACKERR | I2C_ACKERR))') < inner.index('"nack", -ENXIO') < inner.index('"ok", 0')
assert inner.count('true, stat);') == 3 and outer.count('false, 0);') == 3
assert outer.index('"clock", ret') < outer.index('return ret;') < outer.index('"buffer", ret') < outer.index('goto err_exit;') < outer.index('if (ret == -ENOMEM)') < outer.index('"dma", ret') < outer.index('if (ret < 0)')
fmt = ''.join(re.findall(r'"([^"]*)"', helper.split('begonia_bus_record(E71_PMU,')[1].split('msg->addr,')[0])).replace('\\n', '\n')
u = 2**32-1
longest = fmt % (65535,'timeout',-2**31,3,65535,65535,1,2**31-1,65535,1,1,1,1,u,'main',u,u,65536,u,u,1)
assert len(longest.encode()) <= 319
print('PASS source contracts: 6 stages, 8 pre-START DMA exits, payload bound', len(longest.encode()))
for path in sys.argv[1:]:
    t = nodes(Path(path).read_bytes())
    bus = '/i2c5@11016000'
    p = t[bus]
    child = t[bus+'/subpmic@34']
    assert child['compatible'] == b'mediatek,subpmic\0' and child['status'] == b'okay\0'
    assert child['reg'] == t['/i2c6@11005000/tfa98xx@34']['reg'] == struct.pack('>I', 0x34)
    assert p['clock-names'] == b'main\0dma\0'
    ph = t['/infracfg_ao@10001000']['phandle']
    assert p['clocks'] == ph + struct.pack('>I', 11) + ph + struct.pack('>I', 43)
    assert 'mediatek,use-push-pull' in p and 'pinctrl-0' not in p
    for key, value in [('clock-div',5), ('clock-frequency',3400000), ('scl-gpio-id',28), ('sda-gpio-id',29)]:
        assert p[key] == struct.pack('>I', value)
    print('PASS historical clock, identity and GPIO properties:', path)
