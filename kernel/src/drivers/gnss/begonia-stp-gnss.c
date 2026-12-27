// SPDX-License-Identifier: GPL-2.0-only
/* Receive-only MT6785 STP GPS endpoint. No WMT power or transport emulation. */
#include <linux/gnss.h>
#include <linux/module.h>
#include <linux/platform_device.h>
#include <linux/platform_data/begonia-gnss.h>
#include <linux/workqueue.h>
#include "begonia-gnss-rx.h"

struct bgn {
	struct gnss_device *gdev;
	const struct begonia_gnss_link *link;
	struct bgn_rx rx;
	struct delayed_work poll;
	struct work_struct disconnect;
	atomic_t registered;
	bool running;
	bool failed;
};

/* Separate worker: GNSS deregistration invokes close, which drains poll. */
static void bgn_disconnect(struct work_struct *work)
{
	struct bgn *b = container_of(work, struct bgn, disconnect);

	if (atomic_xchg(&b->registered, 0))
		gnss_deregister_device(b->gdev);
}

static int bgn_push(void *ctx, const unsigned char *buf, unsigned int n)
{
	return gnss_insert_raw(ctx, buf, n);
}

static void bgn_poll(struct work_struct *work)
{
	struct bgn *b = container_of(to_delayed_work(work), struct bgn, poll);
	int i, ret = 0;

	for (i = 0; i < 8 && READ_ONCE(b->running); i++) {
		ret = bgn_pump(&b->rx, b->link, bgn_push, b->gdev);
		if (ret <= 0)
			break;
	}
	if (ret < 0) {
		WRITE_ONCE(b->failed, true);
		dev_err(&b->gdev->dev, "GPS link lost: %d\n", ret);
		schedule_work(&b->disconnect);
		return;
	}
	if (READ_ONCE(b->running))
		queue_delayed_work(system_freezable_wq, &b->poll,
				   msecs_to_jiffies(ret ? 1 : 20));
}

/* The GNSS core serializes first open, last close and disconnect. */
static int bgn_open(struct gnss_device *gdev)
{
	struct bgn *b = gnss_get_drvdata(gdev);
	int ret;

	if (!atomic_read(&b->registered) || READ_ONCE(b->failed))
		return -ENODEV;
	ret = b->link->claim(b->link->ctx, BGN_CHANNEL);
	if (ret)
		return ret < 0 ? ret : -EPROTO;
	WRITE_ONCE(b->running, true);
	queue_delayed_work(system_freezable_wq, &b->poll, 0);
	return 0;
}

static void bgn_close(struct gnss_device *gdev)
{
	struct bgn *b = gnss_get_drvdata(gdev);
	int ret;

	WRITE_ONCE(b->running, false);
	cancel_delayed_work_sync(&b->poll);
	memzero_explicit(&b->rx, sizeof(b->rx));
	ret = b->link->release(b->link->ctx, BGN_CHANNEL);
	if (ret) {
		WRITE_ONCE(b->failed, true);
		dev_err(&gdev->dev, "GPS release failed: %d\n", ret);
	}
}

static const struct gnss_operations bgn_ops = {
	.open = bgn_open, .close = bgn_close,
};

static int bgn_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	const struct begonia_gnss_link *link = dev_get_platdata(dev);
	struct bgn *b;
	int ret;

	if (!dev->parent || !link || !link->claim || !link->release || !link->recv)
		return -EINVAL;
	b = devm_kzalloc(dev, sizeof(*b), GFP_KERNEL);
	if (!b)
		return -ENOMEM;
	b->link = link;
	INIT_DELAYED_WORK(&b->poll, bgn_poll);
	INIT_WORK(&b->disconnect, bgn_disconnect);
	b->gdev = gnss_allocate_device(dev);
	if (IS_ERR(b->gdev))
		return PTR_ERR(b->gdev);
	b->gdev->type = GNSS_TYPE_MTK;
	b->gdev->ops = &bgn_ops;
	gnss_set_drvdata(b->gdev, b);
	platform_set_drvdata(pdev, b);
	ret = gnss_register_device(b->gdev);
	if (ret) {
		/* cdev may have been visible briefly during device_add. */
		down_write(&b->gdev->rwsem);
		b->gdev->disconnected = true;
		up_write(&b->gdev->rwsem);
		gnss_put_device(b->gdev);
		return ret;
	}
	atomic_set(&b->registered, 1);
	return 0;
}

static int bgn_remove(struct platform_device *pdev)
{
	struct bgn *b = platform_get_drvdata(pdev);

	if (atomic_xchg(&b->registered, 0))
		gnss_deregister_device(b->gdev);
	cancel_work_sync(&b->disconnect);
	gnss_put_device(b->gdev);
	return 0;
}

static struct platform_driver bgn_driver = {
	.probe = bgn_probe, .remove = bgn_remove,
	.driver = { .name = "begonia-stp-gnss" },
};
module_platform_driver(bgn_driver);
MODULE_LICENSE("GPL");
