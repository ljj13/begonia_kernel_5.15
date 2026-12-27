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

	if (*old == uv)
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

/*
 * Keep SRAM - GPU within 0..350 mV even between writes. At the extremes
 * a single step would give 975 - 612.5 = 362.5 mV. The first pass can
 * cover up to 250 mV of GPU movement, the second covers the remainder.
 * On error stop at the last safe step. Re-read both selectors on retry.
 */
static int mt6785_track(struct panfrost_devfreq *df, int gpu, int sram, int goal)
{
	int i, step, ret;

	for (i = 0; i < 2; i++) {
		if (gpu < goal) {
			step = min(mt6785_sram_uv(goal), gpu + MT6785_MAX_DELTA_UV);
			ret = mt6785_write_uv(df->sram, &df->sram_request, &sram, step);
			if (ret)
				return ret;
			step = min(goal, sram - MT6785_SRAM_OFFSET_UV);
			ret = mt6785_write_uv(df->mali, &df->mali_request, &gpu, step);
		} else {
			step = max(goal, sram - MT6785_MAX_DELTA_UV);
			ret = mt6785_write_uv(df->mali, &df->mali_request, &gpu, step);
			if (ret)
				return ret;
			ret = mt6785_write_uv(df->sram, &df->sram_request, &sram,
					      mt6785_sram_uv(gpu));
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

	if (!rate || hz < 270000000 || hz > 806000000 || goal < 612500 || goal > 875000 || goal % MT6785_STEP_UV)
		return -ERANGE;

	/* The 26 MHz PLL with 14 fractional bits and /4 or /8 rounds down. */
	rounded = clk_round_rate(pfdev->clock, hz);
	if (rounded < 0)
		return rounded;
	if (!rounded || (unsigned long)rounded > hz || hz - rounded >= 400)
		return -ERANGE;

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
	    sram - gpu > MT6785_MAX_DELTA_UV)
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

	ret = mt6785_track(df, gpu, sram, goal);
	if (ret)
		return ret;

	if (rate < (unsigned long)rounded)
		return mt6785_set_clock(pfdev->clock, hz, rounded);
	return 0;
}
