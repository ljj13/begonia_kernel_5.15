/* SPDX-License-Identifier: GPL-2.0-only */
#include <stdio.h>
#include <string.h>

#include "mock_nvt_spi.h"
#include "../../sources/gki/common/drivers/input/touchscreen/novatek/nvt_ts_ladder.h"

static unsigned int checks;

#define CHECK(cond) do { \
	if (!(cond)) { \
		fprintf(stderr, "FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
		return 1; \
	} \
	checks++; \
} while (0)

static int test_stage_contract(void)
{
	static const char *const names[] = {
		"CONFIG_COMPILED", "DRIVER_REGISTERED", "SPI_PROVIDER",
		"SPI_OWNERSHIP", "PROBE_ENTERED", "DT_CONFIG", "PINCTRL",
		"RESET_GPIO", "IRQ_RESOURCE", "REGULATORS", "SPI_SETUP",
		"RESET_ASSERTED", "CHIP_ID_GATED", "INPUT_REGISTERED",
		"IRQ_REQUESTED", "WORKQUEUE_SYSFS", "FIRMWARE_SRAM",
		"INPUT_EVENTS"
	};
	unsigned int i;

	CHECK(NVT_TOUCH_STAGE_COUNT == 18);
	CHECK(NVT_T00_CONFIG_COMPILED == 0);
	CHECK(NVT_T17_INPUT_EVENTS == 17);
	for (i = 0; i < 18; i++)
		CHECK(strcmp(nvt_stage_name(i), names[i]) == 0);
	CHECK(strcmp(nvt_trace_state_name(NVT_STATE_NOT_ATTEMPTED),
		     "NOT_ATTEMPTED") == 0);
	CHECK(strcmp(nvt_trace_state_name(NVT_STATE_NOT_PRESENT),
		     "NOT_PRESENT") == 0);
	CHECK(strcmp(nvt_trace_state_name(NVT_STATE_DEFERRED),
		     "DEFERRED") == 0);
	CHECK(strcmp(nvt_trace_state_name(NVT_STATE_FAILED), "FAILED") == 0);
	CHECK(strcmp(nvt_trace_state_name(NVT_STATE_READY), "READY") == 0);
	printf("PASS stage_contract: T00..T17 names and five distinct outcomes\n");
	return 0;
}

static int test_trace_initialization_and_retry(void)
{
	struct nvt_trace t;
	unsigned int before;

	memset(&t, 0, sizeof(t));
	before = t.stage[7].state;
	CHECK(before == NVT_STATE_NOT_ATTEMPTED);
	CHECK(nvt_trace_begin(&t, NVT_T07_RESET_GPIO, 10, "must reject") ==
	      NVT_RC_EINVAL);
	CHECK(t.stage[7].attempts == 0 && t.stage[7].timestamp_ns == 0);
	nvt_trace_init(&t, 100);
	CHECK(nvt_trace_valid(&t));
	CHECK(t.initialized_ns == 100);
	CHECK(t.probe_state == NVT_STATE_NOT_ATTEMPTED);
	CHECK(t.stage[NVT_T00_CONFIG_COMPILED].state ==
	      NVT_STATE_NOT_ATTEMPTED);
	CHECK(nvt_trace_result(&t, NVT_T00_CONFIG_COMPILED, 0, 110,
			       "compiled") == 0);
	CHECK(t.stage[0].state == NVT_STATE_READY);
	CHECK(t.stage[0].attempts == 1 && t.stage[0].rc == 0);
	CHECK(t.stage[0].timestamp_ns == 110);

	nvt_trace_probe_begin(&t, 120);
	CHECK(t.probe_attempts == 1 && t.probe_active == 1);
	CHECK(t.probe_state == NVT_STATE_IN_PROGRESS);
	CHECK(nvt_trace_begin(&t, NVT_T06_PINCTRL, 121, "vendor pins") == 0);
	CHECK(t.stage[6].state == NVT_STATE_IN_PROGRESS);
	CHECK(t.stage[6].attempts == 0);
	CHECK(nvt_trace_result(&t, NVT_T06_PINCTRL, NVT_RC_EPROBE_DEFER, 122,
			      "provider deferred") == 0);
	CHECK(t.stage[6].state == NVT_STATE_DEFERRED);
	CHECK(t.stage[6].rc == NVT_RC_EPROBE_DEFER);
	CHECK(t.stage[6].attempts == 1 && t.stage[6].deferred_count == 1);
	CHECK(t.stage[6].error_count == 0 && t.stage[6].first_error == 0);
	CHECK(t.deferred_count == 1 && t.error_count == 0);
	CHECK(t.stage[6].timestamp_ns == 122);
	nvt_trace_probe_end(&t, NVT_RC_EPROBE_DEFER, 123);
	CHECK(t.probe_state == NVT_STATE_DEFERRED && t.probe_rc == -517);

	nvt_trace_probe_begin(&t, 200);
	CHECK(t.probe_attempts == 2 && t.probe_state == NVT_STATE_IN_PROGRESS);
	CHECK(nvt_trace_begin(&t, NVT_T06_PINCTRL, 201, "vendor pins retry") == 0);
	CHECK(nvt_trace_result(&t, NVT_T06_PINCTRL, 0, 210,
			      "provider ready") == 0);
	CHECK(t.stage[6].state == NVT_STATE_READY);
	CHECK(t.stage[6].attempts == 2 && t.stage[6].deferred_count == 1);
	CHECK(t.stage[6].rc == 0 && t.stage[6].error_count == 0);
	CHECK(t.stage[6].timestamp_ns == 210 && t.deferred_count == 1);
	nvt_trace_probe_end(&t, 0, 211);
	CHECK(t.probe_state == NVT_STATE_READY && t.probe_active == 0);
	CHECK(t.probe_finished_ns == 211);
	CHECK(t.stage[NVT_T13_INPUT_REGISTERED].state ==
	      NVT_STATE_NOT_ATTEMPTED);
	CHECK(t.stage[NVT_T13_INPUT_REGISTERED].attempts == 0);
	printf("PASS trace_init_retry: explicit init, DEFERRED/retry, timestamps/counts\n");
	return 0;
}

static int test_trace_error_history(void)
{
	struct nvt_trace t;

	nvt_trace_init(&t, 1);
	nvt_trace_begin(&t, NVT_T11_RESET_ASSERTED, 2, "try one");
	CHECK(nvt_trace_result(&t, NVT_T11_RESET_ASSERTED, -5, 3,
			      "first write failed") == 0);
	CHECK(t.stage[11].state == NVT_STATE_FAILED);
	CHECK(t.stage[11].first_error == -5 && t.stage[11].last_error == -5);
	CHECK(t.stage[11].first_error_ns == 3 && t.stage[11].last_error_ns == 3);
	CHECK(t.stage[11].error_count == 1);
	CHECK(t.first_error_stage == 11 && t.last_error_stage == 11);
	nvt_trace_begin(&t, NVT_T11_RESET_ASSERTED, 4, "try two");
	CHECK(t.stage[11].state == NVT_STATE_IN_PROGRESS);
	CHECK(nvt_trace_result(&t, NVT_T11_RESET_ASSERTED, -110, 5,
			      "second write timed out") == 0);
	CHECK(t.stage[11].attempts == 2 && t.stage[11].error_count == 2);
	CHECK(t.stage[11].first_error == -5 && t.stage[11].last_error == -110);
	CHECK(t.stage[11].first_error_ns == 3 && t.stage[11].last_error_ns == 5);
	CHECK(t.error_count == 2);
	CHECK(t.first_error_rc == -5 && t.last_error_rc == -110);
	CHECK(t.last_error_ns == 5);
	CHECK(nvt_trace_result(&t, NVT_T11_RESET_ASSERTED, 0, 6,
			      "GPIO reset succeeded; best effort") == 0);
	CHECK(t.stage[11].state == NVT_STATE_READY && t.stage[11].rc == 0);
	/* Historical errors survive a later READY. */
	CHECK(t.stage[11].first_error == -5 && t.stage[11].last_error == -110);
	nvt_trace_begin(&t, NVT_T17_INPUT_EVENTS, 7, "IRQ unmasked");
	nvt_trace_note_error(&t, NVT_T17_INPUT_EVENTS, -104, 8,
			    "read failed while waiting");
	CHECK(t.stage[17].state == NVT_STATE_IN_PROGRESS);
	CHECK(t.stage[17].error_count == 1 && t.stage[17].last_error == -104);
	CHECK(t.error_count == 3 && t.last_error_stage == 17);
	nvt_trace_init(&t, 9);
	CHECK(t.stage[11].state == NVT_STATE_NOT_ATTEMPTED &&
	      t.stage[11].first_error == 0 && t.error_count == 0);
	CHECK(t.stage[NVT_T12_CHIP_ID_GATED].state ==
	      NVT_STATE_NOT_ATTEMPTED);
	printf("PASS trace_error_history: first/last error preserved across attempts\n");
	return 0;
}

struct id_run {
	struct mock_nvt_spi mock;
	struct mock_id_provider provider;
	struct nvt_wire wire;
	unsigned char tx[NVT_PROTO_BUF_SIZE];
	unsigned char rx[NVT_PROTO_BUF_SIZE];
	struct nvt_id_outcome outcome;
};

static void setup_id_run(struct id_run *run, enum mock_nvt_mode mode)
{
	memset(run, 0, sizeof(*run));
	mock_nvt_init(&run->mock, mode);
	run->wire.ops.ctx = &run->mock;
	run->wire.ops.transfer = mock_nvt_transfer;
	run->wire.tx_buf = run->tx;
	run->wire.rx_buf = run->rx;
	mock_id_provider_init(&run->provider, &run->mock, &run->wire);
}

static int test_id_valid(void)
{
	static const unsigned char ids[][6] = {
		{ 0x0b, 0xff, 0xff, 0x72, 0x66, 0x03 },
		{ 0x0b, 0xff, 0xff, 0x82, 0x66, 0x03 },
		{ 0x0b, 0xff, 0xff, 0x25, 0x65, 0x03 },
		{ 0x0a, 0xff, 0xff, 0x72, 0x65, 0x03 },
		{ 0x0a, 0xff, 0xff, 0x72, 0x66, 0x03 },
		{ 0x0a, 0xff, 0xff, 0x82, 0x66, 0x03 },
		{ 0x0a, 0xff, 0xff, 0x70, 0x66, 0x03 },
		{ 0x0b, 0xff, 0xff, 0x70, 0x66, 0x03 },
		{ 0x0a, 0xff, 0xff, 0x72, 0x67, 0x03 }
	};
	struct id_run run;
	unsigned int e;

	setup_id_run(&run, MOCK_ID_NORMAL);
	CHECK(mock_run_id_check(&run.provider, 5, &run.outcome) == 0);
	CHECK(run.outcome.valid == 1 && run.outcome.trim_entry == 0);
	CHECK(run.outcome.result == NVT_ID_VALID && run.outcome.rc == 0);
	CHECK(run.outcome.attempts == 1);
	CHECK(memcmp(run.outcome.id, ids[0], 6) == 0);
	CHECK(run.provider.reset_calls == 1 && run.provider.observed == 1);
	CHECK(run.provider.reset_seen_in_read == 1);
	CHECK(run.provider.read_without_reset == 0);
	CHECK(run.mock.reset_commands == 1 && run.mock.read_attempts == 1);
	CHECK(run.mock.transfers == 3); /* reset write + page write + read */
	CHECK(run.mock.bytes_moved == 3 + 3 + 8);
	CHECK(run.mock.page_hi == 0x03 && run.mock.page_lo == 0xec);
	CHECK(nvt_firmware_gate(run.outcome.valid) == 0);
	for (e = 0; e < sizeof(ids) / sizeof(ids[0]); e++) {
		memset(&run, 0, sizeof(run));
		mock_nvt_init(&run.mock, MOCK_ID_NORMAL);
		memcpy(run.mock.response, ids[e], 6);
		run.wire.ops.ctx = &run.mock;
		run.wire.ops.transfer = mock_nvt_transfer;
		run.wire.tx_buf = run.tx;
		run.wire.rx_buf = run.rx;
		mock_id_provider_init(&run.provider, &run.mock, &run.wire);
		CHECK(mock_run_id_check(&run.provider, 5, &run.outcome) == 0);
		CHECK((int)run.outcome.trim_entry == (int)e);
	}
	printf("PASS id_valid: real wire framing, nine supported trims, reset-before-read, gate open\n");
	return 0;
}

static int test_id_rejections(void)
{
	struct id_run run;

	setup_id_run(&run, MOCK_ID_ALL_FF);
	CHECK(mock_run_id_check(&run.provider, 5, &run.outcome) == NVT_RC_ENODEV);
	CHECK(!run.outcome.valid && run.outcome.result == NVT_ID_ALL_FF);
	CHECK(run.outcome.attempts == 1 && run.provider.reset_calls == 1);
	CHECK(run.mock.read_attempts == 1 && run.mock.transfers == 3);
	CHECK(run.outcome.id[0] == 0xff && run.outcome.id[5] == 0xff);
	CHECK(nvt_firmware_gate(run.outcome.valid) == NVT_RC_ENODEV);

	setup_id_run(&run, MOCK_ID_ALL_00);
	CHECK(mock_run_id_check(&run.provider, 5, &run.outcome) == NVT_RC_ENODEV);
	CHECK(!run.outcome.valid && run.outcome.result == NVT_ID_ALL_00);
	CHECK(run.outcome.attempts == 1 && run.mock.read_attempts == 1);
	CHECK(run.outcome.id[0] == 0 && run.outcome.id[5] == 0);
	CHECK(nvt_firmware_gate(run.outcome.valid) != 0);

	setup_id_run(&run, MOCK_ID_INVALID);
	CHECK(mock_run_id_check(&run.provider, 5, &run.outcome) == NVT_RC_ENODEV);
	CHECK(!run.outcome.valid && run.outcome.result == NVT_ID_INVALID_PATTERN);
	CHECK(run.outcome.attempts == 1 && run.mock.read_attempts == 1);
	CHECK(run.outcome.id[0] == 0x12 && run.outcome.id[5] == 0xbc);
	CHECK(nvt_firmware_gate(run.outcome.valid) != 0);
	printf("PASS id_rejections: all-FF/all-00/invalid pattern refuse without retries\n");
	return 0;
}

static int test_id_transport_failures(void)
{
	struct id_run run;

	setup_id_run(&run, MOCK_ID_TIMEOUT);
	CHECK(mock_run_id_check(&run.provider, 5, &run.outcome) ==
	      NVT_RC_ETIMEDOUT);
	CHECK(!run.outcome.valid && run.outcome.result == NVT_ID_TIMEOUT);
	CHECK(run.outcome.attempts == 5 && run.provider.reset_calls == 5);
	CHECK(run.mock.reset_commands == 5 && run.mock.timeout_returns == 25);
	CHECK(run.mock.read_attempts == 25 && run.provider.observed == 5);
	/* per attempt: reset write 1 + page set 1 + five rejected reads = 7 */
	CHECK(run.mock.transfers == 35);
	CHECK(nvt_firmware_gate(run.outcome.valid) != 0);

	setup_id_run(&run, MOCK_ID_SHORT);
	CHECK(mock_run_id_check(&run.provider, 5, &run.outcome) ==
	      NVT_RC_EMSGSIZE);
	CHECK(!run.outcome.valid &&
	      run.outcome.result == NVT_ID_SHORT_TRANSFER);
	CHECK(run.outcome.attempts == 5 && run.provider.reset_calls == 5);
	CHECK(run.mock.short_returns == 25 && run.mock.read_attempts == 25);
	CHECK(run.mock.transfers == 35);
	CHECK(nvt_firmware_gate(run.outcome.valid) != 0);

	setup_id_run(&run, MOCK_ID_NORMAL);
	CHECK(mock_run_id_check(&run.provider, 0, &run.outcome) == NVT_RC_EINVAL);
	CHECK(!run.outcome.valid && run.provider.reset_calls == 0);
	printf("PASS id_transport_failures: timeout and short actual_length retry 5x; all refused\n");
	return 0;
}

enum logged_kind {
	LOG_SLOT, LOG_SLOT_STATE, LOG_ABS, LOG_KEY, LOG_SYNC
};
struct logged_event {
	enum logged_kind kind;
	unsigned int code;
	unsigned int value;
};
struct input_log {
	struct logged_event event[128];
	unsigned int count;
};

static void log_slot(void *ctx, unsigned int slot)
{
	struct input_log *l = ctx;
	l->event[l->count++] = (struct logged_event){ LOG_SLOT, slot, 0 };
}
static void log_state(void *ctx, unsigned int active)
{
	struct input_log *l = ctx;
	l->event[l->count++] = (struct logged_event){ LOG_SLOT_STATE, 0, active };
}
static void log_abs(void *ctx, unsigned int code, unsigned int value)
{
	struct input_log *l = ctx;
	l->event[l->count++] = (struct logged_event){ LOG_ABS, code, value };
}
static void log_key(void *ctx, unsigned int code, unsigned int value)
{
	struct input_log *l = ctx;
	l->event[l->count++] = (struct logged_event){ LOG_KEY, code, value };
}
static void log_sync(void *ctx)
{
	struct input_log *l = ctx;
	l->event[l->count++] = (struct logged_event){ LOG_SYNC, 0, 0 };
}

static int test_input_real_events(void)
{
	unsigned char packet[NVT_PROTO_FRAME_LEN];
	struct nvt_touch_frame frame;
	struct input_log log;
	const struct nvt_input_sink sink = {
		.ctx = &log, .slot = log_slot, .slot_state = log_state,
		.report_abs = log_abs, .key = log_key, .sync = log_sync
	};
	struct nvt_trace tr;
	unsigned int i;

	memset(packet, 0, sizeof(packet));
	/* finger 0: id 1, state 1, x=0x123, y=0x456, width=20, pressure=308 */
	packet[1] = 0x09; packet[2] = 0x12; packet[3] = 0x45;
	packet[4] = 0x36; packet[5] = 20; packet[6] = 0x34; packet[63] = 1;
	/* finger slot index 1: id 2, state 2, x=500, y=1000, width 0=>1, pressure 44 */
	packet[7] = 0x12; packet[8] = 0x1f; packet[9] = 0x3e;
	packet[10] = 0x48; packet[11] = 0; packet[12] = 44;
	/* duplicate id 1 must not replace first point */
	packet[13] = 0x09; packet[14] = 1; packet[15] = 2; packet[16] = 3;
	/* id 11 exceeds max_fingers => ignored */
	packet[19] = 88;
	CHECK(nvt_touch_decode(packet, 64, 10, 1080, 2340, &frame) ==
	      NVT_RC_EINVAL);
	CHECK(nvt_touch_decode(packet, sizeof(packet), 10, 1080, 2340,
			       &frame) == 2);
	CHECK(frame.point[0].slot == 0 && frame.point[0].x == 0x123 &&
	      frame.point[0].y == 0x456 && frame.point[0].width == 20 &&
	      frame.point[0].pressure == 308);
	CHECK(frame.point[1].slot == 1 && frame.point[1].x == 500 &&
	      frame.point[1].y == 1000 && frame.point[1].width == 1 &&
	      frame.point[1].pressure == 44);
	memset(&log, 0, sizeof(log));
	CHECK(nvt_touch_emit(&frame, &sink, 10) == 0);
	CHECK(log.count == 30);
	CHECK(log.event[0].kind == LOG_SLOT && log.event[0].code == 0);
	CHECK(log.event[1].kind == LOG_SLOT_STATE && log.event[1].value == 1);
	CHECK(log.event[2].kind == LOG_ABS && log.event[2].code == NVT_TOUCH_ABS_X &&
	      log.event[2].value == 0x123);
	CHECK(log.event[3].kind == LOG_ABS && log.event[3].code == NVT_TOUCH_ABS_Y &&
	      log.event[3].value == 0x456);
	CHECK(log.event[4].kind == LOG_ABS &&
	      log.event[4].code == NVT_TOUCH_ABS_TOUCH_MAJOR &&
	      log.event[4].value == 20);
	CHECK(log.event[5].kind == LOG_ABS &&
	      log.event[5].code == NVT_TOUCH_ABS_PRESSURE &&
	      log.event[5].value == 308);
	CHECK(log.event[6].kind == LOG_SLOT && log.event[6].code == 1);
	CHECK(log.event[7].kind == LOG_SLOT_STATE && log.event[7].value == 1);
	CHECK(log.event[12].kind == LOG_SLOT && log.event[12].code == 2);
	CHECK(log.event[13].kind == LOG_SLOT_STATE && log.event[13].value == 0);
	CHECK(log.event[26].kind == LOG_SLOT && log.event[26].code == 9 &&
	      log.event[27].kind == LOG_SLOT_STATE && log.event[27].value == 0);
	CHECK(log.event[28].kind == LOG_KEY && log.event[28].value == 1);
	CHECK(log.event[29].kind == LOG_SYNC);
	/* all-zero packet emits release slots, BTN_TOUCH=0 and one SYN_REPORT */
	memset(packet, 0, sizeof(packet));
	CHECK(nvt_touch_decode(packet, sizeof(packet), 10, 1080, 2340,
			       &frame) == 0);
	memset(&log, 0, sizeof(log));
	CHECK(nvt_touch_emit(&frame, &sink, 10) == 0);
	CHECK(log.count == 22 && log.event[20].kind == LOG_KEY &&
	      log.event[20].value == 0 && log.event[21].kind == LOG_SYNC);
	for (i = 0; i < 10; i++) {
		CHECK(log.event[2 * i].code == i);
		CHECK(log.event[2 * i + 1].kind == LOG_SLOT_STATE &&
		      log.event[2 * i + 1].value == 0);
	}
	/* T17 is not READY merely because an input device exists. */
	nvt_trace_init(&tr, 1);
	nvt_trace_begin(&tr, NVT_T17_INPUT_EVENTS, 10, "irq unmasked");
	CHECK(tr.stage[17].state == NVT_STATE_IN_PROGRESS);
	nvt_trace_result(&tr, NVT_T17_INPUT_EVENTS, 0, 11,
			 "real frame emitted to evdev");
	CHECK(tr.stage[17].state == NVT_STATE_READY &&
	      tr.stage[17].attempts == 1 && tr.stage[17].timestamp_ns == 11);
	printf("PASS input_real_events: shared decoder->30 abstract input events; T17 waits for frame\n");
	return 0;
}

static int test_delayed_and_reset_failure(void)
{
	struct id_run run;

	setup_id_run(&run, MOCK_ID_DELAYED);
	CHECK(mock_run_id_check(&run.provider, 5, &run.outcome) == 0);
	CHECK(run.outcome.valid && run.outcome.trim_entry == 0);
	CHECK(run.outcome.attempts == 1);
	CHECK(run.mock.delayed_returns == 2 && run.mock.read_attempts == 3);
	/* reset write + page write + three read transfers (two -EAGAIN) */
	CHECK(run.mock.transfers == 5);
	CHECK(nvt_firmware_gate(run.outcome.valid) == 0);

	setup_id_run(&run, MOCK_ID_RESET_FAIL);
	CHECK(mock_run_id_check(&run.provider, 5, &run.outcome) == NVT_RC_EIO);
	CHECK(!run.outcome.valid && run.outcome.result == NVT_ID_RESET_FAILED);
	CHECK(run.outcome.rc == NVT_RC_EIO && run.outcome.attempts == 5);
	CHECK(run.provider.reset_calls == 5 && run.mock.reset_failures == 5);
	CHECK(run.provider.observed == 5 && run.provider.reset_seen_in_read == 0);
	CHECK(run.mock.transfers == 0 && run.mock.read_attempts == 0);
	CHECK(nvt_firmware_gate(run.outcome.valid) != 0);
	printf("PASS delayed_reset_failure: bounded EAGAIN recovery; reset failure never reads or retries unbounded\n");
	return 0;
}

static int test_firmware_inventory(void)
{
	static const char *const present[] = {
		"novatek_nt36672a_g7_fw01.bin",
		"novatek_nt36672a_g7_fw02.bin",
		"novatek_ts_fw.bin",
	};
	struct mock_nvt_fw_inventory inv = { present, 3, 0, 0 };
	struct id_run run;
	int gate;

	setup_id_run(&run, MOCK_ID_NORMAL);
	CHECK(mock_run_id_check(&run.provider, 5, &run.outcome) == 0);
	gate = nvt_firmware_gate(run.outcome.valid);
	CHECK(gate == 0);
	CHECK(mock_nvt_firmware_request(gate, present[0], &inv) == 0);
	CHECK(inv.requests == 1 && inv.lookups == 1);
	CHECK(mock_nvt_firmware_request(gate, "novatek_nt36672a_g7_fw03.bin",
					&inv) == -ENOENT);
	CHECK(inv.requests == 2 && inv.lookups == 4);
	CHECK(mock_nvt_firmware_request(gate, "", &inv) == -EINVAL);
	CHECK(inv.requests == 2);

	setup_id_run(&run, MOCK_ID_ALL_FF);
	CHECK(mock_run_id_check(&run.provider, 5, &run.outcome) == NVT_RC_ENODEV);
	gate = nvt_firmware_gate(run.outcome.valid);
	CHECK(gate == NVT_RC_ENODEV);
	CHECK(mock_nvt_firmware_request(gate, present[0], &inv) == NVT_RC_ENODEV);
	CHECK(inv.requests == 2 && inv.lookups == 4);
	printf("PASS firmware_inventory: gate precedes lookup; missing name -ENOENT; model only, no download\n");
	return 0;
}

static int test_ladder_and_frame_runtime(void)
{
	struct nvt_ladder ladder;
	struct nvt_touch_runtime rt;
	unsigned char packet[NVT_PROTO_FRAME_LEN];
	struct nvt_ladder_step_record before;
	unsigned int i;

	memset(&rt, 0xff, sizeof(rt));
	memset(&ladder, 0xff, sizeof(ladder));
	nvt_ladder_init(&ladder, 1000);
	memset(&rt, 0, sizeof(rt));
	CHECK(nvt_ladder_valid(&ladder) && ladder.initialized_ns == 1000);
	for (i = 0; i < NVT_LADDER_STEP_COUNT; i++) {
		CHECK(ladder.step[i].status == NVT_LAD_UNKNOWN);
		CHECK(ladder.step[i].rc == 0 &&
		      ladder.step[i].timestamp_ns == 1000 &&
		      ladder.step[i].first_ns == 0);
		CHECK(strcmp(ladder.step[i].reason, "not observed") == 0);
	}
	CHECK(!strcmp(nvt_ladder_step_name(0), "DT_NODE"));
	CHECK(!strcmp(nvt_ladder_step_name(17), "FIRST_COORD"));
	CHECK(!strcmp(nvt_ladder_status_name(NVT_LAD_PASS), "PASS"));
	nvt_ladder_set(&ladder, NVT_LAD_T00_DT_NODE, NVT_LAD_FAIL, -ENODEV,
		       1100, "no spi child in DT");
	CHECK(ladder.step[0].status == NVT_LAD_FAIL);
	CHECK(ladder.step[0].rc == -ENODEV && ladder.step[0].timestamp_ns == 1100);
	CHECK(ladder.step[0].first_ns == 1100);
	CHECK(!strcmp(ladder.step[0].reason, "no spi child in DT"));
	nvt_ladder_set(&ladder, NVT_LAD_T00_DT_NODE, NVT_LAD_RUNNING, 0, 1200,
		       "never");
	CHECK(ladder.step[0].status == NVT_LAD_RUNNING &&
	      ladder.step[0].rc == 0 && ladder.step[0].timestamp_ns == 1200);
	nvt_ladder_set(&ladder, NVT_LAD_T07_RESET, NVT_LAD_FAIL, 0, 1300, "zero");
	CHECK(ladder.step[7].rc == -EIO);
	CHECK(ladder.step[7].first_ns == 1300);
	CHECK(nvt_ladder_set(&ladder, 18, NVT_LAD_PASS, 0, 1400, "x") != 0);
	CHECK(!nvt_ladder_valid(NULL));

	/* First read: timeout then success must both be counted. */
	nvt_record_xfer(&ladder, &rt, 1, -ETIMEDOUT, 66, 0, 2000);
	CHECK(ladder.step[NVT_LAD_T08_SPI_TRANSFER].status == NVT_LAD_FAIL);
	CHECK(ladder.step[NVT_LAD_T08_SPI_TRANSFER].rc == -ETIMEDOUT);
	CHECK(rt.transfers == 1 && rt.timeouts == 1 && rt.errors == 1);
	nvt_record_xfer(&ladder, &rt, 1, 0, 66, 66, 2100);
	CHECK(ladder.step[NVT_LAD_T08_SPI_TRANSFER].status == NVT_LAD_PASS);
	CHECK(ladder.step[NVT_LAD_T08_SPI_TRANSFER].timestamp_ns == 2100);
	CHECK(rt.transfers == 2 && rt.errors == 1 && rt.short_reads == 0);
	nvt_record_xfer(&ladder, &rt, 1, 0, 66, 64, 2200);
	CHECK(rt.transfers == 3 && rt.short_reads == 1);
	CHECK(ladder.step[NVT_LAD_T08_SPI_TRANSFER].status == NVT_LAD_PASS);
	memset(packet, 0, sizeof(packet));
	nvt_record_frame(&ladder, &rt, packet, 5, -EINVAL, 0, 0, 0, 2300);
	CHECK(ladder.step[NVT_LAD_T16_FIRST_TOUCH].status == NVT_LAD_FAIL);
	CHECK(ladder.step[NVT_LAD_T16_FIRST_TOUCH].rc == -EINVAL);
	CHECK(rt.frames == 0 && rt.touches == 0 && rt.errors == 3);
	CHECK(rt.last_frame_valid == 1 && rt.last_frame_len == 5);
	CHECK(!rt.last_decode_ok && !rt.last_coord_valid);

	packet[1] = 0x09; packet[2] = 0x12; packet[3] = 0x45;
	packet[4] = 0x36; packet[5] = 20; packet[6] = 0x34; packet[63] = 1;
	nvt_record_frame(&ladder, &rt, packet, sizeof(packet), 1, 1, 0x123,
			 0x456, 2400);
	CHECK(rt.frames == 1 && rt.touches == 1 && rt.errors == 3);
	CHECK(rt.last_frame_valid && rt.last_frame_len == 66);
	CHECK(memcmp(rt.last_frame, packet, 66) == 0);
	CHECK(rt.last_x == 0x123 && rt.last_y == 0x456 && rt.last_points == 1);
	CHECK(ladder.step[NVT_LAD_T16_FIRST_TOUCH].status == NVT_LAD_PASS);
	CHECK(ladder.step[NVT_LAD_T16_FIRST_TOUCH].rc == 0);
	CHECK(ladder.step[NVT_LAD_T16_FIRST_TOUCH].timestamp_ns == 2400);
	CHECK(ladder.step[NVT_LAD_T17_FIRST_COORD].status == NVT_LAD_PASS);
	CHECK(ladder.step[NVT_LAD_T17_FIRST_COORD].rc == 0);
	before = ladder.step[NVT_LAD_T16_FIRST_TOUCH];
	nvt_record_frame(&ladder, &rt, NULL, 100000, -EIO, 0, 0, 0, 2500);
	CHECK(before.timestamp_ns == ladder.step[NVT_LAD_T16_FIRST_TOUCH].timestamp_ns);
	CHECK(ladder.step[NVT_LAD_T16_FIRST_TOUCH].status == NVT_LAD_PASS);
	CHECK(ladder.step[NVT_LAD_T17_FIRST_COORD].status == NVT_LAD_PASS);
	CHECK(rt.last_frame_len == 0 && rt.errors == 4);
	printf("PASS ladder_frame_runtime: 18-step snapshot, bounded frame copy, first valid coord latched\n");
	return 0;
}

int main(void)
{
	if (test_stage_contract() || test_trace_initialization_and_retry() ||
	    test_trace_error_history() || test_id_valid() ||
	    test_id_rejections() || test_id_transport_failures() ||
	    test_input_real_events() || test_delayed_and_reset_failure() ||
	    test_firmware_inventory() || test_ladder_and_frame_runtime())
		return 1;
	printf("ALL TOUCH HOST TESTS PASSED (%u checks)\n", checks);
	return 0;
}
