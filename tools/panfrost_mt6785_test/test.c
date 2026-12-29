// SPDX-License-Identifier: GPL-2.0-only
/* Exercise the actual C41 implementation. No device I/O. */
#include <assert.h>
#include <stdbool.h>
#include <errno.h>
#include <stdlib.h>
#include <stdio.h>
#include <limits.h>
#include <string.h>
typedef unsigned int u32;
struct device_node { struct device_node *peer; int cells, limit, count; } root, gpu, ram;
struct device { struct device_node *of_node; } dev = {&root};
static int holds;
static int of_property_count_u32_elems(struct device_node *n,const char *k)
{
	if(n==&root) return 1;
	return !strcmp(k,"regulator-coupled-with") ? n->cells : n->count;
}
#define of_find_property(n,k,p) of_property_count_u32_elems(n,k)
static int of_property_read_u32(struct device_node *n,const char *k,u32 *v)
{
	(void)k; *v=n->limit; return 0;
}
static struct device_node *of_parse_phandle(struct device_node *n,const char *k,int i)
{
	assert(!i);
	struct device_node *other=n==&root ? (!strcmp(k,"mali-supply")?&gpu:&ram) : n->peer;
	if(other) holds++;
	return other;
}
static void of_node_put(struct device_node *n){if(n) assert(--holds>=0);}
#define PANFROST_MT6785_HOST_TEST
#define min(x,y) ((x)<(y)?(x):(y))
#define max(x,y) ((x)>(y)?(x):(y))
struct regulator { int uv, vote, enabled; } g, s;
struct clk { unsigned long hz; } c;
struct dev_pm_opp { unsigned long hz, uv; } o;
struct panfrost_devfreq {
	struct regulator *mali, *sram;
	int mali_request, sram_request, rail_spread_uv;
	unsigned int nr_rates;
	struct { unsigned long hz, rounded, uv; } rates[64];
};
struct panfrost_device { struct clk *clock; struct panfrost_devfreq pfdevfreq; struct device *dev; } pf;
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define IS_ERR(v) (!(v))
#define PTR_ERR(v) (-ENOENT)
static struct dev_pm_opp table[3];
static int count, refs, unsupported, changed;
static int dev_pm_opp_get_opp_count(void *dev)
{
	assert(dev==pf.dev);
	return count + (changed && changed++>1);
}
static struct dev_pm_opp *dev_pm_opp_find_freq_ceil(void *dev,unsigned long *hz)
{
	assert(dev==pf.dev);
	for (int i=0;i<count && i<3;i++) if (table[i].hz>=*hz) {
		*hz=table[i].hz; refs++; return &table[i];
	}
	return NULL;
}
static void dev_pm_opp_put(struct dev_pm_opp *opp) { assert(opp && refs==1); refs--; }
static int regulator_is_supported_voltage(struct regulator *r,int v,int h)
{
	assert(v==h);
	return !((r==&s?2:1)==unsupported && v>800000);
}
static int seq, fault, late, deviation, syncs, reads, badread;
static void check(void)
{
	assert(s.uv >= g.uv && s.uv-g.uv <= pf.pfdevfreq.rail_spread_uv);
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
static int samples, drift_at, stopped_at;
static unsigned long clk_get_rate(struct clk *p)
{
	if (++samples == drift_at) {
		stopped_at = seq;
		return p->hz + 1;
	}
	return p->hz;
}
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
	pf=(struct panfrost_device){.clock=&c,.dev=&dev,
		.pfdevfreq={.mali=&g,.sram=&s,.mali_request=g.vote,.sram_request=s.vote}};
	table[0]=(struct dev_pm_opp){270000000,min(from,to)};
	table[1]=(struct dev_pm_opp){806000000,max(from,to)};
	count=2; unsupported=changed=0;
	samples=drift_at=seq=fault=badread=reads=deviation=0;
	assert(!mt6785_validate_table(&pf) && !refs);
}
static void finish(void)
{
	assert(!panfrost_mt6785_set_opp(&pf,&o,false));
	check();
	assert(g.uv==(int)o.uv && s.uv==mt6785_sram_uv(g.uv) && c.hz==o.hz-deviation);
	assert(g.vote==g.uv && s.vote==s.uv);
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
	int drifts=0;
	for(a=612500;a<=875000;a+=6250) for(b=612500;b<=875000;b+=6250) {
		init(a,b); finish(); n=samples;
		for(i=2;i<=n;i++) {
			init(a,b); drift_at=i; stopped_at=-1;
			int ret=panfrost_mt6785_set_opp(&pf,&o,false);
			assert((ret==-ESTALE || ret==-EIO) && stopped_at==seq);
			check(); drift_at=0; finish(); drifts++;
		}
	}
	printf("PASS: %d PLL drift stops and retry\n",drifts);
	init(612500,875000); deviation=400;
	assert(panfrost_mt6785_set_opp(&pf,&o,false)==-ERANGE && !seq);
	deviation=399; assert(panfrost_mt6785_set_opp(&pf,&o,false)==-ESTALE && !seq);
	assert(!mt6785_validate_table(&pf)); finish();
	init(612500,875000); g.enabled=0;
	assert(panfrost_mt6785_set_opp(&pf,&o,false)==-EIO && !seq);
	init(612500,875000); o.uv--;
	assert(panfrost_mt6785_set_opp(&pf,&o,false)==-ERANGE && !seq);
	init(875000,612500); s.uv=850000;
	assert(panfrost_mt6785_set_opp(&pf,&o,true)==-ERANGE && !seq);
	init(875000,612500); assert(!panfrost_mt6785_set_opp(&pf,&o,true));
	init(612500,875000); g.vote=pf.pfdevfreq.mali_request=862500; finish(); assert(syncs);
	for(i=0;i<10;i++) {
		init(875000,612500);
		switch(i) {
		case 0: count=0; break;
		case 1: count=65; break;
		case 2: count=3; break;
		case 3: table[0].hz++; break;
		case 4: table[1].hz++; break;
		case 5: table[1].uv--; break;
		case 6: table[0].uv=875000; table[1].uv=612500; break;
		case 7: unsupported=1; break;
		case 8: unsupported=2; break;
		case 9: changed=1; break;
		}
		assert(panfrost_mt6785_set_opp(&pf,&o,true)<0 && !seq && !refs && !pf.pfdevfreq.nr_rates);
	}
	init(612500,875000); o.uv-=6250;
	assert(panfrost_mt6785_set_opp(&pf,&o,false)==-ESTALE && !seq);
	init(612500,875000); o.hz--;
	assert(panfrost_mt6785_set_opp(&pf,&o,false)==-ESTALE && !seq);
	init(875000,612500); g.vote=s.vote=pf.pfdevfreq.mali_request=pf.pfdevfreq.sram_request=0;
	finish();
	puts("PASS: 10 table faults, runtime voltage/rate/rounding drift, selector and consumer vote convergence");
	printf("PASS: %d rail pairs, %d failed writes/readbacks + retry, %d syncs\n",pairs,errors,syncs);
	init(612500,875000);
	gpu=(struct device_node){&ram,1,100000,1};
	ram=(struct device_node){&gpu,1,100000,1};
	assert(mt6785_validate_table(&pf)==-ERANGE&&!seq&&!holds);
	ram.limit=125000;assert(mt6785_spread(&root)==-EINVAL&&!holds);
	gpu.limit=125000;ram.peer=&ram;assert(mt6785_spread(&root)==-EINVAL&&!holds);
	ram.peer=&gpu;gpu.cells=2;assert(mt6785_spread(&root)==-EINVAL&&!holds);
	gpu.cells=1;assert(mt6785_validate_table(&pf)==-ERANGE&&!seq&&!holds);
	pairs=0;
	for(int d=106250;d<=350000;d+=6250){
		gpu.limit=ram.limit=d+1;
		for(a=612500;a<=875000;a+=6250)for(b=612500;b<=875000;b+=6250){
			if(850000-min(a,b)>d)continue;
			init(a,b);assert(pf.pfdevfreq.rail_spread_uv==d&&!holds);
			finish();pairs++;
		}
	}
	printf("PASS: %d coupled transitions, malformed pairs and infeasible tables rejected\n",pairs);
}
