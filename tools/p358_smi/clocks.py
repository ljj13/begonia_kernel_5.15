#!/usr/bin/env python3
"""Run the real SMI clock acquire/unwind functions against ordered fault injection."""
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess, sys
root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[2]/'kernel/src'
s = (root/'drivers/memory/mtk-smi.c').read_text()
body = s[s.index('static int mt6785_mm_ready('):s.index('static int mt6785_common_clamp(')]
body = body[:body.index('static int begonia_mm_probe(')] + body[body.index('#endif\n\nstatic int mt6785_smi_live('):]
fixture = r'''
#include <assert.h>
#include <stdio.h>
struct clk { int id; };
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#define CONFIG_BEGONIA_DISPLAY_DT_NATIVE 1
#define ERR_PTR(n) ((void *)(intptr_t)(n))
#define container_of(p,t,f) ((t *)((char *)(p)-offsetof(t,f)))
struct of_phandle_args { int args_count; unsigned args[2]; };
struct clk_hw { int attached; };
struct clk_ops { int (*prepare)(struct clk_hw *); };
static struct clk_hw *clk_hw_get_parent(struct clk_hw *h){return h->attached?h:NULL;}
#define __iomem
#define BIT(x) (1u<<(x))
#define GENMASK(h,l) ((BIT((h)+1)-1)&~(BIT(l)-1))
typedef unsigned int u32;
struct mtk_smi { struct clk *clk_dis,*clk_apb,*clk_smi,*clk_gals0,*clk_gals1; void *mm_spm,*mm_infra; };
static char spm[4096],infra[4096];
static int bus_reads,bus_fault;
static int way_reads,way_fault;
static int reads, fault;
static u32 flip;
static u32 readl(char *addr) {
    if(addr==infra+0x200 || addr==infra+0x234) {
        assert(bus_reads%6==0 && bus_reads>0);
        return ++way_reads==way_fault?0:addr==infra+0x200?BIT(6):BIT(5);
    }
    int offsets[]={0x228,0x258,0x2ec,0x220,0x250,0x2d0};
    if(addr==infra+offsets[bus_reads%6]) {
        assert(reads==3*(bus_reads/6+1));
        return ++bus_reads==bus_fault?flip:0;
    }
    int ctl=reads%3==1;
    assert(addr==spm+(ctl?0x30c:reads%3?0x164:0x160));
    return (ctl?13:8) ^ (++reads==fault?flip:0);
}
static int stack[5], top, fail, attempts;
static int lost, checks;
static inline int __clk_is_enabled(struct clk *c) {
    assert(c && c->id>=2 && c->id<=top && reads==12 && way_reads==8);
    checks++;
    return c->id!=lost;
}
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
        struct mtk_smi m={dis?c:NULL,c+1,c+2,gals?c+3:NULL,gals?c+4:NULL,NULL,NULL};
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
    struct mtk_smi m={c,c+1,c+2,c+3,c+4,spm,infra};
    fail=0;
    assert(!mtk_smi_clk_enable(&m) && reads==12);
    mtk_smi_clk_disable(&m);
    for(lost=2;lost<=5;lost++) {
        reads=bus_reads=way_reads=attempts=checks=0;
        assert(mtk_smi_clk_enable(&m)==-EIO);
        assert(!top && attempts==5 && checks==lost-1);
    }
    lost=0;
    m.clk_gals0=m.clk_gals1=NULL;
    reads=bus_reads=way_reads=attempts=checks=0;
    assert(!mtk_smi_clk_enable(&m) && checks==2 && top==3);
    mtk_smi_clk_disable(&m);
    m.clk_gals0=c+3;m.clk_gals1=c+4;
    for(fault=1;fault<=12;fault++) for(int bit=0;bit<=12;bit++) {
        if(fault%3==2 ? bit>4 && bit!=8 && bit!=12 : bit!=3) continue;
        reads=bus_reads=way_reads=attempts=0; flip=BIT(bit);
        assert(mtk_smi_clk_enable(&m)==-EHOSTDOWN);
        assert(!top && attempts==(fault<=6?1:5));
    }
    fault=0;
    unsigned masks[]={0xc40,0x30000,0x3b};
    for(bus_fault=1;bus_fault<=24;bus_fault++) for(int bit=0;bit<32;bit++) {
        reads=bus_reads=way_reads=attempts=0; flip=BIT(bit);
        int rc=mtk_smi_clk_enable(&m);
        if(masks[(bus_fault-1)%3]&flip) {
            assert(rc==-EBUSY && attempts==(bus_fault<=12?1:5));
        } else {
            assert(!rc && bus_reads==24);
            mtk_smi_clk_disable(&m);
        }
        assert(!top);
    }
    bus_fault=0;
    for(way_fault=1;way_fault<=8;way_fault++) {
        reads=bus_reads=way_reads=attempts=0;
        assert(mtk_smi_clk_enable(&m)==-EBUSY);
        assert(!top && attempts==(way_fault<=4?1:5));
    }
    struct begonia_mm_hold hold={.status=m};
    for(int count=0;count<=2;count++) for(unsigned id=0;id<32;id++) {
        struct of_phandle_args a={count,{id,0}};
        assert(begonia_mm_get(&a,&hold.hw)==(count==1 && id==3?&hold.hw:ERR_PTR(-ENOENT)));
    }
    assert(begonia_mm_ops.prepare(&hold.hw)==-ENODEV);
    hold.hw.attached=1;
    way_fault=reads=bus_reads=way_reads=0;
    assert(!begonia_mm_ops.prepare(&hold.hw) && reads==6);
    reads=bus_reads=way_reads=0; way_fault=3;
    assert(begonia_mm_ops.prepare(&hold.hw)==-EBUSY);
    reads=bus_reads=way_reads=way_fault=0;fault=1;flip=8;
    assert(begonia_mm_ops.prepare(&hold.hw)==-EHOSTDOWN);
    puts("PASS CCF selector, orphan and MM prepare; TOPAXI, SI0/SI2 and clock unwind");
}
'''
with TemporaryDirectory() as tmp:
    exe = Path(tmp)/'test'
    subprocess.run(['cc','-Wall','-Wextra','-Werror','-fsanitize=undefined','-x','c','-','-o',exe],input=fixture+body+main,text=True,check=True)
    subprocess.run([exe],check=True)
