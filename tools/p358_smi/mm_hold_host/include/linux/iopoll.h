#ifndef TEST_LINUX_IOPOLL_H
#define TEST_LINUX_IOPOLL_H
#include <errno.h>
#include <linux/io.h>
extern int test_poll_limit;
/*
 * The real kernel supplies the timeout and delay. The host macro only models
 * bounded polling and lets each case force the status bits to appear or time
 * out; linked-object compilation checks the real kernel macro separately.
 */
#define readl_poll_timeout(addr, value, condition, delay_us, timeout_us) \
	({ int __poll_ret = 0; (void)(delay_us); (void)(timeout_us); \
	   for (;;) { (value) = readl(addr); \
		      if (condition) break; \
		      if (++__poll_ret >= test_poll_limit) { __poll_ret = -ETIMEDOUT; break; } } \
	   __poll_ret; })
#endif
