/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_BEGONIA_DT_COMPAT_H
#define _LINUX_BEGONIA_DT_COMPAT_H

#include <linux/types.h>

#ifdef CONFIG_BEGONIA_DT_COMPAT
/*
 * Begonia bring-up diagnostics verbosity:
 *   0 = normal kernel log only (no custom diagnostics)
 *   1 = key boot milestones and failures
 *   2 = full UFS/UART/PMIC diagnostics (default)
 *   3 = level 2 plus initcall_debug
 */
extern int begonia_diag_level;
void begonia_dt_compat_early_fixup(void);
void begonia_early_marker(const char *fmt, ...);

/* Repeated deferral counters, reported once by the stage summary. */
extern unsigned int begonia_diag_uart_defer_count;
extern unsigned int begonia_diag_supplier_dormant_count;

static inline bool begonia_diag_enabled(int level)
{
	return begonia_diag_level >= level;
}

#define begonia_dev_diag(level, dev, fmt, ...)				\
	do {								\
		if (begonia_diag_level >= (level))			\
			dev_info(dev, fmt, ##__VA_ARGS__);		\
	} while (0)

#define begonia_diag(level, fmt, ...)					\
	do {								\
		if (begonia_diag_level >= (level))			\
			pr_err(fmt, ##__VA_ARGS__);			\
	} while (0)
#else
static inline void begonia_dt_compat_early_fixup(void) { }
static inline void begonia_early_marker(const char *fmt, ...) { }
static inline bool begonia_diag_enabled(int level) { return false; }
#define begonia_dev_diag(level, dev, fmt, ...)				\
	do { no_printk(fmt, ##__VA_ARGS__); } while (0)
#define begonia_diag(level, fmt, ...)					\
	do { no_printk(fmt, ##__VA_ARGS__); } while (0)
#endif

#endif /* _LINUX_BEGONIA_DT_COMPAT_H */
