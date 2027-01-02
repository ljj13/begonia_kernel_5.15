#ifndef TEST_LINUX_IO_H
#define TEST_LINUX_IO_H
#include <errno.h>
#define __iomem
typedef unsigned int u32;
u32 test_readl(const volatile void *addr);
void test_writel(u32 value, volatile void *addr);
static inline u32 readl(const volatile void *addr) { return test_readl(addr); }
static inline void writel(u32 value, volatile void *addr) { test_writel(value, addr); }
#endif
