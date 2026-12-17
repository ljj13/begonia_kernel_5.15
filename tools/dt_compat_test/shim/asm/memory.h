#ifndef _SHIM_ASM_MEMORY_H
#define _SHIM_ASM_MEMORY_H
void *shim_va(unsigned long long pa);
#define __va(x) shim_va((unsigned long long)(x))
#endif
