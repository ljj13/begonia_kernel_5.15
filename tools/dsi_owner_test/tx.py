# SPDX-License-Identifier: GPL-2.0-only
"""Run production TX functions and both production panel tables against MMIO doubles."""
from pathlib import Path
import subprocess, sys, tempfile
root=Path(sys.argv[1])/'drivers/gpu/drm'
src=(root/'mediatek/mtk_dsi.c').read_text()
code=src[src.index('static int mt6785_pack_tx('):src.index('static int mt6785_rx_check(')]
panel=(root/'panel/panel-csot-nt36672a.c').read_text()
tables=panel[panel.index('static const struct csot_panel_cmd csot_init_cmds'):panel.index('static int csot_send_cmds(')]
pre=r'''
#include <stdint.h>
#include <stdbool.h>
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t u32;
typedef uint8_t u8;
struct csot_panel_cmd {u8 cmd,len,data[2],delay_ms;};
#define ARRAY_SIZE(x) (sizeof(x)/sizeof((x)[0]))
enum {MIPI_DSI_GENERIC_SHORT_WRITE_0_PARAM=3,MIPI_DSI_GENERIC_SHORT_WRITE_1_PARAM=0x13,
 MIPI_DSI_GENERIC_SHORT_WRITE_2_PARAM=0x23,MIPI_DSI_GENERIC_LONG_WRITE=0x29,
 MIPI_DSI_DCS_SHORT_WRITE=5,MIPI_DSI_DCS_SHORT_WRITE_PARAM=0x15,MIPI_DSI_DCS_LONG_WRITE=0x39,
 MIPI_DSI_SET_MAXIMUM_RETURN_PACKET_SIZE=0x37,MIPI_DSI_MSG_USE_LPM=2,LONG_PACKET=2};
struct mipi_dsi_msg {u8 type,channel;unsigned flags;size_t rx_len,tx_len;void *rx_buf;const void *tx_buf;};
struct data {int reg_cmdq_off;} info={40};
struct mtk_dsi {u32 irq_data;int engine_irq;u8 regs[64];struct data *driver_data;} d;
enum {DSI_INTSTA=0,DSI_INTEN=4,DSI_CMDQ_SIZE=12,CMDQ_SIZE=63,LPRX_RD_RDY_INT_FLAG=1,
 CMD_DONE_INT_FLAG=2,DSI_BUSY=8,MT6785_DSI_IRQ_FAULT=1<<30};
static int disabled,scenario,started;
#define atomic_read(p) (*(p))
#define mtk_dsi_irq_data_clear(p,f) ((p)->irq_data&=~(f))
#define mtk_dsi_irq_data_set(p,f) ((p)->irq_data|=(f))
#define readl_poll_timeout(p,s,c,i,t) ((s)=readl(p),(c)?0:-ETIMEDOUT)
static void disable_irq(int irq){assert(irq==9 && !disabled);disabled=1;}
static void enable_irq(int irq){assert(irq==9 && disabled);disabled=0;}
static int mtk_dsi_wait_for_idle(struct mtk_dsi *p){assert(p==&d && disabled);return scenario==1?-EBUSY:0;}
static void writel(u32 v,u8 *p){assert(disabled && (p==d.regs+4 || p==d.regs+40 || p==d.regs+44));memcpy(p,&v,4);}
static u32 readl(u8 *p){u32 v;assert(disabled);memcpy(&v,p,4);return v;}
static void mtk_dsi_mask(struct mtk_dsi *p,int r,u32 mask,u32 val){
 assert(p==&d && disabled);if(r==DSI_INTSTA && scenario==2)return;
 p->regs[r]=(p->regs[r]&~mask)|(val&mask);
}
static void mtk_dsi_start(struct mtk_dsi *p){assert(!started && !p->regs[0]);started++;p->regs[0]=(int[]){2,0,0,0,10,3}[scenario];}
'''
post=r'''
static unsigned calls;
static void check(const struct csot_panel_cmd *c,size_t n){
 for(size_t i=0;i<n;i++,c++){
  if(c->delay_ms)continue;
  u8 tx[]={c->cmd,c->data[0],c->data[1]};u32 q[2];
  struct mipi_dsi_msg m={.type=(u8[]){5,0x15,0x39}[c->len],.tx_len=c->len+1U,.tx_buf=tx};
  int words=mt6785_pack_tx(&m,q);assert(words==1+(c->len==2));
  for(scenario=0;scenario<7;scenario++){
   started=0;d=(struct mtk_dsi){.engine_irq=9,.driver_data=&info,.regs={3,0,0,0,7}};
   if(scenario==6)d.irq_data=MT6785_DSI_IRQ_FAULT;
   int ret=mt6785_host_write(&d,q,words);calls++;
   assert((ret==(int[]){0,-EBUSY,-EIO,-ETIMEDOUT,-ETIMEDOUT,-EPROTO,-EIO}[scenario]));
   assert(!disabled && !!d.irq_data==!!scenario);
   if(started){assert(d.regs[12]==words && d.regs[41]==m.type && d.regs[40]==(words==2?2:0));
    assert(!memcmp(d.regs+(words==1?42:44),tx,m.tx_len));
    if(words==2)assert(d.regs[42]==3 && !d.regs[43] && !d.regs[47]);}
   if(scenario){int old=started;assert(mt6785_host_write(&d,q,words)==-EIO && started==old && !disabled);}
  }
 }
}
int main(void){
 check(csot_init_cmds,ARRAY_SIZE(csot_init_cmds));check(csot_suspend_cmds,ARRAY_SIZE(csot_suspend_cmds));
 u8 tx[]={0,0,0xff,0xff};u32 q[2];struct mipi_dsi_msg m={.tx_len=2,.tx_buf=tx,.type=0x15};
 for(unsigned x=0;x<65536;x++){
  tx[0]=x;tx[1]=x>>8;assert(mt6785_pack_tx(&m,q)==1 && q[0]==((x<<16)|0x1500) && !q[1]);
 }
 for(unsigned t=0;t<256;t++)for(unsigned n=0;n<256;n++){
  m.type=t;m.tx_len=n;int ok=(t==3&&!n)||((t==5||t==0x13)&&n==1)||((t==0x15||t==0x23)&&n==2)||((t==0x29||t==0x39)&&n>=1&&n<=4);
  assert((mt6785_pack_tx(&m,q)>0)==ok);
 }
 m.type=0x39;m.tx_len=SIZE_MAX;assert(mt6785_pack_tx(&m,q)<0);m.tx_len=4;
 assert(mt6785_pack_tx(&m,q)==2 && q[1]==UINT32_MAX);
 m.flags=1;assert(mt6785_pack_tx(&m,q)<0);m.flags=0;m.channel=1;assert(mt6785_pack_tx(&m,q)<0);
 m.channel=0;m.type=0x37;tx[0]=10;tx[1]=0;m.tx_len=2;assert(mt6785_pack_tx(&m,q)==1 && q[0]==0xa3700);
 printf("PASS 65536 short values, 65536 type/length combinations, %u panel TX scenarios including late completion quarantine\n",calls);
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe=Path(tmp)/'tx'
    subprocess.run(['gcc','-Wall','-Wextra','-Werror','-O2','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-x','c','-','-o',exe],input=pre+'\n#pragma GCC diagnostic push\n#pragma GCC diagnostic ignored "-Wmissing-field-initializers"\n'+tables+'\n#pragma GCC diagnostic pop\n'+code+post,text=True,check=True)
    subprocess.run([exe],check=True)
