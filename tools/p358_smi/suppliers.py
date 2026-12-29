# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess,tempfile,sys
root=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src'
s=(root/'drivers/iommu/mtk_iommu.c').read_text()
body=s[s.index('static void mt6785_put_supplier'):s.index('static int mtk_iommu_probe(struct platform_device')]
pre=r'''
#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#define EPROBE_DEFER 517
#define ARRAY_SIZE(a) (sizeof(a)/sizeof(*(a)))
#define IS_ERR(m) ((m)==&bad)
#define PTR_ERR(m) (-ENOMEM)
typedef uint32_t u32;
struct device_node {int refs,enabled,common,missing,len;u32 id;};
struct device {struct device_node *of_node;int refs;};struct platform_device {struct device dev;};
struct component_match {int n;};static struct component_match ok,bad;
struct mtk_iommu_data {struct device *smicomm_dev;struct {struct device *dev;} larb_imu[16];};
static struct device_node nodes[6];static struct platform_device pdev[6];static int action,fail,matchfail;
static struct device *held[6];
static struct device_node *of_parse_phandle(struct device_node *n,const char *k,int i){int j=n?n->common:i;if(j<0)return NULL;nodes[j].refs++;return &nodes[j];}
static void of_node_put(struct device_node *n){assert(n->refs--==1);}
#define of_device_is_available(n) ((n)->enabled)
#define of_device_is_compatible(n,k) ((strstr(k,"common")!=NULL)==((n)>=nodes+4))
#define of_find_property(n,k,p) ((n)->len)
#define of_property_count_u32_elems(n,k) (strstr(k,"larb-id")?(n)->len:1)
#define of_property_read_u32(n,k,v) (*(v)=(n)->id,0)
static struct platform_device *of_find_device_by_node(struct device_node *n){if(n->missing)return NULL;struct platform_device *p=&pdev[n-nodes];p->dev.refs++;return p;}
static void put_device(struct device *d){assert(d->refs--==1);}
static int devm_add_action_or_reset(struct device *d,void(*fn)(void*),void *v){if(fail==action){fn(v);return -ENOMEM;}held[action++]=v;return 0;}
#define component_match_add(d,m,f,np) (*(m)=(ok.n++==matchfail?&bad:&ok))
'''
post=r'''
static void init(void){
 for(int i=0;i<6;i++){nodes[i]=(struct device_node){0,1,4,0,1,i};pdev[i].dev.of_node=&nodes[i];}
 fail=matchfail=-1;ok.n=0;
}
static void run(int expected){
 struct mtk_iommu_data data={0};struct device dev={0};struct component_match *m=NULL;
 int rc=mt6785_collect_larbs(&dev,&data,&m,4);assert(rc==expected);
 if(!rc)assert(data.smicomm_dev==&pdev[4].dev && action==ok.n+1);
 while(action)put_device(held[--action]);
 for(int i=0;i<6;i++)assert(!nodes[i].refs&&!pdev[i].dev.refs);
}
int main(void){
 for(int i=0;i<16;i++){init();for(int j=0;j<4;j++)nodes[j].enabled=(i>>j)&1;run(i?0:-ENODEV);}
 for(int i=0;i<5;i++){init();fail=i;run(-ENOMEM);init();nodes[i].missing=1;run(-EPROBE_DEFER);}
 for(int i=0;i<4;i++){init();matchfail=i;run(-ENOMEM);init();nodes[i].len=2;run(-EINVAL);init();nodes[i].common=-1;run(-EINVAL);}
 init();nodes[3].id=1;run(-EINVAL);init();nodes[2].common=5;run(-EINVAL);
 for(int i=16;i<65536;i++){init();nodes[1].id=i;run(-EINVAL);}
 init();nodes[1].id=UINT32_MAX;run(-EINVAL);
 puts("PASS 16 availability masks, 65521 out-of-range IDs, duplicate and split COMMON, 22 allocation/lookup/format faults; references balanced");
}
'''
with tempfile.TemporaryDirectory() as d:
 exe=Path(d)/'test'
 subprocess.run(['cc','-no-pie','-O2','-Wall','-Werror','-fsanitize=address,undefined','-x','c','-','-o',exe],input=(pre+body+post).encode(),check=True)
 subprocess.run([exe],check=True)
