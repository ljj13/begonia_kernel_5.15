# SPDX-License-Identifier: GPL-2.0-only
"""Exercise the production registration routine with 5.15 leaf-first removal rules."""
from pathlib import Path
import subprocess, tempfile
s=(Path(__file__).resolve().parents[2]/'kernel/src/drivers/soc/mediatek/begonia-mfg-chain.c').read_text()
body=s[s.index('struct b57_domain {'):s.index('static int b57_switch')]+s[s.index('static int b57_register'):s.index('static struct regmap *b57_map')]
pre=r'''
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <errno.h>
#define ARRAY_SIZE(a) (sizeof(a)/sizeof(*(a)))
#define B57_ASYNC 5
#define B57_GPU 4
struct generic_pm_domain { const char *name; int (*power_on)(struct generic_pm_domain *); int (*power_off)(struct generic_pm_domain *); int id, children, has_parent; };
struct genpd_onecell_data {struct generic_pm_domain **domains;unsigned num_domains;};
struct b57_hw {int dummy;};struct mutex {int dummy;};struct device_node {int dummy;};
static int b57_on(struct generic_pm_domain *d){return d->id;}
static int b57_off(struct generic_pm_domain *d){return -d->id;}
static int fail,live,edges;
static int pm_genpd_init(struct generic_pm_domain *d,void *gov,bool off){
 assert(!gov && off && d->power_on==b57_on && d->power_off==b57_off);
 if(live==fail)return -ENOMEM;
 d->id=live++;return 0;
}
static int pm_genpd_add_subdomain(struct generic_pm_domain *p,struct generic_pm_domain *d){
 assert(live==6 && d->id<5 && p->id==(d->id==4?5:4) && !d->has_parent);
 if(6+edges==fail)return -ENOMEM;
 edges++;p->children++;d->has_parent=1;return 0;
}
static int pm_genpd_remove_subdomain(struct generic_pm_domain *p,struct generic_pm_domain *d){
 assert(!d->children && d->has_parent && p->children>0 && p->id==(d->id==4?5:4));
 edges--;p->children--;d->has_parent=0;return 0;
}
static int pm_genpd_remove(struct generic_pm_domain *d){
 assert(!edges && !d->has_parent && !d->children && d->id==live-1);live--;return 0;
}
static int of_genpd_add_provider_onecell(struct device_node *np,struct genpd_onecell_data *a){
 assert(np && edges==5 && a->num_domains==6 && a->domains[4]->children==4 && a->domains[5]->children==1);
 return fail==11?-ENOMEM:0;
}
'''
post=r'''
int main(void){
 struct device_node np={0};
 for(fail=0;fail<13;fail++){
  struct b57_chain c={0};int rc=b57_register(&c,&np);
  if(fail<12)assert(rc==-ENOMEM && live==0 && edges==0);
  else assert(rc==0 && live==6 && edges==5);
 }
}
'''
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'test'
    subprocess.run(['cc','-Wall','-Werror','-std=c11','-x','c','-','-o',exe],input=(pre+body+post).encode(),check=True)
    subprocess.run([exe],check=True)
print('PASS 6 domain + 5 link + 1 provider failures, leaf-first unwind, publication')
