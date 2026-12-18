#ifndef _SHIM_LINUX_MM_H
#define _SHIM_LINUX_MM_H
#define PAGE_SIZE 4096UL
static inline unsigned long totalram_pages(void)
{
	extern unsigned long shim_totalram_pages;

	return shim_totalram_pages;
}

static inline long si_mem_available(void)
{
	extern long shim_avail_pages;

	return shim_avail_pages;
}
#endif
