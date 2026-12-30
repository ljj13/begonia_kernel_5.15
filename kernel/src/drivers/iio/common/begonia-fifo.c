// SPDX-License-Identifier: GPL-2.0-only
/* MT6785 passive IIO consumer. Requires a dedicated coherent FIFO mirror,
 * not the SCP firmware reservation. No IPI, activation, or AP pointer writes.
 */
#include <linux/module.h>
#include <linux/of.h>
#include <linux/sizes.h>
#include <linux/platform_device.h>
#include <linux/of_reserved_mem.h>
#include <linux/io.h>
#include <linux/iio/iio.h>
#include <linux/ktime.h>
#include <asm/unaligned.h>
#include "begonia-fifo.h"

struct bf_dev {
	void __iomem *base;
	unsigned int room;
};

static struct bf_cursor bf_head(struct bf_dev *s)
{
	struct bf_cursor c;

	c.rp = readl(s->base);
	c.wp = readl(s->base + 4);
	c.size = readl(s->base + 8);
	return c;
}

static int bf_latest(struct bf_dev *s, unsigned int address, int *val,
		     unsigned long long *stamp)
{
	struct bf_cursor c, end;
	u8 f[BF_FRAME], check[BF_FRAME];
	int n, ret, result;
	unsigned int handle = address >> 2;
	u32 pos;

	c = bf_head(s);
	n = bf_count(c, s->room);
	if (n <= 0) {
		rmb();
		end = bf_head(s);
		if (end.rp != c.rp || end.wp != c.wp || end.size != c.size)
			return -EAGAIN;
		return n ?: -ENODATA;
	}
	pos = c.wp;
	while (n--) {
		pos = bf_prev(pos, c.size);
		memcpy_fromio(f, s->base + BF_HEADER + pos, sizeof(f));
		if (f[0] != handle || f[1])
			continue;
		/* Validate freshness only after confirming the snapshot. */
		rmb();
		memcpy_fromio(check, s->base + BF_HEADER + pos, sizeof(check));
		rmb();
		end = bf_head(s);
		if (memcmp(f, check, sizeof(f)) || end.rp != c.rp ||
		    end.wp != c.wp || end.size != c.size)
			return -EAGAIN;
		ret = bf_sample(f, handle, address & 3, ktime_get_boottime_ns(), &result);
		if (ret)
			return ret;
		if (stamp) {
			if (handle >= 4 || (address & 3))
				return -EINVAL;
			val[1] = (int)get_unaligned_le32(f + 16);
			val[2] = (int)get_unaligned_le32(f + 20);
			*stamp = get_unaligned_le64(f + 4);
		}
		*val = result;
		return 0;
	}
	rmb();
	end = bf_head(s);
	if (end.rp != c.rp || end.wp != c.wp || end.size != c.size)
		return -EAGAIN;
	return -ENODATA;
}

static int bf_read(struct iio_dev *indio, const struct iio_chan_spec *ch,
		   int *val, int *val2, long mask)
{
	struct bf_dev *s = iio_priv(indio);
	int ret;

	if (mask == IIO_CHAN_INFO_SCALE) {
		*val = 0;
		switch (ch->type) {
		case IIO_ACCEL: *val2 = 1000000; break;
		case IIO_MAGN: *val2 = 100000; break;
		case IIO_ANGL_VEL: *val2 = 1000; break;
		default: *val = 1; return IIO_VAL_INT;
		}
		return IIO_VAL_INT_PLUS_NANO;
	}
	if (mask != IIO_CHAN_INFO_RAW)
		return -EINVAL;
	ret = bf_latest(s, ch->address, val, NULL);
	return ret ?: IIO_VAL_INT;
}

/* A single read returns X Y Z and producer CLOCK_BOOTTIME ns. Separate
 * reads of the normal raw attributes can observe different FIFO entries.
 */
static ssize_t bf_vector(struct iio_dev *indio, uintptr_t unused,
			 const struct iio_chan_spec *ch, char *buf)
{
	unsigned long long stamp;
	int xyz[3], ret;

	(void)unused;
	ret = bf_latest(iio_priv(indio), ch->address & ~3U, xyz, &stamp);
	if (ret)
		return ret;
	return sysfs_emit(buf, "%d %d %d %llu\n", xyz[0], xyz[1], xyz[2], stamp);
}

static const struct iio_chan_spec_ext_info bf_vector_info[] = {
	{ .name = "snapshot_raw", .shared = IIO_SHARED_BY_TYPE, .read = bf_vector },
	{}
};

#define BF_CH(t, h, a, m) { .type = t, .address = (h << 2) | a, .modified = !!(m), \
	.ext_info = (m) ? bf_vector_info : NULL, \
	.channel2 = m, .scan_index = -1, .info_mask_separate = BIT(IIO_CHAN_INFO_RAW), \
	.info_mask_shared_by_type = BIT(IIO_CHAN_INFO_SCALE) }
#define BF_VEC(t, h) BF_CH(t, h, 0, IIO_MOD_X), BF_CH(t, h, 1, IIO_MOD_Y), \
	BF_CH(t, h, 2, IIO_MOD_Z)
static const struct iio_chan_spec bf_channels[] = {
	BF_VEC(IIO_ACCEL, 0), BF_VEC(IIO_MAGN, 1), BF_VEC(IIO_ANGL_VEL, 3),
	BF_CH(IIO_LIGHT, 4, 0, 0), BF_CH(IIO_PROXIMITY, 7, 0, 0),
};
static const struct iio_info bf_info = { .read_raw = bf_read };

static bool bf_empty(const struct device_node *np, const char *key)
{
	int len;

	return of_find_property(np, key, &len) && !len;
}

/* of_reserved_mem_lookup() in 5.15 uses the final node name. Never map
 * a namesake or a dynamic firmware pool based on that lookup alone.
 */
static bool bf_static_mirror(struct device_node *np, const struct reserved_mem *r)
{
	const struct device_node *parent = np->parent;
	const __be32 *reg;
	int na, ns, len;

	if (!r || !np->phandle || np->phandle != r->phandle || r->ops ||
	    !parent || !parent->parent || parent->parent->parent ||
	    !of_node_name_eq(parent, "reserved-memory") || !bf_empty(parent, "ranges") ||
	    !of_device_is_available(np) || !bf_empty(np, "no-map") ||
	    of_find_property(np, "reusable", NULL) ||
	    of_property_count_strings(np, "compatible") != 1 ||
	    !of_device_is_compatible(np, "xiaomi,scp-sensor-fifo-mirror"))
		return false;
	na = of_n_addr_cells(np);
	ns = of_n_size_cells(np);
	reg = of_get_property(np, "reg", &len);
	if (!reg || na < 1 || na > 2 || ns < 1 || ns > 2 ||
	    len != (na + ns) * sizeof(*reg) ||
	    of_read_number(reg, na) != r->base || of_read_number(reg + na, ns) != r->size)
		return false;
	return r->base && IS_ALIGNED(r->base, 4) &&
	       r->size >= BF_HEADER + 2 * BF_FRAME && r->size <= SZ_256K &&
	       r->base <= PHYS_ADDR_MAX - (r->size - 1);
}

static int bf_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np;
	struct reserved_mem *r;
	struct iio_dev *indio;
	struct bf_dev *s;

	if (!bf_empty(dev->of_node, "xiaomi,boottime-ns-mirror") ||
	    of_property_count_u32_elems(dev->of_node, "memory-region") != 1)
		return -EINVAL;
	np = of_parse_phandle(dev->of_node, "memory-region", 0);
	if (!np)
		return -EINVAL;
	r = of_reserved_mem_lookup(np);
	if (!bf_static_mirror(np, r)) {
		of_node_put(np);
		return -EINVAL;
	}
	of_node_put(np);
	indio = devm_iio_device_alloc(dev, sizeof(*s));
	if (!indio)
		return -ENOMEM;
	s = iio_priv(indio);
	s->room = r->size - BF_HEADER;
	s->base = devm_ioremap(dev, r->base, r->size);
	if (!s->base)
		return -ENOMEM;
	indio->name = "begonia-scp-mirror";
	indio->info = &bf_info;
	indio->modes = INDIO_DIRECT_MODE;
	indio->channels = bf_channels;
	indio->num_channels = ARRAY_SIZE(bf_channels);
	return devm_iio_device_register(dev, indio);
}

static const struct of_device_id bf_ids[] = {
	{ .compatible = "xiaomi,begonia-scp-iio-lab" }, {}
};
MODULE_DEVICE_TABLE(of, bf_ids);
static struct platform_driver bf_driver = {
	.driver = { .name = "begonia-scp-iio", .of_match_table = bf_ids },
	.probe = bf_probe,
};
module_platform_driver(bf_driver);
MODULE_LICENSE("GPL");
