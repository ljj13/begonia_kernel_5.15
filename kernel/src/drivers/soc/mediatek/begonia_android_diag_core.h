/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Pure evidence rules shared by begonia_android_diag.c and host tests.
 *
 * An observer registration is REGISTERED.  An image replacement is only
 * EXECUTED.  A parked mount is READY only for that one mount operation when
 * kretprobe actually returned zero before the policy/second-stage boundary;
 * it is never proof that first-stage init finished.  A negative mount return
 * is BLOCKED for that operation.  SELinux READY comes only from the GKI
 * vendor hook fired after selinux_mark_initialized().  Service exec/exit
 * records can never produce READY or REGISTERED.  Missing evidence is UNKNOWN.
 */
#ifndef BEGONIA_ANDROID_DIAG_CORE_H
#define BEGONIA_ANDROID_DIAG_CORE_H

#define ADIAG_CORE_SCHEMA 2
#define ADIAG_ACTIVE_MAX 8
#define ADIAG_PATH_TOKEN_MAX 80

enum adiag_evidence_state {
	ADIAG_UNKNOWN = 0,
	ADIAG_EXECUTED = 1,
	ADIAG_EXITED = 2,
	ADIAG_REGISTERED = 3,
	ADIAG_READY = 4,
	ADIAG_BLOCKED = 5,
};

enum adiag_observation_kind {
	ADIAG_KIND_EXEC = 1,
	ADIAG_KIND_EXIT = 2,
	ADIAG_KIND_MOUNT = 3,
	/* Only the GKI post-initialization vendor hook creates this kind. */
	ADIAG_KIND_SELINUX_READY = 4,
};

#define ADIAG_MILESTONE_LIST(X) \
	X(FIRST_STAGE_INIT, "first_stage_init") \
	X(FIRST_STAGE_MOUNT, "first_stage_mount") \
	X(SELINUX_INIT, "selinux_init") \
	X(SECOND_STAGE_INIT, "second_stage_init") \
	X(SERVICEMANAGER, "servicemanager") \
	X(HWSERVICEMANAGER, "hwservicemanag") \
	X(VOLD, "vold") \
	X(KEYSTORE2, "keystore2") \
	X(KEYMASTER_HAL, "keymaster_hal") \
	X(APEX, "apex") \
	X(ZYGOTE, "zygote") \
	X(SYSTEM_SERVER, "system_server") \
	X(SURFACEFLINGER, "surfaceflinger")

#define ADIAG_ENUM_ENTRY(id, text) ADIAG_M_##id,
enum adiag_milestone { ADIAG_MILESTONE_LIST(ADIAG_ENUM_ENTRY) ADIAG_M__COUNT };
#undef ADIAG_ENUM_ENTRY

static inline const char *adiag_state_name(unsigned int state)
{
	switch (state) {
	case ADIAG_UNKNOWN: return "UNKNOWN";
	case ADIAG_EXECUTED: return "EXECUTED";
	case ADIAG_EXITED: return "EXITED";
	case ADIAG_REGISTERED: return "REGISTERED";
	case ADIAG_READY: return "READY";
	case ADIAG_BLOCKED: return "BLOCKED";
	default: return "UNKNOWN";
	}
}

static inline const char *adiag_milestone_name(unsigned int m)
{
	static const char *const names[] = {
#define ADIAG_NAME_ENTRY(id, text) text,
		ADIAG_MILESTONE_LIST(ADIAG_NAME_ENTRY)
#undef ADIAG_NAME_ENTRY
	};
	return m < ADIAG_M__COUNT ? names[m] : "invalid";
}

/* How a kernel observation is attributed; none of these is readiness proof
 * for a whole Android stage or a service. */
static inline const char *adiag_milestone_basis(unsigned int m)
{
	switch (m) {
	case ADIAG_M_FIRST_STAGE_INIT: return "heuristic_exec_basename_init";
	case ADIAG_M_SECOND_STAGE_INIT: return "heuristic_exec_system_bin_init";
	case ADIAG_M_FIRST_STAGE_MOUNT: return "exact_mount_result_pid1_init_pre_boundary_one_operation_only";
	case ADIAG_M_SELINUX_INIT: return "exact_gki_hook_after_selinux_mark_initialized";
	case ADIAG_M_APEX: return "heuristic_exec_apexd_not_apex_activation";
	case ADIAG_M_KEYMASTER_HAL: return "heuristic_exec_allowlisted_keymaster_service_path";
	default: return "heuristic_exec_allowlisted_process_identity_not_service_ready";
	}
}

/* Static canonical names derived only from an allowlist, never raw paths. */
static inline const char *adiag_milestone_token(unsigned int m)
{
	switch (m) {
	case ADIAG_M_FIRST_STAGE_INIT: return "/init";
	case ADIAG_M_SECOND_STAGE_INIT: return "/system/bin/init";
	case ADIAG_M_SERVICEMANAGER: return "/system/bin/servicemanager";
	case ADIAG_M_HWSERVICEMANAGER: return "/system/bin/hwservicemanager";
	case ADIAG_M_VOLD: return "/system/bin/vold";
	case ADIAG_M_KEYSTORE2: return "/system/bin/keystore2";
	case ADIAG_M_KEYMASTER_HAL: return "allowlisted-keymaster-hal";
	case ADIAG_M_APEX: return "/system/bin/apexd";
	case ADIAG_M_ZYGOTE: return "allowlisted-zygote-exec";
	case ADIAG_M_SYSTEM_SERVER: return "allowlisted-system-server-exec";
	case ADIAG_M_SURFACEFLINGER: return "/system/bin/surfaceflinger";
	default: return "(none)";
	}
}

/* Kept observational, not a string prefix of an arbitrary user command. */
static inline const char *adiag_milestone_comm(unsigned int m)
{
	switch (m) {
	case ADIAG_M_FIRST_STAGE_INIT:
	case ADIAG_M_SECOND_STAGE_INIT: return "init";
	case ADIAG_M_FIRST_STAGE_MOUNT: return "init";
	case ADIAG_M_SELINUX_INIT: return "init";
	case ADIAG_M_SERVICEMANAGER: return "servicemanager";
	case ADIAG_M_HWSERVICEMANAGER: return "hwservicemanag";
	case ADIAG_M_VOLD: return "vold";
	case ADIAG_M_KEYSTORE2: return "keystore2";
	case ADIAG_M_KEYMASTER_HAL: return "keymaster-hal";
	case ADIAG_M_APEX: return "apexd";
	case ADIAG_M_ZYGOTE: return "zygote";
	case ADIAG_M_SYSTEM_SERVER: return "system_server";
	case ADIAG_M_SURFACEFLINGER: return "surfaceflinger";
	default: return "unknown";
	}
}

static inline int adiag_text_equal(const char *a, const char *b)
{
	if (!a || !b)
		return 0;
	while (*a && *a == *b) {
		a++;
		b++;
	}
	return *a == *b;
}

/* Bounded prefix check; a token matches exactly or the next char is '-'. */
static inline int adiag_token_prefix(const char *s, const char *prefix)
{
	if (!s || !prefix)
		return 0;
	while (*prefix) {
		if (*s++ != *prefix++)
			return 0;
	}
	return *s == '\0' || *s == '-';
}

/* Return an allowlisted observed comm or "unclassified".  Nothing outside the
 * fixed vocabulary is copied into the record, so arbitrary task names, argv,
 * environment and paths cannot become diagnostic data. */
static inline const char *adiag_safe_comm(const char *comm)
{
	static const char *const allow[] = {
		"init", "servicemanager", "hwservicemanag", "vold", "keystore2",
		"apexd", "zygote", "zygote64", "system_server", "surfaceflinger",
		"android.hardware", "keymaster-hal",
	};
	unsigned int i;

	for (i = 0; i < sizeof(allow) / sizeof(allow[0]); i++)
		if (adiag_text_equal(comm, allow[i]))
			return allow[i];
	return "unclassified";
}

/* Allowlisted filesystem names only; never preserve the source device path. */
static inline const char *adiag_safe_mount_type(const char *type)
{
	static const char *const allow[] = {
		"ext4", "f2fs", "erofs", "squashfs", "vfat", "tmpfs",
		"devtmpfs", "proc", "sysfs", "selinuxfs", "configfs",
		"overlay", "fuse", "fuseblk", "none",
	};
	unsigned int i;

	for (i = 0; i < sizeof(allow) / sizeof(allow[0]); i++)
		if (adiag_text_equal(type, allow[i]))
			return allow[i];
	return "other";
}

static inline const char *adiag_basename(const char *path)
{
	const char *p, *last = path;

	if (!path)
		return "";
	for (p = path; *p; p++)
		if (*p == '/')
			last = p + 1;
	return last;
}

static inline int adiag_has_prefix(const char *s, const char *prefix)
{
	if (!s || !prefix)
		return 0;
	while (*prefix)
		if (*s++ != *prefix++)
			return 0;
	return 1;
}

static inline int adiag_has_suffix(const char *s, const char *suffix)
{
	size_t ns, nf;
	const char *p;

	if (!s || !suffix)
		return 0;
	ns = 0;
	while (s[ns]) ns++;
	nf = 0;
	while (suffix[nf]) nf++;
	if (nf > ns)
		return 0;
	for (p = s + ns - nf; *p; p++, suffix++)
		if (*p != *suffix)
			return 0;
	return 1;
}

/*
 * Classify a successful image replacement from the exact tracepoint filename
 * plus the task comm.  This is intentionally allowlist-only and conservative.
 * app_process is not labelled system_server unless the kernel already reports
 * comm == system_server.  Keymaster is a HAL candidate selected by a narrow
 * executable basename allowlist, not proof that binder registration or the
 * trusted execution environment is ready.
 */
static inline int adiag_classify_exec(const char *path, const char *comm)
{
	const char *base;

	if (!path || !comm)
		return -1;
	if (adiag_text_equal(path, "/init"))
		return ADIAG_M_FIRST_STAGE_INIT;
	if (adiag_text_equal(path, "/system/bin/init"))
		return ADIAG_M_SECOND_STAGE_INIT;
	if (adiag_text_equal(path, "/system/bin/servicemanager"))
		return ADIAG_M_SERVICEMANAGER;
	if (adiag_text_equal(path, "/system/bin/hwservicemanager"))
		return ADIAG_M_HWSERVICEMANAGER;
	if (adiag_text_equal(path, "/system/bin/vold"))
		return ADIAG_M_VOLD;
	if (adiag_text_equal(path, "/system/bin/keystore2"))
		return ADIAG_M_KEYSTORE2;
	if (adiag_text_equal(path, "/system/bin/apexd"))
		return ADIAG_M_APEX;
	if (adiag_text_equal(path, "/system/bin/surfaceflinger") &&
	    adiag_text_equal(comm, "surfaceflinger"))
		return ADIAG_M_SURFACEFLINGER;
	if (adiag_text_equal(comm, "system_server") &&
	    (adiag_text_equal(path, "/system/bin/app_process64") ||
	     adiag_text_equal(path, "/system/bin/app_process")))
		return ADIAG_M_SYSTEM_SERVER;
	if ((adiag_text_equal(comm, "zygote") || adiag_text_equal(comm, "zygote64")) &&
	    (adiag_text_equal(path, "/system/bin/app_process") ||
	     adiag_text_equal(path, "/system/bin/app_process64") ||
	     adiag_text_equal(path, "/system/bin/zygote") ||
	     adiag_text_equal(path, "/system/bin/zygote64")))
		return ADIAG_M_ZYGOTE;
	base = adiag_basename(path);
	if (adiag_token_prefix(base, "android.hardware.security.keymaster-service") ||
	    adiag_token_prefix(base, "android.hardware.keymaster@"))
		return ADIAG_M_KEYMASTER_HAL;
	return -1;
}

struct adiag_milestone_track {
	unsigned int status;
	unsigned int executed;
	unsigned int exited;
	unsigned int exited_nonzero;
	unsigned int ready_evidence;
	unsigned int blocked_evidence;
	unsigned int capacity_evictions;
	int last_pid;
	int last_ret;
	int active_pid[ADIAG_ACTIVE_MAX];
	unsigned int active_count;
};

struct adiag_core {
	struct adiag_milestone_track track[ADIAG_M__COUNT];
	unsigned int tracking_overflows;
	unsigned int second_stage_seen;
};

static inline void adiag_core_init(struct adiag_core *c)
{
	unsigned int i, j;

	for (i = 0; i < ADIAG_M__COUNT; i++) {
		c->track[i].status = ADIAG_UNKNOWN;
		c->track[i].executed = 0;
		c->track[i].exited = 0;
		c->track[i].exited_nonzero = 0;
		c->track[i].ready_evidence = 0;
		c->track[i].blocked_evidence = 0;
		c->track[i].capacity_evictions = 0;
		c->track[i].last_pid = 0;
		c->track[i].last_ret = 0;
		c->track[i].active_count = 0;
		for (j = 0; j < ADIAG_ACTIVE_MAX; j++)
			c->track[i].active_pid[j] = 0;
	}
	c->tracking_overflows = 0;
	c->second_stage_seen = 0;
}

/* Strong evidence first; an unresolved tracking overflow removes even EXITED
 * certainty.  Positive mounts never erase an observed negative mount. */
static inline unsigned int adiag_core_recompute(struct adiag_milestone_track *t)
{
	if (t->blocked_evidence)
		t->status = ADIAG_BLOCKED;
	else if (t->ready_evidence)
		t->status = ADIAG_READY;
	else if (t->active_count)
		t->status = ADIAG_EXECUTED;
	else if (t->capacity_evictions)
		t->status = ADIAG_UNKNOWN;
	else if (t->exited)
		t->status = ADIAG_EXITED;
	else if (t->executed)
		t->status = ADIAG_EXECUTED;
	else
		t->status = ADIAG_UNKNOWN;
	return t->status;
}

/* Caller holds the driver spinlock.  A repeated exec by the same live PID
 * replaces its image without inventing an exit.  Capacity overflow is
 * counted and never silently converted into EXITED. */
static inline unsigned int adiag_core_exec(struct adiag_core *c,
					    unsigned int m, int pid)
{
	struct adiag_milestone_track *t;
	unsigned int i;
	int already = 0;

	if (m >= ADIAG_M__COUNT)
		return ADIAG_UNKNOWN;
	t = &c->track[m];
	t->executed++;
	t->last_pid = pid;
	t->last_ret = 0;
	if (m == ADIAG_M_SECOND_STAGE_INIT)
		c->second_stage_seen = 1;
	for (i = 0; i < t->active_count && i < ADIAG_ACTIVE_MAX; i++)
		if (t->active_pid[i] == pid)
			already = 1;
	if (!already) {
		if (t->active_count < ADIAG_ACTIVE_MAX) {
			t->active_pid[t->active_count++] = pid;
		} else {
			t->capacity_evictions++;
			c->tracking_overflows++;
		}
	}
	return adiag_core_recompute(t);
}

/* Returns 1 when pid was one of this milestone's tracked live candidates. */
static inline int adiag_core_exit(struct adiag_core *c, unsigned int m,
				  int pid, int exit_code)
{
	struct adiag_milestone_track *t;
	unsigned int i, j;

	if (m >= ADIAG_M__COUNT)
		return 0;
	t = &c->track[m];
	for (i = 0; i < t->active_count && i < ADIAG_ACTIVE_MAX; i++) {
		if (t->active_pid[i] != pid)
			continue;
		for (j = i + 1; j < t->active_count && j < ADIAG_ACTIVE_MAX; j++)
			t->active_pid[j - 1] = t->active_pid[j];
		t->active_count--;
		t->active_pid[t->active_count] = 0;
		t->exited++;
		if (exit_code)
			t->exited_nonzero++;
		t->last_pid = 0;
		t->last_ret = exit_code;
		adiag_core_recompute(t);
		return 1;
	}
	return 0;
}

/* Exact kernel return from path_mount; eligibility (pid1 init, before the
 * observed policy/second-stage boundary) is enforced by the caller. */
static inline unsigned int adiag_core_mount_result(struct adiag_core *c,
						    int ret)
{
	struct adiag_milestone_track *t = &c->track[ADIAG_M_FIRST_STAGE_MOUNT];

	t->last_pid = 1;
	t->last_ret = ret;
	if (!ret)
		t->ready_evidence++;
	else
		t->blocked_evidence++;
	return adiag_core_recompute(t);
}

/* Only the GKI vendor hook after selinux_mark_initialized calls this. */
static inline unsigned int adiag_core_selinux_ready(struct adiag_core *c)
{
	struct adiag_milestone_track *t = &c->track[ADIAG_M_SELINUX_INIT];

	t->ready_evidence++;
	t->last_pid = 1;
	t->last_ret = 0;
	t->last_pid = 1;
	return adiag_core_recompute(t);
}

/* Only pid 1 init mounts before either observed boundary are candidates for
 * the narrowly scoped first-stage mount evidence.  An unregistered SELinux
 * hook is not treated as "not initialized"; second-stage exec can still close
 * the boundary, otherwise observations remain eligible but never prove stage
 * completion. */
static inline int adiag_core_mount_eligible(const struct adiag_core *c,
					     int pid, const char *comm)
{
	return pid == 1 && adiag_text_equal(comm, "init") &&
	       !c->second_stage_seen &&
	       c->track[ADIAG_M_SELINUX_INIT].ready_evidence == 0;
}

/*
 * UDC arbitration -- offline/reference policy only until a real owner hook
 * exists.  An occupied UDC must never be bound, a diagnostic gadget must not
 * displace/rebind an existing driver, and a UDC not explicitly reserved for
 * diagnostics is never a diagnostic target.  udc-core itself excludes two
 * simultaneous drivers via udc_lock + udc->driver/-EBUSY, but does not know
 * gadget intent or priority; these rules do not claim that Android's configfs
 * gadget calls this policy.  Wiring needs the owner of configfs/initramfs
 * to perform an atomic reservation before any UDC store.
 */
enum adiag_udc_action {
	ADIAG_UDC_NOOP = 0,
	ADIAG_UDC_REJECT_OCCUPIED,
	ADIAG_UDC_REJECT_NOT_RESERVED,
	ADIAG_UDC_ALLOW_DIAG_BIND,
};

enum adiag_udc_intent {
	ADIAG_UDC_UNKNOWN = 0,
	ADIAG_UDC_ANDROID_GADGET = 1,
	ADIAG_UDC_ANDROID_UDC_DRIVER = 2,
	ADIAG_UDC_DIAG_CONFIGFS = 3,
};

struct adiag_udc_snapshot {
	const char *udc;
	const char *reserved_diag_udc;
	enum adiag_udc_intent current_owner;
	int configfs_udc_attr_empty;
};

static inline enum adiag_udc_action
adiag_udc_decide(enum adiag_udc_intent requester,
		 const struct adiag_udc_snapshot *s)
{
	if (!s || !s->udc || !*s->udc)
		return ADIAG_UDC_REJECT_NOT_RESERVED;
	/* No configuration path may replace a bound gadget or driver. */
	if (s->current_owner != ADIAG_UDC_UNKNOWN)
		return ADIAG_UDC_REJECT_OCCUPIED;
	if (requester != ADIAG_UDC_DIAG_CONFIGFS)
		return ADIAG_UDC_NOOP;
	if (!s->reserved_diag_udc ||
	    !adiag_text_equal(s->udc, s->reserved_diag_udc))
		return ADIAG_UDC_REJECT_NOT_RESERVED;
	if (!s->configfs_udc_attr_empty)
		return ADIAG_UDC_REJECT_OCCUPIED;
	return ADIAG_UDC_ALLOW_DIAG_BIND;
}

#endif /* BEGONIA_ANDROID_DIAG_CORE_H */
