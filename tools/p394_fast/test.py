#!/usr/bin/env python3
"""Exercise the actual RTC transaction and PID1 gate against a memory regmap."""
import sys, tempfile
import subprocess as sp
from pathlib import Path
s=(Path(sys.argv[1])/'drivers/rtc/rtc-mt6397.c').read_text()
transaction=s[s.index('struct begonia_fast_request {'):s.index('static bool begonia_rtc_match(')]
transaction+=s[s.index('static ssize_t begonia_fast_ready_show('):s.index('static DEVICE_ATTR_RO(begonia_fast_ready);')]
with tempfile.TemporaryDirectory() as tmp:
    p=Path(tmp)/'test.c'
    p.write_text(r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>
#define BIT(x) (1u<<(x))
#define GENMASK(h,l) (((2u<<(h))-1)&~((1u<<(l))-1))
#define MT6359_RTC_PDN1 0x5b4
#define MT6359_RTC_BBPU 0x588
#define RTC_BBPU_CBUSY BIT(6)
#define SYS_RESTART 1
#define NOTIFY_DONE 0
#define SYSTEM_RUNNING 2
#define container_of(ptr,t,m) ((t*)((char*)(ptr)-offsetof(t,m)))
#define is_global_init(x) ((x)==1)
#define pr_emerg(msg,r) (result=(r))
struct notifier_block {int n;};
struct mt6397_rtc {int lock;int regmap;};
typedef long ssize_t;
struct device {struct mt6397_rtc *rtc;};
struct device_attribute {int unused;};
#define dev_get_drvdata(dev) ((dev)->rtc)
#define sysfs_emit(buf,msg) sprintf(buf,"%s",msg)
static int current=1,system_state=2,oops_in_progress,result,fail,step,writes,triggers;
static unsigned pdn;
#define lockdep_assert_held(p) assert(*(p)==1)
#define mutex_lock(p) assert(++*(p)==1)
#define mutex_unlock(p) assert(--*(p)==0)
#define regmap_read_poll_timeout(r,addr,v,condition,delay,t) ((v)=0, assert((condition)&&(addr)==0x588),++step==fail?-ETIMEDOUT:0)
static int regmap_read(int map,int addr,unsigned *out){assert(!map&&addr==0x5b4);if(++step==fail)return -EIO;*out=pdn ^ (step==5&&fail==6?1:0);return 0;}
static int regmap_update_bits(int map,int addr,unsigned mask,unsigned val){assert(!map&&addr==0x5b4&&mask==8192&&val==8192);writes++;if(++step==fail)return -EIO;pdn|=mask;return 0;}
static int mtk_rtc_write_trigger(struct mt6397_rtc *rtc){assert(rtc->lock);triggers++;return ++step==fail?-ETIMEDOUT:0;}
''' +transaction+r'''
int main(void){
 struct mt6397_rtc rtc={0}; struct begonia_fast_request req={.rtc=&rtc};
 begonia_reboot_request(&req.nb,1,NULL);begonia_reboot_request(&req.nb,1,"recovery");begonia_reboot_request(&req.nb,0,"bootloader");
 current=2;begonia_reboot_request(&req.nb,1,"bootloader");current=1;
 oops_in_progress=1;begonia_reboot_request(&req.nb,1,"bootloader");oops_in_progress=0;
 system_state=3;begonia_reboot_request(&req.nb,1,"bootloader");system_state=2;
 assert(!req.attempted&&!step);
 struct device dev={&rtc}; char buf[16];
 current=2;assert(begonia_fast_ready_show(&dev,NULL,buf)==-EPERM&&!step);current=1;
 system_state=3;assert(begonia_fast_ready_show(&dev,NULL,buf)==-EPERM&&!step);system_state=2;
 assert(begonia_fast_ready_show(&dev,NULL,buf)==6&&!strcmp(buf,"ready\n"));
 assert(!rtc.lock&&!req.attempted&&!writes&&!triggers);
 pdn=BIT(14); /* A new KPOC request after ready must win. */
 begonia_reboot_request(&req.nb,1,"bootloader");
 assert(result==-EBUSY&&req.attempted&&!writes&&!triggers&&pdn==BIT(14));
 pdn=0;int saved=step;begonia_reboot_request(&req.nb,1,"bootloader");
 assert(step==saved&&!writes&&!triggers);
 for(unsigned val=0;val<65536;val++){
   pdn=val;step=writes=triggers=0;req.attempted=false;
   begonia_reboot_request(&req.nb,1,"bootloader");
   if(val&0x6030)assert(result==-EBUSY&&pdn==val&&!writes&&!triggers);
   else assert(result==0&&pdn==(val|8192)&&writes==1&&triggers==1);
   assert(!rtc.lock&&req.attempted);
 }
 for(fail=1;fail<=6;fail++){
   step=writes=triggers=pdn=0;req.attempted=false;
   begonia_reboot_request(&req.nb,1,"bootloader");
   assert(result==((fail==1||fail==4)?-ETIMEDOUT:-EIO)&&!rtc.lock);
   assert(writes==(fail>=3)&&triggers==(fail>=4));
   int n=step;begonia_reboot_request(&req.nb,1,"bootloader");assert(step==n&&writes<=1&&triggers<=1);
 }
  puts("RTC PID1 gate, ready race, 16-bit preservation/conflicts and 6 no-retry errors PASS");
}
''')
    sp.run(['cc','-Wall','-Wextra','-Werror','-Wno-unused-parameter','-fsanitize=undefined','-o',p.with_suffix(''),p],check=True)
    sp.run([p.with_suffix('')],check=True)
