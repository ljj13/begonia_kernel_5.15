from pathlib import Path
import subprocess,tempfile,sys
src=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src/drivers/gpu/drm/mediatek/mtk_drm_crtc.c'
s=src.read_text()
def function(name):
 i=s.index(name);return s[i:s.index('\n}',i)+2]
code=r'''
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdlib.h>
#include <stdio.h>
typedef unsigned u32;
#define CMDQ_MAX_EVENT 1023
struct device {int refs;};
struct controller {struct device *dev;};
struct mbox_chan {struct controller *mbox;};
struct cmdq_client {struct mbox_chan *chan;};
struct cmdq_pkt {void *cl,*va_base;unsigned pa_base,buf_size,cmd_buf_size;};
struct mtk_crtc_state {bool pending_config; int pending_width,pending_height,pending_vrefresh;};
struct mtk_plane_state {struct {bool config,async_config,dirty,async_dirty;} pending;};
struct drm_plane {struct mtk_plane_state *state;};
struct drm_crtc {struct mtk_crtc_state *state;};
struct mtk_ddp_comp {int unused;};
struct mtk_drm_crtc {struct drm_crtc base;struct cmdq_client cmdq_client;struct cmdq_pkt cmdq_handle;unsigned cmdq_event;int cmdq_vblank_cnt;unsigned layer_nr;struct drm_plane planes[4];bool pending_planes,pending_async_planes;struct mtk_ddp_comp *ddp_comp[1];};
#define to_mtk_crtc(c) ((struct mtk_drm_crtc *)(c))
#define to_mtk_crtc_state(s) (s)
#define to_mtk_plane_state(s) (s)
static int step,fail,release;
#define CHECK(n) assert(++step==(n))
#define TRY(n) do{CHECK(n);if(fail==n)return -EIO;}while(0)
#define DMA_TO_DEVICE 1
#define atomic_set(a,b) (*(a)=(b))
static int mbox_flush(struct mbox_chan*c,int t){assert(c&&t==2000);TRY(1);return 0;}
#define dma_sync_single_for_cpu(d,p,b,t) do{assert((d)&&(p)==5&&(b)==64&&(t)==1);CHECK(2);}while(0)
static int cmdq_pkt_clear_event(struct cmdq_pkt*p,unsigned e){assert(e<1023&&!p->cmd_buf_size);TRY(3);p->cmd_buf_size=8;return 0;}
static int cmdq_pkt_wfe(struct cmdq_pkt*p,unsigned e,bool c){assert(e<1023&&!c);TRY(4);p->cmd_buf_size+=8;return 0;}
static int layers;
#define mtk_ddp_comp_config(c,w,h,v,z,p) do{assert(c);if(p){CHECK(5);(p)->cmd_buf_size+=fail==5?56:32;}}while(0)
#define mtk_drm_ddp_comp_for_plane(c,p,l) (*(l)=0,to_mtk_crtc(c)->ddp_comp[0])
#define mtk_ddp_comp_layer_config(c,l,s,p) do{assert(c&&!(l)&&(s));layers++;}while(0)
static int cmdq_pkt_finalize(struct cmdq_pkt*p){TRY(6);p->cmd_buf_size=fail==10?0:fail==11?72:64;return 0;}
#define dma_sync_single_for_device(d,p,b,t) do{assert((d)&&(p)==5&&(b)==64&&(t)==1);CHECK(7);}while(0)
static int mbox_send_message(struct mbox_chan*c,struct cmdq_pkt*p){assert(c&&p->cmd_buf_size==64);TRY(8);return 9;}
static void mbox_client_txdone(struct mbox_chan*c,int r){assert(c&&!r);CHECK(9);}
static struct device *get_device(struct device*d){d->refs++;return d;}
static void put_device(struct device*d){assert(--d->refs==0);}
static void mbox_free_channel(struct mbox_chan*c){assert(c->mbox->dev->refs==1&&!release);release=1;}
#define dma_unmap_single(d,p,b,t) do{assert((d)->refs==1&&release==1&&(p)==5&&(b)==64&&(t)==1);release++;}while(0)
#define kfree free
''' + function('static void mtk_crtc_ddp_config(')+'\n'+function('static void mtk_crtc_cmdq_accepted(')+'\n'+function('static int mtk_crtc_cmdq_submit(')+'\n'+function('static void mtk_drm_cmdq_pkt_destroy(')+r'''
int main(void){
 struct device d={0};struct controller co={&d};struct mbox_chan c={&co};struct mtk_drm_crtc m={0};
 struct mtk_crtc_state state={0};struct mtk_ddp_comp comp={0};m.base.state=&state;m.ddp_comp[0]=&comp;
 mtk_drm_cmdq_pkt_destroy(&m.cmdq_handle);
 m.cmdq_client.chan=&c;m.cmdq_handle=(struct cmdq_pkt){&m.cmdq_client,malloc(64),5,64,0};
 for(unsigned i=0;i<=65536;i++){
  state.pending_config=true;m.cmdq_event=i;step=0;int r=mtk_crtc_cmdq_submit(&m);
  if(i<1023){assert(!r&&step==9&&m.cmdq_vblank_cnt==3);}else assert(r==-EINVAL&&!step);
 }
 m.cmdq_event=0;
 int faults[]={1,3,4,5,6,8,10,11};
 struct mtk_plane_state ps[4];m.layer_nr=4;
 for(unsigned i=0;i<8;i++)for(unsigned mask=0;mask<256;mask++){
  state.pending_config=m.pending_planes=m.pending_async_planes=true;
  for(int j=0;j<4;j++){m.planes[j].state=&ps[j];ps[j]=(struct mtk_plane_state){{mask&(1<<j),mask&(16<<j),true,true}};}
  step=0;fail=faults[i];m.cmdq_vblank_cnt=0;m.cmdq_handle.cmd_buf_size=41;
  int r=mtk_crtc_cmdq_submit(&m);assert(r==(fail==5||fail>=10?-ENOSPC:-EIO));
  assert(step==(fail>=10?6:fail)&&!m.cmdq_vblank_cnt);if(fail==1)assert(m.cmdq_handle.cmd_buf_size==41);
  assert(state.pending_config&&m.pending_planes&&m.pending_async_planes);
  layers=step=fail=0;
  if(i&1)mtk_crtc_ddp_config(&m.base,NULL);else assert(!mtk_crtc_cmdq_submit(&m));
  assert(layers==__builtin_popcount(mask)&&!state.pending_config&&!m.pending_planes&&!m.pending_async_planes);
  for(int j=0;j<4;j++)assert(!ps[j].pending.config&&!ps[j].pending.async_config&&ps[j].pending.dirty&&ps[j].pending.async_dirty);
 }
 puts("PASS 2048 synchronous failures with same-state CMDQ retry or direct CPU consumption");
 mtk_drm_cmdq_pkt_destroy(&m.cmdq_handle);mtk_drm_cmdq_pkt_destroy(&m.cmdq_handle);
 assert(release==2&&!m.cmdq_client.chan&&!d.refs&&!m.cmdq_handle.va_base);
 puts("PASS 65537 events, 8 faults, DMA ordering, no-channel and double teardown");
}
'''
with tempfile.TemporaryDirectory() as d:
 exe=Path(d)/'test';subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-no-pie','-x','c','-','-o',exe],input=code,text=True,check=True);subprocess.run([exe],check=True)
