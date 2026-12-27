/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef BEGONIA_FP_IRQ_H
#define BEGONIA_FP_IRQ_H
/* The vendor EINT tuple has two extra cells. Also accept the equivalent
 * two-cell native IRQ binding, but never a different line or polarity.
 */
static inline int bfp_tuple(const unsigned int *gpio, unsigned int ng,
			    const unsigned int *irq, unsigned int ni)
{
	return ng == 2 && gpio[0] == 4 && !gpio[1] &&
	       (ni == 2 || (ni == 4 && irq[2] == 4 && !irq[3])) &&
	       irq[0] == 4 && irq[1] == 1;
}

/* Wake IRQ registration needs an already installed functional IRQ.
 * On teardown detach wake handling before freeing the threaded IRQ.
 */
struct bfp_ops {
	int (*init)(void *);
	int (*request)(void *);
	int (*attach)(void *);
	void (*detach)(void *);
	void (*release)(void *);
	void (*disable)(void *);
};

static inline int bfp_start(const struct bfp_ops *ops, void *p)
{
	int ret = ops->init(p);

	if (ret)
		return ret;
	ret = ops->request(p);
	if (!ret) {
		ret = ops->attach(p);
		if (!ret)
			return 0;
		ops->release(p);
	}
	ops->disable(p);
	return ret;
}

static inline void bfp_stop(const struct bfp_ops *ops, void *p)
{
	ops->detach(p);
	ops->release(p);
	ops->disable(p);
}
#endif
