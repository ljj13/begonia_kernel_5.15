#ifndef _RDT_SHIM_PRINTK_H
#define _RDT_SHIM_PRINTK_H
#include <stdio.h>
#include <stdarg.h>
extern char rdt_log[65536];
extern size_t rdt_log_len;
static inline void rdt_log_add(const char *fmt, ...)
{
	va_list ap;
	int n;
	if (rdt_log_len >= sizeof(rdt_log) - 1)
		return;
	va_start(ap, fmt);
	n = vsnprintf(rdt_log + rdt_log_len, sizeof(rdt_log) - rdt_log_len, fmt, ap);
	va_end(ap);
	if (n > 0)
		rdt_log_len = (rdt_log_len + (size_t)n < sizeof(rdt_log)) ? rdt_log_len + (size_t)n : sizeof(rdt_log) - 1;
}
#define pr_info(fmt, ...) rdt_log_add(fmt, ##__VA_ARGS__)
#define IS_ENABLED(cfg) (cfg)
#define READ_ONCE(x) (x)
#endif

#define pr_warn(fmt, ...) rdt_log_add(fmt, ##__VA_ARGS__)
