/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Novatek NVT-ts shared protocol, identity gate, trace and input decoder.
 *
 * This header deliberately has no Linux dependencies.  nvt_ts_spi.c includes
 * it for the real driver path; tools/touch_test compiles these same inline
 * functions and drives them through a mock SPI transport and input sink.
 * There is no second test-only implementation of the protocol or ID gate.
 */
#ifndef NVT_TS_PROTOCOL_H
#define NVT_TS_PROTOCOL_H

#define NVT_PROTO_MAX_TRANSFER		(63U * 1024U)
#define NVT_PROTO_BUF_SIZE		(NVT_PROTO_MAX_TRANSFER + 2U)
#define NVT_PROTO_XFER_RETRIES		5U
#define NVT_PROTO_ID_ATTEMPTS		5U
#define NVT_PROTO_ID_BYTES		6U
#define NVT_PROTO_MAX_FINGERS		10U
#define NVT_PROTO_POINT_DATA_LEN	65U
#define NVT_PROTO_FRAME_LEN		66U

#define NVT_RC_EIO			(-5)
#define NVT_RC_EINVAL			(-22)
#define NVT_RC_ENODEV			(-19)
#define NVT_RC_EMSGSIZE			(-90)
#define NVT_RC_ETIMEDOUT		(-110)
#define NVT_RC_EPROBE_DEFER		(-517)

/*
 * T00..T17 are one ordered pipeline.  Optional stages can be NOT_PRESENT
 * without stopping the pipeline; an earlier failed/deferred required stage
 * leaves later stages at their explicit initial value NOT_ATTEMPTED.
 */
enum nvt_touch_stage {
	NVT_T00_CONFIG_COMPILED = 0,
	NVT_T01_DRIVER_REGISTERED,
	NVT_T02_SPI_PROVIDER,
	NVT_T03_SPI_OWNERSHIP,
	NVT_T04_PROBE_ENTERED,
	NVT_T05_DT_CONFIG,
	NVT_T06_PINCTRL,
	NVT_T07_RESET_GPIO,
	NVT_T08_IRQ_RESOURCE,
	NVT_T09_REGULATORS,
	NVT_T10_SPI_SETUP,
	NVT_T11_RESET_ASSERTED,
	NVT_T12_CHIP_ID_GATED,
	NVT_T13_INPUT_REGISTERED,
	NVT_T14_IRQ_REQUESTED,
	NVT_T15_WORKQUEUE_SYSFS,
	NVT_T16_FIRMWARE_SRAM,
	NVT_T17_INPUT_EVENTS,
	NVT_TOUCH_STAGE_COUNT
};

enum nvt_trace_status {
	NVT_STATE_NOT_ATTEMPTED = 0,
	NVT_STATE_IN_PROGRESS,
	NVT_STATE_READY,
	NVT_STATE_NOT_PRESENT,
	NVT_STATE_DEFERRED,
	NVT_STATE_FAILED
};

#define NVT_TRACE_MAGIC		0x4e565431U
#define NVT_TRACE_DETAIL_MAX	64U

struct nvt_stage_record {
	unsigned char state;
	int rc;
	unsigned int attempts;
	unsigned int deferred_count;
	unsigned int error_count;
	int first_error;
	int last_error;
	unsigned long long timestamp_ns;
	unsigned long long first_error_ns;
	unsigned long long last_error_ns;
	char detail[NVT_TRACE_DETAIL_MAX];
};

struct nvt_trace {
	unsigned int magic;
	unsigned long long initialized_ns;
	struct nvt_stage_record stage[NVT_TOUCH_STAGE_COUNT];
	unsigned int probe_attempts;
	unsigned char probe_state;
	unsigned char probe_active;
	int probe_rc;
	unsigned long long probe_started_ns;
	unsigned long long probe_finished_ns;
	int first_error_stage;
	int first_error_rc;
	int last_error_stage;
	int last_error_rc;
	unsigned long long first_error_ns;
	unsigned long long last_error_ns;
	unsigned int error_count;
	unsigned int deferred_count;
};

static inline const char *nvt_trace_state_name(unsigned int state)
{
	switch (state) {
	case NVT_STATE_NOT_ATTEMPTED: return "NOT_ATTEMPTED";
	case NVT_STATE_IN_PROGRESS: return "IN_PROGRESS";
	case NVT_STATE_READY: return "READY";
	case NVT_STATE_NOT_PRESENT: return "NOT_PRESENT";
	case NVT_STATE_DEFERRED: return "DEFERRED";
	case NVT_STATE_FAILED: return "FAILED";
	default: return "UNKNOWN";
	}
}

static inline const char *nvt_stage_name(unsigned int stage)
{
	switch (stage) {
	case NVT_T00_CONFIG_COMPILED: return "CONFIG_COMPILED";
	case NVT_T01_DRIVER_REGISTERED: return "DRIVER_REGISTERED";
	case NVT_T02_SPI_PROVIDER: return "SPI_PROVIDER";
	case NVT_T03_SPI_OWNERSHIP: return "SPI_OWNERSHIP";
	case NVT_T04_PROBE_ENTERED: return "PROBE_ENTERED";
	case NVT_T05_DT_CONFIG: return "DT_CONFIG";
	case NVT_T06_PINCTRL: return "PINCTRL";
	case NVT_T07_RESET_GPIO: return "RESET_GPIO";
	case NVT_T08_IRQ_RESOURCE: return "IRQ_RESOURCE";
	case NVT_T09_REGULATORS: return "REGULATORS";
	case NVT_T10_SPI_SETUP: return "SPI_SETUP";
	case NVT_T11_RESET_ASSERTED: return "RESET_ASSERTED";
	case NVT_T12_CHIP_ID_GATED: return "CHIP_ID_GATED";
	case NVT_T13_INPUT_REGISTERED: return "INPUT_REGISTERED";
	case NVT_T14_IRQ_REQUESTED: return "IRQ_REQUESTED";
	case NVT_T15_WORKQUEUE_SYSFS: return "WORKQUEUE_SYSFS";
	case NVT_T16_FIRMWARE_SRAM: return "FIRMWARE_SRAM";
	case NVT_T17_INPUT_EVENTS: return "INPUT_EVENTS";
	default: return "INVALID";
	}
}

static inline void nvt_copy_text(char *dst, unsigned int cap,
				 const char *src)
{
	unsigned int i = 0;

	if (!dst || !cap)
		return;
	if (src) {
		while (i + 1 < cap && src[i]) {
			dst[i] = src[i];
			i++;
		}
	}
	dst[i] = '\0';
}

static inline void nvt_trace_init(struct nvt_trace *t,
				  unsigned long long now_ns)
{
	unsigned int i;
	unsigned char *p = (unsigned char *)t;

	if (!t)
		return;
	for (i = 0; i < sizeof(*t); i++)
		p[i] = 0;
	t->magic = NVT_TRACE_MAGIC;
	t->initialized_ns = now_ns;
}

static inline int nvt_trace_valid(const struct nvt_trace *t)
{
	return t && t->magic == NVT_TRACE_MAGIC;
}

static inline void nvt_trace_note_error(struct nvt_trace *t,
					unsigned int stage, int rc,
					unsigned long long now_ns,
					const char *detail)
{
	struct nvt_stage_record *s;

	if (!nvt_trace_valid(t) || stage >= NVT_TOUCH_STAGE_COUNT)
		return;
	if (rc == 0)
		rc = NVT_RC_EIO;
	s = &t->stage[stage];
	s->last_error = rc;
	s->last_error_ns = now_ns;
	if (!s->error_count) {
		s->first_error = rc;
		s->first_error_ns = now_ns;
	}
	s->error_count++;
	s->timestamp_ns = now_ns;
	if (detail)
		nvt_copy_text(s->detail, sizeof(s->detail), detail);
	if (!t->error_count) {
		t->first_error_stage = (int)stage;
		t->first_error_rc = rc;
		t->first_error_ns = now_ns;
	}
	t->error_count++;
	t->last_error_stage = (int)stage;
	t->last_error_rc = rc;
	t->last_error_ns = now_ns;
}

static inline int nvt_trace_transition(struct nvt_trace *t,
				       unsigned int stage,
				       unsigned int state, int rc,
				       unsigned long long now_ns,
				       const char *detail)
{
	struct nvt_stage_record *s;

	if (!nvt_trace_valid(t) || stage >= NVT_TOUCH_STAGE_COUNT ||
	    state > NVT_STATE_FAILED || state == NVT_STATE_NOT_ATTEMPTED)
		return NVT_RC_EINVAL;
	s = &t->stage[stage];
	s->state = (unsigned char)state;
	s->timestamp_ns = now_ns;
	nvt_copy_text(s->detail, sizeof(s->detail), detail);
	if (state == NVT_STATE_IN_PROGRESS) {
		s->rc = rc;
		return 0;
	}
	s->attempts++;
	if (state == NVT_STATE_FAILED && rc == 0)
		rc = NVT_RC_EIO;
	s->rc = rc;
	if (state == NVT_STATE_FAILED)
		nvt_trace_note_error(t, stage, rc, now_ns, detail);
	if (state == NVT_STATE_DEFERRED) {
		s->deferred_count++;
		t->deferred_count++;
	}
	return 0;
}

static inline int nvt_trace_begin(struct nvt_trace *t, unsigned int stage,
				  unsigned long long now_ns,
				  const char *detail)
{
	return nvt_trace_transition(t, stage, NVT_STATE_IN_PROGRESS, 0,
				    now_ns, detail);
}

/* rc==0 is READY; -EPROBE_DEFER is DEFERRED; every other rc is FAILED. */
static inline int nvt_trace_result(struct nvt_trace *t, unsigned int stage,
				   int rc, unsigned long long now_ns,
				   const char *detail)
{
	unsigned int state;

	if (rc == 0)
		state = NVT_STATE_READY;
	else if (rc == NVT_RC_EPROBE_DEFER)
		state = NVT_STATE_DEFERRED;
	else
		state = NVT_STATE_FAILED;
	return nvt_trace_transition(t, stage, state, rc, now_ns, detail);
}

static inline int nvt_trace_set(struct nvt_trace *t, unsigned int stage,
				unsigned int state, int rc,
				unsigned long long now_ns,
				const char *detail)
{
	if (state == NVT_STATE_NOT_ATTEMPTED ||
	    state == NVT_STATE_IN_PROGRESS || state > NVT_STATE_FAILED)
		return NVT_RC_EINVAL;
	return nvt_trace_transition(t, stage, state, rc, now_ns, detail);
}

/* Keep a refused/delayed stage at NOT_ATTEMPTED without inventing an attempt. */
static inline void nvt_trace_reset_stage(struct nvt_trace *t,
					 unsigned int stage,
					 unsigned long long now_ns,
					 const char *detail)
{
	struct nvt_stage_record *s;

	if (!nvt_trace_valid(t) || stage >= NVT_TOUCH_STAGE_COUNT)
		return;
	s = &t->stage[stage];
	s->state = NVT_STATE_NOT_ATTEMPTED;
	s->rc = 0;
	s->timestamp_ns = now_ns;
	nvt_copy_text(s->detail, sizeof(s->detail), detail);
}

static inline void nvt_trace_probe_begin(struct nvt_trace *t,
					 unsigned long long now_ns)
{
	if (!nvt_trace_valid(t))
		return;
	t->probe_attempts++;
	t->probe_active = 1;
	t->probe_state = NVT_STATE_IN_PROGRESS;
	t->probe_rc = 0;
	t->probe_started_ns = now_ns;
}

static inline void nvt_trace_probe_end(struct nvt_trace *t, int rc,
				       unsigned long long now_ns)
{
	if (!nvt_trace_valid(t))
		return;
	t->probe_active = 0;
	t->probe_rc = rc;
	t->probe_finished_ns = now_ns;
	t->probe_state = rc == 0 ? NVT_STATE_READY :
			 rc == NVT_RC_EPROBE_DEFER ? NVT_STATE_DEFERRED :
			 NVT_STATE_FAILED;
}

/* One transfer callback invocation is one SPI message; retries live here. */
struct nvt_xfer_ops {
	void *ctx;
	int (*transfer)(void *ctx, const unsigned char *tx,
			unsigned char *rx, unsigned int len,
			unsigned int *actual_len);
};

static inline int nvt_transport_xfer(const struct nvt_xfer_ops *ops,
				     const unsigned char *tx,
				     unsigned char *rx, unsigned int len)
{
	unsigned int attempt;
	int ret = NVT_RC_EIO;

	if (!ops || !ops->transfer || !len || len > NVT_PROTO_MAX_TRANSFER + 1)
		return NVT_RC_EINVAL;
	for (attempt = 0; attempt < NVT_PROTO_XFER_RETRIES; attempt++) {
		unsigned int actual = 0;

		ret = ops->transfer(ops->ctx, tx, rx, len, &actual);
		if (ret > 0)
			ret = NVT_RC_EIO;
		if (!ret && actual != len)
			ret = NVT_RC_EMSGSIZE;
		if (!ret)
			return 0;
	}
	return ret ? ret : NVT_RC_EIO;
}

struct nvt_wire {
	struct nvt_xfer_ops ops;
	unsigned char *tx_buf;
	unsigned char *rx_buf;
};

static inline int nvt_wire_write(struct nvt_wire *w, const unsigned char *buf,
				 unsigned int len)
{
	unsigned char *tx;
	unsigned int i;

	if (!w || !buf || !w->tx_buf || len < 2 ||
	    len > NVT_PROTO_MAX_TRANSFER + 1)
		return NVT_RC_EINVAL;
	tx = w->tx_buf;
	for (i = 0; i < len; i++)
		tx[i] = 0;
	tx[0] = (unsigned char)(buf[0] | 0x80);
	for (i = 1; i < len; i++)
		tx[i] = buf[i];
	return nvt_transport_xfer(&w->ops, tx, 0, len);
}

static inline int nvt_wire_read(struct nvt_wire *w, unsigned char *buf,
				unsigned int len)
{
	unsigned char *tx;
	unsigned char *rx;
	unsigned int i;
	int ret;

	if (!w || !buf || !w->tx_buf || !w->rx_buf || len < 2 ||
	    len > NVT_PROTO_MAX_TRANSFER)
		return NVT_RC_EINVAL;
	tx = w->tx_buf;
	rx = w->rx_buf;
	for (i = 0; i < len + 1; i++) {
		tx[i] = 0;
		rx[i] = 0;
	}
	tx[0] = (unsigned char)(buf[0] & 0x7f);
	ret = nvt_transport_xfer(&w->ops, tx, rx, len + 1);
	if (!ret) {
		/* rx[0..1] are command/address; data starts at rx[2]. */
		for (i = 0; i + 1 < len; i++)
			buf[i + 1] = rx[i + 2];
		buf[0] &= 0x7f;
	}
	return ret;
}

static inline int nvt_wire_set_page(struct nvt_wire *w, unsigned int addr)
{
	unsigned char buf[4] = { 0, 0, 0, 0 };

	buf[0] = 0xff;
	buf[1] = (unsigned char)((addr >> 15) & 0xff);
	buf[2] = (unsigned char)((addr >> 7) & 0xff);
	return nvt_wire_write(w, buf, 3);
}

static inline int nvt_wire_read_chip_id(struct nvt_wire *w,
					unsigned char id[NVT_PROTO_ID_BYTES])
{
	unsigned char buf[7] = { 0, 0, 0, 0, 0, 0, 0 };
	int ret;
	unsigned int i;

	ret = nvt_wire_set_page(w, 0x1f600);
	if (ret)
		return ret;
	buf[0] = 0x4e;
	ret = nvt_wire_read(w, buf, 7);
	if (ret)
		return ret;
	for (i = 0; i < NVT_PROTO_ID_BYTES; i++)
		id[i] = buf[i + 1];
	return 0;
}

enum nvt_id_result {
	NVT_ID_NOT_READ = 0,
	NVT_ID_VALID,
	NVT_ID_ALL_FF,
	NVT_ID_ALL_00,
	NVT_ID_TIMEOUT,
	NVT_ID_SHORT_TRANSFER,
	NVT_ID_INVALID_PATTERN,
	NVT_ID_IO_ERROR,
	NVT_ID_RESET_FAILED
};

static inline const char *nvt_id_result_name(unsigned int result)
{
	switch (result) {
	case NVT_ID_NOT_READ: return "not_read";
	case NVT_ID_VALID: return "valid";
	case NVT_ID_ALL_FF: return "all_ff";
	case NVT_ID_ALL_00: return "all_00";
	case NVT_ID_TIMEOUT: return "timeout";
	case NVT_ID_SHORT_TRANSFER: return "short_transfer";
	case NVT_ID_INVALID_PATTERN: return "invalid_pattern";
	case NVT_ID_IO_ERROR: return "io_error";
	case NVT_ID_RESET_FAILED: return "reset_failed";
	default: return "unknown";
	}
}

static inline int nvt_chip_id_trim_entry(const unsigned char id[6])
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
	unsigned int entry, i;

	for (entry = 0; entry < sizeof(ids) / sizeof(ids[0]); entry++) {
		int match = 1;

		for (i = 0; i < 6; i++) {
			if (ids[entry][i] != 0xff && ids[entry][i] != id[i]) {
				match = 0;
				break;
			}
		}
		if (match)
			return (int)entry;
	}
	return -1;
}

/*
 * Classify all six returned bytes.  The wildcard 0xff bytes in the vendor
 * trim table are meaningful there; the whole-response 0xff and 0x00 cases
 * are rejected explicitly before trim lookup.
 */
static inline unsigned int nvt_classify_chip_id(const unsigned char id[6])
{
	unsigned int i;
	int all_ff = 1, all_00 = 1;

	for (i = 0; i < 6; i++) {
		if (id[i] != 0xff)
			all_ff = 0;
		if (id[i] != 0x00)
			all_00 = 0;
	}
	if (all_ff)
		return NVT_ID_ALL_FF;
	if (all_00)
		return NVT_ID_ALL_00;
	return nvt_chip_id_trim_entry(id) >= 0 ? NVT_ID_VALID :
						   NVT_ID_INVALID_PATTERN;
}

struct nvt_id_outcome;

struct nvt_id_provider {
	void *ctx;
	int (*reset)(void *ctx);
	int (*read)(void *ctx, unsigned char id[6]);
	void (*observe)(void *ctx, const struct nvt_id_outcome *outcome);
};

struct nvt_id_outcome {
	unsigned char id[6];
	unsigned int attempts;
	unsigned int result;
	int rc;
	unsigned char valid;
	int trim_entry;
};

static inline unsigned int nvt_id_result_from_rc(int rc)
{
	if (rc == NVT_RC_ETIMEDOUT)
		return NVT_ID_TIMEOUT;
	if (rc == NVT_RC_EMSGSIZE)
		return NVT_ID_SHORT_TRANSFER;
	return NVT_ID_IO_ERROR;
}

/*
 * A reset is issued before every read.  Transport timeouts/short reads are
 * retried up to max_attempts; a complete but unsupported response (all-FF,
 * all-00 or unknown trim) is rejected immediately.  observe() is called for
 * every attempt so diagnostics can retain the last observed bytes and reason.
 */
static inline int nvt_run_id_check(const struct nvt_id_provider *provider,
				   unsigned int max_attempts,
				   struct nvt_id_outcome *outcome)
{
	unsigned int attempt, i;
	int ret = NVT_RC_EIO;

	if (!outcome || !provider || !provider->reset || !provider->read ||
	    !max_attempts)
		return NVT_RC_EINVAL;
	outcome->attempts = 0;
	outcome->result = NVT_ID_NOT_READ;
	outcome->rc = NVT_RC_EIO;
	outcome->valid = 0;
	outcome->trim_entry = -1;
	for (i = 0; i < 6; i++)
		outcome->id[i] = 0;
	for (attempt = 0; attempt < max_attempts; attempt++) {
		unsigned char id[6] = { 0, 0, 0, 0, 0, 0 };
		unsigned int result;

		outcome->attempts = attempt + 1;
		ret = provider->reset(provider->ctx);
		if (ret) {
			if (ret > 0)
				ret = NVT_RC_EIO;
			outcome->rc = ret;
			outcome->result = NVT_ID_RESET_FAILED;
			if (provider->observe)
				provider->observe(provider->ctx, outcome);
			continue;
		}
		ret = provider->read(provider->ctx, id);
		if (ret) {
			if (ret > 0)
				ret = NVT_RC_EIO;
			outcome->rc = ret;
			outcome->result = nvt_id_result_from_rc(ret);
			if (provider->observe)
				provider->observe(provider->ctx, outcome);
			continue;
		}
		for (i = 0; i < 6; i++)
			outcome->id[i] = id[i];
		result = nvt_classify_chip_id(id);
		outcome->result = result;
		outcome->trim_entry = result == NVT_ID_VALID ?
				      nvt_chip_id_trim_entry(id) : -1;
		outcome->valid = result == NVT_ID_VALID;
		outcome->rc = result == NVT_ID_VALID ? 0 : NVT_RC_ENODEV;
		if (provider->observe)
			provider->observe(provider->ctx, outcome);
		return outcome->rc;
	}
	return ret ? ret : NVT_RC_EIO;
}

/* The single firmware-download admission decision used by the driver. */
static inline int nvt_firmware_gate(unsigned char chip_id_valid)
{
	return chip_id_valid ? 0 : NVT_RC_ENODEV;
}

#define NVT_TOUCH_ABS_X		0U
#define NVT_TOUCH_ABS_Y		1U
#define NVT_TOUCH_ABS_TOUCH_MAJOR	2U
#define NVT_TOUCH_ABS_PRESSURE	3U
#define NVT_TOUCH_KEY_BTN_TOUCH	4U

struct nvt_touch_point {
	unsigned int slot;
	unsigned int x;
	unsigned int y;
	unsigned int width;
	unsigned int pressure;
};

struct nvt_touch_frame {
	struct nvt_touch_point point[NVT_PROTO_MAX_FINGERS];
	unsigned int count;
};

/* Decode one vendor point packet; no input_sync has occurred here. */
static inline int nvt_touch_decode(const unsigned char *data,
				   unsigned int data_len,
				   unsigned int max_fingers,
				   unsigned int abs_x_max,
				   unsigned int abs_y_max,
				   struct nvt_touch_frame *frame)
{
	unsigned char active[NVT_PROTO_MAX_FINGERS];
	unsigned int i;

	if (!data || !frame || data_len < NVT_PROTO_POINT_DATA_LEN)
		return NVT_RC_EINVAL;
	if (max_fingers < 1 || max_fingers > NVT_PROTO_MAX_FINGERS)
		return NVT_RC_EINVAL;
	for (i = 0; i < NVT_PROTO_MAX_FINGERS; i++)
		active[i] = 0;
	frame->count = 0;
	for (i = 0; i < max_fingers; i++) {
		unsigned int pos = 1 + 6 * i;
		unsigned int id = data[pos] >> 3;
		unsigned int state = data[pos] & 0x07;
		unsigned int x, y, width, pressure;
		struct nvt_touch_point *p;

		if (!id || id > max_fingers)
			continue;
		if (state != 0x01 && state != 0x02)
			continue;
		x = ((unsigned int)data[pos + 1] << 4) |
		    (data[pos + 3] >> 4);
		y = ((unsigned int)data[pos + 2] << 4) |
		    (data[pos + 3] & 0x0f);
		if (x >= abs_x_max || y >= abs_y_max)
			continue;
		width = data[pos + 4];
		if (!width)
			width = 1;
		if (i < 2)
			pressure = data[pos + 5] |
				   ((unsigned int)data[63 + i] << 8);
		else
			pressure = data[pos + 5];
		if (!pressure)
			pressure = 1;
		if (pressure > 1000)
			pressure = 1000;
		if (active[id - 1])
			continue;
		active[id - 1] = 1;
		p = &frame->point[frame->count++];
		p->slot = id - 1;
		p->x = x;
		p->y = y;
		p->width = width;
		p->pressure = pressure;
	}
	return (int)frame->count;
}

/* Begonia: match the display lockdown bytes, never the trim or DT order. */
static inline int nvt_panel_index(const unsigned char *lockdown, int len)
{
	if (!lockdown || len != 8)
		return NVT_RC_ENODEV;
	if (lockdown[0] == 0x53 && lockdown[1] == 0x42)
		return 0;
	if (lockdown[0] == 0x46 && lockdown[1] == 0x36)
		return 1;
	return NVT_RC_ENODEV;
}

/* SHA-256 of the raw decoded begonia-dev_14.0 firmware, not .ihex text. */
static inline int nvt_image_match(int panel, unsigned long size,
				  const unsigned char *digest)
{
	static const unsigned char expected[2][32] = {
		{
			0x0b, 0x57, 0xdd, 0x62, 0x86, 0x3f, 0x0f, 0x20,
			0xea, 0x28, 0x52, 0x63, 0xa6, 0x67, 0xaf, 0x3f,
			0xdd, 0x86, 0xf4, 0x84, 0x73, 0xe2, 0x3a, 0xc6,
			0x38, 0xef, 0xeb, 0xa5, 0xc8, 0xf6, 0xad, 0x03,
		},
		{
			0x3d, 0x7d, 0x13, 0xb4, 0x96, 0xe6, 0x74, 0x5e,
			0xd5, 0x7f, 0x0a, 0x92, 0xbf, 0xdd, 0xc0, 0xcb,
			0xef, 0xa7, 0x4e, 0xff, 0xeb, 0x7c, 0x52, 0x66,
			0x31, 0x2c, 0x57, 0x62, 0x4c, 0xed, 0x4f, 0xad,
		},
	};
	unsigned int i;

	if (panel < 0 || panel > 1 || size != 118784 || !digest)
		return NVT_RC_EINVAL;
	for (i = 0; i < 32; i++)
		if (digest[i] != expected[panel][i])
			return NVT_RC_EINVAL;
	return 0;
}

/* Stock INT_TRIGGER_TYPE is rising; GPIO flags 0x2001 are not IRQ flags. */
static inline int nvt_irq_valid(int irq, unsigned int flags, unsigned int type)
{
	return irq > 0 && flags == 1 && (!type || type == 1);
}

/* Strict IRQ path: reject malformed packets as a whole before any event.
 * A zero release packet remains valid; idle slots can also be padded FF.
 */
static inline int nvt_decode_irq(const unsigned char *data, unsigned int len,
				 unsigned int fingers, unsigned int xmax,
				 unsigned int ymax, struct nvt_touch_frame *frame)
{
	unsigned int i, count = 0, idle = 1;
	int decoded;

	if (!data || !frame || len != NVT_PROTO_FRAME_LEN || data[0] ||
	    !fingers || fingers > NVT_PROTO_MAX_FINGERS || !xmax || !ymax)
		return NVT_RC_EINVAL;
	for (i = 0; i < NVT_PROTO_MAX_FINGERS; i++) {
		unsigned int tag = data[1 + i * 6];
		unsigned int state = tag & 7;

		if (tag == 0xff)
			continue;
		idle = 0;
		if (!tag)
			continue;
		if (!(tag >> 3) || (tag >> 3) > fingers || !state || state > 3)
			return NVT_RC_EINVAL;
		if (state != 3)
			count++;
	}
	if (idle)
		return NVT_RC_EIO;
	decoded = nvt_touch_decode(data, len, fingers, xmax, ymax, frame);
	if (decoded < 0 || (unsigned int)decoded != count) {
		frame->count = 0;
		return NVT_RC_EINVAL;
	}
	return decoded;
}

struct nvt_input_sink {
	void *ctx;
	void (*slot)(void *ctx, unsigned int slot);
	void (*slot_state)(void *ctx, unsigned int active);
	void (*report_abs)(void *ctx, unsigned int code, unsigned int value);
	void (*key)(void *ctx, unsigned int code, unsigned int value);
	void (*sync)(void *ctx);
};

/*
 * Commit a decoded frame using input-multitouch protocol-B ordering:
 * active slot/contact/axes first, inactive slot releases, BTN_TOUCH and one
 * SYN_REPORT.  The kernel adapter's callbacks invoke the real input_* APIs;
 * the host sink records the resulting abstract input events.
 */
static inline int nvt_touch_emit(const struct nvt_touch_frame *frame,
				 const struct nvt_input_sink *sink,
				 unsigned int max_fingers)
{
	unsigned char active[NVT_PROTO_MAX_FINGERS];
	unsigned int i;

	if (!frame || !sink || !sink->slot || !sink->slot_state ||
	    !sink->report_abs || !sink->key || !sink->sync ||
	    max_fingers < 1 || max_fingers > NVT_PROTO_MAX_FINGERS ||
	    frame->count > NVT_PROTO_MAX_FINGERS)
		return NVT_RC_EINVAL;
	for (i = 0; i < NVT_PROTO_MAX_FINGERS; i++)
		active[i] = 0;
	for (i = 0; i < frame->count; i++) {
		const struct nvt_touch_point *p = &frame->point[i];

		if (p->slot >= max_fingers || active[p->slot])
			return NVT_RC_EINVAL;
		active[p->slot] = 1;
	}
	for (i = 0; i < frame->count; i++) {
		const struct nvt_touch_point *p = &frame->point[i];

		sink->slot(sink->ctx, p->slot);
		sink->slot_state(sink->ctx, 1);
		sink->report_abs(sink->ctx, NVT_TOUCH_ABS_X, p->x);
		sink->report_abs(sink->ctx, NVT_TOUCH_ABS_Y, p->y);
		sink->report_abs(sink->ctx, NVT_TOUCH_ABS_TOUCH_MAJOR, p->width);
		sink->report_abs(sink->ctx, NVT_TOUCH_ABS_PRESSURE, p->pressure);
	}
	for (i = 0; i < max_fingers; i++) {
		if (active[i])
			continue;
		sink->slot(sink->ctx, i);
		sink->slot_state(sink->ctx, 0);
	}
	sink->key(sink->ctx, NVT_TOUCH_KEY_BTN_TOUCH, frame->count > 0);
	sink->sync(sink->ctx);
	return 0;
}

#endif /* NVT_TS_PROTOCOL_H */
