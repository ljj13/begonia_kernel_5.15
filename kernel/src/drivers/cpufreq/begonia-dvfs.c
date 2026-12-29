// SPDX-License-Identifier: GPL-2.0-only
/* MT6785 offline CPUFreq profile. No firmware DVFS ownership takeover. */
#include <linux/clk.h>
#include <linux/cpu.h>
#include <linux/cpufreq.h>
#include <linux/delay.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/regulator/consumer.h>
#include <asm/unaligned.h>
#include "begonia-opp.h"
#include "begonia-dvfs.h"

struct b43_cluster {
	struct clk *mux, *pll, *bridge;
	struct regulator *rail[2];
	struct b43_io io;
	struct cpufreq_frequency_table table[17];
	int bridge_uv, floor_uv;
	int vote[2];
	unsigned long bridge_hz;
	bool fault;
};

struct b43 {
	struct b43_cluster cl[2];
	struct clk *cci;
	unsigned long cci_hz;
	struct mutex lock;
};

static int b43_read(void *ctx, bool ram)
{
	struct b43_cluster *c = ctx;

	return regulator_get_voltage(c->rail[ram]);
}

static int b43_write(void *ctx, bool ram, int uv)
{
	struct b43_cluster *c = ctx;
	int rc;

	/* A failed selector write may have reached the PMIC but not updated
	 * the regulator core vote. Replay even an identical rollback request.
	 */
	if (c->vote[ram] == uv)
		rc = regulator_sync_voltage(c->rail[ram]);
	else
		rc = regulator_set_voltage(c->rail[ram], uv, uv);
	if (!rc)
		c->vote[ram] = uv;

	/* MT6359 regulator core handles ramp; allow additional settling. */
	usleep_range(100, 150);
	return rc;
}

static int b43_commit_rails(struct b43_cluster *c, int v, int s)
{
	int i, rc;

	rc = b43_track(&c->io, v, s);
	if (rc)
		return rc;
	/* Claim both constraints even on initial handoff or a no-op step. */
	for (i = 0; i < 2; i++) {
		int uv = i ? s : v;

		if (c->vote[i] == uv)
			continue;
		rc = b43_write(c, i, uv);
		if (rc)
			return rc;
		if (b43_read(c, false) != v || b43_read(c, true) != s)
			return -EIO;
	}
	return 0;
}

static int b43_required(struct b43_cluster *c, unsigned long hz)
{
	struct cpufreq_frequency_table *e;
	int uv = 0;

	cpufreq_for_each_entry(e, c->table) {
		if (e->frequency * 1000UL < hz)
			break;
		uv = e->driver_data;
	}
	return uv;
}

static int b43_parent(struct b43_cluster *c, struct clk *parent, unsigned long expected)
{
	int rc;

	if (clk_get_rate(parent) != expected)
		return -EIO;
	rc = clk_set_parent(c->mux, parent);

	if (rc)
		return rc;
	return clk_is_match(clk_get_parent(c->mux), parent) &&
	       clk_get_rate(c->mux) == expected && clk_get_rate(parent) == expected ? 0 : -EIO;
}

static bool b43_exact(struct clk *clk, unsigned long hz)
{
	long rounded = clk_round_rate(clk, hz);

	return rounded > 0 && (unsigned long)rounded == hz;
}

/* A clock provider may sleep, and a coupled rail can change between
 * votes. Recheck the state at every irreversible handoff, including
 * rollback. On drift do not attempt to lower voltage or retune a live PLL.
 */
static bool b43_path_ok(struct b43 *d, struct b43_cluster *c,
			struct clk *parent, unsigned long hz)
{
	return clk_get_rate(d->cci) == d->cci_hz &&
	       clk_get_rate(c->bridge) == c->bridge_hz &&
	       clk_is_match(clk_get_parent(c->mux), parent) &&
	       clk_get_rate(c->mux) == hz && clk_get_rate(parent) == hz;
}

static bool b43_checkpoint(struct b43 *d, struct b43_cluster *c,
			   struct clk *parent, unsigned long hz, int v, int s)
{
	return regulator_is_enabled(c->rail[0]) > 0 &&
	       regulator_is_enabled(c->rail[1]) > 0 &&
	       b43_read(c, false) == v && b43_read(c, true) == s &&
	       b43_path_ok(d, c, parent, hz);
}

static int b43_target(struct cpufreq_policy *policy, unsigned int index)
{
	struct b43 *d = cpufreq_get_driver_data();
	struct b43_cluster *c = policy->driver_data;
	unsigned long hz = c->table[index].frequency * 1000UL, old;
	int uv = c->table[index].driver_data, v, s, peak, head, rc = -EIO;

	mutex_lock(&d->lock);
	old = clk_get_rate(c->mux);
	v = b43_read(c, false);
	s = b43_read(c, true);
	if (c->fault || clk_get_rate(d->cci) != d->cci_hz || !old ||
	    !clk_is_match(clk_get_parent(c->mux), c->pll) || clk_get_rate(c->pll) != old ||
	    !b43_valid(v, s) || !b43_required(c, old) || v < b43_required(c, old) ||
	    v < c->floor_uv || !b43_exact(c->pll, hz) ||
	    regulator_is_enabled(c->rail[0]) <= 0 || regulator_is_enabled(c->rail[1]) <= 0 ||
	    clk_get_rate(c->bridge) != c->bridge_hz)
		goto out;
	peak = max(max(v, uv), c->bridge_uv);
	head = max(850000, peak + 100000);
	rc = b43_commit_rails(c, peak, head);
	if (rc)
		goto restore_rails;
	if (!b43_checkpoint(d, c, c->pll, old, peak, head))
		goto fault;
	rc = b43_parent(c, c->bridge, c->bridge_hz);
	if (rc)
		goto restore_clock;
	if (!b43_checkpoint(d, c, c->bridge, c->bridge_hz, peak, head))
		goto fault;
	rc = clk_set_rate(c->pll, hz);
	if (!b43_checkpoint(d, c, c->bridge, c->bridge_hz, peak, head))
		goto fault;
	if (!rc && clk_get_rate(c->pll) != hz)
		rc = -EIO;
	if (!rc)
		rc = b43_parent(c, c->pll, hz);
	if (rc)
		goto restore_clock;
	if (!b43_checkpoint(d, c, c->pll, hz, peak, head))
		goto fault;
	rc = b43_commit_rails(c, uv, max(850000, uv + 100000));
	if (!rc) {
		if (!b43_checkpoint(d, c, c->pll, hz, uv, max(850000, uv + 100000)))
			goto fault;
		goto out;
	}
	if (!b43_path_ok(d, c, c->pll, hz))
		goto fault;
	/* Never return to the previous PLL without re-establishing headroom. */
	if (b43_commit_rails(c, peak, max(850000, peak + 100000)))
		goto fault;
restore_clock:
	if (clk_get_rate(d->cci) != d->cci_hz ||
	    regulator_is_enabled(c->rail[0]) <= 0 || regulator_is_enabled(c->rail[1]) <= 0 ||
	    b43_read(c, false) != peak || b43_read(c, true) != head ||
	    b43_parent(c, c->bridge, c->bridge_hz) ||
	    !b43_checkpoint(d, c, c->bridge, c->bridge_hz, peak, head) ||
	    clk_set_rate(c->pll, old) ||
	    !b43_checkpoint(d, c, c->bridge, c->bridge_hz, peak, head) ||
	    b43_parent(c, c->pll, old))
		goto fault;
restore_rails:
	if (b43_path_ok(d, c, c->pll, old) && !b43_commit_rails(c, v, s) &&
	    b43_checkpoint(d, c, c->pll, old, v, s))
		goto out;
fault:
	c->fault = true;
	pr_err("begonia-dvfs: cpu%u rollback uncertain, transitions disabled\n", policy->cpu);
	rc = -EIO;
out:
	mutex_unlock(&d->lock);
	return rc;
}

static int b43_policy(struct cpufreq_policy *p)
{
	struct b43 *d = cpufreq_get_driver_data();
	struct b43_cluster *c = &d->cl[p->cpu >= 6];
	int cpu;

	cpumask_clear(p->cpus);
	for_each_possible_cpu(cpu)
		if ((cpu >= 6) == (p->cpu >= 6))
			cpumask_set_cpu(cpu, p->cpus);
	p->driver_data = c;
	p->clk = c->mux;
	p->freq_table = c->table;
	p->cpuinfo.transition_latency = 3000000;
	return 0;
}

static struct cpufreq_driver b43_driver = {
	.name = "begonia-lab",
	.flags = CPUFREQ_HAVE_GOVERNOR_PER_POLICY | CPUFREQ_IS_COOLING_DEV,
	.init = b43_policy, .verify = cpufreq_generic_frequency_table_verify,
	.get = cpufreq_generic_get, .target_index = b43_target,
};

static void b43_disable(void *clk)
{
	clk_disable_unprepare(clk);
}

static void b43_unlock(void *clk)
{
	clk_rate_exclusive_put(clk);
}

/* Four independent consumer votes. Handle addresses do not identify
 * providers, and a cross-cluster alias defeats the transition ordering.
 * Qualify the whole set before acquiring any clock votes.
 */
static int b43_get_rails(struct device *dev, struct b43 *d)
{
	static const char * const names[] = {
		"vproc2", "vsram-proc2", "vproc1", "vsram-proc1",
	};
	struct regulator *reg;
	unsigned int i, j;
	int ret;

	for (i = 0; i < ARRAY_SIZE(names); i++) {
		reg = devm_regulator_get_optional(dev, names[i]);
		if (IS_ERR(reg))
			return PTR_ERR(reg);
		for (j = 0; j < i; j++)
			if (regulator_is_equal(reg, d->cl[j / 2].rail[j % 2]))
				return -EINVAL;
		ret = regulator_is_enabled(reg);
		if (ret <= 0)
			return ret ? ret : -ENODEV;
		d->cl[i / 2].rail[i % 2] = reg;
	}
	return 0;
}

static int b43_init_cluster(struct device *dev, struct b43_cluster *c, int cl, int level)
{
	const struct begonia_opp *op = begonia_opps[level][cl];
	unsigned long old;
	int i, n = 0, rc, v, s;

	c->mux = devm_clk_get(dev, cl ? "big" : "little");
	if (IS_ERR(c->mux))
		return PTR_ERR(c->mux);
	c->pll = devm_clk_get(dev, cl ? "armpll-l" : "armpll-ll");
	if (IS_ERR(c->pll))
		return PTR_ERR(c->pll);
	c->bridge = devm_clk_get(dev, cl ? "bridge-l" : "bridge-ll");
	if (IS_ERR(c->bridge))
		return PTR_ERR(c->bridge);
	if (!clk_is_match(clk_get_parent(c->mux), c->pll) ||
	    clk_is_match(c->bridge, c->pll) || clk_is_match(c->bridge, c->mux))
		return -EINVAL;
	c->io = (struct b43_io){ c, b43_read, b43_write };
	for (i = 0; i < 16; i++) {
		v = max_t(int, op[i].uv, c->floor_uv);
		s = max(850000, v + 100000);
		if (!b43_valid(v, s) || !b43_exact(c->pll, op[i].khz * 1000UL))
			continue;
		rc = regulator_is_supported_voltage(c->rail[0], v, v);
		if (rc > 0)
			rc = regulator_is_supported_voltage(c->rail[1], s, s);
		if (rc < 0)
			return rc;
		if (!rc)
			continue;
		c->table[n].frequency = op[i].khz;
		c->table[n++].driver_data = v;
	}
	c->table[n].frequency = CPUFREQ_TABLE_END;
	old = clk_get_rate(c->mux);
	v = b43_read(c, false);
	s = b43_read(c, true);
	if (v < 0 || s < 0)
		return v < 0 ? v : s;
	if (n < 2 || !old || !b43_valid(v, s) || !b43_required(c, old) ||
	    v < b43_required(c, old) || old != clk_get_rate(c->pll))
		return -ERANGE;
	rc = clk_prepare_enable(c->bridge);
	if (rc)
		return rc;
	rc = devm_add_action_or_reset(dev, b43_disable, c->bridge);
	if (rc)
		return rc;
	/* Keep the intermediate source stable for the entire switch,
	 * including a rollback. Release exclusivity before dropping enable.
	 */
	rc = clk_rate_exclusive_get(c->bridge);
	if (rc)
		return rc;
	rc = devm_add_action_or_reset(dev, b43_unlock, c->bridge);
	if (rc)
		return rc;
	c->bridge_hz = clk_get_rate(c->bridge);
	if (!c->bridge_hz)
		return -ERANGE;
	c->bridge_uv = b43_required(c, c->bridge_hz);
	return c->bridge_uv ? 0 : -ERANGE;
}

static int b43_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct b43 *d;
	const u8 *tag;
	int level, len = 0, rc, i;
	u32 floor, rate, state, change;
	struct device_node *np;

	if (!of_machine_is_compatible("mediatek,MT6785") ||
	    b43_driver.driver_data || num_possible_cpus() != 8 ||
	    !of_property_read_bool(dev->of_node, "xiaomi,exclusive-dvfs-handoff") ||
	    of_property_read_u32(dev->of_node, "xiaomi,cci-fixed-hz", &rate) || !rate ||
	    of_property_read_u32(dev->of_node, "xiaomi,cci-min-microvolt", &floor) ||
	    floor < 600000 || floor > 1018750 || floor % 6250)
		return -EINVAL;
	np = of_find_compatible_node(NULL, NULL, "mediatek,mt6785-dvfsp");
	if (!np)
		return -ENODEV;
	rc = of_device_is_available(np) ? of_property_read_u32(np, "state", &state) : -ENODEV;
	if (!rc)
		rc = of_property_read_u32(np, "change_flag", &change);
	of_node_put(np);
	if (rc)
		return rc;
	tag = of_get_property(of_chosen, "atag,devinfo", &len);
	level = begonia_level(tag, len, state, change);
	if (level < 0)
		return level;
	d = devm_kzalloc(dev, sizeof(*d), GFP_KERNEL);
	if (!d)
		return -ENOMEM;
	mutex_init(&d->lock);
	rc = b43_get_rails(dev, d);
	if (rc)
		return rc;
	d->cci = devm_clk_get(dev, "cci");
	if (IS_ERR(d->cci))
		return PTR_ERR(d->cci);
	rc = clk_rate_exclusive_get(d->cci);
	if (rc)
		return rc;
	rc = devm_add_action_or_reset(dev, b43_unlock, d->cci);
	if (rc)
		return rc;
	d->cci_hz = rate;
	if (clk_get_rate(d->cci) != rate)
		return -ERANGE;
	d->cl[0].floor_uv = floor;
	for (i = 0; i < 2; i++) {
		rc = b43_init_cluster(dev, &d->cl[i], i, level);
		if (rc)
			return rc;
	}
	/* Never retune the other cluster's live source or either bridge. */
	if (clk_is_match(d->cl[0].pll, d->cl[1].pll) ||
	    clk_is_match(d->cl[0].mux, d->cl[1].mux))
		return -EINVAL;
	for (i = 0; i < 2; i++) {
		struct b43_cluster *c = &d->cl[i], *other = &d->cl[!i];

		if (clk_is_match(c->bridge, other->pll) ||
		    clk_is_match(c->bridge, other->mux) ||
		    clk_is_match(c->pll, other->mux) ||
		    clk_is_match(c->pll, d->cci) || clk_is_match(c->mux, d->cci))
			return -EINVAL;
	}
	b43_driver.driver_data = d;
	rc = cpufreq_register_driver(&b43_driver);
	if (rc)
		b43_driver.driver_data = NULL;
	return rc;
}

static int b43_remove(struct platform_device *pdev)
{
	cpufreq_unregister_driver(&b43_driver);
	b43_driver.driver_data = NULL;
	return 0;
}

static const struct of_device_id b43_ids[] = {
	{ .compatible = "xiaomi,begonia-cpufreq-lab" }, {}
};
static struct platform_driver b43_platform = {
	.driver = { .name = "begonia-cpufreq-lab", .of_match_table = b43_ids,
		    .suppress_bind_attrs = true },
	.probe = b43_probe,
	.remove = b43_remove,
};
builtin_platform_driver(b43_platform);
MODULE_LICENSE("GPL");
