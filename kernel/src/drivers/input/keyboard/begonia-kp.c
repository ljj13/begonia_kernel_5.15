// SPDX-License-Identifier: GPL-2.0-only
/* MT6785 volume keys. Register layout: MediaTek mt6779-keypad.c,
 * mkukuruza/mt6785-linux 91d9e26ce3f7. Vendor map is NOT matrix-keymap.
 */
#include <linux/clk.h>
#include <linux/input.h>
#include <linux/interrupt.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include "begonia-kp.h"

#define KP_MEM 0x04
#define KP_DEB 0x18
#define KP_SEL 0x20
#define KP_MASK GENMASK(13, 0)

struct bkp {
	struct input_dev *input;
	struct clk *clk;
	void __iomem *base;
	unsigned int held, old_deb;
	int irq;
};

static irqreturn_t bkp_irq(int irq, void *data)
{
	struct bkp *kp = data;
	u32 mem = readl(kp->base + KP_MEM);
	u32 changes;
	int i;

	/* Drain all five MEM registers, including unmapped keys. */
	for (i = 1; i < 5; i++)
		readl(kp->base + KP_MEM + 4 * i);
	changes = bkp_changes(&kp->held, mem);
	for (i = 0; i < 2; i++) {
		if (!(changes & BIT(i)))
			continue;
		input_event(kp->input, EV_MSC, MSC_SCAN, i);
		input_report_key(kp->input, i ? KEY_VOLUMEDOWN : KEY_VOLUMEUP,
				 !!(kp->held & BIT(i)));
	}
	if (changes)
		input_sync(kp->input);
	return IRQ_HANDLED;
}

static void bkp_restore(void *data)
{
	struct bkp *kp = data;
	u32 val = readl(kp->base + KP_DEB);

	writel((val & ~KP_MASK) | kp->old_deb, kp->base + KP_DEB);
	if ((readl(kp->base + KP_DEB) & KP_MASK) != kp->old_deb)
		pr_err("begonia-kp: debounce restore failed\n");
	clk_disable_unprepare(kp->clk);
}

static int bkp_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np = dev->of_node;
	struct resource *res;
	struct bkp *kp;
	u32 map[72], count, deb, ext, val;
	int ret;

	if (!of_property_read_bool(np, "xiaomi,kp-clock-handoff") ||
	    of_property_read_u32(np, "mediatek,kpd-key-debounce", &deb) ||
	    of_property_read_u32(np, "mediatek,kpd-use-extend-type", &ext) ||
	    of_property_read_u32(np, "mediatek,kpd-hw-map-num", &count) ||
	    of_property_count_u32_elems(np, "mediatek,kpd-hw-init-map") != 72 ||
	    of_property_read_u32_array(np, "mediatek,kpd-hw-init-map", map, 72) ||
	    bkp_validate(map, count, deb, ext))
		return -EINVAL;
	res = platform_get_resource(pdev, IORESOURCE_MEM, 0);
	if (!res || res->start != 0x10010000 || resource_size(res) != 0x1000)
		return -EINVAL;
	kp = devm_kzalloc(dev, sizeof(*kp), GFP_KERNEL);
	if (!kp)
		return -ENOMEM;
	kp->irq = platform_get_irq(pdev, 0);
	if (kp->irq < 0)
		return kp->irq;
	kp->base = devm_ioremap_resource(dev, res);
	if (IS_ERR(kp->base))
		return PTR_ERR(kp->base);
	kp->clk = devm_clk_get(dev, "kpd");
	if (IS_ERR(kp->clk))
		return PTR_ERR(kp->clk);
	kp->input = devm_input_allocate_device(dev);
	if (!kp->input)
		return -ENOMEM;
	kp->input->name = "mtk-kpd";
	kp->input->id.bustype = BUS_HOST;
	input_set_capability(kp->input, EV_MSC, MSC_SCAN);
	input_set_capability(kp->input, EV_KEY, KEY_VOLUMEUP);
	input_set_capability(kp->input, EV_KEY, KEY_VOLUMEDOWN);
	ret = clk_prepare_enable(kp->clk);
	if (ret)
		return ret;
	if (readl(kp->base + KP_SEL) & BIT(0)) {
		clk_disable_unprepare(kp->clk);
		return -EINVAL;
	}
	val = readl(kp->base + KP_DEB);
	kp->old_deb = val & KP_MASK;
	ret = devm_add_action_or_reset(dev, bkp_restore, kp);
	if (ret)
		return ret;
	writel((val & ~KP_MASK) | deb, kp->base + KP_DEB);
	if ((readl(kp->base + KP_DEB) & KP_MASK) != deb)
		return -EIO;
	ret = input_register_device(kp->input);
	if (ret)
		return ret;
	platform_set_drvdata(pdev, kp);
	ret = devm_request_threaded_irq(dev, kp->irq, NULL, bkp_irq,
					IRQF_ONESHOT | IRQF_NO_AUTOEN, "begonia-kp", kp);
	if (ret)
		return ret;
	bkp_irq(kp->irq, kp);
	enable_irq(kp->irq);
	return 0;
}

static int __maybe_unused bkp_suspend(struct device *dev)
{
	struct bkp *kp = dev_get_drvdata(dev);

	disable_irq(kp->irq);
	return 0;
}

static int __maybe_unused bkp_resume(struct device *dev)
{
	struct bkp *kp = dev_get_drvdata(dev);

	bkp_irq(kp->irq, kp);
	enable_irq(kp->irq);
	return 0;
}
static SIMPLE_DEV_PM_OPS(bkp_pm, bkp_suspend, bkp_resume);
static const struct of_device_id bkp_ids[] = {
	{ .compatible = "xiaomi,begonia-keypad-lab" }, {}
};
MODULE_DEVICE_TABLE(of, bkp_ids);
static struct platform_driver bkp_driver = {
	.probe = bkp_probe,
	.driver = { .name = "begonia-kp", .of_match_table = bkp_ids, .pm = &bkp_pm },
};
module_platform_driver(bkp_driver);
MODULE_LICENSE("GPL");
