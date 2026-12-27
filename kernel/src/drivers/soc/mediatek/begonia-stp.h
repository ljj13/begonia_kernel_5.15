/* SPDX-License-Identifier: GPL-2.0-only */
/* BTIF mandatory mode only, stp_core.c 91d9e26ce3f7:1163-1181.
 * Channel zero is a byte stream. STP boundaries do not delimit H4.
 * The zero trailer is padding, NOT an integrity check. Caller serializes
 * and discards the whole state on a framing or consumer error.
 */
#ifndef BEGONIA_STP_H
#define BEGONIA_STP_H
#define BST_MAX 4095U
struct bst_rx {
	unsigned int pos, len, have, need;
	unsigned char *h4;
	unsigned int cap;
	int error;
};

typedef int (*bst_emit)(void *, const unsigned char *, unsigned int);

static inline int bst_wrap(unsigned char *dst, unsigned int cap,
			   const unsigned char *src, unsigned int len)
{
	if (!len || len > BST_MAX || cap < len + 6)
		return -EMSGSIZE;
	memmove(dst + 4, src, len);
	dst[0] = 0x80;
	dst[1] = len >> 8;
	dst[2] = len;
	dst[3] = dst[len + 4] = dst[len + 5] = 0;
	return len + 6;
}

/* A command is valid only on internal echo, never on normal RX. */
static inline int bst_h4(struct bst_rx *r, unsigned char b, int echo)
{
	unsigned char *p = r->h4;
	unsigned int hdr;

	if (r->have >= r->cap)
		return -EMSGSIZE;
	p[r->have++] = b;
	switch (p[0]) {
	case 1:
		if (!echo)
			return -EPROTO;
		hdr = 4;
		break;
	case 2:
		hdr = 5;
		break;
	case 3:
		hdr = 4;
		break;
	case 4:
		hdr = 3;
		break;
	default:
		return -EPROTO;
	}
	if (r->have == hdr) {
		r->need = hdr + (p[0] == 2 ? p[3] + (p[4] << 8) : p[hdr - 1]);
		if (r->need > r->cap)
			return -EMSGSIZE;
	}
	return 0;
}

/* Stage one whole STP payload until both trailer bytes are validated. */
static inline int bst_feed(struct bst_rx *r, unsigned char *stage,
			   unsigned int room, unsigned char b, int echo,
			   bst_emit emit, void *ctx)
{
	unsigned int i;
	int ret;

	if (r->error)
		return r->error;
	switch (r->pos) {
	case 0:
		if (b != 0x80)
			goto bad;
		break;
	case 1:
		if (b & 0xf0)
			goto bad;
		r->len = b << 8;
		break;
	case 2:
		r->len |= b;
		if (!r->len || r->len > room)
			return r->error = -EMSGSIZE;
		break;
	case 3:
		if (b)
			goto bad;
		break;
	default:
		if (r->len > room)
			return r->error = -EMSGSIZE;
		if (r->pos < r->len + 4) {
			stage[r->pos - 4] = b;
			break;
		}
		if (b)
			goto bad;
		if (r->pos == r->len + 4)
			break;
		for (i = 0; i < r->len; i++) {
			ret = bst_h4(r, stage[i], echo);
			if (ret)
				return r->error = ret;
			if (r->have == r->need) {
				ret = emit(ctx, r->h4, r->have);
				if (ret)
					return r->error = ret;
				r->have = r->need = 0;
			}
		}
		r->pos = 0;
		return 0;
	}
	r->pos++;
	return 0;
bad:
	return r->error = -EPROTO;
}
#endif
