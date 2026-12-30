/* SPDX-License-Identifier: GPL-2.0-only */
/* MT6785 BTIF PIO layout: btif_priv.h and btif_plat.c, mt6785-linux 91d9e26ce3f7. */
#ifndef BEGONIA_BTIF_H
#define BEGONIA_BTIF_H
#define BB_IER 0x04
#define BB_LSR 0x14
#define BB_SLEEP 0x48
#define BB_DMA 0x4c
#define BB_TRI 0x60
#define BB_HANDSHAKE 0x6c
#define BB_LOOP 0x80
#define BB_DR 1
#define BB_TEMT 0x40
struct bb_ops {
	unsigned int (*get)(void *, unsigned int);
	void (*level)(void *, unsigned int);
	void (*tx)(void *, unsigned char);
	unsigned char (*rx)(void *);
	void (*pause)(void);
};

static inline int bb_guard(const struct bb_ops *ops, void *ctx, unsigned int old);

static inline int bb_wait(const struct bb_ops *ops, void *ctx, unsigned int want,
			  unsigned int old)
{
	unsigned int i, v;
	int ret;

	for (i = 0; i < 100; i++) {
		v = ops->get(ctx, BB_LSR);
		if (v == ~0U)
			return -EIO;
		if ((v & (BB_TEMT | BB_DR)) == want)
			return 0;
		ops->pause();
		ret = bb_guard(ops, ctx, old);
		if (ret)
			return ret;
	}
	return -ETIMEDOUT;
}

/* Busy gates may change independently of the loop bit across a sleep. */
static inline int bb_busy(const struct bb_ops *ops, void *ctx)
{
	return ops->get(ctx, BB_IER) ||
	       (ops->get(ctx, BB_DMA) & 3) || (ops->get(ctx, BB_SLEEP) & 1) ||
	       (ops->get(ctx, BB_HANDSHAKE) & 1);
}

static inline int bb_guard(const struct bb_ops *ops, void *ctx, unsigned int old)
{
	if (bb_busy(ops, ctx))
		return -EBUSY;
	return ops->get(ctx, BB_TRI) == (old | BB_LOOP) ? 0 : -EIO;
}

/* Only on a hardware-isolated, powered, idle block. Never reset or flush
 * firmware-owned queues. A timeout may leave one pending byte: quarantine
 * the endpoint until external reset, do not retry the stream.
 */
static inline int bb_exchange(const struct bb_ops *ops, void *ctx, unsigned int *count,
			      const unsigned char *pattern, unsigned int size,
			      unsigned char *received)
{
	unsigned char byte;
	unsigned int old, live, i;
	int ret;

	*count = 0;
	if (!size || !pattern)
		return -EINVAL;
	old = ops->get(ctx, BB_TRI);
	if (old & ~0x7fU || bb_busy(ops, ctx) ||
	    (ops->get(ctx, BB_LSR) & (BB_TEMT | BB_DR)) != BB_TEMT)
		return -EBUSY;
	if (ops->get(ctx, BB_TRI) != old)
		return -EBUSY;
	ops->level(ctx, old | BB_LOOP);
	ret = -EIO;
	for (i = 0; i < size; i++) {
		ret = bb_guard(ops, ctx, old);
		if (ret)
			break;
		ret = bb_wait(ops, ctx, BB_TEMT, old);
		if (ret)
			break;
		/* Polling can sleep. Do not send or consume a byte if the
		 * isolated loop setting changed while waiting for readiness.
		 */
		ret = bb_guard(ops, ctx, old);
		if (ret)
			break;
		ops->tx(ctx, pattern[i]);
		ret = bb_wait(ops, ctx, BB_TEMT | BB_DR, old);
		if (ret)
			break;
		ret = bb_guard(ops, ctx, old);
		if (ret)
			break;
		byte = ops->rx(ctx);
		if (received)
			received[i] = byte;
		if (byte != pattern[i]) {
			ret = -EBADMSG;
			break;
		}
		(*count)++;
	}
	if (!ret)
		ret = bb_wait(ops, ctx, BB_TEMT, old);
	if (!ret)
		ret = bb_guard(ops, ctx, old);
	/* Never replay saved trigger levels over foreign settings or a dead
	 * register window. A lost loop bit is not a successful exchange.
	 */
	live = ops->get(ctx, BB_TRI);
	if (live == old)
		return ret ? ret : -EIO;
	if (live != (old | BB_LOOP))
		return -EUCLEAN;
	ops->level(ctx, old);
	if (ops->get(ctx, BB_TRI) != old)
		return -EUCLEAN;
	return ret;
}

static inline int bb_run(const struct bb_ops *ops, void *ctx, unsigned int *count)
{
	static const unsigned char pattern[] = { 0x55, 0xaa, 0x00, 0xff };

	return bb_exchange(ops, ctx, count, pattern, sizeof(pattern), 0);
}
#endif
