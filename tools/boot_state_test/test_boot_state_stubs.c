/*
 * Compiled *without* CONFIG_BEGONIA_BOOT_STATE: every public entry point must
 * resolve to a harmless static inline stub so the rest of the kernel (and the
 * timekeeping_init() lifecycle hook) can call it unconditionally.
 */
#include <stdio.h>
#include <string.h>
#include <linux/begonia_boot_state.h>

static int checks;
static int failures;

#define CHECK(cond) do {						\
	checks++;							\
	if (!(cond)) {							\
		failures++;						\
		printf("FAIL %d: %s\n", __LINE__, #cond);		\
	}								\
} while (0)

int main(void)
{
	char buf[32];
	struct begonia_boot_record rec;
	struct begonia_boot_message msg;
	struct begonia_boot_meta meta;

	printf("begonia_boot_state disabled-stub host tests\n");
	CHECK(begonia_boot_state_subsys_count() == 0);
	CHECK(begonia_boot_state_time_is_ready() == false);

	begonia_boot_state_time_ready();
	CHECK(begonia_boot_state_time_is_ready() == false);
	begonia_boot_state_stage(BEGONIA_BOOT_STAGE_EARLY);
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DT_FIXUP,
		BEGONIA_BOOT_READY, 0, "ignored %d", 1);
	begonia_boot_state_msg("ignored %d", 2);
	begonia_boot_state_wdt_ping();
	CHECK(begonia_boot_state_get(BEGONIA_BOOT_SUBSYS_DT_FIXUP, &rec) == -1);
	CHECK(begonia_boot_state_get_message(0, &msg) == -1);
	CHECK(begonia_boot_state_message_count() == 0);
	CHECK(begonia_boot_state_event_seq() == 0);
	CHECK(strcmp(begonia_boot_state_state_name(BEGONIA_BOOT_READY),
		"UNKNOWN") == 0);
	CHECK(strcmp(begonia_boot_state_stage_name(1), "unknown") == 0);
	CHECK(strcmp(begonia_boot_state_subsys_name(0), "unknown") == 0);

	memset(&meta, 0xA5, sizeof(meta));
	begonia_boot_state_get_meta(&meta);
	CHECK(meta.event_seq == 0 && meta.msg_seq == 0 && meta.stage_id == 0);
	CHECK(meta.message_count == 0 && meta.wdt_ping_count == 0);
	CHECK(meta.stage_ts_ms == 0 && meta.last_errno == 0);
	begonia_boot_state_get_meta(NULL);

	memset(buf, 0xA5, sizeof(buf));
	CHECK(begonia_boot_state_format(buf, sizeof(buf)) == 0);
	CHECK(buf[0] == '\0');
	memset(buf, 0xA5, sizeof(buf));
	CHECK(begonia_boot_state_format(buf, 0) == 0);
	CHECK((unsigned char)buf[0] == 0xA5);
	begonia_boot_state_format(NULL, 10); /* must not crash */
	begonia_boot_state_dump_printk();

	printf("%d checks, %d failure(s)\n", checks, failures);
	if (failures)
		return 1;
	printf("PASS\n");
	return 0;
}
