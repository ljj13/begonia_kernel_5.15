// SPDX-License-Identifier: GPL-2.0-only
/* Host test for P3-C.21 I2C DT normalization (positive, negative, idempotent,
 * overflow rollback).  The shim runtime is reused from the existing
 * dt_compat_test harness; this file only compiles against synthetic FDTs. */
#define main dashboard_legacy_main
#include "../dt_compat_test/test_dashboard_safe.c"
#undef main
#undef CHECK
#define CHECK(cond) do { if (!(cond)) { fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); failures++; return 1; } } while (0)
#define F(x) do { int _e = (x); if (_e < 0) { fprintf(stderr, "FDT setup failed %s:%d: %s -> %d\n", __FILE__, __LINE__, #x, _e); exit(1); } } while (0)

static int add_i2c(void *fdt, int root, const char *name, u32 addr,
		   int valid_clock, int valid_irq, const char *extra_compat)
{
	int n = fdt_add_subnode(fdt, root, name);
	/* FDT cells are big-endian; the fixture buffer is host-endian here. */
	u32 reg[8] = { 0, __builtin_bswap32(addr), 0, __builtin_bswap32(0x1000),
		       0, __builtin_bswap32(addr + 0x8000), 0, __builtin_bswap32(0x1000) };
	u32 clk[4] = { __builtin_bswap32(1), __builtin_bswap32(2),
		       __builtin_bswap32(3), __builtin_bswap32(4) };
	u32 irq[3] = { 0, __builtin_bswap32(1), __builtin_bswap32(2) };
	u32 div = valid_clock ? 5 : 4;
	u32 empty[3] = { 0, 0, 0 };

	if (n < 0)
		return n;
	if (extra_compat)
		F(fdt_setprop_string(fdt, n, "compatible", extra_compat));
	else
		F(fdt_setprop_string(fdt, n, "compatible", "mediatek,i2c"));
	F(fdt_setprop(fdt, n, "reg", reg, sizeof(reg)));
	if (extra_compat)
		F(fdt_setprop_string(fdt, n, "no-normalize-reason", "test"));
	else
		F(fdt_setprop_string(fdt, n, "no-normalize-reason", "none"));
	F(fdt_setprop(fdt, n, "clocks", clk, sizeof(clk)));
	F(fdt_setprop_u32(fdt, n, "clock-div", div));
	if (valid_irq)
		F(fdt_setprop(fdt, n, "interrupts", irq, sizeof(irq)));
	else
		F(fdt_setprop(fdt, n, "interrupts", empty, 0));
	return n;
}


static bool has_compat(const void *fdt, const char *path, const char *want)
{
	int n = fdt_path_offset(fdt, path);

	return n >= 0 && compat_has((void *)fdt, n, want);
}

int main(void)
{
	unsigned char buf[65536];
	unsigned char buf2[65536];
	void *fdt = buf;
	int root, i;

	F(fdt_create_empty_tree(fdt, sizeof(buf)));
	root = fdt_path_offset(fdt, "/");
	F(root);
	F(fdt_setprop_string(fdt, root, "compatible", "mediatek,MT6785"));
	F(fdt_setprop_string(fdt, root, "model", "Begonia P3-C.21 I2C test"));
	F(fdt_setprop_u32(fdt, root, "#address-cells", 2));
	F(fdt_setprop_u32(fdt, root, "#size-cells", 2));
	add_i2c(fdt, root, "i2c@11005000", 0x11005000, 1, 1, NULL);
	add_i2c(fdt, root, "i2c@11012000", 0x11012000, 1, 1, NULL);
	add_i2c(fdt, root, "i2c@1100c000", 0x1100c000, 0, 1, NULL);
	add_i2c(fdt, root, "i2c@1100d000", 0x1100d000, 1, 0, NULL);
	add_i2c(fdt, root, "i2c@1401e000", 0x1401e000, 1, 1, NULL);
	add_i2c(fdt, root, "i2c@11006000", 0x11006000, 1, 1, "mediatek,mt6785-i2c");
	initial_boot_params = fdt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params != fdt);
	CHECK(has_compat(initial_boot_params, "/i2c@11005000", "mediatek,mt6785-i2c"));
	CHECK(has_compat(initial_boot_params, "/i2c@11012000", "mediatek,mt6785-i2c"));
	CHECK(has_compat(initial_boot_params, "/i2c@11006000", "mediatek,mt6785-i2c"));
	CHECK(!has_compat(initial_boot_params, "/i2c@1100c000", "mediatek,mt6785-i2c"));
	CHECK(!has_compat(initial_boot_params, "/i2c@1100d000", "mediatek,mt6785-i2c"));
	CHECK(!has_compat(initial_boot_params, "/i2c@1401e000", "mediatek,mt6785-i2c"));
	CHECK(fdt_path_offset(initial_boot_params, "/i2c@11005000") >= 0);
	CHECK(fdt_path_offset(initial_boot_params, "/i2c@11012000") >= 0);
	{
		void *normalized = initial_boot_params;

		/* Idempotent second pass over the committed tree: all candidates
		 * already carry the upstream compatible, so the fixup must be a
		 * no-op and must keep initial_boot_params unchanged. */
		begonia_dt_compat_early_fixup();
		CHECK(initial_boot_params == normalized);
		CHECK(has_compat(initial_boot_params, "/i2c@11005000", "mediatek,mt6785-i2c"));
		CHECK(has_compat(initial_boot_params, "/i2c@11012000", "mediatek,mt6785-i2c"));
		free(normalized);
	}

	/* Negative/error path: 17 candidates exceed the fixed 16-slot table, so
	 * begonia_i2c_normalize returns -ENOSPC and the fixup must not replace
	 * the live FDT. */
	F(fdt_create_empty_tree(fdt, sizeof(buf)));
	root = fdt_path_offset(fdt, "/");
	F(root);
	F(fdt_setprop_string(fdt, root, "compatible", "mediatek,MT6785"));
	F(fdt_setprop_string(fdt, root, "model", "Begonia P3-C.21 I2C overflow"));
	F(fdt_setprop_u32(fdt, root, "#address-cells", 2));
	F(fdt_setprop_u32(fdt, root, "#size-cells", 2));
	for (i = 0; i < 17; i++) {
		char name[40];
		snprintf(name, sizeof(name), "i2c@%x", 0x11006000 + i * 0x1000);
		add_i2c(fdt, root, name, 0x11006000 + i * 0x1000, 1, 1, NULL);
	}
	initial_boot_params = fdt;
	begonia_dt_compat_early_fixup();
	CHECK(initial_boot_params == fdt);
	printf("P3C21_I2C_HOST_TEST PASS positive=2 negative=3 idempotent=1 overflow_rollback=1\n");
	return 0;
}
