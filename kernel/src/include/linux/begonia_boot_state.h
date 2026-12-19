/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_BEGONIA_BOOT_STATE_H
#define _LINUX_BEGONIA_BOOT_STATE_H

#include <linux/types.h>

/*
 * Begonia (MT6785) unified boot status framework (P3-C.9.3).
 *
 * This is a fixed-capacity, lock-protected table of per-subsystem boot
 * records plus a ring of the last BEGONIA_BOOT_MSG_MAX diagnostic messages.
 * There is no dynamic allocation and every update is bounded.  All functions
 * are safe from early boot and from atomic/interrupt context.  Timestamps are
 * CLOCK_MONOTONIC milliseconds only after timekeeping is initialized: the
 * framework never calls ktime_get() before timekeeping_init() has completed
 * (the clocksource pointer in the timekeeper is still NULL before that point).
 * Events recorded earlier are stored normally - state, detail, ring order and
 * counters are complete - but their timestamp field is BEGONIA_BOOT_TS_UNKNOWN.
 * timekeeping_init() calls begonia_boot_state_time_ready() once CLOCK_MONOTONIC
 * is readable; from then on timestamps are real monotonic milliseconds.
 * The update and read helpers never print to
 * the kernel log.  Only the one-time late_initcall summary and an explicit
 * begonia_boot_state_dump_printk() call emit log lines, and both copy their
 * data out before printing, so there is no printk -> dashboard recursion.
 *
 * Text format (used by /proc/begonia_boot_state and
 * begonia_boot_state_format()):
 *
 *   # begonia-boot-state v1
 *   meta event_seq=<u32> msg_seq=<u32> stage_id=<u32> stage=<name> stage_ts_ms=<u64> last_errno=<int> wdt_pings=<u32>
 *   subsystem <name> <STATE> <errno> <timestamp_ms> <stage_id> <detail>
 *   ...
 *   message <seq> <timestamp_ms> <text>
 *   ...
 *
 * One "subsystem" line is emitted for every enum value below in enum order,
 * including records never set (state NOT_STARTED, timestamp 0, empty detail).
 * A recorded row or message whose event happened before timekeeping was ready
 * carries the sentinel timestamp BEGONIA_BOOT_TS_UNKNOWN (18446744073709551615).
 * Fields are separated by one space; detail/text is the remainder of the line
 * and may be empty.  Control characters and non-ASCII bytes are replaced by
 * spaces when a record or message is stored, so a record is always one line.
 * State names are the enum suffixes: NOT_STARTED, INITIALIZING, READY,
 * DEFERRED, FAILED, UNVERIFIED.  "last_errno" is the most recent non-zero
 * errno passed to begonia_boot_state_set().  "message" lines are oldest to
 * newest.  Readers must tolerate additional meta keys and future states.
 */

#define BEGONIA_BOOT_SUBSYS_MAX		32
#define BEGONIA_BOOT_MSG_MAX		16
#define BEGONIA_BOOT_DETAIL_LEN		96
#define BEGONIA_BOOT_MSG_LEN		128
#define BEGONIA_BOOT_STAGE_NAME_LEN	24

/*
 * Timestamp stored for events recorded before timekeeping is initialized and
 * for never-set records.  ktime_to_ms(ktime_get()) cannot reach it on a
 * 64-bit kernel, so it is unambiguous in the text format.
 */
#define BEGONIA_BOOT_TS_UNKNOWN		(~(u64)0)

enum begonia_boot_state_value {
	BEGONIA_BOOT_NOT_STARTED = 0,
	BEGONIA_BOOT_INITIALIZING,
	BEGONIA_BOOT_READY,
	BEGONIA_BOOT_DEFERRED,
	BEGONIA_BOOT_FAILED,
	BEGONIA_BOOT_UNVERIFIED,
};

/*
 * Stable subsystem ids for the procfs/host text format.  Append new values
 * before BEGONIA_BOOT_SUBSYS_COUNT; do not renumber existing entries.
 */
enum begonia_boot_subsystem {
	BEGONIA_BOOT_SUBSYS_CPU_SMP = 0,
	BEGONIA_BOOT_SUBSYS_MEMORY,
	BEGONIA_BOOT_SUBSYS_PINCTRL,
	BEGONIA_BOOT_SUBSYS_PMIC,
	BEGONIA_BOOT_SUBSYS_REGULATOR,
	BEGONIA_BOOT_SUBSYS_WATCHDOG,
	BEGONIA_BOOT_SUBSYS_UFS_PHY,
	BEGONIA_BOOT_SUBSYS_UFS_LINK,
	BEGONIA_BOOT_SUBSYS_UFS_LUN,
	BEGONIA_BOOT_SUBSYS_GPT,
	BEGONIA_BOOT_SUBSYS_USB_PHY,
	BEGONIA_BOOT_SUBSYS_MTU3,
	BEGONIA_BOOT_SUBSYS_UDC,
	BEGONIA_BOOT_SUBSYS_DISPLAY,
	BEGONIA_BOOT_SUBSYS_ANDROID_INIT,
	BEGONIA_BOOT_SUBSYS_UART,
	BEGONIA_BOOT_SUBSYS_DT_FIXUP,
	BEGONIA_BOOT_SUBSYS_COUNT,
};

/* Stage identifiers for begonia_boot_state_stage(). */
enum begonia_boot_stage_id {
	BEGONIA_BOOT_STAGE_NONE = 0,
	BEGONIA_BOOT_STAGE_EARLY,
	BEGONIA_BOOT_STAGE_CORE,
	BEGONIA_BOOT_STAGE_POSTCORE,
	BEGONIA_BOOT_STAGE_ARCH,
	BEGONIA_BOOT_STAGE_SUBSYS,
	BEGONIA_BOOT_STAGE_FS,
	BEGONIA_BOOT_STAGE_DEVICE,
	BEGONIA_BOOT_STAGE_LATE,
	BEGONIA_BOOT_STAGE_INIT_EXEC,
	BEGONIA_BOOT_STAGE_ANDROID_INIT,
};

struct begonia_boot_record {
	enum begonia_boot_subsystem subsystem;
	enum begonia_boot_state_value state;
	unsigned int stage_id;
	int err;
	u64 timestamp_ms;
	bool recorded;
	char detail[BEGONIA_BOOT_DETAIL_LEN];
};

struct begonia_boot_message {
	u32 seq;
	u64 timestamp_ms;
	char text[BEGONIA_BOOT_MSG_LEN];
};

struct begonia_boot_meta {
	u32 event_seq;
	u32 msg_seq;
	u32 stage_id;
	u32 message_count;
	u32 wdt_ping_count;
	u64 stage_ts_ms;
	int last_errno;
};

/* Watchdog status snapshot (declared unconditionally: the !CONFIG stub uses it). */
struct begonia_boot_wdt_status {
	bool hw_running;
	bool active;
	u32 timeout_ms;
	u32 max_hw_heartbeat_ms;
	u32 ping_count;
	u64 last_ping_ms;
	int last_result;
	char worker[24];
};

#ifdef CONFIG_BEGONIA_BOOT_STATE

unsigned int begonia_boot_state_subsys_count(void);
const char *begonia_boot_state_subsys_name(enum begonia_boot_subsystem subsystem);
const char *begonia_boot_state_state_name(enum begonia_boot_state_value state);
const char *begonia_boot_state_stage_name(u32 stage_id);

/*
 * Lifecycle gate for timestamping.  timekeeping_init() calls
 * begonia_boot_state_time_ready() after CLOCK_MONOTONIC can be read through
 * ktime_get(); until then begonia_boot_state_{set,stage,msg,wdt_ping}()
 * record BEGONIA_BOOT_TS_UNKNOWN without touching any clocksource.  The
 * flag is published with release semantics and read with acquire semantics.
 */
void begonia_boot_state_time_ready(void);
bool begonia_boot_state_time_is_ready(void);

/*
 * Record the latest state of a subsystem.  A non-zero @err with READY is
 * downgraded to FAILED so a green row always means an error-free result.
 * Invalid subsystem ids are ignored; an invalid state is stored UNVERIFIED
 * with errno -EINVAL.  @fmt may be NULL for an empty detail.
 */
void begonia_boot_state_set(enum begonia_boot_subsystem subsystem,
			    enum begonia_boot_state_value state, int err,
			    const char *fmt, ...);

/* Advance the last-confirmed boot stage and its monotonic timestamp. */
void begonia_boot_state_stage(u32 stage_id);

/* Append one key diagnostic message to the fixed-size ring. */
void begonia_boot_state_msg(const char *fmt, ...);

/*
 * Copy one subsystem record.  Never-set records are returned as NOT_STARTED
 * with recorded=false.  Returns 0 on success, -EINVAL for a bad id or NULL.
 */
int begonia_boot_state_get(enum begonia_boot_subsystem subsystem,
			   struct begonia_boot_record *out);

/*
 * Copy message @index in chronological order (0 = oldest retained).  Returns
 * 0 on success, -ENOENT when out of range, -EINVAL for a NULL output.
 */
int begonia_boot_state_get_message(unsigned int index,
				   struct begonia_boot_message *out);
unsigned int begonia_boot_state_message_count(void);
void begonia_boot_state_get_meta(struct begonia_boot_meta *out);
u32 begonia_boot_state_event_seq(void);

/*
 * Watchdog liveness hook: wire this into mtk_wdt.c's ping path.  The first
 * ping upgrades the watchdog record from DT/armed-unverified to READY; every
 * call increments the ping counter without waking the dashboard redraw path.
 */
void begonia_boot_state_wdt_ping(void);


void begonia_boot_state_wdt_update(bool hw_running, u32 timeout_ms,
				   u32 max_hw_heartbeat_ms, int last_result,
				   const char *worker);
void begonia_boot_state_get_wdt(struct begonia_boot_wdt_status *out);
u64 begonia_boot_state_last_wdt_ping_ms(void);
u64 begonia_boot_now_ms(void);

/* Print a full snapshot via pr_info()/pr_warn() without holding the lock. */
void begonia_boot_state_dump_printk(void);

/*
 * Format the same snapshot as /proc/begonia_boot_state into @buf.  Always
 * NUL-terminates when @size > 0 and returns the number of bytes written.
 */
int begonia_boot_state_format(char *buf, size_t size);

#else /* !CONFIG_BEGONIA_BOOT_STATE */

/*
 * Compile-time no-op fallback so existing begonia hooks (DT compat, UFS)
 * stay linkable when the optional framework is disabled.  BEGONIA_BOOT_UI
 * always selects BEGONIA_BOOT_STATE and therefore never uses these stubs.
 */
static inline unsigned int begonia_boot_state_subsys_count(void)
{
	return 0;
}

static inline const char *begonia_boot_state_subsys_name(
	enum begonia_boot_subsystem subsystem)
{
	return "unknown";
}

static inline const char *begonia_boot_state_state_name(
	enum begonia_boot_state_value state)
{
	return "UNKNOWN";
}

static inline const char *begonia_boot_state_stage_name(u32 stage_id)
{
	return "unknown";
}

static inline void begonia_boot_state_set(
	enum begonia_boot_subsystem subsystem,
	enum begonia_boot_state_value state, int err, const char *fmt, ...)
{
}

static inline void begonia_boot_state_stage(u32 stage_id)
{
}

static inline void begonia_boot_state_time_ready(void)
{
}

static inline bool begonia_boot_state_time_is_ready(void)
{
	return false;
}

static inline u64 begonia_boot_now_ms(void)
{
	return BEGONIA_BOOT_TS_UNKNOWN;
}

static inline void begonia_boot_state_msg(const char *fmt, ...)
{
}

static inline int begonia_boot_state_get(
	enum begonia_boot_subsystem subsystem,
	struct begonia_boot_record *out)
{
	return -1;
}

static inline int begonia_boot_state_get_message(unsigned int index,
						 struct begonia_boot_message *out)
{
	return -1;
}

static inline unsigned int begonia_boot_state_message_count(void)
{
	return 0;
}

static inline void begonia_boot_state_get_meta(struct begonia_boot_meta *out)
{
	if (out) {
		out->event_seq = 0;
		out->msg_seq = 0;
		out->stage_id = 0;
		out->message_count = 0;
		out->wdt_ping_count = 0;
		out->stage_ts_ms = 0;
		out->last_errno = 0;
	}
}

static inline u32 begonia_boot_state_event_seq(void)
{
	return 0;
}

static inline void begonia_boot_state_wdt_update(bool hw_running, u32 timeout_ms,
						  u32 max_hw_heartbeat_ms, int last_result,
						  const char *worker)
{
}

static inline void begonia_boot_state_get_wdt(struct begonia_boot_wdt_status *out)
{
	if (out) {
		out->hw_running = false;
		out->active = false;
		out->timeout_ms = 0;
		out->max_hw_heartbeat_ms = 0;
		out->ping_count = 0;
		out->last_ping_ms = BEGONIA_BOOT_TS_UNKNOWN;
		out->last_result = 0;
		out->worker[0] = 0;
	}
}

static inline u64 begonia_boot_state_last_wdt_ping_ms(void)
{
	return BEGONIA_BOOT_TS_UNKNOWN;
}

static inline void begonia_boot_state_wdt_ping(void)
{
}

static inline void begonia_boot_state_dump_printk(void)
{
}

static inline int begonia_boot_state_format(char *buf, size_t size)
{
	if (buf && size)
		buf[0] = '\0';
	return 0;
}

#endif /* CONFIG_BEGONIA_BOOT_STATE */

#endif /* _LINUX_BEGONIA_BOOT_STATE_H */
