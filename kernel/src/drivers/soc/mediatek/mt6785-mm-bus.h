/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MT6785_MM_BUS_H
#define MT6785_MM_BUS_H

#include <linux/bits.h>
#include <linux/io.h>
#include <linux/types.h>

/*
 * Inherited MM bus-protection release, following the reverse order of the
 * MT6785 MM domain in the upstream mtk-pm-domains data. This is deliberately
 * narrower than the cold-start path: it never enables clocks, toggles a WAY
 * control, changes a power-domain bit or reprograms SMI.
 *
 * cfg   = SCPSYS reg[0], 0x10001000 (INFRA)
 * status = SCPSYS reg[2], 0x1020e000 (INFRA NAO completion)
 * smi   = SCPSYS reg[4], 0x14019000 (SMI COMMON CLAMP)
 */
enum mt6785_mm_bus_phase {
	MT6785_MM_BUS_IDLE,
	MT6785_MM_BUS_CHECKING,
	MT6785_MM_BUS_RELEASING,
	MT6785_MM_BUS_VERIFYING,
	MT6785_MM_BUS_ISSUED,
	MT6785_MM_BUS_ERROR,
};

struct mt6785_mm_bus {
	enum mt6785_mm_bus_phase phase;
	int error;
	unsigned int writes;
	u32 way_before, way_after;
	u32 way_sta_before, way_sta_after;
	u32 clamp_before, clamp_after;
	u32 axi_req_before, axi_ack_before;
	u32 axi_req_after, axi_ack_after;
	u32 ext_req_before, ext_ack_before;
	u32 ext_req_after, ext_ack_after;
	u32 mm_req_before, mm_ack_before;
	u32 mm_req_after, mm_ack_after;
};

typedef int (*mt6785_mm_bus_live_fn)(void *context);

/*
 * Adopt the already-running MM protection state. The live callback must
 * prove that the caller owns the MM clock and inherited DIS supply; it must
 * not touch bus-protection registers. Both WAY enables must already be on.
 * No request latch may be active, and at least the MM TOPAXI barriers must
 * still be asserted before the first write.
 *
 * The two WAY_EN entries of the upstream MM domain are inverted. They are
 * already enabled here, so this helper only verifies their control and NAO
 * completion bits and does not perform their set/update writes. The five
 * normal W1C releases remain in upstream reverse order. Upstream defines
 * these entries with BUS_PROT_WR_IGN: the normal clear acknowledgements
 * are intentionally not polled. C174 showed on hardware that MM STA1
 * stays asserted after those five writes, so success here means only
 * "requests issued with preconditions and final invariants intact".
 * It is not evidence that a bus is accessible. The sticky status is
 * recorded verbatim, never cleared by force or reported as zero.
 *
 * After the first write every failure is latched. There is no rollback or
 * retry: the caller must keep all clocks and power references pinned and
 * reconcile the hardware state. A successful repeat returns -EALREADY.
 * This is not exclusive ownership of overlapping peers or proof that the
 * SMI/MMM path is clocked or accessible.
 */
static inline int mt6785_mm_bus_release_inherited(struct mt6785_mm_bus *bus,
						   void __iomem *cfg,
						   void __iomem *status,
						   void __iomem *smi,
						   mt6785_mm_bus_live_fn live,
						   void *context)
{
	const u32 axi = GENMASK(11, 10) | BIT(6);
	const u32 ext = GENMASK(17, 16);
	const u32 clamp = GENMASK(7, 0) & ~BIT(5);
	const u32 mm = GENMASK(5, 0) & ~BIT(2);
	u32 way, way_sta;
	int ret;

	if (!bus || !cfg || !status || !smi || !live ||
	    cfg == status || cfg == smi || status == smi)
		return -EINVAL;
	if (bus->phase != MT6785_MM_BUS_IDLE)
		return bus->error ?: -EALREADY;

	bus->phase = MT6785_MM_BUS_CHECKING;
	ret = live(context);
	if (ret)
		goto refuse;

	way = readl(cfg + 0x200) & BIT(6);
	way |= readl(cfg + 0x234) & BIT(5);
	way_sta = readl(status + 0x28) & BIT(14);
	way_sta |= readl(status) & BIT(24);
	bus->way_before = way;
	bus->way_sta_before = way_sta;
	bus->axi_req_before = readl(cfg + 0x220) & axi;
	bus->axi_ack_before = readl(cfg + 0x228) & axi;
	bus->ext_req_before = readl(cfg + 0x250) & ext;
	bus->ext_ack_before = readl(cfg + 0x258) & ext;
	bus->mm_req_before = readl(cfg + 0x2d0) & mm;
	bus->mm_ack_before = readl(cfg + 0x2ec) & mm;
	bus->clamp_before = readl(smi + 0x3c0) & clamp;

	if (way != (BIT(6) | BIT(5)) || way_sta != (BIT(14) | BIT(24)) ||
	    bus->axi_req_before || bus->ext_req_before ||
	    bus->mm_req_before || bus->mm_ack_before != mm)
		goto refuse;
	ret = live(context);
	if (ret)
		goto refuse;

	/* Reverse of upstream bp_cfg[6..0], omitting the two already-on
	 * inverted WAY_EN entries. W1C aliases only; never overwrite CTL.
	 */
	bus->phase = MT6785_MM_BUS_RELEASING;
	writel(BIT(6), cfg + 0x2a4);
	bus->writes++;
	writel(GENMASK(11, 10), cfg + 0x2a4);
	bus->writes++;
	writel(ext, cfg + 0x2ac);
	bus->writes++;
	writel(clamp, smi + 0x3c8);
	bus->writes++;
	writel(mm, cfg + 0x2d8);
	bus->writes++;

	bus->phase = MT6785_MM_BUS_VERIFYING;
	/* BUS_PROT_WR_IGN: do not wait for the five clear acknowledgements.
	 * Only check that our inherited clock/power still hold and that no
	 * active request or WAY change appeared around the writes.
	 */
	ret = live(context);
	bus->axi_req_after = readl(cfg + 0x220) & axi;
	bus->axi_ack_after = readl(cfg + 0x228) & axi;
	bus->ext_req_after = readl(cfg + 0x250) & ext;
	bus->ext_ack_after = readl(cfg + 0x258) & ext;
	bus->clamp_after = readl(smi + 0x3c0) & clamp;
	bus->mm_req_after = readl(cfg + 0x2d0) & mm;
	bus->mm_ack_after = readl(cfg + 0x2ec) & mm;
	bus->way_after = (readl(cfg + 0x200) & BIT(6)) |
			 (readl(cfg + 0x234) & BIT(5));
	bus->way_sta_after = (readl(status + 0x28) & BIT(14)) |
			     (readl(status) & BIT(24));
	if (!ret && (bus->axi_req_after || bus->ext_req_after ||
		     bus->mm_req_after))
		ret = -EBUSY;
	if (!ret && (bus->way_after != way || bus->way_sta_after != way_sta))
		ret = -EIO;
	if (!ret) {
		bus->phase = MT6785_MM_BUS_ISSUED;
		return 0;
	}
	bus->error = ret;
	bus->phase = MT6785_MM_BUS_ERROR;
	return ret;

refuse:
	/* No write occurred: keep the object reusable, but report the
	 * precondition error to the caller without modifying hardware.
	 */
	bus->phase = MT6785_MM_BUS_IDLE;
	return ret ?: -EBUSY;
}

#endif
