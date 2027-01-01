/* SPDX-License-Identifier: GPL-2.0 */
#ifndef MT6785_DIS_POWER_H
#define MT6785_DIS_POWER_H

#include <linux/iopoll.h>
#include <linux/bits.h>

/* Cold path only. Caller must own DIS and the bus protection sequence,
 * serialize all transitions and keep hf_fmm_ck running. Never invoke on an
 * inherited display. Errors after the first write require reconciliation,
 * not rollback, retry or clock removal. No access to the isolated MM bus.
 */
static inline bool mt6785_dis_isolated(void __iomem *infra)
{
	u32 top = GENMASK(11, 10) | BIT(6);
	u32 ext = GENMASK(17, 16);
	u32 mm = GENMASK(5, 0) & ~BIT(2);

	return (readl(infra + 0x220) & readl(infra + 0x228) & top) == top &&
	       (readl(infra + 0x250) & readl(infra + 0x258) & ext) == ext &&
	       (readl(infra + 0x2d0) & readl(infra + 0x2ec) & mm) == mm &&
	       !(readl(infra + 0x200) & BIT(6)) &&
	       !(readl(infra + 0x234) & BIT(5));
}

static inline bool mt6785_dis_powered(void __iomem *spm)
{
	return readl(spm + 0x160) & readl(spm + 0x164) & BIT(3);
}

/* Return success only for an awake SRAM behind closed TOPAXI barriers.
 * This is NOT genpd power_on success: WAY_EN and CLAMP are still pending.
 */
static inline int mt6785_dis_wake_isolated(void __iomem *spm, void __iomem *infra)
{
	const u32 mask = GENMASK(4, 0) | BIT(8) | BIT(12);
	const u32 off = BIT(1) | BIT(4) | BIT(8) | BIT(12);
	const u32 on = BIT(0) | BIT(2) | BIT(3);
	void __iomem *ctl;
	u32 v;
	int ret;

	if (!spm || !infra)
		return -EINVAL;
	ctl = spm + 0x30c;
	if (!mt6785_dis_isolated(infra) ||
	    ((readl(spm + 0x160) | readl(spm + 0x164)) & BIT(3)) ||
	    (readl(ctl) & mask) != off)
		return -EBUSY;

	writel(readl(ctl) | BIT(2), ctl);
	v = readl(ctl);
	if ((v & mask) != (off | BIT(2)))
		return -EIO;
	writel(v | BIT(3), ctl);
	ret = readl_poll_timeout(spm + 0x160, v,
				 (v & BIT(3)) && (readl(spm + 0x164) & BIT(3)),
				 10, 100000);
	if (ret)
		return ret;
	v = readl(ctl);
	if ((v & mask) != (off | BIT(2) | BIT(3)) || !mt6785_dis_isolated(infra))
		return -EIO;
	writel(v & ~BIT(4), ctl);
	v = readl(ctl);
	if ((v & mask) != (BIT(1) | BIT(2) | BIT(3) | BIT(8) | BIT(12)))
		return -EIO;
	writel(v & ~BIT(1), ctl);
	v = readl(ctl);
	if ((v & mask) != (BIT(2) | BIT(3) | BIT(8) | BIT(12)))
		return -EIO;
	writel(v | BIT(0), ctl);
	v = readl(ctl);
	if ((v & mask) != (on | BIT(8) | BIT(12)))
		return -EIO;
	writel(v & ~BIT(8), ctl);
	ret = readl_poll_timeout(ctl, v, !(v & BIT(12)), 10, 100000);
	if (ret)
		return ret;
	if ((v & mask) != on || !mt6785_dis_powered(spm) || !mt6785_dis_isolated(infra))
		return -EIO;
	return 0;
}

/* DIS release stages, in vendor order. Both the request latch and STA1
 * must match; the WAY completion bits alone can be stale from shutdown.
 */
enum mt6785_dis_stage {
	DIS_ISOLATED,
	DIS_STEP5_RELEASED,
	DIS_SI2_ENABLED,
	DIS_SI0_ENABLED,
	DIS_STEP4_RELEASED,
	DIS_STEP3_RELEASED,
	DIS_STEP1_RELEASED,
};

static inline bool mt6785_dis_stage_ok(void __iomem *spm, void __iomem *cfg,
				       enum mt6785_dis_stage stage)
{
	u32 top = GENMASK(11, 10) | BIT(6), ext = GENMASK(17, 16);
	u32 mm = GENMASK(5, 0) & ~BIT(2);
	u32 expect = stage >= DIS_STEP4_RELEASED ? 0 : GENMASK(11, 10);
	u32 expect_ext = stage >= DIS_STEP3_RELEASED ? 0 : ext;
	u32 expect_mm = stage == DIS_STEP1_RELEASED ? 0 : mm;

	if (stage == DIS_ISOLATED)
		expect |= BIT(6);
	return (readl(cfg + 0x220) & top) == expect &&
	       (readl(cfg + 0x228) & top) == expect &&
	       (readl(cfg + 0x250) & ext) == expect_ext &&
	       (readl(cfg + 0x258) & ext) == expect_ext &&
	       (readl(cfg + 0x2d0) & mm) == expect_mm &&
	       (readl(cfg + 0x2ec) & mm) == expect_mm &&
	       !!(readl(cfg + 0x234) & BIT(5)) == (stage >= DIS_SI2_ENABLED) &&
	       !!(readl(cfg + 0x200) & BIT(6)) == (stage >= DIS_SI0_ENABLED) &&
	       (readl(spm + 0x30c) & (GENMASK(4, 0) | BIT(8) | BIT(12))) ==
			(BIT(0) | BIT(2) | BIT(3)) && mt6785_dis_powered(spm);
}

/* cfg = scpsys reg[0], status = reg[2], NOT another offset in cfg.
 * Caller holds a sleepable shared SI2 mutex for the sequence. Stop before
 * SMI CLAMP: accessing COMMON requires a separate accessibility proof.
 */
static inline int mt6785_dis_open_ways(void __iomem *spm, void __iomem *cfg,
				      void __iomem *status)
{
	u32 v;
	int ret;

	if (!spm || !cfg || !status || status == cfg || status == spm || cfg == spm)
		return -EINVAL;
	if (!mt6785_dis_stage_ok(spm, cfg, DIS_ISOLATED))
		return -EBUSY;
	writel(BIT(6), cfg + 0x2a4);
	ret = readl_poll_timeout(cfg + 0x228, v, !(v & BIT(6)), 10, 100000);
	if (ret || !mt6785_dis_stage_ok(spm, cfg, DIS_STEP5_RELEASED))
		return ret ?: -EIO;

	writel(readl(cfg + 0x234) | BIT(5), cfg + 0x234);
	ret = readl_poll_timeout(status + 0x28, v, v & BIT(14), 10, 100000);
	if (ret || !mt6785_dis_stage_ok(spm, cfg, DIS_SI2_ENABLED))
		return ret ?: -EIO;
	writel(BIT(6), cfg + 0x3b8);
	ret = readl_poll_timeout(status, v, v & BIT(24), 10, 100000);
	if (ret || !mt6785_dis_stage_ok(spm, cfg, DIS_SI0_ENABLED))
		return ret ?: -EIO;

	writel(GENMASK(11, 10), cfg + 0x2a4);
	ret = readl_poll_timeout(cfg + 0x228, v, !(v & GENMASK(11, 10)), 10, 100000);
	if (ret || !mt6785_dis_stage_ok(spm, cfg, DIS_STEP4_RELEASED))
		return ret ?: -EIO;
	writel(GENMASK(17, 16), cfg + 0x2ac);
	ret = readl_poll_timeout(cfg + 0x258, v, !(v & GENMASK(17, 16)), 10, 100000);
	if (ret || !mt6785_dis_stage_ok(spm, cfg, DIS_STEP3_RELEASED))
		return ret ?: -EIO;
	return 0;
}

/* The caller must pin an independently reachable COMMON register path
 * throughout the transition. check_path must not itself touch COMMON or
 * recurse through the scp-dis consumer. No default for an unproven path.
 */
struct mt6785_dis_common {
	void __iomem *base;
	int (*check_path)(struct mt6785_dis_common *path);
};

static inline int mt6785_dis_release_mm(void __iomem *spm, void __iomem *cfg,
				       struct mt6785_dis_common *path)
{
	const u32 clamp = GENMASK(7, 0) & ~BIT(5);
	const u32 mm = GENMASK(5, 0) & ~BIT(2);
	void __iomem *base;
	u32 v;
	int ret;

	if (!spm || !cfg || spm == cfg || !path || !path->base ||
	    path->base == spm || path->base == cfg || !path->check_path)
		return -EINVAL;
	base = path->base;
	if (!mt6785_dis_stage_ok(spm, cfg, DIS_STEP3_RELEASED))
		return -EBUSY;
	ret = path->check_path(path);
	if (ret)
		return ret;
	if ((readl(base + 0x3c0) & clamp) != clamp)
		return -EBUSY;
	writel(clamp, base + 0x3c8);
	ret = readl_poll_timeout(base + 0x3c0, v, !(v & clamp), 10, 100000);
	if (ret || !mt6785_dis_stage_ok(spm, cfg, DIS_STEP3_RELEASED))
		return ret ?: -EIO;
	ret = path->check_path(path);
	if (ret)
		return ret;
	if (readl(base + 0x3c0) & clamp)
		return -EBUSY;
	writel(mm, cfg + 0x2d8);
	ret = readl_poll_timeout(cfg + 0x2ec, v, !(v & mm), 10, 100000);
	if (ret || !mt6785_dis_stage_ok(spm, cfg, DIS_STEP1_RELEASED))
		return ret ?: -EIO;
	ret = path->check_path(path);
	if (ret)
		return ret;
	return (readl(base + 0x3c0) & clamp) ? -EIO : 0;
}

/* One persistent instance per controller, under its sleepable transition
 * lock. Before entry the owner must pin mm_sel and exclude other users of
 * the overlapping CAM/ISP/VDEC/VENC protections. Neither the power bits
 * nor a successful CLAMP read constitute ownership. Keep the clock pinned
 * on failure; reprobe must not discard a partially applied transition.
 */
struct mt6785_dis_transition {
	enum {
		MT6785_DIS_IDLE,
		MT6785_DIS_WAKING,
		MT6785_DIS_OPENING,
		MT6785_DIS_RELEASING,
		MT6785_DIS_DONE,
	} phase;
	int error;
};

static inline int mt6785_dis_cold_start(struct mt6785_dis_transition *tx,
					void __iomem *spm, void __iomem *cfg,
					void __iomem *status,
					struct mt6785_dis_common *path)
{
	if (!tx || !spm || !cfg || !status || !path || !path->base ||
	    !path->check_path || spm == cfg || status == spm || status == cfg ||
	    path->base == status || path->base == cfg || path->base == spm)
		return -EINVAL;
	if (tx->phase != MT6785_DIS_IDLE)
		return -EALREADY;
	tx->phase = MT6785_DIS_WAKING;
	tx->error = mt6785_dis_wake_isolated(spm, cfg);
	if (tx->error)
		return tx->error;
	tx->phase = MT6785_DIS_OPENING;
	tx->error = mt6785_dis_open_ways(spm, cfg, status);
	if (tx->error)
		return tx->error;
	tx->phase = MT6785_DIS_RELEASING;
	tx->error = mt6785_dis_release_mm(spm, cfg, path);
	if (!tx->error)
		tx->phase = MT6785_DIS_DONE;
	return tx->error;
}

#endif
