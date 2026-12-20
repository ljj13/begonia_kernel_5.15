// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_regulator_diag.c - P3-C.15 regulator late-cleanup forensics.
 *
 * Records the regulator late-cleanup schedule/execution and each candidate
 * examined by the core, and emits compact paired REG00..REG07 lines that fit
 * in the ramoops console zone.  With CONFIG_BEGONIA_REGULATOR_AUDIT each
 * candidate that the default late cleanup would disable is skipped instead:
 * the boot-time power state is preserved, nothing is enabled and all other
 * hardware safety mechanisms are untouched.
 */
#include <linux/begonia_regulator_diag.h>
#include <linux/ktime.h>
#include <linux/of.h>
#include <linux/mutex.h>
#include <linux/regulator/driver.h>
#include <linux/regulator/machine.h>
#include <linux/string.h>

#define REG_DIAG_TAG "BEGONIA-REG:"

struct begonia_reg_slot {
	struct regulator_dev *rdev;
	char name[BEGONIA_REG_NAME_LEN];
};

static DEFINE_MUTEX(begonia_reg_diag_lock);
static struct begonia_reg_slot reg_slots[BEGONIA_REG_DIAG_MAX];
static unsigned int reg_slot_count;
static struct begonia_regulator_diag_status reg_st;
static unsigned int reg_examined, reg_skipped, reg_disabled, reg_failed;
static u64 reg_enter_ms;

static const char *reg_diag_name(const struct regulator_dev *rdev)
{
	if (rdev->desc && rdev->desc->name)
		return rdev->desc->name;
	if (rdev->dev.of_node)
		return rdev->dev.of_node->name;
	return "unknown";
}

static u64 reg_diag_uptime_ms(void)
{
	return ktime_to_ms(ktime_get());
}

static void reg_diag_set_last(const char *name, const char *action, int rc)
{
	strscpy(reg_st.last_regulator, name ? name : "unknown",
		sizeof(reg_st.last_regulator));
	strscpy(reg_st.last_action, action ? action : "none",
		sizeof(reg_st.last_action));
	reg_st.last_rc = rc;
}

void begonia_reg_diag_register(struct regulator_dev *rdev,
			       unsigned int consumers)
{
	unsigned int n;

	if (!rdev)
		return;
	mutex_lock(&begonia_reg_diag_lock);
	n = reg_slot_count;
	if (n < BEGONIA_REG_DIAG_MAX) {
		reg_slots[n].rdev = rdev;
		strscpy(reg_slots[n].name, reg_diag_name(rdev),
			sizeof(reg_slots[n].name));
		n++;
		reg_slot_count = n;
	}
	reg_st.registered++;
	reg_st.consumers += consumers;
	if (rdev->constraints && rdev->constraints->always_on)
		reg_st.always_on++;
	mutex_unlock(&begonia_reg_diag_lock);
}

void begonia_reg_diag_init_scheduled(u32 delay_ms)
{
	u64 now = reg_diag_uptime_ms();

	mutex_lock(&begonia_reg_diag_lock);
	reg_st.cleanup_pending = true;
	reg_st.cleanup_scheduled_ms = now + delay_ms;
	mutex_unlock(&begonia_reg_diag_lock);
	pr_info(REG_DIAG_TAG " REG00 regulator core initialized registered=%u always_on=%u consumers=%u uptime=%llu ms\n",
		READ_ONCE(reg_st.registered), READ_ONCE(reg_st.always_on),
		READ_ONCE(reg_st.consumers), now);
	pr_info(REG_DIAG_TAG " REG01 late cleanup scheduled delay_ms=%u uptime=%llu ms\n",
		delay_ms, now);
}

void begonia_reg_diag_cleanup_enter(void)
{
	u64 now = reg_diag_uptime_ms();

	reg_enter_ms = now;
	mutex_lock(&begonia_reg_diag_lock);
	reg_st.cleanup_pending = false;
	reg_st.cleanup_started = true;
	reg_st.cleanup_completed = false;
	reg_st.cleanup_started_ms = now;
	reg_examined = 0;
	reg_skipped = 0;
	reg_disabled = 0;
	reg_failed = 0;
	mutex_unlock(&begonia_reg_diag_lock);
	pr_info(REG_DIAG_TAG " REG02 late cleanup entered registered=%u uptime=%llu ms\n",
		READ_ONCE(reg_st.registered), now);
}

void begonia_reg_diag_cleanup_exit(void)
{
	u64 now = reg_diag_uptime_ms();
	unsigned int examined, skipped, disabled, failed;

	mutex_lock(&begonia_reg_diag_lock);
	reg_st.cleanup_completed = true;
	reg_st.cleanup_completed_ms = now;
	examined = reg_examined;
	skipped = reg_skipped;
	disabled = reg_disabled;
	failed = reg_failed;
	strscpy(reg_st.last_action, "cleanup completed",
		sizeof(reg_st.last_action));
	mutex_unlock(&begonia_reg_diag_lock);
	pr_info(REG_DIAG_TAG " REG07 late cleanup completed candidates=%u skipped=%u disabled=%u failed=%u elapsed_ms=%llu uptime=%llu ms\n",
		examined, skipped, disabled, failed,
		now - reg_enter_ms, now);
}

bool begonia_reg_diag_audit_mode(void)
{
	return IS_ENABLED(CONFIG_BEGONIA_REGULATOR_AUDIT);
}

bool begonia_reg_diag_examine(struct regulator_dev *rdev, int enabled)
{
	const struct regulation_constraints *c = rdev->constraints;
	const char *name = reg_diag_name(rdev);
	u32 use_count = rdev->use_count;

	mutex_lock(&begonia_reg_diag_lock);
	reg_examined++;
	reg_diag_set_last(name, "candidate examined", enabled);
	mutex_unlock(&begonia_reg_diag_lock);
	pr_info(REG_DIAG_TAG " REG03 candidate examined name=%s use_count=%u enabled=%d constraints_valid=%u always_on=%u boot_on=%u uptime=%llu ms\n",
		name, use_count, enabled,
		c ? (unsigned int)c->valid_ops_mask : 0,
		c ? (unsigned int)c->always_on : 0,
		c ? (unsigned int)c->boot_on : 0, reg_diag_uptime_ms());
	return begonia_reg_diag_audit_mode();
}

void begonia_reg_diag_skip(struct regulator_dev *rdev, const char *reason)
{
	const struct regulation_constraints *c = rdev->constraints;
	const char *name = reg_diag_name(rdev);
	u32 use_count = rdev->use_count;

	mutex_lock(&begonia_reg_diag_lock);
	reg_skipped++;
	reg_diag_set_last(name, reason ? reason : "skipped", 0);
	mutex_unlock(&begonia_reg_diag_lock);
	pr_info(REG_DIAG_TAG " REG06 protected regulator skipped name=%s reason=%s use_count=%u always_on=%u boot_on=%u uptime=%llu ms rc=0\n",
		name, reason ? reason : "unknown", use_count,
		c ? (unsigned int)c->always_on : 0,
		c ? (unsigned int)c->boot_on : 0, reg_diag_uptime_ms());
}

void begonia_reg_diag_disable_requested(struct regulator_dev *rdev)
{
	const char *name = reg_diag_name(rdev);

	mutex_lock(&begonia_reg_diag_lock);
	reg_diag_set_last(name, "disable requested", 0);
	mutex_unlock(&begonia_reg_diag_lock);
	pr_info(REG_DIAG_TAG " REG04 disable requested name=%s use_count=%u uptime=%llu ms\n",
		name, rdev->use_count, reg_diag_uptime_ms());
}

void begonia_reg_diag_disable_returned(struct regulator_dev *rdev, int rc)
{
	const char *name = reg_diag_name(rdev);

	mutex_lock(&begonia_reg_diag_lock);
	if (rc == 0)
		reg_disabled++;
	else
		reg_failed++;
	reg_diag_set_last(name, "disable returned", rc);
	mutex_unlock(&begonia_reg_diag_lock);
	pr_info(REG_DIAG_TAG " REG05 disable returned name=%s rc=%d uptime=%llu ms\n",
		name, rc, reg_diag_uptime_ms());
}

static bool reg_name_is(const char *name, const char *want)
{
	if (!name)
		return false;
	if (!strcmp(name, want))
		return true;
	if (!want[0])
		return false;
	if (strlen(name) == strlen(want)) {
		const char *a = name;
		const char *b = want;
		bool eq = true;

		while (*a && eq) {
			char ca = *a++;
			char cb = *b++;

			if (ca >= 'A' && ca <= 'Z')
				ca += 'a' - 'A';
			if (cb >= 'A' && cb <= 'Z')
				cb += 'a' - 'A';
			eq = ca == cb;
		}
		return eq;
	}
	return false;
}

void begonia_reg_diag_get(struct begonia_regulator_diag_status *out)
{
	struct begonia_reg_slot slots[BEGONIA_REG_DIAG_MAX];
	unsigned int n, i, enabled = 0;

	if (!out)
		return;
	memset(out, 0, sizeof(*out));
	mutex_lock(&begonia_reg_diag_lock);
	*out = reg_st;
	n = reg_slot_count;
	if (n > BEGONIA_REG_DIAG_MAX)
		n = BEGONIA_REG_DIAG_MAX;
	memcpy(slots, reg_slots, n * sizeof(slots[0]));
	mutex_unlock(&begonia_reg_diag_lock);
	for (i = 0; i < n; i++) {
		int ret;

		if (!slots[i].rdev)
			continue;
		ret = begonia_reg_diag_rdev_is_enabled(slots[i].rdev);
		if (ret > 0)
			enabled++;
		if (reg_name_is(slots[i].name, "vs1")) {
			out->vs1_present = true;
			out->vs1_enabled = ret > 0;
		} else if (reg_name_is(slots[i].name, "vs2")) {
			out->vs2_present = true;
			out->vs2_enabled = ret > 0;
		} else if (reg_name_is(slots[i].name, "vcore")) {
			out->vcore_present = true;
			out->vcore_enabled = ret > 0;
		}
	}
	out->enabled = enabled;
}
