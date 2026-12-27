// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include "begonia-dvfs.h"

struct regs { int value[2], writes, fail, mode; };
static int read_uv(void *ctx, bool ram)
{
	struct regs *r = ctx;
	return r->value[ram];
}
static int write_uv(void *ctx, bool ram, int uv)
{
	struct regs *r = ctx;
	bool fail = ++r->writes == r->fail;
	if (!fail || r->mode == 1) r->value[ram] = uv;
	assert(b43_valid(r->value[0], r->value[1]));
	return fail && r->mode != 2 ? -EIO : 0;
}
int main(void)
{
	struct regs r;
	struct b43_io io = { &r, read_uv, write_uv };
	int a, b, s, t, i, j, count, pairs = 0, faults = 0;
	for (a = 600000; a <= 1018750; a += 6250)
	for (s = 850000; s <= 1118750; s += 6250) {
		if (!b43_valid(a, s)) continue;
		for (b = 600000; b <= 1018750; b += 6250) {
			t = b < 750000 ? 850000 : b + 100000;
			r = (struct regs){ .value = {a, s} };
			assert(!b43_track(&io, b, t));
			assert(r.value[0] == b && r.value[1] == t);
			count = r.writes;
			assert(!b43_track(&io, a, s));
			assert(r.value[0] == a && r.value[1] == s);
			pairs++;
			for (i = 1; i <= count; i++) for (j = 0; j < 3; j++) {
				r = (struct regs){ .value = {a, s}, .fail = i, .mode = j };
				assert(b43_track(&io, b, t) == -EIO);
				assert(r.writes == i);
				assert(!b43_track(&io, a, s));
				assert(r.value[0] == a && r.value[1] == s);
				faults++;
			}
		}
	}
	r = (struct regs){ .value = {600000, 856250} };
	assert(b43_track(&io, 600000, 850000) == -EIO && !r.writes);
	assert(b43_track(&io, 1025000, 1118750) == -ERANGE && !r.writes);
	printf("PASS: %d selector transitions + reverse, %d injected faults and recovery\n", pairs, faults);
}
