/* SPDX-License-Identifier: GPL-2.0 */
#ifndef MT6785_MM_HOLD_H
#define MT6785_MM_HOLD_H

#include <linux/bits.h>
#include <linux/iopoll.h>
#include <linux/io.h>

/* MT6785 DIS_PWR_CON (SPM+0x30c) and PWR_STATUS/PWR_STATUS_2ND. */
#define MT6785_MM_HOLD_CTL_MASK		(GENMASK(4, 0) | BIT(8) | BIT(12))
#define MT6785_MM_HOLD_CTL_RUNNING	(BIT(0) | BIT(2) | BIT(3))
#define MT6785_MM_HOLD_STA_MASK		BIT(3)

enum mt6785_mm_hold_phase {
	MT6785_MM_HOLD_IDLE,
	MT6785_MM_HOLD_REQUESTING,
	MT6785_MM_HOLD_WAIT_ACK,
	MT6785_MM_HOLD_VERIFY_CLOCK,
	MT6785_MM_HOLD_HELD,
	MT6785_MM_HOLD_ERROR,
};

struct mt6785_mm_hold {
	enum mt6785_mm_hold_phase phase;
	int error;
	u32 ctl_before;
	u32 ctl_after;
	u32 sta;
	u32 sta2;
};

/* The callback checks the already-pinned clock chain and inherited supply.
 * It must not write registers or release any references.
 */
typedef int (*mt6785_mm_live_fn)(void *context);

/*
 * Adopt an already-running MM domain without cold-starting it. On MT6785 the
 * vendor DIS path requests power with PWR_ON then PWR_ON_2ND and waits for both
 * power status bits. Those bits are already set in the inherited case; writing
 * the same values makes the kernel's request explicit without toggling them.
 * ISO, reset, clock-disable and SRAM PDN bits are checked but never changed.
 *
 * This is not exclusive ownership of the shared MM bus protections, does not
 * wake a powered-off domain and does not prove retention across system sleep.
 * There is deliberately no release path. After the first write, any error is
 * latched and repeated calls return the original error without touching the
 * registers; a successful held state returns -EALREADY on a repeat. The caller
 * keeps the clock reference, transition lock and watchdog in place.
 */
static inline int mt6785_mm_hold_inherited(struct mt6785_mm_hold *hold,
					   void __iomem *spm,
					   mt6785_mm_live_fn live,
					   void *context)
{
	void __iomem *ctl;
	u32 value;
	int ret;

	if (!hold || !spm || !live)
		return -EINVAL;
	if (hold->phase != MT6785_MM_HOLD_IDLE)
		return hold->error ?: -EALREADY;
	/* Verify ownership of the clock and unchanged PLL before any SPM write. */
	ret = live(context);
	if (ret)
		return ret;
	ctl = spm + 0x30c;
	value = readl(ctl);
	hold->ctl_before = value;
	if ((value & MT6785_MM_HOLD_CTL_MASK) !=
			MT6785_MM_HOLD_CTL_RUNNING ||
	    (readl(spm + 0x160) & MT6785_MM_HOLD_STA_MASK) !=
			MT6785_MM_HOLD_STA_MASK ||
	    (readl(spm + 0x164) & MT6785_MM_HOLD_STA_MASK) !=
			MT6785_MM_HOLD_STA_MASK)
		return -EHOSTDOWN;

	hold->phase = MT6785_MM_HOLD_REQUESTING;
	writel(value | BIT(0), ctl);
	value = readl(ctl);
	if ((value & MT6785_MM_HOLD_CTL_MASK) !=
			MT6785_MM_HOLD_CTL_RUNNING) {
		ret = -EIO;
		goto fail;
	}
	writel(value | BIT(3), ctl);
	value = readl(ctl);
	if ((value & MT6785_MM_HOLD_CTL_MASK) !=
			MT6785_MM_HOLD_CTL_RUNNING) {
		ret = -EIO;
		goto fail;
	}

	hold->phase = MT6785_MM_HOLD_WAIT_ACK;
	ret = readl_poll_timeout(spm + 0x160, value,
				 (value & MT6785_MM_HOLD_STA_MASK) &&
				 (readl(spm + 0x164) &
				  MT6785_MM_HOLD_STA_MASK),
				 10, 100000);
	if (ret)
		goto fail;
	hold->sta = readl(spm + 0x160);
	hold->sta2 = readl(spm + 0x164);
	hold->ctl_after = readl(ctl);
	if ((hold->ctl_after & MT6785_MM_HOLD_CTL_MASK) !=
			MT6785_MM_HOLD_CTL_RUNNING ||
	    (hold->sta & MT6785_MM_HOLD_STA_MASK) !=
			MT6785_MM_HOLD_STA_MASK ||
	    (hold->sta2 & MT6785_MM_HOLD_STA_MASK) !=
			MT6785_MM_HOLD_STA_MASK) {
		ret = -EIO;
		goto fail;
	}

	hold->phase = MT6785_MM_HOLD_VERIFY_CLOCK;
	ret = live(context);
	if (ret)
		goto fail;
	hold->phase = MT6785_MM_HOLD_HELD;
	return 0;

fail:
	hold->error = ret;
	hold->phase = MT6785_MM_HOLD_ERROR;
	return ret;
}

#endif
