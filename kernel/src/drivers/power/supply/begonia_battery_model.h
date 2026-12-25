/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Host-testable freshness/anchoring state for the read-only Begonia gauge.
 * It never talks to hardware.  A snapshot is provisional: no calibrated
 * OCV/temperature/profile or production CAR seed is available in GKI 5.15.
 */
#ifndef _BEGONIA_BATTERY_MODEL_H
#define _BEGONIA_BATTERY_MODEL_H
#include <linux/types.h>
#include <linux/errno.h>
#include "begonia_battery_calc.h"

#define BEGONIA_BAT_SAMPLE_MAX_AGE_MS	30000LL
#define BEGONIA_BAT_CAR_GAP_MS		10000LL
#define BEGONIA_BAT_ANCHOR_TTL_MS	300000LL
#define BEGONIA_BAT_RELAX_CURRENT_UA	20000

struct begonia_bat_model {
	bool have_car;
	bool anchored;
	bool continuity;
	bool invalid;
	bool calibrated;
	u32 last_car, base_car, base_permille;
	s64 last_ms, anchor_ms, delta_uah;
};

static inline void begonia_bat_model_reset(struct begonia_bat_model *m)
{
	if (m)
		__builtin_memset(m, 0, sizeof(*m));
}

/* Anchor only a relaxed, short-lived diagnostic reference. Not calibrated. */
static inline int begonia_bat_model_anchor(struct begonia_bat_model *m,
					   u32 permille, u32 car, int ua,
					   s64 now_ms, u32 r_fg, s64 full_uah)
{
	if (!m || permille > 1000 || now_ms < 0 || full_uah <= 0 ||
	    r_fg == 0 || r_fg > BEGONIA_BAT_NOMINAL_R_FG)
		return -EINVAL;
	m->have_car = true;
	m->last_car = car;
	m->last_ms = now_ms;
	m->delta_uah = 0;
	m->anchored = false;
	m->continuity = false;
	m->invalid = false;
	m->calibrated = false;
	if (ua < -BEGONIA_BAT_RELAX_CURRENT_UA || ua > BEGONIA_BAT_RELAX_CURRENT_UA)
		return -EAGAIN;
	m->base_permille = permille;
	m->base_car = car;
	m->anchor_ms = now_ms;
	m->anchored = true;
	m->continuity = true;
	return 0;
}

/*
 * Observe a stable CAR sample. Timestamps must advance; gaps break the
 * continuity chain. A fresh anchor must be taken after any break.  CAR is a
 * wrapping 32-bit counter, so only its signed difference is meaningful.
 */
static inline int begonia_bat_model_observe(struct begonia_bat_model *m,
					    u32 car, s64 now_ms,
					    u32 r_fg, s64 full_uah,
					    s64 max_gap_ms)
{
	s32 dcar;
	s64 duah;
	int ret;

	if (!m || now_ms < 0 || max_gap_ms <= 0)
		return -EINVAL;
	if (m->have_car) {
		if (now_ms <= m->last_ms) {
			m->invalid = true;
			m->continuity = false;
			return -EINVAL;
		}
		if (now_ms - m->last_ms > max_gap_ms) {
			m->invalid = true;
			m->continuity = false;
		}
	}
	m->have_car = true;
	m->last_car = car;
	m->last_ms = now_ms;
	if (!m->anchored)
		return -ENODATA;
	if (!m->continuity || m->invalid)
		return -ENODATA;
	if (now_ms - m->anchor_ms > BEGONIA_BAT_ANCHOR_TTL_MS) {
		m->invalid = true;
		m->continuity = false;
		return -ETIMEDOUT;
	}
	dcar = (s32)(car - m->base_car);
	ret = begonia_bat_car_to_uah(dcar, r_fg, &duah);
	if (ret)
		return ret;
	/* More coulombs than the whole design capacity since the anchor is not
	 * a plausible uninterrupted delta: reject a discontinuity, not clamp. */
	if (duah > full_uah || duah < -full_uah) {
		m->invalid = true;
		m->continuity = false;
		return -ERANGE;
	}
	m->delta_uah = duah;
	return 0;
}

/* Current reading is valid for STATUS only; sign follows MT6359 vendor gauge. */
static inline int begonia_bat_model_set_current(struct begonia_bat_model *m,
						 int ua, s64 now_ms)
{
	if (!m || now_ms < 0)
		return -EINVAL;
	/* A current anomaly never fabricates a corrected capacity. */
	if (ua == (-2147483647 - 1))
		m->invalid = true;
	return 0;
}

/* Both estimates are independent diagnostic quantities, never summed. */
static inline int begonia_bat_model_eval(struct begonia_bat_model *m,
					 s64 now_ms, u32 ocv_permille,
					 s64 full_uah, u32 *ocv_out,
					 u32 *coulomb_permille,
					 s64 *remaining_uah)
{
	int ret;
	u32 pm;
	s64 uah;

	if (!m || !ocv_out || !coulomb_permille || !remaining_uah ||
	    ocv_permille > 1000 || full_uah <= 0 || now_ms < 0)
		return -EINVAL;
	*ocv_out = ocv_permille;	/* provisional raw-voltage estimate only */
	*coulomb_permille = 0;
	*remaining_uah = 0;
	if (!m->anchored || !m->continuity || m->invalid || m->calibrated)
		return -ENODATA;
	if (now_ms < m->anchor_ms || now_ms > m->last_ms ||
	    now_ms - m->anchor_ms > BEGONIA_BAT_ANCHOR_TTL_MS ||
	    now_ms - m->last_ms > BEGONIA_BAT_SAMPLE_MAX_AGE_MS)
		return -ESTALE;
	ret = begonia_bat_estimate_permille(m->base_permille, m->delta_uah,
					      full_uah, &pm);
	if (ret)
		return ret;
	ret = begonia_bat_estimate_uah(m->base_permille, m->delta_uah,
				       full_uah, &uah);
	if (ret)
		return ret;
	*coulomb_permille = pm;
	*remaining_uah = uah;
	return 0;
}

#endif
