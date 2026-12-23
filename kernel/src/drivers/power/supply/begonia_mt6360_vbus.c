// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_mt6360_vbus.c - read-only MT6360 VBUS diagnostic for Xiaomi Begonia.
 *
 * The vendor 4.14 boot DT places MT6360 at I2C bus 5 address 0x34
 * (i2c5@11016000 -> subpmic@34).  This driver creates one diagnostic
 * i2c client on that already-existing adapter and reads only four
 * documented status registers.  It never writes charger, PMIC or TCPC
 * registers, never scans the bus and never changes charging parameters.
 */
#include <linux/errno.h>
#include <linux/i2c.h>
#include <linux/init.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/string.h>

#include "begonia_mt6360_diag.h"

#define BEGONIA_MT6360_I2C_BUS		5
#define BEGONIA_MT6360_I2C_ADDR		0x34
#define BEGONIA_MT6360_PROC_NAME	"begonia_mt6360_diag"

static struct i2c_client *g_client;
static struct i2c_client *g_diag_client;
static DEFINE_MUTEX(g_diag_lock);

/* Single 16-bit register address write + single byte read.  No other transfer. */
static int begonia_mt6360_read_reg(struct i2c_client *client, u16 reg, u8 *val)
{
	struct i2c_msg msgs[2];
	u8 addr[2];
	int ret;

	addr[0] = (u8)(reg >> 8);
	addr[1] = (u8)(reg & 0xff);
	msgs[0].addr = client->addr;
	msgs[0].flags = 0;
	msgs[0].len = 2;
	msgs[0].buf = addr;
	msgs[1].addr = client->addr;
	msgs[1].flags = I2C_M_RD;
	msgs[1].len = 1;
	msgs[1].buf = val;

	ret = i2c_transfer(client->adapter, msgs, 2);
	if (ret == 2)
		return 0;
	return ret < 0 ? ret : -EIO;
}

static int begonia_mt6360_proc_show(struct seq_file *m, void *v)
{
	struct i2c_client *client = g_client;
	u8 dev_info = 0, fod_stat = 0, usb_status1 = 0, chg_stat = 0;
	int ret_id, ret_vbus, ret_usb, ret_chg;
	int chg_state, usb_code;

	if (!client)
		return -ENODEV;

	mutex_lock(&g_diag_lock);
	ret_id = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_DEV_INFO, &dev_info);
	ret_vbus = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_FOD_STAT, &fod_stat);
	ret_usb = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_USB_STATUS1, &usb_status1);
	ret_chg = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_CHG_STAT, &chg_stat);
	mutex_unlock(&g_diag_lock);

	seq_printf(m, "driver=begonia_mt6360_vbus version=1\n");
	seq_printf(m, "source=mt6360_pmu@i2c-%d:0x%02x\n",
		   BEGONIA_MT6360_I2C_BUS, client->addr);
	seq_printf(m, "read_only=1 register_writes=0 bus_scans=0\n");
	if (ret_id)
		seq_printf(m, "dev_info_error=%d\n", ret_id);
	else
		seq_printf(m, "dev_info=0x%02x chip_valid=%d revision=0x%x\n",
			   dev_info, begonia_mt6360_check_chip(dev_info) == 0,
			   begonia_mt6360_chip_revision(dev_info));
	if (ret_vbus)
		seq_printf(m, "vbus_error=%d\n", ret_vbus);
	else
		seq_printf(m, "vbus_present=%d vbus_source=0x3e7.bit4_chrdet_ext fod_stat=0x%02x\n",
			   begonia_mt6360_vbus_present(fod_stat), fod_stat);
	if (ret_usb)
		seq_printf(m, "usb_status_error=%d\n", ret_usb);
	else {
		usb_code = begonia_mt6360_usb_status(usb_status1);
		seq_printf(m, "usb_status1=0x%02x usb_type_code=%d usb_type=%s usb_status_source=0x327[6:4]\n",
			   usb_status1, usb_code, begonia_mt6360_usb_type_str(usb_code));
	}
	if (ret_chg)
		seq_printf(m, "chg_stat_error=%d\n", ret_chg);
	else {
		chg_state = begonia_mt6360_charge_state(chg_stat);
		seq_printf(m, "chg_stat=0x%02x charge_state=%d charge_state_name=%s vbat_lvl=%d chg_source=0x34a[7:6]\n",
			   chg_stat, chg_state,
			   begonia_mt6360_charge_state_str(chg_state),
			   begonia_mt6360_vbat_lvl(chg_stat));
	}
	return 0;
}

static int begonia_mt6360_proc_open(struct inode *inode, struct file *file)
{
	return single_open(file, begonia_mt6360_proc_show, NULL);
}

static const struct proc_ops begonia_mt6360_proc_ops = {
	.proc_open = begonia_mt6360_proc_open,
	.proc_read = seq_read,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
};

static int begonia_mt6360_i2c_probe(struct i2c_client *client,
				    const struct i2c_device_id *id)
{
	u8 dev_info = 0;
	int ret;

	ret = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_DEV_INFO, &dev_info);
	if (ret) {
		dev_err(&client->dev, "DEV_INFO read failed: %d\n", ret);
		return ret;
	}
	if (begonia_mt6360_check_chip(dev_info)) {
		dev_err(&client->dev, "not MT6360: DEV_INFO=0x%02x\n", dev_info);
		return -ENODEV;
	}
	g_client = client;
	dev_info(&client->dev, "MT6360 read-only diagnostic ready (DEV_INFO=0x%02x)\n",
		 dev_info);
	if (!proc_create(BEGONIA_MT6360_PROC_NAME, 0444, NULL,
			 &begonia_mt6360_proc_ops))
		dev_warn(&client->dev, "cannot create /proc/%s\n",
			 BEGONIA_MT6360_PROC_NAME);
	return 0;
}

static int begonia_mt6360_i2c_remove(struct i2c_client *client)
{
	if (g_client == client) {
		remove_proc_entry(BEGONIA_MT6360_PROC_NAME, NULL);
		g_client = NULL;
	}
	return 0;
}

static const struct i2c_device_id begonia_mt6360_i2c_id[] = {
	{ "begonia_mt6360_diag", 0 },
	{ }
};
MODULE_DEVICE_TABLE(i2c, begonia_mt6360_i2c_id);

static struct i2c_driver begonia_mt6360_i2c_driver = {
	.driver = {
		.name = "begonia_mt6360_diag",
	},
	.probe = begonia_mt6360_i2c_probe,
	.remove = begonia_mt6360_i2c_remove,
	.id_table = begonia_mt6360_i2c_id,
};

static int __init begonia_mt6360_vbus_init(void)
{
	struct i2c_adapter *adap;
	struct i2c_board_info info = {
		I2C_BOARD_INFO("begonia_mt6360_diag", BEGONIA_MT6360_I2C_ADDR),
	};
	struct i2c_client *client;
	int ret;

	ret = i2c_add_driver(&begonia_mt6360_i2c_driver);
	if (ret)
		return ret;
	adap = i2c_get_adapter(BEGONIA_MT6360_I2C_BUS);
	if (!adap) {
		pr_info("begonia_mt6360_vbus: i2c-%d adapter not present, diagnostic disabled\n",
			BEGONIA_MT6360_I2C_BUS);
		i2c_del_driver(&begonia_mt6360_i2c_driver);
		return -ENODEV;
	}
	client = i2c_new_client_device(adap, &info);
	i2c_put_adapter(adap);
	if (IS_ERR(client)) {
		ret = PTR_ERR(client);
		pr_info("begonia_mt6360_vbus: cannot create 0x%02x client: %d\n",
			BEGONIA_MT6360_I2C_ADDR, ret);
		i2c_del_driver(&begonia_mt6360_i2c_driver);
		return ret;
	}
	g_diag_client = client;
	return 0;
}

static void __exit begonia_mt6360_vbus_exit(void)
{
	if (g_diag_client)
		i2c_unregister_device(g_diag_client);
	i2c_del_driver(&begonia_mt6360_i2c_driver);
}

late_initcall(begonia_mt6360_vbus_init);
module_exit(begonia_mt6360_vbus_exit);

MODULE_DESCRIPTION("Read-only MT6360 VBUS diagnostic for Xiaomi Begonia");
MODULE_LICENSE("GPL v2");
