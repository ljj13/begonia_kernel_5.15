#ifndef _SHIM_LINUX_INIT_H
#define _SHIM_LINUX_INIT_H
#define __init
#define __initdata
#define __exit
#include <stdbool.h>
extern bool initcall_debug;
struct shim_early_param {
	const char *str;
	int (*setup_func)(char *);
};
#define early_param(str, fn) \
	static struct shim_early_param __shim_early_##fn __attribute__((used)) = { str, fn }
#endif