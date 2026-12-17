// SPDX-License-Identifier: GPL-2.0-only
/*
 * Host test harness for drivers/soc/mediatek/begonia_dt_compat.c
 * (Begonia P3-C.3 v12 + P3-D.0 USB preparation: pinctrl + PMIC + regulators
 *  + UFS + UART APDMA + MTU3 gadget-only normalization; regulator phandles
 *  are moved onto the cloned rails).
 *
 * Builds synthetic vendor-style FDTs with the bundled libfdt, runs the
 * conversion hook and checks the result.  No kernel headers are needed
 * beyond the small shims in ./shim/linux.
 */

#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <libfdt.h>
#include <linux/types.h>
#include <linux/kernel.h>

void *initial_boot_params;
int shim_verbose;
bool initcall_debug;

static unsigned char shim_va_area[0x40000];

void *shim_va(unsigned long long pa)
{
	(void)pa;
	return shim_va_area;
}

static int shim_alloc_count;
static int shim_free_count;
static int shim_freed_ok;
static size_t shim_last_size;

void *memblock_alloc(size_t size, size_t align)
{
	void *p = malloc(size);

	(void)align;
	shim_alloc_count++;
	shim_last_size = size;
	return p;
}

void memblock_free_ptr(void *ptr, size_t size)
{
	shim_free_count++;
	if (size == shim_last_size)
		shim_freed_ok++;
	free(ptr);
}

bool early_init_dt_verify(void *params)
{
	if (!params || fdt_check_header(params) != 0)
		return false;
	initial_boot_params = params;
	return true;
}

extern void begonia_dt_compat_early_fixup(void);

static int failures;

#define CHECK(cond) do { \
	if (!(cond)) { \
		fprintf(stderr, "  FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
		failures++; \
		return; \
	} \
} while (0)

#define F(x) do { \
	int _e = (x); \
	if (_e) { \
		fprintf(stderr, "  libfdt error %d at %s:%d: %s\n", \
			_e, __FILE__, __LINE__, #x); \
		exit(2); \
	} \
} while (0)

#define BIG_CAP		(256 * 1024)
#define RAILS_MAX	80

struct cfg {
	bool with_pmic;
	bool with_regulators;
	bool prebuilt_regs_container;
	bool pinctrl_already;
	bool pmic_already;
	bool bad_phandle;
	bool non_target;
	bool invalid_pmic_compat;
	bool with_ufs;
	bool ufs_no_phy;
	bool ufs_already;
	bool ufs_no_clocks;
	bool ufs_no_clock_names;
	bool ufs_phy_first;
	bool ufs_dup_phandle;
	bool ufs_invalid_phandle;
	bool ufs_no_infracfg;
	bool with_uart;
	bool uart_requests_present;
	bool uart_33bits_present;
	bool uart_bad_reg;
	bool with_usb;
	bool usb_already;
	bool usb_no_vusb;
	int rail_count;
	bool big_rails;
	int rail_payload;
};

#define TEST_UFS_PHY_PHANDLE	0x130
#define TEST_UFS_HOST_PHANDLE	0x126
#define TEST_UFS_INFRA_PHANDLE	0x21

static const char both_pmic_compat[] =
	"mediatek,mt6359-pmic\0mediatek,mt6359";

static void add_reg_node(void *fdt, const char *name, u32 base, u32 phandle)
{
	char node[64];
	u32 reg[4] = { 0, cpu_to_be32(base), 0, cpu_to_be32(0x1000) };

	snprintf(node, sizeof(node), "%s@%x", name, base);
	F(fdt_begin_node(fdt, node));
	F(fdt_property_u32(fdt, "phandle", phandle));
	F(fdt_property(fdt, "reg", reg, sizeof(reg)));
	F(fdt_end_node(fdt));
}

static void add_rails(void *fdt, const struct cfg *c)
{
	int r;
	char *big = NULL;

	if (c->big_rails) {
		big = malloc(c->rail_payload);
		memset(big, 0x41, c->rail_payload);
	}
	for (r = 0; r < c->rail_count; r++) {
		char rn[32];

		snprintf(rn, sizeof(rn), "ldo_test%d", r);
		F(fdt_begin_node(fdt, rn));
		F(fdt_property_string(fdt, "regulator-name", rn));
		F(fdt_property_u32(fdt, "regulator-min-microvolt", 1800000));
		F(fdt_property_u32(fdt, "phandle", 0x100 + r));
		if (big)
			F(fdt_property(fdt, "big-prop", big, c->rail_payload));
		F(fdt_end_node(fdt));
	}
	if (c->with_usb && !c->usb_no_vusb) {
		F(fdt_begin_node(fdt, "ldo_vusb"));
		F(fdt_property_string(fdt, "regulator-name", "vusb"));
		F(fdt_property_u32(fdt, "regulator-min-microvolt", 3000000));
		F(fdt_property_u32(fdt, "regulator-max-microvolt", 3000000));
		F(fdt_property_u32(fdt, "phandle", 0xce));
		F(fdt_end_node(fdt));
	}
	free(big);
}

static void add_ufs_phy_node(void *fdt, const struct cfg *c)
{
	u32 reg[4] = { 0, cpu_to_be32(0x11fa0000), 0, cpu_to_be32(0xc000) };
	u32 clocks[4] = {
		cpu_to_be32(TEST_UFS_INFRA_PHANDLE), cpu_to_be32(0x3e),
		cpu_to_be32(TEST_UFS_INFRA_PHANDLE), cpu_to_be32(0x40),
	};
	u32 ph = TEST_UFS_PHY_PHANDLE;

	if (c->ufs_dup_phandle)
		ph = 0x1d;
	else if (c->ufs_invalid_phandle)
		ph = 0xfffffffeU;

	F(fdt_begin_node(fdt, "ufs_mphy@11fa0000"));
	if (c->ufs_already)
		F(fdt_property(fdt, "compatible",
			"mediatek,ufs_mphy\0mediatek,mt8183-ufsphy",
			sizeof("mediatek,ufs_mphy\0mediatek,mt8183-ufsphy")));
	else
		F(fdt_property_string(fdt, "compatible", "mediatek,ufs_mphy"));
	F(fdt_property(fdt, "reg", reg, sizeof(reg)));
	if (c->ufs_already) {
		F(fdt_property_u32(fdt, "#phy-cells", 0));
		F(fdt_property(fdt, "clocks", clocks, sizeof(clocks)));
		F(fdt_property(fdt, "clock-names",
			       "unipro\0mp", sizeof("unipro\0mp")));
		F(fdt_property_u32(fdt, "phandle", ph));
	} else if (c->ufs_dup_phandle || c->ufs_invalid_phandle) {
		F(fdt_property_u32(fdt, "phandle", ph));
	}
	F(fdt_end_node(fdt));
}

static void add_ufs_host_node(void *fdt, const struct cfg *c)
{
	u32 reg[4] = { 0, cpu_to_be32(0x11270000), 0, cpu_to_be32(0x2300) };
	u32 intr[3] = { 0, cpu_to_be32(0x68), cpu_to_be32(8) };
	u32 vclocks[8] = {
		cpu_to_be32(TEST_UFS_INFRA_PHANDLE), cpu_to_be32(0x4f),
		cpu_to_be32(TEST_UFS_INFRA_PHANDLE), cpu_to_be32(0x3e),
		cpu_to_be32(TEST_UFS_INFRA_PHANDLE), cpu_to_be32(0x40),
		cpu_to_be32(TEST_UFS_INFRA_PHANDLE), cpu_to_be32(0x50),
	};
	u32 freqs[8] = { 0 };
	u32 supply = cpu_to_be32(0x58);
	u32 phys = cpu_to_be32(TEST_UFS_PHY_PHANDLE);

	F(fdt_begin_node(fdt, "ufshci@11270000"));
	if (c->ufs_already)
		F(fdt_property(fdt, "compatible",
			"mediatek,ufshci\0mediatek,mt8183-ufshci",
			sizeof("mediatek,ufshci\0mediatek,mt8183-ufshci")));
	else
		F(fdt_property_string(fdt, "compatible", "mediatek,ufshci"));
	F(fdt_property(fdt, "reg", reg, sizeof(reg)));
	F(fdt_property(fdt, "interrupts", intr, sizeof(intr)));
	if (c->ufs_already) {
		F(fdt_property(fdt, "clocks", vclocks, sizeof(vclocks)));
		F(fdt_property(fdt, "clock-names",
			       "ufs\0unipro\0mp\0aes", sizeof("ufs\0unipro\0mp\0aes")));
		F(fdt_property(fdt, "freq-table-hz", freqs, sizeof(freqs)));
		F(fdt_property(fdt, "phys", &phys, sizeof(phys)));
	} else {
		if (!c->ufs_no_clocks)
			F(fdt_property(fdt, "clocks", vclocks, sizeof(vclocks)));
		if (!c->ufs_no_clock_names)
			F(fdt_property_string(fdt, "clock-names",
				"ufs0-clock\0ufs0-unipro-clk\0ufs0-mp-clk\0ufs0-aes-clk"));
		F(fdt_property(fdt, "freq-table-hz", freqs, sizeof(freqs)));
		F(fdt_property(fdt, "vcc-supply", &supply, sizeof(supply)));
	}
	F(fdt_property_u32(fdt, "phandle", TEST_UFS_HOST_PHANDLE));
	F(fdt_end_node(fdt));
}

static void add_ufs_nodes(void *fdt, const struct cfg *c)
{
	if (!c->with_ufs)
		return;
	if (!c->ufs_no_phy && c->ufs_phy_first)
		add_ufs_phy_node(fdt, c);
	add_ufs_host_node(fdt, c);
	if (!c->ufs_no_phy && !c->ufs_phy_first)
		add_ufs_phy_node(fdt, c);
}

static void add_uart_nodes(void *fdt, const struct cfg *c)
{
	u32 dreg[16] = {
		0, cpu_to_be32(0x11000880), 0, cpu_to_be32(0x80),
		0, cpu_to_be32(0x11000900), 0, cpu_to_be32(0x80),
		0, cpu_to_be32(0x11000980), 0, cpu_to_be32(0x80),
		0, cpu_to_be32(0x11000a00), 0, cpu_to_be32(0x80),
	};
	u32 dintr[12] = {
		0, cpu_to_be32(0x86), cpu_to_be32(8),
		0, cpu_to_be32(0x87), cpu_to_be32(8),
		0, cpu_to_be32(0x88), cpu_to_be32(8),
		0, cpu_to_be32(0x89), cpu_to_be32(8),
	};
	u32 dclk[2] = { cpu_to_be32(TEST_UFS_INFRA_PHANDLE), cpu_to_be32(0x2b) };
	u32 dmas0[4] = {
		cpu_to_be32(0x32), cpu_to_be32(0),
		cpu_to_be32(0x32), cpu_to_be32(1),
	};
	u32 dmas1[4] = {
		cpu_to_be32(0x32), cpu_to_be32(2),
		cpu_to_be32(0x32), cpu_to_be32(3),
	};
	u32 sreg0[4] = { 0, cpu_to_be32(0x11002000), 0, cpu_to_be32(0x1000) };
	u32 sreg1[4] = { 0, cpu_to_be32(0x11003000), 0, cpu_to_be32(0x1000) };
	u32 sint0[3] = { 0, cpu_to_be32(0x73), cpu_to_be32(8) };
	u32 sint1[3] = { 0, cpu_to_be32(0x74), cpu_to_be32(8) };
	u32 sclk0[3] = { cpu_to_be32(0x13), cpu_to_be32(TEST_UFS_INFRA_PHANDLE),
			 cpu_to_be32(0x15) };
	u32 sclk1[3] = { cpu_to_be32(0x13), cpu_to_be32(TEST_UFS_INFRA_PHANDLE),
			 cpu_to_be32(0x16) };
	int rlen = c->uart_bad_reg ? 12 : (int)sizeof(dreg);

	if (!c->with_uart)
		return;

	F(fdt_begin_node(fdt, "dma-controller@11000880"));
	F(fdt_property_string(fdt, "compatible", "mediatek,mt6577-uart-dma"));
	F(fdt_property(fdt, "reg", dreg, rlen));
	F(fdt_property(fdt, "interrupts", dintr, sizeof(dintr)));
	F(fdt_property(fdt, "clocks", dclk, sizeof(dclk)));
	F(fdt_property_string(fdt, "clock-names", "apdma"));
	F(fdt_property_u32(fdt, "#dma-cells", 1));
	F(fdt_property_u32(fdt, "dma-bits", 0x22));
	F(fdt_property_u32(fdt, "phandle", 0x32));
	if (c->uart_requests_present)
		F(fdt_property_u32(fdt, "dma-requests", 4));
	if (c->uart_33bits_present)
		F(fdt_property(fdt, "mediatek,dma-33bits", NULL, 0));
	F(fdt_end_node(fdt));

	F(fdt_begin_node(fdt, "serial@11002000"));
	F(fdt_property_string(fdt, "compatible", "mediatek,mt6577-uart"));
	F(fdt_property(fdt, "reg", sreg0, sizeof(sreg0)));
	F(fdt_property(fdt, "interrupts", sint0, sizeof(sint0)));
	F(fdt_property(fdt, "clocks", sclk0, sizeof(sclk0)));
	F(fdt_property(fdt, "clock-names", "baud\0bus", sizeof("baud\0bus")));
	F(fdt_property(fdt, "dmas", dmas0, sizeof(dmas0)));
	F(fdt_property(fdt, "dma-names", "tx\0rx", sizeof("tx\0rx")));
	F(fdt_property_u32(fdt, "phandle", 0x101));
	F(fdt_end_node(fdt));

	F(fdt_begin_node(fdt, "serial@11003000"));
	F(fdt_property_string(fdt, "compatible", "mediatek,mt6577-uart"));
	F(fdt_property(fdt, "reg", sreg1, sizeof(sreg1)));
	F(fdt_property(fdt, "interrupts", sint1, sizeof(sint1)));
	F(fdt_property(fdt, "clocks", sclk1, sizeof(sclk1)));
	F(fdt_property(fdt, "clock-names", "baud\0bus", sizeof("baud\0bus")));
	F(fdt_property(fdt, "dmas", dmas1, sizeof(dmas1)));
	F(fdt_property(fdt, "dma-names", "tx\0rx", sizeof("tx\0rx")));
	F(fdt_property_u32(fdt, "phandle", 0x102));
	F(fdt_end_node(fdt));
}

static void add_usb_nodes(void *fdt, const struct cfg *c)
{
	u32 reg[8] = {
		0, cpu_to_be32(0x11201000), 0, cpu_to_be32(0x3000),
		0, cpu_to_be32(0x11203e00), 0, cpu_to_be32(0x100),
	};
	u32 intr[3] = { 0, cpu_to_be32(0x60), cpu_to_be32(8) };
	u32 clk[4] = {
		cpu_to_be32(TEST_UFS_INFRA_PHANDLE), cpu_to_be32(0x5b),
		cpu_to_be32(TEST_UFS_INFRA_PHANDLE), cpu_to_be32(0x69),
	};
	u32 phys[2] = { cpu_to_be32(0x33), cpu_to_be32(0) };
	u32 extcon = cpu_to_be32(0x34);
	u32 supply = cpu_to_be32(0xce);

	if (!c->with_usb)
		return;
	F(fdt_begin_node(fdt, "mtu3_0@11200000"));
	F(fdt_property_string(fdt, "compatible", "mediatek,mt6785-mtu3"));
	F(fdt_property(fdt, "reg", reg, sizeof(reg)));
	F(fdt_property_string(fdt, "reg-names", "mac\0ippc"));
	F(fdt_property(fdt, "interrupts", intr, sizeof(intr)));
	F(fdt_property_string(fdt, "interrupt-names", "ssusb_mac"));
	F(fdt_property(fdt, "clocks", clk, sizeof(clk)));
	if (c->usb_already)
		F(fdt_property(fdt, "clock-names", "sys_ck\0ref_ck",
			       sizeof("sys_ck\0ref_ck")));
	else
		F(fdt_property(fdt, "clock-names", "sys_ck\0rel_clk",
			       sizeof("sys_ck\0rel_clk")));
	F(fdt_property_u32(fdt, "phy-cells", 1));
	F(fdt_property(fdt, "phys", phys, sizeof(phys)));
	F(fdt_property_string(fdt, "phy-names", "port0_phy"));
	F(fdt_property(fdt, "extcon", &extcon, sizeof(extcon)));
	F(fdt_property_string(fdt, "dr_mode",
			      c->usb_already ? "peripheral" : "otg"));
	if (c->usb_already)
		F(fdt_property(fdt, "vusb33-supply", &supply, sizeof(supply)));
	F(fdt_property_string(fdt, "status", "okay"));
	F(fdt_property_u32(fdt, "phandle", 0x11e));
	F(fdt_end_node(fdt));
}

static void add_extra_nodes(void *fdt)
{
	u32 mem_reg[4] = { 0, cpu_to_be32(0x40000000), 0, cpu_to_be32(0x3e605000) };
	u32 rsv_reg[4] = { 0, cpu_to_be32(0x4d000000), 0, cpu_to_be32(0x10000) };

	F(fdt_begin_node(fdt, "chosen"));
	F(fdt_property_string(fdt, "bootargs",
			      "console=tty0 console=ttyS0,921600n1 root=/dev/ram quiet"));
	F(fdt_property_string(fdt, "stdout-path", "serial0:921600n8"));
	F(fdt_end_node(fdt));

	F(fdt_begin_node(fdt, "memory@40000000"));
	F(fdt_property(fdt, "reg", mem_reg, sizeof(mem_reg)));
	F(fdt_property_string(fdt, "device_type", "memory"));
	F(fdt_end_node(fdt));

	F(fdt_begin_node(fdt, "reserved-memory"));
	F(fdt_property_u32(fdt, "#address-cells", 2));
	F(fdt_property_u32(fdt, "#size-cells", 2));
	F(fdt_property(fdt, "ranges", NULL, 0));
	F(fdt_begin_node(fdt, "mblock-12-ram_console@4d000000"));
	F(fdt_property(fdt, "reg", rsv_reg, sizeof(rsv_reg)));
	F(fdt_property(fdt, "no-map", NULL, 0));
	F(fdt_end_node(fdt));
	F(fdt_end_node(fdt));

	F(fdt_begin_node(fdt, "firmware"));
	F(fdt_begin_node(fdt, "android"));
	F(fdt_property_string(fdt, "compatible", "android,firmware"));
	F(fdt_end_node(fdt));
	F(fdt_end_node(fdt));
}

static void *build_dt(const struct cfg *c)
{
	void *buf = calloc(1, BIG_CAP);
	u32 one = cpu_to_be32(1), eint = cpu_to_be32(0x1c), bases[8] = { cpu_to_be32(0x14), cpu_to_be32(0x15), cpu_to_be32(0x16), cpu_to_be32(0x17), cpu_to_be32(0x18), cpu_to_be32(0x19), cpu_to_be32(0x1a), cpu_to_be32(0x1b) };
	u32 zero_reg[36];

	if (!buf)
		exit(2);
	memset(zero_reg, 0, sizeof(zero_reg));
	if (c->bad_phandle)
		bases[3] = cpu_to_be32(0x9999);

	F(fdt_create(buf, BIG_CAP));
	F(fdt_finish_reservemap(buf));
	F(fdt_begin_node(buf, ""));
	F(fdt_property_string(buf, "compatible",
			      c->non_target ? "mediatek,MT6795" : "mediatek,MT6785"));
	F(fdt_property_string(buf, "model", "MT6785V/CC"));
	F(fdt_property_u32(buf, "#address-cells", 2));
	F(fdt_property_u32(buf, "#size-cells", 2));
	F(fdt_property(buf, "interrupt-parent", &one, sizeof(one)));

	add_reg_node(buf, "gpio", 0x10005000, 0x14);
	add_reg_node(buf, "iocfg_rm", 0x11c20000, 0x15);
	add_reg_node(buf, "iocfg_br", 0x11d10000, 0x16);
	add_reg_node(buf, "iocfg_bl", 0x11e20000, 0x17);
	add_reg_node(buf, "iocfg_lb", 0x11e70000, 0x18);
	add_reg_node(buf, "iocfg_rt", 0x11ea0000, 0x19);
	add_reg_node(buf, "iocfg_lt", 0x11f20000, 0x1a);
	add_reg_node(buf, "iocfg_tl", 0x11f30000, 0x1b);
	add_reg_node(buf, "apirq", 0x1000b000, 0x1c);

	F(fdt_begin_node(buf, "pinctrl"));
	F(fdt_property_u32(buf, "phandle", 0x1d));
	F(fdt_property_string(buf, "compatible", "mediatek,mt6785-pinctrl"));
	if (c->pinctrl_already) {
		F(fdt_property(buf, "reg", zero_reg, sizeof(zero_reg)));
		F(fdt_property_string(buf, "reg-names",
			"gpio\0iocfg_rm\0iocfg_br\0iocfg_bl\0iocfg_lb\0iocfg_rt\0iocfg_lt\0iocfg_tl\0eint"));
	} else {
		F(fdt_property(buf, "reg_bases", bases, sizeof(bases)));
		F(fdt_property(buf, "reg_base_eint", &eint, sizeof(eint)));
	}
	F(fdt_property_u32(buf, "interrupts", 0xcc));
	F(fdt_end_node(buf));

	F(fdt_begin_node(buf, "pwrap@1000d000"));
	F(fdt_property_string(buf, "compatible", "mediatek,mt6785-pwrap"));
	F(fdt_property_u32(buf, "phandle", 0x1f));
	if (c->with_pmic) {
		F(fdt_begin_node(buf, "mt6359-pmic"));
		if (c->pmic_already)
			F(fdt_property(buf, "compatible", both_pmic_compat, sizeof(both_pmic_compat)));
		else
			F(fdt_property_string(buf, "compatible",
				c->invalid_pmic_compat ? "mediatek,mt6359-bogus" : "mediatek,mt6359-pmic"));
		F(fdt_property_u32(buf, "phandle", 0xbd));
		if (c->with_regulators) {
			F(fdt_begin_node(buf, "mt6359regulator"));
			F(fdt_property_string(buf, "compatible", "mediatek,mt6359-regulator"));
			F(fdt_property_u32(buf, "phandle", 0xc0));
			add_rails(buf, c);
			if (c->prebuilt_regs_container) {
				F(fdt_begin_node(buf, "regulators"));
				F(fdt_end_node(buf));
			}
			F(fdt_end_node(buf));
		}
		F(fdt_end_node(buf));
	}
	F(fdt_end_node(buf));
	add_extra_nodes(buf);
	if ((c->with_ufs && !c->ufs_no_infracfg) || c->with_uart ||
	    c->with_usb) {
		F(fdt_begin_node(buf, "infracfg_ao@10001000"));
		F(fdt_property_string(buf, "compatible",
				      "mediatek,infracfg_ao\0syscon"));
		F(fdt_property_u32(buf, "#clock-cells", 1));
		F(fdt_property_u32(buf, "phandle", TEST_UFS_INFRA_PHANDLE));
		F(fdt_end_node(buf));
	}
	add_ufs_nodes(buf, c);
	add_uart_nodes(buf, c);
	add_usb_nodes(buf, c);
	F(fdt_end_node(buf));
	F(fdt_end_node(buf));
	F(fdt_finish(buf));
	return buf;
}

static int count_subnodes(void *fdt, int node)
{
	int c, n = 0;

	fdt_for_each_subnode(c, fdt, node)
		n++;
	return n;
}

static void check_pinctrl(void *fdt)
{
	int node = fdt_path_offset(fdt, "/pinctrl");
	const void *prop;
	int len;
	const u32 *w;
	static const char expect[] =
		"gpio\0iocfg_rm\0iocfg_br\0iocfg_bl\0iocfg_lb\0iocfg_rt\0iocfg_lt\0iocfg_tl\0eint";
	const u32 bases[9] = { 0x10005000, 0x11c20000, 0x11d10000, 0x11e20000,
			       0x11e70000, 0x11ea0000, 0x11f20000, 0x11f30000,
			       0x1000b000 };
	int i;

	CHECK(node >= 0);
	prop = fdt_getprop(fdt, node, "reg", &len);
	CHECK(prop != NULL);
	CHECK(len == 9 * 4 * 4);
	w = prop;
	for (i = 0; i < 9; i++) {
		CHECK(w[i * 4 + 0] == 0);
		CHECK(be32_to_cpu(w[i * 4 + 1]) == bases[i]);
		CHECK(w[i * 4 + 2] == 0);
		CHECK(be32_to_cpu(w[i * 4 + 3]) == 0x1000);
	}
	prop = fdt_getprop(fdt, node, "reg-names", &len);
	CHECK(prop != NULL);
	CHECK(len == (int)sizeof(expect));
	CHECK(len == 73);
	CHECK(memcmp(prop, expect, len) == 0);
}

static int find_pmic(void *fdt)
{
	return fdt_path_offset(fdt, "/pwrap@1000d000/mt6359-pmic");
}

static int compat_has(void *fdt, int node, const char *want)
{
	const char *p;
	const void *prop;
	int len;

	prop = fdt_getprop(fdt, node, "compatible", &len);
	if (!prop || len <= 0)
		return 0;
	for (p = prop; p < (const char *)prop + len; p += strlen(p) + 1) {
		if (!strcmp(p, want))
			return 1;
		if (p + strlen(p) + 1 >= (const char *)prop + len)
			break;
	}
	return 0;
}

static void check_ufs(void *fdt)
{
	int host = fdt_path_offset(fdt, "/ufshci@11270000");
	int phy = fdt_path_offset(fdt, "/ufs_mphy@11fa0000");
	const void *prop;
	const u32 *w;
	int len;
	u32 ph;

	CHECK(host >= 0);
	CHECK(phy >= 0);
	CHECK(compat_has(fdt, host, "mediatek,ufshci"));
	CHECK(compat_has(fdt, host, "mediatek,mt8183-ufshci"));
	CHECK(compat_has(fdt, phy, "mediatek,ufs_mphy"));
	CHECK(compat_has(fdt, phy, "mediatek,mt8183-ufsphy"));

	prop = fdt_getprop(fdt, host, "clock-names", &len);
	CHECK(prop != NULL);
	CHECK(len == (int)sizeof("ufs\0unipro\0mp\0aes"));
	CHECK(memcmp(prop, "ufs\0unipro\0mp\0aes", len) == 0);
	prop = fdt_getprop(fdt, phy, "clock-names", &len);
	CHECK(prop != NULL);
	CHECK(len == (int)sizeof("unipro\0mp"));
	CHECK(memcmp(prop, "unipro\0mp", len) == 0);

	prop = fdt_getprop(fdt, host, "clocks", &len);
	CHECK(prop != NULL);
	CHECK(len == 8 * 4);
	w = prop;
	CHECK(be32_to_cpu(w[0]) == TEST_UFS_INFRA_PHANDLE &&
	      be32_to_cpu(w[1]) == 0x4f);
	CHECK(be32_to_cpu(w[2]) == TEST_UFS_INFRA_PHANDLE &&
	      be32_to_cpu(w[3]) == 0x3e);
	CHECK(be32_to_cpu(w[4]) == TEST_UFS_INFRA_PHANDLE &&
	      be32_to_cpu(w[5]) == 0x40);
	CHECK(be32_to_cpu(w[6]) == TEST_UFS_INFRA_PHANDLE &&
	      be32_to_cpu(w[7]) == 0x50);
	prop = fdt_getprop(fdt, phy, "clocks", &len);
	CHECK(prop != NULL);
	CHECK(len == 4 * 4);
	w = prop;
	CHECK(be32_to_cpu(w[0]) == TEST_UFS_INFRA_PHANDLE &&
	      be32_to_cpu(w[1]) == 0x3e);
	CHECK(be32_to_cpu(w[2]) == TEST_UFS_INFRA_PHANDLE &&
	      be32_to_cpu(w[3]) == 0x40);

	prop = fdt_getprop(fdt, host, "freq-table-hz", &len);
	CHECK(prop != NULL && len == 8 * 4);
	prop = fdt_getprop(fdt, phy, "#phy-cells", &len);
	CHECK(prop != NULL && len == 4 &&
	      be32_to_cpu(*(const u32 *)prop) == 0);

	prop = fdt_getprop(fdt, host, "phys", &len);
	CHECK(prop != NULL && len == 4);
	ph = be32_to_cpu(*(const u32 *)prop);
	CHECK(ph != 0 && ph < 0xfffffffdU);
	CHECK(ph == (u32)fdt_get_phandle(fdt, phy));
	CHECK(fdt_getprop(fdt, phy, "linux,phandle", NULL) == NULL);
	CHECK(fdt_getprop(fdt, phy, "phandle", NULL) != NULL);
}

static void check_uart_dma(void *fdt)
{
	int dma = fdt_path_offset(fdt, "/dma-controller@11000880");
	const void *p;
	int len;

	CHECK(dma >= 0);
	p = fdt_getprop(fdt, dma, "dma-requests", &len);
	CHECK(p != NULL && len == 4);
	CHECK(be32_to_cpu(*(const u32 *)p) == 4);
	p = fdt_getprop(fdt, dma, "mediatek,dma-33bits", &len);
	CHECK(p != NULL && len == 0);
	CHECK(fdt_get_phandle(fdt, dma) == 0x32);
}

static void check_usb_gadget(void *fdt)
{
	int node = fdt_path_offset(fdt, "/mtu3_0@11200000");
	int rail;
	const void *p;
	int len;
	u32 ph;

	CHECK(node >= 0);
	CHECK(compat_has(fdt, node, "mediatek,mt6785-mtu3"));
	CHECK(!compat_has(fdt, node, "mediatek,mtu3"));
	p = fdt_getprop(fdt, node, "clock-names", &len);
	CHECK(p != NULL && len == (int)sizeof("sys_ck\0ref_ck"));
	CHECK(memcmp(p, "sys_ck\0ref_ck", len) == 0);
	p = fdt_getprop(fdt, node, "dr_mode", &len);
	CHECK(p != NULL && len == (int)sizeof("peripheral"));
	CHECK(memcmp(p, "peripheral", len) == 0);
	rail = fdt_path_offset(fdt,
		"/pwrap@1000d000/mt6359-pmic/mt6359regulator/regulators/ldo_vusb");
	CHECK(rail >= 0);
	CHECK(fdt_get_phandle(fdt, rail) == 0xce);
	p = fdt_getprop(fdt, node, "vusb33-supply", &len);
	CHECK(p != NULL && len == 4);
	ph = be32_to_cpu(*(const u32 *)p);
	CHECK(ph == 0xce);
	CHECK((u32)fdt_get_phandle(fdt, rail) == ph);
	/* vendor-only properties are preserved untouched */
	p = fdt_getprop(fdt, node, "phy-cells", &len);
	CHECK(p != NULL && len == 4 && be32_to_cpu(*(const u32 *)p) == 1);
	p = fdt_getprop(fdt, node, "extcon", &len);
	CHECK(p != NULL && len == 4);
	p = fdt_getprop(fdt, node, "clocks", &len);
	CHECK(p != NULL && len == 16);
}

static void check_prop_equal(void *a, void *b, const char *path,
			     const char *prop)
{
	int na = fdt_path_offset(a, path), nb = fdt_path_offset(b, path);
	const void *pa, *pb;
	int la, lb;

	CHECK(na >= 0);
	CHECK(nb >= 0);
	pa = fdt_getprop(a, na, prop, &la);
	pb = fdt_getprop(b, nb, prop, &lb);
	CHECK(pa != NULL);
	CHECK(pb != NULL);
	CHECK(la == lb);
	CHECK(memcmp(pa, pb, la) == 0);
}

static void check_pmic_and_regs(void *fdt, int nrails)
{
	int pmic = find_pmic(fdt);
	int regnode, regs;
	int node;

	CHECK(pmic >= 0);
	CHECK(compat_has(fdt, pmic, "mediatek,mt6359-pmic"));
	CHECK(compat_has(fdt, pmic, "mediatek,mt6359"));
	regnode = fdt_subnode_offset(fdt, pmic, "mt6359regulator");
	CHECK(regnode >= 0);
	regs = fdt_subnode_offset(fdt, regnode, "regulators");
	CHECK(regs >= 0);
	CHECK(count_subnodes(fdt, regs) == nrails);
	node = fdt_path_offset(fdt, "/pwrap@1000d000/mt6359-pmic/mt6359regulator/regulators/ldo_test0");
	CHECK(node >= 0);
	CHECK(fdt_getprop(fdt, node, "regulator-name", NULL) != NULL);
	/* the clone takes over the vendor phandle (0x100 + rail index) */
	CHECK(fdt_get_phandle(fdt, node) == 0x100);
	CHECK(fdt_getprop(fdt, node, "linux,phandle", NULL) == NULL);
	CHECK(fdt_getprop(fdt, node, "regulator-min-microvolt", NULL) != NULL);
	/* supply phandle resolution lands on the registered clone */
	CHECK(fdt_node_offset_by_phandle(fdt, 0x100) == node);
	/* original rail node stays but loses its phandle (no duplicate) */
	node = fdt_path_offset(fdt, "/pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_test0");
	CHECK(node >= 0);
	CHECK(fdt_getprop(fdt, node, "phandle", NULL) == NULL);
	CHECK(fdt_getprop(fdt, node, "linux,phandle", NULL) == NULL);
}

static void reset_counters(void)
{
	shim_alloc_count = 0;
	shim_free_count = 0;
	shim_freed_ok = 0;
}

/* 1. normal vendor DT: full conversion */
static void test_normal_vendor(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true, .rail_count = 3 };
	void *dt = build_dt(&c);

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	CHECK(shim_alloc_count == 1);
	CHECK(shim_free_count == 0);
	check_pinctrl((void *)initial_boot_params);
	check_pmic_and_regs((void *)initial_boot_params, 3);
	free((void *)initial_boot_params);
}

/* 2. already converted DT: no-op, no allocation */
static void test_already_converted(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .pinctrl_already = true, .pmic_already = true,
			 .prebuilt_regs_container = true, .rail_count = 2 };
	void *dt = build_dt(&c);

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == dt);
	CHECK(shim_alloc_count == 0);
	free(dt);
}

/* 3. missing PMIC node: pinctrl still fixed, no crash */
static void test_missing_pmic(void)
{
	struct cfg c = { .with_pmic = false };
	void *dt = build_dt(&c);

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	check_pinctrl((void *)initial_boot_params);
	CHECK(find_pmic((void *)initial_boot_params) < 0);
	free((void *)initial_boot_params);
}

/* 4. invalid PMIC compatible: PMIC is not touched */
static void test_invalid_pmic_compat(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .invalid_pmic_compat = true, .rail_count = 2 };
	void *dt = build_dt(&c);
	int pmic;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	check_pinctrl((void *)initial_boot_params);
	pmic = find_pmic((void *)initial_boot_params);
	CHECK(pmic >= 0);
	CHECK(compat_has((void *)initial_boot_params, pmic, "mediatek,mt6359-bogus"));
	CHECK(!compat_has((void *)initial_boot_params, pmic, "mediatek,mt6359"));
	free((void *)initial_boot_params);
}

/* 5. invalid pinctrl phandle: abort before allocation, original untouched */
static void test_bad_phandle(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .bad_phandle = true, .rail_count = 2 };
	void *dt = build_dt(&c);
	size_t sz = fdt_totalsize(dt);
	void *ref = malloc(sz);

	memcpy(ref, dt, sz);
	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == dt);
	CHECK(shim_alloc_count == 0);
	CHECK(memcmp(dt, ref, sz) == 0);
	free(ref);
	free(dt);
}

/* 6. pre-existing regulators container: no duplicate, rails stay */
static void test_existing_regulators(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .prebuilt_regs_container = true, .rail_count = 2 };
	void *dt = build_dt(&c);
	int pmic, regnode, regs;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	check_pinctrl((void *)initial_boot_params);
	pmic = find_pmic((void *)initial_boot_params);
	CHECK(pmic >= 0);
	CHECK(compat_has((void *)initial_boot_params, pmic, "mediatek,mt6359"));
	regnode = fdt_subnode_offset((void *)initial_boot_params, pmic, "mt6359regulator");
	CHECK(regnode >= 0);
	regs = fdt_subnode_offset((void *)initial_boot_params, regnode, "regulators");
	CHECK(regs >= 0);
	CHECK(count_subnodes((void *)initial_boot_params, regs) == 0);
	CHECK(count_subnodes((void *)initial_boot_params, regnode) == 3);
	free((void *)initial_boot_params);
}

/* 7. not enough FDT space: abort cleanly, original untouched, copy freed */
static void test_space_exhaustion(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 80, .big_rails = true, .rail_payload = 600 };
	void *dt = build_dt(&c);
	size_t sz = fdt_totalsize(dt);
	void *ref = malloc(sz);

	memcpy(ref, dt, sz);
	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == dt);
	CHECK(shim_alloc_count == 1);
	CHECK(shim_free_count == 1);
	CHECK(shim_freed_ok == 1);
	CHECK(memcmp(dt, ref, sz) == 0);
	free(ref);
	free(dt);
}

/* 8. non-target SoC: untouched */
static void test_non_target(void)
{
	struct cfg c = { .non_target = true, .with_pmic = true, .with_regulators = true, .rail_count = 1 };
	void *dt = build_dt(&c);

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == dt);
	CHECK(shim_alloc_count == 0);
	free(dt);
}

/* 9. repeated execution on a converted DT: no-op */
static void test_idempotent(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true, .rail_count = 4 };
	void *dt = build_dt(&c);
	void *fdt;
	size_t sz;
	void *snap;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	fdt = (void *)initial_boot_params;
	CHECK(fdt != dt);
	sz = fdt_totalsize(fdt);
	snap = malloc(sz);
	memcpy(snap, fdt, sz);
	reset_counters();
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == fdt);
	CHECK(shim_alloc_count == 0);
	CHECK(memcmp(fdt, snap, sz) == 0);
	free(snap);
	free(fdt);
}

/* 10. failure cleanup: original FDT bytes preserved and allocation freed */
static void test_failure_cleanup(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 60, .big_rails = true, .rail_payload = 700 };
	void *dt = build_dt(&c);
	size_t sz = fdt_totalsize(dt);
	void *ref = malloc(sz);

	memcpy(ref, dt, sz);
	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == dt);
	CHECK(shim_alloc_count == shim_free_count);
	CHECK(memcmp(dt, ref, sz) == 0);
	free(ref);
	free(dt);
}

/* 11. optional: real live device tree (LIVE_DTB env var) */
static void test_live_dtb(void)
{
	const char *path = getenv("LIVE_DTB");
	FILE *f;
	long sz;
	void *buf;
	int pmic, regnode, regs, n;

	if (!path) {
		printf("(skipped)\n");
		return;
	}
	f = fopen(path, "rb");
	CHECK(f != NULL);
	fseek(f, 0, SEEK_END);
	sz = ftell(f);
	fseek(f, 0, SEEK_SET);
	CHECK(sz > 0);
	buf = malloc(sz);
	CHECK(buf != NULL);
	CHECK(fread(buf, 1, sz, f) == (size_t)sz);
	fclose(f);

	reset_counters();
	initial_boot_params = buf;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != buf);
	CHECK(shim_alloc_count == 2);
	CHECK(shim_free_count == 1);
	check_pinctrl((void *)initial_boot_params);
	check_ufs((void *)initial_boot_params);
	check_uart_dma((void *)initial_boot_params);
	check_usb_gadget((void *)initial_boot_params);
	{
		int rail = fdt_path_offset((void *)initial_boot_params,
			"/pwrap@1000d000/mt6359-pmic/mt6359regulator/regulators/ldo_vemc");
		int orig = fdt_path_offset((void *)initial_boot_params,
			"/pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vemc");

		CHECK(rail >= 0 && orig >= 0);
		CHECK(fdt_get_phandle((void *)initial_boot_params, rail) == 0x58);
		CHECK(fdt_node_offset_by_phandle((void *)initial_boot_params, 0x58) == rail);
		CHECK(fdt_getprop((void *)initial_boot_params, orig, "phandle", NULL) == NULL);
	}
	pmic = find_pmic((void *)initial_boot_params);
	CHECK(pmic >= 0);
	CHECK(compat_has((void *)initial_boot_params, pmic, "mediatek,mt6359"));
	regnode = fdt_subnode_offset((void *)initial_boot_params, pmic, "mt6359regulator");
	CHECK(regnode >= 0);
	regs = fdt_subnode_offset((void *)initial_boot_params, regnode, "regulators");
	CHECK(regs >= 0);
	n = count_subnodes((void *)initial_boot_params, regs);
	printf("(rails=%d) ", n);
	CHECK(n >= 40);
	free((void *)initial_boot_params);
}

/* 12. UFS vendor nodes normalized (host + PHY) */
static void test_ufs_vendor_convert(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 2, .with_ufs = true };
	void *dt = build_dt(&c);

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	CHECK(shim_alloc_count == 2);
	CHECK(shim_free_count == 1);
	check_pinctrl((void *)initial_boot_params);
	check_pmic_and_regs((void *)initial_boot_params, 2);
	check_ufs((void *)initial_boot_params);
	free((void *)initial_boot_params);
}

/* 13. UFS DT already converted: bytes untouched, copy freed */
static void test_ufs_already_converted(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .pinctrl_already = true, .pmic_already = true,
			 .prebuilt_regs_container = true, .with_ufs = true,
			 .ufs_already = true, .rail_count = 2 };
	void *dt = build_dt(&c);
	size_t sz = fdt_totalsize(dt);
	void *ref = malloc(sz);

	memcpy(ref, dt, sz);
	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == dt);
	CHECK(shim_alloc_count == 2);
	CHECK(shim_free_count == 2);
	CHECK(memcmp(dt, ref, sz) == 0);
	free(ref);
	free(dt);
}

/* 14. UFS fixup idempotent */
static void test_ufs_idempotent(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 2, .with_ufs = true };
	void *dt = build_dt(&c);
	void *fdt;
	size_t sz;
	void *snap;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	fdt = (void *)initial_boot_params;
	CHECK(fdt != dt);
	check_ufs(fdt);
	sz = fdt_totalsize(fdt);
	snap = malloc(sz);
	memcpy(snap, fdt, sz);
	reset_counters();
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == fdt);
	CHECK(shim_alloc_count == 2);
	CHECK(shim_free_count == 2);
	CHECK(memcmp(fdt, snap, sz) == 0);
	check_ufs(fdt);
	free(snap);
	free(fdt);
}

/* 15. UFS PHY missing: UFS rollback, pinctrl/PMIC still converted */
static void test_ufs_missing_phy(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 2, .with_ufs = true, .ufs_no_phy = true };
	void *dt = build_dt(&c);
	int host;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	check_pinctrl((void *)initial_boot_params);
	check_pmic_and_regs((void *)initial_boot_params, 2);
	host = fdt_path_offset((void *)initial_boot_params, "/ufshci@11270000");
	CHECK(host >= 0);
	CHECK(!compat_has((void *)initial_boot_params, host, "mediatek,mt8183-ufshci"));
	free((void *)initial_boot_params);
}

/* 16/17. UFS host clocks or clock-names missing: normalized */
static void test_ufs_missing_props(bool no_clocks)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 1, .with_ufs = true,
			 .ufs_no_clocks = no_clocks,
			 .ufs_no_clock_names = !no_clocks };
	void *dt = build_dt(&c);

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	check_ufs((void *)initial_boot_params);
	free((void *)initial_boot_params);
}

static void test_ufs_missing_props_clocks(void)
{
	test_ufs_missing_props(true);
}

static void test_ufs_missing_props_names(void)
{
	test_ufs_missing_props(false);
}

/* 18. PHY before host: offsets re-resolved correctly */
static void test_ufs_phy_first(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 1, .with_ufs = true,
			 .ufs_phy_first = true };
	void *dt = build_dt(&c);

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	check_pinctrl((void *)initial_boot_params);
	check_pmic_and_regs((void *)initial_boot_params, 1);
	check_ufs((void *)initial_boot_params);
	free((void *)initial_boot_params);
}

/* 19. duplicated PHY phandle: assigned a new unique one, pinctrl intact */
static void test_ufs_duplicate_phandle(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 1, .with_ufs = true,
			 .ufs_dup_phandle = true };
	void *dt = build_dt(&c);
	int pinctrl, phy;
	void *ph;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	ph = (void *)initial_boot_params;
	pinctrl = fdt_path_offset(ph, "/pinctrl");
	phy = fdt_path_offset(ph, "/ufs_mphy@11fa0000");
	CHECK(pinctrl >= 0 && phy >= 0);
	CHECK(fdt_get_phandle(ph, pinctrl) == 0x1d);
	CHECK(fdt_get_phandle(ph, phy) != 0x1d);
	check_ufs(ph);
	free(ph);
}

/* 20. invalid (0xfffffffe) PHY phandle: replaced */
static void test_ufs_invalid_phandle(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 1, .with_ufs = true,
			 .ufs_invalid_phandle = true };
	void *dt = build_dt(&c);
	int phy;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	check_ufs((void *)initial_boot_params);
	phy = fdt_path_offset((void *)initial_boot_params, "/ufs_mphy@11fa0000");
	CHECK((u32)fdt_get_phandle((void *)initial_boot_params, phy) < 0xfffffffdU);
	free((void *)initial_boot_params);
}

/* 21. UFS failure (missing infracfg provider) keeps pinctrl/PMIC intact */
static void test_ufs_failure_keeps_others(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 2, .with_ufs = true,
			 .ufs_no_infracfg = true };
	void *dt = build_dt(&c);
	int host, phy;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	check_pinctrl((void *)initial_boot_params);
	check_pmic_and_regs((void *)initial_boot_params, 2);
	host = fdt_path_offset((void *)initial_boot_params, "/ufshci@11270000");
	phy = fdt_path_offset((void *)initial_boot_params, "/ufs_mphy@11fa0000");
	CHECK(host >= 0 && phy >= 0);
	CHECK(!compat_has((void *)initial_boot_params, host, "mediatek,mt8183-ufshci"));
	CHECK(!compat_has((void *)initial_boot_params, phy, "mediatek,mt8183-ufsphy"));
	free((void *)initial_boot_params);
}

/* 22. memory/reserved-memory/chosen/firmware untouched by UFS conversion */
static void test_ufs_preserve_untouched(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 1, .with_ufs = true };
	void *dt = build_dt(&c);
	void *fdt;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	fdt = (void *)initial_boot_params;
	check_prop_equal(dt, fdt, "/chosen", "bootargs");
	check_prop_equal(dt, fdt, "/chosen", "stdout-path");
	check_prop_equal(dt, fdt, "/memory@40000000", "reg");
	check_prop_equal(dt, fdt, "/reserved-memory/mblock-12-ram_console@4d000000",
			 "reg");
	check_prop_equal(dt, fdt, "/firmware/android", "compatible");
	free(fdt);
}

/* 23. UART APDMA vendor DT: dma-requests derived from reg entries, 33-bit flag added */
static void test_uart_dma_convert(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 2, .with_uart = true };
	void *dt = build_dt(&c);
	void *fdt;
	int ser;
	const void *p;
	int len;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	CHECK(shim_alloc_count == 2);
	CHECK(shim_free_count == 1);
	fdt = (void *)initial_boot_params;
	check_pinctrl(fdt);
	check_pmic_and_regs(fdt, 2);
	check_uart_dma(fdt);
	ser = fdt_path_offset(fdt, "/serial@11002000");
	CHECK(ser >= 0);
	p = fdt_getprop(fdt, ser, "dma-names", &len);
	CHECK(p != NULL && len == (int)sizeof("tx\0rx"));
	CHECK(fdt_get_phandle(fdt, ser) == 0x101);
	free(fdt);
}

/* 24. UART APDMA already normalized: nothing to do, no allocation */
static void test_uart_already_normalized(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .pinctrl_already = true, .pmic_already = true,
			 .prebuilt_regs_container = true, .rail_count = 2,
			 .with_uart = true, .uart_requests_present = true,
			 .uart_33bits_present = true };
	void *dt = build_dt(&c);
	size_t sz = fdt_totalsize(dt);
	void *ref = malloc(sz);

	memcpy(ref, dt, sz);
	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == dt);
	CHECK(shim_alloc_count == 0);
	CHECK(memcmp(dt, ref, sz) == 0);
	free(ref);
	free(dt);
}

/* 25. malformed APDMA reg: UART step rolls back, rest still converted */
static void test_uart_bad_reg(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 2, .with_uart = true,
			 .uart_bad_reg = true, .with_ufs = true };
	void *dt = build_dt(&c);
	void *fdt;
	int dma;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	CHECK(shim_alloc_count == 2);
	CHECK(shim_free_count == 1);
	fdt = (void *)initial_boot_params;
	check_pinctrl(fdt);
	check_pmic_and_regs(fdt, 2);
	check_ufs(fdt);
	dma = fdt_path_offset(fdt, "/dma-controller@11000880");
	CHECK(dma >= 0);
	CHECK(fdt_getprop(fdt, dma, "dma-requests", NULL) == NULL);
	CHECK(fdt_getprop(fdt, dma, "mediatek,dma-33bits", NULL) == NULL);
	free(fdt);
}

/* 26. UART normalization idempotent: second run is a no-op */
static void test_uart_idempotent(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 1, .with_uart = true };
	void *dt = build_dt(&c);
	void *fdt;
	size_t sz;
	void *snap;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	fdt = (void *)initial_boot_params;
	CHECK(fdt != dt);
	check_uart_dma(fdt);
	sz = fdt_totalsize(fdt);
	snap = malloc(sz);
	memcpy(snap, fdt, sz);
	reset_counters();
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == fdt);
	CHECK(shim_alloc_count == 0);
	CHECK(memcmp(fdt, snap, sz) == 0);
	free(snap);
	free(fdt);
}

/* 27. USB gadget vendor DT: mtu3 clocks/supply/mode normalized */
static void test_usb_gadget_convert(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 2, .with_usb = true };
	void *dt = build_dt(&c);
	void *fdt;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	CHECK(shim_alloc_count == 2);
	CHECK(shim_free_count == 1);
	fdt = (void *)initial_boot_params;
	check_pinctrl(fdt);
	check_pmic_and_regs(fdt, 3);	/* 2 synthetic rails + ldo_vusb */
	check_usb_gadget(fdt);
	free(fdt);
}

/* 28. USB DT already normalized: no allocation, bytes untouched */
static void test_usb_already_normalized(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .pinctrl_already = true, .pmic_already = true,
			 .prebuilt_regs_container = true, .rail_count = 2,
			 .with_usb = true, .usb_already = true };
	void *dt = build_dt(&c);
	size_t sz = fdt_totalsize(dt);
	void *ref = malloc(sz);

	memcpy(ref, dt, sz);
	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == dt);
	CHECK(shim_alloc_count == 0);
	CHECK(memcmp(dt, ref, sz) == 0);
	free(ref);
	free(dt);
}

/* 29. no "vusb" regulator rail: supply skipped, clock+mode still applied */
static void test_usb_no_vusb_rail(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 2, .with_usb = true,
			 .usb_no_vusb = true };
	void *dt = build_dt(&c);
	void *fdt;
	int node;
	const void *p;
	int len;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	fdt = (void *)initial_boot_params;
	check_pmic_and_regs(fdt, 2);
	node = fdt_path_offset(fdt, "/mtu3_0@11200000");
	CHECK(node >= 0);
	CHECK(fdt_getprop(fdt, node, "vusb33-supply", &len) == NULL);
	p = fdt_getprop(fdt, node, "clock-names", &len);
	CHECK(p != NULL && len == (int)sizeof("sys_ck\0ref_ck"));
	CHECK(memcmp(p, "sys_ck\0ref_ck", len) == 0);
	p = fdt_getprop(fdt, node, "dr_mode", &len);
	CHECK(p != NULL && len == (int)sizeof("peripheral"));
	CHECK(memcmp(p, "peripheral", len) == 0);
	free(fdt);
}

/* 30. USB normalization idempotent: second run is a no-op */
static void test_usb_idempotent(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 1, .with_usb = true };
	void *dt = build_dt(&c);
	void *fdt;
	size_t sz;
	void *snap;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	fdt = (void *)initial_boot_params;
	CHECK(fdt != dt);
	check_usb_gadget(fdt);
	sz = fdt_totalsize(fdt);
	snap = malloc(sz);
	memcpy(snap, fdt, sz);
	reset_counters();
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == fdt);
	CHECK(shim_alloc_count == 0);
	CHECK(memcmp(fdt, snap, sz) == 0);
	free(snap);
	free(fdt);
}

struct test {
	const char *name;
	void (*fn)(void);
};

int main(void)
{
	struct test tests[] = {
		{ "normal_vendor", test_normal_vendor },
		{ "already_converted", test_already_converted },
		{ "missing_pmic", test_missing_pmic },
		{ "invalid_pmic_compat", test_invalid_pmic_compat },
		{ "bad_phandle", test_bad_phandle },
		{ "existing_regulators", test_existing_regulators },
		{ "space_exhaustion", test_space_exhaustion },
		{ "non_target", test_non_target },
		{ "idempotent", test_idempotent },
		{ "failure_cleanup", test_failure_cleanup },
		{ "live_dtb", test_live_dtb },
		{ "ufs_vendor_convert", test_ufs_vendor_convert },
		{ "ufs_already_converted", test_ufs_already_converted },
		{ "ufs_idempotent", test_ufs_idempotent },
		{ "ufs_missing_phy", test_ufs_missing_phy },
		{ "ufs_missing_clocks", test_ufs_missing_props_clocks },
		{ "ufs_missing_clock_names", test_ufs_missing_props_names },
		{ "ufs_phy_first", test_ufs_phy_first },
		{ "ufs_duplicate_phandle", test_ufs_duplicate_phandle },
		{ "ufs_invalid_phandle", test_ufs_invalid_phandle },
		{ "ufs_failure_keeps_others", test_ufs_failure_keeps_others },
		{ "ufs_preserve_untouched", test_ufs_preserve_untouched },
		{ "uart_dma_convert", test_uart_dma_convert },
		{ "uart_already_normalized", test_uart_already_normalized },
		{ "uart_bad_reg", test_uart_bad_reg },
		{ "uart_idempotent", test_uart_idempotent },
		{ "usb_gadget_convert", test_usb_gadget_convert },
		{ "usb_already_normalized", test_usb_already_normalized },
		{ "usb_no_vusb_rail", test_usb_no_vusb_rail },
		{ "usb_idempotent", test_usb_idempotent },
	};
	int i, n = sizeof(tests) / sizeof(tests[0]);
	int before;

	shim_verbose = getenv("VERBOSE") != NULL;
	for (i = 0; i < n; i++) {
		before = failures;
		printf("[%d/%d] %s ... ", i + 1, n, tests[i].name);
		fflush(stdout);
		tests[i].fn();
		if (failures == before)
			printf("PASS\n");
		else
			printf("FAIL\n");
	}
	printf("\n%d/%d tests passed\n", n - failures, n);
	return failures ? 1 : 0;
}
