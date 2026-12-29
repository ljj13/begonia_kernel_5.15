// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

typedef uint8_t u8;
typedef uint32_t u32;
static u32 readl(const void *p) { u32 v; memcpy(&v, p, 4); return v; }
static uint64_t get_unaligned_le64(const void *p)
{
	return readl(p) | ((uint64_t)readl((const u8 *)p + 4) << 32);
}
#define get_unaligned_le32 readl
#include "begonia-fifo.h"

enum { CLK_INFRA_SYS_AUDIO, CLK_INFRA_AUDIO_26M, CLK_MUX_AUDIO,
       CLK_MUX_AUDIOINTBUS, CLK_AFE, CLK_CLK26M, CLK_TOP_MUX_AUDIO_H,
       CLK_TOP_APLL2_CK };
struct mt6785_afe_private { int clk[8]; };
struct mtk_base_afe { struct mt6785_afe_private *platform_priv; };
#define dev_err(...) ((void)0)
static int step, fail, depth;
static int fault(void) { return ++step == fail ? -ETIMEDOUT : 0; }
static int clk_prepare_enable(int id)
{
	int rc = fault();
	if (!rc) { assert(id == depth); depth++; }
	return rc;
}
static void clk_disable_unprepare(int id) { assert(id == --depth); }
static int clk_set_parent(int id, int parent)
{
	assert(parent == (id == CLK_TOP_MUX_AUDIO_H ? CLK_TOP_APLL2_CK : CLK_CLK26M));
	return fault();
}
#define __iomem
#define iio_priv(i) ((i)->priv)
static uint64_t now = 1000;
#define ktime_get_boottime_ns() now
#define sysfs_emit sprintf
#define rmb() ((void)0)
struct iio_dev { void *priv; };
struct iio_chan_spec { int type, address; };
enum { IIO_CHAN_INFO_RAW, IIO_CHAN_INFO_SCALE, IIO_ACCEL, IIO_MAGN,
       IIO_ANGL_VEL, IIO_VAL_INT, IIO_VAL_INT_PLUS_NANO };
static u8 ram[BF_HEADER + 3 * BF_FRAME];
static int change;
static void memcpy_fromio(void *dst, const void *src, size_t n)
{
	memcpy(dst, src, n);
	if (change == 1) ram[BF_HEADER + 12] ^= 1;
	if (change == 2) ram[4] = 2 * BF_FRAME;
	if (change == 3) ram[BF_HEADER + 20] ^= 1;
	if (change == 4) now++;
	change = 0;
}
#include "callbacks.h"

int main(void)
{
	struct mt6785_afe_private priv = { {0,1,2,3,4,5,6,7} };
	struct mtk_base_afe afe = { &priv };
	struct bf_dev s = { ram, 3 * BF_FRAME };
	struct iio_dev dev = { &s };
	struct iio_chan_spec ch = { 0, 7 << 2 };
	u8 *frame = ram + BF_HEADER;
	int out = -42;
#define raw() bf_read(&dev, &ch, &out, NULL, IIO_CHAN_INFO_RAW)
	for (fail = 1; fail <= 8; fail++) {
		step = 0;
		assert(mt6785_afe_enable_clock(&afe) == -ETIMEDOUT);
		assert(step == fail && !depth);
	}
	fail = step = 0;
	assert(!mt6785_afe_enable_clock(&afe) && depth == 5);
	mt6785_afe_disable_clock(&afe);
	assert(!depth);
	puts("AFE: 8 failure points + successful cycle PASS");
	ram[8] = s.room;
	ram[4] = BF_FRAME;
	frame[0] = 7;
	assert(raw() == -ENODATA);
	change = 1;
	assert(raw() == -EAGAIN);
	frame[4] = 100;
	frame[12] = 3;
	assert(raw() == -EBADMSG);
	change = 1;
	assert(raw() == -EAGAIN);
	frame[0] = 1;
	assert(raw() == -ENODATA);
	change = 2;
	assert(raw() == -EAGAIN && out == -42);
	frame[0] = 7;
	frame[12] = 0;
	assert(raw() == IIO_VAL_INT && out == 1);
	puts("IIO: stable and torn samples, moving miss, valid read PASS");
	ram[4] = BF_FRAME; /* reset the moving-miss fixture */
	char buf[128];
	int32_t v[] = { INT32_MIN, -1, INT32_MAX };
	memcpy(frame + 12, v, sizeof(v));
	for (int h = 0; h <= 3; h++) {
		if (h == 2) continue;
		frame[0] = h;
		for (int axis = 0; axis < 3; axis++) {
			ch.address = h * 4 + axis;
			assert(raw() == IIO_VAL_INT && out == v[axis]);
			assert(bf_vector(&dev, 0, &ch, buf) > 0);
			assert(!strcmp(buf, "-2147483648 -1 2147483647 100\n"));
		}
	}
	buf[0] = '!'; change = 3;
	assert(bf_vector(&dev, 0, &ch, buf) == -EAGAIN && buf[0] == '!');
	frame[20] ^= 1;
	now = 1000000100ULL; change = 4;
	assert(bf_vector(&dev, 0, &ch, buf) == -ENODATA && buf[0] == '!');
	now--;
	memcpy(frame + 2 * BF_FRAME, frame, BF_FRAME);
	ram[0] = 2 * BF_FRAME; ram[4] = 0;
	assert(bf_vector(&dev, 0, &ch, buf) > 0);
	assert(!strcmp(buf, "-2147483648 -1 2147483647 100\n"));
	puts("IIO: coherent XYZ, signed limits, torn Z, expiry during read and wrap PASS");
}
