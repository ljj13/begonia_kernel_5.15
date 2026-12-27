/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_GPS_LNA_H
#define BEGONIA_GPS_LNA_H

static inline int blna_valid(unsigned int count, unsigned int pin, unsigned int flags)
{
	return count == 2 && pin == 74 && !flags;
}

struct blna_io {
	int (*read)(void *ctx);
	int (*drive)(void *ctx, int high);
};

/* Direction writes may reach the pad even when the provider reports failure.
 * Never leave a failed enable unopposed. A failed low verification locks out
 * future enables until a successful explicit disable. Caller serializes I/O.
 */
static inline int blna_switch(const struct blna_io *ops, void *ctx, int on, int *fault)
{
	int ret, low;

	if (on && *fault)
		return -EIO;
	ret = ops->drive(ctx, on);
	if (!ret) {
		ret = ops->read(ctx);
		if (ret == on) {
			*fault = 0;
			return 0;
		}
		if (ret >= 0)
			ret = -EIO;
	}
	*fault = 1;
	if (on) {
		low = ops->drive(ctx, 0);
		if (!low && !ops->read(ctx))
			*fault = 0;
	}
	return ret;
}
#endif
