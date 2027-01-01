// SPDX-License-Identifier: GPL-2.0-only
/*
 * P3-E.6.1 host gate test for the real vendor/LK live DT.
 *
 * Built twice from this single source:
 *   test_dashboard_safe   : CONFIG_BEGONIA_DISPLAY_COMPAT + DRM_SIMPLEDRM,
 *                           WITHOUT CONFIG_BEGONIA_DISPLAY_DT_NATIVE; links
 *                           without begonia_display_dt.c.  Only the verified
 *                           LK simple-framebuffer may be synthesized.
 *   test_dashboard_native : same plus CONFIG_BEGONIA_DISPLAY_DT_NATIVE and
 *                           begonia_display_dt.c.  Native bindings and the
 *                           CSOT panel graph must be added, proving the gate
 *                           is the deciding factor.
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
#include <linux/begonia_dt_display.h>

void *initial_boot_params;
int shim_verbose;
bool initcall_debug;

static unsigned char shim_va_area[0x40000];

void *shim_va(unsigned long long pa)
{
	(void)pa;
	return shim_va_area;
}

static int blocked;
static int shim_alloc_count;
static int shim_free_count;

void *memblock_alloc(size_t size, size_t align)
{
	void *p = malloc(size);

	(void)align;
	shim_alloc_count++;
	return p;
}

void memblock_free_ptr(void *ptr, size_t size)
{
	(void)size;
	shim_free_count++;
	free(ptr);
}

bool early_init_dt_verify(void *params)
{
	if (!params || fdt_check_header(params) != 0)
		return false;
	initial_boot_params = params;
	return true;
}

/* Marker remap is irrelevant to DT contents; NULL cleanly disables markers. */
void *early_memremap(u64 phys_addr, unsigned long size)
{
	(void)phys_addr;
	(void)size;
	return NULL;
}

void early_memunmap(void *addr, unsigned long size)
{
	(void)addr;
	(void)size;
}

extern void begonia_dt_compat_early_fixup(void);

static int failures;
static const char *mode_name;

#define CHECK(cond) do { \
	if (!(cond)) { \
		fprintf(stderr, "  FAIL [%s] %s:%d: %s\n", \
			mode_name, __FILE__, __LINE__, #cond); \
		failures++; \
		return; \
	} \
} while (0)

struct expected_compat {
	const char *path;
	const char *compat;
};

/* Every native binding synthesized by begonia_display_dt.c. */
static const struct expected_compat native_bindings[] = {
	{ "/mmsys_config@14000000",	"mediatek,mt6785-mmsys" },
	{ "/mm_mutex@14016000",		"mediatek,mt6785-disp-mutex" },
	{ "/disp_ovl0@14008000",	"mediatek,mt6785-disp-ovl" },
	{ "/disp_rdma0@1400b000",	"mediatek,mt6785-disp-rdma" },
	{ "/dsi0@14014000",		"mediatek,mt6785-dsi" },
	{ "/mipi_tx0@11e50000",		"mediatek,mt6785-mipi-tx" },
};

#define N_NATIVE_BINDINGS ARRAY_SIZE(native_bindings)

static const char *const native_forbidden[] = {
	"mediatek,mt6785-mmsys",
	"mediatek,mt6785-disp-mutex",
	"mediatek,mt6785-disp-ovl",
	"mediatek,mt6785-disp-rdma",
	"mediatek,mt6785-dsi",
	"mediatek,mt6785-mipi-tx",
	"csot,fhd-nt36672a-vdo",
};

static bool prop_has_string(const void *prop, int len, const char *needle)
{
	const char *p = prop;
	size_t n = strlen(needle) + 1;
	int i;

	if (!p || len <= 0)
		return false;
	for (i = 0; i + (int)n <= len; i++) {
		if (!memcmp(p + i, needle, n))
			return true;
	}
	return false;
}

static bool compat_has(void *fdt, int node, const char *needle)
{
	int len;
	const void *prop = fdt_getprop(fdt, node, "compatible", &len);

	return prop_has_string(prop, len, needle);
}

/* Number of nodes carrying the exact NUL-delimited compatible string. */
static int compat_node_count(void *fdt, const char *needle)
{
	int off, depth = 0, count = 0;

	for (off = fdt_next_node(fdt, -1, &depth); off >= 0;
	     off = fdt_next_node(fdt, off, &depth)) {
		if (compat_has(fdt, off, needle))
			count++;
	}
	return count;
}

static bool has_simplefb(void *fdt)
{
	int n = fdt_path_offset(fdt, "/framebuffer@7d9b0000");
	int len;
	const void *p;

	if (n < 0 || !compat_has(fdt, n, "simple-framebuffer"))
		return false;
	p = fdt_getprop(fdt, n, "width", &len);
	if (!p || len != 4 || fdt32_to_cpu(*(const __be32 *)p) != 1080)
		return false;
	p = fdt_getprop(fdt, n, "height", &len);
	if (!p || len != 4 || fdt32_to_cpu(*(const __be32 *)p) != 2340)
		return false;
	p = fdt_getprop(fdt, n, "stride", &len);
	if (!p || len != 4 || fdt32_to_cpu(*(const __be32 *)p) != 4352)
		return false;
	p = fdt_getprop(fdt, n, "format", &len);
	if (!p || len != 9 || strcmp((const char *)p, "a8b8g8r8"))
		return false;
	return true;
}

static void run_live_test(const char *dtb_path)
{
	unsigned char *orig_raw;
	unsigned char *snapshot;
	FILE *f;
	long file_len;
	void *final;
	int i, dsi, panel, port, ep;

	f = fopen(dtb_path, "rb");
	if (!f) {
		if (errno == ENOENT) {
			fprintf(stderr, "BLOCKED [%s]: retained real live FDT missing: %s\n", mode_name, dtb_path);
			blocked++;
			return;
		}
		fprintf(stderr, "FAIL [%s]: cannot open %s: %s\n",
			mode_name, dtb_path, strerror(errno));
		failures++;
		return;
	}
	if (fseek(f, 0, SEEK_END) || (file_len = ftell(f)) <= 0 ||
	    fseek(f, 0, SEEK_SET)) {
		fprintf(stderr, "FAIL [%s]: cannot size %s\n", mode_name, dtb_path);
		fclose(f);
		failures++;
		return;
	}
	orig_raw = malloc((size_t)file_len);
	snapshot = malloc((size_t)file_len);
	if (!orig_raw || !snapshot ||
	    fread(orig_raw, 1, (size_t)file_len, f) != (size_t)file_len) {
		fprintf(stderr, "FAIL [%s]: cannot read %s\n", mode_name, dtb_path);
		fclose(f);
		free(orig_raw);
		free(snapshot);
		failures++;
		return;
	}
	fclose(f);
	memcpy(snapshot, orig_raw, (size_t)file_len);

	CHECK(fdt_check_header(orig_raw) == 0);
	/* Baseline: the real LK DT has no native bindings and no simplefb. */
	for (i = 0; i < (int)N_NATIVE_BINDINGS; i++)
		CHECK(compat_node_count(orig_raw, native_forbidden[i]) == 0);
	CHECK(compat_node_count(orig_raw, native_forbidden[N_NATIVE_BINDINGS - 1]) == 0);
	CHECK(fdt_path_offset(orig_raw, "/framebuffer@7d9b0000") < 0);

	shim_alloc_count = 0;
	shim_free_count = 0;
	initial_boot_params = orig_raw;
	begonia_dt_compat_early_fixup();
	final = initial_boot_params;
	CHECK(final != NULL);
	CHECK(final != snapshot);
	CHECK(fdt_check_header(final) == 0);
	CHECK(initial_boot_params == orig_raw || shim_alloc_count > 0);

	/* The verified LK framebuffer is present in both configurations. */
	CHECK(has_simplefb(final));
	{
		int common = fdt_path_offset(final, "/smi_common@14019000");
		int larb = fdt_path_offset(final, "/smi_larb0@14017000");
		int sz;
		const fdt32_t *sm = fdt_getprop(final, larb, "mediatek,smi", &sz);
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
		const fdt32_t *clks;
		CHECK(sm && sz == 4 && fdt_node_offset_by_phandle(final, fdt32_to_cpu(*sm)) == common);
		CHECK(compat_has(final, common, "mediatek,mt6785-smi-common"));
		CHECK(compat_has(final, larb, "mediatek,mt6785-smi-larb"));
		clks = fdt_getprop(final, common, "clocks", &sz);
		CHECK(clks && sz == 48 && fdt32_to_cpu(clks[1]) == 3 &&
		      fdt32_to_cpu(clks[9]) == 4 && fdt32_to_cpu(clks[11]) == 5);
		CHECK(fdt_stringlist_search(final, common, "clock-names", "gals1") == 5);
		CHECK(fdt_stringlist_search(final, larb, "clock-names", "smi") == 3);
#else
		CHECK(!sm && !compat_has(final, common, "mediatek,mt6785-smi-common"));
#endif
	}
	for (i = 0; i < 2; i++) {
		int n = fdt_path_offset(final, i ? "/disp_rdma0@1400b000" : "/disp_ovl0@14008000");
		int sz;
		const fdt32_t *ref = fdt_getprop(final, n, "mediatek,larb", &sz);

		CHECK(n >= 0);
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
		CHECK(ref && sz == 4 && fdt_node_offset_by_phandle(final, fdt32_to_cpu(*ref)) ==
		      fdt_path_offset(final, "/smi_larb0@14017000"));
#else
		CHECK(!ref);
#endif
		CHECK(!fdt_getprop(final, n, "iommus", NULL));
	}

#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
	/* Positive control: opt-in native normalization adds every binding. */
	for (i = 0; i < (int)N_NATIVE_BINDINGS; i++) {
		int node;

		node = fdt_path_offset(final, native_bindings[i].path);
		if (node < 0 ||
		    !compat_has(final, node, native_bindings[i].compat)) {
			fprintf(stderr, "  FAIL [%s]: native binding %s @ %s not added\n",
				mode_name, native_bindings[i].compat,
				native_bindings[i].path);
			failures++;
			return;
		}
	}
	dsi = fdt_path_offset(final, "/dsi0@14014000");
	CHECK(dsi >= 0);
	panel = fdt_subnode_offset(final, dsi, "panel@0");
	CHECK(panel >= 0);
	CHECK(compat_has(final, panel, "csot,fhd-nt36672a-vdo"));
	CHECK(fdt_getprop(final, panel, "reset-gpios", NULL) != NULL);
	port = fdt_subnode_offset(final, dsi, "port");
	CHECK(port >= 0);
	ep = fdt_subnode_offset(final, port, "endpoint");
	CHECK(ep >= 0);
	/* Exercise the exact normalizer on private copies of the vendor blob. */
	for (i = 0; i < 4; i++) {
		extern int begonia_display_dt_normalize(void *, bool *);
		void *copy = malloc(file_len + 16384);
		const char *path = "/disp_ovl0@14008000";
		const fdt32_t *ref;
		bool changed = false;
		int n, sz;
		CHECK(copy && !fdt_open_into(snapshot, copy, file_len + 16384));
		n = fdt_path_offset(copy, "/smi_larb1@14018000");
		if (i == 0)
			CHECK(!fdt_setprop_u32(copy, n, "mediatek,smi-id", 0));
		if (i == 1)
			CHECK(!fdt_setprop_string(copy, n, "status", "disabled"));
		n = fdt_path_offset(copy, path);
		if (i == 2)
			CHECK(!fdt_setprop_u32(copy, n, "mediatek,larb", 0x1234));
		if (i == 3)
			CHECK(!fdt_setprop_u32(copy, n, "iommus", 0x5678));
		CHECK(!begonia_display_dt_normalize(copy, &changed) && changed);
		n = fdt_path_offset(copy, path);
		CHECK(compat_has(copy, n, "mediatek,mt6785-disp-ovl"));
		ref = fdt_getprop(copy, n, "mediatek,larb", &sz);
		CHECK(i == 2 ? ref && sz == 4 && fdt32_to_cpu(*ref) == 0x1234 : !ref);
		free(copy);
	}
	printf("PASS [%s]: simplefb + 6 native compatibles + CSOT panel graph (fdt-byte-delta=%d)\n",
	       mode_name,
	       fdt_totalsize(final) - (int)file_len);
#else
	/* Safe target: none of the native bindings or the panel may appear. */
	for (i = 0; i < (int)N_NATIVE_BINDINGS; i++) {
		int count = compat_node_count(final, native_forbidden[i]);

		if (count) {
			fprintf(stderr, "  FAIL [%s]: forbidden native compatible %s in %d node(s)\n",
				mode_name, native_forbidden[i], count);
			failures++;
			return;
		}
	}
	CHECK(compat_node_count(final, "csot,fhd-nt36672a-vdo") == 0);
	CHECK(compat_node_count(final, "csot,nt36672a") == 0);
	dsi = fdt_path_offset(final, "/dsi0@14014000");
	/* The vendor dsi0 node may exist; it must have no synthesized child. */
	if (dsi >= 0) {
		CHECK(fdt_subnode_offset(final, dsi, "panel@0") < 0);
		CHECK(fdt_subnode_offset(final, dsi, "panel") < 0);
		CHECK(fdt_subnode_offset(final, dsi, "port") < 0);
	}
	/* The parked vendor-only secondary nodes stay untouched too. */
	for (i = 0; i < (int)N_NATIVE_BINDINGS; i++)
		CHECK(compat_node_count(final, native_bindings[i].compat) == 0);
	printf("PASS [%s]: simplefb present; 0 native bindings; no CSOT/panel@0/port added (fdt bytes %ld -> %d)\n",
	       mode_name, file_len, fdt_totalsize(final));
#endif
	(void)dsi;
	(void)panel;
	(void)port;
	(void)ep;
	(void)snapshot;
	/* final may be the original malloc buffer or the reallocated fixup copy. */
	if (final != orig_raw)
		free(final);
	free(orig_raw);
	free(snapshot);
}

int main(void)
{
	const char *dtb = getenv("LIVE_DTB");

	if (!dtb || !*dtb) {
		fprintf(stderr, "BLOCKED: pass LIVE_DTB=/path/to/retained/fdt_live.bin from scripts/resolve_retained_fdt.sh; compiled DTB is not real live evidence\n");
		return 77;
	}
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
	mode_name = "native ON";
#else
	mode_name = "native OFF / dashboard-safe";
#endif
	run_live_test(dtb);
	if (blocked)
		return 77;
	if (failures) {
		fprintf(stderr, "%s: %d failure(s)\n", mode_name, failures);
		return 1;
	}
	return 0;
}
