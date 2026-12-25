/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * The complete MT6360 PMU read transaction, shared by the driver and its host
 * mock. No kernel headers: the driver converts these two messages to i2c_msg
 * and the mock consumes them without a bus. Only four whitelisted PMU status
 * registers can be read from the PMU slave address 0x34.
 */
#ifndef _BEGONIA_MT6360_TXN_H
#define _BEGONIA_MT6360_TXN_H
#define BEGONIA_MT6360_TXN_ADDR		0x34
#define BEGONIA_MT6360_TXN_READ		0x0001
#define BEGONIA_MT6360_TXN_EIO		5
#define BEGONIA_MT6360_TXN_EINVAL	22
struct begonia_mt6360_wire_msg {
	unsigned short addr;
	unsigned short flags;
	unsigned short len;
	unsigned char *buf;
};
typedef int (*begonia_mt6360_xfer_fn)(void *ctx,
				      struct begonia_mt6360_wire_msg *msgs, int count);

static inline int begonia_mt6360_read_reg_txn(void *ctx,
					      begonia_mt6360_xfer_fn xfer,
					      unsigned short addr,
					      unsigned short reg,
					      unsigned char *val)
{
	unsigned char ra[2];
	struct begonia_mt6360_wire_msg m[2];
	int ret;

	if (!xfer || !val || addr != BEGONIA_MT6360_TXN_ADDR)
		return -BEGONIA_MT6360_TXN_EINVAL;
	/* Allow-list the four decoders; reject all writes and other slaves. */
	if (reg != 0x0300 && reg != 0x0327 && reg != 0x034a && reg != 0x03e7)
		return -BEGONIA_MT6360_TXN_EINVAL;
	ra[0] = (unsigned char)(reg >> 8); /* registers are big-endian on the wire */
	ra[1] = (unsigned char)reg;
	m[0].addr = addr; m[0].flags = 0; m[0].len = 2; m[0].buf = ra;
	m[1].addr = addr; m[1].flags = BEGONIA_MT6360_TXN_READ; m[1].len = 1; m[1].buf = val;
	ret = xfer(ctx, m, 2);
	if (ret == 2)
		return 0;
	return ret < 0 ? ret : -BEGONIA_MT6360_TXN_EIO;
}
/* Pure adapter-identity predicate shared with host tests.  Bus number alone
 * is insufficient; an in-tree OF node must name the MT6785 I2C5 controller. */
static inline int begonia_mt6360_path_is_i2c5(const char *path)
{
	static const char * const names[] = { "i2c5@11016000", "i2c5", "i2c@11016000" };
	const char *base = path;
	int i, j;
	if (!path) return 0;
	for (i = 0; path[i]; i++) if (path[i] == '/') base = path + i + 1;
	for (i = 0; i < 3; i++) {
		for (j = 0; names[i][j] && base[j] == names[i][j]; j++) {}
		if (!names[i][j] && !base[j]) return 1;
	}
	return 0;
}
static inline int begonia_mt6360_adapter_identity_nr(int nr, const char *of_node_path)
{
	return nr == 5 && of_node_path && begonia_mt6360_path_is_i2c5(of_node_path);
}
#endif
