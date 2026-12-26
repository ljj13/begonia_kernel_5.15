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
#define BEGONIA_BAT_TEMP_ADC_RES	12
/*
 * Vendor MT6785 include/mach/mtk_battery_table.h (BAT_NTC_10): R pull-up
 * 24000 ohm. RBAT_PULL_UP_VOLT_BY_BIF uses the VBIF28 rail, nominal 2800 mV.
 * These functions implement the fixed nominal reference. begonia_power_diag.h
 * adds the passive measured-rail conversion used by battery_diag; that is a
 * vendor ratio conversion, not a claim of per-die factory calibration.
 */
#define BEGONIA_BAT_TEMP_PULLUP_MV	2800
#define BEGONIA_BAT_TEMP_PULLUP_OHM	24000

struct begonia_ntc_point {
	int temp_tenths;	/* degrees Celsius * 10 */
	u32 r_ohm;
};

/*
 * Vendor NTC table for the 10 kOhm battery thermistor (BAT_NTC_10), copied
 * from Fg_Temperature_Table in the vendor 4.14 MT6785
 * drivers/misc/mediatek/include/mt-plat/mt6785/include/mach/mtk_battery_table.h.
 * Resistance is strictly decreasing as temperature rises.
 */
static const struct begonia_ntc_point begonia_bat_ntc_table[] = {
	{ -400, 195652 }, { -350, 148171 }, { -300, 113347 }, { -250, 87559 },
	{ -200, 68237 }, { -150, 53650 }, { -100, 42506 }, { -50, 33892 },
	{ 0, 27219 }, { 50, 22021 }, { 100, 17926 }, { 150, 14674 },
	{ 200, 12081 }, { 250, 10000 }, { 300, 8315 }, { 350, 6948 },
	{ 400, 5834 }, { 450, 4917 }, { 500, 4161 }, { 550, 3535 },
	{ 600, 3014 },
};

#define BEGONIA_BAT_NTC_POINTS (sizeof(begonia_bat_ntc_table) / sizeof(begonia_bat_ntc_table[0]))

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

/* MT6359 PMIC_FG_CURRENT_OUT (0xd8a). Vendor mt6359_gauge.c:856-878
 * subtracts 65535, not 65536, and truncates magnitude to 0.1 mA.
 * Nominal only: no SW_READ_PRE, Rfg adjustment or car_tune calibration.
 */
static inline int begonia_mt6359_counts(u32 raw)
{
	return raw > 32767 ? (int)raw - 65535 : (int)raw;
}

static inline int begonia_mt6359_nominal_ua(u32 raw, int *ua)
{
	int counts;
	u32 magnitude;

	if (!ua || raw > 0xffff)
		return -EINVAL;
	counts = begonia_mt6359_counts(raw);
	magnitude = counts < 0 ? -counts : counts;
	*ua = (int)div_u64((u64)magnitude * 610352, 100000) * 100;
	if (counts < 0)
		*ua = -*ua;
	return 0;
}

/* Successful observations only. Equal words do not prove a stale ADC;
 * neither does a recent read establish the age of the conversion.
 */
static inline s64 begonia_same_since(s64 since, s64 prev, s64 now,
				     u32 old_word, u32 new_word)
{
	if (since <= 0 || prev < since || now < prev || old_word != new_word)
		return now;
	return since;
}

static inline s64 begonia_read_delta(s64 end, s64 start)
{
	return start > 0 && end >= start ? end - start : -1;
}

/* Legacy two's-complement 610 uA API, not for MT6359 CURRENT_OUT. */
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

/*
 * BAT_TEMP AUXADC channel: 12-bit result, resistance ratio 5/2, full scale
 * 1800 mV, same conversion as the vendor mt635x-auxadc driver.
 */
static inline int begonia_bat_temp_adc_raw_to_mv(u32 raw, int *mv)
{
	u64 val;

	if (!mv || raw > 0xfff)
		return -EINVAL;
	val = ((u64)raw * 5ULL * BEGONIA_BAT_ADC_FS_MV) / 2ULL;
	val >>= BEGONIA_BAT_TEMP_ADC_RES;
	if (val > 0x7fffffffULL)
		return -ERANGE;
	*mv = (int)val;
	return 0;
}

/*
 * The vendor board uses a 24 kOhm pull-up to VBIF28 nominal 2.8 V
 * (RBAT_PULL_UP_R with BAT_NTC_10 and RBAT_PULL_UP_VOLT_BY_BIF).
 * Rntc = Rpu * Vadc / (Vpu - Vadc).
 * A reading at or above the supply rail is invalid rather than clamped to a
 * made-up temperature.
 */
static inline int begonia_bat_ntc_mv_to_resistance(int mv, u32 *r_ohm)
{
	u64 r;

	if (!r_ohm || mv <= 0 || mv >= BEGONIA_BAT_TEMP_PULLUP_MV)
		return -ERANGE;
	r = div_u64((u64)BEGONIA_BAT_TEMP_PULLUP_OHM * (u32)mv,
		    (u32)(BEGONIA_BAT_TEMP_PULLUP_MV - mv));
	if (r > 0xffffffffULL)
		return -ERANGE;
	*r_ohm = (u32)r;
	return 0;
}

/* Piecewise-linear interpolation in tenths of a degree Celsius. */
static inline int begonia_bat_ntc_res_to_temp_tenths(u32 r_ohm, int *tenths)
{
	const struct begonia_ntc_point *t = begonia_bat_ntc_table;
	int i;

	if (!tenths)
		return -EINVAL;
	if (r_ohm >= t[0].r_ohm) {
		*tenths = t[0].temp_tenths;
		return 0;
	}
	if (r_ohm <= t[BEGONIA_BAT_NTC_POINTS - 1].r_ohm) {
		*tenths = t[BEGONIA_BAT_NTC_POINTS - 1].temp_tenths;
		return 0;
	}
	for (i = 0; i < (int)BEGONIA_BAT_NTC_POINTS; i++) {
		u32 r1, r2;
		s64 num, den, val;

		if (r_ohm < t[i].r_ohm)
			continue;
		if (i == 0)
			break;
		r1 = t[i - 1].r_ohm;
		r2 = t[i].r_ohm;
		den = (s64)r1 - r2;
		if (!den)
			return -ERANGE;
		num = ((s64)r_ohm - r2) * t[i - 1].temp_tenths +
		      ((s64)r1 - r_ohm) * t[i].temp_tenths;
		val = div_s64(num, den);
		if (val < -400 || val > 600)
			return -ERANGE;
		*tenths = (int)val;
		return 0;
	}
	return -ERANGE;
}

/* Complete raw ADC -> 0.1 degC conversion for the battery thermistor. */
static inline int begonia_bat_temp_adc_raw_to_tenths(u32 raw, int *tenths)
{
	int mv, ret;
	u32 r_ohm;

	ret = begonia_bat_temp_adc_raw_to_mv(raw, &mv);
	if (ret)
		return ret;
	ret = begonia_bat_ntc_mv_to_resistance(mv, &r_ohm);
	if (ret)
		return ret;
	return begonia_bat_ntc_res_to_temp_tenths(r_ohm, tenths);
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
