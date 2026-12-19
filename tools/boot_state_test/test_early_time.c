#define _GNU_SOURCE
#include <stdio.h>
#include <string.h>
#include <linux/begonia_boot_state.h>
#include <linux/kernel.h>
#include "shim_runtime.h"

static int checks;
static int failures;

#define CHECK(cond) do {						\
	checks++;							\
	if (!(cond)) {							\
		failures++;						\
		fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__,	\
			#cond);						\
	}								\
} while (0)

#define CHECK_INT(actual, expected) do {				\
	long long a_ = (long long)(actual);				\
	long long e_ = (long long)(expected);				\
	checks++;							\
	if (a_ != e_) {							\
		failures++;						\
		fprintf(stderr, "FAIL %s:%d: %s = %lld, expected %lld\n", \
			__FILE__, __LINE__, #actual, a_, e_);		\
	}								\
} while (0)

#define CHECK_STR(actual, expected) do {				\
	const char *a_ = (actual);					\
	const char *e_ = (expected);					\
	checks++;							\
	if (strcmp(a_, e_)) {						\
		failures++;						\
		fprintf(stderr, "FAIL %s:%d: got \"%s\", expected \"%s\"\n", \
			__FILE__, __LINE__, a_, e_);			\
	}								\
} while (0)

#define UNK_TS "18446744073709551615"

/*
 * Models the real boot order: setup_arch() -> begonia_dt_compat_early_fixup()
 * updates boot state before timekeeping_init() has made CLOCK_MONOTONIC
 * readable.  ktime_get() must not be reached in that window (on the target
 * the timekeeper clocksource is still NULL there), while every event must
 * still be recorded.  After begonia_boot_state_time_ready() (called by
 * timekeeping_init()) timestamps become real monotonic milliseconds.
 */
int main(void)
{
	char text[16384];
	struct begonia_boot_record rec;
	struct begonia_boot_message msg;
	struct begonia_boot_meta meta;
	int len;
	unsigned int i;

	printf("begonia_boot_state early-timekeeping host tests\n");
	CHECK_INT(BEGONIA_BOOT_TS_UNKNOWN, ~(unsigned long long)0);
	CHECK(!begonia_boot_state_time_is_ready());
	CHECK_INT(shim_ktime_get_calls, 0);

	/* ---- Phase 1: early fixup window, before timekeeping_init() ---- */
	shim_monotonic_ns = 1000000000ULL; /* would read as 1000 ms */
	begonia_boot_state_stage(BEGONIA_BOOT_STAGE_EARLY);
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DT_FIXUP,
		BEGONIA_BOOT_READY, 0, "early fixup done");
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_PHY,
		BEGONIA_BOOT_DEFERRED, -517, "waiting for supply");
	begonia_boot_state_msg("early message %d", 1);
	begonia_boot_state_wdt_ping();
	begonia_boot_state_wdt_ping();

	/* The clocksource must never have been touched in this window. */
	CHECK_INT(shim_ktime_get_calls, 0);
	CHECK(!begonia_boot_state_time_is_ready());

	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.event_seq, 5);
	CHECK_INT(meta.msg_seq, 1);
	CHECK_INT(meta.stage_id, BEGONIA_BOOT_STAGE_EARLY);
	CHECK_INT(meta.stage_ts_ms, BEGONIA_BOOT_TS_UNKNOWN);
	CHECK_INT(meta.last_errno, -517);
	CHECK_INT(meta.wdt_ping_count, 2);
	CHECK_INT(meta.message_count, 1);
	CHECK_INT(begonia_boot_state_event_seq(), 5);

	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_DT_FIXUP, &rec), 0);
	CHECK(rec.recorded);
	CHECK_INT(rec.state, BEGONIA_BOOT_READY);
	CHECK_INT(rec.err, 0);
	CHECK_INT(rec.timestamp_ms, BEGONIA_BOOT_TS_UNKNOWN);
	CHECK_INT(rec.stage_id, BEGONIA_BOOT_STAGE_EARLY);
	CHECK_STR(rec.detail, "early fixup done");

	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_UFS_PHY, &rec), 0);
	CHECK(rec.recorded);
	CHECK_INT(rec.state, BEGONIA_BOOT_DEFERRED);
	CHECK_INT(rec.err, -517);
	CHECK_INT(rec.timestamp_ms, BEGONIA_BOOT_TS_UNKNOWN);
	CHECK_STR(rec.detail, "waiting for supply");

	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_WATCHDOG, &rec), 0);
	CHECK(rec.recorded);
	CHECK_INT(rec.state, BEGONIA_BOOT_READY);
	CHECK_INT(rec.timestamp_ms, BEGONIA_BOOT_TS_UNKNOWN);
	CHECK_INT(rec.stage_id, BEGONIA_BOOT_STAGE_EARLY);
	CHECK_STR(rec.detail, "ping ok (#1)");

	CHECK_INT(begonia_boot_state_get_message(0, &msg), 0);
	CHECK_INT(msg.seq, 1);
	CHECK_INT(msg.timestamp_ms, BEGONIA_BOOT_TS_UNKNOWN);
	CHECK_STR(msg.text, "early message 1");

	/* A never-set subsystem is still NOT_STARTED with timestamp 0. */
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_GPT, &rec), 0);
	CHECK(!rec.recorded);
	CHECK_INT(rec.state, BEGONIA_BOOT_NOT_STARTED);
	CHECK_INT(rec.timestamp_ms, 0);

	/* Text format exposes the sentinel for recorded early events. */
	len = begonia_boot_state_format(text, sizeof(text));
	CHECK(len > 0);
	CHECK_INT(len, strlen(text));
	CHECK(strstr(text, "meta event_seq=5 msg_seq=1 stage_id=1 stage=early stage_ts_ms=" UNK_TS " last_errno=-517 wdt_pings=2\n") != NULL);
	CHECK(strstr(text, "subsystem dt_fixup READY 0 " UNK_TS " 1 early fixup done\n") != NULL);
	CHECK(strstr(text, "subsystem ufs_phy DEFERRED -517 " UNK_TS " 1 waiting for supply\n") != NULL);
	CHECK(strstr(text, "subsystem watchdog READY 0 " UNK_TS " 1 ping ok (#1)\n") != NULL);
	CHECK(strstr(text, "subsystem gpt NOT_STARTED 0 0 0 \n") != NULL);
	CHECK(strstr(text, "message 1 " UNK_TS " early message 1\n") != NULL);

	/* Repeated calls stay side-effect free with respect to time. */
	CHECK_INT(begonia_boot_state_format(text, sizeof(text)), len);
	CHECK_INT(shim_ktime_get_calls, 0);

	/* ---- Phase 2: timekeeping_init() opened the gate ---- */
	shim_monotonic_ns = 2500000000ULL; /* 2500 ms */
	begonia_boot_state_time_ready();
	begonia_boot_state_time_ready(); /* idempotent */
	CHECK(begonia_boot_state_time_is_ready());
	CHECK_INT(shim_ktime_get_calls, 0);

	begonia_boot_state_stage(BEGONIA_BOOT_STAGE_ARCH);
	CHECK_INT(shim_ktime_get_calls, 1);
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_LINK,
		BEGONIA_BOOT_READY, 0, "link up");
	CHECK_INT(shim_ktime_get_calls, 2);
	begonia_boot_state_msg("late message %d", 2);
	CHECK_INT(shim_ktime_get_calls, 3);
	begonia_boot_state_wdt_ping();
	CHECK_INT(shim_ktime_get_calls, 4);

	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.event_seq, 8);
	CHECK_INT(meta.msg_seq, 2);
	CHECK_INT(meta.stage_id, BEGONIA_BOOT_STAGE_ARCH);
	CHECK_INT(meta.stage_ts_ms, 2500);
	CHECK_INT(meta.wdt_ping_count, 3);
	CHECK_INT(meta.message_count, 2);

	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_UFS_LINK, &rec), 0);
	CHECK(rec.recorded);
	CHECK_INT(rec.state, BEGONIA_BOOT_READY);
	CHECK_INT(rec.timestamp_ms, 2500);
	CHECK_INT(rec.stage_id, BEGONIA_BOOT_STAGE_ARCH);
	CHECK_STR(rec.detail, "link up");

	/* Early records keep their sentinel; they are not rewritten. */
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_DT_FIXUP, &rec), 0);
	CHECK_INT(rec.timestamp_ms, BEGONIA_BOOT_TS_UNKNOWN);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_UFS_PHY, &rec), 0);
	CHECK_INT(rec.timestamp_ms, BEGONIA_BOOT_TS_UNKNOWN);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_WATCHDOG, &rec), 0);
	CHECK_INT(rec.timestamp_ms, BEGONIA_BOOT_TS_UNKNOWN);
	CHECK_STR(rec.detail, "ping ok (#1)");

	CHECK_INT(begonia_boot_state_get_message(0, &msg), 0);
	CHECK_INT(msg.timestamp_ms, BEGONIA_BOOT_TS_UNKNOWN);
	CHECK_INT(begonia_boot_state_get_message(1, &msg), 0);
	CHECK_INT(msg.seq, 2);
	CHECK_INT(msg.timestamp_ms, 2500);
	CHECK_STR(msg.text, "late message 2");

	len = begonia_boot_state_format(text, sizeof(text));
	CHECK(len > 0);
	CHECK_INT(len, strlen(text));
	CHECK(strstr(text, "meta event_seq=8 msg_seq=2 stage_id=4 stage=arch stage_ts_ms=2500 last_errno=-517 wdt_pings=3\n") != NULL);
	CHECK(strstr(text, "subsystem ufs_link READY 0 2500 4 link up\n") != NULL);
	CHECK(strstr(text, "subsystem dt_fixup READY 0 " UNK_TS " 1 early fixup done\n") != NULL);
	CHECK(strstr(text, "message 2 2500 late message 2\n") != NULL);

	/* The one-time style dump prints only recorded rows (4 + 2 messages). */
	shim_printk_reset();
	begonia_boot_state_dump_printk();
	CHECK_INT(shim_printk_count, 1 + 4 + 2);
	CHECK(strstr(shim_printk_lines[0], "stage=arch(4) stage_ts_ms=2500") != NULL);
	for (i = 1; i < shim_printk_count; i++) {
		CHECK(strncmp(shim_printk_lines[i], "begonia-boot-state: ", 20) == 0);
		CHECK(strchr(shim_printk_lines[i], '\n') == NULL);
	}
	shim_printk_reset();

	/* Advancing the clock affects only new events. */
	shim_monotonic_ns = 3600000000ULL; /* 3600 ms */
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UDC,
		BEGONIA_BOOT_READY, 0, "udc registered");
	CHECK_INT(shim_ktime_get_calls, 5);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_UDC, &rec), 0);
	CHECK_INT(rec.timestamp_ms, 3600);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_UFS_LINK, &rec), 0);
	CHECK_INT(rec.timestamp_ms, 2500);

	printf("\n%d checks, %d failure(s)\n", checks, failures);
	if (failures)
		return 1;
	printf("PASS\n");
	return 0;
}
