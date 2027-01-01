// SPDX-License-Identifier: GPL-2.0-only
/*
 * Begonia (Xiaomi Redmi Note 8 Pro, MediaTek MT6785) vendor DT ->
 * mainline 5.15 DRM device-tree compatibility layer (P3-E.4.2).
 *
 * The LK bootloader hands Linux the vendor 4.14 device tree.  The in-tree
 * 5.15 MT6785 DRM components use the same register windows and interrupt
 * numbers, but different compatible strings and explicit resource links.
 * This file adds only links/properties whose values are fixed by the vendor
 * DT together with the 4.14 display code and the patched 5.15 drivers:
 *
 *   mmsys_config@14000000  + "mediatek,mt6785-mmsys"
 *       (clock provider already matches generic "mediatek,mmsys_config";
 *        adding "mediatek,mt6785-mmsys_config" as well would run the same
 *        CLK_OF_DECLARE init twice, so it is deliberately NOT added.)
 *   mm_mutex@14016000      + "mediatek,mt6785-disp-mutex"
 *       (MUTEX0 only; disp_mutex1@14030000 is left untouched)
 *   mipi_tx0@11e50000      + "mediatek,mt6785-mipi-tx", ref clock
 *       <&apmixed APMIXED_MIPID0_26M>, #clock-cells, #phy-cells,
 *       clock-output-names
 *   disp_ovl0@14008000     + "mediatek,mt6785-disp-ovl", clocks
 *       <&mmsys MMSYS_DISP_OVL0>
 *   disp_rdma0@1400b000    + "mediatek,mt6785-disp-rdma", clocks
 *       <&mmsys MMSYS_DISP_RDMA0>
 *   dsi0@14014000          + "mediatek,mt6785-dsi", engine/digital/hs
 *       clocks, dphy, and an OF-graph port/endpoint (implicit id 0) -> panel
 *   panel@0 (new child of dsi0), compatible "csot,fhd-nt36672a-vdo",
 *       reset-gpios = <&pinctrl 44 GPIO_ACTIVE_HIGH> when the pinctrl
 *       provider is present.  Pin 44 / reset polarity come from the
 *       vendor lcm_set_reset_pin() + live lcm_rst_out0/1 pinctrl groups.
 *
 * Deliberately parked (no evidence-backed DT-only binding exists):
 *   - LM36273 backlight: the 5.15 lm36273_bl driver exists and matches
 *     "mediatek,i2c_lcd_bias", but its I2C parent is the vendor i2c0 node
 *     ("mediatek,i2c"), which i2c-mt65xx does not match.  Linking
 *     "backlight" from the panel would make drm_panel_of_backlight()
 *     return -EPROBE_DEFER forever, so no backlight phandle is added and
 *     the panel binds without a backlight.  The vendor LM36273 chip-select
 *     GPIO (pin 22, lcd_bl_bias_en0/1 groups) is also not consumed by the
 *     5.15 lm36273_bl driver; that needs a driver change, not DT guessing.
 *   - SMI/LARB and M4U: vendor multi-node m4u/bank layout and smi_larb
 *     names do not match mtk-smi/mtk_iommu match tables or clock names;
 *     mtk_drm_kms_init() still requires iommu_present(), so native DRM
 *     cannot complete probe until IOMMU/SMI support exists.
 *   - scpsys power domains, DSI PLL/PHY tuning, TE gpio: no 5.15 MT6785
 *     consumer/driver evidence; values are not invented here.
 *
 * Every subsystem is independent: missing providers or pre-existing
 * conflicting values cause that component to be skipped before any write,
 * while the other components are still normalized.  A second run is a
 * no-op (all expected properties already have the exact expected value).
 */

#include <linux/begonia_dt_compat.h>
#include <linux/begonia_dt_display.h>
#include <linux/errno.h>
#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/libfdt.h>
#include <linux/printk.h>
#include <linux/string.h>
#include <linux/types.h>
#include <dt-bindings/clock/mt6785-clk.h>

#define DISP_TAG		"BEGONIA-DRM-DT"

#define DISP_MMSYS_PATH		"/mmsys_config@14000000"
#define DISP_MMSYS_VENDOR	"mediatek,mmsys_config"
#define DISP_MMSYS_TARGET	"mediatek,mt6785-mmsys"
#define DISP_MMSYS_BASE		0x14000000ULL

#define DISP_MUTEX_PATH		"/mm_mutex@14016000"
#define DISP_MUTEX_VENDOR	"mediatek,mm_mutex"
#define DISP_MUTEX_TARGET	"mediatek,mt6785-disp-mutex"
#define DISP_MUTEX_BASE		0x14016000ULL

#define DISP_PHY_PATH		"/mipi_tx0@11e50000"
#define DISP_PHY_VENDOR		"mediatek,mipi_tx0"
#define DISP_PHY_TARGET		"mediatek,mt6785-mipi-tx"
#define DISP_PHY_BASE		0x11e50000ULL
#define DISP_PHY_CLK_NAME	"mipi_tx0_pll"
#define DISP_APMIXED_PATH	"/apmixed@1000c000"
#define DISP_APMIXED_VENDOR	"mediatek,apmixed"

#define DISP_OVL_PATH		"/disp_ovl0@14008000"
#define DISP_OVL_VENDOR		"mediatek,disp_ovl0"
#define DISP_OVL_TARGET		"mediatek,mt6785-disp-ovl"
#define DISP_OVL_BASE		0x14008000ULL

#define DISP_RDMA_PATH		"/disp_rdma0@1400b000"
#define DISP_RDMA_VENDOR	"mediatek,disp_rdma0"
#define DISP_RDMA_TARGET	"mediatek,mt6785-disp-rdma"
#define DISP_RDMA_BASE		0x1400b000ULL

#define DISP_DSI_PATH		"/dsi0@14014000"
#define DISP_DSI_VENDOR		"mediatek,dsi0"
#define DISP_DSI_TARGET		"mediatek,mt6785-dsi"
#define DISP_DSI_BASE		0x14014000ULL

#define DISP_PANEL_COMPAT	"csot,fhd-nt36672a-vdo"
#define DISP_PANEL_NAME		"panel@0"
#define DISP_PINCTRL_COMPAT	"mediatek,mt6785-pinctrl"
/* vendor mt6785 pinfunc: PINMUX_GPIO44__FUNC_GPIO44 = MTK_PIN_NO(44) | 0;
 * live pinctrl lcm_rst_out1/0_gpio groups use pinmux 0x2c00 (pin 44, func 0).
 */
#define DISP_PANEL_RESET_GPIO	44
#define DISP_GPIO_ACTIVE_HIGH	0

#define DISP_REG_SIZE		0x1000ULL

static bool __init disp_compat_has(const void *prop, int len,
				   const char *want)
{
	int pos = 0;

	if (!prop || len <= 0)
		return false;
	while (pos < len) {
		const char *s = (const char *)prop + pos;
		int remain = len - pos;
		int slen = strnlen(s, remain);

		if (slen == 0 || slen == remain)
			break;
		if (!strcmp(s, want))
			return true;
		pos += slen + 1;
	}
	return false;
}

static bool __init disp_is_mt6785(const void *fdt)
{
	int root, len;
	const void *compat;

	root = fdt_path_offset(fdt, "/");
	if (root < 0)
		return false;
	compat = fdt_getprop(fdt, root, "compatible", &len);
	return disp_compat_has(compat, len, "mediatek,MT6785");
}

static int __init disp_find_node(const void *fdt, const char *path,
				 const char *vendor, const char *target)
{
	int node;

	node = fdt_path_offset(fdt, path);
	if (node >= 0)
		return node;
	node = fdt_node_offset_by_compatible(fdt, -1, vendor);
	if (node < 0 && target)
		node = fdt_node_offset_by_compatible(fdt, -1, target);
	return node;
}

static const char *__init disp_node_path(const void *fdt, int node,
					 char *buf, int size)
{
	if (fdt_get_path(fdt, node, buf, size) != 0)
		strcpy(buf, "<unknown>");
	return buf;
}

static void __init disp_log(const void *fdt, int node, const char *fmt, ...)
{
	char path[192];
	char msg[192];
	va_list args;

	if (!begonia_diag_enabled(2))
		return;
	va_start(args, fmt);
	vsnprintf(msg, sizeof(msg), fmt, args);
	va_end(args);
	begonia_diag(2, "%s: %s: %s\n", DISP_TAG,
		     disp_node_path(fdt, node, path, sizeof(path)), msg);
}

static void __init disp_skip(const char *what, const char *why)
{
	begonia_diag(2, "%s: %s parked/unchanged: %s\n", DISP_TAG, what, why);
}

static u32 __init disp_node_phandle(const void *fdt, int node)
{
	int len;
	const __be32 *p;
	u32 phandle;

	if (node < 0)
		return 0;
	p = fdt_getprop(fdt, node, "phandle", &len);
	if (!p || len != sizeof(u32)) {
		p = fdt_getprop(fdt, node, "linux,phandle", &len);
		if (!p || len != sizeof(u32))
			return 0;
	}
	phandle = be32_to_cpu(*p);
	if (!phandle || phandle == 0xffffffffu)
		return 0;
	/* Reject a duplicate phandle: it is not a usable provider. */
	if (fdt_node_offset_by_phandle(fdt, phandle) != node)
		return 0;
	return phandle;
}

static u32 __init disp_next_phandle(const void *fdt)
{
	int node = -1, depth = 0, len;
	u32 max = 0, v;
	const __be32 *p;

	while ((node = fdt_next_node(fdt, node, &depth)) >= 0) {
		p = fdt_getprop(fdt, node, "phandle", &len);
		if (p && len == sizeof(u32)) {
			v = be32_to_cpu(*p);
			if (v > max)
				max = v;
		}
		p = fdt_getprop(fdt, node, "linux,phandle", &len);
		if (p && len == sizeof(u32)) {
			v = be32_to_cpu(*p);
			if (v > max)
				max = v;
		}
	}
	if (max >= 0xfffffffdu)
		return 0;
	return max ? max + 1 : 1;
}

static int __init disp_read_u32(const void *fdt, int node, const char *name,
				u32 *out)
{
	int len;
	const __be32 *p = fdt_getprop(fdt, node, name, &len);

	if (!p || len != sizeof(u32))
		return -ENOENT;
	*out = be32_to_cpu(*p);
	return 0;
}

/* The vendor display nodes and this layer's synthetic nodes are all root
 * children with 2/2 address/size cells, like begonia_dt_compat.c requires.
 */
static int __init disp_reg_check(const void *fdt, int node, u64 want_base,
				 u64 want_size)
{
	int root, ac, sc, len;
	const __be32 *reg;
	u64 base, size;

	root = fdt_path_offset(fdt, "/");
	if (root < 0)
		return root;
	ac = fdt_address_cells(fdt, root);
	sc = fdt_size_cells(fdt, root);
	if (ac != 2 || sc != 2)
		return -EINVAL;
	reg = fdt_getprop(fdt, node, "reg", &len);
	if (!reg || len != 4 * (int)sizeof(u32))
		return -ENOENT;
	base = ((u64)be32_to_cpu(reg[0]) << 32) | be32_to_cpu(reg[1]);
	size = ((u64)be32_to_cpu(reg[2]) << 32) | be32_to_cpu(reg[3]);
	if (base != want_base || size < want_size)
		return -ERANGE;
	return 0;
}

static int __init disp_append_compat(void *fdt, int node, const char *add,
				     bool *applied)
{
	char buf[256];
	int len, err;
	const void *cur;
	size_t addlen;

	*applied = false;
	cur = fdt_getprop(fdt, node, "compatible", &len);
	if (!cur || len <= 0)
		return -ENOENT;
	if (disp_compat_has(cur, len, add))
		return 0;
	addlen = strlen(add) + 1;
	if (len > (int)sizeof(buf) - (int)addlen)
		return -E2BIG;
	memcpy(buf, cur, len);
	memcpy(buf + len, add, addlen);
	err = fdt_setprop(fdt, node, "compatible", buf, len + (int)addlen);
	if (err)
		return err;
	*applied = true;
	return 0;
}

/* Would setting this exact value conflict with an existing property?
 * Absent or already equal is fine; any other existing value is a conflict.
 */
static bool __init disp_conflict(const void *fdt, int node, const char *name,
				 const void *val, int len)
{
	int clen;
	const void *cur = fdt_getprop(fdt, node, name, &clen);

	if (!cur)
		return clen != -FDT_ERR_NOTFOUND;
	return clen != len || (len && memcmp(cur, val, len) != 0);
}

static bool __init disp_prop_equals(const void *fdt, int node,
				    const char *name, const void *val, int len)
{
	int clen;
	const void *cur = fdt_getprop(fdt, node, name, &clen);

	return cur && clen == len && (!len || memcmp(cur, val, len) == 0);
}

/* Set a property only when absent; equal value is a no-op; different value
 * is reported as -EEXIST and left untouched.
 */
static int __init disp_set_exact(void *fdt, int node, const char *name,
				 const void *val, int len, bool *applied)
{
	int clen, err;
	const void *cur = fdt_getprop(fdt, node, name, &clen);

	*applied = false;
	if (cur) {
		if (clen == len && (!len || memcmp(cur, val, len) == 0))
			return 0;
		return -EEXIST;
	}
	if (clen != -FDT_ERR_NOTFOUND)
		return clen;
	err = fdt_setprop(fdt, node, name, val, len);
	if (err)
		return err;
	*applied = true;
	return 0;
}

static int __init disp_add_compat_prop(void *fdt, int node,
				       const char *vendor, const char *target,
				       const char *label, bool *changed)
{
	int len, err;
	const void *compat;
	bool applied = false;
	bool has_vendor, has_target;

	compat = fdt_getprop(fdt, node, "compatible", &len);
	if (!compat || len <= 0) {
		disp_skip(label, "no compatible property");
		return 0;
	}
	has_vendor = disp_compat_has(compat, len, vendor);
	has_target = disp_compat_has(compat, len, target);
	if (!has_vendor && !has_target) {
		disp_skip(label, "unexpected compatible, not a vendor display node");
		return 0;
	}
	err = disp_append_compat(fdt, node, target, &applied);
	if (err)
		return err;
	if (applied) {
		*changed = true;
		disp_log(fdt, node, "compatible += \"%s\"", target);
	}
	return 0;
}

/* ------------------------------------------------------------------ */
/* mmsys_config@14000000: routing driver + mm clock provider          */
/* ------------------------------------------------------------------ */

static int __init disp_norm_mmsys(void *fdt, bool *changed)
{
	int node, len, err;
	const void *compat;
	u32 cells;

	node = disp_find_node(fdt, DISP_MMSYS_PATH, DISP_MMSYS_VENDOR,
			      DISP_MMSYS_TARGET);
	if (node < 0)
		return 0;
	compat = fdt_getprop(fdt, node, "compatible", &len);
	if (!compat || len <= 0 ||
	    (!disp_compat_has(compat, len, DISP_MMSYS_VENDOR) &&
	     !disp_compat_has(compat, len, DISP_MMSYS_TARGET))) {
		disp_skip("mmsys", "compatible is not vendor mmsys_config");
		return 0;
	}
	if (disp_reg_check(fdt, node, DISP_MMSYS_BASE, DISP_REG_SIZE) ||
	    disp_read_u32(fdt, node, "#clock-cells", &cells) || cells != 1 ||
	    !disp_node_phandle(fdt, node)) {
		disp_skip("mmsys", "reg/#clock-cells/phandle do not match vendor mmsys_config");
		return 0;
	}
	err = disp_add_compat_prop(fdt, node, DISP_MMSYS_VENDOR,
				   DISP_MMSYS_TARGET, "mmsys", changed);
	if (err)
		return err;
	return 0;
}

static bool __init disp_mmsys_ready(const void *fdt, u32 *phandle)
{
	int node, len;
	const void *compat;
	u32 cells, ph;

	node = disp_find_node(fdt, DISP_MMSYS_PATH, DISP_MMSYS_VENDOR,
			      DISP_MMSYS_TARGET);
	if (node < 0)
		return false;
	compat = fdt_getprop(fdt, node, "compatible", &len);
	if (!disp_compat_has(compat, len, DISP_MMSYS_TARGET))
		return false;
	if (disp_reg_check(fdt, node, DISP_MMSYS_BASE, DISP_REG_SIZE) ||
	    disp_read_u32(fdt, node, "#clock-cells", &cells) || cells != 1)
		return false;
	ph = disp_node_phandle(fdt, node);
	if (!ph)
		return false;
	*phandle = ph;
	return true;
}

/* ------------------------------------------------------------------ */
/* mm_mutex@14016000: MUTEX0 only                                     */
/* ------------------------------------------------------------------ */

static int __init disp_norm_mutex(void *fdt, bool *changed)
{
	int node, len;
	const void *compat;

	node = disp_find_node(fdt, DISP_MUTEX_PATH, DISP_MUTEX_VENDOR,
			      DISP_MUTEX_TARGET);
	if (node < 0)
		return 0;
	compat = fdt_getprop(fdt, node, "compatible", &len);
	if (!compat || len <= 0 ||
	    (!disp_compat_has(compat, len, DISP_MUTEX_VENDOR) &&
	     !disp_compat_has(compat, len, DISP_MUTEX_TARGET))) {
		disp_skip("mutex", "compatible is not vendor mm_mutex");
		return 0;
	}
	if (disp_reg_check(fdt, node, DISP_MUTEX_BASE, DISP_REG_SIZE)) {
		disp_skip("mutex", "reg does not match vendor mm_mutex");
		return 0;
	}
	return disp_add_compat_prop(fdt, node, DISP_MUTEX_VENDOR,
				    DISP_MUTEX_TARGET, "mutex", changed);
}

/* ------------------------------------------------------------------ */
/* mipi_tx0@11e50000: MT6785 MIPI-TX D-PHY + PLL clock provider        */
/* ------------------------------------------------------------------ */

static int __init disp_find_apmixed(const void *fdt)
{
	int node = fdt_node_offset_by_compatible(fdt, -1,
						 DISP_APMIXED_VENDOR);

	if (node < 0)
		node = fdt_path_offset(fdt, DISP_APMIXED_PATH);
	return node;
}

static int __init disp_norm_phy(void *fdt, bool *changed)
{
	int node, ap, len, err, plen;
	const void *compat;
	u32 cells, ap_cells, ap_ph, phy_ph;
	__be32 clocks[2];
	__be32 zero = cpu_to_be32(0);
	bool applied, add_phandle = false;

	node = disp_find_node(fdt, DISP_PHY_PATH, DISP_PHY_VENDOR,
			      DISP_PHY_TARGET);
	if (node < 0)
		return 0;
	compat = fdt_getprop(fdt, node, "compatible", &len);
	if (!compat || len <= 0 ||
	    (!disp_compat_has(compat, len, DISP_PHY_VENDOR) &&
	     !disp_compat_has(compat, len, DISP_PHY_TARGET))) {
		disp_skip("mipi_tx0", "compatible is not vendor mipi_tx0");
		return 0;
	}
	if (disp_reg_check(fdt, node, DISP_PHY_BASE, DISP_REG_SIZE)) {
		disp_skip("mipi_tx0", "reg does not match vendor mipi_tx0");
		return 0;
	}
	ap = disp_find_apmixed(fdt);
	if (ap < 0) {
		disp_skip("mipi_tx0", "apmixed provider missing");
		return 0;
	}
	ap_ph = disp_node_phandle(fdt, ap);
	if (!ap_ph || disp_read_u32(fdt, ap, "#clock-cells", &ap_cells) ||
	    ap_cells != 1) {
		disp_skip("mipi_tx0", "apmixed phandle/#clock-cells invalid");
		return 0;
	}
	clocks[0] = cpu_to_be32(ap_ph);
	clocks[1] = cpu_to_be32(APMIXED_MIPID0_26M);
	compat = fdt_getprop(fdt, node, "compatible", &len);
	if (disp_conflict(fdt, node, "clocks", clocks, sizeof(clocks)) ||
	    disp_conflict(fdt, node, "#clock-cells", &zero, sizeof(zero)) ||
	    disp_conflict(fdt, node, "#phy-cells", &zero, sizeof(zero)) ||
	    disp_conflict(fdt, node, "clock-output-names",
			  DISP_PHY_CLK_NAME, sizeof(DISP_PHY_CLK_NAME))) {
		disp_skip("mipi_tx0", "existing property conflicts with expected PHY binding");
		return 0;
	}

	/*
	 * The LK dump leaves mipi_tx0 without a phandle because no vendor
	 * consumer referenced the PHY by phandle.  DSI needs
	 * phys = <&mipi_tx0>, and the mainline PHY is also a clock provider
	 * (#clock-cells = <0>), so synthesize the missing handle.  An
	 * existing but malformed/duplicate handle is a conflict, never
	 * overwritten.
	 */
	phy_ph = disp_node_phandle(fdt, node);
	if (!phy_ph) {
		if (fdt_getprop(fdt, node, "phandle", &plen) ||
		    fdt_getprop(fdt, node, "linux,phandle", &plen)) {
			disp_skip("mipi_tx0", "existing phandle is invalid or duplicated");
			return 0;
		}
		phy_ph = disp_next_phandle(fdt);
		if (!phy_ph) {
			disp_skip("mipi_tx0", "no free phandle for PHY");
			return 0;
		}
		add_phandle = true;
	}

	err = disp_add_compat_prop(fdt, node, DISP_PHY_VENDOR,
				   DISP_PHY_TARGET, "mipi_tx0", changed);
	if (err)
		return err;
	err = disp_set_exact(fdt, node, "clocks", clocks, sizeof(clocks),
			     &applied);
	if (err)
		return err;
	if (applied) {
		*changed = true;
		disp_log(fdt, node, "clocks = <&apmixed %u> (APMIXED_MIPID0_26M)",
			 APMIXED_MIPID0_26M);
	}
	err = disp_set_exact(fdt, node, "#clock-cells", &zero, sizeof(zero),
			     &applied);
	if (err)
		return err;
	if (applied) {
		*changed = true;
		disp_log(fdt, node, "#clock-cells = <0>");
	}
	err = disp_set_exact(fdt, node, "#phy-cells", &zero, sizeof(zero),
			     &applied);
	if (err)
		return err;
	if (applied) {
		*changed = true;
		disp_log(fdt, node, "#phy-cells = <0>");
	}
	err = disp_set_exact(fdt, node, "clock-output-names",
			     DISP_PHY_CLK_NAME, sizeof(DISP_PHY_CLK_NAME),
			     &applied);
	if (err)
		return err;
	if (applied) {
		*changed = true;
		disp_log(fdt, node, "clock-output-names = \"%s\"",
			 DISP_PHY_CLK_NAME);
	}
	if (add_phandle) {
		__be32 ph32 = cpu_to_be32(phy_ph);

		err = fdt_setprop(fdt, node, "phandle", &ph32, sizeof(ph32));
		if (err)
			return err;
		*changed = true;
		disp_log(fdt, node, "phandle = <%u> (synthesized; consumed by DSI phys)", phy_ph);
	}
	(void)cells;
	return 0;
}

static bool __init disp_phy_ready(const void *fdt, u32 *phandle)
{
	int node, ap, len;
	const void *compat;
	u32 cells, ap_cells, ap_ph, ph;
	__be32 clocks[2];
	u32 zero = 0;

	node = disp_find_node(fdt, DISP_PHY_PATH, DISP_PHY_VENDOR,
			      DISP_PHY_TARGET);
	if (node < 0)
		return false;
	compat = fdt_getprop(fdt, node, "compatible", &len);
	if (!disp_compat_has(compat, len, DISP_PHY_VENDOR) ||
	    !disp_compat_has(compat, len, DISP_PHY_TARGET))
		return false;
	if (disp_reg_check(fdt, node, DISP_PHY_BASE, DISP_REG_SIZE))
		return false;
	ap = disp_find_apmixed(fdt);
	if (ap < 0)
		return false;
	ap_ph = disp_node_phandle(fdt, ap);
	if (!ap_ph || disp_read_u32(fdt, ap, "#clock-cells", &ap_cells) ||
	    ap_cells != 1)
		return false;
	clocks[0] = cpu_to_be32(ap_ph);
	clocks[1] = cpu_to_be32(APMIXED_MIPID0_26M);
	if (!disp_prop_equals(fdt, node, "clocks", clocks, sizeof(clocks)))
		return false;
	if (disp_read_u32(fdt, node, "#clock-cells", &cells) || cells != 0)
		return false;
	if (disp_read_u32(fdt, node, "#phy-cells", &cells) || cells != 0)
		return false;
	if (!disp_prop_equals(fdt, node, "clock-output-names",
			      DISP_PHY_CLK_NAME, sizeof(DISP_PHY_CLK_NAME)))
		return false;
	(void)zero;
	ph = disp_node_phandle(fdt, node);
	if (!ph)
		return false;
	*phandle = ph;
	return true;
}

/* ------------------------------------------------------------------ */
/* disp_ovl0@14008000 / disp_rdma0@1400b000                           */
/* ------------------------------------------------------------------ */

/* MT6785 OVL0 (ports 3/1) and RDMA0 (port 6) both use LARB0.
 * Validate the complete vendor display pair; never infer it from an
 * arbitrary first phandle. This does not enable SMI or configure M4U.
 */
static bool __init disp_vendor_larb0(const void *fdt, __be32 *out)
{
	static const char * const paths[] = {
		"/smi_larb0@14017000", "/smi_larb1@14018000",
	};
	static const char * const names[] = {
		"mediatek,smi_larb0", "mediatek,smi_larb1",
	};
	int node = fdt_path_offset(fdt, "/dispsys"), len;
	const __be32 *refs, *id;
	unsigned int i;

	if (node < 0 || fdt_node_check_compatible(fdt, node, "mediatek,dispsys"))
		return false;
	refs = fdt_getprop(fdt, node, "mediatek,larb", &len);
	if (!refs || len != 2 * sizeof(*refs) || refs[0] == refs[1])
		return false;
	for (i = 0; i < ARRAY_SIZE(paths); i++) {
		node = fdt_path_offset(fdt, paths[i]);
		if (node < 0 || !refs[i] ||
		    disp_node_phandle(fdt, node) != fdt32_to_cpu(refs[i]) ||
		    fdt_node_check_compatible(fdt, node, names[i]) ||
		    disp_reg_check(fdt, node, 0x14017000 + i * 0x1000, DISP_REG_SIZE) ||
		    fdt_getprop(fdt, node, "status", NULL))
			return false;
		id = fdt_getprop(fdt, node, "mediatek,smi-id", &len);
		if (!id || len != sizeof(*id) || fdt32_to_cpu(*id) != i)
			return false;
	}
	*out = refs[0];
	return true;
}

/* Keep the original scp-dis and mm-* specifiers, append native votes.
 * No power-domain emulation: a missing SCP provider must defer probe.
 */
static int __init disp_norm_smi(void *fdt, bool *changed)
{
	static const char common[] = "/smi_common@14019000";
	static const char larb[] = "/smi_larb0@14017000";
	static const char common_names[] = "scp-dis\0mm-common";
	static const char larb_names[] = "scp-dis\0mm-larb0";
	static const char common_extra[] = "apb\0smi\0gals0\0gals1";
	static const char larb_extra[] = "apb\0smi";
	__be32 ref, clocks[8], mm, pd, one = cpu_to_be32(1), id = cpu_to_be32(8);
	u32 mmsys, ph, scp;
	int c, l, s, ret;

	if (!disp_vendor_larb0(fdt, &ref) || !disp_mmsys_ready(fdt, &mmsys))
		return 0;
	c = fdt_path_offset(fdt, common);
	l = fdt_path_offset(fdt, larb);
	s = fdt_path_offset(fdt, "/scpsys@10001000");
	scp = disp_node_phandle(fdt, s);
	if (!scp || c < 0 || l < 0 || fdt_node_check_compatible(fdt, s, "mediatek,scpsys") ||
	    fdt_node_check_compatible(fdt, c, "mediatek,smi_common") ||
	    !fdt_getprop(fdt, s, "#clock-cells", NULL) ||
	    disp_conflict(fdt, s, "#clock-cells", &one, sizeof(one)) ||
	    !fdt_getprop(fdt, c, "mediatek,smi-id", NULL) ||
	    disp_conflict(fdt, c, "mediatek,smi-id", &id, sizeof(id)) ||
	    fdt_getprop(fdt, s, "status", NULL) ||
	    fdt_getprop(fdt, c, "iommus", NULL) || fdt_getprop(fdt, l, "iommus", NULL) ||
	    disp_reg_check(fdt, c, 0x14019000, DISP_REG_SIZE) ||
	    fdt_getprop(fdt, c, "status", NULL) || fdt_getprop(fdt, c, "phandle", NULL) ||
	    fdt_getprop(fdt, c, "linux,phandle", NULL) ||
	    fdt_getprop(fdt, l, "mediatek,smi", NULL) || fdt_getprop(fdt, l, "mediatek,larb-id", NULL) ||
	    fdt_getprop(fdt, c, "power-domains", NULL) || fdt_getprop(fdt, l, "power-domains", NULL))
		return 0;
	mm = cpu_to_be32(mmsys);
	pd = cpu_to_be32(scp);
	clocks[0] = pd;
	clocks[1] = cpu_to_be32(3);
	clocks[2] = mm;
	clocks[3] = cpu_to_be32(MMSYS_SMI_COMMON);
	if (!fdt_getprop(fdt, c, "clocks", NULL) || !fdt_getprop(fdt, l, "clocks", NULL) ||
	    !fdt_getprop(fdt, c, "clock-names", NULL) || !fdt_getprop(fdt, l, "clock-names", NULL) ||
	    !fdt_getprop(fdt, c, "mmsys_config", NULL) ||
	    disp_conflict(fdt, c, "mmsys_config", &mm, sizeof(mm)) ||
	    disp_conflict(fdt, c, "clocks", clocks, 16) ||
	    disp_conflict(fdt, c, "clock-names", common_names, sizeof(common_names)) ||
	    disp_conflict(fdt, l, "clock-names", larb_names, sizeof(larb_names)))
		return 0;
	clocks[3] = cpu_to_be32(MMSYS_SMI_LARB0);
	if (disp_conflict(fdt, l, "clocks", clocks, 16))
		return 0;
	ph = disp_next_phandle(fdt);
	if (!ph)
		return -EINVAL;
	ret = fdt_setprop_u32(fdt, c, "phandle", ph);
	if (ret)
		return ret;
	*changed = true;
	clocks[0] = clocks[2] = clocks[4] = clocks[6] = mm;
	clocks[1] = clocks[3] = cpu_to_be32(MMSYS_SMI_COMMON);
	clocks[5] = cpu_to_be32(MMSYS_GALS_COMM0);
	clocks[7] = cpu_to_be32(MMSYS_GALS_COMM1);
	ret = fdt_appendprop(fdt, c, "clocks", clocks, sizeof(clocks));
	if (!ret)
		ret = fdt_appendprop(fdt, c, "clock-names", common_extra, sizeof(common_extra));
	if (ret)
		return ret;
	l = fdt_path_offset(fdt, larb);
	clocks[1] = clocks[3] = cpu_to_be32(MMSYS_SMI_LARB0);
	ret = fdt_appendprop(fdt, l, "clocks", clocks, 16);
	if (!ret)
		ret = fdt_appendprop(fdt, l, "clock-names", larb_extra, sizeof(larb_extra));
	if (!ret)
		ret = fdt_setprop_u32(fdt, l, "mediatek,smi", ph);
	if (!ret)
		ret = fdt_setprop_u32(fdt, l, "mediatek,larb-id", 0);
	if (ret)
		return ret;
	c = fdt_path_offset(fdt, common);
	ret = disp_add_compat_prop(fdt, c, "mediatek,smi_common",
				   "mediatek,mt6785-smi-common", "common", changed);
	if (ret)
		return ret;
	l = fdt_path_offset(fdt, larb);
	return disp_add_compat_prop(fdt, l, "mediatek,smi_larb0",
				    "mediatek,mt6785-smi-larb", "larb0", changed);
}

static int __init disp_norm_block(void *fdt, const char *path,
				  const char *vendor, const char *target,
				  const char *label, u64 base, u32 clk_id,
				  bool *changed)
{
	int node, len, err, ilen;
	const void *compat, *irq;
	u32 mmsys_ph;
	__be32 clocks[2];
	bool applied;

	if (!disp_mmsys_ready(fdt, &mmsys_ph)) {
		disp_skip(label, "mmsys provider missing or not normalized");
		return 0;
	}
	node = disp_find_node(fdt, path, vendor, target);
	if (node < 0)
		return 0;
	compat = fdt_getprop(fdt, node, "compatible", &len);
	if (!compat || len <= 0 ||
	    (!disp_compat_has(compat, len, vendor) &&
	     !disp_compat_has(compat, len, target))) {
		disp_skip(label, "compatible is not the vendor display block");
		return 0;
	}
	if (disp_reg_check(fdt, node, base, DISP_REG_SIZE)) {
		disp_skip(label, "reg does not match vendor block");
		return 0;
	}
	irq = fdt_getprop(fdt, node, "interrupts", &ilen);
	if (!irq || ilen <= 0) {
		disp_skip(label, "interrupts missing (5.15 probe requires an IRQ)");
		return 0;
	}
	clocks[0] = cpu_to_be32(mmsys_ph);
	clocks[1] = cpu_to_be32(clk_id);
	if (disp_conflict(fdt, node, "clocks", clocks, sizeof(clocks))) {
		disp_skip(label, "existing clocks property conflicts with mmsys gate");
		return 0;
	}
	if (!fdt_getprop(fdt, node, "mediatek,larb", NULL) &&
	    !fdt_getprop(fdt, node, "iommus", NULL) &&
	    node == fdt_path_offset(fdt, path) && disp_compat_has(compat, len, vendor)) {
		__be32 larb;

		if (disp_vendor_larb0(fdt, &larb)) {
			err = disp_set_exact(fdt, node, "mediatek,larb", &larb,
					     sizeof(larb), &applied);
			if (err)
				return err;
			if (applied) {
				*changed = true;
				disp_log(fdt, node, "mediatek,larb = <&larb0>");
			}
		}
	}
	err = disp_add_compat_prop(fdt, node, vendor, target, label, changed);
	if (err)
		return err;
	err = disp_set_exact(fdt, node, "clocks", clocks, sizeof(clocks),
			     &applied);
	if (err)
		return err;
	if (applied) {
		*changed = true;
		disp_log(fdt, node, "clocks = <&mmsys %u>", clk_id);
	}
	return 0;
}

static int __init disp_norm_ovl_wrapper(void *fdt, bool *changed)
{
	return disp_norm_block(fdt, DISP_OVL_PATH, DISP_OVL_VENDOR,
			       DISP_OVL_TARGET, "ovl", DISP_OVL_BASE,
			       MMSYS_DISP_OVL0, changed);
}

static int __init disp_norm_rdma_wrapper(void *fdt, bool *changed)
{
	return disp_norm_block(fdt, DISP_RDMA_PATH, DISP_RDMA_VENDOR,
			       DISP_RDMA_TARGET, "rdma", DISP_RDMA_BASE,
			       MMSYS_DISP_RDMA0, changed);
}

/* ------------------------------------------------------------------ */
/* dsi0@14014000 + synthesized csot nt36672a panel + OF graph          */
/* ------------------------------------------------------------------ */

/* Find a child named "port" or "port@N".  A "ports" wrapper is not
 * produced by this layer and is treated as a foreign graph.
 */
static int __init disp_find_port(const void *fdt, int dev)
{
	int child, found = -ENOENT;

	if (fdt_subnode_offset(fdt, dev, "ports") >= 0)
		return -EINVAL;
	fdt_for_each_subnode(child, fdt, dev) {
		const char *name = fdt_get_name(fdt, child, NULL);

		if (!name || strncmp(name, "port", 4))
			continue;
		if (name[4] != '\0' && name[4] != '@')
			continue;
		if (found >= 0)
			return -EINVAL;
		found = child;
	}
	return found;
}

static int __init disp_find_endpoint(const void *fdt, int port)
{
	int child, found = -ENOENT;

	fdt_for_each_subnode(child, fdt, port) {
		const char *name = fdt_get_name(fdt, child, NULL);

		if (!name || strncmp(name, "endpoint", 8))
			continue;
		if (name[8] != '\0' && name[8] != '@')
			continue;
		if (found >= 0)
			return -EINVAL;
		found = child;
	}
	return found;
}

/* Return 1 for a valid bidirectional dsi->panel graph, 0 if no graph at
 * all, negative for a foreign or malformed graph (park the DSI node).
 */
static int __init disp_graph_state(const void *fdt, int dsi, int *panel_out)
{
	int port, ep, rem, rem_port, panel, len, len2, child;
	const __be32 *rp, *bp;
	u32 local_ph, remote_ph;
	const void *compat;

	port = disp_find_port(fdt, dsi);
	if (port == -ENOENT)
		return 0;
	if (port < 0)
		return -EINVAL;
	ep = disp_find_endpoint(fdt, port);
	if (ep < 0)
		return -EINVAL;
	rp = fdt_getprop(fdt, ep, "remote-endpoint", &len);
	if (!rp || len != sizeof(u32))
		return -EINVAL;
	remote_ph = be32_to_cpu(*rp);
	rem = fdt_node_offset_by_phandle(fdt, remote_ph);
	if (rem < 0)
		return -EINVAL;
	rem_port = fdt_parent_offset(fdt, rem);
	if (rem_port < 0)
		return -EINVAL;
	panel = fdt_parent_offset(fdt, rem_port);
	if (panel < 0 || fdt_parent_offset(fdt, panel) != dsi)
		return -EINVAL;
	compat = fdt_getprop(fdt, panel, "compatible", &len);
	if (!disp_compat_has(compat, len, DISP_PANEL_COMPAT))
		return -EINVAL;
	bp = fdt_getprop(fdt, rem, "remote-endpoint", &len2);
	if (!bp || len2 != sizeof(u32))
		return -EINVAL;
	local_ph = disp_node_phandle(fdt, ep);
	if (!local_ph || be32_to_cpu(*bp) != local_ph)
		return -EINVAL;
	/* The panel must have exactly one endpoint under its port as well. */
	child = disp_find_endpoint(fdt, rem_port);
	if (child != rem)
		return -EINVAL;
	*panel_out = panel;
	return 1;
}

static int __init disp_find_panel_child(const void *fdt, int dsi)
{
	int child, len;
	const void *compat;

	fdt_for_each_subnode(child, fdt, dsi) {
		compat = fdt_getprop(fdt, child, "compatible", &len);
		if (disp_compat_has(compat, len, DISP_PANEL_COMPAT))
			return child;
	}
	return -ENOENT;
}

/* DSI is a bus node: panel@0 uses one-cell reg addressing.  The single
 * port/endpoint below it omit reg and use the OF graph default id 0.
 */
static int __init disp_graph_cells(void *fdt, int node)
{
	__be32 one = cpu_to_be32(1);
	__be32 zero = cpu_to_be32(0);
	bool applied;
	int err;

	err = disp_set_exact(fdt, node, "#address-cells", &one, sizeof(one),
			     &applied);
	if (err)
		return err;
	return disp_set_exact(fdt, node, "#size-cells", &zero, sizeof(zero),
			      &applied);
}

static int __init disp_add_panel_graph(void *fdt, int dsi, bool *changed)
{
	int pio, panel, pport, pep, dport, dep, glen, err;
	u32 gpio_cells, pio_ph, next;
	bool reset_ok = false;
	__be32 rst[3];

	pio = fdt_node_offset_by_compatible(fdt, -1, DISP_PINCTRL_COMPAT);
	if (pio >= 0) {
		pio_ph = disp_node_phandle(fdt, pio);
		if (pio_ph && fdt_getprop(fdt, pio, "gpio-controller", &glen) &&
		    !disp_read_u32(fdt, pio, "#gpio-cells", &gpio_cells) &&
		    gpio_cells == 2) {
			reset_ok = true;
		}
	}
	next = disp_next_phandle(fdt);
	if (!next || next >= 0xfffffffdu) {
		disp_skip("dsi0 panel", "cannot allocate endpoint phandles");
		return 0;
	}

	panel = fdt_add_subnode(fdt, dsi, DISP_PANEL_NAME);
	if (panel < 0)
		return panel;
	err = fdt_setprop_string(fdt, panel, "compatible", DISP_PANEL_COMPAT);
	if (err)
		goto err_panel;
	err = fdt_setprop_u32(fdt, panel, "reg", 0);
	if (err)
		goto err_panel;
	if (reset_ok) {
		rst[0] = cpu_to_be32(pio_ph);
		rst[1] = cpu_to_be32(DISP_PANEL_RESET_GPIO);
		rst[2] = cpu_to_be32(DISP_GPIO_ACTIVE_HIGH);
		err = fdt_setprop(fdt, panel, "reset-gpios", rst, sizeof(rst));
		if (err)
			goto err_panel;
	}
	pport = fdt_add_subnode(fdt, panel, "port");
	if (pport < 0) {
		err = pport;
		goto err_panel;
	}
	pep = fdt_add_subnode(fdt, pport, "endpoint");
	if (pep < 0) {
		err = pep;
		goto err_panel;
	}
	err = fdt_setprop_u32(fdt, pep, "phandle", next + 1);
	if (err)
		goto err_panel;
	err = fdt_setprop_u32(fdt, pep, "remote-endpoint", next);
	if (err)
		goto err_panel;

	dport = fdt_add_subnode(fdt, dsi, "port");
	if (dport < 0) {
		err = dport;
		goto err_panel;
	}
	dep = fdt_add_subnode(fdt, dport, "endpoint");
	if (dep < 0) {
		err = dep;
		goto err_dport;
	}
	err = fdt_setprop_u32(fdt, dep, "phandle", next);
	if (err)
		goto err_dport;
	err = fdt_setprop_u32(fdt, dep, "remote-endpoint", next + 1);
	if (err)
		goto err_dport;
	/* The DSI controller now has a reg-addressed child (panel@0). */
	err = disp_graph_cells(fdt, dsi);
	if (err)
		goto err_dport;

	*changed = true;
	disp_log(fdt, panel,
		 "node added: compatible=\"%s\" reg=<0>%s; phandle=<%u>",
		 DISP_PANEL_COMPAT,
		 reset_ok ? " reset-gpios=<&pinctrl 44 GPIO_ACTIVE_HIGH>" : "",
		 next + 1);
	disp_log(fdt, dport, "node added: single graph port/endpoint (implicit reg 0), phandle=<%u> remote-endpoint=<%u>",
		 next, next + 1);
	return 0;

err_dport:
	fdt_del_node(fdt, dport);
	/* dport was allocated after panel; panel's offset is unchanged. */
err_panel:
	fdt_del_node(fdt, panel);
	return err;
}

static int __init disp_norm_dsi(void *fdt, bool *changed)
{
	int node, len, err, ilen, panel = -1, existing, gs;
	const void *compat, *irq;
	u32 mmsys_ph, phy_ph;
	__be32 clocks[5], phys[1];
	const char names[] = "engine\0digital\0hs";
	const char phy_name[] = "dphy";
	bool applied, local_changed = false;

	if (!disp_mmsys_ready(fdt, &mmsys_ph) ||
	    !disp_phy_ready(fdt, &phy_ph)) {
		disp_skip("dsi0", "mmsys or MIPI-TX PHY not normalized/bound");
		return 0;
	}
	node = disp_find_node(fdt, DISP_DSI_PATH, DISP_DSI_VENDOR,
			      DISP_DSI_TARGET);
	if (node < 0)
		return 0;
	compat = fdt_getprop(fdt, node, "compatible", &len);
	if (!compat || len <= 0 ||
	    (!disp_compat_has(compat, len, DISP_DSI_VENDOR) &&
	     !disp_compat_has(compat, len, DISP_DSI_TARGET))) {
		disp_skip("dsi0", "compatible is not vendor dsi0");
		return 0;
	}
	if (disp_reg_check(fdt, node, DISP_DSI_BASE, DISP_REG_SIZE)) {
		disp_skip("dsi0", "reg does not match vendor dsi0");
		return 0;
	}
	irq = fdt_getprop(fdt, node, "interrupts", &ilen);
	if (!irq || ilen <= 0) {
		disp_skip("dsi0", "interrupts missing (5.15 probe requires IRQ)");
		return 0;
	}
	clocks[0] = cpu_to_be32(mmsys_ph);
	clocks[1] = cpu_to_be32(MMSYS_DSI0_MM_CK);
	clocks[2] = cpu_to_be32(mmsys_ph);
	clocks[3] = cpu_to_be32(MMSYS_DSI0_IF_CK);
	clocks[4] = cpu_to_be32(phy_ph);
	phys[0] = cpu_to_be32(phy_ph);
	if (disp_conflict(fdt, node, "clocks", clocks, sizeof(clocks)) ||
	    disp_conflict(fdt, node, "clock-names", names, sizeof(names)) ||
	    disp_conflict(fdt, node, "phys", phys, sizeof(phys)) ||
	    disp_conflict(fdt, node, "phy-names", phy_name,
			  sizeof(phy_name))) {
		disp_skip("dsi0", "existing clocks/clock-names/phys conflict; node left untouched");
		return 0;
	}
	gs = disp_graph_state(fdt, node, &panel);
	if (gs < 0) {
		disp_skip("dsi0", "foreign or malformed port graph; node left untouched");
		return 0;
	}
	if (gs == 0) {
		existing = disp_find_panel_child(fdt, node);
		if (existing >= 0) {
			disp_skip("dsi0", "panel node exists without our dsi endpoint graph");
			return 0;
		}
	}

	err = disp_add_compat_prop(fdt, node, DISP_DSI_VENDOR, DISP_DSI_TARGET,
				   "dsi0", &local_changed);
	if (err)
		goto out;
	err = disp_set_exact(fdt, node, "clocks", clocks, sizeof(clocks),
			     &applied);
	if (err)
		goto out;
	if (applied) {
		local_changed = true;
		disp_log(fdt, node,
			 "clocks = <&mmsys %u>, <&mmsys %u>, <&mipi_tx0>",
			 MMSYS_DSI0_MM_CK, MMSYS_DSI0_IF_CK);
	}
	err = disp_set_exact(fdt, node, "clock-names", names, sizeof(names),
			     &applied);
	if (err)
		goto out;
	if (applied) {
		local_changed = true;
		disp_log(fdt, node, "clock-names = \"engine\", \"digital\", \"hs\"");
	}
	err = disp_set_exact(fdt, node, "phys", phys, sizeof(phys), &applied);
	if (err)
		goto out;
	if (applied) {
		local_changed = true;
		disp_log(fdt, node, "phys = <&mipi_tx0>");
	}
	err = disp_set_exact(fdt, node, "phy-names", phy_name,
			     sizeof(phy_name), &applied);
	if (err)
		goto out;
	if (applied) {
		local_changed = true;
		disp_log(fdt, node, "phy-names = \"dphy\"");
	}
	if (gs == 0) {
		bool graph_changed = false;

		err = disp_add_panel_graph(fdt, node, &graph_changed);
		if (err)
			goto out;
		if (graph_changed)
			local_changed = true;
	}
out:
	if (local_changed)
		*changed = true;
	return err;
}

/* ------------------------------------------------------------------ */
/* Public API                                                          */
/* ------------------------------------------------------------------ */

bool __init begonia_display_dt_needs_normalize(const void *fdt)
{
	static const struct {
		const char *path;
		const char *vendor;
		const char *target;
	} nodes[] = {
		{ DISP_MMSYS_PATH, DISP_MMSYS_VENDOR, DISP_MMSYS_TARGET },
		{ DISP_MUTEX_PATH, DISP_MUTEX_VENDOR, DISP_MUTEX_TARGET },
		{ DISP_PHY_PATH, DISP_PHY_VENDOR, DISP_PHY_TARGET },
		{ DISP_OVL_PATH, DISP_OVL_VENDOR, DISP_OVL_TARGET },
		{ DISP_RDMA_PATH, DISP_RDMA_VENDOR, DISP_RDMA_TARGET },
		{ DISP_DSI_PATH, DISP_DSI_VENDOR, DISP_DSI_TARGET },
	};
	unsigned int i;

	if (!fdt || fdt_check_header(fdt) != 0)
		return false;
	if (!disp_is_mt6785(fdt))
		return false;
	for (i = 0; i < ARRAY_SIZE(nodes); i++) {
		int node, len;
		const void *compat;

		node = disp_find_node(fdt, nodes[i].path, nodes[i].vendor,
				      nodes[i].target);
		if (node < 0)
			continue;
		compat = fdt_getprop(fdt, node, "compatible", &len);
		if (disp_compat_has(compat, len, nodes[i].vendor) &&
		    !disp_compat_has(compat, len, nodes[i].target))
			return true;
	}
	return false;
}

int __init begonia_display_dt_normalize(void *fdt, bool *changed)
{
	bool total = false, c;
	int first_err = 0, err, root;

	if (changed)
		*changed = false;
	if (!fdt || fdt_check_header(fdt) != 0)
		return -EINVAL;
	if (!disp_is_mt6785(fdt))
		return 0;
	root = fdt_path_offset(fdt, "/");
	if (root < 0)
		return root;
	if (fdt_address_cells(fdt, root) != 2 ||
	    fdt_size_cells(fdt, root) != 2) {
		disp_skip("all", "root address/size cells are not 2/2");
		return 0;
	}

#define DISP_RUN(fn) do {						\
		c = false;							\
		err = fn(fdt, &c);						\
		total = total || c;						\
		if (err && !first_err)						\
			first_err = err;					\
	} while (0)

	DISP_RUN(disp_norm_mmsys);
	DISP_RUN(disp_norm_mutex);
	DISP_RUN(disp_norm_phy);
	DISP_RUN(disp_norm_ovl_wrapper);
	DISP_RUN(disp_norm_rdma_wrapper);
	DISP_RUN(disp_norm_smi);
	DISP_RUN(disp_norm_dsi);
#undef DISP_RUN

	if (changed)
		*changed = total;
	if (total)
		begonia_diag(2, "%s: normalization %s (first_err=%d)\n",
			     DISP_TAG, first_err ? "incomplete" : "complete",
			     first_err);
	return first_err;
}
