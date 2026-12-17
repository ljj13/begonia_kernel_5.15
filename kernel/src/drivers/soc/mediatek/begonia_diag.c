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

#include <linux/begonia_dt_compat.h>
#include <linux/init.h>
#include <linux/irqdomain.h>
#include <linux/printk.h>
#include <linux/of.h>
#include <linux/of_fdt.h>
#include <linux/libfdt.h>
#include <linux/string.h>

#define BEGONIA_DIAG_TAG	"BEGONIA-DIAG-v5"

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
	begonia_diag(1, "%s: initcall stage=%s reached\n",
		     BEGONIA_DIAG_TAG, stage);
	return 0;
}

static int __init begonia_diag_core(void)
{
	const char *machine = NULL;
	const char *cmdline = NULL;

	/* Force verbose console: the LK cmdline carries "quiet" (loglevel 4). */
	console_verbose();

	begonia_early_marker("BEGONIA-BOOT: phase=diag_core\n");
	begonia_diag(1, "%s: core_initcall entered (diag_level=%d)\n",
		     BEGONIA_DIAG_TAG, begonia_diag_level);

	if (initial_boot_params) {
		begonia_diag(2, "%s: fdt_ptr=%px fdt_totalsize=%u\n",
			     BEGONIA_DIAG_TAG,
		       initial_boot_params, fdt_totalsize(initial_boot_params));
		machine = of_flat_dt_get_machine_name();
	}
	begonia_diag(2, "%s: machine=%s\n", BEGONIA_DIAG_TAG,
	       machine ? machine : "<null>");

	{
		struct device_node *root = of_find_node_by_path("/");
		const char *compat = NULL;

		if (root &&
		    of_property_read_string(root, "compatible", &compat) == 0)
			begonia_diag(2, "%s: root_compatible=%s\n",
			       BEGONIA_DIAG_TAG, compat);
		of_node_put(root);
	}

	{
		struct device_node *chosen = of_find_node_by_path("/chosen");

		if (chosen &&
		    of_property_read_string(chosen, "bootargs", &cmdline) == 0)
			begonia_diag(2, "%s: chosen.bootargs=%s\n",
			       BEGONIA_DIAG_TAG, cmdline);
		of_node_put(chosen);
	}

	begonia_diag(2, "%s: saved_cmdline=%s\n",
		     BEGONIA_DIAG_TAG, saved_command_line);
	begonia_diag(2, "%s: nodes pinctrl@10005000=%d /pinctrl=%d topckgen@10000000=%d syscon@10000000=%d __symbols__=%d mblock13=%d mblock12=%d\n",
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
	struct device_node *np;
	struct irq_domain *dom;
	const char *path;

	begonia_diag(1, "%s: initcall stage=arch reached\n",
		     BEGONIA_DIAG_TAG);

	np = of_find_compatible_node(NULL, NULL, "mediatek,mt6577-sysirq");
	dom = np ? irq_find_host(np) : NULL;
	begonia_diag(2, "%s: sysirq node=%px irq_domain=%px\n",
	       BEGONIA_DIAG_TAG, np, dom);
	of_node_put(np);

	np = of_find_compatible_node(NULL, NULL, "mediatek,mt6785-pinctrl");
	if (np) {
		const void *reg = of_get_property(np, "reg", NULL);
		const void *reg_names = of_get_property(np, "reg-names", NULL);

		begonia_diag(2, "%s: pinctrl node=%px reg=%px reg-names=%px\n",
		       BEGONIA_DIAG_TAG, np, reg, reg_names);
		of_node_put(np);
	} else {
		begonia_diag(1, "%s: pinctrl node not found\n",
			     BEGONIA_DIAG_TAG);
	}

	np = of_find_compatible_node(NULL, NULL, "mediatek,mt6359");
	path = np ? np->full_name : "<null>";
	begonia_diag(2, "%s: pmic mfd node=%s\n", BEGONIA_DIAG_TAG, path);
	of_node_put(np);

	np = of_find_node_by_path("/pwrap@1000d000/mt6359-pmic/mt6359regulator/regulators");
	begonia_diag(2, "%s: regulators container=%s\n", BEGONIA_DIAG_TAG,
	       np ? "present" : "missing");
	of_node_put(np);

	np = of_find_node_by_path("/pwrap@1000d000/mt6359-pmic/mt6359regulator/regulators/buck_vs1");
	begonia_diag(2, "%s: regulators/buck_vs1=%s\n",
			     BEGONIA_DIAG_TAG,
	       np ? "present" : "missing");
	of_node_put(np);
	return 0;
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

static void __init begonia_diag_summary(const char *stage)
{
#ifdef CONFIG_BEGONIA_DT_COMPAT
	begonia_diag(1, "%s: summary stage=%s uart_defer=%u supplier_dormant=%u\n",
		     BEGONIA_DIAG_TAG, stage, begonia_diag_uart_defer_count,
		     begonia_diag_supplier_dormant_count);
#else
	(void)stage;
#endif
}

static int __init begonia_diag_device(void)
{
	begonia_diag_stage("device");
	begonia_diag_summary("device");
	return 0;
}
device_initcall(begonia_diag_device);

static int __init begonia_diag_late(void)
{
	begonia_diag_stage("late");
	begonia_diag_summary("late");
	return 0;
}
late_initcall(begonia_diag_late);