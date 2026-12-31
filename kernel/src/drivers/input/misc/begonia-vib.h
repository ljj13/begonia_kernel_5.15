/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_VIB_H
#define BEGONIA_VIB_H
#define BV_UV 2800000
#define BV_MS 25
struct bv_state {
	bool on, voted, fault;
};

/* Never drop the voltage constraint while disable is unconfirmed. */
static int bv_stop(struct bv_state *s, struct regulator *r)
{
	int ret;

	if (s->on) {
		ret = regulator_disable(r);
		if (ret)
			goto fail;
		s->on = false;
	}
	if (s->voted) {
		/* The consumer enable count and the PMIC RG enable bit are
		 * different evidence. A failed enable can also leave RG set.
		 * Never issue another disable after losing the enable vote.
		 */
		ret = regulator_is_enabled(r);
		if (ret) {
			if (ret > 0)
				ret = -EBUSY;
			goto fail;
		}
		ret = regulator_set_voltage(r, 0, INT_MAX);
		if (ret)
			goto fail;
		s->voted = false;
	}
	return 0;
fail:
	s->fault = true;
	return ret;
}

static int bv_start(struct bv_state *s, struct regulator *r)
{
	int ret, cleanup;

	if (s->fault || s->on || s->voted)
		return -EBUSY;
	ret = regulator_is_enabled(r);
	if (ret)
		return ret < 0 ? ret : -EBUSY;
	ret = regulator_set_voltage(r, BV_UV, BV_UV);
	if (ret)
		return ret;
	s->voted = true;
	ret = regulator_get_voltage(r);
	if (ret != BV_UV) {
		ret = ret < 0 ? ret : -ERANGE;
		goto unwind;
	}
	ret = regulator_enable(r);
	if (ret)
		goto unwind;
	s->on = true;
	ret = regulator_is_enabled(r);
	if (ret > 0)
		return 0;
	if (!ret)
		ret = -EIO;
unwind:
	s->fault = true;
	cleanup = bv_stop(s, r);
	return cleanup ?: ret;
}
#endif
