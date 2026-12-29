# SPDX-License-Identifier: GPL-2.0-only
import subprocess,sys,tempfile
from pathlib import Path
root=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src'
s=(root/'sound/soc/mediatek/mt6785/mt6785-afe-gpio.c').read_text()
code=r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <errno.h>
#include <stdio.h>
#define BIT(i) (1UL<<(i))
#define ARRAY_SIZE(a) (int)(sizeof(a)/sizeof(*(a)))
#define IS_ERR(p) ((intptr_t)(p)<0)
#define PTR_ERR(p) ((intptr_t)(p))
#define DEFINE_MUTEX(n) int n
#define mutex_lock(p) assert(!(*(p))++)
#define mutex_unlock(p) assert(--(*(p))==0)
#define dev_err(...) ((void)dev)
#define dev_warn(...) ((void)dev)
#define EXPORT_SYMBOL(x)
struct device {int id;}; struct pinctrl {int id;}; struct pinctrl_state {int i;};
enum { MT6785_DAI_ADDA, MT6785_DAI_ADDA_CH34, MT6785_DAI_I2S_0, MT6785_DAI_I2S_1, MT6785_DAI_I2S_2, MT6785_DAI_I2S_3, MT6785_DAI_I2S_5, MT6785_DAI_TDM, MT6785_DAI_VOW };
static struct pinctrl ctrl;
static struct pinctrl_state states[32];
static int idx,err,miss,fail,calls,regerr,last;
static void (*release)(void *);
#define devm_pinctrl_get(d) (&ctrl)
static struct pinctrl_state *pinctrl_lookup_state(struct pinctrl *c,const char *name){
 int i=idx++;assert(c==&ctrl && name && i<32);states[i].i=i;
 if(i==miss || (err==-ENOENT && i==miss+1))return (void *)(intptr_t)err;
 return &states[i];
}
static int pinctrl_select_state(struct pinctrl *c,struct pinctrl_state *st){
 assert(c==&ctrl && st && !IS_ERR(st));last=st->i;return ++calls==fail?-EIO:0;
}
static int devm_add_action(struct device *d,void (*fn)(void *),void *arg){assert(d==arg);if(regerr)return -ENOMEM;release=fn;return 0;}
''' +s[s.index('static struct pinctrl *aud_pinctrl;'):]+r'''
int main(void){
 struct device a={1},b={2};
 for(int i=0;i<ARRAY_SIZE(aud_gpios);i++){
  for(int k=0;k<2;k++){
   idx=calls=0;miss=i;err=k?-517:-ENODEV;
   int rc=mt6785_afe_gpio_init(&a);
   assert(rc==(k || !aud_gpios[i].optional ? err:-EINVAL));
   assert(!calls && !aud_owner && !aud_pinctrl);
  }
 }
 miss=-9;err=0;
 for(int j=1;j<=4;j++){
  idx=calls=0;fail=j;regerr=j==4;
  assert(mt6785_afe_gpio_init(&a)==(regerr?-ENOMEM:-EIO));
  assert(!aud_owner && !aud_pinctrl && !aud_active && last==MT6785_AFE_GPIO_CLK_MOSI_OFF);
 }
 fail=regerr=0;idx=calls=0;
 assert(!mt6785_afe_gpio_init(&a));assert(mt6785_afe_gpio_init(&b)==-EBUSY);
 assert(mt6785_afe_gpio_request(&b,true,MT6785_DAI_ADDA,0)==-ENODEV);
 assert(!mt6785_afe_gpio_request(&a,true,MT6785_DAI_I2S_0,0));
 assert(aud_active & BIT(MT6785_AFE_GPIO_I2S0_OFF));release(&a);
 assert(calls==8 && !aud_active && last==MT6785_AFE_GPIO_CLK_MOSI_OFF);
 assert(mt6785_afe_gpio_request(&a,true,MT6785_DAI_ADDA,0)==-ENODEV);
 idx=calls=0;miss=MT6785_AFE_GPIO_I2S0_OFF;err=-ENOENT;
 assert(!mt6785_afe_gpio_init(&b));assert(!mt6785_afe_gpio_request(&b,true,MT6785_DAI_I2S_0,0));assert(calls==3);
 release(&b);assert(!gpio_request_mutex && !aud_owner);
 for(int i=0;i<ARRAY_SIZE(aud_gpios);i++)assert(!aud_gpios[i].gpio_prepare && !aud_gpios[i].gpioctrl);
 puts("PASS 52 lookup faults, 4 setup failures, competing owner, active teardown, optional pair rebind");
}
'''
with tempfile.TemporaryDirectory() as d:
 exe=Path(d)/'afe';subprocess.run(['gcc','-std=gnu11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-no-pie','-x','c','-','-o',exe],input=code,text=True,check=True);subprocess.run([exe],check=True)
