# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import sys, subprocess, tempfile
root = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src'
s=(root/'sound/soc/mediatek/mt6785/mt6785-afe-pcm.c').read_text()
code=r'''
#include <stdio.h>
#include <assert.h>
#include <errno.h>
#include <stdint.h>
typedef uint32_t u32;
typedef int irqreturn_t;
#define BIT(n) (1U<<(n))
#define MT6785_MEMIF_NUM 1
#define IRQ_NONE 0
#define IRQ_HANDLED 1
#define READ_ONCE(a) (a)
#define WRITE_ONCE(a,b) ((a)=(b))
#define smp_load_acquire(a) (*(a))
#define smp_store_release(a,b) (*(a)=(b))
#define snd_soc_dai_get_drvdata(d) ((d)->afe)
#define asoc_substream_to_rtd(s) (s)
#define asoc_rtd_to_cpu(r,i) (r)
#define dev_err_ratelimited(...) ((void)0)
#define AFE_IRQ_STATUS_BITS (~0U)
enum {SNDRV_PCM_TRIGGER_START,SNDRV_PCM_TRIGGER_STOP,SNDRV_PCM_TRIGGER_RESUME,SNDRV_PCM_TRIGGER_SUSPEND};
enum {DMA,IRQ,AFE_IRQ_MCU_CLR,COUNT,RATE,AFE_IRQ_MCU_EN,AFE_IRQ_MCU_STATUS};
struct snd_pcm_runtime {unsigned long period_size;int rate;};
struct snd_pcm_substream {int id;struct snd_pcm_runtime *runtime;};
struct mt6785_afe_private {struct snd_pcm_substream *running[1];int period_irq;};
struct mtk_base_memif_data {int enable_reg,enable_shift;};
struct mtk_base_irq_data {int irq_en_reg,irq_en_shift,irq_clr_reg,irq_clr_shift,irq_cnt_reg,irq_cnt_shift,irq_cnt_maskbit,irq_fs_reg,irq_fs_shift,irq_fs_maskbit;};
struct mtk_base_afe_memif {int irq_usage;struct snd_pcm_substream *substream;struct mtk_base_memif_data *data;};
struct mtk_base_afe_irq {struct mtk_base_irq_data *irq_data;};
struct mtk_base_afe {struct mt6785_afe_private *platform_priv;struct mtk_base_afe_memif memif[1];int irqs_size;struct mtk_base_afe_irq irqs[1];unsigned *regmap;int (*irq_fs)(struct snd_pcm_substream*,int);};
struct snd_soc_dai {struct mtk_base_afe *afe;};
static int fail,second,n,late,periods,syncs;
static unsigned regs[7];
static struct mt6785_afe_private priv={.period_irq=44};
static int regmap_write_bits(unsigned *a,int i,unsigned mask,unsigned val){assert(i>=0&&i<7);n++;int e=n==fail||n==second;if(late||!e){if(i==AFE_IRQ_MCU_CLR)a[AFE_IRQ_MCU_STATUS]&=~val;else a[i]=(a[i]&~mask)|(val&mask);}return e?-EREMOTEIO:0;}
#define regmap_write(a,i,v) regmap_write_bits(a,i,~0U,v)
#define regmap_read(a,i,v) (*(v)=(a)[i],0)
#define mt6785_pending(e,a,f,b,c) ((e)||(f)?0:(a)&(b)&(c))
#define mt6785_period(s,b) ((s)&BIT(b))
#define snd_pcm_period_elapsed(s) do{assert(s==priv->running[0]);periods++;}while(0)
static int fs(struct snd_pcm_substream*s,int r){assert(s);return r;}
static void synchronize_irq(int irq){assert(irq==44&&!priv.running[0]);syncs++;}
static void close_fe(struct snd_pcm_substream*s,struct snd_soc_dai*d){assert(syncs==1&&d->afe->memif[0].substream==s);}
static struct {void (*shutdown)(struct snd_pcm_substream*,struct snd_soc_dai*);} mtk_afe_fe_ops={close_fe};
''' + s[s.index('static int mt6785_quiesce('):s.index('static int mt6785_afe_stop(')] + r'''
int main(void){
 struct snd_pcm_runtime rt={128,7};struct snd_pcm_substream sub={0,&rt};
 struct mtk_base_memif_data m={DMA,2};struct mtk_base_irq_data q={IRQ,3,AFE_IRQ_MCU_CLR,3,COUNT,0,65535,RATE,8,15};
 struct mtk_base_afe afe={&priv,{{0,&sub,&m}},1,{{&q}},regs,fs};struct snd_soc_dai dai={&afe};
 #define run(cmd) mt6785_fe_trigger(&sub,cmd,&dai)
 #define irq() mt6785_afe_irq_handler(44,&afe)
 regs[AFE_IRQ_MCU_EN]=8;regs[AFE_IRQ_MCU_STATUS]=8;assert(irq()&&periods==0);
 for(late=0;late<2;late++)for(fail=1;fail<=7;fail++){
  n=0;regs[IRQ]=regs[DMA]=1;assert(run(0)==-EREMOTEIO);assert(!priv.running[0]&&regs[IRQ]==1&&regs[DMA]==1);
 }
 fail=7;for(second=8;second<=10;second++){n=0;assert(run(0)==-EIO&&n==10&&!priv.running[0]);}
 fail=second=n=0;rt.period_size=1UL<<32;assert(run(0)==-EINVAL);rt.period_size=0;assert(run(0)==-EINVAL);rt.period_size=128;rt.rate=16;assert(run(0)==-EINVAL);rt.rate=-1;assert(run(0)==-EINVAL);rt.rate=7;assert(!n);
 assert(!run(0)&&regs[DMA]==5&&regs[IRQ]==9&&regs[COUNT]==128&&regs[RATE]==1792);assert(run(0)==-EBUSY);
 regs[AFE_IRQ_MCU_STATUS]=8;assert(irq()&&periods==1);assert(!irq());
 for(fail=1;fail<=3;fail++){n=0;assert(run(1)==-EREMOTEIO&&n==3&&!priv.running[0]);}
 n=fail=0;q.irq_en_shift=q.irq_clr_shift=31;q.irq_fs_reg=q.irq_fs_shift=-1;assert(!run(2)&&n==6);assert(!run(3));assert(!run(0));mt6785_fe_shutdown(&sub,&dai);assert(syncs==1&&!afe.memif[0].substream&&!priv.running[0]);
 puts("PASS 14 start faults, 3 double faults, 3 stop faults, bounds, stale IRQ, period, IRQ31 and close ordering");
}
'''
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'test'
    subprocess.run(['gcc','-std=gnu11','-Wall','-Wextra','-Werror','-Wno-unused-parameter','-fsanitize=address,undefined','-no-pie','-x','c','-','-o',exe],input=code,text=True,check=True)
    subprocess.run([exe],check=True)
