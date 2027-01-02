// SPDX-License-Identifier: GPL-2.0
/* MT6785 cold DIS controller and opt-in inherited clock/SPM hold. No probe. */
#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/init.h>
#include <linux/io.h>
#include <linux/moduleparam.h>
#include <linux/mutex.h>
#include <linux/of_address.h>
#include <linux/of.h>
#include <linux/pm_domain.h>
#include <linux/seq_file.h>
#include <dt-bindings/clock/mt6785-clk.h>

#include "mt6785-dis-controller.h"
#include "mt6785-dis-pll.h"
#include "mt6785-dis-power.h"
#include "mt6785-mm-bus.h"
#include "mt6785-mm-hold.h"
#include "mt6785-mm-power.h"
#include "mt6785-mm-requests.h"

/* One physical DIS. Never devm-manage the clock or retry a partial wake. */
static DEFINE_MUTEX(dis_lock);
static struct mt6785_dis_transition dis_tx;
static struct clk *dis_mm;
static int dis_error;
static struct generic_pm_domain dis_domain = {
	.name = "mt6785-dis",
	.flags = GENPD_FLAG_ALWAYS_ON,
};

static int dis_clock_live(struct clk *mm, void __iomem *top)
{
	u32 cfg = readl(top + 0x20);

	/* CLK_CFG_0: active-low gate, six defined mm_parents. */
	if ((cfg & BIT(15)) || ((cfg >> 8) & 7) >= 6 ||
	    !__clk_is_enabled(mm) || !clk_get_rate(mm))
		return -EIO;
	return 0;
}

/* C164: parent 5 is the 1:1 TVDPLL factor, not a request to switch
 * sources. Check the physical mux as well as the CCF parent chain.
 */
static int dis_inherited_live(struct clk *mm, void __iomem *top,
			       void __iomem *spm, unsigned long rate)
{
	struct dis_pll_sample sample = {};
	u32 ctl;
	int ret;

	ret = dis_pll_check(mm, &sample);
	if (ret)
		return ret;
	if (!rate || sample.ccf != rate || dis_clock_live(mm, top) ||
	    (readl(top + 0x20) & (BIT(15) | GENMASK(10, 8))) != 0x500)
		return -EIO;
	ctl = readl(spm + 0x30c);
	if ((ctl & (GENMASK(4, 0) | BIT(8) | BIT(12))) != 0xd ||
	    !mt6785_dis_powered(spm))
		return -EHOSTDOWN;
	return 0;
}

static int dis_pin_clock(struct device_node *np, void __iomem *top,
			 void __iomem *spm)
{
	struct of_phandle_args args = {
		.np = np, .args_count = 1, .args = { TOP_MUX_MM },
	};
	struct clk *mm;
	unsigned long rate;
	int ret;

	lockdep_assert_held(&dis_lock);
	if (dis_mm)
		return dis_error ?: -EALREADY;
	mm = of_clk_get_from_provider(&args);
	if (IS_ERR(mm))
		return PTR_ERR(mm);
	ret = clk_rate_exclusive_get(mm);
	if (ret)
		goto put;
	rate = clk_get_rate(mm);
	ret = dis_inherited_live(mm, top, spm, rate);
	if (!ret)
		ret = clk_prepare(mm);
	if (ret) {
		clk_rate_exclusive_put(mm);
		goto put;
	}
	/* clk_prepare_enable() would unprepare the inherited PLL on an
	 * enable failure. Retain prepare and rate votes beyond this point.
	 */
	dis_mm = mm;
	dis_error = dis_inherited_live(mm, top, spm, rate);
	if (!dis_error)
		dis_error = clk_enable(mm);
	if (!dis_error)
		dis_error = dis_inherited_live(mm, top, spm, rate);
	return dis_error;
put:
	clk_put(mm);
	return ret;
}

int mt6785_dis_pin_inherited_clock(struct device_node *topckgen,
				   struct device_node *scpsys)
{
	struct resource t, s;
	void __iomem *top, *spm;
	int ret = -ENOMEM;

	if (!topckgen || !scpsys || !of_device_is_available(topckgen) ||
	    !of_device_is_available(scpsys) ||
	    (!of_device_is_compatible(topckgen, "mediatek,topckgen") &&
	     !of_device_is_compatible(topckgen, "mediatek,mt6785-topckgen")) ||
	    !of_device_is_compatible(scpsys, "mediatek,scpsys") ||
	    of_address_to_resource(topckgen, 0, &t) || t.start != 0x10000000 ||
	    resource_type(&t) != IORESOURCE_MEM || resource_size(&t) != 0x1000 ||
	    of_address_to_resource(scpsys, 1, &s) || s.start != 0x10006000 ||
	    resource_type(&s) != IORESOURCE_MEM || resource_size(&s) != 0x1000)
		return -EINVAL;
	top = ioremap(t.start, resource_size(&t));
	if (!top)
		return -ENOMEM;
	spm = ioremap(s.start, resource_size(&s));
	if (spm) {
		mutex_lock(&dis_lock);
		ret = dis_pin_clock(topckgen, top, spm);
		mutex_unlock(&dis_lock);
		iounmap(spm);
	}
	iounmap(top);
	return ret;
}

#ifdef CONFIG_BEGONIA_DIS_INHERIT_PIN
/*
 * Opt-in lab experiment only. Taking this reference can enter the generic
 * mtk_pll_prepare path on the already running TVDPLL and writes the MM mux
 * gate. Both were verified live first; no vote is released after the call.
 * A failed reference is diagnostic evidence, never permission to cold-start.
 */
static bool dis_pin_requested;
static bool mm_hold_requested;
static int dis_pin_result = -EAGAIN;
static struct mt6785_mm_hold mm_hold;
static int mm_hold_result = -EAGAIN;
static bool mm_bus_requested;
static struct mt6785_mm_bus mm_bus;
static int mm_bus_result = -EAGAIN;
#ifdef CONFIG_BEGONIA_MM_SMI_GATE
#define MT6785_MM_CLK_GATES 5
enum mt6785_mm_clk_phase {
	MT6785_MM_CLK_IDLE,
	MT6785_MM_CLK_CHECKING,
	MT6785_MM_CLK_ENABLING,
	MT6785_MM_CLK_ON,
	MT6785_MM_CLK_ERROR,
};
struct mt6785_mm_clk_gate_state {
	bool attempted;
	int before;
	int rc;
	int after;
};
struct mt6785_mm_clk_state {
	enum mt6785_mm_clk_phase phase;
	int error;
	unsigned int attempted;
	unsigned int owned;
	u32 con0_before, con0_after;
	u32 con1_before, con1_after;
	struct mt6785_mm_clk_gate_state gates[MT6785_MM_CLK_GATES];
};
static bool mm_clk_requested;
static struct mt6785_mm_clk_state mm_clk;
static int mm_clk_result = -EAGAIN;
static bool mm_power_requested;
static bool mm_cycle_requested;
static struct mt6785_mm_power mm_power;
static int mm_power_result = -EAGAIN;
static const unsigned int mm_clk_ids[MT6785_MM_CLK_GATES] = {
	MMSYS_SMI_COMMON, MMSYS_SMI_LARB0, MMSYS_SMI_LARB1,
	MMSYS_GALS_COMM0, MMSYS_GALS_COMM1,
};
static const char * const mm_clk_names[MT6785_MM_CLK_GATES] = {
	"mm_smi_common", "mm_smi_larb0", "mm_smi_larb1",
	"mm_gals_comm0", "mm_gals_comm1",
};

#define MT6785_MM_SMI_REGS 49
enum mt6785_mm_smi_phase {
	MT6785_MM_SMI_IDLE,
	MT6785_MM_SMI_CHECKING,
	MT6785_MM_SMI_READING,
	MT6785_MM_SMI_VERIFIED,
	MT6785_MM_SMI_ERROR,
};
enum mt6785_mm_smi_map {
	MT6785_MM_SMI_COMMON,
	MT6785_MM_SMI_LARB0,
	MT6785_MM_SMI_LARB1,
	MT6785_MM_SMI_MAPS,
};
struct mt6785_mm_smi_desc {
	u8 map;
	u16 offset;
};
/*
 * C177: only the stable configuration words programmed by the vendor
 * COMMON/LARB0/LARB1 initializers.  Busy/interrupt/sticky status words are
 * deliberately excluded: a second snapshot must be byte-identical before
 * any of these values can be used as a precondition for a later write.
 */
static const struct mt6785_mm_smi_desc mm_smi_descs[MT6785_MM_SMI_REGS] = {
	{ MT6785_MM_SMI_COMMON, 0x100 }, /* L1LEN */
	{ MT6785_MM_SMI_COMMON, 0x104 }, { MT6785_MM_SMI_COMMON, 0x108 },
	{ MT6785_MM_SMI_COMMON, 0x10c }, { MT6785_MM_SMI_COMMON, 0x110 },
	{ MT6785_MM_SMI_COMMON, 0x114 }, { MT6785_MM_SMI_COMMON, 0x118 },
	{ MT6785_MM_SMI_COMMON, 0x11c }, { MT6785_MM_SMI_COMMON, 0x120 },
	{ MT6785_MM_SMI_COMMON, 0x220 }, /* BUS_SEL */
	{ MT6785_MM_SMI_COMMON, 0x228 }, { MT6785_MM_SMI_COMMON, 0x22c },
	{ MT6785_MM_SMI_COMMON, 0x230 }, { MT6785_MM_SMI_COMMON, 0x234 },
	{ MT6785_MM_SMI_COMMON, 0x238 }, { MT6785_MM_SMI_COMMON, 0x23c },
	{ MT6785_MM_SMI_COMMON, 0x240 }, { MT6785_MM_SMI_COMMON, 0x244 },
	{ MT6785_MM_SMI_COMMON, 0x300 }, /* DCM */
	{ MT6785_MM_SMI_COMMON, 0x304 }, /* ELA */
	{ MT6785_MM_SMI_COMMON, 0x3c0 }, /* CLAMP_EN */
	{ MT6785_MM_SMI_COMMON, 0x444 }, /* DUMMY */
	{ MT6785_MM_SMI_LARB0, 0x024 }, /* CMD_THRT_CON */
	{ MT6785_MM_SMI_LARB0, 0x040 }, /* SW_FLAG */
	{ MT6785_MM_SMI_LARB0, 0x100 }, { MT6785_MM_SMI_LARB0, 0x104 },
	{ MT6785_MM_SMI_LARB0, 0x108 }, { MT6785_MM_SMI_LARB0, 0x10c },
	{ MT6785_MM_SMI_LARB0, 0x110 }, { MT6785_MM_SMI_LARB0, 0x114 },
	{ MT6785_MM_SMI_LARB0, 0x118 }, { MT6785_MM_SMI_LARB0, 0x11c },
	{ MT6785_MM_SMI_LARB0, 0x120 },
	{ MT6785_MM_SMI_LARB1, 0x024 }, { MT6785_MM_SMI_LARB1, 0x040 },
	{ MT6785_MM_SMI_LARB1, 0x100 }, { MT6785_MM_SMI_LARB1, 0x104 },
	{ MT6785_MM_SMI_LARB1, 0x108 }, { MT6785_MM_SMI_LARB1, 0x10c },
	{ MT6785_MM_SMI_LARB1, 0x110 }, { MT6785_MM_SMI_LARB1, 0x114 },
	{ MT6785_MM_SMI_LARB1, 0x118 }, { MT6785_MM_SMI_LARB1, 0x11c },
	{ MT6785_MM_SMI_LARB1, 0x120 }, { MT6785_MM_SMI_LARB1, 0x124 },
	{ MT6785_MM_SMI_LARB1, 0x128 }, { MT6785_MM_SMI_LARB1, 0x12c },
	{ MT6785_MM_SMI_LARB1, 0x130 }, { MT6785_MM_SMI_LARB1, 0x134 },
};
struct mt6785_mm_smi_value {
	bool read_before, read_after;
	u32 before, after;
};
struct mt6785_mm_smi_state {
	enum mt6785_mm_smi_phase phase;
	int rc;
	unsigned int reads_before, reads_after, mismatches;
	bool stable;
	struct mt6785_mm_smi_value values[MT6785_MM_SMI_REGS];
};
static struct mt6785_mm_smi_state mm_smi;
static int mm_smi_result = -EAGAIN;
#endif

module_param_named(dis_pin, dis_pin_requested, bool, 0400);
MODULE_PARM_DESC(dis_pin, "Begonia lab: take one validated inherited MM clock vote");
module_param_named(mm_hold, mm_hold_requested, bool, 0400);
MODULE_PARM_DESC(mm_hold, "Begonia lab: also request the inherited DIS SPM power-on latch (implies dis_pin)");
module_param_named(mm_bus, mm_bus_requested, bool, 0400);
MODULE_PARM_DESC(mm_bus, "Begonia lab: issue inherited MM bus release writes after pin and hold (implies both)");
#ifdef CONFIG_BEGONIA_MM_SMI_GATE
module_param_named(mm_clk, mm_clk_requested, bool, 0400);
MODULE_PARM_DESC(mm_clk, "Begonia lab: after verified bus writes take one permanent CCF reference on five inherited MM SMI gates (implies mm_bus)");
module_param_named(mm_power, mm_power_requested, bool, 0400);
MODULE_PARM_DESC(mm_power, "Begonia lab: after the inherited chain isolate the running MM island with INFRA/SMI protection only; never writes SPM power control (implies mm_clk)");
module_param_named(mm_cycle, mm_cycle_requested, bool, 0400);
MODULE_PARM_DESC(mm_cycle, "Begonia lab: additionally continue from a completely verified isolated state through the irreversible SPM MM off/on cycle (implies mm_power and all prerequisites)");
#endif

int mt6785_dis_inherit_result(void)
{
	return dis_pin_result;
}

int mt6785_mm_hold_result(void)
{
	return mm_hold_result;
}

int mt6785_mm_bus_result(void)
{
	return mm_bus_result;
}

#ifdef CONFIG_BEGONIA_MM_SMI_GATE
int mt6785_mm_clk_result(void)
{
	return mm_clk_result;
}

void mt6785_mm_clk_show(struct seq_file *m)
{
	static const char * const phases[] = {
		"idle", "checking", "enabling", "on", "error",
	};
	const char *phase = "invalid";
	unsigned int i;

	if (mm_clk.phase >= MT6785_MM_CLK_IDLE &&
	    mm_clk.phase <= MT6785_MM_CLK_ERROR)
		phase = phases[mm_clk.phase];
	seq_printf(m, "mm_clk_v1 rc=%d phase=%s attempted=%u owned=%u con0=%08x/%08x con1=%08x/%08x\n",
		   mm_clk_result, phase, mm_clk.attempted, mm_clk.owned,
		   mm_clk.con0_before, mm_clk.con0_after,
		   mm_clk.con1_before, mm_clk.con1_after);
	for (i = 0; i < MT6785_MM_CLK_GATES; i++) {
		const struct mt6785_mm_clk_gate_state *g = &mm_clk.gates[i];

		if (!g->attempted) {
			seq_printf(m, "mm_clk_gate name=%s id=%u state=not-attempted\n",
				   mm_clk_names[i], mm_clk_ids[i]);
			continue;
		}
		seq_printf(m, "mm_clk_gate name=%s id=%u before=%d rc=%d after=%d\n",
			   mm_clk_names[i], mm_clk_ids[i],
			   g->before, g->rc, g->after);
	}
}

struct dis_mm_live {
	struct clk *mm;
	void __iomem *top;
	void __iomem *spm;
	unsigned long rate;
};

static int dis_mm_live_check(void *data);

static void dis_mm_smi_dump(void __iomem **maps, bool second)
{
	unsigned int i;

	for (i = 0; i < MT6785_MM_SMI_REGS; i++) {
		struct mt6785_mm_smi_value *v = &mm_smi.values[i];
		u32 value = readl(maps[mm_smi_descs[i].map] +
				 mm_smi_descs[i].offset);

		if (second) {
			v->after = value;
			v->read_after = true;
			mm_smi.reads_after++;
		} else {
			v->before = value;
			v->read_before = true;
			mm_smi.reads_before++;
		}
	}
}

/*
 * Called with dis_lock held, only after C176 enabled and retained the five
 * real CCF references and proved the MM clock registered live.  This reads
 * stable vendor configuration words twice; it writes no SMI register and
 * does not alter the C176 result.  Success is a stable configuration
 * fingerprint, not proof of a working SMI/MMU/DMA data path.
 */
static void dis_mm_smi_snapshot(void __iomem *top, void __iomem *spm)
{
	static const char * const compat[MT6785_MM_SMI_MAPS] = {
		"mediatek,smi_common", "mediatek,smi_larb0", "mediatek,smi_larb1",
	};
	static const phys_addr_t base[MT6785_MM_SMI_MAPS] = {
		0x14019000, 0x14017000, 0x14018000,
	};
	struct dis_mm_live live = {
		.mm = dis_mm, .top = top, .spm = spm,
	};
	struct device_node *nodes[MT6785_MM_SMI_MAPS] = {};
	void __iomem *maps[MT6785_MM_SMI_MAPS] = {};
	struct resource res[MT6785_MM_SMI_MAPS];
	unsigned int i;
	int ret = -ENODEV;

	if (mm_smi.phase != MT6785_MM_SMI_IDLE) {
		mm_smi_result = -EALREADY;
		return;
	}
	mm_smi.phase = MT6785_MM_SMI_CHECKING;
	for (i = 0; i < MT6785_MM_SMI_MAPS; i++) {
		nodes[i] = of_find_compatible_node(NULL, NULL, compat[i]);
		if (!nodes[i] || !of_device_is_available(nodes[i]) ||
		    of_address_to_resource(nodes[i], 0, &res[i]) ||
		    res[i].start != base[i] ||
		    resource_type(&res[i]) != IORESOURCE_MEM ||
		    resource_size(&res[i]) != 0x1000)
			goto done;
		maps[i] = ioremap(res[i].start, resource_size(&res[i]));
		if (!maps[i])
			goto done;
	}
	live.rate = clk_get_rate(dis_mm);
	ret = dis_mm_live_check(&live);
	if (ret)
		goto done;
	mm_smi.phase = MT6785_MM_SMI_READING;
	dis_mm_smi_dump(maps, false);
	ret = dis_mm_live_check(&live);
	if (ret)
		goto done;
	dis_mm_smi_dump(maps, true);
	mm_smi.stable = true;
	for (i = 0; i < MT6785_MM_SMI_REGS; i++) {
		const struct mt6785_mm_smi_value *v = &mm_smi.values[i];

		if (!v->read_before || !v->read_after) {
			mm_smi.stable = false;
			continue;
		}
		if (v->before != v->after) {
			mm_smi.mismatches++;
			mm_smi.stable = false;
		}
	}
	ret = (mm_smi.reads_before != MT6785_MM_SMI_REGS ||
	       mm_smi.reads_after != MT6785_MM_SMI_REGS ||
	       !mm_smi.stable) ? -EIO : 0;
done:
	for (i = 0; i < MT6785_MM_SMI_MAPS; i++) {
		if (maps[i])
			iounmap(maps[i]);
		of_node_put(nodes[i]);
	}
	mm_smi.rc = ret;
	mm_smi.phase = ret ? MT6785_MM_SMI_ERROR : MT6785_MM_SMI_VERIFIED;
	mm_smi_result = ret;
	pr_info("begonia-mm-smi: rc=%d reads=%u/%u mismatches=%u stable=%d\n",
		ret, mm_smi.reads_before, mm_smi.reads_after,
		mm_smi.mismatches, mm_smi.stable);
}

int mt6785_mm_smi_result(void)
{
	return mm_smi_result;
}

void mt6785_mm_smi_show(struct seq_file *m)
{
	static const char * const phases[] = {
		"idle", "checking", "reading", "verified", "error",
	};
	static const char * const names[MT6785_MM_SMI_MAPS] = {
		"common", "larb0", "larb1",
	};
	const char *phase = "invalid";
	unsigned int i;

	if (mm_smi.phase >= MT6785_MM_SMI_IDLE &&
	    mm_smi.phase <= MT6785_MM_SMI_ERROR)
		phase = phases[mm_smi.phase];
	seq_printf(m, "mm_smi_v1 rc=%d phase=%s maps=%08x/%08x/%08x reads=%u/%u expected=%u mismatches=%u stable=%d\n",
		   mm_smi_result, phase, 0x14019000, 0x14017000, 0x14018000,
		   mm_smi.reads_before, mm_smi.reads_after,
		   MT6785_MM_SMI_REGS, mm_smi.mismatches, mm_smi.stable);
	for (i = 0; i < MT6785_MM_SMI_REGS; i++) {
		const struct mt6785_mm_smi_value *v = &mm_smi.values[i];
		unsigned int same;

		same = v->read_before && v->read_after && v->before == v->after;
		seq_printf(m, "mm_smi_reg map=%s offset=%03x before=%08x after=%08x same=%u\n",
			   names[mm_smi_descs[i].map], mm_smi_descs[i].offset,
			   v->before, v->after, same);
	}
}
#endif

void mt6785_mm_hold_show(struct seq_file *m)
{
	static const char * const names[] = {
		"idle", "requesting", "wait-ack", "verify-clock", "held", "error",
	};
	const char *name = "invalid";

	if (mm_hold.phase >= MT6785_MM_HOLD_IDLE &&
	    mm_hold.phase <= MT6785_MM_HOLD_ERROR)
		name = names[mm_hold.phase];
	seq_printf(m, "mm_hold_v1 rc=%d phase=%s before=%08x after=%08x sta=%08x/%08x\n",
		   mm_hold_result, name, mm_hold.ctl_before,
		   mm_hold.ctl_after, mm_hold.sta, mm_hold.sta2);
}

void mt6785_mm_bus_show(struct seq_file *m)
{
	static const char * const names[] = {
		"idle", "checking", "releasing", "verifying", "issued", "error",
	};
	const char *name = "invalid";

	if (mm_bus.phase >= MT6785_MM_BUS_IDLE &&
	    mm_bus.phase <= MT6785_MM_BUS_ERROR)
		name = names[mm_bus.phase];
	seq_printf(m, "mm_bus_v1 rc=%d phase=%s writes=%u\n", mm_bus_result,
		   name, mm_bus.writes);
	seq_printf(m, "mm_bus_way ctl=%08x/%08x sta=%08x/%08x\n",
		   mm_bus.way_before, mm_bus.way_after,
		   mm_bus.way_sta_before, mm_bus.way_sta_after);
	seq_printf(m, "mm_bus_clamp=%08x/%08x mm=%08x/%08x/%08x/%08x\n",
		   mm_bus.clamp_before, mm_bus.clamp_after,
		   mm_bus.mm_req_before, mm_bus.mm_ack_before,
		   mm_bus.mm_req_after, mm_bus.mm_ack_after);
	seq_printf(m, "mm_bus_axi=%08x/%08x/%08x/%08x ext=%08x/%08x/%08x/%08x\n",
		   mm_bus.axi_req_before, mm_bus.axi_ack_before,
		   mm_bus.axi_req_after, mm_bus.axi_ack_after,
		   mm_bus.ext_req_before, mm_bus.ext_ack_before,
		   mm_bus.ext_req_after, mm_bus.ext_ack_after);
}

#ifdef CONFIG_BEGONIA_MM_SMI_GATE
int mt6785_mm_power_result(void)
{
	return mm_power_result;
}

void mt6785_mm_power_show(struct seq_file *m)
{
	seq_printf(m, "mm_power_v1 rc=%d phase=%s writes=%u asserted=%08x released=%08x\n",
		   mm_power_result, mt6785_mm_power_phase_name(mm_power.phase),
		   mm_power.writes, mm_power.asserted, mm_power.released);
	seq_printf(m, "mm_power_ctl before=%08x off=%08x on=%08x sta=%08x/%08x/%08x/%08x\n",
		   mm_power.ctl_before, mm_power.ctl_off, mm_power.ctl_on,
		   mm_power.sta_before, mm_power.sta_off, mm_power.sta_on,
		   mm_power.sta2_on);
	seq_printf(m, "mm_power_bus way=%08x/%08x/%08x clamp=%08x/%08x ack=%08x axi=%08x ext=%08x\n",
		   mm_power.way_before, mm_power.way_off, mm_power.way_on,
		   mm_power.clamp_off, mm_power.clamp_on, mm_power.mm_ack_before,
		   mm_power.axi_req_off, mm_power.ext_req_off);
	seq_printf(m, "mm_power_raw req=%08x ack=%08x clamp=%08x ext=%08x/%08x axi=%08x/%08x si0=%08x/%08x si2=%08x/%08x fail=%08x\n",
		   mm_power.mm_req_after, mm_power.mm_ack_after,
		   mm_power.clamp_after, mm_power.ext_req_after,
		   mm_power.ext_ack_after, mm_power.axi_req_after,
		   mm_power.axi_ack_after, mm_power.si0_cfg_after,
		   mm_power.si0_sta_after, mm_power.si2_cfg_after,
		   mm_power.si2_sta_after, mm_power.isolate_fail);
}
#endif

static int dis_mm_live_check(void *data)
{
	struct dis_mm_live *live = data;

	return dis_inherited_live(live->mm, live->top, live->spm, live->rate);
}

static int dis_mm_hold_inherited(struct device_node *topckgen,
				 struct device_node *scpsys)
{
	struct dis_mm_live live;
	struct resource t, s;
	void __iomem *top, *spm;
	int ret = -ENOMEM;

	if (!topckgen || !scpsys || !of_device_is_available(topckgen) ||
	    !of_device_is_available(scpsys) ||
	    (!of_device_is_compatible(topckgen, "mediatek,topckgen") &&
	     !of_device_is_compatible(topckgen, "mediatek,mt6785-topckgen")) ||
	    !of_device_is_compatible(scpsys, "mediatek,scpsys") ||
	    of_address_to_resource(topckgen, 0, &t) || t.start != 0x10000000 ||
	    resource_type(&t) != IORESOURCE_MEM || resource_size(&t) != 0x1000 ||
	    of_address_to_resource(scpsys, 1, &s) || s.start != 0x10006000 ||
	    resource_type(&s) != IORESOURCE_MEM || resource_size(&s) != 0x1000)
		return -EINVAL;
	top = ioremap(t.start, resource_size(&t));
	if (!top)
		return -ENOMEM;
	spm = ioremap(s.start, resource_size(&s));
	if (!spm)
		goto out_top;
	mutex_lock(&dis_lock);
	if (!dis_mm || dis_error) {
		ret = -EAGAIN;
	} else {
		live.mm = dis_mm;
		live.top = top;
		live.spm = spm;
		live.rate = clk_get_rate(dis_mm);
		ret = mt6785_mm_hold_inherited(&mm_hold, spm,
					       dis_mm_live_check, &live);
	}
	mutex_unlock(&dis_lock);
	iounmap(spm);
out_top:
	iounmap(top);
	return ret;
}

static void __iomem *dis_map_scp_page(struct device_node *scpsys, int index,
				      resource_size_t start)
{
	struct resource r;

	if (of_address_to_resource(scpsys, index, &r) || r.start != start ||
	    resource_type(&r) != IORESOURCE_MEM || resource_size(&r) != 0x1000)
		return ERR_PTR(-EINVAL);
	return ioremap(start, 0x1000) ?: ERR_PTR(-ENOMEM);
}

static int dis_mm_bus_release(struct device_node *topckgen,
			      struct device_node *scpsys)
{
	struct resource t;
	struct dis_mm_live live;
	void __iomem *top, *spm, *cfg, *status, *smi;
	int ret;

	if (!topckgen || !scpsys || !of_device_is_available(topckgen) ||
	    !of_device_is_available(scpsys) ||
	    (!of_device_is_compatible(topckgen, "mediatek,topckgen") &&
	     !of_device_is_compatible(topckgen, "mediatek,mt6785-topckgen")) ||
	    !of_device_is_compatible(scpsys, "mediatek,scpsys") ||
	    of_address_to_resource(topckgen, 0, &t) || t.start != 0x10000000 ||
	    resource_type(&t) != IORESOURCE_MEM || resource_size(&t) != 0x1000)
		return -EINVAL;
	top = ioremap(t.start, resource_size(&t));
	if (!top)
		return -ENOMEM;
	spm = dis_map_scp_page(scpsys, 1, 0x10006000);
	cfg = dis_map_scp_page(scpsys, 0, 0x10001000);
	status = dis_map_scp_page(scpsys, 2, 0x1020e000);
	smi = dis_map_scp_page(scpsys, 4, 0x14019000);
	if (IS_ERR(spm) || IS_ERR(cfg) || IS_ERR(status) || IS_ERR(smi)) {
		ret = IS_ERR(spm) ? PTR_ERR(spm) : IS_ERR(cfg) ? PTR_ERR(cfg) :
		      IS_ERR(status) ? PTR_ERR(status) : PTR_ERR(smi);
	} else {
		mutex_lock(&dis_lock);
		if (!dis_mm || dis_error || mm_hold.phase != MT6785_MM_HOLD_HELD ||
		    mm_hold.error) {
			ret = -EAGAIN;
		} else {
			live.mm = dis_mm;
			live.top = top;
			live.spm = spm;
			live.rate = clk_get_rate(dis_mm);
			ret = mt6785_mm_bus_release_inherited(&mm_bus, cfg, status,
							      smi, dis_mm_live_check,
							      &live);
		}
		mutex_unlock(&dis_lock);
	}
	if (!IS_ERR(smi))
		iounmap(smi);
	if (!IS_ERR(status))
		iounmap(status);
	if (!IS_ERR(cfg))
		iounmap(cfg);
	if (!IS_ERR(spm))
		iounmap(spm);
	iounmap(top);
	return ret;
}

#ifdef CONFIG_BEGONIA_MM_SMI_GATE
/*
 * C176: vendor enable_mm_clk() clears MM_CG_CLR0 bits 0..9 after the cold
 * protection release. Only the first five inherited gates are owned here,
 * through their real CCF hardware descriptor, not by a blind register write.
 * The wider native-display option also rewrites SMI driver behaviour; this
 * opt-in path deliberately enables only the narrow active-low gate ops.
 */
static int dis_mm_clk_inherit(struct device_node *topckgen,
			      struct device_node *scpsys)
{
	const u32 inherited_gates = GENMASK(4, 0);
	struct of_phandle_args args = { .args_count = 1 };
	struct device_node *mmsys = NULL;
	struct dis_mm_live live;
	struct resource t, s, r;
	struct clk *clks[MT6785_MM_CLK_GATES] = {};
	void __iomem *top = NULL, *spm = NULL, *cfg = NULL;
	int ret = -ENOMEM;
	unsigned int i;

	if (mm_clk.phase != MT6785_MM_CLK_IDLE || mm_clk.error)
		return -EALREADY;
	mm_clk.phase = MT6785_MM_CLK_CHECKING;
	if (!topckgen || !scpsys || !of_device_is_available(topckgen) ||
	    !of_device_is_available(scpsys) ||
	    (!of_device_is_compatible(topckgen, "mediatek,topckgen") &&
	     !of_device_is_compatible(topckgen, "mediatek,mt6785-topckgen")) ||
	    !of_device_is_compatible(scpsys, "mediatek,scpsys") ||
	    of_address_to_resource(topckgen, 0, &t) ||
	    t.start != 0x10000000 || resource_type(&t) != IORESOURCE_MEM ||
	    resource_size(&t) != 0x1000 ||
	    of_address_to_resource(scpsys, 1, &s) ||
	    s.start != 0x10006000 || resource_type(&s) != IORESOURCE_MEM ||
	    resource_size(&s) != 0x1000) {
		ret = -EINVAL;
		goto done;
	}
	mmsys = of_find_compatible_node(NULL, NULL,
					"mediatek,mt6785-mmsys_config");
	if (!mmsys)
		mmsys = of_find_compatible_node(NULL, NULL,
						"mediatek,mmsys_config");
	if (!mmsys || !of_device_is_available(mmsys) ||
	    of_address_to_resource(mmsys, 0, &r) ||
	    r.start != 0x14000000 || resource_type(&r) != IORESOURCE_MEM ||
	    resource_size(&r) != 0x1000) {
		ret = -ENODEV;
		goto done;
	}
	top = ioremap(t.start, resource_size(&t));
	spm = ioremap(s.start, resource_size(&s));
	cfg = ioremap(r.start, resource_size(&r));
	if (!top || !spm || !cfg)
		goto done;

	mutex_lock(&dis_lock);
	if (!dis_mm || dis_error ||
	    mm_hold.phase != MT6785_MM_HOLD_HELD || mm_hold.error ||
	    mm_bus.phase != MT6785_MM_BUS_ISSUED || mm_bus.error) {
		ret = -EAGAIN;
		goto unlock;
	}
	live.mm = dis_mm;
	live.top = top;
	live.spm = spm;
	live.rate = clk_get_rate(dis_mm);
	ret = dis_mm_live_check(&live);
	if (ret)
		goto unlock;

	mm_clk.con0_before = readl(cfg + 0x100);
	mm_clk.con1_before = readl(cfg + 0x110);
	mm_clk.con0_after = mm_clk.con0_before;
	mm_clk.con1_after = mm_clk.con1_before;
	args.np = mmsys;
	for (i = 0; i < MT6785_MM_CLK_GATES; i++) {
		args.args[0] = mm_clk_ids[i];
		clks[i] = of_clk_get_from_provider(&args);
		if (IS_ERR_OR_NULL(clks[i])) {
			ret = IS_ERR(clks[i]) ? PTR_ERR(clks[i]) : -ENODEV;
			goto unlock;
		}
	}

	mm_clk.phase = MT6785_MM_CLK_ENABLING;
	for (i = 0; i < MT6785_MM_CLK_GATES; i++) {
		struct mt6785_mm_clk_gate_state *g = &mm_clk.gates[i];

		g->attempted = true;
		g->before = __clk_is_enabled(clks[i]);
		mm_clk.attempted++;
		/* One irreversible attempt. Never unprepare or retry on error. */
		g->rc = clk_prepare_enable(clks[i]);
		g->after = __clk_is_enabled(clks[i]);
		if (g->rc) {
			ret = g->rc;
			break;
		}
		mm_clk.owned++;
	}
	mm_clk.con0_after = readl(cfg + 0x100);
	mm_clk.con1_after = readl(cfg + 0x110);
	if (!ret)
		ret = dis_mm_live_check(&live);
	for (i = 0; !ret && i < MT6785_MM_CLK_GATES; i++) {
		if (!mm_clk.gates[i].after)
			ret = -EIO;
	}
	if (!ret && (mm_clk.con0_after & inherited_gates))
		ret = -EIO;
	if (!ret && ((mm_clk.con0_before ^ mm_clk.con0_after) &
		     ~inherited_gates))
		ret = -EIO;
	if (!ret && mm_clk.con1_before != mm_clk.con1_after)
		ret = -EIO;
	if (!ret)
		dis_mm_smi_snapshot(top, spm);

unlock:
	mutex_unlock(&dis_lock);
done:
	/* A failed attempt owns no reference; hardware state is reported,
	 * never rolled back. Successfully enabled gates retain their votes.
	 */
	for (i = mm_clk.owned; i < MT6785_MM_CLK_GATES; i++)
		if (!IS_ERR_OR_NULL(clks[i]))
			clk_put(clks[i]);
	if (cfg)
		iounmap(cfg);
	if (spm)
		iounmap(spm);
	if (top)
		iounmap(top);
	of_node_put(mmsys);
	mm_clk.error = ret;
	mm_clk.phase = ret ? MT6785_MM_CLK_ERROR : MT6785_MM_CLK_ON;
	pr_info("begonia-mm-clk: rc=%d attempted=%u owned=%u con0=%08x/%08x con1=%08x/%08x\n",
		ret, mm_clk.attempted, mm_clk.owned, mm_clk.con0_before,
		mm_clk.con0_after, mm_clk.con1_before, mm_clk.con1_after);
	return ret;
}

/*
 * Exercise the vendor DIS protection (and, only with mm_cycle, the SPM
 * off/on sequence) after every inherited owner check and SMI gate reference
 * above succeeded. There is no retry and no release of the pinned clocks.
 * A late failure stays latched in mm_power for the authenticated diagnostic;
 * it is never "rolled back" or reported as on.
 */
static int dis_mm_power_cycle(struct device_node *topckgen,
			      struct device_node *scpsys)
{
	struct resource t;
	struct dis_mm_live live;
	void __iomem *top, *spm, *cfg, *status, *smi;
	int ret;

	if (!topckgen || !scpsys || !of_device_is_available(topckgen) ||
	    !of_device_is_available(scpsys) ||
	    (!of_device_is_compatible(topckgen, "mediatek,topckgen") &&
	     !of_device_is_compatible(topckgen, "mediatek,mt6785-topckgen")) ||
	    !of_device_is_compatible(scpsys, "mediatek,scpsys") ||
	    of_address_to_resource(topckgen, 0, &t) || t.start != 0x10000000 ||
	    resource_type(&t) != IORESOURCE_MEM ||
	    resource_size(&t) != 0x1000)
		return -EINVAL;
	top = ioremap(t.start, resource_size(&t));
	if (!top)
		return -ENOMEM;
	spm = dis_map_scp_page(scpsys, 1, 0x10006000);
	cfg = dis_map_scp_page(scpsys, 0, 0x10001000);
	status = dis_map_scp_page(scpsys, 2, 0x1020e000);
	smi = dis_map_scp_page(scpsys, 4, 0x14019000);
	if (IS_ERR(spm) || IS_ERR(cfg) || IS_ERR(status) || IS_ERR(smi)) {
		ret = IS_ERR(spm) ? PTR_ERR(spm) : IS_ERR(cfg) ? PTR_ERR(cfg) :
		      IS_ERR(status) ? PTR_ERR(status) : PTR_ERR(smi);
	} else {
		mutex_lock(&dis_lock);
		if (!dis_mm || dis_error ||
		    mm_hold.phase != MT6785_MM_HOLD_HELD || mm_hold.error ||
		    mm_bus.phase != MT6785_MM_BUS_ISSUED || mm_bus.error ||
		    mm_clk.phase != MT6785_MM_CLK_ON || mm_clk.error ||
		    mm_clk.owned != MT6785_MM_CLK_GATES ||
		    mm_power.phase != MT6785_MM_POWER_IDLE) {
			ret = -EAGAIN;
		} else {
			live.mm = dis_mm;
			live.top = top;
			live.spm = spm;
			live.rate = clk_get_rate(dis_mm);
			ret = dis_mm_live_check(&live);
			if (!ret) {
				if (mm_cycle_requested)
					ret = mt6785_mm_power_cycle(&mm_power, spm,
								    cfg, status, smi);
				else
					ret = mt6785_mm_power_isolate(&mm_power,
								      spm, cfg,
								      status, smi);
			}
			if (!ret)
				ret = dis_mm_live_check(&live);
		}
		mutex_unlock(&dis_lock);
	}
	if (!IS_ERR(smi))
		iounmap(smi);
	if (!IS_ERR(status))
		iounmap(status);
	if (!IS_ERR(cfg))
		iounmap(cfg);
	if (!IS_ERR(spm))
		iounmap(spm);
	iounmap(top);
	return ret;
}
#endif

static int __init dis_inherit_pin_init(void)
{
	struct device_node *top = NULL, *scp = NULL;
	int ret, hold_ret = -EAGAIN, bus_ret = -EAGAIN;
#ifdef CONFIG_BEGONIA_MM_SMI_GATE
	int clk_ret = -EAGAIN;
	int power_ret = -EAGAIN;
	struct mt6785_mm_requests requests = {
		.dis_pin = dis_pin_requested,
		.mm_hold = mm_hold_requested,
		.mm_bus = mm_bus_requested,
		.mm_clk = mm_clk_requested,
		.mm_power = mm_power_requested,
		.mm_cycle = mm_cycle_requested,
	};

	mt6785_mm_requests_resolve(&requests);
	dis_pin_requested = requests.dis_pin;
	mm_hold_requested = requests.mm_hold;
	mm_bus_requested = requests.mm_bus;
	mm_clk_requested = requests.mm_clk;
	mm_power_requested = requests.mm_power;
#endif

	if (!dis_pin_requested && !mm_hold_requested && !mm_bus_requested
#ifdef CONFIG_BEGONIA_MM_SMI_GATE
	    && !mm_clk_requested
#endif
	    )
		return 0;
	top = of_find_compatible_node(NULL, NULL, "mediatek,mt6785-topckgen");
	if (!top)
		top = of_find_compatible_node(NULL, NULL, "mediatek,topckgen");
	scp = of_find_compatible_node(NULL, NULL, "mediatek,scpsys");
	if (!top || !scp)
		ret = -ENODEV;
	else
		ret = mt6785_dis_pin_inherited_clock(top, scp);
	if (!ret && mm_hold_requested)
		hold_ret = dis_mm_hold_inherited(top, scp);
	else if (mm_hold_requested)
		hold_ret = ret;
	if (mm_bus_requested) {
		if (!ret && !hold_ret)
			bus_ret = dis_mm_bus_release(top, scp);
		else
			bus_ret = ret ?: hold_ret;
	}
#ifdef CONFIG_BEGONIA_MM_SMI_GATE
	if (mm_clk_requested) {
		if (!ret && !hold_ret && !bus_ret)
			clk_ret = dis_mm_clk_inherit(top, scp);
		else
			clk_ret = ret ?: hold_ret ?: bus_ret;
		mm_clk_result = clk_ret;
	}
	if (mm_power_requested) {
		if (!ret && !hold_ret && !bus_ret && !clk_ret)
			power_ret = dis_mm_power_cycle(top, scp);
		else
			power_ret = ret ?: hold_ret ?: bus_ret ?: clk_ret;
		mm_power_result = power_ret;
	}
#endif
	of_node_put(scp);
	of_node_put(top);
	dis_pin_result = ret;
	mm_hold_result = hold_ret;
	mm_bus_result = bus_ret;
	pr_info("begonia-dis-inherit: pin_requested=%d rc=%d hold_requested=%d hold_rc=%d hold_before=%08x hold_after=%08x\n",
		dis_pin_requested, ret, mm_hold_requested, hold_ret,
		mm_hold.ctl_before, mm_hold.ctl_after);
	pr_info("begonia-mm-bus: requested=%d rc=%d writes=%u way=%08x/%08x sta=%08x/%08x clamp=%08x/%08x\n",
		mm_bus_requested, bus_ret, mm_bus.writes, mm_bus.way_before,
		mm_bus.way_after, mm_bus.way_sta_before, mm_bus.way_sta_after,
		mm_bus.clamp_before, mm_bus.clamp_after);
	pr_info("begonia-mm-bus: axi=%08x/%08x/%08x/%08x ext=%08x/%08x/%08x/%08x mm=%08x/%08x/%08x/%08x\n",
		mm_bus.axi_req_before, mm_bus.axi_ack_before,
		mm_bus.axi_req_after, mm_bus.axi_ack_after,
		mm_bus.ext_req_before, mm_bus.ext_ack_before,
		mm_bus.ext_req_after, mm_bus.ext_ack_after,
		mm_bus.mm_req_before, mm_bus.mm_ack_before,
		mm_bus.mm_req_after, mm_bus.mm_ack_after);
#ifdef CONFIG_BEGONIA_MM_SMI_GATE
	pr_info("begonia-mm-smi-result: rc=%d phase=%d reads=%u/%u stable=%d\n",
		mm_smi_result, mm_smi.phase, mm_smi.reads_before,
		mm_smi.reads_after, mm_smi.stable);
	if (mm_clk_requested && clk_ret)
		pr_info("begonia-mm-clk: inherited chain not eligible rc=%d phase=%d\n",
			clk_ret, mm_clk.phase);
	if (mm_power_requested)
		pr_info("begonia-mm-power: requested=1 cycle=%d rc=%d phase=%s writes=%u asserted=%08x released=%08x\n",
			mm_cycle_requested, power_ret,
			mt6785_mm_power_phase_name(mm_power.phase),
			mm_power.writes, mm_power.asserted,
			mm_power.released);
	if (mm_power_requested)
		pr_info("begonia-mm-power-raw: req=%08x ack=%08x clamp=%08x ext=%08x/%08x axi=%08x/%08x si0=%08x/%08x si2=%08x/%08x fail=%08x\n",
			mm_power.mm_req_after, mm_power.mm_ack_after,
			mm_power.clamp_after, mm_power.ext_req_after,
			mm_power.ext_ack_after, mm_power.axi_req_after,
			mm_power.axi_ack_after, mm_power.si0_cfg_after,
			mm_power.si0_sta_after, mm_power.si2_cfg_after,
			mm_power.si2_sta_after, mm_power.isolate_fail);
#endif
	return 0;
}
late_initcall(dis_inherit_pin_init);
#endif

static int dis_start(const struct mt6785_dis_owner *o)
{
	struct of_phandle_args args = {
		.np = o->topckgen, .args_count = 1, .args = { TOP_MUX_MM },
	};
	struct clk *mm;
	int ret;

	lockdep_assert_held(&dis_lock);
	if (dis_mm)
		return dis_error ?: -EALREADY;
	if (!mt6785_dis_isolated(o->cfg) ||
	    ((readl(o->spm + 0x160) | readl(o->spm + 0x164)) & BIT(3)))
		return -EBUSY;
	mm = of_clk_get_from_provider(&args);
	if (IS_ERR(mm))
		return PTR_ERR(mm);
	ret = clk_prepare_enable(mm);
	if (ret)
		goto put;
	ret = dis_clock_live(mm, o->top);
	if (ret)
		goto disable;
	ret = o->claim(o);
	if (ret)
		goto disable;

	/* Irreversible boundary. Pin even on timeout or provider failure. */
	dis_mm = mm;
	ret = dis_clock_live(mm, o->top);
	if (!ret)
		ret = mt6785_dis_cold_start(&dis_tx, o->spm, o->cfg, o->status, o->common);
	if (!ret)
		ret = dis_clock_live(mm, o->top);
	if (!ret)
		ret = pm_genpd_init(&dis_domain, NULL, false);
	if (!ret)
		ret = of_genpd_add_provider_simple(o->domain, &dis_domain);
	dis_error = ret;
	return ret;

disable:
	clk_disable_unprepare(mm);
put:
	clk_put(mm);
	return ret;
}

int mt6785_dis_register(const struct mt6785_dis_owner *o)
{
	struct resource res;
	u32 cells;
	int ret;

	if (!o || !o->claim || !o->common || !o->common->check_path ||
	    !o->common->base || !o->top || !o->spm || !o->cfg || !o->status ||
	    !o->domain || !o->topckgen ||
	    !of_device_is_available(o->domain) || !of_device_is_available(o->topckgen) ||
	    !of_device_is_compatible(o->domain, "xiaomi,begonia-dis-cold") ||
	    of_property_count_u32_elems(o->domain, "#power-domain-cells") != 1 ||
	    of_property_read_u32(o->domain, "#power-domain-cells", &cells) || cells ||
	    (!of_device_is_compatible(o->topckgen, "mediatek,topckgen") &&
	     !of_device_is_compatible(o->topckgen, "mediatek,mt6785-topckgen")) ||
	    of_address_to_resource(o->topckgen, 0, &res) || res.start != 0x10000000 ||
	    resource_size(&res) != 0x1000)
		return -EINVAL;
	mutex_lock(&dis_lock);
	ret = dis_start(o);
	mutex_unlock(&dis_lock);
	return ret;
}
