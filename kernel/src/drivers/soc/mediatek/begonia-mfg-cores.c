// SPDX-License-Identifier: GPL-2.0-only
/* Isolated MT6785 SPM core provider. External owner must hold both parents,
 * MFG clock and rails for the system lifetime; no stock compatible or node.
 */
#include <linux/iopoll.h>
#include <linux/mfd/syscon.h>
#include <linux/module.h>
#include <linux/of_address.h>
#include <linux/platform_device.h>
#include <linux/pm_domain.h>
#include <linux/regmap.h>
#include "begonia-mfg-cores.h"

struct b56_provider {
	struct mutex lock;
	struct regmap *map;
	struct generic_pm_domain *list[4];
	struct genpd_onecell_data data;
	bool fault;
};

struct b56_domain {
	struct generic_pm_domain pd;
	struct b56_provider *provider;
	unsigned int id;
};

static int b56_change(struct generic_pm_domain *pd, bool on)
{
	struct b56_domain *d = container_of(pd, struct b56_domain, pd);
	struct b56_provider *p = d->provider;
	int ret = -EIO;

	mutex_lock(&p->lock);
	if (!p->fault) {
		ret = b56_step(p->map, &b56_specs[d->id], on);
		/* An ambiguous write is not safe to reverse or retry blindly. */
		if (ret) {
			p->fault = true;
			pr_err("begonia-mfg: %s on=%d rc=%d; provider quarantined\n",
			       pd->name, on, ret);
		}
	}
	mutex_unlock(&p->lock);
	return ret;
}

static int b56_on(struct generic_pm_domain *pd)
{
	return b56_change(pd, true);
}

static int b56_off(struct generic_pm_domain *pd)
{
	return b56_change(pd, false);
}

static int b56_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np = dev->of_node, *parent;
	struct b56_provider *p;
	struct b56_domain *d;
	struct resource res;
	int len, ret, i;
	u32 cells;

	if (!np || !of_machine_is_compatible("mediatek,MT6785") ||
	    !of_find_property(np, "xiaomi,exclusive-cores-parents-held", &len) || len ||
	    of_find_property(np, "power-domains", NULL) ||
	    of_property_count_u32_elems(np, "#power-domain-cells") != 1 ||
	    of_property_read_u32(np, "#power-domain-cells", &cells) || cells != 1)
		return -EINVAL;
	parent = np->parent;
	if (!parent || !of_device_is_available(parent) ||
	    !of_device_is_compatible(parent, "mediatek,mt6785-scpsys") ||
	    !of_device_is_compatible(parent, "syscon") ||
	    of_get_available_child_count(parent) != 1 ||
	    of_address_to_resource(parent, 0, &res) || res.start != 0x10006000 ||
	    resource_size(&res) != 0x1000)
		return -ENODEV;
	p = devm_kzalloc(dev, sizeof(*p), GFP_KERNEL);
	d = devm_kcalloc(dev, ARRAY_SIZE(b56_specs), sizeof(*d), GFP_KERNEL);
	if (!p || !d)
		return -ENOMEM;
	mutex_init(&p->lock);
	p->map = syscon_node_to_regmap(parent);
	if (IS_ERR(p->map))
		return PTR_ERR(p->map);
	p->data.domains = p->list;
	p->data.num_domains = ARRAY_SIZE(b56_specs);
	for (i = 0; i < p->data.num_domains; i++) {
		ret = b56_check(p->map, &b56_specs[i], false);
		if (ret)
			goto unwind;
		d[i].provider = p;
		d[i].id = i;
		d[i].pd.name = devm_kasprintf(dev, GFP_KERNEL, "begonia-mfg-core%d", i);
		if (!d[i].pd.name) {
			ret = -ENOMEM;
			goto unwind;
		}
		d[i].pd.power_on = b56_on;
		d[i].pd.power_off = b56_off;
		ret = pm_genpd_init(&d[i].pd, NULL, true);
		if (ret)
			goto unwind;
		p->list[i] = &d[i].pd;
	}
	ret = of_genpd_add_provider_onecell(np, &p->data);
	if (!ret)
		return 0;
unwind:
	while (i)
		pm_genpd_remove(p->list[--i]);
	return ret;
}

static const struct of_device_id b56_ids[] = {
	{ .compatible = "xiaomi,begonia-mfg-cores-lab" }, {}
};
static struct platform_driver b56_driver = {
	.probe = b56_probe,
	.driver = {
		.name = "begonia-mfg-cores",
		.of_match_table = b56_ids,
		.suppress_bind_attrs = true,
	},
};
builtin_platform_driver(b56_driver);
