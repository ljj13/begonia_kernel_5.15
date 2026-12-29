// SPDX-License-Identifier: GPL-2.0-only
/* MT6785 Gen4m AXI host allocation only. No queue base writes or DMA start. */
#include <linux/dma-mapping.h>
#include <linux/module.h>
#include <linux/sizes.h>
#include <linux/of.h>
#include <linux/of_reserved_mem.h>
#include <linux/platform_device.h>
#include "begonia-wlan-axi.h"

/* Presence alone would also accept an explicit <0> as lab consent. */
static bool bwa_flag(const struct device_node *np, const char *name)
{
	int len;

	return of_find_property(np, name, &len) && !len;
}

static bool bwa_private_pool(const struct device_node *mem)
{
	return of_device_is_available(mem) &&
	       of_device_is_compatible(mem, "shared-dma-pool") &&
	       bwa_flag(mem, "no-map") && bwa_flag(mem, "xiaomi,private-axi-lab") &&
	       !of_find_property(mem, "reusable", NULL) &&
	       !of_find_property(mem, "linux,dma-default", NULL) &&
	       !of_find_property(mem, "linux,cma-default", NULL);
}

static void bwa_release(void *arg)
{
	of_reserved_mem_device_release(arg);
}

/* 5.15 lookup matches basename, but device_init selects by phandle.
 * Require the same static reservation and refuse other DT consumers
 * before attaching the allocator. This is a boot-time snapshot only.
 */
static int bwa_confirm_pool(struct device_node *owner, struct device_node *mem,
			    const struct reserved_mem *rmem)
{
	struct device_node *np, *parent;
	const __be32 *reg;
	int len, na, ns;
	int i;

	if (!rmem || !mem->phandle || rmem->phandle != mem->phandle)
		return -EINVAL;
	parent = of_get_parent(mem);
	if (!parent)
		return -EINVAL;
	if (!of_node_name_eq(parent, "reserved-memory") || !parent->parent || parent->parent->parent) {
		of_node_put(parent);
		return -EINVAL;
	}
	of_node_put(parent);
	na = of_n_addr_cells(mem);
	ns = of_n_size_cells(mem);
	reg = of_get_property(mem, "reg", &len);
	if (!reg || na < 1 || na > 2 || ns < 1 || ns > 2 ||
	    len != (na + ns) * sizeof(*reg) ||
	    of_read_number(reg, na) != rmem->base ||
	    of_read_number(reg + na, ns) != rmem->size)
		return -EINVAL;
	for_each_of_allnodes(np) {
		if (np == owner)
			continue;
		reg = of_get_property(np, "memory-region", &len);
		if (!reg)
			continue;
		if (len < 0 || len % sizeof(*reg)) {
			of_node_put(np);
			return -EINVAL;
		}
		for (i = 0; i < len / sizeof(*reg); i++) {
			if (of_read_number(reg + i, 1) == mem->phandle) {
				of_node_put(np);
				return -EBUSY;
			}
		}
	}
	return 0;
}

static int bwa_alloc(struct device *dev, struct bwa_block *b, size_t len)
{
	dma_addr_t addr;

	b->cpu = dmam_alloc_coherent(dev, len, &addr, GFP_KERNEL);
	if (!b->cpu)
		return -ENOMEM;
	b->dma = addr;
	return 0;
}

struct bwa_stage {
	struct bwa_pool pool;
	u64 base;
	u32 size;
	atomic_t fault;
};

/* No writer after staging. A mismatch stays visible until unbind, even
 * when subsequent reads see the original contents again.
 */
static int bwa_check(struct bwa_stage *stage)
{
	if (!atomic_read(&stage->fault) &&
	    bwa_verify(&stage->pool, stage->base, stage->size))
		atomic_set(&stage->fault, 1);
	return atomic_read(&stage->fault) ? -EIO : 0;
}

static ssize_t ring_integrity_show(struct device *dev,
				   struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%s\n", bwa_check(dev_get_drvdata(dev)) ?
			  "fault" : "staged");
}
static DEVICE_ATTR_RO(ring_integrity);
static struct attribute *bwa_attrs[] = {
	&dev_attr_ring_integrity.attr, NULL,
};
static const struct attribute_group bwa_group = { .attrs = bwa_attrs };

static int __maybe_unused bwa_resume(struct device *dev)
{
	/* Record retention loss without blocking system wake or rewriting DMA. */
	if (bwa_check(dev_get_drvdata(dev)))
		dev_err_once(dev, "staged descriptor integrity lost; DMA still disabled\n");
	return 0;
}
static SIMPLE_DEV_PM_OPS(bwa_pm, NULL, bwa_resume);

static int bwa_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np = dev->of_node, *mem;
	struct reserved_mem *rmem;
	struct bwa_pool *pool;
	struct bwa_stage *stage;
	u32 size;
	int ret;

	/* Require a private, quiesced identity-mapped lab pool, never the
	 * live CONSYS window or a concurrent owner of the stock Wi-Fi pool.
	 */
	if (!bwa_flag(np, "xiaomi,exclusive-quiesced-axi-pool") ||
	    of_find_property(np, "reg", NULL) || of_find_property(np, "iommus", NULL) ||
	    of_property_count_u32_elems(np, "memory-region") != 1 ||
	    of_property_count_u32_elems(np, "xiaomi,rx-max-pkt-size") != 1 ||
	    of_property_read_u32(np, "xiaomi,rx-max-pkt-size", &size) ||
	    !size || size > BWA_DATA / BWA_NR)
		return -EINVAL;
	mem = of_parse_phandle(np, "memory-region", 0);
	if (!mem || !bwa_private_pool(mem)) {
		of_node_put(mem);
		return -EINVAL;
	}
	rmem = of_reserved_mem_lookup(mem);
	ret = bwa_confirm_pool(np, mem, rmem);
	of_node_put(mem);
	if (ret)
		return ret;
	if (rmem->size != BWA_META + BWA_DATA ||
	    rmem->base < 0x40000000ULL || rmem->base > 0xc0000000ULL - rmem->size ||
	    !IS_ALIGNED(rmem->base, SZ_16M))
		return -EINVAL;
	stage = devm_kzalloc(dev, sizeof(*stage), GFP_KERNEL);
	if (!stage)
		return -ENOMEM;
	stage->base = rmem->base;
	stage->size = size;
	atomic_set(&stage->fault, 0);
	pool = &stage->pool;
	ret = dma_set_mask_and_coherent(dev, DMA_BIT_MASK(32));
	if (ret)
		return ret;
	ret = of_reserved_mem_device_init(dev);
	if (ret)
		return ret;
	/* devres unwinds data, metadata, then the coherent pool attachment. */
	ret = devm_add_action_or_reset(dev, bwa_release, dev);
	if (ret)
		return ret;
	ret = bwa_alloc(dev, &pool->meta, BWA_META);
	if (ret)
		return ret;
	ret = bwa_alloc(dev, &pool->data, BWA_DATA);
	if (ret)
		return ret;
	ret = bwa_init(pool, rmem->base, size);
	if (ret)
		return ret;
	dma_wmb();
	ret = bwa_check(stage);
	if (ret)
		return ret;
	platform_set_drvdata(pdev, stage);
	ret = devm_device_add_group(dev, &bwa_group);
	if (ret)
		return ret;
	dev_info(dev, "AXI queues staged: 4 TX, 2 RX, data stride %u; DMA disabled\n",
		 pool->stride);
	return 0;
}

static const struct of_device_id bwa_ids[] = {
	{ .compatible = "xiaomi,begonia-gen4m-axi256-lab" }, { }
};
MODULE_DEVICE_TABLE(of, bwa_ids);
static struct platform_driver bwa_driver = {
	.probe = bwa_probe,
	.driver = {
		.name = "begonia-wlan-axi-lab",
		.of_match_table = bwa_ids,
		.pm = &bwa_pm,
	},
};
module_platform_driver(bwa_driver);
MODULE_LICENSE("GPL");
