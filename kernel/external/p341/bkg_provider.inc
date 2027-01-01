/* SPDX-License-Identifier: GPL-2.0-only */
/* In-module MT6785 lab backend. Not a second owner of the genpd rails. */
#include <linux/pm_domain.h>
#include <linux/pm_runtime.h>
#include <linux/regulator/consumer.h>
#include <linux/pm_opp.h>
#include <linux/delay.h>
#include <begonia_ged.h>
#include <bkg_seq.h>

static DEFINE_MUTEX(bkg_lock);
static struct device *owner, *cores[4];
static struct regulator *vgpu, *vpu;
static struct clk *bg3d;
static int last_rc = -ENODEV;
static int bkg_get(unsigned int i) { return pm_runtime_resume_and_get(cores[i]); }
static int bkg_put(unsigned int i) { return pm_runtime_put_sync_suspend(cores[i]); }
static int bkg_rails(void)
{
	int g, s;

	if (regulator_is_enabled(vpu) != 1 || regulator_is_enabled(vgpu) != 1)
		return -EIO;
	g = regulator_get_voltage(vgpu);
	s = regulator_get_voltage(vpu);
	if (g < 612500 || g > 875000 || s < 850000 || s > 975000 ||
	    g % 6250 || s % 6250 || s < g || s - g > 350000)
		return -ERANGE;
	return 0;
}

static int bkg_gate(bool on)
{
	if (on)
		return clk_prepare_enable(bg3d);
	clk_disable_unprepare(bg3d);
	return 0;
}

static struct bkg_seq power = {
	.get = bkg_get, .put = bkg_put, .rails = bkg_rails, .gate = bkg_gate,
};

int mtk_gpu_power_control_apply(bool enable, bool cg, bool mtcmos, bool buck)
{
	int rc;

	mutex_lock(&bkg_lock);
	if (!owner)
		rc = -ENODEV;
	else if (!cg || !mtcmos || !buck)
		rc = -EINVAL;
	else if (power.draining)
		rc = -EBUSY;
	else
		rc = enable ? bkg_start(&power) : bkg_stop(&power);
	WRITE_ONCE(last_rc, rc);
	mutex_unlock(&bkg_lock);
	return rc;
}

int mtk_gpu_power_control_last_rc(void) { return READ_ONCE(last_rc); }

int begonia_mfg_idle_transition(bool begin, int idle_rc)
{
	int rc;

	mutex_lock(&bkg_lock);
	if (!owner)
		rc = -ENODEV;
	else
		rc = begin ? bkg_begin_idle(&power) : bkg_finish_idle(&power, idle_rc);
	WRITE_ONCE(last_rc, rc);
	mutex_unlock(&bkg_lock);
	return rc;
}

/* GED indices are immutable descending frequencies, never OPP enumeration
 * positions. No voltage writes: accept only rates safe under existing votes.
 * A thermal policy must provide the live ceiling or every request fails.
 */
static unsigned long rates[32];
/* GED exposes every index immediately after bind. Reject incomplete tables
 * and aliases before attaching any domain; recheck availability at commit. */
static int bkg_validate_opps(struct device *dev, struct clk *clk, int n)
{
	unsigned long last_uv = 0;
	long last_hz = 0;
	int i, count = dev_pm_opp_get_opp_count(dev);

	if (count < 0)
		return count;
	if (count != n)
		return -EINVAL;
	for (i = 0; i < n; i++) {
		struct dev_pm_opp *opp;
		unsigned long uv, hz = rates[i];
		long rounded;

		opp = dev_pm_opp_find_freq_exact(dev, hz, true);
		if (IS_ERR(opp))
			return PTR_ERR(opp);
		uv = dev_pm_opp_get_voltage(opp);
		dev_pm_opp_put(opp);
		if (uv < 612500 || uv > 875000 || uv % 6250 ||
		    (i && uv > last_uv))
			return -ERANGE;
		rounded = clk_round_rate(clk, hz);
		if (rounded < 0)
			return rounded;
		if (!rounded || (unsigned long)rounded > hz || hz - rounded >= 400 ||
		    (i && rounded >= last_hz))
			return -ERANGE;
		last_uv = uv;
		last_hz = rounded;
	}
	return 0;
}

static int bkg_commit(unsigned int idx);
static struct begonia_ged_ops ops = { .apply = bkg_commit };
static int bkg_commit(unsigned int idx)
{
	struct dev_pm_opp *opp;
	unsigned long hz, uv;
	long rounded;
	int rc = -EHOSTDOWN;
	s32 limit;

	mutex_lock(&bkg_lock);
	if (!owner || power.fault || power.draining || !power.gated || idx >= ops.count)
		goto out;
	hz = rates[idx];
	limit = dev_pm_qos_read_value(owner, DEV_PM_QOS_MAX_FREQUENCY);
	if (limit <= 0 || limit == PM_QOS_MAX_FREQUENCY_DEFAULT_VALUE ||
	    hz > (u64)limit * 1000) {
		rc = -ERANGE;
		goto out;
	}
	opp = dev_pm_opp_find_freq_exact(owner, hz, true);
	if (IS_ERR(opp)) {
		rc = PTR_ERR(opp);
		goto out;
	}
	uv = dev_pm_opp_get_voltage(opp);
	dev_pm_opp_put(opp);
	rounded = clk_round_rate(bg3d, hz);
	rc = -ERANGE;
	if (uv < 612500 || uv > 875000 || uv % 6250 || bkg_rails() ||
	    regulator_get_voltage(vgpu) < (int)uv ||
	    regulator_get_voltage(vpu) < (int)uv + 100000 ||
	    rounded <= 0 || rounded > hz || hz - rounded >= 400)
		goto out;
	rc = clk_set_rate(bg3d, hz);
	if (!rc && clk_get_rate(bg3d) != rounded)
		rc = -EIO;
out:
	mutex_unlock(&bkg_lock);
	return rc;
}

static void bkg_detach(void *data)
{
	int i;

	begonia_ged_unbind(&ops);
	mutex_lock(&bkg_lock);
	if (WARN_ON(power.gated || power.refs || power.fault)) {
		power.fault = true;
		owner = NULL;
		mutex_unlock(&bkg_lock);
		return;
	}
	owner = NULL;
	for (i = 3; i >= 0; i--) {
		if (cores[i])
			dev_pm_domain_detach(cores[i], true);
		cores[i] = NULL;
	}
	mutex_unlock(&bkg_lock);
}

/* Bind only after a future error-aware Kbase PM core has taken ownership.
 * Existing legacy 0/1 callbacks cannot signal power failure to the core.
 */
int begonia_kbase_lab_bind(struct device *dev)
{
	static const char * const ids[] = { "core0", "core1", "core2", "core3" };
	u32 table[ARRAY_SIZE(rates)];
	int i, n, rc;

	if (!of_find_property(dev->of_node, "xiaomi,qualified-kbase-domains", &n) || n)
		return -ENODEV;
	mutex_lock(&bkg_lock);
	rc = -EBUSY;
	if (owner || power.fault)
		goto out;
	n = of_property_count_u32_elems(dev->of_node, "xiaomi,ged-hz");
	rc = -EINVAL;
	if (n <= 0 || n > ARRAY_SIZE(table) ||
	    of_property_read_u32_array(dev->of_node, "xiaomi,ged-hz", table, n))
		goto out;
	for (i = 0; i < n; i++) {
		if (table[i] < 270000000 || table[i] > 806000000 ||
		    (i && table[i] >= table[i - 1]))
			goto out;
		rates[i] = table[i];
	}
	ops.count = n;
	rc = devm_pm_opp_of_add_table(dev);
	if (rc)
		goto out;
	bg3d = devm_clk_get(dev, "bg3d");
	vgpu = devm_regulator_get_optional(dev, "mali");
	vpu = devm_regulator_get_optional(dev, "sram");
	rc = PTR_ERR_OR_ZERO(bg3d) ?: PTR_ERR_OR_ZERO(vgpu) ?: PTR_ERR_OR_ZERO(vpu);
	if (rc)
		goto out;
	rc = bkg_validate_opps(dev, bg3d, n);
	if (rc)
		goto out;
	for (i = 0; i < 4; i++) {
		cores[i] = dev_pm_domain_attach_by_name(dev, ids[i]);
		if (IS_ERR_OR_NULL(cores[i])) {
			rc = PTR_ERR(cores[i]) ?: -ENODEV;
			cores[i] = NULL;
			while (i--) {
				dev_pm_domain_detach(cores[i], true);
				cores[i] = NULL;
			}
			goto out;
		}
	}
	owner = dev;
	mutex_unlock(&bkg_lock);
	rc = devm_add_action_or_reset(dev, bkg_detach, dev);
	if (rc)
		return rc;
	rc = begonia_ged_bind(&ops);
	if (rc)
		devm_release_action(dev, bkg_detach, dev);
	return rc;
out:
	mutex_unlock(&bkg_lock);
	return rc;
}
