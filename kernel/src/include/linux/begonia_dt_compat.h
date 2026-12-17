/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_BEGONIA_DT_COMPAT_H
#define _LINUX_BEGONIA_DT_COMPAT_H

#ifdef CONFIG_BEGONIA_DT_COMPAT
void begonia_dt_compat_early_fixup(void);
#else
static inline void begonia_dt_compat_early_fixup(void) { }
#endif

#endif /* _LINUX_BEGONIA_DT_COMPAT_H */