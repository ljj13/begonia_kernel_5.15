// SPDX-License-Identifier: GPL-2.0-only
/*
 * Begonia (MT6785) legacy vendor device-tree compatibility layer.
 *
 * The vendor bootloader (LK) builds the kernel device tree from its own
 * embedded DTB plus the /dtbo overlay and ignores the DTB embedded in the
 * boot image.  The resulting vendor DT uses the 4.14 MediaTek bindings:
 *  - the pinctrl node describes its register banks with "reg_bases" and
 *    "reg_base_eint" phandles instead of the upstream "reg" + "reg-names"
 *    properties expected by the 5.15 pinctrl-mt6785 driver;
 *  - the MT6359 PMIC node is named "mt6359-pmic" with compatible
 *    "mediatek,mt6359-pmic", which matches neither the pwrap slave table
 *    ("mediatek,mt6359") nor the MT6397 MFD driver ("mediatek,mt6359");
 *  - the regulator rails are direct children of the "mt6359regulator"
 *    node, while the 5.15 mt6359-regulator driver looks for them inside a
 *    "regulators" container node.
 *
 * This hook runs after paging_init() (so the linear map covers memblock
 * allocations) and before unflatten_device_tree(), and normalizes the
 * in-memory FDT copy for the 5.15 drivers.  The original DTB is left
 * untouched; a memblock allocated copy becomes the new initial_boot_params.
 * On any conversion error the copy is freed and the original FDT stays in
 * place.  Built only with CONFIG_BEGONIA_DT_COMPAT (diagnostic build).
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

#define BEGONIA_DT_TAG		"BEGONIA-DT-COMPAT"
/* Extra room for the pinctrl "reg"/"reg-names" properties, the added PMIC
 * compatible string and the cloned regulator nodes. */
#define BEGONIA_DT_EXTRA_SPACE	32768
#define BEGONIA_DT_MAX_DEPTH	8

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

static bool __init begonia_dt_compat_has(const void *prop, int len,
					 const char *compat)
{
	const char *p = prop, *end = p + len;

	if (!prop || len <= 0)
		return false;
	while (p < end) {
		size_t l = strnlen(p, end - p);

		if (l == (size_t)(end - p))
			break;
		if (!strcmp(p, compat))
			return true;
		p += l + 1;
	}
	return false;
}

static bool __init begonia_dt_is_mt6785(const void *fdt)
{
	int root, len;
	const char *compat;

	root = fdt_path_offset(fdt, "/");
	if (root < 0)
		return false;

	compat = fdt_getprop(fdt, root, "compatible", &len);
	return begonia_dt_compat_has(compat, len, "mediatek,MT6785");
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

static int __init begonia_find_pmic(const void *fdt)
{
	int pwrap, child;

	pwrap = fdt_node_offset_by_compatible(fdt, -1,
					      "mediatek,mt6785-pwrap");
	if (pwrap < 0)
		return -ENOENT;

	fdt_for_each_subnode(child, fdt, pwrap) {
		if (fdt_node_check_compatible(fdt, child,
					     "mediatek,mt6359-pmic") == 0)
			return child;
	}
	return -ENOENT;
}

static int __init begonia_find_regulator(const void *fdt, int pmic)
{
	int child;

	if (pmic < 0)
		return -ENOENT;

	fdt_for_each_subnode(child, fdt, pmic) {
		if (fdt_node_check_compatible(fdt, child,
					     "mediatek,mt6359-regulator") == 0)
			return child;
	}
	return -ENOENT;
}

/*
 * Add the upstream-style "mediatek,mt6359" compatible string to the vendor
 * PMIC node while keeping the original "mediatek,mt6359-pmic" entry.  Both
 * the pwrap slave table (of_match_node) and the MT6397 MFD driver match on
 * any string in the compatible list.
 */
static int __init begonia_pmic_add_compat(void *fdt, int pmic)
{
	static const char add[] = "mediatek,mt6359";
	char buf[192];
	const void *compat;
	int len, newlen, err;

	compat = fdt_getprop(fdt, pmic, "compatible", &len);
	if (!compat || len <= 0)
		return -EINVAL;
	if (begonia_dt_compat_has(compat, len, add))
		return 0;

	newlen = len + (int)strlen(add) + 1;
	if (newlen > (int)sizeof(buf))
		return -ENOSPC;

	memcpy(buf, compat, len);
	memcpy(buf + len, add, strlen(add) + 1);
	err = fdt_setprop(fdt, pmic, "compatible", buf, newlen);
	if (err)
		return err;
	return 1;
}

static int __init begonia_clone_props(void *fdt, const char *dst_path,
				      const char *src_path)
{
	char namebuf[64];
	u8 valbuf[256];

	for (;;) {
		int src = fdt_path_offset(fdt, src_path);
		int dst = fdt_path_offset(fdt, dst_path);
		int poff, plen = 0, found = 0, err;
		const char *pname;
		const void *pval;

		if (src < 0)
			return src;
		if (dst < 0)
			return dst;

		fdt_for_each_property_offset(poff, fdt, src) {
			pval = fdt_getprop_by_offset(fdt, poff, &pname, &plen);
			if (!pval)
				continue;
			if (!strcmp(pname, "phandle") ||
			    !strcmp(pname, "linux,phandle"))
				continue;
			if (fdt_getprop(fdt, dst, pname, NULL))
				continue;
			strscpy(namebuf, pname, sizeof(namebuf));
			if (plen >= (int)sizeof(valbuf))
				return -ENOSPC;
			memcpy(valbuf, pval, plen);
			found = 1;
			break;
		}
		if (!found)
			return 0;

		err = fdt_setprop(fdt, fdt_path_offset(fdt, dst_path), namebuf,
				  valbuf, plen);
		if (err)
			return err;
	}
}

static int __init begonia_clone_node(void *fdt, const char *dst_parent,
				     const char *src_parent, const char *name,
				     int depth)
{
	char dst_path[256], src_path[256], child_name[64];
	int err, dst;

	if (depth > BEGONIA_DT_MAX_DEPTH)
		return -ELOOP;
	if (snprintf(dst_path, sizeof(dst_path), "%s/%s", dst_parent, name) >=
	    (int)sizeof(dst_path))
		return -ENAMETOOLONG;
	if (snprintf(src_path, sizeof(src_path), "%s/%s", src_parent, name) >=
	    (int)sizeof(src_path))
		return -ENAMETOOLONG;

	dst = fdt_path_offset(fdt, dst_parent);
	if (dst < 0)
		return dst;
	err = fdt_add_subnode(fdt, dst, name);
	if (err < 0)
		return err;

	err = begonia_clone_props(fdt, dst_path, src_path);
	if (err)
		return err;

	for (;;) {
		int src = fdt_path_offset(fdt, src_path);
		int d = fdt_path_offset(fdt, dst_path);
		int child, found = 0;

		if (src < 0)
			return src;
		if (d < 0)
			return d;

		fdt_for_each_subnode(child, fdt, src) {
			const char *cname = fdt_get_name(fdt, child, NULL);

			if (!cname)
				continue;
			if (fdt_subnode_offset(fdt, d, cname) >= 0)
				continue;
			strscpy(child_name, cname, sizeof(child_name));
			found = 1;
			break;
		}
		if (!found)
			return 0;

		err = begonia_clone_node(fdt, dst_path, src_path, child_name,
					 depth + 1);
		if (err)
			return err;
	}
}

/*
 * Clone every direct child of the vendor "mt6359regulator" node into a new
 * "regulators" container.  The original rail nodes stay in place, so every
 * existing phandle reference (supply consumers, aliases) keeps resolving;
 * the clones omit phandle/linux,phandle to avoid duplicate phandle values.
 * Returns the number of cloned rails, or a negative errno.
 */
static int __init begonia_convert_regulators(void *fdt, int regnode)
{
	char regpath[256], dstpath[320];
	int err, cloned = 0;

	if (fdt_get_path(fdt, regnode, regpath, sizeof(regpath)) < 0)
		return -ENAMETOOLONG;
	if (snprintf(dstpath, sizeof(dstpath), "%s/regulators", regpath) >=
	    (int)sizeof(dstpath))
		return -ENAMETOOLONG;

	if (fdt_subnode_offset(fdt, regnode, "regulators") >= 0) {
		pr_info("%s: regulators container already present\n",
			BEGONIA_DT_TAG);
		return 0;
	}

	err = fdt_add_subnode(fdt, regnode, "regulators");
	if (err < 0)
		return err;

	for (;;) {
		int r = fdt_path_offset(fdt, regpath);
		int d = fdt_path_offset(fdt, dstpath);
		int child, found = 0;
		char name[64];

		if (r < 0)
			return r;
		if (d < 0)
			return d;

		fdt_for_each_subnode(child, fdt, r) {
			const char *cn = fdt_get_name(fdt, child, NULL);

			if (!cn)
				continue;
			if (!strcmp(cn, "regulators"))
				continue;
			if (fdt_subnode_offset(fdt, d, cn) >= 0)
				continue;
			strscpy(name, cn, sizeof(name));
			found = 1;
			break;
		}
		if (!found)
			return cloned;

		err = begonia_clone_node(fdt, dstpath, regpath, name, 1);
		if (err)
			return err;
		cloned++;
	}
}

void __init begonia_dt_compat_early_fixup(void)
{
	const void *fdt = initial_boot_params;
	const __be32 *reg_bases, *reg_base_eint;
	const void *reg;
	__be32 regbuf[64];
	u8 namebuf[128];
	void *newfdt;
	int root, pinctrl = -ENOENT, pmic = -ENOENT, regulator = -ENOENT;
	int len, rlen, nlen = 0;
	int ac, sc, words, nent = 0, i, err, newsize;
	int pmic_added = 0, regs_cloned = 0;
	bool need_pinctrl = false, need_pmic = false, need_reg = false;
	const void *compat;
	int clen;
	u32 ph;
	unsigned int oldsize;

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
	if (pinctrl >= 0 && !fdt_getprop(fdt, pinctrl, "reg", &len))
		need_pinctrl = true;

	pmic = begonia_find_pmic(fdt);
	if (pmic >= 0) {
		compat = fdt_getprop(fdt, pmic, "compatible", &clen);
		if (compat &&
		    !begonia_dt_compat_has(compat, clen, "mediatek,mt6359"))
			need_pmic = true;
		regulator = begonia_find_regulator(fdt, pmic);
		if (regulator >= 0 &&
		    fdt_subnode_offset(fdt, regulator, "regulators") < 0)
			need_reg = true;
	} else {
		pr_info("%s: no vendor mt6359 PMIC node found\n",
			BEGONIA_DT_TAG);
	}

	if (!need_pinctrl && !need_pmic && !need_reg) {
		pr_info("%s: DT already normalized, nothing to do\n",
			BEGONIA_DT_TAG);
		return;
	}

	if (need_pinctrl) {
		reg_bases = fdt_getprop(fdt, pinctrl, "reg_bases", &len);
		if (!reg_bases || len != 8 * (int)sizeof(u32)) {
			pr_warn("%s: pinctrl reg_bases missing/unexpected (len=%d)\n",
				BEGONIA_DT_TAG, len);
			return;
		}
		reg_base_eint = fdt_getprop(fdt, pinctrl, "reg_base_eint",
					    &len);
		if (!reg_base_eint || len != (int)sizeof(u32)) {
			pr_warn("%s: pinctrl reg_base_eint missing/unexpected\n",
				BEGONIA_DT_TAG);
			return;
		}

		nent = ARRAY_SIZE(begonia_pinctrl_names);
		if (nent * words > (int)ARRAY_SIZE(regbuf)) {
			pr_warn("%s: pinctrl reg buffer too small\n",
				BEGONIA_DT_TAG);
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
	}

	oldsize = fdt_totalsize(fdt);
	newsize = oldsize + BEGONIA_DT_EXTRA_SPACE;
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

	if (need_pinctrl) {
		pinctrl = begonia_find_pinctrl(newfdt);
		if (pinctrl < 0) {
			pr_err("%s: pinctrl node lost after copy\n",
			       BEGONIA_DT_TAG);
			goto err_free;
		}
		err = fdt_setprop(newfdt, pinctrl, "reg", regbuf,
				  nent * words * (int)sizeof(u32));
		if (err) {
			pr_err("%s: fdt_setprop(reg) failed (%d)\n",
			       BEGONIA_DT_TAG, err);
			goto err_free;
		}
		err = fdt_setprop(newfdt, pinctrl, "reg-names", namebuf, nlen);
		if (err) {
			pr_err("%s: fdt_setprop(reg-names) failed (%d)\n",
			       BEGONIA_DT_TAG, err);
			goto err_free;
		}
	}

	if (need_pmic) {
		pmic = begonia_find_pmic(newfdt);
		if (pmic < 0) {
			pr_err("%s: PMIC node lost after copy\n",
			       BEGONIA_DT_TAG);
			goto err_free;
		}
		pmic_added = begonia_pmic_add_compat(newfdt, pmic);
		if (pmic_added < 0) {
			pr_err("%s: adding PMIC compatible failed (%d)\n",
			       BEGONIA_DT_TAG, pmic_added);
			goto err_free;
		}
	}

	if (need_reg) {
		pmic = begonia_find_pmic(newfdt);
		regulator = begonia_find_regulator(newfdt, pmic);
		if (regulator < 0) {
			pr_err("%s: regulator node lost after copy\n",
			       BEGONIA_DT_TAG);
			goto err_free;
		}
		regs_cloned = begonia_convert_regulators(newfdt, regulator);
		if (regs_cloned < 0) {
			pr_err("%s: regulator container conversion failed (%d)\n",
			       BEGONIA_DT_TAG, regs_cloned);
			goto err_free;
		}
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

	pr_err("%s: pinctrl reg/reg-names added (%d entries, %d bytes); pmic compat added=%d; regulator container cloned=%d rails; fdt %u -> %u bytes\n",
	       BEGONIA_DT_TAG, nent, nent * words * (int)sizeof(u32),
	       pmic_added, regs_cloned, oldsize,
	       (unsigned int)fdt_totalsize(newfdt));
	return;

err_free:
	memblock_free_ptr(newfdt, newsize);
}