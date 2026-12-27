/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Based on Dinolek's novatek-nvt-ts-spi.c (811c3c80dac3).
 * Copyright (c) 2025 Dinolek <git@dinolek.me>
 * The 5.15 board core keeps ownership of pinctrl, panel, SHA and IRQ.
 * All buffers below are separate kmalloc allocations, never stack DMA.
 */
#ifndef NVT_SPLIT_H
#define NVT_SPLIT_H
struct nvt_split {
	struct spi_device *spi;
	u8 *page, *cmd, *status, *payload;
};

/* One message, optional page with CS toggle, command, status and payload.
 * The controller is allowed to see a page-only write from the board core.
 * Never infer a page operation from 0xff: offset 0x7f writes alias it.
 */
static int nvt_split_sync(struct nvt_split *s, const u8 *tx, u8 *rx,
			  unsigned int len, unsigned int *actual, bool id_page)
{
	struct spi_transfer x[4] = {};
	struct spi_message msg;
	unsigned int i = 0, bytes, prefix = id_page ? 3 : 0;
	int ret;

	*actual = 0;
	if (!tx || len < (rx ? 3 : 2) || len > NVT_PROTO_MAX_TRANSFER + 1 ||
	    (!!(tx[0] & 0x80) == !!rx) ||
	    (id_page && (!rx || tx[0] != 0x4e || len != 8)))
		return -EINVAL;
	bytes = len - (rx ? 2 : 1);
	if (len + prefix > spi_max_message_size(s->spi) ||
	    max(bytes, prefix) > spi_max_transfer_size(s->spi))
		return -EMSGSIZE;
	spi_message_init(&msg);
	if (id_page) {
		s->page[0] = 0xff;
		s->page[1] = 0x1f600 >> 15;
		s->page[2] = (0x1f600 >> 7) & 0xff;
		x[i].tx_buf = s->page;
		x[i].len = 3;
		x[i].cs_change = 1;
		spi_message_add_tail(&x[i++], &msg);
	}
	*s->cmd = tx[0];
	x[i].tx_buf = s->cmd;
	x[i].len = 1;
	spi_message_add_tail(&x[i++], &msg);
	if (rx) {
		*s->status = 0;
		x[i].rx_buf = s->status;
		x[i].len = 1;
		spi_message_add_tail(&x[i++], &msg);
		x[i].rx_buf = s->payload;
	} else {
		memcpy(s->payload, tx + 1, bytes);
		x[i].tx_buf = s->payload;
	}
	x[i].len = bytes;
	spi_message_add_tail(&x[i], &msg);
	ret = spi_sync(s->spi, &msg);
	*actual = msg.actual_length;
	if (ret || msg.status)
		return ret ? ret : msg.status;
	if (*actual != len + prefix)
		return -EMSGSIZE;
	if (rx) {
		if (*s->status != 0xff)
			return -EIO;
		rx[1] = *s->status;
		memcpy(rx + 2, s->payload, bytes);
	}
	return 0;
}
#endif
