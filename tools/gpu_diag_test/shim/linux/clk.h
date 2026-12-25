#ifndef _GDT_SHIM_CLK_H
#define _GDT_SHIM_CLK_H
#include <linux/types.h>
struct clk; struct clk_hw;
unsigned long clk_get_rate(struct clk *clk);
int clk_hw_is_enabled(struct clk_hw *hw);
void clk_put(struct clk *clk);
struct clk_hw *__clk_get_hw(struct clk *clk);
#endif
