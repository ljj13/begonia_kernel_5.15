// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_mt6360_vbus.c - read-only MT6360 VBUS diagnostic for Xiaomi Begonia.
 *
 * Vendor reference (begonia-dev_14.0): k85v1_64/cust.dtsi enables i2c5
 * (i2c@11016000) with distinct children subpmic@34, subpmic_pmic@1a,
 * subpmic_ldo@64 and usb_type_c@4e.  MT6360 PMU status is on the 0x34 slave.
 * Vendor aliases { i2c5 = "/i2c5@11016000"; } make bus 5 a DT-derived intent,
 * Dynamic adapter->nr is display-only telemetry and is never part of matching.
 * The runtime i2c_for_each_dev callback requires adap->dev.of_node to have
 * compatible "mediatek,i2c", basename i2c5@11016000 (or i2c@11016000), first
 * reg address 0x11016000 and a nonzero controller-own phandle. The parent
 * phandle is reported separately and is not used as identity. If the GKI DT
 * lacks that controller, attach leaves ADAPTER_IDENTITY_UNVERIFIED with no
 * client and no transfer. No bus scan or fallback address is attempted.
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
/* A new client is not yet in g_diag_client until new_client_device returns.
 * Track that interval so a concurrent DEL_DEVICE cannot leave a stale pointer. */
static struct i2c_adapter *g_inflight_adapter;
static struct device *g_probe_client_dev;
static struct device *g_inflight_removed_dev;
static bool g_attach_inflight;
static struct power_supply *g_vbus_psy;
static struct delayed_work g_attach_work;
static bool g_stopping;
static unsigned int g_attach_attempts;
static int g_last_error;
/* Snapshot only: no client reference or I/O, no claim of chip identity. */
static const char *g_busy_child = "not_checked";

static int begonia_mt6360_busy_child(struct device *dev, void *data)
{
	struct i2c_client *child = i2c_verify_client(dev);
	const char **snapshot = data;

	if (!child || child->addr != BEGONIA_MT6360_I2C_ADDR ||
	    (child->flags & (I2C_CLIENT_TEN | I2C_CLIENT_SLAVE)))
		return 0;
	*snapshot = dev->of_node ? "of_client" : "non_of_client";
	return 1;
}
static bool g_adapter_present;
static int g_adapter_nr = -1;
static char g_adapter_name[48];
static char g_adapter_of[160];
static const char *g_state = "INIT";
/* Identity is an OF-node match; g_adapter_nr is display-only telemetry. */
static bool g_adapter_identity_proven;
static u64 g_adapter_reg;
static u32 g_adapter_controller_phandle;
static u32 g_adapter_parent_phandle;
static bool g_parent_phandle_present;
/* Persisted last chip-ID attempt, including mismatches and read errors. */
static bool g_chip_id_read;
static u8 g_chip_id_raw;
static int g_chip_id_errno;
static bool g_chip_vendor_valid;
static const char *g_chip_id_status = "UNAVAILABLE";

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
struct begonia_mt6360_adapter_match {
	struct i2c_adapter *adap;
	u64 reg;
	u32 controller_phandle;
	u32 parent_phandle;
	bool parent_phandle_present;
};

/* Called with the I2C bus list held.  A match takes the adapter owner's module
 * reference and one device reference, returned as an i2c_adapter reference
 * via i2c_put_adapter.  Undo the module pin if the device pin fails. */
static int begonia_mt6360_adapter_match_cb(struct device *dev, void *data)
{
	struct begonia_mt6360_adapter_match *match = data;
	struct i2c_adapter *adap = i2c_verify_adapter(dev);
	struct device_node *node;
	u64 reg = 0;
	u32 phandle;

	if (!adap || !adap->dev.of_node)
		return 0;
	node = adap->dev.of_node;
	if (!of_device_is_compatible(node, "mediatek,i2c"))
		return 0;
	if (of_property_read_u64(node, "reg", &reg))
		return 0;
	phandle = node->phandle;
	if (!begonia_mt6360_adapter_dt_identity(of_node_full_name(node), reg,
					      phandle))
		return 0;
	if (!try_module_get(adap->owner))
		return 0;
	if (!get_device(dev)) {
		module_put(adap->owner);
		return 0;
	}
	match->adap = adap;
	match->reg = reg;
	match->controller_phandle = phandle;
	match->parent_phandle = node->parent ? node->parent->phandle : 0;
	match->parent_phandle_present = node->parent &&
					node->parent->phandle != 0;
	return 1;
}

/* Find the adapter by DT identity without asking for any bus number. */
static struct i2c_adapter *begonia_mt6360_find_adapter(
		struct begonia_mt6360_adapter_match *match)
{
	int ret;

	memset(match, 0, sizeof(*match));
	ret = i2c_for_each_dev(match, begonia_mt6360_adapter_match_cb);
	if (ret > 0 && match->adap)
		return match->adap;
	return NULL;
}

#ifdef CONFIG_BEGONIA_CHARGER_STABLE_READ
#include "begonia_charge_sample.h"
static int bc_pmu_read(void *ctx, unsigned int reg);
#endif

static int begonia_mt6360_proc_show(struct seq_file *m, void *v)
{
	struct i2c_client *client;
	u8 dev_info = 0, fod_stat = 0, usb_status1 = 0, chg_stat = 0;
	int ret_id, ret_vbus, ret_usb, ret_chg;
	int chg_state, usb_code, identity_errno = 0;
	const char *identity;

	mutex_lock(&g_diag_lock);
	client = g_client;
	seq_printf(m, "driver=begonia_mt6360_vbus version=3\n");
	seq_printf(m, "state=%s adapter_bus=%d adapter_present=%d adapter_nr=%d adapter_name=%s adapter_of=%s\n",
		   g_state, BEGONIA_MT6360_I2C_BUS, g_adapter_present ? 1 : 0,
		   g_adapter_nr, g_adapter_name[0] ? g_adapter_name : "none",
		   g_adapter_of[0] ? g_adapter_of : "none");
	seq_printf(m, "adapter_of_node=%s adapter_identity_proven=%d adapter_identity_method=of_node_compatible_reg_phandle adapter_bus_nr_role=display_only\n",
		   g_adapter_of[0] ? g_adapter_of : "none",
		   g_adapter_identity_proven ? 1 : 0);
	if (g_adapter_identity_proven)
		seq_printf(m, "adapter_reg_base=0x%llx adapter_controller_phandle=0x%x adapter_parent_of_node_phandle=%s\n",
			   (unsigned long long)g_adapter_reg,
			   g_adapter_controller_phandle,
			   g_parent_phandle_present ? "present" : "none");
	else
		seq_puts(m, "adapter_reg_base=none adapter_controller_phandle=none adapter_parent_of_node_phandle=none\n");
	if (g_parent_phandle_present)
		seq_printf(m, "adapter_parent_phandle_value=0x%x\n",
			   g_adapter_parent_phandle);
	seq_printf(m, "attach_attempts=%u last_error=%d\n",
		   g_attach_attempts, g_last_error);
	if (!strcmp(g_state, "ATTACH_FAILED") && g_last_error == -EBUSY)
		seq_printf(m, "attach_stage=new_client attach_reason=EBUSY direct_0x34_child_at_failure=%s\n",
			   g_busy_child);
	if (!client) {
		if (g_chip_id_read) {
			identity = g_chip_vendor_valid ? "IDENTIFIED" : "UNKNOWN";
			identity_errno = g_chip_vendor_valid ? 0 : g_chip_id_errno;
			seq_printf(m, "mt6360_status=%s mt6360_status_errno=%d mt6360_addr=0x%02x chip_id_reg=0x0300 chip_id_raw=0x%02x chip_id_vendor_valid=%d chip_id_revision=0x%x\n",
				   identity, identity_errno,
				   BEGONIA_MT6360_I2C_ADDR, g_chip_id_raw,
				   g_chip_vendor_valid, g_chip_id_raw & 0x0f);
		} else if (g_chip_id_status && !strcmp(g_chip_id_status, "UNKNOWN")) {
			identity_errno = g_chip_id_errno ? g_chip_id_errno : -ENODEV;
			seq_printf(m, "mt6360_status=UNKNOWN mt6360_status_errno=%d mt6360_addr=0x%02x chip_id_reg=0x0300 chip_id_raw=UNAVAILABLE chip_id_read_errno=%d\n",
				   identity_errno, BEGONIA_MT6360_I2C_ADDR,
				   identity_errno);
		} else {
			identity_errno = g_last_error ? g_last_error : -ENODEV;
			seq_printf(m, "mt6360_status=UNAVAILABLE mt6360_status_errno=%d mt6360_addr=0x%02x chip_id_reg=0x0300 chip_id_raw=UNAVAILABLE\n",
				   identity_errno, BEGONIA_MT6360_I2C_ADDR);
		}
		seq_puts(m, "client_present=0 read_only=1 register_writes=0 bus_scans=0 charger_online=UNAVAILABLE\n");
		mutex_unlock(&g_diag_lock);
		return 0;
	}

	ret_id = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_DEV_INFO, &dev_info);
#ifdef CONFIG_BEGONIA_CHARGER_STABLE_READ
	ret_vbus = bc_window(client, bc_pmu_read, g_chip_id_raw, ret_id ?: dev_info,
			     &fod_stat, &usb_status1, &chg_stat);
	ret_usb = ret_chg = ret_vbus;
	if (!ret_vbus && !begonia_mt6360_vbus_present(fod_stat))
		ret_usb = ret_chg = -ENODATA;
	seq_printf(m, "status_window=paired status_window_errno=%d\n", ret_vbus);
#else
	ret_vbus = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_FOD_STAT, &fod_stat);
	ret_usb = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_USB_STATUS1, &usb_status1);
	ret_chg = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_CHG_STAT, &chg_stat);
#endif
	seq_printf(m, "client_present=1 source=mt6360_pmu@i2c-%d:0x%02x mt6360_addr=0x%02x\n",
		   client->adapter->nr, client->addr, client->addr);
	seq_printf(m, "read_only=1 register_writes=0 bus_scans=0 power_supply=%s\n",
		   g_vbus_psy ? BEGONIA_MT6360_PSY_NAME : "none");
	seq_puts(m, "chip_id_reg=0x0300 chip_id_page=PMU chip_id_vendor_mask=0xf0 chip_id_expected=0x50\n");
	if (ret_id) {
		seq_printf(m, "mt6360_status=%s mt6360_status_errno=%d chip_id_raw=UNAVAILABLE chip_id_read_errno=%d\n",
			   begonia_mt6360_identity_status(ret_id, dev_info),
			   begonia_mt6360_identity_errno(ret_id, dev_info), ret_id);
	} else {
		seq_printf(m, "mt6360_status=%s mt6360_status_errno=%d chip_id_raw=0x%02x chip_id_vendor_valid=%d chip_id_revision=0x%x\n",
			   begonia_mt6360_identity_status(0, dev_info),
			   begonia_mt6360_identity_errno(0, dev_info), dev_info,
			   begonia_mt6360_check_chip(dev_info) == 0,
			   begonia_mt6360_chip_revision(dev_info));
	}
	if (ret_id)
		seq_printf(m, "dev_info_error=%d\n", ret_id);
	else
		seq_printf(m, "dev_info=0x%02x chip_valid=%d revision=0x%x\n",
			   dev_info, begonia_mt6360_check_chip(dev_info) == 0,
			   begonia_mt6360_chip_revision(dev_info));
	seq_puts(m, "vbus_status_reg=0x03e7 vbus_status_page=PMU vbus_status_mask=0x10 vbus_status_bit=4 vbus_status_read_only=1\n");
	if (ret_vbus) {
		seq_printf(m, "vbus_error=%d charger_online=UNAVAILABLE charger_online_errno=%d\n",
			   ret_vbus, ret_vbus);
	} else {
		seq_printf(m, "vbus_status_raw=0x%02x vbus_present=%d vbus_source=0x3e7.bit4_chrdet_ext fod_stat=0x%02x charger_online=%d charger_online_source=0x3e7.bit4_chrdet_ext\n",
			   fod_stat, begonia_mt6360_vbus_present(fod_stat),
			   fod_stat, begonia_mt6360_vbus_present(fod_stat));
	}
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

#ifdef CONFIG_BEGONIA_CHARGER_STABLE_READ
static int bc_pmu_read(void *ctx, unsigned int reg)
{
	u8 raw;
	int err = begonia_mt6360_read_reg(ctx, reg, &raw);

	return err ?: raw;
}
#endif

/* Standard read-only power_supply view; no set_property callback is defined. */
static int begonia_mt6360_vbus_get_property(struct power_supply *psy,
					    enum power_supply_property psp,
					    union power_supply_propval *val)
{
	struct i2c_client *client;
	u8 regval = 0;
	int ret;
#ifdef CONFIG_BEGONIA_CHARGER_STABLE_READ
	int online, sample;
	unsigned int reg;
#endif

	mutex_lock(&g_diag_lock);
	client = g_client;
	if (!client || client != power_supply_get_drvdata(psy)) {
		mutex_unlock(&g_diag_lock);
		return -ENODEV;
	}

#ifdef CONFIG_BEGONIA_CHARGER_STABLE_READ
	switch (psp) {
	case POWER_SUPPLY_PROP_PRESENT:
	case POWER_SUPPLY_PROP_ONLINE:
		reg = BEGONIA_MT6360_REG_FOD_STAT;
		break;
	case POWER_SUPPLY_PROP_STATUS:
	case POWER_SUPPLY_PROP_CHARGE_TYPE:
		reg = BEGONIA_MT6360_REG_CHG_STAT;
		break;
	case POWER_SUPPLY_PROP_USB_TYPE:
		reg = BEGONIA_MT6360_REG_USB_STATUS1;
		break;
	default:
		ret = -EOPNOTSUPP;
		goto done;
	}
	ret = bc_primary(client, bc_pmu_read, reg, g_chip_id_raw, &online, &sample);
	if (ret)
		goto done;
	if (reg == BEGONIA_MT6360_REG_FOD_STAT) {
		val->intval = online;
		goto done;
	}
	if (!online) {
		/* Cable absence is not a battery current measurement. */
		if (psp == POWER_SUPPLY_PROP_STATUS)
			val->intval = POWER_SUPPLY_STATUS_UNKNOWN;
		else if (psp == POWER_SUPPLY_PROP_CHARGE_TYPE)
			val->intval = POWER_SUPPLY_CHARGE_TYPE_NONE;
		else
			val->intval = POWER_SUPPLY_USB_TYPE_UNKNOWN;
		goto done;
	}
	regval = sample;
	if (reg == BEGONIA_MT6360_REG_CHG_STAT &&
	    begonia_mt6360_charge_state(regval) == BEGONIA_MT6360_CHG_FAULT) {
		ret = -EIO;
		goto done;
	}
#endif
	switch (psp) {
#ifdef CONFIG_BEGONIA_CHARGER_STABLE_READ
	case POWER_SUPPLY_PROP_STATUS:
#else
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
#endif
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
#ifndef CONFIG_BEGONIA_CHARGER_STABLE_READ
		ret = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_CHG_STAT, &regval);
		if (ret)
			break;
#endif
		if (begonia_mt6360_charge_state(regval) == BEGONIA_MT6360_CHG_CHARGING)
			val->intval = begonia_mt6360_vbat_lvl(regval) ?
				      POWER_SUPPLY_CHARGE_TYPE_FAST :
				      POWER_SUPPLY_CHARGE_TYPE_TRICKLE;
		else
			val->intval = POWER_SUPPLY_CHARGE_TYPE_NONE;
		break;
	case POWER_SUPPLY_PROP_USB_TYPE:
#ifndef CONFIG_BEGONIA_CHARGER_STABLE_READ
		ret = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_USB_STATUS1, &regval);
		if (ret)
			break;
#endif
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
#ifdef CONFIG_BEGONIA_CHARGER_STABLE_READ
done:
#endif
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

#ifdef CONFIG_BEGONIA_MT6360_OF_ONLY
static const struct of_device_id begonia_subpmic_match[] = {
	{ .compatible = "mediatek,subpmic" }, {}
};

/* E5: the populated DT already describes a client. Bind via the I2C core,
 * never borrow another driver's client or retry creation on -EBUSY. */
static int begonia_subpmic_identity(struct i2c_client *c)
{
	struct device_node *child = c->dev.of_node;
	struct device_node *bus = c->adapter->dev.of_node;
	u32 addr;
	u64 base;

	if (!child || !bus || child->parent != bus ||
	    !of_machine_is_compatible("mediatek,MT6785") ||
	    !of_device_is_available(child) || !of_device_is_available(bus) ||
	    !of_device_is_compatible(child, "mediatek,subpmic") ||
	    !of_device_is_compatible(bus, "mediatek,i2c") ||
	    !of_node_name_eq(child, "subpmic") ||
	    child->phandle != 0x1e2 || c->addr != BEGONIA_MT6360_I2C_ADDR ||
	    c->flags & (I2C_CLIENT_TEN | I2C_CLIENT_SLAVE) ||
	    of_property_count_u32_elems(child, "reg") != 1 ||
	    of_property_read_u32(child, "reg", &addr) || addr != c->addr ||
	    of_property_read_u64(bus, "reg", &base) ||
	    !begonia_mt6360_adapter_dt_identity(of_node_full_name(bus), base,
						 bus->phandle))
		return -ENODEV;
	mutex_lock(&g_diag_lock);
	if (g_stopping || g_client) {
		mutex_unlock(&g_diag_lock);
		return -EBUSY;
	}
	g_attach_attempts++;
	g_adapter_present = true;
	g_adapter_identity_proven = true;
	g_adapter_nr = c->adapter->nr;
	g_adapter_reg = base;
	g_adapter_controller_phandle = bus->phandle;
	g_adapter_parent_phandle = bus->parent ? bus->parent->phandle : 0;
	g_parent_phandle_present = !!g_adapter_parent_phandle;
	strscpy(g_adapter_name, c->adapter->name, sizeof(g_adapter_name));
	strscpy(g_adapter_of, of_node_full_name(bus), sizeof(g_adapter_of));
	g_state = "OF_PROBING";
	mutex_unlock(&g_diag_lock);
	return 0;
}
#endif

static int begonia_mt6360_i2c_probe(struct i2c_client *client,
				    const struct i2c_device_id *id)
{
	struct power_supply_config cfg = {
		.drv_data = client,
		.of_node = NULL,
	};
	u8 dev_info = 0;
	int ret;

#ifdef CONFIG_BEGONIA_MT6360_OF_ONLY
	ret = begonia_subpmic_identity(client);
	if (ret)
		return ret;
#endif
	mutex_lock(&g_diag_lock);
	if (g_attach_inflight && !g_probe_client_dev) {
		g_probe_client_dev = &client->dev;
		/* If an unrelated old client at this address was removed before
		 * allocation, slab reuse can make its recorded pointer equal this
		 * live client's address.  Now that probe is running, its identity
		 * is exact; clear any pre-tag record. */
		g_inflight_removed_dev = NULL;
	}
	mutex_unlock(&g_diag_lock);

	/* Read-only probe identity: PMU page DEV_INFO at 0x0300. */
	ret = begonia_mt6360_read_reg(client, BEGONIA_MT6360_REG_DEV_INFO, &dev_info);
	if (ret) {
		dev_err(&client->dev, "DEV_INFO read failed: %d\n", ret);
		mutex_lock(&g_diag_lock);
		g_chip_id_read = false;
		g_chip_vendor_valid = false;
		g_chip_id_errno = ret;
		g_chip_id_status = "UNKNOWN";
		g_last_error = ret;
		g_state = "PROBE_FAILED";
		mutex_unlock(&g_diag_lock);
		return ret;
	}
	if (begonia_mt6360_check_chip(dev_info)) {
		dev_err(&client->dev, "not MT6360: DEV_INFO=0x%02x\n", dev_info);
		mutex_lock(&g_diag_lock);
		g_chip_id_read = true;
		g_chip_id_raw = dev_info;
		g_chip_vendor_valid = false;
		g_chip_id_errno = -ENODEV;
		g_chip_id_status = "UNKNOWN";
		g_last_error = -ENODEV;
		g_state = "PROBE_FAILED";
		mutex_unlock(&g_diag_lock);
		return -ENODEV;
	}

	mutex_lock(&g_diag_lock);
	g_client = client;
	g_chip_id_read = true;
	g_chip_id_raw = dev_info;
	g_chip_vendor_valid = true;
	g_chip_id_errno = 0;
	g_chip_id_status = "IDENTIFIED";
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
#ifdef CONFIG_BEGONIA_MT6360_OF_ONLY
		.of_match_table = begonia_subpmic_match,
#endif
	},
	.probe = begonia_mt6360_i2c_probe,
	.remove = begonia_mt6360_i2c_remove,
	.id_table = begonia_mt6360_i2c_id,
};

/* An adapter can be removed while our client is still live or while
 * i2c_new_client_device() is running its synchronous probe.  The device core
 * emits DEL_DEVICE before removing or freeing the client.  Relinquish ownership
 * of an armed client; during creation, remember the identity of a removed
 * device because new_client_device() returns an unprotected pointer. */
static int begonia_mt6360_i2c_notifier(struct notifier_block *nb,
				      unsigned long action, void *data)
{
	struct device *dev = data;
	struct i2c_client *client;

	(void)nb;
	if (action != BUS_NOTIFY_DEL_DEVICE)
		return NOTIFY_DONE;
	client = i2c_verify_client(dev);
	mutex_lock(&g_diag_lock);
	if (g_diag_client && &g_diag_client->dev == dev)
		g_diag_client = NULL;
	else if (g_attach_inflight && client &&
		 (dev == g_probe_client_dev ||
		  (!g_probe_client_dev && client->adapter == g_inflight_adapter &&
		   dev->parent == &g_inflight_adapter->dev &&
		   client->addr == BEGONIA_MT6360_I2C_ADDR)))
		g_inflight_removed_dev = dev;
	mutex_unlock(&g_diag_lock);
	return NOTIFY_DONE;
}

static struct notifier_block g_i2c_notifier = {
	.notifier_call = begonia_mt6360_i2c_notifier,
};

static void begonia_mt6360_try_attach(struct work_struct *work)
{
	struct i2c_board_info info = {
		I2C_BOARD_INFO("begonia_mt6360_diag", BEGONIA_MT6360_I2C_ADDR),
	};
	struct i2c_adapter *adap;
	struct i2c_adapter *registered;
	struct begonia_mt6360_adapter_match match;
	struct i2c_client *client;
	const char *busy_child = "not_observed";
	bool adapter_registered, ready = false, removed, retry = false;
	unsigned int attempts;

	mutex_lock(&g_diag_lock);
	if (g_stopping || g_diag_client || g_client) {
		mutex_unlock(&g_diag_lock);
		return;
	}
	attempts = ++g_attach_attempts;
	mutex_unlock(&g_diag_lock);

	/* Enumerate adapters and match only the OF controller identity. */
	{
		adap = begonia_mt6360_find_adapter(&match);
	}
	if (!adap) {
		mutex_lock(&g_diag_lock);
		g_adapter_present = false;
		g_adapter_identity_proven = false;
		g_state = "ADAPTER_IDENTITY_UNVERIFIED";
		g_last_error = -ENODEV;
		retry = g_attach_attempts < BEGONIA_MT6360_ATTACH_TRIES;
		mutex_unlock(&g_diag_lock);
		pr_info("begonia_mt6360_vbus: no DT-verified i2c5@11016000 adapter (attempt %u); no transfer\n",
			attempts);
		if (retry)
			schedule_delayed_work(&g_attach_work,
					      msecs_to_jiffies(BEGONIA_MT6360_RETRY_MS));
		return;
	}

	mutex_lock(&g_diag_lock);
	g_adapter_present = true;
	g_adapter_identity_proven = true;
	g_adapter_nr = adap->nr;
	g_adapter_reg = match.reg;
	g_adapter_controller_phandle = match.controller_phandle;
	g_adapter_parent_phandle = match.parent_phandle;
	g_parent_phandle_present = match.parent_phandle_present;
	strscpy(g_adapter_name, adap->name, sizeof(g_adapter_name));
	strscpy(g_adapter_of, of_node_full_name(adap->dev.of_node),
		sizeof(g_adapter_of));
	g_inflight_adapter = adap;
	g_probe_client_dev = NULL;
	g_inflight_removed_dev = NULL;
	g_attach_inflight = true;
	g_state = "ATTACHING";
	mutex_unlock(&g_diag_lock);

	/*
	 * i2c_del_adapter() detaches from the IDR before taking this mutex,
	 * then walks existing children only after dropping it.  Keep the
	 * creation and that walk ordered: a client registered while we hold
	 * the mutex is either observed and unregistered by i2c_del_adapter()
	 * after we unlock, or is not created because the IDR lookup failed.
	 * Our adapter references keep the structure and owner alive either way.
	 */
	mutex_lock(&adap->userspace_clients_lock);
	registered = i2c_get_adapter(adap->nr);
	adapter_registered = registered == adap;
	if (registered)
		i2c_put_adapter(registered);
	if (adapter_registered)
		client = i2c_new_client_device(adap, &info);
	else
		client = ERR_PTR(-ENODEV);
	mutex_unlock(&adap->userspace_clients_lock);
	/* The parent reference is still held. A missing child does not
	 * exclude removal races or address conflicts behind a mux.
	 */
	if (IS_ERR(client) && PTR_ERR(client) == -EBUSY)
		device_for_each_child(&adap->dev, &busy_child,
				      begonia_mt6360_busy_child);
	mutex_lock(&g_diag_lock);
	g_busy_child = busy_child;
	removed = !IS_ERR(client) && g_inflight_removed_dev == &client->dev;
	g_attach_inflight = false;
	g_inflight_adapter = NULL;
	g_probe_client_dev = NULL;
	g_inflight_removed_dev = NULL;
	if (IS_ERR(client)) {
		g_last_error = PTR_ERR(client);
		g_state = "ATTACH_FAILED";
		retry = g_attach_attempts < BEGONIA_MT6360_ATTACH_TRIES;
	} else if (removed) {
		g_last_error = -ENODEV;
		g_state = "RETRY_WAIT";
		retry = g_attach_attempts < BEGONIA_MT6360_ATTACH_TRIES;
	} else {
		g_diag_client = client;
		ready = (g_client == client);
		if (!ready) {
			g_last_error = g_last_error ? g_last_error : -EPROBE_DEFER;
			g_state = "WAITING_FOR_PROBE";
			retry = g_attach_attempts < BEGONIA_MT6360_ATTACH_TRIES;
		}
	}
	mutex_unlock(&g_diag_lock);
	i2c_put_adapter(adap);
	if (IS_ERR(client)) {
		pr_info("begonia_mt6360_vbus: cannot create 0x%02x client: %ld\n",
			BEGONIA_MT6360_I2C_ADDR, PTR_ERR(client));
		if (retry)
			schedule_delayed_work(&g_attach_work,
					      msecs_to_jiffies(BEGONIA_MT6360_RETRY_MS));
		return;
	}
	if (removed) {
		pr_info("begonia_mt6360_vbus: 0x%02x client removed during attach (attempt %u)\n",
			BEGONIA_MT6360_I2C_ADDR, attempts);
		if (retry)
			schedule_delayed_work(&g_attach_work,
					      msecs_to_jiffies(BEGONIA_MT6360_RETRY_MS));
		return;
	}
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
	g_state = IS_ENABLED(CONFIG_BEGONIA_MT6360_OF_ONLY) ?
		"WAITING_FOR_OF_BIND" : "STARTING";
	g_stopping = false;
	g_attach_attempts = 0;
	g_last_error = 0;
	g_adapter_identity_proven = false;
	g_attach_inflight = false;
	g_inflight_adapter = NULL;
	g_probe_client_dev = NULL;
	g_inflight_removed_dev = NULL;
	g_chip_id_read = false;
	g_chip_vendor_valid = false;
	g_chip_id_errno = 0;
	g_chip_id_status = "UNAVAILABLE";
	mutex_unlock(&g_diag_lock);
	INIT_DELAYED_WORK(&g_attach_work, begonia_mt6360_try_attach);

	ret = bus_register_notifier(&i2c_bus_type, &g_i2c_notifier);
	if (ret) {
		proc_remove(g_proc_entry);
		g_proc_entry = NULL;
		return ret;
	}
	ret = i2c_add_driver(&begonia_mt6360_i2c_driver);
	if (ret) {
		bus_unregister_notifier(&i2c_bus_type, &g_i2c_notifier);
		proc_remove(g_proc_entry);
		g_proc_entry = NULL;
		return ret;
	}
	if (!IS_ENABLED(CONFIG_BEGONIA_MT6360_OF_ONLY))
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
	bus_unregister_notifier(&i2c_bus_type, &g_i2c_notifier);
	if (g_proc_entry) {
		proc_remove(g_proc_entry);
		g_proc_entry = NULL;
	}
}

late_initcall(begonia_mt6360_vbus_init);
module_exit(begonia_mt6360_vbus_exit);

MODULE_DESCRIPTION("Read-only MT6360 VBUS diagnostic for Xiaomi Begonia");
MODULE_LICENSE("GPL v2");
