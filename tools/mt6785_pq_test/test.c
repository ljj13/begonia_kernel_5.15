// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include "mt6785_pq.h"

int main(void)
{
	struct pq_step p[3];
	unsigned bases[] = { 0x1400f000, 0x14010000, 0x14011000, 0x14021000, 0x14012000 };
	unsigned i, b, sub, n;

	for (i = 0; i < 5; i++) {
		b = bases[i];
		sub = i == 0 ? 1 : i == 3 ? 3 : 2;
		assert(pq_window(b, 4096, b, b & 65535, 4096, sub));
		assert(!pq_window(b + 4096, 4096, b, b & 65535, 4096, sub));
		assert(!pq_window(b, 2048, b, b & 65535, 4096, sub));
		assert(!pq_window(b, 4096, b, (b & 65535) + 1, 4096, sub));
		assert(!pq_window(b, 4096, b, b & 65535, 4095, sub));
		assert(!pq_window(b, 4096, b, b & 65535, 4096, sub + 1));
		assert(!pq_window(b, 4096, b, b & 65535, 4096, sub + 256));
		n = pq_plan(1080, 2340, i == 1, p);
		assert(n == (i == 1 ? 3U : 2U));
		assert(p[0].offset == 0x30 && p[0].value == 0x04380924);
		if (i == 1) assert(p[1].offset == 0x4d8 && p[1].value == p[0].value);
		assert(p[n-1].offset == 0x20 && p[n-1].value == 1);
	}
	for (i = 0; i < 65536; i++) {
		assert((pq_plan(i, 2340, false, p) > 0) == (i > 0 && i < 4096));
		assert((pq_plan(1080, i, true, p) > 0) == (i > 0 && i < 4096));
	}
	puts("PASS: five PQ windows, 30 malformed resources, 131072 size cases, relay ordering");
}
