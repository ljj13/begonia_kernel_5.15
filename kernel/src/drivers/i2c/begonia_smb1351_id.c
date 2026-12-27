// SPDX-License-Identifier: GPL-2.0-only
/* Begonia secondary charger: observe only an already responding device. */
#include <linux/i2c.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/slab.h>

/* Vendor drivers/power/supply/mediatek/charger_begonia/smb1351-charger.c */
#define SMB_VERSION	0x2e
#define SMB_STATUS_4	0x3a
#define SMB_REVISION	0x3f

struct begonia_smb {
	u8 version;
	u8 revision;
};

static const char *smb_variant(const struct begonia_smb *smb)
{
	return smb->version & BIT(1) ? "SMB1350" : "SMB1351";
}

static ssize_t secondary_id_show(struct device *dev,
				 struct device_attribute *attr, char *buf)
{
	const struct begonia_smb *smb = dev_get_drvdata(dev);

	return sysfs_emit(buf, "variant=%s version=0x%02x gui=%u device=%u\n",
			  smb_variant(smb), smb->version, smb->revision >> 4,
			  smb->revision & 0xf);
}
static DEVICE_ATTR_RO(secondary_id);

#ifdef CONFIG_BEGONIA_CHARGER_STABLE_READ
#include "../power/supply/begonia_charge_sample.h"
static int bc_smb_read(void *ctx, unsigned int reg)
{
	return i2c_smbus_read_byte_data(ctx, reg);
}
#endif

static ssize_t secondary_status_show(struct device *dev,
				     struct device_attribute *attr, char *buf)
{
	static const char * const phase[] = { "none", "pre", "fast", "taper" };
	int val;
#ifdef CONFIG_BEGONIA_CHARGER_STABLE_READ
	const struct begonia_smb *smb = dev_get_drvdata(dev);

	val = bc_secondary(to_i2c_client(dev), bc_smb_read, smb->version, smb->revision);
#else

	/* A single status snapshot, not the primary charger or battery state. */
	val = i2c_smbus_read_byte_data(to_i2c_client(dev), SMB_STATUS_4);
#endif
	if (val < 0)
		return val;
	return sysfs_emit(buf, "status4=0x%02x phase=%s enabled=%u done=%u\n",
			  val, phase[(val >> 1) & 3], val & 1, (val >> 5) & 1);
}
static DEVICE_ATTR_RO(secondary_status);

static struct attribute *begonia_smb_attrs[] = {
	&dev_attr_secondary_id.attr,
	&dev_attr_secondary_status.attr,
	NULL,
};
ATTRIBUTE_GROUPS(begonia_smb);

static int begonia_smb_probe(struct i2c_client *client)
{
	struct device *dev = &client->dev;
	struct device_node *np;
	struct begonia_smb *smb;
	const char *name;
	int ver, rev;

	if (!dev->of_node || client->addr != 0x1d || client->flags ||
	    !of_machine_is_compatible("mediatek,MT6785") ||
	    !of_device_is_compatible(dev->of_node, "qcom,smb1351-charger") ||
	    of_property_read_string(dev->of_node, "charger_name", &name) ||
	    strcmp(name, "secondary_chg"))
		return -ENODEV;
	np = of_find_node_by_path("/i2c8@1101b000/smb1351-charger@1d");
	if (np != dev->of_node) {
		of_node_put(np);
		return -ENODEV;
	}
	of_node_put(np);
	if (!i2c_check_functionality(client->adapter, I2C_FUNC_SMBUS_READ_BYTE_DATA))
		return -EOPNOTSUPP;
	smb = devm_kzalloc(dev, sizeof(*smb), GFP_KERNEL);
	if (!smb)
		return -ENOMEM;

	ver = i2c_smbus_read_byte_data(client, SMB_VERSION);
	if (ver < 0)
		return dev_err_probe(dev, ver, "secondary version read failed\n");
	rev = i2c_smbus_read_byte_data(client, SMB_REVISION);
	if (rev < 0)
		return dev_err_probe(dev, rev, "secondary revision read failed\n");
	/* Conservative policy, not a vendor ID rule: reject ambiguous rails. */
	if (ver == rev && (ver == 0 || ver == 0xff))
		return dev_err_probe(dev, -ENODATA, "ambiguous secondary ID 0x%02x\n",
				     ver);
	smb->version = ver;
	smb->revision = rev;
	i2c_set_clientdata(client, smb);
	dev_info(dev, "Begonia secondary variant=%s version=0x%02x revision=0x%02x\n",
		 smb_variant(smb), ver, rev);
	return 0;
}

static const struct of_device_id begonia_smb_match[] = {
	{ .compatible = "qcom,smb1351-charger" },
	{ }
};

static struct i2c_driver begonia_smb_driver = {
	.driver = {
		.name = "begonia-smb1351-id",
		.dev_groups = begonia_smb_groups,
		.of_match_table = begonia_smb_match,
	},
	.probe_new = begonia_smb_probe,
};
module_i2c_driver(begonia_smb_driver);

MODULE_LICENSE("GPL");
