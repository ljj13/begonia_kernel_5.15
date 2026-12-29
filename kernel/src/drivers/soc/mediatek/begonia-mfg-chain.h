/* SPDX-License-Identifier: GPL-2.0-only */
/* MT6785 leaf definitions from begonia-mfg-cores.h; parent offsets from
 * mkukuruza/mt6785-linux 046ff5931370 drivers/pmdomain/mediatek/mt6785-pm-domains.h.
 * Local indices 0..3 = cores, 4 = MFG, 5 = MFG_ASYNC. */
#ifndef BEGONIA_MFG_CHAIN_H
#define BEGONIA_MFG_CHAIN_H
#include "begonia-mfg-cores.h"
#define B57_GPU 4
#define B57_ASYNC 5
#define B57_CHILDREN (BIT(20) | BIT(22) | BIT(23) | BIT(13))
#define B57_SRAM (BIT(8) | BIT(9))
#define B57_ACK (BIT(12) | BIT(13))

struct b57_hw {
	struct regmap *spm, *infra;
	struct regulator *gpu, *sram;
	struct clk *clk;
	bool fault;
};

static int b57_bus(struct regmap *map, bool protect)
{
	static const struct {
		unsigned int set, clear, status, mask;
	} bp[] = {
		{ 0x2a8, 0x2ac, 0x258, BIT(19) | BIT(20) | BIT(21) },
		{ 0x2a0, 0x2a4, 0x228, BIT(21) | BIT(22) },
	};
	unsigned int i, j, val;
	int ret;

	for (i = 0; i < ARRAY_SIZE(bp); i++) {
		j = protect ? i : ARRAY_SIZE(bp) - 1 - i;
		ret = regmap_write(map, protect ? bp[j].set : bp[j].clear, bp[j].mask);
		if (ret)
			return ret;
		/* Both banks use BUS_PROT_WR_IGN: no clear acknowledgement. */
		if (!protect)
			continue;
		ret = regmap_read_poll_timeout(map, bp[j].status, val,
					       (val & bp[j].mask) == bp[j].mask,
					       10, 1000000);
		if (ret)
			return ret;
	}
	return 0;
}

static int b57_status(struct regmap *map, unsigned int id, bool on)
{
	unsigned int a, b, want = id == B57_GPU ? BIT(4) : 0;
	unsigned int mask = B56_PARENTS | B57_CHILDREN;
	int ret;

	ret = regmap_read(map, 0x160, &a);
	if (ret)
		return ret;
	ret = regmap_read(map, 0x164, &b);
	if (ret)
		return ret;
	if (on)
		want |= id == B57_GPU ? BIT(7) : BIT(4);
	return (a & mask) == want && (b & mask) == want ? 0 : -EAGAIN;
}

static int b57_check(struct regmap *map, unsigned int id, bool on)
{
	unsigned int v, off = BIT(1) | BIT(4);
	int ret = b57_status(map, id, on);

	if (ret)
		return ret;
	if (id == B57_GPU)
		off |= B57_SRAM | B57_ACK;
	ret = regmap_read(map, id == B57_GPU ? 0x32c : 0x328, &v);
	if (ret)
		return ret;
	return (v & (B56_ON | off)) == (on ? B56_ON : off) ? 0 : -EIO;
}

static int b57_parent(struct b57_hw *hw, unsigned int id, bool on)
{
	static const unsigned int up[] = { BIT(2), BIT(3), BIT(4), BIT(1), BIT(0), B57_SRAM };
	static const unsigned int down[] = { B57_SRAM, BIT(1), BIT(4), BIT(0), BIT(3), BIT(2) };
	unsigned int reg = id == B57_GPU ? 0x32c : 0x328;
	unsigned int goal = on ? B56_ON : BIT(1) | BIT(4) | B57_SRAM;
	unsigned int i, mask, v;
	int ret, status;

	if (!on && id == B57_GPU) {
		ret = b57_bus(hw->infra, true);
		if (ret)
			return ret;
	}
	for (i = 0; i < ARRAY_SIZE(up); i++) {
		mask = on ? up[i] : down[i];
		if (id == B57_ASYNC && mask == B57_SRAM)
			continue;
		ret = regmap_update_bits(hw->spm, reg, mask, goal & mask);
		if (ret)
			return ret;
		if (mask == B57_SRAM) {
			ret = regmap_read_poll_timeout(hw->spm, reg, v,
						       (v & B57_ACK) == (on ? 0 : B57_ACK),
						       10, 1000000);
			if (ret)
				return ret;
		}
		if ((on && i == 1) || (!on && i == 5)) {
			ret = read_poll_timeout(b57_status, status, status != -EAGAIN,
						10, 1000000, false, hw->spm, id, on);
			if (ret || status)
				return ret ? ret : status;
		}
	}
	ret = b57_check(hw->spm, id, on);
	if (ret || !on || id != B57_GPU)
		return ret;
	return b57_bus(hw->infra, false);
}

/* A known-safe selector pair is a handoff prerequisite. Do not replace
 * Panfrost voltage votes, or accept an unknown cold-start selector. */
static int b57_pair(struct b57_hw *hw)
{
	int gpu = regulator_get_voltage(hw->gpu), sram;

	if (gpu < 0)
		return gpu;
	sram = regulator_get_voltage(hw->sram);
	if (sram < 0)
		return sram;
	if (gpu < 612500 || gpu > 875000 || gpu % 6250 ||
	    sram != (gpu < 750000 ? 850000 : gpu + 100000))
		return -ERANGE;
	return 0;
}

static int b57_apply(struct b57_hw *hw, unsigned int id, bool on)
{
	struct regulator *rail;
	int ret;

	if (id > B57_ASYNC)
		return -EINVAL;
	if (id < B57_GPU)
		return b56_step(hw->spm, &b56_specs[id], on);
	ret = b57_check(hw->spm, id, !on);
	if (ret)
		return ret;
	rail = id == B57_GPU ? hw->sram : hw->gpu;
	if (on) {
		ret = b57_pair(hw);
		if (ret)
			return ret;
		ret = regulator_enable(rail);
		if (ret)
			return ret;
		if (id == B57_ASYNC) {
			ret = clk_prepare_enable(hw->clk);
			if (ret) {
				int undo = regulator_disable(rail);

				return undo ? undo : ret;
			}
		}
		ret = regulator_is_enabled(rail);
		if (ret <= 0)
			return ret ? ret : -EIO;
		ret = b57_pair(hw);
		if (ret)
			return ret;
	}
	/* Once a transition is uncertain keep upstream votes pinned. */
	ret = b57_parent(hw, id, on);
	if (ret || on)
		return ret;
	if (id == B57_ASYNC)
		clk_disable_unprepare(hw->clk);
	return regulator_disable(rail);
}

static int b57_transition(struct b57_hw *hw, unsigned int id, bool on)
{
	int ret;

	if (hw->fault)
		return -EIO;
	ret = b57_apply(hw, id, on);
	if (ret)
		hw->fault = true;
	return ret;
}
#endif
