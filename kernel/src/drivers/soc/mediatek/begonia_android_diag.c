// SPDX-License-Identifier: GPL-2.0-only
/*
 * Begonia Android independent boot observer (P6; extends P3-C.21 P5).
 * Real allowlisted observations: sched exec/exit, path_mount return, and the
 * GKI post-selinux-initialization vendor hook. EXEC is not READY. Service
 * REGISTERED is not observable; REGISTERED below names probe health only.
 * Legacy v1 EVENT/META output is preserved; #ADIAG2 lines add structured
 * evidence. Bounded printk records go through the EXISTING console backend.
 * No pstore backend or ramoops memory is touched; readback must validate CRC,
 * gaps and boot id. UDC rules in the shared header are an UNWIRED policy model.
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
#include <linux/errno.h>
#include <linux/random.h>
#include "begonia_android_diag_core.h"
#if defined(CONFIG_ANDROID_VENDOR_HOOKS) && defined(CONFIG_SECURITY_SELINUX)
#include <trace/hooks/selinux.h>
#endif
#if IS_ENABLED(CONFIG_BEGONIA_BOOT_STATE)
#include <linux/begonia_boot_state.h>
#endif

#define ADIAG_RING 512
#define ADIAG_PATH 96
#define ADIAG_DUMP_LAST 96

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
	u32 milestone;
	u32 state;
};

static DEFINE_SPINLOCK(adiag_lock);
static struct adiag_ev adiag_ring[ADIAG_RING];
static struct adiag_core adiag_core_state;
static u64 adiag_next_seq = 1;
static u64 adiag_dropped;
static u64 adiag_boot_id;
static u64 adiag_persist_next = 1;
static u64 adiag_persist_emitted;
static u64 adiag_persist_lost;
static int adiag_exec_rc = -1;
static int adiag_exit_rc = -1;
static int adiag_mount_rc = -1;
static int adiag_selinux_rc = -EOPNOTSUPP;
static struct proc_dir_entry *adiag_pde;
static void adiag_persist_work_fn(struct work_struct *work);
static DECLARE_WORK(adiag_persist_work, adiag_persist_work_fn);

static const char *adiag_type_name(u32 type)
{
	switch (type) {
	case ADIAG_KIND_EXEC: return "EXEC";
	case ADIAG_KIND_EXIT: return "EXIT";
	case ADIAG_KIND_MOUNT: return "MOUNT";
	case ADIAG_KIND_SELINUX_READY: return "SELINUX_READY";
	default: return "UNKNOWN";
	}
}

/* Caller holds adiag_lock. Fixed allowlisted tokens only; no caller pointers
 * or arbitrary command/path data are copied into diagnostic storage. */
static void adiag_append_locked(u32 kind, unsigned int m, unsigned int state,
				s32 pid, s32 old_pid, long ret,
				unsigned long flags, const char *comm,
				const char *name, const char *extra)
{
	struct adiag_ev *ev;
	u64 seq = adiag_next_seq;

	ev = &adiag_ring[(seq - 1) % ADIAG_RING];
	memset(ev, 0, sizeof(*ev));
	ev->seq = seq;
	ev->mono_ns = ktime_get_mono_fast_ns();
	ev->type = kind;
	ev->pid = pid;
	ev->old_pid = old_pid;
	ev->ret = ret;
	ev->flags = flags;
	ev->milestone = m;
	ev->state = state;
	strscpy(ev->comm, comm ? comm : "unknown", sizeof(ev->comm));
	strscpy(ev->name, name ? name : "(none)", sizeof(ev->name));
	strscpy(ev->extra, extra ? extra : "-", sizeof(ev->extra));
	adiag_next_seq++;
	if (adiag_next_seq > ADIAG_RING + 1)
		adiag_dropped++;
}

static void adiag_trace_exec(void *ignore, struct task_struct *p,
			     pid_t old_pid, struct linux_binprm *bprm)
{
	int m;
	unsigned long irq;
	unsigned int state;
	const char *safe;

	if (!p || !bprm || !bprm->filename)
		return;
	/* Only known startup identities pass; arbitrary paths, argv and env are
	 * never stored. Classification of init/app_process is explicitly heuristic. */
	m = adiag_classify_exec(bprm->filename, p->comm);
	if (m < 0)
		return;
	safe = adiag_safe_comm(p->comm);
	spin_lock_irqsave(&adiag_lock, irq);
	state = adiag_core_exec(&adiag_core_state, (unsigned int)m, p->pid);
	adiag_append_locked(ADIAG_KIND_EXEC, (unsigned int)m, state,
			   p->pid, old_pid, 0, 0,
			   adiag_text_equal(safe, "unclassified") ?
			   adiag_milestone_comm(m) : safe,
			   adiag_milestone_token(m), "-");
	spin_unlock_irqrestore(&adiag_lock, irq);
	schedule_work(&adiag_persist_work);
}

static void adiag_trace_exit(void *ignore, struct task_struct *p)
{
	int exit_code;
	unsigned int m;
	int found = 0;
	unsigned long irq;

	if (!p)
		return;
	exit_code = p->exit_code;
	spin_lock_irqsave(&adiag_lock, irq);
	/* Only previously matched startup candidate PIDs, never every task. */
	for (m = 0; m < ADIAG_M__COUNT; m++) {
		if (!adiag_core_exit(&adiag_core_state, m, p->pid, exit_code))
			continue;
		adiag_append_locked(ADIAG_KIND_EXIT, m,
				   adiag_core_state.track[m].status,
				   p->pid, 0, (long)exit_code, 0,
				   adiag_milestone_comm(m), "-", "-");
		found = 1;
	}
	spin_unlock_irqrestore(&adiag_lock, irq);
	if (found)
		schedule_work(&adiag_persist_work);
}

struct adiag_mount_args {
	unsigned long flags;
	char type[16];
	s32 pid;
};

static int adiag_mount_entry(struct kretprobe_instance *ri, struct pt_regs *regs)
{
	struct adiag_mount_args *a = (struct adiag_mount_args *)ri->data;
	const char *type = (const char *)regs_get_kernel_argument(regs, 2);

	/* Never copy dev_name, mountpoint, data_page, options or userspace pointers. */
	a->flags = (unsigned long)regs_get_kernel_argument(regs, 3);
	a->pid = current->pid;
	strscpy(a->type, adiag_safe_mount_type(type), sizeof(a->type));
	return 0;
}

static int adiag_mount_ret(struct kretprobe_instance *ri, struct pt_regs *regs)
{
	struct adiag_mount_args *a = (struct adiag_mount_args *)ri->data;
	unsigned long irq;
	unsigned int st;
	long ret = regs_return_value(regs);

	if (a->pid != 1)
		return 0;
	spin_lock_irqsave(&adiag_lock, irq);
	if (!adiag_core_mount_eligible(&adiag_core_state, a->pid, "init")) {
		spin_unlock_irqrestore(&adiag_lock, irq);
		return 0;
	}
	st = adiag_core_mount_result(&adiag_core_state, (int)ret);
	adiag_append_locked(ADIAG_KIND_MOUNT, ADIAG_M_FIRST_STAGE_MOUNT, st,
			   a->pid, 0, ret, a->flags, "init",
			   "mount-source-redacted", a->type);
	spin_unlock_irqrestore(&adiag_lock, irq);
	schedule_work(&adiag_persist_work);
	return 0;
}

static struct kretprobe adiag_mount_krp = {
	.kp.symbol_name = "path_mount",
	.entry_handler = adiag_mount_entry,
	.handler = adiag_mount_ret,
	.data_size = sizeof(struct adiag_mount_args),
	.maxactive = 32,
};

#if defined(CONFIG_ANDROID_VENDOR_HOOKS) && defined(CONFIG_SECURITY_SELINUX)
/* GKI calls this just after selinux_mark_initialized() on first policy commit.
 * Positive kernel evidence, not an exec heuristic. Restricted hooks cannot be
 * unregistered; this driver is bool/built-in. */
static void adiag_trace_selinux_ready(void *ignore,
				      const struct selinux_state *state)
{
	unsigned long irq;
	unsigned int st;

	spin_lock_irqsave(&adiag_lock, irq);
	st = adiag_core_selinux_ready(&adiag_core_state);
	adiag_append_locked(ADIAG_KIND_SELINUX_READY, ADIAG_M_SELINUX_INIT, st,
			   current ? current->pid : 0, 0, 0, 0, "init", "-",
			   "policy-initialized");
	spin_unlock_irqrestore(&adiag_lock, irq);
	schedule_work(&adiag_persist_work);
}
#endif

static u32 adiag_fnv1a(const char *s, size_t len)
{
	u32 h = 2166136261u;
	size_t i;

	for (i = 0; i < len; i++) {
		h ^= (u8)s[i];
		h *= 16777619u;
	}
	return h;
}

/* Existing printk console only. Bounded console storage can overwrite or tear
 * records; absence or damage is never success. */
static void adiag_emit_console(const struct adiag_ev *ev)
{
	char payload[320];
	u32 hash;
	int n = scnprintf(payload, sizeof(payload),
		"boot=%016llx seq=%llu mono_ns=%llu kind=%s milestone=%s state=%s pid=%d old_pid=%d comm=%s name=%s extra=%s flags=0x%lx ret=%ld",
		adiag_boot_id, ev->seq, ev->mono_ns, adiag_type_name(ev->type),
		adiag_milestone_name(ev->milestone), adiag_state_name(ev->state),
		ev->pid, ev->old_pid, ev->comm, ev->name, ev->extra,
		ev->flags, ev->ret);

	if (n <= 0 || n >= (int)sizeof(payload))
		return;
	hash = adiag_fnv1a(payload, (size_t)n);
	pr_info("BEGONIA_ANDROID_DIAG_V2 %s fnv1a=%08x\n", payload, hash);
}

/* Bounded stack, no allocation. Ring entries overwritten before printk are
 * counted as gaps and never emitted as observations. Actual console-zone
 * overwrite is only detectable on readback via checksum/sequence gaps. */
static void adiag_persist_work_fn(struct work_struct *work)
{
	for (;;) {
		struct adiag_ev ev;
		unsigned long irq;
		u64 seq, next;
		int valid = 0;

		spin_lock_irqsave(&adiag_lock, irq);
		next = adiag_next_seq;
		if (adiag_persist_next >= next) {
			spin_unlock_irqrestore(&adiag_lock, irq);
			break;
		}
		seq = adiag_persist_next++;
		if (seq < next) {
			struct adiag_ev *slot = &adiag_ring[(seq - 1) % ADIAG_RING];

			if (slot->seq == seq) {
				ev = *slot;
				valid = 1;
				adiag_persist_emitted++;
			} else {
				adiag_persist_lost++;
			}
		}
		spin_unlock_irqrestore(&adiag_lock, irq);
		if (valid)
			adiag_emit_console(&ev);
	}
}

static void adiag_producer_line(struct seq_file *m, const char *name, int rc)
{
	seq_printf(m, "#ADIAG2\tPRODUCER\t%s\t%s\t%d\n", name,
		   rc == 0 ? "REGISTERED" : "FAILED", rc);
}

static void adiag_seq_header(struct seq_file *m)
{
	struct adiag_core core_copy;
	unsigned long irq;
	u64 next, dropped, pnext, pemitted, plost, boot;
	unsigned int i;
	int stored;

	spin_lock_irqsave(&adiag_lock, irq);
	core_copy = adiag_core_state;
	next = adiag_next_seq;
	dropped = adiag_dropped;
	pnext = adiag_persist_next;
	pemitted = adiag_persist_emitted;
	plost = adiag_persist_lost;
	boot = adiag_boot_id;
	stored = min_t(u64, next - 1, ADIAG_RING);
	spin_unlock_irqrestore(&adiag_lock, irq);

	/* Legacy v1 preamble/keys/values preserved for existing readers. */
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
	/* v2 additive META keys; old parser accepts extra keys. */
	seq_printf(m, "META\tformat_version\t%d\n", ADIAG_CORE_SCHEMA);
	seq_printf(m, "META\tboot_id\t%016llx\n", boot);
	seq_printf(m, "META\tprobe_selinux\t%s(%d)\n", adiag_selinux_rc ? "FAILED" : "REGISTERED", adiag_selinux_rc);
	seq_printf(m, "META\tpersist_next_seq\t%llu\n", pnext);
	seq_printf(m, "META\tpersist_emitted\t%llu\n", pemitted);
	seq_printf(m, "META\tpersist_overwritten_before_printk\t%llu\n", plost);
	seq_printf(m, "META\ttracking_overflows\t%u\n", core_copy.tracking_overflows);
	seq_puts(m, "META\tservice_readiness_observable\t0\n");
	seq_puts(m, "META\tselinux_policy_ready_observable\t1_via_gki_vendor_hook_when_registered\n");
	seq_puts(m, "META\tbackend_v2\tring_plus_best_effort_existing_printk_console\n");
	seq_puts(m, "META\tpersistent_backend_registered_by_driver\t0\n");
	seq_puts(m, "META\tudc_runtime_arbitration\tNOT_WIRED_policy_model_only\n");
	seq_puts(m, "#ADIAG2\tSCHEMA\t2\n");
	seq_puts(m, "#ADIAG2\tSEMANTICS\tREGISTERED=probe_only;EXECUTED=image_replaced_not_userspace_or_service;EXITED=tracked_pid_exit_not_success;READY=selinux_policy_initialized_or_one_successful_eligible_mount;BLOCKED=negative_mount_result_for_that_operation;UNKNOWN=missing_or_inconclusive;service_registration_not_observed\n");
	adiag_producer_line(m, "sched_process_exec", adiag_exec_rc);
	adiag_producer_line(m, "sched_process_exit", adiag_exit_rc);
	adiag_producer_line(m, "kretprobe:path_mount", adiag_mount_rc);
	adiag_producer_line(m, "android_rvh_selinux_is_initialized", adiag_selinux_rc);
	for (i = 0; i < ADIAG_M__COUNT; i++) {
		const struct adiag_milestone_track *t = &core_copy.track[i];

		seq_printf(m, "#ADIAG2\tSTATE\t%s\t%s\texecuted=%u\texited=%u\texited_nonzero=%u\tready_evidence=%u\tblocked_evidence=%u\tactive=%u\tcapacity_evictions=%u\tlast_pid=%d\tlast_ret=%d\tbasis=%s\n",
			   adiag_milestone_name(i), adiag_state_name(t->status),
			   t->executed, t->exited, t->exited_nonzero,
			   t->ready_evidence, t->blocked_evidence, t->active_count,
			   t->capacity_evictions, t->last_pid, t->last_ret,
			   adiag_milestone_basis(i));
	}
}

/* Legacy 11-column raw lines: only original three kinds, exact old format. */
static void adiag_seq_event(struct seq_file *m, const struct adiag_ev *ev)
{
	seq_printf(m, "EVENT\t%llu\t%llu\t%s\t%d\t%d\t%s\t%s\t%s\t0x%lx\t%ld\n",
		   ev->seq, ev->mono_ns, adiag_type_name(ev->type), ev->pid,
		   ev->old_pid, ev->comm, ev->name, ev->extra, ev->flags, ev->ret);
}

static void adiag_seq_v2_event(struct seq_file *m, const struct adiag_ev *ev)
{
	seq_printf(m, "#ADIAG2\tREC\t%llu\t%llu\t%s\t%s\t%s\t%d\t%d\t%s\t%s\t%s\t0x%lx\t%ld\n",
		   ev->seq, ev->mono_ns, adiag_type_name(ev->type),
		   adiag_milestone_name(ev->milestone), adiag_state_name(ev->state),
		   ev->pid, ev->old_pid, ev->comm, ev->name, ev->extra,
		   ev->flags, ev->ret);
}

static int adiag_show(struct seq_file *m, void *v)
{
	struct adiag_ev *snapshot;
	unsigned long irq;
	u64 first;
	int n = 0, i, raw = 0;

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
	for (i = 0; i < n; i++) {
		if (snapshot[i].type <= ADIAG_KIND_MOUNT) {
			adiag_seq_event(m, &snapshot[i]);
			raw++;
		}
		adiag_seq_v2_event(m, &snapshot[i]);
	}
	seq_printf(m, "#ADIAG2\tREAD_COMPLETE\traw_events=%d\tv2_records=%d\twindow_gaps_possible=%llu\n",
		   raw, n, adiag_dropped);
	kfree(snapshot);
	return 0;
}

/* Preserve bounded legacy printk snapshots at 30 s and 180 s. */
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
		if (ev->seq != seq || ev->type > ADIAG_KIND_MOUNT)
			continue;
		if (n < ADIAG_DUMP_LAST) {
			memcpy(&snapshot[n++], ev, sizeof(*ev));
		} else {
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
	adiag_core_init(&adiag_core_state);
	adiag_boot_id = get_random_u64();
	adiag_exec_rc = register_trace_sched_process_exec(adiag_trace_exec, NULL);
	adiag_exit_rc = register_trace_sched_process_exit(adiag_trace_exit, NULL);
	adiag_mount_rc = register_kretprobe(&adiag_mount_krp);
#if defined(CONFIG_ANDROID_VENDOR_HOOKS) && defined(CONFIG_SECURITY_SELINUX)
	adiag_selinux_rc = register_trace_android_rvh_selinux_is_initialized(
					adiag_trace_selinux_ready, NULL);
#else
	adiag_selinux_rc = -EOPNOTSUPP;
#endif
	pr_info("BEGONIA_ANDROID_DIAG registered exec=%d exit=%d mount=%d selinux=%d\n",
		adiag_exec_rc, adiag_exit_rc, adiag_mount_rc, adiag_selinux_rc);
	adiag_pde = proc_create_single("begonia_android_diag", 0444, NULL, adiag_show);
	if (!adiag_pde)
		pr_warn("BEGONIA_ANDROID_DIAG proc entry not created\n");
#if IS_ENABLED(CONFIG_BEGONIA_BOOT_STATE)
	/* Export observer status only; never mark ANDROID_INIT READY from exec,
	 * one mount or SELinux initialization. */
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_ANDROID_INIT,
			       adiag_pde ? BEGONIA_BOOT_UNVERIFIED : BEGONIA_BOOT_FAILED,
			       adiag_pde ? 0 : -ENOENT,
			       "android_diag exec=%d exit=%d mount=%d selinux=%d; observation only, not init/service READY",
			       adiag_exec_rc, adiag_exit_rc, adiag_mount_rc,
			       adiag_selinux_rc);
#endif
	schedule_delayed_work(&adiag_dump_early, msecs_to_jiffies(30000));
	schedule_delayed_work(&adiag_dump_late, msecs_to_jiffies(180000));
	return 0;
}
late_initcall(begonia_android_diag_init);
