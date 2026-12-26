// SPDX-License-Identifier: GPL-2.0-only
#include <linux/begonia_gpu_idx.h>
#include <linux/errno.h>
#include <linux/export.h>
#include <linux/kernel.h>

/* MT6785 mtk_gpufreq_core.h SEG_GPU_DVFS_FREQ0..42, descending kHz.
 * MT6785T (stock 28) starts at raw index 15, not at the 900 MHz U bin.
 */
static const unsigned int opp_khz[] = {
	900000, 897000, 892000, 888000, 884000, 880000, 875000,
	871000, 867000, 862000, 858000, 854000, 850000, 835000,
	821000, 806000, 792000, 778000, 763000, 749000, 735000,
	720000, 706000, 691000, 677000, 663000, 648000, 634000,
	620000, 595000, 570000, 545000, 520000, 495000, 470000,
	445000, 420000, 395000, 370000, 345000, 320000, 295000,
	270000,
};

int begonia_gpu_opp_index(unsigned int khz, unsigned int opp_count,
			  unsigned int *idx)
{
	unsigned int first, i;

	if (!idx)
		return -EINVAL;
	switch (opp_count) {
	case 43: /* MT6785U */
	case 28: /* MT6785T */
	case 22: /* MT6785 */
	case 13: /* MT6783 */
		first = ARRAY_SIZE(opp_khz) - opp_count;
		break;
	default:
		return -EINVAL;
	}
	if (!khz)
		return -ENODATA;
	/* Half a 26 MHz / 2^14 / {4,8} PLL step is below 199 Hz.
	 * Nearest-kHz CCF conversion therefore needs no wider tolerance.
	 * Never clamp an out-of-bin observation to relative index zero.
	 */
	if (khz > opp_khz[first] || khz < opp_khz[ARRAY_SIZE(opp_khz) - 1])
		return -ERANGE;
	for (i = first; i < ARRAY_SIZE(opp_khz); i++) {
		if (khz == opp_khz[i]) {
			*idx = i - first;
			return 0;
		}
	}
	return -ENOENT;
}
EXPORT_SYMBOL_GPL(begonia_gpu_opp_index);
