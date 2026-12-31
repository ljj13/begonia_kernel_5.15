// SPDX-License-Identifier: GPL-2.0-only
#include <limits.h>
#include "sim.inc"
#define NSEC_PER_MSEC 1000000
#define NSEC_PER_USEC 1000
struct bfg { struct bfg_adc adc; struct bfg_bus bus; u32 drift_mv, rfg, tune; };
static u64 clock_ns[2];
static int pos;
static u64 ktime_get_boottime_ns(void)
{
	assert(pos < 2);
	return clock_ns[pos++];
}
static s32 sign_extend32(u32 v, int bit)
{
	return (s32)(v << (31 - bit)) >> (31 - bit);
}
#include "sample.inc"

static int lost_on(void *ctx, unsigned reg, unsigned *out)
{
	struct sim *s = ctx;
	if (reg == BFG_ON_REG && s->n > 1)
		s->on = 0;
	return rd(ctx, reg, out);
}

static void freshness(bool temp, s64 elapsed, int expected)
{
	struct regmap map = {};
	struct bfg g = { .adc.map = &map };
	int value = -999;
	pos = 0;
	clock_ns[0] = 1000000000999999ULL;
	clock_ns[1] = clock_ns[0] + elapsed;
	assert((temp ? fg_read_temp : fg_read_voltage)(&g, &value) == expected);
	assert(pos == 2 && !g.adc.uncertain && map.count == (temp ? 3 : 1));
	assert(expected ? value == -999 : temp ? value == 250 : value == 4098000);
}

int main(void)
{
	struct sim s = { .on = 1 };
	struct bfg_bus b = { .ctx=&s, .read=lost_on, .update=wr, .wait=wait_ack };
	struct bfg_raw raw = { 1, 2, 3, 4 }, before = raw;
	/* Synthetic test input, never a board default. */
	struct bfg g = { .rfg = 37, .tune = 923 };
	int i, ua = 42;
	run(19, 0, 0, 0);
	assert(bfg_sample(&b, &raw) == -EIO && !b.dirty && !s.ctl && !s.on);
	assert(!memcmp(&raw, &before, sizeof(raw)));
	for (i = 0; i < 3; i++) {
		struct sim hw = { .on = 1 };
		struct bfg_raw sample;
		u64 start = 7, end = 8;
		g.bus = (struct bfg_bus){ .ctx=&hw, .read=rd, .update=wr, .wait=wait_ack };
		pos = 0;
		clock_ns[0] = 100000000;
		clock_ns[1] = i == 2 ? 99999999 : 160000000 + i;
		assert(fg_latch_window(&g, &sample, &start, &end) == (i ? -ESTALE : 0));
		assert(pos == 2 && !hw.ctl && !g.bus.dirty);
		assert(start == (i ? 7 : 100) && end == (i ? 8 : 160));
	}
	for (i = 0; i < 2; i++) {
		s64 limit = i ? 105000000 : 35500000;
		freshness(i, -1, -ESTALE);
		freshness(i, limit, 0);
		freshness(i, limit + 1, -ESTALE);
	}
	assert(fg_scale(&g, &raw, true, &ua) == -ENODATA && ua == 42);
	for (i = 0; i <= 65535; i++) {
		s64 n = i > 32767 ? i - 65535 : i;
		raw.instant = i;
		assert(!fg_scale(&g, &raw, false, &ua));
		assert(ua == n * 610352 / 100000 * 50 / 37 * 923 / 1000 * 100);
		raw.avg_lo = (u16)n;
		raw.avg_hi = n < 0 ? 0x8fff : 0x8000;
		assert(!fg_scale(&g, &raw, true, &ua));
		assert(ua == n * 305176 * 923 / 1000000 * 50 / 3700 * 100);
	}
	raw.avg_hi = 0x8800;
	raw.avg_lo = 0;
	assert(fg_scale(&g, &raw, true, &ua) == -ERANGE && ua == 0);
	puts("PASS FG_ON loss, 19th fault, 6 freshness boundaries, 65536 NOW/AVG pairs, overflow");
	return 0;
}
