/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_DVFS_H
#define BEGONIA_DVFS_H

/* MT6785 uses the mt8186 limits in mt6785-linux 91d9e26ce3f7.
 * Exclude saturated high bins: enforce full 100 mV margin at every step.
 */
struct b43_io {
	void *ctx;
	int (*read)(void *ctx, bool sram);
	int (*write)(void *ctx, bool sram, int uv);
};

static inline bool b43_valid(int v, int s)
{
	return v >= 600000 && v <= 1018750 && s >= 850000 && s <= 1118750 &&
	       !(v % 6250) && !(s % 6250) && s - v >= 100000 && s - v <= 250000;
}

/* Read both selectors after every step, including ambiguous bus failures.
 * A bounded walk also permits retry from a legal intermediate state.
 */
static inline int b43_track(struct b43_io *io, int goal, int target_sram)
{
	int v, s, next, rc, i;
	bool ram;

	if (!b43_valid(goal, target_sram))
		return -ERANGE;
	v = io->read(io->ctx, false);
	s = io->read(io->ctx, true);
	for (i = 0; i < 12; i++) {
		int prev_v = v, prev_s = s;

		if (!b43_valid(v, s))
			return -EIO;
		if (v == goal && s == target_sram)
			return 0;
		if (v < goal && s - v > 100000) {
			ram = false;
			next = goal < s - 100000 ? goal : s - 100000;
		} else if (v > goal && s - v < 250000) {
			ram = false;
			next = goal > s - 250000 ? goal : s - 250000;
		} else {
			ram = true;
			next = target_sram;
			if (next > v + 250000)
				next = v + 250000;
			if (next < v + 100000)
				next = v + 100000;
		}
		rc = io->write(io->ctx, ram, next);
		v = io->read(io->ctx, false);
		s = io->read(io->ctx, true);
		if (rc)
			return rc;
		/* An unrequested change on the other rail invalidates this step. */
		if (v != (ram ? prev_v : next) || s != (ram ? next : prev_s))
			return -EIO;
	}
	return -ETIMEDOUT;
}
#endif
