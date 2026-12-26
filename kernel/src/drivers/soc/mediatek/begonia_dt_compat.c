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
 *  - the vendor "mt6359regulator" node (compatible
 *    "mediatek,mt6359-regulator") is nested one level below the PMIC MFD
 *    node, but the 5.15 mt6359-regulator driver passes config.dev =
 *    mt6397->dev and desc->regulators_node = "regulators", so the
 *    regulator core searches for a direct child named "regulators" of the
 *    PMIC MFD node and matches rail child node names.  The vendor node is
 *    renamed in place to "regulators": its compatible, rails and rail
 *    phandles stay untouched, and supply references keep resolving to the
 *    registered regulator_dev;
 *  - the UART APDMA controller node lacks "dma-requests" and uses the
 *    vendor "dma-bits" property instead of the upstream
 *    "mediatek,dma-33bits" flag, so the 5.15 mtk-uart-apdma driver fails
 *    to probe and fw_devlink keeps the mt6577-uart ports deferred.
 *  - the UFS host ("mediatek,ufshci") and M-PHY ("mediatek,ufs_mphy")
 *    nodes use the 4.14 bindings and names; the 5.15 ufs-mediatek and
 *    phy-mtk-ufs drivers match "mediatek,mt8183-ufshci" /
 *    "mediatek,mt8183-ufsphy" and need a generic-PHY "phys" reference,
 *    "#phy-cells", the vendor 4-lane clock names and PHY clocks.
 *
 * This hook runs after paging_init() (so the linear map covers memblock
 * allocations) and before unflatten_device_tree(), and normalizes the
 * in-memory FDT copy for the 5.15 drivers.  The original DTB is left
 * untouched; a memblock allocated copy becomes the new initial_boot_params.
 * On any conversion error the copy is freed and the original FDT stays in
 * place.  Built only with CONFIG_BEGONIA_DT_COMPAT (diagnostic build).
 */

#include <asm/barrier.h>
#include <asm/cacheflush.h>
#include <linux/begonia_boot_state.h>
#include <linux/begonia_dt_compat.h>
#include <linux/begonia_dt_display.h>
#include <linux/errno.h>
#include <linux/init.h>
#include <linux/io.h>
#include <linux/kernel.h>
#include <linux/libfdt.h>
#include <linux/memblock.h>
#include <linux/of_fdt.h>
#include <linux/printk.h>
#include <linux/string.h>
#include <linux/types.h>

#define BEGONIA_DT_TAG		"BEGONIA-DT-COMPAT"

#ifdef CONFIG_BEGONIA_TEEI
/* drivers/misc/mediatek/teei/begonia_teei_dt.c: Microtrust TEEI DT nodes. */
extern bool begonia_teei_dt_needs_normalize(const void *fdt);
extern int begonia_teei_dt_normalize(void *fdt, int *changed_out);
#endif
/* Extra room for the pinctrl "reg"/"reg-names" properties, the added PMIC
 * compatible string and the regulator node rename. */
#define BEGONIA_DT_EXTRA_SPACE	32768

int begonia_diag_level = 2;
unsigned int begonia_diag_uart_defer_count;
unsigned int begonia_diag_supplier_dormant_count;

static int __init begonia_diag_level_setup(char *str)
{
	int level;

	if (!str)
		return 0;
	while (*str == ' ' || *str == '\t')
		str++;
	if (*str < '0' || *str > '3')
		return 0;
	level = *str - '0';
	str++;
	if (*str && *str != ' ' && *str != '\n' && *str != '\t')
		return 0;
	begonia_diag_level = level;
	if (begonia_diag_level >= 3)
		initcall_debug = true;
	return 0;
}
early_param("begonia.diag_level", begonia_diag_level_setup);

#define BEGONIA_RAMOOPS_SIG		0x43474244u
#define BEGONIA_RAMOOPS_HDR		12
#define BEGONIA_RAMOOPS_MAX_MARKER	4096
#define BEGONIA_RAMOOPS_DEFAULT_SIZE	4096ULL
#define BEGONIA_PAGE_SIZE		4096ULL

struct begonia_prz_hdr {
	u32 sig;
	u32 start;
	u32 size;
};

struct begonia_ramoops_args {
	u64 mem_address;
	u64 mem_size;
	u64 record_size;
	u64 console_size;
	u64 ftrace_size;
	u64 pmsg_size;
	u64 ecc;
	u64 mem_type;
};

enum begonia_marker_state {
	BEGONIA_MARKER_UNINIT = 0,
	BEGONIA_MARKER_READY,
	BEGONIA_MARKER_DISABLED,
};

static int begonia_marker_state = BEGONIA_MARKER_UNINIT;
static u64 begonia_marker_console_phys;
static u32 begonia_marker_used;
static u32 begonia_marker_max;

#ifdef BEGONIA_HOST_TEST
void begonia_marker_test_reset(void)
{
	begonia_marker_state = BEGONIA_MARKER_UNINIT;
	begonia_marker_console_phys = 0;
	begonia_marker_used = 0;
	begonia_marker_max = 0;
}
#endif

/*
 * Parse a bootarg integer.  Mirrors the kernel's base-0 parsing: 0x hex,
 * leading 0 octal, otherwise decimal.  Overflow or trailing garbage is an
 * error so the marker stays disabled instead of using a truncated value.
 */
static int begonia_parse_u64(const char *str, size_t len, u64 *out)
{
	u64 value = 0;
	unsigned int base = 10;
	size_t i = 0;
	unsigned int digits = 0;

	if (!len)
		return -EINVAL;
	if (len > 2 && str[0] == '0' && (str[1] == 'x' || str[1] == 'X')) {
		base = 16;
		i = 2;
	} else if (len > 1 && str[0] == '0') {
		base = 8;
		i = 1;
	}
	for (; i < len; i++) {
		unsigned int d;
		char c = str[i];

		if (c >= '0' && c <= '9')
			d = c - '0';
		else if (c >= 'a' && c <= 'f')
			d = c - 'a' + 10;
		else if (c >= 'A' && c <= 'F')
			d = c - 'A' + 10;
		else
			return -EINVAL;
		if (d >= base)
			return -EINVAL;
		if (value > (~0ULL - d) / base)
			return -ERANGE;
		value = value * base + d;
		digits++;
	}
	if (!digits)
		return -EINVAL;
	*out = value;
	return 0;
}

static int begonia_bootargs_u64(const char *args, int len, const char *key,
				u64 *out)
{
	const char *p = args, *end = args + len;
	size_t klen = strlen(key);
	bool seen = false;
	u64 value = 0;

	while (p < end) {
		const char *tok, *val;
		size_t tlen, vlen;
		int err;

		while (p < end && (*p == ' ' || *p == '\t' ||
				   *p == '\n' || *p == '\r' || *p == '\0'))
			p++;
		tok = p;
		while (p < end && *p != ' ' && *p != '\t' &&
		       *p != '\n' && *p != '\r' && *p != '\0')
			p++;
		tlen = p - tok;
		if (tlen < klen + 1 || strncmp(tok, key, klen) ||
		    tok[klen] != '=')
			continue;
		val = tok + klen + 1;
		vlen = tlen - klen - 1;
		err = begonia_parse_u64(val, vlen, &value);
		if (err)
			return err;
		seen = true;
	}
	if (!seen)
		return -ENOENT;
	*out = value;
	return 0;
}

static u64 begonia_rounddown_pow2(u64 v)
{
	u64 p = 1;

	if (!v)
		return 0;
	while (p <= v >> 1)
		p <<= 1;
	return p;
}

static int begonia_fdt_read_num(const __be32 **pp, int cells, u64 *out)
{
	const __be32 *p = *pp;
	u64 v = 0;
	int i;

	if (cells < 1 || cells > 2)
		return -EINVAL;
	for (i = 0; i < cells; i++)
		v = (v << 32) | be32_to_cpu(p[i]);
	*pp = p + cells;
	*out = v;
	return 0;
}

static bool begonia_fdt_range_covers(const void *reg, int reglen, int ac,
				     int sc, u64 base, u64 size)
{
	const u8 *rp = reg;
	const __be32 *p = (const __be32 *)rp;
	const __be32 *end = (const __be32 *)(rp + reglen);
	int tuple = (ac + sc) * 4;

	if (ac < 1 || ac > 2 || sc < 1 || sc > 2 || reglen < tuple ||
	    (reglen % tuple))
		return false;
	while (p + ac + sc <= end) {
		u64 rbase, rsize;

		if (begonia_fdt_read_num(&p, ac, &rbase) ||
		    begonia_fdt_read_num(&p, sc, &rsize))
			return false;
		if (rsize >= size && rbase <= base &&
		    base - rbase <= rsize - size)
			return true;
	}
	return false;
}

/* The ramoops area must be a no-map reserved-memory child: its linear map
 * alias is absent, so only an explicit temporary fixmap mapping is safe. */
static bool begonia_ramoops_rsv_ok(const void *fdt, int root, u64 base,
				   u64 size)
{
	int rsv = fdt_path_offset(fdt, "/reserved-memory");
	int ac, sc, node;

	if (rsv < 0)
		return false;
	ac = fdt_address_cells(fdt, rsv);
	sc = fdt_size_cells(fdt, rsv);
	if (ac < 0)
		ac = fdt_address_cells(fdt, root);
	if (sc < 0)
		sc = fdt_size_cells(fdt, root);
	for (node = fdt_first_subnode(fdt, rsv); node >= 0;
	     node = fdt_next_subnode(fdt, node)) {
		const void *reg;
		int rlen;

		if (fdt_getprop(fdt, node, "no-map", NULL) == NULL)
			continue;
		reg = fdt_getprop(fdt, node, "reg", &rlen);
		if (!reg || rlen <= 0)
			continue;
		if (begonia_fdt_range_covers(reg, rlen, ac, sc, base, size))
			return true;
	}
	return false;
}

static bool begonia_ramoops_memory_ok(const void *fdt, int root, u64 base,
				      u64 size)
{
	int ac = fdt_address_cells(fdt, root);
	int sc = fdt_size_cells(fdt, root);
	int node;

	if (ac < 1 || ac > 2 || sc < 1 || sc > 2)
		return false;
	for (node = fdt_first_subnode(fdt, root); node >= 0;
	     node = fdt_next_subnode(fdt, node)) {
		const char *dtype;
		const void *reg;
		int rlen;

		dtype = fdt_getprop(fdt, node, "device_type", NULL);
		if (!dtype || strcmp(dtype, "memory"))
			continue;
		reg = fdt_getprop(fdt, node, "reg", &rlen);
		if (!reg || rlen <= 0)
			continue;
		if (begonia_fdt_range_covers(reg, rlen, ac, sc, base, size))
			return true;
	}
	return false;
}

static int begonia_marker_setup(void)
{
	const void *fdt = initial_boot_params;
	const char *args;
	struct begonia_ramoops_args a;
	int chosen, len, root, err;
	u64 dump_size, consumed = 0, console_phys, max_marker, sum;

	if (begonia_marker_state != BEGONIA_MARKER_UNINIT)
		return begonia_marker_state == BEGONIA_MARKER_READY ? 0 : -EINVAL;
	begonia_marker_state = BEGONIA_MARKER_DISABLED;

	if (!fdt || fdt_check_header(fdt))
		return -EINVAL;
	root = fdt_path_offset(fdt, "/");
	if (root < 0)
		return -EINVAL;
	chosen = fdt_path_offset(fdt, "/chosen");
	if (chosen < 0)
		return -ENOENT;
	args = fdt_getprop(fdt, chosen, "bootargs", &len);
	if (!args || len <= 0)
		return -ENOENT;

	memset(&a, 0, sizeof(a));
	a.record_size = BEGONIA_RAMOOPS_DEFAULT_SIZE;
	a.console_size = BEGONIA_RAMOOPS_DEFAULT_SIZE;
	a.ftrace_size = BEGONIA_RAMOOPS_DEFAULT_SIZE;
	a.pmsg_size = BEGONIA_RAMOOPS_DEFAULT_SIZE;

	err = begonia_bootargs_u64(args, len, "ramoops.mem_address",
				   &a.mem_address);
	if (err)
		return err;
	err = begonia_bootargs_u64(args, len, "ramoops.mem_size", &a.mem_size);
	if (err)
		return err;
#define BEGONIA_OPT_ARG(name, field) do { \
		err = begonia_bootargs_u64(args, len, name, &a.field); \
		if (err && err != -ENOENT) \
			return err; \
	} while (0)
	BEGONIA_OPT_ARG("ramoops.record_size", record_size);
	BEGONIA_OPT_ARG("ramoops.console_size", console_size);
	BEGONIA_OPT_ARG("ramoops.ftrace_size", ftrace_size);
	BEGONIA_OPT_ARG("ramoops.pmsg_size", pmsg_size);
	BEGONIA_OPT_ARG("ramoops.ecc", ecc);
	BEGONIA_OPT_ARG("ramoops.mem_type", mem_type);
#undef BEGONIA_OPT_ARG

	if (a.ecc != 0)
		return -EINVAL;	/* ECC layout not modelled */
	if (a.mem_type > 2)
		return -EINVAL;
	if (!a.mem_address || !a.mem_size)
		return -EINVAL;
	if ((a.mem_address & (BEGONIA_PAGE_SIZE - 1)) ||
	    (a.mem_size & (BEGONIA_PAGE_SIZE - 1)))
		return -EINVAL;
	if (a.mem_address > ~0ULL - a.mem_size)
		return -EINVAL;

	if (a.record_size && (a.record_size & (a.record_size - 1)))
		a.record_size = begonia_rounddown_pow2(a.record_size);
	if (a.console_size && (a.console_size & (a.console_size - 1)))
		a.console_size = begonia_rounddown_pow2(a.console_size);
	if (a.ftrace_size && (a.ftrace_size & (a.ftrace_size - 1)))
		a.ftrace_size = begonia_rounddown_pow2(a.ftrace_size);
	if (a.pmsg_size && (a.pmsg_size & (a.pmsg_size - 1)))
		a.pmsg_size = begonia_rounddown_pow2(a.pmsg_size);

	if (a.console_size <= BEGONIA_RAMOOPS_HDR)
		return -EINVAL;
	if (a.console_size > a.mem_size)
		return -EINVAL;
	sum = a.console_size;
	if (a.ftrace_size > ~0ULL - sum)
		return -EINVAL;
	sum += a.ftrace_size;
	if (a.pmsg_size > ~0ULL - sum)
		return -EINVAL;
	sum += a.pmsg_size;
	if (sum > a.mem_size)
		return -EINVAL;
	dump_size = a.mem_size - sum;

	/* Recompute the 5.15 dmesg zone stride exactly like
	 * ramoops_init_przs(): count = dump/record, size aligned down to 2. */
	if (dump_size && a.record_size) {
		u64 count = dump_size / a.record_size;
		u64 zone_size;

		if (!count)
			return -EINVAL;
		zone_size = (dump_size / count) & ~1ULL;
		if (!zone_size || count > ~0ULL / zone_size)
			return -EINVAL;
		consumed = count * zone_size;
		if (consumed > dump_size)
			return -EINVAL;
	}
	if (a.mem_address > ~0ULL - consumed)
		return -EINVAL;
	console_phys = a.mem_address + consumed;
	if (console_phys & (BEGONIA_PAGE_SIZE - 1))
		return -EINVAL;
	if (console_phys > ~0ULL - a.console_size)
		return -EINVAL;
	if (console_phys + a.console_size > a.mem_address + a.mem_size)
		return -EINVAL;
	if (!begonia_ramoops_memory_ok(fdt, root, a.mem_address, a.mem_size))
		return -EINVAL;
	if (!begonia_ramoops_rsv_ok(fdt, root, a.mem_address, a.mem_size))
		return -EINVAL;

	max_marker = a.console_size - BEGONIA_RAMOOPS_HDR;
	if (max_marker > BEGONIA_RAMOOPS_MAX_MARKER)
		max_marker = BEGONIA_RAMOOPS_MAX_MARKER;
	if (!max_marker || max_marker > 0xffffffffULL)
		return -EINVAL;

	begonia_marker_console_phys = console_phys;
	begonia_marker_used = 0;
	begonia_marker_max = (u32)max_marker;
	begonia_marker_state = BEGONIA_MARKER_READY;
	return 0;
}

/*
 * Append an early marker to the 5.15 ramoops console zone, and thereby to the
 * 4.14 bconsole zone at the same physical address.  The area is no-map RAM
 * (absent from the linear map), so it is accessed only through a temporary
 * early fixmap mapping (normal cacheable memory), cleaned to the PoC before
 * the mapping is removed.  Format: 12-byte persistent_ram_buffer header
 * (sig 0x43474244, start=0, size=used) followed by the marker text.
 */
void __init begonia_early_marker(const char *fmt, ...)
{
	va_list args;
	char buf[160];
	struct begonia_prz_hdr *hdr;
	void *map;
	u32 new_used, map_len;
	int n;

	if (begonia_marker_setup())
		return;
	va_start(args, fmt);
	n = vsnprintf(buf, sizeof(buf), fmt, args);
	va_end(args);
	if (n <= 0)
		return;
	if (n >= (int)sizeof(buf))
		n = sizeof(buf) - 1;
	if ((u32)n > begonia_marker_max - begonia_marker_used)
		return;
	new_used = begonia_marker_used + (u32)n;
	map_len = BEGONIA_RAMOOPS_HDR + new_used;
	map = early_memremap(begonia_marker_console_phys, map_len);
	if (!map) {
		begonia_marker_state = BEGONIA_MARKER_DISABLED;
		return;
	}
	hdr = (struct begonia_prz_hdr *)map;
	memcpy((u8 *)map + BEGONIA_RAMOOPS_HDR + begonia_marker_used, buf, n);
	hdr->start = new_used;
	hdr->size = new_used;
	wmb();
	hdr->sig = BEGONIA_RAMOOPS_SIG;
	dcache_clean_poc((unsigned long)map,
			 (unsigned long)map + map_len);
	early_memunmap(map, map_len);
	begonia_marker_used = new_used;
}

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
		begonia_diag(1, "%s: no node for phandle 0x%x\n", BEGONIA_DT_TAG,
		       phandle);
		return NULL;
	}

	reg = fdt_getprop(fdt, node, "reg", rlen);
	if (!reg || *rlen < words * (int)sizeof(u32)) {
		begonia_diag(1, "%s: node for phandle 0x%x has no usable reg\n",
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

/*
 * Rename the vendor "mt6359regulator" node to "regulators" so the 5.15
 * mt6359-regulator driver can find it.  The driver registers rails with
 * regulator_register(), whose of_regulator.c lookup uses config.dev
 * (mt6397->dev, the PMIC MFD node) and desc->regulators_node ("regulators"):
 * regulator_of_get_init_node() does of_get_child_by_name(pmic_node,
 * "regulators") and then matches the DIRECT child rail names against
 * desc->of_match.  The vendor DT nests the compatible
 * "mediatek,mt6359-regulator" node one level too deep ("mt6359regulator"),
 * so the PMIC MFD node has no "regulators" child, every rdev is registered
 * without an of_node and consumers get -EPROBE_DEFER forever.
 *
 * Renaming the node in place yields the layout the driver expects
 * (<pmic>/regulators/<rail>, compatible on the regulators node, rails as
 * its direct children) and keeps the rail nodes, their phandles and all
 * supply references intact.  The MFD cell still matches the node by its
 * "mediatek,mt6359-regulator" compatible.  Returns 1 when renamed, 0 if the
 * node already has the right name, or a negative errno.
 */
static int __init begonia_convert_regulators(void *fdt, int pmic, int regnode)
{
	const char *name;
	const void *compat;
	int len, existing, err;

	name = fdt_get_name(fdt, regnode, &len);
	if (!name)
		return -EINVAL;
	if (!strcmp(name, "regulators"))
		return 0;

	compat = fdt_getprop(fdt, regnode, "compatible", &len);
	if (!compat || len <= 0 ||
	    !begonia_dt_compat_has(compat, len, "mediatek,mt6359-regulator"))
		return -EINVAL;

	existing = fdt_subnode_offset(fdt, pmic, "regulators");
	if (existing >= 0 && existing != regnode)
		return -EEXIST;

	err = fdt_set_name(fdt, regnode, "regulators");
	if (err < 0)
		return err;
	return 1;
}


/*
 * P3-C.15: evidence-confirmed always-on rail protection.
 *
 * The vendor 4.14 MT6359 regulator driver refuses to disable a rail whose
 * use_count is zero (pmic_*_disable() returns -1), so the stock kernel never
 * switches these boot-enabled rails off during regulator late cleanup.  The
 * 5.15 regmap-based driver really disables them.  Only rails that the stock
 * 4.14 console log proves enabled at boot AND that are board-critical SoC/
 * storage supplies are constrained here.  Rails that are off at boot, or that
 * are not in the stock late-cleanup list, are deliberately untouched: adding
 * regulator-always-on would force-enable them in set_machine_constraints().
 */
#ifdef CONFIG_BEGONIA_REGULATOR_SAFE
static const char * const begonia_always_on_rails[] = {
	"vs1", "vs2", "vcore", "vproc1",
	"vsram_proc1", "vsram_proc2", "vsram_others",
	"vio18", "vio28", "vufs",
};

static int __init begonia_find_rail_node(const void *fdt, int regnode,
					 const char *name)
{
	int child, len;
	const char *rname;

	if (regnode < 0)
		return -ENOENT;
	fdt_for_each_subnode(child, fdt, regnode) {
		rname = fdt_getprop(fdt, child, "regulator-name", &len);
		if (rname && len > 0 && !strcmp(rname, name))
			return child;
	}
	return -ENOENT;
}

static bool __init begonia_regulator_needs_protect(const void *fdt)
{
	int pmic, regnode;
	unsigned int i;

	pmic = begonia_find_pmic(fdt);
	if (pmic < 0)
		return false;
	regnode = begonia_find_regulator(fdt, pmic);
	if (regnode < 0)
		return false;
	for (i = 0; i < ARRAY_SIZE(begonia_always_on_rails); i++) {
		int rail = begonia_find_rail_node(fdt, regnode,
						  begonia_always_on_rails[i]);

		if (rail >= 0 && !fdt_getprop(fdt, rail, "regulator-always-on", NULL))
			return true;
	}
	return false;
}

static int __init begonia_regulator_protect(void *fdt, int *changed)
{
	int pmic, regnode, err;
	unsigned int i;

	pmic = begonia_find_pmic(fdt);
	if (pmic < 0)
		return 0;
	regnode = begonia_find_regulator(fdt, pmic);
	if (regnode < 0)
		return 0;
	for (i = 0; i < ARRAY_SIZE(begonia_always_on_rails); i++) {
		int rail = begonia_find_rail_node(fdt, regnode,
						  begonia_always_on_rails[i]);

		if (rail < 0)
			continue;
		if (fdt_getprop(fdt, rail, "regulator-always-on", NULL))
			continue;
		err = fdt_setprop(fdt, rail, "regulator-always-on", NULL, 0);
		if (err < 0)
			return err;
		(*changed)++;
		begonia_early_marker("BEGONIA-REGSAFE: rail=%s regulator-always-on\n",
				     begonia_always_on_rails[i]);
	}
	return 0;
}
#endif /* CONFIG_BEGONIA_REGULATOR_SAFE */

/* ---------------------------------------------------------------------- */
/* UFS (MT6785) legacy DT normalization                                    */
/* ---------------------------------------------------------------------- */

/*
 * Clock gate IDs of the MT6785 infracfg_ao provider, from the vendor
 * mt6785-clk.h and the 5.15 in-tree mt6785.dtsi reference.
 */
#define BEGONIA_UFS_CG_UFS		79
#define BEGONIA_UFS_CG_UNIPRO		62
#define BEGONIA_UFS_CG_MP		64
#define BEGONIA_UFS_CG_AES		80

static int __init begonia_find_ufs_host(const void *fdt)
{
	int node;

	node = fdt_path_offset(fdt, "/ufshci@11270000");
	if (node >= 0)
		return node;
	node = fdt_node_offset_by_compatible(fdt, -1, "mediatek,ufshci");
	if (node >= 0)
		return node;
	return fdt_node_offset_by_compatible(fdt, -1,
					     "mediatek,mt8183-ufshci");
}

static int __init begonia_find_ufs_phy(const void *fdt)
{
	int node;

	node = fdt_path_offset(fdt, "/ufs_mphy@11fa0000");
	if (node >= 0)
		return node;
	node = fdt_node_offset_by_compatible(fdt, -1, "mediatek,ufs_mphy");
	if (node >= 0)
		return node;
	return fdt_node_offset_by_compatible(fdt, -1,
					     "mediatek,mt8183-ufsphy");
}

static u32 __init begonia_find_infracfg_phandle(const void *fdt)
{
	int node;

	node = fdt_node_offset_by_compatible(fdt, -1, "mediatek,infracfg_ao");
	if (node < 0)
		node = fdt_path_offset(fdt, "/infracfg_ao@10001000");
	if (node < 0)
		return 0;
	return fdt_get_phandle(fdt, node);
}

static int __init begonia_append_compat(void *fdt, int node, const char *add)
{
	char buf[192];
	const void *compat;
	int len, alen = (int)strlen(add), newlen, err;

	compat = fdt_getprop(fdt, node, "compatible", &len);
	if (!compat || len <= 0)
		return -EINVAL;
	if (begonia_dt_compat_has(compat, len, add))
		return 0;
	newlen = len + alen + 1;
	if (newlen > (int)sizeof(buf))
		return -ENOSPC;
	memcpy(buf, compat, len);
	memcpy(buf + len, add, alen + 1);
	err = fdt_setprop(fdt, node, "compatible", buf, newlen);
	if (err)
		return err;
	return 1;
}

/*
 * Set a property only when its current value differs.  Returns 1 when the
 * FDT was changed, 0 when it already matched, or a negative libfdt error.
 */
static int __init begonia_set_prop_if_changed(void *fdt, int node,
					      const char *name,
					      const void *val, int len)
{
	const void *cur;
	int curlen, err;

	cur = fdt_getprop(fdt, node, name, &curlen);
	if (cur && curlen == len && (!len || !memcmp(cur, val, len)))
		return 0;
	err = fdt_setprop(fdt, node, name, val, len);
	if (err)
		return err;
	return 1;
}

static u32 __init begonia_next_phandle(const void *fdt)
{
	u32 max = 0;
	int node, depth = 0;

	for (node = fdt_next_node(fdt, -1, &depth); node >= 0;
	     node = fdt_next_node(fdt, node, &depth)) {
		u32 ph = fdt_get_phandle(fdt, node);

		if (ph < 0xfffffffdU && ph > max)
			max = ph;
	}
	if (max == 0 || max >= 0xfffffffdU)
		return 0;
	return max + 1;
}

static int __init begonia_phandle_uses(const void *fdt, u32 handle)
{
	int node, depth = 0, uses = 0;

	for (node = fdt_next_node(fdt, -1, &depth); node >= 0;
	     node = fdt_next_node(fdt, node, &depth)) {
		if (fdt_get_phandle(fdt, node) == handle)
			uses++;
	}
	return uses;
}

#ifdef CONFIG_BEGONIA_MFG_RAILS
#include "begonia_mfg_dt.h"
#endif

/*
 * Normalize the vendor UFS host + M-PHY nodes in place.  Every property
 * update is idempotent and node offsets are re-resolved after each change
 * because fdt_setprop() may move the properties of later nodes.
 */
static int __init begonia_ufs_normalize(void *fdt, int *changed_out)
{
	static const char host_names[] = "ufs\0unipro\0mp\0aes";
	static const char phy_names[] = "unipro\0mp";
	static const u32 host_ids[] = {
		BEGONIA_UFS_CG_UFS, BEGONIA_UFS_CG_UNIPRO,
		BEGONIA_UFS_CG_MP, BEGONIA_UFS_CG_AES,
	};
	static const u32 phy_ids[] = {
		BEGONIA_UFS_CG_UNIPRO, BEGONIA_UFS_CG_MP,
	};
	u32 freqs[8] = { 0 };
	__be32 be;
	u32 infra, phy_phandle;
	int node, err, changed = 0;

	*changed_out = 0;
	node = begonia_find_ufs_host(fdt);
	if (node < 0)
		return 0;
	infra = begonia_find_infracfg_phandle(fdt);
	if (!infra) {
		begonia_diag(1, "%s: UFS: infracfg_ao clock provider phandle missing\n",
		       BEGONIA_DT_TAG);
		return -ENOENT;
	}

	/* PHY node: compatible, #phy-cells, phandle, clocks + clock-names */
	node = begonia_find_ufs_phy(fdt);
	if (node < 0) {
		begonia_diag(1, "%s: UFS: M-PHY node (mediatek,ufs_mphy) missing\n",
		       BEGONIA_DT_TAG);
		return -ENOENT;
	}
	err = begonia_append_compat(fdt, node, "mediatek,mt8183-ufsphy");
	if (err < 0)
		return err;
	changed += err;

	node = begonia_find_ufs_phy(fdt);
	be = 0;
	err = begonia_set_prop_if_changed(fdt, node, "#phy-cells", &be,
					  sizeof(be));
	if (err < 0)
		return err;
	changed += err;

	node = begonia_find_ufs_phy(fdt);
	phy_phandle = fdt_get_phandle(fdt, node);
	/*
	 * Allocate a fresh handle when the PHY has none or when the existing
	 * one is shared with another node (duplicate phandle).  A duplicated
	 * handle on the PHY is replaced with a unique value; other nodes keep
	 * their own phandle so their references stay intact.
	 */
	if (phy_phandle &&
	    (phy_phandle >= 0xfffffffdU ||
	     begonia_phandle_uses(fdt, phy_phandle) > 1)) {
		begonia_diag(1, "%s: UFS: PHY phandle 0x%x is invalid/duplicated, assigning a new one\n",
		       BEGONIA_DT_TAG, phy_phandle);
		phy_phandle = 0;
	}
	if (!phy_phandle) {
		phy_phandle = begonia_next_phandle(fdt);
		if (!phy_phandle) {
			begonia_diag(1, "%s: UFS: cannot allocate PHY phandle\n",
			       BEGONIA_DT_TAG);
			return -ERANGE;
		}
		be = cpu_to_be32(phy_phandle);
		err = fdt_setprop(fdt, node, "phandle", &be, sizeof(be));
		if (err)
			return err;
		/* A stale legacy alias would shadow/conflict with "phandle". */
		node = begonia_find_ufs_phy(fdt);
		if (fdt_getprop(fdt, node, "linux,phandle", NULL))
			fdt_delprop(fdt, node, "linux,phandle");
		changed++;
	} else if (!fdt_getprop(fdt, node, "phandle", NULL)) {
		/* Only the legacy "linux,phandle" property existed. */
		be = cpu_to_be32(phy_phandle);
		err = fdt_setprop(fdt, node, "phandle", &be, sizeof(be));
		if (err)
			return err;
		node = begonia_find_ufs_phy(fdt);
		fdt_delprop(fdt, node, "linux,phandle");
		changed++;
	}

	node = begonia_find_ufs_phy(fdt);
	err = begonia_set_prop_if_changed(fdt, node, "clock-names",
					  phy_names, sizeof(phy_names));
	if (err < 0)
		return err;
	changed += err;

	node = begonia_find_ufs_phy(fdt);
	{
		__be32 pcells[4];
		int i;

		for (i = 0; i < 2; i++) {
			pcells[i * 2] = cpu_to_be32(infra);
			pcells[i * 2 + 1] = cpu_to_be32(phy_ids[i]);
		}
		err = begonia_set_prop_if_changed(fdt, node, "clocks", pcells,
						  sizeof(pcells));
		if (err < 0)
			return err;
		changed += err;
	}

	/* Host node: compatible, clocks, clock-names, freq-table-hz, phys */
	node = begonia_find_ufs_host(fdt);
	err = begonia_append_compat(fdt, node, "mediatek,mt8183-ufshci");
	if (err < 0)
		return err;
	changed += err;

	node = begonia_find_ufs_host(fdt);
	err = begonia_append_compat(fdt, node, "mediatek,mt6785-ufshci");
	if (err < 0)
		return err;
	changed += err;

	node = begonia_find_ufs_host(fdt);
	err = begonia_set_prop_if_changed(fdt, node, "clock-names",
					  host_names, sizeof(host_names));
	if (err < 0)
		return err;
	changed += err;

	node = begonia_find_ufs_host(fdt);
	{
		__be32 hcells[8];
		int i;

		for (i = 0; i < 4; i++) {
			hcells[i * 2] = cpu_to_be32(infra);
			hcells[i * 2 + 1] = cpu_to_be32(host_ids[i]);
		}
		err = begonia_set_prop_if_changed(fdt, node, "clocks", hcells,
						  sizeof(hcells));
		if (err < 0)
			return err;
		changed += err;
	}

	node = begonia_find_ufs_host(fdt);
	err = begonia_set_prop_if_changed(fdt, node, "freq-table-hz", freqs,
					  sizeof(freqs));
	if (err < 0)
		return err;
	changed += err;

	node = begonia_find_ufs_host(fdt);
	be = cpu_to_be32(phy_phandle);
	err = begonia_set_prop_if_changed(fdt, node, "phys", &be,
					  sizeof(be));
	if (err < 0)
		return err;
	changed += err;

	*changed_out = changed;
	return 0;
}

/* ---------------------------------------------------------------------- */
/* UART APDMA (MT6785) legacy DT normalization                             */
/* ---------------------------------------------------------------------- */

#define BEGONIA_UART_DMA_PATH	"/dma-controller@11000880"
/* MT6785 root has #address-cells = 2 and #size-cells = 2. */
#define BEGONIA_UART_DMA_WORDS	4

static int __init begonia_find_uart_dma(const void *fdt)
{
	int node;

	node = fdt_path_offset(fdt, BEGONIA_UART_DMA_PATH);
	if (node >= 0)
		return node;
	return fdt_node_offset_by_compatible(fdt, -1,
					     "mediatek,mt6577-uart-dma");
}

static bool __init begonia_uart_dma_33bits(const void *fdt, int node)
{
	const void *p;
	__be32 be;
	int len;

	p = fdt_getprop(fdt, node, "dma-bits", &len);
	if (!p || len != (int)sizeof(be))
		return false;
	memcpy(&be, p, sizeof(be));
	return be32_to_cpu(be) >= 33;
}

static bool __init begonia_uart_dma_needs_normalize(const void *fdt)
{
	int node = begonia_find_uart_dma(fdt);

	if (node < 0)
		return false;
	if (!fdt_getprop(fdt, node, "dma-requests", NULL))
		return true;
	if (begonia_uart_dma_33bits(fdt, node) &&
	    !fdt_getprop(fdt, node, "mediatek,dma-33bits", NULL))
		return true;
	return false;
}

/*
 * The 5.15 mtk-uart-apdma driver defaults to 8 request lines while the
 * vendor DT only describes 4 (reg and interrupts), so probe fails unless
 * "dma-requests" says 4.  Also translate the vendor "dma-bits" width into
 * the upstream "mediatek,dma-33bits" flag.  Without these the APDMA
 * controller never probes and fw_devlink keeps both mt6577-uart ports
 * deferred forever (-EPROBE_DEFER / -517).
 */
static int __init begonia_uart_dma_normalize(void *fdt, int *changed_out)
{
	int node, rlen, err, changed = 0;
	const void *reg;
	__be32 be;
	u32 count;

	*changed_out = 0;
	node = begonia_find_uart_dma(fdt);
	if (node < 0)
		return 0;

	reg = fdt_getprop(fdt, node, "reg", &rlen);
	if (!reg || rlen <= 0 || (rlen % (BEGONIA_UART_DMA_WORDS * 4))) {
		begonia_diag(1, "%s: UART: APDMA reg property missing/malformed (len=%d)\n",
		       BEGONIA_DT_TAG, rlen);
		return -EINVAL;
	}
	count = rlen / (BEGONIA_UART_DMA_WORDS * 4);
	if (!count || count > 32) {
		begonia_diag(1, "%s: UART: APDMA reg channel count out of range (%u)\n",
		       BEGONIA_DT_TAG, count);
		return -EINVAL;
	}

	if (!fdt_getprop(fdt, node, "dma-requests", NULL)) {
		be = cpu_to_be32(count);
		err = fdt_setprop(fdt, node, "dma-requests", &be,
				  sizeof(be));
		if (err)
			return err;
		changed = 1;
		begonia_diag(2, "%s: UART: APDMA dma-requests=%u added\n",
		       BEGONIA_DT_TAG, count);
	}
	if (begonia_uart_dma_33bits(fdt, node) &&
	    !fdt_getprop(fdt, node, "mediatek,dma-33bits", NULL)) {
		err = fdt_setprop_empty(fdt, node, "mediatek,dma-33bits");
		if (err)
			return err;
		changed = 1;
		begonia_diag(2, "%s: UART: APDMA mediatek,dma-33bits added\n",
		       BEGONIA_DT_TAG);
	}
	*changed_out = changed;
	return 0;
}

/* ---------------------------------------------------------------------- */
/* USB gadget (MT6785) legacy DT normalization (P3-D.0, optional)         */
/* ---------------------------------------------------------------------- */

#ifdef CONFIG_BEGONIA_USB_DT_COMPAT

#define BEGONIA_USB_MTU3_PATH	"/mtu3_0@11200000"

static int __init begonia_find_mtu3(const void *fdt)
{
	int node;

	node = fdt_path_offset(fdt, BEGONIA_USB_MTU3_PATH);
	if (node >= 0)
		return node;
	node = fdt_node_offset_by_compatible(fdt, -1, "mediatek,mt6785-mtu3");
	if (node >= 0)
		return node;
	return fdt_node_offset_by_compatible(fdt, -1, "mediatek,mtu3");
}

/* Return true when the mtu3 node has a "clock-names" entry named "rel_clk". */
static bool __init begonia_usb_has_rel_clk(const void *fdt, int node)
{
	const char *cur, *p, *end;
	int len;

	cur = fdt_getprop(fdt, node, "clock-names", &len);
	if (!cur || len <= 0)
		return false;
	p = cur;
	end = cur + len;
	while (p < end) {
		const char *nul = memchr(p, 0, end - p);

		if (!nul)
			break;
		if (!strcmp(p, "rel_clk"))
			return true;
		p = nul + 1;
	}
	return false;
}

/*
 * The vendor mtu3 node names its second clock "rel_clk"; the 5.15 mtusb
 * driver requests "ref_ck" (mtu3_plat.c get_ssusb_rscs).  Rename only that
 * entry, keeping the property length and the other entries intact.
 */
static int __init begonia_usb_fix_clock_names(void *fdt, int node,
					      int *changed_out)
{
	const char *cur;
	int len, pos = 0, outlen = 0, err;
	char buf[128];

	*changed_out = 0;
	cur = fdt_getprop(fdt, node, "clock-names", &len);
	if (!cur || len <= 0)
		return 0;
	/* Validate NUL termination of every string first. */
	for (pos = 0; pos < len; ) {
		const char *s = cur + pos;
		const char *nul = memchr(s, 0, len - pos);

		if (!nul) {
			begonia_diag(1, "%s: USB: mtu3 clock-names malformed\n",
				     BEGONIA_DT_TAG);
			return -EINVAL;
		}
		pos += (int)(nul - s) + 1;
	}
	if (!begonia_usb_has_rel_clk(fdt, node))
		return 0;

	if (len > (int)sizeof(buf))
		return -ENOSPC;
	for (pos = 0; pos < len; ) {
		const char *s = cur + pos;
		int sl = (int)strlen(s) + 1;
		char tmp[16];
		const char *out = s;
		int ol = sl;

		if (!strcmp(s, "rel_clk")) {
			memcpy(tmp, "ref_ck", sizeof("ref_ck"));
			out = tmp;
			ol = (int)sizeof("ref_ck");
		}
		if (outlen + ol > (int)sizeof(buf))
			return -ENOSPC;
		memcpy(buf + outlen, out, ol);
		outlen += ol;
		pos += sl;
	}
	err = fdt_setprop(fdt, node, "clock-names", buf, outlen);
	if (err)
		return err;
	*changed_out = 1;
	begonia_diag(2, "%s: USB: mtu3 clock-names rel_clk renamed to ref_ck\n",
		     BEGONIA_DT_TAG);
	return 0;
}

static int __init begonia_find_regulator_by_name(const void *fdt,
						 const char *name)
{
	int node = -1;
	int len = (int)strlen(name) + 1;

	for (;;) {
		node = fdt_node_offset_by_prop_value(fdt, node,
						     "regulator-name",
						     name, len);
		if (node < 0)
			return node;
		if (fdt_get_phandle(fdt, node) > 0)
			return node;
	}
}

static bool __init begonia_usb_needs_normalize(const void *fdt)
{
	int node;
	const char *mode;
	int len;

	node = begonia_find_mtu3(fdt);
	if (node < 0)
		return false;
	if (begonia_usb_has_rel_clk(fdt, node))
		return true;
	mode = fdt_getprop(fdt, node, "dr_mode", &len);
	if (!mode || len <= 0 || mode[len - 1] != '\0' ||
	    strcmp(mode, "peripheral"))
		return true;
	if (!fdt_getprop(fdt, node, "vusb33-supply", NULL) &&
	    begonia_find_regulator_by_name(fdt, "vusb") >= 0)
		return true;
	if (!fdt_getprop(fdt, node, "va09-supply", NULL) &&
	    begonia_find_regulator_by_name(fdt, "va09") >= 0)
		return true;
	if (fdt_getprop(fdt, node, "extcon", NULL))
		return true;
	mode = fdt_getprop(fdt, node, "maximum-speed", &len);
	if (!mode || len <= 0 || mode[len - 1] != '\0' ||
	    strcmp(mode, "high-speed"))
		return true;
	return false;
}

/*
 * Normalize the vendor mtu3 controller node for the 5.15 mtu3 driver in
 * gadget-only (ADB) mode:
 *  - clock-names: vendor "rel_clk" -> upstream "ref_ck";
 *  - vusb33-supply: upstream supply name for the vendor "vusb" rail
 *    (ldo_vusb); the phandle is resolved through the regulator-name
 *    property so it follows the cloned mt6359 regulator node;
 *  - dr_mode = "peripheral": upstream mtu3 parses OTG/host resources
 *    (vbus regulator, extcon) before the gadget-only override, and the
 *    vendor extcon/Type-C drivers have no 5.15 equivalent;
 *  - va09-supply: MT6785 mtu3 v2 power sequence enables the va09 rail;
 *  - extcon: removed because the vendor mediatek,extcon-usb provider has
 *    no 5.15 driver and the fw_devlink supplier link would stay dormant;
 *  - maximum-speed = "high-speed": USB2.0 device-mode bring-up only.
 * The compatible string is deliberately NOT rewritten: the MT6785 mtu3
 * is the v2 IP handled by the vendor driver, and the 5.15 upstream mtu3
 * driver does not claim this compatible yet.
 */
static int __init begonia_usb_normalize(void *fdt, int *changed_out)
{
	int node, err, changed = 0, r;
	const char *mode;
	int len;

	*changed_out = 0;
	node = begonia_find_mtu3(fdt);
	if (node < 0)
		return 0;

	err = begonia_usb_fix_clock_names(fdt, node, &r);
	if (err < 0)
		return err;
	changed += r;

	node = begonia_find_mtu3(fdt);
	if (node >= 0 && !fdt_getprop(fdt, node, "vusb33-supply", NULL)) {
		int rail = begonia_find_regulator_by_name(fdt, "vusb");

		if (rail >= 0) {
			u32 ph = fdt_get_phandle(fdt, rail);

			if (ph > 0 && ph < 0xfffffffdU) {
				__be32 be = cpu_to_be32(ph);

				err = fdt_setprop(fdt, node, "vusb33-supply",
						  &be, sizeof(be));
				if (err)
					return err;
				changed++;
				begonia_diag(2, "%s: USB: mtu3 vusb33-supply = <0x%x> added\n",
					     BEGONIA_DT_TAG, ph);
			}
		} else {
			begonia_diag(2, "%s: USB: no vusb regulator rail found, vusb33-supply not added\n",
				     BEGONIA_DT_TAG);
		}
	}

	node = begonia_find_mtu3(fdt);
	if (node >= 0) {
		mode = fdt_getprop(fdt, node, "dr_mode", &len);
		if (!mode || len <= 0 || mode[len - 1] != '\0' ||
		    strcmp(mode, "peripheral")) {
			err = fdt_setprop_string(fdt, node, "dr_mode",
						 "peripheral");
			if (err)
				return err;
			changed++;
			begonia_diag(2, "%s: USB: mtu3 dr_mode normalized to peripheral\n",
				     BEGONIA_DT_TAG);
		}
	}

	node = begonia_find_mtu3(fdt);
	if (node >= 0 && !fdt_getprop(fdt, node, "va09-supply", NULL)) {
		int rail = begonia_find_regulator_by_name(fdt, "va09");

		if (rail >= 0) {
			u32 ph = fdt_get_phandle(fdt, rail);

			if (ph > 0 && ph < 0xfffffffdU) {
				__be32 be = cpu_to_be32(ph);

				err = fdt_setprop(fdt, node, "va09-supply",
						  &be, sizeof(be));
				if (err)
					return err;
				changed++;
				begonia_diag(2, "%s: USB: mtu3 va09-supply = <0x%x> added\n",
					     BEGONIA_DT_TAG, ph);
			}
		} else {
			begonia_diag(2, "%s: USB: no va09 regulator rail found, va09-supply not added\n",
				     BEGONIA_DT_TAG);
		}
	}

	node = begonia_find_mtu3(fdt);
	if (node >= 0 && fdt_getprop(fdt, node, "extcon", NULL)) {
		err = fdt_delprop(fdt, node, "extcon");
		if (err)
			return err;
		changed++;
		begonia_diag(2, "%s: USB: mtu3 extcon property removed (no 5.15 extcon provider)\n",
			     BEGONIA_DT_TAG);
	}

	node = begonia_find_mtu3(fdt);
	if (node >= 0) {
		mode = fdt_getprop(fdt, node, "maximum-speed", &len);
		if (!mode || len <= 0 || mode[len - 1] != '\0' ||
		    strcmp(mode, "high-speed")) {
			err = fdt_setprop_string(fdt, node, "maximum-speed",
						 "high-speed");
			if (err)
				return err;
			changed++;
			begonia_diag(2, "%s: USB: mtu3 maximum-speed set to high-speed\n",
				     BEGONIA_DT_TAG);
		}
	}

	*changed_out = changed;
	return 0;
}

#else /* !CONFIG_BEGONIA_USB_DT_COMPAT */

static bool __init begonia_usb_needs_normalize(const void *fdt)
{
	return false;
}

static int __init begonia_usb_normalize(void *fdt, int *changed_out)
{
	*changed_out = 0;
	return 0;
}

#endif /* CONFIG_BEGONIA_USB_DT_COMPAT */

/*
 * P3-E.0 (Route A temporary display): expose the framebuffer handed over by
 * LK (raw /chosen/atag,videolfb tag: fb_base 0x7d9b0000, vram 0x2250000,
 * islcmfound=1, CSOT NT36672A panel) as a root-level simple-framebuffer node
 * for the 5.15 simpledrm driver.  The reservation mblock-15-framebuffer in
 * /reserved-memory already covers the same range.  The structure fields are
 * little-endian raw bytes; the numeric values are validated before use.
 * stride/format are the best vendor-kernel-derived candidates (32-px line
 * alignment, R@0/G@8/B@16/A@24) and remain unproven until hardware test.
 */
#if defined(CONFIG_BEGONIA_DISPLAY_COMPAT) && defined(CONFIG_DRM_SIMPLEDRM)
#define BEGONIA_FB_NODE_NAME	"framebuffer@7d9b0000"
#define BEGONIA_FB_BASE		0x7d9b0000ULL
#define BEGONIA_FB_SIZE		0x2250000U
#define BEGONIA_FB_WIDTH	1080
#define BEGONIA_FB_HEIGHT	2340
#define BEGONIA_FB_STRIDE	4352
#define BEGONIA_FB_FORMAT	"a8b8g8r8"

static u32 __init begonia_read_le32(const u8 *p)
{
	return (u32)p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) |
	       ((u32)p[3] << 24);
}

static bool __init begonia_display_needs_normalize(const void *fdt)
{
	int chosen, len;
	const u8 *atag;

	if (fdt_path_offset(fdt, "/" BEGONIA_FB_NODE_NAME) >= 0)
		return false;
	chosen = fdt_path_offset(fdt, "/chosen");
	if (chosen < 0)
		return false;
	atag = fdt_getprop(fdt, chosen, "atag,videolfb", &len);
	return atag && len >= 20;
}

static int __init begonia_display_normalize(void *fdt, int *changed_out)
{
	int chosen, root, node, len, err;
	const u8 *atag;
	__be32 reg[4];
	u32 w = cpu_to_be32(BEGONIA_FB_WIDTH);
	u32 h = cpu_to_be32(BEGONIA_FB_HEIGHT);
	u32 stride = cpu_to_be32(BEGONIA_FB_STRIDE);
	u64 fb_base, vram;

	*changed_out = 0;
	chosen = fdt_path_offset(fdt, "/chosen");
	if (chosen < 0)
		return -ENOENT;
	atag = fdt_getprop(fdt, chosen, "atag,videolfb", &len);
	if (!atag || len < 20)
		return -EINVAL;

	fb_base = (u64)begonia_read_le32(atag) |
		  ((u64)begonia_read_le32(atag + 4) << 32);
	vram = begonia_read_le32(atag + 16);
	if (begonia_read_le32(atag + 8) != 1 ||
	    fb_base != BEGONIA_FB_BASE || vram != BEGONIA_FB_SIZE)
		return -EINVAL;

	root = fdt_path_offset(fdt, "/");
	if (root < 0)
		return root;
	if (fdt_subnode_offset(fdt, root, BEGONIA_FB_NODE_NAME) >= 0)
		return 0;

	node = fdt_add_subnode(fdt, root, BEGONIA_FB_NODE_NAME);
	if (node < 0)
		return node;

	reg[0] = 0;
	reg[1] = cpu_to_be32((u32)fb_base);
	reg[2] = 0;
	reg[3] = cpu_to_be32((u32)vram);
	err = fdt_setprop(fdt, node, "compatible", "simple-framebuffer",
			  sizeof("simple-framebuffer"));
	if (err)
		return err;
	err = fdt_setprop(fdt, node, "reg", reg, sizeof(reg));
	if (err)
		return err;
	err = fdt_setprop(fdt, node, "width", &w, sizeof(w));
	if (err)
		return err;
	err = fdt_setprop(fdt, node, "height", &h, sizeof(h));
	if (err)
		return err;
	err = fdt_setprop(fdt, node, "stride", &stride, sizeof(stride));
	if (err)
		return err;
	err = fdt_setprop_string(fdt, node, "format", BEGONIA_FB_FORMAT);
	if (err)
		return err;

	*changed_out = 1;
	return 0;
}
#else /* !BEGONIA_DISPLAY_COMPAT or DRM_SIMPLEDRM not built */
static bool __init begonia_display_needs_normalize(const void *fdt)
{
	return false;
}

static int __init begonia_display_normalize(void *fdt, int *changed_out)
{
	*changed_out = 0;
	return 0;
}
#endif /* CONFIG_BEGONIA_DISPLAY_COMPAT && CONFIG_DRM_SIMPLEDRM */

/*
 * The vendor 4.14 DT names the TOPRGU node "mediatek,toprgu", which no
 * 5.15 driver matches (drivers/watchdog/mtk_wdt.c knows mt2712/mt6589/
 * mt8183/mt8192/mt8195).  The MT6785 TOPRGU uses the same generic
 * register layout as mt6589 (WDT_MODE 0x00, WDT_LENGTH 0x04, WDT_RST
 * 0x08, WDT_SWRST 0x14, WDT_SWSYSRST 0x18; vendor 4.14 mtk_wdt_v2.c
 * agrees) and the in-tree mt6785.dtsi already uses "mediatek,mt6589-wdt"
 * for this node.  Without a bound driver the bootloader-enabled watchdog
 * is never pinged once Linux runs; CONFIG_WATCHDOG_HANDLE_BOOT_ENABLED
 * only takes over through watchdog_dev_register() when a driver binds.
 */
static int __init begonia_wdt_normalize(void *fdt, int *changed_out)
{
	int node, err;

	node = fdt_node_offset_by_compatible(fdt, -1, "mediatek,toprgu");
	if (node < 0)
		node = fdt_path_offset(fdt, "/toprgu@10007000");
	if (node < 0)
		return 0;
	err = begonia_append_compat(fdt, node, "mediatek,mt6589-wdt");
	if (err < 0)
		return err;
	if (err)
		*changed_out = 1;
	return 0;
}

static bool __init begonia_wdt_needs_normalize(const void *fdt)
{
	int node, len;
	const void *compat;

	node = fdt_node_offset_by_compatible(fdt, -1, "mediatek,toprgu");
	if (node < 0)
		node = fdt_path_offset(fdt, "/toprgu@10007000");
	if (node < 0)
		return false;
	compat = fdt_getprop(fdt, node, "compatible", &len);
	if (!compat || len <= 0)
		return false;
	return !begonia_dt_compat_has(compat, len, "mediatek,mt6589-wdt");
}

/*
 * The vendor DT names the PMIC RTC child "mediatek,mt6359-rtc", but the 5.15
 * mt6397 MFD cell and rtc-mt6397 driver both match "mediatek,mt6358-rtc".
 * Append the mainline compatible while keeping the vendor entry so the MFD
 * creates the RTC child device and the RTC driver can bind.
 */
static int __init begonia_rtc_normalize(void *fdt, int *changed_out)
{
	int pmic, node, err;

	pmic = begonia_find_pmic(fdt);
	if (pmic < 0)
		return 0;
	node = fdt_subnode_offset(fdt, pmic, "mt6359_rtc");
	if (node < 0)
		node = fdt_node_offset_by_compatible(fdt, pmic, "mediatek,mt6359-rtc");
	if (node < 0)
		return 0;
	err = begonia_append_compat(fdt, node, "mediatek,mt6358-rtc");
	if (err < 0)
		return err;
	if (err)
		*changed_out = 1;
	return 0;
}

static bool __init begonia_rtc_needs_normalize(const void *fdt)
{
	int pmic, node, len;
	const void *compat;

	pmic = begonia_find_pmic(fdt);
	if (pmic < 0)
		return false;
	node = fdt_subnode_offset(fdt, pmic, "mt6359_rtc");
	if (node < 0)
		node = fdt_node_offset_by_compatible(fdt, pmic, "mediatek,mt6359-rtc");
	if (node < 0)
		return false;
	compat = fdt_getprop(fdt, node, "compatible", &len);
	if (!compat || len <= 0)
		return false;
	return !begonia_dt_compat_has(compat, len, "mediatek,mt6358-rtc");
}

/*
 * Touch pinctrl ownership (P3-C.30).
 *
 * The vendor 4.14 DTS puts the two Novatek pinctrl states on the
 * "novatek,NVT-ts-spi" platform node (/ts_novatek) and binds the vendor
 * driver to that node; its SPI transfers use a separate xiaomi,spi-for-tp
 * child.  The 5.15 xiaomi-spi-tp driver instead binds the SPI child, while
 * nvt_ts_spi.c still asks devm_pinctrl_get(ts->dev) for the touch device's
 * states.  Only the three pinctrl binding properties belong on the consumer:
 * reset/irq GPIOs, supplies, controller configuration and firmware choices
 * are deliberately not copied or rewritten here.
 *
 * Require the exact retained DT topology and compatible strings.  The root
 * must own all three expected properties (names: pmx_ts_active followed by
 * pmx_ts_suspend; two phandles in each state) and every referenced phandle
 * must resolve to exactly one FDT node.  The SPI child must own none of the
 * three before we add them.  Canonical identical properties are idempotent;
 * an already copied legacy payload is still checked for state sanitation.
 * Partial or conflicting child ownership is never overwritten.  A failure
 * after the first property write restores the caller's FDT snapshot.
 *
 * P3-C.31: the retained vendor active states use the historical numeric
 * bias argument <11>.  MT6785 accepts only 0/1 for these PU/PD fields; 11
 * becomes -EINVAL before any bias register write.  Canonicalize only the
 * two active pull arguments to <1>, preserving their pull direction.
 * The four states also carry slew-rate=<0>, but MT6785 aliases SR to DIR;
 * remove only a verified zero-valued slew-rate property from those states.
 * Every structure and value is checked before the first mutation, and all
 * mutations share one complete FDT rollback snapshot.  No GPIO value or
 * unrelated pinctrl property is changed.
 *
 * The entire ownership copy and sanitizer are compiled out when the NVT
 * driver is disabled.  In particular, the combined-safe build has no Touch
 * DT mutation path, while its USB/display and other compat fixups remain.
 */
#if defined(CONFIG_TOUCHSCREEN_NOVATEK_NVT_TS) && \
	!defined(CONFIG_BEGONIA_TOUCH_HW_ISOLATION)

/* Built-in consumer only. Fail closed on every early exit or lost commit. */
#ifdef BEGONIA_HOST_TEST
static int begonia_touch_dt_status = -ENODEV;
#else
int begonia_touch_dt_status __ro_after_init = -ENODEV;
#endif

static const char begonia_touch_pinctrl_names[] =
	"pmx_ts_active\0pmx_ts_suspend";

static const char * const begonia_touch_pinctrl_props[] = {
	"pinctrl-names",
	"pinctrl-0",
	"pinctrl-1",
};

enum begonia_touch_state_role {
	BEGONIA_TOUCH_INT_ACTIVE,
	BEGONIA_TOUCH_RESET_ACTIVE,
	BEGONIA_TOUCH_INT_SUSPEND,
	BEGONIA_TOUCH_RESET_SUSPEND,
	BEGONIA_TOUCH_STATE_COUNT,
};

static const char * const begonia_touch_state_names[] = {
	"ts_int_active",
	"ts_reset_active",
	"ts_int_suspend",
	"ts_reset_suspend",
};

struct begonia_touch_state_plan {
	u32 phandle;
	bool rewrite_bias;
	bool drop_slew;
};

struct begonia_touch_states_plan {
	struct begonia_touch_state_plan state[BEGONIA_TOUCH_STATE_COUNT];
};

static bool __init begonia_touch_node_available(const void *fdt, int node)
{
	const char *status;
	int len;

	status = fdt_getprop(fdt, node, "status", &len);
	if (!status || len <= 0)
		return true;
	if (status[len - 1] != '\0')
		return false;
	return !strcmp(status, "ok") || !strcmp(status, "okay");
}

static bool __init begonia_touch_pinctrl_endpoints(const void *fdt,
						   int *root_out,
						   int *child_out)
{
	const void *compat, *reg;
	int root, bus, child, len;

	root = fdt_path_offset(fdt, "/ts_novatek");
	if (root < 0 || !begonia_touch_node_available(fdt, root))
		return false;
	compat = fdt_getprop(fdt, root, "compatible", &len);
	if (!begonia_dt_compat_has(compat, len, "novatek,NVT-ts-spi"))
		return false;

	bus = fdt_path_offset(fdt, "/spi5@11019000");
	if (bus < 0 || !begonia_touch_node_available(fdt, bus))
		return false;
	compat = fdt_getprop(fdt, bus, "compatible", &len);
	if (!begonia_dt_compat_has(compat, len, "mediatek,mt6765-spi"))
		return false;
	child = fdt_subnode_offset(fdt, bus, "touch_spi@0");
	if (child < 0 || !begonia_touch_node_available(fdt, child))
		return false;
	compat = fdt_getprop(fdt, child, "compatible", &len);
	if (!begonia_dt_compat_has(compat, len, "xiaomi,spi-for-tp"))
		return false;
	reg = fdt_getprop(fdt, child, "reg", &len);
	if (!reg || len != (int)sizeof(u32) ||
	    fdt32_to_cpu(*(const __be32 *)reg) != 0)
		return false;

	*root_out = root;
	*child_out = child;
	return true;
}

static unsigned int __init begonia_touch_pinctrl_mask(const void *fdt,
						       int node)
{
	unsigned int mask = 0;
	unsigned int i;
	int len;

	for (i = 0; i < ARRAY_SIZE(begonia_touch_pinctrl_props); i++) {
		if (fdt_getprop(fdt, node, begonia_touch_pinctrl_props[i],
				&len))
			mask |= 1U << i;
	}
	return mask;
}

static bool __init begonia_touch_pinctrl_equal(const void *fdt, int root,
					       int child)
{
	unsigned int i;
	int root_len, child_len;
	const void *root_prop, *child_prop;

	for (i = 0; i < ARRAY_SIZE(begonia_touch_pinctrl_props); i++) {
		root_prop = fdt_getprop(fdt, root,
				       begonia_touch_pinctrl_props[i], &root_len);
		child_prop = fdt_getprop(fdt, child,
					begonia_touch_pinctrl_props[i], &child_len);
		if (!root_prop || !child_prop || root_len != child_len ||
		    memcmp(root_prop, child_prop, root_len))
			return false;
	}
	return true;
}

static bool __init begonia_touch_phandle_unique(const void *fdt, u32 phandle)
{
	int node = -1, matches = 0;

	if (!phandle)
		return false;
	while ((node = fdt_next_node(fdt, node, NULL)) >= 0) {
		if (fdt_get_phandle(fdt, node) == phandle && ++matches > 1)
			return false;
	}
	return matches == 1;
}

/*
 * Validate one referenced pinctrl state without writing.  The retained
 * sources use a state node containing one pins_cmd_dat child.  Only the
 * property set emitted by those sources is recognized; anything else is
 * left byte-for-byte untouched.  In particular this is not a general DT
 * canonicalizer and never infers a pin from a mux number.
 */
static int __init begonia_touch_state_plan_one(
	const void *fdt, int pinctrl, unsigned int role,
	struct begonia_touch_state_plan *plan)
{
	const char *expected_bias, *name, *value;
	const __be32 *cell;
	int node, child, next, property;
	int len;
	u32 expected_pinmux;
	bool seen_pinmux = false, seen_bias = false;
	bool seen_output_high = false, seen_output_low = false;

	node = fdt_node_offset_by_phandle(fdt, plan->phandle);
	if (node < 0 || fdt_parent_offset(fdt, node) != pinctrl)
		return -EINVAL;
	name = fdt_get_name(fdt, node, NULL);
	if (!name || strcmp(name, begonia_touch_state_names[role]))
		return -EINVAL;

	/* A wrapper may carry only redundant phandle metadata. */
	fdt_for_each_property_offset(property, fdt, node) {
		value = fdt_getprop_by_offset(fdt, property, &name, &len);
		if (!value || len != (int)sizeof(u32) ||
		    (strcmp(name, "phandle") && strcmp(name, "linux,phandle")))
			return -EINVAL;
		cell = (const __be32 *)value;
		if (fdt32_to_cpu(*cell) != plan->phandle)
			return -EINVAL;
	}

	child = fdt_first_subnode(fdt, node);
	if (child < 0)
		return -EINVAL;
	name = fdt_get_name(fdt, child, NULL);
	if (!name || strcmp(name, "pins_cmd_dat"))
		return -EINVAL;
	next = fdt_next_subnode(fdt, child);
	if (next != -FDT_ERR_NOTFOUND || fdt_first_subnode(fdt, child) >= 0)
		return -EINVAL;

	switch (role) {
	case BEGONIA_TOUCH_INT_ACTIVE:
		expected_pinmux = 0x100;
		expected_bias = "bias-pull-down";
		break;
	case BEGONIA_TOUCH_RESET_ACTIVE:
		expected_pinmux = 0x200;
		expected_bias = "bias-pull-up";
		break;
	case BEGONIA_TOUCH_INT_SUSPEND:
		expected_pinmux = 0x100;
		expected_bias = "bias-disable";
		break;
	case BEGONIA_TOUCH_RESET_SUSPEND:
		expected_pinmux = 0x200;
		expected_bias = "bias-disable";
		break;
	default:
		return -EINVAL;
	}

	fdt_for_each_property_offset(property, fdt, child) {
		value = fdt_getprop_by_offset(fdt, property, &name, &len);
		if (!value)
			return -EINVAL;
		if (!strcmp(name, "pinmux")) {
			if (seen_pinmux || len != (int)sizeof(u32))
				return -EINVAL;
			cell = (const __be32 *)value;
			if (fdt32_to_cpu(*cell) != expected_pinmux)
				return -EINVAL;
			seen_pinmux = true;
		} else if (!strcmp(name, expected_bias)) {
			if (seen_bias)
				return -EINVAL;
			seen_bias = true;
			if (!strcmp(name, "bias-disable")) {
				if (len != 0)
					return -EINVAL;
			} else {
				u32 arg;

				if (len != (int)sizeof(u32))
					return -EINVAL;
				cell = (const __be32 *)value;
				arg = fdt32_to_cpu(*cell);
				if (arg == 11)
					plan->rewrite_bias = true;
				else if (arg != 1)
					return -EINVAL;
			}
		} else if (!strcmp(name, "slew-rate")) {
			if (plan->drop_slew || len != (int)sizeof(u32))
				return -EINVAL;
			cell = (const __be32 *)value;
			if (fdt32_to_cpu(*cell) != 0)
				return -EINVAL;
			plan->drop_slew = true;
		} else if (!strcmp(name, "output-high")) {
			if (seen_output_high || len != 0)
				return -EINVAL;
			seen_output_high = true;
		} else if (!strcmp(name, "output-low")) {
			if (seen_output_low || len != 0)
				return -EINVAL;
			seen_output_low = true;
		} else {
			return -EINVAL;
		}
	}
	if (!seen_pinmux || !seen_bias)
		return -EINVAL;
	switch (role) {
	case BEGONIA_TOUCH_RESET_ACTIVE:
		if (!seen_output_high || seen_output_low)
			return -EINVAL;
		break;
	case BEGONIA_TOUCH_RESET_SUSPEND:
		if (seen_output_high || !seen_output_low)
			return -EINVAL;
		break;
	default:
		if (seen_output_high || seen_output_low)
			return -EINVAL;
		break;
	}
	return 0;
}

/* Pure preflight: validate the consumer's four role bindings and payloads. */
static int __init begonia_touch_states_plan(const void *fdt, int root,
					    struct begonia_touch_states_plan *plan)
{
	const void *prop;
	const __be32 *cells;
	u32 refs[BEGONIA_TOUCH_STATE_COUNT];
	unsigned int i;
	int len, pinctrl;

	memset(plan, 0, sizeof(*plan));
	prop = fdt_getprop(fdt, root, "pinctrl-names", &len);
	if (!prop || len != (int)sizeof(begonia_touch_pinctrl_names) ||
	    memcmp(prop, begonia_touch_pinctrl_names, len))
		return -EINVAL;
	cells = fdt_getprop(fdt, root, "pinctrl-0", &len);
	if (!cells || len != 2 * (int)sizeof(u32))
		return -EINVAL;
	refs[BEGONIA_TOUCH_INT_ACTIVE] = fdt32_to_cpu(cells[0]);
	refs[BEGONIA_TOUCH_RESET_ACTIVE] = fdt32_to_cpu(cells[1]);
	cells = fdt_getprop(fdt, root, "pinctrl-1", &len);
	if (!cells || len != 2 * (int)sizeof(u32))
		return -EINVAL;
	refs[BEGONIA_TOUCH_INT_SUSPEND] = fdt32_to_cpu(cells[0]);
	refs[BEGONIA_TOUCH_RESET_SUSPEND] = fdt32_to_cpu(cells[1]);
	for (i = 0; i < BEGONIA_TOUCH_STATE_COUNT; i++) {
		if (!begonia_touch_phandle_unique(fdt, refs[i]))
			return -EINVAL;
		plan->state[i].phandle = refs[i];
	}

	pinctrl = begonia_find_pinctrl(fdt);
	if (pinctrl < 0)
		return -EINVAL;
	for (i = 0; i < BEGONIA_TOUCH_STATE_COUNT; i++) {
		if (begonia_touch_state_plan_one(fdt, pinctrl, i,
						 &plan->state[i]))
			return -EINVAL;
	}
	return 0;
}

static bool __init begonia_touch_pinctrl_needs_normalize(const void *fdt)
{
	int root, child;
	unsigned int root_mask, child_mask;
	struct begonia_touch_states_plan plan;
	unsigned int i;

	if (!begonia_touch_pinctrl_endpoints(fdt, &root, &child))
		return false;
	root_mask = begonia_touch_pinctrl_mask(fdt, root);
	child_mask = begonia_touch_pinctrl_mask(fdt, child);
	if (!root_mask)
		return false;
	if (!child_mask)
		return true;
	if (child_mask != (1U << ARRAY_SIZE(begonia_touch_pinctrl_props)) - 1U)
		return true;
	if (!begonia_touch_pinctrl_equal(fdt, root, child))
		return true;
	/* An already copied legacy payload can still need state sanitation. */
	if (begonia_touch_states_plan(fdt, root, &plan))
		return true;
	for (i = 0; i < BEGONIA_TOUCH_STATE_COUNT; i++)
		if (plan.state[i].rewrite_bias || plan.state[i].drop_slew)
			return true;
	return false;
}

static int __init begonia_touch_validate_final(const void *fdt, int err)
{
	int root, child;

	if (err)
		return err;
	/* needs_normalize alone also returns false for missing bindings. */
	if (!begonia_touch_pinctrl_endpoints(fdt, &root, &child))
		return -ENODEV;
	if (!begonia_touch_pinctrl_mask(fdt, root) ||
	    begonia_touch_pinctrl_needs_normalize(fdt))
		return -EINVAL;
	return 0;
}

static int __init begonia_touch_pinctrl_normalize(void *fdt,
						   int *changed_out)
{
	struct begonia_touch_states_plan plan;
	__be32 state0[2], state1[2];
	__be32 one;
	void *snap;
	unsigned int root_mask, child_mask, full_mask;
	unsigned int i, rewritten = 0, dropped = 0;
	int root, child, wrapper, size, err = 0;
	bool child_owned, mutated = false, copied = false;

	*changed_out = 0;
	if (!begonia_touch_pinctrl_endpoints(fdt, &root, &child))
		return 0;
	root_mask = begonia_touch_pinctrl_mask(fdt, root);
	child_mask = begonia_touch_pinctrl_mask(fdt, child);
	if (!root_mask)
		return 0;
	full_mask = (1U << ARRAY_SIZE(begonia_touch_pinctrl_props)) - 1U;
	child_owned = child_mask == full_mask &&
		      begonia_touch_pinctrl_equal(fdt, root, child);
	if (child_mask) {
		if (!child_owned) {
			begonia_diag(1, "%s: touch pinctrl child already owns conflicting/partial properties (mask=0x%x); unchanged\n",
				     BEGONIA_DT_TAG, child_mask);
			return -EEXIST;
		}
	}
	if (root_mask != full_mask) {
		begonia_diag(1, "%s: touch pinctrl root binding incomplete (mask=0x%x); unchanged\n",
			     BEGONIA_DT_TAG, root_mask);
		return -EINVAL;
	}

	if (begonia_touch_states_plan(fdt, root, &plan)) {
		begonia_diag(1, "%s: touch pinctrl states do not match the recognized vendor role/payload layout; unchanged\n",
			     BEGONIA_DT_TAG);
		return -EINVAL;
	}
	for (i = 0; i < BEGONIA_TOUCH_STATE_COUNT; i++) {
		if (plan.state[i].rewrite_bias || plan.state[i].drop_slew)
			mutated = true;
	}
	/* Canonical and already copied: no allocation and no writes. */
	if (child_owned && !mutated)
		return 0;

	size = fdt_totalsize(fdt);
	snap = memblock_alloc(size, 8);
	if (!snap)
		return -ENOMEM;
	memcpy(snap, fdt, size);

	/* Shared state payloads are validated above, then edited in place. */
	for (i = 0; i < BEGONIA_TOUCH_STATE_COUNT; i++) {
		if (!plan.state[i].rewrite_bias && !plan.state[i].drop_slew)
			continue;
		wrapper = fdt_node_offset_by_phandle(fdt,
						    plan.state[i].phandle);
		if (wrapper < 0) {
			err = -EINVAL;
			goto rollback;
		}
		child = fdt_first_subnode(fdt, wrapper);
		if (child < 0) {
			err = -EINVAL;
			goto rollback;
		}
		if (plan.state[i].drop_slew) {
			err = fdt_delprop(fdt, child, "slew-rate");
			if (err)
				goto rollback;
			dropped++;
		}
		if (plan.state[i].rewrite_bias) {
			/* Deleting a sibling property can move later offsets. */
			wrapper = fdt_node_offset_by_phandle(
				fdt, plan.state[i].phandle);
			child = wrapper >= 0 ?
				fdt_first_subnode(fdt, wrapper) : wrapper;
			if (child < 0) {
				err = -EINVAL;
				goto rollback;
			}
			one = cpu_to_be32(1);
			err = fdt_setprop(fdt, child,
				i == BEGONIA_TOUCH_INT_ACTIVE ?
				"bias-pull-down" : "bias-pull-up",
				&one, sizeof(one));
			if (err)
				goto rollback;
			rewritten++;
		}
	}

	/* The SPI consumer copy is a separate, optional mutation. */
	if (!child_mask) {
		if (!begonia_touch_pinctrl_endpoints(fdt, &root, &child)) {
			err = -EINVAL;
			goto rollback;
		}
		state0[0] = cpu_to_be32(plan.state[BEGONIA_TOUCH_INT_ACTIVE].phandle);
		state0[1] = cpu_to_be32(plan.state[BEGONIA_TOUCH_RESET_ACTIVE].phandle);
		state1[0] = cpu_to_be32(plan.state[BEGONIA_TOUCH_INT_SUSPEND].phandle);
		state1[1] = cpu_to_be32(plan.state[BEGONIA_TOUCH_RESET_SUSPEND].phandle);
		err = fdt_setprop(fdt, child, "pinctrl-names",
				  begonia_touch_pinctrl_names,
				  sizeof(begonia_touch_pinctrl_names));
		if (!err)
			err = fdt_setprop(fdt, child, "pinctrl-0", state0,
					  sizeof(state0));
		if (!err)
			err = fdt_setprop(fdt, child, "pinctrl-1", state1,
					  sizeof(state1));
		if (err)
			goto rollback;
		copied = true;
	}

	*changed_out = 1;
	begonia_diag(1, "%s: touch pinctrl normalized (copied=%u, bias arguments 11->1=%u, zero slew-rate removed=%u); pinmux/output properties untouched\n",
		     BEGONIA_DT_TAG, copied, rewritten, dropped);
	memblock_free_ptr(snap, size);
	return 0;

rollback:
	memcpy(fdt, snap, size);
	memblock_free_ptr(snap, size);
	if (err) {
		begonia_diag(1, "%s: touch pinctrl normalization failed (%d); rolled back\n",
			     BEGONIA_DT_TAG, err);
	}
	return err;
}
#else
/*
 * The native Touch driver is disabled, or the board isolation Kbuild gate
 * excludes it while the inherited legacy Kconfig symbol remains y.  Do not
 * scan, copy or sanitize any Touch property.  These stubs also keep the
 * shared caller's existing diagnostics tidy; no snapshot or Touch operation
 * is reachable.
 */
static bool __init begonia_touch_pinctrl_needs_normalize(const void *fdt)
{
	return false;
}

static int __init begonia_touch_pinctrl_normalize(void *fdt,
						   int *changed_out)
{
	*changed_out = 0;
	return 0;
}
#endif /* CONFIG_TOUCHSCREEN_NOVATEK_NVT_TS && !CONFIG_BEGONIA_TOUCH_HW_ISOLATION */

/*
 * MT6785 I2C controller compatibility (P3-C.21).
 *
 * The vendor 4.14 DT describes each SoC I2C controller as "mediatek,i2c"
 * with two register windows (controller + APDMA), two clocks (main, dma),
 * clock-div = 5 and an interrupt.  The 5.15 i2c-mt65xx driver has no
 * "mediatek,i2c" match and needs a SoC-specific compatible plus the v2
 * register/timing quirks; see mt6785_compat in drivers/i2c/busses/i2c-mt65xx.c.
 *
 * Only real SoC controllers in the 0x11005000..0x1101b000 register window
 * are candidates.  This excludes the single-reg i2c@1401e000 node, which
 * is not an MT6785 I2C controller and has no clocks, interrupts or DMA
 * window.  Nodes are patched in place through libfdt and the whole table is
 * restored from a snapshot if any append fails.
 */
static bool __init begonia_i2c_node_is_candidate(const void *fdt, int node)
{
	const void *compat, *reg, *clocks, *div, *irqs;
	int clen, reglen, clklen, divlen, irqlen;
	u32 base;

	compat = fdt_getprop(fdt, node, "compatible", &clen);
	if (!compat || !begonia_dt_compat_has(compat, clen, "mediatek,i2c"))
		return false;
	reg = fdt_getprop(fdt, node, "reg", &reglen);
	if (!reg || reglen != 32)
		return false;
	/* root #address-cells = 2: skip the high cell (must be zero). */
	if (fdt32_to_cpu(((const __be32 *)reg)[0]) != 0)
		return false;
	base = fdt32_to_cpu(((const __be32 *)reg)[1]);
	if (base < 0x11005000 || base > 0x1101b000)
		return false;
	clocks = fdt_getprop(fdt, node, "clocks", &clklen);
	if (!clocks || clklen != 16)
		return false;
	div = fdt_getprop(fdt, node, "clock-div", &divlen);
	if (!div || divlen != 4 || fdt32_to_cpu(*(const __be32 *)div) != 5)
		return false;
	irqs = fdt_getprop(fdt, node, "interrupts", &irqlen);
	if (!irqs || irqlen < 12)
		return false;
	return true;
}

static bool __init begonia_i2c_needs_normalize(const void *fdt)
{
	int node, len;
	const void *compat;

	for (node = fdt_next_node(fdt, -1, NULL); node >= 0;
	     node = fdt_next_node(fdt, node, NULL)) {
		if (!begonia_i2c_node_is_candidate(fdt, node))
			continue;
		compat = fdt_getprop(fdt, node, "compatible", &len);
		if (compat && len > 0 &&
		    !begonia_dt_compat_has(compat, len, "mediatek,mt6785-i2c"))
			return true;
	}
	return false;
}

#define BEGONIA_I2C_PATH_MAX	192
#define BEGONIA_I2C_CANDIDATES_MAX 16

static int __init begonia_i2c_normalize(void *fdt, int *changed_out)
{
	char (*paths)[BEGONIA_I2C_PATH_MAX];
	int node, count = 0, changed = 0, i, err, size;
	void *snap = NULL;

	size = fdt_totalsize(fdt);
	/* memblock is available here: the hook runs after paging_init.  The
	 * path table is transient bookkeeping (16 x 192 B) and is released
	 * before return, so it does not need to live on the 16 KB IRQ stack. */
	paths = memblock_alloc(sizeof(*paths) * BEGONIA_I2C_CANDIDATES_MAX, 8);
	if (!paths)
		return -ENOMEM;
	for (node = fdt_next_node(fdt, -1, NULL); node >= 0;
	     node = fdt_next_node(fdt, node, NULL)) {
		if (!begonia_i2c_node_is_candidate(fdt, node))
			continue;
		if (count >= BEGONIA_I2C_CANDIDATES_MAX) {
			err = -ENOSPC;
			goto out_free;
		}
		if (fdt_get_path(fdt, node, paths[count], sizeof(paths[count])) < 0) {
			err = -EINVAL;
			goto out_free;
		}
		count++;
	}
	if (!count) {
		err = 0;
		goto out_free;
	}

	snap = memblock_alloc(size, 8);
	if (!snap) {
		err = -ENOMEM;
		goto out_free;
	}
	memcpy(snap, fdt, size);

	for (i = 0; i < count; i++) {
		/* Re-resolve every node: an earlier append moves later nodes. */
		node = fdt_path_offset(fdt, paths[i]);
		if (node < 0) {
			err = node;
			goto rollback;
		}
		err = begonia_append_compat(fdt, node, "mediatek,mt6785-i2c");
		if (err < 0)
			goto rollback;
		if (err > 0)
			changed++;
	}
	memblock_free_ptr(snap, size);
	err = 0;
	goto out_free;

rollback:
	memcpy(fdt, snap, size);
	memblock_free_ptr(snap, size);
	changed = 0;
out_free:
	memblock_free_ptr(paths, sizeof(*paths) * BEGONIA_I2C_CANDIDATES_MAX);
	*changed_out = changed;
	return err;
}

static void __init begonia_dt_boot_fail_pending(int err)
{
	static const enum begonia_boot_subsystem pending[] = {
		BEGONIA_BOOT_SUBSYS_PINCTRL,
		BEGONIA_BOOT_SUBSYS_PMIC,
		BEGONIA_BOOT_SUBSYS_REGULATOR,
		BEGONIA_BOOT_SUBSYS_WATCHDOG,
		BEGONIA_BOOT_SUBSYS_UFS_PHY,
		BEGONIA_BOOT_SUBSYS_UFS_LINK,
		BEGONIA_BOOT_SUBSYS_UART,
		BEGONIA_BOOT_SUBSYS_MTU3,
		BEGONIA_BOOT_SUBSYS_DISPLAY,
	};
	struct begonia_boot_record rec;
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(pending); i++) {
		if (begonia_boot_state_get(pending[i], &rec))
			continue;
		if (rec.recorded && rec.state == BEGONIA_BOOT_INITIALIZING)
			begonia_boot_state_set(pending[i], BEGONIA_BOOT_FAILED, err,
					       "DT fixup aborted (errno %d); FDT not committed",
					       err);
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
	int ufs_present, ufs_phy_present, ufs_changed = 0, ufs_err = 0;
	int need_uart = 0, uart_changed = 0, uart_err = 0;
	int need_usb = 0, usb_changed = 0, usb_err = 0;
	int need_i2c = 0, i2c_changed = 0, i2c_err = 0;
	int touch_changed = 0, touch_err = 0;
	int need_display = 0, display_changed = 0;
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
	int need_drm = 0, drm_err = 0;
	bool drm_changed = false;
#endif
	int wdt_changed = 0, wdt_err = 0;
	int rtc_changed = 0, rtc_err = 0;
#ifdef CONFIG_BEGONIA_REGULATOR_SAFE
	int regsafe_changed = 0;
	int regsafe_err = 0;
#endif
	int fixup_err = 0, display_err = 0;
	int teei_changed = 0, teei_err = 0;
	bool committed = false;
	bool need_pinctrl = false, need_pmic = false, need_reg = false;
	bool need_teei = false;
	bool need_wdt = false;
	bool need_rtc = false;
	bool need_touch = false;
	bool need_regsafe = false;
	void *snap = NULL;
	const void *compat;
	int clen;
	u32 ph;
	unsigned int oldsize;

#if defined(CONFIG_TOUCHSCREEN_NOVATEK_NVT_TS) && \
	!defined(CONFIG_BEGONIA_TOUCH_HW_ISOLATION)
	begonia_touch_dt_status = -ENODEV;
#endif
	if (!fdt)
		return;
	if (!begonia_dt_is_mt6785(fdt))
		return;
	begonia_boot_state_stage(BEGONIA_BOOT_STAGE_EARLY);
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DT_FIXUP,
			       BEGONIA_BOOT_INITIALIZING, 0,
			       "early FDT fixup entered (size=%u)",
			       fdt_totalsize(fdt));
	begonia_boot_state_msg("DT: early fixup entered (oldsize=%u)",
			       fdt_totalsize(fdt));
	begonia_early_marker("BEGONIA-BOOT: phase=fixup_enter oldsize=%u\n",
			     fdt_totalsize(fdt));

	root = fdt_path_offset(fdt, "/");
	ac = fdt_address_cells(fdt, root);
	sc = fdt_size_cells(fdt, root);
	words = ac + sc;
	if (ac != 2 || sc != 2) {
		begonia_diag(1, "%s: unexpected root cells %d/%d, skipping\n",
			BEGONIA_DT_TAG, ac, sc);
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DT_FIXUP,
				       BEGONIA_BOOT_FAILED, -EINVAL,
				       "unexpected root cells %d/%d", ac, sc);
		begonia_boot_state_msg("DT: unexpected root cells %d/%d; skipped",
				       ac, sc);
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
		if (regulator >= 0) {
			const char *rname = fdt_get_name(fdt, regulator, NULL);

			if (!rname || strcmp(rname, "regulators"))
				need_reg = true;
		}
	} else {
		begonia_diag(2, "%s: no vendor mt6359 PMIC node found\n",
			BEGONIA_DT_TAG);
	}

	ufs_present = begonia_find_ufs_host(fdt) >= 0;
	ufs_phy_present = begonia_find_ufs_phy(fdt) >= 0;
	need_uart = begonia_uart_dma_needs_normalize(fdt);
	need_usb = begonia_usb_needs_normalize(fdt);
	need_display = begonia_display_needs_normalize(fdt);
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
	need_drm = begonia_display_dt_needs_normalize(fdt);
#endif
	need_wdt = begonia_wdt_needs_normalize(fdt);
	need_rtc = begonia_rtc_needs_normalize(fdt);
	need_i2c = begonia_i2c_needs_normalize(fdt);
	need_touch = begonia_touch_pinctrl_needs_normalize(fdt);
#ifdef CONFIG_BEGONIA_REGULATOR_SAFE
	need_regsafe = begonia_regulator_needs_protect(fdt);
#endif
#ifdef CONFIG_BEGONIA_TEEI
	/* P3-F.3.1: utos IRQ + microtrust,shared_mem reserved pool. */
	need_teei = begonia_teei_dt_needs_normalize(fdt);
#endif
	begonia_early_marker("BEGONIA-BOOT: phase=fixup_scan pinctrl=%d pmic=%d reg=%d uart=%d ufs=%d usb=%d\n",
			     need_pinctrl, need_pmic, need_reg, need_uart,
			     ufs_present, need_usb);
	begonia_early_marker("BEGONIA-BOOT: phase=touch_scan needed=%d\n",
			     need_touch);

	if (need_pinctrl)
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PINCTRL,
				       BEGONIA_BOOT_INITIALIZING, 0,
				       "building reg/reg-names from reg_bases");
	if (need_pmic)
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PMIC,
				       BEGONIA_BOOT_INITIALIZING, 0,
				       "adding mediatek,mt6359 compatible");
	if (need_reg)
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_REGULATOR,
				       BEGONIA_BOOT_INITIALIZING, 0,
				       "renaming regulator container to regulators");
	if (ufs_present) {
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_PHY,
				       BEGONIA_BOOT_INITIALIZING, 0,
				       "UFS PHY DT normalization pending");
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_LINK,
				       BEGONIA_BOOT_INITIALIZING, 0,
				       "waiting for UFS DT fixup");
	}
	if (need_uart)
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UART,
				       BEGONIA_BOOT_INITIALIZING, 0,
				       "UART APDMA DT normalization pending");
	if (need_usb)
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_MTU3,
				       BEGONIA_BOOT_INITIALIZING, 0,
				       "MTU3 gadget DT normalization pending");
	if (need_display)
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DISPLAY,
				       BEGONIA_BOOT_INITIALIZING, 0,
				       "simple-framebuffer DT normalization pending");
	if (need_wdt)
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_WATCHDOG,
				       BEGONIA_BOOT_INITIALIZING, 0,
				       "appending mt6589-wdt compatible");

	if (!need_pinctrl && !need_pmic && !need_reg && !ufs_present &&
	    !need_uart && !need_usb && !need_display && !need_wdt && !need_rtc &&
	    !need_i2c && !need_touch && !need_regsafe &&
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
	    !need_drm &&
#endif
	    !need_teei) {
		begonia_diag(2, "%s: DT already normalized, nothing to do\n",
			BEGONIA_DT_TAG);
		begonia_early_marker("BEGONIA-BOOT: phase=fixup_noop\n");
		goto fixup_done;
	}

	if (need_pinctrl) {
		reg_bases = fdt_getprop(fdt, pinctrl, "reg_bases", &len);
		if (!reg_bases || len != 8 * (int)sizeof(u32)) {
			begonia_diag(1, "%s: pinctrl reg_bases missing/unexpected (len=%d)\n",
				BEGONIA_DT_TAG, len);
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PINCTRL,
					       BEGONIA_BOOT_FAILED, -EINVAL,
					       "reg_bases missing/unexpected (len=%d)",
					       len);
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DT_FIXUP,
					       BEGONIA_BOOT_FAILED, -EINVAL,
					       "pinctrl reg_bases invalid");
			begonia_boot_state_msg("DT: pinctrl reg_bases invalid (len=%d); aborted",
					       len);
			begonia_dt_boot_fail_pending(-EINVAL);
			return;
		}
		reg_base_eint = fdt_getprop(fdt, pinctrl, "reg_base_eint",
					    &len);
		if (!reg_base_eint || len != (int)sizeof(u32)) {
			begonia_diag(1, "%s: pinctrl reg_base_eint missing/unexpected\n",
				BEGONIA_DT_TAG);
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PINCTRL,
					       BEGONIA_BOOT_FAILED, -EINVAL,
					       "reg_base_eint missing/unexpected");
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DT_FIXUP,
					       BEGONIA_BOOT_FAILED, -EINVAL,
					       "pinctrl reg_base_eint invalid");
			begonia_boot_state_msg("DT: pinctrl reg_base_eint invalid; aborted");
			begonia_dt_boot_fail_pending(-EINVAL);
			return;
		}

		nent = ARRAY_SIZE(begonia_pinctrl_names);
		if (nent * words > (int)ARRAY_SIZE(regbuf)) {
			begonia_diag(1, "%s: pinctrl reg buffer too small\n",
				BEGONIA_DT_TAG);
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PINCTRL,
					       BEGONIA_BOOT_FAILED, -E2BIG,
					       "reg buffer too small (%d entries)",
					       nent);
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DT_FIXUP,
					       BEGONIA_BOOT_FAILED, -E2BIG,
					       "pinctrl reg buffer too small");
			begonia_boot_state_msg("DT: pinctrl reg buffer too small; aborted");
			begonia_dt_boot_fail_pending(-E2BIG);
			return;
		}

		memset(regbuf, 0, sizeof(regbuf));
		for (i = 0; i < nent; i++) {
			if (i < 8)
				ph = be32_to_cpu(reg_bases[i]);
			else
				ph = be32_to_cpu(reg_base_eint[0]);

			reg = begonia_reg_for_phandle(fdt, ph, words, &rlen);
			if (!reg) {
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PINCTRL,
						       BEGONIA_BOOT_FAILED, -ENOENT,
						       "reg_bases phandle %u unresolved",
						       ph);
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DT_FIXUP,
						       BEGONIA_BOOT_FAILED, -ENOENT,
						       "pinctrl reg_bases phandle unresolved");
				begonia_boot_state_msg("DT: pinctrl reg_bases phandle %u unresolved; aborted",
						       ph);
				begonia_dt_boot_fail_pending(-ENOENT);
				return;
			}
			memcpy(&regbuf[i * words], reg, words * sizeof(u32));
		}

		for (i = 0; i < nent; i++) {
			const char *name = begonia_pinctrl_names[i];
			int l = strlen(name) + 1;

			if (nlen + l > (int)sizeof(namebuf)) {
				begonia_diag(1, "%s: pinctrl reg-names buffer too small\n",
					BEGONIA_DT_TAG);
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PINCTRL,
						       BEGONIA_BOOT_FAILED, -ENOSPC,
						       "reg-names buffer too small");
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DT_FIXUP,
						       BEGONIA_BOOT_FAILED, -ENOSPC,
						       "pinctrl reg-names buffer too small");
				begonia_boot_state_msg("DT: pinctrl reg-names buffer too small; aborted");
				begonia_dt_boot_fail_pending(-ENOSPC);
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
		begonia_diag(1, "%s: cannot allocate FDT copy (%d bytes)\n",
		       BEGONIA_DT_TAG, newsize);
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DT_FIXUP,
				       BEGONIA_BOOT_FAILED, -ENOMEM,
				       "cannot allocate FDT copy (%d bytes)",
				       newsize);
		begonia_boot_state_msg("DT: cannot allocate FDT copy (%d bytes)",
				       newsize);
		begonia_dt_boot_fail_pending(-ENOMEM);
		return;
	}

	err = fdt_open_into(fdt, newfdt, newsize);
	if (err) {
		begonia_diag(1, "%s: fdt_open_into failed (%d)\n", BEGONIA_DT_TAG, err);
		fixup_err = err;
		goto err_free;
	}

	if (need_pinctrl) {
		pinctrl = begonia_find_pinctrl(newfdt);
		if (pinctrl < 0) {
			begonia_diag(1, "%s: pinctrl node lost after copy\n",
			       BEGONIA_DT_TAG);
			fixup_err = -ENOENT;
			goto err_free;
		}
		err = fdt_setprop(newfdt, pinctrl, "reg", regbuf,
				  nent * words * (int)sizeof(u32));
		if (err) {
			begonia_diag(1, "%s: fdt_setprop(reg) failed (%d)\n",
			       BEGONIA_DT_TAG, err);
			fixup_err = err;
			goto err_free;
		}
		err = fdt_setprop(newfdt, pinctrl, "reg-names", namebuf, nlen);
		if (err) {
			begonia_diag(1, "%s: fdt_setprop(reg-names) failed (%d)\n",
			       BEGONIA_DT_TAG, err);
			fixup_err = err;
			goto err_free;
		}
	}

	if (need_pinctrl)
		begonia_early_marker("BEGONIA-BOOT: phase=pinctrl_done\n");

	if (need_touch) {
		touch_err = begonia_touch_pinctrl_normalize(newfdt,
							    &touch_changed);
		if (touch_err)
			begonia_diag(1, "%s: touch pinctrl normalization rejected or incomplete (%d); all Touch properties left unchanged\n",
				     BEGONIA_DT_TAG, touch_err);
		begonia_early_marker("BEGONIA-BOOT: phase=touch_done changed=%d err=%d\n",
				     touch_changed, touch_err);
	}

	if (need_pmic) {
		pmic = begonia_find_pmic(newfdt);
		if (pmic < 0) {
			begonia_diag(1, "%s: PMIC node lost after copy\n",
			       BEGONIA_DT_TAG);
			fixup_err = -ENOENT;
			goto err_free;
		}
		pmic_added = begonia_pmic_add_compat(newfdt, pmic);
		if (pmic_added < 0) {
			begonia_diag(1, "%s: adding PMIC compatible failed (%d)\n",
			       BEGONIA_DT_TAG, pmic_added);
			fixup_err = pmic_added;
			goto err_free;
		}
	}

	if (need_reg) {
		pmic = begonia_find_pmic(newfdt);
		regulator = begonia_find_regulator(newfdt, pmic);
		if (regulator < 0) {
			begonia_diag(1, "%s: regulator node lost after copy\n",
			       BEGONIA_DT_TAG);
			fixup_err = -ENOENT;
			goto err_free;
		}
		regs_cloned = begonia_convert_regulators(newfdt, pmic, regulator);
		if (regs_cloned < 0) {
			begonia_diag(1, "%s: regulator node conversion failed (%d)\n",
			       BEGONIA_DT_TAG, regs_cloned);
			fixup_err = regs_cloned;
			goto err_free;
		}
	}

#ifdef CONFIG_BEGONIA_REGULATOR_SAFE
	if (need_regsafe || need_reg) {
		regsafe_err = begonia_regulator_protect(newfdt, &regsafe_changed);
		if (regsafe_err) {
			begonia_diag(1, "%s: regulator always-on protection failed (%d)\n",
				     BEGONIA_DT_TAG, regsafe_err);
			regsafe_changed = 0;
		}
	}
#endif

#ifdef CONFIG_BEGONIA_MFG_RAILS
	if (regs_cloned > 0) {
		err = begonia_mfg_bind(newfdt);
		if (err == -EUCLEAN) {
			fixup_err = err;
			goto err_free;
		}
		if (err)
			begonia_diag(1, "%s: MFG supplies unchanged (%d)\n",
				     BEGONIA_DT_TAG, err);
	}
#endif

	begonia_early_marker("BEGONIA-BOOT: phase=regulators_done renamed=%d\n",
			     regs_cloned);

	if (need_display) {
		err = begonia_display_normalize(newfdt, &display_changed);
		if (err) {
			begonia_diag(1, "%s: display simple-framebuffer fixup failed (%d); skipped\n",
				     BEGONIA_DT_TAG, err);
			display_err = err;
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DISPLAY,
					       BEGONIA_BOOT_FAILED, err,
					       "simple-framebuffer DT fixup failed; skipped");
			begonia_boot_state_msg("DT: display fixup failed (errno %d); skipped",
					       err);
			display_changed = 0;
		}
	}

	/*
	 * Native DRM DT normalization (P3-E.4.2) is independent of the LK
	 * simple-framebuffer route.  Each component is normalized only from
	 * evidence-backed vendor values; a failed/conflicting component is
	 * parked and never tears down the simplefb or other fixups above.
	 */
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
	if (need_drm) {
		drm_err = begonia_display_dt_normalize(newfdt, &drm_changed);
		if (drm_err)
			begonia_diag(1, "%s: display DRM DT normalization incomplete (%d); changed=%d\n",
				     BEGONIA_DT_TAG, drm_err, drm_changed);
	}
#endif

	/*
	 * UART APDMA and UFS normalization are transactions of their own: on
	 * failure the copy is restored to its state right before the step, so
	 * the already applied pinctrl/PMIC/regulator conversions stay valid.
	 */
	if (ufs_present || need_uart || need_usb) {
		snap = memblock_alloc(newsize, 8);
		if (!snap) {
			begonia_diag(1, "%s: DT: cannot allocate rollback copy (%d bytes)\n",
			       BEGONIA_DT_TAG, newsize);
			ufs_err = -ENOMEM;
			uart_err = -ENOMEM;
			if (need_usb)
				usb_err = -ENOMEM;
		} else {
			memcpy(snap, newfdt, newsize);
			if (need_uart) {
				uart_err = begonia_uart_dma_normalize(newfdt,
								     &uart_changed);
				if (uart_err < 0) {
					begonia_diag(1, "%s: UART: DT normalization failed (%d); UART nodes left unchanged\n",
					       BEGONIA_DT_TAG, uart_err);
					memcpy(newfdt, snap, newsize);
					uart_changed = 0;
				}
			}
			if (ufs_present) {
				ufs_err = begonia_ufs_normalize(newfdt,
								&ufs_changed);
				if (ufs_err < 0) {
					begonia_diag(1, "%s: UFS: DT normalization failed (%d); UFS nodes left unchanged\n",
					       BEGONIA_DT_TAG, ufs_err);
					memcpy(newfdt, snap, newsize);
					ufs_changed = 0;
					uart_changed = 0;
					if (uart_err >= 0)
						uart_err = ufs_err;
				}
			}
			if (need_usb) {
				usb_err = begonia_usb_normalize(newfdt,
								&usb_changed);
				if (usb_err < 0) {
					begonia_diag(1, "%s: USB: DT normalization failed (%d); UART/UFS/USB nodes left unchanged\n",
					       BEGONIA_DT_TAG, usb_err);
					memcpy(newfdt, snap, newsize);
					usb_changed = 0;
					ufs_changed = 0;
					uart_changed = 0;
					if (ufs_err >= 0)
						ufs_err = usb_err;
					if (uart_err >= 0)
						uart_err = usb_err;
				}
			}
			memblock_free_ptr(snap, newsize);
			snap = NULL;
		}
	}

	if (need_wdt) {
		wdt_err = begonia_wdt_normalize(newfdt, &wdt_changed);
		if (wdt_err) {
			begonia_diag(1, "%s: watchdog compatible append failed (%d); TOPRGU node left unchanged\n",
				     BEGONIA_DT_TAG, wdt_err);
			wdt_changed = 0;
		}
	}

	if (need_rtc) {
		rtc_err = begonia_rtc_normalize(newfdt, &rtc_changed);
		if (rtc_err) {
			begonia_diag(1, "%s: RTC compatible append failed (%d); RTC node left unchanged\n",
				     BEGONIA_DT_TAG, rtc_err);
			rtc_changed = 0;
		}
	}

	if (need_i2c) {
		i2c_err = begonia_i2c_normalize(newfdt, &i2c_changed);
		if (i2c_err) {
			begonia_diag(1, "%s: I2C compatible append failed (%d); I2C nodes left unchanged\n",
				     BEGONIA_DT_TAG, i2c_err);
			i2c_changed = 0;
		}
		begonia_early_marker("BEGONIA-BOOT: phase=i2c_done changed=%d err=%d\n",
				     i2c_changed, i2c_err);
	}

#ifdef CONFIG_BEGONIA_TEEI
	if (need_teei) {
		teei_err = begonia_teei_dt_normalize(newfdt, &teei_changed);
		if (teei_err) {
			begonia_diag(1, "%s: TEEI: DT normalization failed (%d); TEEI nodes left unchanged\n",
				     BEGONIA_DT_TAG, teei_err);
			teei_changed = 0;
		}
	}
#endif

	begonia_early_marker("BEGONIA-BOOT: phase=uart_ufs_done uart_changed=%d uart_err=%d ufs_changed=%d ufs_err=%d usb_changed=%d usb_err=%d\n",
			     uart_changed, uart_err, ufs_changed, ufs_err,
			     usb_changed, usb_err);

	if (!need_pinctrl && !need_pmic && !need_reg && !ufs_changed &&
	    !uart_changed && !usb_changed && !display_changed && !wdt_changed &&
	    !rtc_changed && !i2c_changed && !touch_changed &&
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
	    !drm_changed &&
#endif
	    !teei_changed) {
		begonia_diag(1, "BEGONIA-UFS: U00 DT fixup done host=%d phy=%d ufs_changed=%d ufs_err=%d committed=%d\n",
		       ufs_present, ufs_phy_present, ufs_changed, ufs_err, 0);
		memblock_free_ptr(newfdt, newsize);
		goto fixup_done;
	}

	begonia_early_marker("BEGONIA-BOOT: phase=commit oldsize=%u\n",
			     oldsize);
	err = fdt_pack(newfdt);
	if (err) {
		begonia_diag(1, "%s: fdt_pack failed (%d)\n", BEGONIA_DT_TAG, err);
		fixup_err = err;
		goto err_free;
	}

	if (!early_init_dt_verify(newfdt)) {
		begonia_diag(1, "%s: early_init_dt_verify failed on patched FDT\n",
		       BEGONIA_DT_TAG);
		fixup_err = -EINVAL;
		goto err_free;
	}
	committed = true;
	begonia_early_marker("BEGONIA-BOOT: phase=commit_ok size=%u\n",
			     (unsigned int)fdt_totalsize(newfdt));

	begonia_diag(1, "%s: pinctrl reg/reg-names added (%d entries, %d bytes); pmic compat added=%d; regulator node normalized=%d; uart dma normalized=%d; wdt compat added=%d; fdt %u -> %u bytes\n",
	       BEGONIA_DT_TAG, nent, nent * words * (int)sizeof(u32),
	       pmic_added, regs_cloned, uart_changed, wdt_changed, oldsize,
	       (unsigned int)fdt_totalsize(newfdt));
	begonia_diag(1, "BEGONIA-UFS: U00 DT fixup done host=%d phy=%d ufs_changed=%d ufs_err=%d committed=%d\n",
	       ufs_present, ufs_phy_present, ufs_changed, ufs_err, 1);
	if (need_usb)
		begonia_diag(1, "%s: USB gadget DT normalized=%d\n",
			     BEGONIA_DT_TAG, usb_changed);
	if (display_changed)
		begonia_diag(1, "%s: display simple-framebuffer DT node added\n",
			     BEGONIA_DT_TAG);
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
	if (drm_changed)
		begonia_diag(1, "%s: display DRM DT normalized (incomplete=%d)\n",
			     BEGONIA_DT_TAG, drm_err);
#endif
	if (teei_changed)
		begonia_diag(1, "%s: TEEI utos / soter-shared-mem DT nodes normalized\n",
			     BEGONIA_DT_TAG);
	if (rtc_changed)
		begonia_diag(1, "%s: RTC compatible added (mediatek,mt6358-rtc)\n",
			     BEGONIA_DT_TAG);
	if (i2c_changed)
		begonia_diag(1, "%s: I2C compatible added (mediatek,mt6785-i2c, %d nodes)\n",
			     BEGONIA_DT_TAG, i2c_changed);
	if (touch_changed)
		begonia_diag(1, "%s: touch pinctrl normalized: canonical legacy active bias and zero slew-rate, optional consumer ownership copy only\n",
			     BEGONIA_DT_TAG);

fixup_done:
#if defined(CONFIG_TOUCHSCREEN_NOVATEK_NVT_TS) && \
	!defined(CONFIG_BEGONIA_TOUCH_HW_ISOLATION)
	/* Revalidate the published tree, including the canonical no-op path. */
	begonia_touch_dt_status = begonia_touch_validate_final(
		committed ? newfdt : fdt, touch_err);
	begonia_early_marker("BEGONIA-BOOT: phase=touch_gate committed=%d err=%d\n",
			     committed, begonia_touch_dt_status);
#endif
	{
		unsigned int newsize_done = committed ?
			(unsigned int)fdt_totalsize(newfdt) : oldsize;

		/*
		 * A failed sub-fixup is rolled back and does not abort the whole
		 * FDT transaction, but it must never be reported as a green DT
		 * fixup.  Carry the first sub-fixup error into the summary.
		 */
		if (ufs_err < 0)
			fixup_err = ufs_err;
		else if (uart_err < 0)
			fixup_err = uart_err;
		else if (usb_err < 0)
			fixup_err = usb_err;
		else if (wdt_err)
			fixup_err = wdt_err;
		else if (display_err)
			fixup_err = display_err;
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
		else if (drm_err)
			fixup_err = drm_err;
#endif
		else if (i2c_err)
			fixup_err = i2c_err;
		else if (touch_err)
			fixup_err = touch_err;
		else if (teei_err)
			fixup_err = teei_err;

		if (fixup_err) {
			begonia_boot_state_msg("DT: early fixup %s with errors (errno %d, oldsize=%u, size=%u)",
					       committed ? "committed" : "made no commit",
					       fixup_err, oldsize, newsize_done);
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DT_FIXUP,
					       BEGONIA_BOOT_FAILED, fixup_err,
					       "FDT fixup incomplete: old=%u new=%u",
					       oldsize, newsize_done);
		} else {
			begonia_boot_state_msg("DT: early fixup %s (oldsize=%u, size=%u)",
					       committed ? "committed" : "no changes needed",
					       oldsize, newsize_done);
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DT_FIXUP,
					       BEGONIA_BOOT_READY, 0,
					       "FDT fixup %s: old=%u new=%u",
					       committed ? "committed" : "already normalized",
					       oldsize, newsize_done);
		}
		if (pinctrl < 0) {
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PINCTRL,
					       BEGONIA_BOOT_FAILED, -ENOENT,
					       "pinctrl node not found");
			begonia_boot_state_msg("DT: pinctrl node not found");
		} else if (need_pinctrl) {
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PINCTRL,
					       BEGONIA_BOOT_READY, 0,
					       "DT fixup applied: %d reg entries",
					       nent);
			begonia_boot_state_msg("DT: pinctrl reg/reg-names applied (%d entries)",
					       nent);
		} else {
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PINCTRL,
					       BEGONIA_BOOT_READY, 0,
					       "DT reg/reg-names already present");
		}
		if (pmic < 0) {
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PMIC,
					       BEGONIA_BOOT_FAILED, -ENOENT,
					       "mt6359 PMIC node not found");
			begonia_boot_state_msg("DT: mt6359 PMIC node not found");
		} else if (need_pmic) {
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PMIC,
					       BEGONIA_BOOT_READY, 0,
					       "DT fixup added mediatek,mt6359 (added=%d)",
					       pmic_added);
			begonia_boot_state_msg("DT: PMIC compatible added=%d",
					       pmic_added);
		} else {
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PMIC,
					       BEGONIA_BOOT_READY, 0,
					       "DT compatible mediatek,mt6359 already present");
		}
		if (need_reg) {
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_REGULATOR,
					       BEGONIA_BOOT_READY, 0,
					       "DT fixup renamed regulator node to regulators (changed=%d)",
					       regs_cloned);
			begonia_boot_state_msg("DT: regulator container normalized (changed=%d)",
					       regs_cloned);
		} else if (regulator >= 0) {
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_REGULATOR,
					       BEGONIA_BOOT_READY, 0,
					       "DT regulators container already present");
		} else {
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_REGULATOR,
					       BEGONIA_BOOT_FAILED, -ENOENT,
					       "regulators container not found");
			begonia_boot_state_msg("DT: regulators container not found");
		}
		if (need_uart) {
			if (uart_err < 0) {
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UART,
						       BEGONIA_BOOT_FAILED, uart_err,
						       "APDMA DT normalization failed or rolled back");
				begonia_boot_state_msg("DT: UART APDMA normalization failed (errno %d)",
						       uart_err);
			} else {
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UART,
						       BEGONIA_BOOT_READY, 0,
						       "APDMA DT %s: dma-requests=4, dma-33bits",
						       uart_changed ? "normalized" : "already normalized");
				begonia_boot_state_msg("DT: UART APDMA DT ready (changed=%d)",
						       uart_changed);
			}
		}
		if (ufs_present) {
			if (ufs_err < 0) {
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_PHY,
						       BEGONIA_BOOT_FAILED, ufs_err,
						       "UFS PHY DT normalization failed");
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_LINK,
						       BEGONIA_BOOT_FAILED, ufs_err,
						       "UFS DT fixup failed; link not started");
				begonia_boot_state_msg("DT: UFS normalization failed (errno %d); rolled back",
						       ufs_err);
			} else if (!ufs_phy_present) {
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_PHY,
						       BEGONIA_BOOT_FAILED, -ENOENT,
						       "UFS PHY DT node not found");
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_LINK,
						       BEGONIA_BOOT_FAILED, -ENOENT,
						       "no UFS PHY DT node; link cannot start");
				begonia_boot_state_msg("DT: UFS PHY DT node not found");
			} else {
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_PHY,
						       BEGONIA_BOOT_DEFERRED, 0,
						       "DT %s; awaiting mphy_power_on evidence",
						       ufs_changed ? "normalized" : "already ready");
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_LINK,
						       BEGONIA_BOOT_DEFERRED, 0,
						       "DT ready; waiting for UFS probe/link evidence");
				begonia_boot_state_msg("DT: UFS DT ready (changed=%d, phy_present=%d)",
						       ufs_changed, ufs_phy_present);
			}
		}
		if (need_usb) {
			if (usb_err < 0) {
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_MTU3,
						       BEGONIA_BOOT_FAILED, usb_err,
						       "MTU3 gadget DT normalization failed or rolled back");
				begonia_boot_state_msg("DT: USB/MTU3 normalization failed (errno %d)",
						       usb_err);
			} else {
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_MTU3,
						       BEGONIA_BOOT_UNVERIFIED, 0,
						       "DT %s; MTU3 driver state unobserved",
						       usb_changed ? "normalized" : "already ready");
				begonia_boot_state_msg("DT: MTU3 gadget DT ready (changed=%d); driver unverified",
						       usb_changed);
			}
		}
		if (need_wdt) {
			if (wdt_err) {
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_WATCHDOG,
						       BEGONIA_BOOT_FAILED, wdt_err,
						       "watchdog DT compatible append failed; TOPRGU unchanged");
				begonia_boot_state_msg("DT: watchdog DT fixup failed (errno %d)",
						       wdt_err);
			} else {
				begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_WATCHDOG,
						       BEGONIA_BOOT_DEFERRED, 0,
						       "DT mt6589-wdt %s; ping evidence pending",
						       wdt_changed ? "compatible added" : "already present");
				begonia_boot_state_msg("DT: watchdog DT ready (changed=%d); ping evidence pending",
						       wdt_changed);
			}
		}
		if (need_display && !display_err) {
			begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DISPLAY,
					       BEGONIA_BOOT_DEFERRED, 0,
					       "DT simple-framebuffer %s; waiting for simpledrm",
					       display_changed ? "node added" : "ready");
			begonia_boot_state_msg("DT: display simple-framebuffer ready (changed=%d)",
					       display_changed);
		}
	}
	return;

err_free:
	begonia_early_marker("BEGONIA-BOOT: phase=fixup_free_fail\n");
	if (fixup_err >= 0)
		fixup_err = -EIO;
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DT_FIXUP,
			       BEGONIA_BOOT_FAILED, fixup_err,
			       "early FDT fixup aborted (errno %d); FDT not committed",
			       fixup_err);
	begonia_boot_state_msg("DT: early fixup aborted (errno %d); FDT not committed",
			       fixup_err);
	begonia_dt_boot_fail_pending(fixup_err);
	memblock_free_ptr(newfdt, newsize);
}
