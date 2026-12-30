# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import sys, tempfile, subprocess
base=Path(sys.argv[1])
h=(base/'include/linux/begonia_bias.h').read_text()
s=(base/'drivers/video/backlight/lm36273_bl.c').read_text()
p=(base/'drivers/gpu/drm/panel/panel-csot-nt36672a.c').read_text()
pre=r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define ERR_PTR(x) ((void *)(intptr_t)(x))
#define IS_ERR(x) ((uintptr_t)(x)>=(uintptr_t)-4095)
#define PTR_ERR(x) ((intptr_t)(x))
#define I2C_CLIENT_TEN 16
#define EPROBE_DEFER 517
typedef unsigned u32;
struct device_node {struct device_node *parent;int refs,on,compat,cells;unsigned addr;};
struct device {struct device_node *of_node;};
struct adapter {struct device dev;};
struct i2c_client {struct device dev;struct adapter *adapter;unsigned addr,flags;};
struct backlight_device {int dummy;};
struct csot_nt36672a {struct device *dev;struct {struct backlight_device *backlight;} panel;};
static struct device_node bus={.on=1},a={&bus,0,1,1,1,17},b={&bus,0,1,0,1,20},panel;
static struct backlight_device fixture_bl;
static struct device_node *ref;
static int absent,ready=1;
static struct device_node *of_node_get(struct device_node *n){if(n)n->refs++;return n;}
static void of_node_put(struct device_node *n){if(n)assert(--n->refs>=0);}
static struct device_node *of_find_node_by_path(const char *s){assert(!strcmp(s,"/i2c0@11007000"));return absent?NULL:of_node_get(&bus);}
#define of_device_is_available(x) ((x)->on)
#define of_device_is_compatible(x,k) ((x)->compat && !strcmp(k,"mediatek,i2c_lcd_bias"))
#define of_property_read_u32(n,k,v) ((n)->cells?(*(v)=(n)->addr,0):-1)
#define of_property_count_u32_elems(n,k) ((n)->cells)
#define of_find_property(n,k,v) ((n)->cells)
#define of_parse_phandle(n,k,v) of_node_get(ref)
static struct device_node *next(struct device_node *prev){of_node_put(prev);if(!prev&&a.on)return of_node_get(&a);if(prev!=&b&&b.on)return of_node_get(&b);return NULL;}
#define for_each_available_child_of_node(n,x) for(x=next(NULL);x;x=next(x))
#define of_find_backlight_by_node(x) (ready?&fixture_bl:NULL)
#define devm_add_action_or_reset(d,f,x) 0
'''
post=r'''
int main(void){
 struct adapter adapter={{&bus}};struct i2c_client c={{&a},&adapter,17,0};
 struct device dev={&panel};struct csot_nt36672a ctx={.dev=&dev};
 for(unsigned i=0;i<65536;i++){
  c.addr=i;assert(lm36273_check_wiring(&c)==(i==17?0:-EINVAL));
 }
 c.addr=17;
 for(unsigned i=0;i<16384;i++){
  absent=i&1;bus.on=!(i&2);a.on=!(i&4);a.cells=(i&8)?2:1;a.addr=(i&16)?18:17;
  b.compat=i&32;b.addr=(i&64)?17:20;b.on=!(i&128);
  adapter.dev.of_node=(i&256)?&panel:&bus;c.flags=(i&512)?16:0;c.dev.of_node=(i&1024)?&b:&a;
  panel.cells=(i>>11)&3;ref=(i&8192)?&b:&a;
  int ok=!(i&31) && (!b.on || !(i&96));
  struct device_node *selected=ok?&a:(!absent&&bus.on&&!a.on&&b.on&&b.compat&&b.addr==17?&b:NULL);
  assert((lm36273_check_wiring(&c)==0)==(selected&&selected==c.dev.of_node&&!(i&768)));
  ctx.panel.backlight=NULL;
  int valid=selected&&(!panel.cells||(panel.cells==1&&ref==selected));
  assert((csot_get_bias(&ctx)==0)==valid);assert(!!ctx.panel.backlight==valid);
  assert(!a.refs&&!b.refs&&!bus.refs);
 }
 absent=0;bus.on=a.on=a.cells=1;a.addr=17;b.on=0;panel.cells=1;ref=NULL;
 assert(csot_get_bias(&ctx)==-EINVAL);ref=&a;ready=0;assert(csot_get_bias(&ctx)==-EPROBE_DEFER);
 assert(!a.refs&&!b.refs&&!bus.refs);puts("PASS 65536 client addresses, 16384 paired bindings, dangling and deferred provider");
}
'''
body=h[h.index('static inline bool'):h.index('#endif')]+s[s.index('static int lm36273_check_wiring'):s.index('static int lm36273_bl_probe')]+p[p.index('static int csot_get_bias'):p.index('#endif',p.index('static int csot_get_bias'))]
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'bias'
    subprocess.run(['cc','-Wall','-Werror','-O2','-no-pie','-fsanitize=address,undefined','-x','c','-','-o',exe],input=pre+body+post,text=True,check=True)
    subprocess.run([exe],check=True)
