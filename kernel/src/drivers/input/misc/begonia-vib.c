// SPDX-License-Identifier: GPL-2.0-only
/* MT6359 VIBR: fixed-level, single pulse per FF rising edge. */
#include <linux/input.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/regulator/consumer.h>
#include <linux/workqueue.h>
#include "begonia-vib.h"

struct bv {
	struct device *dev;
	struct regulator *rail;
	struct bv_state state;
	spinlock_t lock;
	struct mutex drain;
	bool opened, paused, dead, high;
	struct work_struct start;
	struct delayed_work stop;
	struct workqueue_struct *queue;
	unsigned int retries;
};

static void bv_off(struct work_struct *work)
{
	struct bv *v = container_of(to_delayed_work(work), struct bv, stop);
	int ret = bv_stop(&v->state, v->rail);

	if (ret) {
		dev_err(v->dev, "VIBR shutdown error %d; pulses inhibited\n", ret);
		if (v->retries++ < 2)
			queue_delayed_work(v->queue, &v->stop, msecs_to_jiffies(5));
	}
}

static void bv_on(struct work_struct *work)
{
	struct bv *v = container_of(work, struct bv, start);
	unsigned long flags;
	bool run;
	int ret;

	spin_lock_irqsave(&v->lock, flags);
	run = v->opened && v->high && !v->paused && !v->dead;
	spin_unlock_irqrestore(&v->lock, flags);
	if (!run || v->state.on || v->state.fault)
		return;
	v->retries = 0;
	ret = bv_start(&v->state, v->rail);
	if (ret)
		dev_err_ratelimited(v->dev, "pulse failed: %d\n", ret);
	/* A zero event queued during enable wins over the timeout. */
	if (v->state.on || v->state.voted)
		queue_delayed_work(v->queue, &v->stop, ret ? 0 : msecs_to_jiffies(BV_MS));
}

static int bv_play(struct input_dev *input, void *data, struct ff_effect *fx)
{
	struct bv *v = input_get_drvdata(input);
	unsigned long flags;
	bool high = fx->u.rumble.strong_magnitude || fx->u.rumble.weak_magnitude;

	spin_lock_irqsave(&v->lock, flags);
	if (v->opened && !v->paused && !v->dead && v->high != high) {
		v->high = high;
		if (high)
			queue_work(v->queue, &v->start);
		else
			mod_delayed_work(v->queue, &v->stop, 0);
	}
	spin_unlock_irqrestore(&v->lock, flags);
	return 0;
}

static int bv_open(struct input_dev *input)
{
	struct bv *v = input_get_drvdata(input);
	unsigned long flags;
	int ret = 0;

	spin_lock_irqsave(&v->lock, flags);
	if (v->dead || v->paused)
		ret = -EBUSY;
	else
		v->opened = true;
	spin_unlock_irqrestore(&v->lock, flags);
	return ret;
}

enum bv_event { BV_CLOSE, BV_SLEEP, BV_EXIT };
static int bv_quiesce(struct bv *v, enum bv_event why)
{
	unsigned long flags;
	int ret, i;

	mutex_lock(&v->drain);
	spin_lock_irqsave(&v->lock, flags);
	v->high = false;
	v->opened &= why != BV_CLOSE;
	v->paused |= why == BV_SLEEP;
	v->dead |= why == BV_EXIT;
	spin_unlock_irqrestore(&v->lock, flags);
	cancel_work_sync(&v->start);
	mod_delayed_work(v->queue, &v->stop, 0);
	for (i = 0; i < 3; i++)
		flush_delayed_work(&v->stop);
	cancel_delayed_work_sync(&v->stop);
	ret = v->state.on || v->state.voted ? -EIO : 0;
	mutex_unlock(&v->drain);
	return ret;
}

static void bv_close(struct input_dev *input)
{
	bv_quiesce(input_get_drvdata(input), BV_CLOSE);
}

static void bv_release(void *arg)
{
	struct bv *v = arg;

	if (bv_quiesce(v, BV_EXIT))
		dev_crit(v->dev, "VIBR stop not confirmed at detach\n");
	destroy_workqueue(v->queue);
}

static bool bv_supply_matches(struct device_node *np)
{
	struct device_node *supply, *expected;
	const char *name;
	bool ok;
	int len;

	if (!np || !of_find_property(np, "xiaomi,vibr-handoff", &len) || len ||
	    of_property_count_u32_elems(np, "vibr-supply") != 1 ||
	    of_property_count_u32_elems(np, "vib_timer") != 1 ||
	    of_property_count_u32_elems(np, "vib_limit") != 1 ||
	    of_property_count_u32_elems(np, "vib_vol") != 1)
		return false;
	supply = of_parse_phandle(np, "vibr-supply", 0);
	expected = of_find_node_by_path("/pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vibr");
	ok = supply && supply == expected && of_device_is_available(supply) &&
	     of_property_count_strings(supply, "regulator-name") == 1 &&
	     !of_property_read_string(supply, "regulator-name", &name) &&
	     !strcmp(name, "vibr");
	of_node_put(expected);
	of_node_put(supply);
	return ok;
}

static int bv_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np = dev->of_node;
	struct input_dev *input;
	struct bv *v;
	u32 timer, limit, vol;
	int ret;

	if (!bv_supply_matches(np) ||
	    of_property_read_u32(np, "vib_timer", &timer) || timer != BV_MS ||
	    of_property_read_u32(np, "vib_limit", &limit) || limit != 9 ||
	    of_property_read_u32(np, "vib_vol", &vol) || vol != 9)
		return -EINVAL;
	v = devm_kzalloc(dev, sizeof(*v), GFP_KERNEL);
	if (!v)
		return -ENOMEM;
	v->dev = dev;
	v->rail = devm_regulator_get_exclusive(dev, "vibr");
	if (IS_ERR(v->rail))
		return PTR_ERR(v->rail);
	ret = regulator_is_enabled(v->rail);
	if (ret)
		return ret < 0 ? ret : -EBUSY;
	ret = regulator_is_supported_voltage(v->rail, BV_UV, BV_UV);
	if (ret <= 0)
		return ret ?: -ERANGE;
	mutex_init(&v->drain);
	spin_lock_init(&v->lock);
	INIT_WORK(&v->start, bv_on);
	INIT_DELAYED_WORK(&v->stop, bv_off);
	v->queue = alloc_ordered_workqueue("begonia-vibr", WQ_MEM_RECLAIM);
	if (!v->queue)
		return -ENOMEM;
	ret = devm_add_action_or_reset(dev, bv_release, v);
	if (ret)
		return ret;
	platform_set_drvdata(pdev, v);
	input = devm_input_allocate_device(dev);
	if (!input)
		return -ENOMEM;
	input->name = "Begonia VIBR pulse";
	input->open = bv_open;
	input->close = bv_close;
	input_set_drvdata(input, v);
	input_set_capability(input, EV_FF, FF_RUMBLE);
	ret = input_ff_create_memless(input, NULL, bv_play);
	return ret ?: input_register_device(input);
}

static int __maybe_unused bv_resume(struct device *dev)
{
	struct bv *v = dev_get_drvdata(dev);
	unsigned long flags;

	spin_lock_irqsave(&v->lock, flags);
	v->paused = false;
	spin_unlock_irqrestore(&v->lock, flags);
	return 0;
}

static int __maybe_unused bv_suspend(struct device *dev)
{
	int ret = bv_quiesce(dev_get_drvdata(dev), BV_SLEEP);

	if (ret)
		bv_resume(dev);
	return ret;
}

static void bv_shutdown(struct platform_device *pdev)
{
	bv_quiesce(platform_get_drvdata(pdev), BV_EXIT);
}

static SIMPLE_DEV_PM_OPS(bv_pm, bv_suspend, bv_resume);
static const struct of_device_id bv_ids[] = {
	{ .compatible = "xiaomi,begonia-vibr-lab" }, {}
};
MODULE_DEVICE_TABLE(of, bv_ids);
static struct platform_driver bv_driver = {
	.probe = bv_probe,
	.shutdown = bv_shutdown,
	.driver = { .name = "begonia-vibr", .of_match_table = bv_ids, .pm = &bv_pm },
};
module_platform_driver(bv_driver);
MODULE_LICENSE("GPL");
