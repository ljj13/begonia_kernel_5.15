#ifndef _SHIM_LINUX_COMPILER_H
#define _SHIM_LINUX_COMPILER_H

/*
 * Minimal host shim: the kernel's <linux/compiler.h> pulls in asm/rwonce.h and
 * friends.  begonia_boot_state.c only needs release/acquire semantics for the
 * timekeeping-ready flag, implemented with compiler atomics on the host.
 */
#define smp_store_release(p, v) \
	__atomic_store_n((p), (v), __ATOMIC_RELEASE)
#define smp_load_acquire(p) \
	__atomic_load_n((p), __ATOMIC_ACQUIRE)
#define READ_ONCE(x) \
	__atomic_load_n(&(x), __ATOMIC_RELAXED)
#define WRITE_ONCE(x, v) \
	__atomic_store_n(&(x), (v), __ATOMIC_RELAXED)

#endif
