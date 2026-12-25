#ifndef _GDT_SHIM_STRING_H
#define _GDT_SHIM_STRING_H
#include <string.h>
#include <stddef.h>
static inline size_t strscpy(char *dst, const char *src, size_t n)
{
	size_t i = 0;
	if (!n) return 0;
	while (src[i] && i < n - 1) { dst[i] = src[i]; i++; }
	dst[i] = 0;
	return i;
}
#endif
