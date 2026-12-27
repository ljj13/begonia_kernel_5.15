/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_CCIF_H
#define BEGONIA_CCIF_H
/* MT6785 ccif_hif_platform.h: AP-side only. Never read ACK or SRAM. */
#define BCC_BUSY 0x04
#define BCC_RX 0x10
#define BCC_MASK 0xffffffU
struct bcc_pair {
	u32 busy, pending;
};

static int bcc_snapshot(void *ctx, u32 (*read_reg)(void *, unsigned int),
			struct bcc_pair *out)
{
	struct bcc_pair a, b;
	int i;

	for (i = 0; i < 3; i++) {
		a.busy = read_reg(ctx, BCC_BUSY);
		a.pending = read_reg(ctx, BCC_RX);
		b.busy = read_reg(ctx, BCC_BUSY);
		b.pending = read_reg(ctx, BCC_RX);
		if ((a.busy | a.pending | b.busy | b.pending) & ~BCC_MASK)
			return -EIO;
		if (a.busy == b.busy && a.pending == b.pending) {
			*out = a;
			return 0;
		}
	}
	return -EAGAIN;
}
#endif
