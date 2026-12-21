// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_wakeup_diag.c - read-only wakeup source diagnostic interface.
 *
 * Observation only: records suspend/resume notifier timestamps and the
 * wakeup sources that were active at those points, and exposes a snapshot
 * of all registered wakeup sources through /proc/begonia_wakeup_diag.
 * It never acquires a wakeup source lock or changes suspend policy.
 */
#include <linux/device.h>
#include <linux/ktime.h>
#include <linux/kernel.h>
#include <linux/math64.h>
#include <linux/module.h>
#include <linux/notifier.h>
#include <linux/pm_wakeup.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/slab.h>
#include <linux/spinlock.h>
#include <linux/string.h>
#include <linux/suspend.h>

#define BWD_REPORT_SIZE 16384
#define BWD_PENDING_MAX 512

struct begonia_wakeup_diag_state {
	spinlock_t lock;
	u64 suspend_ms;
	u64 resume_ms;
	unsigned int suspend_attempts;
	unsigned int resume_count;
	unsigned int wakeup_count;
	int last_pm_action;
	unsigned int last_pm_err;
	char suspend_pending[BWD_PENDING_MAX];
	char resume_pending[BWD_PENDING_MAX];
};

static DEFINE_SPINLOCK(bwd_lock);
static struct begonia_wakeup_diag_state bwd;

static u64 bwd_now_ms(void)
{
	return div_u64(ktime_get_boottime_ns(), NSEC_PER_MSEC);
}

static int bwd_pm_notify(struct notifier_block *nb, unsigned long action,
			 void *data)
{
	unsigned int count = 0;
	u64 now = bwd_now_ms();
	char pending[BWD_PENDING_MAX];
	unsigned long flags;

	pending[0] = 0;
	switch (action) {
	case PM_SUSPEND_PREPARE:
		pm_get_wakeup_count(&count, false);
		pm_get_active_wakeup_sources(pending, sizeof(pending));
		spin_lock_irqsave(&bwd_lock, flags);
		bwd.suspend_attempts++;
		bwd.suspend_ms = now;
		bwd.wakeup_count = count;
		bwd.last_pm_action = (int)action;
		strscpy(bwd.suspend_pending, pending,
			sizeof(bwd.suspend_pending));
		spin_unlock_irqrestore(&bwd_lock, flags);
		pr_info("begonia_wakeup: prepare suspend count=%u pending=%s\n",
			count, pending);
		break;
	case PM_POST_SUSPEND:
		pm_get_wakeup_count(&count, false);
		pm_get_active_wakeup_sources(pending, sizeof(pending));
		spin_lock_irqsave(&bwd_lock, flags);
		bwd.resume_count++;
		bwd.resume_ms = now;
		bwd.wakeup_count = count;
		bwd.last_pm_action = (int)action;
		strscpy(bwd.resume_pending, pending,
			sizeof(bwd.resume_pending));
		spin_unlock_irqrestore(&bwd_lock, flags);
		pr_info("begonia_wakeup: post suspend count=%u pending=%s\n",
			count, pending);
		break;
	default:
		break;
	}
	return NOTIFY_DONE;
}

static struct notifier_block bwd_nb = {
	.notifier_call = bwd_pm_notify,
};

static int bwd_report(char *buf, size_t len)
{
	struct wakeup_source *ws;
	struct begonia_wakeup_diag_info_unused { int dummy; };
	unsigned long flags;
	char suspend_pending[BWD_PENDING_MAX];
	char resume_pending[BWD_PENDING_MAX];
	u64 suspend_ms, resume_ms;
	unsigned int suspend_attempts, resume_count, wakeup_count;
	int action;
	size_t pos = 0;
	int idx, n = 0;

	spin_lock_irqsave(&bwd_lock, flags);
	suspend_ms = bwd.suspend_ms;
	resume_ms = bwd.resume_ms;
	suspend_attempts = bwd.suspend_attempts;
	resume_count = bwd.resume_count;
	wakeup_count = bwd.wakeup_count;
	action = bwd.last_pm_action;
	strscpy(suspend_pending, bwd.suspend_pending, sizeof(suspend_pending));
	strscpy(resume_pending, bwd.resume_pending, sizeof(resume_pending));
	spin_unlock_irqrestore(&bwd_lock, flags);

	pos += scnprintf(buf + pos, len - pos,
		"begonia wakeup diagnostic (read-only)\n"
		"wakeup_count: %u\n"
		"suspend_attempts: %u\n"
		"resume_count: %u\n"
		"last_suspend_ms: %llu\n"
		"last_resume_ms: %llu\n"
		"last_pm_action: %d\n"
		"suspend_pending: %s\n"
		"resume_pending: %s\n"
		"sources (name active event_count active_count wakeup_count total_ms max_ms):\n",
		wakeup_count, suspend_attempts, resume_count,
		(unsigned long long)suspend_ms,
		(unsigned long long)resume_ms, action,
		suspend_pending[0] ? suspend_pending : "--",
		resume_pending[0] ? resume_pending : "--");

	idx = wakeup_sources_read_lock();
	for_each_wakeup_source(ws) {
		if (pos + 180 >= len)
			break;
		pos += scnprintf(buf + pos, len - pos,
			" %s %s %lu %lu %lu %lld %lld\n",
			ws->name ? ws->name : "?",
			ws->active ? "ACTIVE" : "inactive",
			ws->event_count, ws->active_count, ws->wakeup_count,
			(long long)ktime_to_ms(ws->total_time),
			(long long)ktime_to_ms(ws->max_time));
		if (ws->active)
			n++;
	}
	wakeup_sources_read_unlock(idx);
	pos += scnprintf(buf + pos, len - pos, "active_sources: %d\n", n);
	return (int)pos;
}

static int bwd_show(struct seq_file *m, void *v)
{
	char *buf = kmalloc(BWD_REPORT_SIZE, GFP_KERNEL);
	int len;

	if (!buf)
		return -ENOMEM;
	len = bwd_report(buf, BWD_REPORT_SIZE);
	seq_write(m, buf, len);
	kfree(buf);
	return 0;
}

static int __init bwd_proc_open(struct inode *inode, struct file *file)
{
	return single_open(file, bwd_show, NULL);
}

static const struct proc_ops bwd_proc_ops = {
	.proc_open = bwd_proc_open,
	.proc_read = seq_read,
	.proc_lseek = seq_lseek,
	.proc_release = single_release,
};

static int __init begonia_wakeup_diag_init(void)
{
	int ret;

	ret = register_pm_notifier(&bwd_nb);
	if (ret) {
		pr_err("begonia_wakeup: register_pm_notifier failed: %d\n", ret);
		return ret;
	}
	if (!proc_create("begonia_wakeup_diag", 0444, NULL, &bwd_proc_ops))
		pr_warn("begonia_wakeup: proc entry unavailable\n");
	pr_info("begonia_wakeup: diagnostic interface registered\n");
	return 0;
}
module_init(begonia_wakeup_diag_init);
MODULE_LICENSE("GPL");
