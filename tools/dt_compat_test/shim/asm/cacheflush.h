#ifndef _SHIM_ASM_CACHEFLUSH_H
#define _SHIM_ASM_CACHEFLUSH_H
static inline void dcache_clean_poc(unsigned long start, unsigned long end)
{
	(void)start;
	(void)end;
}
#endif
