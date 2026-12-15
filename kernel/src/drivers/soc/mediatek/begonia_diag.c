// SPDX-License-Identifier: GPL-2.0-only
/*
 * Begonia (MT6785) GKI bring-up boot diagnostics (P3-A.2).
 *
 * Built only with CONFIG_BEGONIA_BOOT_DIAG (diagnostic build target).  It
 * records which device tree the kernel actually received and how far the
 * initcalls progress.  All records use pr_err() so they also reach the
 * ramoops/pstore console while the boot command line may still contain
 * "quiet".
 */

#include <linux/init.h>
#include <linux/printk.h>
#include <linux/of.h>
#include <linux/of_fdt.h>
#include <linux/libfdt.h>
#include <linux/string.h>

#define BEGONIA_DIAG_TAG	"BEGONIA-DIAG-v4"

static int __init begonia_diag_node(const char *path)
{
	struct device_node *np = of_find_node_by_path(path);

	if (!np)
		return 0;
	of_node_put(np);
	return 1;
}

static int __init begonia_diag_stage(const char *stage)
{
	pr_err("%s: initcall stage=%s reached\n", BEGONIA_DIAG_TAG, stage);
	return 0;
}

static int __init begonia_diag_core(void)
{
	const char *machine = NULL;
	const char *cmdline = NULL;

	/* Force verbose console: the LK cmdline carries "quiet" (loglevel 4). */
	console_verbose();

	pr_err("%s: core_initcall entered\n", BEGONIA_DIAG_TAG);

	if (initial_boot_params) {
		pr_err("%s: fdt_ptr=%px fdt_totalsize=%u\n", BEGONIA_DIAG_TAG,
		       initial_boot_params, fdt_totalsize(initial_boot_params));
		machine = of_flat_dt_get_machine_name();
	}
	pr_err("%s: machine=%s\n", BEGONIA_DIAG_TAG,
	       machine ? machine : "<null>");

	{
		struct device_node *root = of_find_node_by_path("/");
		const char *compat = NULL;

		if (root &&
		    of_property_read_string(root, "compatible", &compat) == 0)
			pr_err("%s: root_compatible=%s\n",
			       BEGONIA_DIAG_TAG, compat);
		of_node_put(root);
	}

	{
		struct device_node *chosen = of_find_node_by_path("/chosen");

		if (chosen &&
		    of_property_read_string(chosen, "bootargs", &cmdline) == 0)
			pr_err("%s: chosen.bootargs=%s\n",
			       BEGONIA_DIAG_TAG, cmdline);
		of_node_put(chosen);
	}

	pr_err("%s: saved_cmdline=%s\n", BEGONIA_DIAG_TAG, saved_command_line);
	pr_err("%s: nodes pinctrl@10005000=%d /pinctrl=%d topckgen@10000000=%d syscon@10000000=%d __symbols__=%d mblock13=%d mblock12=%d\n",
	       BEGONIA_DIAG_TAG,
	       begonia_diag_node("/pinctrl@10005000"),
	       begonia_diag_node("/pinctrl"),
	       begonia_diag_node("/topckgen@10000000"),
	       begonia_diag_node("/syscon@10000000"),
	       begonia_diag_node("/__symbols__"),
	       begonia_diag_node("/reserved-memory/mblock-13-pstore"),
	       begonia_diag_node("/reserved-memory/mblock-12-ram_console"));
	return 0;
}
core_initcall(begonia_diag_core);

static int __init begonia_diag_postcore(void)
{
	return begonia_diag_stage("postcore");
}
postcore_initcall(begonia_diag_postcore);

static int __init begonia_diag_arch(void)
{
	return begonia_diag_stage("arch");
}
arch_initcall(begonia_diag_arch);

static int __init begonia_diag_subsys(void)
{
	return begonia_diag_stage("subsys");
}
subsys_initcall(begonia_diag_subsys);

static int __init begonia_diag_fs(void)
{
	return begonia_diag_stage("fs");
}
fs_initcall(begonia_diag_fs);

static int __init begonia_diag_device(void)
{
	return begonia_diag_stage("device");
}
device_initcall(begonia_diag_device);

static int __init begonia_diag_late(void)
{
	return begonia_diag_stage("late");
}
late_initcall(begonia_diag_late);
