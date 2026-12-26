// SPDX-License-Identifier: GPL-2.0-only
/* MT6785 bootloader-selected CPU OPP data. Optional read-only CPU clock sampling. */
#include <linux/cpufreq.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/of_address.h>
#include <linux/io.h>
#include <linux/platform_device.h>
#include <asm/unaligned.h>

#include "begonia-opp.h"

#ifdef CONFIG_MTK_BEGONIA_CPU_RATE
struct begonia_rate {
	void __iomem *pll;
	void __iomem *div;
	int error;
};
#endif

struct begonia_tables {
#ifdef CONFIG_MTK_BEGONIA_CPU_RATE
	struct begonia_rate rate;
#endif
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

#ifdef CONFIG_MTK_BEGONIA_CPU_RATE
/* MT6785 cpufreq_v1/src/mach/mt6785/mtk_cpufreq_platform.c:
 * ARMPLL_LL/L CON0,CON1 pairs at 0x200/0x210; MP0/1 dividers at
 * 0xa2a0/0xa2a4. These are shared clock-controller resources.
 */
static int begonia_map_rate(struct device *dev, const char *compat,
			    resource_size_t base, unsigned int offset,
			    unsigned int size, void __iomem **out)
{
	struct device_node *np;
	struct resource res;
	int ret = -ENODEV;

	np = of_find_compatible_node(NULL, NULL, compat);
	if (!np)
		return ret;
	if (of_device_is_available(np))
		ret = of_address_to_resource(np, 0, &res);
	of_node_put(np);
	if (ret)
		return ret;
	if (resource_type(&res) != IORESOURCE_MEM || res.start != base ||
	    res.end < base + offset + size - 1)
		return -EINVAL;
	*out = devm_ioremap(dev, base + offset, size);
	return *out ? 0 : -ENOMEM;
}

static int begonia_rate_init(struct device *dev, struct begonia_rate *rate)
{
	int ret;

	if (!of_machine_is_compatible("mediatek,MT6785"))
		return -ENODEV;
	ret = begonia_map_rate(dev, "mediatek,apmixed", 0x1000c000, 0x200,
			       0x18, &rate->pll);
	if (ret)
		return ret;
	return begonia_map_rate(dev, "mediatek,mcucfg", 0x0c530000, 0xa2a0,
				8, &rate->div);
}

/* Match stock _cpu_freq_calc and pll_to_clk, including MHz truncation.
 * Reject inactive PLLs, unsupported muxes and reserved encodings rather
 * than attributing another clock's frequency to the ARMPLL.
 */
static int begonia_decode_khz(u32 con0, u32 con1, u32 cfg)
{
	u32 post = (con1 >> 24) & 7;
	u32 sel = (cfg >> 17) & 31;
	u32 khz, denom;

	if (con0 == ~0U || con1 == ~0U || cfg == ~0U)
		return -EIO;
	if (((cfg >> 9) & 3) != 1)
		return -EOPNOTSUPP;
	if (!(con0 & 1))
		return -ENODATA;
	if (post > 4 || sel < 8)
		return -ERANGE;
	/* Selectors 8..11, 16..20 and 24..29 use quarters, fifths, sixths. */
	denom = 3 + (sel >> 3);
	if ((sel & 7) >= denom)
		return -ERANGE;
	khz = (((con1 & 0x3fffff) * 26) >> 14) * 1000;
	khz = (khz >> post) * (denom - (sel & 7)) / denom;
	if (!khz)
		return -ENODATA;
	return khz;
}

static int begonia_read_khz(const struct begonia_rate *rate, unsigned int cl)
{
	void __iomem *pll, *div;
	u32 con0, con1, cfg;

	if (rate->error)
		return rate->error;
	if (!rate->pll || !rate->div || cl > 1)
		return -EINVAL;
	pll = rate->pll + cl * 0x10;
	div = rate->div + cl * 4;
	/* Bracket the PLL data with mux/divider reads. No cached fallback. */
	cfg = readl(div);
	con0 = readl(pll);
	con1 = readl(pll + 4);
	if (con1 != readl(pll + 4) || con0 != readl(pll) || cfg != readl(div))
		return -EAGAIN;
	return begonia_decode_khz(con0, con1, cfg);
}

static ssize_t begonia_rate_show(struct device *dev, char *buf, unsigned int cl)
{
	struct begonia_tables *data = dev_get_drvdata(dev);
	int khz = begonia_read_khz(&data->rate, cl);

	if (khz < 0)
		return khz;
	return sysfs_emit(buf, "%d\n", khz);
}

static ssize_t little_cur_khz_show(struct device *dev,
				   struct device_attribute *attr, char *buf)
{
	return begonia_rate_show(dev, buf, 0);
}
static DEVICE_ATTR_ADMIN_RO(little_cur_khz);

static ssize_t big_cur_khz_show(struct device *dev,
				struct device_attribute *attr, char *buf)
{
	return begonia_rate_show(dev, buf, 1);
}
static DEVICE_ATTR_ADMIN_RO(big_cur_khz);
#endif

static struct attribute *begonia_attrs[] = {
#ifdef CONFIG_MTK_BEGONIA_CPU_RATE
	&dev_attr_little_cur_khz.attr,
	&dev_attr_big_cur_khz.attr,
#endif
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
#ifdef CONFIG_MTK_BEGONIA_CPU_RATE
	data->rate.error = begonia_rate_init(dev, &data->rate);
	if (data->rate.error)
		dev_warn(dev, "CPU clock provider unavailable: %d\n", data->rate.error);
#endif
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
