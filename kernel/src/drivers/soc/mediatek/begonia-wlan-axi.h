/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_AXI_POOL_H
#define BEGONIA_AXI_POOL_H
/* Gen4m os/linux/hif/common/include/hif_pdma.h, non-CONNAC2X, 256 entries. */
#define BWA_META 0x200000U
#define BWA_DATA 0x100000U
#define BWA_NR 256U
#define BWA_EVENTS 16U
#define BWA_DESC 16U
#define BWA_TX 4U
#define BWA_RX0 (BWA_TX * BWA_NR * BWA_DESC)
#define BWA_RX1 (BWA_RX0 + BWA_NR * BWA_DESC)
#define BWA_CMD (BWA_RX1 + BWA_EVENTS * BWA_DESC)
#define BWA_CMD_LEN 4096U
#define BWA_EVT (BWA_CMD + BWA_NR * BWA_CMD_LEN)
#define BWA_EVT_LEN 3840U

struct bwa_block {
	void *cpu;
	u64 dma;
};

struct bwa_pool {
	struct bwa_block meta, data;
	u32 stride;
};

static int bwa_init(struct bwa_pool *p, u64 base, u32 size)
{
	u64 m = p->meta.dma, d = p->data.dma;
	unsigned int i, stride;
	__le32 *rx;

	if (!p->meta.cpu || !p->data.cpu || p->meta.cpu == p->data.cpu ||
	    !size || size > BWA_DATA / BWA_NR ||
	    BWA_EVT + BWA_EVENTS * BWA_EVT_LEN > BWA_META)
		return -EINVAL;
	if (base < 0x40000000ULL || base > 0xc0000000ULL - BWA_META - BWA_DATA ||
	    (base & 0xffffff) || m != base || d != base + BWA_META)
		return -ERANGE;
	stride = (size + 7) & ~7U;
	/* Two independently mapped CPU blocks, never index past either. */
	memset(p->meta.cpu, 0, BWA_META);
	memset(p->data.cpu, 0, BWA_DATA);
	rx = (__le32 *)((u8 *)p->meta.cpu + BWA_RX0);
	for (i = 0; i < BWA_NR; i++, rx += 4) {
		rx[0] = cpu_to_le32((u32)d + i * stride);
		rx[1] = cpu_to_le32(size << 16);
	}
	for (i = 0; i < BWA_EVENTS; i++, rx += 4) {
		rx[0] = cpu_to_le32((u32)m + BWA_EVT + i * BWA_EVT_LEN);
		rx[1] = cpu_to_le32(BWA_EVT_LEN << 16);
	}
	p->stride = stride;
	return 0;
}

/* Only valid for an idle pool. Never follow a pointer read from a ring.
 * Check all TX and RX words, including ownership and reserved fields.
 */
static int bwa_verify(const struct bwa_pool *p, u64 base, u32 size)
{
	const __le32 *desc = p->meta.cpu;
	unsigned int i;

	if (!desc || !p->data.cpu || p->data.cpu == p->meta.cpu ||
	    !size || size > BWA_DATA / BWA_NR ||
	    p->stride != ((size + 7) & ~7U) ||
	    base < 0x40000000ULL || base > 0xc0000000ULL - BWA_META - BWA_DATA ||
	    (base & 0xffffff) || p->meta.dma != base || p->data.dma != base + BWA_META)
		return -EINVAL;
	for (i = 0; i < BWA_RX0 / sizeof(*desc); i++, desc++)
		if (READ_ONCE(*desc))
			return -EIO;
	for (i = 0; i < BWA_NR + BWA_EVENTS; i++, desc += 4) {
		u64 addr;
		u32 len;

		if (i < BWA_NR) {
			addr = base + BWA_META + i * p->stride;
			len = size;
		} else {
			addr = base + BWA_EVT + (i - BWA_NR) * BWA_EVT_LEN;
			len = BWA_EVT_LEN;
		}
		if (le32_to_cpu(READ_ONCE(desc[0])) != addr ||
		    le32_to_cpu(READ_ONCE(desc[1])) != len << 16 ||
		    READ_ONCE(desc[2]) || READ_ONCE(desc[3]))
			return -EIO;
	}
	return 0;
}
#endif
