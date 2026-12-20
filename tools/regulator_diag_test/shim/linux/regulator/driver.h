#ifndef _RDT_SHIM_REGULATOR_DRIVER_H
#define _RDT_SHIM_REGULATOR_DRIVER_H
#include <linux/types.h>
#include <linux/regulator/machine.h>
#include <linux/ktime.h>
#include <linux/printk.h>
struct device_node { const char *name; };
struct device { struct device_node *of_node; };
struct regulator_desc { const char *name; };
struct regulator_dev {
	struct regulator_desc *desc;
	struct device dev;
	const struct regulation_constraints *constraints;
	unsigned int use_count;
};
int begonia_reg_diag_rdev_is_enabled(struct regulator_dev *rdev);
#endif
