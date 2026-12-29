// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
#include <stdio.h>
#define BIT(n) (1U<<(n))
#define ARRAY_SIZE(a) (sizeof(a)/sizeof(*(a)))
struct regmap { unsigned r[256]; };
struct regulator { int uv, count; };
struct clk { int count; };
static unsigned calls, fail, stuck, bus, lost;
static struct regmap spm, infra;
static struct regulator gpu, sram;
static struct clk clk;
#define MAY_FAIL() do { if (++calls==fail) return -EIO; } while (0)
static int regulator_get_voltage(struct regulator *r){MAY_FAIL();return r->uv;}
static int regulator_is_enabled(struct regulator *r){MAY_FAIL();return r->count;}
static int regulator_enable(struct regulator *r){MAY_FAIL();assert(!r->count);if(r==&sram)assert(gpu.count&&clk.count);r->count++;return 0;}
static int regulator_disable(struct regulator *r){MAY_FAIL();assert(r->count);if(r==&gpu)assert(!sram.count&&!clk.count);r->count--;return 0;}
static int clk_prepare_enable(struct clk *c){MAY_FAIL();assert(gpu.count&&!c->count);c->count++;return 0;}
static void clk_disable_unprepare(struct clk *c){assert(c->count&&!sram.count);c->count--;}
static int regmap_read(struct regmap *m,unsigned reg,unsigned *v){MAY_FAIL();assert(!(reg%4)&&reg<1024);*v=m->r[reg/4];return 0;}
static int regmap_write(struct regmap *m,unsigned reg,unsigned v)
{
 static const unsigned order[]={0x2a4,0x2ac,0x2a8,0x2a0};
 MAY_FAIL();assert(m==&infra&&bus<4&&reg==order[bus]);
 assert(v==((bus==0||bus==3)?0x600000:0x380000));
 if(bus>=2&&stuck!=bus+1)m->r[(bus==2?0x258:0x228)/4]=v;
 bus++;return 0;
}
static int regmap_update_bits(struct regmap *m,unsigned reg,unsigned mask,unsigned v)
{
 unsigned bit=0,*w=&m->r[reg/4];
 MAY_FAIL();assert(m==&spm&&gpu.count&&clk.count&&!(v&~mask));
 switch(reg){case 0x328:bit=4;assert(!(mask&0x300));break;case 0x32c:bit=7;assert(sram.count);break;
 case 0x330:bit=20;break;case 0x334:bit=22;break;case 0x338:bit=23;break;case 0x350:bit=13;break;default:assert(0);}
 *w=(*w&~mask)|v;
 if(reg==0x32c&&mask==0x300&&v)assert(bus==4);
 if(stuck!=1)*w=(*w&~0x3000)|((*w&0x300)<<4);
 if((*w&12)==12)m->r[0x160/4]|=BIT(bit);
 if(!(*w&12))m->r[0x160/4]&=~BIT(bit);
 if(stuck!=2)m->r[0x164/4]=m->r[0x160/4];
 if(lost&&reg==0x32c)m->r[0x164/4]&=~BIT(4);
 return 0;
}
#define regmap_read_poll_timeout(m,r,v,c,i,t) ({int rc=regmap_read(m,r,&v);rc?rc:((c)?0:-ETIMEDOUT);})
#define read_poll_timeout(fn,v,c,i,t,s,...) ({v=fn(__VA_ARGS__);(c)?0:-ETIMEDOUT;})
#include "begonia-mfg-chain.h"
static struct b57_hw hw;
static void init(void)
{
 calls=fail=stuck=bus=lost=0;
 gpu=(struct regulator){750000,0};sram=(struct regulator){850000,0};clk.count=0;
 infra=(struct regmap){0};spm=(struct regmap){0};
 spm.r[0x328/4]=0x12;spm.r[0x32c/4]=0x3312;
 for(unsigned i=0;i<4;i++)spm.r[b56_specs[i].reg/4]=0x1112;
 hw=(struct b57_hw){&spm,&infra,&gpu,&sram,&clk,false};
}
static int run(void)
{
 unsigned id[]={5,4,0,1,2,3,3,2,1,0,4,5};
 for(unsigned i=0;i<12;i++){
  int rc=b57_transition(&hw,id[i],i<6);
  if(rc){unsigned saved=calls;assert(hw.fault);for(unsigned k=0;k<6;k++)assert(b57_transition(&hw,k,false)==-EIO);assert(calls==saved);return rc;}
 }
 assert(!hw.fault&&!gpu.count&&!sram.count&&!clk.count&&bus==4&&!spm.r[0x160/4]);return 0;
}
int main(void)
{
 init();assert(!run());unsigned n=calls;
 for(unsigned i=1;i<=n;i++){init();fail=i;assert(run()==-EIO);}
 for(unsigned i=1;i<=4;i++){init();stuck=i;assert(run()==-ETIMEDOUT);}
 init();lost=1;assert(run()==-ETIMEDOUT&&gpu.count&&sram.count&&clk.count);
 init();spm.r[0x164/4]=BIT(13);assert(run()==-EAGAIN&&!gpu.count);
 for(int uv=612500;uv<=875000;uv+=6250){
  init();gpu.uv=uv;sram.uv=uv<750000?850000:uv+100000;assert(!run());
  init();gpu.uv=uv;sram.uv=(uv<750000?850000:uv+100000)+1;assert(run()==-ERANGE&&!gpu.count);
 }
 printf("PASS 43 six-domain cycles, 43 bad selector pairs, %u operation faults, 4 ACK stalls, lost parent and stale child\n",n);
}
