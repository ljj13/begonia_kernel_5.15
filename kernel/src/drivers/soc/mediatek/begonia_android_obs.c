// SPDX-License-Identifier: GPL-2.0-only
/*
 * Begonia P7 Android kernel-side observation runtime (A-line).
 *
 * Wires the observer into a real runtime path.  Producers:
 *   EXEC    sched_process_exec tracepoint      -> aobs_classify_exec()
 *   EXIT    sched_process_exit tracepoint      -> tracked-TGID lookup
 *   MOUNT   kretprobe on path_mount            -> mount POINT (d_path) +
 *           fs type + bounded source basename   -> aobs_classify_mount()
 *   READY   android_rvh_selinux_is_initialized -> SELINUX_INIT READY evidence
 *   REG     producer registration health only.  Service registration is
 *           NOT observable in 5.15 GKI (binder addService has no
 *           tracepoint); the stage table marks it userspace-only.
 *
 * Each event carries kind, stage, state, pid, tgid, comm (allowlisted),
 * ktime_get_boottime_ns(), a 64-byte bounded name and a lifecycle row
 * (first-seen / last-seen / count / first_seq / last_seq).  Storage is a
 * static 512-entry ring plus a 256-row lifecycle table under one spinlock;
 * no allocation on the probe path and no stack buffer > 512 B.
 *
 * Read-only exposure: /proc/begonia_android_obs (0444).  The legacy
 * /proc/begonia_android_diag node is untouched (separate translation unit).
 *
 * Persistence: the existing console ramoops.  Every event is re-emitted as
 * a bounded "BEGONIA_ANDROID_OBS_V1" printk record with FNV-1a from a
 * workqueue, and a kmsg_dump dumper re-prints the retained ring on
 * panic/oops/shutdown so the console zone carries it across a warm reset.
 * No new pstore backend, no memory reservation, no write path to userdata.
 */
#include <linux/begonia_android_io.h>
#include <linux/kernel.h>
#include <linux/init.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/spinlock.h>
#include <linux/ktime.h>
#include <linux/sched.h>
#include <linux/sched/task.h>
#include <linux/sched/signal.h>
#include <linux/binfmts.h>
#include <linux/dcache.h>
#include <linux/path.h>
#include <linux/mount.h>
#include <linux/string.h>
#include <linux/tracepoint.h>
#include <trace/events/sched.h>
#include <trace/events/task.h>
#include <linux/kprobes.h>
#include <linux/ptrace.h>
#include <linux/workqueue.h>
#include <linux/slab.h>
#include <linux/kmsg_dump.h>
#include <linux/errno.h>
#include <linux/random.h>
#include <linux/sort.h>
#include <linux/uaccess.h>
#include <linux/begonia_teei_frontend.h>
#include "begonia_android_obs_core.h"
#include "begonia_android_lineage.h"
#if defined(CONFIG_ANDROID_VENDOR_HOOKS) && defined(CONFIG_SECURITY_SELINUX)
#include <trace/hooks/selinux.h>
#endif

#define AOBS_PATH_BUF 256
#define AOBS_TRACK_MAX 64
#define AOBS_SRC_MAX 32
#define AOBS_SRC_READ_MAX 256
#define AOBS_TYPE_MAX 16

static DEFINE_SPINLOCK(aobs_lock);
static struct aobs_ring aobs_ringbuf;
static struct aobs_life_table aobs_life;
static struct aobs_stage_table aobs_stages;
static u64 aobs_boot_id;
static u64 aobs_emit_next = 1;
static u64 aobs_emit_emitted;
static u64 aobs_emit_lost;
static int aobs_exec_rc = -1;
static int aobs_exit_rc = -1;
static int aobs_mount_rc = -1;
static int aobs_selinux_rc = -EOPNOTSUPP;
static int aobs_kmsg_rc = -1;
static struct proc_dir_entry *aobs_pde;

/* Exit correlation: TGIDs that produced an allowlisted EXEC so the exit
 * handler only records startups we already classified (bounded, no alloc). */
struct aobs_track {
	pid_t tgid;
	u32 stage;
	u32 hits;
};
static struct aobs_track aobs_track[AOBS_TRACK_MAX];
static u32 aobs_track_used;
static u32 aobs_track_overflows;

static void aobs_persist_work_fn(struct work_struct *work);
static DECLARE_WORK(aobs_persist_work, aobs_persist_work_fn);

/* ------------------------------------------------------------------ */
/* Ring + lifecycle + stage fold (all under aobs_lock)                  */
/* ------------------------------------------------------------------ */

static u64 aobs_record_locked(unsigned int kind, unsigned int stage,
			      unsigned int state, u32 flags, int pid, int tgid,
			      int ret, const char *comm, const char *name)
{
	struct aobs_event ev;
	u64 seq = aobs_ringbuf.next_seq;

	aobs_event_encode(&ev, ktime_get_boottime_ns(), seq, kind, stage, state,
			  flags, pid, tgid, ret, comm, name);
	seq = aobs_ring_push(&aobs_ringbuf, &ev);
	aobs_life_update(&aobs_life, &ev);
	aobs_stage_fold(&aobs_stages, &ev);
	return seq;
}

/* comm is only ever a fixed startup identity, "(unclassified)" or "-". */
static const char *aobs_safe_comm(const char *comm)
{
	static const char *const ok[] = {
		"init", "init_second_stage", "init_user", "servicemanager",
		"hwservicemanager", "vold", "apexd", "surfaceflinger",
		"zygote", "zygote64", "system_server", "keymaster", "-",
	};
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(ok); i++)
		if (aobs_text_equal(comm, ok[i]))
			return comm;
	return "(unclassified)";
}

static void aobs_track_exec(pid_t tgid, unsigned int stage)
{
	unsigned int i;

	for (i = 0; i < aobs_track_used; i++) {
		if (aobs_track[i].tgid == tgid) {
			aobs_track[i].stage = stage;
			aobs_track[i].hits++;
			return;
		}
	}
	if (aobs_track_used >= AOBS_TRACK_MAX) {
		aobs_track_overflows++;
		return;
	}
	aobs_track[aobs_track_used].tgid = tgid;
	aobs_track[aobs_track_used].stage = stage;
	aobs_track[aobs_track_used].hits = 1;
	aobs_track_used++;
}

static u32 aobs_track_lookup(pid_t tgid)
{
	unsigned int i;

	for (i = 0; i < aobs_track_used; i++)
		if (aobs_track[i].tgid == tgid)
			return aobs_track[i].stage;
	return AOBS_ST__COUNT;		/* not tracked */
}

/* Forget a TGID so a later PID reuse cannot mis-attribute an exit. */
static void aobs_track_forget(pid_t tgid)
{
	unsigned int i;

	for (i = 0; i < aobs_track_used; i++) {
		if (aobs_track[i].tgid == tgid) {
			aobs_track[i] = aobs_track[aobs_track_used - 1];
			aobs_track_used--;
			return;
		}
	}
}

/* ------------------------------------------------------------------ */
/* Producers                                                           */
/* ------------------------------------------------------------------ */

/* Separate from the v1 EXEC ring: fork/rename do not replace an image. */
static struct al_table aobs_lineage;
static int aobs_fork_rc = -EOPNOTSUPP;
static int aobs_rename_rc = -EOPNOTSUPP;

static struct al_id aobs_id(struct task_struct *p)
{
	return (struct al_id){ task_tgid_nr(p), p->start_boottime };
}

static void aobs_lineage_work_fn(struct work_struct *work)
{
	struct al_summary s;
	unsigned long irq;

	spin_lock_irqsave(&aobs_lock, irq);
	s = aobs_lineage.summary;
	spin_unlock_irqrestore(&aobs_lock, irq);
	pr_info("BEGONIA_ANDROID_LINEAGE boot=%016llx app_exec=%u zygote_rename=%u server_rename=%u dropped=%u last_ns=%llu,%llu,%llu\n",
		aobs_boot_id, s.app.count, s.zygote.count, s.server.count,
		s.dropped, s.app.last_ns, s.zygote.last_ns, s.server.last_ns);
	if (s.server_exit.count)
		pr_info("BEGONIA_SERVER_LEADER_EXIT boot=%016llx n=%u last_ns=%llu raw=%d rename_to_exit_ns=%llu\n",
			aobs_boot_id, s.server_exit.count, s.server_exit.last_ns,
			s.last_exit_code, s.rename_to_exit_ns);
}
static DECLARE_WORK(aobs_lineage_work, aobs_lineage_work_fn);

static void aobs_trace_fork(void *ignore, struct task_struct *parent,
			    struct task_struct *child)
{
	unsigned long irq;

	if (!thread_group_leader(child) || task_ppid_nr(child) != task_tgid_nr(parent))
		return;
	spin_lock_irqsave(&aobs_lock, irq);
	al_fork(&aobs_lineage, aobs_id(parent->group_leader), aobs_id(child));
	spin_unlock_irqrestore(&aobs_lock, irq);
}

#ifdef CONFIG_BEGONIA_E9_OBS
#include "begonia_e9.h"

enum { E9_UI, E9_SF, E9_DISPLAY_COUNT };
static const char * const e9_display_labels[] = {
	"systemui_rename_hint", "surfaceflinger_exec",
};
static struct e9_display e9_displays[E9_DISPLAY_COUNT];

static void e9_display_summary(struct seq_file *m)
{
	unsigned long irq;
	unsigned int i;

	for (i = 0; i < E9_DISPLAY_COUNT; i++) {
		struct e9_display_stats s;

		spin_lock_irqsave(&aobs_lock, irq);
		s = e9_displays[i].stats;
		spin_unlock_irqrestore(&aobs_lock, irq);
		if (m)
			seq_printf(m, "META\te9_display_%s\tn=%llu,first_ns=%llu,last_ns=%llu,leader_exits=%llu,first_exit_ns=%llu,last_exit_ns=%llu,last_raw=%d,last_elapsed_ns=%llu,dropped=%llu\n",
				   e9_display_labels[i], s.starts.count, s.starts.first_ns,
				   s.starts.last_ns, s.exits.count, s.exits.first_ns,
				   s.exits.last_ns, s.last_raw, s.elapsed_ns, s.dropped);
		else if (s.starts.count)
			pr_notice_ratelimited("E9 display=%s n=%llu last_ns=%llu leader_exits=%llu last_exit_ns=%llu raw=%d elapsed_ns=%llu dropped=%llu\n",
					      e9_display_labels[i], s.starts.count,
					      s.starts.last_ns, s.exits.count, s.exits.last_ns,
					      s.last_raw, s.elapsed_ns, s.dropped);
	}
}

static void e9_display_work_fn(struct work_struct *work)
{
	e9_display_summary(NULL);
}
static DECLARE_WORK(e9_display_work, e9_display_work_fn);

static void e9_ui_rename(struct task_struct *p)
{
	struct task_struct *parent;
	unsigned long irq;
	bool hit = false;

	rcu_read_lock();
	parent = rcu_dereference(p->real_parent);
	spin_lock_irqsave(&aobs_lock, irq);
	if (e9_ui_parent(&aobs_lineage, aobs_id(parent->group_leader),
			 p->self_exec_id == p->parent_exec_id))
		hit = e9_display_start(&e9_displays[E9_UI], aobs_id(p),
				       ktime_get_boottime_ns());
	spin_unlock_irqrestore(&aobs_lock, irq);
	rcu_read_unlock();
	if (hit)
		schedule_work(&e9_display_work);
}
#endif

static void aobs_trace_rename(void *ignore, struct task_struct *p, const char *name)
{
	unsigned long irq;
	int ppid;
	bool hit;

	/* __set_task_comm also runs during exec, before sched_process_exec. */
	if (p != current || !thread_group_leader(p) || p->in_execve)
		return;
#ifdef CONFIG_BEGONIA_E9_OBS
	if (e9_ui_name(name)) {
		e9_ui_rename(p);
		return;
	}
#endif
	if (strcmp(name, "zygote") && strcmp(name, "zygote64") &&
	    strcmp(name, "system_server"))
		return;
	ppid = task_ppid_nr(p);
	spin_lock_irqsave(&aobs_lock, irq);
	hit = al_rename(&aobs_lineage, aobs_id(p), ppid, name, ktime_get_boottime_ns());
	spin_unlock_irqrestore(&aobs_lock, irq);
	if (hit)
		schedule_work(&aobs_lineage_work);
}

#ifdef CONFIG_BEGONIA_E9_OBS
#include <linux/bitmap.h>
#include <linux/ratelimit.h>
#include <linux/reboot.h>
#include <linux/begonia_e9_failure.h>
#include <uapi/linux/mount.h>
#include "begonia_e9_mount.h"

static struct e9_mount_row e9_mounts[ARRAY_SIZE(e9_targets)];

static void e9_note_mount(int tgid, const char *point, unsigned long flags, int rc)
{
	int id = e9_target(tgid, point, flags);
	unsigned long irq;
	bool emit;
	u64 now;

	if (id < 0)
		return;
	spin_lock_irqsave(&aobs_lock, irq);
	now = ktime_get_boottime_ns();
	emit = e9_update(&e9_mounts[id], rc, now);
	spin_unlock_irqrestore(&aobs_lock, irq);
	if (emit)
		pr_notice("E9 init_mount=%s rc=%d ns=%llu\n", e9_targets[id], rc, now);
}

/* Reserve one notice per label per boot even during an init restart storm. */
static const char * const e9_steps[E9_PHASES] = { "creds", "open", "security", "image" };
static struct e9_failure e9_errors[ARRAY_SIZE(e9_names)][E9_PHASES];
static struct e9_launch e9_launches[ARRAY_SIZE(e9_names)];

void e9_exec_failure(const char *path, enum e9_phase phase, int rc, bool fatal)
{
	unsigned long flags;
	bool emit;
	u64 ns;
	int id;

	if ((unsigned int)phase >= E9_PHASES || rc >= 0 ||
	    (task_tgid_nr(current) != 1 && task_ppid_nr(current) != 1))
		return;
	id = e9_index(path);
	if (id < 0)
		return;
	spin_lock_irqsave(&aobs_lock, flags);
	ns = ktime_get_boottime_ns();
	emit = e9_fail_update(&e9_errors[id][phase], rc, fatal, ns);
	e9_launches[id].pending = true;
	spin_unlock_irqrestore(&aobs_lock, flags);
	if (emit)
		pr_notice("E9 exec_fail=%s phase=%s rc=%d past_commit=%d ns=%llu\n",
			  e9_names[id].label, e9_steps[phase], rc, fatal, ns);
}

static void e9_show_errors(struct seq_file *m)
{
	unsigned long flags;
	unsigned int i, j;

	for (i = 0; i < ARRAY_SIZE(e9_names); i++) {
		struct e9_launch launch;

		spin_lock_irqsave(&aobs_lock, flags);
		launch = e9_launches[i];
		spin_unlock_irqrestore(&aobs_lock, flags);
		if (launch.count || launch.pending)
			seq_printf(m, "META\te9_launch_%s\tn=%llu,first_ns=%llu,last_ns=%llu,after_failure=%llu,pending=%u\n",
				   e9_names[i].label, launch.count, launch.first_ns,
				   launch.last_ns, launch.after_failure, launch.pending);
		for (j = 0; j < E9_PHASES; j++) {
			struct e9_failure row;

			spin_lock_irqsave(&aobs_lock, flags);
			row = e9_errors[i][j];
			spin_unlock_irqrestore(&aobs_lock, flags);
			if (row.count)
				seq_printf(m, "META\te9_fail_%s_%s\tn=%llu,first_ns=%llu,first_rc=%d,last_ns=%llu,last_rc=%d,past_commit=%llu\n",
					   e9_names[i].label, e9_steps[j], row.count,
					   row.first_ns, row.first_rc, row.last_ns,
					   row.last_rc, row.past_commit);
		}
	}
}

static DEFINE_RATELIMIT_STATE(e9_repeats, DEFAULT_RATELIMIT_INTERVAL,
			      DEFAULT_RATELIMIT_BURST);

static int e9_reboot(struct notifier_block *nb, unsigned long action, void *data)
{
	const char *kind = action == SYS_POWER_OFF ? "poweroff" :
		action == SYS_HALT ? "halt" : action == SYS_RESTART ? "restart" : "other";

	pr_notice("E9 shutdown=%s pid1=%u reason=%s ns=%llu\n", kind,
		  task_tgid_nr(current) == 1,
		  action == SYS_RESTART ? e9_reason(data) : "unavailable",
		  ktime_get_boottime_ns());
	return NOTIFY_DONE;
}

static struct notifier_block e9_nb = { .notifier_call = e9_reboot };
#endif

static void aobs_trace_exec(void *ignore, struct task_struct *p,
			    pid_t old_pid, struct linux_binprm *bprm)
{
	int stage;
	unsigned long irq;
	const char *comm;
	char pathbuf[AOBS_PATH_BUF];

	int ppid;
	bool hit;

	if (!p)
		return;
	ppid = task_ppid_nr(p);
	spin_lock_irqsave(&aobs_lock, irq);
	aobs_track_forget(task_tgid_nr(p));
#ifdef CONFIG_BEGONIA_E9_OBS
	e9_display_forget(&e9_displays[E9_UI], task_tgid_nr(p));
	e9_display_forget(&e9_displays[E9_SF], task_tgid_nr(p));
	if (e9_sf_exec(ppid, bprm ? bprm->filename : NULL) &&
	    e9_display_start(&e9_displays[E9_SF], aobs_id(p), ktime_get_boottime_ns()))
		schedule_work(&e9_display_work);
#endif
	hit = al_exec(&aobs_lineage, aobs_id(p), ppid,
		      bprm ? bprm->filename : NULL, ktime_get_boottime_ns());
	spin_unlock_irqrestore(&aobs_lock, irq);
	if (hit)
		schedule_work(&aobs_lineage_work);
	if (!bprm || !bprm->filename)
		return;
	/* bprm->filename is the kernel's copy of the path; take a bounded
	 * prefix only.  argv/env are never touched. */
	if (aobs_copy_trunc(pathbuf, sizeof(pathbuf), bprm->filename) == 0)
		return;
#ifdef CONFIG_BEGONIA_E9_OBS
	{
		int id = e9_index(bprm->filename);

		if (id >= 0 && (task_tgid_nr(p) == 1 || ppid == 1)) {
			u64 ns;
			bool first;

			spin_lock_irqsave(&aobs_lock, irq);
			ns = ktime_get_boottime_ns();
			first = e9_launch_update(&e9_launches[id], ns);
			spin_unlock_irqrestore(&aobs_lock, irq);
			if (first || __ratelimit(&e9_repeats))
				pr_notice("E9 exec=%s pid=%d ppid=%d ns=%llu\n",
					  e9_names[id].label, task_tgid_nr(p), ppid, ns);
		}
	}
#endif
	stage = aobs_classify_exec(pathbuf, p->comm);
	if (stage < 0)
		return;
	comm = aobs_safe_comm(p->comm);
	spin_lock_irqsave(&aobs_lock, irq);
	aobs_track_exec(task_tgid_nr(p), (unsigned int)stage);
	aobs_record_locked(AOBS_KIND_EXEC, (unsigned int)stage, AOBS_EXECUTED,
			   0, task_pid_nr(p), task_tgid_nr(p), 0, comm, pathbuf);
	spin_unlock_irqrestore(&aobs_lock, irq);
	schedule_work(&aobs_persist_work);
}

static void aobs_trace_exit(void *ignore, struct task_struct *p)
{
	unsigned long irq;
	u32 stage;
	int exit_code;
	pid_t tgid;
	const char *comm;

	if (!p)
		return;
	tgid = task_tgid_nr(p);
	exit_code = p->exit_code;
	spin_lock_irqsave(&aobs_lock, irq);
	if (task_pid_nr(p) == tgid) {
#ifdef CONFIG_BEGONIA_E9_OBS
		u64 now = ktime_get_boottime_ns();

		if (e9_display_exit(&e9_displays[E9_UI], aobs_id(p), exit_code, now) ||
		    e9_display_exit(&e9_displays[E9_SF], aobs_id(p), exit_code, now))
			schedule_work(&e9_display_work);
#endif
		if (al_server_exit(&aobs_lineage, aobs_id(p), exit_code,
				   ktime_get_boottime_ns()))
			schedule_work(&aobs_lineage_work);
		al_forget(&aobs_lineage, tgid);
	}
	stage = aobs_track_lookup(tgid);
	if (stage == AOBS_ST__COUNT) {
		spin_unlock_irqrestore(&aobs_lock, irq);
		return;
	}
	/* Only the group leader's exit is a process exit; a thread exit
	 * leaves the stage state unchanged. */
	if (task_pid_nr(p) != tgid) {
		spin_unlock_irqrestore(&aobs_lock, irq);
		return;
	}
	comm = aobs_safe_comm(p->comm);
	aobs_record_locked(AOBS_KIND_EXIT, stage, AOBS_EXITED, 0,
			   task_pid_nr(p), tgid, exit_code, comm, "-");
	aobs_track_forget(tgid);
	spin_unlock_irqrestore(&aobs_lock, irq);
	schedule_work(&aobs_persist_work);
}

/* Mount observation.  path_mount(dev_name, path, type_page, flags, data_page):
 *   regs arg 0 = dev_name (kernel string for every in-tree caller: the mount
 *                syscall passes kstrdup(kernel_dev), init callers pass kernel
 *                literals; copied with a fault-tolerant kernel nofault read),
 *   arg 1 = struct path * (kernel; resolved with d_path in process ctx),
 *   arg 2 = type_page (kernel page from strndup_user; safe),
 *   arg 3 = flags.
 * Only the mount POINT, fs type, source basename and MS_* flags are observed.
 * The source is bounded twice: the nofault read stops at AOBS_SRC_READ_MAX
 * bytes including NUL, then only its basename is stored in AOBS_SRC_MAX bytes.
 * The kretprobe data area carries them to the return handler; nothing is
 * written. */
struct aobs_mount_args {
	unsigned long flags;
	s32 pid;
	s32 tgid;
	char type[AOBS_TYPE_MAX];
	char point[AOBS_PATH_BUF];
	char src[AOBS_SRC_MAX];
	char comm[AOBS_COMM_MAX];
};

static int aobs_mount_entry(struct kretprobe_instance *ri, struct pt_regs *regs)
{
	struct aobs_mount_args *a = (struct aobs_mount_args *)ri->data;
	const char *type = (const char *)regs_get_kernel_argument(regs, 2);
	struct path *path = (struct path *)regs_get_kernel_argument(regs, 1);
	const char *dev_name = (const char *)regs_get_kernel_argument(regs, 0);
	char raw[AOBS_SRC_READ_MAX];
	char *rp;
	long n;

	a->flags = (unsigned long)regs_get_kernel_argument(regs, 3);
	a->pid = task_pid_nr(current);
	a->tgid = task_tgid_nr(current);
	a->type[0] = '\0';
	a->point[0] = '\0';
	a->src[0] = '\0';
	aobs_copy_trunc(a->comm, sizeof(a->comm), aobs_safe_comm(current->comm));
	if (type)
		aobs_copy_trunc(a->type, sizeof(a->type), type);
	/* The source is only an observation hint, not a mount decision.  A
	 * failed or truncated read leaves an empty source, never a fault. */
	raw[0] = '\0';
	if (dev_name) {
		n = strncpy_from_kernel_nofault(raw, dev_name, sizeof(raw));
		if (n >= 0) {
			raw[sizeof(raw) - 1] = '\0';
			aobs_copy_trunc(a->src, sizeof(a->src), aobs_basename(raw));
		}
	}
	/* d_path() takes rcu_read_lock() itself and runs in process context
	 * here; a failure simply leaves point empty (-> UNKNOWN, no event). */
	if (path) {
		rp = d_path(path, a->point, sizeof(a->point));
		if (IS_ERR(rp)) {
			a->point[0] = '\0';
		} else if (rp != a->point) {
			/* d_path fills from the end of the buffer; move the
			 * result to the front with a bounded copy. */
			size_t len = aobs_strlen(rp);

			if (len >= sizeof(a->point))
				len = sizeof(a->point) - 1;
			memmove(a->point, rp, len);
			a->point[len] = '\0';
		}
	}
	return 0;
}

static int aobs_mount_ret(struct kretprobe_instance *ri, struct pt_regs *regs)
{
	struct aobs_mount_args *a = (struct aobs_mount_args *)ri->data;
	unsigned long irq;
	long ret = regs_return_value(regs);
	int stage;

	if (a->point[0] == '\0')
		return 0;
#ifdef CONFIG_BEGONIA_E9_OBS
	e9_note_mount(a->tgid, a->point, a->flags, (int)ret);
#endif
	stage = aobs_classify_mount(a->point, a->type, a->src);
	if (stage < 0) {
		u32 tracked;

		/* The existing vocabulary also has first-stage mount.  Attribute
		 * only mounts without a more specific P7 target when the caller
		 * TGID is still in the observed first-stage init state.  This is
		 * kernel evidence from EXEC /init plus path_mount, not a guess
		 * from the mount point name. */
		spin_lock_irqsave(&aobs_lock, irq);
		tracked = aobs_track_lookup(a->tgid);
		spin_unlock_irqrestore(&aobs_lock, irq);
		if (tracked != AOBS_ST_FIRST_STAGE_INIT)
			return 0;
		stage = AOBS_ST_FIRST_STAGE_MOUNT;
	}
	spin_lock_irqsave(&aobs_lock, irq);
	aobs_record_locked(AOBS_KIND_MOUNT, (unsigned int)stage,
			   ret == 0 ? AOBS_READY : AOBS_BLOCKED,
			   (u32)a->flags, a->pid, a->tgid, (int)ret, a->comm,
			   a->point);
	spin_unlock_irqrestore(&aobs_lock, irq);
	schedule_work(&aobs_persist_work);
	return 0;
}

static struct kretprobe aobs_mount_krp = {
	.kp.symbol_name = "path_mount",
	.entry_handler = aobs_mount_entry,
	.handler = aobs_mount_ret,
	.data_size = sizeof(struct aobs_mount_args),
	.maxactive = 32,
};

#if defined(CONFIG_ANDROID_VENDOR_HOOKS) && defined(CONFIG_SECURITY_SELINUX)
/* GKI calls this just after selinux_mark_initialized() on the first policy
 * commit: positive kernel evidence, not an exec heuristic. */
static void aobs_trace_selinux_ready(void *ignore,
				     const struct selinux_state *state)
{
	unsigned long irq;

	spin_lock_irqsave(&aobs_lock, irq);
	aobs_record_locked(AOBS_KIND_SELINUX_READY, AOBS_ST_SELINUX_INIT,
			   AOBS_READY, 0, task_pid_nr(current),
			   task_tgid_nr(current), 0,
			   aobs_safe_comm(current->comm), "policy-initialized");
	spin_unlock_irqrestore(&aobs_lock, irq);
	schedule_work(&aobs_persist_work);
}
#endif

/* Producer registration health: recorded as REGISTERED events with the
 * stage set to AOBS_ST_NONE.  The state column says REGISTERED (probe),
 * the comm is the literal "observer", and the stage fold ignores these
 * rows.  SERVICE_REGISTERED remains userspace-only and is never inferred. */
static void aobs_record_producer(const char *name, int rc)
{
	unsigned long irq;

	spin_lock_irqsave(&aobs_lock, irq);
	aobs_record_locked(AOBS_KIND_REGISTERED, AOBS_ST_NONE,
			   rc == 0 ? AOBS_REGISTERED : AOBS_UNKNOWN, 0,
			   0, 0, rc, "observer", name);
	spin_unlock_irqrestore(&aobs_lock, irq);
}

/* ------------------------------------------------------------------ */
/* Persistence: existing printk console (-> console ramoops)            */
/* ------------------------------------------------------------------ */

static u32 aobs_payload_hash(const char *s, size_t len)
{
	return aobs_fnv1a(s, len);
}

/* Bounded record; the ring copy is validated (crc) before it is printed.
 * Console-zone overwrite/tearing is detectable on readback by crc/seq gaps. */
static void aobs_emit_console(const struct aobs_event *ev)
{
	char payload[320];
	u32 hash;
	int n;

	if (aobs_event_decode(ev) != 0)
		return;
	n = scnprintf(payload, sizeof(payload),
		"boot=%016llx seq=%llu boot_ns=%llu kind=%s stage=%s state=%s pid=%d tgid=%d comm=%s name=%s flags=0x%x ret=%d",
		aobs_boot_id, ev->seq, ev->boot_ns, aobs_kind_name(ev->kind),
		aobs_stage_name(ev->stage), aobs_state_name(ev->state),
		ev->pid, ev->tgid, ev->comm, ev->name, ev->flags, ev->ret);
	if (n <= 0 || n >= (int)sizeof(payload))
		return;
	hash = aobs_payload_hash(payload, (size_t)n);
	pr_info("BEGONIA_ANDROID_OBS_V1 %s fnv1a=%08x\n", payload, hash);
}

static void aobs_emit_upto(u64 next)
{
	for (;;) {
		struct aobs_event ev;
		unsigned long irq;
		u64 seq;
		int valid = 0;

		spin_lock_irqsave(&aobs_lock, irq);
		if (aobs_emit_next >= next) {
			spin_unlock_irqrestore(&aobs_lock, irq);
			break;
		}
		seq = aobs_emit_next++;
		valid = aobs_ring_get_seq(&aobs_ringbuf, seq, &ev);
		if (valid)
			aobs_emit_emitted++;
		else
			aobs_emit_lost++;
		spin_unlock_irqrestore(&aobs_lock, irq);
		if (valid)
			aobs_emit_console(&ev);
	}
}

static void aobs_persist_work_fn(struct work_struct *work)
{
	unsigned long irq;
	u64 next;

	spin_lock_irqsave(&aobs_lock, irq);
	next = aobs_ringbuf.next_seq;
	spin_unlock_irqrestore(&aobs_lock, irq);
	aobs_emit_upto(next);
}

/* kmsg_dump: re-print the retained ring into the console zone on
 * panic/oops/shutdown so a warm reset still carries the last events.  No
 * allocation, no console locks taken here beyond printk's own. */
static void aobs_kmsg_dumper(struct kmsg_dumper *dumper,
			     enum kmsg_dump_reason reason)
{
	struct aobs_event ev;
	unsigned long irq;
	u64 stored, first, i;
	u64 seq0, seq1, ns0, ns1;

	/* Panic may have stopped the lock owner. */
	if (!spin_trylock_irqsave(&aobs_lock, irq))
		return;
	stored = aobs_ring_stored(&aobs_ringbuf);
	first = aobs_ring_first(&aobs_ringbuf);
	seq0 = first;
	seq1 = first + stored - 1;
	ns0 = stored ? aobs_ringbuf.ev[(first - 1) % AOBS_RING].boot_ns : 0;
	ns1 = stored ? aobs_ringbuf.ev[(seq1 - 1) % AOBS_RING].boot_ns : 0;
	spin_unlock_irqrestore(&aobs_lock, irq);

	pr_info("BEGONIA_ANDROID_OBS_DUMP_BEGIN reason=%d boot=%016llx stored=%llu first_seq=%llu last_seq=%llu first_ns=%llu last_ns=%llu\n",
		(int)reason, aobs_boot_id, stored, seq0, seq1, ns0, ns1);
	/* Copy one event at a time (128 B stack) and re-validate the crc so a
	 * slot overwritten concurrently is dropped rather than printed torn. */
	for (i = 0; i < stored; i++) {
		if (!spin_trylock_irqsave(&aobs_lock, irq))
			return; /* no DUMP_END for an aborted dump */
		if (!aobs_ring_get_seq(&aobs_ringbuf, first + i, &ev)) {
			spin_unlock_irqrestore(&aobs_lock, irq);
			continue;
		}
		spin_unlock_irqrestore(&aobs_lock, irq);
		aobs_emit_console(&ev);
	}
	pr_info("BEGONIA_ANDROID_OBS_DUMP_END stored=%llu\n", stored);
}

static struct kmsg_dumper aobs_dumper = {
	.dump = aobs_kmsg_dumper,
	.max_reason = KMSG_DUMP_SHUTDOWN,
};

/* ------------------------------------------------------------------ */
/* /proc/begonia_android_obs (read-only)                                */
/* ------------------------------------------------------------------ */

static void aobs_seq_event(struct seq_file *m, const struct aobs_event *ev)
{
	seq_printf(m, "#AOBS\tREC\t%llu\t%llu\t%s\t%s\t%s\t%d\t%d\t%s\t%s\t0x%x\t%d\tfnv1a=%08x\n",
		   ev->seq, ev->boot_ns, aobs_kind_name(ev->kind),
		   aobs_stage_name(ev->stage), aobs_state_name(ev->state),
		   ev->pid, ev->tgid, ev->comm, ev->name, ev->flags, ev->ret,
		   ev->crc);
}

static void aobs_show_stage_row(struct seq_file *m, unsigned int i,
				const struct aobs_stage_row *r)
{
	const char *marker = aobs_stage_marker(r);
	const char *src = aobs_stage_source(i);

	/* Separate observed markers (P7): process-executed, service-ready,
	 * service-crashed, mount-blocked, process-exited, unknown.  Service
	 * registration is userspace-only: its row stays unknown here, never
	 * faked.  source says whether a kernel producer exists at all. */
	seq_printf(m, "#AOBS\tSTAGE\tSTAGE\t%s\tmarker=%s\tsource=%s\texecuted=%u\texited=%u\texited_nonzero=%u\tcrashed=%u\tmounts_ok=%u\tmounts_fail=%u\tlast_pid=%d\tlast_ret=%d\tlast_ns=%llu\n",
		   aobs_stage_name(i), marker, src,
		   r->executed, r->exited, r->exited_nonzero,
		   aobs_stage_crashed(r) ? 1u : 0u,
		   r->mounts_ok, r->mounts_fail, r->last_pid,
		   r->last_ret, r->last_ns);
}

/* Stack budget: one aobs_event (128 B) or one lifecycle row (128 B) or one
 * stage row (~64 B) is live at a time; the tables are never copied wholesale
 * onto the stack.  Each row is taken under the lock and printed after
 * dropping it, so the view is per-row consistent, not globally frozen. */
static void aobs_lineage_stat(struct seq_file *m, const char *key,
			      const struct al_stat *s)
{
	seq_printf(m, "META\t%s\t%u\n", key, s->count);
	seq_printf(m, "META\t%s_first_ns\t%llu\n", key, s->first_ns);
	seq_printf(m, "META\t%s_last_ns\t%llu\n", key, s->last_ns);
	seq_printf(m, "META\t%s_last_pid\t%d\n", key, s->last_pid);
}

static void aobs_lineage_show(struct seq_file *m)
{
	struct al_summary s;
	unsigned long irq;

	spin_lock_irqsave(&aobs_lock, irq);
	s = aobs_lineage.summary;
	spin_unlock_irqrestore(&aobs_lock, irq);
	seq_printf(m, "META\tprobe_fork_rc\t%d\n", aobs_fork_rc);
	seq_printf(m, "META\tprobe_task_rename_rc\t%d\n", aobs_rename_rc);
	seq_printf(m, "META\tlineage_dropped\t%u\n", s.dropped);
	seq_puts(m, "META\tlineage_semantics\tpid1_child_exec_then_leader_rename_then_direct_child_rename_not_ready\n");
	aobs_lineage_stat(m, "app_process_exec", &s.app);
	aobs_lineage_stat(m, "zygote_rename", &s.zygote);
	aobs_lineage_stat(m, "system_server_rename", &s.server);
	aobs_lineage_stat(m, "system_server_leader_exit", &s.server_exit);
	if (s.server_exit.count)
		seq_printf(m, "META\tserver_last_leader_exit\traw=%d,rename_to_exit_ns=%llu\n",
			   s.last_exit_code, s.rename_to_exit_ns);
}

static int aobs_show(struct seq_file *m, void *v)
{
	struct aobs_event ev;
	struct aobs_stage_row row;
	struct aobs_life life;
	unsigned long irq;
	u64 stored, first, next_seq, dropped, boot;
	u64 emit_next, emit_emitted, emit_lost;
	u32 life_used, life_over, trk_used, trk_over;
	u64 i;

	spin_lock_irqsave(&aobs_lock, irq);
	stored = aobs_ring_stored(&aobs_ringbuf);
	first = aobs_ring_first(&aobs_ringbuf);
	next_seq = aobs_ringbuf.next_seq;
	dropped = aobs_ringbuf.dropped;
	boot = aobs_boot_id;
	emit_next = aobs_emit_next;
	emit_emitted = aobs_emit_emitted;
	emit_lost = aobs_emit_lost;
	life_used = aobs_life.used;
	life_over = aobs_life.overflows;
	trk_used = aobs_track_used;
	trk_over = aobs_track_overflows;
	spin_unlock_irqrestore(&aobs_lock, irq);

	seq_puts(m, "# begonia_android_obs v1 (P7 kernel observation)\n");
	seq_puts(m, "# semantics: EXEC=executed(image_replaced); READY=selinux_policy_initialized_or_mount_ret0; BLOCKED=negative_mount_return(sticky); service_registration=userspace-only\n");
	seq_printf(m, "META\tformat_version\t%d\n", AOBS_CORE_SCHEMA);
	seq_printf(m, "META\tboot_id\t%016llx\n", boot);
	seq_printf(m, "META\tring_capacity\t%u\n", AOBS_RING);
	seq_printf(m, "META\tring_stored\t%llu\n", stored);
	seq_printf(m, "META\tring_first_seq\t%llu\n", first);
	seq_printf(m, "META\tnext_seq\t%llu\n", next_seq);
	seq_printf(m, "META\tring_overwritten\t%llu\n", dropped);
	seq_printf(m, "META\tlife_capacity\t%u\n", AOBS_LIFE_MAX);
	seq_printf(m, "META\tlife_used\t%u\n", life_used);
	seq_printf(m, "META\tlife_overflows\t%u\n", life_over);
	seq_printf(m, "META\texit_track_capacity\t%u\n", AOBS_TRACK_MAX);
	seq_printf(m, "META\texit_track_used\t%u\n", trk_used);
	seq_printf(m, "META\texit_track_overflows\t%u\n", trk_over);
	seq_printf(m, "META\tprobe_exec\t%s(%d)\n", aobs_exec_rc ? "FAILED" : "REGISTERED", aobs_exec_rc);
	seq_printf(m, "META\tprobe_exit\t%s(%d)\n", aobs_exit_rc ? "FAILED" : "REGISTERED", aobs_exit_rc);
	seq_printf(m, "META\tprobe_mount\t%s(%d)\n", aobs_mount_rc ? "FAILED" : "REGISTERED", aobs_mount_rc);
#ifdef CONFIG_BEGONIA_E9_OBS
	e9_show_errors(m);
	e9_display_summary(m);
	seq_printf(m, "META\te9_mount_nmissed\t%d\n", READ_ONCE(aobs_mount_krp.nmissed));
	for (i = 0; i < ARRAY_SIZE(e9_targets); i++) {
		struct e9_mount_row snap;

		spin_lock_irqsave(&aobs_lock, irq);
		snap = e9_mounts[i];
		spin_unlock_irqrestore(&aobs_lock, irq);
		if (snap.successes || snap.failures)
			seq_printf(m, "META\te9_mount%s\tok=%llu,err=%llu,first_ok_ns=%llu,first_err_ns=%llu,first_errno=%d,last_ns=%llu,last_rc=%d\n",
				   e9_targets[i], snap.successes, snap.failures,
				   snap.first_ok_ns, snap.first_err_ns, snap.first_errno,
				   snap.last_ns, snap.last_rc);
	}
#endif
	seq_printf(m, "META\tprobe_selinux\t%s(%d)\n", aobs_selinux_rc ? "FAILED" : "REGISTERED", aobs_selinux_rc);
	seq_printf(m, "META\tkmsg_dumper\t%s(%d)\n", aobs_kmsg_rc ? "FAILED" : "REGISTERED", aobs_kmsg_rc);
	seq_printf(m, "META\tpersist_next_seq\t%llu\n", emit_next);
	seq_printf(m, "META\tpersist_emitted\t%llu\n", emit_emitted);
	seq_printf(m, "META\tpersist_lost_before_printk\t%llu\n", emit_lost);
	seq_puts(m, "META\tpersist_backend\tprintk_console_to_existing_ramoops\n");
	seq_puts(m, "META\tpersistent_backend_registered_by_driver\t0\n");
	seq_puts(m, "META\tuserdata_writes\t0\n");
	seq_puts(m, "META\ttimestamp\tktime_get_boottime_ns\n");
	seq_puts(m, "META\tname_max\t64\n");
	seq_puts(m, "META\tevent_sources\tsched_process_exec,sched_process_exit,kretprobe:path_mount,android_rvh_selinux_is_initialized\n");
	seq_puts(m, "META\tservice_registration_kernel_source\tnone_userspace_only\n");
	begonia_teei_frontend_show(m);
#ifdef CONFIG_BEGONIA_ANDROID_IO
	begonia_io_show(m);
#endif
	aobs_lineage_show(m);
	seq_printf(m, "#AOBS\tSCHEMA\t%d\n", AOBS_CORE_SCHEMA);

	/* Stage table */
	for (i = 0; i < AOBS_ST__COUNT; i++) {
		spin_lock_irqsave(&aobs_lock, irq);
		row = aobs_stages.row[i];
		spin_unlock_irqrestore(&aobs_lock, irq);
		aobs_show_stage_row(m, (unsigned int)i, &row);
	}

	/* Lifecycle table: first-seen / last-seen / count per identity. */
	for (i = 0; i < life_used && i < AOBS_LIFE_MAX; i++) {
		spin_lock_irqsave(&aobs_lock, irq);
		if (i >= aobs_life.used) {
			spin_unlock_irqrestore(&aobs_lock, irq);
			break;
		}
		life = aobs_life.row[i];
		spin_unlock_irqrestore(&aobs_lock, irq);
		seq_printf(m, "#AOBS\tLIFE\t%llu\t%llu\t%llu\t%s\t%s\t%s\t%d\t%d\t%d\t%s\t%s\n",
			   life.first_seen_ns, life.last_seen_ns, life.count,
			   aobs_kind_name(life.kind), aobs_stage_name(life.stage),
			   aobs_state_name(life.last_state), life.last_pid,
			   life.last_tgid, life.last_ret, life.comm, life.name);
	}

	/* Ring snapshot oldest-first, one record at a time (128 B stack). */
	for (i = 0; i < stored; i++) {
		spin_lock_irqsave(&aobs_lock, irq);
		if (!aobs_ring_get_seq(&aobs_ringbuf, first + i, &ev)) {
			spin_unlock_irqrestore(&aobs_lock, irq);
			continue;
		}
		spin_unlock_irqrestore(&aobs_lock, irq);
		aobs_seq_event(m, &ev);
	}
	seq_printf(m, "#AOBS\tREAD_COMPLETE\tring_stored=%llu\tlife_used=%u\twindow_overwritten=%llu\n",
		   stored, life_used, dropped);
	return 0;
}
static int __init begonia_android_obs_init(void)
{
	/* One-time static init; no allocation. */
	aobs_ring_init(&aobs_ringbuf);
	aobs_life_init(&aobs_life);
	aobs_stage_init(&aobs_stages);
	aobs_boot_id = get_random_u64();

#ifdef CONFIG_BEGONIA_E9_OBS
	pr_notice("E9 reboot_notifier_rc=%d\n", register_reboot_notifier(&e9_nb));
#endif
	aobs_exec_rc = register_trace_sched_process_exec(aobs_trace_exec, NULL);
	aobs_record_producer("sched_process_exec", aobs_exec_rc);
	aobs_exit_rc = register_trace_sched_process_exit(aobs_trace_exit, NULL);
	aobs_record_producer("sched_process_exit", aobs_exit_rc);
	if (!aobs_exec_rc && !aobs_exit_rc) {
		aobs_rename_rc = register_trace_task_rename(aobs_trace_rename, NULL);
		if (!aobs_rename_rc)
			aobs_fork_rc = register_trace_sched_process_fork(aobs_trace_fork, NULL);
	}
	pr_info("BEGONIA_ANDROID_LINEAGE probes fork=%d rename=%d\n",
		aobs_fork_rc, aobs_rename_rc);
	aobs_mount_rc = register_kretprobe(&aobs_mount_krp);
	aobs_record_producer("kretprobe:path_mount", aobs_mount_rc);
#if defined(CONFIG_ANDROID_VENDOR_HOOKS) && defined(CONFIG_SECURITY_SELINUX)
	aobs_selinux_rc = register_trace_android_rvh_selinux_is_initialized(
					aobs_trace_selinux_ready, NULL);
#else
	aobs_selinux_rc = -EOPNOTSUPP;
#endif
	aobs_record_producer("android_rvh_selinux_is_initialized", aobs_selinux_rc);
	aobs_kmsg_rc = kmsg_dump_register(&aobs_dumper);
	aobs_record_producer("kmsg_dump", aobs_kmsg_rc);

	pr_info("BEGONIA_ANDROID_OBS registered exec=%d exit=%d mount=%d selinux=%d kmsg=%d\n",
		aobs_exec_rc, aobs_exit_rc, aobs_mount_rc, aobs_selinux_rc,
		aobs_kmsg_rc);
	aobs_pde = proc_create_single("begonia_android_obs", 0444, NULL, aobs_show);
	if (!aobs_pde)
		pr_warn("BEGONIA_ANDROID_OBS proc entry not created\n");

	/* Flush the registration events into the console zone now. */
	aobs_emit_upto(aobs_ringbuf.next_seq);
	return 0;
}
late_initcall(begonia_android_obs_init);

static void __exit begonia_android_obs_exit(void)
{
	if (!aobs_kmsg_rc)
		kmsg_dump_unregister(&aobs_dumper);
	if (!aobs_fork_rc)
		unregister_trace_sched_process_fork(aobs_trace_fork, NULL);
	if (!aobs_rename_rc)
		unregister_trace_task_rename(aobs_trace_rename, NULL);
#ifdef CONFIG_BEGONIA_E9_OBS
	unregister_reboot_notifier(&e9_nb);
#endif
	if (!aobs_exec_rc)
		unregister_trace_sched_process_exec(aobs_trace_exec, NULL);
	if (!aobs_exit_rc)
		unregister_trace_sched_process_exit(aobs_trace_exit, NULL);
	tracepoint_synchronize_unregister();
	cancel_work_sync(&aobs_lineage_work);
#ifdef CONFIG_BEGONIA_E9_OBS
	cancel_work_sync(&e9_display_work);
#endif
	if (!aobs_mount_rc)
		unregister_kretprobe(&aobs_mount_krp);
#if defined(CONFIG_ANDROID_VENDOR_HOOKS) && defined(CONFIG_SECURITY_SELINUX)
	if (!aobs_selinux_rc)
		/* restricted vendor hooks cannot be unregistered */;
#endif
	if (aobs_pde) {
		proc_remove(aobs_pde);
		aobs_pde = NULL;
	}
}
module_exit(begonia_android_obs_exit);
MODULE_LICENSE("GPL");
