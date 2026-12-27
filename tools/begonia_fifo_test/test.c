// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
static uint64_t get_unaligned_le64(const void *p) { uint64_t n; memcpy(&n,p,8); return n; }
static uint32_t get_unaligned_le32(const void *p) { uint32_t n; memcpy(&n,p,4); return n; }
#include "begonia-fifo.h"
int main(void)
{
	unsigned int slots, r, w, total = 0;
	unsigned char f[44] = {0};
	int v = 999;
	for (slots = 2; slots <= 128; slots++)
	for (r = 0; r < slots; r++)
	for (w = 0; w < slots; w++) {
		struct bf_cursor c = {r*44,w*44,slots*44};
		int n = bf_count(c, c.size);
		unsigned int pos = c.wp;
		assert(n == (int)((slots+w-r)%slots));
		while (n--) pos = bf_prev(pos,c.size);
		assert(pos == c.rp);
		assert(bf_count(c,c.size-1) == -EINVAL);
		c.wp++;
		assert(bf_count(c,BF_MAX) == -EINVAL);
		total++;
	}
	assert(bf_count((struct bf_cursor){0,0,0},0) == -EINVAL);
	assert(bf_count((struct bf_cursor){0,0,BF_MAX+44},~0U) == -EINVAL);
	assert(bf_count((struct bf_cursor){88,0,88},88) == -EINVAL);
	assert(bf_sample(f,0,0,1,&v) == -ENODATA && v==999);
	f[4]=42; f[1]=1;
	assert(bf_sample(f,0,0,42,&v) == -ENOENT);
	f[1]=0;
	assert(bf_sample(f,0,0,41,&v) == -ENODATA);
	assert(bf_sample(f,0,0,1000000043ULL,&v) == -ENODATA);
	memset(f+20,255,4);
	assert(!bf_sample(f,0,2,43,&v) && v==-1);
	assert(bf_sample(f,0,3,43,&v) == -EINVAL);
	f[0]=7;
	assert(!bf_sample(f,7,0,43,&v) && v==1);
	f[12]=1;
	assert(!bf_sample(f,7,0,43,&v) && v==0);
	f[12]=2;
	assert(bf_sample(f,7,0,43,&v)==-EBADMSG);
	printf("PASS %u cursor pairs; invalid offsets, stale timestamps, flush, signed axis and proximity\n",total);
}
