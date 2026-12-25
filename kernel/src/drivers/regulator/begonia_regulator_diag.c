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
#ifndef BEGONIA_HOST_TEST
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#endif

#define REG_DIAG_TAG "BEGONIA-REG:"

struct begonia_reg_slot {
	struct regulator_dev *rdev;
	char name[BEGONIA_REG_NAME_LEN];
	bool always_on;
	u32 declared_consumers;
	char audit_state[24];
	char audit_reason[24];
	int audit_enabled;
};

static DEFINE_MUTEX(begonia_reg_diag_lock);
static struct begonia_reg_slot reg_slots[BEGONIA_REG_DIAG_MAX];
static unsigned int reg_slot_count;
static struct begonia_regulator_diag_status reg_st;
static unsigned int reg_examined, reg_skipped, reg_disabled, reg_failed;
static u64 reg_enter_ms;

#ifndef BEGONIA_HOST_TEST
static int begonia_reg_diag_proc_show(struct seq_file *m, void *unused);
#endif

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
	unsigned int i, slot = BEGONIA_REG_DIAG_MAX;

	if (!rdev)
		return;
	mutex_lock(&begonia_reg_diag_lock);
	for (i = 0; i < reg_slot_count; i++) {
		if (!reg_slots[i].rdev) {
			slot = i;
			break;
		}
	}
	if (slot == BEGONIA_REG_DIAG_MAX && reg_slot_count < BEGONIA_REG_DIAG_MAX)
		slot = reg_slot_count++;
	if (slot < BEGONIA_REG_DIAG_MAX) {
		struct begonia_reg_slot *entry = &reg_slots[slot];

		memset(entry, 0, sizeof(*entry));
		entry->rdev = rdev;
		strscpy(entry->name, reg_diag_name(rdev), sizeof(entry->name));
		entry->declared_consumers = consumers;
		entry->always_on = rdev->constraints && rdev->constraints->always_on;
		entry->audit_enabled = -1;
		strscpy(entry->audit_state, "pending", sizeof(entry->audit_state));
	}
	reg_st.registered++;
	/* Kept as a legacy declaration metric, NOT the live relation inventory. */
	reg_st.consumers += consumers;
	if (rdev->constraints && rdev->constraints->always_on)
		reg_st.always_on++;
	mutex_unlock(&begonia_reg_diag_lock);
}

/*
 * Invalidate the diagnostic's raw rdev reference before device_unregister.
 * Proc output never relies on this lifetime: it samples the core class list.
 */
void begonia_reg_diag_unregister(struct regulator_dev *rdev)
{
	unsigned int i;
	bool found = false;

	if (!rdev)
		return;
	mutex_lock(&begonia_reg_diag_lock);
	if (reg_st.registered)
		reg_st.registered--;
	for (i = 0; i < reg_slot_count; i++) {
		struct begonia_reg_slot *entry = &reg_slots[i];

		if (entry->rdev != rdev)
			continue;
		found = true;
		entry->rdev = NULL;
		if (entry->always_on && reg_st.always_on)
			reg_st.always_on--;
		if (reg_st.consumers >= entry->declared_consumers)
			reg_st.consumers -= entry->declared_consumers;
		strscpy(entry->audit_state, "unregistered", sizeof(entry->audit_state));
		break;
	}
	/* Overflow slots beyond BEGONIA_REG_DIAG_MAX are not expected on this SoC. */
	if (!found && rdev->constraints && rdev->constraints->always_on &&
	    reg_st.always_on)
		reg_st.always_on--;
	mutex_unlock(&begonia_reg_diag_lock);
}

static void reg_diag_mark_slot(struct regulator_dev *rdev, const char *state,
			       const char *reason, int enabled)
{
	unsigned int i;

	for (i = 0; i < reg_slot_count; i++) {
		struct begonia_reg_slot *entry = &reg_slots[i];

		if (entry->rdev != rdev)
			continue;
		strscpy(entry->audit_state, state ? state : "unknown",
			sizeof(entry->audit_state));
		strscpy(entry->audit_reason, reason ? reason : "",
			sizeof(entry->audit_reason));
		entry->audit_enabled = enabled;
		return;
	}
}

void begonia_reg_diag_init_scheduled(u32 delay_ms)
{
	u64 now = reg_diag_uptime_ms();

#ifndef BEGONIA_HOST_TEST
	{
		static bool reg_proc_ready;
		struct proc_dir_entry *pde;

		if (!reg_proc_ready) {
			pde = proc_create_single("begonia_regulator_diag", 0444,
						 NULL, begonia_reg_diag_proc_show);
			if (pde) {
				reg_proc_ready = true;
				pr_info(REG_DIAG_TAG " proc status export ready path=/proc/begonia_regulator_diag mode=0444\n");
			} else {
				pr_warn(REG_DIAG_TAG " proc status export unavailable\n");
			}
		}
	}
#endif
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
	reg_diag_mark_slot(rdev, "examined", "", enabled);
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
	reg_diag_mark_slot(rdev, "skipped", reason, -1);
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
	reg_diag_mark_slot(rdev, "disable_requested", "", -1);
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
	reg_diag_mark_slot(rdev, rc == 0 ? "disabled" : "disable_failed", "", rc == 0 ? 0 : -1);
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

/*
 * begonia_reg_diag_get() is called from the dashboard work item, so it must
 * not carry the whole slot table (128 x ~104 B) on the stack.  The rails are
 * sampled in small batches: under the lock a batch of rdev/name pairs is
 * pinned with get_device(); unlocked, each rdev is probed once and released.
 * unregister() clears the slot under the same lock, so a pinned rdev can
 * never be sampled after its device is gone.
 */
struct begonia_reg_diag_batch {
	struct regulator_dev *rdev;
	char name[BEGONIA_REG_NAME_LEN];
};

#define BEGONIA_REG_DIAG_BATCH	8

static void reg_diag_sample_rail(struct begonia_regulator_diag_status *out,
				 const char *name, int ret, unsigned int *enabled)
{
	if (ret > 0)
		(*enabled)++;
	if (reg_name_is(name, "vs1")) {
		out->vs1_present = true;
		out->vs1_enabled = ret > 0;
		out->vs1_rc = ret;
	} else if (reg_name_is(name, "vs2")) {
		out->vs2_present = true;
		out->vs2_enabled = ret > 0;
		out->vs2_rc = ret;
	} else if (reg_name_is(name, "vcore")) {
		out->vcore_present = true;
		out->vcore_enabled = ret > 0;
		out->vcore_rc = ret;
	}
}

void begonia_reg_diag_get(struct begonia_regulator_diag_status *out)
{
	struct begonia_reg_diag_batch batch[BEGONIA_REG_DIAG_BATCH];
	unsigned int enabled = 0, cursor = 0, n;

	if (!out)
		return;
	memset(out, 0, sizeof(*out));
	do {
		unsigned int i, got = 0;

		mutex_lock(&begonia_reg_diag_lock);
		if (cursor == 0)
			*out = reg_st;
		n = reg_slot_count;
		if (n > BEGONIA_REG_DIAG_MAX)
			n = BEGONIA_REG_DIAG_MAX;
		for (; cursor < n && got < BEGONIA_REG_DIAG_BATCH; cursor++) {
			if (!reg_slots[cursor].rdev)
				continue;
			batch[got].rdev = reg_slots[cursor].rdev;
			strscpy(batch[got].name, reg_slots[cursor].name,
				sizeof(batch[got].name));
			got++;
#ifndef BEGONIA_HOST_TEST
			get_device(&batch[got - 1].rdev->dev);
#endif
		}
		mutex_unlock(&begonia_reg_diag_lock);
		for (i = 0; i < got; i++) {
			int ret = begonia_reg_diag_rdev_is_enabled(batch[i].rdev);

			reg_diag_sample_rail(out, batch[i].name, ret, &enabled);
#ifndef BEGONIA_HOST_TEST
			put_device(&batch[i].rdev->dev);
#endif
		}
	} while (cursor < n);
	out->enabled = enabled;
	out->vs1_state = out->vs1_present ? (out->vs1_rc > 0 ? 1 : (out->vs1_rc == 0 ? 2 : 0)) : 3;
	out->vs2_state = out->vs2_present ? (out->vs2_rc > 0 ? 1 : (out->vs2_rc == 0 ? 2 : 0)) : 3;
	out->vcore_state = out->vcore_present ? (out->vcore_rc > 0 ? 1 : (out->vcore_rc == 0 ? 2 : 0)) : 3;
}

#ifndef BEGONIA_HOST_TEST
/*
 * Independent from debugfs regulator_summary and from CONFIG_WATCHDOG_SYSFS.
 * Output format is stable text; "unknown" is emitted when a hardware status
 * read fails and "constraints=unavailable" when init data was not attached.
 */
static DEFINE_MUTEX(begonia_reg_diag_render_lock);
static struct begonia_reg_diag_rdev_snapshot begonia_reg_diag_render_snap;

/* Uniform ENABLED/DISABLED/UNKNOWN/UNAVAILABLE text (P3-C.28). */
static const char *reg_diag_state_text(int rc, bool present)
{
	if (!present)
		return "UNAVAILABLE";
	if (rc > 0)
		return "ENABLED";
	if (rc == 0)
		return "DISABLED";
	return "UNKNOWN";
}

static int begonia_reg_diag_proc_show(struct seq_file *m, void *unused)
{
	struct begonia_regulator_diag_status st;
	struct begonia_reg_diag_rdev_snapshot *s = &begonia_reg_diag_render_snap;
	unsigned int n, registered, examined, skipped, disabled, failed;
	unsigned int i;

	/* The full inventory snapshot (~3 KB) is owned by this renderer; the
	 * seq_file is per open, so a second concurrent reader needs the lock. */
	mutex_lock(&begonia_reg_diag_render_lock);
	mutex_lock(&begonia_reg_diag_lock);
	st = reg_st;
	n = reg_slot_count;
	examined = reg_examined;
	skipped = reg_skipped;
	disabled = reg_disabled;
	failed = reg_failed;
	mutex_unlock(&begonia_reg_diag_lock);
	registered = begonia_reg_diag_registered_count();
	seq_printf(m,
		"begonia-regulator-diag v1 readonly=1 source=live_regulator_core registered=%u legacy_registered_events=%u legacy_initial_consumer_supplies=%u legacy_always_on=%u\n",
		registered, st.registered, st.consumers, st.always_on);
	seq_printf(m,
		"audit enabled=%u audit_mode=%u skipped=%u disabled=%u failed=%u examined=%u legacy_always_on=%u cleanup_pending=%u cleanup_started=%u cleanup_completed=%u scheduled_ms=%llu started_ms=%llu completed_ms=%llu last_name=%s last_action=%s last_rc=%d\n",
		IS_ENABLED(CONFIG_BEGONIA_REGULATOR_AUDIT),
		IS_ENABLED(CONFIG_BEGONIA_REGULATOR_AUDIT), skipped, disabled,
		failed, examined, st.always_on, st.cleanup_pending,
		st.cleanup_started, st.cleanup_completed,
		st.cleanup_scheduled_ms, st.cleanup_started_ms,
		st.cleanup_completed_ms, st.last_regulator, st.last_action,
		st.last_rc);
	seq_puts(m, "notice legacy_initial_consumer_supplies is only the DT init_data declaration count, not live consumer relations; live relations follow each regulator\n");
	{
		int key_rc[3] = { -1, -1, -1 };
		bool key_present[3] = { false, false, false };

		/* Sample the key rails through the live regulator class list, not
		 * through the legacy slot table, so the summary keeps working after
		 * an unregister/re-register cycle. */
		for (i = 0; ; i++) {
			if (begonia_reg_diag_rdev_snapshot(i, s) <= 0)
				break;
			if (reg_name_is(s->name, "vs1")) {
				key_present[0] = true;
				key_rc[0] = s->enabled_rc;
			} else if (reg_name_is(s->name, "vs2")) {
				key_present[1] = true;
				key_rc[1] = s->enabled_rc;
			} else if (reg_name_is(s->name, "vcore")) {
				key_present[2] = true;
				key_rc[2] = s->enabled_rc;
			}
		}
		seq_printf(m, "key_rails vs1=%s vs1_rc=%d vs2=%s vs2_rc=%d vcore=%s vcore_rc=%d\n",
			   reg_diag_state_text(key_rc[0], key_present[0]), key_rc[0],
			   reg_diag_state_text(key_rc[1], key_present[1]), key_rc[1],
			   reg_diag_state_text(key_rc[2], key_present[2]), key_rc[2]);
	}

	for (i = 0; ; i++) {
		char audit_state[24] = "not_examined";
		char audit_reason[24] = "";
		unsigned int shown, j;
		int audit_enabled = -1;
		int rc;

		rc = begonia_reg_diag_rdev_snapshot(i, s);
		if (rc <= 0)
			break;
		mutex_lock(&begonia_reg_diag_lock);
		for (j = 0; j < n && j < BEGONIA_REG_DIAG_MAX; j++) {
			if (reg_slots[j].rdev != s->identity)
				continue;
			strscpy(audit_state, reg_slots[j].audit_state, sizeof(audit_state));
			strscpy(audit_reason, reg_slots[j].audit_reason, sizeof(audit_reason));
			audit_enabled = reg_slots[j].audit_enabled;
			break;
		}
		mutex_unlock(&begonia_reg_diag_lock);
		seq_printf(m, "regulator index=%u name=%s enabled=%s state=%s enabled_rc=%d use_count=%u open_count=%u bypass_count=%u constraints=%s",
			   i, s->name,
			   s->enabled_rc < 0 ? "unknown" : (s->enabled_rc > 0 ? "1" : "0"),
			   reg_diag_state_text(s->enabled_rc, true),
			   s->enabled_rc, s->use_count, s->open_count,
			   s->bypass_count,
			   s->constraints_present ? "present" : "unavailable");
		if (s->constraints_present)
			seq_printf(m, " boot_on=%u always_on=%u valid_ops_mask=0x%x",
				   s->boot_on ? 1u : 0u, s->always_on ? 1u : 0u,
				   s->valid_ops_mask);
		else
			seq_puts(m, " boot_on=unknown always_on=unknown valid_ops_mask=unknown");
		seq_printf(m, " supply_regulator=%s supply_lookup=%s relations=%u external=%u internal=%u",
			   s->supply_regulator[0] ? s->supply_regulator : "none",
			   s->supply_lookup[0] ? s->supply_lookup : "none",
			   s->relation_count, s->external_relation_count,
			   s->internal_relation_count);
		if (audit_enabled < 0)
			seq_printf(m, " audit_state=%s audit_reason=%s audit_enabled=unknown\n", audit_state, audit_reason[0] ? audit_reason : "none");
		else
			seq_printf(m, " audit_state=%s audit_reason=%s audit_enabled=%d\n", audit_state, audit_reason[0] ? audit_reason : "none", audit_enabled);
		shown = s->relation_shown;
		if (shown > BEGONIA_REG_DIAG_REL_MAX)
			shown = BEGONIA_REG_DIAG_REL_MAX;
		for (j = 0; j < shown; j++)
			seq_printf(m, "relation regulator=%s supply=%s device=%s kind=%s enable_count=%u\n",
				   s->name, s->relations[j].supply,
				   s->relations[j].device,
				   s->relations[j].internal_supply ? "internal_supply" : "external_consumer",
				   s->relations[j].enable_count);
		if (s->relations_truncated || s->relation_count > shown)
			seq_printf(m, "relation_truncated regulator=%s shown=%u total=%u\n",
				   s->name, shown, s->relation_count);
	}
	seq_puts(m, "END\n");
	mutex_unlock(&begonia_reg_diag_render_lock);
	return 0;
}
#endif
