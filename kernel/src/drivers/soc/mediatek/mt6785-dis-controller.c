// SPDX-License-Identifier: GPL-2.0
/* MT6785 cold DIS controller. No automatic probe or inherited-state adoption. */
#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/io.h>
#include <linux/mutex.h>
#include <linux/of_address.h>
#include <linux/pm_domain.h>
#include <dt-bindings/clock/mt6785-clk.h>

#include "mt6785-dis-controller.h"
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
