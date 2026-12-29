# SPDX-License-Identifier: GPL-2.0-only
"""Production registration paths with OF, PM and register doubles."""
from pathlib import Path
import subprocess, tempfile
r=Path(__file__).resolve().parents[2]
s=(r/'kernel/src/drivers/soc/mediatek/begonia-mfg-cores.c').read_text()
body=s[s.index('struct b56_provider {'):s.index('static const struct of_device_id')]
pre=r'''
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
#include <stddef.h>
#include <string.h>
typedef unsigned u32;
struct mutex {int locked;};
#define mutex_lock(m) assert(!(m)->locked++)
#define mutex_unlock(m) assert((m)->locked--==1)
#define mutex_init(m) ((m)->locked=0)
#define container_of(ptr,type,field) ((type*)((char*)(ptr)-offsetof(type,field)))
#define pr_err(...) ((void)0)
struct generic_pm_domain {const char *name;int (*power_on)(struct generic_pm_domain*);int (*power_off)(struct generic_pm_domain*);};
struct genpd_onecell_data {struct generic_pm_domain **domains;unsigned num_domains;};
struct device_node {struct device_node *parent;};
struct device {struct device_node *of_node;};struct platform_device {struct device dev;};
struct resource {unsigned start;};struct regmap {int dummy;};
static unsigned mode,live,reads,writes;
static int fail;
static struct generic_pm_domain *stack[4];
#define ARRAY_SIZE(x) (sizeof(x)/sizeof(*(x)))
static int b56_specs[]={0,1,2,3};
#define b56_check(m,s,on) (++reads,fail==10+*(s)?-EIO:0)
#define b56_step(m,s,on) (++writes,fail==22?-ETIMEDOUT:0)
#define of_machine_is_compatible(x) (mode!=1)
#define of_find_property(n,p,l) (strcmp(p,"power-domains")?flag(l):mode==4)
static int flag(int *len){*len=mode==3?4:0;return mode!=2;}
#define of_property_count_u32_elems(n,k) (mode==5?2:1)
#define of_property_read_u32(n,k,v) (*(v)=mode==6?2:1,0)
#define of_device_is_available(n) (mode!=7)
#define of_device_is_compatible(n,k) (mode!=8)
#define of_get_available_child_count(n) (mode==9?2:1)
#define of_address_to_resource(n,i,r) ((r)->start=mode==10?0:0x10006000,0)
#define resource_size(r) (mode==11?0:0x1000)
#define devm_kzalloc(...) (&prov)
#define devm_kcalloc(...) (domains)
#define devm_kasprintf(dev,gfp,s,i) (fail==30+(i)?NULL:"core")
#define syscon_node_to_regmap(n) (&map)
#define IS_ERR(x) (fail==40)
#define PTR_ERR(x) (-EIO)
static struct regmap map;
static int pm_genpd_init(struct generic_pm_domain *pd,void *g,bool off){assert(!g && off);if(fail==(int)live)return -EIO;stack[live++]=pd;return 0;}
static int pm_genpd_remove(struct generic_pm_domain *pd){assert(live && stack[--live]==pd);return 0;}
#define of_genpd_add_provider_onecell(n,data) (fail==20?-EIO:0)
'''
body=body.replace('static int b56_probe(', 'static struct b56_provider prov;static struct b56_domain domains[4];\nstatic int b56_probe(')
post=r'''
int main(void){
 struct device_node p={0},n={&p};struct platform_device dev={{&n}};fail=-1;
 for(mode=1;mode<=11;mode++)assert(b56_probe(&dev)<0 && !live && !reads && !writes);
 mode=0;
 int faults[]={0,1,2,3,10,11,12,13,20,30,31,32,33,40};
 for(unsigned i=0;i<ARRAY_SIZE(faults);i++){
  fail=faults[i];assert(b56_probe(&dev)<0 && !live && !writes);
 }
 fail=-1;assert(!b56_probe(&dev) && live==4 && !writes);
 fail=22;assert(stack[0]->power_on(stack[0])==-ETIMEDOUT);
 fail=-1;for(int i=0;i<4;i++){assert(stack[i]->power_on(stack[i])==-EIO);assert(stack[i]->power_off(stack[i])==-EIO);}
 assert(writes==1 && !prov.lock.locked);
}
'''
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'probe'
    subprocess.run(['cc','-Wall','-Werror','-std=c11','-x','c','-','-o',exe],input=(pre+body+post).encode(),check=True)
    subprocess.run([exe],check=True)
print('PASS 11 OF gates, 14 registration failures with reverse removal, 8 quarantined callbacks')
