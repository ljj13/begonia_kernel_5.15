#ifndef _SHIM_LINUX_STRING_H
#define _SHIM_LINUX_STRING_H
#include <string.h>
#include <stdio.h>
static inline int strscpy(char *d, const char *s, size_t n) { snprintf(d, n, "%s", s); return (int)strlen(d); }
#endif
