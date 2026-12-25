/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MOCK_NVT_SPI_H
#define MOCK_NVT_SPI_H

#include <stddef.h>
#include "../../sources/gki/common/drivers/input/touchscreen/novatek/nvt_ts_protocol.h"

enum mock_nvt_mode {
	MOCK_ID_NORMAL = 0,
	MOCK_ID_ALL_FF,
	MOCK_ID_ALL_00,
	MOCK_ID_TIMEOUT,
	MOCK_ID_SHORT,
	MOCK_ID_INVALID
};

struct mock_nvt_spi {
	enum mock_nvt_mode mode;
	unsigned char response[NVT_PROTO_ID_BYTES];
	unsigned char page_hi;
	unsigned char page_lo;
	unsigned int transfers;
	unsigned int read_attempts;
	unsigned int reset_commands;
	unsigned int short_returns;
	unsigned int timeout_returns;
	unsigned int bytes_moved;
};

void mock_nvt_init(struct mock_nvt_spi *mock, enum mock_nvt_mode mode);
int mock_nvt_transfer(void *ctx, const unsigned char *tx,
		      unsigned char *rx, unsigned int len,
		      unsigned int *actual_len);

struct mock_id_provider {
	struct mock_nvt_spi *mock;
	struct nvt_wire *wire;
	unsigned int observed;
	unsigned int reset_calls;
	unsigned int reset_seen_in_read;
	unsigned int read_without_reset;
	unsigned char reset_armed;
};

void mock_id_provider_init(struct mock_id_provider *p, struct mock_nvt_spi *mock,
			   struct nvt_wire *wire);
int mock_run_id_check(struct mock_id_provider *p, unsigned int max_attempts,
		      struct nvt_id_outcome *outcome);

#endif
