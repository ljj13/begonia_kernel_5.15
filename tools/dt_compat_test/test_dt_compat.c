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
#include <linux/io.h>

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
static void check_display_simplefb(void *fdt);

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

static void put_le32(u8 *p, u32 v)
{
	p[0] = v & 0xff;
	p[1] = (v >> 8) & 0xff;
	p[2] = (v >> 16) & 0xff;
	p[3] = (v >> 24) & 0xff;
}

#define BIG_CAP		(256 * 1024)
#define RAILS_MAX	80

struct cfg {
	bool with_pmic;
	bool with_regulators;
	bool regs_upstream;
	bool conflict_regs;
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
	bool usb_no_va09;
	bool with_videolfb;
	bool with_wdt;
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
	if (c->with_usb && !c->usb_no_va09) {
		F(fdt_begin_node(fdt, "ldo_va09"));
		F(fdt_property_string(fdt, "regulator-name", "va09"));
		F(fdt_property_u32(fdt, "regulator-min-microvolt", 900000));
		F(fdt_property_u32(fdt, "regulator-max-microvolt", 1200000));
		F(fdt_property_u32(fdt, "phandle", 0xe0));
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
			"mediatek,ufshci\0mediatek,mt8183-ufshci\0mediatek,mt6785-ufshci",
			sizeof("mediatek,ufshci\0mediatek,mt8183-ufshci\0mediatek,mt6785-ufshci")));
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
	u32 va09 = cpu_to_be32(0xe0);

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
	if (!c->usb_already)
		F(fdt_property(fdt, "extcon", &extcon, sizeof(extcon)));
	F(fdt_property_string(fdt, "dr_mode",
			      c->usb_already ? "peripheral" : "otg"));
	if (c->usb_already) {
		F(fdt_property(fdt, "vusb33-supply", &supply, sizeof(supply)));
		F(fdt_property(fdt, "va09-supply", &va09, sizeof(va09)));
		F(fdt_property_string(fdt, "maximum-speed", "high-speed"));
	}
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

	if (c->with_videolfb) {
		u8 atag[64];

		memset(atag, 0, sizeof(atag));
		put_le32(atag + 0, 0x7d9b0000);
		put_le32(atag + 4, 0x00000000);
		put_le32(atag + 8, 1);
		put_le32(atag + 12, 6033);
		put_le32(atag + 16, 0x2250000);
		strcpy((char *)atag + 20,
		       "csot_fhd_nt36672a_dsi_vdo_lcm_drv");
		F(fdt_begin_node(buf, "chosen"));
		F(fdt_property(buf, "atag,videolfb", atag, sizeof(atag)));
		F(fdt_end_node(buf));
	}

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
			F(fdt_begin_node(buf, c->regs_upstream ?
					 "regulators" : "mt6359regulator"));
			F(fdt_property_string(buf, "compatible", "mediatek,mt6359-regulator"));
			F(fdt_property_u32(buf, "phandle", 0xc0));
			add_rails(buf, c);
			F(fdt_end_node(buf));
			if (c->conflict_regs) {
				F(fdt_begin_node(buf, "regulators"));
				F(fdt_end_node(buf));
			}
		}
		F(fdt_end_node(buf));
	}
	F(fdt_end_node(buf));
	if (c->with_wdt) {
		u32 wreg[4] = { 0, cpu_to_be32(0x10007000), 0, cpu_to_be32(0x1000) };

		F(fdt_begin_node(buf, "toprgu@10007000"));
		F(fdt_property_string(buf, "compatible", "mediatek,toprgu"));
		F(fdt_property(buf, "reg", wreg, sizeof(wreg)));
		F(fdt_end_node(buf));
	}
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
	CHECK(compat_has(fdt, host, "mediatek,mt6785-ufshci"));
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
		"/pwrap@1000d000/mt6359-pmic/regulators/ldo_vusb");
	CHECK(rail >= 0);
	CHECK(fdt_get_phandle(fdt, rail) == 0xce);
	p = fdt_getprop(fdt, node, "vusb33-supply", &len);
	CHECK(p != NULL && len == 4);
	ph = be32_to_cpu(*(const u32 *)p);
	CHECK(ph == 0xce);
	CHECK((u32)fdt_get_phandle(fdt, rail) == ph);
	rail = fdt_path_offset(fdt,
		"/pwrap@1000d000/mt6359-pmic/regulators/ldo_va09");
	CHECK(rail >= 0);
	CHECK(fdt_get_phandle(fdt, rail) == 0xe0);
	p = fdt_getprop(fdt, node, "va09-supply", &len);
	CHECK(p != NULL && len == 4);
	ph = be32_to_cpu(*(const u32 *)p);
	CHECK(ph == 0xe0);
	CHECK((u32)fdt_get_phandle(fdt, rail) == ph);
	p = fdt_getprop(fdt, node, "maximum-speed", &len);
	CHECK(p != NULL && len == (int)sizeof("high-speed"));
	CHECK(memcmp(p, "high-speed", len) == 0);
	/* extcon has no 5.15 provider: property removed */
	p = fdt_getprop(fdt, node, "extcon", &len);
	CHECK(p == NULL);
	/* vendor-only properties are preserved untouched */
	p = fdt_getprop(fdt, node, "phy-cells", &len);
	CHECK(p != NULL && len == 4 && be32_to_cpu(*(const u32 *)p) == 1);
	p = fdt_getprop(fdt, node, "clocks", &len);
	CHECK(p != NULL && len == 16);
}

static void check_watchdog(void *fdt)
{
	int node = fdt_path_offset(fdt, "/toprgu@10007000");

	CHECK(node >= 0);
	CHECK(compat_has(fdt, node, "mediatek,toprgu"));
	CHECK(compat_has(fdt, node, "mediatek,mt6589-wdt"));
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
	int regs, node;

	CHECK(pmic >= 0);
	CHECK(compat_has(fdt, pmic, "mediatek,mt6359-pmic"));
	CHECK(compat_has(fdt, pmic, "mediatek,mt6359"));
	/*
	 * 5.15 mt6359-regulator: config.dev = mt6397->dev (PMIC MFD node),
	 * desc->regulators_node = "regulators".  regulator_of_get_init_node()
	 * searches the direct child "regulators" of the PMIC node and matches
	 * the rails by their direct child node names.
	 */
	regs = fdt_subnode_offset(fdt, pmic, "regulators");
	CHECK(regs >= 0);
	CHECK(compat_has(fdt, regs, "mediatek,mt6359-regulator"));
	CHECK(count_subnodes(fdt, regs) == nrails);
	CHECK(fdt_subnode_offset(fdt, pmic, "mt6359regulator") < 0);
	node = fdt_path_offset(fdt, "/pwrap@1000d000/mt6359-pmic/regulators/ldo_test0");
	CHECK(node >= 0);
	CHECK(fdt_getprop(fdt, node, "regulator-name", NULL) != NULL);
	/* rail nodes keep their vendor phandles in place (no clone) */
	CHECK(fdt_get_phandle(fdt, node) == 0x100);
	CHECK(fdt_getprop(fdt, node, "regulator-min-microvolt", NULL) != NULL);
	CHECK(fdt_node_offset_by_phandle(fdt, 0x100) == node);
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
			 .regs_upstream = true, .rail_count = 2 };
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

/* 6. upstream "regulators" node already in place: rails stay untouched */
static void test_existing_regulators(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .regs_upstream = true, .rail_count = 2 };
	void *dt = build_dt(&c);
	int pmic, regs;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	check_pinctrl((void *)initial_boot_params);
	pmic = find_pmic((void *)initial_boot_params);
	CHECK(pmic >= 0);
	CHECK(compat_has((void *)initial_boot_params, pmic, "mediatek,mt6359"));
	CHECK(fdt_subnode_offset((void *)initial_boot_params, pmic, "mt6359regulator") < 0);
	regs = fdt_subnode_offset((void *)initial_boot_params, pmic, "regulators");
	CHECK(regs >= 0);
	CHECK(compat_has((void *)initial_boot_params, regs, "mediatek,mt6359-regulator"));
	CHECK(count_subnodes((void *)initial_boot_params, regs) == 2);
	check_pmic_and_regs((void *)initial_boot_params, 2);
	free((void *)initial_boot_params);
}

/* 7. conflicting pre-existing "regulators" sibling: fail cleanly, untouched */
static void test_regulator_conflict(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .conflict_regs = true, .rail_count = 2 };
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

/*
 * 10. regulator core lookup emulation: with config.dev->of_node pointing at
 * the PMIC MFD node and desc->regulators_node = "regulators",
 * regulator_of_get_init_node() must find the regulators node as a direct
 * child and each rail by its child node name; every rail phandle must
 * resolve to a node that the driver would register (rdev->dev.of_node).
 */
static void test_regulator_core_lookup(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 3 };
	void *dt = build_dt(&c);
	void *fdt;
	int pmic, search, rail;
	char name[32], i;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != dt);
	fdt = (void *)initial_boot_params;
	pmic = find_pmic(fdt);
	CHECK(pmic >= 0);
	/* of_get_child_by_name(dev->of_node, desc->regulators_node) */
	search = fdt_subnode_offset(fdt, pmic, "regulators");
	CHECK(search >= 0);
	CHECK(compat_has(fdt, search, "mediatek,mt6359-regulator"));
	for (i = 0; i < 3; i++) {
		int ph;

		snprintf(name, sizeof(name), "ldo_test%d", i);
		/* the driver walks direct children of "regulators" and compares
		 * the child node name with desc->of_match */
		rail = fdt_subnode_offset(fdt, search, name);
		CHECK(rail >= 0);
		ph = fdt_get_phandle(fdt, rail);
		CHECK(ph == 0x100 + i);
		/* of_find_regulator_by_node(node) matches the rdev of_node */
		CHECK(fdt_node_offset_by_phandle(fdt, ph) == rail);
	}
	free(fdt);
}

/* 11. optional: real live device tree (LIVE_DTB env var) */
static void test_live_dtb(void)
{
	const char *path = getenv("LIVE_DTB");
	FILE *f;
	long sz;
	void *buf;
	int pmic, regs, n;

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
	check_display_simplefb((void *)initial_boot_params);
	check_watchdog((void *)initial_boot_params);
	{
		int rail = fdt_path_offset((void *)initial_boot_params,
			"/pwrap@1000d000/mt6359-pmic/regulators/ldo_vemc");

		CHECK(rail >= 0);
		CHECK(fdt_get_phandle((void *)initial_boot_params, rail) == 0x58);
		CHECK(fdt_node_offset_by_phandle((void *)initial_boot_params, 0x58) == rail);
	}
	pmic = find_pmic((void *)initial_boot_params);
	CHECK(pmic >= 0);
	CHECK(compat_has((void *)initial_boot_params, pmic, "mediatek,mt6359"));
	regs = fdt_subnode_offset((void *)initial_boot_params, pmic, "regulators");
	CHECK(regs >= 0);
	CHECK(compat_has((void *)initial_boot_params, regs, "mediatek,mt6359-regulator"));
	CHECK(fdt_subnode_offset((void *)initial_boot_params, pmic, "mt6359regulator") < 0);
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
			 .regs_upstream = true, .with_ufs = true,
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
			 .regs_upstream = true, .rail_count = 2,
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

/* 32. display Route A: LK atag,videolfb -> root simple-framebuffer node */
static void check_display_simplefb(void *fdt)
{
	int node = fdt_path_offset(fdt, "/framebuffer@7d9b0000");
	const void *prop;
	int len;
	const u32 *w;

	CHECK(node >= 0);
	CHECK(compat_has(fdt, node, "simple-framebuffer"));
	prop = fdt_getprop(fdt, node, "reg", &len);
	CHECK(prop != NULL);
	CHECK(len == 16);
	w = prop;
	CHECK(be32_to_cpu(w[0]) == 0 && be32_to_cpu(w[1]) == 0x7d9b0000 &&
	      be32_to_cpu(w[2]) == 0 && be32_to_cpu(w[3]) == 0x2250000);
	prop = fdt_getprop(fdt, node, "width", &len);
	CHECK(prop != NULL && len == 4 && be32_to_cpu(*(const __be32 *)prop) == 1080);
	prop = fdt_getprop(fdt, node, "height", &len);
	CHECK(prop != NULL && len == 4 && be32_to_cpu(*(const __be32 *)prop) == 2340);
	prop = fdt_getprop(fdt, node, "stride", &len);
	CHECK(prop != NULL && len == 4 && be32_to_cpu(*(const __be32 *)prop) == 4352);
	prop = fdt_getprop(fdt, node, "format", &len);
	CHECK(prop != NULL);
	CHECK(strcmp(prop, "a8b8g8r8") == 0 && len == 9);
}

static void test_display_simplefb(void)
{
	struct cfg c = {
		.with_pmic = true, .with_regulators = true, .regs_upstream = true,
		.pmic_already = true, .pinctrl_already = true,
		.rail_count = 1, .with_videolfb = true,
	};
	void *dt = build_dt(&c);
	void *fdt;
	unsigned long sz;
	void *snap;

	CHECK(dt != NULL);
	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	fdt = (void *)initial_boot_params;
	CHECK(fdt != dt);
	check_display_simplefb(fdt);
	sz = fdt_totalsize(fdt);
	snap = malloc(sz);
	CHECK(snap != NULL);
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
	check_pmic_and_regs(fdt, 4);	/* 2 synthetic rails + ldo_vusb + ldo_va09 */
	check_usb_gadget(fdt);
	free(fdt);
}

/* 28. USB DT already normalized: no allocation, bytes untouched */
static void test_usb_already_normalized(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .pinctrl_already = true, .pmic_already = true,
			 .regs_upstream = true, .rail_count = 2,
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
	check_pmic_and_regs(fdt, 3);
	node = fdt_path_offset(fdt, "/mtu3_0@11200000");
	CHECK(node >= 0);
	CHECK(fdt_getprop(fdt, node, "vusb33-supply", &len) == NULL);
	p = fdt_getprop(fdt, node, "va09-supply", &len);
	CHECK(p != NULL && len == 4);
	CHECK(be32_to_cpu(*(const u32 *)p) == 0xe0);
	p = fdt_getprop(fdt, node, "clock-names", &len);
	CHECK(p != NULL && len == (int)sizeof("sys_ck\0ref_ck"));
	CHECK(memcmp(p, "sys_ck\0ref_ck", len) == 0);
	p = fdt_getprop(fdt, node, "dr_mode", &len);
	CHECK(p != NULL && len == (int)sizeof("peripheral"));
	CHECK(memcmp(p, "peripheral", len) == 0);
	p = fdt_getprop(fdt, node, "maximum-speed", &len);
	CHECK(p != NULL && len == (int)sizeof("high-speed"));
	CHECK(memcmp(p, "high-speed", len) == 0);
	CHECK(fdt_getprop(fdt, node, "extcon", &len) == NULL);
	free(fdt);
}

/* 31. no "va09" regulator rail: only va09-supply skipped */
static void test_usb_no_va09_rail(void)
{
	struct cfg c = { .with_pmic = true, .with_regulators = true,
			 .rail_count = 2, .with_usb = true,
			 .usb_no_va09 = true };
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
	check_pmic_and_regs(fdt, 3);	/* 2 synthetic rails + ldo_vusb */
	node = fdt_path_offset(fdt, "/mtu3_0@11200000");
	CHECK(node >= 0);
	CHECK(fdt_getprop(fdt, node, "va09-supply", &len) == NULL);
	p = fdt_getprop(fdt, node, "vusb33-supply", &len);
	CHECK(p != NULL && len == 4);
	CHECK(be32_to_cpu(*(const u32 *)p) == 0xce);
	p = fdt_getprop(fdt, node, "maximum-speed", &len);
	CHECK(p != NULL && len == (int)sizeof("high-speed"));
	CHECK(memcmp(p, "high-speed", len) == 0);
	CHECK(fdt_getprop(fdt, node, "extcon", &len) == NULL);
	p = fdt_getprop(fdt, node, "clock-names", &len);
	CHECK(p != NULL && len == (int)sizeof("sys_ck\0ref_ck"));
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


/* ================================================================== */
/* P3-C.4.1 early pstore marker tests                                 */
/* ================================================================== */

extern void begonia_early_marker(const char *fmt, ...);
extern void begonia_marker_test_reset(void);

#define SHIM_RAM_BASE		0x4d000000ULL
#define SHIM_RAM_SIZE		0x100000UL
#define MARKER_RSV_BASE		0x4d010000ULL
#define MARKER_RSV_SIZE		0xe0000ULL
#define MARKER_CONSOLE_PHYS	0x4d09f000ULL
#define MARKER_SIG		0x43474244u
#define MARKER_ARGS		"console=tty0 quiet ramoops.mem_address=0x4d010000 " \
				"ramoops.mem_size=0xe0000 ramoops.pmsg_size=0x10000 " \
				"ramoops.console_size=0x40000"

struct test_prz_hdr {
	u32 sig;
	u32 start;
	u32 size;
};

static u8 shim_ram[SHIM_RAM_SIZE];
static int shim_map_calls;
static int shim_unmap_calls;
static int shim_map_fail;

void *early_memremap(u64 phys_addr, unsigned long size)
{
	if (shim_map_fail || !size)
		return NULL;
	if (phys_addr < SHIM_RAM_BASE ||
	    phys_addr - SHIM_RAM_BASE > SHIM_RAM_SIZE - size)
		return NULL;
	shim_map_calls++;
	return &shim_ram[phys_addr - SHIM_RAM_BASE];
}

void early_memunmap(void *addr, unsigned long size)
{
	(void)size;
	if (addr)
		shim_unmap_calls++;
}

static struct test_prz_hdr *marker_hdr(u64 phys)
{
	return (struct test_prz_hdr *)&shim_ram[phys - SHIM_RAM_BASE];
}

static void marker_begin(void)
{
	begonia_marker_test_reset();
	memset(shim_ram, 0, sizeof(shim_ram));
	shim_map_calls = 0;
	shim_unmap_calls = 0;
	shim_map_fail = 0;
}

enum rsv_kind {
	RSV_NONE,
	RSV_OK,
	RSV_NO_NOMAP,
	RSV_WRONG_SIZE,
	RSV_NO_CHILD,
};

static void *build_marker_dt(const char *bootargs, enum rsv_kind rsv,
			     int have_memory, int memory_covers)
{
	void *buf = calloc(1, 64 * 1024);
	u32 mem_reg[4] = { 0, cpu_to_be32(0x40000000),
			   memory_covers ? cpu_to_be32(1) : cpu_to_be32(0),
			   memory_covers ? cpu_to_be32(0x80000000) :
					   cpu_to_be32(0x10000) };
	u32 rsv_reg[4] = { 0, cpu_to_be32(0x4d010000), 0,
			   cpu_to_be32(0xe0000) };
	u32 rsv_bad[4] = { 0, cpu_to_be32(0x4d010000), 0,
			   cpu_to_be32(0x1000) };

	if (!buf)
		exit(2);
	F(fdt_create(buf, 64 * 1024));
	F(fdt_finish_reservemap(buf));
	F(fdt_begin_node(buf, ""));
	F(fdt_property_string(buf, "compatible", "mediatek,MT6785"));
	F(fdt_property_u32(buf, "#address-cells", 2));
	F(fdt_property_u32(buf, "#size-cells", 2));
	F(fdt_begin_node(buf, "chosen"));
	F(fdt_property_string(buf, "bootargs", bootargs));
	F(fdt_end_node(buf));
	if (have_memory) {
		F(fdt_begin_node(buf, "memory@40000000"));
		F(fdt_property_string(buf, "device_type", "memory"));
		F(fdt_property(buf, "reg", mem_reg, sizeof(mem_reg)));
		F(fdt_end_node(buf));
	}
	if (rsv != RSV_NONE) {
		F(fdt_begin_node(buf, "reserved-memory"));
		F(fdt_property_u32(buf, "#address-cells", 2));
		F(fdt_property_u32(buf, "#size-cells", 2));
		F(fdt_property(buf, "ranges", NULL, 0));
		if (rsv != RSV_NO_CHILD) {
			F(fdt_begin_node(buf, "mblock-13-pstore"));
			F(fdt_property(buf, "reg",
				       rsv == RSV_WRONG_SIZE ? rsv_bad : rsv_reg,
				       sizeof(rsv_reg)));
			if (rsv != RSV_NO_NOMAP)
				F(fdt_property(buf, "no-map", NULL, 0));
			F(fdt_end_node(buf));
		}
		F(fdt_end_node(buf));
	}
	F(fdt_end_node(buf));
	F(fdt_finish(buf));
	return buf;
}

static void check_marker_at(u64 phys, const char *expect)
{
	struct test_prz_hdr *h = marker_hdr(phys);
	size_t n = strlen(expect);

	CHECK(h->sig == MARKER_SIG);
	CHECK(h->start == n);
	CHECK(h->size == n);
	CHECK(memcmp((u8 *)h + 12, expect, n) == 0);
}

static void check_no_marker_at(u64 phys)
{
	struct test_prz_hdr *h = marker_hdr(phys);

	CHECK(h->sig == 0);
	CHECK(h->start == 0);
	CHECK(h->size == 0);
}

/* Read a persistent_ram zone the way both 4.14 and 5.15 save_old() do. */
static size_t prz_read_ring(const u8 *zone, size_t zone_size, u8 *out,
			    size_t out_cap)
{
	const struct test_prz_hdr *h = (const struct test_prz_hdr *)zone;
	const u8 *data = zone + 12;
	size_t buffer_size = zone_size - 12;
	size_t start = h->start;
	size_t size = h->size;

	if (h->sig != MARKER_SIG)
		return 0;
	if (!size && !start)
		return 0;
	if (size > buffer_size || start > size)
		return 0;
	if (size > out_cap)
		return 0;
	memcpy(out, data + start, size - start);
	memcpy(out + size - start, data, start);
	return size;
}

/* Simulate persistent_ram_write(): size first, then start advance, then
 * write at the old start (with wrap). */
static void prz_ring_write(u8 *zone, size_t zone_size, const u8 *data,
			   size_t count)
{
	struct test_prz_hdr *h = (struct test_prz_hdr *)zone;
	u8 *buf = zone + 12;
	size_t buffer_size = zone_size - 12;
	size_t old_start = h->start;
	size_t start = old_start;
	size_t size = h->size;
	size_t c = count;
	size_t rem, new_size, adv;

	if (c > buffer_size) {
		data += c - buffer_size;
		c = buffer_size;
	}
	adv = c;
	new_size = size + c;
	if (new_size > buffer_size)
		new_size = buffer_size;
	h->size = new_size;
	if (c) {
		rem = buffer_size - start;
		if (rem < c) {
			memcpy(buf + start, data, rem);
			data += rem;
			c -= rem;
			start = 0;
		}
		memcpy(buf + start, data, c);
	}
	h->start = (old_start + adv) % buffer_size;
}

static void test_marker_normal(void)
{
	void *dt;

	marker_begin();
	dt = build_marker_dt(MARKER_ARGS, RSV_OK, 1, 1);
	initial_boot_params = dt;
	begonia_early_marker("BEGONIA-BOOT: phase=test\n");
	check_marker_at(MARKER_CONSOLE_PHYS, "BEGONIA-BOOT: phase=test\n");
	CHECK(shim_map_calls == 1);
	CHECK(shim_unmap_calls == 1);
	free(dt);
}

static void test_marker_missing_params(void)
{
	static const char *const args[] = {
		"console=tty0 quiet",
		"ramoops.mem_address=0x4d010000",
		"ramoops.mem_size=0xe0000",
	};
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(args); i++) {
		void *dt;

		marker_begin();
		dt = build_marker_dt(args[i], RSV_OK, 1, 1);
		initial_boot_params = dt;
		begonia_early_marker("NO-PARAMS\n");
		check_no_marker_at(MARKER_CONSOLE_PHYS);
		CHECK(shim_map_calls == 0);
		free(dt);
	}
}

static void test_marker_decimal(void)
{
	char args[256];
	void *dt;

	snprintf(args, sizeof(args),
		 "console=tty0 ramoops.mem_address=%llu ramoops.mem_size=%llu "
		 "ramoops.pmsg_size=%llu ramoops.console_size=%llu",
		 (unsigned long long)0x4d010000ULL,
		 (unsigned long long)0xe0000ULL,
		 (unsigned long long)0x10000ULL,
		 (unsigned long long)0x40000ULL);
	marker_begin();
	dt = build_marker_dt(args, RSV_OK, 1, 1);
	initial_boot_params = dt;
	begonia_early_marker("DECIMAL\n");
	check_marker_at(MARKER_CONSOLE_PHYS, "DECIMAL\n");
	free(dt);
}

static void test_marker_hex(void)
{
	const char *args = "quiet ramoops.console_size=0x8000 "
			   "ramoops.console_size=0X40000 ramoops.pmsg_size=0x10000 "
			   "ramoops.mem_size=0xE0000 ramoops.mem_address=0x4D010000";
	void *dt;

	marker_begin();
	dt = build_marker_dt(args, RSV_OK, 1, 1);
	initial_boot_params = dt;
	begonia_early_marker("HEX\n");
	check_marker_at(MARKER_CONSOLE_PHYS, "HEX\n");
	free(dt);
}

static void test_marker_bad_address(void)
{
	static const char *const args[] = {
		"ramoops.mem_address=0x5d010000 ramoops.mem_size=0xe0000",
		"ramoops.mem_address=0x4d010800 ramoops.mem_size=0xe0000",
	};
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(args); i++) {
		void *dt;

		marker_begin();
		dt = build_marker_dt(args[i], RSV_OK, 1, 1);
		initial_boot_params = dt;
		begonia_early_marker("BAD-ADDR\n");
		check_no_marker_at(MARKER_CONSOLE_PHYS);
		CHECK(shim_map_calls == 0);
		free(dt);
	}
}

static void test_marker_overflow(void)
{
	const char *wrap_addr = "ramoops.mem_address=0xfffffffffffff000 "
				"ramoops.mem_size=0x2000";
	const char *big_val = "ramoops.mem_address=0x4d010000 "
			      "ramoops.mem_size=0x10000000000000000";
	const char *bad_hex = "ramoops.mem_address=0x4d01zzzz "
			      "ramoops.mem_size=0xe0000";
	const char *const args[] = { wrap_addr, big_val, bad_hex };
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(args); i++) {
		void *dt;

		marker_begin();
		dt = build_marker_dt(args[i], RSV_OK, 1, 1);
		initial_boot_params = dt;
		begonia_early_marker("OVERFLOW\n");
		check_no_marker_at(MARKER_CONSOLE_PHYS);
		CHECK(shim_map_calls == 0);
		free(dt);
	}
}

static void test_marker_invalid_rsv(void)
{
	struct bad {
		enum rsv_kind rsv;
		int have_memory;
		int memory_covers;
	} bad[] = {
		{ RSV_OK, 0, 1 },
		{ RSV_OK, 1, 0 },
		{ RSV_NONE, 1, 1 },
		{ RSV_NO_NOMAP, 1, 1 },
		{ RSV_WRONG_SIZE, 1, 1 },
		{ RSV_NO_CHILD, 1, 1 },
	};
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(bad); i++) {
		void *dt;

		marker_begin();
		dt = build_marker_dt(MARKER_ARGS, bad[i].rsv,
				     bad[i].have_memory, bad[i].memory_covers);
		initial_boot_params = dt;
		begonia_early_marker("BAD-RSV\n");
		check_no_marker_at(MARKER_CONSOLE_PHYS);
		CHECK(shim_map_calls == 0);
		free(dt);
	}
}

static void test_marker_unmapped(void)
{
	void *dt;

	marker_begin();
	dt = build_marker_dt(MARKER_ARGS, RSV_OK, 1, 1);
	initial_boot_params = dt;
	shim_map_fail = 1;
	begonia_early_marker("NO-MAP\n");
	check_no_marker_at(MARKER_CONSOLE_PHYS);
	CHECK(shim_map_calls == 0);
	shim_map_fail = 0;
	begonia_early_marker("AGAIN\n");
	check_no_marker_at(MARKER_CONSOLE_PHYS);
	CHECK(shim_map_calls == 0);
	free(dt);
}

static void test_marker_append(void)
{
	void *dt;
	struct test_prz_hdr *h;
	const char *expect = "A\nBC\nDEF\n";

	marker_begin();
	dt = build_marker_dt(MARKER_ARGS, RSV_OK, 1, 1);
	initial_boot_params = dt;
	begonia_early_marker("A\n");
	begonia_early_marker("BC\n");
	begonia_early_marker("DEF\n");
	h = marker_hdr(MARKER_CONSOLE_PHYS);
	check_marker_at(MARKER_CONSOLE_PHYS, expect);
	CHECK(h->sig == MARKER_SIG);
	CHECK(h->start == strlen(expect));
	CHECK(shim_map_calls == 3);
	CHECK(shim_unmap_calls == 3);
	free(dt);
}

static void test_marker_cap(void)
{
	const char *small = "ramoops.mem_address=0x4d010000 "
			    "ramoops.mem_size=0x4000 ramoops.console_size=0x1000 "
			    "ramoops.ftrace_size=0x1000 ramoops.pmsg_size=0x1000";
	const u64 phys = 0x4d011000ULL;
	struct test_prz_hdr *h;
	char chunk[151];
	void *dt;
	int i;

	memset(chunk, 'Z', 150);
	chunk[150] = 0;
	marker_begin();
	dt = build_marker_dt(small, RSV_OK, 1, 1);
	initial_boot_params = dt;
	for (i = 0; i < 27; i++)
		begonia_early_marker("%s", chunk);
	CHECK(marker_hdr(phys)->size == 4050);
	begonia_early_marker("YYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYYY");
	h = marker_hdr(phys);
	CHECK(h->sig == MARKER_SIG);
	CHECK(h->start == 4084);
	CHECK(h->size == 4084);
	CHECK(h->size == 0x1000 - 12);
	CHECK(memcmp((u8 *)h + 12, chunk, 150) == 0);
	begonia_early_marker("Q");
	CHECK(h->size == 4084);
	CHECK(shim_map_calls == 28);
	CHECK(shim_unmap_calls == 28);
	free(dt);
}

static void test_marker_4_14_compat(void)
{
	void *dt;
	u8 zone[0x40000];
	u8 out[64];
	size_t n;

	marker_begin();
	dt = build_marker_dt(MARKER_ARGS, RSV_OK, 1, 1);
	initial_boot_params = dt;
	begonia_early_marker("A\n");
	begonia_early_marker("B\n");
	check_marker_at(MARKER_CONSOLE_PHYS, "A\nB\n");
	memcpy(zone, marker_hdr(MARKER_CONSOLE_PHYS), sizeof(zone));
	n = prz_read_ring(zone, sizeof(zone), out, sizeof(out));
	CHECK(n == 4);
	CHECK(memcmp(out, "A\nB\n", 4) == 0);
	free(dt);
}

static void test_marker_5_15_register(void)
{
	void *dt;
	struct test_prz_hdr *h;
	u8 out[64];
	size_t n;
	const size_t zone_size = 0x40000;
	const size_t buffer_size = zone_size - 12;

	marker_begin();
	dt = build_marker_dt(MARKER_ARGS, RSV_OK, 1, 1);
	initial_boot_params = dt;
	begonia_early_marker("HELLO\n");
	h = marker_hdr(MARKER_CONSOLE_PHYS);
	/* persistent_ram_post_init: sig param for console is 0, stored sig is
	 * sig ^ PERSISTENT_RAM_SIG; validate size/start; save_old; then
	 * PRZ_FLAG_ZAP_OLD clears start/size but leaves data/sig. */
	CHECK(h->sig == (0u ^ MARKER_SIG));
	CHECK(h->size <= buffer_size && h->start <= h->size);
	n = prz_read_ring((const u8 *)h, zone_size, out, sizeof(out));
	CHECK(n == 6);
	CHECK(memcmp(out, "HELLO\n", 6) == 0);
	/* zap */
	h->start = 0;
	h->size = 0;
	CHECK(h->sig == MARKER_SIG);
	n = prz_read_ring((const u8 *)h, zone_size, out, sizeof(out));
	CHECK(n == 0);
	free(dt);
}

static void test_marker_ring_wrap(void)
{
	const char *small = "ramoops.mem_address=0x4d010000 "
			    "ramoops.mem_size=0x4000 ramoops.console_size=0x1000 "
			    "ramoops.ftrace_size=0x1000 ramoops.pmsg_size=0x1000";
	const u64 phys = 0x4d011000ULL;
	const size_t zone_size = 0x1000;
	const size_t buffer_size = zone_size - 12;
	u8 *zone;
	u8 out[0x1000];
	u8 b[3000];
	u8 c[2000];
	static u8 expect[6000];
	size_t n, off = 0;
	void *dt;

	marker_begin();
	dt = build_marker_dt(small, RSV_OK, 1, 1);
	initial_boot_params = dt;
	/* marker 5 bytes, then append 3000 + 2000 bytes through the ring */
	begonia_early_marker("MARK\n");
	zone = (u8 *)marker_hdr(phys);
	CHECK(marker_hdr(phys)->start == 5 && marker_hdr(phys)->size == 5);

	memset(b, 'B', sizeof(b));
	memset(c, 'C', sizeof(c));
	prz_ring_write(zone, zone_size, b, sizeof(b));
	prz_ring_write(zone, zone_size, c, sizeof(c));
	/* check header invariants after wrap */
	CHECK(marker_hdr(phys)->sig == MARKER_SIG);
	CHECK(marker_hdr(phys)->size == buffer_size);
	CHECK(marker_hdr(phys)->start ==
	      (5 + 3000 + 2000) % buffer_size);

	n = prz_read_ring(zone, zone_size, out, sizeof(out));
	CHECK(n == buffer_size);
	/* expected = last 4084 bytes of "MARK\n" + 3000*B + 2000*C */
	memcpy(expect + off, "MARK\n", 5);
	off += 5;
	memcpy(expect + off, b, sizeof(b));
	off += sizeof(b);
	memcpy(expect + off, c, sizeof(c));
	off += sizeof(c);
	CHECK(off == 5 + 3000 + 2000);
	CHECK(memcmp(out, expect + off - buffer_size, buffer_size) == 0);
	free(dt);
}

static void test_marker_live_dtb(void)
{
	const char *path = getenv("LIVE_DTB");
	FILE *f;
	long sz;
	void *buf;
	struct test_prz_hdr *h;

	if (!path) {
		printf("(skipped) ");
		return;
	}
	marker_begin();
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

	initial_boot_params = buf;
	begonia_early_marker("LIVE\n");
	h = marker_hdr(MARKER_CONSOLE_PHYS);
	CHECK(h->sig == MARKER_SIG);
	CHECK(h->size == 5 && h->start == 5);
	CHECK(memcmp((u8 *)h + 12, "LIVE\n", 5) == 0);
	CHECK(shim_map_calls == 1);
	free(buf);
}


/*
 * Vendor TOPRGU ("mediatek,toprgu") gains the generic "mediatek,mt6589-wdt"
 * fallback so the 5.15 mtk_wdt driver binds and pings the bootloader-enabled
 * watchdog.  A second fixup run must be a no-op.
 */
static void test_watchdog_compat(void)
{
	struct cfg c = { .with_wdt = true };
	void *dt = build_dt(&c);
	void *fdt, *snap;
	size_t sz;
	int node;
	const void *p;
	int len;

	reset_counters();
	initial_boot_params = dt;
	begonia_dt_compat_early_fixup();
	fdt = (void *)initial_boot_params;
	CHECK(fdt != dt);
	CHECK(shim_alloc_count == 1);
	CHECK(shim_free_count == 0);
	check_watchdog(fdt);
	node = fdt_path_offset(fdt, "/toprgu@10007000");
	p = fdt_getprop(fdt, node, "compatible", &len);
	CHECK(p != NULL);
	/* vendor compatible first, fallback appended after it */
	CHECK(len == (int)(sizeof("mediatek,toprgu") + sizeof("mediatek,mt6589-wdt")));
	CHECK(strcmp((const char *)p, "mediatek,toprgu") == 0);
	sz = fdt_totalsize(fdt);
	snap = malloc(sz);
	memcpy(snap, fdt, sz);
	reset_counters();
	initial_boot_params = fdt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == fdt);
	CHECK(shim_alloc_count == 0);
	CHECK(memcmp(fdt, snap, sz) == 0);
	free(snap);
	free(fdt);
}


int main(void)
{
	struct test tests[] = {
		{ "normal_vendor", test_normal_vendor },
		{ "already_converted", test_already_converted },
		{ "missing_pmic", test_missing_pmic },
		{ "invalid_pmic_compat", test_invalid_pmic_compat },
		{ "bad_phandle", test_bad_phandle },
		{ "existing_regulators", test_existing_regulators },
		{ "regulator_conflict", test_regulator_conflict },
		{ "non_target", test_non_target },
		{ "idempotent", test_idempotent },
		{ "regulator_core_lookup", test_regulator_core_lookup },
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
		{ "usb_no_va09_rail", test_usb_no_va09_rail },
		{ "usb_idempotent", test_usb_idempotent },
		{ "display_simplefb", test_display_simplefb },
		{ "watchdog_compat", test_watchdog_compat },
		{ "marker_normal", test_marker_normal },
		{ "marker_missing_params", test_marker_missing_params },
		{ "marker_decimal", test_marker_decimal },
		{ "marker_hex", test_marker_hex },
		{ "marker_bad_address", test_marker_bad_address },
		{ "marker_overflow", test_marker_overflow },
		{ "marker_invalid_rsv", test_marker_invalid_rsv },
		{ "marker_unmapped", test_marker_unmapped },
		{ "marker_append", test_marker_append },
		{ "marker_cap", test_marker_cap },
		{ "marker_4_14_compat", test_marker_4_14_compat },
		{ "marker_5_15_register", test_marker_5_15_register },
		{ "marker_ring_wrap", test_marker_ring_wrap },
		{ "marker_live_dtb", test_marker_live_dtb },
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
