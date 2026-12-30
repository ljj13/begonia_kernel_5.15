/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_BEGONIA_BIAS_H
#define _LINUX_BEGONIA_BIAS_H
#include <linux/err.h>
#include <linux/of.h>

static inline bool begonia_bias_compatible(struct device_node *np)
{
	return of_device_is_compatible(np, "ti,lm36273") ||
	       of_device_is_compatible(np, "mediatek,i2c_lcd_bias") ||
	       of_device_is_compatible(np, "mediatek,I2C_LCD_BIAS");
}

/* LK board wiring: only I2C0, seven-bit address 0x11. Return one
 * referenced node. Neither an explicit phandle nor driver probe may
 * bypass the same uniqueness checks used for legacy panel discovery.
 */
static inline struct device_node *begonia_bias_find(void)
{
	struct device_node *bus, *np, *found = NULL;
	u32 addr;

	bus = of_find_node_by_path("/i2c0@11007000");
	if (!bus || !of_device_is_available(bus)) {
		of_node_put(bus);
		return ERR_PTR(-ENODEV);
	}
	for_each_available_child_of_node(bus, np) {
		bool bias = begonia_bias_compatible(np);

		if (of_property_read_u32(np, "reg", &addr)) {
			if (bias)
				goto invalid;
			continue;
		}
		if (!bias && addr != 0x11)
			continue;
		if (!bias || found || addr != 0x11 ||
		    of_property_count_u32_elems(np, "reg") != 1)
			goto invalid;
		found = of_node_get(np);
	}
	of_node_put(bus);
	return found ?: ERR_PTR(-ENODEV);
invalid:
	of_node_put(np);
	of_node_put(found);
	of_node_put(bus);
	return ERR_PTR(-EINVAL);
}
#endif
