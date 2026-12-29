/* SPDX-License-Identifier: GPL-2.0 */
/* Copyright 2019 Collabora ltd. */

#ifndef __PANFROST_DEVFREQ_H__
#define __PANFROST_DEVFREQ_H__

#include <linux/devfreq.h>
#include <linux/spinlock.h>
#include <linux/ktime.h>

struct devfreq;
struct thermal_cooling_device;

struct panfrost_device;
struct dev_pm_opp;
int panfrost_mt6785_set_opp(struct panfrost_device *pfdev,
			    struct dev_pm_opp *opp, bool handoff);

struct panfrost_devfreq {
#ifdef CONFIG_DRM_PANFROST_MT6785_LAB
	/* Immutable allowed triples after handoff; not a speed-bin selector. */
	unsigned int nr_rates;
	struct {
		unsigned long hz, rounded, uv;
	} rates[64];
#endif
	struct regulator *mali, *sram;
	int mali_request, sram_request;
	int rail_spread_uv;
	struct devfreq *devfreq;
	struct thermal_cooling_device *cooling;
	struct devfreq_simple_ondemand_data gov_data;
	bool opp_of_table_added;
	bool opp_frozen; /* devfreq->lock */

	ktime_t busy_time;
	ktime_t idle_time;
	ktime_t time_last_update;
	int busy_count;
	/*
	 * Protect busy_time, idle_time, time_last_update and busy_count
	 * because these can be updated concurrently between multiple jobs.
	 */
	spinlock_t lock;
};

int panfrost_devfreq_init(struct panfrost_device *pfdev);
void panfrost_devfreq_fini(struct panfrost_device *pfdev);

int panfrost_opp_freeze(struct panfrost_device *pfdev);
int panfrost_opp_restore(struct panfrost_device *pfdev);
int panfrost_opp_thaw(struct panfrost_device *pfdev);
void panfrost_devfreq_resume(struct panfrost_device *pfdev);
void panfrost_devfreq_suspend(struct panfrost_device *pfdev);

void panfrost_devfreq_record_busy(struct panfrost_devfreq *devfreq);
void panfrost_devfreq_record_idle(struct panfrost_devfreq *devfreq);

#endif /* __PANFROST_DEVFREQ_H__ */
