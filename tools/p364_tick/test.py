# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess,sys,tempfile
src=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src/kernel/time/tick-broadcast.c'
s=src.read_text();start=s.index('static struct clock_event_device *begonia_armed_bc;');end=s.index('#else',start)
a=s.index('static void tick_broadcast_set_event(');b=s.index('bool tick_broadcast_hw_ready(')
code=r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#define KTIME_MAX INT64_MAX
typedef int64_t ktime_t;
struct clock_event_device { int irq,features,mode; ktime_t next_event; void (*event_handler)(void); } hw,other,localdev;
struct tick_device { struct clock_event_device *evtdev; int mode; } tick_broadcast_device,tick_cpu_device;
static int fail,no_switch,irqoff,tick_broadcast_pending_mask,tick_broadcast_force_mask,tick_broadcast_oneshot_mask;
static void tick_handle_oneshot_broadcast(void){}
#define clockevent_state_oneshot(d) ((d)->mode==1)
#define clockevent_state_shutdown(d) ((d)->mode==0)
#define CLOCK_EVT_STATE_ONESHOT 1
#define TICKDEV_MODE_ONESHOT 1
#define CLOCK_EVT_FEAT_ONESHOT 1
#define CLOCK_EVT_FEAT_HRTIMER 2
#define CLOCK_EVT_FEAT_C3STOP 4
#define CLOCK_EVT_FEAT_DUMMY 8
#define CLOCK_EVT_FEAT_PERCPU 16
#define this_cpu_ptr(x) (x)
#define ktime_get() 100
#define smp_processor_id() 0
#define irqs_disabled() irqoff
#define raw_spin_lock_irqsave(l,f) ((f)=0)
#define raw_spin_unlock_irqrestore(l,f) ((void)(f))
#define cpumask_test_cpu(c,m) ((c)==0&&(m))
#define tick_broadcast_set_affinity(d,c) ((void)(c))
#define cpumask_of(c) (c)
static void clockevents_switch_state(struct clock_event_device*d,int m){if(!no_switch)d->mode=m;}
static int clockevents_program_event(struct clock_event_device*d,ktime_t t,int force){assert(force);d->next_event=t;return fail;}
''' + s[start:end]+s[a:s.index('\n}',a)+2]+'\n'+s[b:s.index('\n}',b)+2]+r'''
int main(void){
 for(int m=0;m<65536;m++){
  hw=(struct clock_event_device){.irq=1,.features=1,.event_handler=tick_handle_oneshot_broadcast};
  localdev=(struct clock_event_device){.features=4,.next_event=300};
  tick_cpu_device=(struct tick_device){&localdev,1};tick_broadcast_device=(struct tick_device){&hw,1};
  fail=m&1?-5:0;no_switch=m&2;irqoff=!(m&4);tick_broadcast_pending_mask=m&8;tick_broadcast_force_mask=m&16;tick_broadcast_oneshot_mask=!(m&32);
  tick_broadcast_set_event(&hw,0,200);
  if(m&64)begonia_disarm();
  if(m&128)hw.next_event++;
  if(m&256){other=hw;tick_broadcast_device.evtdev=&other;}
  if(m&512)localdev.next_event=180;
  if(m&1024)localdev.mode=1;
  if(m&2048)tick_cpu_device.mode=0;
  if(m&4096)tick_broadcast_device.mode=0;
  if(m&8192)tick_broadcast_device.evtdev->features|=2;
  if(m&16384)tick_broadcast_device.evtdev->irq=0;
  if(m&32768)tick_broadcast_device.evtdev->event_handler=NULL;
  assert(tick_broadcast_hw_ready(true)==(m==0));
  if(!m){assert(tick_broadcast_hw_ready(false));fail=-5;tick_broadcast_set_event(&hw,0,200);assert(!tick_broadcast_hw_ready(true));
   fail=0;tick_broadcast_set_event(&hw,0,KTIME_MAX);assert(!begonia_arm_matches(&hw));tick_broadcast_set_event(&hw,0,100);assert(!tick_broadcast_hw_ready(true));}
 }
 puts("PASS 65536 broadcast combinations, failed same-deadline rearm, infinity and expired event");
}
'''
with tempfile.TemporaryDirectory() as d:
 exe=Path(d)/'test';subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-no-pie','-x','c','-','-o',exe],input=code,text=True,check=True);subprocess.run([exe],check=True)
