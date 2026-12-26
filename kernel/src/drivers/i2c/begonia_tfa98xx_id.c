// SPDX-License-Identifier: GPL-2.0-only
/* Begonia stock speaker identification only; no reset, power or DSP setup. */
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/slab.h>

struct begonia_amp {
	const char *model;
	u16 revision;
};

/* Vendor sound/soc/codecs/tfa98xx/src/tfa98xx.c: probe revision switch. */
static const char *begonia_amp_model(u8 id)
{
	switch (id) {
	case 0x72: return "TFA9872";
	case 0x74: return "TFA9874";
	case 0x88: return "TFA9888";
	case 0x13: return "TFA9912";
	case 0x94: return "TFA9894";
	case 0x80:
	case 0x81: return "TFA9890";
	case 0x92: return "TFA9891";
	case 0x12: return "TFA9895";
	case 0x97: return "TFA9897";
	case 0x96: return "TFA9896";
	default: return NULL;
	}
}

static ssize_t amp_id_show(struct device *dev, struct device_attribute *attr,
			   char *buf)
{
	const struct begonia_amp *amp = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%s 0x%04x\n", amp->model, amp->revision);
}
static DEVICE_ATTR_RO(amp_id);

static struct attribute *begonia_amp_attrs[] = {
	&dev_attr_amp_id.attr,
	NULL,
};
ATTRIBUTE_GROUPS(begonia_amp);

static int begonia_amp_probe(struct i2c_client *client)
{
	struct device *dev = &client->dev;
	struct device_node *np;
	struct begonia_amp *amp;
	u8 reg = 0x03, data[2];
	struct i2c_msg msgs[] = {
		{ .addr = client->addr, .len = 1, .buf = &reg },
		{ .addr = client->addr, .flags = I2C_M_RD,
		  .len = sizeof(data), .buf = data },
	};
	int ret;

	/* speaker_amp alone is generic. Never scan or use a dynamic bus ID. */
	if (!dev->of_node || client->addr != 0x34 ||
	    (client->flags & I2C_CLIENT_TEN) ||
	    !of_machine_is_compatible("mediatek,MT6785") ||
	    !of_device_is_compatible(dev->of_node, "mediatek,speaker_amp"))
		return -ENODEV;
	np = of_find_node_by_path("/i2c6@11005000/tfa98xx@34");
	if (np != dev->of_node) {
		of_node_put(np);
		return -ENODEV;
	}
	of_node_put(np);
	if (!i2c_check_functionality(client->adapter, I2C_FUNC_I2C))
		return -EOPNOTSUPP;
	amp = devm_kzalloc(dev, sizeof(*amp), GFP_KERNEL);
	if (!amp)
		return -ENOMEM;

	/* Vendor regmap: 8-bit selector, 16-bit big-endian register. */
	ret = i2c_transfer(client->adapter, msgs, ARRAY_SIZE(msgs));
	if (ret != ARRAY_SIZE(msgs))
		return dev_err_probe(dev, ret < 0 ? ret : -EIO,
				     "TFA98xx revision read failed\n");
	amp->revision = (data[0] << 8) | data[1];
	amp->model = begonia_amp_model(data[1]);
	if (!amp->model)
		return dev_err_probe(dev, -ENODEV, "unknown amp revision 0x%04x\n",
				     amp->revision);
	i2c_set_clientdata(client, amp);
	dev_info(dev, "Begonia amp: %s revision 0x%04x\n", amp->model,
		 amp->revision);
	return 0;
}

static const struct of_device_id begonia_amp_of_match[] = {
	{ .compatible = "mediatek,speaker_amp" },
	{ }
};

static struct i2c_driver begonia_amp_driver = {
	.driver = {
		.name = "begonia-tfa98xx-id",
		.dev_groups = begonia_amp_groups,
		.of_match_table = begonia_amp_of_match,
	},
	.probe_new = begonia_amp_probe,
};
module_i2c_driver(begonia_amp_driver);

MODULE_LICENSE("GPL");
