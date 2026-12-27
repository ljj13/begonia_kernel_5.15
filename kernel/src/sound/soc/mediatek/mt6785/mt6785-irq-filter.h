/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MT6785_IRQ_FILTER_H
#define MT6785_IRQ_FILTER_H
static inline unsigned int mt6785_pending(int enerr, unsigned int en,
					 int sterr, unsigned int status,
					 unsigned int mask)
{
	return enerr || sterr ? 0 : (en & status & mask);
}

static inline int mt6785_period(unsigned int pending, int shift)
{
	return shift >= 0 && shift < 32 && !!(pending & (1U << shift));
}
#endif
