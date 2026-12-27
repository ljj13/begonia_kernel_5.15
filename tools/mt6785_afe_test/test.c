// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdio.h>
#include <errno.h>
#include "mt6785-irq-filter.h"
int main(void)
{
	unsigned int i, j, mask;
	for (i = 0; i < 32; ++i) {
		for (j = 0; j < 32; ++j) {
			mask = mt6785_pending(0, 1U << i, 0, 1U << j, 0x87ffffffU);
			assert(mask == (i == j && (i < 27 || i == 31) ? 1U << i : 0));
			assert(!mt6785_pending(-EIO, ~0U, 0, ~0U, ~0U));
			assert(!mt6785_pending(0, ~0U, -ETIMEDOUT, ~0U, ~0U));
			assert(mt6785_period(mask, i) == !!mask);
		}
	}
	assert(!mt6785_period(~0U, -1));
	assert(!mt6785_period(~0U, 32));
	puts("PASS: 1024 enable/status pairs, read errors, invalid shifts");
}
