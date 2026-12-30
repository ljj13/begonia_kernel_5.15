# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess, sys, tempfile, re
root = Path(sys.argv[1])/'sound/soc/mediatek/mt6785'
funcs = []
for name in ('adda','i2s','tdm'):
    src = (root/f'mt6785-dai-{name}.c').read_text()
    funcs.extend(f for f in re.findall(r'(?ms)^static int \w+\([^;{}]*?\)\n\{.*?^\}',src) if 'mt6785_afe_gpio_request(' in f)
assert len(funcs)==6
pre = r'''
#include <errno.h>
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
struct snd_soc_dapm_widget {void *dapm; const char *name;};
struct snd_kcontrol {int k;};
struct snd_soc_component {void *dev;};
struct mtk_afe_tdm_priv {int id;} tdm={4};
struct mtk_afe_i2s_priv {int id;} i2s={3};
struct mt6785_afe_private {int mtkaif_dmic,mtkaif_dmic_ch34,mtkaif_adda6_only;void *dai_priv[1];} priv;
struct mtk_base_afe {void *dev,*platform_priv;} base={&base,&priv};
#define snd_soc_dapm_to_component(x) (x)
#define snd_soc_component_get_drvdata(x) ((x)->dev)
#define get_i2s_priv_by_name(a,b) (&i2s)
#define get_tdm_id_by_name(a) 0
#define dev_warn(...) ((void)0)
#define dev_dbg(...) ((void)0)
#define MT6785_DAI_ADDA 1
#define MT6785_DAI_ADDA_CH34 2
#define SND_SOC_DAPM_PRE_PMU 1
#define SND_SOC_DAPM_POST_PMD 2
static int calls,delay,writes,result,expected,up,event;
#define regmap_update_bits(...) (++writes)
#define mtk_adda_ul_src_dmic(...) (++writes)
#define usleep_range(a,b) do{assert(a==125 && b==135 && !calls);delay++;}while(0)
static int mt6785_afe_gpio_request(void *dev,bool enable,int dai,int ul){
 assert(dev==&base && enable==(event==1) && dai==expected && ul==up && !writes);
 calls++;return result;
}
'''
post = r'''
int main(void){
 struct snd_soc_component c={&base};struct snd_soc_dapm_widget w={&c,"test"};
 int (*cb[])(struct snd_soc_dapm_widget*,struct snd_kcontrol*,int)={mtk_adda_ul_event,mtk_adda_ch34_ul_event,mtk_adda_dl_event,mtk_adda_ch34_dl_event,mtk_i2s_en_event,mtk_tdm_en_event};
 int ids[]={1,2,1,2,3,4},n=0;
 for(int i=0;i<6;i++)for(event=0;event<=2;event++)for(int flags=0;flags<4;flags++)for(result=0;result>=-4095;--result){
  expected=ids[i];up=i<2;calls=writes=delay=0;
  priv=(struct mt6785_afe_private){flags&1,flags&1,flags>>1,{&tdm}};
  assert(cb[i](&w,NULL,event)==(event?result:0));assert(calls==!!event);
  assert(delay==(event==2 && i<4));
  int sync=i==1 && (flags&2);
  int want=event==1 && !result ? (up && (flags&1)?3:0)+sync : (event==2 && sync);
  assert(writes==want);
  if(i==1 && event==2)assert(!priv.mtkaif_dmic_ch34);
  n++;
 }
 printf("PASS %d GPIO callback cases: six DAIs, errno, DMIC stop, CH34 cleanup and delay\n",n);
}
'''
with tempfile.TemporaryDirectory() as d:
    exe = Path(d)/'dapm'
    subprocess.run(['cc','-O2','-Wall','-Werror','-fsanitize=undefined','-x','c','-','-o',exe],input=pre+'\n'.join(funcs)+post,text=True,check=True)
    subprocess.run([exe],check=True)
