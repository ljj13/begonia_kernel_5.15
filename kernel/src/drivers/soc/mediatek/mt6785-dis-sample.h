/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef MT6785_DIS_SAMPLE_H
#define MT6785_DIS_SAMPLE_H

#include <linux/capability.h>
#include <linux/io.h>
#include <linux/of_address.h>
#include <linux/seq_file.h>

/* SCPSYS reg[4] is SMI COMMON: deliberately absent. Only sample the
 * always-on side. Do not consume SI update events or read W1S/W1C aliases.
 */
struct dis_sample {
	u32 sta, sta2, ctl, mux;
	u32 req, ack, ext_req, ext_ack, mm_req, mm_ack, way, mm_sta0;
};

static void dis_sample_read(struct dis_sample *s, void __iomem *cfg,
			    void __iomem *spm, void __iomem *top)
{
	/* Include VPU_CONN: ISP/CAM step 2 ACK depends on its power. */
	const u32 domains = BIT(3) | BIT(25) | BIT(5) | BIT(31) | BIT(21) | BIT(27);
	const u32 axi = GENMASK(11, 10) | BIT(6);
	/* Low DIS bits overlap VEN/VDE/ISP/CAM. Bits 8..13 provide
	 * additional ISP/CAM/VPU context, not an ownership indication.
	 */
	const u32 mm = (GENMASK(5, 0) & ~BIT(2)) | GENMASK(13, 8);

	s->sta = readl(spm + 0x160) & domains;
	s->ctl = readl(spm + 0x30c) & (GENMASK(4, 0) | BIT(8) | BIT(12));
	s->mux = readl(top + 0x20) & (BIT(15) | GENMASK(10, 8));
	s->req = readl(cfg + 0x220) & axi;
	s->ack = readl(cfg + 0x228) & axi;
	s->ext_req = readl(cfg + 0x250) & GENMASK(17, 16);
	s->ext_ack = readl(cfg + 0x258) & GENMASK(17, 16);
	s->mm_req = readl(cfg + 0x2d0) & mm;
	s->mm_sta0 = readl(cfg + 0x2e8) & mm;
	s->mm_ack = readl(cfg + 0x2ec) & mm;
	s->way = readl(cfg + 0x200) & BIT(6);
	s->way |= readl(cfg + 0x234) & BIT(5);
	s->sta2 = readl(spm + 0x164) & domains;
}

static void mt6785_dis_sample_show(struct seq_file *m)
{
	static const unsigned int index[] = { 0, 1, 3 };
	static const phys_addr_t addr[] = { 0x10001000, 0x10006000, 0x10000000 };
	struct dis_sample pair[2] = {};
	void __iomem *base[ARRAY_SIZE(index)] = {};
	struct device_node *np;
	struct resource res;
	unsigned int i;
	int ret = -ENODEV;

	if (!capable(CAP_SYS_RAWIO))
		return;
	np = of_find_compatible_node(NULL, NULL, "mediatek,scpsys");
	if (!np || !of_device_is_available(np))
		goto out;
	for (i = 0; i < ARRAY_SIZE(index); i++) {
		if (of_address_to_resource(np, index[i], &res) ||
		    res.start != addr[i] || resource_size(&res) != 0x1000 ||
		    resource_type(&res) != IORESOURCE_MEM)
			goto out;
	}
	for (i = 0; i < ARRAY_SIZE(index); i++) {
		base[i] = ioremap(addr[i], 0x1000);
		if (!base[i]) {
			ret = -ENOMEM;
			goto out;
		}
	}
	for (i = 0; i < ARRAY_SIZE(pair); i++)
		dis_sample_read(&pair[i], base[0], base[1], base[2]);
	ret = 0;
out:
	for (i = 0; i < ARRAY_SIZE(base); i++)
		if (base[i])
			iounmap(base[i]);
	of_node_put(np);
	if (ret) {
		seq_printf(m, "dis_ro_v2 error=%d\n", ret);
		return;
	}
	for (i = 0; i < ARRAY_SIZE(pair); i++) {
		const struct dis_sample *s = &pair[i];

		seq_printf(m, "dis_ro_v2 n=%u sta=%08x/%08x ctl=%04x mux=%04x "
			   "axi=%x/%x ext=%x/%x mm=%x/%x way=%x sta0=%x\n",
			   i, s->sta, s->sta2, s->ctl, s->mux, s->req, s->ack,
			   s->ext_req, s->ext_ack, s->mm_req, s->mm_ack, s->way,
			   s->mm_sta0);
	}
}

#endif
