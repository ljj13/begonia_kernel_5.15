// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include "begonia-mtkaif.h"

int main(void)
{
	struct bk_window w;
	int a, b, c, i, n = 0;

	for (a = 1; a <= 42; a++)
	for (b = 1; b <= 42; b++)
	for (c = 1; c <= 42; c++) {
		for (i = 0; i <= 42; i++) {
			unsigned int mon = 0x70000f12 ^ (i >= a) ^ ((i >= b) << 4) ^ ((i >= c) << 8);
			int done = i >= a && i >= b && i >= c;

			assert(bk_edge(&w, i, mon) == (done ? 0 : -EAGAIN));
		}
		assert(w.phase[0] == a-1 && w.phase[1] == b-1 && w.phase[2] == c-1);
		assert(w.cycle[0] == 2 && w.cycle[1] == 1 && w.cycle[2] == 15);
		n++;
	}
	for (i = 0; i <= 42; i++)
		assert(bk_edge(&w, i, 0x70000000) == -EAGAIN);
	for (i = 0; i < 7; i++)
		assert(bk_edge(&w, 1, i << 28) == -EINVAL);
	assert(bk_edge(&w, -1, 0x70000000) == -EINVAL);
	assert(bk_edge(&w, 43, 0x70000000) == -EINVAL);
	printf("PASS %d three-lane edges, stuck monitor, missing done and invalid phases\n", n);
}
