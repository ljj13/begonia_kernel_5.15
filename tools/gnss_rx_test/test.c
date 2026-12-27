// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include <errno.h>
#include "begonia-gnss.h"
#include "begonia-gnss-rx.h"

/* Byte continuity test; not a GNSS sentence or position fix. */
struct stream {
	unsigned char bytes[1024];
	int offered, taken, reads, limit, error;
};
static int recv_bytes(void *ctx, unsigned int channel, unsigned char *p, unsigned int n)
{
	struct stream *s = ctx;
	assert(channel == 2 && n == 512);
	s->reads++;
	if (s->offered > 0 && s->offered <= (int)n)
		memcpy(p, s->bytes, s->offered);
	return s->offered;
}
static int push(void *ctx, const unsigned char *p, unsigned int n)
{
	struct stream *s = ctx;
	assert(n && n <= 512 && s->taken + n <= 512);
	assert(!memcmp(p, s->bytes + s->taken, n));
	if (s->error)
		return s->error;
	if (n > (unsigned int)s->limit)
		n = s->limit;
	s->taken += n;
	return n;
}
int main(void)
{
	struct stream s = {};
	struct begonia_gnss_link l = { .ctx = &s, .recv = recv_bytes };
	struct bgn_rx rx = {};
	int cases = 0;
	for (int i = 0; i < 512; i++)
		s.bytes[i] = (i * 37) ^ (i >> 8);
	for (int len = 1; len <= 512; len++) {
		for (int split = 0; split <= len; split++) {
			s.offered = len;
			s.limit = split;
			s.reads = s.taken = 0;
			assert(bgn_pump(&rx, &l, push, &s) == split);
			if (split != len) {
				s.limit = 0;
				assert(!bgn_pump(&rx, &l, push, &s));
				s.limit = 512;
				assert(bgn_pump(&rx, &l, push, &s) == len - split);
			}
			assert(s.taken == len && s.reads == 1 && rx.pos == rx.len);
			cases++;
		}
	}
	s.offered = -EAGAIN;
	assert(!bgn_pump(&rx, &l, push, &s));
	s.offered = 0;
	assert(!bgn_pump(&rx, &l, push, &s));
	s.offered = -ENOLINK;
	assert(bgn_pump(&rx, &l, push, &s) == -ENOLINK);
	s.offered = 513;
	assert(bgn_pump(&rx, &l, push, &s) == -EOVERFLOW);
	s.offered = 512; s.taken = 0; s.error = -ENODEV;
	assert(bgn_pump(&rx, &l, push, &s) == -ENODEV && !rx.pos);
	s.error = 513;
	assert(bgn_pump(&rx, &l, push, &s) == -EOVERFLOW && !rx.pos);
	rx.pos = 513;
	assert(bgn_pump(&rx, &l, push, &s) == -EIO);
	rx.len = 514;
	assert(bgn_pump(&rx, &l, push, &s) == -EIO);
	printf("PASS %d FIFO splits, 8 idle/error/bounds cases\n", cases);
}
