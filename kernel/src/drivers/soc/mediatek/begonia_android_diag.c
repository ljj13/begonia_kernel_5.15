// SPDX-License-Identifier: GPL-2.0-only
/*
 * Begonia Android early-boot independent observer (P3-C.21 P5).
 *
 * Sources are kernel tracepoints only:
 *   - sched_process_exec : process image replaced (EXEC observed; NOT service ready)
 *   - sched_process_exit : process exit observed
 *   - kretprobe path_mount : mount return code observed (MOUNT_OK / MOUNT_FAILED)
 *
 * No userspace, property, ADB, or init service state is consulted.  Missing
 * events are reported as missing, never synthesized as success.
 */
#include <linux/kernel.h>
#include <linux/init.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/spinlock.h>
#include <linux/ktime.h>
#include <linux/sched.h>
#include <linux/sched/task.h>
#include <linux/binfmts.h>
#include <linux/string.h>
#include <linux/tracepoint.h>
#include <trace/events/sched.h>
#include <linux/kprobes.h>
#include <linux/ptrace.h>
#include <linux/workqueue.h>
#include <linux/slab.h>

#define ADIAG_RING 512
#define ADIAG_PATH 96
#define ADIAG_DUMP_LAST 96

enum adiag_type { ADIAG_EXEC = 1, ADIAG_EXIT = 2, ADIAG_MOUNT = 3 };

struct adiag_ev {
	u64 seq;
	u64 mono_ns;
	u32 type;
	s32 pid;
	s32 old_pid;
	long ret;
	unsigned long flags;
	char comm[TASK_COMM_LEN];
	char name[ADIAG_PATH];
	char extra[48];
};

static DEFINE_SPINLOCK(adiag_lock);
static struct adiag_ev adiag_ring[ADIAG_RING];
static u64 adiag_next_seq = 1;
static u64 adiag_dropped;
static int adiag_exec_rc = -1;
static int adiag_exit_rc = -1;
static int adiag_mount_rc = -1;
static struct proc_dir_entry *adiag_pde;

static const char *adiag_type_name(u32 type)
{
	switch (type) {
	case ADIAG_EXEC: return "EXEC";
	case ADIAG_EXIT: return "EXIT";
	case ADIAG_MOUNT: return "MOUNT";
	default: return "UNKNOWN";
	}
}

static void adiag_store(u32 type, s32 pid, s32 old_pid, long ret,
			unsigned long flags, const char *comm,
			const char *name, const char *extra)
{
	struct adiag_ev *ev;
	unsigned long irq;
	u64 seq;

	spin_lock_irqsave(&adiag_lock, irq);
	seq = adiag_next_seq;
	ev = &adiag_ring[(seq - 1) % ADIAG_RING];
	memset(ev, 0, sizeof(*ev));
	ev->seq = seq;
	ev->mono_ns = ktime_get_mono_fast_ns();
	ev->type = type;
	ev->pid = pid;
	ev->old_pid = old_pid;
	ev->ret = ret;
	ev->flags = flags;
	strscpy(ev->comm, comm ? comm : "(null)", sizeof(ev->comm));
	strscpy(ev->name, name ? name : "(null)", sizeof(ev->name));
	strscpy(ev->extra, extra ? extra : "-", sizeof(ev->extra));
	adiag_next_seq++;
	if (adiag_next_seq > ADIAG_RING + 1)
		adiag_dropped++;
	spin_unlock_irqrestore(&adiag_lock, irq);
}

static void adiag_trace_exec(void *ignore, struct task_struct *p,
			     pid_t old_pid, struct linux_binprm *bprm)
{
	adiag_store(ADIAG_EXEC, p ? p->pid : 0, old_pid, 0, 0,
		    p ? p->comm : "(null)", bprm ? bprm->filename : "(null)", "-");
}

static void adiag_trace_exit(void *ignore, struct task_struct *p)
{
	adiag_store(ADIAG_EXIT, p ? p->pid : 0, 0, 0, 0,
		    p ? p->comm : "(null)", "-", "-");
}

struct adiag_mount_args {
	char dev[ADIAG_PATH];
	char type[48];
	unsigned long flags;
};

static int adiag_mount_entry(struct kretprobe_instance *ri, struct pt_regs *regs)
{
	struct adiag_mount_args *a = (struct adiag_mount_args *)ri->data;
	const char *dev = (const char *)regs_get_kernel_argument(regs, 0);
	const char *type = (const char *)regs_get_kernel_argument(regs, 2);
	unsigned long flags = (unsigned long)regs_get_kernel_argument(regs, 3);

	strscpy(a->dev, dev ? dev : "(null)", sizeof(a->dev));
	strscpy(a->type, type ? type : "(null)", sizeof(a->type));
	a->flags = flags;
	return 0;
}

static int adiag_mount_ret(struct kretprobe_instance *ri, struct pt_regs *regs)
{
	struct adiag_mount_args *a = (struct adiag_mount_args *)ri->data;
	long ret = regs_return_value(regs);

	adiag_store(ADIAG_MOUNT, current->pid, 0, ret, a->flags,
		    current->comm, a->dev, a->type);
	return 0;
}

static struct kretprobe adiag_mount_krp = {
	.kp.symbol_name = "path_mount",
	.entry_handler = adiag_mount_entry,
	.handler = adiag_mount_ret,
	.data_size = sizeof(struct adiag_mount_args),
	.maxactive = 32,
};

static void adiag_seq_header(struct seq_file *m)
{
	unsigned long irq;
	u64 next, dropped;
	int stored;

	spin_lock_irqsave(&adiag_lock, irq);
	next = adiag_next_seq;
	dropped = adiag_dropped;
	stored = min_t(u64, next - 1, ADIAG_RING);
	spin_unlock_irqrestore(&adiag_lock, irq);
	seq_puts(m, "# begonia_android_diag v1\n");
	seq_puts(m, "# evidence_semantics=exec_or_exit_or_mount_result_observed; exec_is_not_service_ready\n");
	seq_puts(m, "# any_absent_event_is_UNKNOWN_not_success\n");
	seq_printf(m, "META\tcapacity\t%d\n", ADIAG_RING);
	seq_printf(m, "META\tstored\t%d\n", stored);
	seq_printf(m, "META\tnext_seq\t%llu\n", next);
	seq_printf(m, "META\tdropped\t%llu\n", dropped);
	seq_printf(m, "META\tprobe_exec\t%s(%d)\n", adiag_exec_rc ? "FAILED" : "REGISTERED", adiag_exec_rc);
	seq_printf(m, "META\tprobe_exit\t%s(%d)\n", adiag_exit_rc ? "FAILED" : "REGISTERED", adiag_exit_rc);
	seq_printf(m, "META\tprobe_mount\t%s(%d)\n", adiag_mount_rc ? "FAILED" : "REGISTERED", adiag_mount_rc);
	seq_puts(m, "META\tbackend\tproc_only\n");
	seq_puts(m, "META\tsysfs_exported\t0\n");
	seq_puts(m, "META\tevent_producers\tsched_process_exec,sched_process_exit,kretprobe:path_mount\n");
	seq_puts(m, "META\treadiness_observable\t0\n");
	seq_puts(m, "META\tstage_identity_semantics\thost_heuristic_not_kernel_stage_report\n");
}

static void adiag_seq_event(struct seq_file *m, const struct adiag_ev *ev)
{
	seq_printf(m, "EVENT\t%llu\t%llu\t%s\t%d\t%d\t%s\t%s\t%s\t0x%lx\t%ld\n",
		   ev->seq, ev->mono_ns, adiag_type_name(ev->type), ev->pid,
		   ev->old_pid, ev->comm, ev->name, ev->extra, ev->flags, ev->ret);
}

static int adiag_show(struct seq_file *m, void *v)
{
	struct adiag_ev *snapshot;
	unsigned long irq;
	u64 first;
	int n = 0, i;

	adiag_seq_header(m);
	snapshot = kmalloc_array(ADIAG_RING, sizeof(*snapshot), GFP_KERNEL);
	if (!snapshot)
		return -ENOMEM;
	spin_lock_irqsave(&adiag_lock, irq);
	first = adiag_next_seq > ADIAG_RING ? adiag_next_seq - ADIAG_RING : 1;
	for (i = 0; i < ADIAG_RING; i++) {
		u64 seq = first + i;
		const struct adiag_ev *ev;
		if (seq >= adiag_next_seq)
			break;
		ev = &adiag_ring[(seq - 1) % ADIAG_RING];
		if (ev->seq != seq)
			continue;
		memcpy(&snapshot[n++], ev, sizeof(*ev));
	}
	spin_unlock_irqrestore(&adiag_lock, irq);
	for (i = 0; i < n; i++)
		adiag_seq_event(m, &snapshot[i]);
	kfree(snapshot);
	return 0;
}

static void adiag_dump_printk(struct work_struct *work)
{
	struct adiag_ev *snapshot;
	unsigned long irq;
	u64 first, next_seq, dropped;
	int n = 0, i;

	snapshot = kmalloc_array(ADIAG_DUMP_LAST, sizeof(*snapshot), GFP_KERNEL);
	if (!snapshot)
		return;
	spin_lock_irqsave(&adiag_lock, irq);
	first = adiag_next_seq > ADIAG_RING ? adiag_next_seq - ADIAG_RING : 1;
	next_seq = adiag_next_seq;
	dropped = adiag_dropped;
	for (i = 0; i < ADIAG_RING; i++) {
		u64 seq = first + i;
		const struct adiag_ev *ev;
		if (seq >= next_seq)
			break;
		ev = &adiag_ring[(seq - 1) % ADIAG_RING];
		if (ev->seq != seq)
			continue;
		if (n < ADIAG_DUMP_LAST)
			memcpy(&snapshot[n++], ev, sizeof(*ev));
		else {
			/* keep the newest ADIAG_DUMP_LAST in ring order */
			memmove(&snapshot[0], &snapshot[1], sizeof(snapshot[0]) * (ADIAG_DUMP_LAST - 1));
			memcpy(&snapshot[ADIAG_DUMP_LAST - 1], ev, sizeof(*ev));
		}
	}
	spin_unlock_irqrestore(&adiag_lock, irq);
	pr_info("BEGONIA_ANDROID_DIAG_DUMP_BEGIN count=%d next_seq=%llu dropped=%llu probe_exec=%d probe_exit=%d probe_mount=%d\n",
		n, next_seq, dropped, adiag_exec_rc, adiag_exit_rc, adiag_mount_rc);
	for (i = 0; i < n; i++) {
		const struct adiag_ev *ev = &snapshot[i];
		pr_info("BEGONIA_ANDROID_DIAG_EVENT %llu %llu %s %d %d %s %s %s 0x%lx %ld\n",
			ev->seq, ev->mono_ns, adiag_type_name(ev->type), ev->pid,
			ev->old_pid, ev->comm, ev->name, ev->extra, ev->flags, ev->ret);
	}
	pr_info("BEGONIA_ANDROID_DIAG_DUMP_END\n");
	kfree(snapshot);
}

static DECLARE_DELAYED_WORK(adiag_dump_early, adiag_dump_printk);
static DECLARE_DELAYED_WORK(adiag_dump_late, adiag_dump_printk);

static int __init begonia_android_diag_init(void)
{
	adiag_exec_rc = register_trace_sched_process_exec(adiag_trace_exec, NULL);
	adiag_exit_rc = register_trace_sched_process_exit(adiag_trace_exit, NULL);
	adiag_mount_rc = register_kretprobe(&adiag_mount_krp);
	pr_info("BEGONIA_ANDROID_DIAG registered exec=%d exit=%d mount=%d\n",
		adiag_exec_rc, adiag_exit_rc, adiag_mount_rc);
	adiag_pde = proc_create_single("begonia_android_diag", 0444, NULL, adiag_show);
	if (!adiag_pde)
		pr_warn("BEGONIA_ANDROID_DIAG proc entry not created\n");
	schedule_delayed_work(&adiag_dump_early, msecs_to_jiffies(30000));
	schedule_delayed_work(&adiag_dump_late, msecs_to_jiffies(180000));
	return 0;
}
late_initcall(begonia_android_diag_init);
