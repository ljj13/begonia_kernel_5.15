#!/usr/bin/env python3
"""Run the real LARB get path with an active PM user and no resume callback."""
from pathlib import Path
import subprocess, tempfile, sys
root = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src'
s = (root/'drivers/memory/mtk-smi.c').read_text()
def fn(sig):
    start=s.index(sig)
    return s[start:s.index('\n}',start)+2]+'\n'
pre=r'''
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <stdint.h>
#define __iomem
#define BIT(n) (1u<<(n))
#define GENMASK(h,l) ((BIT((h)+1)-1)&~(BIT(l)-1))
typedef uint32_t u32;
struct mtk_smi {void *mm_spm,*mm_infra; int clk_apb,clk_smi,clk_gals0,clk_gals1;};
struct mtk_smi_larb {struct mtk_smi smi;int bind_lock; void *mmu,*bank;};
struct device {int of_node;struct mtk_smi_larb *data;};
static unsigned char spm[4096],infra[4096];
static int votes,err,puts_n,reads,checks,fail;
static int pm_runtime_resume_and_get(struct device *d){assert(d && votes==1);if(err)return err;votes++;return 0;}
static void pm_runtime_put_sync(struct device *d){assert(d && votes==2 && (!d->data || !d->data->bind_lock));puts_n++;votes--;}
#define dev_get_drvdata(d) ((d)->data)
#define mutex_lock(p) do {assert(!*(p));*(p)=1;}while(0)
#define mutex_unlock(p) do {assert(*(p));*(p)=0;}while(0)
static inline int mt6785_supplier_live(struct mtk_smi_larb *l){assert(l->bind_lock && checks==2);return fail==5?-EBUSY:0;}
static inline int of_device_is_compatible(int n,const char *s){
    return ((n&1) && !strcmp(s,"mediatek,mt6785-smi-larb")) ||
           ((n&2) && !strcmp(s,"mediatek,smi_larb0"));
}
static inline u32 readl(void *p){
    assert(votes==2 && !checks);reads++;
    if(p==spm+0x160 || p==spm+0x164)return fail==1?0:8;
    if(p==spm+0x30c)return 13;
    if(p==infra+0x200)return BIT(6);
    if(p==infra+0x234)return fail==2 && reads==22?0:BIT(5);
    if(p==infra+0x2d0 && fail==6 && reads==20)return BIT(0);
    assert(p==infra+0x228 || p==infra+0x258 || p==infra+0x2ec ||
           p==infra+0x220 || p==infra+0x250 || p==infra+0x2d0);return 0;
}
static inline int __clk_is_enabled(int n){assert(votes==2 && reads==22);checks++;return fail!=n;}
'''
main=r'''
int main(void){
    struct mtk_smi_larb l={{spm,infra,3,4,0,0},0,spm,infra};
    struct device d={3,&l};
    votes=1;err=-EAGAIN;
    assert(mtk_smi_larb_get(&d)==err && !puts_n && votes==1 && !reads);err=0;
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
    for(fail=1;fail<=6;fail++){
        reads=checks=puts_n=0;
        assert(mtk_smi_larb_get(&d)==(fail==1?-EHOSTDOWN:fail==2||fail>=5?-EBUSY:-EIO));
        assert(puts_n==1 && votes==1 && checks==(fail<3||fail==6?0:fail==3?1:2));
    }
    fail=reads=checks=puts_n=0;
    for(int i=0;i<4;i++){
        d.data=i==0?NULL:&l;
        l.smi.mm_spm=i==1?NULL:spm;
        l.mmu=i==2?NULL:spm;
        l.bank=i==3?NULL:infra;
        assert(mtk_smi_larb_get(&d)==-ENODEV && puts_n==i+1 && votes==1);
        assert(!reads && !checks && !l.bind_lock);
    }
    l.bank=infra;puts_n=0;
    assert(!mtk_smi_larb_get(&d) && votes==2 && reads==22 && checks==2 && !l.bind_lock);
    mtk_smi_larb_put(&d);
#else
    assert(!mtk_smi_larb_get(&d) && votes==2 && !reads && !checks);
    mtk_smi_larb_put(&d);
#endif
    for(d.of_node=0;d.of_node<3;d.of_node++){
        reads=checks=puts_n=0;fail=1;
        assert(!mtk_smi_larb_get(&d) && votes==2 && !reads && !checks && !puts_n);
        mtk_smi_larb_put(&d);assert(votes==1 && puts_n==1);
    }
    puts("PASS active LARB PM balance");
}
'''
body=fn('int mtk_smi_larb_get(')+fn('void mtk_smi_larb_put(')
if 'static int mt6785_smi_live(' in s:
    body=fn('static int mt6785_mm_ready(')+fn('static int mt6785_smi_live(')+body
with tempfile.TemporaryDirectory() as tmp:
    for flag in ['-DCONFIG_BEGONIA_DISPLAY_DT_NATIVE','-UCONFIG_BEGONIA_DISPLAY_DT_NATIVE']:
        exe=Path(tmp)/'active'
        subprocess.run(['cc','-Wall','-Wextra','-Werror','-Wno-unused-function',flag,'-fsanitize=undefined','-x','c','-','-o',exe],input=pre+body+main,text=True,check=True)
        subprocess.run([exe],check=True)
