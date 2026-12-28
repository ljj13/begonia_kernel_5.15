// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (c) 2014 MediaTek Inc.
 * Author: Flora Fu, MediaTek
 */

#include <linux/interrupt.h>
#include <linux/ioport.h>
#include <linux/module.h>
#include <linux/of_device.h>
#include <linux/of_irq.h>
#include <linux/regmap.h>
#include <linux/reboot.h>
#include <linux/string.h>
#include <linux/mfd/core.h>
#include <linux/mfd/mt6323/core.h>
#include <linux/mfd/mt6358/core.h>
#include <linux/mfd/mt6359/core.h>
#include <linux/mfd/mt6397/core.h>
#include <linux/mfd/mt6323/registers.h>
#include <linux/mfd/mt6358/registers.h>
#include <linux/mfd/mt6359/registers.h>
#include <linux/mfd/mt6397/registers.h>

#define MT6323_RTC_BASE		0x8000
#define MT6323_RTC_SIZE		0x40

#define MT6358_RTC_BASE		0x0588
#define MT6358_RTC_SIZE		0x3c

#define MT6397_RTC_BASE		0xe000
#define MT6397_RTC_SIZE		0x3e

#define MT6323_PWRC_BASE	0x8000
#define MT6323_PWRC_SIZE	0x40

static const struct resource mt6323_rtc_resources[] = {
	DEFINE_RES_MEM(MT6323_RTC_BASE, MT6323_RTC_SIZE),
	DEFINE_RES_IRQ(MT6323_IRQ_STATUS_RTC),
};

static const struct resource mt6358_rtc_resources[] = {
	DEFINE_RES_MEM(MT6358_RTC_BASE, MT6358_RTC_SIZE),
	DEFINE_RES_IRQ(MT6358_IRQ_RTC),
};

static const struct resource mt6397_rtc_resources[] = {
	DEFINE_RES_MEM(MT6397_RTC_BASE, MT6397_RTC_SIZE),
	DEFINE_RES_IRQ(MT6397_IRQ_RTC),
};

static const struct resource mt6358_keys_resources[] = {
	DEFINE_RES_IRQ_NAMED(MT6358_IRQ_PWRKEY, "powerkey"),
	DEFINE_RES_IRQ_NAMED(MT6358_IRQ_HOMEKEY, "homekey"),
	DEFINE_RES_IRQ_NAMED(MT6358_IRQ_PWRKEY_R, "powerkey_r"),
	DEFINE_RES_IRQ_NAMED(MT6358_IRQ_HOMEKEY_R, "homekey_r"),
};

static const struct resource mt6323_keys_resources[] = {
	DEFINE_RES_IRQ_NAMED(MT6323_IRQ_STATUS_PWRKEY, "powerkey"),
	DEFINE_RES_IRQ_NAMED(MT6323_IRQ_STATUS_FCHRKEY, "homekey"),
};

static const struct resource mt6397_keys_resources[] = {
	DEFINE_RES_IRQ_NAMED(MT6397_IRQ_PWRKEY, "powerkey"),
	DEFINE_RES_IRQ_NAMED(MT6397_IRQ_HOMEKEY, "homekey"),
};

static const struct resource mt6323_pwrc_resources[] = {
	DEFINE_RES_MEM(MT6323_PWRC_BASE, MT6323_PWRC_SIZE),
};

static const struct mfd_cell mt6323_devs[] = {
	{
		.name = "mt6323-rtc",
		.num_resources = ARRAY_SIZE(mt6323_rtc_resources),
		.resources = mt6323_rtc_resources,
		.of_compatible = "mediatek,mt6323-rtc",
	}, {
		.name = "mt6323-regulator",
		.of_compatible = "mediatek,mt6323-regulator"
	}, {
		.name = "mt6323-led",
		.of_compatible = "mediatek,mt6323-led"
	}, {
		.name = "mtk-pmic-keys",
		.num_resources = ARRAY_SIZE(mt6323_keys_resources),
		.resources = mt6323_keys_resources,
		.of_compatible = "mediatek,mt6323-keys"
	}, {
		.name = "mt6323-pwrc",
		.num_resources = ARRAY_SIZE(mt6323_pwrc_resources),
		.resources = mt6323_pwrc_resources,
		.of_compatible = "mediatek,mt6323-pwrc"
	},
};

static const struct mfd_cell mt6358_devs[] = {
	{
		.name = "mt6358-regulator",
		.of_compatible = "mediatek,mt6358-regulator"
	}, {
		.name = "mt6358-rtc",
		.num_resources = ARRAY_SIZE(mt6358_rtc_resources),
		.resources = mt6358_rtc_resources,
		.of_compatible = "mediatek,mt6358-rtc",
	}, {
		.name = "mt6358-sound",
		.of_compatible = "mediatek,mt6358-sound"
	}, {
		.name = "mt6358-keys",
		.num_resources = ARRAY_SIZE(mt6358_keys_resources),
		.resources = mt6358_keys_resources,
		.of_compatible = "mediatek,mt6358-keys"
	},
};

static const struct mfd_cell mt6359_devs[] = {
	{
		.name = "mt6359-regulator",
		.of_compatible = "mediatek,mt6359-regulator",
	},
	{
		/* Bind the optional read-only Begonia power monitor to the vendor
		 * DT child mt635x-auxadc (compatible mediatek,mt6359-auxadc).
		 * No driver is bound unless CONFIG_BEGONIA_POWER_MON is enabled.
		 */
		.name = "mt6359-auxadc",
		.of_compatible = "mediatek,mt6359-auxadc",
	},
	{
		.name = "mt6359-rtc",
		.num_resources = ARRAY_SIZE(mt6358_rtc_resources),
		.resources = mt6358_rtc_resources,
		.of_compatible = "mediatek,mt6358-rtc",
	},
	{ .name = "mt6359-sound", },
};

static const struct mfd_cell mt6397_devs[] = {
	{
		.name = "mt6397-rtc",
		.num_resources = ARRAY_SIZE(mt6397_rtc_resources),
		.resources = mt6397_rtc_resources,
		.of_compatible = "mediatek,mt6397-rtc",
	}, {
		.name = "mt6397-regulator",
		.of_compatible = "mediatek,mt6397-regulator",
	}, {
		.name = "mt6397-codec",
		.of_compatible = "mediatek,mt6397-codec",
	}, {
		.name = "mt6397-clk",
		.of_compatible = "mediatek,mt6397-clk",
	}, {
		.name = "mt6397-pinctrl",
		.of_compatible = "mediatek,mt6397-pinctrl",
	}, {
		.name = "mtk-pmic-keys",
		.num_resources = ARRAY_SIZE(mt6397_keys_resources),
		.resources = mt6397_keys_resources,
		.of_compatible = "mediatek,mt6397-keys"
	}
};

struct chip_data {
	u32 cid_addr;
	u32 cid_shift;
	const struct mfd_cell *cells;
	int cell_size;
	int (*irq_init)(struct mt6397_chip *chip);
};

static const struct chip_data mt6323_core = {
	.cid_addr = MT6323_CID,
	.cid_shift = 0,
	.cells = mt6323_devs,
	.cell_size = ARRAY_SIZE(mt6323_devs),
	.irq_init = mt6397_irq_init,
};

static const struct chip_data mt6358_core = {
	.cid_addr = MT6358_SWCID,
	.cid_shift = 8,
	.cells = mt6358_devs,
	.cell_size = ARRAY_SIZE(mt6358_devs),
	.irq_init = mt6358_irq_init,
};

static const struct chip_data mt6359_core = {
	.cid_addr = MT6359_SWCID,
	.cid_shift = 8,
	.cells = mt6359_devs,
	.cell_size = ARRAY_SIZE(mt6359_devs),
	.irq_init = mt6358_irq_init,
};

static const struct chip_data mt6397_core = {
	.cid_addr = MT6397_CID,
	.cid_shift = 0,
	.cells = mt6397_devs,
	.cell_size = ARRAY_SIZE(mt6397_devs),
	.irq_init = mt6397_irq_init,
};

#ifdef CONFIG_BEGONIA_RTC_MARKER_OBSERVER
struct begonia_rtc_observer {
	struct notifier_block nb;
	struct mt6397_chip *pmic;
};

/* Blocking reboot notifier only. Never select a boot mode or initiate reset. */
static int begonia_rtc_observe(struct notifier_block *nb, unsigned long action,
			       void *cmd)
{
	struct begonia_rtc_observer *obs = container_of(nb,
					struct begonia_rtc_observer, nb);
	struct mt6397_chip *pmic = obs->pmic;
	unsigned int pdn1;
	int ret;

	if (action != SYS_RESTART || !cmd || strcmp(cmd, "bootloader"))
		return NOTIFY_DONE;

	ret = regmap_read(pmic->regmap, MT6359_RTC_PDN1, &pdn1);
	if (ret)
		dev_warn(pmic->dev, "RTC observer: PDN1 unavailable (%d)\n", ret);
	else
		/* Bit 13 is a candidate from MT6358, not a verified mode. */
		dev_info(pmic->dev, "RTC observer: PDN1[13]=%u (unverified)\n",
			 (unsigned int)!!(pdn1 & BIT(13)));

	return NOTIFY_DONE;
}

static bool begonia_rtc_board(struct device_node *np)
{
	struct device_node *rtc, *tray, *parent;
	bool match;

	if (!np || !of_machine_is_compatible("mediatek,MT6785") ||
	    !of_device_is_compatible(np, "mediatek,mt6359-pmic") ||
	    !of_device_is_compatible(np, "mediatek,mt6359"))
		return false;

	parent = of_find_node_by_path("/pwrap@1000d000/mt6359-pmic");
	match = parent == np;
	of_node_put(parent);
	if (!match)
		return false;

	rtc = of_get_child_by_name(np, "mt6359_rtc");
	match = rtc && of_device_is_available(rtc) &&
		of_device_is_compatible(rtc, "mediatek,mt6359-rtc");
	of_node_put(rtc);
	if (!match)
		return false;

	tray = of_find_compatible_node(NULL, NULL, "xiaomi,simtray-status");
	match = tray && of_device_is_available(tray);
	of_node_put(tray);
	return match;
}

static void begonia_rtc_attach(struct mt6397_chip *pmic,
			       const struct chip_data *core)
{
	struct begonia_rtc_observer *obs;
	int ret;

	if (core != &mt6359_core || pmic->chip_id != MT6359_CHIP_ID ||
	    !begonia_rtc_board(pmic->dev->of_node))
		return;

	obs = devm_kzalloc(pmic->dev, sizeof(*obs), GFP_KERNEL);
	if (!obs) {
		dev_warn(pmic->dev, "RTC observer: no memory\n");
		return;
	}
	obs->pmic = pmic;
	obs->nb.notifier_call = begonia_rtc_observe;
	ret = devm_register_reboot_notifier(pmic->dev, &obs->nb);
	if (ret)
		dev_warn(pmic->dev, "RTC observer: registration failed (%d)\n", ret);
}
#endif

#ifdef CONFIG_BEGONIA_E8_LAB
#include <linux/of_platform.h>

static void begonia_fg_unregister(void *data)
{
	struct platform_device *pdev = data;

	of_platform_device_destroy(&pdev->dev, NULL);
}

static void begonia_fg_attach(struct mt6397_chip *pmic)
{
	struct device_node *np = pmic->dev->of_node, *child;
	struct platform_device *pdev;
	int count = 0;

	if (pmic->chip_id != MT6359_CHIP_ID || !np ||
	    !of_machine_is_compatible("mediatek,MT6785"))
		return;
	child = of_find_node_by_path("/pwrap@1000d000/mt6359-pmic");
	if (child != np) {
		of_node_put(child);
		return;
	}
	of_node_put(child);
	for_each_available_child_of_node(np, child)
		if (of_device_is_compatible(child, "xiaomi,begonia-mt6359-fg-lab"))
			count++;
	if (count != 1) {
		dev_info(pmic->dev, "E8 gauge inactive: lab children=%d\n", count);
		return;
	}
	child = of_find_node_by_path("/pwrap@1000d000/mt6359-pmic/begonia-fg-lab");
	if (!child || child->parent != np || !of_device_is_available(child) ||
	    of_property_count_strings(child, "compatible") != 1 ||
	    !of_device_is_compatible(child, "xiaomi,begonia-mt6359-fg-lab") ||
	    !of_property_read_bool(child, "xiaomi,exclusive-fg-and-auxadc"))
		goto out;
	pdev = of_platform_device_create(child, NULL, pmic->dev);
	if (!pdev || devm_add_action_or_reset(pmic->dev, begonia_fg_unregister, pdev))
		dev_warn(pmic->dev, "E8 gauge child unavailable\n");
out:
	of_node_put(child);
}
#endif

static int mt6397_probe(struct platform_device *pdev)
{
	int ret;
	unsigned int id = 0;
	struct mt6397_chip *pmic;
	const struct chip_data *pmic_core;

	pmic = devm_kzalloc(&pdev->dev, sizeof(*pmic), GFP_KERNEL);
	if (!pmic)
		return -ENOMEM;

	pmic->dev = &pdev->dev;

	/*
	 * mt6397 MFD is child device of soc pmic wrapper.
	 * Regmap is set from its parent.
	 */
	pmic->regmap = dev_get_regmap(pdev->dev.parent, NULL);
	if (!pmic->regmap)
		return -ENODEV;

	pmic_core = of_device_get_match_data(&pdev->dev);
	if (!pmic_core)
		return -ENODEV;

	ret = regmap_read(pmic->regmap, pmic_core->cid_addr, &id);
	if (ret) {
		dev_err(&pdev->dev, "Failed to read chip id: %d\n", ret);
		return ret;
	}

	pmic->chip_id = (id >> pmic_core->cid_shift) & 0xff;

	platform_set_drvdata(pdev, pmic);

	pmic->irq = platform_get_irq(pdev, 0);
	if (pmic->irq <= 0)
		return pmic->irq;

	ret = pmic_core->irq_init(pmic);
	if (ret)
		return ret;

	ret = devm_mfd_add_devices(&pdev->dev, PLATFORM_DEVID_NONE,
				   pmic_core->cells, pmic_core->cell_size,
				   NULL, 0, pmic->irq_domain);
	if (ret) {
		irq_domain_remove(pmic->irq_domain);
		dev_err(&pdev->dev, "failed to add child devices: %d\n", ret);
	}

#ifdef CONFIG_BEGONIA_RTC_MARKER_OBSERVER
	if (!ret)
		begonia_rtc_attach(pmic, pmic_core);
#endif

#ifdef CONFIG_BEGONIA_E8_LAB
	if (!ret && pmic_core == &mt6359_core)
		begonia_fg_attach(pmic);
#endif
	return ret;
}

static const struct of_device_id mt6397_of_match[] = {
	{
		.compatible = "mediatek,mt6323",
		.data = &mt6323_core,
	}, {
		.compatible = "mediatek,mt6358",
		.data = &mt6358_core,
	}, {
		.compatible = "mediatek,mt6359",
		.data = &mt6359_core,
	}, {
		.compatible = "mediatek,mt6397",
		.data = &mt6397_core,
	}, {
		/* sentinel */
	}
};
MODULE_DEVICE_TABLE(of, mt6397_of_match);

static const struct platform_device_id mt6397_id[] = {
	{ "mt6397", 0 },
	{ },
};
MODULE_DEVICE_TABLE(platform, mt6397_id);

static struct platform_driver mt6397_driver = {
	.probe = mt6397_probe,
	.driver = {
		.name = "mt6397",
		.of_match_table = mt6397_of_match,
	},
	.id_table = mt6397_id,
};

module_platform_driver(mt6397_driver);

MODULE_AUTHOR("Flora Fu, MediaTek");
MODULE_DESCRIPTION("Driver for MediaTek MT6397 PMIC");
MODULE_LICENSE("GPL");
