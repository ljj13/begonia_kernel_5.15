// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_battery.c - P3-G.4 read-only MT6359 FGADC battery monitor.
 *
 * v20.1 fixes from the v20 review:
 *  - regmap owner is the PMIC's parent (mtk-pmic-wrap), not the mt6397 MFD
 *    child device.  mt6397-core.c itself uses dev_get_regmap(pdev->dev.parent,
 *    NULL); regmap_init/register happens in pwrap_probe() and mt6359 gauge is a
 *    root-level platform_device created from DT.  The driver walks the parent
 *    chain to find the regmap owner.  If the MT6359 PMIC DT node exists but the
 *    owner is not ready yet, probe keeps returning -EPROBE_DEFER (no permanent
 *    give-up: pwrap/mt6397 may probe later in any init order); -ENODEV is
 *    returned only when no MT6359 PMIC DT node exists at all.
 *  - every probe stage emits BAT00..BAT10 with return codes; the latest stage
 *    and the first failure are exported through /sys/kernel/begonia_power/last_probe
 *    and boot_state.
 *  - presence is derived from successful ADC read + valid voltage, never from
 *    a failed register read; v23 adds the BAT_TEMP AUXADC NTC conversion and
 *    reports TEMP/HEALTH from real read-only hardware values.
 *  - inputs are never written; no charger/PMIC safety register is modified.
 */
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/errno.h>
#include <linux/kernel.h>
#include <linux/ktime.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>
#include <linux/power_supply.h>
#include <linux/regmap.h>
#include <linux/slab.h>
#include <linux/string.h>
#include <linux/sysfs.h>
#include <linux/workqueue.h>
#include <linux/version.h>
#include <linux/begonia_boot_state.h>

#include "begonia_battery_calc.h"

#define BEGONIA_FG_REG_ADC0		0x1088
#define BEGONIA_FG_REG_ADC3		0x108e
#define BEGONIA_FG_REG_CAR_CON0		0x0d16
#define BEGONIA_FG_REG_CAR_CON1		0x0d18
#define BEGONIA_FG_REG_CUR_CON0		0x0d8a
#define BEGONIA_FG_ADC0_RDY		BIT(15)
#define BEGONIA_FG_ADC0_MASK		0x7fff
#define BEGONIA_FG_ADC3_RDY		BIT(15)
#define BEGONIA_FG_ADC3_MASK		0x0fff
#define BEGONIA_FG_CAR_MASK		0xffff
#define BEGONIA_FG_CUR_MASK		0xffff
#define BEGONIA_BAT_DEFAULT_R_FG	50

struct begonia_battery {
	struct device *dev;
	struct regmap *regmap;
	struct power_supply *psy;
	struct begonia_bat_profile profile;
	u32 r_fg_value;
	s64 charge_full_uah;
	bool anchored;
	u32 base_permille;
	u32 base_car;
	int last_mv;
	int last_ua;
	int last_err;
	bool present;
	char last_probe[192];
};

static struct begonia_battery *g_bat;
static char g_probe_stage[192] = "BAT00 driver registered";
static char g_first_failure[192] = "(none yet)";
static int g_defer_retries;

const char *begonia_battery_probe_stage(void)
{
	return g_probe_stage;
}
EXPORT_SYMBOL_GPL(begonia_battery_probe_stage);

static void bat_stage(const char *id, int rc, const char *fmt, ...)
{
	va_list ap;
	char detail[96];
	int n;

	va_start(ap, fmt);
	n = vscnprintf(detail, sizeof(detail), fmt, ap);
	va_end(ap);
	if (rc)
		snprintf(g_probe_stage, sizeof(g_probe_stage), "%s rc=%d %s", id, rc, detail);
	else
		snprintf(g_probe_stage, sizeof(g_probe_stage), "%s ok %s", id, detail);
	if (rc && !strcmp(g_first_failure, "(none yet)"))
		snprintf(g_first_failure, sizeof(g_first_failure), "%s rc=%d %s", id, rc, detail);
	if (g_bat)
		strscpy(g_bat->last_probe, g_probe_stage, sizeof(g_bat->last_probe));
	if (rc)
		pr_warn("BEGONIA-BAT %s\n", g_probe_stage);
	else
		pr_info("BEGONIA-BAT %s\n", g_probe_stage);
}

static ssize_t last_probe_show(struct kobject *kobj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "last=%s\nfirst_failure=%s\n", g_probe_stage,
			  g_first_failure);
}

static struct kobj_attribute begonia_bat_probe_attr =
	__ATTR(last_probe, 0444, last_probe_show, NULL);

static struct kobject *g_power_kobj;

static int begonia_battery_read_adc(struct begonia_battery *b, int *mv)
{
	unsigned int raw;
	int ret, tries;

	for (tries = 0; tries < 10; tries++) {
		ret = regmap_read(b->regmap, BEGONIA_FG_REG_ADC0, &raw);
		if (ret)
			return ret;
		if (raw & BEGONIA_FG_ADC0_RDY) {
			ret = begonia_bat_adc_raw_to_mv(raw & BEGONIA_FG_ADC0_MASK, mv);
			return ret;
		}
		usleep_range(1000, 2000);
	}
	return -ETIMEDOUT;
}

static int begonia_battery_read_temp(struct begonia_battery *b, int *tenths)
{
	unsigned int raw;
	int ret, tries;

	for (tries = 0; tries < 10; tries++) {
		ret = regmap_read(b->regmap, BEGONIA_FG_REG_ADC3, &raw);
		if (ret)
			return ret;
		if (raw & BEGONIA_FG_ADC3_RDY)
			return begonia_bat_temp_adc_raw_to_tenths(raw & BEGONIA_FG_ADC3_MASK,
								   tenths);
		usleep_range(1000, 2000);
	}
	return -ETIMEDOUT;
}

static int begonia_battery_read_current(struct begonia_battery *b, int *ua)
{
	unsigned int raw;
	int ret;

	ret = regmap_read(b->regmap, BEGONIA_FG_REG_CUR_CON0, &raw);
	if (ret)
		return ret;
	ret = begonia_bat_cur_raw_to_ua(raw & BEGONIA_FG_CUR_MASK, ua);
	if (ret)
		return ret;
	return 0;
}

static int begonia_battery_read_car(struct begonia_battery *b, u32 *car)
{
	unsigned int lo, hi;
	int ret;

	ret = regmap_read(b->regmap, BEGONIA_FG_REG_CAR_CON0, &lo);
	if (ret)
		return ret;
	ret = regmap_read(b->regmap, BEGONIA_FG_REG_CAR_CON1, &hi);
	if (ret)
		return ret;
	return begonia_bat_car_combine(lo, hi, car);
}

static int begonia_battery_load_profile(struct begonia_battery *b)
{
	struct device_node *np;
	const __be32 *prop;
	int len, rows, i, out = 0;
	u32 r_fg = BEGONIA_BAT_DEFAULT_R_FG;

	b->profile.rows = 0;
	np = of_find_compatible_node(NULL, NULL, "mediatek,bat_gm30");
	if (!np) {
		pr_warn("BEGONIA-BAT BAT05 battery node mediatek,bat_gm30 absent\n");
		return -ENODEV;
	}
	if (!of_property_read_u32(np, "R_FG_VALUE", &r_fg) && r_fg >= 1 && r_fg <= 50)
		b->r_fg_value = r_fg;
	prop = of_get_property(np, "battery0_profile_t1", &len);
	if (!prop || len < 3 * 2 * (int)sizeof(u32) || len % (3 * (int)sizeof(u32))) {
		of_node_put(np);
		pr_warn("BEGONIA-BAT BAT05 profile battery0_profile_t1 missing/invalid len=%d\n", len);
		return -ENODATA;
	}
	rows = min_t(int, len / (3 * (int)sizeof(u32)), BEGONIA_BAT_MAX_PROFILE_ROWS);
	for (i = 0; i < rows; i++) {
		u32 q = be32_to_cpu(prop[i * 3]);
		u32 v = be32_to_cpu(prop[i * 3 + 1]);
		int mv;

		/* Vendor table stores voltage in 0.1 mV; convert to mV. */
		if (v < 10000 || v > 60000)
			continue;
		mv = (int)(v / 10);
		if (out > 0 && (mv >= (int)b->profile.v[out - 1] || q <= b->profile.q[out - 1]))
			continue;
		b->profile.q[out] = q;
		b->profile.v[out] = mv;
		out++;
	}
	of_node_put(np);
	b->profile.rows = out;
	if (out < 2) {
		pr_warn("BEGONIA-BAT BAT05 profile rows=%d insufficient\n", out);
		return -ENODATA;
	}
	b->charge_full_uah = (s64)b->profile.q[out - 1] * 100;
	pr_info("BEGONIA-BAT BAT05 profile rows=%d charge_full_uah=%lld r_fg=%u\n",
		out, b->charge_full_uah, b->r_fg_value);
	return 0;
}

/*
 * Walk from the gauge device upwards and return the first ancestor that owns
 * a regmap.  The mt6359 gauge is a root DT platform device; the PMIC/MFD node
 * (mt6359-pmic) is a child of the pwrap device, and pwrap_probe() registers
 * the regmap on the pwrap device.  Therefore neither the gauge device nor a
 * hypothetical MFD sibling owns it; the shared ancestor pwrap does.
 */
static struct device *begonia_find_regmap_owner(struct device *dev, struct regmap **map)
{
	struct device *p;
	int depth = 0;

	for (p = dev; p && depth < 8; p = p->parent, depth++) {
		struct regmap *m = dev_get_regmap(p, NULL);

		if (m) {
			*map = m;
			return p;
		}
	}
	return NULL;
}

static int begonia_battery_get_property(struct power_supply *psy,
					enum power_supply_property psp,
					union power_supply_propval *val)
{
	struct begonia_battery *b = power_supply_get_drvdata(psy);
	int ret, mv, ua;
	u32 car, permille;
	s64 duah = 0;

	if (!b || !b->regmap)
		return -ENODEV;
	switch (psp) {
	case POWER_SUPPLY_PROP_PRESENT:
		ret = begonia_battery_read_adc(b, &mv);
		if (ret)
			return ret;
		val->intval = 1;
		return 0;
	case POWER_SUPPLY_PROP_VOLTAGE_NOW:
		ret = begonia_battery_read_adc(b, &mv);
		if (ret)
			return ret;
		val->intval = mv * 1000;
		return 0;
	case POWER_SUPPLY_PROP_CURRENT_NOW:
		ret = begonia_battery_read_current(b, &ua);
		if (ret)
			return ret;
		val->intval = ua;
		return 0;
	case POWER_SUPPLY_PROP_CURRENT_AVG:
		ret = begonia_battery_read_current(b, &ua);
		if (ret)
			return ret;
		val->intval = ua;
		return 0;
	case POWER_SUPPLY_PROP_TEMP:
		ret = begonia_battery_read_temp(b, &mv);
		if (ret)
			return ret;
		val->intval = mv;
		return 0;
	case POWER_SUPPLY_PROP_CHARGE_COUNTER:
		if (b->profile.rows < 2)
			return -ENODATA;
		ret = begonia_battery_read_car(b, &car);
		if (ret)
			return ret;
		if (!b->anchored)
			return -ENODATA;
		ret = begonia_bat_car_to_uah((s32)(car - b->base_car), b->r_fg_value, &duah);
		if (ret)
			return ret;
		{
			s64 uah;

			ret = begonia_bat_estimate_uah(b->base_permille, duah,
						      b->charge_full_uah, &uah);
			if (ret)
				return ret;
			val->intval = (int)uah;
		}
		return 0;
	case POWER_SUPPLY_PROP_CAPACITY:
		if (b->profile.rows < 2)
			return -ENODATA;
		ret = begonia_battery_read_adc(b, &mv);
		if (ret)
			return ret;
		ret = begonia_battery_read_car(b, &car);
		if (ret)
			return ret;
		if (!b->anchored) {
			ret = begonia_bat_ocv_permille(&b->profile, mv, &permille);
			if (ret)
				return ret;
		} else {
			ret = begonia_bat_car_to_uah((s32)(car - b->base_car), b->r_fg_value, &duah);
			if (ret)
				return ret;
			ret = begonia_bat_estimate_permille(b->base_permille, duah,
							    b->charge_full_uah, &permille);
			if (ret)
				return ret;
		}
		ret = begonia_bat_permille_to_percent(permille, &val->intval);
		if (ret)
			return ret;
		return 0;
	case POWER_SUPPLY_PROP_STATUS:
		ret = begonia_battery_read_current(b, &ua);
		if (ret)
			return ret;
		val->intval = begonia_bat_status_from_ua(ua);
		return 0;
	case POWER_SUPPLY_PROP_TECHNOLOGY:
		val->intval = POWER_SUPPLY_TECHNOLOGY_LION;
		return 0;
	case POWER_SUPPLY_PROP_CHARGE_FULL_DESIGN:
		if (b->profile.rows < 2 || b->charge_full_uah <= 0)
			return -ENODATA;
		if (b->charge_full_uah > INT_MAX)
			return -ERANGE;
		val->intval = (int)b->charge_full_uah;
		return 0;
	case POWER_SUPPLY_PROP_HEALTH:
		ret = begonia_battery_read_temp(b, &mv);
		if (ret)
			return ret;
		if (mv < 0)
			val->intval = POWER_SUPPLY_HEALTH_COLD;
		else if (mv >= 500)
			val->intval = POWER_SUPPLY_HEALTH_OVERHEAT;
		else
			val->intval = POWER_SUPPLY_HEALTH_GOOD;
		return 0;
	default:
		return -ENODATA;
	}
}

static enum power_supply_property begonia_battery_props[] = {
	POWER_SUPPLY_PROP_PRESENT,
	POWER_SUPPLY_PROP_TECHNOLOGY,
	POWER_SUPPLY_PROP_STATUS,
	POWER_SUPPLY_PROP_VOLTAGE_NOW,
	POWER_SUPPLY_PROP_CURRENT_NOW,
	POWER_SUPPLY_PROP_CURRENT_AVG,
	POWER_SUPPLY_PROP_TEMP,
	POWER_SUPPLY_PROP_CHARGE_COUNTER,
	POWER_SUPPLY_PROP_CAPACITY,
	POWER_SUPPLY_PROP_CHARGE_FULL_DESIGN,
	POWER_SUPPLY_PROP_HEALTH,
};

static const struct power_supply_desc begonia_battery_desc = {
	.name = "battery",
	.type = POWER_SUPPLY_TYPE_BATTERY,
	.properties = begonia_battery_props,
	.num_properties = ARRAY_SIZE(begonia_battery_props),
	.get_property = begonia_battery_get_property,
};

static int begonia_battery_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device *owner;
	struct regmap *map = NULL;
	struct power_supply_config cfg = {};
	struct begonia_battery *b;
	int ret, mv;
	u32 permille = 0, car = 0;

	bat_stage("BAT01", 0, "gauge device found device=%s", dev_name(dev));
	bat_stage("BAT02", 0, "probe entered");
	b = devm_kzalloc(dev, sizeof(*b), GFP_KERNEL);
	if (!b)
		return -ENOMEM;
	b->dev = dev;
	b->r_fg_value = BEGONIA_BAT_DEFAULT_R_FG;
	b->last_err = 0;

	/* BAT03: locate the PMIC/wrap device that owns the regmap. */
	owner = begonia_find_regmap_owner(dev->parent ? dev->parent : dev, &map);
	if (!owner || !map) {
		/* Also try the DT PMIC node's parent chain explicitly. */
		struct device_node *pmic = of_find_compatible_node(NULL, NULL, "mediatek,mt6359-pmic");
		struct device *pdev_pmic = NULL;

		if (pmic) {
			struct platform_device *pp = of_find_device_by_node(pmic);

			if (pp) {
				struct device *owner2;

				pdev_pmic = &pp->dev;
				owner2 = begonia_find_regmap_owner(pdev_pmic, &map);
				if (!owner2)
					owner = NULL;
				else
					owner = owner2;
				put_device(pdev_pmic);
			}
			of_node_put(pmic);
		}
	}
	if (!owner || !map) {
		struct device_node *pmic_dt = of_find_compatible_node(NULL, NULL,
								      "mediatek,mt6359-pmic");

		if (!pmic_dt)
			pmic_dt = of_find_compatible_node(NULL, NULL, "mediatek,mt6359");
		if (!pmic_dt) {
			bat_stage("BAT03", -ENODEV,
				  "no MT6359 PMIC DT node; regmap owner cannot appear");
			return -ENODEV;
		}
		of_node_put(pmic_dt);
		g_defer_retries++;
		/*
		 * The PMIC node exists, so pwrap/mt6397 can still probe later.
		 * Never give up permanently on an init-order dependency: the
		 * regulator/PMIC supplier may bind after several deferred
		 * attempts.  Log the first three attempts and every 16th one
		 * afterwards to keep the deferral visible without flooding the
		 * console.
		 */
		if (g_defer_retries <= 3 || !(g_defer_retries & 15))
			bat_stage("BAT03", -EPROBE_DEFER,
				  "regmap owner not ready try=%d (PMIC node present)",
				  g_defer_retries);
		return -EPROBE_DEFER;
	}
	g_defer_retries = 0;
	b->regmap = map;
	bat_stage("BAT03", 0, "pmic owner=%s", dev_name(owner));
	bat_stage("BAT04", 0, "regmap acquired");
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PMIC, BEGONIA_BOOT_READY, 0, "gauge regmap owner %s", dev_name(owner));

	ret = begonia_battery_load_profile(b);
	if (!ret)
		bat_stage("BAT05", 0, "profile loaded");
	else
		bat_stage("BAT05", ret, "profile unavailable");

	ret = begonia_battery_read_adc(b, &mv);
	if (!ret) {
		bat_stage("BAT06", 0, "voltage_mv=%d", mv);
		ret = begonia_bat_ocv_permille(&b->profile, mv, &permille);
		if (!ret) {
			ret = begonia_battery_read_car(b, &car);
			if (!ret) {
				b->base_permille = permille;
				b->base_car = car;
				b->anchored = true;
				bat_stage("BAT08", 0, "anchored permille=%u car=%u", permille, car);
			} else {
				bat_stage("BAT08", ret, "CAR read failed at anchor");
			}
		} else {
			bat_stage("BAT08", ret, "OCV anchor failed mv=%d", mv);
		}
	} else {
		bat_stage("BAT06", ret, "initial voltage read failed");
	}
	{
		int ua = 0;
		int cret = begonia_battery_read_current(b, &ua);

		if (!cret) {
			b->last_ua = ua;
			bat_stage("BAT07", 0, "current_ua=%d", ua);
		} else {
			bat_stage("BAT07", cret, "current read failed");
		}
	}
	cfg.drv_data = b;
	cfg.of_node = dev->of_node;
	b->psy = devm_power_supply_register(dev, &begonia_battery_desc, &cfg);
	if (IS_ERR(b->psy)) {
		ret = PTR_ERR(b->psy);
		bat_stage("BAT09", ret, "power_supply registration failed");
		return ret;
	}
	bat_stage("BAT09", 0, "power_supply registered name=battery");
	g_bat = b;
	platform_set_drvdata(pdev, b);
	bat_stage("BAT10", 0, "first property query ready");
	return 0;
}

static int begonia_battery_remove(struct platform_device *pdev)
{
	if (g_bat && g_bat->dev == &pdev->dev)
		g_bat = NULL;
	if (g_defer_retries)
		g_defer_retries = 0;
	return 0;
}

static const struct of_device_id begonia_battery_of_match[] = {
	{ .compatible = "mediatek,mt6359_gauge" },
	{ .compatible = "mediatek,mt6359-gauge" },
	{ }
};
MODULE_DEVICE_TABLE(of, begonia_battery_of_match);

static struct platform_driver begonia_battery_driver = {
	.driver = {
		.name = "begonia-mt6359-gauge",
		.of_match_table = begonia_battery_of_match,
	},
	.probe = begonia_battery_probe,
	.remove = begonia_battery_remove,
};

static int __init begonia_battery_init(void)
{
	int ret;

	pr_info("BEGONIA-BAT BAT00 driver registered\n");
	g_power_kobj = kobject_create_and_add("begonia_power", kernel_kobj);
	if (g_power_kobj) {
		int src = sysfs_create_file(g_power_kobj, &begonia_bat_probe_attr.attr);

		if (src)
			pr_warn("BEGONIA-BAT BAT01 sysfs_create_file rc=%d\n", src);
	}
	ret = platform_driver_register(&begonia_battery_driver);
	if (ret)
		pr_err("BEGONIA-BAT BAT00 platform_driver_register rc=%d\n", ret);
	return ret;
}
device_initcall(begonia_battery_init);

MODULE_DESCRIPTION("Begonia MT6359 read-only battery gauge monitor");
MODULE_LICENSE("GPL");
