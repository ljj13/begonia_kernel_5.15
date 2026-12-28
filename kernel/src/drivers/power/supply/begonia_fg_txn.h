/* SPDX-License-Identifier: GPL-2.0-only */
/* MT6785 FGADC: command sequence adapted from mt6359_gauge.c at
 * kalpakprod/mt6785-linux 91d9e26ce3f7. Caller serializes all transactions.
 */
#ifndef BEGONIA_FG_TXN_H
#define BEGONIA_FG_TXN_H
#define BFG_ON_REG 0xd08
#define BFG_CTL 0xd0a
#define BFG_REQ 1U
#define BFG_CLEAR 8U
#define BFG_ACK 0x8000U
#define BFG_CMD (BFG_REQ | BFG_CLEAR)
struct bfg_raw {
	unsigned int car, instant, avg_lo, avg_hi;
};
struct bfg_bus {
	void *ctx;
	int (*read)(void *, unsigned int, unsigned int *);
	int (*update)(void *, unsigned int, unsigned int, unsigned int);
	int (*wait)(void *, int);
	int restore_off, dirty;
};

static int bfg_release(struct bfg_bus *b)
{
	unsigned int status;
	int drop, ret = b->update(b->ctx, BFG_CTL, BFG_CMD, BFG_CLEAR);

	if (!ret)
		ret = b->wait(b->ctx, 0);
	drop = b->update(b->ctx, BFG_CTL, BFG_CMD, 0);
	if (!ret && !drop) {
		ret = b->read(b->ctx, BFG_CTL, &status);
		if (!ret && (status & (BFG_CMD | BFG_ACK)))
			ret = -EIO;
	}
	b->dirty = !!(ret || drop);
	return ret ? ret : drop;
}

static int bfg_stop(struct bfg_bus *b)
{
	unsigned int status;
	int ret = b->dirty ? bfg_release(b) : 0;
	int off = 0;

	if (b->restore_off) {
		off = b->update(b->ctx, BFG_ON_REG, 1, 0);
		if (!off)
			off = b->read(b->ctx, BFG_ON_REG, &status);
		if (!off && (status & 1))
			off = -EIO;
		if (!off)
			b->restore_off = 0;
	}
	return ret ? ret : off;
}

static int bfg_idle(struct bfg_bus *b)
{
	unsigned int v;
	int ret = b->read(b->ctx, BFG_CTL, &v);

	if (ret)
		return ret;
	return v & (BFG_CMD | BFG_ACK) ? -EBUSY : 0;
}

static int bfg_start(struct bfg_bus *b)
{
	unsigned int val;
	int ret = bfg_idle(b);

	if (ret)
		return ret;
	ret = b->read(b->ctx, BFG_ON_REG, &val);
	if (ret || (val & 1))
		return ret;
	/* A failed bus write may have reached the chip. Arm rollback first. */
	b->restore_off = 1;
	ret = b->update(b->ctx, BFG_ON_REG, 1, 1);
	if (!ret)
		ret = b->read(b->ctx, BFG_ON_REG, &val);
	return ret ? ret : (val & 1 ? 0 : -EIO);
}

static int bfg_sample(struct bfg_bus *b, struct bfg_raw *out)
{
	static const unsigned int regs[] = { 0xd16, 0xd18, 0xd8a, 0xd2c, 0xd2e };
	unsigned int i, v[5], status;
	int ret, release;

	if (b->dirty) {
		ret = bfg_release(b);
		if (ret)
			return ret;
	}
	ret = bfg_idle(b);
	if (ret)
		return ret;
	ret = b->read(b->ctx, BFG_ON_REG, &status);
	if (ret || !(status & 1))
		return ret ? ret : -EIO;
	b->dirty = 1;
	ret = b->update(b->ctx, BFG_CTL, BFG_CMD, BFG_REQ);
	if (!ret)
		ret = b->wait(b->ctx, 1);
	for (i = 0; !ret && i < 5; i++) {
		ret = b->read(b->ctx, regs[i], &v[i]);
		if (!ret && v[i] > 0xffff)
			ret = -ERANGE;
	}
	if (!ret) {
		ret = b->read(b->ctx, BFG_CTL, &status);
		if (!ret && !(status & BFG_ACK))
			ret = -EIO;
	}
	release = bfg_release(b);
	if (ret || release)
		return ret ? ret : release;
	/* A reset during the latch or its release invalidates all five
	 * words, even if ACK was still asserted at the last data read.
	 * Never re-enable FG here or publish a partial snapshot.
	 */
	ret = b->read(b->ctx, BFG_ON_REG, &status);
	if (ret || !(status & 1))
		return ret ? ret : -EIO;
	out->car = v[0] | (v[1] << 16);
	out->instant = v[2];
	out->avg_lo = v[3];
	out->avg_hi = v[4];
	return 0;
}
#endif
