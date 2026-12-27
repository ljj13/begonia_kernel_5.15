// SPDX-License-Identifier: GPL-2.0-only
/* Begonia: GPS LNA active-high gate, not a GNSS receiver or a voltage rail.
 * The vendor CONSYS owner must relinquish GPIO74 and all LNA pinctrl states
 * before instantiating the lab node. Do not replay SR (aliases DIR).
 */
#include <linux/gpio/consumer.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/regulator/driver.h>
#include <linux/regulator/machine.h>
#include "begonia-gps-lna.h"

struct blna {
	struct gpio_desc *gate;
	struct device *dev;
	struct mutex lock;
	int fault;
	bool stopped;
};

static int blna_read(void *ctx)
{
	struct blna *l = ctx;
	int ret = gpiod_get_direction(l->gate);

	if (ret)
		return ret < 0 ? ret : -EIO;
	return gpiod_get_raw_value_cansleep(l->gate);
}

static int blna_drive(void *ctx, int high)
{
	struct blna *l = ctx;

	return gpiod_direction_output_raw(l->gate, high);
}

static const struct blna_io blna_ops = { .read = blna_read, .drive = blna_drive };

static int blna_set(struct regulator_dev *rdev, int on)
{
	struct blna *l = rdev_get_drvdata(rdev);
	int ret;

	mutex_lock(&l->lock);
	ret = on && l->stopped ? -ESHUTDOWN : blna_switch(&blna_ops, l, on, &l->fault);
	if (l->fault)
		dev_err_ratelimited(l->dev, "LNA low not confirmed: %d\n", ret);
	mutex_unlock(&l->lock);
	return ret;
}

static int blna_enable(struct regulator_dev *rdev)
{
	return blna_set(rdev, 1);
}

static int blna_disable(struct regulator_dev *rdev)
{
	return blna_set(rdev, 0);
}

static int blna_enabled(struct regulator_dev *rdev)
{
	struct blna *l = rdev_get_drvdata(rdev);
	int ret;

	mutex_lock(&l->lock);
	ret = l->fault ? -EIO : blna_read(l);
	mutex_unlock(&l->lock);
	return ret;
}

static const struct regulator_ops blna_reg_ops = {
	.enable = blna_enable, .disable = blna_disable, .is_enabled = blna_enabled,
};
static const struct regulator_desc blna_desc = {
	.name = "begonia-gps-lna", .type = REGULATOR_VOLTAGE,
	.owner = THIS_MODULE, .ops = &blna_reg_ops,
};

static void blna_stop(void *ctx)
{
	struct blna *l = ctx;

	mutex_lock(&l->lock);
	l->stopped = true;
	if (blna_switch(&blna_ops, l, 0, &l->fault))
		dev_err(l->dev, "shutdown: LNA low unconfirmed\n");
	mutex_unlock(&l->lock);
}

static void blna_shutdown(struct platform_device *pdev)
{
	blna_stop(platform_get_drvdata(pdev));
}

static int blna_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np = dev->of_node, *conn;
	struct regulator_init_data init = {};
	struct regulator_config cfg = {};
	struct regulator_dev *rdev;
	struct of_phandle_args g = {};
	struct blna *l;
	int ret;

	if (!np || !of_machine_is_compatible("mediatek,MT6785") ||
	    !of_property_read_bool(np, "xiaomi,exclusive-lna-handoff") ||
	    of_property_count_strings(np, "compatible") != 1 ||
	    of_find_property(np, "pinctrl-0", NULL) ||
	    of_find_property(np, "regulator-always-on", NULL) ||
	    of_find_property(np, "regulator-boot-on", NULL) ||
	    of_count_phandle_with_args(np, "enable-gpios", "#gpio-cells") != 1)
		return -EINVAL;
	for_each_compatible_node(conn, NULL, "mediatek,mt6785-consys") {
		if (of_device_is_available(conn)) {
			of_node_put(conn);
			return -EBUSY;
		}
	}
	ret = of_parse_phandle_with_args(np, "enable-gpios", "#gpio-cells", 0, &g);
	if (ret)
		return ret;
	ret = of_device_is_compatible(g.np, "mediatek,mt6785-pinctrl") &&
		blna_valid(g.args_count, g.args[0], g.args[1]);
	of_node_put(g.np);
	if (!ret)
		return -EINVAL;
	l = devm_kzalloc(dev, sizeof(*l), GFP_KERNEL);
	if (!l)
		return -ENOMEM;
	l->dev = dev;
	mutex_init(&l->lock);
	l->gate = devm_gpiod_get(dev, "enable", GPIOD_ASIS);
	if (IS_ERR(l->gate))
		return PTR_ERR(l->gate);
	ret = blna_read(l);
	if (ret)
		return ret < 0 ? ret : -EBUSY;
	platform_set_drvdata(pdev, l);
	ret = devm_add_action_or_reset(dev, blna_stop, l);
	if (ret)
		return ret;
	init.constraints.valid_ops_mask = REGULATOR_CHANGE_STATUS;
	cfg.dev = dev;
	cfg.init_data = &init;
	cfg.driver_data = l;
	cfg.of_node = np;
	rdev = devm_regulator_register(dev, &blna_desc, &cfg);
	return PTR_ERR_OR_ZERO(rdev);
}

static const struct of_device_id blna_match[] = {
	{ .compatible = "xiaomi,begonia-gps-lna-lab" }, {}
};
MODULE_DEVICE_TABLE(of, blna_match);
static struct platform_driver blna_driver = {
	.probe = blna_probe, .shutdown = blna_shutdown,
	.driver = { .name = "begonia-gps-lna", .of_match_table = blna_match },
};
module_platform_driver(blna_driver);
MODULE_LICENSE("GPL");
