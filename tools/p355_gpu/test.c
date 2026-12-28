// SPDX-License-Identifier: GPL-2.0-only
/* Compile with run.py: actual Panfrost profile, init and fini, fake providers. */
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
#define DEVFREQ_TIMER_DELAYED 0
#define DEVFREQ_GOV_SIMPLE_ONDEMAND 0
#define EPROBE_DEFER 517
#define GFP_KERNEL 0
#define IS_ERR(x) ((long)(x) < 0)
#define PTR_ERR(x) ((long)(x))
#define DRM_DEV_INFO(...) ((void)0)
#define DRM_DEV_ERROR(...) ((void)0)
#define dev_err_probe(dev, err, ...) (err)
#define spin_lock_init(x) ((void)0)
#define panfrost_devfreq_reset(x) ((void)0)
#define panfrost_devfreq_get_dev_status NULL
#define panfrost_devfreq_target NULL
#define devm_pm_opp_set_regulators(...) 0
#define dev_pm_opp_get_suspend_opp_freq(dev) 0
#define clk_get_rate(clk) 0
#define dev_pm_opp_set_opp(...) 0
struct regulator { int output; } gpu = {1}, sram = {2};
struct devfreq_dev_profile {
	int timer, polling_ms, max_state;
	void *target, *get_dev_status;
	unsigned long initial_freq, *freq_table;
};
struct devfreq { struct devfreq_dev_profile *profile; };
struct thermal_cooling_device { int dummy; } cooling;
struct dev_pm_opp { int dummy; } opp;
struct device {
	struct devfreq_dev_profile profile;
	struct devfreq df;
	unsigned long table[3];
	int count, active;
};
struct platform_device { struct device dev; };
struct panfrost_devfreq {
	struct regulator *sram, *mali;
	struct devfreq *devfreq;
	struct thermal_cooling_device *cooling;
	bool opp_of_table_added;
	struct { int upthreshold, downdifferential; } gov_data;
};
struct panfrost_device;
struct compatible {
	int (*set_opp)(struct panfrost_device *, struct dev_pm_opp *, bool);
	int num_supplies;
};
struct panfrost_device {
	struct device *dev;
	struct platform_device *pdev;
	struct compatible *comp;
	struct panfrost_devfreq pfdevfreq;
};
static int tables, votes, refs, fail_alloc, fail_cooling, defer;
static struct regulator *devm_regulator_get_optional(struct device *d, const char *name)
{
	assert(d);
	if (!strcmp(name, "sram")) return &sram;
	return defer ? (void *)-EPROBE_DEFER : &gpu;
}
static bool regulator_is_equal(struct regulator *a, struct regulator *b)
{
	assert(a != b);
	return a->output == b->output;
}
static int devm_pm_opp_of_add_table(struct device *d) { assert(d); tables++; return 0; }
static void *devm_kmemdup(struct device *d, const void *p, size_t n, int flags)
{
	assert(!flags && n == sizeof(d->profile));
	return fail_alloc ? NULL : memcpy(&d->profile, p, n);
}
static struct dev_pm_opp *devfreq_recommended_opp(struct device *d, unsigned long *f, int flags)
{
	assert(!*f && !flags); *f = d->table[0]; refs++; return &opp;
}
static void dev_pm_opp_put(struct dev_pm_opp *o) { assert(o == &opp && refs == 1); refs--; }
static int set_opp(struct panfrost_device *p, struct dev_pm_opp *o, bool handoff)
{
	assert(p && o == &opp && handoff); votes++; return 0;
}
static struct devfreq *devm_devfreq_add_device(struct device *d, struct devfreq_dev_profile *p,
					     int gov, void *data)
{
	assert(!gov && data && !d->active && p->initial_freq == d->table[0]);
	/* GKI 5.15 drivers/devfreq/devfreq.c:190-208,850. */
	if (!p->max_state && !p->freq_table) {
		p->max_state = d->count;
		p->freq_table = d->table;
	}
	assert(p->freq_table == d->table && p->max_state == d->count);
	d->active = 1; d->df.profile = p; return &d->df;
}
static void devm_devfreq_remove_device(struct device *d, struct devfreq *df)
{
	assert(d->active && df == &d->df); d->active = 0;
}
static struct thermal_cooling_device *devfreq_cooling_em_register(struct devfreq *df, void *em)
{
	assert(df && !em); return fail_cooling ? (void *)-EIO : &cooling;
}
static void devfreq_cooling_unregister(struct thermal_cooling_device *c) { assert(c == &cooling); }
#include "probe.inc"
static struct panfrost_device make(struct platform_device *pdev)
{
	static struct compatible comp = { .set_opp = set_opp };
	return (struct panfrost_device){ .pdev = pdev, .dev = &pdev->dev, .comp = &comp };
}
int main(void)
{
	struct platform_device a = {.dev = {.table = {270000000, 806000000}, .count = 2}};
	struct platform_device b = {.dev = {.table = {270000000, 500000000, 806000000}, .count = 3}};
	struct panfrost_device p = make(&a), q = make(&b);
	defer = 1;
	assert(panfrost_devfreq_init(&p) == -EPROBE_DEFER);
	defer = 0; sram.output = gpu.output;
	assert(panfrost_devfreq_init(&p) == -EINVAL && !tables && !votes);
	sram.output = 2; fail_alloc = 1;
	assert(panfrost_devfreq_init(&p) == -ENOMEM && !votes && !refs);
	fail_alloc = 0; fail_cooling = 1;
	assert(panfrost_devfreq_init(&p) == -EIO && !a.dev.active && !refs);
	fail_cooling = 0;
	assert(!panfrost_devfreq_init(&q));
	p = make(&a); a.dev.count = 1;
	assert(!panfrost_devfreq_init(&p));
	assert(a.dev.df.profile != b.dev.df.profile && b.dev.df.profile->max_state == 3);
	panfrost_devfreq_fini(&p); panfrost_devfreq_fini(&q);
	assert(!a.dev.active && !b.dev.active && !refs && votes == 3);
	puts("PASS: defer, aliased outputs, allocation, cooling unwind, reprobe, profile isolation");
}
