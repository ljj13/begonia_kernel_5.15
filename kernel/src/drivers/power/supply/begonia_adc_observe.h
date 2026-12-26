/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _BEGONIA_ADC_OBSERVE_H
#define _BEGONIA_ADC_OBSERVE_H
#include <linux/types.h>
#include <linux/errno.h>

/* Selector numbers are MT635x DT ids, not physical ADC numbers.
 * Stock mt635x-auxadc.c:178-193 and mt6359/registers.h:704,712.
 */
#define BEGONIA_MON_TEMP 3
#define BEGONIA_MON_VBIF 14
#define BEGONIA_MON_MAX_GAP_MS 30000

struct begonia_mon_track {
	s64 last_ms, since_ms;
	u32 valid, not_ready, errors, changes, repeats;
	int last_rc, last_code;
};

struct begonia_mon_reader {
	void *ctx;
	int (*read)(void *ctx, u32 reg, u32 *word);
};

static inline int begonia_mon_index(u32 id)
{
	if (id == BEGONIA_MON_TEMP)
		return 0;
	if (id == BEGONIA_MON_VBIF)
		return 1;
	return -EINVAL;
}

static inline void begonia_mon_increment(u32 *n)
{
	if (*n != ~0U)
		++*n;
}

/* No held sample is ever returned. Time is successful read start time,
 * never ADC conversion time. Count consecutive equal observations only.
 */
static inline int begonia_mon_observe(const struct begonia_mon_reader *io,
				      struct begonia_mon_track *track,
				      u32 id, s64 now, int *val)
{
	u32 word = 0;
	int code, rc;

	if (!io || !io->read || !track || now < 0 || !val || begonia_mon_index(id) < 0)
		return -EINVAL;
	rc = io->read(io->ctx, id == BEGONIA_MON_TEMP ? 0x108eU : 0x109eU, &word);
	if (rc || word > 0xffffU) {
		begonia_mon_increment(&track->errors);
		track->last_rc = rc < 0 ? rc : -EIO;
	} else if (!(word & 0x8000U)) {
		begonia_mon_increment(&track->not_ready);
		track->last_rc = -EAGAIN;
	} else {
		code = word & 0x0fffU;
		if (!track->valid || track->last_rc || now < track->last_ms ||
		    now - track->last_ms > BEGONIA_MON_MAX_GAP_MS) {
			track->since_ms = now;
			track->repeats = 0;
		} else if (track->last_code != code) {
			begonia_mon_increment(&track->changes);
			track->since_ms = now;
			track->repeats = 0;
		} else {
			begonia_mon_increment(&track->repeats);
		}
		begonia_mon_increment(&track->valid);
		track->last_ms = now;
		track->last_code = code;
		track->last_rc = 0;
		*val = code;
		return 0;
	}
	track->repeats = 0;
	return track->last_rc;
}
#endif
