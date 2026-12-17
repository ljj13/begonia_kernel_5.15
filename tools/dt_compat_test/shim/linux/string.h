#ifndef _SHIM_LINUX_STRING_H
#define _SHIM_LINUX_STRING_H
#include <string.h>
#include <sys/types.h>
#include <stddef.h>
static inline ssize_t strscpy(char *dest, const char *src, size_t count)
{
	size_t len;
	if (count == 0)
		return -1;
	len = strnlen(src, count - 1);
	memcpy(dest, src, len);
	dest[len] = 0;
	return (ssize_t)len;
}
#endif