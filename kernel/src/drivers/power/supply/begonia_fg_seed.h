/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_FG_SEED_H
#define BEGONIA_FG_SEED_H
/* LK atag,fg_swocv_v is decimal in 0.1 mV, often not NUL terminated.
 * Do not interpret boot_voltage (loaded mV) as an OCV. */
static int bfg_lk_uv(const unsigned char *p, int len, unsigned int *uv)
{
	unsigned int v = 0;
	int i;

	if (!p || !uv)
		return -ENODATA;
	if (len != 5 && !(len == 6 && !p[5]))
		return -EINVAL;
	for (i = 0; i < 5; i++) {
		if (p[i] < '0' || p[i] > '9')
			return -EINVAL;
		v = v * 10 + p[i] - '0';
	}
	if (v <= 30000 || v > 50000)
		return -ERANGE;
	*uv = v * 100;
	return 0;
}

/* No extrapolation. Retain the 100 uV LK precision through interpolation.
 * Profile q is 0.1 mAh discharged, starting at 0. */
static int bfg_ocv_uah(const struct begonia_bat_profile *p, u32 uv, u32 *uah)
{
	u32 hi, lo, dq, full;
	int i;

	if (!p || !uah || p->rows < 2 || p->rows > BEGONIA_BAT_MAX_PROFILE_ROWS || p->q[0])
		return -EINVAL;
	for (i = 0; i < p->rows; i++) {
		if (p->v[i] < 2000 || p->v[i] > 5000 || p->q[i] > 200000 ||
		    (i && (p->v[i] >= p->v[i - 1] || p->q[i] <= p->q[i - 1])))
			return -EINVAL;
	}
	full = p->q[p->rows - 1] * 100;
	for (i = 1; i < p->rows; i++) {
		hi = p->v[i - 1] * 1000;
		lo = p->v[i] * 1000;
		if (uv < lo || uv > hi)
			continue;
		dq = (p->q[i] - p->q[i - 1]) * 100;
		*uah = full - p->q[i - 1] * 100 -
			div_u64((u64)dq * (hi - uv), hi - lo);
		return 0;
	}
	return -ERANGE;
}
#endif
