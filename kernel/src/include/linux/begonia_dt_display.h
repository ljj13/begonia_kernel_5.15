/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_BEGONIA_DT_DISPLAY_H
#define _LINUX_BEGONIA_DT_DISPLAY_H

#include <linux/types.h>

#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
/*
 * Begonia (MT6785) native DRM device-tree compatibility layer.
 *
 * begonia_display_dt_needs_normalize() is a read-only probe used by the
 * early fixup to decide whether an FDT copy is worthwhile.
 * begonia_display_dt_normalize() edits a writable FDT in place (the caller
 * supplies the 32 KiB slack already used by begonia_dt_compat_early_fixup).
 * It only ever adds missing vendor-to-mainline properties/nodes; a node
 * carrying a conflicting value is left byte-for-byte untouched and parked.
 * *changed is set to true only if at least one byte was actually written.
 */
bool begonia_display_dt_needs_normalize(const void *fdt);
int begonia_display_dt_normalize(void *fdt, bool *changed);
#else
static inline bool begonia_display_dt_needs_normalize(const void *fdt)
{
	return false;
}

static inline int begonia_display_dt_normalize(void *fdt, bool *changed)
{
	if (changed)
		*changed = false;
	return 0;
}
#endif

#endif /* _LINUX_BEGONIA_DT_DISPLAY_H */
