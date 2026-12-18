#ifndef _SHIM_LINUX_PRINTK_H
#define _SHIM_LINUX_PRINTK_H
int shim_pr_info(const char *fmt, ...) __attribute__((format(printf, 1, 2)));
#define pr_info(fmt, ...) shim_pr_info(fmt, ##__VA_ARGS__)
#define pr_warn(fmt, ...) shim_pr_info(fmt, ##__VA_ARGS__)
#endif
