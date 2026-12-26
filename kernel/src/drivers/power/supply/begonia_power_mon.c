// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_power_mon.c - read-only MT6359 AUXADC monitor for Xiaomi Begonia
 *
 * Boot firmware may leave ADC results, with no freshness guarantee. This driver
 * passively reads only the ADC result registers through the PMIC regmap.  It
 * never writes a PMIC register, never requests a conversion and never arms,
 * changes or disarms a charger, gauge or thermal protection function.
 *
 * Register addresses and field layout come from the vendor 4.14 tree:
 *   include/linux/mfd/mt6359/registers.h
 *   drivers/iio/adc/mt635x-auxadc.c (mt6359_auxadc_regs_tbl + conversion)
 * and the child names/ratios from the live device tree:
 *   /pwrap@1000d000/mt6359-pmic/mt635x-auxadc
 *
 * Output registers are 16-bit: bit 15 is the conversion-ready flag, the low
 * 15 (BATADC/TSX) or 12 (BAT_TEMP/CHIP_TEMP) bits are the raw ADC code.  If
 * the ready flag is clear the attribute reports "unavailable" instead of a
 * stale or invented value.
 *
 * Battery temperature and SoC thermal conversion to degrees Celsius needs
 * the vendor NTC/thermal calibration tables and is deliberately not guessed
 * here.  Those channels expose the raw code and the scaled thermistor/PMIC
 * voltage only.  No state-of-charge estimate is provided.
 */

#include <linux/bitops.h>
#include <linux/device.h>
#include <linux/errno.h>
#include <linux/kernel.h>
#include <linux/math64.h>
#include <linux/mfd/mt6397/core.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/regmap.h>
#include <linux/sysfs.h>
#include <linux/types.h>

#ifdef CONFIG_BEGONIA_MT6359_PASSIVE_IIO
#include <linux/iio/iio.h>
#include <linux/ktime.h>
#include <linux/mutex.h>
#include "begonia_adc_observe.h"

/* Share the existing MFD child's regmap, not a second platform binding.
 * These are register snapshots, not requests. RDY does not establish age
 * or mux selection. In particular BATID may also use physical ADC3.
 */
struct begonia_mon_iio {
	struct begonia_mon_reader reader;
	struct mutex lock;
	struct begonia_mon_track track[2];
};

static int begonia_mon_reg_read(void *ctx, u32 reg, u32 *word)
{
	return regmap_read(ctx, reg, word);
}

static int begonia_mon_read_raw(struct iio_dev *indio,
				const struct iio_chan_spec *chan,
				int *val, int *val2, long mask)
{
	struct begonia_mon_iio *priv = iio_priv(indio);
	int index = begonia_mon_index(chan->channel);
	int rc;

	if (mask != IIO_CHAN_INFO_RAW || index < 0)
		return -EINVAL;
	mutex_lock(&priv->lock);
	rc = begonia_mon_observe(&priv->reader, &priv->track[index], chan->channel,
				 ktime_to_ms(ktime_get_boottime()), val);
	mutex_unlock(&priv->lock);
	return rc ? rc : IIO_VAL_INT;
}

static int begonia_mon_xlate(struct iio_dev *indio,
			     const struct of_phandle_args *spec)
{
	if (spec->args_count != 1)
		return -EINVAL;
	return begonia_mon_index(spec->args[0]);
}

static const struct iio_chan_spec begonia_mon_channels[] = {
	{ .type = IIO_VOLTAGE, .indexed = 1, .channel = BEGONIA_MON_TEMP,
	  .datasheet_name = "BAT_TEMP", .info_mask_separate = BIT(IIO_CHAN_INFO_RAW) },
	{ .type = IIO_VOLTAGE, .indexed = 1, .channel = BEGONIA_MON_VBIF,
	  .datasheet_name = "VBIF", .info_mask_separate = BIT(IIO_CHAN_INFO_RAW) },
};

/* Snapshot of IIO observations only; looking here never samples hardware. */
static ssize_t passive_history_show(struct device *dev,
				    struct device_attribute *attr, char *buf)
{
	struct begonia_mon_iio *priv = iio_priv(dev_to_iio_dev(dev));
	s64 now, age, span;
	int i, off = 0;

	mutex_lock(&priv->lock);
	now = ktime_to_ms(ktime_get_boottime());
	for (i = 0; i < ARRAY_SIZE(priv->track); i++) {
		struct begonia_mon_track *t = &priv->track[i];

		age = t->valid && now >= t->last_ms ? now - t->last_ms : -1;
		span = age >= 0 && !t->last_rc ? t->last_ms - t->since_ms : -1;
		off += sysfs_emit_at(buf, off,
			"id=%d source=passive_result conversion_age=unknown mux=unverified ready_reads=%u not_ready=%u errors=%u last_rc=%d last_ready_read_age_ms=%lld changes=%u repeats=%u equal_span_ms=%lld gap_limit_ms=%d\n",
			begonia_mon_channels[i].channel, t->valid, t->not_ready,
			t->errors, t->valid || t->not_ready || t->errors ? t->last_rc : -ENODATA,
			age, t->changes, t->repeats, span, BEGONIA_MON_MAX_GAP_MS);
	}
	mutex_unlock(&priv->lock);
	return off;
}
static DEVICE_ATTR_RO(passive_history);
static struct attribute *begonia_mon_iio_attrs[] = {
	&dev_attr_passive_history.attr, NULL,
};
static const struct attribute_group begonia_mon_iio_group = {
	.attrs = begonia_mon_iio_attrs,
};
static const struct iio_info begonia_mon_info = {
	.read_raw = begonia_mon_read_raw,
	.of_xlate = begonia_mon_xlate,
	.attrs = &begonia_mon_iio_group,
};

static bool begonia_mon_dt_id(struct device_node *node, const char *name, u32 id)
{
	struct device_node *child = of_get_child_by_name(node, name);
	u32 channel;
	bool ok;

	if (!child)
		return false;
	ok = of_device_is_available(child) &&
	     of_property_count_u32_elems(child, "channel") == 1 &&
	     !of_property_read_u32(child, "channel", &channel) && channel == id;
	of_node_put(child);
	return ok;
}

static int begonia_mon_register_iio(struct device *dev, struct mt6397_chip *chip)
{
	struct device_node *np = dev->of_node;
	struct begonia_mon_iio *priv;
	struct iio_dev *indio;
	u32 cells;

	if (chip->chip_id != MT6359_CHIP_ID || !np || !of_device_is_available(np) ||
	    !of_device_is_compatible(np, "mediatek,mt6359-auxadc") ||
	    of_property_read_u32(np, "#io-channel-cells", &cells) || cells != 1 ||
	    !begonia_mon_dt_id(np, "vbif", BEGONIA_MON_VBIF) ||
	    !begonia_mon_dt_id(np, "bat_temp", BEGONIA_MON_TEMP))
		return -ENODEV;
	indio = devm_iio_device_alloc(dev, sizeof(*priv));
	if (!indio)
		return -ENOMEM;
	priv = iio_priv(indio);
	mutex_init(&priv->lock);
	priv->reader.ctx = chip->regmap;
	priv->reader.read = begonia_mon_reg_read;
	indio->name = "mt6359-passive-auxadc";
	indio->modes = INDIO_DIRECT_MODE;
	indio->info = &begonia_mon_info;
	indio->channels = begonia_mon_channels;
	indio->num_channels = ARRAY_SIZE(begonia_mon_channels);
	return devm_iio_device_register(dev, indio);
}
#endif

/* MT6359 AUXADC result registers (vendor mt6359/registers.h). */
#define BEGONIA_MT6359_AUXADC_ADC0	0x1088
#define BEGONIA_MT6359_AUXADC_ADC3	0x108e
#define BEGONIA_MT6359_AUXADC_ADC4	0x1090
#define BEGONIA_MT6359_AUXADC_ADC7	0x1096

#define BEGONIA_ADC_RDY			BIT(15)
#define BEGONIA_ADC_MASK_15BIT		0x7fff
#define BEGONIA_ADC_MASK_12BIT		0x0fff
#define BEGONIA_ADC_FULL_SCALE_MV	1800

struct begonia_power_mon {
	struct regmap *map;
	u32 vbat_num;
	u32 vbat_den;
	u32 tbat_num;
	u32 tbat_den;
};

/*
 * Read one result register.  Returns 0 when the register was read; @ready
 * reflects the hardware ready flag.  No register write or conversion request
 * is made anywhere in this driver.
 */
static int begonia_adc_read(struct begonia_power_mon *pm, u32 reg, u32 mask,
			    u32 *raw, bool *ready)
{
	unsigned int val;
	int ret;

	ret = regmap_read(pm->map, reg, &val);
	if (ret)
		return ret;
	*ready = !!(val & BEGONIA_ADC_RDY);
	*raw = val & mask;
	return 0;
}

/*
 * Vendor conversion (drivers/iio/adc/mt635x-auxadc.c, mt635x_auxadc_read_raw):
 *   processed_mV = ((raw * resistance_ratio[0] * 1800) /
 *                   resistance_ratio[1]) >> resolution
 * The live DT gives BATADC ratio 7/2 (15-bit) and BAT_TEMP ratio 5/2
 * (12-bit).  Keep the arithmetic in u64.
 */
static u64 begonia_adc_scaled_mv(u32 raw, u32 num, u32 den, u32 resolution)
{
	u64 val = (u64)raw * num * BEGONIA_ADC_FULL_SCALE_MV;

	val = div_u64(val, den);
	return val >> resolution;
}

static int begonia_adc_get_ratio(struct device_node *node, const char *name,
				 u32 def_num, u32 def_den,
				 u32 *num, u32 *den)
{
	struct device_node *child;
	u32 ratio[2];
	int ret;

	*num = def_num;
	*den = def_den;
	if (!node)
		return 0;
	child = of_get_child_by_name(node, name);
	if (!child)
		return 0;
	ret = of_property_read_u32_array(child, "resistance-ratio", ratio, 2);
	of_node_put(child);
	if (!ret && ratio[0] && ratio[1]) {
		*num = ratio[0];
		*den = ratio[1];
	}
	return 0;
}

static ssize_t battery_adc_raw_show(struct device *dev,
				    struct device_attribute *attr, char *buf)
{
	struct begonia_power_mon *pm = dev_get_drvdata(dev);
	u32 raw;
	bool ready;
	int ret;

	ret = begonia_adc_read(pm, BEGONIA_MT6359_AUXADC_ADC0,
			       BEGONIA_ADC_MASK_15BIT, &raw, &ready);
	if (ret)
		return ret;
	if (!ready)
		return sysfs_emit(buf, "unavailable\n");
	return sysfs_emit(buf, "%u\n", raw);
}
static DEVICE_ATTR_RO(battery_adc_raw);

static ssize_t battery_voltage_mv_show(struct device *dev,
				       struct device_attribute *attr, char *buf)
{
	struct begonia_power_mon *pm = dev_get_drvdata(dev);
	u32 raw;
	bool ready;
	u64 mv;
	int ret;

	ret = begonia_adc_read(pm, BEGONIA_MT6359_AUXADC_ADC0,
			       BEGONIA_ADC_MASK_15BIT, &raw, &ready);
	if (ret)
		return ret;
	if (!ready)
		return sysfs_emit(buf, "unavailable\n");
	mv = begonia_adc_scaled_mv(raw, pm->vbat_num, pm->vbat_den, 15);
	return sysfs_emit(buf, "%llu\n", (unsigned long long)mv);
}
static DEVICE_ATTR_RO(battery_voltage_mv);

static ssize_t battery_temp_adc_raw_show(struct device *dev,
					 struct device_attribute *attr,
					 char *buf)
{
	struct begonia_power_mon *pm = dev_get_drvdata(dev);
	u32 raw;
	bool ready;
	int ret;

	ret = begonia_adc_read(pm, BEGONIA_MT6359_AUXADC_ADC3,
			       BEGONIA_ADC_MASK_12BIT, &raw, &ready);
	if (ret)
		return ret;
	if (!ready)
		return sysfs_emit(buf, "unavailable\n");
	return sysfs_emit(buf, "%u\n", raw);
}
static DEVICE_ATTR_RO(battery_temp_adc_raw);

/* Scaled battery thermistor voltage in mV; NOT a temperature in degrees C. */
static ssize_t battery_temp_adc_mv_show(struct device *dev,
					struct device_attribute *attr, char *buf)
{
	struct begonia_power_mon *pm = dev_get_drvdata(dev);
	u32 raw;
	bool ready;
	u64 mv;
	int ret;

	ret = begonia_adc_read(pm, BEGONIA_MT6359_AUXADC_ADC3,
			       BEGONIA_ADC_MASK_12BIT, &raw, &ready);
	if (ret)
		return ret;
	if (!ready)
		return sysfs_emit(buf, "unavailable\n");
	mv = begonia_adc_scaled_mv(raw, pm->tbat_num, pm->tbat_den, 12);
	return sysfs_emit(buf, "%llu\n", (unsigned long long)mv);
}
static DEVICE_ATTR_RO(battery_temp_adc_mv);

static ssize_t chip_temp_adc_raw_show(struct device *dev,
				      struct device_attribute *attr, char *buf)
{
	struct begonia_power_mon *pm = dev_get_drvdata(dev);
	u32 raw;
	bool ready;
	int ret;

	ret = begonia_adc_read(pm, BEGONIA_MT6359_AUXADC_ADC4,
			       BEGONIA_ADC_MASK_12BIT, &raw, &ready);
	if (ret)
		return ret;
	if (!ready)
		return sysfs_emit(buf, "unavailable\n");
	return sysfs_emit(buf, "%u\n", raw);
}
static DEVICE_ATTR_RO(chip_temp_adc_raw);

static ssize_t tsx_temp_adc_raw_show(struct device *dev,
				     struct device_attribute *attr, char *buf)
{
	struct begonia_power_mon *pm = dev_get_drvdata(dev);
	u32 raw;
	bool ready;
	int ret;

	ret = begonia_adc_read(pm, BEGONIA_MT6359_AUXADC_ADC7,
			       BEGONIA_ADC_MASK_15BIT, &raw, &ready);
	if (ret)
		return ret;
	if (!ready)
		return sysfs_emit(buf, "unavailable\n");
	return sysfs_emit(buf, "%u\n", raw);
}
static DEVICE_ATTR_RO(tsx_temp_adc_raw);

static struct attribute *begonia_power_mon_attrs[] = {
	&dev_attr_battery_adc_raw.attr,
	&dev_attr_battery_voltage_mv.attr,
	&dev_attr_battery_temp_adc_raw.attr,
	&dev_attr_battery_temp_adc_mv.attr,
	&dev_attr_chip_temp_adc_raw.attr,
	&dev_attr_tsx_temp_adc_raw.attr,
	NULL,
};

static const struct attribute_group begonia_power_mon_group = {
	.name = "begonia_power_mon",
	.attrs = begonia_power_mon_attrs,
};

static int begonia_power_mon_probe(struct platform_device *pdev)
{
	struct mt6397_chip *chip;
	struct begonia_power_mon *pm;
	int ret;

	if (!pdev->dev.parent)
		return -ENODEV;
	chip = dev_get_drvdata(pdev->dev.parent);
	if (!chip || !chip->regmap)
		return -ENODEV;

	pm = devm_kzalloc(&pdev->dev, sizeof(*pm), GFP_KERNEL);
	if (!pm)
		return -ENOMEM;
	pm->map = chip->regmap;

	/* Defaults match vendor mt6359.dtsi and the live begonia FDT. */
	begonia_adc_get_ratio(pdev->dev.of_node, "batadc", 7, 2,
			      &pm->vbat_num, &pm->vbat_den);
	begonia_adc_get_ratio(pdev->dev.of_node, "bat_temp", 5, 2,
			      &pm->tbat_num, &pm->tbat_den);

	platform_set_drvdata(pdev, pm);
	dev_info(&pdev->dev,
		 "read-only AUXADC monitor registered (vbat ratio %u/%u, battemp ratio %u/%u)\n",
		 pm->vbat_num, pm->vbat_den, pm->tbat_num, pm->tbat_den);

	ret = devm_device_add_group(&pdev->dev, &begonia_power_mon_group);
	if (ret)
		return ret;
#ifdef CONFIG_BEGONIA_MT6359_PASSIVE_IIO
	ret = begonia_mon_register_iio(&pdev->dev, chip);
	if (ret)
		dev_warn(&pdev->dev, "passive IIO unavailable (%d), keeping monitor\n", ret);
#endif
	return 0;
}

static const struct of_device_id begonia_power_mon_of_match[] = {
	{ .compatible = "mediatek,mt6359-auxadc" },
	{ }
};
MODULE_DEVICE_TABLE(of, begonia_power_mon_of_match);

static struct platform_driver begonia_power_mon_driver = {
	.driver = {
		.name = "mt6359-auxadc",
		.of_match_table = begonia_power_mon_of_match,
	},
	.probe = begonia_power_mon_probe,
};
module_platform_driver(begonia_power_mon_driver);

MODULE_DESCRIPTION("Read-only MT6359 AUXADC monitor for Xiaomi Begonia");
MODULE_LICENSE("GPL");
