# SPDX-License-Identifier: GPL-2.0-only
"""Compile production callbacks, including parent changes and recovery."""
import subprocess, sys, tempfile
from pathlib import Path
root = Path(sys.argv[1]) / 'drivers/cpufreq'
src = (root / 'begonia-dvfs.c').read_text()
impl = src[src.index('struct b43_cluster {'):src.index('static int b43_policy(')]
pre = r'''
#include <errno.h>
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include "begonia-dvfs.h"
#define max(a,b) ((a)>(b)?(a):(b))
#define pr_err(...) ((void)0)
#define cpufreq_for_each_entry(e,t) for ((e)=(t);(e)->frequency;(e)++)
struct clk { unsigned long hz; struct clk *parent; } mux, pll, bridge, cci;
struct regulator { int voltage, vote, enabled; } rail[2];
struct mutex { int held; };
struct cpufreq_policy { void *driver_data; unsigned cpu; };
struct cpufreq_frequency_table { unsigned frequency, driver_data; };
static void *data;
static void *cpufreq_get_driver_data(void) { return data; }
static void mutex_lock(struct mutex *m) { assert(!m->held); m->held=1; }
static void mutex_unlock(struct mutex *m) { assert(m->held); m->held=0; }
static int seq, fail, second, late, syncs;
static bool inject(void) { ++seq; return seq==fail || seq==second; }
static int monitor, samples, drift, stop;
static bool stale(int kind) {
    if(kind==monitor && ++samples==drift){stop=seq;return true;}
    return false;
}
static unsigned long clk_get_rate(struct clk *c) {
    if(c==&cci && stale(1))return c->hz+1;
    return c->parent?c->parent->hz:c->hz;
}
static long clk_round_rate(struct clk *c,unsigned long hz) { assert(c==&pll); return hz; }
static bool clk_is_match(struct clk *a,struct clk *b) { return a==b; }
static struct clk *clk_get_parent(struct clk *c) { return c->parent; }
static void check(void) {
    assert(b43_valid(rail[0].voltage,rail[1].voltage));
    unsigned long hz=clk_get_rate(&mux);
    assert(rail[0].voltage >= (hz>1000000000UL?1000000:hz>500000000UL?800000:600000));
}
static int clk_set_parent(struct clk *c,struct clk *p) {
    bool err=inject(); assert(c==&mux && (p==&bridge || p==&pll));
    if (!err || late) c->parent=p;
    check(); return err?-EIO:0;
}
static int clk_set_rate(struct clk *c,unsigned long hz) {
    bool err=inject(); assert(c==&pll && mux.parent==&bridge);
    if (!err || late) c->hz=hz;
    check(); return err?-EIO:0;
}
static int regulator_is_enabled(struct regulator *r) {
    if(stale(r==&rail[0]?2:3))return -EIO;
    return r->enabled;
}
static int regulator_get_voltage(struct regulator *r) { return r->voltage; }
static int apply(struct regulator *r,int v) {
    bool err=inject();
    if (!err || late) r->voltage=v;
    if (!err) r->vote=v;
    check(); return err?-EIO:0;
}
static int regulator_set_voltage(struct regulator *r,int v,int hi) {
    assert(v==hi); if (r->vote==v) return 0;
    return apply(r,v);
}
static int regulator_sync_voltage(struct regulator *r) { syncs++; return apply(r,r->vote); }
static void usleep_range(int a,int b) { assert(a>=100 && b>=a); }
'''
post = r'''
static struct b43 d;
static struct b43_cluster *c=&d.cl[0];
static struct cpufreq_policy p;
static void init(int start,int voted) {
    memset(&d,0,sizeof(d)); data=&d; p.driver_data=c;
    c->table[0]=(struct cpufreq_frequency_table){2000000,1000000};
    c->table[1]=(struct cpufreq_frequency_table){1000000,800000};
    c->table[2]=(struct cpufreq_frequency_table){500000,600000};
    c->pll=&pll; c->mux=&mux; c->bridge=&bridge; d.cci=&cci;
    mux.parent=&pll; pll.hz=c->table[start].frequency*1000UL;
    cci.hz=d.cci_hz=500000000UL; bridge.hz=c->bridge_hz=900000000UL; c->bridge_uv=800000;
    int v=c->table[start].driver_data;
    for(int i=0;i<2;i++) {
        int uv=i?max(850000,v+100000):v;
        c->vote[i]=voted?uv:0; rail[i]=(struct regulator){uv,c->vote[i],1}; c->rail[i]=&rail[i];
    }
    c->io=(struct b43_io){c,b43_read,b43_write}; seq=fail=second=0;
}
static void verify(int index) {
    check(); assert(!d.lock.held && !c->fault && mux.parent==&pll);
    assert(pll.hz==c->table[index].frequency*1000UL && rail[0].voltage==(int)c->table[index].driver_data);
    for(int i=0;i<2;i++) assert(rail[i].voltage==rail[i].vote && rail[i].vote==c->vote[i]);
}
int main(void) {
    int n=0, faults=0, stuck=0;
    for(int a=0;a<3;a++) for(int b=0;b<3;b++) for(int voted=0;voted<2;voted++) {
        init(a,voted); assert(!b43_target(&p,b)); verify(b); n++;
        int steps=seq;
        for(int i=1;i<=steps;i++) for(late=0;late<2;late++) {
            init(a,voted); fail=i;
            assert(b43_target(&p,b)==-EIO); verify(a); faults++;
            int last=seq;
            for(int j=i+1;j<=last;j++) {
                init(a,voted); fail=i; second=j;
                assert(b43_target(&p,b)==-EIO && c->fault && !d.lock.held);
                int before=seq; assert(b43_target(&p,b)==-EIO && before==seq); stuck++;
            }
        }
    }
    int guards=0;
    for(monitor=1;monitor<=3;monitor++) for(int a=0;a<3;a++) for(int b=0;b<3;b++) {
        init(a,0); samples=drift=0;assert(!b43_target(&p,b));int steps=seq;
        for(int f=0;f<=steps;f++) {
            init(a,0);samples=drift=0;fail=f;assert(b43_target(&p,b)==(f?-EIO:0));
            int total=samples;
            for(drift=2;drift<=total;drift++) {
                init(a,0);samples=0;fail=f;stop=-1;
                assert(b43_target(&p,b)==-EIO && c->fault && !d.lock.held && seq==stop);
                assert(b43_target(&p,b)==-EIO && seq==stop);guards++;
            }
        }
    }
    monitor=0;
    printf("PASS: %d mid-transition and recovery checkpoint failures\n",guards);
    init(2,1); bridge.hz--; assert(b43_target(&p,0)==-EIO && !seq);
    init(2,1); cci.hz--; assert(b43_target(&p,0)==-EIO && !seq);
    for(int i=0;i<2;i++) { init(2,1); rail[i].enabled=0; assert(b43_target(&p,0)==-EIO && !seq); }
    assert(syncs); printf("PASS: %d normal, %d recovered, %d double-fault quarantines, %d vote resyncs, 4 drift/disabled gates\n",n,faults,stuck,syncs);
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / 'test'
    subprocess.run(['gcc','-Wall','-Wextra','-Werror','-Wno-error=sign-compare','-O1','-I',root,'-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-x','c','-','-o',exe], input=pre+impl+post,text=True,check=True)
    subprocess.run([exe],check=True)
