# SPDX-License-Identifier: GPL-2.0-only
"""Exercise production DSI owners and CSOT prepare with mocked transports."""
from pathlib import Path
import subprocess, sys, tempfile
src=(Path(sys.argv[1])/'drivers/gpu/drm/mediatek/mtk_dsi.c').read_text()
panel=(Path(sys.argv[1])/'drivers/gpu/drm/panel/panel-csot-nt36672a.c').read_text()
start=src.index('static void mtk_dsi_release_phy(')
code=panel[panel.index('static int csot_prepare('):panel.index('static int csot_enable(')]
if 'bool begonia_csot_prepared(' in panel:
    code+=panel[panel.index('bool begonia_csot_prepared('):panel.index('static void csot_put_backlight(')]
code+=src[start:src.index('static void mtk_dsi_lane_ready(',start)]
code+=src[src.index('static void mtk_dsi_bridge_atomic_enable('):src.index('static const struct drm_bridge_funcs mtk_dsi_bridge_funcs')]
pre=r'''
#include <stdio.h>
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
typedef uint32_t u32;
#define U32_MAX UINT32_MAX
#define DIV_ROUND_UP_ULL(n,d) (((n)+(d)-1)/(d))
#define WARN_ON(x) ((x)?(assert(0),1):0)
#define dev_err(dev,...) ((void)(dev))
#define writel(v,p) ((void)0)
#define readl(p) active(&d)
#define synchronize_irq(i) do {assert((i)==42);active(&d);} while(0)
#define mtk_dsi_mask(p,r,m,v) active(p)
#define atomic_set(p,v) (*(p)=(v))
enum { MIPI_DSI_FMT_RGB565,MIPI_DSI_FMT_RGB666_PACKED,MIPI_DSI_FMT_RGB666,MIPI_DSI_FMT_RGB888, VM_DONE_INT_FLAG };
struct device {int dummy;};
struct data {bool has_shadow_ctl;} drv;
struct drm_panel {const int *funcs;};
static const int csot_panel_funcs, foreign;
struct csot_nt36672a {struct drm_panel panel; bool prepared; int reset;} ctx;
#define panel_to_csot(p) ((struct csot_nt36672a *)(p))
#define IS_ENABLED(c) 1
#define msleep(t) ((void)0)
#define gpiod_set_value_cansleep(r,v) ((void)0)
#define of_property_read_bool(n,k) 1
static int fail_stage, notices;
#define csot_send_cmds(c,a,n) (fail_stage==1?-EIO:0)
#define csot_measure(c) (fail_stage==2?-ENODATA:0)
#define begonia_nvt_panel_ready() (notices++)
struct mtk_dsi {
    struct drm_panel *strict_panel;
    struct {struct device *dev;} host;
    struct {unsigned long pixelclock;} vm;
    struct data *driver_data;
    int refcount,transfer_lock,phy,engine_clk,digital_clk,hs_clk,format,lanes;
    bool phy_fault,lanes_ready,ddp_power,bridge_power;
    u32 data_rate;
    int strict_irq,engine_irq,irq_data;
} d;
static int fault,phy,clk[3],strict,releases;
static bool mtk_dsi_strict(struct mtk_dsi *p) { assert(p==&d); return strict; }
static void mutex_lock(int *l) {assert(!*l); *l=1;}
static void mutex_unlock(int *l) {assert(*l); *l=0;}
static int clk_set_rate(int c,unsigned rate) {assert(c==0 && rate==900000000);return fault==1?-EIO:0;}
static int phy_power_on(int p) {assert(!p && !phy); if(fault==2)return -EIO; phy++; return 0;}
static int phy_power_off(int p) {assert(!p && phy==1 && !clk[1] && !clk[2]);releases++;if(fault==5 || fault==6)return -EIO;phy--;return 0;}
static int clk_prepare_enable(int c) {assert(phy && !clk[c]); if(fault==c+2 || (fault==6 && c==2))return -EIO;clk[c]++;return 0;}
static void clk_disable_unprepare(int c) {assert(clk[c]==1);clk[c]--;}
static void active(struct mtk_dsi *p) {assert(p==&d && (!strict || p->transfer_lock) && phy && clk[1] && clk[2]);}
#define mtk_dsi_enable active
#define mtk_dsi_disable active
#define mtk_dsi_reset_engine active
#define mtk_dsi_phy_timconfig active
#define mtk_dsi_ps_control_vact active
#define mtk_dsi_set_vm_cmd active
#define mtk_dsi_config_vdo_timing active
#define mtk_dsi_set_interrupt_enable active
#define mtk_dsi_stop active
#define mtk_dsi_switch_to_cmd_mode(p,f,t) active(p)
#define mtk_dsi_lane0_ulp_mode_enter active
#define mtk_dsi_clk_ulp_mode_enter active
struct drm_bridge {int unused;};
struct drm_bridge_state {int unused;};
#define bridge_to_dsi(b) ((void)(b),&d)
#define DRM_ERROR(...) ((void)0)
static int starts;
static void mtk_output_dsi_enable(struct mtk_dsi *p) {active(p);starts++;}
'''
post=r'''
static void init(void) {
    d=(struct mtk_dsi){.vm={150000000},.lanes=4,.engine_clk=1,.digital_clk=2,.driver_data=&drv,.format=MIPI_DSI_FMT_RGB888};
    d.strict_irq=strict=1;d.engine_irq=42;fault=phy=releases=0; assert(!clk[1] && !clk[2]);
}
int main(void) {
    /* The atomic helper calls the bridge even if CRTC never reached DDP. */
    init();mtk_dsi_bridge_atomic_pre_enable(NULL,NULL);
    mtk_dsi_bridge_atomic_enable(NULL,NULL);
    assert(!d.bridge_power && !phy && !starts && !d.refcount);
    mtk_dsi_bridge_atomic_post_disable(NULL,NULL);
    for(unsigned word=0;word<65536;word++) {
        init(); int owned[2]={0};
        for(int j=0;j<8;j++) {
            unsigned op=(word>>(j*2))&3, id=op&1;
            bool *owner=id?&d.bridge_power:&d.ddp_power;
            if(op<2) {
                int rc=mtk_dsi_claim(&d,owner);
                assert(rc==(owned[id]?-EALREADY:id&&!owned[0]?-EHOSTDOWN:0));
                if(!rc)owned[id]=1;
            }
            else {mtk_dsi_drop(&d,owner);owned[id]=0;}
            assert(!d.transfer_lock && d.refcount==owned[0]+owned[1]);
            assert(phy==!!d.refcount && clk[1]==phy && clk[2]==phy && !d.phy_fault);
        }
        mtk_dsi_drop(&d,&d.bridge_power); mtk_dsi_drop(&d,&d.ddp_power);assert(!phy);
    }
    for(int i=1;i<=4;i++) {
        init();fault=i;assert(mtk_dsi_claim(&d,&d.ddp_power)==-EIO && !d.refcount && !phy);
        fault=0;mtk_dsi_bridge_atomic_pre_enable(NULL,NULL);
        mtk_dsi_bridge_atomic_enable(NULL,NULL);mtk_dsi_bridge_atomic_post_disable(NULL,NULL);
        assert(!starts && !phy && !d.refcount && !d.bridge_power);
    }
    for(fail_stage=1;fail_stage<=2;fail_stage++) {
        init();ctx.panel.funcs=&csot_panel_funcs;d.strict_panel=&ctx.panel;
        assert(!mtk_dsi_claim(&d,&d.ddp_power));
        assert(csot_prepare(&ctx.panel)==(fail_stage==1?-EIO:-ENODATA));
        mtk_dsi_bridge_atomic_pre_enable(NULL,NULL);
        assert(d.refcount==2 && !ctx.prepared && !notices);
        mtk_dsi_bridge_atomic_enable(NULL,NULL);assert(!starts);
        mtk_dsi_bridge_atomic_post_disable(NULL,NULL);mtk_dsi_drop(&d,&d.ddp_power);
    }
    init();fail_stage=0;
    assert(!mtk_dsi_claim(&d,&d.ddp_power));assert(!csot_prepare(&ctx.panel) && notices==1);
    mtk_dsi_bridge_atomic_pre_enable(NULL,NULL);mtk_dsi_bridge_atomic_enable(NULL,NULL);assert(!starts);
    d.strict_panel=&ctx.panel;ctx.panel.funcs=&foreign;
    mtk_dsi_bridge_atomic_enable(NULL,NULL);assert(!starts);
    ctx.panel.funcs=&csot_panel_funcs;
    assert(d.refcount==2);mtk_dsi_bridge_atomic_enable(NULL,NULL);assert(starts==1);
    mtk_dsi_drop(&d,&d.ddp_power);mtk_dsi_bridge_atomic_enable(NULL,NULL);
    assert(starts==1 && phy && d.refcount==1);
    fault=5;mtk_dsi_bridge_atomic_post_disable(NULL,NULL);
    assert(d.phy_fault && mtk_dsi_claim(&d,&d.ddp_power)==-EIO && releases==1);
    init();fault=6;assert(mtk_dsi_claim(&d,&d.ddp_power)==-EIO && d.phy_fault && !d.refcount);
    assert(mtk_dsi_claim(&d,&d.bridge_power)==-EIO && releases==1);
    init();d.lanes=0;assert(mtk_dsi_claim(&d,&d.ddp_power)==-ERANGE);
    d.lanes=4;d.vm.pixelclock=0;assert(mtk_dsi_claim(&d,&d.ddp_power)==-ERANGE);
    d.vm.pixelclock=U32_MAX/6+1;assert(mtk_dsi_claim(&d,&d.ddp_power)==-ERANGE && !phy);
    init();d.strict_irq=strict=0;assert(!mtk_dsi_claim(&d,&d.ddp_power));assert(!mtk_dsi_claim(&d,&d.ddp_power));
    assert(d.refcount==2);mtk_dsi_drop(&d,&d.ddp_power);mtk_dsi_drop(&d,&d.ddp_power);assert(!phy);
    mtk_dsi_bridge_atomic_pre_enable(NULL,NULL);mtk_dsi_bridge_atomic_enable(NULL,NULL);
    mtk_dsi_bridge_atomic_post_disable(NULL,NULL);assert(starts==2 && !phy);
    puts("PASS: DDP and CSOT prepare prerequisites, 65536 owner sequences, 4 failures, 2 PHY quarantine cases, 3 mode guards, legacy bridge");
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe=Path(tmp)/'test'
    subprocess.run(['gcc','-O1','-Wall','-Wextra','-Werror','-Wno-unused-parameter','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-x','c','-','-o',exe],input=pre+code+post,text=True,check=True)
    subprocess.run([exe],check=True)
