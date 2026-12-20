#ifndef _RDT_SHIM_REGULATOR_MACHINE_H
#define _RDT_SHIM_REGULATOR_MACHINE_H
#include <linux/types.h>
struct regulation_constraints {
	unsigned int valid_ops_mask;
	unsigned int always_on;
	unsigned int boot_on;
};
#endif
