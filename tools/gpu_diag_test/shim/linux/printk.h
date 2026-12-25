#ifndef _GDT_SHIM_PRINTK_H
#define _GDT_SHIM_PRINTK_H
#include <stdio.h>
#include <stdarg.h>
extern char gdt_log[65536];
extern size_t gdt_log_len;
static inline void gdt_log_add(const char *fmt, ...)
{
	va_list ap; int n;
	if (gdt_log_len >= sizeof(gdt_log) - 1) return;
	va_start(ap, fmt);
	n = vsnprintf(gdt_log + gdt_log_len, sizeof(gdt_log) - gdt_log_len, fmt, ap);
	va_end(ap);
	if (n > 0) gdt_log_len = (gdt_log_len + (size_t)n < sizeof(gdt_log)) ? gdt_log_len + (size_t)n : sizeof(gdt_log) - 1;
}
#define pr_err(fmt, ...) gdt_log_add("ERR " fmt, ##__VA_ARGS__)
#endif
