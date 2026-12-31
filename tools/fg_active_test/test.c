// SPDX-License-Identifier: GPL-2.0-only
/* Build with -I../../kernel/src/drivers/power/supply -I../battery_test/shim */
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#include <asm-generic/errno.h>
#include "begonia_battery_calc.h"
#include "begonia_fg_txn.h"
struct sim { unsigned int ctl, on; int n, fail, timeout, lost, ignored; };
static int err(struct sim *s) { return ++s->n == s->fail ? -EIO : 0; }
static int rd(void *p, unsigned int r, unsigned int *v)
{
	struct sim *s = p;
	if (err(s)) return -EIO;
	switch (r) {
	case BFG_ON_REG: *v = s->on; break;
	case BFG_CTL: *v = s->ctl & ~(s->lost ? BFG_ACK : 0); break;
	case 0xd16: *v = 0x0123; break;
	case 0xd18: *v = 0xfedc; break;
	case 0xd8a: *v = 0xff5f; break;
	case 0xd2c: *v = 0xbeef; break;
	case 0xd2e: *v = 0x8200; break;
	default: assert(0);
	}
	return 0;
}
static int wr(void *p, unsigned int r, unsigned int mask, unsigned int v)
{
	struct sim *s = p;
	unsigned int *reg = r == BFG_CTL ? &s->ctl : &s->on;
	assert((r == BFG_CTL && mask == 9) || (r == BFG_ON_REG && mask == 1));
	if (!v && s->ignored == (int)r) return 0;
	*reg = (*reg & ~mask) | v;
	return err(s); /* uncertain write reached device */
}
static int wait_ack(void *p, int requested)
{
	struct sim *s = p;
	if (err(s)) return -EIO;
	if (s->timeout == requested + 1) return -ETIMEDOUT;
	assert((s->ctl & 9) == (requested ? 1 : 8));
	s->ctl = (s->ctl & ~BFG_ACK) | (requested ? BFG_ACK : 0);
	return 0;
}
static void run(int fail, int timeout, int lost, int already)
{
	struct sim s = { .on = 6 + already, .ctl = 0x40, .fail = fail, .timeout = timeout, .lost = lost };
	struct bfg_bus b = { .ctx=&s, .read=rd, .update=wr, .wait=wait_ack };
	struct bfg_raw raw = { 0 }, empty = { 0 };
	int ret = bfg_start(&b);
	if (!ret) ret = bfg_sample(&b, &raw);
	if (fail || timeout || lost) {
		assert(ret < 0 && !memcmp(&raw, &empty, sizeof(raw)));
		s.timeout = s.fail = s.lost = 0;
		if (s.on & 1) assert(!bfg_sample(&b, &raw));
	} else {
		assert(!ret && raw.car == 0xfedc0123 && raw.instant == 0xff5f);
		assert(raw.avg_lo == 0xbeef && raw.avg_hi == 0x8200);
	}
	assert(!bfg_stop(&b) && !b.dirty && !b.restore_off);
	assert(s.ctl == 0x40 && s.on == 6u + already);
}
#define BIT(n) (1u << (n))
struct regmap { int ch, phase, stale, never, bad, count, drift, fail_read; };
static int regmap_write(struct regmap *m, int r, unsigned int v)
{
	assert(r == 0x1108 && (v == 1 || v == 8 || v == 2048));
	m->ch = __builtin_ctz(v); m->phase = 1;
	return m->bad == ++m->count ? -EIO : 0;
}
static int regmap_read(struct regmap *m, int r, unsigned int *v)
{
	int ch = (r - 0x1088) / 2;
	if (m->fail_read) return -EIO;
	*v = 0x8000 | (ch == 0 ? 21320 : ch == 11 ? 2549 + (m->count == 3 ? m->drift : 0) : 749);
	if (m->phase && m->ch == ch && !m->stale && (m->phase++ == 1 || m->never))
		*v &= 0x7fff;
	return 0;
}
#define regmap_read_poll_timeout(m,r,v,c,d,t) ({ int i; for(i=0;i<(t)/(d);i++){regmap_read(m,r,&(v));if(c)break;} i==(t)/(d)?-ETIMEDOUT:0; })
#define usleep_range(a,b) ((void)0)
#include "begonia_fg_adc.h"
int main(void)
{
	struct sim s = { .ctl = BFG_ACK };
	struct bfg_bus b = { .ctx=&s, .read=rd, .update=wr, .wait=wait_ack };
	int i;
	assert(bfg_start(&b) == -EBUSY && s.n == 1 && s.ctl == BFG_ACK);
	for (i = 0; i <= 18; i++) run(i, 0, 0, 0);
	run(0, 1, 0, 0); run(0, 2, 0, 0); run(0, 0, 1, 0); run(0, 0, 0, 1);
	s.ctl = 0; s.ignored = BFG_CTL;
	struct bfg_raw raw = { .car=123 };
	assert(!bfg_start(&b));
	assert(bfg_sample(&b,&raw)==-EIO && b.dirty && raw.car==123);
	s.ignored = BFG_ON_REG;
	assert(!bfg_sample(&b,&raw) && !b.dirty);
	assert(bfg_stop(&b)==-EIO && b.restore_off);
	s.ignored = 0;
	assert(!bfg_stop(&b) && !b.restore_off);
	for (i=0; i<=4; i++) {
		struct regmap m = { .bad=i, .drift=i==4?10:0 };
		struct bfg_adc adc = { .map=&m };
		struct bfg_ntc_sample t = { -1,-1,-1,-1,-1 };
		int rc=bfg_ntc_sample(&adc,5,&t);
		if (!i) {
			assert(!rc && m.count==3 && t.first_mv==2800 && t.last_mv==2800);
			assert(t.ntc_mv==822 && t.ohms==822*BEGONIA_BAT_TEMP_PULLUP_OHM/1978);
			assert(t.tenths>=230 && t.tenths<=260);
		} else {
			assert(rc==(i==4?-EAGAIN:-EIO));
			assert(t.first_mv==-1 && t.last_mv==-1 && t.ntc_mv==-1 && t.ohms==-1 && t.tenths==-1);
		}
	}
	puts("PASS NTC single bracket: 3 conversions, 3 strobe failures and drift rejection");
	for (i=0; i<8; i++) {
		struct regmap m = { .stale=i==1, .never=i==2, .bad=i-2, .drift=i==6?10:0, .fail_read=i==7 };
		struct bfg_adc adc = { .map=&m };
		int t=-999, ret=bfg_temperature(&adc,0,&t), count=m.count;
		if (!i) { assert(!ret && count==3 && t>=230 && t<=260); continue; }
		assert(t==-999 && ret==(i<3?-ETIMEDOUT:i==6?-EAGAIN:-EIO));
		m.stale=m.never=m.bad=m.fail_read=0;
		if (i<=5) {
			assert(adc.uncertain && bfg_convert(&adc,0,&t)==-EIO);
			assert(m.count==count && t==-999);
		} else assert(!adc.uncertain && !bfg_convert(&adc,0,&t) && t==4098);
	}
	for (i=-2549; i<=1546; i++) {
		struct regmap m = { .drift=i };
		struct bfg_adc adc = { .map=&m };
		int t=-999, mv=(2549+i)*4500/4096, ret=bfg_temperature(&adc,5,&t);
		assert(ret == (mv<2500 || mv>3100 ? -ERANGE : mv<2795 || mv>2805 ? -EAGAIN : 0));
		assert(!adc.uncertain && (ret ? t==-999 : t>=230 && t<=260));
	}
	puts("PASS 18 FG faults, ignored clear/off, 4096 VBIF codes, timeout quarantine, independent VBAT");
}
