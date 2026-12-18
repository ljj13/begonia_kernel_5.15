#ifndef _SHIM_LINUX_KTIME_H
#define _SHIM_LINUX_KTIME_H
typedef long long ktime_t;
static inline ktime_t ktime_get(void)
{
	extern unsigned long long shim_monotonic_ns;

	return (ktime_t)shim_monotonic_ns;
}

static inline long long ktime_to_ms(ktime_t kt)
{
	return kt / 1000000LL;
}
#endif
