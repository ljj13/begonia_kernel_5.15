/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_KP_H
#define BEGONIA_KP_H

static inline int bkp_validate(const unsigned int *map, unsigned int count,
			       unsigned int debounce, unsigned int ext)
{
	unsigned int i;

	if (!map || count != 72 || debounce != 0x400 || ext ||
	    map[0] != KEY_VOLUMEUP || map[1] != KEY_VOLUMEDOWN)
		return -EINVAL;
	for (i = 2; i < count; i++)
		if (map[i])
			return -EINVAL;
	return 0;
}

/* Active-low MEM1. No matrix scan code owns the PMIC power button. */
static inline unsigned int bkp_changes(unsigned int *held, unsigned int mem)
{
	unsigned int now = ~mem & 3;
	unsigned int changed = *held ^ now;

	*held = now;
	return changed;
}
#endif
