# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess,sys,tempfile
root=Path(sys.argv[1]).resolve()/'drivers/power/supply'
src=(root/'begonia_fg_active.c').read_text()
pre=r'''
#include <stdint.h>
#include <string.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <assert.h>
typedef uint32_t u32;
typedef uint64_t u64;
typedef int64_t s64;
typedef int32_t s32;
#define BEGONIA_BAT_MAX_PROFILE_ROWS 128
struct begonia_bat_profile {int rows; u32 q[128],v[128];};
#define div_u64(a,b) ((a)/(b))
#define div_s64(a,b) ((s64)(a)/(s32)(b))
#define clamp_t(t,x,a,b) ((t)(x)<(t)(a)?(t)(a):((t)(x)>(t)(b)?(t)(b):(t)(x)))
#include "begonia_fg_seed.h"
#include "begonia_fg_track.h"
#define NSEC_PER_MSEC 1000000
struct device_node {int lk,fixed,limit,table;};
struct bfg {struct begonia_bat_profile profile;u32 full,ocv,base_uah,lk_deadline_ms,drift_mv;struct bfg_track track;int bus,adc;bool stopped,anchored,sleeping;};
struct bfg_raw {u32 car;};
enum power_supply_property {POWER_SUPPLY_PROP_CURRENT_NOW,POWER_SUPPLY_PROP_CURRENT_AVG,POWER_SUPPLY_PROP_TEMP,POWER_SUPPLY_PROP_VOLTAGE_NOW,POWER_SUPPLY_PROP_CHARGE_COUNTER,POWER_SUPPLY_PROP_CAPACITY};
static u64 now,elapsed;
static u32 raw_car,deadline=25000;
static int error,refs;
#define ktime_get_boottime_ns() now
#define bfg_sample(bus,raw) ((void)(bus),now+=elapsed,(raw)->car=raw_car,error)
#define fg_read_temp(g,out) (-EINVAL)
#define fg_read_voltage(g,out) (-EINVAL)
#define bfg_temperature(...) (-EINVAL)
#define bfg_convert(adc,ch,out) (*(out)=0,-EINVAL)
#define fg_scale(...) (-EINVAL)
static struct device_node chosen;
static const unsigned char sample[]={0x34,0x32,0x32,0x33,0x30};
static struct device_node *of_find_node_by_path(const char *s){assert(!strcmp(s,"/chosen"));refs++;return &chosen;}
static void of_node_put(struct device_node *n){assert(n==&chosen);refs--;}
static const unsigned char *of_get_property(struct device_node *n,const char *s,int *len){assert(n==&chosen && !strcmp(s,"atag,fg_swocv_v"));*len=5;return sample;}
static int of_property_read_bool(struct device_node *n,const char *s){assert(!strcmp(s,"xiaomi,use-lk-swocv"));return n->lk;}
static int of_find_property(struct device_node *n,const char *s,void *p){assert(!p);return strstr(s,"boot-ocv")?n->fixed:strstr(s,"discharge-table")?n->table:n->limit;}
static int cells=3;
static int of_property_count_u32_elems(struct device_node *n,const char *s){return strstr(s,"envelope")?cells:strstr(s,"table")?4:of_find_property(n,s,NULL);}
static int of_property_read_u32_array(struct device_node *n,const char *s,u32 *v,int len){assert(n && strstr(s,"envelope") && len==3);v[0]=2000000;v[1]=10;v[2]=30000;return 0;}
static int of_property_read_u32(struct device_node *n,const char *s,u32 *v){assert(n);*v=strstr(s,"boot-ocv")?4223000:deadline;return 0;}
static int of_property_read_u32_index(struct device_node *n,const char *s,int i,u32 *v){const u32 table[]={4500,0,3500,40000};assert(n && s);*v=table[i];return 0;}
'''
post=r'''
int main(void){
    unsigned char text[16]; u32 uv,x;
    for(int i=0;i<100000;i++){
        snprintf((char*)text,sizeof(text),"%05d",i);
        for(int len=5;len<=6;len++){
            uv=7;int ret=bfg_lk_uv(text,len,&uv);
            if(i>30000 && i<=50000)assert(!ret && uv==100U*i);else assert(ret==-ERANGE && uv==7);
        }
    }
    for(int i=0;i<6;i++)for(int j=0;j<256;j++){
        memcpy(text,"42230",6);text[i]=j;
        if(i==5?j!=0:(j<'0'||j>'9'))assert(bfg_lk_uv(text,6,&uv)==-EINVAL);
    }
    assert(!bfg_lk_uv(sample,5,&uv) && uv==4223000);
    struct begonia_bat_profile p={.rows=3,.v={4500,4000,3500},.q={0,10000,40000}};
    for(u32 v=3500000;v<=4500000;v++){
        assert(!bfg_ocv_uah(&p,v,&x));assert(x==(v<=4000000?(v-3500000)*6:3000000+(v-4000000)*2));
    }
    assert(bfg_ocv_uah(&p,3499999,&x)==-ERANGE);p.v[2]=4000;assert(bfg_ocv_uah(&p,4500000,&x)==-EINVAL);
    for(int i=0;i<16;i++){
        struct bfg g={0};struct device_node n={!!(i&1),!!(i&2),!!(i&4),!!(i&8)};
        int ret=fg_profile(&g,&n);assert(!refs);
        if(i==0)assert(!ret && !g.full);
        else if(i==10||i==13)assert(!ret && g.full==4000000 && g.base_uah==2892000);
        else assert(ret==-EINVAL);
    }
    struct device_node n={1,0,1,1};struct bfg g={0};int val=-1;
    deadline=60001;assert(fg_profile(&g,&n)==-EINVAL);deadline=25000;assert(!fg_profile(&g,&n));
    now=25000000000ULL;assert(!fg_seed_expired(&g));now++;assert(fg_seed_expired(&g));
    cells=2;assert(fg_profile(&g,&n)==-EINVAL);cells=3;
    g.anchored=true;g.track.car=UINT32_MAX-499;raw_car=500;
    assert(!fg_get_locked(&g,POWER_SUPPLY_PROP_CHARGE_COUNTER,&val) && val==2892085);
    raw_car=UINT32_MAX-499;assert(fg_get_locked(&g,POWER_SUPPLY_PROP_CHARGE_COUNTER,&val)==-ERANGE && !g.anchored && val==2892085);
    g.anchored=true;now+=31000000000ULL;assert(fg_get_locked(&g,POWER_SUPPLY_PROP_CAPACITY,&val)==-ESTALE && !g.anchored);
    g.anchored=true;error=-EIO;assert(fg_get_locked(&g,POWER_SUPPLY_PROP_CURRENT_NOW,&val)==-EIO && !g.anchored);
    error=0;assert(fg_get_locked(&g,POWER_SUPPLY_PROP_CAPACITY,&val)==-ENODATA && val==2892085);
    struct bfg_raw raw;u64 a=0,b=0;now=999999;elapsed=60000000;
    assert(!fg_latch_window(&g,&raw,&a,&b)&&a==0&&b==60);
    elapsed++;g.anchored=true;
    assert(fg_get_locked(&g,POWER_SUPPLY_PROP_CURRENT_AVG,&val)==-ESTALE&&!g.anchored&&val==2892085);
    assert(fg_latch_window(&g,&raw,&a,&b)==-ESTALE&&a==0&&b==60);
    error=-EIO;assert(fg_latch_window(&g,&raw,&a,&b)==-EIO);
    error=0;elapsed=UINT64_MAX;assert(fg_latch_window(&g,&raw,&a,&b)==-ESTALE);
    puts("PASS FGADC 60 ms inclusive, +1 ns rejected, bus error precedence, backwards clock, stale anchor invalidation");
    puts("PASS 200000 decimal inputs, byte corruptions, 1000001 OCV points, 16 DT combinations, deadline, CAR wrap, loss of anchor; FDT 42230 -> 4223000 uV (not measured SOC)");
}
'''
code=src[src.index('static int fg_profile('):src.index('static void fg_cleanup(')]+src[src.index('#define BFG_LATCH_MAX_NS'):src.index('static int fg_get(')]
with tempfile.TemporaryDirectory() as tmp:
    exe=Path(tmp)/'seed'
    subprocess.run(['gcc','-I',root,'-O1','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-x','c','-','-o',exe],input=pre+code+post,text=True,check=True)
    subprocess.run([exe],check=True)
