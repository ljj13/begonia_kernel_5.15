#ifndef _SHIM_LINUX_CPUMASK_H
#define _SHIM_LINUX_CPUMASK_H
extern unsigned int nr_cpu_ids;
static inline unsigned int num_online_cpus(void)
{
	extern unsigned int shim_online_cpus;

	return shim_online_cpus;
}
#endif
