#ifndef _SHIM_LINUX_INIT_H
#define _SHIM_LINUX_INIT_H
#define __init
#define __exit
extern void shim_register_initcall(int (*fn)(void));
/*
 * Host initcall registration: the constructor runs before main() and records
 * the function; the test calls shim_run_initcalls() at the desired point.
 */
#define late_initcall(fn)						\
	static void __attribute__((constructor)) __shim_reg_##fn(void)	\
	{								\
		shim_register_initcall(fn);				\
	}
#define module_init(fn) late_initcall(fn)
#endif
