// SPDX-License-Identifier: GPL-2.0-only
/* Host-side deterministic register and acknowledgement model, not hardware. */
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
#include <stdio.h>
#define BIT(n) (1U<<(n))
#define ARRAY_SIZE(a) (sizeof(a)/sizeof(*(a)))
struct regmap { unsigned reg, bit, a, b, ctl, calls, fault, writes, masks[6], stall; };
static int regmap_read(struct regmap *m,unsigned reg,unsigned *v)
{
 assert(reg==0x160 || reg==0x164 || reg==m->reg);
 if (++m->calls==m->fault) return -EIO;
 *v=reg==0x160?m->a:reg==0x164?m->b:m->ctl;
 return 0;
}
static int regmap_update_bits(struct regmap *m,unsigned reg,unsigned mask,unsigned v)
{
 assert(reg==m->reg && m->writes<6 && !(v&~mask));
 if (++m->calls==m->fault) return -EIO;
 m->masks[m->writes++]=mask;
 m->ctl=(m->ctl&~mask)|v;
 if (!(m->stall&1)) m->ctl=(m->ctl&~BIT(12))|((m->ctl&BIT(8))<<4);
 if ((m->ctl&12)==12) {m->a|=m->bit; if(!(m->stall&2))m->b|=m->bit;}
 if (!(m->ctl&12)) {m->a&=~m->bit; if(!(m->stall&2))m->b&=~m->bit;}
 return 0;
}
#define regmap_read_poll_timeout(m,r,v,c,i,t) ({int rc=regmap_read(m,r,&v);rc?rc:((c)?0:-ETIMEDOUT);})
#define read_poll_timeout(fn,v,c,i,t,s,...) ({v=fn(__VA_ARGS__);(c)?0:-ETIMEDOUT;})
#include "begonia-mfg-cores.h"
int main(void)
{
 unsigned faults=0;
 for(unsigned i=0;i<4;i++)for(unsigned on=0;on<2;on++){
  unsigned reg=(unsigned[]){0x330,0x334,0x338,0x350}[i];
  unsigned bit=BIT(((unsigned[]){20,22,23,13})[i]);
  unsigned status=0x90|(on?0:bit);
  struct regmap init={.reg=reg,.bit=bit,.a=status,.b=status,.ctl=BIT(31)|(on?0x1112:13)};
  struct regmap m=init;
  assert(!b56_step(&m,&b56_specs[i],on));
  assert(m.writes==6 && m.ctl==(BIT(31)|(on?13:0x1112)));
  unsigned n=m.calls;
  for(unsigned j=0;j<6;j++)assert(m.masks[j]==(on?(unsigned[]){4,8,16,2,1,256}[j]:(unsigned[]){256,2,16,1,8,4}[j]));
  for(unsigned j=1;j<=n;j++){
   m=init;m.fault=j;
   assert(b56_step(&m,&b56_specs[i],on)==-EIO && m.calls==j);faults++;
  }
  for(unsigned k=1;k<=2;k++){
   m=init;m.stall=k;assert(b56_step(&m,&b56_specs[i],on)==-ETIMEDOUT);
   assert(m.writes==(k==1?(on?6U:1U):(on?2U:6U)));
  }
  for(unsigned j=0;j<32;j++){
   m=init;m.b^=BIT(j);
   if((BIT(j)&(0x90|bit)))assert(b56_step(&m,&b56_specs[i],on)<0 && !m.writes);
   else assert(!b56_step(&m,&b56_specs[i],on));
  }
  m=init;m.ctl^=2;assert(b56_step(&m,&b56_specs[i],on)==-EIO && !m.writes);
 }
 printf("PASS 8 ordered sequences, %u regmap faults, 16 stuck ACK, 256 status toggles, 8 stale control\n",faults);
}
