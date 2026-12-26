#!/usr/bin/env python3
"""Build and exercise the actual OF probe predicate. No devices accessed."""
from pathlib import Path
import argparse,subprocess as sp,tempfile
root=Path(__file__).resolve().parents[2]/'kernel/src/drivers/power/supply'
parser=argparse.ArgumentParser();parser.add_argument('fdt');args=parser.parse_args()
def get(path,key,fmt='x'):
    return sp.check_output(['fdtget','-t',fmt,args.fdt,path,key],text=True).strip()
bus='/i2c5@11016000'; node=bus+'/subpmic@34';audio='/i2c6@11005000/tfa98xx@34'
assert 'mediatek,MT6785' in get('/','compatible','s').split()
assert get(bus,'compatible','s')=='mediatek,i2c' and get(bus,'reg').split()[:2]==['0','11016000']
assert get(bus,'phandle')=='109' and get(node,'phandle')=='1e2'
assert get(node,'reg')==get(audio,'reg')=='34' and get(node,'compatible','s')=='mediatek,subpmic'
assert get(audio,'compatible','s')=='mediatek,speaker_amp'
s=(root/'begonia_mt6360_vbus.c').read_text(); h=(root/'begonia_mt6360_txn.h').read_text()
probe=s.split('static int begonia_mt6360_i2c_probe(',1)[1];assert probe.index('begonia_subpmic_identity(client)')<probe.index('begonia_mt6360_read_reg(')
assert 'if (!IS_ENABLED(CONFIG_BEGONIA_MT6360_OF_ONLY))\n\t\tschedule_delayed_work' in s
fn=s[s.index('static int begonia_subpmic_identity'):s.index('mutex_lock',s.index('static int begonia_subpmic_identity'))]+'return 0; }\n'
code='''#include <stdint.h>
#include <string.h>
#include <errno.h>
#include <assert.h>
typedef uint32_t u32;typedef uint64_t u64;
struct device_node {struct device_node *parent; const char *name,*compat; int enabled; u32 phandle; u64 reg;};
struct dev {struct device_node *of_node;}; struct adapter {struct dev dev;};struct i2c_client {struct dev dev;struct adapter *adapter;int flags;u32 addr;};
#define BEGONIA_MT6360_I2C_ADDR 0x34
#define I2C_CLIENT_TEN 1
#define I2C_CLIENT_SLAVE 2
static int machine=1,count=1;
#define of_machine_is_compatible(x) machine
#define of_device_is_available(x) ((x)->enabled)
#define of_device_is_compatible(x,c) (!strcmp((x)->compat,c))
#define of_node_name_eq(x,n) (!strcmp((x)->name,n))
#define of_node_full_name(x) ((x)->name)
#define of_property_count_u32_elems(x,key) count
#define of_property_read_u32(x,key,v) (*(v)=(x)->reg,0)
#define of_property_read_u64 of_property_read_u32
'''+h[h.index('static inline int begonia_mt6360_path_is_i2c5'):].split('#endif')[0]+fn+'''
int main(void){struct device_node bus={0,"i2c5@11016000","mediatek,i2c",1,0x109,0x11016000};
struct device_node child={&bus,"subpmic","mediatek,subpmic",1,0x1e2,0x34};struct adapter a={{&bus}};struct i2c_client c={{&child},&a,0,0x34};
assert(!begonia_subpmic_identity(&c));
#define BAD(x,val) do { __typeof__(x) old=x;x=val;assert(begonia_subpmic_identity(&c)==-ENODEV);x=old;}while(0)
BAD(c.dev.of_node,0);BAD(a.dev.of_node,0);BAD(child.parent,0);BAD(machine,0);BAD(child.enabled,0);BAD(bus.enabled,0);BAD(child.compat,"mediatek,speaker_amp");BAD(bus.compat,"other");BAD(child.name,"tfa98xx");BAD(child.phandle,0x55);BAD(c.addr,0x35);BAD(c.flags,1);BAD(c.flags,2);BAD(count,2);BAD(child.reg,0x4e);BAD(bus.reg,0x11005000);BAD(bus.name,"i2c6@11005000");BAD(bus.phandle,0);return 0;}
'''
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'check';sp.run(['cc','-x','c','-Wall','-Werror','-fsanitize=undefined','-o',exe,'-'],input=code,text=True,check=True);sp.run([exe],check=True)
print('PASS FDT + extracted pre-I/O guard: 1 accepted, 18 rejected; no device or bus I/O')
