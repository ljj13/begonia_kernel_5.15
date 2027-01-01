#!/usr/bin/env python3
"""Linux host: real DIS formatter -> real diag-service cat -> parser; no device."""
from pathlib import Path
import subprocess as sp
import tempfile
from dis_sample import classify

root = Path(__file__).resolve().parents[2]
header = root/'kernel/src/drivers/soc/mediatek/mt6785-dis-sample.h'
service = root/'tools/p389_adbd/services.c'
shim = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <errno.h>
#include <stdlib.h>
#include <unistd.h>
#include <fcntl.h>
#include <string.h>
#define __iomem
#define BIT(n) (1UL<<(n))
#define GENMASK(h,l) ((BIT((h)+1)-1)&~(BIT(l)-1))
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define CAP_SYS_RAWIO 17
#define IORESOURCE_MEM 0x200
#define seq_file _IO_FILE
#define seq_printf fprintf
typedef uint32_t u32;
typedef uint64_t phys_addr_t;
struct resource {phys_addr_t start;};
static struct device_node {int dummy;} dt;
static int mode, refs, maps, reads;
static unsigned char pages[3][4096];
static const unsigned int ids[]={0,1,3};
static const phys_addr_t phys[]={0x10001000,0x10006000,0x10000000};
static int capable(int cap){assert(cap==17); return mode!=1;}
static struct device_node *of_find_compatible_node(void *p,void *q,const char *name){
    assert(!p && !q && !strcmp(name,"mediatek,scpsys")); refs++; return &dt;
}
static int of_device_is_available(struct device_node *p){assert(p==&dt); return 1;}
static void of_node_put(struct device_node *p){assert(p==&dt); refs--;}
static int of_address_to_resource(struct device_node *p,unsigned id,struct resource *r){
    assert(p==&dt && !maps);
    for(int i=0;i<3;i++) if(ids[i]==id){r->start=phys[i]+(mode==2 && id==3); return 0;}
    abort();
}
#define resource_size(r) 4096
#define resource_type(r) IORESOURCE_MEM
static void *ioremap(phys_addr_t addr,unsigned size){
    assert(maps<3 && addr==phys[maps] && size==4096);
    if(mode==3 && maps==2)return NULL;
    return pages[maps++];
}
static void iounmap(void *p){assert(p && maps>0);maps--;}
static u32 readl(void *p){
    assert(maps==3); ++reads;
    if(p==pages[1]+0x160 || p==pages[1]+0x164)return 8|BIT(25)|BIT(9);
    if(p==pages[1]+0x30c)return 0xd|BIT(22);
    if(p==pages[2]+0x20)return (mode==4 && reads>13 ? 0x100:0x200)|BIT(7);
    if(p==pages[0]+0x2e8)return mode==5 ? 0x3f3f : 0;
    if(p==pages[0]+0x200)return BIT(6);
    if(p==pages[0]+0x234)return BIT(5);
    if(p==pages[0]+0x2ec && mode==5)return 0x3b;
    const int offsets[]={0x220,0x228,0x250,0x258,0x2d0,0x2ec};
    for(int i=0;i<6;i++)if(p==pages[0]+offsets[i])return BIT(2);
    abort();
}
'''
main = r'''
int main(int argc,char **argv){
    assert(argc==2);mode=atoi(argv[1]);mt6785_dis_sample_show(stdout);
    assert(!refs && !maps && reads==((mode==0 || mode==4 || mode==5)?26:0));
}
'''
wrapper = r'''
#include <fcntl.h>
#include <string.h>
#include <assert.h>
#include <unistd.h>
int __wrap_open(const char *name,int flags,...){
    assert(!strcmp(name,"/proc/begonia_boot_state"));
    assert(flags==(O_RDONLY|O_NOFOLLOW|O_CLOEXEC));return dup(0);
}
'''
with tempfile.TemporaryDirectory() as d:
    fmt, cat = Path(d)/'fmt', Path(d)/'service'
    code = '\n'.join(line for line in header.read_text().splitlines() if not line.startswith('#include'))
    cc = ['cc','-std=gnu11','-Wall','-Werror','-fsanitize=undefined','-fno-sanitize-recover=all','-x','c']
    sp.run([*cc,'-','-o',fmt],input=shim+code+main,text=True,check=True)
    sp.run([*cc,service,'-','-Wl,--wrap=open','-o',cat],input=wrapper,text=True,check=True)
    for mode,want in enumerate(['on-open-axi peers=CAM clamp=unknown ownership=unknown'
                                ' off-peer-overlap=0x0 other-dis-sta1=0x0 vpu=0 mm-req/sta0/sta1=0x0/0x0/0x0',
                                'missing','dis_ro_v2 error=-19','dis_ro_v2 error=-12','changed-between-reads',
                                'protection-mismatch mm:req-only=0x0,sta1-only=0x3b'
                                ' off-peer-overlap=0xb other-dis-sta1=0x30 vpu=0 mm-req/sta0/sta1=0x0/0x3f3b/0x3b']):
        data = b'message 0 0 padding\n'*3400 + sp.check_output([fmt,str(mode)])
        out = sp.check_output([cat,'shell:cat /proc/begonia_boot_state'],input=data,timeout=5)
        assert data == out and classify(out)==want, (mode,len(out),classify(out))
        if mode == 0:
            from dis_sample import compare_captures
            later = out.replace(b'mux=0200', b'mux=0500')
            assert classify(later) == want
            assert compare_captures(out, later, 2) == 'changed-between-captures'
            assert compare_captures(out, out, 2) == 'stable'
            assert compare_captures(out, out, 1) == 'wrong-version'
            split = out.replace(b'sta0=0', b'sta0=1')
            assert compare_captures(split, split, 2).startswith('mm-status-divergence ')
        if mode == 5:
            assert compare_captures(out, out, 2) == want
            assert compare_captures(out, out.replace(b'sta0=3f3b', b'sta0=1f3b'), 2) == 'changed-between-captures'
        print(mode,len(out),want)
