#!/usr/bin/env python3
"""Run native/legacy LARB link, probe unwind, supplier guard and port ordering in RAM."""
from pathlib import Path
import sys, subprocess, tempfile
root=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src'
s=(root/'drivers/memory/mtk-smi.c').read_text()
def fn(sig):
    pos=s.index(sig)
    return s[pos:s.index('\n}',pos)+2]+'\n'
pre=r'''
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
#include <stdio.h>
#define CONFIG_BEGONIA_DISPLAY_DT_NATIVE 1
#define __maybe_unused
#define EPROBE_DEFER 517
#define DL_DEV_DRIVER_BOUND 3
#define DL_FLAG_PM_RUNTIME 1
#define DL_FLAG_AUTOREMOVE_CONSUMER 2
#define DL_FLAG_STATELESS 4
#define BIT(n) (1u<<(n))
#define GENMASK(h,l) ((BIT((h)+1)-1)&~(BIT(l)-1))
struct device {struct {int status;} links; int *driver; void *data; int enabled,active;};
struct platform_device {struct device dev;};
struct platform_driver {int driver;};
struct device_link {int flags;};
struct mtk_smi {struct device *dev; char *mm_spm,*mm_infra,*base; int clk_gals0,clk_gals1;};
struct mtk_smi_larb_gen {void (*config_port)(struct device *);};
static const struct mtk_smi_larb_gen mtk_smi_larb_mt6785={0};
struct mtk_smi_larb {struct mtk_smi smi;struct device *smi_common_dev;bool managed_common;int bind_lock;const struct mtk_smi_larb_gen *larb_gen;};
static struct platform_driver mtk_smi_common_driver;
static struct platform_device consumer,supplier;
static struct device_link result;
static struct mtk_smi_larb l;
static struct mtk_smi c;
static char base[4096];
static int lock,busy,deny,refs,deleted,attached,fail,clamp,reads,votes,ports,checks;
#define platform_get_drvdata(p) ((p)->dev.data)
#define platform_set_drvdata(p,d) ((p)->dev.data=(d))
#define dev_get_drvdata(d) ((d)->data)
#define dev_err(...) ((void)0)
#define pm_runtime_enabled(d) ((d)->enabled)
#define pm_runtime_active(d) ((d)->active)
#define pm_runtime_enable(d) ((d)->enabled=1)
#define pm_runtime_disable(d) ((d)->enabled=0)
#define component_add(d,o) (attached?-EIO:0)
#define component_del(d,o) ((void)0)
#define mutex_lock(m) assert(!(*(m))++)
#define mutex_unlock(m) assert((*(m))--==1)
#define mtk_smi_clk_enable(m) (++votes,0)
#define mtk_smi_clk_disable(m) (--votes)
static int device_trylock(struct device *d){assert(!lock && d==&supplier.dev);return lock=!busy;}
static void device_unlock(struct device *d){assert(lock && d==&supplier.dev);lock=0;}
static void put_device(struct device *d){assert(!lock && d==&supplier.dev && refs==1);refs--;}
static struct device_link *device_link_add(struct device *d,struct device *sup,int flags){
 assert(d==&consumer.dev && sup==&supplier.dev && refs==1);
 assert(flags==(lock?3:5));result.flags=flags;return deny?NULL:&result;
}
static void device_link_del(struct device_link *link){assert(link==&result && link->flags==5);deleted++;}
static void device_link_remove(struct device *d,struct device *sup){assert(d==&consumer.dev && sup==&supplier.dev);device_link_del(&result);}
static int mt6785_smi_live(struct mtk_smi *m){assert(m==&c && votes && l.bind_lock);checks++;return fail;}
static unsigned readl(char *p){assert(p==base+0x3c0 && checks==1 && !fail && votes && l.bind_lock);reads++;return clamp;}
static int mt6785_restore_ports(struct mtk_smi_larb *larb){assert(larb==&l && l.bind_lock && reads==1);ports++;return 0;}
'''
probe=fn('static int mtk_smi_larb_probe(')
if 'struct device_link *link = NULL;' not in probe:
    raise SystemExit('probe must not release an uninitialized or managed link')
body=''.join(fn(sig) for sig in ('static int mt6785_link_common(', 'static int mt6785_common_clamp(',
    'static int mt6785_supplier_live(', 'static int mtk_smi_larb_remove(', 'static int __maybe_unused mtk_smi_larb_resume('))
body+=r'''
static int probe(void){
 struct platform_device *pdev=&consumer,*smi_pdev=&supplier;
 struct device *dev=&pdev->dev;
 struct mtk_smi_larb *larb=&l;
 struct device_link *link=NULL;
 int ret;
''' + probe[probe.index('if (!smi_pdev)'):]
main=r'''
static void reset(int native){
 supplier.dev=(struct device){{3},&mtk_smi_common_driver.driver,&c,1,1};
 c=(struct mtk_smi){&supplier.dev,base,base,base,1,1};
 consumer.dev=(struct device){0};l=(struct mtk_smi_larb){.larb_gen=&mtk_smi_larb_mt6785};
 l.smi.dev=&consumer.dev;l.smi.mm_spm=native?base:NULL;
 refs=1;deleted=busy=deny=attached=result.flags=0;
}
static void test(int expected){assert(probe()==expected && !lock && !refs);assert(consumer.dev.enabled==!expected);}
static void resume(int expected,int want_reads){
 reads=checks=ports=votes=0;assert(mtk_smi_larb_resume(&consumer.dev)==expected);
 assert(!l.bind_lock && votes==!expected && ports==!expected && reads==want_reads);
}
int main(void){
 reset(1);busy=1;test(-EPROBE_DEFER);
 reset(1);supplier.dev.links.status=4;test(-EPROBE_DEFER);
 reset(1);supplier.dev.driver=NULL;test(-EPROBE_DEFER);
 reset(1);supplier.dev.data=NULL;test(-ENODEV);
 reset(1);c.dev=&consumer.dev;test(-ENODEV);
 reset(1);c.mm_spm=NULL;test(-ENODEV);
 reset(1);c.mm_infra=NULL;test(-ENODEV);
 reset(1);c.base=NULL;test(-ENODEV);
 reset(1);c.clk_gals0=0;test(-ENODEV);
 reset(1);c.clk_gals1=0;test(-ENODEV);
 reset(1);supplier.dev.enabled=0;test(-ENODEV);
 reset(1);deny=1;test(-ENODEV);
 reset(0);supplier.dev.data=NULL;test(-EPROBE_DEFER);
 reset(0);deny=1;test(-ENODEV);
 for(int n=0;n<2;n++){
  reset(n);attached=1;test(-EIO);assert(deleted==!n && !consumer.dev.data);
  reset(n);test(0);assert(result.flags==(n?3:5) && l.managed_common==n);
  assert(!mtk_smi_larb_remove(&consumer) && deleted==!n && !consumer.dev.enabled);
 }
 reset(1);test(0);supplier.dev.active=0;resume(-EHOSTDOWN,0);supplier.dev.active=1;
 supplier.dev.enabled=0;resume(-EHOSTDOWN,0);supplier.dev.enabled=1;
 supplier.dev.data=NULL;resume(-ENODEV,0);supplier.dev.data=&c;
 l.managed_common=false;resume(-ENODEV,0);l.managed_common=true;
 fail=-EIO;resume(-EIO,0);fail=0;
 for(clamp=0;clamp<256;clamp++)resume((clamp&0xdf)?-EBUSY:0,1);
 puts("PASS managed vs stateless link cleanup, supplier failures, all 256 CLAMP bytes before ports");
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe=Path(tmp)/'supplier'
    subprocess.run(['cc','-Wall','-Wextra','-Werror','-fsanitize=undefined','-x','c','-','-o',exe],input=pre+body+main,text=True,check=True)
    subprocess.run([exe],check=True)
