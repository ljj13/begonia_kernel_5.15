/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_BEGONIA_GPU_IDX_H
#define _LINUX_BEGONIA_GPU_IDX_H

/* Caller selects a known MT6785-family segment by table length. Only a
 * frequency match, not a detected fuse bin, policy decision or GED commit.
 * khz is rounded to nearest kHz. On failure *idx remains untouched.
 */
int begonia_gpu_opp_index(unsigned int khz, unsigned int opp_count,
			  unsigned int *idx);

#endif
