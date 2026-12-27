// SPDX-License-Identifier: GPL-2.0-only
/* AP CCIF0 state only, no reset, ACK, doorbell, payload or modem access.
 * Requires an isolated lab host with the interconnect already accessible
 * for the lifetime of the binding. Never bind the overlapping stock nodes.
 */
#include <linux/clk.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include "begonia-ccif.h"

struct bcc {
	struct clk *clk;
	void __iomem *base;
	struct mutex lock;
	bool suspended;
};

static u32 bcc_read(void *data, unsigned int offset)
{
	struct bcc *cc = data;

	return readl(cc->base + offset);
}

static ssize_t channel_state_show(struct device *dev,
				  struct device_attribute *attr, char *buf)
{
	struct bcc *cc = dev_get_drvdata(dev);
	struct bcc_pair state;
	int ret;

	mutex_lock(&cc->lock);
	if (cc->suspended) {
		ret = -EHOSTDOWN;
		goto out;
	}
	ret = clk_prepare_enable(cc->clk);
	if (ret)
		goto out;
	ret = bcc_snapshot(cc, bcc_read, &state);
	clk_disable_unprepare(cc->clk);
	if (!ret)
		ret = sysfs_emit(buf, "busy=%06x pending=%06x rx_ring=%02x rx_sram=%u rx_exception=%x seq_error=%u\n",
				 state.busy, state.pending, state.pending & 0xff,
				 (state.pending >> 15) & 1, (state.pending >> 16) & 15,
				 (state.pending >> 21) & 1);
out:
	mutex_unlock(&cc->lock);
	return ret;
}
static DEVICE_ATTR(channel_state, 0400, channel_state_show, NULL);
static struct attribute *bcc_attrs[] = { &dev_attr_channel_state.attr, NULL };
ATTRIBUTE_GROUPS(bcc);

static int bcc_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np = dev->of_node;
	struct resource *res;
	struct bcc *cc;

	if (!of_property_read_bool(np, "xiaomi,exclusive-ap-ccif0-handoff") ||
	    !of_property_read_bool(np, "xiaomi,md-interconnect-pinned") ||
	    !of_property_read_bool(np, "xiaomi,ccif-24-channels") ||
	    of_count_phandle_with_args(np, "clocks", "#clock-cells") != 1 ||
	    of_find_property(np, "power-domains", NULL))
		return -EINVAL;
	res = platform_get_resource(pdev, IORESOURCE_MEM, 0);
	if (!res || res->start != 0x10209000 || resource_size(res) != 0x1000 ||
	    platform_get_resource(pdev, IORESOURCE_MEM, 1))
		return -EINVAL;
	cc = devm_kzalloc(dev, sizeof(*cc), GFP_KERNEL);
	if (!cc)
		return -ENOMEM;
	cc->clk = devm_clk_get(dev, "infra-ccif-ap");
	if (IS_ERR(cc->clk))
		return PTR_ERR(cc->clk);
	cc->base = devm_ioremap_resource(dev, res);
	if (IS_ERR(cc->base))
		return PTR_ERR(cc->base);
	mutex_init(&cc->lock);
	platform_set_drvdata(pdev, cc);
	return 0;
}

static int bcc_suspend(struct device *dev)
{
	struct bcc *cc = dev_get_drvdata(dev);

	mutex_lock(&cc->lock);
	cc->suspended = true;
	mutex_unlock(&cc->lock);
	return 0;
}

static int bcc_resume(struct device *dev)
{
	struct bcc *cc = dev_get_drvdata(dev);

	mutex_lock(&cc->lock);
	cc->suspended = false;
	mutex_unlock(&cc->lock);
	return 0;
}

static void bcc_shutdown(struct platform_device *pdev)
{
	bcc_suspend(&pdev->dev);
}

static SIMPLE_DEV_PM_OPS(bcc_pm, bcc_suspend, bcc_resume);
static const struct of_device_id bcc_ids[] = {
	{ .compatible = "xiaomi,begonia-ccif0-lab" }, { }
};
MODULE_DEVICE_TABLE(of, bcc_ids);
static struct platform_driver bcc_driver = {
	.probe = bcc_probe,
	.shutdown = bcc_shutdown,
	.driver = {
		.name = "begonia-ccif0-lab",
		.of_match_table = bcc_ids,
		.dev_groups = bcc_groups,
		.pm = &bcc_pm,
	},
};
module_platform_driver(bcc_driver);
MODULE_LICENSE("GPL");
