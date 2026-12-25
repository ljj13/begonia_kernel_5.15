#ifndef _WRT_SHIM_SLAB_H
#define _WRT_SHIM_SLAB_H
#include <stdlib.h>
#define GFP_KERNEL 0
static inline void *kmalloc(size_t n, int flags) { (void)flags; return malloc(n); }
static inline void kfree(void *p) { free(p); }
#endif
