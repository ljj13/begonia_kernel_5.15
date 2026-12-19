#include <stdio.h>
#include <stdarg.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include "shim_runtime.h"

unsigned long long shim_monotonic_ns = 1000000000ULL;
/* Counts every ktime_get() call made through the shim (early-time tests). */
unsigned long long shim_ktime_get_calls;
/* Counts every ktime_get() call made through the shim (early-time tests). */
unsigned long long shim_ktime_get_calls;
/* Counts every ktime_get() call made through the shim (early-time tests). */
unsigned long long shim_ktime_get_calls;
/* Counts every ktime_get() call made through the shim (early-time tests). */
unsigned long long shim_ktime_get_calls;
unsigned int nr_cpu_ids = 8;
unsigned int shim_online_cpus = 8;
unsigned long shim_totalram_pages = 1000000UL;
long shim_avail_pages = 500000L;

unsigned int shim_printk_count;
char shim_printk_lines[SHIM_PRINTK_MAX_LINES][SHIM_PRINTK_LINE_LEN];

static int (*shim_initcall_fns[32])(void);
static unsigned int shim_initcall_fns_count;
static int shim_initcalls_ran;

static struct proc_dir_entry shim_proc_entries[8];
static unsigned int shim_proc_entry_count;

void shim_register_initcall(int (*fn)(void))
{
	if (shim_initcall_fns_count < 32)
		shim_initcall_fns[shim_initcall_fns_count++] = fn;
}

unsigned int shim_initcall_count(void)
{
	return shim_initcall_fns_count;
}

void shim_run_initcalls(void)
{
	unsigned int i;

	if (shim_initcalls_ran)
		return;
	shim_initcalls_ran = 1;
	for (i = 0; i < shim_initcall_fns_count; i++)
		shim_initcall_fns[i]();
}

void shim_printk_reset(void)
{
	shim_printk_count = 0;
	memset(shim_printk_lines, 0, sizeof(shim_printk_lines));
}

int shim_pr_info(const char *fmt, ...)
{
	va_list args;
	int n;
	char line[SHIM_PRINTK_LINE_LEN];

	va_start(args, fmt);
	n = vsnprintf(line, sizeof(line), fmt, args);
	va_end(args);
	if (n < 0)
		return n;
	if (shim_printk_count >= SHIM_PRINTK_MAX_LINES)
		return n;
	if ((size_t)n >= sizeof(line))
		n = (int)sizeof(line) - 1;
	if (n > 0 && line[n - 1] == '\n')
		line[n - 1] = '\0';
	memcpy(shim_printk_lines[shim_printk_count], line, strlen(line) + 1);
	shim_printk_count++;
	return n;
}

void seq_puts(struct seq_file *m, const char *s)
{
	size_t remaining;
	size_t len;

	if (!m || !m->buf || !m->size || !s || m->count >= m->size)
		return;
	remaining = m->size - m->count;
	len = strlen(s);
	if (len >= remaining)
		len = remaining - 1;
	memcpy(m->buf + m->count, s, len);
	m->count += len;
	m->buf[m->count] = '\0';
}

void seq_printf(struct seq_file *m, const char *fmt, ...)
{
	va_list args;
	size_t remaining;
	int n;

	if (!m || !m->buf || !m->size || m->count >= m->size)
		return;
	remaining = m->size - m->count;
	va_start(args, fmt);
	n = vsnprintf(m->buf + m->count, remaining, fmt, args);
	va_end(args);
	if (n < 0)
		return;
	if ((size_t)n >= remaining)
		m->count = m->size - 1;
	else
		m->count += (size_t)n;
}

struct proc_dir_entry *proc_create_single(const char *name, umode_t mode,
					  struct proc_dir_entry *parent,
					  int (*show)(struct seq_file *, void *))
{
	struct proc_dir_entry *entry;

	(void)mode;
	(void)parent;
	if (!name || !show || shim_proc_entry_count >= 8)
		return NULL;
	entry = &shim_proc_entries[shim_proc_entry_count++];
	entry->name = name;
	entry->show = show;
	return entry;
}

int shim_proc_read(const char *name, char *buf, size_t size)
{
	unsigned int i;
	struct seq_file m;

	if (!name || !buf || !size)
		return -1;
	for (i = 0; i < shim_proc_entry_count; i++) {
		if (strcmp(shim_proc_entries[i].name, name))
			continue;
		buf[0] = '\0';
		m.buf = buf;
		m.size = size;
		m.count = 0;
		shim_proc_entries[i].show(&m, NULL);
		return (int)m.count;
	}
	return -1;
}
