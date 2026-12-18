// SPDX-License-Identifier: GPL-2.0-only
/*
 * MediaTek MT6785 (begonia) MIPI Tx D-PHY / PLL.
 *
 * Standalone driver for the 5.15 tree.  Hardware values come from the vendor
 * MT6785 display driver:
 *   drivers/misc/mediatek/video/mt6785/dispsys/ddp_reg_mipi.h
 *   drivers/misc/mediatek/video/mt6785/dispsys/ddp_dsi.c (DSI_DPHY_clk_setting,
 *                                                        _dsi_get_pcw)
 * No calibration (efuse rt_code) tuning is performed; the vendor driver uses
 * fixed register values for this SoC in the main DSI clock path.
 */
#include <linux/clk.h>
#include <linux/clk-provider.h>
#include <linux/delay.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/of_device.h>
#include <linux/phy/phy.h>
#include <linux/platform_device.h>

#define MT6785_MIPI_TX_MIN_RATE	125000000UL
#define MT6785_MIPI_TX_MAX_RATE	2500000000UL
#define MT6785_MIPI_TX_REF_RATE	26000000UL

#define DSI_LANE_CON			0x00c
#define DSI_VOLTAGE_SEL			0x010
#define DSI_PLL_PWR			0x028
#define DSI_PLL_CON0			0x02c
#define DSI_PLL_CON1			0x030
#define DSI_PLL_CON2			0x034
#define DSI_PLL_CON3			0x038
#define DSI_PLL_CON4			0x03c
#define DSI_SW_CTRL_CON4		0x060

#define DSI_D2_BASE			0x100
#define DSI_D0_BASE			0x200
#define DSI_CK_BASE			0x300
#define DSI_D1_BASE			0x400
#define DSI_D3_BASE			0x500
#define DSI_CKMODE_EN_OFF		0x028
#define DSI_SW_CTL_EN_OFF		0x044
#define DSI_LPTX_PRE_OE_OFF		0x048
#define DSI_LPTX_OE_OFF			0x04c
#define DSI_DP_OFF			0x050
#define DSI_DN_OFF			0x054
#define DSI_HSTX_PRE_OE_OFF		0x05c
#define DSI_HSTX_OE_OFF			0x060
#define DSI_HSTX_RDY_OFF		0x064

#define DSI_CK_CKMODE_EN		BIT(0)
#define DSI_CK_CKMODE_EN_OFF		0x028
#define DSI_SW_CTL_EN			BIT(0)
#define DSI_SW_ANA_CK_EN		BIT(8)
#define AD_DSI_PLL_SDM_PWR_ON		BIT(0)
#define AD_DSI_PLL_SDM_ISO_EN		BIT(1)
#define RG_DSI_PLL_EN			BIT(4)
#define RG_DSI_PLL_POSDIV		GENMASK(10, 8)
#define RG_DSI_PLL_SSC_EN		BIT(1)

struct mt6785_mipi_tx {
	struct device *dev;
	void __iomem *regs;
	struct clk *ref_clk;
	struct clk *pll;
	struct clk_hw pll_hw;
	unsigned long data_rate;
};

static inline struct mt6785_mipi_tx *hw_to_mt6785(struct clk_hw *hw)
{
	return container_of(hw, struct mt6785_mipi_tx, pll_hw);
}

static void mt6785_mipi_rmw(struct mt6785_mipi_tx *mt, u32 off, u32 mask,
			    u32 val)
{
	u32 v = readl(mt->regs + off);

	v = (v & ~mask) | (val & mask);
	writel(v, mt->regs + off);
}

static void mt6785_mipi_clear(struct mt6785_mipi_tx *mt, u32 off, u32 bits)
{
	mt6785_mipi_rmw(mt, off, bits, 0);
}

static void mt6785_mipi_set(struct mt6785_mipi_tx *mt, u32 off, u32 bits)
{
	mt6785_mipi_rmw(mt, off, bits, bits);
}

/* Vendor _dsi_get_pcw(): fractional PLL divider for a Mbps data rate. */
static u32 mt6785_dsi_get_pcw(unsigned int mbps, unsigned int ratio)
{
	unsigned int pcw = mbps * ratio;
	unsigned int pcw_floor = pcw % 26;
	unsigned int pcw_frac = pcw / 26;
	u32 val;

	val = ((pcw_frac & 0xff) << 24);
	val |= (((256 * pcw_floor / 26) & 0xff) << 16);
	val |= (((256 * ((256 * pcw_floor) % 26) / 26) & 0xff) << 8);
	val |= ((256 * ((256 * ((256 * pcw_floor) % 26)) % 26) / 26) & 0xff);
	return val;
}

static int mt6785_mipi_tx_pll_enable(struct clk_hw *hw)
{
	struct mt6785_mipi_tx *mt = hw_to_mt6785(hw);
	unsigned long rate = mt->data_rate;
	unsigned int mbps, ratio, posdiv;
	u32 pcw;

	if (!rate)
		rate = clk_get_rate(mt->ref_clk);

	if (rate < MT6785_MIPI_TX_MIN_RATE || rate > MT6785_MIPI_TX_MAX_RATE)
		return -EINVAL;

	mbps = rate / 1000000;
	if (mbps >= 2000) {
		ratio = 1;
		posdiv = 0;
	} else if (mbps >= 1000) {
		ratio = 2;
		posdiv = 1;
	} else if (mbps >= 500) {
		ratio = 4;
		posdiv = 2;
	} else if (mbps > 250) {
		ratio = 8;
		posdiv = 3;
	} else if (mbps >= 125) {
		ratio = 16;
		posdiv = 4;
	} else {
		return -EINVAL;
	}

	/*
	 * Vendor DSI_DPHY_clk_setting(enable) with lane_swap_en = 0:
	 * CK_CKMODE_EN = 1 selects the normal clock-lane mapping.
	 */
	mt6785_mipi_set(mt, DSI_CK_BASE + DSI_CK_CKMODE_EN_OFF,
			DSI_CK_CKMODE_EN);
	/* Vendor DSI_DPHY_clk_setting(enable): analog + high-speed lanes. */
	writel(0x00ff12e0, mt->regs + DSI_PLL_CON4);
	writel(0x3fff0180, mt->regs + DSI_LANE_CON);
	udelay(500);
	writel(0x3fff0080, mt->regs + DSI_LANE_CON);

	mt6785_mipi_clear(mt, DSI_D2_BASE + DSI_SW_CTL_EN_OFF, DSI_SW_CTL_EN);
	mt6785_mipi_clear(mt, DSI_D1_BASE + DSI_SW_CTL_EN_OFF, DSI_SW_CTL_EN);
	mt6785_mipi_clear(mt, DSI_D0_BASE + DSI_SW_CTL_EN_OFF, DSI_SW_CTL_EN);
	mt6785_mipi_clear(mt, DSI_CK_BASE + DSI_SW_CTL_EN_OFF, DSI_SW_CTL_EN);
	mt6785_mipi_clear(mt, DSI_D3_BASE + DSI_SW_CTL_EN_OFF, DSI_SW_CTL_EN);

	/* Power on PLL analog domain: SDM power first, then release ISO. */
	mt6785_mipi_set(mt, DSI_PLL_PWR, AD_DSI_PLL_SDM_PWR_ON);
	udelay(2);
	mt6785_mipi_clear(mt, DSI_PLL_PWR, AD_DSI_PLL_SDM_ISO_EN);

	/* SSC is disabled by the panel (vendor ssc_disable = 1). */
	mt6785_mipi_clear(mt, DSI_PLL_CON2, RG_DSI_PLL_SSC_EN);
	pcw = mt6785_dsi_get_pcw(mbps, ratio);
	writel(pcw, mt->regs + DSI_PLL_CON0);
	mt6785_mipi_rmw(mt, DSI_PLL_CON1, RG_DSI_PLL_POSDIV,
			posdiv << 8);
	mt6785_mipi_set(mt, DSI_PLL_CON1, RG_DSI_PLL_EN);
	udelay(50);
	mt6785_mipi_set(mt, DSI_SW_CTRL_CON4, DSI_SW_ANA_CK_EN);

	dev_dbg(mt->dev, "MT6785 MIPI TX enabled: rate=%lu mbps=%u ratio=%u posdiv=%u pcw=%#x\n",
		rate, mbps, ratio, posdiv, pcw);
	return 0;
}

static void mt6785_mipi_tx_pll_disable(struct clk_hw *hw)
{
	static const u32 lane_bases[] = {
		DSI_D2_BASE, DSI_D0_BASE, DSI_CK_BASE, DSI_D1_BASE, DSI_D3_BASE,
	};
	struct mt6785_mipi_tx *mt = hw_to_mt6785(hw);
	size_t i;

	/* Vendor DSI_DPHY_clk_switch(false), dsi_idle_flg == 0 path. */
	mt6785_mipi_clear(mt, DSI_PLL_CON1, RG_DSI_PLL_EN);
	mt6785_mipi_clear(mt, DSI_SW_CTRL_CON4, DSI_SW_ANA_CK_EN);
	mt6785_mipi_set(mt, DSI_PLL_PWR, AD_DSI_PLL_SDM_ISO_EN);
	mt6785_mipi_clear(mt, DSI_PLL_PWR, AD_DSI_PLL_SDM_PWR_ON);

	for (i = 0; i < ARRAY_SIZE(lane_bases); i++) {
		u32 b = lane_bases[i];

		/* Drop LPTX controls: PRE_OE, OE, DP, DN = 0. */
		mt6785_mipi_clear(mt, b + DSI_LPTX_PRE_OE_OFF, BIT(0));
		mt6785_mipi_clear(mt, b + DSI_LPTX_OE_OFF, BIT(0));
		mt6785_mipi_clear(mt, b + DSI_DP_OFF, BIT(0));
		mt6785_mipi_clear(mt, b + DSI_DN_OFF, BIT(0));
		/* Switch ON each lane (vendor writes FLD_*_SW_CTL_EN = 1). */
		mt6785_mipi_set(mt, b + DSI_SW_CTL_EN_OFF, DSI_SW_CTL_EN);
	}
	/* step 2: BG_LPF_EN=0,TIEL_SEL=1 then BG_CORE_EN=0 (power down). */
	writel(0x3fff0180, mt->regs + DSI_LANE_CON);
	writel(0x3fff0100, mt->regs + DSI_LANE_CON);
}

static int mt6785_mipi_tx_set_rate(struct clk_hw *hw, unsigned long rate,
				   unsigned long parent_rate)
{
	struct mt6785_mipi_tx *mt = hw_to_mt6785(hw);

	mt->data_rate = rate;
	return 0;
}

static unsigned long mt6785_mipi_tx_recalc_rate(struct clk_hw *hw,
						unsigned long parent_rate)
{
	struct mt6785_mipi_tx *mt = hw_to_mt6785(hw);

	return mt->data_rate ? mt->data_rate : parent_rate;
}

static long mt6785_mipi_tx_round_rate(struct clk_hw *hw, unsigned long rate,
				      unsigned long *parent_rate)
{
	return clamp_val(rate, MT6785_MIPI_TX_MIN_RATE,
			 MT6785_MIPI_TX_MAX_RATE);
}

static const struct clk_ops mt6785_mipi_tx_pll_ops = {
	.enable = mt6785_mipi_tx_pll_enable,
	.disable = mt6785_mipi_tx_pll_disable,
	.recalc_rate = mt6785_mipi_tx_recalc_rate,
	.round_rate = mt6785_mipi_tx_round_rate,
	.set_rate = mt6785_mipi_tx_set_rate,
};

static int mt6785_mipi_tx_power_on(struct phy *phy)
{
	struct mt6785_mipi_tx *mt = phy_get_drvdata(phy);
	int ret;

	/* clk enable runs the PLL and D-PHY lane bring-up sequence. */
	ret = clk_prepare_enable(mt->pll);
	if (ret)
		return ret;
	return 0;
}

static int mt6785_mipi_tx_power_off(struct phy *phy)
{
	struct mt6785_mipi_tx *mt = phy_get_drvdata(phy);

	clk_disable_unprepare(mt->pll);
	return 0;
}

static const struct phy_ops mt6785_mipi_tx_ops = {
	.power_on = mt6785_mipi_tx_power_on,
	.power_off = mt6785_mipi_tx_power_off,
	.owner = THIS_MODULE,
};

static int mt6785_mipi_tx_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct mt6785_mipi_tx *mt;
	struct clk_init_data init = {};
	struct phy_provider *provider;
	struct phy *phy;
	const char *parent_name;
	const char *clk_name;
	int ret;

	mt = devm_kzalloc(dev, sizeof(*mt), GFP_KERNEL);
	if (!mt)
		return -ENOMEM;
	mt->dev = dev;

	mt->regs = devm_platform_ioremap_resource(pdev, 0);
	if (IS_ERR(mt->regs))
		return PTR_ERR(mt->regs);

	mt->ref_clk = devm_clk_get(dev, NULL);
	if (IS_ERR(mt->ref_clk)) {
		ret = PTR_ERR(mt->ref_clk);
		if (ret != -EPROBE_DEFER)
			dev_err(dev, "failed to get MIPI TX reference clock: %d\n", ret);
		return ret;
	}

	ret = of_property_read_string(dev->of_node, "clock-output-names",
				      &clk_name);
	if (ret) {
		dev_err(dev, "missing clock-output-names: %d\n", ret);
		return ret;
	}

	parent_name = __clk_get_name(mt->ref_clk);
	init.name = clk_name;
	init.ops = &mt6785_mipi_tx_pll_ops;
	init.parent_names = &parent_name;
	init.num_parents = 1;
	init.flags = CLK_SET_RATE_GATE;
	mt->pll_hw.init = &init;

	mt->pll = devm_clk_register(dev, &mt->pll_hw);
	if (IS_ERR(mt->pll)) {
		ret = PTR_ERR(mt->pll);
		dev_err(dev, "failed to register MIPI TX PLL clock: %d\n", ret);
		return ret;
	}
	mt->data_rate = clk_get_rate(mt->ref_clk);

	phy = devm_phy_create(dev, NULL, &mt6785_mipi_tx_ops);
	if (IS_ERR(phy)) {
		ret = PTR_ERR(phy);
		dev_err(dev, "failed to create MIPI TX PHY: %d\n", ret);
		return ret;
	}
	phy_set_drvdata(phy, mt);

	provider = devm_of_phy_provider_register(dev, of_phy_simple_xlate);
	if (IS_ERR(provider))
		return PTR_ERR(provider);

	platform_set_drvdata(pdev, mt);

	ret = of_clk_add_provider(dev->of_node, of_clk_src_simple_get, mt->pll);
	if (ret) {
		dev_err(dev, "failed to register MIPI TX clock provider: %d\n", ret);
		return ret;
	}
	return 0;
}

static int mt6785_mipi_tx_remove(struct platform_device *pdev)
{
	of_clk_del_provider(pdev->dev.of_node);
	return 0;
}

static const struct of_device_id mt6785_mipi_tx_of_match[] = {
	{ .compatible = "mediatek,mt6785-mipi-tx" },
	{ }
};
MODULE_DEVICE_TABLE(of, mt6785_mipi_tx_of_match);

static struct platform_driver mt6785_mipi_tx_driver = {
	.probe = mt6785_mipi_tx_probe,
	.remove = mt6785_mipi_tx_remove,
	.driver = {
		.name = "mediatek-mt6785-mipi-tx",
		.of_match_table = mt6785_mipi_tx_of_match,
	},
};
module_platform_driver(mt6785_mipi_tx_driver);

MODULE_DESCRIPTION("MediaTek MT6785 MIPI Tx D-PHY driver");
MODULE_LICENSE("GPL v2");
