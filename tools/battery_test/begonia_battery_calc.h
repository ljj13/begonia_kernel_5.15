/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * begonia_battery_calc.h - pure, host-testable calculations shared verbatim by
 * drivers/power/supply/begonia_battery.c and tools/battery_test/.
 *
 * No kernel APIs are used here so the exact production code can be compiled
 * in user space.  All functions are side-effect free and report invalid input
 * with -EINVAL/-ERANGE/-ENODATA instead of guessing.
 */
#ifndef _BEGONIA_BATTERY_CALC_H
#define _BEGONIA_BATTERY_CALC_H

#include <linux/types.h>
#include <linux/errno.h>
#include <linux/math64.h>

#define BEGONIA_BAT_MAX_PROFILE_ROWS	128
#define BEGONIA_BAT_ADC_FS_MV		1800
#define BEGONIA_BAT_ADC_RES		15
#define BEGONIA_BAT_CUR_LSB_UA		610
#define BEGONIA_BAT_NOMINAL_R_FG	50

struct begonia_bat_profile {
	int rows;
	u32 q[BEGONIA_BAT_MAX_PROFILE_ROWS];	/* 0.1 mAh discharged from full */
	u32 v[BEGONIA_BAT_MAX_PROFILE_ROWS];	/* mV */
};

/* ADC raw (15-bit, ready bit already checked) -> millivolts. */
static inline int begonia_bat_adc_raw_to_mv(u32 raw, int *mv)
{
	u64 val;

	if (!mv || raw > 0x7fff)
		return -EINVAL;
	val = ((u64)raw * 7ULL * BEGONIA_BAT_ADC_FS_MV) / 2ULL;
	val >>= BEGONIA_BAT_ADC_RES;
	if (val < 2000 || val > 5000)
		return -ERANGE;
	*mv = (int)val;
	return 0;
}

/* Signed 16-bit FGADC current register -> microamperes. */
static inline int begonia_bat_cur_raw_to_ua(u32 raw, int *ua)
{
	s16 s;

	if (!ua || raw > 0xffff)
		return -EINVAL;
	s = (s16)(raw & 0xffff);
	*ua = (int)s * BEGONIA_BAT_CUR_LSB_UA;
	return 0;
}

/* Combine CAR_CON0 low and CAR_CON1 high 16-bit halves into one counter. */
static inline int begonia_bat_car_combine(u32 lo, u32 hi, u32 *car)
{
	if (!car || lo > 0xffff || hi > 0xffff)
		return -EINVAL;
	*car = (lo & 0xffff) | ((hi & 0xffff) << 16);
	return 0;
}

/* CAR delta -> uAh: LSB 0.085 uAh * (50 / R_FG), R_FG in 1..50. */
static inline int begonia_bat_car_to_uah(s32 car, u32 r_fg, s64 *uah)
{
	if (!uah || !r_fg || r_fg > BEGONIA_BAT_NOMINAL_R_FG)
		return -EINVAL;
	*uah = div_s64((s64)car * 85 * BEGONIA_BAT_NOMINAL_R_FG,
		       1000 * (s64)r_fg);
	return 0;
}

/* OCV (mV) -> capacity permille (0..1000).  Profile rows are sorted from
 * full (q=0, high V) to empty (q=qmax, low V).  Returns -ENODATA when the
 * profile is unusable. */
static inline int begonia_bat_ocv_permille(const struct begonia_bat_profile *p,
					   int mv, u32 *permille)
{
	u32 qmax, q = 0;
	int i;

	if (!p || !permille || p->rows < 2 || p->rows > BEGONIA_BAT_MAX_PROFILE_ROWS)
		return -EINVAL;
	qmax = p->q[p->rows - 1];
	if (!qmax)
		return -ENODATA;
	if (mv >= (int)p->v[0]) {
		q = 0;
	} else if (mv <= (int)p->v[p->rows - 1]) {
		q = qmax;
	} else {
		bool found = false;

		for (i = 0; i + 1 < p->rows; i++) {
			u32 v0 = p->v[i], v1 = p->v[i + 1];
			u32 q0 = p->q[i], q1 = p->q[i + 1];

			if (v0 <= v1 || q1 < q0)
				continue;
			if (mv <= (int)v0 && mv >= (int)v1) {
				u64 span = (u64)v0 - v1;
				u64 qs = (u64)q1 - q0;

				q = q0 + (u32)div_u64((u64)(v0 - mv) * qs, span);
				found = true;
				break;
			}
		}
		if (!found)
			return -ENODATA;
	}
	*permille = (u32)div_u64((u64)(qmax - q) * 1000ULL, qmax);
	return 0;
}

/* Charge-Counter style estimation anchored at base: permille + delta uAh. */
static inline int begonia_bat_estimate_permille(u32 base_permille, s64 delta_uah,
						s64 full_uah, u32 *out_permille)
{
	s64 val;

	if (!out_permille || full_uah <= 0 || base_permille > 1000)
		return -EINVAL;
	/* delta_uah * 1000 may overflow s64 when delta is extreme. */
	if (delta_uah > (s64)4e15 || delta_uah < (s64)-4e15)
		return -ERANGE;
	val = (s64)base_permille * full_uah + delta_uah * 1000;
	val = div_s64(val, full_uah);
	if (val < 0)
		val = 0;
	if (val > 1000)
		val = 1000;
	*out_permille = (u32)val;
	return 0;
}

static inline int begonia_bat_permille_to_percent(u32 permille, int *percent)
{
	if (!percent || permille > 1000)
		return -EINVAL;
	*percent = (int)(permille / 10);
	return 0;
}

/* Charge counter uAh = estimate uAh (rounded down). */
static inline int begonia_bat_estimate_uah(u32 base_permille, s64 delta_uah,
					   s64 full_uah, s64 *uah)
{
	s64 val;

	if (!uah || full_uah <= 0 || base_permille > 1000)
		return -EINVAL;
	val = div_s64((s64)base_permille * full_uah, 1000) + delta_uah;
	if (val < 0)
		val = 0;
	if (val > full_uah)
		val = full_uah;
	*uah = val;
	return 0;
}

static inline int begonia_bat_status_from_ua(int ua)
{
	if (ua > 20000)
		return 1; /* CHARGING */
	if (ua < -20000)
		return 2; /* DISCHARGING */
	return 3; /* NOT_CHARGING */
}

#endif /* _BEGONIA_BATTERY_CALC_H */
