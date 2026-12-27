/* SPDX-License-Identifier: GPL-2.0-only */
/* MTK sensorFIFO / data_unit_t layout from mkukuruza/mt6785-linux
 * 91d9e26ce3f7 drivers/iio/common/mtk_sensorhub. Offsets are in bytes.
 */
#ifndef BEGONIA_FIFO_H
#define BEGONIA_FIFO_H
#define BF_FRAME 44U
#define BF_HEADER 16U
#define BF_MAX (4096U * BF_FRAME)
struct bf_cursor { unsigned int rp, wp, size; };

static inline int bf_count(struct bf_cursor c, unsigned int room)
{
	if (c.size < 2 * BF_FRAME || c.size > BF_MAX || c.size > room ||
	    c.rp >= c.size || c.wp >= c.size || c.size % BF_FRAME ||
	    c.rp % BF_FRAME || c.wp % BF_FRAME)
		return -EINVAL;
	return ((c.wp + c.size - c.rp) % c.size) / BF_FRAME;
}

static inline unsigned int bf_prev(unsigned int pos, unsigned int size)
{
	return (pos ? pos : size) - BF_FRAME;
}

static inline int bf_sample(const unsigned char *frame, int handle,
			    unsigned int axis, unsigned long long now, int *out)
{
	unsigned long long ts;
	int val;

	if (handle != 0 && handle != 1 && handle != 3 && handle != 4 && handle != 7)
		return -EINVAL;
	if (axis >= (handle < 4 ? 3 : 1))
		return -EINVAL;
	if (frame[0] != handle || frame[1])
		return -ENOENT;
	ts = get_unaligned_le64(frame + 4);
	if (!ts || ts > now || now - ts > 1000000000ULL)
		return -ENODATA;
	val = (int)get_unaligned_le32(frame + 12 + 4 * axis);
	if (handle == 7) {
		if (val != 0 && val != 1)
			return -EBADMSG;
		val = !val;
	}
	if (handle == 4 && val < 0)
		return -EBADMSG;
	*out = val;
	return 0;
}
#endif
