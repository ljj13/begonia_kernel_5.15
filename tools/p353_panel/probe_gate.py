"""Run actual E7.2 config selection against a synthetic OF tree, without hardware."""
from pathlib import Path
import subprocess
import tempfile

src = Path(__file__).resolve().parents[2]/'kernel/src/drivers/input/touchscreen/novatek'
driver = (src/'nvt_ts_spi.c').read_text()
proto = (src/'nvt_ts_protocol.h').read_text()
start = driver.index('static int nvt_match_panel(')
program = r'''
#include <assert.h>
#include <stdbool.h>
#include <string.h>
#include <errno.h>
#include "nvt_e72.h"
#define IS_ENABLED(x) 1
#define CONFIG_BEGONIA_E72_PANEL 1
#define BEGONIA_LOCKDOWN_SIZE 8
#define NVT_RC_ENODEV (-ENODEV)
#define EPROBE_DEFER 517
#define BIT(i) (1u << (i))
typedef unsigned char u8;
typedef unsigned int u32;
struct device_node { const char *name, *image; u32 vendor, maker; };
struct nvt_ts_data {
    bool strict_vendor;
    struct { char fw_name[64]; u8 tp_vendor, display_maker; } cfg[2];
    int cfg_index, nr_cfg;
    char fw_name[64]; u8 measured_panel[8];
};
static struct device_node nodes[] = {
    {"novatek,cfg_0","novatek_nt36672a_g7_fw01.bin",0x53,0x42},
    {"novatek,cfg_1","novatek_nt36672a_g7_fw02.bin",0x46,0x36}
};
static int fw_name, fw_cfg_index=-1, count=2, puts_count, reads, ready, length=-1;
static u8 tag[56]={[8]=1}, handoff[8], live[8]={0x53,0x42,1,2,3,4,5,6};
#define for_each_available_child_of_node(n,c) for(c=nodes;c<nodes+count;++c)
#define of_node_name_eq(c,s) (!strcmp((c)->name,s))
#define of_node_put(c) (++puts_count)
#define of_property_count_u32_elems(n,s) 1
#define of_property_count_strings(n,s) 1
#define of_property_read_string(c,s,p) (*(p)=(c)->image,0)
#define of_find_property(n,s,p) (!strcmp(s,"novatek,lockdown-info") && length>=0)
#define of_get_property(n,s,p) property(s,p)
#define strscpy(d,s,n) do { assert(strlen(s)<(n)); strcpy(d,s); } while(0)
static int of_property_read_u32(struct device_node *n,const char *s,u32 *p) {
    if (!strcmp(s,"novatek,config-array-size")) *p=2;
    else if (!strcmp(s,"novatek,tp-vendor")) *p=n->vendor;
    else if (!strcmp(s,"novatek,display-maker")) *p=n->maker;
    else return -EINVAL;
    return 0;
}
static const u8 *property(const char *s,int *p) {
    if (!strcmp(s,"atag,videolfb")) { *p=sizeof(tag); return tag; }
    assert(!strcmp(s,"novatek,lockdown-info")); *p=length;
    return length>0 ? handoff : NULL;
}
#define nvt_panel_read(n,b,l) panel(b,l)
static int panel(u8 *b,int len) {
    ++reads; assert(len==8); if (!ready) return -EPROBE_DEFER;
    memcpy(b,live,8); return 0;
}
''' + proto[proto.index('static inline int nvt_panel_index('):proto.index('\n}',proto.index('static inline int nvt_panel_index('))+2] + '\n' + driver[start:driver.index('\n}',start)+2] + r'''
static void check(int rc,int probes,int releases) {
    struct nvt_ts_data ts={.strict_vendor=true,.cfg_index=-1};
    reads=puts_count=0;
    assert(nvt_match_panel(&ts,NULL)==rc && reads==probes && puts_count==releases);
    if (rc) {
        assert(!ts.nr_cfg && !ts.fw_name[0] && ts.cfg_index==-1);
        assert(!memcmp(ts.measured_panel,(u8[8]){0},8));
    } else {
        assert(ts.nr_cfg==2 && ts.cfg_index==0 && !strcmp(ts.fw_name,nodes[0].image));
        assert(!memcmp(ts.measured_panel,live,8));
    }
}
int main(void) {
    strcpy((char *)tag+20,"csot_fhd_nt36672a_dsi_vdo_lcm_drv");
    count=1; check(-EINVAL,0,0); count=2;
    nodes[1].maker=0; check(-EINVAL,0,1); nodes[1].maker=0x36;
    struct device_node old=nodes[1]; nodes[1]=nodes[0]; check(-EINVAL,0,1); nodes[1]=old;
    nodes[1].image=nodes[0].image; check(-EINVAL,0,1); nodes[1]=old;
    tag[8]=0; check(-EINVAL,0,0); tag[8]=1;
    length=0; check(-EINVAL,0,0); length=7; check(-EINVAL,0,0);
    length=8; memcpy(handoff,live,8); check(-EPROBE_DEFER,1,0);
    ready=1; check(0,1,0); handoff[7]^=1; check(-EINVAL,1,0);
    length=-1; check(0,1,0);
    live[0]=0x46; live[1]=0x36; check(-EINVAL,1,0);
    live[0]=0; check(-ENODEV,1,0);
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp)/'panel-gate'
    subprocess.run(['cc','-Wall','-Werror','-std=c11','-fsanitize=undefined','-fno-sanitize-recover=all',
                    '-I',src,'-x','c','-','-o',exe],input=program,text=True,check=True)
    subprocess.run([exe],check=True)
    print('PASS: 7 static vetoes, 1 deferred, 2 live CSOT, 3 live vetoes')
