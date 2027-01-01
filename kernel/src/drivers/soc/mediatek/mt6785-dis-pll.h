/* SPDX-License-Identifier: GPL-2.0 */
#ifndef MT6785_DIS_PLL_H
#define MT6785_DIS_PLL_H

#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/io.h>
#include <linux/of_address.h>
#include <dt-bindings/clock/mt6785-clk.h>

struct dis_pll_sample {
	u32 en, power, pcw, div, votes;
	unsigned long input, programmed, ccf;
};

/* Only the MT6785 TVDPLL layout: 22-bit PCW, 8 integer bits, PD[26:24].
 * Programmed frequency is not a measurement of PLL lock or output.
 */
static inline int dis_pll_check(struct clk *mm, struct dis_pll_sample *s)
{
	struct clk_hw *hw = __clk_get_hw(mm), *factor, *pll, *ref;
	struct device_node *np;
	struct resource res;
	void __iomem *base;
	u32 con1, cells;
	int ret = -ENXIO;

	if (!hw || strcmp(clk_hw_get_name(hw), "mm_sel"))
		return -ENODEV;
	factor = clk_hw_get_parent(hw);
	if (!factor || factor != clk_hw_get_parent_by_index(hw, 5) ||
	    strcmp(clk_hw_get_name(factor), "tvdpll_mainpll_d2_ck"))
		return -ESTALE;
	pll = clk_hw_get_parent(factor);
	if (!pll || strcmp(clk_hw_get_name(pll), "tvdpll"))
		return -ENODEV;
	ref = clk_hw_get_parent(pll);
	if (!ref)
		return -ENOLINK;
	np = of_find_compatible_node(NULL, NULL, "mediatek,mt6785-apmixed");
	if (!np) {
		/* LK may supply the original MT6785 FDT, not the dist DTB. */
		np = of_find_node_by_path("/apmixed@1000c000");
		if (!np || !of_device_is_compatible(np, "mediatek,apmixed"))
			goto out;
	}
	if (!of_device_is_available(np) ||
	    of_property_count_u32_elems(np, "#clock-cells") != 1 ||
	    of_property_read_u32(np, "#clock-cells", &cells) || cells != 1 ||
	    of_address_to_resource(np, 0, &res) ||
	    res.start != 0x1000c000 || resource_size(&res) != 0x1000 ||
	    resource_type(&res) != IORESOURCE_MEM)
		goto out;
	base = ioremap(res.start, resource_size(&res));
	if (!base) {
		ret = -ENOMEM;
		goto out;
	}
	s->power = readl(base + 0x27c) & 3;
	s->en = readl(base + 0x270) & 1;
	con1 = readl(base + 0x274);
	s->pcw = con1 & GENMASK(21, 0);
	s->div = BIT((con1 >> 24) & 7);
	s->votes = __clk_get_enable_count(mm);
	s->input = clk_hw_get_rate(ref);
	s->ccf = clk_get_rate(mm);
	ret = -EIO;
	if (s->input == 26000000 && s->pcw && s->power == 1 && s->en) {
		s->programmed = DIV_ROUND_UP_ULL((u64)s->input * s->pcw, s->div << 14);
		if (s->programmed == s->ccf && s->ccf == clk_hw_get_rate(pll) &&
		    clk_hw_is_prepared(pll) && __clk_is_enabled(mm))
			ret = 0;
	}
	if (con1 != readl(base + 0x274) || s->en != (readl(base + 0x270) & 1) ||
	    s->power != (readl(base + 0x27c) & 3) || factor != clk_hw_get_parent(hw))
		ret = -ESTALE;
	iounmap(base);
out:
	of_node_put(np);
	return ret;
}

#endif
