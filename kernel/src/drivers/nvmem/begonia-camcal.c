// SPDX-License-Identifier: GPL-2.0-only
/* MT6785 cam_cal_list.c and common/v2/eeprom_i2c_common_driver.c,
 * Suzaku 0d2ec0ae973e. No address override, page write or WP operation.
 */
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/nvmem-provider.h>
#include <linux/of_address.h>
#include <linux/slab.h>
#include "begonia-camcal.h"

struct bc_dev {
	struct mutex lock;
	struct i2c_client *client;
	u32 size;
};

static int bc_transfer(void *ctx, unsigned char *cmd, unsigned char *dst,
		       unsigned int len)
{
	struct i2c_client *cl = ctx;
	struct i2c_msg msg[] = {
		{ .addr = cl->addr, .buf = cmd, .len = 2 },
		{ .addr = cl->addr, .buf = dst, .len = len, .flags = I2C_M_RD },
	};

	return i2c_transfer(cl->adapter, msg, ARRAY_SIZE(msg));
}

static int bc_nvmem_read(void *priv, unsigned int off, void *val, size_t bytes)
{
	struct bc_dev *bc = priv;
	u8 *tmp;
	int ret;

	if (!bc_range(bc->size, off, bytes))
		return -EINVAL;
	tmp = kmalloc_array(2, bytes, GFP_KERNEL);
	if (!tmp)
		return -ENOMEM;
	mutex_lock(&bc->lock);
	ret = bc_read(bc->client, bc_transfer, bc->size, off, bytes, val, tmp);
	mutex_unlock(&bc->lock);
	kfree_sensitive(tmp);
	return ret;
}

static int bc_probe(struct i2c_client *cl)
{
	struct device *dev = &cl->dev;
	struct device_node *bus = cl->adapter->dev.of_node;
	struct nvmem_config cfg = {
		.dev = dev, .name = "begonia-gw1-cal", .id = NVMEM_DEVID_NONE,
		.type = NVMEM_TYPE_EEPROM, .owner = THIS_MODULE,
		.read_only = true, .root_only = true, .ignore_wp = true,
		.word_size = 1, .stride = 1, .reg_read = bc_nvmem_read,
	};
	struct resource res;
	struct bc_dev *bc;
	u32 speed, size, id;

	/* The live @50 placeholder and 400 kHz bus are NOT this profile.
	 * Require a dedicated 100 kHz bus and a separately verified module
	 * with uninterrupted external power and exclusive AP ownership.
	 */
	if (!of_machine_is_compatible("mediatek,MT6785") || !dev->of_node ||
	    !bus || dev->of_node->parent != bus || cl->addr != 0x51 || cl->flags ||
	    !of_property_read_bool(dev->of_node, "xiaomi,exclusive-powered-gw1") ||
	    of_address_to_resource(bus, 0, &res) || res.start != 0x11009000 ||
	    of_property_read_u32(bus, "id", &id) || id != 2 ||
	    of_property_read_u32(bus, "clock-frequency", &speed) || speed != 100000 ||
	    of_property_read_u32(dev->of_node, "size", &size) || !size || size > BC_LIMIT)
		return -EINVAL;
	if (!i2c_check_functionality(cl->adapter, I2C_FUNC_I2C))
		return -EOPNOTSUPP;
	bc = devm_kzalloc(dev, sizeof(*bc), GFP_KERNEL);
	if (!bc)
		return -ENOMEM;
	mutex_init(&bc->lock);
	bc->client = cl;
	bc->size = size;
	cfg.size = size;
	cfg.priv = bc;
	return PTR_ERR_OR_ZERO(devm_nvmem_register(dev, &cfg));
}

static const struct of_device_id bc_of[] = {
	{ .compatible = "xiaomi,begonia-gw1-cal-lab" }, {}
};
MODULE_DEVICE_TABLE(of, bc_of);
static struct i2c_driver bc_driver = {
	.driver = { .name = "begonia-gw1-cal", .of_match_table = bc_of },
	.probe_new = bc_probe,
};
module_i2c_driver(bc_driver);
MODULE_LICENSE("GPL");
