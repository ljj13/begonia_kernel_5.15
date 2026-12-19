// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_reboot_diag.c - P3-C.13 unified launch/reboot event recorder.
 *
 * Records orderly reboot/poweroff/halt notifications (SYS_RESTART/SYS_HALT/
 * SYS_POWER_OFF), kernel reboot.c entry points, arm64 machine_* entry points
 * and panic notifications into the begonia_boot_state ring (spinlock,
 * IRQ-safe, bounded format, no allocation, no sleeping).  Hardware watchdog
 * resets and PMIC resets cannot run a notifier: their evidence comes from
 * TOPRGU status, bootreason and the absence of a software event (UNKNOWN).
 */
#include <linux/begonia_boot_state.h>
#include <linux/errno.h>
#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/kobject.h>
#include <linux/module.h>
#include <linux/notifier.h>
#include <linux/panic_notifier.h>
#include <linux/reboot.h>
#include <linux/sched.h>
#include <linux/string.h>
#include <linux/sysfs.h>

static char g_last_event[96] = "none";
static char g_last_comm[TASK_COMM_LEN] = "none";
static int g_last_pid = -1;
static unsigned long g_last_uptime_ms;
static u64 g_event_count;

static void note(const char *fmt, ...)
{
	va_list ap;
	char buf[96];
	u64 uptime_ms = begonia_boot_now_ms();
	int n;

	va_start(ap, fmt);
	n = vscnprintf(buf, sizeof(buf), fmt, ap);
	va_end(ap);
	if (uptime_ms == BEGONIA_BOOT_TS_UNKNOWN)
		snprintf(g_last_event, sizeof(g_last_event), "%s", buf);
	else
		snprintf(g_last_event, sizeof(g_last_event), "%s uptime_ms=%llu", buf, uptime_ms);
	strscpy(g_last_comm, current->comm, sizeof(g_last_comm));
	g_last_pid = current->pid;
	g_last_uptime_ms = uptime_ms == BEGONIA_BOOT_TS_UNKNOWN ? 0 : (unsigned long)uptime_ms;
	g_event_count++;
	begonia_boot_state_msg("reboot-diag: %s comm=%s pid=%d event#%llu",
			       buf, current->comm, current->pid, g_event_count);
}

static const char *action_name(unsigned long action)
{
	switch (action) {
	case SYS_RESTART: return "SYS_RESTART";
	case SYS_HALT: return "SYS_HALT";
	case SYS_POWER_OFF: return "SYS_POWER_OFF";
	default: return "UNKNOWN";
	}
}

static int begonia_reboot_notify(struct notifier_block *nb, unsigned long action, void *data)
{
	note("reboot_notifier action=%lu(%s)", action, action_name(action));
	return NOTIFY_DONE;
}

static int begonia_panic_notify(struct notifier_block *nb, unsigned long action, void *data)
{
	note("panic_notifier action=%lu", action);
	return NOTIFY_DONE;
}

static struct notifier_block begonia_reboot_nb = {
	.notifier_call = begonia_reboot_notify,
	.priority = 128,
};

static struct notifier_block begonia_panic_nb = {
	.notifier_call = begonia_panic_notify,
	.priority = 128,
};

static ssize_t last_event_show(struct kobject *kobj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%s\ncomm=%s\npid=%d\nuptime_ms=%lu\nevents=%llu\n",
			  g_last_event, g_last_comm, g_last_pid, g_last_uptime_ms,
			  g_event_count);
}

static struct kobj_attribute begonia_reboot_last_attr =
	__ATTR(last_event, 0444, last_event_show, NULL);

static struct kobject *g_reboot_kobj;

static int __init begonia_reboot_diag_init(void)
{
	int ret;

	ret = register_reboot_notifier(&begonia_reboot_nb);
	if (ret)
		pr_err("BEGONIA-REBOOT: reboot notifier registration failed rc=%d\n", ret);
	ret = atomic_notifier_chain_register(&panic_notifier_list, &begonia_panic_nb);
	if (ret)
		pr_warn("BEGONIA-REBOOT: panic notifier registration failed rc=%d\n", ret);
	g_reboot_kobj = kobject_create_and_add("begonia_reboot", kernel_kobj);
	if (!g_reboot_kobj) {
		pr_warn("BEGONIA-REBOOT: kobject create failed\n");
	} else {
		ret = sysfs_create_file(g_reboot_kobj, &begonia_reboot_last_attr.attr);
		if (ret)
			pr_warn("BEGONIA-REBOOT: sysfs create failed rc=%d\n", ret);
	}
	begonia_boot_state_msg("reboot-diag: registered (reboot+panic notifiers)");
	pr_info("BEGONIA-REBOOT: diag registered (reboot+panic notifiers, atomic-safe ring)\n");
	return 0;
}
late_initcall(begonia_reboot_diag_init);
