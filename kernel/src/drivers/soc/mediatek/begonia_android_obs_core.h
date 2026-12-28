/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Begonia P7 Android kernel-side observation core (shared kernel/host).
 *
 * Pure, allocation-free data rules shared by begonia_android_diag.c (the
 * runtime producer/consumer) and the host test in tools/android_obs_test/.
 * Everything here is host-compilable plain C11 with no kernel types beyond
 * the fixed-width <stdint.h> ones, so the encode/decode, ring wrap-around,
 * truncation, stage classification and lifecycle rules are tested on the
 * host with the SAME code the kernel runs.
 *
 * Semantics carried over from begonia_android_diag_core.h (ADIAG):
 *   - EXEC is only EXECUTED (image replaced).  It is never service READY.
 *   - Service registration (binder addService) has NO kernel tracepoint in
 *     5.15 GKI.  "REGISTERED" in the kernel ring therefore has exactly ONE
 *     producer: the observer's own producer registration (probe health).
 *     The stage table reports service_registered as USERSPACE-ONLY.
 *   - READY comes only from the GKI selinux vendor hook or a mount that
 *     actually returned 0 (first_stage_mount additionally requires the
 *     pid-1 eligibility rule upstream).
 *   - BLOCKED is sticky for a stage once one negative mount return is seen.
 *   - Missing evidence is UNKNOWN, never success.
 *
 * Event record (binary, fixed 128 bytes, fields as stored in memory):
 *   off size field
 *    0    8  boot_ns       ktime_get_boottime_ns() at observation
 *    8    8  seq           monotonically increasing per boot (starts at 1)
 *   16    4  kind          enum aobs_kind
 *   20    4  stage         enum aobs_stage (index into aobs_stage_name)
 *   24    4  state         enum aobs_state
 *   28    4  flags         kind-specific (mount: MS_* flags)
 *    32    4  pid           task_pid_nr (TID for threads; TGID for exec)
 *    36    4  tgid          task_tgid_nr
 *    40    4  ret           kind-specific (exit code / mount errno)
 *    44    4  crc           FNV-1a over bytes [0..44) of this record
 *    48   16  comm          TASK_COMM_LEN, NUL padded, allowlist-filtered
 *    64   64  name          path/name truncated to 63 chars, NUL padded
 *      ----
 *   128     total sizeof(struct aobs_event)
 *
 * Lifecycle table (one row per (kind, stage, comm, name) identity, bounded):
 *   first_seen_ns, last_seen_ns, count, first_seq, last_seq, last_pid,
 *   last_state.  Rows are appended once and then only updated; a full table
 *   counts overflows and never evicts (eviction would lose first_seen).
 */
#ifndef BEGONIA_ANDROID_OBS_CORE_H
#define BEGONIA_ANDROID_OBS_CORE_H

#ifdef __KERNEL__
#include <linux/types.h>
#include <linux/stddef.h>
#include <linux/string.h>
#else
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#endif

#define AOBS_CORE_SCHEMA 3
#define AOBS_NAME_MAX 64
#define AOBS_COMM_MAX 16

/* Ring: 512 entries x 128 B = 64 KiB static. */
#define AOBS_RING 512
/* Lifecycle identity table: 256 rows x ~112 B = 28 KiB static. */
#define AOBS_LIFE_MAX 256

enum aobs_kind {
	AOBS_KIND_NONE = 0,
	AOBS_KIND_EXEC = 1,
	AOBS_KIND_EXIT = 2,
	AOBS_KIND_MOUNT = 3,
	AOBS_KIND_SELINUX_READY = 4,
	AOBS_KIND_REGISTERED = 5,	/* observer producer registered (probe health) */
	AOBS_KIND__COUNT
};

enum aobs_state {
	AOBS_UNKNOWN = 0,
	AOBS_EXECUTED = 1,
	AOBS_EXITED = 2,
	AOBS_REGISTERED = 3,
	AOBS_READY = 4,
	AOBS_BLOCKED = 5,
	AOBS_STATE__COUNT
};

/*
 * Stage vocabulary (P7 list).  Values are stable; the host parser and the
 * /proc stage table use the same names.  "source" marks where evidence can
 * come from: K = kernel-real, U = userspace-only (never produced here).
 */
#define AOBS_K 1	/* stage has a kernel producer */
#define AOBS_U 0	/* userspace-only stage: never produced in kernel */
#define AOBS_STAGE_LIST(X) \
	X(FIRST_STAGE_INIT,     "first-stage init",        AOBS_K) \
	X(FIRST_STAGE_MOUNT,    "first-stage mount",       AOBS_K) \
	X(SELINUX_INIT,         "selinux init",            AOBS_K) \
	X(SECOND_STAGE_INIT,    "second-stage init",       AOBS_K) \
	X(SERVICEMANAGER,       "servicemanager",          AOBS_K) \
	X(HWSERVICEMANAGER,     "hwservicemanager",        AOBS_K) \
	X(VOLD,                 "vold",                    AOBS_K) \
	X(KEYMASTER,            "keymaster",               AOBS_K) \
	X(ZYGOTE,               "zygote",                  AOBS_K) \
	X(SYSTEM_SERVER,        "system_server",           AOBS_K) \
	X(SURFACEFLINGER,       "SurfaceFlinger",          AOBS_K) \
	X(SYSTEMUI,             "SystemUI",                AOBS_U) \
	X(SERVICE_REGISTERED,   "service registered",      AOBS_U) \
	X(APEX_MOUNT,           "APEX mount",              AOBS_K) \
	X(METADATA_MOUNT,       "metadata mount",          AOBS_K) \
	X(SYSTEM_MOUNT,         "system mount",            AOBS_K) \
	X(VENDOR_MOUNT,         "vendor mount",            AOBS_K) \
	X(PRODUCT_MOUNT,        "product mount",           AOBS_K) \
	X(DM_LINEAR_MOUNT,      "dm-linear mount",         AOBS_K) \
	X(UFS_MOUNT,            "UFS partition mount",     AOBS_K)

#define AOBS_ENUM_ENTRY(id, text, src) AOBS_ST_##id,
enum aobs_stage {
	AOBS_STAGE_LIST(AOBS_ENUM_ENTRY)
	AOBS_ST__COUNT,
	AOBS_ST_NONE = AOBS_ST__COUNT,	/* no stage: probe-health records */
	AOBS_ST__BOUND
};
#undef AOBS_ENUM_ENTRY

static inline const char *aobs_stage_name(unsigned int s)
{
	static const char *const names[] = {
#define AOBS_NAME_ENTRY(id, text, src) text,
		AOBS_STAGE_LIST(AOBS_NAME_ENTRY)
#undef AOBS_NAME_ENTRY
	};
	if (s == AOBS_ST_NONE)
		return "none";
	return s < AOBS_ST__COUNT ? names[s] : "invalid";
}

/* 1 when a kernel producer exists for the stage, 0 when userspace-only. */
static inline int aobs_stage_kernel_real(unsigned int s)
{
	static const unsigned char src[] = {
#define AOBS_SRC_ENTRY(id, text, src) (src + 0),
		AOBS_STAGE_LIST(AOBS_SRC_ENTRY)
#undef AOBS_SRC_ENTRY
	};
	return s < AOBS_ST__COUNT ? src[s] : 0;
}

static inline const char *aobs_stage_source(unsigned int s)
{
	return aobs_stage_kernel_real(s) ? "kernel" : "userspace-only";
}

static inline const char *aobs_kind_name(unsigned int k)
{
	static const char *const names[] = {
		"NONE", "EXEC", "EXIT", "MOUNT", "SELINUX_READY", "REGISTERED",
	};
	return k < AOBS_KIND__COUNT ? names[k] : "INVALID";
}

static inline const char *aobs_state_name(unsigned int s)
{
	static const char *const names[] = {
		"UNKNOWN", "EXECUTED", "EXITED", "REGISTERED", "READY", "BLOCKED",
	};
	return s < AOBS_STATE__COUNT ? names[s] : "UNKNOWN";
}

/* ------------------------------------------------------------------ */
/* Text helpers (no libc dependence beyond string.h; host == kernel)    */
/* ------------------------------------------------------------------ */

static inline int aobs_text_equal(const char *a, const char *b)
{
	if (!a || !b)
		return 0;
	while (*a && *a == *b) {
		a++;
		b++;
	}
	return *a == *b;
}

static inline size_t aobs_strlen(const char *s)
{
	size_t n = 0;

	if (s)
		while (s[n])
			n++;
	return n;
}

static inline int aobs_has_prefix(const char *s, const char *prefix)
{
	if (!s || !prefix)
		return 0;
	while (*prefix)
		if (*s++ != *prefix++)
			return 0;
	return 1;
}

/* Token matches exactly or is followed by '-' or '@' (HAL instance names). */
static inline int aobs_token_prefix(const char *s, const char *prefix)
{
	if (!s || !prefix)
		return 0;
	while (*prefix) {
		if (*s++ != *prefix++)
			return 0;
	}
	return *s == '\0' || *s == '-' || *s == '@' || *s == '.';
}

static inline const char *aobs_basename(const char *path)
{
	const char *p, *last = path;

	if (!path)
		return "";
	for (p = path; *p; p++)
		if (*p == '/')
			last = p + 1;
	return last;
}

/* Bounded, NUL-terminated, truncating copy.  Never reads more than n-1
 * bytes from src; dest is always NUL terminated.  Returns bytes copied. */
static inline size_t aobs_copy_trunc(char *dest, size_t n, const char *src)
{
	size_t i = 0;

	if (!dest || n == 0)
		return 0;
	if (src)
		for (; i + 1 < n && src[i]; i++)
			dest[i] = src[i];
	dest[i] = '\0';
	return i;
}

/* ------------------------------------------------------------------ */
/* FNV-1a 32 (same as the existing printk record checksum)              */
/* ------------------------------------------------------------------ */

static inline uint32_t aobs_fnv1a(const void *data, size_t len)
{
	const unsigned char *p = (const unsigned char *)data;
	uint32_t h = 2166136261u;
	size_t i;

	for (i = 0; i < len; i++) {
		h ^= p[i];
		h *= 16777619u;
	}
	return h;
}

/* ------------------------------------------------------------------ */
/* Event record                                                        */
/* ------------------------------------------------------------------ */

struct aobs_event {
	uint64_t boot_ns;
	uint64_t seq;
	uint32_t kind;
	uint32_t stage;
	uint32_t state;
	uint32_t flags;
	int32_t pid;
	int32_t tgid;
	int32_t ret;
	uint32_t crc;
	char comm[AOBS_COMM_MAX];
	char name[AOBS_NAME_MAX];
};

#define AOBS_EVENT_SIZE 128
#define AOBS_EVENT_CRC_SPAN 44

/* Encode: fills *e from the raw observation and stamps crc.  Returns e. */
static inline struct aobs_event *aobs_event_encode(struct aobs_event *e,
						   uint64_t boot_ns, uint64_t seq,
						   unsigned int kind, unsigned int stage,
						   unsigned int state, uint32_t flags,
						   int pid, int tgid, int ret,
						   const char *comm, const char *name)
{
	memset(e, 0, sizeof(*e));
	e->boot_ns = boot_ns;
	e->seq = seq;
	e->kind = kind & 0xff;
	e->stage = stage & 0xff;
	e->state = state & 0xff;
	e->flags = flags;
	e->pid = pid;
	e->tgid = tgid;
	e->ret = ret;
	aobs_copy_trunc(e->comm, sizeof(e->comm), comm ? comm : "?");
	aobs_copy_trunc(e->name, sizeof(e->name), name ? name : "-");
	e->crc = aobs_fnv1a(e, AOBS_EVENT_CRC_SPAN);
	return e;
}

/* Decode: validates crc and vocabulary.  Returns 0 on success, negative
 * errno-style code on failure (-1 crc, -2 kind, -3 stage, -4 state, -5 NUL). */
static inline int aobs_event_decode(const struct aobs_event *e)
{
	if (!e)
		return -1;
	if (e->crc != aobs_fnv1a(e, AOBS_EVENT_CRC_SPAN))
		return -1;
	if (e->kind == AOBS_KIND_NONE || e->kind >= AOBS_KIND__COUNT)
		return -2;
	if (e->stage >= AOBS_ST__COUNT && e->stage != AOBS_ST_NONE)
		return -3;
	if (e->state >= AOBS_STATE__COUNT)
		return -4;
	/* comm/name must be NUL terminated within their fields */
	if (e->comm[AOBS_COMM_MAX - 1] != '\0')
		return -5;
	if (e->name[AOBS_NAME_MAX - 1] != '\0')
		return -5;
	return 0;
}

/* ------------------------------------------------------------------ */
/* Ring (single producer at a time under the caller's lock)             */
/* ------------------------------------------------------------------ */

struct aobs_ring {
	struct aobs_event ev[AOBS_RING];
	uint64_t next_seq;		/* 1-based; slot = (seq-1) % AOBS_RING */
	uint64_t dropped;		/* overwritten before read */
};

static inline void aobs_ring_init(struct aobs_ring *r)
{
	memset(r, 0, sizeof(*r));
	r->next_seq = 1;
}

/* Push and return the sequence number assigned.  Caller serialises. */
static inline uint64_t aobs_ring_push(struct aobs_ring *r, const struct aobs_event *e)
{
	uint64_t seq = r->next_seq;
	struct aobs_event *slot = &r->ev[(seq - 1) % AOBS_RING];

	if (slot->seq != 0 && slot->seq == seq - AOBS_RING)
		r->dropped++;
	*slot = *e;
	slot->seq = seq;
	r->next_seq++;
	return seq;
}

/* Number of events currently retained (<= AOBS_RING). */
static inline uint64_t aobs_ring_stored(const struct aobs_ring *r)
{
	return r->next_seq - 1 < AOBS_RING ? r->next_seq - 1 : AOBS_RING;
}

/* Oldest retained sequence number. */
static inline uint64_t aobs_ring_first(const struct aobs_ring *r)
{
	return r->next_seq > AOBS_RING ? r->next_seq - AOBS_RING : 1;
}

/* Copy the i-th retained event (0 = oldest) into *out.  Returns 1 on hit. */
static inline int aobs_ring_get(const struct aobs_ring *r, uint64_t idx,
				struct aobs_event *out)
{
	uint64_t seq;
	const struct aobs_event *slot;

	if (idx >= aobs_ring_stored(r))
		return 0;
	seq = aobs_ring_first(r) + idx;
	slot = &r->ev[(seq - 1) % AOBS_RING];
	if (slot->seq != seq)
		return 0;
	*out = *slot;
	return 1;
}

/* A reader may drop its lock between records. Never slide its window. */
static inline int aobs_ring_get_seq(const struct aobs_ring *r, uint64_t seq,
				    struct aobs_event *out)
{
	uint64_t first = aobs_ring_first(r);

	return seq >= first && aobs_ring_get(r, seq - first, out);
}

/* ------------------------------------------------------------------ */
/* Lifecycle identity table                                            */
/* ------------------------------------------------------------------ */

struct aobs_life {
	uint64_t first_seen_ns;
	uint64_t last_seen_ns;
	uint64_t count;
	uint64_t first_seq;
	uint64_t last_seq;
	int32_t last_pid;
	int32_t last_tgid;
	uint32_t kind;
	uint32_t stage;
	uint32_t last_state;
	int32_t last_ret;
	char comm[AOBS_COMM_MAX];
	char name[AOBS_NAME_MAX];
};

struct aobs_life_table {
	struct aobs_life row[AOBS_LIFE_MAX];
	uint32_t used;
	uint32_t overflows;
};

static inline void aobs_life_init(struct aobs_life_table *t)
{
	memset(t, 0, sizeof(*t));
}

/* Update (or append) the row for (kind, stage, comm, name).  Identity is
 * exactly those four fields so repeated exec of the same image collapses
 * into one row with count++ while a renamed/rebound image gets its own row.
 * Returns row index (>= 0) or -1 when the table is full (overflow counted).
 * Never evicts: first_seen would be lost. */
static inline int aobs_life_update(struct aobs_life_table *t, const struct aobs_event *e)
{
	unsigned int i;
	struct aobs_life *row;
	int found = 0;

	if (!t || !e)
		return -1;
	for (i = 0; i < t->used && i < AOBS_LIFE_MAX; i++) {
		row = &t->row[i];
		if (row->kind != e->kind || row->stage != e->stage)
			continue;
		if (memcmp(row->comm, e->comm, AOBS_COMM_MAX) != 0)
			continue;
		if (memcmp(row->name, e->name, AOBS_NAME_MAX) != 0)
			continue;
		found = 1;
		break;
	}
	if (!found) {
		if (t->used >= AOBS_LIFE_MAX) {
			t->overflows++;
			return -1;
		}
		row = &t->row[t->used++];
		memset(row, 0, sizeof(*row));
		row->kind = e->kind;
		row->stage = e->stage;
		memcpy(row->comm, e->comm, AOBS_COMM_MAX);
		memcpy(row->name, e->name, AOBS_NAME_MAX);
		row->first_seen_ns = e->boot_ns;
		row->first_seq = e->seq;
	}
	row->last_seen_ns = e->boot_ns;
	row->last_seq = e->seq;
	row->last_pid = e->pid;
	row->last_tgid = e->tgid;
	row->last_state = e->state;
	row->last_ret = e->ret;
	row->count++;
	return (int)(row - t->row);
}

/* ------------------------------------------------------------------ */
/* Stage classification                                                */
/* ------------------------------------------------------------------ */

/*
 * Classify an exec from the exact tracepoint filename + task comm.
 * Returns an aobs_stage or -1 when not an allowlisted startup identity.
 * Same allowlist as ADIAG (kept identical on purpose so the legacy and P7
 * views agree), extended with APEX (apexd) which maps to APEX_MOUNT.
 */
static inline int aobs_classify_exec(const char *path, const char *comm)
{
	const char *base;

	if (!path || !comm)
		return -1;
	if (aobs_text_equal(path, "/init"))
		return AOBS_ST_FIRST_STAGE_INIT;
	if (aobs_text_equal(path, "/system/bin/init"))
		return AOBS_ST_SECOND_STAGE_INIT;
	if (aobs_text_equal(path, "/system/bin/servicemanager"))
		return AOBS_ST_SERVICEMANAGER;
	if (aobs_text_equal(path, "/system/bin/hwservicemanager"))
		return AOBS_ST_HWSERVICEMANAGER;
	if (aobs_text_equal(path, "/system/bin/vold"))
		return AOBS_ST_VOLD;
	if (aobs_text_equal(path, "/system/bin/apexd"))
		return AOBS_ST_APEX_MOUNT;
	if (aobs_text_equal(path, "/system/bin/surfaceflinger") &&
	    aobs_text_equal(comm, "surfaceflinger"))
		return AOBS_ST_SURFACEFLINGER;
	if (aobs_text_equal(comm, "system_server") &&
	    (aobs_text_equal(path, "/system/bin/app_process64") ||
	     aobs_text_equal(path, "/system/bin/app_process")))
		return AOBS_ST_SYSTEM_SERVER;
	if ((aobs_text_equal(comm, "zygote") || aobs_text_equal(comm, "zygote64")) &&
	    (aobs_text_equal(path, "/system/bin/app_process") ||
	     aobs_text_equal(path, "/system/bin/app_process64") ||
	     aobs_text_equal(path, "/system/bin/zygote") ||
	     aobs_text_equal(path, "/system/bin/zygote64")))
		return AOBS_ST_ZYGOTE;
	base = aobs_basename(path);
	/* AIDL instances: android.hardware.security.keymaster-service.qti
	 * (dot suffix) or the plain service name; keymint strongbox etc.
	 * HIDL: android.hardware.keymaster@4.1-service (digit after '@'). */
	if (aobs_token_prefix(base, "android.hardware.security.keymaster-service") ||
	    aobs_token_prefix(base, "android.hardware.security.keymint-service") ||
	    (aobs_has_prefix(base, "android.hardware.keymaster@") &&
	     base[27] >= '0' && base[27] <= '9'))
		return AOBS_ST_KEYMASTER;
	return -1;
}

/*
 * Mount target classification.  Called with the mount POINT (d_path of the
 * target path), the filesystem type, and the source device basename.  The
 * mount point is the primary key (prefix, longest first).  Only the
 * device-source basename supplies a heuristic dm-prefixed/raw-block hint; fs
 * type is not used and neither hint proves the backing target/hardware.
 * Returns an aobs_stage or -1 when not a P7 target.
 */
static inline int aobs_classify_mount(const char *mountpoint, const char *fstype,
				      const char *src_base)
{
	if (!mountpoint || !*mountpoint)
		return -1;
	/* APEX: /apex itself or any direct child (/apex/com.android.*). */
	if (aobs_text_equal(mountpoint, "/apex") || aobs_has_prefix(mountpoint, "/apex/"))
		return AOBS_ST_APEX_MOUNT;
	if (aobs_text_equal(mountpoint, "/metadata") || aobs_has_prefix(mountpoint, "/metadata/"))
		return AOBS_ST_METADATA_MOUNT;
	if (aobs_text_equal(mountpoint, "/system") || aobs_has_prefix(mountpoint, "/system/"))
		return AOBS_ST_SYSTEM_MOUNT;
	if (aobs_text_equal(mountpoint, "/vendor") || aobs_has_prefix(mountpoint, "/vendor/"))
		return AOBS_ST_VENDOR_MOUNT;
	if (aobs_text_equal(mountpoint, "/product") || aobs_has_prefix(mountpoint, "/product/"))
		return AOBS_ST_PRODUCT_MOUNT;
	/* dm-* device-backed mount candidate.  dm-verity/default-key/crypt and
	 * other dm maps also land here: this is a name heuristic, not proof
	 * that the table target is dm-linear. */
	if (src_base && aobs_has_prefix(src_base, "dm-"))
		return AOBS_ST_DM_LINEAR_MOUNT;
	/* Raw block/loop mount candidate.  sd-, mmcblk- or loop-prefixed names identify the
	 * observed device name: mmcblk can be eMMC/SD, loop can have other
	 * backing, so this does not prove UFS hardware. */
	if (src_base && (aobs_has_prefix(src_base, "sd") ||
			 aobs_has_prefix(src_base, "mmcblk") ||
			 aobs_has_prefix(src_base, "loop")))
		return AOBS_ST_UFS_MOUNT;
	(void)fstype;
	return -1;
}

/*
 * Fold an event into the per-stage state table.  This is the single place
 * that decides READY/BLOCKED/EXECUTED/EXITED/UNKNOWN.  Conservative:
 *   EXEC               -> EXECUTED (never READY)
 *   EXIT               -> EXITED (non-zero exit counted; "crashed" marker)
 *   REGISTERED         -> kernel REGISTERED events are probe health and
 *                         land in no stage row (service registration is
 *                         userspace-only; it is never faked here)
 *   SELINUX_READY      -> READY for selinux_init
 *   MOUNT ret==0       -> READY for that mount target
 *   MOUNT ret!=0       -> BLOCKED for that mount target (sticky)
 */
struct aobs_stage_row {
	uint32_t state;
	uint32_t executed;
	uint32_t exited;
	uint32_t exited_nonzero;
	uint32_t ready_evidence;
	uint32_t blocked_evidence;
	uint32_t mounts_ok;
	uint32_t mounts_fail;
	int32_t last_pid;
	int32_t last_ret;
	uint64_t last_ns;
};

struct aobs_stage_table {
	struct aobs_stage_row row[AOBS_ST__COUNT];
};

static inline void aobs_stage_init(struct aobs_stage_table *t)
{
	memset(t, 0, sizeof(*t));
}

static inline void aobs_stage_recompute(struct aobs_stage_row *r)
{
	if (r->blocked_evidence)
		r->state = AOBS_BLOCKED;
	else if (r->ready_evidence)
		r->state = AOBS_READY;
	else if (r->exited)
		r->state = AOBS_EXITED;
	else if (r->executed)
		r->state = AOBS_EXECUTED;
	else
		r->state = AOBS_UNKNOWN;
}

/* "crashed" marker: at least one EXIT with a non-zero code for the stage. */
static inline int aobs_stage_crashed(const struct aobs_stage_row *r)
{
	return r->exited_nonzero > 0;
}

static inline void aobs_stage_fold(struct aobs_stage_table *t, const struct aobs_event *e)
{
	struct aobs_stage_row *r;

	if (!t || !e || e->stage >= AOBS_ST__COUNT)
		return;		/* AOBS_ST_NONE probe-health rows fold nowhere */
	if (e->kind == AOBS_KIND_REGISTERED)
		return;		/* probe health; not a stage result */
	r = &t->row[e->stage];
	r->last_ns = e->boot_ns;
	switch (e->kind) {
	case AOBS_KIND_EXEC:
		r->executed++;
		r->last_pid = e->pid;
		break;
	case AOBS_KIND_EXIT:
		r->exited++;
		if (e->ret)
			r->exited_nonzero++;
		r->last_pid = e->pid;
		r->last_ret = e->ret;
		break;
	case AOBS_KIND_MOUNT:
		r->last_pid = e->pid;
		r->last_ret = e->ret;
		if (e->ret == 0) {
			r->ready_evidence++;
			r->mounts_ok++;
		} else {
			r->blocked_evidence++;
			r->mounts_fail++;
		}
		break;
	case AOBS_KIND_SELINUX_READY:
		r->ready_evidence++;
		r->last_pid = e->pid;
		break;
	default:
		return;
	}
	aobs_stage_recompute(r);
}

/* Marker names for the /proc stage table (P7 requires SEPARATE markers). */
static inline const char *aobs_stage_marker(const struct aobs_stage_row *r)
{
	if (!r)
		return "unknown";
	if (r->state == AOBS_BLOCKED)
		return "mount-blocked";
	if (r->state == AOBS_READY)
		return r->executed ? "process-executed" : "service-ready";
	if (aobs_stage_crashed(r))
		return "service-crashed";
	if (r->state == AOBS_EXITED)
		return "process-exited";
	if (r->state == AOBS_EXECUTED)
		return "process-executed";
	return "unknown";
}

/* ------------------------------------------------------------------ */
/* UDC arbitration policy (userspace helper udc_arbiter.c links here)    */
/* ------------------------------------------------------------------ */

enum aobs_udc_action {
	AOBS_UDC_NOOP = 0,		/* nothing to do / already ours */
	AOBS_UDC_WAIT,			/* Android gadget owns it: keep hands off */
	AOBS_UDC_TAKE,			/* unbound: diag may write UDC to its own gadget */
	AOBS_UDC_RELEASE,		/* Android gadget appeared: unbind ours */
	AOBS_UDC_REJECT,		/* inconsistent sysfs: refuse */
};

struct aobs_udc_view {
	/* /sys/class/udc/<udc>/state content: "not attached", "configured"... */
	const char *state;
	/* 1 when /sys/class/udc/<udc>/uevent has USB_UDC_DRIVER=... */
	int uevent_has_driver;
	/* our own configfs gadget's UDC attribute: "", "none", or a name */
	const char *our_udc_attr;
	/* 1 when /config/android_usb exists, or a foreign configfs gadget's
	 * UDC attribute names this udc */
	int android_gadget_present;
	/* name Android wrote into its UDC attribute, or NULL */
	const char *android_gadget_udc;
};

/* Pure decision.  The helper never writes to Android's gadget nodes; the
 * only write paths are OUR gadget's UDC file (take/release). */
static inline enum aobs_udc_action aobs_udc_decide(const struct aobs_udc_view *v,
						   const char *udc)
{
	int bound_by_kernel_driver;
	int ours_bound;

	if (!v || !udc || !*udc)
		return AOBS_UDC_REJECT;
	bound_by_kernel_driver = v->uevent_has_driver;
	ours_bound = v->our_udc_attr && aobs_text_equal(v->our_udc_attr, udc);

	/* Android gadget claiming this UDC always wins, whether or not the
	 * kernel has finished binding it. */
	if (v->android_gadget_present && v->android_gadget_udc &&
	    aobs_text_equal(v->android_gadget_udc, udc)) {
		if (ours_bound)
			return AOBS_UDC_RELEASE;
		return AOBS_UDC_WAIT;
	}
	/* /config/android_usb present (or a foreign gadget exists) but no
	 * UDC written yet: Android is about to take it.  Do not grab it
	 * first; release if we have it. */
	if (v->android_gadget_present) {
		if (ours_bound)
			return AOBS_UDC_RELEASE;
		return AOBS_UDC_WAIT;
	}
	/* Kernel says a driver is bound (uevent USB_UDC_DRIVER).  If it is
	 * ours, nothing to do; otherwise wait. */
	if (bound_by_kernel_driver)
		return ours_bound ? AOBS_UDC_NOOP : AOBS_UDC_WAIT;
	/* state must be the unattached string; anything else without a
	 * driver is inconsistent -> reject rather than guess. */
	if (!v->state || !aobs_text_equal(v->state, "not attached"))
		return AOBS_UDC_REJECT;
	/* Some foreign gadget (not ours, not /config/android_usb) wrote
	 * this UDC name into its own UDC attribute: that is an owner. */
	if (v->our_udc_attr && *v->our_udc_attr && !ours_bound &&
	    !aobs_text_equal(v->our_udc_attr, "none"))
		return AOBS_UDC_REJECT;
	if (ours_bound)
		return AOBS_UDC_NOOP;
	return AOBS_UDC_TAKE;
}

static inline const char *aobs_udc_action_name(enum aobs_udc_action a)
{
	static const char *const names[] = {
		"NOOP", "WAIT", "TAKE", "RELEASE", "REJECT",
	};
	return (unsigned int)a < 5 ? names[a] : "INVALID";
}

#endif /* BEGONIA_ANDROID_OBS_CORE_H */
