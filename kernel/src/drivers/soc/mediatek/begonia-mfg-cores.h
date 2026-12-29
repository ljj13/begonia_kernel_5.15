/* SPDX-License-Identifier: GPL-2.0-only */
/* Core-only subset of mkukuruza/mt6785-linux 046ff5931370e1888fd36d3ae5af6d86246834af
 * drivers/pmdomain/mediatek/mt6785-pm-domains.h; sequence from 5.15
 * drivers/soc/mediatek/mtk-pm-domains.c. Local indices, not SoC IDs.
 */
#ifndef BEGONIA_MFG_CORES_H
#define BEGONIA_MFG_CORES_H
struct b56_spec { unsigned int reg, mask; };
static const struct b56_spec b56_specs[] = {
	{ 0x330, BIT(20) }, { 0x334, BIT(22) },
	{ 0x338, BIT(23) }, { 0x350, BIT(13) },
};
#define B56_PARENTS (BIT(4) | BIT(7))
#define B56_SRAM BIT(8)
#define B56_ACK BIT(12)
#define B56_ON (BIT(0) | BIT(2) | BIT(3))
#define B56_OFF (BIT(1) | BIT(4) | B56_SRAM | B56_ACK)

static int b56_status(struct regmap *map, const struct b56_spec *s, bool on)
{
	unsigned int a, b;
	int ret;

	ret = regmap_read(map, 0x160, &a);
	if (ret)
		return ret;
	ret = regmap_read(map, 0x164, &b);
	if (ret)
		return ret;
	if ((a & b & B56_PARENTS) != B56_PARENTS)
		return -ENOLINK;
	if ((a ^ b) & s->mask || !!(a & s->mask) != on)
		return -EAGAIN;
	return 0;
}

static int b56_check(struct regmap *map, const struct b56_spec *s, bool on)
{
	unsigned int v;
	int ret = b56_status(map, s, on);

	if (ret)
		return ret;
	ret = regmap_read(map, s->reg, &v);
	if (ret)
		return ret;
	return (v & (B56_ON | B56_OFF)) == (on ? B56_ON : B56_OFF) ? 0 : -EIO;
}

static int b56_step(struct regmap *map, const struct b56_spec *s, bool on)
{
	static const unsigned int up[] = { BIT(2), BIT(3), BIT(4), BIT(1), BIT(0), B56_SRAM };
	static const unsigned int down[] = { B56_SRAM, BIT(1), BIT(4), BIT(0), BIT(3), BIT(2) };
	unsigned int i, mask, v, target = on ? B56_ON : B56_OFF;
	int ret, ack;

	ret = b56_check(map, s, !on);
	if (ret)
		return ret;
	for (i = 0; i < ARRAY_SIZE(up); i++) {
		mask = on ? up[i] : down[i];
		ret = regmap_update_bits(map, s->reg, mask, target & mask);
		if (ret)
			return ret;
		if (mask == B56_SRAM) {
			ret = regmap_read_poll_timeout(map, s->reg, v,
						       (v & B56_ACK) == (target & B56_ACK),
						       10, 1000000);
			if (ret)
				return ret;
		}
		if ((on && i == 1) || (!on && i == 5)) {
			ret = read_poll_timeout(b56_status, ack, ack != -EAGAIN,
						10, 1000000, false, map, s, on);
			if (ret || ack)
				return ret ? ret : ack;
		}
	}
	return b56_check(map, s, on);
}
#endif
