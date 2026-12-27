// SPDX-License-Identifier: GPL-2.0-only
/* IRQ-only port of the FPC1022 wake path, Suzaku 0d2ec0ae973e.
 * No SPI access, biometric data, reset, TEE commands or authentication.
 */
#include <linux/gpio/consumer.h>
#include <linux/interrupt.h>
#include <linux/irq.h>
#include <linux/module.h>
#include <linux/of_irq.h>
#include <linux/platform_device.h>
#include <linux/pm_wakeirq.h>
#include "begonia-fp-irq.h"

struct bfp {
	struct device *dev;
	int irq;
	atomic64_t edges;
};

static ssize_t edges_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct bfp *fp = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%lld\n", atomic64_read(&fp->edges));
}
static DEVICE_ATTR(edges, 0400, edges_show, NULL);
static struct attribute *bfp_attrs[] = { &dev_attr_edges.attr, NULL };
ATTRIBUTE_GROUPS(bfp);

static irqreturn_t bfp_thread(int irq, void *ctx)
{
	struct bfp *fp = ctx;

	atomic64_inc(&fp->edges);
	if (device_may_wakeup(fp->dev))
		pm_wakeup_event(fp->dev, 2000);
	sysfs_notify(&fp->dev->kobj, NULL, "edges");
	return IRQ_HANDLED;
}

static int bfp_init(void *ctx)
{
	struct bfp *fp = ctx;
	int ret = device_init_wakeup(fp->dev, true);

	if (ret)
		device_init_wakeup(fp->dev, false);
	return ret;
}

static int bfp_request(void *ctx)
{
	struct bfp *fp = ctx;

	return request_threaded_irq(fp->irq, NULL, bfp_thread,
				    IRQF_TRIGGER_RISING | IRQF_ONESHOT,
				    dev_name(fp->dev), fp);
}

static int bfp_attach(void *ctx)
{
	struct bfp *fp = ctx;

	return dev_pm_set_wake_irq(fp->dev, fp->irq);
}

static void bfp_detach(void *ctx)
{
	struct bfp *fp = ctx;

	dev_pm_clear_wake_irq(fp->dev);
}

static void bfp_release(void *ctx)
{
	struct bfp *fp = ctx;

	free_irq(fp->irq, fp);
}

static void bfp_disable(void *ctx)
{
	struct bfp *fp = ctx;

	device_init_wakeup(fp->dev, false);
}

static const struct bfp_ops bfp_io = {
	.init = bfp_init, .request = bfp_request, .attach = bfp_attach,
	.detach = bfp_detach, .release = bfp_release, .disable = bfp_disable,
};

static void bfp_cleanup(void *ctx)
{
	bfp_stop(&bfp_io, ctx);
}

static int bfp_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np = dev->of_node;
	struct of_phandle_args g, i;
	struct gpio_desc *line;
	struct bfp *fp;
	int ret, irq;

	if (!of_machine_is_compatible("mediatek,MT6785") || !np ||
	    !of_property_read_bool(np, "xiaomi,exclusive-fpc-irq-handoff") ||
	    !of_property_read_bool(np, "wakeup-source") ||
	    of_property_count_strings(np, "compatible") != 1 ||
	    of_find_property(np, "pinctrl-0", NULL) ||
	    of_count_phandle_with_args(np, "irq-gpios", "#gpio-cells") != 1 ||
	    of_irq_count(np) != 1)
		return -EINVAL;
	ret = of_parse_phandle_with_args(np, "irq-gpios", "#gpio-cells", 0, &g);
	if (ret)
		return ret;
	ret = of_irq_parse_one(np, 0, &i);
	if (!ret) {
		if (g.np != i.np || !of_device_is_compatible(g.np, "mediatek,mt6785-pinctrl") ||
		    !bfp_tuple(g.args, g.args_count, i.args, i.args_count))
			ret = -EINVAL;
		of_node_put(i.np);
	}
	of_node_put(g.np);
	if (ret)
		return ret;
	line = devm_gpiod_get(dev, "irq", GPIOD_ASIS);
	if (IS_ERR(line))
		return PTR_ERR(line);
	ret = gpiod_get_direction(line);
	if (ret != 1)
		return ret < 0 ? ret : -EINVAL;
	irq = platform_get_irq(pdev, 0);
	if (irq < 0)
		return irq;
	ret = gpiod_to_irq(line);
	if (ret < 0)
		return ret;
	if (irq != ret || irq_get_trigger_type(irq) != IRQ_TYPE_EDGE_RISING)
		return -EINVAL;
	fp = devm_kzalloc(dev, sizeof(*fp), GFP_KERNEL);
	if (!fp)
		return -ENOMEM;
	fp->dev = dev;
	fp->irq = irq;
	atomic64_set(&fp->edges, 0);
	platform_set_drvdata(pdev, fp);
	ret = bfp_start(&bfp_io, fp);
	if (ret)
		return ret;
	return devm_add_action_or_reset(dev, bfp_cleanup, fp);
}

static const struct of_device_id bfp_match[] = {
	{ .compatible = "xiaomi,begonia-fpc-irq-lab" }, {}
};
MODULE_DEVICE_TABLE(of, bfp_match);
static struct platform_driver bfp_driver = {
	.driver = { .name = "begonia-fpc-irq", .of_match_table = bfp_match,
		    .dev_groups = bfp_groups },
	.probe = bfp_probe,
};
module_platform_driver(bfp_driver);
MODULE_LICENSE("GPL");
