// SPDX-License-Identifier: GPL-2.0-only
/* Begonia offline-only, exclusive MT6359 gauge. Never bind stock gauge nodes. */
#include <linux/module.h>
#include <linux/delay.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/power_supply.h>
#include <linux/regmap.h>
#include <linux/mfd/mt6397/core.h>
#include "begonia_battery_calc.h"
#include "begonia_fg_txn.h"
#include "begonia_fg_adc.h"
#include "begonia_fg_seed.h"
#include "begonia_fg_track.h"
#include <linux/timekeeping.h>
#include <linux/workqueue.h>

struct bfg {
	struct mutex lock;
	struct bfg_bus bus;
	struct bfg_adc adc;
	u32 drift_mv;
	struct begonia_bat_profile profile;
	struct bfg_track track;
	u32 rfg, tune, full, base_uah, ocv, lk_deadline_ms;
	bool anchored, stopped, sleeping;
#ifdef CONFIG_BEGONIA_E81_CALIBRATED
	struct delayed_work sample;
	struct power_supply *psy;
	u32 interval_ms;
	int published_soc;
#endif
};

static int fg_read(void *map, unsigned int reg, unsigned int *v)
{
	return regmap_read(map, reg, v);
}

static int fg_update(void *map, unsigned int reg, unsigned int mask, unsigned int v)
{
	return regmap_update_bits(map, reg, mask, v);
}

static int fg_wait(void *map, int asserted)
{
	unsigned int v;

	return regmap_read_poll_timeout((struct regmap *)map, BFG_CTL, v,
				       !!(v & BFG_ACK) == asserted, 20, 20000);
}

static int fg_scale(struct bfg *g, struct bfg_raw *raw, bool average, int *ua)
{
	s64 v;

	if (average) {
		if (!(raw->avg_hi & BIT(15)))
			return -ENODATA;
		v = sign_extend32(((raw->avg_hi & 0xfff) << 16) | raw->avg_lo, 27);
		v = div_s64(v * 305176 * g->tune, 1000000);
		v = div_s64(v * 50, g->rfg * 100);
	} else {
		v = div_s64((s64)begonia_mt6359_counts(raw->instant) * 610352, 100000);
		v = div_s64(v * 50, g->rfg);
		v = div_s64(v * g->tune, 1000);
	}
	v *= 100;
	if (v > INT_MAX || v < INT_MIN)
		return -ERANGE;
	*ua = v;
	return 0;
}

/* Three VBIF/NTC/VBIF conversions, each with 2 + 32 ms of polling and
 * 1 ms for settling and overhead. Per-poll timeouts alone do not bound
 * scheduling stalls between conversions, even if both rails agree.
 */
#define BFG_TEMP_MAX_NS (105ULL * NSEC_PER_MSEC)

static int fg_read_temp(struct bfg *g, int *out)
{
	u64 start, end;
	int ret, temp;

	start = ktime_get_boottime_ns();
	ret = bfg_temperature(&g->adc, g->drift_mv, &temp);
	if (ret)
		return ret;
	end = ktime_get_boottime_ns();
	if (end < start || end - start > BFG_TEMP_MAX_NS)
		return -ESTALE;
	*out = temp;
	return 0;
}

/* The same 2 + 32 ms poll budgets as TEMP, plus VBAT's 1500 us
 * settling ceiling. This bounds publication, not hardware completion.
 */
#define BFG_VBAT_MAX_NS (35500ULL * NSEC_PER_USEC)

static int fg_read_voltage(struct bfg *g, int *out)
{
	u64 start = ktime_get_boottime_ns(), end;
	int mv, ret;

	ret = bfg_convert(&g->adc, 0, &mv);
	if (ret)
		return ret;
	end = ktime_get_boottime_ns();
	if (end < start || end - start > BFG_VBAT_MAX_NS)
		return -ESTALE;
	*out = mv * 1000;
	return 0;
}

/* Two 20 ms ACK polls, plus a 20 ms publication allowance for register
 * access and scheduling. This is a software freshness policy, not a PMIC
 * conversion guarantee. Always finish latch release before checking age.
 */
#define BFG_LATCH_MAX_NS (60ULL * NSEC_PER_MSEC)

static int fg_latch_window(struct bfg *g, struct bfg_raw *raw,
			   u64 *start_ms, u64 *end_ms)
{
	u64 start = ktime_get_boottime_ns(), end;
	int ret = bfg_sample(&g->bus, raw);

	if (ret)
		return ret;
	end = ktime_get_boottime_ns();
	if (end < start || end - start > BFG_LATCH_MAX_NS)
		return -ESTALE;
	*start_ms = div_u64(start, NSEC_PER_MSEC);
	*end_ms = div_u64(end, NSEC_PER_MSEC);
	return 0;
}

static int fg_get_locked(struct bfg *g, enum power_supply_property prop, int *out)
{
	struct bfg_raw raw;
	int ret;
	s64 charge;
	u64 start, end;
	int track_err = 0;

	if (g->stopped)
		return -ESHUTDOWN;
	if (g->sleeping)
		return -EHOSTDOWN;
	if (prop == POWER_SUPPLY_PROP_TEMP)
		return fg_read_temp(g, out);
	if (prop == POWER_SUPPLY_PROP_VOLTAGE_NOW)
		return fg_read_voltage(g, out);
	ret = fg_latch_window(g, &raw, &start, &end);
	if (ret) {
		/* FG_ON loss/reset cannot be distinguished from a bus fault.
		 * Keep current sampling usable but never reuse a suspect CAR base.
		 */
		g->anchored = false;
		return ret;
	}
	/* Any valid latch can expose a reset, even on a current query. */
	if (g->anchored) {
		track_err = bfg_track_sample(&g->track, raw.car, start, end, g->full);
		if (track_err)
			g->anchored = false;
	}
	switch (prop) {
	case POWER_SUPPLY_PROP_CURRENT_NOW:
	case POWER_SUPPLY_PROP_CURRENT_AVG:
		return fg_scale(g, &raw, prop == POWER_SUPPLY_PROP_CURRENT_AVG, out);
	case POWER_SUPPLY_PROP_CHARGE_COUNTER:
	case POWER_SUPPLY_PROP_CAPACITY:
		if (!g->anchored)
			return track_err ?: -ENODATA;
#ifdef CONFIG_BEGONIA_E81_CALIBRATED
		charge = clamp_t(s64, g->base_uah + div_s64(g->track.delta_pah, 1000000),
				 0, g->full);
#else
		charge = clamp_t(s64, g->base_uah + div_s64(g->track.delta_nah, 1000),
				 0, g->full);
#endif
		*out = prop == POWER_SUPPLY_PROP_CAPACITY ?
			div_s64(charge * 100, g->full) : charge;
		return 0;
	default:
		return -EINVAL;
	}
}

static int fg_get(struct power_supply *psy, enum power_supply_property prop,
		  union power_supply_propval *val)
{
	struct bfg *g = power_supply_get_drvdata(psy);
	int ret;

	mutex_lock(&g->lock);
	ret = fg_get_locked(g, prop, &val->intval);
	mutex_unlock(&g->lock);
	return ret;
}

static const enum power_supply_property fg_props[] = {
	POWER_SUPPLY_PROP_CURRENT_NOW, POWER_SUPPLY_PROP_CURRENT_AVG,
	POWER_SUPPLY_PROP_VOLTAGE_NOW, POWER_SUPPLY_PROP_TEMP,
	POWER_SUPPLY_PROP_CHARGE_COUNTER, POWER_SUPPLY_PROP_CAPACITY,
};
static const struct power_supply_desc fg_desc = {
	.name = "begonia-fg-lab", .type = POWER_SUPPLY_TYPE_BATTERY,
	.properties = fg_props, .num_properties = ARRAY_SIZE(fg_props),
	.get_property = fg_get,
};

/* Never seed from a loaded terminal voltage. The lab board must supply a
 * validated curve (mV, discharged 0.1 mAh pairs) and a boot OCV in uV.
 */
static int fg_profile(struct bfg *g, struct device_node *np)
{
	struct begonia_bat_profile *p = &g->profile;
	const char *key = "xiaomi,ocv-discharge-table";
	int i, n;
	bool lk = of_property_read_bool(np, "xiaomi,use-lk-swocv");
	bool fixed = !!of_find_property(np, "xiaomi,boot-ocv-microvolt", NULL);
	const char *limit = "xiaomi,lk-max-anchor-age-ms";
	struct device_node *chosen;
	const char *bounds = "xiaomi,car-envelope-ua-ticks-ms";
	u32 limits[3];
	const unsigned char *prop;
	int len = 0, ret;

#ifdef CONFIG_BEGONIA_E81_CALIBRATED
	if (of_find_property(np, key, NULL)) {
		const char *scale = "xiaomi,car-pah-per-tick";

		if (of_property_count_u32_elems(np, scale) != 1 ||
		    of_property_read_u32(np, scale, &g->track.pah_per_tick))
			return -EINVAL;
	} else if (of_find_property(np, "xiaomi,car-pah-per-tick", NULL)) {
		return -EINVAL;
	}
#endif
	if (!of_find_property(np, key, NULL))
		return (lk || fixed || of_find_property(np, bounds, NULL) ||
			of_find_property(np, limit, NULL)) ? -EINVAL : 0;
	if (lk == fixed || lk != !!of_find_property(np, limit, NULL))
		return -EINVAL;
	if (of_property_count_u32_elems(np, bounds) != 3 ||
	    of_property_read_u32_array(np, bounds, limits, 3))
		return -EINVAL;
	g->track.max_ua = limits[0];
	g->track.burst = limits[1];
	g->track.gap_ms = limits[2];
	ret = bfg_track_limits(&g->track);
	if (ret)
		return ret;
	n = of_property_count_u32_elems(np, key);
	if (n < 4 || n % 2 || n > BEGONIA_BAT_MAX_PROFILE_ROWS * 2)
		return -EINVAL;
	p->rows = n / 2;
	for (i = 0; i < p->rows; i++) {
		if (of_property_read_u32_index(np, key, 2 * i, &p->v[i]) ||
		    of_property_read_u32_index(np, key, 2 * i + 1, &p->q[i]))
			return -EINVAL;
	}
	if (lk) {
		if (of_property_count_u32_elems(np, limit) != 1 ||
		    of_property_read_u32(np, limit, &g->lk_deadline_ms) ||
		    !g->lk_deadline_ms || g->lk_deadline_ms > 60000)
			return -EINVAL;
		chosen = of_find_node_by_path("/chosen");
		if (!chosen)
			return -ENODATA;
		prop = of_get_property(chosen, "atag,fg_swocv_v", &len);
		ret = bfg_lk_uv(prop, len, &g->ocv);
		of_node_put(chosen);
		if (ret)
			return ret;
	} else if (of_property_count_u32_elems(np, "xiaomi,boot-ocv-microvolt") != 1 ||
		   of_property_read_u32(np, "xiaomi,boot-ocv-microvolt", &g->ocv)) {
		return -EINVAL;
	}
	ret = bfg_ocv_uah(p, g->ocv, &g->base_uah);
	if (!ret)
		g->full = p->q[p->rows - 1] * 100;
	return ret;
}

/* Kernel boottime only: this cannot measure time spent in LK. */
static bool fg_seed_expired(struct bfg *g)
{
	return g->lk_deadline_ms &&
		ktime_get_boottime_ns() > (u64)g->lk_deadline_ms * NSEC_PER_MSEC;
}

static void fg_cleanup(void *data)
{
	struct bfg *g = data;

	mutex_lock(&g->lock);
	g->stopped = true;
	if (bfg_stop(&g->bus))
		pr_err("begonia-fg: PMIC rollback incomplete\n");
	mutex_unlock(&g->lock);
}

#ifdef CONFIG_BEGONIA_E81_CALIBRATED
/* Maintain the qualified CAR envelope even when userspace is idle. Never
 * infer elapsed charge across a missed deadline or seed a second time.
 */
static int fg_interval(struct bfg *g, struct device_node *np)
{
	const char *key = "xiaomi,car-poll-ms";

	if (!of_find_property(np, key, NULL))
		return 0;
	if (!g->full || of_property_count_u32_elems(np, key) != 1 ||
	    of_property_read_u32(np, key, &g->interval_ms) ||
	    g->interval_ms < 1000 || g->interval_ms > g->track.gap_ms / 2)
		return -EINVAL;
	return 0;
}

static void fg_sample(struct work_struct *work)
{
	struct bfg *g = container_of(to_delayed_work(work), struct bfg, sample);
	bool notify = false;
	int soc = -1;

	mutex_lock(&g->lock);
	if (g->stopped)
		goto out;
	if (!g->sleeping) {
		if (g->anchored && fg_get_locked(g, POWER_SUPPLY_PROP_CAPACITY, &soc))
			soc = -1;
		notify = soc != g->published_soc;
		g->published_soc = soc;
	}
	if (g->anchored || g->sleeping)
		queue_delayed_work(system_freezable_wq, &g->sample,
				   msecs_to_jiffies(g->interval_ms));
out:
	mutex_unlock(&g->lock);
	/* Consumers may re-enter get_property. -1 stays internal only. */
	if (notify)
		power_supply_changed(g->psy);
}

static void fg_cancel_sample(void *data)
{
	struct bfg *g = data;

	cancel_delayed_work_sync(&g->sample);
}
#endif

static int fg_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np = dev->of_node;
	struct power_supply_config cfg = {};
	struct mt6397_chip *chip;
	struct bfg_raw raw;
	struct bfg *g;
	int ret;

	if (!dev->parent || !of_device_is_compatible(dev->parent->of_node, "mediatek,mt6359") ||
	    !of_property_read_bool(np, "xiaomi,exclusive-fg-and-auxadc"))
		return -ENODEV;
#ifdef CONFIG_BEGONIA_E8_LAB
	{
		struct device_node *lab;

		lab = of_find_node_by_path("/pwrap@1000d000/mt6359-pmic/begonia-fg-lab");
		ret = lab && lab == np ? 0 : -ENODEV;
		of_node_put(lab);
		if (ret)
			return ret;
	}
	if (!np || np->parent != dev->parent->of_node ||
	    !of_node_name_eq(np, "begonia-fg-lab") || !of_device_is_available(np) ||
	    of_property_count_strings(np, "compatible") != 1 ||
	    !of_device_is_compatible(np, "xiaomi,begonia-mt6359-fg-lab"))
		return -EINVAL;
#endif
#ifdef CONFIG_BEGONIA_E81_CALIBRATED
	{
		static const struct of_device_id competing[] = {
			{ .compatible = "mediatek,mt6359_gauge" },
			{ .compatible = "mediatek,mt6359-auxadc" },
			{ .compatible = "mediatek,bat_gm30" },
			{ .compatible = "mediatek,gauge_timer_service" },
			{}
		};
		struct device_node *other;

		int len;

		/* A DT assertion alone cannot transfer a live vendor owner. */
		if (!of_find_property(np, "xiaomi,exclusive-fg-and-auxadc", &len) || len)
			return -EINVAL;
		for_each_matching_node(other, competing) {
			if (of_device_is_available(other)) {
				dev_err(dev, "conflicting FG/ADC consumer %pOF\n", other);
				of_node_put(other);
				return -EBUSY;
			}
		}
	}
#endif
	chip = dev_get_drvdata(dev->parent);
	if (!chip || !chip->regmap)
		return -EPROBE_DEFER;
	g = devm_kzalloc(dev, sizeof(*g), GFP_KERNEL);
	if (!g)
		return -ENOMEM;
	if (of_property_count_u32_elems(np, "mediatek,r-fg-value") != 1 ||
	    of_property_count_u32_elems(np, "mediatek,car-tune-value") != 1 ||
	    of_property_read_u32(np, "mediatek,r-fg-value", &g->rfg) ||
	    of_property_read_u32(np, "mediatek,car-tune-value", &g->tune) ||
	    !g->rfg || g->rfg > 100 || !g->tune || g->tune > 2000)
		return -EINVAL;
	ret = fg_profile(g, np);
	if (ret)
		return ret;
#ifdef CONFIG_BEGONIA_E81_CALIBRATED
	ret = fg_interval(g, np);
	if (ret)
		return ret;
#endif
	mutex_init(&g->lock);
	/* No drift allowance unless a qualified lab profile supplies one. */
	if (of_find_property(np, "xiaomi,vbif-max-drift-mv", NULL) &&
	    (of_property_count_u32_elems(np, "xiaomi,vbif-max-drift-mv") != 1 ||
	     of_property_read_u32(np, "xiaomi,vbif-max-drift-mv", &g->drift_mv) ||
	     g->drift_mv > 600))
		return -EINVAL;
	g->adc.map = chip->regmap;
	g->bus.ctx = chip->regmap;
	g->bus.read = fg_read;
	g->bus.update = fg_update;
	g->bus.wait = fg_wait;
	platform_set_drvdata(pdev, g);
	ret = devm_add_action_or_reset(dev, fg_cleanup, g);
	if (ret)
		return ret;
	if (fg_seed_expired(g))
		return -ESTALE;
	ret = bfg_start(&g->bus);
	if (ret)
		return ret;
	if (g->bus.restore_off)
		msleep(100);
	ret = fg_latch_window(g, &raw, &g->track.start_ms, &g->track.end_ms);
	if (ret)
		return ret;
	if (fg_seed_expired(g))
		return -ESTALE;
	if (g->full && g->track.end_ms - g->track.start_ms > g->track.gap_ms)
		return -ESTALE;
	g->track.car = raw.car;
	g->anchored = !!g->full;
	cfg.drv_data = g;
	cfg.of_node = np;
#ifdef CONFIG_BEGONIA_E81_CALIBRATED
	g->psy = devm_power_supply_register(dev, &fg_desc, &cfg);
	if (IS_ERR(g->psy))
		return PTR_ERR(g->psy);
	if (!g->interval_ms)
		return 0;
	INIT_DELAYED_WORK(&g->sample, fg_sample);
	/* Registered last: drain before psy unregister and FG rollback. */
	ret = devm_add_action_or_reset(dev, fg_cancel_sample, g);
	if (ret)
		return ret;
	g->published_soc = div_s64((s64)g->base_uah * 100, g->full);
	queue_delayed_work(system_freezable_wq, &g->sample,
			   msecs_to_jiffies(g->interval_ms));
	return 0;
#else
	return PTR_ERR_OR_ZERO(devm_power_supply_register(dev, &fg_desc, &cfg));
#endif
}

/* Drain sysfs/uevent reads before the parent regmap becomes unavailable.
 * Keep FG_ON untouched across sleep: cycling it would lose the CAR base.
 * No ADC request is ever retried or unquarantined by system resume.
 */
static int __maybe_unused fg_suspend(struct device *dev)
{
	struct bfg *g = dev_get_drvdata(dev);
	int ret = 0;

	mutex_lock(&g->lock);
	if (g->stopped || g->sleeping)
		goto out;
	if (g->bus.dirty)
		ret = bfg_release(&g->bus);
	if (!ret)
		ret = bfg_idle(&g->bus);
	if (ret)
		g->anchored = false;
	else
		g->sleeping = true;
out:
	mutex_unlock(&g->lock);
	return ret;
}

static int __maybe_unused fg_resume(struct device *dev)
{
	struct bfg *g = dev_get_drvdata(dev);
	unsigned int status;
	int ret = 0;

	mutex_lock(&g->lock);
	if (g->stopped || !g->sleeping)
		goto out;
	/* Never re-enable a gauge or clear a foreign latch on resume. */
	ret = bfg_idle(&g->bus);
	if (!ret)
		ret = g->bus.read(g->bus.ctx, BFG_ON_REG, &status);
	if (!ret && !(status & 1))
		ret = -EIO;
	if (ret) {
		g->anchored = false;
		goto out;
	}
	g->sleeping = false;
	/* The first successful post-resume latch must still pass the
	 * boottime and delta envelope; do not move either endpoint here.
	 */
out:
	mutex_unlock(&g->lock);
	return ret;
}

static int __maybe_unused fg_restore(struct device *dev)
{
	struct bfg *g = dev_get_drvdata(dev);

	mutex_lock(&g->lock);
	g->anchored = false;
	/* Ownership of an enable vote cannot survive a cold restore. */
	g->bus.restore_off = 0;
	g->sleeping = true;
	mutex_unlock(&g->lock);
	return fg_resume(dev);
}

static const struct dev_pm_ops fg_pm = {
#ifdef CONFIG_PM_SLEEP
	.suspend = fg_suspend, .resume = fg_resume,
	.freeze = fg_suspend, .thaw = fg_resume,
	.poweroff = fg_suspend, .restore = fg_restore,
#endif
};


static void fg_shutdown(struct platform_device *pdev)
{
	fg_cleanup(platform_get_drvdata(pdev));
}

#ifdef CONFIG_BEGONIA_E81_CALIBRATED
/* A single read returns one bracket, never a mix of power_supply queries. */
static ssize_t ntc_sample_show(struct device *dev,
			       struct device_attribute *attr, char *buf)
{
	struct bfg *g = dev_get_drvdata(dev);
	struct bfg_ntc_sample s;
	u64 start, end;
	int ret;

	mutex_lock(&g->lock);
	if (g->stopped || g->sleeping) {
		ret = g->stopped ? -ESHUTDOWN : -EHOSTDOWN;
		goto unlock;
	}
	start = ktime_get_boottime_ns();
	ret = bfg_ntc_sample(&g->adc, g->drift_mv, &s);
	end = ktime_get_boottime_ns();
	if (ret)
		goto unlock;
	if (end < start || end - start > BFG_TEMP_MAX_NS) {
		ret = -ESTALE;
		goto unlock;
	}
	ret = sysfs_emit(buf, "boottime_ns=%llu duration_ns=%llu vbif_before_mv=%d ntc_mv=%d vbif_after_mv=%d resistance_ohm=%d temp_decic=%d\n",
			 end, end - start, s.first_mv, s.ntc_mv, s.last_mv,
			 s.ohms, s.tenths);
unlock:
	mutex_unlock(&g->lock);
	return ret;
}
static DEVICE_ATTR_RO(ntc_sample);
static struct attribute *fg_diag_attrs[] = {
	&dev_attr_ntc_sample.attr,
	NULL,
};
ATTRIBUTE_GROUPS(fg_diag);
#endif

static const struct of_device_id fg_ids[] = {
	{ .compatible = "xiaomi,begonia-mt6359-fg-lab" }, {}
};
MODULE_DEVICE_TABLE(of, fg_ids);
static struct platform_driver fg_driver = {
	.driver = {
		.name = "begonia-fg-lab", .of_match_table = fg_ids, .pm = &fg_pm,
#ifdef CONFIG_BEGONIA_E81_CALIBRATED
		.dev_groups = fg_diag_groups,
#endif
	},
	.probe = fg_probe, .shutdown = fg_shutdown,
};
module_platform_driver(fg_driver);
MODULE_LICENSE("GPL");
