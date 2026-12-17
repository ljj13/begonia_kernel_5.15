#ifndef _SHIM_LINUX_IO_H
#define _SHIM_LINUX_IO_H
#include <linux/types.h>

void *early_memremap(u64 phys_addr, unsigned long size);
void early_memunmap(void *addr, unsigned long size);

#endif
