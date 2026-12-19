// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_reboot_diag.c - record why the kernel is being restarted/powered off.
 *
 * AOSP/MediaTek userspace (charger/healthd) can request a power off through
 * reboot(LINUX_REBOOT_CMD_POWER_OFF); the kernel then invokes the reboot
 * notifier chain with SYS_POWER_OFF and prints "reboot: Power down". The
 * default console log does not say who called it. This notifier emits one
 * line with the event, command and monotonic uptime before the reboot work
 * happens, so ramoops/pstore (and the Dashboard via the event log) can tell
 * a userspace orderly power-off apart from a TOPRGU watchdog bark/reset.
 *
 * It does not veto, alter or delay a reboot; it only observes.
 */

#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/notifier.h>
#include <linux/reboot.h>
#include <linux/timekeeping.h>
#include <linux/begonia_boot_state.h>

static u64 begonia_reboot_uptime_ms(void)
{
	if (!begonia_boot_state_time_is_ready())
		return 0;
	return ktime_to_ms(ktime_get());
}

static int begonia_reboot_notify(struct notifier_block *nb,
				 unsigned long action, void *data)
{
	const char *why = data ? (const char *)data : "";
	const char *ev = "unknown";

	switch (action) {
	case SYS_DOWN: ev = "restart"; break;	/* SYS_RESTART == SYS_DOWN */
	case SYS_HALT: ev = "halt"; break;
	case SYS_POWER_OFF: ev = "power_off"; break;
	default: break;
	}
	begonia_boot_state_msg("reboot: event=%s cmd=%s uptime_ms=%llu",
			       ev, why, begonia_reboot_uptime_ms());
	pr_err("BEGONIA-REBOOT: event=%s cmd=%s uptime_ms=%llu\n",
	       ev, why, begonia_reboot_uptime_ms());
	return NOTIFY_DONE;
}

static struct notifier_block begonia_reboot_nb = {
	.notifier_call = begonia_reboot_notify,
	.priority = 0,
};

static int __init begonia_reboot_diag_init(void)
{
	int ret = register_reboot_notifier(&begonia_reboot_nb);

	if (ret)
		pr_err("BEGONIA-REBOOT: register_reboot_notifier failed %d\n", ret);
	else
		pr_info("BEGONIA-REBOOT: reboot notifier registered\n");
	return ret;
}
late_initcall(begonia_reboot_diag_init);

MODULE_DESCRIPTION("Begonia reboot/power-off reason logger");
MODULE_LICENSE("GPL");
