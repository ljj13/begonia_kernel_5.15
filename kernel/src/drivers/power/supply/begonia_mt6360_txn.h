/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * MT6360 PMU read transaction, shared by the driver and its host mock. No
 * kernel headers: the driver converts the messages to i2c_msg and the mock
 * consumes them without a bus. Only four whitelisted PMU status registers can
 * be read from the PMU slave address 0x34.
 *
 * Logical register numbers below use the in-tree mfd 16-bit namespace
 * <bank, address>. Bank 3 (MT6360_SLAVE_PMU) maps to slave 0x34, not a byte on
 * the wire. mt6360_regmap_read() in drivers/mfd/mt6360-core.c extracts the two
 * bytes, selects ddata->i2c[bank], then passes ONLY reg_addr to
 * i2c_smbus_read_i2c_block_data(). Vendor pmic/mt6360/pmu/mt6360_pmu_i2c.c
 * likewise uses i2c_smbus_(read_byte_data|read_i2c_block_data) with u8 address.
 * Consequently this helper sends a one-byte command phase (the low eight bits)
 * followed by a one-byte read, not a fabricated two-byte register address.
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
	unsigned char ra;
	struct begonia_mt6360_wire_msg m[2];
	int ret;

	if (!xfer || !val || addr != BEGONIA_MT6360_TXN_ADDR)
		return -BEGONIA_MT6360_TXN_EINVAL;
	/* Allow-list the four decoders; reject all writes and other slaves. */
	if (reg != 0x0300 && reg != 0x0327 && reg != 0x034a && reg != 0x03e7)
		return -BEGONIA_MT6360_TXN_EINVAL;
	/* PMU bank is selected by the slave address, so only the low byte is sent. */
	ra = (unsigned char)reg;
	m[0].addr = addr; m[0].flags = 0; m[0].len = 1; m[0].buf = &ra;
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
/*
 * Runtime adapter identity uses the controller's OF node, never its dynamic
 * bus number.  The node must be an MT6785 I2C5 DT spelling, its first reg
 * address must equal the I2C5 physical base, and the controller node (parent
 * of the I2C clients) must carry a nonzero phandle.  The phandle is the
 * controller node's own phandle; any phandle of a bus above it is reported
 * separately and is not used as identity.  Live DT: /i2c5@11016000 has
 * compatible="mediatek,i2c", reg=<0 0x11016000 ...>, phandle=<0x109>.
 */
#define BEGONIA_MT6360_I2C5_PHYS_BASE	0x11016000ULL
static inline int begonia_mt6360_adapter_dt_identity(const char *path,
		unsigned long long reg_base, unsigned int controller_phandle)
{
	return reg_base == BEGONIA_MT6360_I2C5_PHYS_BASE &&
	       controller_phandle != 0 && begonia_mt6360_path_is_i2c5(path);
}
#endif
