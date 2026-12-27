// SPDX-License-Identifier: GPL-2.0-only
/* MT6785 relay-only filters, register layout from mt6785-linux 91d9e26ce3f7. */
#include <linux/clk.h>
#include <linux/component.h>
#include <linux/module.h>
#include <linux/of_device.h>
#include <linux/platform_device.h>
#include <linux/pm_runtime.h>
#include <linux/soc/mediatek/mtk-cmdq.h>
#include "mtk_disp_drv.h"
#include "mtk_drm_drv.h"
#include "mtk_drm_plane.h"
#include "mtk_drm_ddp_comp.h"
#include "mt6785_pq.h"

struct pq_priv {
	struct clk *clk;
	void __iomem *regs;
	struct cmdq_client_reg cmdq;
	bool aal, configured;
};

static int pq_on(struct device *dev)
{
	struct pq_priv *p = dev_get_drvdata(dev);
	int rc = pm_runtime_resume_and_get(dev);

	if (rc < 0)
		return rc;
	p->configured = false;
	rc = clk_prepare_enable(p->clk);
	if (rc)
		pm_runtime_put_sync(dev);
	return rc;
}

static void pq_off(struct device *dev)
{
	struct pq_priv *p = dev_get_drvdata(dev);

	clk_disable_unprepare(p->clk);
	pm_runtime_put_sync(dev);
}

static void pq_config(struct device *dev, unsigned int w, unsigned int h,
		      unsigned int refresh, unsigned int bpc, struct cmdq_pkt *pkt)
{
	struct pq_priv *p = dev_get_drvdata(dev);
	struct pq_step steps[3];
	int i, n = pq_plan(w, h, p->aal, steps);

	p->configured = false;
	if (WARN_ON_ONCE(n < 0))
		return;
	for (i = 0; i < n; ++i)
		mtk_ddp_write(pkt, steps[i].value, &p->cmdq, p->regs, steps[i].offset);
	p->configured = true;
}

static void pq_start(struct device *dev)
{
	struct pq_priv *p = dev_get_drvdata(dev);

	if (p->configured)
		writel(BIT(0), p->regs);
}

static void pq_stop(struct device *dev)
{
	struct pq_priv *p = dev_get_drvdata(dev);

	writel(0, p->regs);
	p->configured = false;
}

const struct mtk_ddp_comp_funcs mt6785_pq_funcs = {
	.clk_enable = pq_on, .clk_disable = pq_off, .config = pq_config,
	.start = pq_start, .stop = pq_stop,
};

static int pq_bind(struct device *dev, struct device *master, void *data)
{
	return dev->pm_domain ? 0 : -ENODEV;
}

static const struct component_ops pq_ops = { .bind = pq_bind };

static const struct of_device_id pq_ids[] = {
	{ .compatible = "xiaomi,begonia-relay-ccorr", .data = (void *)0x1400f000UL },
	{ .compatible = "xiaomi,begonia-relay-aal", .data = (void *)0x14010000UL },
	{ .compatible = "xiaomi,begonia-relay-gamma", .data = (void *)0x14011000UL },
	{ .compatible = "xiaomi,begonia-relay-postmask", .data = (void *)0x14021000UL },
	{ .compatible = "xiaomi,begonia-relay-dither", .data = (void *)0x14012000UL },
	{}
};

static int pq_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	unsigned long addr = (unsigned long)of_device_get_match_data(dev);
	struct resource *res = platform_get_resource(pdev, IORESOURCE_MEM, 0);
	struct pq_priv *p;
	struct device_node *gce;
	u32 raw[4];
	int rc;

	if (!res || !addr || !dev->pm_domain ||
	    of_property_count_strings(dev->of_node, "compatible") != 1)
		return -EINVAL;
	p = devm_kzalloc(dev, sizeof(*p), GFP_KERNEL);
	if (!p)
		return -ENOMEM;
	/* Check raw cells before the 5.15 helper truncates to u8/u16. */
	if (of_property_count_u32_elems(dev->of_node, "mediatek,gce-client-reg") != 4 ||
	    of_property_read_u32_array(dev->of_node, "mediatek,gce-client-reg", raw, 4) ||
	    !pq_window(res->start, resource_size(res), addr, raw[2], raw[3], raw[1]))
		return -EINVAL;
	gce = of_parse_phandle(dev->of_node, "mediatek,gce-client-reg", 0);
	if (!gce)
		return -EINVAL;
	rc = of_device_is_available(gce) && of_device_is_compatible(gce, "mediatek,mt6785-gce");
	of_node_put(gce);
	if (!rc)
		return -ENODEV;
	rc = cmdq_dev_get_client_reg(dev, &p->cmdq, 0);
	if (rc)
		return rc;
	if (!pq_window(res->start, resource_size(res), addr, p->cmdq.offset,
		       p->cmdq.size, p->cmdq.subsys))
		return -EINVAL;
	p->regs = devm_ioremap_resource(dev, res);
	if (IS_ERR(p->regs))
		return PTR_ERR(p->regs);
	p->clk = devm_clk_get(dev, NULL);
	if (IS_ERR(p->clk))
		return PTR_ERR(p->clk);
	p->aal = addr == 0x14010000;
	platform_set_drvdata(pdev, p);
	pm_runtime_enable(dev);
	rc = component_add(dev, &pq_ops);
	if (rc)
		pm_runtime_disable(dev);
	return rc;
}

static int pq_remove(struct platform_device *pdev)
{
	component_del(&pdev->dev, &pq_ops);
	pm_runtime_disable(&pdev->dev);
	return 0;
}

struct platform_driver mt6785_pq_driver = {
	.probe = pq_probe, .remove = pq_remove,
	.driver = { .name = "mt6785-pq-relay", .of_match_table = pq_ids },
};
