// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <linux/begonia_spi5_pad.h>

int main(void)
{
	struct begonia_pad p[6] = {};
	unsigned int bits, pass = 0;
	int i;
	for (bits = 0; bits < (1U << 18); bits++) {
		int ok = 1;
		for (i = 0; i < 6; i++) {
			p[i].mode = (bits >> (i * 3)) & 7;
			ok &= p[i].mode == (i < 2 ? 0 : 5);
		}
		p[1].dir = p[1].dout = p[4].ies = 1;
		assert((begonia_spi5_ready(p) == 0) == ok);
		pass += ok;
	}
	assert(pass == 1);
	for (i = 0; i < 6; i++)
		p[i].mode = i < 2 ? 0 : 5;
	for (bits = 0; bits < 16; bits++) {
		p[0].dir = bits & 1;
		p[1].dir = (bits >> 1) & 1;
		p[1].dout = (bits >> 2) & 1;
		p[4].ies = (bits >> 3) & 1;
		assert((begonia_spi5_ready(p) == 0) == (bits == 14));
	}
	puts("PASS 262144 mode tuples, 16 direction/reset/MISO combinations");
}
