# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess,tempfile,sys
root=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src'
s=(root/'drivers/memory/mtk-smi.c').read_text()
body=s[s.index('static int mt6785_restore_ports'):s.index('static int mtk_smi_larb_probe(')]
body+=s[s.index('static int __maybe_unused mtk_smi_larb_resume'):s.index('static int __maybe_unused mtk_smi_larb_suspend')]
pre=r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <errno.h>
#include <string.h>
#define __iomem
#define __maybe_unused
#define READ_ONCE(x) (x)
#define BIT(i) (1U<<(i))
#define F_MMU_EN 1U
#define SMI_LARB_NONSEC_CON(i) (0x380+4*(i))
#define BANK_SEL(i) ((i)*0x5500U)
typedef uint32_t u32;
struct device{int n;};struct mtk_smi_larb_gen{void (*config_port)(struct device*);};
static const struct mtk_smi_larb_gen mtk_smi_larb_mt6785={0};
struct mtk_smi_larb {u32 *mmu;unsigned char *bank;void *base;const struct mtk_smi_larb_gen *larb_gen;int smi,bind_lock;};
static u32 regs[256],mask,reads,writes,drop,change;
static unsigned char bank[32];
static struct mtk_smi_larb l={&mask,bank,regs,&mtk_smi_larb_mt6785,0,0};
#define dev_get_drvdata(dev) (&l)
#define dev_err(...) ((void)0)
#define mtk_smi_clk_enable(x) (++*(x),0)
#define mtk_smi_clk_disable(x) (--*(x))
#define mutex_lock(x) assert(!(*(x))++)
#define mutex_unlock(x) assert((*(x))--==1)
static u32 readl(u32 *p){assert(l.bind_lock && p>=regs+224 && p<regs+256);if(++reads==change)mask^=1;return *p;}
static void writel(u32 v,u32 *p){assert(l.bind_lock && v==(*p|1));if(++writes!=drop)*p=v;}
static int mtk_smi_larb_resume(struct device *);
static void run(int want){int rc=mtk_smi_larb_resume(NULL);assert(rc==want && l.smi==(want==0) && !l.bind_lock);l.smi=0;}
'''
post=r'''
int main(void){
 for(unsigned n=0;n<65536;n++){
  mask=n|((65535-n)<<16);writes=0;
  for(int j=0;j<32;j++)regs[224+j]=0xa5000040;
  run(0);assert(writes==16);run(0);assert(writes==16);
  for(int j=0;j<32;j++)assert(regs[224+j]==(0xa5000040|((mask>>j)&1)));
 }
 mask=~0U;
 for(int j=0;j<32;j++){
  memset(regs,0,sizeof(regs));writes=0;bank[j]=1;run(-ERANGE);bank[j]=0;assert(!writes);
  for(int k=8;k<16;k++){regs[224+j]=BIT(k);run(-EBUSY);assert(!writes);}
  regs[224+j]=0;drop=j+1;run(-EIO);assert(writes==drop);drop=0;
 }
 l.mmu=NULL;run(-ENODEV);l.mmu=&mask;
 for(change=1;change<=96;change++){reads=0;mask=~0U;run(-EAGAIN);}
 puts("PASS 65536 masks + repeat, 32 invalid banks, 256 stale routes, 32 lost writes, 96 mask races, unbound PM cleanup");
}
'''
with tempfile.TemporaryDirectory() as d:
 exe=Path(d)/'test'
 subprocess.run(['cc','-no-pie','-O2','-Wall','-Werror','-fsanitize=address,undefined','-x','c','-','-o',exe],input=(pre+body+post).encode(),check=True)
 subprocess.run([exe],check=True)
