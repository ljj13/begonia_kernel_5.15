# SPDX-License-Identifier: GPL-2.0-only
"""Compile actual guard with a mocked PSCI and broadcast clock."""
import subprocess, tempfile
from pathlib import Path
s=(Path(__file__).resolve().parents[2]/'kernel/src/drivers/cpuidle/cpuidle-psci.c').read_text()
enter=s[s.index('static int begonia_idle_enter'):s.index('static bool begonia_idle_cell')]
pre='''
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
struct cpuidle_device {int cpu; struct {int disable;} states_usage[2];};
struct cpuidle_driver {int state_count; struct {int flags;} states[2];};
#define CPUIDLE_FLAG_TIMER_STOP 1
#define READ_ONCE(x) (x)
#define __this_cpu_read(x) ((x)[cpu])
#define __this_cpu_write(x,v) ((x)[cpu]=(v))
static bool begonia_retention_failed[8], ready;
static int cpu, wfi, calls, fault;
static int smp_processor_id(void){return cpu;}
static void cpu_do_idle(void){++wfi;}
static bool tick_broadcast_hw_ready(bool strict){assert(strict); return ready;}
static int psci_cpu_suspend_enter(int id){assert(id==1);++calls;return fault;}
'''
post='''
int main(void){
 struct cpuidle_device d={0};struct cpuidle_driver r={0};
 for(cpu=0;cpu<8;cpu++) for(int mask=0;mask<128;mask++){
  d.cpu=(mask&1)?cpu:(cpu+1)%8;d.states_usage[1].disable=mask&2;
  r.state_count=(mask&4)?2:1;r.states[1].flags=!!(mask&8);
  ready=mask&16;begonia_retention_failed[cpu]=mask&32;fault=(mask&64)?-1:0;
  wfi=calls=0;
  assert(begonia_idle_enter(&d,&r,0)==0 && wfi==1);
  assert(begonia_idle_enter(&d,&r,2)==-EINVAL && !calls);
  int ret=begonia_idle_enter(&d,&r,1);
  if((mask&15)!=13)assert(ret==-EINVAL && !calls);
  else if(!ready)assert(ret==-EBUSY && !calls);
  else if(mask&32)assert(!ret && wfi==2 && !calls);
  else if(fault){assert(ret==-EIO && calls==1);assert(!begonia_idle_enter(&d,&r,1) && wfi==2 && calls==1);}
  else assert(ret==1 && calls==1);
 }
}
'''
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'idle'
    subprocess.run(['cc','-std=c11','-Werror','-Wall','-x','c','-','-o',exe],input=(pre+enter+post).encode(),check=True)
    subprocess.run([exe],check=True)
print('PASS 1024 PSCI guard cases: WFI, rejected entry, broadcast, failure quarantine')
