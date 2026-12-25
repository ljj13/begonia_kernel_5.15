#ifndef _WRT_SHIM_REGULATOR_DRIVER_H
#define _WRT_SHIM_REGULATOR_DRIVER_H
#include <linux/types.h>
#include <linux/regulator/machine.h>
#include <linux/ktime.h>
#include <linux/printk.h>
struct device_node { const char *name; };
struct device { struct device_node *of_node; const char *name; const void *class; };
struct regulator_desc { const char *name; };
struct regulator_dev {
	struct regulator_desc *desc;
	struct device dev;
	const struct regulation_constraints *constraints;
	unsigned int use_count;
	unsigned int open_count;
	unsigned int bypass_count;
};
static inline const char *dev_name(const struct device *dev) { return dev->name ? dev->name : "unknown"; }
static inline struct device *get_device(struct device *dev) { return dev; }
static inline void put_device(struct device *dev) { (void)dev; }
int begonia_reg_diag_rdev_is_enabled(struct regulator_dev *rdev);
#endif
