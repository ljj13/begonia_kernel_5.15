/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_CAMCAL_H
#define BEGONIA_CAMCAL_H
/* MT6785 S5KGW1 Sunny/Ofilm use 8-bit write ID A2. This is a
 * conservative lab window, NOT a claim of the actual EEPROM capacity.
 */
#define BC_LIMIT 4096U
#define BC_CHUNK 16U

typedef int (*bc_xfer)(void *, unsigned char *, unsigned char *, unsigned int);

static inline int bc_range(unsigned int size, unsigned int off, size_t n)
{
	return size && size <= BC_LIMIT && off < size && n && n <= size - off;
}

/* `tmp` is private workspace of 2*n bytes. Never return partial results. */
static inline int bc_read(void *ctx, bc_xfer xfer, unsigned int size,
			  unsigned int off, size_t n, void *out, unsigned char *tmp)
{
	unsigned int pass, pos, len, addr;
	unsigned char cmd[2];
	int ret;

	if (!bc_range(size, off, n))
		return -EINVAL;
	for (pass = 0; pass < 2; pass++) {
		for (pos = 0; pos < n; pos += len) {
			addr = off + pos;
			len = BC_CHUNK - (addr % BC_CHUNK);
			if (len > n - pos)
				len = n - pos;
			cmd[0] = addr >> 8;
			cmd[1] = addr;
			ret = xfer(ctx, cmd, tmp + pass * n + pos, len);
			if (ret != 2)
				return ret < 0 ? ret : -EIO;
		}
	}
	if (memcmp(tmp, tmp + n, n))
		return -EAGAIN;
	memcpy(out, tmp, n);
	return 0;
}
#endif
