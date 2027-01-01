// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (c) 2015-2016 MediaTek Inc.
 * Author: Yong Wu <yong.wu@mediatek.com>
 */
#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/component.h>
#include <linux/device.h>
#include <linux/err.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/of_address.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>
#include <linux/pm_runtime.h>
#include <soc/mediatek/smi.h>
#include <dt-bindings/memory/mt2701-larb-port.h>
#include <dt-bindings/memory/mtk-memory-port.h>

/* mt8173 */
#define SMI_LARB_MMU_EN		0xf00

/* mt8167 */
#define MT8167_SMI_LARB_MMU_EN	0xfc0

/* mt2701 */
#define REG_SMI_SECUR_CON_BASE		0x5c0

/* every register control 8 port, register offset 0x4 */
#define REG_SMI_SECUR_CON_OFFSET(id)	(((id) >> 3) << 2)
#define REG_SMI_SECUR_CON_ADDR(id)	\
	(REG_SMI_SECUR_CON_BASE + REG_SMI_SECUR_CON_OFFSET(id))

/*
 * every port have 4 bit to control, bit[port + 3] control virtual or physical,
 * bit[port + 2 : port + 1] control the domain, bit[port] control the security
 * or non-security.
 */
#define SMI_SECUR_CON_VAL_MSK(id)	(~(0xf << (((id) & 0x7) << 2)))
#define SMI_SECUR_CON_VAL_VIRT(id)	BIT((((id) & 0x7) << 2) + 3)
/* mt2701 domain should be set to 3 */
#define SMI_SECUR_CON_VAL_DOMAIN(id)	(0x3 << ((((id) & 0x7) << 2) + 1))

/* mt2712 */
#define SMI_LARB_NONSEC_CON(id)	(0x380 + ((id) * 4))
#define F_MMU_EN		BIT(0)
#define BANK_SEL(id)		({			\
	u32 _id = (id) & 0x3;				\
	(_id << 8 | _id << 10 | _id << 12 | _id << 14);	\
})

/* SMI COMMON */
#define SMI_BUS_SEL			0x220
#define SMI_BUS_LARB_SHIFT(larbid)	((larbid) << 1)
/* All are MMU0 defaultly. Only specialize mmu1 here. */
#define F_MMU1_LARB(larbid)		(0x1 << SMI_BUS_LARB_SHIFT(larbid))

enum mtk_smi_gen {
	MTK_SMI_GEN1,
	MTK_SMI_GEN2
};

struct mtk_smi_common_plat {
	enum mtk_smi_gen gen;
	bool             has_gals;
	u32              bus_sel; /* Balance some larbs to enter mmu0 or mmu1 */
};

struct mtk_smi_larb_gen {
	int port_in_larb[MTK_LARB_NR_MAX + 1];
	void (*config_port)(struct device *dev);
	unsigned int			larb_direct_to_common_mask;
	bool				has_gals;
};

struct mtk_smi {
	struct device			*dev;
	struct clk			*clk_dis; /* Begonia vendor MM domain vote */
	void __iomem			*mm_spm;
	void __iomem			*mm_infra;
	struct clk			*clk_apb, *clk_smi;
	struct clk			*clk_gals0, *clk_gals1;
	struct clk			*clk_async; /*only needed by mt2701*/
	union {
		void __iomem		*smi_ao_base; /* only for gen1 */
		void __iomem		*base;	      /* only for gen2 */
	};
	const struct mtk_smi_common_plat *plat;
};

struct mtk_smi_larb {
	struct mutex			bind_lock; /* larb: local arbiter */
	struct mtk_smi			smi;
	void __iomem			*base;
	struct device			*smi_common_dev;
	bool				managed_common;
	const struct mtk_smi_larb_gen	*larb_gen;
	int				larbid;
	u32				*mmu;
	unsigned char			*bank;
};

/* Preserve deferred probe; never infer permanent ownership from LK state. */
static int mt6785_smi_domain(struct mtk_smi *smi, struct device *dev)
{
	struct of_phandle_args spec;
	struct resource res, infra;
	int ret;

	ret = of_parse_phandle_with_args(dev->of_node, "clocks", "#clock-cells",
					 0, &spec);
	if (ret)
		return ret;
	if (spec.args_count != 1 || spec.args[0] != 3 ||
	    !of_device_is_compatible(spec.np, "mediatek,scpsys") ||
	    !of_device_is_available(spec.np) ||
	    of_property_match_string(dev->of_node, "clock-names", "scp-dis") != 0 ||
	    of_address_to_resource(spec.np, 0, &infra) || infra.start != 0x10001000 ||
	    resource_size(&infra) != 0x1000 ||
	    of_address_to_resource(spec.np, 1, &res) || res.start != 0x10006000 ||
	    resource_size(&res) != 0x1000)
		ret = -EINVAL;
	of_node_put(spec.np);
	if (ret)
		return ret;
	smi->clk_dis = devm_clk_get(dev, "scp-dis");
	if (IS_ERR(smi->clk_dis))
		return PTR_ERR(smi->clk_dis);
	smi->mm_infra = devm_ioremap(dev, infra.start, resource_size(&infra));
	if (!smi->mm_infra)
		return -ENOMEM;
	smi->mm_spm = devm_ioremap(dev, res.start, resource_size(&res));
	return smi->mm_spm ? 0 : -ENOMEM;
}

/* No power cycling: MM contains inherited display state. */
static int mt6785_mm_ready(const struct mtk_smi *smi)
{
	void __iomem *spm = smi->mm_spm, *infra = smi->mm_infra;
	unsigned int i;

	if (!spm && !infra)
		return 0;
	if (!spm || !infra)
		return -EINVAL;
	for (i = 0; i < 2; i++) {
		u32 sta = readl(spm + 0x160);
		u32 ctl = readl(spm + 0x30c);
		u32 sta2 = readl(spm + 0x164);

		if (!(sta & sta2 & BIT(3)) ||
		    (ctl & (GENMASK(4, 0) | BIT(8) | BIT(12))) !=
		    (BIT(0) | BIT(2) | BIT(3)))
			return -EHOSTDOWN;
		/* Check both TOPAXI STA1 and the request latches. A new
		 * protection request may not have reached STA1 yet. Never
		 * read SET/CLR aliases or clear another IP's protection.
		 */
		if ((readl(infra + 0x228) & (GENMASK(11, 10) | BIT(6))) ||
		    (readl(infra + 0x258) & GENMASK(17, 16)) ||
		    (readl(infra + 0x2ec) & (GENMASK(5, 0) & ~BIT(2))) ||
		    (readl(infra + 0x220) & (GENMASK(11, 10) | BIT(6))) ||
		    (readl(infra + 0x250) & GENMASK(17, 16)) ||
		    (readl(infra + 0x2d0) & (GENMASK(5, 0) & ~BIT(2))) ||
		    !(readl(infra + 0x200) & BIT(6)) ||
		    !(readl(infra + 0x234) & BIT(5)))
			return -EBUSY;
	}
	return 0;
}

#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
/* Firmware must own MM for the entire boot, including suspend. This CCF
 * provider votes the real MM mux and admits an already powered domain only.
 * Never infer a retention guarantee from the current SPM state. */
struct begonia_mm_hold {
	struct clk_hw hw;
	struct mtk_smi status;
};

static int begonia_mm_prepare(struct clk_hw *hw)
{
	struct begonia_mm_hold *hold = container_of(hw, struct begonia_mm_hold, hw);

	if (!clk_hw_get_parent(hw))
		return -ENODEV;
	return mt6785_mm_ready(&hold->status);
}

static const struct clk_ops begonia_mm_ops = {
	.prepare = begonia_mm_prepare,
};

static struct clk_hw *begonia_mm_get(struct of_phandle_args *args, void *data)
{
	if (args->args_count != 1 || args->args[0] != 3)
		return ERR_PTR(-ENOENT);
	return data;
}

static int begonia_mm_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device_node *np = dev->of_node;
	const char *parent = "mm_sel";
	struct clk_init_data init = {
		.name = "begonia_mm_retained",
		.ops = &begonia_mm_ops,
		.parent_names = &parent,
		.num_parents = 1,
	};
	struct begonia_mm_hold *hold;
	struct resource infra, spm;
	u32 cells;
	int ret, len;

	if (!of_device_is_compatible(np, "mediatek,scpsys") ||
	    !of_find_property(np, "xiaomi,mm-retained-by-firmware", &len) || len ||
	    of_find_property(np, "power-domains", NULL) ||
	    of_property_count_u32_elems(np, "#clock-cells") != 1 ||
	    of_property_read_u32(np, "#clock-cells", &cells) || cells != 1 ||
	    of_address_to_resource(np, 0, &infra) || infra.start != 0x10001000 ||
	    resource_size(&infra) != 0x1000 ||
	    of_address_to_resource(np, 1, &spm) || spm.start != 0x10006000 ||
	    resource_size(&spm) != 0x1000)
		return -EINVAL;
	hold = devm_kzalloc(dev, sizeof(*hold), GFP_KERNEL);
	if (!hold)
		return -ENOMEM;
	hold->status.mm_infra = devm_ioremap(dev, infra.start, resource_size(&infra));
	hold->status.mm_spm = devm_ioremap(dev, spm.start, resource_size(&spm));
	if (!hold->status.mm_infra || !hold->status.mm_spm)
		return -ENOMEM;
	ret = mt6785_mm_ready(&hold->status);
	if (ret)
		return ret;
	hold->hw.init = &init;
	ret = devm_clk_hw_register(dev, &hold->hw);
	if (ret)
		return ret;
	if (!clk_hw_get_parent(&hold->hw))
		return -EPROBE_DEFER;
	return devm_of_clk_add_hw_provider(dev, begonia_mm_get, &hold->hw);
}

static const struct of_device_id begonia_mm_ids[] = {
	{ .compatible = "xiaomi,begonia-mm-retained-scpsys" },
	{ }
};

static struct platform_driver begonia_mm_driver = {
	.probe = begonia_mm_probe,
	.driver = {
		.name = "begonia-mm-retained",
		.of_match_table = begonia_mm_ids,
		.suppress_bind_attrs = true,
	},
};
#endif

static int mt6785_smi_live(const struct mtk_smi *smi)
{
	int ret = mt6785_mm_ready(smi);

#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
	/* Neither an existing CCF vote nor an active PM reference proves
	 * that the gates are still on. Check protection before MM clocks.
	 */
	if (!ret && smi->mm_spm &&
	    (!__clk_is_enabled(smi->clk_apb) ||
	     !__clk_is_enabled(smi->clk_smi) ||
	     (smi->clk_gals0 && !__clk_is_enabled(smi->clk_gals0)) ||
	     (smi->clk_gals1 && !__clk_is_enabled(smi->clk_gals1))))
		return -EIO;
#endif
	return ret;
}

static int mtk_smi_clk_enable(const struct mtk_smi *smi)
{
	int ret;

	ret = clk_prepare_enable(smi->clk_dis);
	if (ret)
		return ret;
	ret = mt6785_mm_ready(smi);
	if (ret)
		goto err_disable_dis;
	ret = clk_prepare_enable(smi->clk_apb);
	if (ret)
		goto err_disable_dis;

	ret = clk_prepare_enable(smi->clk_smi);
	if (ret)
		goto err_disable_apb;

	ret = clk_prepare_enable(smi->clk_gals0);
	if (ret)
		goto err_disable_smi;

	ret = clk_prepare_enable(smi->clk_gals1);
	if (ret)
		goto err_disable_gals0;

	ret = mt6785_smi_live(smi);
	if (!ret)
		return 0;
	clk_disable_unprepare(smi->clk_gals1);

err_disable_gals0:
	clk_disable_unprepare(smi->clk_gals0);
err_disable_smi:
	clk_disable_unprepare(smi->clk_smi);
err_disable_apb:
	clk_disable_unprepare(smi->clk_apb);
err_disable_dis:
	clk_disable_unprepare(smi->clk_dis);
	return ret;
}

static void mtk_smi_clk_disable(const struct mtk_smi *smi)
{
	clk_disable_unprepare(smi->clk_gals1);
	clk_disable_unprepare(smi->clk_gals0);
	clk_disable_unprepare(smi->clk_smi);
	clk_disable_unprepare(smi->clk_apb);
	clk_disable_unprepare(smi->clk_dis);
}

static int mt6785_common_clamp(const struct mtk_smi *common)
{
	/* Never release firmware protection or use a LARB mapping. */
	if (common->mm_infra &&
	    (readl(common->base + 0x3c0) & (GENMASK(7, 0) & ~BIT(5))))
		return -EBUSY;
	return 0;
}

#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
static int mt6785_supplier_live(const struct mtk_smi_larb *larb)
{
	struct device *dev = larb->smi_common_dev;
	struct mtk_smi *common;
	int ret;

	/* Called with the LARB runtime PM vote or in its resume callback.
	 * Only the managed link orders driver teardown as well as PM.
	 */
	if (!larb->managed_common || !dev)
		return -ENODEV;
	if (!pm_runtime_enabled(dev) || !pm_runtime_active(dev))
		return -EHOSTDOWN;
	common = dev_get_drvdata(dev);
	if (!common || common->dev != dev || !common->mm_spm)
		return -ENODEV;
	ret = mt6785_smi_live(common);
	return ret ? ret : mt6785_common_clamp(common);
}
#endif

int mtk_smi_larb_get(struct device *larbdev)
{
	int ret = pm_runtime_resume_and_get(larbdev);

	if (ret < 0)
		return ret;
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
	if (of_device_is_compatible(larbdev->of_node, "mediatek,mt6785-smi-larb") &&
	    of_device_is_compatible(larbdev->of_node, "mediatek,smi_larb0")) {
		struct mtk_smi_larb *larb = dev_get_drvdata(larbdev);

		ret = -ENODEV;
		if (larb && larb->smi.mm_spm) {
			mutex_lock(&larb->bind_lock);
			if (larb->mmu && larb->bank)
				ret = mt6785_smi_live(&larb->smi);
			if (!ret)
				ret = mt6785_supplier_live(larb);
			mutex_unlock(&larb->bind_lock);
		}
		if (ret) {
			pm_runtime_put_sync(larbdev);
			return ret;
		}
	}
#endif
	return 0;
}
EXPORT_SYMBOL_GPL(mtk_smi_larb_get);

void mtk_smi_larb_put(struct device *larbdev)
{
	pm_runtime_put_sync(larbdev);
}
EXPORT_SYMBOL_GPL(mtk_smi_larb_put);

static int
mtk_smi_larb_bind(struct device *dev, struct device *master, void *data)
{
	struct mtk_smi_larb *larb = dev_get_drvdata(dev);
	struct mtk_smi_larb_iommu *larb_mmu = data;
	unsigned int         i;

	for (i = 0; i < MTK_LARB_NR_MAX; i++) {
		if (dev == larb_mmu[i].dev) {
			mutex_lock(&larb->bind_lock);
			larb->larbid = i;
			larb->mmu = &larb_mmu[i].mmu;
			larb->bank = larb_mmu[i].bank;
			mutex_unlock(&larb->bind_lock);
			return 0;
		}
	}
	return -ENODEV;
}

static void mtk_smi_larb_config_port_gen2_general(struct device *dev)
{
	struct mtk_smi_larb *larb = dev_get_drvdata(dev);
	u32 reg;
	int i;

	if (BIT(larb->larbid) & larb->larb_gen->larb_direct_to_common_mask)
		return;

	for_each_set_bit(i, (unsigned long *)larb->mmu, 32) {
		reg = readl_relaxed(larb->base + SMI_LARB_NONSEC_CON(i));
		reg |= F_MMU_EN;
		reg |= BANK_SEL(larb->bank[i]);
		writel(reg, larb->base + SMI_LARB_NONSEC_CON(i));
	}
}

static void mtk_smi_larb_config_port_mt8173(struct device *dev)
{
	struct mtk_smi_larb *larb = dev_get_drvdata(dev);

	writel(*larb->mmu, larb->base + SMI_LARB_MMU_EN);
}

static void mtk_smi_larb_config_port_mt8167(struct device *dev)
{
	struct mtk_smi_larb *larb = dev_get_drvdata(dev);

	writel(*larb->mmu, larb->base + MT8167_SMI_LARB_MMU_EN);
}

static void mtk_smi_larb_config_port_gen1(struct device *dev)
{
	struct mtk_smi_larb *larb = dev_get_drvdata(dev);
	const struct mtk_smi_larb_gen *larb_gen = larb->larb_gen;
	struct mtk_smi *common = dev_get_drvdata(larb->smi_common_dev);
	int i, m4u_port_id, larb_port_num;
	u32 sec_con_val, reg_val;

	m4u_port_id = larb_gen->port_in_larb[larb->larbid];
	larb_port_num = larb_gen->port_in_larb[larb->larbid + 1]
			- larb_gen->port_in_larb[larb->larbid];

	for (i = 0; i < larb_port_num; i++, m4u_port_id++) {
		if (*larb->mmu & BIT(i)) {
			/* bit[port + 3] controls the virtual or physical */
			sec_con_val = SMI_SECUR_CON_VAL_VIRT(m4u_port_id);
		} else {
			/* do not need to enable m4u for this port */
			continue;
		}
		reg_val = readl(common->smi_ao_base
			+ REG_SMI_SECUR_CON_ADDR(m4u_port_id));
		reg_val &= SMI_SECUR_CON_VAL_MSK(m4u_port_id);
		reg_val |= sec_con_val;
		reg_val |= SMI_SECUR_CON_VAL_DOMAIN(m4u_port_id);
		writel(reg_val,
			common->smi_ao_base
			+ REG_SMI_SECUR_CON_ADDR(m4u_port_id));
	}
}

static void
mtk_smi_larb_unbind(struct device *dev, struct device *master, void *data)
{
	struct mtk_smi_larb *larb = dev_get_drvdata(dev);

	/* Drain any MT6785 restore reading the master's port arrays. */
	if (of_device_is_compatible(dev->of_node, "mediatek,mt6785-smi-larb")) {
		mutex_lock(&larb->bind_lock);
		larb->mmu = NULL;
		larb->bank = NULL;
		mutex_unlock(&larb->bind_lock);
	}
}

static const struct component_ops mtk_smi_larb_component_ops = {
	.bind = mtk_smi_larb_bind,
	.unbind = mtk_smi_larb_unbind,
};

static const struct mtk_smi_larb_gen mtk_smi_larb_mt8173 = {
	/* mt8173 do not need the port in larb */
	.config_port = mtk_smi_larb_config_port_mt8173,
};

static const struct mtk_smi_larb_gen mtk_smi_larb_mt8167 = {
	/* mt8167 do not need the port in larb */
	.config_port = mtk_smi_larb_config_port_mt8167,
};

static const struct mtk_smi_larb_gen mtk_smi_larb_mt2701 = {
	.port_in_larb = {
		LARB0_PORT_OFFSET, LARB1_PORT_OFFSET,
		LARB2_PORT_OFFSET, LARB3_PORT_OFFSET
	},
	.config_port = mtk_smi_larb_config_port_gen1,
};

static const struct mtk_smi_larb_gen mtk_smi_larb_mt2712 = {
	.config_port                = mtk_smi_larb_config_port_gen2_general,
	.larb_direct_to_common_mask = BIT(8) | BIT(9),      /* bdpsys */
};

static const struct mtk_smi_larb_gen mtk_smi_larb_mt6779 = {
	.config_port  = mtk_smi_larb_config_port_gen2_general,
	.larb_direct_to_common_mask =
		BIT(4) | BIT(6) | BIT(11) | BIT(12) | BIT(13),
		/* DUMMY | IPU0 | IPU1 | CCU | MDLA */
};

static const struct mtk_smi_larb_gen mtk_smi_larb_mt8183 = {
	.has_gals                   = true,
	.config_port                = mtk_smi_larb_config_port_gen2_general,
	.larb_direct_to_common_mask = BIT(2) | BIT(3) | BIT(7),
				      /* IPU0 | IPU1 | CCU */
};

static const struct mtk_smi_larb_gen mtk_smi_larb_mt8192 = {
	.config_port                = mtk_smi_larb_config_port_gen2_general,
};

/*
 * MT6785: the vendor SMI driver programs the same GEN2 MMU enable word at
 * NON_SEC_CON(port) = 0x380 + port * 4 (smi_reg.h / smi_drv.c).  Its MT6785
 * configuration has no direct-to-common LARBs; report that explicitly rather
 * than inheriting another SoC's mask.
 */
static const struct mtk_smi_larb_gen mtk_smi_larb_mt6785 = {
	.config_port                = mtk_smi_larb_config_port_gen2_general,
	.larb_direct_to_common_mask = 0,
};

static const struct of_device_id mtk_smi_larb_of_ids[] = {
	{
		.compatible = "mediatek,mt8167-smi-larb",
		.data = &mtk_smi_larb_mt8167
	},
	{
		.compatible = "mediatek,mt8173-smi-larb",
		.data = &mtk_smi_larb_mt8173
	},
	{
		.compatible = "mediatek,mt2701-smi-larb",
		.data = &mtk_smi_larb_mt2701
	},
	{
		.compatible = "mediatek,mt2712-smi-larb",
		.data = &mtk_smi_larb_mt2712
	},
	{
		.compatible = "mediatek,mt6779-smi-larb",
		.data = &mtk_smi_larb_mt6779
	},
	{
		.compatible = "mediatek,mt8183-smi-larb",
		.data = &mtk_smi_larb_mt8183
	},
	{
		.compatible = "mediatek,mt8192-smi-larb",
		.data = &mtk_smi_larb_mt8192
	},
	{
		.compatible = "mediatek,mt6785-smi-larb",
		.data = &mtk_smi_larb_mt6785
	},
	{}
};

/* MT6785 uses one 32-bit IOVA region. Avoid widening a u32 mask to
 * unsigned long and do not silently OR bank zero into a stale route. */
static int mt6785_restore_ports(struct mtk_smi_larb *larb)
{
	u32 mask, val;
	unsigned int i;
	void __iomem *port;

	if (!larb->mmu || !larb->bank)
		return -ENODEV;
	mask = READ_ONCE(*larb->mmu);
	for (i = 0; i < 32; i++) {
		if (!(mask & BIT(i)))
			continue;
		if (READ_ONCE(larb->bank[i]))
			return -ERANGE;
		if (readl(larb->base + SMI_LARB_NONSEC_CON(i)) & BANK_SEL(3))
			return -EBUSY;
	}
	for (i = 0; i < 32; i++) {
		if (!(mask & BIT(i)))
			continue;
		if (READ_ONCE(*larb->mmu) != mask || READ_ONCE(larb->bank[i]))
			return -EAGAIN;
		port = larb->base + SMI_LARB_NONSEC_CON(i);
		val = readl(port);
		if (val & BANK_SEL(3))
			return -EBUSY;
		if (!(val & F_MMU_EN))
			writel(val | F_MMU_EN, port);
		if ((readl(port) & (F_MMU_EN | BANK_SEL(3))) != F_MMU_EN)
			return -EIO;
	}
	return READ_ONCE(*larb->mmu) == mask ? 0 : -EAGAIN;
}

#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
static struct platform_driver mtk_smi_common_driver;

static int mt6785_link_common(struct mtk_smi_larb *larb, struct device *supplier)
{
	struct mtk_smi *common;
	int ret = -EPROBE_DEFER;

	/* Probe holds the consumer lock. Never wait here for a supplier
	 * that may be in the middle of unbinding its consumers.
	 */
	if (!device_trylock(supplier))
		return ret;
	if (supplier->links.status != DL_DEV_DRIVER_BOUND ||
	    supplier->driver != &mtk_smi_common_driver.driver)
		goto out;
	common = dev_get_drvdata(supplier);
	ret = -ENODEV;
	if (!common || common->dev != supplier || !common->mm_spm ||
	    !common->mm_infra || !common->base || !common->clk_gals0 ||
	    !common->clk_gals1 || !pm_runtime_enabled(supplier))
		goto out;
	if (!device_link_add(larb->smi.dev, supplier,
			     DL_FLAG_PM_RUNTIME | DL_FLAG_AUTOREMOVE_CONSUMER))
		goto out;
	larb->smi_common_dev = supplier;
	larb->managed_common = true;
	ret = 0;
out:
	device_unlock(supplier);
	return ret;
}
#endif

static int mtk_smi_larb_probe(struct platform_device *pdev)
{
	struct mtk_smi_larb *larb;
	struct resource *res;
	struct device *dev = &pdev->dev;
	struct device_node *smi_node;
	struct platform_device *smi_pdev;
	struct device_link *link = NULL;
	int ret;

	larb = devm_kzalloc(dev, sizeof(*larb), GFP_KERNEL);
	if (!larb)
		return -ENOMEM;

	mutex_init(&larb->bind_lock);
	larb->larb_gen = of_device_get_match_data(dev);
	res = platform_get_resource(pdev, IORESOURCE_MEM, 0);
	if (larb->larb_gen == &mtk_smi_larb_mt6785 &&
	    (!res || resource_size(res) < SMI_LARB_NONSEC_CON(31) + sizeof(u32)))
		return -EINVAL;
	larb->base = devm_ioremap_resource(dev, res);
	if (IS_ERR(larb->base))
		return PTR_ERR(larb->base);

	if (larb->larb_gen == &mtk_smi_larb_mt6785 &&
	    of_device_is_compatible(dev->of_node, "mediatek,smi_larb0")) {
		ret = mt6785_smi_domain(&larb->smi, dev);
		if (ret)
			return ret;
	}
	larb->smi.clk_apb = devm_clk_get(dev, "apb");
	if (IS_ERR(larb->smi.clk_apb))
		return PTR_ERR(larb->smi.clk_apb);

	larb->smi.clk_smi = devm_clk_get(dev, "smi");
	if (IS_ERR(larb->smi.clk_smi))
		return PTR_ERR(larb->smi.clk_smi);

	if (larb->larb_gen->has_gals) {
		/* The larbs may still haven't gals even if the SoC support.*/
		larb->smi.clk_gals0 = devm_clk_get(dev, "gals");
		if (PTR_ERR(larb->smi.clk_gals0) == -ENOENT)
			larb->smi.clk_gals0 = NULL;
		else if (IS_ERR(larb->smi.clk_gals0))
			return PTR_ERR(larb->smi.clk_gals0);
	}
	larb->smi.dev = dev;

	smi_node = of_parse_phandle(dev->of_node, "mediatek,smi", 0);
	if (!smi_node)
		return -EINVAL;

	smi_pdev = of_find_device_by_node(smi_node);
	of_node_put(smi_node);
	if (!smi_pdev) {
		dev_err(dev, "Failed to get the smi_common device\n");
		return -EINVAL;
	}
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
	if (larb->smi.mm_spm) {
		ret = mt6785_link_common(larb, &smi_pdev->dev);
		put_device(&smi_pdev->dev);
		if (ret)
			return ret;
	} else
#endif
	{
		if (!platform_get_drvdata(smi_pdev)) {
			put_device(&smi_pdev->dev);
			return -EPROBE_DEFER;
		}
		larb->smi_common_dev = &smi_pdev->dev;
		link = device_link_add(dev, larb->smi_common_dev,
				       DL_FLAG_PM_RUNTIME | DL_FLAG_STATELESS);
		put_device(&smi_pdev->dev);
		if (!link) {
			dev_err(dev, "Unable to link smi-common dev\n");
			return -ENODEV;
		}
	}

	platform_set_drvdata(pdev, larb);
	pm_runtime_enable(dev);
	ret = component_add(dev, &mtk_smi_larb_component_ops);
	if (ret) {
		pm_runtime_disable(dev);
		if (link)
			device_link_del(link);
		platform_set_drvdata(pdev, NULL);
	}
	return ret;
}

static int mtk_smi_larb_remove(struct platform_device *pdev)
{
	struct mtk_smi_larb *larb = platform_get_drvdata(pdev);

	component_del(&pdev->dev, &mtk_smi_larb_component_ops);
	pm_runtime_disable(&pdev->dev);
	if (!larb->managed_common)
		device_link_remove(&pdev->dev, larb->smi_common_dev);
	return 0;
}

static int __maybe_unused mtk_smi_larb_resume(struct device *dev)
{
	struct mtk_smi_larb *larb = dev_get_drvdata(dev);
	const struct mtk_smi_larb_gen *larb_gen = larb->larb_gen;
	int ret;

	ret = mtk_smi_clk_enable(&larb->smi);
	if (ret < 0) {
		dev_err(dev, "Failed to enable clock(%d).\n", ret);
		return ret;
	}

	/* Configure the basic setting for this larb */
	if (larb_gen == &mtk_smi_larb_mt6785) {
		mutex_lock(&larb->bind_lock);
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
		if (larb->smi.mm_spm)
			ret = mt6785_supplier_live(larb);
#endif
		if (!ret)
			ret = mt6785_restore_ports(larb);
		mutex_unlock(&larb->bind_lock);
		if (ret)
			mtk_smi_clk_disable(&larb->smi);
		return ret;
	}
	larb_gen->config_port(dev);

	return 0;
}

static int __maybe_unused mtk_smi_larb_suspend(struct device *dev)
{
	struct mtk_smi_larb *larb = dev_get_drvdata(dev);

	mtk_smi_clk_disable(&larb->smi);
	return 0;
}

static const struct dev_pm_ops smi_larb_pm_ops = {
	SET_RUNTIME_PM_OPS(mtk_smi_larb_suspend, mtk_smi_larb_resume, NULL)
	SET_LATE_SYSTEM_SLEEP_PM_OPS(pm_runtime_force_suspend,
				     pm_runtime_force_resume)
};

static struct platform_driver mtk_smi_larb_driver = {
	.probe	= mtk_smi_larb_probe,
	.remove	= mtk_smi_larb_remove,
	.driver	= {
		.name = "mtk-smi-larb",
		.of_match_table = mtk_smi_larb_of_ids,
		.pm             = &smi_larb_pm_ops,
	}
};

static const struct mtk_smi_common_plat mtk_smi_common_gen1 = {
	.gen = MTK_SMI_GEN1,
};

static const struct mtk_smi_common_plat mtk_smi_common_gen2 = {
	.gen = MTK_SMI_GEN2,
};

static const struct mtk_smi_common_plat mtk_smi_common_mt6779 = {
	.gen		= MTK_SMI_GEN2,
	.has_gals	= true,
	.bus_sel	= F_MMU1_LARB(1) | F_MMU1_LARB(2) | F_MMU1_LARB(4) |
			  F_MMU1_LARB(5) | F_MMU1_LARB(6) | F_MMU1_LARB(7),
};

static const struct mtk_smi_common_plat mtk_smi_common_mt8183 = {
	.gen      = MTK_SMI_GEN2,
	.has_gals = true,
	.bus_sel  = F_MMU1_LARB(1) | F_MMU1_LARB(2) | F_MMU1_LARB(5) |
		    F_MMU1_LARB(7),
};

static const struct mtk_smi_common_plat mtk_smi_common_mt8192 = {
	.gen      = MTK_SMI_GEN2,
	.has_gals = true,
	.bus_sel  = F_MMU1_LARB(1) | F_MMU1_LARB(2) | F_MMU1_LARB(5) |
		    F_MMU1_LARB(6),
};

/*
 * MT6785 SMI COMMON uses the GEN2 register bank (vendor SMI_BUS_SEL at
 * 0x220).  Both GALS clocks are required. The vendor MT6785
 * SMI configuration provides no board-independent BUS_SEL value, so bus_sel
 * stays zero: resume preserves the bootloader-programmed routing.
 */
static const struct mtk_smi_common_plat mtk_smi_common_mt6785 = {
	.gen      = MTK_SMI_GEN2,
	.has_gals = true,
	.bus_sel  = 0,
};

static const struct of_device_id mtk_smi_common_of_ids[] = {
	{
		.compatible = "mediatek,mt8173-smi-common",
		.data = &mtk_smi_common_gen2,
	},
	{
		.compatible = "mediatek,mt8167-smi-common",
		.data = &mtk_smi_common_gen2,
	},
	{
		.compatible = "mediatek,mt2701-smi-common",
		.data = &mtk_smi_common_gen1,
	},
	{
		.compatible = "mediatek,mt2712-smi-common",
		.data = &mtk_smi_common_gen2,
	},
	{
		.compatible = "mediatek,mt6779-smi-common",
		.data = &mtk_smi_common_mt6779,
	},
	{
		.compatible = "mediatek,mt8183-smi-common",
		.data = &mtk_smi_common_mt8183,
	},
	{
		.compatible = "mediatek,mt8192-smi-common",
		.data = &mtk_smi_common_mt8192,
	},
	{
		.compatible = "mediatek,mt6785-smi-common",
		.data = &mtk_smi_common_mt6785,
	},
	{}
};

static int mtk_smi_common_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct mtk_smi *common;
	struct resource *res;
	int ret;

	common = devm_kzalloc(dev, sizeof(*common), GFP_KERNEL);
	if (!common)
		return -ENOMEM;
	common->dev = dev;
	common->plat = of_device_get_match_data(dev);
	if (common->plat == &mtk_smi_common_mt6785 &&
	    of_device_is_compatible(dev->of_node, "mediatek,smi_common")) {
		ret = mt6785_smi_domain(common, dev);
		if (ret)
			return ret;
	}

	common->clk_apb = devm_clk_get(dev, "apb");
	if (IS_ERR(common->clk_apb))
		return PTR_ERR(common->clk_apb);

	common->clk_smi = devm_clk_get(dev, "smi");
	if (IS_ERR(common->clk_smi))
		return PTR_ERR(common->clk_smi);

	if (common->plat->has_gals) {
		common->clk_gals0 = devm_clk_get(dev, "gals0");
		if (IS_ERR(common->clk_gals0))
			return PTR_ERR(common->clk_gals0);

		common->clk_gals1 = devm_clk_get(dev, "gals1");
		if (IS_ERR(common->clk_gals1))
			return PTR_ERR(common->clk_gals1);
	}

	/*
	 * for mtk smi gen 1, we need to get the ao(always on) base to config
	 * m4u port, and we need to enable the aync clock for transform the smi
	 * clock into emi clock domain, but for mtk smi gen2, there's no smi ao
	 * base.
	 */
	if (common->plat->gen == MTK_SMI_GEN1) {
		res = platform_get_resource(pdev, IORESOURCE_MEM, 0);
		common->smi_ao_base = devm_ioremap_resource(dev, res);
		if (IS_ERR(common->smi_ao_base))
			return PTR_ERR(common->smi_ao_base);

		common->clk_async = devm_clk_get(dev, "async");
		if (IS_ERR(common->clk_async))
			return PTR_ERR(common->clk_async);

		ret = clk_prepare_enable(common->clk_async);
		if (ret)
			return ret;
	} else {
		res = platform_get_resource(pdev, IORESOURCE_MEM, 0);
		if (common->mm_infra && (!res || res->start != 0x14019000 ||
					 resource_size(res) != 0x1000))
			return -EINVAL;
		common->base = devm_ioremap_resource(dev, res);
		if (IS_ERR(common->base))
			return PTR_ERR(common->base);
	}
	pm_runtime_enable(dev);
	platform_set_drvdata(pdev, common);
	return 0;
}

static int mtk_smi_common_remove(struct platform_device *pdev)
{
	pm_runtime_disable(&pdev->dev);
	return 0;
}

static int __maybe_unused mtk_smi_common_resume(struct device *dev)
{
	struct mtk_smi *common = dev_get_drvdata(dev);
	u32 bus_sel = common->plat->bus_sel;
	int ret;

	ret = mtk_smi_clk_enable(common);
	if (ret) {
		dev_err(common->dev, "Failed to enable clock(%d).\n", ret);
		return ret;
	}

	ret = mt6785_common_clamp(common);
	if (ret) {
		mtk_smi_clk_disable(common);
		return ret;
	}
	if (common->plat->gen == MTK_SMI_GEN2 && bus_sel)
		writel(bus_sel, common->base + SMI_BUS_SEL);
	return 0;
}

static int __maybe_unused mtk_smi_common_suspend(struct device *dev)
{
	struct mtk_smi *common = dev_get_drvdata(dev);

	mtk_smi_clk_disable(common);
	return 0;
}

static const struct dev_pm_ops smi_common_pm_ops = {
	SET_RUNTIME_PM_OPS(mtk_smi_common_suspend, mtk_smi_common_resume, NULL)
	SET_LATE_SYSTEM_SLEEP_PM_OPS(pm_runtime_force_suspend,
				     pm_runtime_force_resume)
};

static struct platform_driver mtk_smi_common_driver = {
	.probe	= mtk_smi_common_probe,
	.remove = mtk_smi_common_remove,
	.driver	= {
		.name = "mtk-smi-common",
		.of_match_table = mtk_smi_common_of_ids,
		.pm             = &smi_common_pm_ops,
	}
};

static struct platform_driver * const smidrivers[] = {
#ifdef CONFIG_BEGONIA_DISPLAY_DT_NATIVE
	&begonia_mm_driver,
#endif
	&mtk_smi_common_driver,
	&mtk_smi_larb_driver,
};

static int __init mtk_smi_init(void)
{
	return platform_register_drivers(smidrivers, ARRAY_SIZE(smidrivers));
}
module_init(mtk_smi_init);

static void __exit mtk_smi_exit(void)
{
	platform_unregister_drivers(smidrivers, ARRAY_SIZE(smidrivers));
}
module_exit(mtk_smi_exit);

MODULE_DESCRIPTION("MediaTek SMI driver");
MODULE_LICENSE("GPL v2");
