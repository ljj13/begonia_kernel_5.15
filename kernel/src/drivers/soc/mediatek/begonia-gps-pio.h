/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_GPS_PIO_H
#define BEGONIA_GPS_PIO_H
#include "begonia-btif.h"

/* Suzaku stp_core.c:1773-1844,1886-1909: mandatory BTIF, not SDIO.
 * Dedicated GPS only. No hunt for sync inside a payload. */
struct bg_frame {
	unsigned int pos, len, sent;
	int error;
	unsigned char data[1999];
};

static inline int bg_byte(struct bg_frame *f, unsigned char b)
{
	switch (f->pos) {
	case 0:
		if (b != 0x80)
			return -EPROTO;
		break;
	case 1:
		if ((b & 0xf0) != 0x20)
			return -EPROTO;
		f->len = (b & 15) << 8;
		break;
	case 2:
		f->len |= b;
		if (!f->len || f->len > sizeof(f->data))
			return -EMSGSIZE;
		break;
	case 3:
		if (b)
			return -EPROTO;
		break;
	default:
		if (f->pos < f->len + 4)
			f->data[f->pos - 4] = b;
		else if (b)
			return -EBADMSG;
	}
	f->pos++;
	return 0;
}

static inline int bg_guard(const struct bb_ops *ops, void *ctx)
{
	if (ops->get(ctx, BB_IER) || (ops->get(ctx, BB_DMA) & 3) ||
	    (ops->get(ctx, BB_TRI) & BB_LOOP) || (ops->get(ctx, BB_SLEEP) & 1) ||
	    (ops->get(ctx, BB_HANDSHAKE) & 1))
		return -EBUSY;
	return 0;
}

/* Return bytes only after both zero trailer bytes. Bounded to 2005 port
 * reads per invocation. An idle port preserves the partial frame. */
static inline int bg_recv(struct bg_frame *f, const struct bb_ops *ops, void *ctx,
			  unsigned char *out, unsigned int cap)
{
	unsigned int i, n, status;
	int ret;

	if (f->error)
		return f->error;
	if (!cap || !out)
		return -EINVAL;
	ret = bg_guard(ops, ctx);
	if (ret)
		return f->error = ret;
	for (i = 0; i < 2005 && f->pos < f->len + 6; i++) {
		status = ops->get(ctx, BB_LSR);
		if (status == ~0U)
			return f->error = -EIO;
		if (!(status & BB_DR))
			return -EAGAIN;
		ret = bg_byte(f, ops->rx(ctx));
		if (ret)
			return f->error = ret;
	}
	if (f->pos != f->len + 6)
		return -EAGAIN;
	n = f->len - f->sent;
	if (n > cap)
		n = cap;
	memcpy(out, f->data + f->sent, n);
	f->sent += n;
	if (f->sent == f->len)
		f->pos = f->sent = f->len = 0;
	return n;
}
#endif
