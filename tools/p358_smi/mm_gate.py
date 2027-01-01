#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Run the MM0 SMI clock callbacks with a RAM regmap, never live MMIO."""
import argparse
from pathlib import Path
import re
import subprocess
import tempfile


def capture(src, pattern):
    found = re.search(pattern, src, re.M | re.S)
    if not found:
        raise ValueError(pattern)
    return found[1]


def extract(src, legacy):
    macro = 'GATE_MM0_DUMMY' if legacy else 'GATE_MM0_SMI'
    if not legacy and (src.count('GATE_MM0_SMI(') != 6 or
                       '#define GATE_MM0_SMI GATE_MM0_DUMMY' not in src):
        raise ValueError('unexpected scope of strict gates')
    for i, name in enumerate(('SMI_COMMON','SMI_LARB0','SMI_LARB1','GALS_COMM0','GALS_COMM1')):
        line = f'{macro}(MMSYS_{name}, "mm_{name.lower()}", "mm_sel", {i})'
        if line not in src:
            raise ValueError(line)
    gate = capture(src, rf'^#define {macro}\(.*?\.ops\s*=\s*&(\w+),')
    ops = capture(src, rf'^(?:static )?const struct clk_ops {gate} = \{{(.*?)^\}};')
    code = ''
    for field in ('is_enabled', 'enable', 'disable'):
        fn = capture(ops, rf'\.{field}\s*=\s*(\w+),')
        body = capture(src, rf'^(static (?:int|void) {fn}\(struct clk_hw \*hw\).*?^\}})')
        if 'mtk_cg_clr_bit(hw)' in body:
            code += capture(src, r'^(static void mtk_cg_clr_bit\(struct clk_hw \*hw\).*?^\})') + '\n'
        code += body + f'\n#define gate_{field} {fn}\n'
    return code


PRE = r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
typedef uint32_t u32;
#define BIT(n) (1U << (n))
struct clk_hw { int dummy; };
struct mtk_clk_gate { struct clk_hw hw; int regmap,sta_ofs,bit; } cg0;
#define to_mtk_clk_gate(h) ((struct mtk_clk_gate *)(h))
static u32 value;
static int fault, writes, reads;
static int regmap_update_bits(int map,int ofs,u32 mask,u32 val) {
    assert(map==1 && ofs==0x100 && mask==BIT(cg0.bit) && !val);
    writes++;
    if(fault==1) return -EIO;
    if(fault!=2) value &= ~mask;
    return 0;
}
static int regmap_read(int map,int ofs,u32 *v) {
    assert(map==1 && ofs==0x100); reads++;
    if(fault==3) return -EREMOTEIO;
    *v=value;return 0;
}
'''
POST = r'''
int main(void) {
    for(int i=0;i<5;i++) for(fault=0;fault<=3;fault++) {
        cg0=(struct mtk_clk_gate){.regmap=1,.sta_ofs=0x100,.bit=i};
        writes=reads=0;value=UINT32_MAX;
        int rc=gate_enable(&cg0.hw), on=gate_is_enabled(&cg0.hw);
        assert(writes==1 && reads==((LEGACY || fault==1)?1:2));
        assert(value==((fault==1 || fault==2)?UINT32_MAX:~BIT(i)));
        if(!fault) assert(!rc && on==1);
        else if(LEGACY) assert(!rc && on==(fault==3));
        else {
            assert(rc==(fault==3?-EREMOTEIO:-EIO));
            assert(on==0);
        }
        u32 before=value;
        gate_disable(&cg0.hw);assert(value==before && writes==1);
    }
    puts(LEGACY?"Reproduced: SMI/GALS mask write failure, lost update and status read failure":"PASS: SMI/GALS error propagation and retained disable");
}
'''

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--legacy', action='store_true', help='expect original error masking')
    args = parser.parse_args()
    code = PRE + extract(args.source.read_text(), args.legacy) + POST
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / 'gate'
        subprocess.run(['gcc', '-Wall', '-Wextra', '-Werror', '-Wno-unused-parameter',
                        '-fsanitize=undefined', '-fno-sanitize-recover=all',
                        f'-DLEGACY={int(args.legacy)}', '-x', 'c', '-', '-o', exe],
                       input=code, text=True, check=True)
        subprocess.run([exe], check=True)
