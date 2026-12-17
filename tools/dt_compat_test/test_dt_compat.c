// SPDX-License-Identifier: GPL-2.0-only
/*
 * Host test harness for drivers/soc/mediatek/begonia_dt_compat.c
 * (Begonia P3-B.3 v9: pinctrl + PMIC compatible + regulators container).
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
	int rail_count;
	bool big_rails;
	int rail_payload;
};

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
	free(big);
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
	CHECK(fdt_getprop(fdt, node, "phandle", NULL) == NULL);
	CHECK(fdt_getprop(fdt, node, "linux,phandle", NULL) == NULL);
	CHECK(fdt_getprop(fdt, node, "regulator-min-microvolt", NULL) != NULL);
	/* original rail node keeps its phandle */
	node = fdt_path_offset(fdt, "/pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_test0");
	CHECK(node >= 0);
	CHECK(fdt_getprop(fdt, node, "phandle", NULL) != NULL);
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
	CHECK(shim_alloc_count == 1);
	check_pinctrl((void *)initial_boot_params);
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