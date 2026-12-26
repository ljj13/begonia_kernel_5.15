// SPDX-License-Identifier: GPL-2.0-only
/* MT6785 vendor gpufreq uses VGPU11 for VGPU and VPU for VSRAM_GPU.
 * These are read-only consumers. No voting, PLL programming or GPU MMIO.
 */
#include <linux/begonia_gpufreq.h>
#include <linux/device.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/regulator/consumer.h>

struct mfg_pair {
	struct regulator *rail[2];
};

struct mfg_snapshot {
	int enabled[2];
	int selector_uv[2];
};

static int mfg_sample(struct mfg_pair *pair, struct mfg_snapshot *out)
{
	struct mfg_snapshot tmp;
	int i, ret;

	for (i = 0; i < 2; i++) {
		ret = regulator_is_enabled(pair->rail[i]);
		if (ret < 0)
			return ret;
		tmp.enabled[i] = !!ret;
		ret = regulator_get_voltage(pair->rail[i]);
		if (ret < 0)
			return ret;
		if (ret < 400000 || ret > 1193750 || ret % 6250)
			return -ERANGE;
		tmp.selector_uv[i] = ret;
	}
	*out = tmp;
	return 0;
}

static ssize_t mfg_rails_show(struct device *dev, struct device_attribute *attr,
			      char *buf)
{
	struct mfg_pair *pair = dev_get_drvdata(dev);
	struct mfg_snapshot a, b;
	int ret;

	ret = mfg_sample(pair, &a);
	if (!ret)
		ret = mfg_sample(pair, &b);
	if (ret)
		return ret;
	if (memcmp(&a, &b, sizeof(a)))
		return -EAGAIN;
	return sysfs_emit(buf, "vgpu11_enabled=%d vgpu11_selector_uv=%d vpu_enabled=%d vpu_selector_uv=%d\n",
			  a.enabled[0], a.selector_uv[0], a.enabled[1], a.selector_uv[1]);
}
static DEVICE_ATTR_RO(mfg_rails);

static ssize_t mfg_suppliers_show(struct device *dev, struct device_attribute *attr,
				  char *buf)
{
	int ret = begonia_mfg_check_suppliers(dev);

	if (ret)
		return ret;
	return sysfs_emit(buf, "supplies=2 clocks_resolved=10 power_sequence=unsupported\n");
}
static DEVICE_ATTR_RO(mfg_suppliers);

static struct attribute *mfg_attrs[] = {
	&dev_attr_mfg_rails.attr, &dev_attr_mfg_suppliers.attr, NULL,
};
ATTRIBUTE_GROUPS(mfg);

static bool mfg_path(struct device_node *np, const char *path)
{
	struct device_node *expected = of_find_node_by_path(path);
	bool same = expected && expected == np;

	of_node_put(expected);
	return same;
}

static int mfg_probe(struct platform_device *pdev)
{
	static const char * const names[] = { "vgpu11", "vpu" };
	static const char * const props[] = { "vgpu11-supply", "vpu-supply" };
	static const char * const paths[] = {
		"/pwrap@1000d000/mt6359-pmic/regulators/buck_vgpu11",
		"/pwrap@1000d000/mt6359-pmic/regulators/buck_vpu",
	};
	struct device *dev = &pdev->dev;
	struct device_node *np = dev->of_node;
	struct mfg_pair *pair;
	int i;

	if (!of_machine_is_compatible("mediatek,MT6785") || !np ||
	    !mfg_path(np, "/gpufreq"))
		return -ENODEV;
	pair = devm_kzalloc(dev, sizeof(*pair), GFP_KERNEL);
	if (!pair)
		return -ENOMEM;
	for (i = 0; i < 2; i++) {
		struct device_node *rail = of_parse_phandle(np, props[i], 0);
		const char *name;
		bool valid = rail && of_device_is_available(rail) &&
			of_property_count_u32_elems(np, props[i]) == 1 &&
			mfg_path(rail, paths[i]) &&
			!of_property_read_string(rail, "regulator-name", &name) &&
			!strcmp(name, names[i]);

		of_node_put(rail);
		if (!valid)
			return -EINVAL;
		pair->rail[i] = devm_regulator_get_optional(dev, names[i]);
		if (IS_ERR(pair->rail[i]))
			return dev_err_probe(dev, PTR_ERR(pair->rail[i]),
					     "%s unavailable\n", names[i]);
	}
	platform_set_drvdata(pdev, pair);
	return 0;
}

static const struct of_device_id mfg_of_ids[] = {
	{ .compatible = "mediatek,mt6785-gpufreq" }, { }
};
static struct platform_driver mfg_driver = {
	.probe = mfg_probe,
	.driver = {
		.name = "begonia-mfg-rails",
		.of_match_table = mfg_of_ids,
		.dev_groups = mfg_groups,
	},
};
builtin_platform_driver(mfg_driver);
