// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_battery.c - read-only MT6359 fuel-gauge / battery power_supply for
 * Xiaomi Redmi Note 8 Pro (begonia, MT6785).
 *
 * The vendor 4.14 kernel exposed the battery through MediaTek's proprietary
 * battery/gauge stack (compatible "mediatek,mt6359_gauge" + "mediatek,bat_gm30").
 * On this GKI 5.15 tree that stack is absent, so Android userspace sees no
 * battery device at all (healthd: "No battery devices found"), and the vendor
 * charger daemon powers the SoC off about 30 s after kernel boot.
 *
 * This driver registers a standard POWER_SUPPLY_TYPE_BATTERY device backed only
 * by passive register reads:
 *   - battery voltage : MT6359 AUXADC ADC0 (BATADC, 15-bit, ready = bit15)
 *   - current         : MT6359 FGADC_CUR_CON0 (0xd8a, signed 16-bit * 610 uA)
 *   - coulomb counter : MT6359 FGADC_CAR_CON0/CON1 (0xd16/0xd18, 32-bit)
 *   - capacity        : OCV table built from the begonia battery profile that
 *                       the bootloader already publishes in the live DT
 *                       (battery0_profile_t1: q[0.1 mAh], v[0.1 mV], ...)
 *                       anchored once at probe; afterwards the coulomb counter
 *                       difference is added.
 *
 * No PMIC register is written. In particular the vendor gauge read handshake
 * (FGADC_CON1) is not used, no charger setting, no calibration and no PMIC
 * protection bit is touched. If a value cannot be proven valid the property
 * returns -ENODATA instead of inventing a number (TEMP needs the vendor NTC
 * table and is left unavailable in this first stage).
 */

#include <linux/bitops.h>
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/errno.h>
#include <linux/kernel.h>
#include <linux/math64.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>
#include <linux/power_supply.h>
#include <linux/regmap.h>
#include <linux/slab.h>
#include <linux/types.h>

#define BEGONIA_BAT_ADC0		0x1088
#define BEGONIA_BAT_ADC_RDY		BIT(15)
#define BEGONIA_BAT_ADC_MASK		0x7fff
#define BEGONIA_BAT_ADC_FS_MV		1800
#define BEGONIA_BAT_ADC_RES		15

#define BEGONIA_BAT_FG_CAR_CON0		0xd16
#define BEGONIA_BAT_FG_CAR_CON1		0xd18
#define BEGONIA_BAT_FG_CUR_CON0		0xd8a
#define BEGONIA_BAT_CUR_LSB_UA		610

#define BEGONIA_BAT_MAX_PROFILE_ROWS	128
#define BEGONIA_BAT_DEFAULT_R_FG	5
#define BEGONIA_BAT_NOMINAL_R_FG	50

struct begonia_battery {
	struct device *dev;
	struct regmap *regmap;
	struct power_supply *psy;
	struct mutex lock;

	u32 r_fg_value;
	u32 profile_rows;
	u32 profile_q[BEGONIA_BAT_MAX_PROFILE_ROWS];	/* 0.1 mAh discharged */
	u32 profile_v[BEGONIA_BAT_MAX_PROFILE_ROWS];	/* mV */
	s64 charge_full_uah;

	bool anchored;
	u32 base_permille;	/* 0..1000 */
	u32 base_car;
};

static int begonia_bat_read_voltage_mv(struct begonia_battery *bat, int *mv)
{
	unsigned int val;
	int ret;

	ret = regmap_read(bat->regmap, BEGONIA_BAT_ADC0, &val);
	if (ret)
		return ret;
	if (!(val & BEGONIA_BAT_ADC_RDY))
		return -ENODATA;

	/* vendor mt635x_auxadc: ((raw * 7 * 1800) / 2) >> 15, BATADC ratio 7/2 */
	*mv = (int)(((u64)(val & BEGONIA_BAT_ADC_MASK) * 7ULL *
		     BEGONIA_BAT_ADC_FS_MV) / 2ULL >> BEGONIA_BAT_ADC_RES);
	if (*mv < 2000 || *mv > 5000)
		return -ENODATA;
	return 0;
}

static int begonia_bat_read_car(struct begonia_battery *bat, u32 *car)
{
	unsigned int lo, hi;
	int ret;

	ret = regmap_read(bat->regmap, BEGONIA_BAT_FG_CAR_CON0, &lo);
	if (ret)
		return ret;
	ret = regmap_read(bat->regmap, BEGONIA_BAT_FG_CAR_CON1, &hi);
	if (ret)
		return ret;
	*car = (u32)(((hi & 0xffff) << 16) | (lo & 0xffff));
	return 0;
}

static int begonia_bat_read_current_ua(struct begonia_battery *bat, int *ua)
{
	unsigned int val;
	int ret;

	ret = regmap_read(bat->regmap, BEGONIA_BAT_FG_CUR_CON0, &val);
	if (ret)
		return ret;
	*ua = (int)((s16)(val & 0xffff)) * BEGONIA_BAT_CUR_LSB_UA;
	return 0;
}

/* Convert coulomb-counter delta to uAh: LSB 0.085 uAh * (50 / R_FG). */
static s64 begonia_bat_car_to_uah(struct begonia_battery *bat, s32 car)
{
	return div_s64((s64)car * 85 * BEGONIA_BAT_NOMINAL_R_FG,
		       1000 * (s64)bat->r_fg_value);
}

/* Return OCV-derived capacity in permille (0..1000), interpolated. */
static int begonia_bat_ocv_permille(struct begonia_battery *bat, int mv,
				    u32 *permille)
{
	u32 qmax, q = 0;
	int i;

	if (!bat->profile_rows)
		return -ENODATA;
	qmax = bat->profile_q[bat->profile_rows - 1];
	if (!qmax)
		return -ENODATA;

	/* profile is ordered full (q=0, high V) to empty (q=qmax, low V) */
	if (mv >= (int)bat->profile_v[0]) {
		q = 0;
	} else if (mv <= (int)bat->profile_v[bat->profile_rows - 1]) {
		q = qmax;
	} else {
		for (i = 0; i + 1 < bat->profile_rows; i++) {
			u32 v0 = bat->profile_v[i];
			u32 v1 = bat->profile_v[i + 1];
			u32 q0 = bat->profile_q[i];
			u32 q1 = bat->profile_q[i + 1];

			if (mv <= (int)v0 && mv >= (int)v1 && v0 > v1) {
				u64 span = v0 - v1;
				u64 qs = q1 - q0;

				q = q0 + (u32)div_u64((u64)(v0 - mv) * qs, span);
				break;
			}
		}
	}
	*permille = (u32)div_u64((u64)(qmax - q) * 1000ULL, qmax);
	return 0;
}

static int begonia_bat_anchor(struct begonia_battery *bat)
{
	u32 permille, car;
	int mv, ret;

	if (bat->anchored)
		return 0;
	ret = begonia_bat_read_voltage_mv(bat, &mv);
	if (ret)
		return ret;
	ret = begonia_bat_ocv_permille(bat, mv, &permille);
	if (ret)
		return ret;
	ret = begonia_bat_read_car(bat, &car);
	if (ret)
		return ret;
	bat->base_permille = permille;
	bat->base_car = car;
	bat->anchored = true;
	dev_info(bat->dev,
		 "anchored: ocv=%d mV capacity=%u.%u%% full=%lld uAh car=0x%08x r_fg=%u\n",
		 mv, permille / 10, permille % 10,
		 (long long)bat->charge_full_uah, car, bat->r_fg_value);
	return 0;
}

static int begonia_bat_capacity(struct begonia_battery *bat, int *percent)
{
	u32 car;
	s32 dcar;
	s64 duah;
	int ret;

	mutex_lock(&bat->lock);
	ret = begonia_bat_anchor(bat);
	if (!ret) {
		ret = begonia_bat_read_car(bat, &car);
		if (!ret) {
			s64 val;

			dcar = (s32)(car - bat->base_car);
			duah = begonia_bat_car_to_uah(bat, dcar);
			val = (s64)bat->base_permille * bat->charge_full_uah / 1000 +
			      duah;
			if (val < 0)
				val = 0;
			if (val > bat->charge_full_uah)
				val = bat->charge_full_uah;
			*percent = (int)div_u64((u64)val * 100ULL,
					       (u64)bat->charge_full_uah);
		}
	}
	mutex_unlock(&bat->lock);
	return ret;
}

static int begonia_bat_get_property(struct power_supply *psy,
				    enum power_supply_property psp,
				    union power_supply_propval *val)
{
	struct begonia_battery *bat = power_supply_get_drvdata(psy);
	int mv, ua, ret;

	switch (psp) {
	case POWER_SUPPLY_PROP_PRESENT:
		val->intval = 0;
		if (!begonia_bat_read_voltage_mv(bat, &mv))
			val->intval = 1;
		return 0;
	case POWER_SUPPLY_PROP_VOLTAGE_NOW:
		ret = begonia_bat_read_voltage_mv(bat, &mv);
		if (ret)
			return ret;
		val->intval = mv * 1000;
		return 0;
	case POWER_SUPPLY_PROP_CURRENT_NOW:
		return begonia_bat_read_current_ua(bat, &val->intval);
	case POWER_SUPPLY_PROP_CURRENT_AVG:
		/* vendor averaged accumulator needs the read handshake; not exposed yet */
		return -ENODATA;
	case POWER_SUPPLY_PROP_CAPACITY:
		return begonia_bat_capacity(bat, &val->intval);
	case POWER_SUPPLY_PROP_CHARGE_COUNTER:
		ret = begonia_bat_capacity(bat, &mv);
		if (ret)
			return ret;
		val->intval = (int)div_s64((s64)mv * bat->charge_full_uah, 100);
		return 0;
	case POWER_SUPPLY_PROP_TEMP:
	case POWER_SUPPLY_PROP_TEMP_AMBIENT:
		/* NTC conversion table not confirmed for this board; never guess */
		return -ENODATA;
	case POWER_SUPPLY_PROP_STATUS:
		if (begonia_bat_read_current_ua(bat, &ua))
			return -ENODATA;
		if (ua > 20000)
			val->intval = POWER_SUPPLY_STATUS_CHARGING;
		else if (ua < -20000)
			val->intval = POWER_SUPPLY_STATUS_DISCHARGING;
		else
			val->intval = POWER_SUPPLY_STATUS_NOT_CHARGING;
		return 0;
	case POWER_SUPPLY_PROP_HEALTH:
		if (!begonia_bat_read_voltage_mv(bat, &mv)) {
			if (mv < 3000)
				val->intval = POWER_SUPPLY_HEALTH_DEAD;
			else
				val->intval = POWER_SUPPLY_HEALTH_GOOD;
		} else {
			val->intval = POWER_SUPPLY_HEALTH_UNKNOWN;
		}
		return 0;
	case POWER_SUPPLY_PROP_TECHNOLOGY:
		val->intval = POWER_SUPPLY_TECHNOLOGY_LION;
		return 0;
	default:
		return -EINVAL;
	}
}

static enum power_supply_property begonia_bat_props[] = {
	POWER_SUPPLY_PROP_STATUS,
	POWER_SUPPLY_PROP_PRESENT,
	POWER_SUPPLY_PROP_TECHNOLOGY,
	POWER_SUPPLY_PROP_VOLTAGE_NOW,
	POWER_SUPPLY_PROP_CURRENT_NOW,
	POWER_SUPPLY_PROP_CURRENT_AVG,
	POWER_SUPPLY_PROP_TEMP,
	POWER_SUPPLY_PROP_CAPACITY,
	POWER_SUPPLY_PROP_CHARGE_COUNTER,
	POWER_SUPPLY_PROP_HEALTH,
};

static const struct power_supply_desc begonia_bat_desc = {
	.name = "battery",
	.type = POWER_SUPPLY_TYPE_BATTERY,
	.properties = begonia_bat_props,
	.num_properties = ARRAY_SIZE(begonia_bat_props),
	.get_property = begonia_bat_get_property,
};

static int begonia_bat_load_profile(struct begonia_battery *bat)
{
	struct device_node *np;
	int len, i, rows, ret;

	np = of_find_compatible_node(NULL, NULL, "mediatek,bat_gm30");
	if (!np)
		return -ENODEV;
	ret = of_property_read_u32(np, "R_FG_VALUE", &bat->r_fg_value);
	if (ret || !bat->r_fg_value || bat->r_fg_value > BEGONIA_BAT_NOMINAL_R_FG)
		bat->r_fg_value = BEGONIA_BAT_DEFAULT_R_FG;

	len = of_property_count_u32_elems(np, "battery0_profile_t1");
	if (len >= 6) {
		u32 *tbl;
		u32 count = len;

		rows = min_t(u32, count / 3, BEGONIA_BAT_MAX_PROFILE_ROWS);
		tbl = kcalloc(count, sizeof(u32), GFP_KERNEL);
		if (tbl &&
		    !of_property_read_u32_array(np, "battery0_profile_t1",
						tbl, count)) {
			u32 prev_v = U32_MAX;

			bat->profile_rows = 0;
			for (i = 0; i < rows; i++) {
				u32 q = tbl[i * 3];
				u32 v = tbl[i * 3 + 1] / 10;
				u32 r = tbl[i * 3 + 2];

				/* keep only monotonic, physically sane rows */
				if (v < 2500 || v > 5000 || v > prev_v)
					continue;
				(void)r;
				bat->profile_q[bat->profile_rows] = q;
				bat->profile_v[bat->profile_rows] = v;
				bat->profile_rows++;
				prev_v = v;
			}
		}
		kfree(tbl);
	}
	of_node_put(np);
	if (bat->profile_rows < 2) {
		dev_warn(bat->dev,
			 "battery0_profile_t1 missing/short: capacity unavailable\n");
		return -ENODATA;
	}
	bat->charge_full_uah = (s64)bat->profile_q[bat->profile_rows - 1] * 100;
	if (bat->charge_full_uah <= 0) {
		bat->profile_rows = 0;
		return -ENODATA;
	}
	dev_info(bat->dev, "battery profile rows=%u full=%lld uAh r_fg=%u\n",
		 bat->profile_rows, (long long)bat->charge_full_uah,
		 bat->r_fg_value);
	return 0;
}

static int begonia_bat_probe(struct platform_device *pdev)
{
	struct begonia_battery *bat;
	struct power_supply_config cfg = { };
	struct device_node *pmic_np;
	struct platform_device *pmic_pdev;

	bat = devm_kzalloc(&pdev->dev, sizeof(*bat), GFP_KERNEL);
	if (!bat)
		return -ENOMEM;
	bat->dev = &pdev->dev;
	mutex_init(&bat->lock);
	bat->r_fg_value = BEGONIA_BAT_DEFAULT_R_FG;

	pmic_np = of_find_compatible_node(NULL, NULL, "mediatek,mt6359-pmic");
	if (!pmic_np)
		pmic_np = of_find_compatible_node(NULL, NULL,
						  "mediatek,mt6359");
	if (!pmic_np)
		return -ENODEV;
	pmic_pdev = of_find_device_by_node(pmic_np);
	of_node_put(pmic_np);
	if (!pmic_pdev)
		return -EPROBE_DEFER;
	bat->regmap = dev_get_regmap(&pmic_pdev->dev, NULL);
	put_device(&pmic_pdev->dev);
	if (!bat->regmap) {
		dev_dbg(&pdev->dev, "MT6359 regmap not ready, deferring\n");
		return -EPROBE_DEFER;
	}

	begonia_bat_load_profile(bat);

	cfg.drv_data = bat;
	cfg.of_node = pdev->dev.of_node;
	bat->psy = devm_power_supply_register(&pdev->dev, &begonia_bat_desc,
					      &cfg);
	if (IS_ERR(bat->psy))
		return dev_err_probe(&pdev->dev, PTR_ERR(bat->psy),
				     "failed to register battery power_supply\n");

	platform_set_drvdata(pdev, bat);
	dev_info(&pdev->dev,
		 "MT6359 read-only fuel gauge registered (power_supply battery)\n");
	return 0;
}

static const struct of_device_id begonia_bat_of_match[] = {
	{ .compatible = "mediatek,mt6359_gauge" },
	{ .compatible = "mediatek,mt6359-gauge" },
	{ }
};
MODULE_DEVICE_TABLE(of, begonia_bat_of_match);

static struct platform_driver begonia_bat_driver = {
	.driver = {
		.name = "begonia-battery",
		.of_match_table = begonia_bat_of_match,
	},
	.probe = begonia_bat_probe,
};
module_platform_driver(begonia_bat_driver);

MODULE_DESCRIPTION("Read-only MT6359 battery gauge for Xiaomi Begonia");
MODULE_LICENSE("GPL");
