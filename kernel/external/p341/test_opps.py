#!/usr/bin/env python3
"""Compile the provider's actual bind-time validator with OPP/CCF fault injection."""
from pathlib import Path
import subprocess, tempfile
s=Path(__file__).with_name('bkg_provider.inc').read_text()
body=s[s.index('static unsigned long rates'):s.index('static int bkg_commit(')]
fixture=r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
struct device { int count; };
struct clk { long result[3]; };
struct dev_pm_opp { unsigned long uv; };
static struct dev_pm_opp table[]={{875000},{850000},{612500}};
static unsigned long rates[32];
static int refs, missing=-1, pos;
#define IS_ERR(p) ((intptr_t)(p)<0)
#define PTR_ERR(p) ((intptr_t)(p))
static int dev_pm_opp_get_opp_count(struct device *d){return d->count;}
static struct dev_pm_opp *dev_pm_opp_find_freq_exact(struct device *d,unsigned long hz,bool enabled){
 assert(d && enabled && !refs);
 for(pos=0;pos<3;pos++) if(hz==rates[pos] && pos!=missing){refs++;return &table[pos];}
 return (void *)(intptr_t)-ENOENT;
}
static unsigned long dev_pm_opp_get_voltage(struct dev_pm_opp *o){assert(refs==1);return o->uv;}
static void dev_pm_opp_put(struct dev_pm_opp *o){assert(o==&table[pos] && refs==1);refs--;}
static long clk_round_rate(struct clk *c,unsigned long hz){assert(!refs && hz==rates[pos]);return c->result[pos];}
'''
main=r'''
int main(void){
 struct device d={3};struct clk c={{806000000,600000000,270000000}};
 for(int i=0;i<3;i++)rates[i]=c.result[i];
 #define CHECK(v) do {assert(bkg_validate_opps(&d,&c,3)==(v));assert(!refs);}while(0)
 CHECK(0);d.count=-EAGAIN;CHECK(-EAGAIN);d.count=2;CHECK(-EINVAL);d.count=3;
 for(int i=0;i<3;i++){
  missing=i;CHECK(-ENOENT);missing=-1;
  unsigned long saved=table[i].uv;table[i].uv++;CHECK(-ERANGE);table[i].uv=saved;
  c.result[i]=-EIO;CHECK(-EIO);c.result[i]=rates[i]+1;CHECK(-ERANGE);
  c.result[i]=rates[i]-400;CHECK(-ERANGE);c.result[i]++;CHECK(0);c.result[i]=rates[i];
 }
 table[2].uv=875000;CHECK(-ERANGE);table[2].uv=850000;CHECK(0);
 rates[0]=600000100;c.result[0]=600000000;CHECK(-ERANGE);
 puts("PASS GED index coverage, voltage ordering, rounding aliases and OPP releases");
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe=Path(tmp)/'test'
    subprocess.run(['cc','-Wall','-Wextra','-Werror','-fsanitize=undefined','-x','c','-','-o',exe],input=fixture+body+main,text=True,check=True)
    subprocess.run([exe],check=True)
