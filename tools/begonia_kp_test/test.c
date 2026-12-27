// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <linux/input-event-codes.h>
#include "begonia-kp.h"

int main(void)
{
	unsigned int i, old, mem, held, changed, map[72] = {115, 114};

	assert(!bkp_validate(map, 72, 1024, 0));
	for (i = 0; i < 72; i++) {
		map[i] ^= 1;
		assert(bkp_validate(map, 72, 1024, 0) == -EINVAL);
		map[i] ^= 1;
	}
	assert(bkp_validate(NULL, 72, 1024, 0) == -EINVAL);
	assert(bkp_validate(map, 71, 1024, 0) == -EINVAL);
	assert(bkp_validate(map, 73, 1024, 0) == -EINVAL);
	assert(bkp_validate(map, 72, 1024, 1) == -EINVAL);
	assert(bkp_validate(map, 72, 0, 0) == -EINVAL);
	for (old = 0; old < 4; old++) {
		for (mem = 0; mem <= 65535; mem++) {
			held = old;
			changed = bkp_changes(&held, mem);
			assert(held == 3 - mem % 4);
			assert((old ^ changed) == held);
			assert(!bkp_changes(&held, mem | 0xffff0000));
		}
	}
	puts("PASS: 262144 transitions, duplicate suppression, 77 rejected mappings");
}
