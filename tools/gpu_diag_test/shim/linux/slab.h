#ifndef _GDT_SHIM_SLAB_H
#define _GDT_SHIM_SLAB_H
#include <stdlib.h>
#include <stddef.h>
#define GFP_KERNEL 0
static inline void *kzalloc(size_t n, int f) { (void)f; return calloc(1, n); }
static inline void kfree(void *p) { free(p); }
#endif
