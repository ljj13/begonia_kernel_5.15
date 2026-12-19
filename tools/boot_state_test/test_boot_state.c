#define _GNU_SOURCE
#include <errno.h>
#include <pthread.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <linux/begonia_boot_state.h>
#include <linux/kernel.h>
#include "shim_runtime.h"
#include "boot_state_parser.h"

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

static char state_text[32768];
static char proc_text[32768];
static char emitted_text[32768];

_Static_assert(BEGONIA_BOOT_SUBSYS_COUNT <= BEGONIA_BOOT_SUBSYS_MAX,
	       "subsystem enum exceeds fixed table");
_Static_assert(BEGONIA_BOOT_MSG_MAX <= 32, "unexpected message ring size");

static const char *const expected_subsys[] = {
	"cpu_smp", "memory", "pinctrl", "pmic", "regulator", "watchdog",
	"ufs_phy", "ufs_link", "ufs_lun", "gpt", "usb_phy", "mtu3", "udc",
	"display", "android_init", "uart", "dt_fixup",
};

static const char *const expected_states[] = {
	"NOT_STARTED", "INITIALIZING", "READY", "DEFERRED", "FAILED",
	"UNVERIFIED",
};

static const char *const expected_stages[] = {
	"none", "early", "core", "postcore", "arch", "subsys", "fs",
	"device", "late", "init_exec", "android_init",
};

static void test_metadata_and_initial_snapshot(void)
{
	char initial[32768];
	struct begonia_boot_meta meta;
	struct begonia_boot_record rec;
	struct begonia_boot_message msg;
	struct bs_snapshot snap;
	char errbuf[256];
	unsigned int i;
	int len;

	printf("--- metadata, names and initial snapshot ---\n");
	CHECK_INT(begonia_boot_state_subsys_count(), BEGONIA_BOOT_SUBSYS_COUNT);
	CHECK_INT(ARRAY_SIZE(expected_subsys), BEGONIA_BOOT_SUBSYS_COUNT);
	for (i = 0; i < BEGONIA_BOOT_SUBSYS_COUNT; i++) {
		const char *name = begonia_boot_state_subsys_name(
			(enum begonia_boot_subsystem)i);

		CHECK(name != NULL);
		CHECK_STR(name, expected_subsys[i]);
		CHECK_INT(begonia_boot_state_get(
			(enum begonia_boot_subsystem)i, &rec), 0);
		CHECK(!rec.recorded);
		CHECK_INT(rec.subsystem, i);
		CHECK_INT(rec.state, BEGONIA_BOOT_NOT_STARTED);
		CHECK_INT(rec.err, 0);
		CHECK_INT(rec.timestamp_ms, 0);
		CHECK_INT(rec.stage_id, 0);
		CHECK_STR(rec.detail, "");
	}
	for (i = 0; i < ARRAY_SIZE(expected_states); i++) {
		CHECK_STR(begonia_boot_state_state_name(
			(enum begonia_boot_state_value)i), expected_states[i]);
	}
	CHECK_STR(begonia_boot_state_state_name(
		(enum begonia_boot_state_value)6), "UNKNOWN");
	CHECK_STR(begonia_boot_state_state_name(
		(enum begonia_boot_state_value)999), "UNKNOWN");
	for (i = 0; i < ARRAY_SIZE(expected_stages); i++)
		CHECK_STR(begonia_boot_state_stage_name(i), expected_stages[i]);
	CHECK_STR(begonia_boot_state_stage_name(999), "unknown");
	CHECK_STR(begonia_boot_state_subsys_name(
		(enum begonia_boot_subsystem)BEGONIA_BOOT_SUBSYS_COUNT),
		"unknown");
	CHECK_STR(begonia_boot_state_subsys_name(
		(enum begonia_boot_subsystem)-1), "unknown");
	CHECK_INT(begonia_boot_state_get((enum begonia_boot_subsystem)-1,
		&rec), -EINVAL);
	CHECK_INT(begonia_boot_state_get(
		(enum begonia_boot_subsystem)BEGONIA_BOOT_SUBSYS_COUNT,
		&rec), -EINVAL);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_PINCTRL, NULL),
		-EINVAL);
	CHECK_INT(begonia_boot_state_event_seq(), 0);
	CHECK_INT(begonia_boot_state_message_count(), 0);
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.event_seq, 0);
	CHECK_INT(meta.msg_seq, 0);
	CHECK_INT(meta.stage_id, 0);
	CHECK_INT(meta.stage_ts_ms, 0);
	CHECK_INT(meta.last_errno, 0);
	CHECK_INT(meta.wdt_ping_count, 0);
	CHECK_INT(meta.message_count, 0);
	CHECK_INT(begonia_boot_state_get_message(0, &msg), -ENOENT);
	CHECK_INT(begonia_boot_state_get_message(0, NULL), -EINVAL);
	begonia_boot_state_get_meta(NULL);

	len = begonia_boot_state_format(initial, sizeof(initial));
	CHECK(len > 0);
	CHECK_INT(len, strlen(initial));
	CHECK(strncmp(initial, "# begonia-boot-state v1\n", 24) == 0);
	CHECK(strstr(initial,
		"meta event_seq=0 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\n")
		!= NULL);
	CHECK(strstr(initial, "subsystem cpu_smp NOT_STARTED 0 0 0 \n")
		!= NULL);
	CHECK(strstr(initial, "subsystem dt_fixup NOT_STARTED 0 0 0 \n")
		!= NULL);
	CHECK(strstr(initial, "message ") == NULL);
	CHECK_INT(bs_parse(initial, &snap, errbuf, sizeof(errbuf)), 0);
	CHECK_INT(snap.nr_subsys, BEGONIA_BOOT_SUBSYS_COUNT);
	CHECK_INT(snap.nr_msgs, 0);
	CHECK_STR(snap.meta.stage, "none");
	CHECK_STR(snap.subsys[BEGONIA_BOOT_SUBSYS_PINCTRL].state,
		"NOT_STARTED");
	CHECK_STR(snap.subsys[BEGONIA_BOOT_SUBSYS_PINCTRL].detail, "");
	CHECK_INT(bs_emit(&snap, emitted_text, sizeof(emitted_text)),
		strlen(initial));
	CHECK_STR(emitted_text, initial);

	shim_printk_reset();
	begonia_boot_state_dump_printk();
	CHECK_INT(shim_printk_count, 1);
	CHECK(strstr(shim_printk_lines[0],
		"begonia-boot-state: v1 event_seq=0 stage=none(0)") != NULL);
	CHECK(strstr(shim_printk_lines[0], "msgs=0") != NULL);
	shim_printk_reset();
}

static void test_late_initcall(void)
{
	struct begonia_boot_meta meta;
	struct begonia_boot_record rec;
	unsigned int i;
	int len;

	printf("--- late_initcall evidence rows ---\n");
	shim_monotonic_ns = 123456789000ULL;
	shim_printk_reset();
	CHECK_INT(shim_initcall_count(), 1);
	shim_run_initcalls();
	shim_run_initcalls();

	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_CPU_SMP, &rec),
		0);
	CHECK(rec.recorded);
	CHECK_INT(rec.state, BEGONIA_BOOT_READY);
	CHECK_INT(rec.err, 0);
	CHECK_INT(rec.timestamp_ms, 123456);
	CHECK_STR(rec.detail, "8/8 CPUs online");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_MEMORY, &rec), 0);
	CHECK(rec.recorded);
	CHECK_INT(rec.state, BEGONIA_BOOT_READY);
	CHECK_INT(rec.err, 0);
	CHECK_INT(rec.timestamp_ms, 123456);
	CHECK_STR(rec.detail, "total 3906 MiB, available 1953 MiB");
	for (i = 0; i < BEGONIA_BOOT_SUBSYS_COUNT; i++) {
		CHECK_INT(begonia_boot_state_get(
			(enum begonia_boot_subsystem)i, &rec), 0);
		CHECK(rec.recorded);
		if (i == BEGONIA_BOOT_SUBSYS_CPU_SMP ||
		    i == BEGONIA_BOOT_SUBSYS_MEMORY)
			CHECK_INT(rec.state, BEGONIA_BOOT_READY);
		else
			CHECK_INT(rec.state, BEGONIA_BOOT_UNVERIFIED);
	}
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_GPT, &rec), 0);
	CHECK_STR(rec.detail, "GPT partition scan not observed");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_USB_PHY, &rec),
		0);
	CHECK_STR(rec.detail, "no USB PHY evidence");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_MTU3, &rec), 0);
	CHECK_STR(rec.detail, "no MTU3 probe evidence");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_UDC, &rec), 0);
	CHECK_STR(rec.detail, "no UDC probe evidence");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_ANDROID_INIT,
		&rec), 0);
	CHECK_STR(rec.detail, "userspace init not observed");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_WATCHDOG, &rec),
		0);
	CHECK_STR(rec.detail, "not observed by kernel");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_UART, &rec), 0);
	CHECK_STR(rec.detail, "UART probe not observed");

	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.event_seq, 3);
	CHECK_INT(begonia_boot_state_event_seq(), 3);
	CHECK_INT(meta.msg_seq, 0);
	CHECK_INT(meta.stage_id, 0);
	CHECK_INT(meta.stage_ts_ms, 0);
	CHECK_INT(meta.last_errno, 0);
	CHECK_INT(meta.wdt_ping_count, 0);
	CHECK_INT(meta.message_count, 0);

	CHECK_INT(shim_printk_count, 1);
	CHECK(strstr(shim_printk_lines[0],
		"begonia-boot-state: summary recorded=17/17") != NULL);
	CHECK(strstr(shim_printk_lines[0], "ready=2") != NULL);
	CHECK(strstr(shim_printk_lines[0], "deferred=0") != NULL);
	CHECK(strstr(shim_printk_lines[0], "failed=0") != NULL);
	CHECK(strstr(shim_printk_lines[0], "unverified=15") != NULL);
	CHECK(strstr(shim_printk_lines[0], "msgs=0") != NULL);
	CHECK(strstr(shim_printk_lines[0], "stage=none") != NULL);
	CHECK(strstr(shim_printk_lines[0], "last_errno=0") != NULL);
	CHECK(strstr(shim_printk_lines[0], "wdt_pings=0") != NULL);

	len = shim_proc_read("begonia_boot_state", proc_text,
			     sizeof(proc_text));
	CHECK(len > 0);
	CHECK_INT(begonia_boot_state_format(state_text, sizeof(state_text)),
		len);
	CHECK_STR(proc_text, state_text);
	CHECK_INT(shim_proc_read("does_not_exist", proc_text,
		sizeof(proc_text)), -1);

	shim_printk_reset();
	begonia_boot_state_dump_printk();
	CHECK_INT(shim_printk_count, 1 + BEGONIA_BOOT_SUBSYS_COUNT);
	CHECK(strstr(shim_printk_lines[0], "event_seq=3") != NULL);
	CHECK(strstr(shim_printk_lines[1],
		"subsystem cpu_smp READY errno=0 ts_ms=123456 stage=0 8/8 CPUs online")
		!= NULL);
	CHECK(strstr(shim_printk_lines[1 + BEGONIA_BOOT_SUBSYS_COUNT - 1],
		"subsystem dt_fixup UNVERIFIED errno=0") != NULL);
	shim_printk_reset();
}

static void test_state_transitions_and_errors(void)
{
	struct begonia_boot_record rec;
	struct begonia_boot_meta meta;
	u32 ev;

	printf("--- state transitions, errno and invalid inputs ---\n");
	shim_monotonic_ns = 5000000000ULL;
	ev = begonia_boot_state_event_seq();
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PINCTRL,
			       BEGONIA_BOOT_INITIALIZING, 0, "probing %s",
			       "pinctrl");
	CHECK_INT(begonia_boot_state_event_seq(), ev + 1);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_PINCTRL, &rec),
		0);
	CHECK(rec.recorded);
	CHECK_INT(rec.state, BEGONIA_BOOT_INITIALIZING);
	CHECK_INT(rec.err, 0);
	CHECK_INT(rec.timestamp_ms, 5000);
	CHECK_STR(rec.detail, "probing pinctrl");
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.last_errno, 0);

	shim_monotonic_ns = 5250000000ULL;
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PINCTRL,
			       BEGONIA_BOOT_READY, 0, "DT reg fixup applied");
	CHECK_INT(begonia_boot_state_event_seq(), ev + 2);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_PINCTRL, &rec),
		0);
	CHECK_INT(rec.state, BEGONIA_BOOT_READY);
	CHECK_INT(rec.err, 0);
	CHECK_INT(rec.timestamp_ms, 5250);
	CHECK_STR(rec.detail, "DT reg fixup applied");

	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PMIC, BEGONIA_BOOT_FAILED,
			       -EINVAL, "bad pmic");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_PMIC, &rec), 0);
	CHECK_INT(rec.state, BEGONIA_BOOT_FAILED);
	CHECK_INT(rec.err, -EINVAL);
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.last_errno, -EINVAL);

	/* READY with an error is not green. */
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_REGULATOR,
			       BEGONIA_BOOT_READY, -EIO,
			       "claims ready with error");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_REGULATOR, &rec),
		0);
	CHECK_INT(rec.state, BEGONIA_BOOT_FAILED);
	CHECK_INT(rec.err, -EIO);
	CHECK_STR(rec.detail, "claims ready with error");
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.last_errno, -EIO);

	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_PHY,
			       BEGONIA_BOOT_INITIALIZING, 0, "powering phy");
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_PHY,
			       BEGONIA_BOOT_DEFERRED, 0, "waiting for regulators");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_UFS_PHY, &rec),
		0);
	CHECK_INT(rec.state, BEGONIA_BOOT_DEFERRED);
	CHECK_INT(rec.err, 0);

	/* Invalid state becomes UNVERIFIED with -EINVAL, never green. */
	ev = begonia_boot_state_event_seq();
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_LINK,
			       (enum begonia_boot_state_value)123, 0,
			       "invalid state");
	CHECK_INT(begonia_boot_state_event_seq(), ev + 1);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_UFS_LINK, &rec),
		0);
	CHECK_INT(rec.state, BEGONIA_BOOT_UNVERIFIED);
	CHECK_INT(rec.err, -EINVAL);
	CHECK_STR(rec.detail, "invalid state");
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.last_errno, -EINVAL);

	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UFS_LINK,
			       BEGONIA_BOOT_READY, 0, "link ok");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_UFS_LINK, &rec),
		0);
	CHECK_INT(rec.state, BEGONIA_BOOT_READY);
	CHECK_INT(rec.err, 0);
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.last_errno, -EINVAL);

	/* Invalid subsystem ids are ignored without touching any slot. */
	ev = begonia_boot_state_event_seq();
	begonia_boot_state_set((enum begonia_boot_subsystem)-1,
			       BEGONIA_BOOT_READY, 0, "bad id");
	begonia_boot_state_set((enum begonia_boot_subsystem)
			       BEGONIA_BOOT_SUBSYS_COUNT,
			       BEGONIA_BOOT_READY, 0, "bad id");
	begonia_boot_state_set((enum begonia_boot_subsystem)
			       BEGONIA_BOOT_SUBSYS_MAX,
			       BEGONIA_BOOT_READY, 0, "bad id");
	begonia_boot_state_set((enum begonia_boot_subsystem)UINT_MAX,
			       BEGONIA_BOOT_READY, -EIO, "bad id");
	CHECK_INT(begonia_boot_state_event_seq(), ev);
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.last_errno, -EINVAL);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_PINCTRL, &rec),
		0);
	CHECK_STR(rec.detail, "DT reg fixup applied");

	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UART, BEGONIA_BOOT_READY,
			       0, NULL);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_UART, &rec), 0);
	CHECK(rec.recorded);
	CHECK_INT(rec.state, BEGONIA_BOOT_READY);
	CHECK_STR(rec.detail, "");

	shim_monotonic_ns = 6000000000ULL;
	ev = begonia_boot_state_event_seq();
	begonia_boot_state_stage(BEGONIA_BOOT_STAGE_SUBSYS);
	CHECK_INT(begonia_boot_state_event_seq(), ev + 1);
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.stage_id, BEGONIA_BOOT_STAGE_SUBSYS);
	CHECK_INT(meta.stage_ts_ms, 6000);
	CHECK_STR(begonia_boot_state_stage_name(meta.stage_id), "subsys");
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PMIC,
			       BEGONIA_BOOT_INITIALIZING, 0, "reprobe");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_PMIC, &rec), 0);
	CHECK_INT(rec.stage_id, BEGONIA_BOOT_STAGE_SUBSYS);

	shim_monotonic_ns = 6500000000ULL;
	begonia_boot_state_stage(4242);
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.stage_id, 4242);
	CHECK_INT(meta.stage_ts_ms, 6500);
	CHECK_STR(begonia_boot_state_stage_name(meta.stage_id), "unknown");
	begonia_boot_state_stage(BEGONIA_BOOT_STAGE_ANDROID_INIT);
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.stage_id, BEGONIA_BOOT_STAGE_ANDROID_INIT);
	CHECK_INT(meta.stage_ts_ms, 6500);
	CHECK_STR(begonia_boot_state_stage_name(meta.stage_id),
		"android_init");
}

static void test_formatting_escaping_and_truncation(void)
{
	char big[300];
	struct begonia_boot_record rec;
	struct begonia_boot_message msg;
	unsigned int count;
	size_t i, n;

	printf("--- formatting, escaping and truncation ---\n");
	shim_monotonic_ns = 7000000000ULL;
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PINCTRL, BEGONIA_BOOT_READY,
			       0, "a\nb\tc\rd\x01\x1f\x7f\x80\xff");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_PINCTRL, &rec),
		0);
	CHECK_INT(rec.state, BEGONIA_BOOT_READY);
	CHECK_INT(rec.timestamp_ms, 7000);
	CHECK_STR(rec.detail, "a b c d     ");
	for (i = 0; rec.detail[i]; i++) {
		unsigned char c = (unsigned char)rec.detail[i];

		CHECK(c >= 0x20 && c <= 0x7e);
	}

	memset(big, 'A', 250);
	big[250] = '\0';
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PINCTRL, BEGONIA_BOOT_READY,
			       0, "%s", big);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_PINCTRL, &rec),
		0);
	n = strlen(rec.detail);
	CHECK_INT(n, BEGONIA_BOOT_DETAIL_LEN - 1);
	for (i = 0; i < n; i++)
		CHECK(rec.detail[i] == 'A');

	CHECK_INT(begonia_boot_state_message_count(), 0);
	begonia_boot_state_msg("hello\nworld\t\x01\x7f\xff");
	CHECK_INT(begonia_boot_state_message_count(), 1);
	CHECK_INT(begonia_boot_state_get_message(0, &msg), 0);
	CHECK_INT(msg.seq, 1);
	CHECK_INT(msg.timestamp_ms, 7000);
	CHECK_STR(msg.text, "hello world    ");
	for (i = 0; msg.text[i]; i++) {
		unsigned char c = (unsigned char)msg.text[i];

		CHECK(c >= 0x20 && c <= 0x7e);
	}

	memset(big, 'B', 200);
	big[200] = '\0';
	begonia_boot_state_msg("%s", big);
	CHECK_INT(begonia_boot_state_message_count(), 2);
	CHECK_INT(begonia_boot_state_get_message(1, &msg), 0);
	n = strlen(msg.text);
	CHECK_INT(n, BEGONIA_BOOT_MSG_LEN - 1);
	for (i = 0; i < n; i++)
		CHECK(msg.text[i] == 'B');

	begonia_boot_state_msg(NULL);
	count = begonia_boot_state_message_count();
	CHECK_INT(count, 3);
	CHECK_INT(begonia_boot_state_get_message(count - 1, &msg), 0);
	CHECK_STR(msg.text, "");
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_UART, BEGONIA_BOOT_READY,
			       0, "fmt %d %s", 42, "ok");
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_UART, &rec), 0);
	CHECK_STR(rec.detail, "fmt 42 ok");
}

static void test_message_ring(void)
{
	struct begonia_boot_meta before, after;
	struct begonia_boot_message msg, prev;
	char expected[64];
	unsigned long long base = 8000000000ULL;
	unsigned int i, count;

	printf("--- message ring ordering and overwrite ---\n");
	begonia_boot_state_get_meta(&before);
	CHECK_INT(begonia_boot_state_message_count(), 3);
	for (i = 0; i < 23; i++) {
		shim_monotonic_ns = base + (unsigned long long)i * 10000000ULL;
		begonia_boot_state_msg("msg-%02u", i);
	}
	begonia_boot_state_get_meta(&after);
	CHECK_INT(after.msg_seq, before.msg_seq + 23);
	CHECK_INT(after.message_count, BEGONIA_BOOT_MSG_MAX);
	CHECK_INT(begonia_boot_state_message_count(), BEGONIA_BOOT_MSG_MAX);
	CHECK_INT(begonia_boot_state_get_message(BEGONIA_BOOT_MSG_MAX, &msg),
		-ENOENT);
	memset(&prev, 0, sizeof(prev));
	for (i = 0; i < BEGONIA_BOOT_MSG_MAX; i++) {
		unsigned int original = i + 7;

		CHECK_INT(begonia_boot_state_get_message(i, &msg), 0);
		snprintf(expected, sizeof(expected), "msg-%02u", original);
		CHECK_STR(msg.text, expected);
		CHECK_INT(msg.timestamp_ms, 8000 + original * 10);
		CHECK_INT(msg.seq, before.msg_seq + original + 1);
		if (i > 0)
			CHECK_INT(msg.seq, prev.seq + 1);
		prev = msg;
	}
	CHECK_INT(msg.seq, after.msg_seq);

	/* More than two further wraps: every index must still be contiguous. */
	for (i = 0; i < 40; i++) {
		shim_monotonic_ns = 9000000000ULL +
				    (unsigned long long)i * 1000000ULL;
		begonia_boot_state_msg("wrap-%02u", i);
	}
	begonia_boot_state_get_meta(&after);
	CHECK_INT(after.msg_seq, before.msg_seq + 23 + 40);
	CHECK_INT(after.message_count, BEGONIA_BOOT_MSG_MAX);
	count = begonia_boot_state_message_count();
	CHECK_INT(count, BEGONIA_BOOT_MSG_MAX);
	for (i = 0; i < count; i++) {
		CHECK_INT(begonia_boot_state_get_message(i, &msg), 0);
		snprintf(expected, sizeof(expected), "wrap-%02u", i + 24);
		CHECK_STR(msg.text, expected);
		CHECK_INT(msg.seq, after.msg_seq - (count - 1 - i));
		if (i > 0)
			CHECK_INT(msg.seq, prev.seq + 1);
		prev = msg;
	}
	CHECK_INT(prev.seq, after.msg_seq);
}

static void test_watchdog_hook(void)
{
	struct begonia_boot_record rec;
	struct begonia_boot_meta meta;
	u32 ev;
	u32 base_pings;

	printf("--- watchdog liveness hook ---\n");
	begonia_boot_state_get_meta(&meta);
	base_pings = meta.wdt_ping_count;
	CHECK_INT(base_pings, 0);
	shim_monotonic_ns = 10000000000ULL;
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_WATCHDOG,
			       BEGONIA_BOOT_DEFERRED, 0,
			       "DT normalized; ping pending");
	ev = begonia_boot_state_event_seq();
	begonia_boot_state_wdt_ping();
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.wdt_ping_count, base_pings + 1);
	CHECK_INT(begonia_boot_state_event_seq(), ev + 1);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_WATCHDOG, &rec),
		0);
	CHECK(rec.recorded);
	CHECK_INT(rec.state, BEGONIA_BOOT_READY);
	CHECK_INT(rec.err, 0);
	CHECK_INT(rec.timestamp_ms, 10000);
	CHECK_STR(rec.detail, "ping ok (#1)");

	ev = begonia_boot_state_event_seq();
	shim_monotonic_ns = 10500000000ULL;
	begonia_boot_state_wdt_ping();
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.wdt_ping_count, base_pings + 2);
	CHECK_INT(begonia_boot_state_event_seq(), ev);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_WATCHDOG, &rec),
		0);
	CHECK_INT(rec.state, BEGONIA_BOOT_READY);
	CHECK_INT(rec.timestamp_ms, 10000);
	CHECK_STR(rec.detail, "ping ok (#1)");

	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_WATCHDOG,
			       BEGONIA_BOOT_FAILED, -EIO,
			       "simulated wdt failure");
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.last_errno, -EIO);
	ev = begonia_boot_state_event_seq();
	shim_monotonic_ns = 11000000000ULL;
	begonia_boot_state_wdt_ping();
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.wdt_ping_count, base_pings + 3);
	CHECK_INT(begonia_boot_state_event_seq(), ev + 1);
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_WATCHDOG, &rec),
		0);
	CHECK_INT(rec.state, BEGONIA_BOOT_READY);
	CHECK_INT(rec.err, 0);
	CHECK_INT(rec.timestamp_ms, 11000);
	CHECK_STR(rec.detail, "ping ok (#3)");
	CHECK_INT(meta.last_errno, -EIO);
}

static void test_capacity_and_bounds(void)
{
	struct begonia_boot_record rec, saved;
	struct begonia_boot_meta meta, saved_meta;
	struct begonia_boot_message msg;
	char expected[64];
	u32 ev;
	unsigned int i;

	printf("--- fixed capacity and out-of-range safety ---\n");
	shim_monotonic_ns = 12000000000ULL;
	ev = begonia_boot_state_event_seq();
	for (i = 0; i < BEGONIA_BOOT_SUBSYS_COUNT; i++) {
		begonia_boot_state_set((enum begonia_boot_subsystem)i,
				       BEGONIA_BOOT_READY, 0, "slot-%u", i);
		CHECK_INT(begonia_boot_state_event_seq(), ev + i + 1);
	}
	ev = begonia_boot_state_event_seq();
	for (i = 0; i < BEGONIA_BOOT_SUBSYS_COUNT; i++) {
		CHECK_INT(begonia_boot_state_get(
			(enum begonia_boot_subsystem)i, &rec), 0);
		CHECK(rec.recorded);
		CHECK_INT(rec.subsystem, i);
		CHECK_INT(rec.state, BEGONIA_BOOT_READY);
		CHECK_INT(rec.err, 0);
		CHECK_INT(rec.timestamp_ms, 12000);
		snprintf(expected, sizeof(expected), "slot-%u", i);
		CHECK_STR(rec.detail, expected);
		CHECK(strcmp(rec.detail, "slot-") != 0);
	}
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_PINCTRL,
		&saved), 0);
	begonia_boot_state_get_meta(&saved_meta);
	for (i = BEGONIA_BOOT_SUBSYS_COUNT;
	     i < BEGONIA_BOOT_SUBSYS_MAX + 100; i++) {
		CHECK_INT(begonia_boot_state_get(
			(enum begonia_boot_subsystem)i, &rec), -EINVAL);
		begonia_boot_state_set((enum begonia_boot_subsystem)i,
				       BEGONIA_BOOT_FAILED, -EIO, "overflow");
	}
	begonia_boot_state_set((enum begonia_boot_subsystem)-1,
			       BEGONIA_BOOT_FAILED, -EIO, "overflow");
	begonia_boot_state_set((enum begonia_boot_subsystem)UINT_MAX,
			       BEGONIA_BOOT_FAILED, -EIO, "overflow");
	CHECK_INT(begonia_boot_state_event_seq(), ev);
	begonia_boot_state_get_meta(&meta);
	CHECK_INT(meta.last_errno, saved_meta.last_errno);
	CHECK_INT(meta.event_seq, saved_meta.event_seq);
	for (i = 0; i < BEGONIA_BOOT_SUBSYS_COUNT; i++) {
		CHECK_INT(begonia_boot_state_get(
			(enum begonia_boot_subsystem)i, &rec), 0);
		CHECK_INT(rec.state, BEGONIA_BOOT_READY);
		snprintf(expected, sizeof(expected), "slot-%u", i);
		CHECK_STR(rec.detail, expected);
	}
	CHECK_INT(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_PINCTRL, &rec),
		0);
	CHECK_STR(rec.detail, saved.detail);
	CHECK_INT(begonia_boot_state_message_count() <= BEGONIA_BOOT_MSG_MAX,
		1);
	CHECK_INT(begonia_boot_state_get_message(0, &msg), 0);
}

#define CONC_THREADS 8
#define CONC_ITERS 2500

struct conc_arg {
	unsigned int id;
	unsigned int bad_gets;
};

static void *concurrency_worker(void *opaque)
{
	struct conc_arg *arg = opaque;
	enum begonia_boot_subsystem target =
		(enum begonia_boot_subsystem)(BEGONIA_BOOT_SUBSYS_PINCTRL +
					      arg->id);
	unsigned int i;

	for (i = 0; i < CONC_ITERS; i++) {
		static const enum begonia_boot_state_value cycle[3] = {
			BEGONIA_BOOT_READY, BEGONIA_BOOT_DEFERRED,
			BEGONIA_BOOT_INITIALIZING,
		};
		enum begonia_boot_state_value st = cycle[i % 3];
		int err = st == BEGONIA_BOOT_READY ? 0 : -EAGAIN;

		begonia_boot_state_set(target, st, err, "t%u i%u",
				       arg->id, i);
		if (i % 5 == 0)
			begonia_boot_state_msg("thread %u message %u",
					       arg->id, i);
		if (i % 7 == 0) {
			struct begonia_boot_record rec;

			if (begonia_boot_state_get(target, &rec) != 0 ||
			    !rec.recorded || rec.subsystem != target)
				arg->bad_gets++;
		}
	}
	return NULL;
}

static void test_concurrency(void)
{
	pthread_t threads[CONC_THREADS];
	struct conc_arg args[CONC_THREADS];
	struct begonia_boot_meta before, after;
	struct begonia_boot_message msg, prev;
	struct begonia_boot_record rec;
	unsigned int i, j, expected_msgs = 0;
	u32 expected_events = 0;
	int rc;

	printf("--- concurrent updates and reads (%u threads) ---\n",
	       CONC_THREADS);
	shim_monotonic_ns = 20000000000ULL;
	begonia_boot_state_get_meta(&before);
	memset(args, 0, sizeof(args));
	for (i = 0; i < CONC_THREADS; i++) {
		args[i].id = i;
		rc = pthread_create(&threads[i], NULL, concurrency_worker,
				    &args[i]);
		CHECK_INT(rc, 0);
		if (rc)
			return;
	}
	for (i = 0; i < CONC_THREADS; i++) {
		rc = pthread_join(threads[i], NULL);
		CHECK_INT(rc, 0);
		CHECK_INT(args[i].bad_gets, 0);
		expected_events += CONC_ITERS;
		expected_msgs += (CONC_ITERS + 4) / 5;
	}
	begonia_boot_state_get_meta(&after);
	CHECK_INT(after.msg_seq - before.msg_seq, expected_msgs);
	CHECK_INT(after.event_seq - before.event_seq,
		expected_events + expected_msgs);
	CHECK_INT(after.message_count, BEGONIA_BOOT_MSG_MAX);
	CHECK_INT(begonia_boot_state_message_count(), BEGONIA_BOOT_MSG_MAX);
	memset(&prev, 0, sizeof(prev));
	for (i = 0; i < BEGONIA_BOOT_MSG_MAX; i++) {
		CHECK_INT(begonia_boot_state_get_message(i, &msg), 0);
		CHECK_INT(msg.seq, after.msg_seq - (BEGONIA_BOOT_MSG_MAX - 1 - i));
		if (i > 0)
			CHECK_INT(msg.seq, prev.seq + 1);
		CHECK_INT(msg.timestamp_ms, 20000);
		CHECK(strncmp(msg.text, "thread ", 7) == 0);
		for (j = 0; msg.text[j]; j++) {
			unsigned char c = (unsigned char)msg.text[j];

			CHECK(c >= 0x20 && c <= 0x7e);
		}
		prev = msg;
	}
	CHECK_INT(prev.seq, after.msg_seq);
	for (i = 0; i < CONC_THREADS; i++) {
		enum begonia_boot_subsystem target =
			(enum begonia_boot_subsystem)
			(BEGONIA_BOOT_SUBSYS_PINCTRL + i);

		CHECK_INT(begonia_boot_state_get(target, &rec), 0);
		CHECK(rec.recorded);
		CHECK_INT(rec.timestamp_ms, 20000);
		CHECK(rec.state == BEGONIA_BOOT_READY ||
		      rec.state == BEGONIA_BOOT_DEFERRED ||
		      rec.state == BEGONIA_BOOT_INITIALIZING);
		CHECK(strncmp(rec.detail, "t", 1) == 0);
	}
}

static int parse_modified(const char *text, struct bs_snapshot *snap,
			  char *errbuf, size_t errlen)
{
	return bs_parse(text, snap, errbuf, errlen);
}

static void test_roundtrip_proc_and_parser(void)
{
	struct bs_snapshot snap;
	struct bs_snapshot canonical;
	struct begonia_boot_meta kmeta;
	struct begonia_boot_record krec;
	struct begonia_boot_message kmsg;
	char errbuf[256];
	char mod[32768];
	char small[8192];
	unsigned int i;
	int len, plen, n;
	size_t s;
	static const size_t small_sizes[] = {
		1, 2, 3, 16, 64, 257, 1024, 2048, 4096,
	};
	static const char *const malformed[] = {
		"",
		"# begonia-boot-state v1\n",
		"# wrong header\n",
		"# begonia-boot-state v1\nmeta event_seq=1\n",
		"# begonia-boot-state v1\nmeta event_seq=x msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\n",
		"# begonia-boot-state v1\nmeta event_seq=1 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\nbogus line\n",
		"# begonia-boot-state v1\nmeta event_seq=1 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\nmeta event_seq=2 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\n",
		"# begonia-boot-state v1\nmeta event_seq=1 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\nsubsystem pinctrl READY 0 1 0\n",
		"# begonia-boot-state v1\nmeta event_seq=1 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\nsubsystem pinctrl READY nope 1 0 detail\n",
		"# begonia-boot-state v1\nmeta event_seq=1 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\nsubsystem pinctrl READY 0 1\n",
		"# begonia-boot-state v1\nmeta event_seq=1 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\nmessage 1\n",
		"# begonia-boot-state v1\nmeta event_seq=1 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\nmessage x 1 hi\n",
		"# begonia-boot-state v1\nmeta event_seq=1 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\nmessage 1 2\n",
		"# begonia-boot-state v1\nmeta event_seq=1 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\nmessage 1 2 hi\nsubsystem pinctrl READY 0 1 0 late\n",
		"# begonia-boot-state v1\nmeta event_seq=1 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\nsubsystem pinctrl READY 0 -1 0 badts\n",
		"# begonia-boot-state v1\nmeta event_seq=1 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\nsubsystem pinctrl\n",
	};

	printf("--- formatting bounds, procfs and parser round-trip ---\n");
	len = begonia_boot_state_format(state_text, sizeof(state_text));
	CHECK(len > 0);
	CHECK_INT(len, strlen(state_text));
	plen = shim_proc_read("begonia_boot_state", proc_text,
			      sizeof(proc_text));
	CHECK_INT(plen, len);
	CHECK_STR(proc_text, state_text);
	begonia_boot_state_get_meta(&kmeta);
	CHECK(kmeta.msg_seq > 16);
	CHECK_INT(kmeta.message_count, BEGONIA_BOOT_MSG_MAX);

	CHECK_INT(bs_parse(state_text, &snap, errbuf, sizeof(errbuf)), 0);
	CHECK_STR(errbuf, "");
	canonical = snap;
	CHECK_INT(snap.meta.event_seq, kmeta.event_seq);
	CHECK_INT(snap.meta.msg_seq, kmeta.msg_seq);
	CHECK_INT(snap.meta.stage_id, kmeta.stage_id);
	CHECK_INT(snap.meta.stage_ts_ms, kmeta.stage_ts_ms);
	CHECK_INT(snap.meta.last_errno, kmeta.last_errno);
	CHECK_INT(snap.meta.wdt_pings, kmeta.wdt_ping_count);
	CHECK_STR(snap.meta.stage,
		begonia_boot_state_stage_name(kmeta.stage_id));
	CHECK_INT(snap.meta.message_count, kmeta.message_count);
	CHECK_INT(snap.nr_subsys, begonia_boot_state_subsys_count());
	CHECK_INT(snap.nr_msgs, kmeta.message_count);
	for (i = 0; i < snap.nr_subsys; i++) {
		CHECK_INT(begonia_boot_state_get(
			(enum begonia_boot_subsystem)i, &krec), 0);
		CHECK_STR(snap.subsys[i].subsystem,
			begonia_boot_state_subsys_name(krec.subsystem));
		CHECK_STR(snap.subsys[i].state,
			begonia_boot_state_state_name(krec.state));
		CHECK_INT(snap.subsys[i].err, krec.err);
		CHECK_INT(snap.subsys[i].timestamp_ms, krec.timestamp_ms);
		CHECK_INT(snap.subsys[i].stage_id, krec.stage_id);
		CHECK_STR(snap.subsys[i].detail, krec.detail);
	}
	for (i = 0; i < snap.nr_msgs; i++) {
		CHECK_INT(begonia_boot_state_get_message(i, &kmsg), 0);
		CHECK_INT(snap.msgs[i].seq, kmsg.seq);
		CHECK_INT(snap.msgs[i].timestamp_ms, kmsg.timestamp_ms);
		CHECK_STR(snap.msgs[i].text, kmsg.text);
	}
	n = bs_emit(&snap, emitted_text, sizeof(emitted_text));
	CHECK_INT(n, len);
	CHECK_STR(emitted_text, state_text);

	/* Truncating format() must stay bounded, NUL-terminated and a prefix. */
	for (s = 0; s < ARRAY_SIZE(small_sizes); s++) {
		size_t sz = small_sizes[s];

		memset(small, 0xA5, sizeof(small));
		n = begonia_boot_state_format(small, sz);
		CHECK(n >= 0);
		CHECK((size_t)n < sz);
		CHECK_INT(n, strlen(small));
		CHECK(memcmp(small, state_text, (size_t)n) == 0);
		CHECK(small[n] == '\0');
		CHECK((unsigned char)small[sz] == 0xA5);
	}
	memset(small, 0x5A, sizeof(small));
	CHECK_INT(begonia_boot_state_format(NULL, 10), 0);
	CHECK_INT(begonia_boot_state_format(small, 0), 0);
	CHECK((unsigned char)small[0] == 0x5A);
	CHECK_INT(bs_emit(&snap, small, 16), -1);

	for (s = 0; s < ARRAY_SIZE(malformed); s++) {
		errbuf[0] = '\0';
		CHECK_INT(parse_modified(malformed[s], &snap, errbuf,
			sizeof(errbuf)), -1);
		CHECK(errbuf[0] != '\0');
	}
	CHECK_INT(bs_parse(NULL, &snap, errbuf, sizeof(errbuf)), -1);
	CHECK_INT(bs_parse(state_text, NULL, errbuf, sizeof(errbuf)), -1);
	CHECK_INT(bs_emit(NULL, emitted_text, sizeof(emitted_text)), -1);
	CHECK_INT(bs_emit(&snap, NULL, 10), -1);
	CHECK_INT(bs_emit(&snap, emitted_text, 0), -1);

	/* Capacity overflow is rejected rather than overwriting memory. */
	{
		char capbuf[16384];
		size_t pos = 0;

		pos += (size_t)snprintf(capbuf + pos, sizeof(capbuf) - pos,
			"# begonia-boot-state v1\nmeta event_seq=1 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\n");
		for (i = 0; i < BS_PARSER_MAX_SUBSYS + 1; i++)
			pos += (size_t)snprintf(capbuf + pos,
				sizeof(capbuf) - pos,
				"subsystem s%u READY 0 1 0 d\n", i);
		CHECK_INT(bs_parse(capbuf, &snap, errbuf, sizeof(errbuf)), -1);
		CHECK(strstr(errbuf, "too many subsystem") != NULL);

		pos = 0;
		pos += (size_t)snprintf(capbuf + pos, sizeof(capbuf) - pos,
			"# begonia-boot-state v1\nmeta event_seq=1 msg_seq=0 stage_id=0 stage=none stage_ts_ms=0 last_errno=0 wdt_pings=0\n");
		for (i = 0; i < BS_PARSER_MAX_MSGS + 1; i++)
			pos += (size_t)snprintf(capbuf + pos,
				sizeof(capbuf) - pos,
				"message %u 1 m%u\n", i + 1, i);
		CHECK_INT(bs_parse(capbuf, &snap, errbuf, sizeof(errbuf)), -1);
		CHECK(strstr(errbuf, "too many messages") != NULL);
	}

	/* A newer kernel may append meta keys; readers tolerate them. */
	{
		const char *meta = strchr(state_text, '\n') + 1;
		const char *nl = strchr(meta, '\n');
		size_t prefix = (size_t)(nl - state_text);
		struct bs_snapshot tolerant;

		CHECK(prefix + 32 < sizeof(mod));
		memcpy(mod, state_text, prefix);
		strcpy(mod + prefix, " future_key=123");
		strcat(mod, state_text + prefix);
		errbuf[0] = '\0';
		CHECK_INT(bs_parse(mod, &tolerant, errbuf, sizeof(errbuf)), 0);
		CHECK_STR(errbuf, "");
		CHECK_INT(tolerant.meta.event_seq, canonical.meta.event_seq);
		CHECK_STR(tolerant.meta.stage, canonical.meta.stage);
		CHECK_INT(tolerant.nr_subsys, canonical.nr_subsys);
		CHECK_INT(tolerant.nr_msgs, canonical.nr_msgs);
		CHECK_INT(bs_emit(&tolerant, emitted_text,
			sizeof(emitted_text)), len);
		CHECK_STR(emitted_text, state_text);
	}

	/* CRLF input from Windows tooling parses to the same canonical text. */
	{
		size_t in, out = 0;
		struct bs_snapshot crlf;

		for (in = 0; state_text[in]; in++) {
			if (state_text[in] == '\n') {
				mod[out++] = '\r';
				mod[out++] = '\n';
			} else {
				mod[out++] = state_text[in];
			}
		}
		mod[out] = '\0';
		CHECK_INT(bs_parse(mod, &crlf, errbuf, sizeof(errbuf)), 0);
		CHECK_INT(bs_emit(&crlf, emitted_text,
			sizeof(emitted_text)), len);
		CHECK_STR(emitted_text, state_text);
	}

	/* Unknown future state names are preserved by the host parser. */
	{
		const char *needle = " READY ";
		const char *hit = strstr(state_text, needle);
		struct bs_snapshot future;
		size_t prefix;

		CHECK(hit != NULL);
		if (hit) {
			prefix = (size_t)(hit - state_text) + 1;
			memcpy(mod, state_text, prefix);
			strcpy(mod + prefix, "HIBERNATING ");
			strcat(mod, hit + strlen(needle));
			CHECK_INT(bs_parse(mod, &future, errbuf,
				sizeof(errbuf)), 0);
			CHECK_STR(future.subsys[0].state, "HIBERNATING");
		}
	}

	/* printk dump after all updates must have one line per record. */
	shim_printk_reset();
	begonia_boot_state_dump_printk();
	CHECK_INT(shim_printk_count,
		1 + BEGONIA_BOOT_SUBSYS_COUNT + kmeta.message_count);
	CHECK(strstr(shim_printk_lines[0],
		"begonia-boot-state: v1 event_seq=") != NULL);
	CHECK(strstr(shim_printk_lines[0], "stage=android_init(10)") != NULL);
	CHECK(strstr(shim_printk_lines[0], "msgs=16") != NULL);
	for (i = 1; i <= BEGONIA_BOOT_SUBSYS_COUNT; i++) {
		CHECK(strncmp(shim_printk_lines[i],
			"begonia-boot-state: subsystem ", 30) == 0);
		CHECK(strchr(shim_printk_lines[i], '\n') == NULL);
	}
	for (i = 0; i < kmeta.message_count; i++) {
		const char *line = shim_printk_lines[
			1 + BEGONIA_BOOT_SUBSYS_COUNT + i];

		CHECK(strncmp(line, "begonia-boot-state: message ", 28) == 0);
		CHECK(strchr(line, '\n') == NULL);
	}
	shim_printk_reset();
}

int main(void)
{
	printf("begonia_boot_state host tests\n");
	/* Unit tests below exercise post-timekeeping_init() behaviour; the
	 * pre-timekeeping window is covered by test_early_time.c. */
	begonia_boot_state_time_ready();
	test_metadata_and_initial_snapshot();
	test_late_initcall();
	test_state_transitions_and_errors();
	test_formatting_escaping_and_truncation();
	test_message_ring();
	test_watchdog_hook();
	test_capacity_and_bounds();
	test_concurrency();
	test_roundtrip_proc_and_parser();
	printf("\n%d checks, %d failure(s)\n", checks, failures);
	if (failures)
		return 1;
	printf("PASS\n");
	return 0;
}
