// SPDX-License-Identifier: GPL-2.0-only
/* Fixed lab topology. No dynamic overlay removal or vendor binding. */
#include <linux/clk.h>
#include <linux/iopoll.h>
#include <linux/mfd/syscon.h>
#include <linux/module.h>
#include <linux/of_address.h>
#include <linux/platform_device.h>
#include <linux/pm_domain.h>
#include <linux/regmap.h>
#include <linux/regulator/consumer.h>
#include <dt-bindings/clock/mt6785-clk.h>
#include "begonia-mfg-chain.h"

struct b57_domain {
	struct generic_pm_domain pd;
	struct b57_chain *chain;
	unsigned int id;
};
struct b57_chain {
	struct b57_hw hw;
	struct mutex lock;
	struct b57_domain d[6];
	struct generic_pm_domain *domains[6];
	struct genpd_onecell_data data;
};

static int b57_switch(struct generic_pm_domain *pd, bool on)
{
	struct b57_domain *d = container_of(pd, struct b57_domain, pd);
	struct b57_chain *c = d->chain;
	int ret;

	mutex_lock(&c->lock);
	ret = b57_transition(&c->hw, d->id, on);
	mutex_unlock(&c->lock);
	if (ret)
		pr_err_ratelimited("%s on=%d rc=%d MFG chain quarantined\n", pd->name, on, ret);
	return ret;
}

static int b57_on(struct generic_pm_domain *pd)
{
	return b57_switch(pd, true);
}

static int b57_off(struct generic_pm_domain *pd)
{
	return b57_switch(pd, false);
}

static int b57_register(struct b57_chain *c, struct device_node *np)
{
	static const char * const names[] = {
		"lab-core0", "lab-core1", "lab-core2", "lab-core3", "lab-mfg", "lab-mfg-async"
	};
	/* 5.15 refuses removal of a subdomain that still has children.
	 * Install the ASYNC -> MFG edge first, remove it last.
	 */
	static const unsigned int child[] = { B57_GPU, 0, 1, 2, 3 };
	int i, j = 0, ret;

	c->data.domains = c->domains;
	c->data.num_domains = ARRAY_SIZE(names);
	for (i = 0; i < ARRAY_SIZE(names); i++) {
		struct b57_domain *d = &c->d[i];

		d->chain = c;
		d->id = i;
		d->pd.name = names[i];
		d->pd.power_on = b57_on;
		d->pd.power_off = b57_off;
		ret = pm_genpd_init(&d->pd, NULL, true);
		if (ret)
			goto undo;
		c->domains[i] = &d->pd;
	}
	for (j = 0; j < ARRAY_SIZE(child); j++) {
		ret = pm_genpd_add_subdomain(c->domains[j ? B57_GPU : B57_ASYNC],
					     c->domains[child[j]]);
		if (ret)
			goto undo;
	}
	ret = of_genpd_add_provider_onecell(np, &c->data);
	if (!ret)
		return 0;
undo:
	while (j) {
		j--;
		pm_genpd_remove_subdomain(c->domains[j ? B57_GPU : B57_ASYNC],
					  c->domains[child[j]]);
	}
	while (i)
		pm_genpd_remove(c->domains[--i]);
	return ret;
}

static struct regmap *b57_map(struct device_node *np, const char *compat, unsigned int base)
{
	struct resource res;

	if (!np || !of_device_is_available(np) || !of_device_is_compatible(np, compat) ||
	    !of_device_is_compatible(np, "syscon") || of_address_to_resource(np, 0, &res) ||
	    res.start != base || resource_size(&res) != 0x1000)
		return ERR_PTR(-EINVAL);
	return syscon_node_to_regmap(np);
}

static bool b57_supply(struct device_node *np, const char *prop, const char *name)
{
	struct device_node *n = of_parse_phandle(np, prop, 0);
	const char *value;
	bool ok = n && of_device_is_available(n) && of_property_count_u32_elems(np, prop) == 1 &&
		!of_property_read_string(n, "regulator-name", &value) && !strcmp(value, name);

	of_node_put(n);
	return ok;
}

static bool b57_clock(struct device_node *np)
{
	struct of_phandle_args spec;
	struct resource res;
	bool ok;

	if (of_count_phandle_with_args(np, "clocks", "#clock-cells") != 1 ||
	    of_property_count_strings(np, "clock-names") != 1 ||
	    of_property_match_string(np, "clock-names", "mfg") != 0 ||
	    of_parse_phandle_with_args(np, "clocks", "#clock-cells", 0, &spec))
		return false;
	ok = spec.args_count == 1 && spec.args[0] == TOP_MUX_MFG &&
		of_device_is_available(spec.np) &&
		of_device_is_compatible(spec.np, "mediatek,mt6785-topckgen") &&
		!of_address_to_resource(spec.np, 0, &res) && res.start == 0x10000000;
	of_node_put(spec.np);
	return ok;
}

static int b57_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np = dev->of_node, *infra;
	struct b57_chain *c;
	struct b57_hw *hw;
	unsigned int v, cells;
	int len, ret;

	if (!np || !np->parent || !of_machine_is_compatible("mediatek,MT6785") ||
	    !of_find_property(np, "xiaomi,exclusive-mfg-cold-handoff", &len) || len ||
	    of_find_property(np, "power-domains", NULL) ||
	    of_get_available_child_count(np->parent) != 1 ||
	    of_property_count_u32_elems(np, "#power-domain-cells") != 1 ||
	    of_property_read_u32(np, "#power-domain-cells", &cells) || cells != 1 ||
	    of_property_count_u32_elems(np, "mediatek,infracfg") != 1 ||
	    !b57_clock(np) ||
	    !b57_supply(np, "vgpu11-supply", "vgpu") || !b57_supply(np, "vpu-supply", "vsram_gpu"))
		return -EINVAL;
	c = devm_kzalloc(dev, sizeof(*c), GFP_KERNEL);
	if (!c)
		return -ENOMEM;
	mutex_init(&c->lock);
	hw = &c->hw;
	hw->spm = b57_map(np->parent, "mediatek,mt6785-scpsys", 0x10006000);
	if (IS_ERR(hw->spm))
		return PTR_ERR(hw->spm);
	infra = of_parse_phandle(np, "mediatek,infracfg", 0);
	hw->infra = b57_map(infra, "mediatek,mt6785-infracfg", 0x10001000);
	of_node_put(infra);
	if (IS_ERR(hw->infra))
		return PTR_ERR(hw->infra);
	hw->clk = devm_clk_get(dev, "mfg");
	if (IS_ERR(hw->clk))
		return PTR_ERR(hw->clk);
	hw->gpu = devm_regulator_get_optional(dev, "vgpu11");
	if (IS_ERR(hw->gpu))
		return PTR_ERR(hw->gpu);
	hw->sram = devm_regulator_get_optional(dev, "vpu");
	if (IS_ERR(hw->sram))
		return PTR_ERR(hw->sram);
	ret = b57_pair(hw);
	if (ret)
		return ret;
	ret = b57_check(hw->spm, B57_ASYNC, false);
	if (ret)
		return ret;
	ret = regmap_read(hw->infra, 0x258, &v);
	if (ret || (v & GENMASK(21, 19)) != GENMASK(21, 19))
		return ret ? ret : -EBUSY;
	ret = regmap_read(hw->infra, 0x228, &v);
	if (ret || (v & GENMASK(22, 21)) != GENMASK(22, 21))
		return ret ? ret : -EBUSY;
	return b57_register(c, np);
}
static const struct of_device_id b57_ids[] = {
	{ .compatible = "xiaomi,begonia-mfg-chain-lab" }, {}
};
static struct platform_driver b57_driver = {
	.probe = b57_probe,
	.driver = {
		.name = "begonia-mfg-chain",
		.of_match_table = b57_ids,
		.suppress_bind_attrs = true,
	},
};
builtin_platform_driver(b57_driver);
