/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_GNSS_RX_H
#define BEGONIA_GNSS_RX_H
#define BGN_CHANNEL 2U /* Suzaku stp_exp.h GPS_TASK_INDX, not L5 */
struct bgn_rx {
	unsigned char data[512];
	unsigned int pos, len;
};

/* One nonblocking STP read and one FIFO insertion at most per call.
 * Retain any suffix until the GNSS reader makes space. */
static inline int bgn_pump(struct bgn_rx *rx, const struct begonia_gnss_link *link,
			   int (*push)(void *, const unsigned char *, unsigned int),
			   void *ctx)
{
	int n;

	if (rx->pos > rx->len || rx->len > sizeof(rx->data))
		return -EIO;
	if (rx->pos == rx->len) {
		n = link->recv(link->ctx, BGN_CHANNEL, rx->data, sizeof(rx->data));
		if (n <= 0)
			return n == -EAGAIN ? 0 : n;
		if ((unsigned int)n > sizeof(rx->data))
			return -EOVERFLOW;
		rx->pos = 0;
		rx->len = n;
	}
	n = push(ctx, rx->data + rx->pos, rx->len - rx->pos);
	if (n < 0)
		return n;
	if ((unsigned int)n > rx->len - rx->pos)
		return -EOVERFLOW;
	rx->pos += n;
	return n;
}
#endif
