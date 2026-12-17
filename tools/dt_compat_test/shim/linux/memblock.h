#ifndef _SHIM_LINUX_MEMBLOCK_H
#define _SHIM_LINUX_MEMBLOCK_H
#include <stddef.h>
void *memblock_alloc(size_t size, size_t align);
void memblock_free_ptr(void *ptr, size_t size);
#endif