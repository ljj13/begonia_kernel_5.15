/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MT6785_MM_REQUESTS_H
#define MT6785_MM_REQUESTS_H

#include <linux/types.h>

/*
 * C181: make the command-line implications explicit and order-independent.
 * A request may add a prerequisite, but it never removes a caller's request.
 * Isolation is deliberately distinct from a power cycle: mm_cycle performs
 * the SPM writes, while mm_power stops after verified bus isolation.
 */
struct mt6785_mm_requests {
	bool dis_pin;
	bool mm_hold;
	bool mm_bus;
	bool mm_clk;
	bool mm_power;
	bool mm_cycle;
};

static inline void mt6785_mm_requests_resolve(struct mt6785_mm_requests *r)
{
	if (r->mm_cycle)
		r->mm_power = true;
	if (r->mm_power)
		r->mm_clk = true;
	if (r->mm_clk)
		r->mm_bus = true;
	if (r->mm_bus)
		r->mm_hold = true;
	if (r->mm_hold)
		r->dis_pin = true;
}

#endif
