// SPDX-License-Identifier: GPL-2.0-only
/* stdin: unmodified raw /chosen/atag,videolfb from the CSOT board. */
#include <assert.h>
#include <stdio.h>
#include <stdbool.h>
#include <string.h>
#include "nvt_e72.h"
int main(void)
{
	unsigned char tag[56];
	int i, b;

	assert(fread(tag, 1, sizeof(tag), stdin) == sizeof(tag));
	assert(getchar() == EOF && !ferror(stdin));
	assert(nvt_e72_csot(tag, 56) && !nvt_e72_csot(NULL, 56));
	for (i = -1; i < 65536; ++i)
		assert(nvt_e72_csot(tag, i) == (i == 56));
	for (i = 0; i < 56; ++i)
		for (b = 1; b <= 255; ++b) {
			tag[i] ^= b;
			assert(nvt_e72_csot(tag, 56) ==
			       (i < 8 || (i >= 12 && i < 20) || i >= 54));
			tag[i] ^= b;
		}
	puts("PASS real LK tag, 65537 lengths and 14280 mutations; not a panel measurement");
}
