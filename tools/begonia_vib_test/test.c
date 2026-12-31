// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stdio.h>
struct regulator { int fail, calls, on, vote, mismatch; };
static int step(struct regulator *r) { return ++r->calls == r->fail; }
static int regulator_is_enabled(struct regulator *r)
{
	return step(r) ? -EIO : (r->mismatch == 2 ? 0 : r->on);
}
static int regulator_set_voltage(struct regulator *r, int lo, int hi)
{
	assert(!r->on);
	assert((!lo && hi == INT_MAX) || (lo == 2800000 && hi == lo));
	if (step(r)) return -EIO;
	r->vote = lo;
	return 0;
}
static int regulator_get_voltage(struct regulator *r)
{
	return step(r) ? -EIO : r->vote - (r->mismatch == 1);
}
static int regulator_enable(struct regulator *r)
{
	assert(r->vote == 2800000 && !r->on);
	if (step(r)) return -EIO;
	r->on = 1;
	return 0;
}
static int regulator_disable(struct regulator *r)
{
	assert(r->on && r->vote == 2800000);
	if (step(r)) return -EIO;
	r->on = 0;
	return 0;
}
#include "begonia-vib.h"
int main(void)
{
	for (int i = 0; i <= 8; i++) {
		struct bv_state s = {0};
		struct regulator r = {.fail = i};
		int ret = bv_start(&s, &r);
		if (!ret) {
			assert(s.on && s.voted && r.on);
			assert(bv_start(&s, &r) == -EBUSY);
			ret = bv_stop(&s, &r);
		}
		assert(ret == (i ? -EIO : 0));
		if (i == 6) assert(s.on && s.voted && s.fault);
		if (i >= 7) assert(!s.on && s.voted && s.fault);
		assert(!bv_stop(&s, &r));
		assert(!s.on && !s.voted && !r.on && !r.vote);
		if (s.fault) assert(bv_start(&s, &r) == -EBUSY);
	}
	for (int i = 1; i <= 2; i++) {
		struct bv_state s = {0};
		struct regulator r = {.mismatch = i};
		assert(bv_start(&s, &r) == (i == 1 ? -ERANGE : -EIO));
		assert(s.fault && !s.on && !s.voted && !r.on && !r.vote);
	}
	struct regulator r = {.on = 1};
	struct bv_state s = {0};
	assert(bv_start(&s, &r) == -EBUSY && r.calls == 1 && r.on);
	s.voted = true;
	r.vote = BV_UV;
	assert(bv_stop(&s, &r) == -EBUSY && s.voted && s.fault && r.on);
	assert(bv_stop(&s, &r) == -EBUSY && r.vote == BV_UV && r.calls == 3);
	r.on = 0;
	assert(!bv_stop(&s, &r) && !s.voted && !r.vote && s.fault);
	puts("PASS: nominal, 8 I/O faults, 2 mismatches, prior owner, ambiguous enable");
}
