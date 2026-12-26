// SPDX-License-Identifier: GPL-2.0-only
#include <linux/begonia_gpufreq.h>
#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/device.h>
#include <linux/export.h>
#include <linux/kernel.h>
#include <linux/of.h>
#include <dt-bindings/clock/mt6785-clk.h>

/*
 * Resolve a clock already registered by a onecell provider, without needing
 * a consumer DT clocks property.  of_clk_get_from_provider() returns a
 * referenced struct clk or an ERR_PTR; the provider node is separately owned.
 * `compat` lists the compatible strings of the SAME provider node (5.15 DT
 * SoC-prefixed name first, live vendor FDT generic name second).
 */
static struct clk *mtk_gpu_clock_get(const char * const *compat,
				     unsigned int ncompat, int clock_id)
{
	unsigned int i;
	int last_err = -ENOENT;

	for (i = 0; i < ncompat; i++) {
		struct of_phandle_args spec = { .args_count = 1 };
		struct device_node *np;
		struct clk *clk;

		np = of_find_compatible_node(NULL, NULL, compat[i]);
		if (!np)
			continue;
		if (!of_device_is_available(np)) {
			of_node_put(np);
			continue;
		}
		spec.np = np;
		spec.args[0] = clock_id;
		clk = of_clk_get_from_provider(&spec);
		of_node_put(np);
		if (!IS_ERR(clk))
			return clk;
		last_err = PTR_ERR(clk);
	}
	return ERR_PTR(last_err);
}

/* Never probe the gate register inside a potentially unpowered domain.
 * Missing CCF votes (including firmware-only ownership) mean unknown.
 * Two samples catch obvious transitions but do not lock out DVFS.
 */
static int voted_rate(struct clk *mux, struct clk *gate, unsigned long *hz)
{
	if (!__clk_get_enable_count(mux) || !__clk_get_enable_count(gate))
		return -ENODATA;
	if (!clk_is_match(clk_get_parent(gate), mux))
		return -ENOLINK;
	*hz = clk_get_rate(gate);
	if (!*hz)
		return -ENODATA;
	if (*hz != clk_get_rate(mux))
		return -EAGAIN;
	return 0;
}

int begonia_mfg_voted_rate_khz(unsigned int *khz)
{
	static const char * const top_compat[] = {
		"mediatek,mt6785-topckgen", "mediatek,topckgen"
	};
	static const char * const mfg_compat[] = {
		"mediatek,mt6785-mfgcfg", "mediatek,mfgcfg"
	};
	struct clk *mux, *gate;
	unsigned long first, second;
	int ret;

	if (!khz)
		return -EINVAL;
	*khz = 0;
	mux = mtk_gpu_clock_get(top_compat, ARRAY_SIZE(top_compat),
				TOP_MUX_MFG);
	if (IS_ERR(mux))
		return PTR_ERR(mux);
	gate = mtk_gpu_clock_get(mfg_compat, ARRAY_SIZE(mfg_compat),
				 MFGCFG_BG3D);
	if (IS_ERR(gate)) {
		ret = PTR_ERR(gate);
		clk_put(mux);
		return ret;
	}

	ret = voted_rate(mux, gate, &first);
	if (!ret)
		ret = voted_rate(mux, gate, &second);
	if (!ret && (first != second || !__clk_get_enable_count(gate) ||
		     !__clk_get_enable_count(mux)))
		ret = -EAGAIN;
	if (!ret && (first < 1000 || first > (unsigned long)UINT_MAX * 1000))
		ret = -ERANGE;
	if (!ret)
		*khz = DIV_ROUND_CLOSEST(first, 1000UL);
	clk_put(gate);
	clk_put(mux);
	return ret;
}
EXPORT_SYMBOL_GPL(begonia_mfg_voted_rate_khz);

/* Vendor MT6785 gpufreq names. Check explicit supplies rather than accepting
 * dummy regulators. A phandle alone does not establish regulator readiness.
 */
int begonia_mfg_check_suppliers(struct device *dev)
{
	static const char * const supplies[] = { "vgpu11-supply", "vpu-supply" };
	static const char * const names[] = {
		"clk_mux", "clk_main_parent", "clk_sub_parent", "subsys_mfg_cg",
		"mtcmos_mfg_async", "mtcmos_mfg", "mtcmos_mfg_core0",
		"mtcmos_mfg_core1", "mtcmos_mfg_core2", "mtcmos_mfg_core3",
	};
	struct device_node *np, *rail;
	unsigned int i;
	int ret = 0;

	if (!dev)
		return -EINVAL;
	np = of_find_compatible_node(NULL, NULL, "mediatek,mt6785-gpufreq");
	if (!np || !of_device_is_available(np)) {
		of_node_put(np);
		return -ENODEV;
	}
	for (i = 0; i < ARRAY_SIZE(supplies); i++) {
		rail = of_parse_phandle(np, supplies[i], 0);
		if (!rail || !of_device_is_available(rail)) {
			dev_err(dev, "MFG: missing or disabled %s\n", supplies[i]);
			ret = -ENODEV;
		}
		of_node_put(rail);
	}
	for (i = 0; i < ARRAY_SIZE(names); i++) {
		struct clk *clk = of_clk_get_by_name(np, names[i]);

		if (IS_ERR(clk)) {
			dev_err(dev, "MFG: %s unresolved: %ld\n", names[i], PTR_ERR(clk));
			if (!ret || ret == -EPROBE_DEFER)
				ret = PTR_ERR(clk);
		} else {
			clk_put(clk);
		}
	}
	of_node_put(np);
	return ret;
}
EXPORT_SYMBOL_GPL(begonia_mfg_check_suppliers);
