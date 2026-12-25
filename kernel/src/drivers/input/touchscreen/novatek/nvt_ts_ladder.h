/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Novatek NVT-ts task diagnostic ladder (T00..T17), shared by the kernel
 * driver, /proc/begonia_touch_diag and the host mock tests.
 *
 * This header has no Linux dependencies (only nvt_ts_protocol.h), so the
 * exact same inline implementation is compiled into nvt_ts_spi.c,
 * begonia_touch_diag.c and tools/touch_test.  There is no host-only copy.
 *
 * The ladder in THIS header is the task/layer ladder.  Its step numbers
 * collide numerically with the older driver-pipeline trace in
 * nvt_ts_protocol.h (enum nvt_touch_stage, printed as "stage Txx"); that
 * trace is kept unchanged for backward compatibility and printed as
 * "stage Txx".  The task ladder is printed separately as "ladder Txx".
 * Mapping (task ladder -> legacy pipeline stage(s)):
 *
 *   T00 DT_NODE          -> T02_SPI_PROVIDER (pre-registration scan) / T05_DT_CONFIG
 *   T01 SPI_CONTROLLER   -> T02_SPI_PROVIDER
 *   T02 SPI_CHILD        -> T02_SPI_PROVIDER (pre-scan) / T04_PROBE_ENTERED
 *   T03 DRIVER_MATCH     -> T01_DRIVER_REGISTERED + T04_PROBE_ENTERED
 *   T04 PROBE            -> T04_PROBE_ENTERED (+ trace.probe_*)
 *   T05 PINCTRL          -> T06_PINCTRL
 *   T06 REGULATORS       -> T09_REGULATORS
 *   T07 RESET            -> T07_RESET_GPIO (claim) + T11_RESET_ASSERTED
 *   T08 SPI_TRANSFER     -> T10_SPI_SETUP (armed) then first real read
 *   T09 TRIM_ID_READ     -> T12_CHIP_ID_GATED (read half)
 *   T10 CHIP_MATCH       -> T12_CHIP_ID_GATED (match half)
 *   T11 FW_SELECT        -> T05_DT_CONFIG (config selection)
 *   T12 FW_REQUEST       -> T16_FIRMWARE_SRAM (request phase)
 *   T13 FW_READY         -> T16_FIRMWARE_SRAM (ready phase)
 *   T14 IRQ              -> T08_IRQ_RESOURCE + T14_IRQ_REQUESTED + T17 unmask
 *   T15 INPUT            -> T13_INPUT_REGISTERED
 *   T16 FIRST_TOUCH      -> T17_INPUT_EVENTS
 *   T17 FIRST_COORD      -> T17_INPUT_EVENTS (sub-event, legacy has no
 *                           separate coordinate step)
 *   legacy-only: T00_CONFIG_COMPILED, T03_SPI_OWNERSHIP, T15_WORKQUEUE_SYSFS
 *
 * Status vocabulary: UNKNOWN (not observable / not attempted yet),
 * RUNNING (in progress or partially done, e.g. IRQ acquired but masked),
 * PASS, FAIL (errno in rc), SKIP (optional/not applicable by design).
 * Timestamps are monotonic boottime nanoseconds (ktime_get_boottime_ns in
 * the kernel; the host tests pass their own synthetic clock value).
 */
#ifndef NVT_TS_LADDER_H
#define NVT_TS_LADDER_H

#include "nvt_ts_protocol.h"

#define NVT_LADDER_MAGIC		0x4c414431U	/* "LAD1" */
#define NVT_LADDER_REASON_MAX		56U
#define NVT_RUNTIME_FRAME_MAX		NVT_PROTO_FRAME_LEN

enum nvt_ladder_step {
	NVT_LAD_T00_DT_NODE = 0,
	NVT_LAD_T01_SPI_CONTROLLER,
	NVT_LAD_T02_SPI_CHILD,
	NVT_LAD_T03_DRIVER_MATCH,
	NVT_LAD_T04_PROBE,
	NVT_LAD_T05_PINCTRL,
	NVT_LAD_T06_REGULATORS,
	NVT_LAD_T07_RESET,
	NVT_LAD_T08_SPI_TRANSFER,
	NVT_LAD_T09_TRIM_ID_READ,
	NVT_LAD_T10_CHIP_MATCH,
	NVT_LAD_T11_FW_SELECT,
	NVT_LAD_T12_FW_REQUEST,
	NVT_LAD_T13_FW_READY,
	NVT_LAD_T14_IRQ,
	NVT_LAD_T15_INPUT,
	NVT_LAD_T16_FIRST_TOUCH,
	NVT_LAD_T17_FIRST_COORD,
	NVT_LADDER_STEP_COUNT
};

enum nvt_ladder_status {
	NVT_LAD_UNKNOWN = 0,
	NVT_LAD_SKIP,
	NVT_LAD_RUNNING,
	NVT_LAD_PASS,
	NVT_LAD_FAIL
};

struct nvt_ladder_step_record {
	unsigned char status;
	int rc;
	unsigned long long timestamp_ns;
	unsigned long long first_ns;
	char reason[NVT_LADDER_REASON_MAX];
};

struct nvt_ladder {
	unsigned int magic;
	unsigned long long initialized_ns;
	struct nvt_ladder_step_record step[NVT_LADDER_STEP_COUNT];
};

/* Fixed-size bounded event counters and last-frame capture. */
struct nvt_touch_runtime {
	unsigned int transfers;
	unsigned int frames;
	unsigned int touches;
	unsigned int errors;
	unsigned int crc_errors;
	unsigned int short_reads;
	unsigned int timeouts;
	unsigned int last_frame_len;
	unsigned int last_points;
	unsigned int last_x;
	unsigned int last_y;
	unsigned char last_frame_valid;
	unsigned char last_decode_ok;
	unsigned char last_coord_valid;
	unsigned char reserved;
	unsigned char last_frame[NVT_RUNTIME_FRAME_MAX];
};

static inline const char *nvt_ladder_status_name(unsigned int status)
{
	switch (status) {
	case NVT_LAD_UNKNOWN: return "UNKNOWN";
	case NVT_LAD_SKIP: return "SKIP";
	case NVT_LAD_RUNNING: return "RUNNING";
	case NVT_LAD_PASS: return "PASS";
	case NVT_LAD_FAIL: return "FAIL";
	default: return "UNKNOWN";
	}
}

static inline const char *nvt_ladder_step_name(unsigned int step)
{
	switch (step) {
	case NVT_LAD_T00_DT_NODE: return "DT_NODE";
	case NVT_LAD_T01_SPI_CONTROLLER: return "SPI_CONTROLLER";
	case NVT_LAD_T02_SPI_CHILD: return "SPI_CHILD";
	case NVT_LAD_T03_DRIVER_MATCH: return "DRIVER_MATCH";
	case NVT_LAD_T04_PROBE: return "PROBE";
	case NVT_LAD_T05_PINCTRL: return "PINCTRL";
	case NVT_LAD_T06_REGULATORS: return "REGULATORS";
	case NVT_LAD_T07_RESET: return "RESET";
	case NVT_LAD_T08_SPI_TRANSFER: return "SPI_TRANSFER";
	case NVT_LAD_T09_TRIM_ID_READ: return "TRIM_ID_READ";
	case NVT_LAD_T10_CHIP_MATCH: return "CHIP_MATCH";
	case NVT_LAD_T11_FW_SELECT: return "FW_SELECT";
	case NVT_LAD_T12_FW_REQUEST: return "FW_REQUEST";
	case NVT_LAD_T13_FW_READY: return "FW_READY";
	case NVT_LAD_T14_IRQ: return "IRQ";
	case NVT_LAD_T15_INPUT: return "INPUT";
	case NVT_LAD_T16_FIRST_TOUCH: return "FIRST_TOUCH";
	case NVT_LAD_T17_FIRST_COORD: return "FIRST_COORD";
	default: return "INVALID";
	}
}

static inline int nvt_ladder_valid(const struct nvt_ladder *l)
{
	return l && l->magic == NVT_LADDER_MAGIC;
}

/* Every step starts explicitly UNKNOWN with reason "not observed". */
static inline void nvt_ladder_init(struct nvt_ladder *l,
				   unsigned long long now_ns)
{
	unsigned int i;
	unsigned char *p = (unsigned char *)l;

	if (!l)
		return;
	for (i = 0; i < sizeof(*l); i++)
		p[i] = 0;
	l->magic = NVT_LADDER_MAGIC;
	l->initialized_ns = now_ns;
	for (i = 0; i < NVT_LADDER_STEP_COUNT; i++) {
		l->step[i].status = (unsigned char)NVT_LAD_UNKNOWN;
		l->step[i].rc = 0;
		l->step[i].timestamp_ns = now_ns;
		l->step[i].first_ns = 0;
		nvt_copy_text(l->step[i].reason,
			      sizeof(l->step[i].reason), "not observed");
	}
}

/*
 * Record one observation for a step.  Invariants: PASS always carries
 * rc == 0; FAIL never carries rc == 0 (normalized to -EIO); RUNNING/UNKNOWN
 * carry rc == 0; SKIP keeps a negative reason errno when one is supplied
 * (e.g. -ENODEV for "gate closed, not attempted"), else 0.  first_ns is
 * the first time the step was observed
 * in any non-UNKNOWN state; timestamp_ns is the last observation.
 */
static inline int nvt_ladder_set(struct nvt_ladder *l, unsigned int step,
				 unsigned int status, int rc,
				 unsigned long long now_ns,
				 const char *reason)
{
	struct nvt_ladder_step_record *s;

	if (!nvt_ladder_valid(l) || step >= NVT_LADDER_STEP_COUNT ||
	    status > NVT_LAD_FAIL)
		return NVT_RC_EINVAL;
	if (status == NVT_LAD_FAIL) {
		if (rc == 0)
			rc = NVT_RC_EIO;
		if (rc > 0)
			rc = -rc;
	} else if (status != NVT_LAD_SKIP) {
		rc = 0;
	} else if (rc > 0) {
		rc = -rc;
	}
	s = &l->step[step];
	if (status != NVT_LAD_UNKNOWN && !s->first_ns)
		s->first_ns = now_ns;
	s->status = (unsigned char)status;
	s->rc = rc;
	s->timestamp_ns = now_ns;
	nvt_copy_text(s->reason, sizeof(s->reason),
		      reason ? reason : "unspecified");
	return 0;
}

/*
 * Classify one raw SPI message against the task ladder.
 *
 * One call == one spi_sync message, including each retry issued by
 * nvt_transport_xfer.  is_read is non-zero for messages that return data
 * (rx_buf != NULL).  A message with rc == 0 but actual != len is counted
 * as a short transfer (-EMSGSIZE), never as success.  T08 (SPI transfer
 * ok, first read) turns PASS on the first successful read and stays PASS
 * afterwards; a failed read before that turns it FAIL with the errno.
 * Transfer counters keep counting every message regardless of T08 state.
 */
static inline void nvt_record_xfer(struct nvt_ladder *l,
				   struct nvt_touch_runtime *rt,
				   unsigned char is_read, int rc,
				   unsigned int len, unsigned int actual,
				   unsigned long long now_ns)
{
	if (!rt)
		return;
	rt->transfers++;
	if (rc > 0)
		rc = NVT_RC_EIO;
	if (!rc && actual != len)
		rc = NVT_RC_EMSGSIZE;
	if (rc) {
		rt->errors++;
		if (rc == NVT_RC_ETIMEDOUT)
			rt->timeouts++;
		else if (rc == NVT_RC_EMSGSIZE && is_read)
			rt->short_reads++;
	}
	if (!nvt_ladder_valid(l) || !is_read)
		return;
	if (!rc) {
		if (l->step[NVT_LAD_T08_SPI_TRANSFER].status != NVT_LAD_PASS)
			nvt_ladder_set(l, NVT_LAD_T08_SPI_TRANSFER,
				       NVT_LAD_PASS, 0, now_ns,
				       "SPI read message completed full length");
		return;
	}
	if (l->step[NVT_LAD_T08_SPI_TRANSFER].status != NVT_LAD_PASS) {
		if (rc == NVT_RC_ETIMEDOUT)
			nvt_ladder_set(l, NVT_LAD_T08_SPI_TRANSFER,
				       NVT_LAD_FAIL, rc, now_ns,
				       "SPI read timeout (no retries exhausted yet)");
		else if (rc == NVT_RC_EMSGSIZE)
			nvt_ladder_set(l, NVT_LAD_T08_SPI_TRANSFER,
				       NVT_LAD_FAIL, rc, now_ns,
				       "SPI read short transfer");
		else
			nvt_ladder_set(l, NVT_LAD_T08_SPI_TRANSFER,
				       NVT_LAD_FAIL, rc, now_ns,
				       "SPI read message failed");
	}
}

/*
 * Record one interrupt point-frame read/decoded result.
 * - raw/len are the bytes actually received (bounded copy to
 *   last_frame, at most NVT_RUNTIME_FRAME_MAX bytes).
 * - decode_rc < 0: decode or input-sink emit rejected the frame ->
 *   errors++, T16 FAIL.  The driver only calls this after emit for a
 *   successfully decoded frame, so PASS is never latched ahead of evdev.
 * - decode_rc >= 0 and points == 0: empty/release-only frame -> frames++,
 *   T16 stays/returns RUNNING; no coordinate is claimed.
 * - decode_rc >= 0 and points > 0: frames++, touches++, last x/y updated;
 *   T16 PASS (first touch event) and T17 PASS (first valid coordinate).
 *   Once PASS, later empty frames do not downgrade T16/T17.
 * crc_errors is never touched here: the 66-byte vendor point frame parsed
 * by this driver carries no CRC field and no CRC check exists in the
 * point path (vendor uses CRC only for bootloader firmware download).
 */
static inline void nvt_record_frame(struct nvt_ladder *l,
				    struct nvt_touch_runtime *rt,
				    const unsigned char *raw, unsigned int len,
				    int decode_rc, unsigned int points,
				    unsigned int x, unsigned int y,
				    unsigned long long now_ns)
{
	unsigned int i, n;

	if (!rt)
		return;
	n = 0;
	if (raw) {
		n = len < NVT_RUNTIME_FRAME_MAX ? len : NVT_RUNTIME_FRAME_MAX;
		rt->last_frame_valid = 1;
	} else {
		rt->last_frame_valid = 0;
	}
	for (i = 0; i < NVT_RUNTIME_FRAME_MAX; i++)
		rt->last_frame[i] = i < n ? raw[i] : 0;
	rt->last_frame_len = n;
	if (decode_rc < 0) {
		rt->errors++;
		rt->last_decode_ok = 0;
		rt->last_points = 0;
		rt->last_coord_valid = 0;
		if (nvt_ladder_valid(l) &&
		    l->step[NVT_LAD_T16_FIRST_TOUCH].status != NVT_LAD_PASS)
			nvt_ladder_set(l, NVT_LAD_T16_FIRST_TOUCH,
				       NVT_LAD_FAIL,
				       decode_rc ? decode_rc : NVT_RC_EINVAL,
				       now_ns, "point frame decode/emit rejected");
		return;
	}
	rt->frames++;
	rt->last_decode_ok = 1;
	rt->last_points = points;
	if (!points) {
		rt->last_coord_valid = 0;
		if (nvt_ladder_valid(l) &&
		    l->step[NVT_LAD_T16_FIRST_TOUCH].status != NVT_LAD_PASS)
			nvt_ladder_set(l, NVT_LAD_T16_FIRST_TOUCH,
				       NVT_LAD_RUNNING, 0, now_ns,
				       "empty point frame; awaiting contact");
		if (nvt_ladder_valid(l) &&
		    l->step[NVT_LAD_T17_FIRST_COORD].status != NVT_LAD_PASS)
			nvt_ladder_set(l, NVT_LAD_T17_FIRST_COORD,
				       NVT_LAD_RUNNING, 0, now_ns,
				       "awaiting valid coordinate");
		return;
	}
	rt->touches++;
	rt->last_x = x;
	rt->last_y = y;
	rt->last_coord_valid = 1;
	if (nvt_ladder_valid(l) &&
	    l->step[NVT_LAD_T16_FIRST_TOUCH].status != NVT_LAD_PASS)
		nvt_ladder_set(l, NVT_LAD_T16_FIRST_TOUCH, NVT_LAD_PASS, 0,
			       now_ns, "touch point frame emitted to evdev");
	if (nvt_ladder_valid(l) &&
	    l->step[NVT_LAD_T17_FIRST_COORD].status != NVT_LAD_PASS)
		nvt_ladder_set(l, NVT_LAD_T17_FIRST_COORD, NVT_LAD_PASS, 0,
			       now_ns, "in-range coordinate decoded and reported");
}

#endif /* NVT_TS_LADDER_H */
