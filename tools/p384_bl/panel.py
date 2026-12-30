# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess, sys, tempfile
base=Path(sys.argv[1])
h=(base/'include/linux/backlight.h').read_text()
s=(base/'drivers/gpu/drm/panel/panel-csot-nt36672a.c').read_text()
pre=r'''
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
#include <stdio.h>
#include <pthread.h>
#define IS_ENABLED(x) 1
#define ARRAY_SIZE(x) 1
#define FB_BLANK_UNBLANK 0
#define FB_BLANK_POWERDOWN 4
#define BL_CORE_FBBLANK 2
#define mutex_lock(x) assert(!pthread_mutex_lock(x))
#define mutex_unlock(x) assert(!pthread_mutex_unlock(x))
#define dev_err(...) ((void)0)
struct drm_panel {int unused;};
struct backlight_device;
struct ops {int (*update_status)(struct backlight_device *);};
struct backlight_device {pthread_mutex_t ops_lock,update_lock; struct ops *ops;struct {int power,fb_blank,state;}props;};
static struct backlight_device bl={.ops_lock=PTHREAD_MUTEX_INITIALIZER,.update_lock=PTHREAD_MUTEX_INITIALIZER};
struct csot_nt36672a {bool prepared;struct backlight_device *bias_bl;} ctx0;
static int on,off,invalidated,dcs,csot_suspend_cmds,fail_on,fail_off,fail_dcs;
static int update(struct backlight_device *b){
 assert(pthread_mutex_trylock(&b->ops_lock)==EBUSY && pthread_mutex_trylock(&b->update_lock)==EBUSY);
 assert(b->props.power==b->props.fb_blank && !!b->props.power==!!(b->props.state&2));
 if(b->props.power){off++;return fail_off;}
 on++;return fail_on;
}
static struct csot_nt36672a *panel_to_csot(struct drm_panel *p){return &ctx0;}
static void csot_invalidate(struct csot_nt36672a *p){assert(p->prepared);invalidated++;}
static int csot_send_cmds(struct csot_nt36672a *p,int c,int n){assert(invalidated==1);dcs++;return fail_dcs;}
static void msleep(int n){assert(n==10);}
'''
post=r'''
int main(void){
 struct drm_panel p={0};struct ops live={update},empty={0};
 for(int i=0;i<256;i++){
  on=off=invalidated=dcs=0;ctx0.prepared=i&1;ctx0.bias_bl=(i&2)?NULL:&bl;
  bl.ops=(i&4)?NULL:(i&8)?&empty:&live;
  fail_on=(i&16)?-ENXIO:0;fail_off=(i&32)?-EREMOTEIO:0;fail_dcs=(i&64)?-ETIMEDOUT:0;
  int valid=!(i&14),ready=i&1;
  assert(csot_enable(&p)==(!ready?-EIO:!valid?-ENODEV:fail_on));
  assert(on==(ready&&valid)&&off==(ready&&valid&&fail_on));
  if(i&128)bl.ops=NULL;
  int dark=valid&&!(i&128)?fail_off:-ENODEV;
  assert(csot_unprepare(&p)==(ready?(dark?dark:fail_dcs):0));
  assert(!csot_disable(&p)&&!csot_unprepare(&p)&&!ctx0.prepared);
  assert(dcs==ready&&invalidated==ready&&off==(ready&&valid&&fail_on)+(ready&&valid&&!(i&128)));
  assert(!pthread_mutex_trylock(&bl.ops_lock));mutex_unlock(&bl.ops_lock);
 }
 puts("PASS 256 CSOT enable/rollback, unregister, DCS and teardown combinations");
}
'''
body=h[h.index('static inline int backlight_update_status('):h.index('/**\n * backlight_is_blank')]+s[s.index('static int csot_enable('):s.index('static int csot_get_modes(')]
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'panel'
    subprocess.run(['cc','-Wall','-Werror','-pthread','-O2','-fsanitize=address,undefined','-no-pie','-x','c','-','-o',exe],input=pre+body+post,text=True,check=True)
    subprocess.run([exe],check=True)
