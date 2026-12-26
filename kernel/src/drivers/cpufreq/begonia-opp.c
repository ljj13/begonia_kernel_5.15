// SPDX-License-Identifier: GPL-2.0-only
/* MT6785 bootloader-selected CPU OPP data. No PLL, SRAM or PMIC access. */
#include <linux/cpufreq.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <asm/unaligned.h>

#include "begonia-opp.h"

struct begonia_tables {
	int level;
	struct cpufreq_frequency_table freq[2][17];
};

static ssize_t nominal_opps_show(struct device *dev,
				 struct device_attribute *attr, char *buf)
{
	struct begonia_tables *data = dev_get_drvdata(dev);
	struct cpufreq_frequency_table *entry;
	const struct begonia_opp *opp;
	int pos, cl;

	pos = sysfs_emit(buf, "stock_pre_eem level=%d change_flag=0\n"
			 "cluster index kHz nominal_uV post_div clk_div\n", data->level);
	for (cl = 0; cl < 2; cl++) {
		cpufreq_for_each_entry(entry, data->freq[cl]) {
			opp = &begonia_opps[data->level][cl][entry->driver_data];
			pos += sysfs_emit_at(buf, pos, "%s %u %u %u %u %u\n",
					     cl ? "big" : "little", entry->driver_data,
					     entry->frequency, opp->uv, opp->post, opp->div);
		}
	}
	return pos;
}
static DEVICE_ATTR_RO(nominal_opps);

static struct attribute *begonia_attrs[] = {
	&dev_attr_nominal_opps.attr,
	NULL,
};
ATTRIBUTE_GROUPS(begonia);

static int begonia_opp_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np;
	struct begonia_tables *data;
	const u8 *tag;
	u32 state, change;
	int len = 0, level, cl, i, ret;

	np = of_find_compatible_node(NULL, NULL, "mediatek,mt6785-dvfsp");
	if (!np)
		return -ENODEV;
	ret = of_device_is_available(np) ? of_property_read_u32(np, "state", &state) : -ENODEV;
	if (!ret)
		ret = of_property_read_u32(np, "change_flag", &change);
	of_node_put(np);
	if (ret)
		return ret;

	tag = of_get_property(of_chosen, "atag,devinfo", &len);
	level = begonia_level(tag, len, state, change);
	if (level < 0)
		return dev_err_probe(dev, level, "unsupported DVFSP mode or devinfo\n");

	data = devm_kzalloc(dev, sizeof(*data), GFP_KERNEL);
	if (!data)
		return -ENOMEM;
	data->level = level;
	for (cl = 0; cl < 2; cl++) {
		for (i = 0; i < 16; i++) {
			data->freq[cl][i].frequency = begonia_opps[level][cl][i].khz;
			data->freq[cl][i].driver_data = i;
		}
		data->freq[cl][i].frequency = CPUFREQ_TABLE_END;
	}
	platform_set_drvdata(pdev, data);
	dev_info(dev, "stock pre-EEM level=%d max_kHz=%u/%u read-only\n",
		 level, data->freq[0][0].frequency, data->freq[1][0].frequency);
	return 0;
}

static const struct of_device_id begonia_opp_match[] = {
	{ .compatible = "mediatek,mt-cpufreq" },
	{ }
};

static struct platform_driver begonia_opp_driver = {
	.probe = begonia_opp_probe,
	.driver = {
		.name = "begonia-cpu-opp",
		.of_match_table = begonia_opp_match,
		.dev_groups = begonia_groups,
	},
};
builtin_platform_driver(begonia_opp_driver);
