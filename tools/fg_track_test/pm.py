# SPDX-License-Identifier: GPL-2.0-only
"""Run the actual PM callbacks and transaction helpers on a faulted register bus."""
from pathlib import Path
import subprocess, sys, tempfile

root = Path(sys.argv[1]).resolve() / 'drivers/power/supply'
s = (root / 'begonia_fg_active.c').read_text()
pm = s[s.index('static int __maybe_unused fg_suspend'):s.index('static const struct dev_pm_ops fg_pm')]
gate = s[s.index('if (g->stopped)'):s.index('if (prop == POWER_SUPPLY_PROP_TEMP)')]
pre = r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <pthread.h>
#include <stdatomic.h>
#include "begonia_fg_txn.h"
#define __maybe_unused
#define dev_get_drvdata(d) ((d)->g)
#define mutex_lock(l) assert(!pthread_mutex_lock(l))
#define mutex_unlock(l) assert(!pthread_mutex_unlock(l))
struct bfg { pthread_mutex_t lock; struct bfg_bus bus; bool anchored, stopped, sleeping; };
struct device { struct bfg *g; };
static int nth, fail, writes, on, ctl;
static int rd(void *ctx,unsigned int r,unsigned int *v){
 assert(ctx && (r==BFG_CTL || r==BFG_ON_REG));
 if(++nth==fail)return -EREMOTEIO;
 *v=r==BFG_CTL?ctl:on;return 0;
}
static int upd(void *ctx,unsigned int r,unsigned int mask,unsigned int v){
 assert(ctx && r==BFG_CTL && mask==BFG_CMD && (v==0 || v==BFG_CLEAR));
 writes++;if(++nth==fail)return -EREMOTEIO;
 ctl=v;return 0;
}
static int wait_ack(void *ctx,int high){assert(ctx && !high);return ++nth==fail?-ETIMEDOUT:0;}
static int access_sample(struct bfg *g){
'''
post = r'''
static atomic_bool entered, done;
static void *suspender(void *arg){
 atomic_store(&entered,true);assert(!fg_suspend(arg));atomic_store(&done,true);return NULL;
}
int main(void){
 struct bfg g={.lock=PTHREAD_MUTEX_INITIALIZER,.bus={&g,rd,upd,wait_ack,1,0}};
 struct device d={&g};int cases=0;
 for(int dirty=0;dirty<2;dirty++)for(int i=0;i<=7;i++)for(int state=0;state<8;state++){
  nth=writes=0;fail=i;ctl=dirty?BFG_ACK:0;on=1;
  g.anchored=true;g.sleeping=false;g.bus.dirty=dirty;g.bus.restore_off=1;
  int ret=fg_suspend(&d);cases++;
  int steps=dirty?5:1;
  if(i && i<=steps){assert(ret<0 && !g.anchored && !g.sleeping);continue;}
  assert(!ret && g.sleeping && !g.bus.dirty && access_sample(&g)==-EHOSTDOWN);
  int old=nth;assert(!fg_suspend(&d) && old==nth);
  ctl=state&1?BFG_REQ:0;on=!(state&2);writes=0;
  ret=state&4?fg_restore(&d):fg_resume(&d);
  assert(!writes && g.bus.restore_off==!(state&4));
  if((state&3) || i==steps+1 || i==steps+2){
   assert(ret<0 && g.sleeping && !g.anchored);
   fail=0;ctl=0;on=1;assert(!fg_resume(&d) && !g.anchored && !writes);
  }else assert(!ret && g.anchored==!(state&4));
  assert(!g.sleeping && !access_sample(&g));
 }
 fail=nth=writes=ctl=0;on=1;g.sleeping=false;g.bus.dirty=0;
 pthread_t t;mutex_lock(&g.lock);assert(!pthread_create(&t,NULL,suspender,&d));
 while(!atomic_load(&entered))sched_yield();
 assert(!atomic_load(&done) && !nth);mutex_unlock(&g.lock);
 assert(!pthread_join(t,NULL) && atomic_load(&done) && g.sleeping && nth==1);
 g.stopped=true;assert(!fg_resume(&d) && !fg_suspend(&d) && nth==1 && access_sample(&g)==-ESHUTDOWN);
 assert(!pthread_mutex_destroy(&g.lock));
 printf("PASS %d suspend/restore bus cases, threaded drain and shutdown precedence\n",cases);
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp) / 'test'
    subprocess.run(['gcc','-std=gnu11','-Wall','-Wextra','-Werror','-Wno-unused-function','-pthread','-O2','-fsanitize=address,undefined','-no-pie','-I',root,'-x','c','-','-o',exe],input=pre+gate+'return 0; }\n'+pm+post,text=True,check=True)
    subprocess.run([exe],check=True,timeout=10)
