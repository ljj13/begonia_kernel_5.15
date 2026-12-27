// SPDX-License-Identifier: GPL-2.0-only
/* One isolated, already powered GPS stream. Never take over live CONSYS. */
#include <linux/clk.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/platform_data/begonia-gnss.h>
#include <linux/pm_runtime.h>
#include "begonia-gps-pio.h"

struct bg_port {
	struct device *dev;
	void __iomem *base;
	struct clk *clk;
	struct mutex lock;
	bool used, active, suspended;
	struct bg_frame frame;
	struct platform_device *child;
};

static unsigned int bg_get(void *ctx, unsigned int off)
{
	struct bg_port *p = ctx;

	return readl(p->base + off);
}

static unsigned char bg_read(void *ctx)
{
	struct bg_port *p = ctx;

	return readb(p->base);
}

static const struct bb_ops bg_ops = { .get = bg_get, .rx = bg_read };

static int bg_claim(void *ctx, unsigned int channel)
{
	struct bg_port *p = ctx;
	int ret = -EBUSY;

	if (channel != 2)
		return -EINVAL;
	mutex_lock(&p->lock);
	if (p->used || p->suspended)
		goto out;
	ret = pm_runtime_resume_and_get(p->dev);
	if (ret < 0)
		goto out;
	ret = clk_prepare_enable(p->clk);
	if (ret)
		goto put;
	/* A nonempty FIFO cannot prove frame alignment or generation. Do
	 * not drain it. Require a new externally isolated handoff instead. */
	p->used = true;
	ret = bg_guard(&bg_ops, p);
	if (!ret && (bg_get(p, BB_LSR) & (BB_TEMT | BB_DR)) != BB_TEMT)
		ret = -EBUSY;
	if (!ret) {
		p->active = true;
		goto out;
	}
	clk_disable_unprepare(p->clk);
put:
	pm_runtime_put_sync(p->dev);
out:
	mutex_unlock(&p->lock);
	return ret;
}

static int bg_receive(void *ctx, unsigned int channel, unsigned char *buf, unsigned int size)
{
	struct bg_port *p = ctx;
	int ret = -ENOLINK;

	mutex_lock(&p->lock);
	if (channel == 2 && p->active)
		ret = bg_recv(&p->frame, &bg_ops, p, buf, size);
	mutex_unlock(&p->lock);
	return ret;
}

static int bg_release(void *ctx, unsigned int channel)
{
	struct bg_port *p = ctx;
	int ret = -EINVAL;

	mutex_lock(&p->lock);
	if (channel == 2 && p->active) {
		p->active = false;
		memzero_explicit(&p->frame, sizeof(p->frame));
		clk_disable_unprepare(p->clk);
		ret = pm_runtime_put_sync(p->dev);
	}
	mutex_unlock(&p->lock);
	return ret < 0 ? ret : 0;
}

static int bg_suspend(struct device *dev)
{
	struct bg_port *p = dev_get_drvdata(dev);
	int ret;

	mutex_lock(&p->lock);
	ret = p->active ? -EBUSY : 0;
	if (!ret)
		p->suspended = true;
	mutex_unlock(&p->lock);
	return ret;
}

static int bg_resume(struct device *dev)
{
	struct bg_port *p = dev_get_drvdata(dev);

	mutex_lock(&p->lock);
	p->suspended = false;
	mutex_unlock(&p->lock);
	return 0;
}
static SIMPLE_DEV_PM_OPS(bg_pm, bg_suspend, bg_resume);

static int bg_probe(struct platform_device *pdev)
{
	static const unsigned long addr[] = { 0x1100c000, 0x11000b80, 0x11000c00 };
	struct device *dev = &pdev->dev;
	struct device_node *np;
	struct resource *res;
	struct bg_port *p;
	struct begonia_gnss_link link = {
		.claim = bg_claim, .recv = bg_receive, .release = bg_release,
	};
	int i;

	if (!of_machine_is_compatible("mediatek,MT6785") ||
	    of_property_count_strings(dev->of_node, "compatible") != 1 ||
	    !of_property_read_bool(dev->of_node, "xiaomi,exclusive-powered-gps-pio") ||
	    !of_property_read_bool(dev->of_node, "xiaomi,mandatory-channel2-only"))
		return -EPERM;
	for_each_of_allnodes(np) {
		if (of_device_is_available(np) &&
		    (of_device_is_compatible(np, "mediatek,btif") ||
		     of_device_is_compatible(np, "mediatek,mt6785-consys"))) {
			of_node_put(np);
			return -EBUSY;
		}
	}
	for (i = 0; i < ARRAY_SIZE(addr); i++) {
		res = platform_get_resource(pdev, IORESOURCE_MEM, i);
		if (!res || res->start != addr[i] || resource_size(res) != (i ? 128 : 4096))
			return -EINVAL;
		if (!devm_request_mem_region(dev, res->start, resource_size(res), dev_name(dev)))
			return -EBUSY;
	}
	p = devm_kzalloc(dev, sizeof(*p), GFP_KERNEL);
	if (!p)
		return -ENOMEM;
	mutex_init(&p->lock);
	p->dev = dev;
	p->base = devm_ioremap(dev, addr[0], 4096);
	if (!p->base)
		return -ENOMEM;
	p->clk = devm_clk_get(dev, "btifc");
	if (IS_ERR(p->clk))
		return PTR_ERR(p->clk);
	platform_set_drvdata(pdev, p);
	link.ctx = p;
	pm_runtime_enable(dev);
	p->child = platform_device_register_data(dev, "begonia-stp-gnss",
			PLATFORM_DEVID_AUTO, &link, sizeof(link));
	if (IS_ERR(p->child)) {
		pm_runtime_disable(dev);
		return PTR_ERR(p->child);
	}
	return 0;
}

static int bg_remove(struct platform_device *pdev)
{
	struct bg_port *p = platform_get_drvdata(pdev);

	platform_device_unregister(p->child);
	pm_runtime_disable(p->dev);
	return 0;
}
static const struct of_device_id bg_match[] = {
	{ .compatible = "xiaomi,begonia-gps-pio-lab" }, {}
};
MODULE_DEVICE_TABLE(of, bg_match);
static struct platform_driver bg_driver = {
	.probe = bg_probe, .remove = bg_remove,
	.driver = { .name = "begonia-gps-pio", .of_match_table = bg_match, .pm = &bg_pm },
};
module_platform_driver(bg_driver);
MODULE_LICENSE("GPL");
