/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_CHARGE_SAMPLE_H
#define BEGONIA_CHARGE_SAMPLE_H
#include "begonia_mt6360_diag.h"

typedef int (*bc_read_fn)(void *, unsigned int);

/* The diagnostic bus permits no writes other than register selection.
 * Bracket a status byte with power detection and chip identity. This
 * rejects observed transitions, not a detach/reattach between reads.
 */
static inline int bc_primary(void *ctx, bc_read_fn rd, unsigned int reg,
			     int expected, int *online, int *value)
{
	int id, a, b, x = 0, y;

	if (reg != BEGONIA_MT6360_REG_CHG_STAT && reg != BEGONIA_MT6360_REG_USB_STATUS1 &&
	    reg != BEGONIA_MT6360_REG_FOD_STAT)
		return -EINVAL;
	id = rd(ctx, BEGONIA_MT6360_REG_DEV_INFO);
	if (id < 0)
		return id;
	if (id != expected || begonia_mt6360_check_chip(id))
		return -ENODEV;
	a = rd(ctx, BEGONIA_MT6360_REG_FOD_STAT);
	if (a < 0)
		return a;
	if (begonia_mt6360_vbus_present(a) && reg != BEGONIA_MT6360_REG_FOD_STAT) {
		x = rd(ctx, reg);
		if (x < 0)
			return x;
		y = rd(ctx, reg);
		if (y < 0)
			return y;
		if (x != y)
			return -EAGAIN;
	}
	b = rd(ctx, BEGONIA_MT6360_REG_FOD_STAT);
	if (b < 0)
		return b;
	if (begonia_mt6360_vbus_present(a) != begonia_mt6360_vbus_present(b))
		return -EAGAIN;
	b = rd(ctx, BEGONIA_MT6360_REG_DEV_INFO);
	if (b < 0)
		return b;
	if (b != id)
		return -ENODEV;
	*online = begonia_mt6360_vbus_present(a);
	*value = x;
	return 0;
}

static inline int bc_secondary(void *ctx, bc_read_fn rd, int ver, int rev)
{
	static const unsigned int regs[] = { 0x2e, 0x3f, 0x3a, 0x3a, 0x3f, 0x2e };
	int i, v, status = 0;

	for (i = 0; i < 6; i++) {
		v = rd(ctx, regs[i]);
		if (v < 0)
			return v;
		if (v == 0xff)
			return -ENODATA;
		if ((regs[i] == 0x2e && v != ver) || (regs[i] == 0x3f && v != rev))
			return -ENODEV;
		if (i == 2)
			status = v;
		if (i == 3 && status != v)
			return -EAGAIN;
	}
	return status;
}
#endif
