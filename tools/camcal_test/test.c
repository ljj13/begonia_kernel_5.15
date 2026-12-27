// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "begonia-camcal.h"

static unsigned char dst[BC_LIMIT], tmp[BC_LIMIT * 2], data[BC_LIMIT];
static unsigned int calls, fault, cursor, begin, end;
static int mode;

static int xfer(void *ctx, unsigned char *cmd, unsigned char *out, unsigned int n)
{
	unsigned int addr = (cmd[0] << 8) | cmd[1];

	assert(!ctx && addr == cursor && n && n <= 16 && addr + n <= end);
	assert(addr / 16 == (addr + n - 1) / 16);
	cursor = addr + n == end ? begin : addr + n;
	memcpy(out, data + addr, n);
	if (++calls == fault) {
		if (mode == 2)
			out[n - 1] ^= 1;
		return mode;
	}
	return 2;
}

static int run(unsigned int off, unsigned int n)
{
	calls = 0;
	begin = cursor = off;
	end = off + n;
	memset(dst, 0x5a, sizeof(dst));
	return bc_read(NULL, xfer, BC_LIMIT, off, n, dst, tmp);
}

int main(void)
{
	unsigned int i, j, cases = 0;

	for (i = 0; i < BC_LIMIT; i++)
		data[i] = i ^ (i >> 8);
	for (i = 0; i < BC_LIMIT; i++) {
		for (j = 1; j <= 33 && j + i <= BC_LIMIT; j++) {
			assert(run(i, j) == 0 && !memcmp(dst, data + i, j));
			assert(calls == 2 * ((i % 16 + j + 15) / 16));
			cases++;
		}
	}
	assert(!run(0, BC_LIMIT) && calls == 512 && !memcmp(dst, data, BC_LIMIT));
	assert(!bc_range(BC_LIMIT, 1, SIZE_MAX) && !bc_range(0, 0, 1));
	assert(!bc_range(4097, 0, 1) && !bc_range(4096, UINT32_MAX, 1));
	assert(run(0, 0) == -EINVAL && !calls);
	assert(run(4095, 2) == -EINVAL && !calls);
	for (fault = 1; fault <= 512; fault++) {
		for (mode = -1; mode <= 2; mode++) {
			int expected = mode < 0 ? mode : (mode == 2 ? -EAGAIN : -EIO);

			assert(run(0, BC_LIMIT) == expected);
			assert(calls == (mode == 2 ? 512 : fault));
			for (j = 0; j < BC_LIMIT; j++)
				assert(dst[j] == 0x5a);
		}
	}
	printf("PASS %u windows, full 4KiB, 2048 faults, bounds and atomic output\n", cases);
}
