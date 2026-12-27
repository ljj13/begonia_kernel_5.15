/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MT6785_PQ_H
#define MT6785_PQ_H

/* Fixed routing; no DMA, LUT, round-corner address or CTM programming. */
struct pq_step { unsigned int offset, value; };

static inline int pq_plan(unsigned int w, unsigned int h, bool aal,
			  struct pq_step *steps)
{
	unsigned int size;
	int n = 0;

	if (!steps || !w || !h || w > 4095 || h > 4095)
		return -EINVAL;
	size = (w << 16) | h;
	steps[n++] = (struct pq_step){ 0x30, size };
	if (aal)
		steps[n++] = (struct pq_step){ 0x4d8, size };
	steps[n++] = (struct pq_step){ 0x20, 1 };
	return n;
}

static inline bool pq_window(unsigned long long base, unsigned long long len,
			     unsigned int expected, unsigned int offset,
			     unsigned int span, unsigned int subsys)
{
	return base == expected && len == 0x1000 && offset == (expected & 0xffff) &&
	       span == len && subsys == (expected >> 16) - 0x1400 + 1;
}
#endif
