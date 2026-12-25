#ifndef _RDT_SHIM_KTIME_H
#define _RDT_SHIM_KTIME_H
#include <linux/types.h>
typedef s64 ktime_t;
ktime_t ktime_get(void);
static inline s64 ktime_to_ms(ktime_t kt)
{
	return kt;
}
#endif
