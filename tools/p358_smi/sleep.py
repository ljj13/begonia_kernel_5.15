#!/usr/bin/env python3
"""Replay 5.15 force PM and native SMI callbacks. Pass a complete common tree."""
from pathlib import Path
import subprocess, sys, tempfile

root = Path(sys.argv[1])
smi = (root/'drivers/memory/mtk-smi.c').read_text()
rpm = (root/'drivers/base/power/runtime.c').read_text()
dpm = (root/'drivers/base/power/main.c').read_text()

def extract(source, signature):
    start = source.index(signature)
    return source[start:source.index('\n}', start)+2]+'\n'

# Reject changes to the outer ordering rather than silently simulating old DPM.
early = extract(dpm, 'static void __device_resume_early(')
order = ['dpm_wait_for_superior(', 'dpm_run_callback(', 'pm_runtime_enable(dev);',
         'complete_all(&dev->power.completion);']
assert [early.index(x) for x in order] == sorted(early.index(x) for x in order)
assert 'dpm_wait_for_suppliers(dev, async)' in extract(dpm, 'static bool dpm_wait_for_superior(')
assert '__pm_runtime_disable(dev, false)' in extract(dpm, 'static int __device_suspend_late(')
assert smi.count('SET_LATE_SYSTEM_SLEEP_PM_OPS(pm_runtime_force_suspend,') == 2

pre = r'''
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#define CONFIG_BEGONIA_DISPLAY_DT_NATIVE 1
#define __maybe_unused
#define BIT(n) (1u<<(n))
#define GENMASK(h,l) ((BIT((h)+1)-1)&~(BIT(l)-1))
#define MTK_SMI_GEN2 2
#define writel(v,p) abort()
#define dev_err(...) ((void)0)
#define atomic_read(p) (*(p))
#define RPM_ACTIVE 1
#define RPM_SUSPENDED 0
#define RPM_GET_CALLBACK(d,n) ((d)->n)
#define pm_runtime_disable(d) (++(d)->depth)
#define pm_runtime_enable(d) do {assert((d)->depth>0); --(d)->depth;} while(0)
#define pm_runtime_status_suspended(d) (!(d)->status)
#define pm_runtime_set_suspended(d) ((d)->status=RPM_SUSPENDED)
#define __update_runtime_status(d,v) ((d)->status=(v))
#define pm_runtime_mark_last_busy(d) (++(d)->busy)
#define pm_runtime_enabled(d) (!(d)->depth)
#define pm_runtime_active(d) ((d)->depth || (d)->status==RPM_ACTIVE)
#define dev_get_drvdata(d) ((d)->data)
#define mutex_lock(p) assert(!(*(p))++)
#define mutex_unlock(p) assert((*(p))--==1)
typedef unsigned u32;
struct device {
 struct {int usage_count,child_count,ignore_children,needs_force_resume;} power;
 int status,depth,busy;
 void *data;
 int (*runtime_suspend)(struct device *),(*runtime_resume)(struct device *);
};
struct plat {unsigned gen,bus_sel;};
struct mtk_smi {struct device *dev; char *base,*mm_spm,*mm_infra; struct plat *plat; int held;};
struct mtk_smi_larb_gen {void (*config_port)(struct device *);};
static const struct mtk_smi_larb_gen mtk_smi_larb_mt6785={0};
struct mtk_smi_larb {struct mtk_smi smi; struct device *smi_common_dev; bool managed_common; int bind_lock; const struct mtk_smi_larb_gen *larb_gen;};
static struct device sup,con;
static struct mtk_smi common;
static struct mtk_smi_larb l;
static struct plat plat={2,0};
static char base[4096];
static int reads,ports,fail,live;
static int mtk_smi_clk_enable(struct mtk_smi *m){
 assert(!m->held && m->dev->status==RPM_ACTIVE && m->dev->depth==2);
 if((fail==1 && m==&common)||(fail==2 && m==&l.smi))return -EIO;
 m->held=1;return 0;
}
static void mtk_smi_clk_disable(struct mtk_smi *m){assert(m->held);m->held=0;}
static int mt6785_smi_live(struct mtk_smi *m){
 assert(m==&common && common.held && l.smi.held && !sup.depth && l.bind_lock);
 live++;return fail==3?-EIO:0;
}
static u32 readl(char *p){
 assert(p==base+0x3c0 && common.held);
 if(l.smi.held)assert(live && l.bind_lock && !sup.depth);
 reads++;return fail==reads+3?0xdf:0;
}
static int mt6785_restore_ports(struct mtk_smi_larb *m){
 assert(m==&l && l.bind_lock && reads==2 && common.held && l.smi.held);
 ports++;return fail==6?-EAGAIN:0;
}
'''
body = ''.join(extract(rpm,x) for x in ['bool pm_runtime_need_not_resume(',
    'int pm_runtime_force_suspend(', 'int pm_runtime_force_resume('])
body += ''.join(extract(smi,x) for x in ['static int mt6785_common_clamp(',
    'static int mt6785_supplier_live(']+['static int __maybe_unused mtk_smi_'+n+'('
    for n in ('common_suspend','common_resume','larb_suspend','larb_resume')])
main = r'''
static void setup(int inuse){
 reads=live=ports=0;
 sup=(struct device){.power.usage_count=1+inuse,.status=1,.data=&common,
  .runtime_suspend=mtk_smi_common_suspend,.runtime_resume=mtk_smi_common_resume};
 con=(struct device){.power.usage_count=1+inuse,.status=1,.data=&l,
  .runtime_suspend=mtk_smi_larb_suspend,.runtime_resume=mtk_smi_larb_resume};
 common=(struct mtk_smi){&sup,base,base,base,&plat,1};
 l=(struct mtk_smi_larb){{&con,NULL,base,base,NULL,1},&sup,true,0,&mtk_smi_larb_mt6785};
}
static void late(struct device *d){
 pm_runtime_disable(d);assert(!pm_runtime_force_suspend(d));
 assert(d->depth==2 && !d->status);
}
static int early(struct device *d){
 int rc=pm_runtime_force_resume(d);assert(d->depth==1 && !d->power.needs_force_resume);
 pm_runtime_enable(d);return rc;
}
int main(void){
 for(fail=0;fail<=6;fail++){
  setup(1);late(&con);late(&sup);assert(!common.held && !l.smi.held);
  int a=early(&sup),b=early(&con);
  assert(a==(fail==1?-EIO:fail==4?-EBUSY:0));
  assert(b==(a?-EHOSTDOWN:fail==2||fail==3?-EIO:fail==5?-EBUSY:fail==6?-EAGAIN:0));
  assert(!l.bind_lock && !sup.depth && !con.depth);
  assert(common.held==!a && sup.status==!a && sup.busy==!a);
  assert(l.smi.held==!b && con.status==!b && con.busy==!b);
  assert(reads==(fail==1?0:fail>=2 && fail<=4?1:2));
  assert(ports==(fail==0 || fail==6));
 }
 fail=0;setup(1);
 for(int cycle=1;cycle<=2;cycle++){
  reads=ports=live=0;late(&con);late(&sup);
  assert(!early(&sup) && !early(&con));
  assert(reads==2 && ports==1 && live==1 && common.held && l.smi.held);
  assert(sup.busy==cycle && con.busy==cycle && !con.depth && !sup.depth);
 }
 setup(0);late(&con);late(&sup);
 assert(!early(&sup) && !early(&con) && !reads && !ports && !sup.status && !con.status);
 setup(1);late(&con);late(&sup);
 assert(!pm_runtime_force_resume(&sup) && sup.depth==1 && sup.status);
 assert(early(&con)==-EHOSTDOWN && !ports && !live && reads==1 && !l.smi.held);
 pm_runtime_enable(&sup);
 setup(1);late(&con);late(&sup);assert(early(&con)==-EHOSTDOWN && !ports && !reads);
 assert(!early(&sup) && reads==1);
 puts("PASS 5.15 force PM: active, six errors, repeated sleep, idle deferral, before completion, reversed order");
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe=Path(tmp)/'sleep'
    subprocess.run(['cc','-Wall','-Wextra','-Werror','-fsanitize=undefined','-x','c','-','-o',exe],input=pre+body+main,text=True,check=True)
    subprocess.run([exe],check=True)
