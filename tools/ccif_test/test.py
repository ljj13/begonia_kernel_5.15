# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess,sys,tempfile
root=Path(sys.argv[1]).resolve()/'drivers/soc/mediatek'
s=(root/'begonia-ccif.c').read_text()
pre=r'''
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <sys/types.h>
typedef uint32_t u32;
#include "begonia-ccif.h"
#define __iomem
struct device_attribute {int x;};
struct clk {int votes;};
struct mutex {int locked;};
struct device {void *p;};
static int fault,reads;
static u32 raw[12],regs[10];
#define dev_get_drvdata(dev) ((dev)->p)
#define sysfs_emit(buf,...) snprintf(buf,256,__VA_ARGS__)
static void mutex_lock(struct mutex *l){assert(!l->locked);l->locked=1;}
static void mutex_unlock(struct mutex *l){assert(l->locked);l->locked=0;}
static int clk_prepare_enable(struct clk *c){assert(!c->votes);if(fault)return -EIO;c->votes++;return 0;}
static void clk_disable_unprepare(struct clk *c){assert(c->votes==1);c->votes--;}
static struct clk clk;
static u32 readl(void *p){assert(clk.votes==1 && reads<12 && p==&regs[(reads&1)?4:1]);return raw[reads++];}
'''
post=r'''
int main(void){
    struct bcc b={.clk=&clk,.base=regs};struct device dev={&b};char out[256];
    struct bcc_pair pair;
    for(u32 i=0;i<=0xffffff;i++){
        raw[0]=raw[2]=i;raw[1]=raw[3]=i^0xffffff;reads=0;
        assert(!clk_prepare_enable(&clk));assert(!bcc_snapshot(&b,bcc_read,&pair));clk_disable_unprepare(&clk);
        assert(pair.busy==i && pair.pending==(i^0xffffff) && reads==4);
    }
    for(int i=0;i<12;i++)for(int bit=24;bit<32;bit++){
        memset(raw,0,sizeof(raw));raw[0]=raw[4]=raw[8]=1;raw[i]|=1U<<bit;reads=0;out[0]='!';
        assert(channel_state_show(&dev,NULL,out)==-EIO && reads==(i/4+1)*4 && out[0]=='!' && !clk.votes && !b.lock.locked);
    }
    memset(raw,0,sizeof(raw));raw[0]=raw[4]=raw[8]=1;reads=0;
    assert(channel_state_show(&dev,NULL,out)==-EAGAIN && reads==12 && !clk.votes);
    raw[10]=1;raw[9]=raw[11]=0x298009;reads=0;
    assert(channel_state_show(&dev,NULL,out)>0 && !strcmp(out,"busy=000001 pending=298009 rx_ring=09 rx_sram=1 rx_exception=9 seq_error=1\n"));
    assert(!b.lock.locked && !clk.votes && reads==12);
    reads=0;assert(!bcc_suspend(&dev));assert(channel_state_show(&dev,NULL,out)==-EHOSTDOWN && !reads);
    assert(!bcc_resume(&dev));fault=1;assert(channel_state_show(&dev,NULL,out)==-EIO && !reads && !b.lock.locked && !clk.votes);
    puts("PASS: 16777216 complementary busy/RX pairs, 96 invalid reads, bounded retries, clock failure, PM and status decode");
}
'''
code=s[s.index('struct bcc {'):s.index('static DEVICE_ATTR')]+s[s.index('static int bcc_suspend'):s.index('static void bcc_shutdown')]
with tempfile.TemporaryDirectory() as t:
    exe=Path(t)/'test'
    subprocess.run(['gcc','-I',root,'-O2','-Wall','-Wextra','-Wno-unused-parameter','-Werror','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-x','c','-','-o',exe],input=pre+code+post,text=True,check=True)
    subprocess.run([exe],check=True)
