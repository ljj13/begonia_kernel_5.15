#ifndef _BOOT_STATE_SHIM_RUNTIME_H
#define _BOOT_STATE_SHIM_RUNTIME_H
#include <stddef.h>

#define SHIM_PRINTK_MAX_LINES	128
#define SHIM_PRINTK_LINE_LEN	512

extern unsigned long long shim_monotonic_ns;
extern unsigned long long shim_ktime_get_calls;
extern unsigned long long shim_ktime_get_calls;
extern unsigned long long shim_ktime_get_calls;
extern unsigned long long shim_ktime_get_calls;
extern unsigned int nr_cpu_ids;
extern unsigned int shim_online_cpus;
extern unsigned long shim_totalram_pages;
extern long shim_avail_pages;

extern unsigned int shim_printk_count;
extern char shim_printk_lines[SHIM_PRINTK_MAX_LINES][SHIM_PRINTK_LINE_LEN];

void shim_printk_reset(void);
void shim_run_initcalls(void);
int shim_proc_read(const char *name, char *buf, size_t size);
unsigned int shim_initcall_count(void);
#endif
