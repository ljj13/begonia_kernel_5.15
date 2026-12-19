#ifndef _SHIM_LINUX_STRING_H
#define _SHIM_LINUX_STRING_H
#include <string.h>
#include <stddef.h>
#include <linux/types.h>

#ifndef strscpy
static inline ssize_t strscpy(char *dest, const char *src, size_t count)
{
	size_t len;
	if (count == 0)
		return -2;
	len = strnlen(src, count);
	if (len < count) {
		memcpy(dest, src, len + 1);
		return (ssize_t)len;
	}
	memcpy(dest, src, count - 1);
	dest[count - 1] = '\0';
	return -2;
}
#endif
#endif
