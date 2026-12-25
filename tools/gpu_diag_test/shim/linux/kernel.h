/* Minimal host shim of the kernel/kbase headers used by mtk_vendor_stubs_5_15.c.
 * The test (test_gpu.c) supplies the mock clock provider and log buffer. */
#ifndef _GDT_SHIM_KERNEL_H
#define _GDT_SHIM_KERNEL_H
#include <linux/types.h>
#include <linux/errno.h>
#include <linux/printk.h>
#include <linux/list.h>
#include <linux/slab.h>
#include <linux/string.h>
#include <linux/mutex.h>
#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/of.h>
#include <linux/module.h>
#include <mtk_gpufreq.h>
#include <ged_dvfs.h>
#include <mtk_gpu_utility.h>

#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define DIV_ROUND_CLOSEST(n, d) (((n) + (d) / 2) / (d))
#endif
