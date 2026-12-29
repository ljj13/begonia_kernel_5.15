// SPDX-License-Identifier: GPL-2.0-only
/* Internal PIO only. Does not boot CONSYS or expose a raw transport. */
#include <linux/clk.h>
#include <linux/delay.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/pm_runtime.h>
#include "begonia-btif.h"

struct bb_port {
	void __iomem *base;
	int result, pm_put;
	unsigned int matched;
};

static unsigned int bb_get(void *ctx, unsigned int offset)
{
	struct bb_port *p = ctx;

	return readl(p->base + offset);
}

static void bb_level(void *ctx, unsigned int value)
{
	struct bb_port *p = ctx;

	writel(value, p->base + BB_TRI);
}

static void bb_tx(void *ctx, unsigned char byte)
{
	struct bb_port *p = ctx;

	writeb(byte, p->base);
}

static unsigned char bb_rx(void *ctx)
{
	struct bb_port *p = ctx;

	return readb(p->base);
}

static void bb_pause(void)
{
	usleep_range(10, 30);
}

static const struct bb_ops bb_io = {
	.get = bb_get, .level = bb_level, .rx = bb_rx, .tx = bb_tx, .pause = bb_pause,
};

static ssize_t loop_result_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct bb_port *p = dev_get_drvdata(dev);

	return sysfs_emit(buf, "internal_pio result=%d matched=%u pm_put=%d quarantine=%d\n",
			  p->result, p->matched, p->pm_put,
			  !!p->result || p->pm_put < 0);
}
static DEVICE_ATTR_RO(loop_result);

static struct attribute *bb_attrs[] = { &dev_attr_loop_result.attr, NULL };
ATTRIBUTE_GROUPS(bb);

#ifdef CONFIG_BEGONIA_STP_ECHO
#include "begonia-stp.h"
/* Read Local Version Information; loopback only. No HCI response implied. */
static const unsigned char bb_version[] = { 1, 1, 0x10, 0 };

static int bb_check_echo(void *ctx, const unsigned char *p, unsigned int n)
{
	unsigned int *seen = ctx;

	if (*seen || n != sizeof(bb_version) || memcmp(p, bb_version, n))
		return -EBADMSG;
	(*seen)++;
	return 0;
}

static int bb_stp_echo(struct bb_port *p)
{
	unsigned char tx[16], rx[16], stage[4], h4[4];
	struct bst_rx r = { .h4 = h4, .cap = sizeof(h4) };
	unsigned int seen = 0;
	int i, n, ret;

	n = bst_wrap(tx, sizeof(tx), bb_version, 2);
	if (n != 8 || bst_wrap(tx + 8, 8, bb_version + 2, 2) != 8)
		return -EINVAL;
	ret = bb_exchange(&bb_io, p, &p->matched, tx, sizeof(tx), rx);
	if (ret)
		return ret;
	for (i = 0; i < sizeof(rx); i++) {
		ret = bst_feed(&r, stage, sizeof(stage), rx[i], 1, bb_check_echo, &seen);
		if (ret)
			return ret;
	}
	return seen == 1 && !r.pos && !r.have ? 0 : -EBADMSG;
}
#endif

/* Only empty DT flags mean the endpoint was handed over for testing. */
static bool bb_handoff(const struct device_node *np, bool echo)
{
	int len;

	if (!of_find_property(np, "xiaomi,isolated-btif-handoff", &len) || len)
		return false;
	return !echo || (of_find_property(np, "xiaomi,stp-isolated-echo", &len) && !len);
}

static int bb_probe(struct platform_device *pdev)
{
	static const unsigned long addresses[] = { 0x1100c000, 0x11000b80, 0x11000c00 };
	struct device *dev = &pdev->dev;
	struct resource *res;
	struct bb_port *p;
	struct clk *clk;
	int i, ret;

	if (!of_machine_is_compatible("mediatek,MT6785") ||
	    !bb_handoff(dev->of_node, IS_ENABLED(CONFIG_BEGONIA_STP_ECHO)) ||
	    of_device_is_compatible(dev->of_node, "mediatek,btif"))
		return -EPERM;
	for (i = 0; i < ARRAY_SIZE(addresses); i++) {
		res = platform_get_resource(pdev, IORESOURCE_MEM, i);
		if (!res || res->start != addresses[i] || resource_size(res) != (i ? 128 : 4096))
			return -EINVAL;
		if (!devm_request_mem_region(dev, res->start, resource_size(res), dev_name(dev)))
			return -EBUSY;
	}
	p = devm_kzalloc(dev, sizeof(*p), GFP_KERNEL);
	if (!p)
		return -ENOMEM;
	p->base = devm_ioremap(dev, addresses[0], 4096);
	if (!p->base)
		return -ENOMEM;
	clk = devm_clk_get(dev, "btifc");
	if (IS_ERR(clk))
		return PTR_ERR(clk);
	platform_set_drvdata(pdev, p);
	pm_runtime_enable(dev);
	ret = pm_runtime_resume_and_get(dev);
	if (ret < 0)
		goto disable;
	ret = clk_prepare_enable(clk);
	if (!ret) {
#ifdef CONFIG_BEGONIA_STP_ECHO
		p->result = bb_stp_echo(p);
#else
		p->result = bb_run(&bb_io, p, &p->matched);
#endif
		clk_disable_unprepare(clk);
		/* Keep the resources claimed even after a failed exchange. */
		if (p->result)
			dev_err(dev, "BTIF isolated test failed %d; keep isolated until reset\n",
				p->result);
	}
	p->pm_put = pm_runtime_put_sync(dev);
	if (p->pm_put < 0)
		dev_err(dev, "BTIF runtime release failed: %d\n", p->pm_put);
disable:
	pm_runtime_disable(dev);
	return ret;
}

static const struct of_device_id bb_match[] = {
	{ .compatible = "xiaomi,begonia-btif-loop-lab" }, {}
};
MODULE_DEVICE_TABLE(of, bb_match);
static struct platform_driver bb_driver = {
	.driver = { .name = "begonia-btif-loop", .of_match_table = bb_match,
		    .dev_groups = bb_groups, .suppress_bind_attrs = true },
	.probe = bb_probe,
};
module_platform_driver(bb_driver);
MODULE_LICENSE("GPL");
