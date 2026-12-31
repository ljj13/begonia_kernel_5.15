#!/usr/bin/env python3
"""Run the E81 polling callbacks with synchronous re-entry checks."""
import subprocess, tempfile
from pathlib import Path
src = (Path(__file__).resolve().parents[2]/'kernel/src/drivers/power/supply/begonia_fg_active.c').read_text()
code = src[src.index('static int fg_interval('):src.index('#endif',src.index('static void fg_cancel_sample('))]
with tempfile.TemporaryDirectory() as d:
    p = Path(d)/'worker.c'
    p.write_text(r'''
#include <stdbool.h>
#include <errno.h>
#include <string.h>
#include <assert.h>
#include <stdio.h>
struct work_struct {int x;};
struct device_node {unsigned val;int count;};
struct bfg {struct work_struct sample; int lock,psy,full,published_soc; unsigned interval_ms;
 struct {unsigned gap_ms;} track; bool stopped,sleeping,anchored;};
static struct bfg g;
static int queued,reads,notify,sample;
#define of_find_property(n,k,l) ((n)->count!=0)
#define of_property_count_u32_elems(n,k) ((n)->count)
#define of_property_read_u32(n,k,v) (assert(!strcmp(k,"xiaomi,car-poll-ms")),*(v)=(n)->val,0)
#define container_of(p,t,m) ((t*)(p))
#define to_delayed_work(p) (p)
#define mutex_lock(p) assert(++*(p)==1)
#define mutex_unlock(p) assert(--*(p)==0)
#define POWER_SUPPLY_PROP_CAPACITY 11
#define msecs_to_jiffies(n) (n)
#define queue_delayed_work(q,p,t) do {assert((p)==&g->sample && (t)==1000 && !queued);queued=1;}while(0)
#define cancel_delayed_work_sync(p) do {assert((p)==&g->sample);queued=0;}while(0)
static int fg_get_locked(struct bfg *b,int prop,int *out){
 assert(b->lock && b->anchored && prop==11);reads++;
 if(sample<0){b->anchored=false;return -ESTALE;} *out=sample;return 0;}
static void power_supply_changed(int psy){assert(!g.lock && psy==1);notify++;}
''' + code + r'''
static void tick(void){assert(queued);queued=0;fg_sample(&g.sample);}
int main(void){
 struct device_node np={0};assert(!fg_interval(&g,&np));np.count=1;np.val=1000;
 assert(fg_interval(&g,&np)==-EINVAL);g.full=1;g.track.gap_ms=2000;
 np.count=2;assert(fg_interval(&g,&np)==-EINVAL);np.count=1;
 np.val=999;assert(fg_interval(&g,&np)==-EINVAL);np.val=1001;assert(fg_interval(&g,&np)==-EINVAL);
 np.val=1000;assert(!fg_interval(&g,&np));g.anchored=true;g.psy=1;queued=1;
 tick();assert(reads==1 && !notify);sample=1;tick();assert(notify==1);
 g.sleeping=true;tick();assert(queued && reads==2);g.sleeping=false;
 sample=-1;tick();assert(!queued && notify==2 && !g.anchored);
 queued=1;g.stopped=true;tick();assert(!queued && reads==3);
 queued=1;fg_cancel_sample(&g);assert(!queued);
 puts("PASS CAR cadence/profile gate, stable/change, sleep, invalidation, shutdown and cancellation");}
''')
    subprocess.run(['cc','-O2','-Wall','-Wextra','-Werror','-fsanitize=undefined',p,'-o',p.with_suffix('')],check=True)
    subprocess.run([p.with_suffix('')],check=True)
