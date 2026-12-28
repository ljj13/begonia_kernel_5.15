/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Based on Dinolek's novatek-nvt-ts-spi.c (811c3c80dac3).
 * Copyright (c) 2025 Dinolek <git@dinolek.me>
 * The 5.15 board core keeps ownership of pinctrl, panel, SHA and IRQ.
 * All buffers below are separate kmalloc allocations, never stack DMA.
 */
#ifndef NVT_SPLIT_H
#define NVT_SPLIT_H
struct nvt_split {
#if defined(CONFIG_BEGONIA_E6_TRACE) || defined(CONFIG_BEGONIA_NVT_PAD_AUDIT)
	bool id_complete;
#endif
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

#if defined(CONFIG_BEGONIA_E6_TRACE) || defined(CONFIG_BEGONIA_NVT_PAD_AUDIT)
	s->id_complete = false;
#endif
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
#if defined(CONFIG_BEGONIA_E6_TRACE) || defined(CONFIG_BEGONIA_NVT_PAD_AUDIT)
	s->id_complete = id_page;
#endif
	if (rx) {
		if (*s->status != 0xff)
			return -EIO;
		rx[1] = *s->status;
		memcpy(rx + 2, s->payload, bytes);
	}
	return 0;
}

/* Two page bytes and seven offset bits. The vendor size field excludes
 * the final byte. Check every partition before any bootloader reset.
 */
static int nvt_split_region(unsigned int addr, unsigned int last)
{
	return addr > 0x7fffff || last > 0x7fffff - addr ? -ERANGE : 0;
}

static unsigned int nvt_split_limit(struct nvt_split *s)
{
	size_t msg = spi_max_message_size(s->spi);
	size_t cap = spi_max_transfer_size(s->spi);

	if (msg <= 4 || cap < 3)
		return 0;
	if (cap > msg - 4)
		cap = msg - 4;
	return cap > NVT_PROTO_MAX_TRANSFER ? NVT_PROTO_MAX_TRANSFER : cap;
}

/* Dinolek FORCE_PAGE: keep the page and payload in one bus transaction,
 * even at address zero. A short write aborts the entire download attempt;
 * never continue a partial transfer at an inferred chip cursor.
 */
static int nvt_split_sram(struct nvt_split *s, unsigned int addr,
			  const u8 *src, unsigned int len, unsigned int *actual)
{
	struct spi_transfer x[3] = {};
	struct spi_message msg;
	int ret;

	*actual = 0;
	if (!src || !len)
		return -EINVAL;
	if (nvt_split_region(addr, len - 1))
		return -ERANGE;
	if (len > nvt_split_limit(s))
		return -EMSGSIZE;
	s->page[0] = 0xff;
	s->page[1] = addr >> 15;
	s->page[2] = (addr >> 7) & 0xff;
	*s->cmd = 0x80 | (addr & 0x7f);
	memcpy(s->payload, src, len);
	x[0].tx_buf = s->page;
	x[0].len = 3;
	x[0].cs_change = 1;
	x[1].tx_buf = s->cmd;
	x[1].len = 1;
	x[2].tx_buf = s->payload;
	x[2].len = len;
	spi_message_init(&msg);
	spi_message_add_tail(&x[0], &msg);
	spi_message_add_tail(&x[1], &msg);
	spi_message_add_tail(&x[2], &msg);
	ret = spi_sync(s->spi, &msg);
	*actual = msg.actual_length;
	if (ret || msg.status)
		return ret ? ret : msg.status;
	return *actual == len + 4 ? 0 : -EMSGSIZE;
}
#endif
