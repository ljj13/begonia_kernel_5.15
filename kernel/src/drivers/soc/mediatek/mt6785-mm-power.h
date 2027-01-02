/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MT6785_MM_POWER_H
#define MT6785_MM_POWER_H

#include <linux/bits.h>
#include <linux/io.h>
#include <linux/iopoll.h>
#include <linux/types.h>

/*
 * MT6785 DIS power-island cycle, expressed as an explicit MMIO state machine.
 * The register fields and ordering come from the vendor 4.14 DIS clock-power
 * driver and the upstream MT6785 domain bus-protection data. They have NOT
 * been accepted as a replacement for the running vendor power owner.
 *
 * This helper deliberately has no clock, regulator, genpd or device-manager
 * calls. The caller must already own the DIS/SMI clocks, serialise the MM
 * domain and keep the SPM/INFRA pages reachable throughout. Mapping the pages
 * is not ownership. A successful return only means that every observed bit,
 * polling stage and final request state matched this sequence.
 *
 * There is deliberately no rollback and no automatic retry. After the first
 * write every failure latches permanently in this object. In particular, a
 * timeout while powering down must not cause a retry or an early wake: the
 * caller has to reconcile the hardware state with power and clocks retained.
 * Bus-protection clears use the WR_IGN rule: normal clear acknowledgements
 * are not polled. A sticky acknowledgement is recorded, not forced to zero.
 */

#define MT6785_MM_POWER_CTL_MASK	(GENMASK(4, 0) | BIT(8) | BIT(12))
#define MT6785_MM_POWER_CTL_OFF		(BIT(1) | BIT(4) | BIT(8) | BIT(12))
#define MT6785_MM_POWER_CTL_ON		(BIT(0) | BIT(2) | BIT(3))

#define MT6785_MM_POWER_WAY_SI0		BIT(6)
#define MT6785_MM_POWER_WAY_SI2		BIT(5)
#define MT6785_MM_POWER_STATUS_SI0	BIT(24)
#define MT6785_MM_POWER_STATUS_SI2	BIT(14)

enum mt6785_mm_power_phase {
	MT6785_MM_POWER_IDLE,
	MT6785_MM_POWER_DOWN_CHECK,
	MT6785_MM_POWER_PROTECTING,
	MT6785_MM_POWER_ISOLATED,
	MT6785_MM_POWER_GOING_OFF,
	MT6785_MM_POWER_OFF,
	MT6785_MM_POWER_GOING_ON,
	MT6785_MM_POWER_OPENING,
	MT6785_MM_POWER_RELEASING,
	MT6785_MM_POWER_ON,
	MT6785_MM_POWER_ERROR,
};

/* Progress bits are evidence of completed polls, not intended writes. */
#define MT6785_MM_POWER_ASSERT_MM	BIT(0)
#define MT6785_MM_POWER_ASSERT_CLAMP	BIT(1)
#define MT6785_MM_POWER_ASSERT_EXT	BIT(2)
#define MT6785_MM_POWER_ASSERT_AXI	BIT(3)
#define MT6785_MM_POWER_ASSERT_SI0_OFF	BIT(4)
#define MT6785_MM_POWER_ASSERT_SI2_OFF	BIT(5)
#define MT6785_MM_POWER_ASSERT_WR	BIT(6)
#define MT6785_MM_POWER_ASSERT_ALL	GENMASK(6, 0)

#define MT6785_MM_POWER_RELEASE_EPILOGUE	BIT(0)
#define MT6785_MM_POWER_RELEASE_SI2_ON		BIT(1)
#define MT6785_MM_POWER_RELEASE_SI0_ON		BIT(2)
#define MT6785_MM_POWER_RELEASE_AXI		BIT(3)
#define MT6785_MM_POWER_RELEASE_EXT		BIT(4)
#define MT6785_MM_POWER_RELEASE_CLAMP		BIT(5)
#define MT6785_MM_POWER_RELEASE_MM		BIT(6)
#define MT6785_MM_POWER_RELEASE_ALL		GENMASK(6, 0)

struct mt6785_mm_power {
	enum mt6785_mm_power_phase phase;
	int error;
	unsigned int writes;
	u32 asserted;
	u32 released;
	u32 ctl_before;
	u32 ctl_off;
	u32 ctl_on;
	u32 sta_before;
	u32 sta2_before;
	u32 sta_off;
	u32 sta2_off;
	u32 sta_on;
	u32 sta2_on;
	u32 way_before;
	u32 way_off;
	u32 way_on;
	u32 mm_ack_before;
	u32 clamp_off;
	u32 clamp_on;
	u32 axi_req_off;
	u32 ext_req_off;
};

static inline const char *mt6785_mm_power_phase_name(enum mt6785_mm_power_phase phase)
{
	static const char * const names[] = {
		"idle", "down-check", "protecting", "isolated", "going-off",
		"off", "going-on", "opening", "releasing", "on", "error",
	};

	if (phase < MT6785_MM_POWER_IDLE || phase > MT6785_MM_POWER_ERROR)
		return "invalid";
	return names[phase];
}

static inline int mt6785_mm_power_fail(struct mt6785_mm_power *p, int ret)
{
	p->error = ret ?: -EIO;
	p->phase = MT6785_MM_POWER_ERROR;
	return p->error;
}

static inline int mt6785_mm_power_poll(void __iomem *addr, u32 mask, u32 expected)
{
	u32 value;

	return readl_poll_timeout(addr, value, (value & mask) == expected,
				  10, 100000);
}

/* INFRA/NAO only: safe to read while the MM island itself is off. */
static inline bool mt6785_mm_power_top_isolated(void __iomem *cfg)
{
	const u32 mm = GENMASK(5, 0) & ~BIT(2);
	const u32 ext = GENMASK(17, 16);
	const u32 axi = GENMASK(11, 10) | BIT(6);

	return (readl(cfg + 0x2d0) & readl(cfg + 0x2ec) & mm) == mm &&
	       (readl(cfg + 0x250) & readl(cfg + 0x258) & ext) == ext &&
	       (readl(cfg + 0x220) & readl(cfg + 0x228) & axi) == axi &&
	       !(readl(cfg + 0x200) & MT6785_MM_POWER_WAY_SI0) &&
	       !(readl(cfg + 0x234) & MT6785_MM_POWER_WAY_SI2);
}

static inline int mt6785_mm_power_protect(struct mt6785_mm_power *p,
					   void __iomem *cfg,
					   void __iomem *status,
					   void __iomem *smi)
{
	const u32 mm = GENMASK(5, 0) & ~BIT(2);
	const u32 clamp = GENMASK(7, 0) & ~BIT(5);
	const u32 ext = GENMASK(17, 16);
	const u32 axi = GENMASK(11, 10);
	const u32 wr = BIT(6);
	u32 value;
	int ret;

	p->phase = MT6785_MM_POWER_PROTECTING;
	writel(mm, cfg + 0x2d4);
	p->writes++;
	ret = mt6785_mm_power_poll(cfg + 0x2ec, mm, mm);
	if (ret)
		return ret;
	p->asserted |= MT6785_MM_POWER_ASSERT_MM;

	writel(clamp, smi + 0x3c4);
	p->writes++;
	ret = mt6785_mm_power_poll(smi + 0x3c0, clamp, clamp);
	if (ret)
		return ret;
	p->asserted |= MT6785_MM_POWER_ASSERT_CLAMP;
	p->clamp_off = readl(smi + 0x3c0) & clamp;

	writel(ext, cfg + 0x2a8);
	p->writes++;
	ret = mt6785_mm_power_poll(cfg + 0x258, ext, ext);
	if (ret)
		return ret;
	p->asserted |= MT6785_MM_POWER_ASSERT_EXT;

	writel(axi, cfg + 0x2a0);
	p->writes++;
	ret = mt6785_mm_power_poll(cfg + 0x228, axi, axi);
	if (ret)
		return ret;
	p->asserted |= MT6785_MM_POWER_ASSERT_AXI;

	writel(MT6785_MM_POWER_WAY_SI0, cfg + 0x3bc);
	p->writes++;
	ret = mt6785_mm_power_poll(status, MT6785_MM_POWER_STATUS_SI0,
				  MT6785_MM_POWER_STATUS_SI0);
	if (ret)
		return ret;
	p->asserted |= MT6785_MM_POWER_ASSERT_SI0_OFF;

	value = readl(cfg + 0x234);
	writel(value & ~MT6785_MM_POWER_WAY_SI2, cfg + 0x234);
	p->writes++;
	ret = mt6785_mm_power_poll(status + 0x28, MT6785_MM_POWER_STATUS_SI2,
				  MT6785_MM_POWER_STATUS_SI2);
	if (ret)
		return ret;
	p->asserted |= MT6785_MM_POWER_ASSERT_SI2_OFF;

	writel(wr, cfg + 0x2a0);
	p->writes++;
	ret = mt6785_mm_power_poll(cfg + 0x228, wr, wr);
	if (ret)
		return ret;
	p->asserted |= MT6785_MM_POWER_ASSERT_WR;

	if (!mt6785_mm_power_top_isolated(cfg) ||
	    (readl(smi + 0x3c0) & clamp) != clamp)
		return -EIO;
	p->clamp_off = readl(smi + 0x3c0) & clamp;
	p->axi_req_off = readl(cfg + 0x220) & (axi | wr);
	p->ext_req_off = readl(cfg + 0x250) & ext;
	p->way_off = (readl(cfg + 0x200) & MT6785_MM_POWER_WAY_SI0) |
		     (readl(cfg + 0x234) & MT6785_MM_POWER_WAY_SI2);
	if (p->way_off)
		return -EIO;
	p->phase = MT6785_MM_POWER_ISOLATED;
	return 0;
}

static inline int mt6785_mm_power_down(struct mt6785_mm_power *p,
				       void __iomem *spm, void __iomem *cfg,
				       void __iomem *status, void __iomem *smi)
{
	const u32 off = MT6785_MM_POWER_CTL_OFF;
	const u32 on = MT6785_MM_POWER_CTL_ON;
	void __iomem *ctl;
	u32 value;
	int ret;

	if (!p || !spm || !cfg || !status || !smi)
		return -EINVAL;
	if (p->phase != MT6785_MM_POWER_IDLE)
		return p->error ?: -EALREADY;
	if (spm == cfg || spm == status || spm == smi || cfg == status ||
	    cfg == smi || status == smi)
		return -EINVAL;

	p->phase = MT6785_MM_POWER_DOWN_CHECK;
	ctl = spm + 0x30c;
	p->ctl_before = readl(ctl);
	p->sta_before = readl(spm + 0x160);
	p->sta2_before = readl(spm + 0x164);
	p->way_before = (readl(cfg + 0x200) & MT6785_MM_POWER_WAY_SI0) |
			(readl(cfg + 0x234) & MT6785_MM_POWER_WAY_SI2);
	p->mm_ack_before = readl(cfg + 0x2ec) & (GENMASK(5, 0) & ~BIT(2));
	if ((p->ctl_before & MT6785_MM_POWER_CTL_MASK) != on ||
	    (p->sta_before & BIT(3)) != BIT(3) ||
	    (p->sta2_before & BIT(3)) != BIT(3) ||
	    p->way_before != (MT6785_MM_POWER_WAY_SI0 |
			      MT6785_MM_POWER_WAY_SI2) ||
	    (readl(cfg + 0x220) & (GENMASK(11, 10) | BIT(6))) ||
	    (readl(cfg + 0x250) & GENMASK(17, 16)) ||
	    (readl(cfg + 0x2d0) & (GENMASK(5, 0) & ~BIT(2))) ||
	    (readl(smi + 0x3c0) & (GENMASK(7, 0) & ~BIT(5)))) {
		p->phase = MT6785_MM_POWER_IDLE;
		return -EBUSY;
	}

	ret = mt6785_mm_power_protect(p, cfg, status, smi);
	if (ret)
		return mt6785_mm_power_fail(p, ret);
	p->phase = MT6785_MM_POWER_GOING_OFF;
	value = readl(ctl);
	if ((value & MT6785_MM_POWER_CTL_MASK) != on)
		return mt6785_mm_power_fail(p, -EIO);
	writel(value | BIT(8), ctl);
	p->writes++;
	ret = mt6785_mm_power_poll(ctl, BIT(8) | BIT(12), BIT(8) | BIT(12));
	if (ret)
		return mt6785_mm_power_fail(p, ret);

	value = readl(ctl);
	writel(value | BIT(1), ctl);
	p->writes++;
	value = readl(ctl);
	writel(value | BIT(4), ctl);
	p->writes++;
	value = readl(ctl);
	writel(value & ~BIT(0), ctl);
	p->writes++;
	value = readl(ctl);
	writel(value & ~BIT(2), ctl);
	p->writes++;
	value = readl(ctl);
	writel(value & ~BIT(3), ctl);
	p->writes++;

	ret = readl_poll_timeout(spm + 0x160, value,
				 !(value & BIT(3)) &&
				 !(readl(spm + 0x164) & BIT(3)), 10, 100000);
	if (ret)
		return mt6785_mm_power_fail(p, ret);
	p->ctl_off = readl(ctl);
	p->sta_off = readl(spm + 0x160);
	p->sta2_off = readl(spm + 0x164);
	if ((p->ctl_off & MT6785_MM_POWER_CTL_MASK) != off ||
	    (p->sta_off & BIT(3)) || (p->sta2_off & BIT(3)) ||
	    !mt6785_mm_power_top_isolated(cfg))
		return mt6785_mm_power_fail(p, -EIO);
	p->phase = MT6785_MM_POWER_OFF;
	return 0;
}

static inline int mt6785_mm_power_open(struct mt6785_mm_power *p,
				       void __iomem *cfg,
				       void __iomem *status)
{
	const u32 top = GENMASK(11, 10) | BIT(6);
	const u32 mm = GENMASK(5, 0) & ~BIT(2);
	u32 value;
	int ret;

	p->phase = MT6785_MM_POWER_OPENING;
	writel(BIT(6), cfg + 0x2a4);
	p->writes++;

	value = readl(cfg + 0x234);
	writel(value | MT6785_MM_POWER_WAY_SI2, cfg + 0x234);
	p->writes++;
	ret = mt6785_mm_power_poll(status + 0x28, MT6785_MM_POWER_STATUS_SI2,
				  MT6785_MM_POWER_STATUS_SI2);
	if (ret)
		return ret;
	p->released |= MT6785_MM_POWER_RELEASE_SI2_ON;

	writel(MT6785_MM_POWER_WAY_SI0, cfg + 0x3b8);
	p->writes++;
	ret = mt6785_mm_power_poll(status, MT6785_MM_POWER_STATUS_SI0,
				  MT6785_MM_POWER_STATUS_SI0);
	if (ret)
		return ret;
	p->released |= MT6785_MM_POWER_RELEASE_SI0_ON;

	writel(GENMASK(11, 10), cfg + 0x2a4);
	p->writes++;
	p->released |= MT6785_MM_POWER_RELEASE_AXI;
	writel(GENMASK(17, 16), cfg + 0x2ac);
	p->writes++;
	p->released |= MT6785_MM_POWER_RELEASE_EXT;

	p->way_on = (readl(cfg + 0x200) & MT6785_MM_POWER_WAY_SI0) |
		    (readl(cfg + 0x234) & MT6785_MM_POWER_WAY_SI2);
	if (p->way_on != (MT6785_MM_POWER_WAY_SI0 | MT6785_MM_POWER_WAY_SI2) ||
	    (readl(cfg + 0x220) & top) ||
	    (readl(cfg + 0x250) & GENMASK(17, 16)) ||
	    (readl(cfg + 0x2d0) & mm) != mm ||
	    !(readl(status) & MT6785_MM_POWER_STATUS_SI0) ||
	    !(readl(status + 0x28) & MT6785_MM_POWER_STATUS_SI2))
		return -EIO;
	return 0;
}

static inline int mt6785_mm_power_release(struct mt6785_mm_power *p,
					  void __iomem *spm, void __iomem *cfg,
					  void __iomem *status, void __iomem *smi)
{
	const u32 mm = GENMASK(5, 0) & ~BIT(2);
	const u32 clamp = GENMASK(7, 0) & ~BIT(5);
	void __iomem *ctl;
	u32 value;

	p->phase = MT6785_MM_POWER_RELEASING;
	writel(clamp, smi + 0x3c8);
	p->writes++;
	p->released |= MT6785_MM_POWER_RELEASE_CLAMP;
	writel(mm, cfg + 0x2d8);
	p->writes++;
	p->released |= MT6785_MM_POWER_RELEASE_MM;

	/* WR_IGN: no clear-ACK wait. Observe only request deassertion. */
	ctl = spm + 0x30c;
	value = readl(ctl);
	p->ctl_on = value;
	p->clamp_on = readl(smi + 0x3c0) & clamp;
	if ((value & MT6785_MM_POWER_CTL_MASK) != MT6785_MM_POWER_CTL_ON ||
	    p->clamp_on ||
	    (readl(cfg + 0x220) & (GENMASK(11, 10) | BIT(6))) ||
	    (readl(cfg + 0x250) & GENMASK(17, 16)) ||
	    (readl(cfg + 0x2d0) & mm) ||
	    (readl(cfg + 0x200) & MT6785_MM_POWER_WAY_SI0) !=
		MT6785_MM_POWER_WAY_SI0 ||
	    (readl(cfg + 0x234) & MT6785_MM_POWER_WAY_SI2) !=
		MT6785_MM_POWER_WAY_SI2 ||
	    !(readl(status) & MT6785_MM_POWER_STATUS_SI0) ||
	    !(readl(status + 0x28) & MT6785_MM_POWER_STATUS_SI2) ||
	    (readl(spm + 0x160) & BIT(3)) != BIT(3) ||
	    (readl(spm + 0x164) & BIT(3)) != BIT(3))
		return -EIO;

	p->released |= MT6785_MM_POWER_RELEASE_ALL;
	p->phase = MT6785_MM_POWER_ON;
	return 0;
}

static inline int mt6785_mm_power_up(struct mt6785_mm_power *p,
				     void __iomem *spm, void __iomem *cfg,
				     void __iomem *status, void __iomem *smi)
{
	const u32 off = MT6785_MM_POWER_CTL_OFF;
	const u32 on = MT6785_MM_POWER_CTL_ON;
	void __iomem *ctl;
	u32 value;
	int ret;

	if (!p || !spm || !cfg || !status || !smi)
		return -EINVAL;
	if (p->phase != MT6785_MM_POWER_OFF)
		return p->error ?: -EALREADY;
	if (spm == cfg || spm == status || spm == smi || cfg == status ||
	    cfg == smi || status == smi)
		return -EINVAL;

	/* The SMI page may be inside the powered-down island: read only
	 * INFRA/NAO until SPM reports the domain awake below.
	 */
	ctl = spm + 0x30c;
	value = readl(ctl);
	if ((value & MT6785_MM_POWER_CTL_MASK) != off ||
	    (readl(spm + 0x160) & BIT(3)) ||
	    (readl(spm + 0x164) & BIT(3)) ||
	    !mt6785_mm_power_top_isolated(cfg))
		return mt6785_mm_power_fail(p, -EBUSY);

	p->phase = MT6785_MM_POWER_GOING_ON;
	value = readl(ctl);
	writel(value | BIT(2), ctl);
	p->writes++;
	value = readl(ctl);
	writel(value | BIT(3), ctl);
	p->writes++;
	ret = readl_poll_timeout(spm + 0x160, value,
				 (value & BIT(3)) &&
				 (readl(spm + 0x164) & BIT(3)), 10, 100000);
	if (ret)
		return mt6785_mm_power_fail(p, ret);

	value = readl(ctl);
	writel(value & ~BIT(4), ctl);
	p->writes++;
	value = readl(ctl);
	writel(value & ~BIT(1), ctl);
	p->writes++;
	value = readl(ctl);
	writel(value | BIT(0), ctl);
	p->writes++;
	value = readl(ctl);
	writel(value & ~BIT(8), ctl);
	p->writes++;
	ret = readl_poll_timeout(ctl, value, !(value & BIT(12)), 10, 100000);
	if (ret)
		return mt6785_mm_power_fail(p, ret);
	p->ctl_on = value;
	p->sta_on = readl(spm + 0x160);
	p->sta2_on = readl(spm + 0x164);
	if ((value & MT6785_MM_POWER_CTL_MASK) != on ||
	    (p->sta_on & BIT(3)) != BIT(3) ||
	    (p->sta2_on & BIT(3)) != BIT(3) ||
	    !mt6785_mm_power_top_isolated(cfg))
		return mt6785_mm_power_fail(p, -EIO);

	ret = mt6785_mm_power_open(p, cfg, status);
	if (ret)
		return mt6785_mm_power_fail(p, ret);
	ret = mt6785_mm_power_release(p, spm, cfg, status, smi);
	if (ret)
		return mt6785_mm_power_fail(p, ret);
	return 0;
}

static inline int mt6785_mm_power_cycle(struct mt6785_mm_power *p,
					void __iomem *spm, void __iomem *cfg,
					void __iomem *status, void __iomem *smi)
{
	int ret;

	ret = mt6785_mm_power_down(p, spm, cfg, status, smi);
	if (ret)
		return ret;
	return mt6785_mm_power_up(p, spm, cfg, status, smi);
}

#endif
