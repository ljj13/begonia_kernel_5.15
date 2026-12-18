#ifndef BOOT_STATE_PARSER_H
#define BOOT_STATE_PARSER_H

#include <stddef.h>
#include <stdint.h>

/*
 * Host-side parser for the text format documented in
 * include/linux/begonia_boot_state.h. Fixed-capacity, no dynamic memory.
 */
#define BS_PARSER_MAX_SUBSYS	32
#define BS_PARSER_MAX_MSGS	16
#define BS_PARSER_DETAIL_LEN	96
#define BS_PARSER_MSG_LEN	128
#define BS_PARSER_STAGE_LEN	24
#define BS_PARSER_NAME_LEN	32
#define BS_PARSER_STATE_LEN	16

struct bs_meta {
	uint32_t event_seq;
	uint32_t msg_seq;
	uint32_t stage_id;
	uint32_t message_count;
	uint32_t wdt_pings;
	uint64_t stage_ts_ms;
	int last_errno;
	char stage[BS_PARSER_STAGE_LEN];
};

struct bs_record {
	char subsystem[BS_PARSER_NAME_LEN];
	char state[BS_PARSER_STATE_LEN];
	int err;
	uint64_t timestamp_ms;
	uint32_t stage_id;
	char detail[BS_PARSER_DETAIL_LEN];
};

struct bs_message {
	uint32_t seq;
	uint64_t timestamp_ms;
	char text[BS_PARSER_MSG_LEN];
};

struct bs_snapshot {
	struct bs_meta meta;
	uint32_t nr_subsys;
	struct bs_record subsys[BS_PARSER_MAX_SUBSYS];
	uint32_t nr_msgs;
	struct bs_message msgs[BS_PARSER_MAX_MSGS];
};

int bs_parse(const char *text, struct bs_snapshot *out, char *errbuf,
	     size_t errlen);
int bs_emit(const struct bs_snapshot *snap, char *buf, size_t size);

#endif
