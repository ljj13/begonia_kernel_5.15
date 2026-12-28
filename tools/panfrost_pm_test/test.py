# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess,sys,tempfile
root=Path(sys.argv[1]).resolve()/'drivers/gpu/drm/panfrost'
df=(root/'panfrost_devfreq.c').read_text()
dev=(root/'panfrost_device.c').read_text()
code=df[df.index('static int panfrost_devfreq_target('):df.index('static void panfrost_devfreq_reset(')]+df[df.index('int panfrost_opp_freeze('):df.index('void panfrost_devfreq_resume(')]+dev[dev.index('int panfrost_device_resume('):].split('#endif')[0]
pre=r'''
#include <stdio.h>
#include <stdint.h>
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
typedef uint32_t u32;
struct devfreq {int lock,count;unsigned long previous_freq;};
struct panfrost_devfreq {struct devfreq *devfreq;int lock;bool opp_frozen;};
struct device {void *data;};
struct platform_device {void *data;};
struct dev_pm_opp {int refs;};
struct panfrost_device;
struct comp {int (*set_opp)(struct panfrost_device *,struct dev_pm_opp *,bool);};
struct panfrost_device {struct panfrost_devfreq pfdevfreq;struct device *dev;struct comp *comp;};
static struct dev_pm_opp opp;
static int mask,reset,off,writes,errors;
static struct platform_device pd;
#define to_platform_device(x) (pd.data=(x)->data,&pd)
#define platform_get_drvdata(x) ((x)->data)
#define dev_get_drvdata(x) ((x)->data)
#define dev_err(...) errors++
#define mutex_lock(l) do {assert(!*(l));*(l)=1;} while(0)
#define mutex_unlock(l) do {assert(*(l));*(l)=0;} while(0)
#define spin_lock_irqsave(l,f) do {f=1;mutex_lock(l);} while(0)
#define spin_unlock_irqrestore(l,f) do {assert(f);mutex_unlock(l);} while(0)
#define devfreq_recommended_opp(...) (assert(0),(struct dev_pm_opp *)NULL)
#define dev_pm_opp_set_rate(...) (assert(0),0)
#define IS_ERR(x) (!(x))
#define PTR_ERR(x) (-ENOENT)
#define panfrost_job_is_idle(p) (!(mask&1))
#define panfrost_gpu_power_off(p) off++
#define panfrost_gpu_soft_reset(p) (assert(writes==1 && !opp.refs),reset++,(mask&32)?-ETIMEDOUT:0)
#define panfrost_mmu_reset(p) assert(reset && !(mask&96))
#define panfrost_job_enable_interrupts(p) assert(reset && !(mask&96))
static int panfrost_mt6785_cores(struct panfrost_device *p,bool on){
 assert(p->pfdevfreq.opp_frozen);
 if(!on){off++;return mask&128?-ETIMEDOUT:0;}
 return mask&64?-ERANGE:0;
}
#define panfrost_device_reset(p) do {assert(writes==1 && !opp.refs);reset++;} while(0)
#define panfrost_devfreq_reset(p) assert((p)->lock)
#define panfrost_devfreq_suspend(p) assert(0)
#define panfrost_devfreq_resume(p) assert(0)
static int devfreq_suspend_device(struct devfreq *d){assert(!d->lock);d->count++;return mask&2?-EAGAIN:0;}
static int devfreq_resume_device(struct devfreq *d){assert(!d->lock && d->count>0);d->count--;return mask&16?-EIO:0;}
static struct dev_pm_opp *dev_pm_opp_find_freq_exact(struct device *d,unsigned long f,bool enabled){assert(d && f==270000000 && enabled);if(mask&4)return NULL;opp.refs++;return &opp;}
static void dev_pm_opp_put(struct dev_pm_opp *o){assert(o->refs==1);o->refs--;}
static int apply(struct panfrost_device *p,struct dev_pm_opp *o,bool handoff){assert(o->refs==1 && p->pfdevfreq.devfreq->lock && !handoff);writes++;return mask&8?-ESTALE:0;}
'''
post=r'''
int main(void){
 for(int depth=0;depth<3;depth++)for(mask=0;mask<256;mask++){
  struct devfreq d={0,depth,270000000};struct device dev={0};struct comp c={apply};
  struct panfrost_device p={{&d,0,false},&dev,&c};dev.data=&p;
  reset=off=writes=errors=0;unsigned long hz=270000000;
  int ret=panfrost_device_suspend(&dev);
  if(mask&3){assert(ret==((mask&1)?-EBUSY:-EAGAIN));assert(!off && d.count==depth && !p.pfdevfreq.opp_frozen);continue;}
  if(mask&128){int failed=!!(mask&80);assert(ret==(failed?-EIO:-EAGAIN) && d.count==depth+failed && p.pfdevfreq.opp_frozen==failed);continue;}
  assert(!ret && off==1 && d.count==depth+1 && p.pfdevfreq.opp_frozen);
  assert(panfrost_devfreq_target(&dev,&hz,0)==-EHOSTDOWN && !writes);
  ret=panfrost_device_resume(&dev);
  assert(ret==((mask&4)?-ENOENT:(mask&8)?-ESTALE:(mask&32)?-ETIMEDOUT:(mask&64)?-ERANGE:(mask&16)?-EIO:0));
  assert(!opp.refs && !d.lock && !p.pfdevfreq.lock && reset==!(mask&12));
  assert(d.count==depth+!!ret && p.pfdevfreq.opp_frozen==!!ret && off==1+(ret==-EIO || ret==-ERANGE));
  if(ret){int old=mask;mask=0;writes=0;assert(!panfrost_device_resume(&dev));assert(d.count==depth && !p.pfdevfreq.opp_frozen);mask=old;}
 }
 puts("PASS 768 PM fault/depth combinations, frozen target rejection, retry, count balance and reset order (mock governor)");
}
'''
with tempfile.TemporaryDirectory() as t:
    exe=Path(t)/'pm'
    subprocess.run(['gcc','-O2','-Wall','-Wextra','-Werror','-Wno-unused-parameter','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-x','c','-','-o',exe],input=pre+code+post,text=True,check=True)
    subprocess.run([exe],check=True)
    gpu=(root/'panfrost_gpu.c').read_text()
    core=gpu[gpu.index('static int mt6785_core_step('):gpu.index('void panfrost_gpu_power_on(')]
    mock=r'''
#include <stdint.h>
#include <stdbool.h>
#include <errno.h>
#include <assert.h>
#include <stdio.h>
typedef uint32_t u32;
typedef uint64_t u64;
#define U32_MAX UINT32_MAX
enum { L2_READY_LO,SHADER_READY_LO,TILER_READY_LO,L2_PWRTRANS_LO,SHADER_PWRTRANS_LO,TILER_PWRTRANS_LO,L2_PWRON_LO,SHADER_PWRON_LO,TILER_PWRON_LO,L2_PWROFF_LO,SHADER_PWROFF_LO,TILER_PWROFF_LO };
struct panfrost_device {u32 *iomem;struct {u64 l2_present,shader_present,tiler_present;} features;};
static int seq,fail;
#define panfrost_gpu_init_quirks(p) ((void)0)
#define readl(a) (*(a))
#define readl_poll_timeout(a,v,cond,d,t) ({int ret=-ETIMEDOUT;for(int retry=0;retry<4;retry++){v=readl(a);if(cond){ret=0;break;}}ret;})
static void gpu_write(struct panfrost_device *p,u32 r,u32 m){
 u32 i=r%3;assert(m==(i==1?15U:1U));seq=seq*10+i+1;
 if(fail!=1+(int)i)p->iomem[i]=r>=9?0:m;
 if(fail==4+(int)i)p->iomem[i+3]=m;
}
int main(void);
'''
    main=r'''
int main(void){
 for(int on=0;on<2;on++)for(fail=0;fail<=6;fail++){
  u32 regs[6]={!on,on?0:15,!on};struct panfrost_device p={regs,{1,15,1}};seq=0;
  int ret=panfrost_mt6785_cores(&p,on);assert(ret==(fail?-ETIMEDOUT:0));
  int i=fail?(fail-1)%3:-1;
  assert(seq==(on?(i==0?1:i==1?12:123):(i==1?2:i==2?23:231)));
 }
 u32 regs[6]={0};struct panfrost_device p={regs,{1,15,1}};seq=0;regs[3]=1;
 assert(panfrost_mt6785_cores(&p,true)==-ETIMEDOUT && !seq);
 regs[3]=0;regs[0]=2;assert(panfrost_mt6785_cores(&p,true)==-EIO && !seq);
 p.features.shader_present=1ULL<<32;assert(panfrost_mt6785_cores(&p,true)==-ERANGE && !seq);
 puts("PASS on/off order, 12 READY and PWRTRANS faults, busy, invalid READY and high mask");
}
'''
    subprocess.run(['gcc','-O2','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-x','c','-','-o',exe],input=mock+core+main,text=True,check=True)
    subprocess.run([exe],check=True)
