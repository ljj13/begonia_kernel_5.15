#!/usr/bin/env python3
"""Run the real SMI clock acquire/unwind functions against ordered fault injection."""
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess, sys
root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]/'kernel/src'
s = (root/'drivers/memory/mtk-smi.c').read_text()
body = s[s.index('static int mt6785_mm_ready('):s.index('int mtk_smi_larb_get(')]
fixture = r'''
#include <assert.h>
#include <stdio.h>
struct clk { int id; };
#include <errno.h>
#define __iomem
#define BIT(x) (1u<<(x))
#define GENMASK(h,l) ((BIT((h)+1)-1)&~(BIT(l)-1))
typedef unsigned int u32;
struct mtk_smi { struct clk *clk_dis,*clk_apb,*clk_smi,*clk_gals0,*clk_gals1; void *mm_spm; };
static char spm[4096];
static int reads, fault;
static u32 flip;
static u32 readl(char *addr) {
    int ctl=reads%3==1;
    assert(addr==spm+(ctl?0x30c:reads%3?0x164:0x160));
    return (ctl?13:8) ^ (++reads==fault?flip:0);
}
static int stack[5], top, fail, attempts;
static int clk_prepare_enable(struct clk *c) {
    if (!c) return 0;
    assert(top < 5 && (!top || stack[top-1]<c->id));
    ++attempts;
    if (fail==c->id) return -100-c->id;
    stack[top++]=c->id;
    return 0;
}
static void clk_disable_unprepare(struct clk *c) {
    if (c) { assert(top>0); --top; assert(stack[top]==c->id); }
}
'''
main = r'''
int main(void) {
    struct clk c[5]={{1},{2},{3},{4},{5}};
    for (int dis=0;dis<=1;dis++) for(int gals=0;gals<=1;gals++) {
        struct mtk_smi m={dis?c:NULL,c+1,c+2,gals?c+3:NULL,gals?c+4:NULL,NULL};
        for(fail=0;fail<=5;fail++) {
            attempts=0;
            int ret=mtk_smi_clk_enable(&m);
            if(fail && (fail!=1 || dis) && (fail<=3 || gals)) {
                assert(ret==-100-fail && attempts==fail-!dis);
            } else {
                assert(!ret && top==dis+2+2*gals);
                mtk_smi_clk_disable(&m);
            }
            assert(!top);
        }
    }
    struct mtk_smi m={c,c+1,c+2,c+3,c+4,spm};
    fail=0;
    assert(!mtk_smi_clk_enable(&m) && reads==12);
    mtk_smi_clk_disable(&m);
    for(fault=1;fault<=12;fault++) for(int bit=0;bit<=12;bit++) {
        if(fault%3==2 ? bit>4 && bit!=8 && bit!=12 : bit!=3) continue;
        reads=attempts=0; flip=BIT(bit);
        assert(mtk_smi_clk_enable(&m)==-EHOSTDOWN);
        assert(!top && attempts==(fault<=6?1:5));
    }
    puts("PASS pre/post MM status, SRAM, reset, isolation and five-clock unwind");
}
'''
with TemporaryDirectory() as tmp:
    exe = Path(tmp)/'test'
    subprocess.run(['cc','-Wall','-Wextra','-Werror','-fsanitize=undefined','-x','c','-','-o',exe],input=fixture+body+main,text=True,check=True)
    subprocess.run([exe],check=True)
