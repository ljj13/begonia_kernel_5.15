/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_FG_TRACK_H
#define BEGONIA_FG_TRACK_H
/* MT6359 CAR: nominal 85 nAh/tick. Envelope is in raw counter units:
 * a board must include calibration margin and maximum update burst.
 * Never use a single instantaneous current to bound an entire interval.
 */
struct bfg_track {
	u64 start_ms, end_ms;
	u32 car, max_ua, burst, gap_ms;
#ifdef CONFIG_BEGONIA_E81_CALIBRATED
	u32 pah_per_tick;
	s64 delta_pah;
#else
	s64 delta_nah;
#endif
};

static int bfg_track_limits(const struct bfg_track *t)
{
#ifdef CONFIG_BEGONIA_E81_CALIBRATED
	/* Even 20 A for one hour at 40 nAh is below half wrap. */
	if (t->pah_per_tick < 40000 || t->pah_per_tick > 170000)
		return -ERANGE;
#endif
	/* At most 20 A x 1 h = 235294118 ticks, well below half wrap. */
	if (!t->max_ua || t->max_ua > 20000000 ||
	    !t->gap_ms || t->gap_ms > 3600000 || t->burst > 65535)
		return -ERANGE;
	return 0;
}

static int bfg_track_sample(struct bfg_track *t, u32 car, u64 start,
			    u64 end, u32 full_uah)
{
	s64 ticks = (s32)(car - t->car);
	s64 next, limit = (s64)full_uah * 1000;
	u64 magnitude = ticks < 0 ? -ticks : ticks;
	u64 dt;

	if (bfg_track_limits(t) || !full_uah)
		return -EINVAL;
	if (t->start_ms > t->end_ms || t->end_ms > start || start > end ||
	    end - t->start_ms > t->gap_ms)
		return -ESTALE;
	/* Each endpoint is bracketed around the entire latch transaction.
	 * Add one millisecond to cover the floor of both timestamps.
	 * uA * ms = 3600 nAh; allow one quantization tick per interval.
	 */
	dt = end - t->start_ms + 1;
#ifdef CONFIG_BEGONIA_E81_CALIBRATED
	/* Max numerator 7.21e16, divisor fits u32. Retain fractional nAh. */
	limit *= 1000;
	if (magnitude > div_u64(dt * t->max_ua * 1000, 3600 * t->pah_per_tick) +
	    1 + t->burst || t->delta_pah < -limit || t->delta_pah > limit)
		return -ERANGE;
	next = t->delta_pah + ticks * t->pah_per_tick;
	if (next < -limit || next > limit)
		return -ERANGE;
	t->delta_pah = next;
#else
	if (magnitude > div_u64(dt * t->max_ua, 3600 * 85) + 1 + t->burst)
		return -ERANGE;
	if (t->delta_nah < -limit || t->delta_nah > limit)
		return -ERANGE;
	next = t->delta_nah + ticks * 85;
	if (next < -limit || next > limit)
		return -ERANGE;
	t->delta_nah = next;
#endif
	t->car = car;
	t->start_ms = start;
	t->end_ms = end;
	return 0;
}
#endif
