# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess, sys, tempfile
src=(Path(sys.argv[1])/'drivers/gpu/drm/mediatek/mtk_dsi.c').read_text()
code=src[src.index('static void mtk_dsi_irq_data_set('):src.index('static bool mtk_dsi_strict(')]
pre=r'''
#include <stdint.h>
#include <stdbool.h>
#include <assert.h>
#include <errno.h>
#include <stdio.h>
typedef uint32_t u32;
typedef int s32,irqreturn_t;
#define BIT(x) (1U<<(x))
#define IRQ_HANDLED 1
#define atomic_or(v,p) (*(p)|=(v))
#define atomic_andnot(v,p) (*(p)&=~(v))
#define atomic_read(p) (*(p))
#define msecs_to_jiffies(x) (x)
#define wait_event_interruptible_timeout(q,c,t) ((c)?(int)(t):0)
#define DRM_WARN(...) ((void)0)
#define mtk_dsi_enable(d) ((void)0)
#define mtk_dsi_reset_engine(d) resets++
#define DSI_BUSY BIT(31)
enum {DSI_INTSTA,DSI_INTEN,DSI_RACK,RACK=1,LPRX_RD_RDY_INT_FLAG=1,CMD_DONE_INT_FLAG=2,VM_DONE_INT_FLAG=4};
struct mtk_dsi {u32 regs[3],irq_data;bool strict_irq;};
static int resets,acks,busy,wakes,delays;
#define wake_up_interruptible(q) wakes++
#define udelay(t) do {assert((t)==1);delays++;}while(0)
static u32 readl(u32 *p){return *p;}
static void writel(u32 v,u32 *p){*p=v;}
static void mtk_dsi_mask(struct mtk_dsi *d,int r,u32 mask,u32 v){
 if(r==DSI_RACK){assert(++acks<=101);if(acks>busy)d->regs[0]&=~DSI_BUSY;}
 d->regs[r]=(d->regs[r]&~mask)|(v&mask);
}
'''
post=r'''
int main(void){
 struct mtk_dsi d={0};
 for(int strict=0;strict<2;strict++)for(u32 seen=0;seen<8;seen++)for(u32 need=1;need<8;need++){
  d.strict_irq=strict;d.irq_data=seen;
  assert(mtk_dsi_irq_ready(&d,need)==(strict?(seen&need)==need:!!(seen&need)));
 }
 for(busy=0;busy<=100;busy++)for(u32 flag=1;flag<8;flag++){
  d=(struct mtk_dsi){.strict_irq=true,.regs={flag|DSI_BUSY,7,0}};
  acks=wakes=delays=resets=0;assert(mtk_dsi_irq(2,&d)==IRQ_HANDLED && wakes==1);
  if(busy<100){assert(acks==busy+1 && delays==busy && d.regs[1]==7 && d.irq_data==flag);
   assert(mtk_dsi_wait_for_irq_done(&d,flag,500)==500);
  }else{
   assert(acks==100 && delays==99 && !d.regs[1]);mtk_dsi_irq_data_clear(&d,7);
   assert(mtk_dsi_wait_for_irq_done(&d,flag,500)==-EIO && !resets);
  }
 }
 for(int first=1;first<=2;first++){
  busy=acks=0;d=(struct mtk_dsi){.strict_irq=true,.regs={first,7,0}};
  mtk_dsi_irq(1,&d);assert(!mtk_dsi_irq_ready(&d,3));d.regs[0]=3-first;
  mtk_dsi_irq(1,&d);assert(mtk_dsi_irq_ready(&d,3));
 }
 puts("PASS 112 completion predicates, 707 RACK cases, split RX/CMD orders and sticky fault (mock MMIO)");
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe=Path(tmp)/'irq'
    subprocess.run(['gcc','-Wall','-Wextra','-Werror','-Wno-unused-parameter','-O2','-fsanitize=address,undefined','-no-pie','-x','c','-','-o',exe],input=pre+code+post,text=True,check=True)
    subprocess.run([exe],check=True)
