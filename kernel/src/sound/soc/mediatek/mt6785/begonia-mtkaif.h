/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_MTKAIF_H
#define BEGONIA_MTKAIF_H
struct bk_window {
	int phase[3];
	unsigned int cycle[3];
};

/* All three synchronizers must complete and exhibit an edge. */
static inline int bk_edge(struct bk_window *w, int phase, unsigned int mon)
{
	int i, found = 0;

	if (phase < 0 || phase > 42 || (mon & 0x70000000) != 0x70000000)
		return -EINVAL;
	for (i = 0; i < 3; i++) {
		unsigned int n = (mon >> (4 * i)) & 15;

		if (!phase) {
			w->phase[i] = -1;
			w->cycle[i] = n;
		} else if (w->phase[i] < 0 && n != w->cycle[i]) {
			w->phase[i] = phase - 1;
		}
		found += w->phase[i] >= 0;
	}
	return found == 3 ? 0 : -EAGAIN;
}
#endif
