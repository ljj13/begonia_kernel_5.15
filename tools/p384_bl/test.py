# SPDX-License-Identifier: GPL-2.0-only
import sys, tempfile, subprocess
from pathlib import Path
s=(Path(sys.argv[1])/'drivers/video/backlight/lm36273_bl.c').read_text()
pre=r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
typedef uint8_t u8;
typedef uint16_t u16;
struct mutex { int held; };
#define mutex_lock(m) assert(!(m)->held++)
#define mutex_unlock(m) assert((m)->held--==1)
#define mdelay(n) assert(n>0 && n<=100)
#define dev_err(...) ((void)0)
struct backlight_device {void *lm;int level;};
#define bl_get_data(b) ((b)->lm)
#define backlight_get_brightness(b) ((b)->level)
static int calls,fail,err,second,regs[16];
static int i2c_master_send(void *unused,const char *p,int n){
 const u8 *b=(const u8 *)p;assert(n==2 && b[0]<16);regs[b[0]]=b[1];calls++;
 return calls==fail?err:calls==second?-EAGAIN:n;
}
'''
post=r'''
int main(void){
 struct lm36273_bl lm={0};struct backlight_device b={&lm,0};int cases=0;
 for(int i=0;i<2048;i++){
  for(int j=1;j<=(i?4:3);j++)for(int k=0;k<3;k++){
   lm.level=i?0:20;b.level=i;fail=j;calls=0;err=k==2?-ENXIO:k;
   assert(lm36273_update_status(&b)==(k==2?-ENXIO:-EIO));assert(lm.level==-1 && calls==j);
   b.level=i?0:20;calls=fail=0;assert(!lm36273_update_status(&b));
   assert(regs[8]==(i?0:0x17) && ((regs[5]<<3)|regs[4])==lm36273_bl_level_remap[b.level]);
   assert(calls==(i?3:4));assert(!lm36273_update_status(&b) && calls==(i?3:4));cases++;
  }
 }
 for(int i=0;i<=5;i++){
  calls=0;fail=i==0?0:i==1?1:2;second=i>2?i:0;err=-ENXIO;
  assert(lm36273_bias_enable(&lm,true,1)==(i?-ENXIO:0));
  assert(calls==(i<2?(i?1:2):i==2?5:i));if(i==2)assert(regs[9]==0x18);
 }
 second=0;for(fail=0;fail<=4;fail++){calls=0;lm36273_power_down(&lm);assert(calls==(fail<2?4:fail));assert(!lm.lock.held);}
 printf("PASS %d late-write/short-transfer cache recovery cases, 6 bias and 5 shutdown paths\n",cases);
}
'''
body=s[s.index('#define LM36273_REG_REV'):s.index('static const struct backlight_ops')]+s[s.index('static int lm36273_bias_enable'):s.index('static int lm36273_check_wiring')]
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'lm'
    subprocess.run(['cc','-Wall','-Werror','-O2','-no-pie','-fsanitize=address,undefined','-x','c','-','-o',exe],input=pre+body+post,text=True,check=True)
    subprocess.run([exe],check=True)
