# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import tempfile,subprocess,sys
root=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src'
s=(root/'sound/soc/mediatek/mt6785/mt6785-afe-pcm.c').read_text()
code=r'''
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <errno.h>
struct regmap {unsigned int reg[5];};
struct mt6785_afe_private {bool pm_runtime_bypass_reg_ctl;};
struct mtk_base_afe {struct regmap *regmap;struct mt6785_afe_private *platform_priv;};
struct device {struct mtk_base_afe *afe;};
#define dev_get_drvdata(d) ((d)->afe)
#define dev_err(...) ((void)0)
#define IS_ERR_OR_NULL(x) (!(x))
enum {AFE_DAC_CON0,AFE_SINEGEN_CON0,AFE_SINEGEN_CON2,AFE_DAC_MON,AFE_IRQ_MCU_CLR};
#define AFE_ON_MASK_SFT 1
#define AFE_ON_RETM_MASK_SFT 1
#define INNER_LOOP_BACK_MODE_SFT 4
#define INNER_LOOP_BACK_MODE_MASK_SFT 0x3f0
static int fail,second,step,gate,cache,dirty,late;
static int fault(void){step++;return step==fail||step==second?-EREMOTEIO:0;}
static int regmap_read(struct regmap*m,int i,unsigned int*v){*v=m->reg[i];return fault();}
static int regmap_write_bits(struct regmap*m,int i,unsigned int mask,unsigned int v){int e=fault();if(!e||late)m->reg[i]=(m->reg[i]&~mask)|(v&mask);return e;}
#define regmap_write(m,i,v) regmap_write_bits(m,i,~0U,v)
#define regmap_read_poll_timeout(m,i,v,ok,a,b) (regmap_read(m,i,&v)?:((ok)?0:-ETIMEDOUT))
#define mt6785_afe_disable_clock(a) assert(!gate++)
#define regcache_cache_only(m,b) assert(gate && b && !cache++)
#define regcache_mark_dirty(m) assert(cache && !dirty++)
''' +s[s.index('static int mt6785_afe_stop('):s.index('static int mt6785_afe_runtime_resume(',s.index('static int mt6785_afe_stop('))]+r'''
int main(void){
 struct regmap map;struct mt6785_afe_private priv={0};struct mtk_base_afe afe={&map,&priv};struct device dev={&afe};
 for(int mode=0;mode<2;mode++)for(late=0;late<2;late++)for(fail=0;fail<=10;fail++)for(int on=0;on<2;on++){
  step=gate=cache=dirty=0;map=(struct regmap){{0x80|on,0x1234,0x800022,fail==10,0}};
  int rc=mode?mt6785_afe_stop(&dev,true):mt6785_afe_runtime_suspend(&dev);
  if(mode||!fail){assert(!rc && gate && cache && dirty);assert(map.reg[0]==0x80);}
  else{assert(rc==(fail==10?-ETIMEDOUT:-EREMOTEIO));assert(!gate&&!cache&&!dirty);assert(map.reg[0]==(0x80U|on)&&map.reg[1]==0x1234&&map.reg[2]==0x800022);}
 }
 fail=9;late=1;
 for(second=10;second<=12;second++){
  step=gate=cache=dirty=0;map=(struct regmap){{1,3,4,0,0}};assert(mt6785_afe_runtime_suspend(&dev)==-EIO);assert(!gate&&!cache&&!dirty);if(second<12)assert(!map.reg[0]);
 }
 priv.pm_runtime_bypass_reg_ctl=true;assert(!mt6785_afe_runtime_suspend(&dev)&&gate&&!cache&&!dirty);
 puts("PASS 88 AFE stop scenarios, 3 restore faults and clock-only bypass");
}
'''
with tempfile.TemporaryDirectory() as d:
 exe=Path(d)/'test';subprocess.run(['gcc','-std=gnu11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-no-pie','-x','c','-','-o',exe],input=code,text=True,check=True);subprocess.run([exe],check=True)
