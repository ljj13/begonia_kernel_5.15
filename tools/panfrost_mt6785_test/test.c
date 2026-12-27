// SPDX-License-Identifier: GPL-2.0-only
/* Exercise the actual C41 implementation. No device I/O. */
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
#include <stdlib.h>
#include <stdio.h>
#define PANFROST_MT6785_HOST_TEST
#define min(x,y) ((x)<(y)?(x):(y))
#define max(x,y) ((x)>(y)?(x):(y))
struct regulator { int uv, vote, enabled; } g, s;
struct clk { unsigned long hz; } c;
struct dev_pm_opp { unsigned long hz, uv; } o;
struct panfrost_devfreq { struct regulator *mali, *sram; int mali_request, sram_request; };
struct panfrost_device { struct clk *clock; struct panfrost_devfreq pfdevfreq; } pf;
static int seq, fault, late, deviation, syncs, reads, badread;
static void check(void)
{
	assert(s.uv >= g.uv && s.uv-g.uv <= 350000);
	assert(s.uv >= 850000 && s.uv <= 975000);
	assert(g.uv >= 612500 && g.uv <= 875000);
}
static int regulator_set_voltage(struct regulator *r, int v, int h)
{
	assert(v==h && v%6250==0);
	if (++seq==fault && !late) return -EIO;
	r->uv=v;
	check();
	if (seq==fault) return -EIO;
	r->vote=v;
	return 0;
}
static int regulator_sync_voltage(struct regulator *r)
{
	syncs++;
	return regulator_set_voltage(r,r->vote,r->vote);
}
static int regulator_get_voltage(struct regulator *r) { return ++reads==badread ? -EIO : r->uv; }
static int regulator_is_enabled(struct regulator *r) { return r->enabled; }
static void usleep_range(unsigned a,unsigned b) { assert(a>=52 && b==a+30); }
static unsigned long clk_get_rate(struct clk *p) { return p->hz; }
static long clk_round_rate(struct clk *p,unsigned long hz) { (void)p; return hz-deviation; }
static int clk_set_rate(struct clk *p,unsigned long hz)
{
	if (++seq==fault && !late) return -EIO;
	if (hz>p->hz) assert(g.uv==(int)o.uv && s.uv==max(850000,g.uv+100000));
	p->hz=hz-deviation;
	return seq==fault ? -EIO : 0;
}
static unsigned long dev_pm_opp_get_freq(struct dev_pm_opp *p) { return p->hz; }
static unsigned long dev_pm_opp_get_voltage(struct dev_pm_opp *p) { return p->uv; }
#include "panfrost_mt6785.c"
static void init(int from,int to)
{
	g=(struct regulator){from,from,1};
	s=(struct regulator){mt6785_sram_uv(from),mt6785_sram_uv(from),1};
	c.hz=from>to?806000000:270000000;
	o=(struct dev_pm_opp){from>to?270000000:806000000,to};
	pf=(struct panfrost_device){&c,{&g,&s,g.vote,s.vote}};
	seq=fault=badread=reads=deviation=0;
}
static void finish(void)
{
	assert(!panfrost_mt6785_set_opp(&pf,&o,false));
	check();
	assert(g.uv==(int)o.uv && s.uv==mt6785_sram_uv(g.uv) && c.hz==o.hz-deviation);
}
int main(void)
{
	int a,b,i,n,m,pairs=0,errors=0;
	for(a=612500;a<=875000;a+=6250) for(b=612500;b<=875000;b+=6250) {
		init(a,b); finish(); n=seq; m=reads; pairs++;
		for(i=1;i<=n;i++) for(late=0;late<2;late++) {
			init(a,b); fault=i;
			assert(panfrost_mt6785_set_opp(&pf,&o,false)==-EIO && seq==i);
			check(); fault=0; finish(); errors++;
		}
		for(i=1;i<=m;i++) {
			init(a,b); badread=i;
			assert(panfrost_mt6785_set_opp(&pf,&o,false)==-EIO);
			check(); badread=0; finish(); errors++;
		}
	}
	init(612500,875000); deviation=400;
	assert(panfrost_mt6785_set_opp(&pf,&o,false)==-ERANGE && !seq);
	deviation=399; finish();
	init(612500,875000); g.enabled=0;
	assert(panfrost_mt6785_set_opp(&pf,&o,false)==-EIO && !seq);
	init(612500,875000); o.uv--;
	assert(panfrost_mt6785_set_opp(&pf,&o,false)==-ERANGE && !seq);
	init(875000,612500); s.uv=850000;
	assert(panfrost_mt6785_set_opp(&pf,&o,true)==-ERANGE && !seq);
	init(875000,612500); assert(!panfrost_mt6785_set_opp(&pf,&o,true));
	init(612500,875000); g.vote=pf.pfdevfreq.mali_request=862500; finish(); assert(syncs);
	printf("PASS: %d rail pairs, %d failed writes/readbacks + retry, %d syncs\n",pairs,errors,syncs);
}
