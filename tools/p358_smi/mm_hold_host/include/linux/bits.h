#ifndef TEST_LINUX_BITS_H
#define TEST_LINUX_BITS_H
#include <errno.h>
#define BIT(nr) (1UL << (nr))
#define GENMASK(h, l) (((~0UL) - (1UL << (l)) + 1) & (~0UL >> (sizeof(unsigned long) * 8 - 1 - (h))))
#endif
