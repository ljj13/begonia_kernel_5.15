/* SPDX-License-Identifier: GPL-2.0-only */
#include "mock_nvt_spi.h"

#include <string.h>

void mock_nvt_init(struct mock_nvt_spi *mock, enum mock_nvt_mode mode)
{
	static const unsigned char supported[6] = {
		0x0b, 0xff, 0xff, 0x72, 0x66, 0x03
	};
	static const unsigned char invalid[6] = {
		0x12, 0x34, 0x56, 0x78, 0x9a, 0xbc
	};

	memset(mock, 0, sizeof(*mock));
	mock->mode = mode;
	if (mode == MOCK_ID_DELAYED)
		mock->delayed_remaining = 2;
	if (mode == MOCK_ID_ALL_FF) {
		memset(mock->response, 0xff, sizeof(mock->response));
	} else if (mode == MOCK_ID_ALL_00) {
		memset(mock->response, 0x00, sizeof(mock->response));
	} else if (mode == MOCK_ID_INVALID) {
		memcpy(mock->response, invalid, sizeof(invalid));
	} else {
		memcpy(mock->response, supported, sizeof(supported));
	}
}

/*
 * A small, executable NVT wire peer: accept page writes (0xff command),
 * remember the page, and answer the 0x4e trim-ID read only on page 0x1f600.
 * Other writes (including the reset marker emitted by the provider) are
 * accepted so they still exercise the real framing/retry logic.
 */
int mock_nvt_transfer(void *ctx, const unsigned char *tx,
		      unsigned char *rx, unsigned int len,
		      unsigned int *actual_len)
{
	struct mock_nvt_spi *m = ctx;
	unsigned int i;

	m->transfers++;
	*actual_len = 0;
	if (!tx || !len)
		return NVT_RC_EINVAL;
	if (len > NVT_PROTO_MAX_TRANSFER + 1)
		return NVT_RC_EINVAL;
	if (tx[0] == 0xff && len == 3) {
		m->page_hi = tx[1];
		m->page_lo = tx[2];
		*actual_len = len;
		m->bytes_moved += len;
		return 0;
	}
	if (tx[0] == 0x4e && len == 8 && !(tx[0] & 0x80)) {
		m->read_attempts++;
		if (m->mode == MOCK_ID_DELAYED && m->delayed_remaining) {
			m->delayed_remaining--;
			m->delayed_returns++;
			return -EAGAIN;
		}
		if (m->mode == MOCK_ID_TIMEOUT) {
			m->timeout_returns++;
			return NVT_RC_ETIMEDOUT;
		}
		if (m->mode == MOCK_ID_SHORT) {
			*actual_len = len - 2;
			m->short_returns++;
			m->bytes_moved += *actual_len;
			return 0;
		}
		if ((unsigned int)((m->page_hi << 15) | (m->page_lo << 7)) !=
		    0x1f600U)
			return NVT_RC_EIO;
		if (!rx)
			return NVT_RC_EIO;
		memset(rx, 0, len);
		for (i = 0; i < NVT_PROTO_ID_BYTES; i++)
			rx[2 + i] = m->response[i];
		*actual_len = len;
		m->bytes_moved += len;
		return 0;
	}
	if (tx[0] & 0x80) {
		*actual_len = len;
		m->bytes_moved += len;
		return 0;
	}
	return NVT_RC_EIO;
}

static int mock_provider_reset(void *ctx)
{
	struct mock_id_provider *p = ctx;
	unsigned char frame[3] = { 0x7f, 0x00, 0x69 };
	int ret;

	if (p->mock->mode == MOCK_ID_RESET_FAIL) {
		p->mock->reset_failures++;
		p->reset_calls++;
		return -EIO;
	}
	/* Exercise the shared wire writer, then arm the next ID read. */
	ret = nvt_wire_write(p->wire, frame, sizeof(frame));
	if (ret)
		return ret;
	p->mock->reset_commands++;
	p->reset_calls++;
	p->reset_armed = 1;
	return 0;
}

static int mock_provider_read(void *ctx, unsigned char id[6])
{
	struct mock_id_provider *p = ctx;

	if (!p->reset_armed)
		p->read_without_reset++;
	else
		p->reset_seen_in_read++;
	p->reset_armed = 0;
	return nvt_wire_read_chip_id(p->wire, id);
}

static void mock_provider_observe(void *ctx, const struct nvt_id_outcome *out)
{
	struct mock_id_provider *p = ctx;

	(void)out;
	p->observed++;
}

void mock_id_provider_init(struct mock_id_provider *p, struct mock_nvt_spi *mock,
			   struct nvt_wire *wire)
{
	memset(p, 0, sizeof(*p));
	p->mock = mock;
	p->wire = wire;
}

int mock_run_id_check(struct mock_id_provider *p, unsigned int max_attempts,
		      struct nvt_id_outcome *outcome)
{
	const struct nvt_id_provider callbacks = {
		.ctx = p,
		.reset = mock_provider_reset,
		.read = mock_provider_read,
		.observe = mock_provider_observe
	};
	return nvt_run_id_check(&callbacks, max_attempts, outcome);
}

int mock_nvt_firmware_request(int gate_rc, const char *name,
			      struct mock_nvt_fw_inventory *inventory)
{
	unsigned int i;

	if (!inventory || !name || !*name)
		return -EINVAL;
	if (gate_rc)
		return gate_rc;
	inventory->requests++;
	for (i = 0; i < inventory->count; i++) {
		inventory->lookups++;
		if (!strcmp(inventory->names[i], name))
			return 0;
	}
	return -ENOENT;
}
