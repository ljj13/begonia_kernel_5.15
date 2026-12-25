#ifndef _WRT_SHIM_SEQ_FILE_H
#define _WRT_SHIM_SEQ_FILE_H
#include <stdarg.h>
#include <stdio.h>
struct seq_file { char *buf; size_t size; size_t len; };
static inline void wrt_seq_add(struct seq_file *m, const char *fmt, ...)
{
	va_list ap; int n;
	if (!m || !m->buf || m->len + 1 >= m->size) return;
	va_start(ap, fmt);
	n = vsnprintf(m->buf + m->len, m->size - m->len, fmt, ap);
	va_end(ap);
	if (n > 0) m->len += ((size_t)n < m->size - m->len) ? (size_t)n : m->size - m->len - 1;
}
#define seq_printf(m, fmt, ...) wrt_seq_add(m, fmt, ##__VA_ARGS__)
#define seq_puts(m, s) wrt_seq_add(m, "%s", s)
extern int (*wrt_proc_callback)(struct seq_file *, void *);
#endif
