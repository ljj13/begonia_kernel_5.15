/* Host mock of the I2C wire beneath the production MT6360 transaction helper.
 * No adapter, /dev node, hardware access or bus scan is involved. */
#include <stdio.h>
#include <string.h>
#include <linux/errno.h>
#include "begonia_mt6360_txn.h"

struct mock_mt6360 {
	int calls, tx_bytes, rx_bytes, bad, fail_mode;
	unsigned char regs[0x400];
};
static int mock_xfer(void *priv, struct begonia_mt6360_wire_msg *m, int n)
{
	struct mock_mt6360 *s = priv;
	unsigned short reg;
	if (!s) return -BEGONIA_MT6360_TXN_EINVAL;
	s->calls++;
	if (s->fail_mode) return s->fail_mode;
	if (n != 2 || m[0].len != 1 || m[1].len != 1 || m[0].flags != 0 ||
	    m[1].flags != BEGONIA_MT6360_TXN_READ || m[0].addr != 0x34 || m[1].addr != 0x34 ||
	    !m[0].buf || !m[1].buf) { s->bad++; return -BEGONIA_MT6360_TXN_EINVAL; }
	reg = 0x300 | m[0].buf[0];
	if (reg >= sizeof(s->regs)) { s->bad++; return -BEGONIA_MT6360_TXN_EINVAL; }
	s->tx_bytes++;
	s->rx_bytes++;
	m[1].buf[0] = s->regs[reg];
	return 2;
}
static int pass, fail;
#define CHECK(c, name) do { if (c) pass++; else { fail++; printf("FAIL %s line %d\n", name, __LINE__); } } while (0)
int main(void)
{
	struct mock_mt6360 mock;
	unsigned char out = 0xff;
	int i;
	const unsigned short allowed[] = { 0x0300, 0x0327, 0x034a, 0x03e7 };
	memset(&mock, 0, sizeof(mock));
	for (i = 0; i < 0x400; i++) mock.regs[i] = (unsigned char)(i * 7 + 3);
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x34, 0x0300, &out) == 0 && out == mock.regs[0x300], "chip ID reads 0x0300, 2 messages");
	CHECK(mock.calls == 1 && mock.tx_bytes == 1 && mock.rx_bytes == 1 && mock.bad == 0, "one transfer, one index byte, one read byte");
	out = 0;
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x34, 0x0327, &out) == 0 && out == mock.regs[0x327], "VBUS present/status reads 0x0327");
	out = 0;
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x34, 0x034a, &out) == 0 && out == mock.regs[0x34a], "0x034a decoder stays allowlisted");
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x34, 0x03e7, &out) == 0 && out == mock.regs[0x3e7], "0x03e7 decoder stays allowlisted");
	mock.calls = 0; mock.tx_bytes = 0; mock.rx_bytes = 0;
	for (i = 0; i < (int)(sizeof(allowed) / sizeof(allowed[0])); i++)
		CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x34, allowed[i], &out) == 0 && mock.calls == i + 1, "allowlist produces exactly one transfer per read");
	mock.calls = 0;
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x1a, 0x0300, &out) == -EINVAL && mock.calls == 0, "PMIC slave 0x1a rejected without callback");
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x64, 0x0300, &out) == -EINVAL && mock.calls == 0, "LDO slave 0x64 rejected without callback");
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x4e, 0x0300, &out) == -EINVAL && mock.calls == 0, "USB type-C slave 0x4e rejected without callback");
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x00, 0x0300, &out) == -EINVAL && mock.calls == 0, "broadcast rejected without callback");
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x35, 0x0300, &out) == -EINVAL && mock.calls == 0, "adjacent address rejected without callback");
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x34, 0x0301, &out) == -EINVAL && mock.calls == 0, "non-allowlisted register rejected without transfer");
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x34, 0x0000, &out) == -EINVAL && mock.calls == 0, "register 0x0000 rejected even on right slave");
	/* MT6360 register frames are not a scan: only the 4 allowlisted offsets ever reached the callback. */
	CHECK(mock.tx_bytes == 4 && mock.rx_bytes == 4 && mock.bad == 0, "all callbacks only for four allowed reads, not a scan");
	out = 0xaa;
	mock.fail_mode = -121;
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x34, 0x0300, &out) == -121 && out == 0xaa, "remote I/O error propagated, output untouched");
	mock.fail_mode = 1;
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x34, 0x0300, &out) == -BEGONIA_MT6360_TXN_EIO && out == 0xaa, "short transfer is an error, never partial byte");
	mock.fail_mode = 0;
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x34, 0x0300, NULL) == -EINVAL, "NULL output rejected");
	CHECK(begonia_mt6360_read_reg_txn(&mock, NULL, 0x34, 0x0300, &out) == -EINVAL, "NULL transport rejected");
	CHECK(begonia_mt6360_read_reg_txn(NULL, mock_xfer, 0x34, 0x0300, &out) == -EINVAL, "NULL mock context rejected by mock transport");
	/* Deterministic register-dependent bytes exercise upper/lower address distinction. */
	mock.regs[0x0300] = 0x36; mock.regs[0x0327] = 0x81;
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x34, 0x0300, &out) == 0 && out == 0x36, "mock chip-ID byte 0x36");
	CHECK(begonia_mt6360_read_reg_txn(&mock, mock_xfer, 0x34, 0x0327, &out) == 0 && out == 0x81, "mock VBUS register byte 0x81");
	CHECK(begonia_mt6360_adapter_dt_identity("/soc/i2c@11016000", 0x11016000, 0x109) == 1, "live OF i2c@11016000 identity accepted");
	CHECK(begonia_mt6360_adapter_dt_identity("/i2c5@11016000", 0x11016000, 0x109) == 1, "vendor OF i2c5@11016000 identity accepted");
	CHECK(begonia_mt6360_adapter_dt_identity("/i2c5", 0x11016000, 0x109) == 1, "alias-resolved i2c5 node accepted");
	CHECK(begonia_mt6360_adapter_dt_identity("i2c5@11016000", 0x11016000, 0x109) == 1, "rootless relative OF full name accepted");
	CHECK(begonia_mt6360_adapter_dt_identity("/soc/i2c@11016000", 0x11016000, 0) == 0, "missing phandle cannot borrow i2c5 OF node");
	CHECK(begonia_mt6360_adapter_dt_identity("/i2c5@11016000", 0x11005000, 0x109) == 0, "wrong base cannot borrow i2c5 OF node");
	CHECK(begonia_mt6360_adapter_dt_identity(NULL, 0x11016000, 0x109) == 0, "without OF node unverified");
	CHECK(begonia_mt6360_adapter_dt_identity("/soc/i2c@1101c000", 0x11016000, 0x109) == 0, "different controller same base rejected");
	CHECK(begonia_mt6360_adapter_dt_identity("/soc/not-i2c5@11016000", 0x11016000, 0x109) == 0, "basename suffix does not fool gate");
	CHECK(begonia_mt6360_adapter_dt_identity("/soc/i2c5@11016000-extra", 0x11016000, 0x109) == 0, "basename prefix plus junk rejected");
	CHECK(begonia_mt6360_adapter_dt_identity("/soc/i2c5@11016000/gpio", 0x11016000, 0x109) == 0, "child OF node rejected");
	printf("mt6360_txn mock tests: pass=%d fail=%d\n", pass, fail);
	return fail ? 1 : 0;
}
