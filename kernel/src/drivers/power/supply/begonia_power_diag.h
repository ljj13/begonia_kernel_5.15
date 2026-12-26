/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * begonia_power_diag.h - pure, host-testable read-only power diagnostics
 * shared verbatim by begonia_battery.c and tools/power_diag_test/.
 *
 * Only linux/types.h, linux/errno.h and the existing begonia_battery_calc.h
 * are used, so the exact production header runs on host.
 *
 * Sources of the constants (read-only audit, see evidence/p3c28/p3_power/):
 *  - MT6359 AUXADC_ADC11 (0x109e): VBIF channel 11, 12-bit result, ready
 *    bit 15.  Vendor drivers/iio/adc/mt635x-auxadc.c mt6359 table.
 *  - Vendor conversion: ((raw * ratio[0] * 1800) / ratio[1]) >> resolution.
 *    Live DT /mt635x-auxadc/vbif: resistance-ratio = <5 2>.
 *  - No per-die slope/offset for VBIF or BAT_TEMP is consumed by the vendor
 *    4.14 auxadc driver.  CON11 TRIM_CHx_SEL is only dumped; its semantics are
 *    undocumented, so it is never applied here.  "measured" therefore means
 *    the documented vendor conversion of a real hardware reading, not a
 *    factory-calibrated value.  The fixed 2800 mV model is always "nominal".
 *  - Vendor battery_begonia/mtk_battery.c BattVoltToTemp():
 *      TRes = rbat_pull_up_r * Vadc / |vbif28 - Vadc|, divisor forced >= 1.
 *    rbat_pull_up_r = RBAT_PULL_UP_R = 24000 in MT6785 mtk_battery_table.h
 *    (BAT_NTC_10). Its volt_cali argument is IR-drop compensation derived
 *    from battery current and resistance, not PMIC auxadc calibration; it is
 *    not applied here. We reject a divider reading outside VBIF 2500..3000 mV
 *    or Vadc <= 0 / >= VBIF rather than computing an untrusted temperature.
 */
#ifndef _BEGONIA_POWER_DIAG_H
#define _BEGONIA_POWER_DIAG_H

#include <linux/types.h>
#include <linux/errno.h>
#include "begonia_battery_calc.h"

#define BEGONIA_PWR_AUXADC_ADC11_REG	0x109eU	/* VBIF result, ch 11 */
#define BEGONIA_PWR_ADC_RDY_BIT		0x8000U

/* Vendor full scale 1800 mV, default VBIF resistance ratio 5/2, 12-bit. */
#define BEGONIA_VBIF_FS_MV		1800U
#define BEGONIA_VBIF_RATIO_NUM		5U
#define BEGONIA_VBIF_RATIO_DEN		2U
#define BEGONIA_VBIF_RES_BITS		12U
#define BEGONIA_VBIF_RAW_MASK		0x0fffU
#define BEGONIA_VBIF_NOMINAL_MV		2800
#define BEGONIA_VBIF_PLAUSIBLE_MIN_MV	2500
#define BEGONIA_VBIF_PLAUSIBLE_MAX_MV	3000
#define BEGONIA_BAT_NTC_PULLUP_OHM	BEGONIA_BAT_TEMP_PULLUP_OHM /* 24000 */

/*
 * Vendor conversion in microvolts with the vendor integer order:
 *   mv = ((raw * num * 1800) / den) >> 12
 *   uv = ((raw * num * 1800000) / den) >> 12
 * The fractional uV is kept for calibration residual inspection; the
 * reported measured mV is uv / 1000 and matches the vendor mV truncation.
 */
static inline int begonia_vbif_raw_to_uv(u32 raw, u32 num, u32 den, s64 *uv)
{
	u64 val;

	if (!uv || !num || !den || raw > BEGONIA_VBIF_RAW_MASK)
		return -EINVAL;
	/* Cancel 64 from 1800000/4096 before multiplying by a DT u32.
	 * Even 4095 * U32_MAX * 28125 fits in u64, with no rounding loss.
	 */
	val = (u64)raw * num * (BEGONIA_VBIF_FS_MV * 1000ULL / 64);
	*uv = div_u64(val, den) >> (BEGONIA_VBIF_RES_BITS - 6);
	return 0;
}

static inline int begonia_vbif_raw_to_mv(u32 raw, u32 num, u32 den, s32 *mv)
{
	s64 uv = 0;
	int ret;

	if (!mv)
		return -EINVAL;
	ret = begonia_vbif_raw_to_uv(raw, num, den, &uv);
	if (ret)
		return ret;
	uv = div_s64(uv, 1000);
	if (uv > 0x7fffffffLL)
		return -ERANGE;
	*mv = (s32)uv;
	return 0;
}

static inline int begonia_vbif_mv_plausible(s32 mv)
{
	return mv >= BEGONIA_VBIF_PLAUSIBLE_MIN_MV &&
	       mv <= BEGONIA_VBIF_PLAUSIBLE_MAX_MV ? 1 : 0;
}

/*
 * Minimal read-only register callback.  Production wraps regmap_read(); the
 * host test supplies an in-memory register file.  There is deliberately no
 * write member in this interface.
 */
struct begonia_power_io {
	void *ctx;
	int (*read)(void *ctx, u32 reg, u32 *val);
};

struct begonia_vbif_sample {
	u32 word;		/* last successfully read full 16-bit word */
	s64 ms;			/* monotonic ms of last successful read */
	int read_err;		/* errno of last read attempt, 0 ok */
	bool measured_valid;	/* RDY set, conversion ok, plausible */
	int measured_rc;	/* 0 valid, else negative errno for measured */
	s32 measured_mv;	/* vendor conversion of the measured raw code */
	u32 ratio_num, ratio_den;
};

static inline void begonia_vbif_sample_reset(struct begonia_vbif_sample *s,
					     u32 ratio_num, u32 ratio_den)
{
	if (!s)
		return;
	__builtin_memset(s, 0, sizeof(*s));
	s->ratio_num = ratio_num ? ratio_num : BEGONIA_VBIF_RATIO_NUM;
	s->ratio_den = ratio_den ? ratio_den : BEGONIA_VBIF_RATIO_DEN;
	s->measured_rc = -ENODATA;
}

/*
 * One passive read of AUXADC_ADC11.  No conversion request is issued: if
 * the hardware ready bit is clear the raw word is kept for diagnosis and the
 * measured value is UNAVAILABLE (-EAGAIN), never derived from stale bits.
 */
static inline int begonia_vbif_sample_update(struct begonia_vbif_sample *s,
					     const struct begonia_power_io *io,
					     s64 now_ms)
{
	u32 word = 0, raw;
	s32 mv = 0;
	int ret;

	if (!s || !io || !io->read || now_ms < 0)
		return -EINVAL;
	ret = io->read(io->ctx, BEGONIA_PWR_AUXADC_ADC11_REG, &word);
	if (ret) {
		s->read_err = ret;
		s->measured_mv = 0;
		s->measured_valid = false;
		s->measured_rc = ret;
		return ret;
	}
	s->word = word & 0xffffU;
	s->ms = now_ms;
	s->read_err = 0;
	s->measured_valid = false;
	s->measured_mv = 0;
	if (!(s->word & BEGONIA_PWR_ADC_RDY_BIT)) {
		s->measured_rc = -EAGAIN;
		return 0;
	}
	raw = s->word & BEGONIA_VBIF_RAW_MASK;
	ret = begonia_vbif_raw_to_mv(raw, s->ratio_num, s->ratio_den, &mv);
	if (ret) {
		s->measured_rc = ret;
		return 0;
	}
	if (!begonia_vbif_mv_plausible(mv)) {
		s->measured_rc = -ERANGE;
		return 0;
	}
	s->measured_mv = mv;
	s->measured_valid = true;
	s->measured_rc = 0;
	return 0;
}

/*
 * Vendor BattVoltToTemp resistance ratio with a measured VBIF28 rail.
 * Rntc = Rpu * Vadc / (Vbif - Vadc).  Invalid divider readings are rejected,
 * not clamped.  begonia_bat_ntc_mv_to_resistance() (fixed 2800 mV) remains
 * the separate nominal model.
 */
static inline int begonia_ntc_measured_resistance(u32 vadc_mv, u32 vbif_mv,
						   u32 rpu_ohm, u32 *r_ohm)
{
	u64 r;

	if (!r_ohm || !rpu_ohm || !begonia_vbif_mv_plausible((s32)vbif_mv) ||
	    vadc_mv == 0 || vadc_mv >= vbif_mv)
		return -ERANGE;
	r = div_u64((u64)rpu_ohm * vadc_mv, vbif_mv - vadc_mv);
	if (r > 0xffffffffULL)
		return -ERANGE;
	*r_ohm = (u32)r;
	return 0;
}

/*
 * Measured BAT_TEMP: raw 12-bit code (RDY already checked by caller) plus
 * the measured VBIF rail -> resistance and interpolated 0.1 degC.  The
 * calibration source of the temperature is the vendor Fg_Temperature_Table
 * (begonia_bat_ntc_table, mtk_battery_table.h) plus the measured rail.
 */
static inline int begonia_bat_temp_measured_tenths(u32 raw, u32 vbif_mv,
						   u32 rpu_ohm, u32 *r_ohm,
						   int *tenths)
{
	int mv = 0, ret;
	u32 r = 0;

	ret = begonia_bat_temp_adc_raw_to_mv(raw, &mv);
	if (ret)
		return ret;
	ret = begonia_ntc_measured_resistance((u32)mv, vbif_mv, rpu_ohm, &r);
	if (ret)
		return ret;
	if (r_ohm)
		*r_ohm = r;
	return begonia_bat_ntc_res_to_temp_tenths(r, tenths);
}

/* Diagnostic publication must not mistake a clamped endpoint for a
 * measurement. Keep the vendor interpolation helper unchanged for models.
 */
static inline int begonia_ntc_diag_tenths(u32 raw, u32 vbif_mv, u32 *ohm,
					 int *tenths)
{
	u32 r;
	int ret, temp;

	if (!ohm || !tenths)
		return -EINVAL;
	ret = begonia_bat_temp_measured_tenths(raw, vbif_mv,
					      BEGONIA_BAT_NTC_PULLUP_OHM, &r, &temp);
	if (ret)
		return ret;
	if (r > begonia_bat_ntc_table[0].r_ohm ||
	    r < begonia_bat_ntc_table[BEGONIA_BAT_NTC_POINTS - 1].r_ohm)
		return -ERANGE;
	*ohm = r;
	*tenths = temp;
	return 0;
}

/* Sample freshness/validity classification (pure state machine). */
enum begonia_sample_state {
	BEGONIA_SAMPLE_ABSENT = 0,
	BEGONIA_SAMPLE_VALID,
	BEGONIA_SAMPLE_STALE,
	BEGONIA_SAMPLE_INVALID,
};

static inline const char *begonia_sample_state_name(enum begonia_sample_state st)
{
	switch (st) {
	case BEGONIA_SAMPLE_VALID:
		return "VALID";
	case BEGONIA_SAMPLE_STALE:
		return "STALE";
	case BEGONIA_SAMPLE_INVALID:
		return "INVALID";
	case BEGONIA_SAMPLE_ABSENT:
	default:
		return "ABSENT";
	}
}

/* Age since the sample timestamp; never negative. */
static inline int begonia_sample_age_ms(s64 now_ms, s64 sample_ms, s64 *age_ms)
{
	if (!age_ms)
		return -EINVAL;
	*age_ms = -1;
	if (sample_ms <= 0)
		return -ENODATA;
	if (now_ms < sample_ms)
		return -EINVAL;
	*age_ms = now_ms - sample_ms;
	return 0;
}

/*
 * ready=false (RDY clear or last read failed) makes any previously seen
 * sample INVALID even if it is young.  A timestamp moving backwards is
 * INVALID.  Age beyond max_age is STALE.  No sample is ABSENT.
 */
static inline enum begonia_sample_state
begonia_sample_state(s64 now_ms, s64 sample_ms, bool ready, s64 max_age_ms)
{
	s64 age = 0;

	if (sample_ms <= 0)
		return BEGONIA_SAMPLE_ABSENT;
	if (!ready || max_age_ms <= 0 || now_ms < sample_ms)
		return BEGONIA_SAMPLE_INVALID;
	age = now_ms - sample_ms;
	if (age > max_age_ms)
		return BEGONIA_SAMPLE_STALE;
	return BEGONIA_SAMPLE_VALID;
}

#endif /* _BEGONIA_POWER_DIAG_H */
