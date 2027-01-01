#!/usr/bin/env python3
"""Exercise generated Kbase PM call sites up to their first hardware action."""
import sys, subprocess, tempfile
from pathlib import Path
s=(Path(sys.argv[1])/'backend/gpu/mali_kbase_pm_driver.c').read_text()
on=s[s.index('int kbase_pm_clock_on('):s.index('KBASE_EXPORT_TEST_API(kbase_pm_clock_on);')]
init=s[s.index('int kbase_pm_init_hw('):]
tail=init[init.index('exit:'):init.index('if (!kbdev->pm.backend.protected_entry_transition_override)')]
init=init[:init.index('/* Ensure interrupts are off')]+'resets++; err=reset_error; goto exit;\n'+tail+'return err;\n}\n'
on=on[:on.index('mutex_lock(&kbdev->mmu_hw_mutex)')]+'restores++; return 0;\n}\n'
fixture=r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
struct kbase_device {
 struct {struct {int gpu_powered,begonia_init_error; int (*callback_power_on)(struct kbase_device *);void (*callback_power_resume)(struct kbase_device *);} backend;} pm;
 bool poweroff_pending;
};
#define KBASE_DEBUG_ASSERT assert
#define lockdep_assert_held(x) ((void)0)
#define KBASE_KTRACE_ADD(...) ((void)0)
#define spin_lock_irqsave(l,f) ((f)=0)
#define spin_unlock_irqrestore(l,f) ((void)(f))
#define PM_ENABLE_IRQS 1
static int calls,result,resets,restores,reset_error;
static int irqs;
static void kbase_pm_enable_interrupts(struct kbase_device *d){assert(d->pm.backend.gpu_powered);irqs++;}
static int callback(struct kbase_device *d){assert(!d->pm.backend.gpu_powered);calls++;return result;}
'''
main=r'''
int main(void){
 int codes[]={-ETIMEDOUT,-EBUSY,-ENODEV,-EIO,0,1,2};
 for(unsigned i=0;i<sizeof(codes)/sizeof(*codes);i++){
  struct kbase_device d={0}; d.pm.backend.callback_power_on=callback;
  calls=resets=restores=0;result=codes[i];int expected=result>1?-EPROTO:result<0?result:0;
  assert(kbase_pm_init_hw(&d,0)==expected && calls==1);
  assert(d.pm.backend.gpu_powered==!expected);
  resets=0;d.pm.backend.gpu_powered=0;
  assert(kbase_pm_clock_on(&d,0)==expected && calls==2);
  assert(d.pm.backend.gpu_powered==!expected && restores==!expected && resets==(result==1));
 }
 struct kbase_device d={0};d.pm.backend.callback_power_on=callback;
 reset_error=-ETIMEDOUT;result=1;restores=0;
 assert(kbase_pm_clock_on(&d,0)==-ETIMEDOUT && !restores);
  int before=calls, attempts=resets;
  d.poweroff_pending=true;
  assert(kbase_pm_clock_on(&d,0)==-ETIMEDOUT && !irqs && d.poweroff_pending);
  assert(kbase_pm_clock_on(&d,1)==-ETIMEDOUT && !restores);
  assert(before==calls && attempts==resets && d.pm.backend.gpu_powered);
  struct kbase_device other={0}; other.pm.backend.callback_power_on=callback;
  reset_error=0;
  assert(!kbase_pm_clock_on(&other,0) && restores==1);
  assert(kbase_pm_clock_on(&d,0)==-ETIMEDOUT);
  assert(!kbase_pm_init_hw(&d,0) && !d.pm.backend.begonia_init_error);
  assert(!kbase_pm_clock_on(&d,0) && irqs==1 && !d.poweroff_pending);
  puts("PASS Kbase power-on errors, failed reset fast path, per-device isolation and explicit reinit");
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe=Path(tmp)/'check'
    subprocess.run(['cc','-Wall','-Werror','-Wno-unused-variable','-fsanitize=undefined','-x','c','-','-o',exe],input=fixture+init+on+main,text=True,check=True)
    subprocess.run([exe],check=True)
