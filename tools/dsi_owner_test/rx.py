# SPDX-License-Identifier: GPL-2.0-only
"""Compile the strict host read code; RACK destroys the simulated RX bank."""
from pathlib import Path
import subprocess, sys, tempfile
src=(Path(sys.argv[1])/'drivers/gpu/drm/mediatek/mtk_dsi.c').read_text()
code=src[src.index('static int mt6785_rx_check('):src.index('static ssize_t mtk_dsi_do_transfer(')]
pre=r'''
#include <stdint.h>
#include <stdbool.h>
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t u32;
typedef uint8_t u8;
#define ARRAY_SIZE(x) (sizeof(x)/sizeof((x)[0]))
#define MIPI_DSI_GENERIC_READ_REQUEST_0_PARAM 4
#define MIPI_DSI_GENERIC_READ_REQUEST_1_PARAM 0x14
#define MIPI_DSI_GENERIC_READ_REQUEST_2_PARAM 0x24
#define MIPI_DSI_DCS_READ 6
#define MIPI_DSI_RX_ACKNOWLEDGE_AND_ERROR_REPORT 2
#define MIPI_DSI_RX_DCS_SHORT_READ_RESPONSE_1BYTE 0x21
#define MIPI_DSI_RX_DCS_SHORT_READ_RESPONSE_2BYTE 0x22
#define MIPI_DSI_RX_GENERIC_SHORT_READ_RESPONSE_1BYTE 0x11
#define MIPI_DSI_RX_GENERIC_SHORT_READ_RESPONSE_2BYTE 0x12
#define MIPI_DSI_RX_DCS_LONG_READ_RESPONSE 0x1c
#define MIPI_DSI_RX_GENERIC_LONG_READ_RESPONSE 0x1a
struct mipi_dsi_msg {u8 type,channel;size_t rx_len,tx_len;void *rx_buf;const void *tx_buf;};
struct data {int reg_cmdq_off;} info={40};
struct mtk_dsi {u32 irq_data;int engine_irq;u8 regs[64];struct data *driver_data;} d;
enum {DSI_INTSTA=0,DSI_INTEN=4,DSI_RACK=8,DSI_CMDQ_SIZE=12,DSI_RX_DATA0=16,
 CMDQ_SIZE=63,LPRX_RD_RDY_INT_FLAG=1,CMD_DONE_INT_FLAG=2,DSI_BUSY=8,BTA=4,RACK=1,MT6785_DSI_IRQ_FAULT=1<<30};
static int disabled,scenario,started,ack,words;
#define atomic_read(p) (*(p))
#define mtk_dsi_irq_data_clear(p,f) ((p)->irq_data&=~(f))
#define mtk_dsi_irq_data_set(p,f) ((p)->irq_data|=(f))
#define readl_poll_timeout(p,s,c,i,t) ((s)=readl(p),(c)?0:-ETIMEDOUT)
static void disable_irq(int irq){assert(irq==9 && !disabled);disabled=1;}
static void enable_irq(int irq){assert(irq==9 && disabled);disabled=0;}
static int mtk_dsi_wait_for_idle(struct mtk_dsi *p){assert(p==&d && disabled);return scenario==1?-EBUSY:0;}
static void writel(u32 v,u8 *p){assert(disabled);memcpy(p,&v,4);}
static u32 readl(u8 *p){u32 v;assert(disabled);if(p>=d.regs+16 && p<d.regs+32){assert(!ack && started && p==d.regs+16+4*words);words++;}memcpy(&v,p,4);return v;}
static void mtk_dsi_mask(struct mtk_dsi *p,int r,u32 mask,u32 val){
 assert(p==&d && disabled);
 if(r==DSI_INTSTA && scenario==2)return;
 if(r==DSI_RACK){assert(words==4 && !ack);ack++;memset(p->regs+16,0,16);p->regs[0]=scenario==4?0:scenario==5?10:2;}
 p->regs[r]=(p->regs[r]&~mask)|(val&mask);
}
static void mtk_dsi_start(struct mtk_dsi *p){assert(!started && !p->regs[0] && p->regs[12]==1);started++;p->regs[0]=scenario==3?2:1;}
'''
post=r'''
int main(void){
 u8 out[12],rx[16]={0},tx[]={0xff,0x81};
 struct mipi_dsi_msg m={.rx_buf=out,.rx_len=10};
 for(int kind=0;kind<4;kind++){
  m.type=(u8[]){4,0x14,0x24,6}[kind];m.tx_len=kind==3?1:kind;m.tx_buf=kind?tx:NULL;
  assert(!mt6785_rx_check(&m));m.channel=1;assert(mt6785_rx_check(&m)<0);m.channel=0;
  m.tx_len++;assert(mt6785_rx_check(&m)<0);m.tx_len--;
  for(unsigned n=0;n<65536;n++){
   rx[0]=kind==3?0x1c:0x1a;rx[1]=n;rx[2]=n>>8;memset(rx+4,0x57,12);memset(out,0xa5,12);
   int ret=mt6785_rx_copy(&m,rx);assert(ret==(n && n<=10?(int)n:-EMSGSIZE));
   for(int i=0;i<12;i++)assert(out[i]==(i<ret?0x57:0xa5));
  }
  for(int t=0;t<256;t++){
   rx[0]=t;rx[1]=2;rx[2]=0;int base=kind==3?0x20:0x10;
   int expected=t==base+1?1:t==base+2||t==(kind==3?0x1c:0x1a)?2:t==2?-EREMOTEIO:-EPROTO;
   assert(mt6785_rx_copy(&m,rx)==expected);
  }
  for(scenario=0;scenario<8;scenario++){
   memset(out,0x78,12);ack=words=started=0;d=(struct mtk_dsi){.driver_data=&info,.engine_irq=9,.regs={3}};
   d.regs[16]=scenario==6?2:kind==3?0x1c:0x1a;d.regs[17]=1;d.regs[20]=0x45;
   if(scenario==7)d.irq_data=MT6785_DSI_IRQ_FAULT;
   int ret=mt6785_host_read(&d,&m);assert(!disabled && out[1]==0x78);
   assert((ret==(int[]){1,-EBUSY,-EIO,-ETIMEDOUT,-ETIMEDOUT,-ETIMEDOUT,-EREMOTEIO,-EIO}[scenario]));
   assert(out[0]==(scenario?0x78:0x45));assert(!!d.irq_data==(scenario!=0 && scenario!=6));
   if(started)assert(d.regs[40]==BTA && d.regs[41]==m.type && d.regs[42]==(kind?255:0) && d.regs[43]==(kind==2?129:0));
  }
 }
 m.rx_len=11;assert(mt6785_rx_check(&m)==-EMSGSIZE);m.rx_len=1;rx[0]=0x22;assert(mt6785_rx_copy(&m,rx)==-EMSGSIZE);
 puts("PASS: 262144 word counts, 1024 packet identifiers, 32 mocked MMIO transactions with destructive RACK");
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe=Path(tmp)/'rx'
    subprocess.run(['gcc','-Wall','-Wextra','-Werror','-Wno-sign-compare','-O2','-fsanitize=address,undefined','-no-pie','-x','c','-','-o',exe],input=pre+code+post,text=True,check=True)
    subprocess.run([exe],check=True)
