/* Host tests for the begonia kbase MFG power-control / frequency hooks (P5).
 *
 * Unit under test: the REAL midgard file
 *   platform/mtk_platform_common/mtk_vendor_stubs_5_15.c
 * compiled on the host against the shim in shim/ (see Makefile).  The test
 * supplies a mock MT6785 CCF clock provider; a scripted scenario drives
 * clk_get_rate()/clk_hw_is_enabled()/of_clk_get_from_provider().
 *
 * Checks:
 *   A. absent provider: the MFG power-control hooks report -EOPNOTSUPP,
 *      never 0; the void vendor ABI keeps that rc observable.
 *   B. commit_idx fallback: ged_dvfs_get_last_commit_idx() is 0 (documented
 *      as "no commit ever made", never used as a frequency).
 *   C. no fake frequency: mtk_gpu_clock_read_status() propagates provider
 *      errors (-EINVAL, -ENODATA, -ENOENT); mt_gpufreq_get_cur_freq() then
 *      returns 0 and never invents a number.  A real rate is only returned
 *      when both mux and mfgcfg gate are enabled.
 *   D. notifier regression guard.
 */
#include <linux/kernel.h>
#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/of.h>
#include <dt-bindings/clock/mt6785-clk.h>
#include <stdio.h>
#include <string.h>

char gdt_log[65536];
size_t gdt_log_len;
static int failures;
static int checks;

#define CHECK(x) do { \
	checks++; \
	if (!(x)) { \
		printf("  FAIL %s:%d: %s\n", __FILE__, __LINE__, #x); \
		failures++; \
	} \
} while (0)

/* ---- mock CCF provider ---- */
struct clk { int id; };
struct clk_hw { struct clk *clk; };
static struct device_node gdt_topckgen = { "topckgen" };
static struct device_node gdt_mfgcfg = { "mfgcfg" };
static struct clk gdt_mux = { TOP_MUX_MFG };
static struct clk gdt_gate = { MFGCFG_BG3D };
static struct clk_hw gdt_mux_hw = { &gdt_mux };
static struct clk_hw gdt_gate_hw = { &gdt_gate };

enum scenario {
	SC_OK,             /* mt6785-prefixed DT names, everything healthy */
	SC_GENERIC_ONLY,   /* live vendor FDT: only generic compatibles exist */
	SC_NO_NODE,        /* no provider node at all */
	SC_TOP_ERR,        /* topckgen provider returns -EINVAL */
	SC_GATE_STATUS_ERR,/* clk_hw_is_enabled() returns -EIO */
	SC_GATE_OFF,       /* mfgcfg gate disabled */
	SC_MUX_OFF,        /* mux disabled */
	SC_RATE_ZERO,      /* clk_get_rate() == 0 (unresolved parent) */
};
static enum scenario sc;
static int topckgen_lookups, mfgcfg_lookups;

static void reset(enum scenario s)
{
	gdt_log_len = 0;
	gdt_log[0] = 0;
	sc = s;
	topckgen_lookups = 0;
	mfgcfg_lookups = 0;
}

static int is_prefixed(const char *compat)
{
	return !strncmp(compat, "mediatek,mt6785-", 16);
}

struct device_node *of_find_compatible_node(struct device_node *from,
	const char *type, const char *compat)
{
	(void)from; (void)type;
	if (sc == SC_NO_NODE)
		return NULL;
	if (sc == SC_GENERIC_ONLY && is_prefixed(compat))
		return NULL;
	if (!strcmp(compat, "mediatek,mt6785-topckgen") ||
	    !strcmp(compat, "mediatek,topckgen")) {
		topckgen_lookups++;
		return &gdt_topckgen;
	}
	if (!strcmp(compat, "mediatek,mt6785-mfgcfg") ||
	    !strcmp(compat, "mediatek,mfgcfg")) {
		mfgcfg_lookups++;
		return &gdt_mfgcfg;
	}
	return NULL;
}

void of_node_put(struct device_node *np) { (void)np; }

struct clk *of_clk_get_from_provider(struct of_phandle_args *spec)
{
	/* The provider must be asked for an id that belongs to IT.  Asking
	 * topckgen for MFGCFG_BG3D (or mfgcfg for TOP_MUX_MFG) is an error:
	 * this catches the earlier single-provider lookup regression. */
	if (spec->np == &gdt_topckgen) {
		if (spec->args_count != 1 || spec->args[0] != TOP_MUX_MFG)
			return (struct clk *)(long)-ENOENT;
		if (sc == SC_TOP_ERR)
			return (struct clk *)(long)-EINVAL;
		return &gdt_mux;
	}
	if (spec->np == &gdt_mfgcfg) {
		if (spec->args_count != 1 || spec->args[0] != MFGCFG_BG3D)
			return (struct clk *)(long)-ENOENT;
		return &gdt_gate;
	}
	return (struct clk *)(long)-ENOENT;
}

unsigned long clk_get_rate(struct clk *clk)
{
	if (clk != &gdt_mux)
		return 0;
	if (sc == SC_RATE_ZERO)
		return 0;
	return 900000000UL; /* 900 MHz as the 5.15 CCF parent reports */
}

int clk_hw_is_enabled(struct clk_hw *hw)
{
	if (sc == SC_GATE_STATUS_ERR && hw == &gdt_gate_hw)
		return -EIO;
	if (sc == SC_GATE_OFF && hw == &gdt_gate_hw)
		return 0;
	if (sc == SC_MUX_OFF && hw == &gdt_mux_hw)
		return 0;
	return 1;
}

void clk_put(struct clk *clk) { (void)clk; }
struct clk_hw *__clk_get_hw(struct clk *clk)
{
	return clk == &gdt_mux ? &gdt_mux_hw : &gdt_gate_hw;
}

/* ---- notifier probe ---- */
static int gdt_notified;
static void gdt_cb(int power_on) { gdt_notified += power_on ? 1 : 10; }

int main(void)
{
	struct mtk_gpu_clock_status st;
	unsigned int f;
	int rc;

	/* ================= A. absent provider ================= */
	reset(SC_OK);
	rc = mtk_gpu_power_control_apply(true, true, true, true);
	CHECK(rc == -EOPNOTSUPP);
	CHECK(rc != 0);
	CHECK(mtk_gpu_power_control_last_rc() == -EOPNOTSUPP);
	rc = mtk_gpu_power_control_apply(false, false, false, false);
	CHECK(rc == -EOPNOTSUPP);
	CHECK(mtk_gpu_power_control_last_rc() == -EOPNOTSUPP);

	/* void vendor ABI: still no success, rc stays observable */
	mt_gpufreq_power_control_enable(true, true, true);
	CHECK(mtk_gpu_power_control_last_rc() == -EOPNOTSUPP);
	mt_gpufreq_power_control_disable(true, true, true);
	CHECK(mtk_gpu_power_control_last_rc() == -EOPNOTSUPP);
	CHECK(strstr(gdt_log, "enable") != NULL);
	CHECK(strstr(gdt_log, "disable") != NULL);
	CHECK(strstr(gdt_log, "no provider") != NULL);
	CHECK(strstr(gdt_log, "EOPNOTSUPP") != NULL);
	/* power control never touched the clock provider */
	CHECK(topckgen_lookups == 0 && mfgcfg_lookups == 0);

	/* ================= B. commit_idx fallback ================= */
	CHECK(ged_dvfs_get_last_commit_idx() == 0);
	CHECK(ged_dvfs_get_last_commit_idx() == 0);

	/* ================= C. no fake frequency ================= */
	/* C0: healthy provider: real cached source rate, both gates on */
	reset(SC_OK);
	rc = mtk_gpu_clock_read_status(&st);
	CHECK(rc == 0);
	CHECK(st.rate_khz == 900000);
	CHECK(st.mux_enabled && st.mfgcfg_enabled && st.gate_enabled);
	CHECK(topckgen_lookups == 1 && mfgcfg_lookups == 1);
	CHECK(mt_gpufreq_get_cur_freq() == 900000);
	/* the legacy hook returns 0 when the provider is missing, never a guess */
	reset(SC_NO_NODE);
	CHECK(mt_gpufreq_get_cur_freq() == 0);
	reset(SC_OK);

	/* C1: live-FDT generic compatible names only */
	reset(SC_GENERIC_ONLY);
	rc = mtk_gpu_clock_read_status(&st);
	CHECK(rc == 0 && st.rate_khz == 900000 && st.gate_enabled);
	CHECK(topckgen_lookups == 1 && mfgcfg_lookups == 1); /* prefixed returned NULL, generic matched */
	CHECK(mt_gpufreq_get_cur_freq() == 900000);

	/* C2: gate status read error (-EIO) propagates; no frequency */
	reset(SC_GATE_STATUS_ERR);
	memset(&st, 0xAA, sizeof(st));
	rc = mtk_gpu_clock_read_status(&st);
	CHECK(rc == -EIO);
	CHECK(st.gate_enabled == false);
	CHECK(mt_gpufreq_get_cur_freq() == 0);
	reset(SC_OK);

	/* C3: topckgen provider error (-EINVAL) propagates */
	reset(SC_TOP_ERR);
	rc = mtk_gpu_clock_read_status(&st);
	CHECK(rc == -EINVAL);
	CHECK(st.rate_khz == 0 && !st.gate_enabled);
	f = mt_gpufreq_get_cur_freq();
	CHECK(f == 0);
	CHECK(mt_gpufreq_get_cur_freq() == 0);
	reset(SC_OK);

	/* C4: gate off: source rate visible but it is NOT a delivered freq */
	reset(SC_GATE_OFF);
	rc = mtk_gpu_clock_read_status(&st);
	CHECK(rc == 0 && st.rate_khz == 900000 && !st.gate_enabled);
	CHECK(st.mux_enabled && !st.mfgcfg_enabled);
	CHECK(mt_gpufreq_get_cur_freq() == 0);
	reset(SC_OK);

	/* C5: mux off */
	reset(SC_MUX_OFF);
	rc = mtk_gpu_clock_read_status(&st);
	CHECK(rc == 0 && st.rate_khz == 900000 && !st.gate_enabled);
	CHECK(!st.mux_enabled && st.mfgcfg_enabled);
	CHECK(mt_gpufreq_get_cur_freq() == 0);
	reset(SC_OK);

	/* C6: rate 0 -> -ENODATA (unresolved parent), never 0 kHz success */
	reset(SC_RATE_ZERO);
	rc = mtk_gpu_clock_read_status(&st);
	CHECK(rc == -ENODATA);
	CHECK(st.rate_khz == 0);
	CHECK(mt_gpufreq_get_cur_freq() == 0);
	reset(SC_OK);

	/* C7: no provider node -> -ENOENT */
	reset(SC_NO_NODE);
	rc = mtk_gpu_clock_read_status(&st);
	CHECK(rc == -ENOENT);
	CHECK(st.rate_khz == 0);
	CHECK(mt_gpufreq_get_cur_freq() == 0);
	/* NULL status is rejected */
	CHECK(mtk_gpu_clock_read_status(NULL) == -EINVAL);
	reset(SC_OK);

	/* ================= D. notifier regression ================= */
	gdt_notified = 0;
	CHECK(mtk_register_gpu_power_change("t", gdt_cb));
	CHECK(!mtk_register_gpu_power_change("t", gdt_cb));
	CHECK(!mtk_register_gpu_power_change("", gdt_cb));
	CHECK(!mtk_register_gpu_power_change("t", NULL));
	mtk_notify_gpu_power_change(1);
	CHECK(gdt_notified == 1);
	mtk_notify_gpu_power_change(0);
	CHECK(gdt_notified == 11);
	CHECK(mtk_unregister_gpu_power_change("t"));
	CHECK(!mtk_unregister_gpu_power_change("t"));
	mtk_notify_gpu_power_change(1);
	CHECK(gdt_notified == 11);
	CHECK(!mtk_unregister_gpu_power_change(NULL));

	printf("gpu_diag host: %d checks, %d failures\n", checks, failures);
	printf("%s\n", failures ? "GPUTEST_FAIL" : "GPUTEST_PASS");
	return failures ? 1 : 0;
}
