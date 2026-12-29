// SPDX-License-Identifier: GPL-2.0-only
/*
 * Backported from mt6785-linux 91d9e26ce3f7 for 5.15.
 * MT6785, MT6359 VGPU11 and VPU (GPU SRAM).
 * Limits and sequencing from MediaTek's MT6785 mtk_gpufreq_core.c.
 * As in mtk-cci-devfreq, track both selectors across intermediate steps.
 */

#ifndef PANFROST_MT6785_HOST_TEST
#include <linux/clk.h>
#include <linux/delay.h>
#include <linux/pm_opp.h>
#include <linux/of.h>
#include <linux/regulator/consumer.h>

#include "panfrost_device.h"
#include "panfrost_devfreq.h"
#endif

#define MT6785_STEP_UV		6250
#define MT6785_MAX_DELTA_UV	350000
#define MT6785_SRAM_MIN_UV	850000
#define MT6785_SRAM_OFFSET_UV	100000

static int mt6785_sram_uv(int gpu_uv)
{
	return max(MT6785_SRAM_MIN_UV, gpu_uv + MT6785_SRAM_OFFSET_UV);
}

static int mt6785_write_uv(struct regulator *reg, int *request, int *old, int uv)
{
	unsigned int delay;
	int ret;

	/* A late bus error can move the selector without updating the
	 * consumer constraint. Require both to agree before skipping a vote.
	 */
	if (*old == uv && *request == uv)
		return 0;

	/*
	 * A consumer vote can outlive a selector across suspend. Repeating
	 * the same vote is a no-op in the regulator core. Re-apply that
	 * exact constraint only at its proper step, never both at once.
	 */
	if (*request == uv) {
		ret = regulator_sync_voltage(reg);
	} else {
		ret = regulator_set_voltage(reg, uv, uv);
		if (!ret)
			*request = uv;
	}

	/* Even a failed bus transaction may have reached the PMIC. */
	delay = 52 + (uv > *old ? 1 : 2) * (abs(uv - *old) / MT6785_STEP_UV + 1);
	usleep_range(delay, delay + 30);
	if (ret)
		return ret;

	ret = regulator_get_voltage(reg);
	if (ret < 0)
		return ret;
	if (ret != uv)
		return -EIO;

	*old = uv;
	return 0;
}

/* Only independent supplies or a reciprocal, two-regulator OF pair.
 * No board-specific voltage floor is inferred from the spread property.
 */
static int mt6785_read_spread(struct device_node *node, struct device_node *peer)
{
	const char *link = "regulator-coupled-with";
	const char *limit = "regulator-coupled-max-spread";
	struct device_node *other;
	u32 uv;

	if (!of_find_property(node, link, NULL) && !of_find_property(node, limit, NULL))
		return 0;
	if (of_property_count_u32_elems(node, link) != 1 ||
	    of_property_count_u32_elems(node, limit) != 1 ||
	    of_property_read_u32(node, limit, &uv) || !uv || uv > INT_MAX)
		return -EINVAL;
	other = of_parse_phandle(node, link, 0);
	of_node_put(other);
	return other == peer ? (int)uv : -EINVAL;
}

static int mt6785_spread(struct device_node *np)
{
	struct device_node *gpu, *sram;
	int a, b, ret = -EINVAL;

	if (of_property_count_u32_elems(np, "mali-supply") != 1 ||
	    of_property_count_u32_elems(np, "sram-supply") != 1)
		return -EINVAL;
	gpu = of_parse_phandle(np, "mali-supply", 0);
	sram = of_parse_phandle(np, "sram-supply", 0);
	if (!gpu || !sram || gpu == sram)
		goto out;
	a = mt6785_read_spread(gpu, sram);
	b = mt6785_read_spread(sram, gpu);
	if (a < 0 || a != b)
		goto out;
	ret = a ? min(a, MT6785_MAX_DELTA_UV) : MT6785_MAX_DELTA_UV;
	ret -= ret % MT6785_STEP_UV;
	/* At exactly 100 mV a rising SRAM-first step cannot advance. */
	if (ret <= MT6785_SRAM_OFFSET_UV)
		ret = -ERANGE;
out:
	of_node_put(sram);
	of_node_put(gpu);
	return ret;
}

/* A coupled provider can also move the other selector. Stop on drift. */
static int mt6785_peer(struct regulator *reg, int expected)
{
	int uv = regulator_get_voltage(reg);

	if (uv < 0)
		return uv;
	return uv == expected ? 0 : -EIO;
}

/* Allow at most one pass per selector plus a final reconciliation. */
static int mt6785_track(struct panfrost_device *pfdev, unsigned long expected,
			int gpu, int sram, int goal)
{
	struct panfrost_devfreq *df = &pfdev->pfdevfreq;
	int i, step, ret;

	for (i = 0; i < 50; i++) {
		/* Coupled votes can sleep. Do not continue with stale PLL state. */
		if (clk_get_rate(pfdev->clock) != expected)
			return -ESTALE;
		if (gpu < goal) {
			step = min(mt6785_sram_uv(goal), gpu + df->rail_spread_uv);
			ret = mt6785_write_uv(df->sram, &df->sram_request, &sram, step);
			if (!ret)
				ret = mt6785_peer(df->mali, gpu);
			if (ret)
				return ret;
			if (clk_get_rate(pfdev->clock) != expected)
				return -ESTALE;
			step = min(goal, sram - MT6785_SRAM_OFFSET_UV);
			ret = mt6785_write_uv(df->mali, &df->mali_request, &gpu, step);
			if (!ret)
				ret = mt6785_peer(df->sram, sram);
		} else {
			step = max(goal, sram - df->rail_spread_uv);
			ret = mt6785_write_uv(df->mali, &df->mali_request, &gpu, step);
			if (!ret)
				ret = mt6785_peer(df->sram, sram);
			if (ret)
				return ret;
			if (clk_get_rate(pfdev->clock) != expected)
				return -ESTALE;
			ret = mt6785_write_uv(df->sram, &df->sram_request, &sram,
					      mt6785_sram_uv(gpu));
			if (!ret)
				ret = mt6785_peer(df->mali, gpu);
		}
		if (ret)
			return ret;
		if (gpu == goal && sram == mt6785_sram_uv(goal))
			return 0;
	}

	return -ERANGE;
}

static int mt6785_set_clock(struct clk *clk, unsigned long hz, unsigned long rounded)
{
	int ret = clk_set_rate(clk, hz);

	if (ret)
		return ret;
	return clk_get_rate(clk) == rounded ? 0 : -EIO;
}

/* Check every available OPP before issuing the first DVFS request. A
 * successful floor transition alone says nothing about the upper bins.
 * The board must already have selected the correct speed bin.
 */
static int mt6785_validate_table(struct panfrost_device *pfdev)
{
	struct panfrost_devfreq *df = &pfdev->pfdevfreq;
	unsigned long freq = 0, uv, last_uv = 0, last_rate = 0;
	struct dev_pm_opp *opp;
	int i, count, ret, sram;
	long rounded;

	df->nr_rates = 0;
	ret = mt6785_spread(pfdev->dev->of_node);
	if (ret < 0)
		return ret;
	df->rail_spread_uv = ret;
	count = dev_pm_opp_get_opp_count(pfdev->dev);
	if (count < 0)
		return count;
	if (!count || (unsigned int)count > ARRAY_SIZE(df->rates))
		return -ERANGE;
	for (i = 0; i < count; i++) {
		opp = dev_pm_opp_find_freq_ceil(pfdev->dev, &freq);
		if (IS_ERR(opp))
			return PTR_ERR(opp);
		uv = dev_pm_opp_get_voltage(opp);
		dev_pm_opp_put(opp);
		if ((!i && freq != 270000000) || freq > 806000000 ||
		    uv < 612500 || uv > 875000 || uv % MT6785_STEP_UV || uv < last_uv)
			return -ERANGE;
		rounded = clk_round_rate(pfdev->clock, freq);
		if (rounded < 0)
			return rounded;
		if ((unsigned long)rounded <= last_rate || (unsigned long)rounded > freq ||
		    freq - rounded >= 400)
			return -ERANGE;
		sram = mt6785_sram_uv(uv);
		if (sram - (int)uv > df->rail_spread_uv)
			return -ERANGE;
		ret = regulator_is_supported_voltage(df->mali, uv, uv);
		if (ret <= 0)
			return ret ? ret : -ERANGE;
		ret = regulator_is_supported_voltage(df->sram, sram, sram);
		if (ret <= 0)
			return ret ? ret : -ERANGE;
		df->rates[i].hz = freq;
		df->rates[i].rounded = rounded;
		df->rates[i].uv = uv;
		last_rate = rounded;
		last_uv = uv;
		freq++;
	}
	if (dev_pm_opp_get_opp_count(pfdev->dev) != count)
		return -EAGAIN;
	df->nr_rates = count;
	return 0;
}

/*
 * MFG_ASYNC and MFG own the enables in that order. Panfrost owns only
 * the voltage requests. Do not let a failed change advance the clock,
 * or lower either voltage until the slow clock is confirmed.
 */
int panfrost_mt6785_set_opp(struct panfrost_device *pfdev, struct dev_pm_opp *opp,
			    bool handoff)
{
	struct panfrost_devfreq *df = &pfdev->pfdevfreq;
	unsigned long hz = dev_pm_opp_get_freq(opp);
	unsigned long goal = dev_pm_opp_get_voltage(opp);
	unsigned long rate = clk_get_rate(pfdev->clock);
	long rounded;
	int ret, gpu, sram;
	unsigned int i;

	if (handoff) {
		ret = mt6785_validate_table(pfdev);
		if (ret)
			return ret;
	}

	if (!rate || hz < 270000000 || hz > 806000000 || goal < 612500 || goal > 875000 || goal % MT6785_STEP_UV)
		return -ERANGE;

	/* The 26 MHz PLL with 14 fractional bits and /4 or /8 rounds down. */
	rounded = clk_round_rate(pfdev->clock, hz);
	if (rounded < 0)
		return rounded;
	if (!rounded || (unsigned long)rounded > hz || hz - rounded >= 400)
		return -ERANGE;

	/* Refuse a changed voltage, new OPP or changed PLL rounding. */
	for (i = 0; i < df->nr_rates; i++)
		if (df->rates[i].hz == hz && df->rates[i].uv == goal &&
		    df->rates[i].rounded == (unsigned long)rounded)
			break;
	if (i == df->nr_rates)
		return -ESTALE;

	ret = regulator_is_enabled(df->sram);
	if (ret <= 0)
		return ret ? ret : -EIO;
	ret = regulator_is_enabled(df->mali);
	if (ret <= 0)
		return ret ? ret : -EIO;

	gpu = regulator_get_voltage(df->mali);
	if (gpu < 0)
		return gpu;
	sram = regulator_get_voltage(df->sram);
	if (sram < 0)
		return sram;

	if (gpu < 575000 || gpu > 875000 || gpu % MT6785_STEP_UV ||
	    sram < MT6785_SRAM_MIN_UV || sram > 975000 || sram % MT6785_STEP_UV ||
	    sram - gpu > df->rail_spread_uv)
		return -ERANGE;

	/*
	 * Reject negative gaps rather than repair a live handoff. The lab
	 * profile requires a prequalified 270 MHz floor.
	 */
	if (sram < gpu || (handoff && hz != 270000000))
		return -ERANGE;

	if (rate > (unsigned long)rounded) {
		ret = mt6785_set_clock(pfdev->clock, hz, rounded);
		if (ret)
			return ret;
	}

	ret = mt6785_track(pfdev, min(rate, (unsigned long)rounded), gpu, sram, goal);
	if (ret)
		return ret;

	/* Revalidate the full pair even if both cached requests matched. */
	ret = mt6785_peer(df->mali, goal);
	if (!ret)
		ret = mt6785_peer(df->sram, mt6785_sram_uv(goal));
	if (ret)
		return ret;
	if (clk_get_rate(pfdev->clock) != min(rate, (unsigned long)rounded))
		return -ESTALE;
	if (rate < (unsigned long)rounded)
		return mt6785_set_clock(pfdev->clock, hz, rounded);
	return 0;
}
