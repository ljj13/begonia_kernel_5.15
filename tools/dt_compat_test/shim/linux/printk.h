#ifndef _SHIM_LINUX_PRINTK_H
#define _SHIM_LINUX_PRINTK_H
#include <stdio.h>
extern int shim_verbose;
#define pr_err(fmt, ...) do { if (shim_verbose) printf("ERR  " fmt "\n", ##__VA_ARGS__); } while (0)
#define pr_warn(fmt, ...) do { if (shim_verbose) printf("WARN " fmt "\n", ##__VA_ARGS__); } while (0)
#define pr_info(fmt, ...) do { if (shim_verbose) printf("INFO " fmt "\n", ##__VA_ARGS__); } while (0)
#define no_printk(fmt, ...) do { if (0) printf(fmt, ##__VA_ARGS__); } while (0)
#endif