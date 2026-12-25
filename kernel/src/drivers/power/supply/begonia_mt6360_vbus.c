// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_mt6360_vbus.c - read-only MT6360 VBUS diagnostic for Xiaomi Begonia.
 *
 * Vendor reference (begonia-dev_14.0): k85v1_64/cust.dtsi enables i2c5
 * (i2c@11016000) with distinct children subpmic@34, subpmic_pmic@1a,
 * subpmic_ldo@64 and usb_type_c@4e.  MT6360 PMU status is on the 0x34 slave.
 * Vendor aliases { i2c5 = "/i2c5@11016000"; } make bus 5 a DT-derived intent,
 * NOT a probe-time identity proof.  The GKI 5.15 in-tree mt6785.dtsi currently
 * has no i2c controller nodes and mt6785-begonia.dts has no aliases/i2c5.
 * Therefore nr=5 alone is never trusted: attach is allowed only when runtime
 * adapter nr is 5 AND its OF node basename is i2c5@11016000 or i2c@11016000.
 * Missing/unproven identity leaves state ADAPTER_IDENTITY_UNVERIFIED, with
 * no client and no transfer.  No bus scan or fallback address is attempted.
 *
 * It creates one diagnostic i2c client at 0x34 and reads only four documented
 * status registers from the PMU slave.  It also registers a standard
 * READ-ONLY power_supply ("begonia-vbus") whose get_property callback only
 * reads those same registers.  No set_property callback exists.  It never
 * writes charger, PMIC, LDO or TCPC registers, never scans the bus and never
 * changes charging parameters.
 */
#include <linux/errno.h>
#include <linux/i2c.h>
#include <linux/init.h>
#include <linux/jiffies.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/power_supply.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/string.h>
#include <linux/workqueue.h>

#include "begonia_mt6360_diag.h"
#include "begonia_mt6360_txn.h"

#define BEGONIA_MT6360_I2C_BUS		5
#define BEGONIA_MT6360_I2C_ADDR		0x34
#define BEGONIA_MT6360_PROC_NAME	"begonia_mt6360_diag"
#define BEGONIA_MT6360_PSY_NAME		"begonia-vbus"
#define BEGONIA_MT6360_ATTACH_TRIES	80
#define BEGONIA_MT6360_RETRY_MS		250

static DEFINE_MUTEX(g_diag_lock);
static struct proc_dir_entry *g_proc_entry;
static struct i2c_client *g_client;
static struct i2c_client *g_diag_client;
static struct power_supply *g_vbus_psy;
static struct delayed_work g_attach_work;
static bool g_stopping;
static unsigned int g_attach_attempts;
static int g_last_error;
static bool g_adapter_present;
static int g_adapter_nr = -1;
static char g_adapter_name[48];
static char g_adapter_of[160];
static const char *g_state = "INIT";

/*
 * Single 16-bit register-address write phase + single byte read phase.
 * The only I2C transfer issued by this driver.  No register-data write exists.
 */
struct begonia_mt6360_xfer_ctx { struct i2c_adapter *adapter; };
static int begonia_mt6360_xfer(void *priv, struct begonia_mt6360_wire_msg *wire, int count)
{
	struct begonia_mt6360_xfer_ctx *ctx = priv;
	struct i2c_msg msg[2];
	int i;
	if (!ctx || !ctx->adapter || count != 2)
		return -EINVAL;
	for (i = 0; i < 2; i++) {
		if (wire[i].flags & ~BEGONIA_MT6360_TXN_READ)
			return -EINVAL;
		msg[i].addr = wire[i].addr;
		msg[i].flags = (wire[i].flags & BEGONIA_MT6360_TXN_READ) ? I2C_M_RD : 0;
		msg[i].len = wire[i].len;
		msg[i].buf = wire[i].buf;
	}
	return i2c_transfer(ctx->adapter, msg, count);
}
static int begonia_mt6360_read_reg(struct i2c_client *client, u16 reg, u8 *val)
{
	struct begonia_mt6360_xfer_ctx ctx = { .adapter = client->adapter };
	return begonia_mt6360_read_reg_txn(&ctx, begonia_mt6360_xfer, client->addr, reg, val);
}
static bool begonia_mt6360_adapter_identity(struct i2c_adapter *adap)
{
	if (!adap || !adap->dev.of_node)
		return false;
	return begonia_mt6360_adapter_identity_nr(adap->nr,
						 of_node_full_name(adap->dev.of_node));
}

static const char *begonia_mt6360_adapter_of_name(struct i2c_adapter *adap)
{
	if (adap->dev.of_node)
		return of_node_full_name(adap->dev.of_node);
	return "none";
}

static int begonia_mt6360_proc_show(struct seq_file *m, void *v)
{
	struct i2c_client *client;
	u8 dev_info = 0, fod_stat = 0, usb_status1 = 0, chg_stat = 0;
	int ret_id, ret_vbus, ret_usb, ret_chg;
	int chg_state, usb_code;

	mutex_lock(&g_diag_lock);
	client = g_client;
	seq_printf(m, "driver=begonia_mt6360_vbus version=2\n");
	seq_printf(m, "state=%s adapter_bus=%d adapter_present=%d adapter_nr=%d adapter_name=%s adapter_of=%s\n",
		   g_state, BEGONIA_MT6360_I2C_BUS, g_adapter_present ? 1 : 0,
		   g_adapter_nr, g_adapter_name[0] ? g_adapter_name : "none",
		   g_adapter_of[0] ? g_adapter_of : "none");
	seq_printf(m, "attach_attempts=%u last_error=%d\n",
		   g_attach_attempts, g_last_error);
	if (!client) {
		seq_puts(m, "client_present=0 read_only=1 register_writes=0 bus_scans=0\n");
		mutex_unlock(&g_diag_lock);
		return 0;
	}

	ret_id = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_DEV_INFO, &dev_info);
	ret_vbus = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_FOD_STAT, &fod_stat);
	ret_usb = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_USB_STATUS1, &usb_status1);
	ret_chg = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_CHG_STAT, &chg_stat);
	seq_printf(m, "client_present=1 source=mt6360_pmu@i2c-%d:0x%02x\n",
		   client->adapter->nr, client->addr);
	seq_printf(m, "read_only=1 register_writes=0 bus_scans=0 power_supply=%s\n",
		   g_vbus_psy ? BEGONIA_MT6360_PSY_NAME : "none");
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
	mutex_unlock(&g_diag_lock);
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

/* Standard read-only power_supply view; no set_property callback is defined. */
static int begonia_mt6360_vbus_get_property(struct power_supply *psy,
					    enum power_supply_property psp,
					    union power_supply_propval *val)
{
	struct i2c_client *client;
	u8 regval = 0;
	int ret;

	mutex_lock(&g_diag_lock);
	client = g_client;
	if (!client) {
		mutex_unlock(&g_diag_lock);
		return -ENODEV;
	}

	switch (psp) {
	case POWER_SUPPLY_PROP_ONLINE:
	case POWER_SUPPLY_PROP_PRESENT:
		ret = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_FOD_STAT, &regval);
		if (!ret)
			val->intval = begonia_mt6360_vbus_present(regval);
		break;
	case POWER_SUPPLY_PROP_STATUS:
		ret = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_FOD_STAT, &regval);
		if (ret)
			break;
		if (!begonia_mt6360_vbus_present(regval)) {
			val->intval = POWER_SUPPLY_STATUS_DISCHARGING;
			break;
		}
		ret = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_CHG_STAT, &regval);
		if (ret)
			break;
		switch (begonia_mt6360_charge_state(regval)) {
		case BEGONIA_MT6360_CHG_NOT_CHARGING:
			val->intval = POWER_SUPPLY_STATUS_NOT_CHARGING;
			break;
		case BEGONIA_MT6360_CHG_CHARGING:
			val->intval = POWER_SUPPLY_STATUS_CHARGING;
			break;
		case BEGONIA_MT6360_CHG_FULL:
			val->intval = POWER_SUPPLY_STATUS_FULL;
			break;
		default:
			ret = -EIO;
			break;
		}
		break;
	case POWER_SUPPLY_PROP_CHARGE_TYPE:
		ret = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_CHG_STAT, &regval);
		if (ret)
			break;
		if (begonia_mt6360_charge_state(regval) == BEGONIA_MT6360_CHG_CHARGING)
			val->intval = begonia_mt6360_vbat_lvl(regval) ?
				      POWER_SUPPLY_CHARGE_TYPE_FAST :
				      POWER_SUPPLY_CHARGE_TYPE_TRICKLE;
		else
			val->intval = POWER_SUPPLY_CHARGE_TYPE_NONE;
		break;
	case POWER_SUPPLY_PROP_USB_TYPE:
		ret = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_USB_STATUS1, &regval);
		if (ret)
			break;
		switch (begonia_mt6360_usb_status(regval)) {
		case 2: /* SDP */
		case 3: /* SDP_NSTD */
			val->intval = POWER_SUPPLY_USB_TYPE_SDP;
			break;
		case 4: /* DCP */
			val->intval = POWER_SUPPLY_USB_TYPE_DCP;
			break;
		case 5: /* CDP */
			val->intval = POWER_SUPPLY_USB_TYPE_CDP;
			break;
		default: /* NO_VBUS, UNDER_GOING, BC12_DISABLED, reserved */
			val->intval = POWER_SUPPLY_USB_TYPE_UNKNOWN;
			break;
		}
		break;
	default:
		ret = -EOPNOTSUPP;
		break;
	}
	mutex_unlock(&g_diag_lock);
	return ret;
}

static const enum power_supply_property begonia_vbus_properties[] = {
	POWER_SUPPLY_PROP_ONLINE,
	POWER_SUPPLY_PROP_PRESENT,
	POWER_SUPPLY_PROP_STATUS,
	POWER_SUPPLY_PROP_CHARGE_TYPE,
	POWER_SUPPLY_PROP_USB_TYPE,
};

static const enum power_supply_usb_type begonia_vbus_usb_types[] = {
	POWER_SUPPLY_USB_TYPE_UNKNOWN,
	POWER_SUPPLY_USB_TYPE_SDP,
	POWER_SUPPLY_USB_TYPE_DCP,
	POWER_SUPPLY_USB_TYPE_CDP,
};

static const struct power_supply_desc begonia_vbus_desc = {
	.name = BEGONIA_MT6360_PSY_NAME,
	.type = POWER_SUPPLY_TYPE_USB,
	.usb_types = begonia_vbus_usb_types,
	.num_usb_types = ARRAY_SIZE(begonia_vbus_usb_types),
	.properties = begonia_vbus_properties,
	.num_properties = ARRAY_SIZE(begonia_vbus_properties),
	.get_property = begonia_mt6360_vbus_get_property,
};

static int begonia_mt6360_i2c_probe(struct i2c_client *client,
				    const struct i2c_device_id *id)
{
	struct power_supply_config cfg = {
		.drv_data = NULL,
		.of_node = NULL,
	};
	u8 dev_info = 0;
	int ret;

	ret = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_DEV_INFO, &dev_info);
	if (ret) {
		dev_err(&client->dev, "DEV_INFO read failed: %d\n", ret);
		mutex_lock(&g_diag_lock);
		g_last_error = ret;
		g_state = "PROBE_FAILED";
		mutex_unlock(&g_diag_lock);
		return ret;
	}
	if (begonia_mt6360_check_chip(dev_info)) {
		dev_err(&client->dev, "not MT6360: DEV_INFO=0x%02x\n", dev_info);
		mutex_lock(&g_diag_lock);
		g_last_error = -ENODEV;
		g_state = "PROBE_FAILED";
		mutex_unlock(&g_diag_lock);
		return -ENODEV;
	}

	mutex_lock(&g_diag_lock);
	g_client = client;
	mutex_unlock(&g_diag_lock);

	g_vbus_psy = devm_power_supply_register(&client->dev, &begonia_vbus_desc,
						&cfg);
	if (IS_ERR(g_vbus_psy)) {
		ret = PTR_ERR(g_vbus_psy);
		g_vbus_psy = NULL;
		mutex_lock(&g_diag_lock);
		if (g_client == client)
			g_client = NULL;
		g_last_error = ret;
		g_state = "PROBE_FAILED";
		mutex_unlock(&g_diag_lock);
		dev_err(&client->dev, "power_supply register failed: %d\n", ret);
		return ret;
	}

	mutex_lock(&g_diag_lock);
	g_last_error = 0;
	g_state = "READY";
	mutex_unlock(&g_diag_lock);
	dev_info(&client->dev,
		 "MT6360 read-only diagnostic ready (DEV_INFO=0x%02x, power_supply=%s)\n",
		 dev_info, BEGONIA_MT6360_PSY_NAME);
	return 0;
}

static int begonia_mt6360_i2c_remove(struct i2c_client *client)
{
	mutex_lock(&g_diag_lock);
	if (g_client == client) {
		g_client = NULL;
		g_vbus_psy = NULL;
		g_state = "REMOVED";
	}
	mutex_unlock(&g_diag_lock);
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

static void begonia_mt6360_try_attach(struct work_struct *work)
{
	struct i2c_board_info info = {
		I2C_BOARD_INFO("begonia_mt6360_diag", BEGONIA_MT6360_I2C_ADDR),
	};
	struct i2c_adapter *adap;
	struct i2c_client *client;
	bool ready, retry = false;
	unsigned int attempts;

	mutex_lock(&g_diag_lock);
	if (g_stopping || g_diag_client || g_client) {
		mutex_unlock(&g_diag_lock);
		return;
	}
	attempts = ++g_attach_attempts;
	mutex_unlock(&g_diag_lock);

	adap = i2c_get_adapter(BEGONIA_MT6360_I2C_BUS);
	if (!adap) {
		mutex_lock(&g_diag_lock);
		g_adapter_present = false;
		g_state = "WAITING_FOR_ADAPTER";
		g_last_error = -ENODEV;
		retry = g_attach_attempts < BEGONIA_MT6360_ATTACH_TRIES;
		mutex_unlock(&g_diag_lock);
		pr_info("begonia_mt6360_vbus: i2c-%d adapter not present (attempt %u)\n",
			BEGONIA_MT6360_I2C_BUS, attempts);
		if (retry)
			schedule_delayed_work(&g_attach_work,
					      msecs_to_jiffies(BEGONIA_MT6360_RETRY_MS));
		return;
	}

	mutex_lock(&g_diag_lock);
	g_adapter_present = true;
	g_adapter_nr = adap->nr;
	strscpy(g_adapter_name, adap->name, sizeof(g_adapter_name));
	strscpy(g_adapter_of, begonia_mt6360_adapter_of_name(adap),
		sizeof(g_adapter_of));
	g_state = "ATTACHING";
	mutex_unlock(&g_diag_lock);

	if (!begonia_mt6360_adapter_identity(adap)) {
		i2c_put_adapter(adap);
		mutex_lock(&g_diag_lock);
		g_adapter_present = false;
		g_state = "ADAPTER_IDENTITY_UNVERIFIED";
		g_last_error = -ENODEV;
		mutex_unlock(&g_diag_lock);
		pr_info("begonia_mt6360_vbus: adapter nr/OF identity unproven; no client, no transfer\n");
		return;
	}
	client = i2c_new_client_device(adap, &info);
	i2c_put_adapter(adap);
	if (IS_ERR(client)) {
		retry = true;
		mutex_lock(&g_diag_lock);
		g_last_error = PTR_ERR(client);
		g_state = "ATTACH_FAILED";
		if (g_attach_attempts >= BEGONIA_MT6360_ATTACH_TRIES)
			retry = false;
		mutex_unlock(&g_diag_lock);
		pr_info("begonia_mt6360_vbus: cannot create 0x%02x client: %ld\n",
			BEGONIA_MT6360_I2C_ADDR, PTR_ERR(client));
		if (retry)
			schedule_delayed_work(&g_attach_work,
					      msecs_to_jiffies(BEGONIA_MT6360_RETRY_MS));
		return;
	}

	mutex_lock(&g_diag_lock);
	g_diag_client = client;
	ready = (g_client == client);
	if (!ready) {
		g_last_error = g_last_error ? g_last_error : -EPROBE_DEFER;
		g_state = "WAITING_FOR_PROBE";
		retry = g_attach_attempts < BEGONIA_MT6360_ATTACH_TRIES;
	}
	mutex_unlock(&g_diag_lock);
	if (ready)
		return;

	/* Probe failed or deferred: drop this client and retry with a fresh one. */
	i2c_unregister_device(client);
	mutex_lock(&g_diag_lock);
	if (g_diag_client == client)
		g_diag_client = NULL;
	g_state = "RETRY_WAIT";
	mutex_unlock(&g_diag_lock);
	if (retry)
		schedule_delayed_work(&g_attach_work,
				      msecs_to_jiffies(BEGONIA_MT6360_RETRY_MS));
}

static int __init begonia_mt6360_vbus_init(void)
{
	int ret;

	g_proc_entry = proc_create(BEGONIA_MT6360_PROC_NAME, 0444, NULL,
				   &begonia_mt6360_proc_ops);
	if (!g_proc_entry) {
		pr_err("begonia_mt6360_vbus: cannot create /proc/%s\n",
		       BEGONIA_MT6360_PROC_NAME);
		return -ENOMEM;
	}
	mutex_lock(&g_diag_lock);
	g_state = "STARTING";
	g_stopping = false;
	g_attach_attempts = 0;
	g_last_error = 0;
	mutex_unlock(&g_diag_lock);
	INIT_DELAYED_WORK(&g_attach_work, begonia_mt6360_try_attach);

	ret = i2c_add_driver(&begonia_mt6360_i2c_driver);
	if (ret) {
		proc_remove(g_proc_entry);
		g_proc_entry = NULL;
		return ret;
	}
	schedule_delayed_work(&g_attach_work, 0);
	return 0;
}

static void __exit begonia_mt6360_vbus_exit(void)
{
	struct i2c_client *client;

	mutex_lock(&g_diag_lock);
	g_stopping = true;
	mutex_unlock(&g_diag_lock);
	cancel_delayed_work_sync(&g_attach_work);
	mutex_lock(&g_diag_lock);
	client = g_diag_client;
	g_diag_client = NULL;
	mutex_unlock(&g_diag_lock);
	if (client)
		i2c_unregister_device(client);
	i2c_del_driver(&begonia_mt6360_i2c_driver);
	if (g_proc_entry) {
		proc_remove(g_proc_entry);
		g_proc_entry = NULL;
	}
}

late_initcall(begonia_mt6360_vbus_init);
module_exit(begonia_mt6360_vbus_exit);

MODULE_DESCRIPTION("Read-only MT6360 VBUS diagnostic for Xiaomi Begonia");
MODULE_LICENSE("GPL v2");
