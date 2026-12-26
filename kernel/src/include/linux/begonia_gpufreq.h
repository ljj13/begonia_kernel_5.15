/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _LINUX_BEGONIA_GPUFREQ_H
#define _LINUX_BEGONIA_GPUFREQ_H

/* Sleepable. CCF configuration with software enable votes, not a meter. */
int begonia_mfg_voted_rate_khz(unsigned int *khz);

struct device;
/* Checks supplier references only, never grants permission to power on. */
int begonia_mfg_check_suppliers(struct device *dev);

#endif
