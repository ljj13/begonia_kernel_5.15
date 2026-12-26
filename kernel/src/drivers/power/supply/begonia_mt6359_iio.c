// SPDX-License-Identifier: GPL-2.0-only
/* Optional diagnostics only. No default DT node, platform fallback, polling,
 * power_supply override, conversion request register or PMIC reset here.
 * An IIO read can trigger conversions in a provider. Do not add a consumer
 * node until provider arbitration and timeout propagation have been audited.
 */
#include <linux/iio/consumer.h>
#include <linux/iio/iio.h>
#include <linux/ktime.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/slab.h>
#include "begonia_adc_pair.h"

struct begonia_iio {
	struct iio_channel *vbif, *temp;
	struct mutex lock;
};

static int begonia_iio_raw(void *ctx, int selector, int *val)
{
	struct begonia_iio *b = ctx;
	struct iio_channel *chan;
	int ret;

	if (selector == BEGONIA_ADC_VBIF_ID)
		chan = b->vbif;
	else if (selector == BEGONIA_ADC_TEMP_ID)
		chan = b->temp;
	else
		return -EINVAL;
	ret = iio_read_channel_raw(chan, val);
	return ret < 0 ? ret : (ret == IIO_VAL_INT ? 0 : -EIO);
}

static s64 begonia_iio_clock(void *ctx)
{
	return ktime_to_ms(ktime_get_boottime());
}

static ssize_t adc_pair_show(struct device *dev, struct device_attribute *attr,
			     char *buf)
{
	struct begonia_iio *b = dev_get_drvdata(dev);
	struct begonia_adc_reader io = {
		.ctx = b, .raw = begonia_iio_raw, .clock_ms = begonia_iio_clock,
	};
	struct begonia_adc_pair p;
	int ret;

	mutex_lock(&b->lock);
	ret = begonia_adc_read_pair(&io, &p);
	mutex_unlock(&b->lock);
	if (ret)
		return sysfs_emit(buf, "source=iio_raw status=UNAVAILABLE errno=%d\n", ret);
	return sysfs_emit(buf,
		"source=iio_raw status=DIAGNOSTIC_ONLY calibration=ratio_only_no_factory_trim conversion_age=unknown pair_span_ms=%lld vbif_raw=%d temp_raw=%d vbif_mv=%d ntc_ohm=%u estimated_tenths=%d\n",
		p.span_ms, p.vbif_raw, p.temp_raw, p.vbif_mv, p.ohm, p.tenths);
}
static DEVICE_ATTR(adc_pair, 0400, adc_pair_show, NULL);
static struct attribute *begonia_iio_attrs[] = {
	&dev_attr_adc_pair.attr, NULL,
};
ATTRIBUTE_GROUPS(begonia_iio);

static bool begonia_adc_ratio(struct device_node *np, const char *name, u32 id)
{
	struct device_node *child = of_get_child_by_name(np, name);
	u32 ratio[2], channel;
	bool ok;

	if (!child)
		return false;
	ok = of_device_is_available(child) &&
	     !of_property_read_u32(child, "channel", &channel) && channel == id &&
	     of_property_count_u32_elems(child, "resistance-ratio") == 2 &&
	     !of_property_read_u32_array(child, "resistance-ratio", ratio, 2) &&
	     ratio[0] == 5 && ratio[1] == 2;
	of_node_put(child);
	return ok;
}

static int begonia_iio_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np = dev->of_node;
	struct of_phandle_args v, t;
	struct begonia_iio *b;
	int ret;

	/* The legacy stock driver returns masked data on timeout and may reset
	 * the ADC. A stock compatible alone is NOT sufficient opt-in.
	 */
	if (!np || !of_property_read_bool(np, "xiaomi,audited-auxadc-consumer"))
		return -ENODEV;
	if (of_count_phandle_with_args(np, "io-channels", "#io-channel-cells") != 2 ||
	    of_property_match_string(np, "io-channel-names", "vbif") != 0 ||
	    of_property_match_string(np, "io-channel-names", "bat_temp") != 1)
		return -EINVAL;
	ret = of_parse_phandle_with_args(np, "io-channels", "#io-channel-cells", 0, &v);
	if (ret)
		return ret;
	ret = of_parse_phandle_with_args(np, "io-channels", "#io-channel-cells", 1, &t);
	if (ret)
		goto put_v;
	ret = -EINVAL;
	if (v.np != t.np || v.args_count != 1 || t.args_count != 1 ||
	    v.args[0] != BEGONIA_ADC_VBIF_ID || t.args[0] != BEGONIA_ADC_TEMP_ID ||
	    !of_device_is_available(v.np) ||
	    !of_device_is_compatible(v.np, "mediatek,mt6359-auxadc") ||
	    !begonia_adc_ratio(v.np, "vbif", BEGONIA_ADC_VBIF_ID) ||
	    !begonia_adc_ratio(v.np, "bat_temp", BEGONIA_ADC_TEMP_ID))
		goto put_both;
	b = devm_kzalloc(dev, sizeof(*b), GFP_KERNEL);
	if (!b) {
		ret = -ENOMEM;
		goto put_both;
	}
	b->vbif = devm_iio_channel_get(dev, "vbif");
	if (IS_ERR(b->vbif)) {
		ret = PTR_ERR(b->vbif);
		goto put_both;
	}
	b->temp = devm_iio_channel_get(dev, "bat_temp");
	if (IS_ERR(b->temp)) {
		ret = PTR_ERR(b->temp);
		goto put_both;
	}
	if (b->vbif->indio_dev != b->temp->indio_dev ||
	    b->vbif->indio_dev->dev.of_node != v.np ||
	    b->vbif->channel->channel != BEGONIA_ADC_VBIF_ID ||
	    b->temp->channel->channel != BEGONIA_ADC_TEMP_ID ||
	    b->vbif->channel->type != IIO_VOLTAGE ||
	    b->temp->channel->type != IIO_VOLTAGE)
		goto put_both;
	mutex_init(&b->lock);
	platform_set_drvdata(pdev, b);
	ret = 0;
put_both:
	of_node_put(t.np);
put_v:
	of_node_put(v.np);
	return ret;
}

static const struct of_device_id begonia_iio_match[] = {
	{ .compatible = "xiaomi,begonia-mt6359-iio-diag" }, {}
};
MODULE_DEVICE_TABLE(of, begonia_iio_match);
static struct platform_driver begonia_iio_driver = {
	.driver = {
		.name = "begonia-mt6359-iio-diag",
		.of_match_table = begonia_iio_match,
		.dev_groups = begonia_iio_groups,
	},
	.probe = begonia_iio_probe,
};
module_platform_driver(begonia_iio_driver);
MODULE_LICENSE("GPL");
