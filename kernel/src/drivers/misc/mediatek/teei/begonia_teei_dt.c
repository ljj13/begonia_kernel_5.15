// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_teei_dt.c - defensive DT normalization for the Microtrust TEEI 300
 * driver on begonia (Redmi Note 8 Pro, MT6785).
 *
 * The stock LK/preloader flow already hands Linux a live vendor FDT with:
 *
 *   /utos {
 *           compatible = "microtrust,utos";
 *           interrupts = <0 91 1 0 92 1>;   // GIC_SPI 91 + 92, rising
 *   };
 *   /reserved-memory/soter-shared-mem {
 *           compatible = "microtrust,shared_mem";
 *           no-map;
 *           size = <0 0xc00000>;            // 12 MiB secure video config
 *           alignment = <0 0xc00000>;
 *           alloc-ranges = <0 0x40000000 0 0x50000000>;
 *   };
 *
 * The TEEI driver binds "microtrust,utos" (IRQ 0).  Its soter transport
 * consumes "microtrust,shared_mem" through RESERVEDMEM_OF_DECLARE, which
 * arm64_memblock_init() has ALREADY run before the begonia DT compat hook is
 * called.  On this device both nodes are present in the original vendor FDT,
 * so the early reserved-memory scan and the later platform-device creation
 * both see them and this file normally reports "no change".
 *
 * The repair below is therefore best-effort only for a variant DTB that
 * ships a node absent or disabled.  Adding /utos helps the platform driver,
 * but a missing or disabled soter node cannot be retroactively reserved by
 * the early scan: soter then has no reserved_mem and its init fails closed.
 * Creating or fixing that node here is not a substitute for a correct
 * bootloader FDT.  Values are copied verbatim from the live FDT and the
 * reference DTS; no Secure World firmware or partition layout is altered.
 */

#include <linux/errno.h>
#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/libfdt.h>
#include <linux/string.h>
#include <linux/types.h>
#include <asm/byteorder.h>

#define BEGONIA_TEEI_UTOS_COMPAT	"microtrust,utos"
#define BEGONIA_TEEI_SHM_COMPAT		"microtrust,shared_mem"
#define BEGONIA_TEEI_UTOS_NAME		"utos"
#define BEGONIA_TEEI_SHM_NAME		"soter-shared-mem"
#define BEGONIA_TEEI_SHM_SIZE		0x00c00000U	/* 12 MiB */
#define BEGONIA_TEEI_ALLOC_BASE		0x40000000U
#define BEGONIA_TEEI_ALLOC_SIZE		0x50000000U

static int begonia_teei_status_okay(void *fdt, int node, int *changed)
{
	const char *status;
	int len = 0;
	int err;

	status = fdt_getprop(fdt, node, "status", &len);
	if (!status)
		return 0;	/* absent means "okay" */
	if (len > 0 && status[len - 1] == '\0' &&
	    (!strcmp(status, "okay") || !strcmp(status, "ok")))
		return 0;

	err = fdt_setprop_string(fdt, node, "status", "okay");
	if (err)
		return err;
	*changed = 1;
	return 0;
}

static bool begonia_teei_status_is_okay(const void *fdt, int node)
{
	const char *status;
	int len = 0;

	status = fdt_getprop(fdt, node, "status", &len);
	if (!status)
		return true;
	if (len > 0 && status[len - 1] == '\0' &&
	    (!strcmp(status, "okay") || !strcmp(status, "ok")))
		return true;
	return false;
}

static int begonia_teei_ensure_prop(void *fdt, int node, const char *name,
				    const void *val, int len, int *changed)
{
	int err;

	if (fdt_getprop(fdt, node, name, NULL))
		return 0;
	err = fdt_setprop(fdt, node, name, val, len);
	if (err)
		return err;
	*changed = 1;
	return 0;
}

static int begonia_teei_ensure_utos(void *fdt, int *changed)
{
	const __be32 irqspec[] = {
		cpu_to_be32(0), cpu_to_be32(91), cpu_to_be32(1),
		cpu_to_be32(0), cpu_to_be32(92), cpu_to_be32(1),
	};
	int node, root, err;

	node = fdt_node_offset_by_compatible(fdt, -1,
					     BEGONIA_TEEI_UTOS_COMPAT);
	if (node == -FDT_ERR_NOTFOUND) {
		root = fdt_path_offset(fdt, "/");
		if (root < 0)
			return root;
		node = fdt_add_subnode(fdt, root, BEGONIA_TEEI_UTOS_NAME);
		if (node < 0)
			return node;
		err = fdt_setprop_string(fdt, node, "compatible",
					 BEGONIA_TEEI_UTOS_COMPAT);
		if (err)
			return err;
		err = fdt_setprop(fdt, node, "interrupts", irqspec,
				  sizeof(irqspec));
		if (err)
			return err;
		*changed = 1;
		pr_info("begonia-teei-dt: created /%s (%s, GIC_SPI 91/92)\n",
			BEGONIA_TEEI_UTOS_NAME, BEGONIA_TEEI_UTOS_COMPAT);
		return 0;
	}
	if (node < 0)
		return node;

	err = begonia_teei_status_okay(fdt, node, changed);
	if (err)
		return err;
	if (!fdt_getprop(fdt, node, "interrupts", NULL)) {
		err = fdt_setprop(fdt, node, "interrupts", irqspec,
				  sizeof(irqspec));
		if (err)
			return err;
		*changed = 1;
		pr_info("begonia-teei-dt: restored utos interrupts\n");
	}
	return 0;
}

static int begonia_teei_ensure_shm(void *fdt, int *changed)
{
	const __be32 size_cells[] = {
		cpu_to_be32(0), cpu_to_be32(BEGONIA_TEEI_SHM_SIZE),
	};
	const __be32 alloc_ranges[] = {
		cpu_to_be32(0), cpu_to_be32(BEGONIA_TEEI_ALLOC_BASE),
		cpu_to_be32(0), cpu_to_be32(BEGONIA_TEEI_ALLOC_SIZE),
	};
	const __be32 cells2[] = { cpu_to_be32(2) };
	int root, res, node, len = 0, err;

	root = fdt_path_offset(fdt, "/");
	if (root < 0)
		return root;

	res = fdt_path_offset(fdt, "/reserved-memory");
	if (res == -FDT_ERR_NOTFOUND) {
		res = fdt_add_subnode(fdt, root, "reserved-memory");
		if (res < 0)
			return res;
		err = fdt_setprop(fdt, res, "#address-cells", cells2,
				  sizeof(cells2));
		if (err)
			return err;
		err = fdt_setprop(fdt, res, "#size-cells", cells2,
				  sizeof(cells2));
		if (err)
			return err;
		err = fdt_setprop(fdt, res, "ranges", NULL, 0);
		if (err)
			return err;
		*changed = 1;
		pr_info("begonia-teei-dt: created /reserved-memory\n");
	} else if (res < 0) {
		return res;
	}

	node = -FDT_ERR_NOTFOUND;
	for (res = fdt_first_subnode(fdt, res); res >= 0;
	     res = fdt_next_subnode(fdt, res)) {
		if (fdt_node_check_compatible(fdt, res,
					      BEGONIA_TEEI_SHM_COMPAT) == 0) {
			node = res;
			break;
		}
	}
	if (node == -FDT_ERR_NOTFOUND) {
		res = fdt_path_offset(fdt, "/reserved-memory");
		if (res < 0)
			return res;
		node = fdt_add_subnode(fdt, res, BEGONIA_TEEI_SHM_NAME);
		if (node < 0)
			return node;
		err = fdt_setprop_string(fdt, node, "compatible",
					 BEGONIA_TEEI_SHM_COMPAT);
		if (err)
			return err;
		*changed = 1;
		pr_info("begonia-teei-dt: created /reserved-memory/%s (%s)\n",
			BEGONIA_TEEI_SHM_NAME, BEGONIA_TEEI_SHM_COMPAT);
	} else if (node < 0) {
		return node;
	}

	err = begonia_teei_status_okay(fdt, node, changed);
	if (err)
		return err;

	/* no-map keeps the linear map out of the Secure World shared pool. */
	err = begonia_teei_ensure_prop(fdt, node, "no-map", NULL, 0, changed);
	if (err)
		return err;

	/* A fixed reg is also valid; only fill the dynamic-alloc properties. */
	if (!fdt_getprop(fdt, node, "reg", &len) || len <= 0) {
		err = begonia_teei_ensure_prop(fdt, node, "size", size_cells,
					       sizeof(size_cells), changed);
		if (err)
			return err;
		err = begonia_teei_ensure_prop(fdt, node, "alignment",
					       size_cells, sizeof(size_cells),
					       changed);
		if (err)
			return err;
		err = begonia_teei_ensure_prop(fdt, node, "alloc-ranges",
					       alloc_ranges,
					       sizeof(alloc_ranges), changed);
		if (err)
			return err;
	}
	return 0;
}

/*
 * Fast read-only check used by the DT compat layer to decide whether it has
 * to create a working FDT copy even when no other legacy fixup is needed.
 */
bool __init begonia_teei_dt_needs_normalize(const void *fdt)
{
	const void *p;
	int node, res, len = 0;

	node = fdt_node_offset_by_compatible(fdt, -1,
					     BEGONIA_TEEI_UTOS_COMPAT);
	if (node < 0)
		return true;
	if (!begonia_teei_status_is_okay(fdt, node))
		return true;
	if (!fdt_getprop(fdt, node, "interrupts", NULL))
		return true;

	res = fdt_path_offset(fdt, "/reserved-memory");
	if (res < 0)
		return true;
	node = -FDT_ERR_NOTFOUND;
	for (res = fdt_first_subnode(fdt, res); res >= 0;
	     res = fdt_next_subnode(fdt, res)) {
		if (fdt_node_check_compatible(fdt, res,
					      BEGONIA_TEEI_SHM_COMPAT) == 0) {
			node = res;
			break;
		}
	}
	if (node < 0)
		return true;
	if (!begonia_teei_status_is_okay(fdt, node))
		return true;
	if (!fdt_getprop(fdt, node, "no-map", NULL))
		return true;
	p = fdt_getprop(fdt, node, "reg", &len);
	if (p && len > 0)
		return false;
	if (!fdt_getprop(fdt, node, "size", NULL))
		return true;
	if (!fdt_getprop(fdt, node, "alignment", NULL))
		return true;
	if (!fdt_getprop(fdt, node, "alloc-ranges", NULL))
		return true;
	return false;
}

/*
 * Normalize the TEEI nodes in place.  Returns 0 or a negative libfdt error;
 * *changed_out is set to non-zero whenever at least one property/node was
 * added or fixed.  An already-correct vendor live DT yields no writes.
 */
int __init begonia_teei_dt_normalize(void *fdt, int *changed_out)
{
	int changed = 0;
	int err;

	if (!fdt || !changed_out)
		return -EINVAL;
	*changed_out = 0;

	err = begonia_teei_ensure_utos(fdt, &changed);
	if (err)
		goto err_out;
	err = begonia_teei_ensure_shm(fdt, &changed);
	if (err)
		goto err_out;

	*changed_out = changed;
	if (changed)
		pr_info("begonia-teei-dt: TEEI DT nodes normalized\n");
	return 0;

err_out:
	/* Report what was already applied; the FDT is still structurally valid. */
	*changed_out = changed;
	pr_err("begonia-teei-dt: normalization failed (%d), changed=%d\n",
	       err, changed);
	return err;
}
