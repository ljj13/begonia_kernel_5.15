#ifndef _GDT_SHIM_CLK_PROVIDER_H
#define _GDT_SHIM_CLK_PROVIDER_H
#include <linux/clk.h>
#include <linux/of.h>
struct clk *of_clk_get_from_provider(struct of_phandle_args *spec);
#endif
