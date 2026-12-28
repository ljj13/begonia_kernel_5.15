/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _BEGONIA_SPI5_PAD_H
#define _BEGONIA_SPI5_PAD_H

/* Indexed by IRQ, reset, MOSI, CS, MISO, SCK. DIR/DO are GPIO fields,
 * not proof of wire levels on peripheral functions. */
struct begonia_pad {
	int mode, dir, dout, ies;
};

static inline int begonia_spi5_ready(const struct begonia_pad *p)
{
	int i;

	for (i = 0; i < 6; i++)
		if (p[i].mode != (i < 2 ? 0 : 5))
			return -EINVAL;
	if (p[0].dir != 0 || p[1].dir != 1 || p[1].dout != 1 || p[4].ies != 1)
		return -EIO;
	return 0;
}

int begonia_spi5_pads(int irq_gpio, int reset_gpio, unsigned int attempt);
#endif
