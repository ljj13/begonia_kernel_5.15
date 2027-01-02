// SPDX-License-Identifier: GPL-2.0
/* MT6785 cold DIS controller and separate inherited clock pin. No auto-probe. */
#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/init.h>
#include <linux/io.h>
#include <linux/moduleparam.h>
#include <linux/mutex.h>
#include <linux/of_address.h>
#include <linux/of.h>
#include <linux/pm_domain.h>
#include <dt-bindings/clock/mt6785-clk.h>

#include "mt6785-dis-controller.h"
#include "mt6785-dis-pll.h"
#include "mt6785-dis-power.h"

/* One physical DIS. Never devm-manage the clock or retry a partial wake. */
static DEFINE_MUTEX(dis_lock);
static struct mt6785_dis_transition dis_tx;
static struct clk *dis_mm;
static int dis_error;
static struct generic_pm_domain dis_domain = {
	.name = "mt6785-dis",
	.flags = GENPD_FLAG_ALWAYS_ON,
};

static int dis_clock_live(struct clk *mm, void __iomem *top)
{
	u32 cfg = readl(top + 0x20);

	/* CLK_CFG_0: active-low gate, six defined mm_parents. */
	if ((cfg & BIT(15)) || ((cfg >> 8) & 7) >= 6 ||
	    !__clk_is_enabled(mm) || !clk_get_rate(mm))
		return -EIO;
	return 0;
}

/* C164: parent 5 is the 1:1 TVDPLL factor, not a request to switch
 * sources. Check the physical mux as well as the CCF parent chain.
 */
static int dis_inherited_live(struct clk *mm, void __iomem *top,
			       void __iomem *spm, unsigned long rate)
{
	struct dis_pll_sample sample = {};
	u32 ctl;
	int ret;

	ret = dis_pll_check(mm, &sample);
	if (ret)
		return ret;
	if (!rate || sample.ccf != rate || dis_clock_live(mm, top) ||
	    (readl(top + 0x20) & (BIT(15) | GENMASK(10, 8))) != 0x500)
		return -EIO;
	ctl = readl(spm + 0x30c);
	if ((ctl & (GENMASK(4, 0) | BIT(8) | BIT(12))) != 0xd ||
	    !mt6785_dis_powered(spm))
		return -EHOSTDOWN;
	return 0;
}

static int dis_pin_clock(struct device_node *np, void __iomem *top,
			 void __iomem *spm)
{
	struct of_phandle_args args = {
		.np = np, .args_count = 1, .args = { TOP_MUX_MM },
	};
	struct clk *mm;
	unsigned long rate;
	int ret;

	lockdep_assert_held(&dis_lock);
	if (dis_mm)
		return dis_error ?: -EALREADY;
	mm = of_clk_get_from_provider(&args);
	if (IS_ERR(mm))
		return PTR_ERR(mm);
	ret = clk_rate_exclusive_get(mm);
	if (ret)
		goto put;
	rate = clk_get_rate(mm);
	ret = dis_inherited_live(mm, top, spm, rate);
	if (!ret)
		ret = clk_prepare(mm);
	if (ret) {
		clk_rate_exclusive_put(mm);
		goto put;
	}
	/* clk_prepare_enable() would unprepare the inherited PLL on an
	 * enable failure. Retain prepare and rate votes beyond this point.
	 */
	dis_mm = mm;
	dis_error = dis_inherited_live(mm, top, spm, rate);
	if (!dis_error)
		dis_error = clk_enable(mm);
	if (!dis_error)
		dis_error = dis_inherited_live(mm, top, spm, rate);
	return dis_error;
put:
	clk_put(mm);
	return ret;
}

int mt6785_dis_pin_inherited_clock(struct device_node *topckgen,
				   struct device_node *scpsys)
{
	struct resource t, s;
	void __iomem *top, *spm;
	int ret = -ENOMEM;

	if (!topckgen || !scpsys || !of_device_is_available(topckgen) ||
	    !of_device_is_available(scpsys) ||
	    (!of_device_is_compatible(topckgen, "mediatek,topckgen") &&
	     !of_device_is_compatible(topckgen, "mediatek,mt6785-topckgen")) ||
	    !of_device_is_compatible(scpsys, "mediatek,scpsys") ||
	    of_address_to_resource(topckgen, 0, &t) || t.start != 0x10000000 ||
	    resource_type(&t) != IORESOURCE_MEM || resource_size(&t) != 0x1000 ||
	    of_address_to_resource(scpsys, 1, &s) || s.start != 0x10006000 ||
	    resource_type(&s) != IORESOURCE_MEM || resource_size(&s) != 0x1000)
		return -EINVAL;
	top = ioremap(t.start, resource_size(&t));
	if (!top)
		return -ENOMEM;
	spm = ioremap(s.start, resource_size(&s));
	if (spm) {
		mutex_lock(&dis_lock);
		ret = dis_pin_clock(topckgen, top, spm);
		mutex_unlock(&dis_lock);
		iounmap(spm);
	}
	iounmap(top);
	return ret;
}

#ifdef CONFIG_BEGONIA_DIS_INHERIT_PIN
/*
 * Opt-in lab experiment only. Taking this reference can enter the generic
 * mtk_pll_prepare path on the already running TVDPLL and writes the MM mux
 * gate. Both were verified live first; no vote is released after the call.
 * A failed reference is diagnostic evidence, never permission to cold-start.
 */
static bool dis_pin_requested;
static int dis_pin_result = -EAGAIN;

module_param_named(dis_pin, dis_pin_requested, bool, 0400);
MODULE_PARM_DESC(dis_pin, "Begonia lab: take one validated inherited MM clock vote");

int mt6785_dis_inherit_result(void)
{
	return dis_pin_result;
}

static int __init dis_inherit_pin_init(void)
{
	struct device_node *top = NULL, *scp = NULL;
	int ret;

	if (!dis_pin_requested)
		return 0;
	top = of_find_compatible_node(NULL, NULL, "mediatek,mt6785-topckgen");
	if (!top)
		top = of_find_compatible_node(NULL, NULL, "mediatek,topckgen");
	scp = of_find_compatible_node(NULL, NULL, "mediatek,scpsys");
	if (!top || !scp)
		ret = -ENODEV;
	else
		ret = mt6785_dis_pin_inherited_clock(top, scp);
	of_node_put(scp);
	of_node_put(top);
	dis_pin_result = ret;
	pr_info("begonia-dis-inherit: requested=1 rc=%d\n", ret);
	return 0;
}
late_initcall(dis_inherit_pin_init);
#endif

static int dis_start(const struct mt6785_dis_owner *o)
{
	struct of_phandle_args args = {
		.np = o->topckgen, .args_count = 1, .args = { TOP_MUX_MM },
	};
	struct clk *mm;
	int ret;

	lockdep_assert_held(&dis_lock);
	if (dis_mm)
		return dis_error ?: -EALREADY;
	if (!mt6785_dis_isolated(o->cfg) ||
	    ((readl(o->spm + 0x160) | readl(o->spm + 0x164)) & BIT(3)))
		return -EBUSY;
	mm = of_clk_get_from_provider(&args);
	if (IS_ERR(mm))
		return PTR_ERR(mm);
	ret = clk_prepare_enable(mm);
	if (ret)
		goto put;
	ret = dis_clock_live(mm, o->top);
	if (ret)
		goto disable;
	ret = o->claim(o);
	if (ret)
		goto disable;

	/* Irreversible boundary. Pin even on timeout or provider failure. */
	dis_mm = mm;
	ret = dis_clock_live(mm, o->top);
	if (!ret)
		ret = mt6785_dis_cold_start(&dis_tx, o->spm, o->cfg, o->status, o->common);
	if (!ret)
		ret = dis_clock_live(mm, o->top);
	if (!ret)
		ret = pm_genpd_init(&dis_domain, NULL, false);
	if (!ret)
		ret = of_genpd_add_provider_simple(o->domain, &dis_domain);
	dis_error = ret;
	return ret;

disable:
	clk_disable_unprepare(mm);
put:
	clk_put(mm);
	return ret;
}

int mt6785_dis_register(const struct mt6785_dis_owner *o)
{
	struct resource res;
	u32 cells;
	int ret;

	if (!o || !o->claim || !o->common || !o->common->check_path ||
	    !o->common->base || !o->top || !o->spm || !o->cfg || !o->status ||
	    !o->domain || !o->topckgen ||
	    !of_device_is_available(o->domain) || !of_device_is_available(o->topckgen) ||
	    !of_device_is_compatible(o->domain, "xiaomi,begonia-dis-cold") ||
	    of_property_count_u32_elems(o->domain, "#power-domain-cells") != 1 ||
	    of_property_read_u32(o->domain, "#power-domain-cells", &cells) || cells ||
	    (!of_device_is_compatible(o->topckgen, "mediatek,topckgen") &&
	     !of_device_is_compatible(o->topckgen, "mediatek,mt6785-topckgen")) ||
	    of_address_to_resource(o->topckgen, 0, &res) || res.start != 0x10000000 ||
	    resource_size(&res) != 0x1000)
		return -EINVAL;
	mutex_lock(&dis_lock);
	ret = dis_start(o);
	mutex_unlock(&dis_lock);
	return ret;
}
