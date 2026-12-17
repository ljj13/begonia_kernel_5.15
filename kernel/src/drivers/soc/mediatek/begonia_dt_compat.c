// SPDX-License-Identifier: GPL-2.0-only
/*
 * Begonia (MT6785) legacy vendor device-tree compatibility layer.
 *
 * The vendor bootloader (LK) builds the kernel device tree from its own
 * embedded DTB plus the /dtbo overlay and ignores the DTB embedded in the
 * boot image.  The resulting vendor DT uses the 4.14 MediaTek bindings:
 * the pinctrl node describes its register banks with "reg_bases" and
 * "reg_base_eint" phandles instead of the upstream "reg" + "reg-names"
 * properties expected by the 5.15 pinctrl-mt6785 driver.
 *
 * This hook runs after paging_init() (so the linear map covers memblock
 * allocations) and before unflatten_device_tree(), and normalizes the
 * in-memory FDT copy for the 5.15 drivers: it resolves the pinctrl phandles
 * into a nine-entry "reg" property (gpio, 7 iocfg banks, eint) and builds the
 * matching "reg-names".  The original DTB is left untouched; a memblock
 * allocated copy becomes the new initial_boot_params.  Built only with
 * CONFIG_BEGONIA_DT_COMPAT (diagnostic build).
 */

#include <linux/errno.h>
#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/libfdt.h>
#include <linux/memblock.h>
#include <linux/of_fdt.h>
#include <linux/printk.h>
#include <linux/string.h>
#include <linux/types.h>

#define BEGONIA_DT_TAG	"BEGONIA-DT-COMPAT"

/*
 * Must match the base_names[] array of the 5.15 pinctrl-mt6785 driver
 * (drivers/pinctrl/mediatek/pinctrl-mt6785.c) plus its separate EINT bank.
 */
static const char * const begonia_pinctrl_names[] = {
	"gpio",
	"iocfg_rm",
	"iocfg_br",
	"iocfg_bl",
	"iocfg_lb",
	"iocfg_rt",
	"iocfg_lt",
	"iocfg_tl",
	"eint",
};

static bool __init begonia_dt_is_mt6785(const void *fdt)
{
	int root, len;
	const char *p, *compat;

	root = fdt_path_offset(fdt, "/");
	if (root < 0)
		return false;

	compat = fdt_getprop(fdt, root, "compatible", &len);
	if (!compat || len <= 0)
		return false;

	for (p = compat; p < compat + len; p += strlen(p) + 1) {
		if (!strcmp(p, "mediatek,MT6785"))
			return true;
	}
	return false;
}

static int __init begonia_find_pinctrl(const void *fdt)
{
	int node;

	node = fdt_path_offset(fdt, "/pinctrl");
	if (node >= 0)
		return node;

	return fdt_node_offset_by_compatible(fdt, -1,
					     "mediatek,mt6785-pinctrl");
}

static const void * __init begonia_reg_for_phandle(const void *fdt, u32 phandle,
						   int words, int *rlen)
{
	int node = fdt_node_offset_by_phandle(fdt, phandle);
	const void *reg;

	if (node < 0) {
		pr_err("%s: no node for phandle 0x%x\n", BEGONIA_DT_TAG,
		       phandle);
		return NULL;
	}

	reg = fdt_getprop(fdt, node, "reg", rlen);
	if (!reg || *rlen < words * (int)sizeof(u32)) {
		pr_err("%s: node for phandle 0x%x has no usable reg\n",
		       BEGONIA_DT_TAG, phandle);
		return NULL;
	}
	return reg;
}

void __init begonia_dt_compat_early_fixup(void)
{
	const void *fdt = initial_boot_params;
	const __be32 *reg_bases, *reg_base_eint;
	const void *reg;
	__be32 regbuf[64];
	u8 namebuf[128];
	void *newfdt;
	int root, pinctrl, len, rlen, nlen = 0;
	int ac, sc, words, nent, i, err, newsize;
	u32 ph;

	if (!fdt)
		return;
	if (!begonia_dt_is_mt6785(fdt))
		return;

	root = fdt_path_offset(fdt, "/");
	ac = fdt_address_cells(fdt, root);
	sc = fdt_size_cells(fdt, root);
	words = ac + sc;
	if (ac != 2 || sc != 2) {
		pr_warn("%s: unexpected root cells %d/%d, skipping\n",
			BEGONIA_DT_TAG, ac, sc);
		return;
	}

	pinctrl = begonia_find_pinctrl(fdt);
	if (pinctrl < 0) {
		pr_warn("%s: pinctrl node not found, skipping\n",
			BEGONIA_DT_TAG);
		return;
	}

	/* Already normalized (or a 5.15-style DT): nothing to do. */
	reg = fdt_getprop(fdt, pinctrl, "reg", &len);
	if (reg) {
		pr_info("%s: pinctrl already has reg, nothing to do\n",
			BEGONIA_DT_TAG);
		return;
	}

	reg_bases = fdt_getprop(fdt, pinctrl, "reg_bases", &len);
	if (!reg_bases || len != 8 * (int)sizeof(u32)) {
		pr_warn("%s: pinctrl reg_bases missing/unexpected (len=%d)\n",
			BEGONIA_DT_TAG, len);
		return;
	}
	reg_base_eint = fdt_getprop(fdt, pinctrl, "reg_base_eint", &len);
	if (!reg_base_eint || len != (int)sizeof(u32)) {
		pr_warn("%s: pinctrl reg_base_eint missing/unexpected\n",
			BEGONIA_DT_TAG);
		return;
	}

	nent = ARRAY_SIZE(begonia_pinctrl_names);
	if (nent * words > (int)ARRAY_SIZE(regbuf)) {
		pr_warn("%s: pinctrl reg buffer too small\n", BEGONIA_DT_TAG);
		return;
	}

	memset(regbuf, 0, sizeof(regbuf));
	for (i = 0; i < nent; i++) {
		if (i < 8)
			ph = be32_to_cpu(reg_bases[i]);
		else
			ph = be32_to_cpu(reg_base_eint[0]);

		reg = begonia_reg_for_phandle(fdt, ph, words, &rlen);
		if (!reg)
			return;
		memcpy(&regbuf[i * words], reg, words * sizeof(u32));
	}

	for (i = 0; i < nent; i++) {
		const char *name = begonia_pinctrl_names[i];
		int l = strlen(name) + 1;

		if (nlen + l > (int)sizeof(namebuf)) {
			pr_warn("%s: pinctrl reg-names buffer too small\n",
				BEGONIA_DT_TAG);
			return;
		}
		memcpy(namebuf + nlen, name, l);
		nlen += l;
	}

	newsize = fdt_totalsize(fdt) + 8192;
	newfdt = memblock_alloc(newsize, 8);
	if (!newfdt) {
		pr_err("%s: cannot allocate FDT copy (%d bytes)\n",
		       BEGONIA_DT_TAG, newsize);
		return;
	}

	err = fdt_open_into(fdt, newfdt, newsize);
	if (err) {
		pr_err("%s: fdt_open_into failed (%d)\n", BEGONIA_DT_TAG, err);
		goto err_free;
	}

	pinctrl = begonia_find_pinctrl(newfdt);
	if (pinctrl < 0) {
		pr_err("%s: pinctrl node lost after copy\n", BEGONIA_DT_TAG);
		goto err_free;
	}

	err = fdt_setprop(newfdt, pinctrl, "reg", regbuf,
			  nent * words * (int)sizeof(u32));
	if (err) {
		pr_err("%s: fdt_setprop(reg) failed (%d)\n", BEGONIA_DT_TAG,
		       err);
		goto err_free;
	}
	err = fdt_setprop(newfdt, pinctrl, "reg-names", namebuf, nlen);
	if (err) {
		pr_err("%s: fdt_setprop(reg-names) failed (%d)\n",
		       BEGONIA_DT_TAG, err);
		goto err_free;
	}

	err = fdt_pack(newfdt);
	if (err) {
		pr_err("%s: fdt_pack failed (%d)\n", BEGONIA_DT_TAG, err);
		goto err_free;
	}

	if (!early_init_dt_verify(newfdt)) {
		pr_err("%s: early_init_dt_verify failed on patched FDT\n",
		       BEGONIA_DT_TAG);
		goto err_free;
	}

	pr_err("%s: pinctrl reg/reg-names added (%d entries, %d bytes); fdt %u -> %u bytes\n",
	       BEGONIA_DT_TAG, nent, nent * words * (int)sizeof(u32),
	       (unsigned int)(newsize - 8192),
	       (unsigned int)fdt_totalsize(newfdt));
	return;

err_free:
	memblock_free_ptr(newfdt, newsize);
}