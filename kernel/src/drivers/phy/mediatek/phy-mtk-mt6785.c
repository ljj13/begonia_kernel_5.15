// SPDX-License-Identifier: GPL-2.0
/*
 * MediaTek MT6785 USB PHY driver (port 0, MT_PHY_V2 register layout).
 *
 * Ported from the vendor 4.14 driver drivers/phy/mediatek/phy-mtk-mt6785.c
 * (which used the vendor private mtk_phy framework) to a standalone generic
 * PHY driver for the 5.15 GKI kernel.  Only the init / power-on / power-off
 * register sequences needed for USB2.0 device mode bring-up are kept; the
 * vendor-only efuse helper (get_devinfo_with_index) is not available in the
 * GKI kernel, so phy_efuse_settings() is omitted.
 *
 * Copyright (C) 2017 MediaTek Inc.
 */

#include <linux/clk.h>
#include <linux/begonia_boot_state.h>
#include <linux/delay.h>
#include <linux/io.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/phy/phy.h>

struct mt6785_usb_phy {
	struct device *dev;
	void __iomem *phy_base;
	void __iomem *port_base;
	void __iomem *sif_misc;
	void __iomem *sif_fmreg;
	void __iomem *sif_u2phy_com;
	void __iomem *sif_spllc;
	void __iomem *sif_chip;
	void __iomem *sif_u3phyd;
	void __iomem *sif_u3phyd_bank2;
	void __iomem *sif_u3phya;
	void __iomem *sif_u3phya_da;
	struct clk *clk;
	struct mutex lock;
	int clk_count;
	struct phy *phy;
	u32 u2_vrt_ref;
	u32 u2_term_ref;
	u32 u2_enhance;
	bool tuning_inited;
};

#define MTK_USB_PHY_BASE		(phy->phy_base)
#define MTK_USB_PHY_PORT_BASE		(phy->port_base)
#define MTK_USB_PHY_MISC_BASE		(phy->sif_misc)
#define MTK_USB_PHY_FMREG_BASE		(phy->sif_fmreg)
#define MTK_USB_PHY_SPLLC_BASE		(phy->sif_spllc)
#define MTK_USB_PHY_U2_BASE		(phy->sif_u2phy_com)
#define MTK_USB_PHY_CHIP_BASE		(phy->sif_chip)
#define MTK_USB_PHY_U3PHYD_BASE		(phy->sif_u3phyd)
#define MTK_USB_PHY_B2_BASE		(phy->sif_u3phyd_bank2)
#define MTK_USB_PHY_PHYA_BASE		(phy->sif_u3phya)
#define MTK_USB_PHY_PHYA_DA_BASE	(phy->sif_u3phya_da)

#include "phy-mtk-mt6785-regs.h"

static void u3phy_write32(void __iomem *addr, int offset, int mask, int value)
{
	u32 cur = readl(addr);
	u32 val = (cur & ~(u32)mask) | (((u32)value << offset) & (u32)mask);

	writel(val, addr);
}

static u32 u3phy_read32(void __iomem *addr)
{
	return readl(addr);
}

static int mt6785_phy_clk_on(struct mt6785_usb_phy *phy)
{
	int ret = 0;

	if (!phy->clk)
		return 0;
	mutex_lock(&phy->lock);
	if (phy->clk_count == 0) {
		ret = clk_prepare_enable(phy->clk);
		if (ret) {
			mutex_unlock(&phy->lock);
			return ret;
		}
	}
	phy->clk_count++;
	mutex_unlock(&phy->lock);
	return ret;
}

static void mt6785_phy_clk_off(struct mt6785_usb_phy *phy)
{
	if (!phy->clk)
		return;
	mutex_lock(&phy->lock);
	if (phy->clk_count > 0) {
		phy->clk_count--;
		if (phy->clk_count == 0)
			clk_disable_unprepare(phy->clk);
	}
	mutex_unlock(&phy->lock);
}

static void phy_advance_settings(struct mt6785_usb_phy *phy)
{
	/* RG_SSUSB_TX_EIDLE_CM, PHYA+0x20[31:28] = 4'b1000 */
	u3phy_write32((MTK_USB_PHY_PHYA_BASE + 0x20), 28, (0xf << 28), 0x8);
	/* rg_ssusb_cdr_bir_ltr, U3PHYD+0x5c[20:16] = 5'b01101 */
	u3phy_write32((MTK_USB_PHY_U3PHYD_BASE + 0x5c), 16, (0x1f << 16), 0xd);
}

static int phy_slew_rate_calibration(struct mt6785_usb_phy *phy)
{
	int i, fm_out = 0, tmp, ret = 0;

	/* enable USB ring oscillator */
	u3phy_write32(U3D_USBPHYACR5, RG_USB20_HSTX_SRCAL_EN_OFST,
		      RG_USB20_HSTX_SRCAL_EN, 1);
	udelay(1);

	/* enable free run clock */
	u3phy_write32(RG_SSUSB_SIFSLV_FMMONR1, RG_FRCK_EN_OFST,
		      RG_FRCK_EN, 0x1);
	/* setting cyclecnt */
	u3phy_write32(RG_SSUSB_SIFSLV_FMCR0, RG_CYCLECNT_OFST,
		      RG_CYCLECNT, 0x400);
	/* enable frequency meter */
	u3phy_write32(RG_SSUSB_SIFSLV_FMCR0, RG_FREQDET_EN_OFST,
		      RG_FREQDET_EN, 0x1);
	mdelay(1);

	/* wait for FM detection done, 10ms timeout */
	for (i = 0; i < 10; i++) {
		fm_out = u3phy_read32(RG_SSUSB_SIFSLV_FMMONR0);
		if (fm_out) {
			ret = 0;
			break;
		}
		ret = 1;
		mdelay(1);
	}
	u3phy_write32(RG_SSUSB_SIFSLV_FMCR0, RG_FREQDET_EN_OFST,
		      RG_FREQDET_EN, 0);
	u3phy_write32(RG_SSUSB_SIFSLV_FMMONR1, RG_FRCK_EN_OFST,
		      RG_FRCK_EN, 0);
	if (fm_out == 0) {
		u3phy_write32(U3D_USBPHYACR5, RG_USB20_HSTX_SRCTRL_OFST,
			      RG_USB20_HSTX_SRCTRL, 0x4);
		ret = 1;
	} else {
		tmp = (1024 * U3D_PHY_REF_CK * U2_SR_COEF) / (fm_out * 1000);
		u3phy_write32(U3D_USBPHYACR5, RG_USB20_HSTX_SRCTRL_OFST,
			      RG_USB20_HSTX_SRCTRL, tmp);
	}
	u3phy_write32(U3D_USBPHYACR5, RG_USB20_HSTX_SRCAL_EN_OFST,
		      RG_USB20_HSTX_SRCAL_EN, 0);
	return ret;
}

#define VAL_MAX_WIDTH_2 0x3
#define VAL_MAX_WIDTH_3 0x7
static void usb_phy_tuning(struct mt6785_usb_phy *phy)
{
	struct device_node *of_node;

	if (!phy->tuning_inited) {
		phy->u2_vrt_ref = 6;
		phy->u2_term_ref = 6;
		phy->u2_enhance = 1;
		of_node = of_find_compatible_node(NULL, NULL,
						  "mediatek,phy_tuning");
		if (of_node) {
			of_property_read_u32(of_node, "u2_vrt_ref",
					     &phy->u2_vrt_ref);
			of_property_read_u32(of_node, "u2_term_ref",
					     &phy->u2_term_ref);
			of_property_read_u32(of_node, "u2_enhance",
					     &phy->u2_enhance);
			of_node_put(of_node);
		}
		phy->tuning_inited = true;
		dev_info(phy->dev,
			 "u2_vrt_ref:%u, u2_term_ref:%u, u2_enhance:%u\n",
			 phy->u2_vrt_ref, phy->u2_term_ref,
			 phy->u2_enhance);
	}
	if (phy->u2_vrt_ref <= VAL_MAX_WIDTH_3)
		u3phy_write32(U3D_USBPHYACR1, RG_USB20_VRT_VREF_SEL_OFST,
			      RG_USB20_VRT_VREF_SEL, phy->u2_vrt_ref);
	if (phy->u2_term_ref <= VAL_MAX_WIDTH_3)
		u3phy_write32(U3D_USBPHYACR1, RG_USB20_TERM_VREF_SEL_OFST,
			      RG_USB20_TERM_VREF_SEL, phy->u2_term_ref);
	if (phy->u2_enhance <= VAL_MAX_WIDTH_2)
		u3phy_write32(U3D_USBPHYACR6, RG_USB20_PHY_REV_6_OFST,
			      RG_USB20_PHY_REV_6, phy->u2_enhance);
}

static int phy_init_soc(struct mt6785_usb_phy *phy)
{
	int ret;

	ret = mt6785_phy_clk_on(phy);
	if (ret) {
		dev_err(phy->dev, "failed to enable phy clock: %d\n", ret);
		return ret;
	}
	udelay(250);

	u3phy_write32(U3D_USB30_PHYA_REG1, RG_SSUSB_VUSB10_ON_OFST,
		      RG_SSUSB_VUSB10_ON, 1);

	/* switch to USB function (system register, force ip into usb mode) */
	u3phy_write32(U3D_U2PHYDTM0, FORCE_UART_EN_OFST, FORCE_UART_EN, 0);
	u3phy_write32(U3D_U2PHYDTM1, RG_UART_EN_OFST, RG_UART_EN, 0);
	u3phy_write32(U3D_U2PHYACR4, RG_USB20_GPIO_CTL_OFST,
		      RG_USB20_GPIO_CTL, 0);
	u3phy_write32(U3D_U2PHYACR4, USB20_GPIO_MODE_OFST,
		      USB20_GPIO_MODE, 0);
	u3phy_write32(U3D_U2PHYDTM0, RG_UART_MODE_OFST, RG_UART_MODE, 0);
	u3phy_write32(U3D_USBPHYACR6, RG_USB20_BC11_SW_EN_OFST,
		      RG_USB20_BC11_SW_EN, 0);
	u3phy_write32(U3D_U2PHYACR4, RG_USB20_DP_100K_MODE_OFST,
		      RG_USB20_DP_100K_MODE, 1);
	u3phy_write32(U3D_U2PHYACR4, USB20_DP_100K_EN_OFST,
		      USB20_DP_100K_EN, 0);
	u3phy_write32(U3D_U2PHYACR4, RG_USB20_DM_100K_EN_OFST,
		      RG_USB20_DM_100K_EN, 0);
	u3phy_write32(U3D_USBPHYACR6, RG_USB20_OTG_VBUSCMP_EN_OFST,
		      RG_USB20_OTG_VBUSCMP_EN, 0);
	u3phy_write32(U3D_U2PHYDTM0, FORCE_SUSPENDM_OFST,
		      FORCE_SUSPENDM, 0);

	udelay(800);

	u3phy_write32(U3D_U2PHYDTM1, FORCE_VBUSVALID_OFST,
		      FORCE_VBUSVALID, 1);
	u3phy_write32(U3D_U2PHYDTM1, FORCE_AVALID_OFST, FORCE_AVALID, 1);
	u3phy_write32(U3D_U2PHYDTM1, FORCE_SESSEND_OFST, FORCE_SESSEND, 1);

	mt6785_phy_clk_off(phy);
	return 0;
}

static void phy_savecurrent(struct mt6785_usb_phy *phy)
{
	u3phy_write32(U3D_U2PHYDTM0, FORCE_UART_EN_OFST, FORCE_UART_EN, 0);
	u3phy_write32(U3D_U2PHYDTM1, RG_UART_EN_OFST, RG_UART_EN, 0);
	u3phy_write32(U3D_U2PHYACR4, RG_USB20_GPIO_CTL_OFST,
		      RG_USB20_GPIO_CTL, 0);
	u3phy_write32(U3D_U2PHYACR4, USB20_GPIO_MODE_OFST,
		      USB20_GPIO_MODE, 0);
	u3phy_write32(U3D_USBPHYACR6, RG_USB20_BC11_SW_EN_OFST,
		      RG_USB20_BC11_SW_EN, 0);
	u3phy_write32(U3D_U2PHYDTM0, RG_SUSPENDM_OFST, RG_SUSPENDM, 1);
	u3phy_write32(U3D_U2PHYDTM0, FORCE_SUSPENDM_OFST, FORCE_SUSPENDM, 1);
	udelay(2000);
	u3phy_write32(U3D_U2PHYDTM0, RG_DPPULLDOWN_OFST, RG_DPPULLDOWN, 1);
	u3phy_write32(U3D_U2PHYDTM0, RG_DMPULLDOWN_OFST, RG_DMPULLDOWN, 1);
	u3phy_write32(U3D_U2PHYDTM0, RG_XCVRSEL_OFST, RG_XCVRSEL, 0x1);
	u3phy_write32(U3D_U2PHYDTM0, RG_TERMSEL_OFST, RG_TERMSEL, 1);
	u3phy_write32(U3D_U2PHYDTM0, RG_DATAIN_OFST, RG_DATAIN, 0);
	u3phy_write32(U3D_U2PHYDTM0, FORCE_DP_PULLDOWN_OFST,
		      FORCE_DP_PULLDOWN, 1);
	u3phy_write32(U3D_U2PHYDTM0, FORCE_DM_PULLDOWN_OFST,
		      FORCE_DM_PULLDOWN, 1);
	u3phy_write32(U3D_U2PHYDTM0, FORCE_XCVRSEL_OFST, FORCE_XCVRSEL, 1);
	u3phy_write32(U3D_U2PHYDTM0, FORCE_TERMSEL_OFST, FORCE_TERMSEL, 1);
	u3phy_write32(U3D_U2PHYDTM0, FORCE_DATAIN_OFST, FORCE_DATAIN, 1);
	udelay(800);
	u3phy_write32(U3D_U2PHYDTM0, RG_SUSPENDM_OFST, RG_SUSPENDM, 0);
	udelay(1);
	u3phy_write32(U3D_U2PHYDTM1, RG_VBUSVALID_OFST, RG_VBUSVALID, 0);
	u3phy_write32(U3D_U2PHYDTM1, RG_AVALID_OFST, RG_AVALID, 0);
	u3phy_write32(U3D_U2PHYDTM1, RG_SESSEND_OFST, RG_SESSEND, 1);
	u3phy_write32(U3D_USB30_PHYA_REG1, RG_SSUSB_VUSB10_ON_OFST,
		      RG_SSUSB_VUSB10_ON, 1);
	udelay(10);
	mt6785_phy_clk_off(phy);
}

static int phy_recover(struct mt6785_usb_phy *phy)
{
	int ret;

	ret = mt6785_phy_clk_on(phy);
	if (ret) {
		dev_err(phy->dev, "failed to enable phy clock: %d\n", ret);
		return ret;
	}
	udelay(250);
	u3phy_write32(U3D_USB30_PHYA_REG1, RG_SSUSB_VUSB10_ON_OFST,
		      RG_SSUSB_VUSB10_ON, 1);

	u3phy_write32(U3D_U2PHYDTM0, FORCE_UART_EN_OFST, FORCE_UART_EN, 0);
	u3phy_write32(U3D_U2PHYDTM1, RG_UART_EN_OFST, RG_UART_EN, 0);
	u3phy_write32(U3D_U2PHYACR4, RG_USB20_GPIO_CTL_OFST,
		      RG_USB20_GPIO_CTL, 0);
	u3phy_write32(U3D_U2PHYACR4, USB20_GPIO_MODE_OFST,
		      USB20_GPIO_MODE, 0);

	u3phy_write32(U3D_U2PHYDTM0, FORCE_SUSPENDM_OFST, FORCE_SUSPENDM, 0);
	u3phy_write32(U3D_U2PHYDTM0, RG_DPPULLDOWN_OFST, RG_DPPULLDOWN, 0);
	u3phy_write32(U3D_U2PHYDTM0, RG_DMPULLDOWN_OFST, RG_DMPULLDOWN, 0);
	u3phy_write32(U3D_U2PHYDTM0, RG_XCVRSEL_OFST, RG_XCVRSEL, 0);
	u3phy_write32(U3D_U2PHYDTM0, RG_TERMSEL_OFST, RG_TERMSEL, 0);
	u3phy_write32(U3D_U2PHYDTM0, RG_DATAIN_OFST, RG_DATAIN, 0);
	u3phy_write32(U3D_U2PHYDTM0, FORCE_DP_PULLDOWN_OFST,
		      FORCE_DP_PULLDOWN, 0);
	u3phy_write32(U3D_U2PHYDTM0, FORCE_DM_PULLDOWN_OFST,
		      FORCE_DM_PULLDOWN, 0);
	u3phy_write32(U3D_U2PHYDTM0, FORCE_XCVRSEL_OFST, FORCE_XCVRSEL, 0);
	u3phy_write32(U3D_U2PHYDTM0, FORCE_TERMSEL_OFST, FORCE_TERMSEL, 0);
	u3phy_write32(U3D_U2PHYDTM0, FORCE_DATAIN_OFST, FORCE_DATAIN, 0);
	u3phy_write32(U3D_USBPHYACR6, RG_USB20_BC11_SW_EN_OFST,
		      RG_USB20_BC11_SW_EN, 0);
	udelay(800);

	u3phy_write32(U3D_U2PHYDTM1, RG_VBUSVALID_OFST, RG_VBUSVALID, 1);
	u3phy_write32(U3D_U2PHYDTM1, RG_AVALID_OFST, RG_AVALID, 1);
	u3phy_write32(U3D_U2PHYDTM1, RG_SESSEND_OFST, RG_SESSEND, 0);

	/* vendor phy_efuse_settings() (get_devinfo_with_index) omitted */
	u3phy_write32(U3D_USBPHYACR6, RG_USB20_DISCTH_OFST,
		      RG_USB20_DISCTH, 0xF);
	usb_phy_tuning(phy);
	phy_advance_settings(phy);
	phy_slew_rate_calibration(phy);
	/* keep the clock enabled until power_off/exit */
	return 0;
}

static int mt6785_usb_phy_init(struct phy *gphy)
{
	struct mt6785_usb_phy *phy = phy_get_drvdata(gphy);
	int ret = phy_init_soc(phy);

	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_USB_PHY,
			       ret ? BEGONIA_BOOT_FAILED : BEGONIA_BOOT_READY,
			       ret, "phy init %s (%d)",
			       ret ? "failed" : "ok", ret);
	begonia_boot_state_msg("USB PHY init %s (%d)",
			       ret ? "failed" : "ok", ret);
	dev_info(phy->dev, "init %s\n", ret ? "failed" : "done");
	return ret;
}

static int mt6785_usb_phy_exit(struct phy *gphy)
{
	struct mt6785_usb_phy *phy = phy_get_drvdata(gphy);

	mt6785_phy_clk_off(phy);
	dev_info(phy->dev, "exit done\n");
	return 0;
}

static int mt6785_usb_phy_power_on(struct phy *gphy)
{
	struct mt6785_usb_phy *phy = phy_get_drvdata(gphy);
	int ret = phy_recover(phy);

	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_USB_PHY,
			       ret ? BEGONIA_BOOT_FAILED : BEGONIA_BOOT_READY,
			       ret, "power_on %s (%d)",
			       ret ? "failed" : "ok", ret);
	begonia_boot_state_msg("USB PHY power_on %s (%d)",
			       ret ? "failed" : "ok", ret);
	dev_info(phy->dev, "power_on %s\n", ret ? "failed" : "done");
	return ret;
}

static int mt6785_usb_phy_power_off(struct phy *gphy)
{
	struct mt6785_usb_phy *phy = phy_get_drvdata(gphy);

	phy_savecurrent(phy);
	dev_info(phy->dev, "power_off done\n");
	return 0;
}

static const struct phy_ops mt6785_usb_phy_ops = {
	.init		= mt6785_usb_phy_init,
	.exit		= mt6785_usb_phy_exit,
	.power_on	= mt6785_usb_phy_power_on,
	.power_off	= mt6785_usb_phy_power_off,
	.owner		= THIS_MODULE,
};

static int mt6785_usb_phy_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct mt6785_usb_phy *phy;
	struct phy_provider *provider;
	int ret;

	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_USB_PHY,
			       BEGONIA_BOOT_INITIALIZING, 0,
			       "MT6785 USB PHY probe");
	phy = devm_kzalloc(dev, sizeof(*phy), GFP_KERNEL);
	if (!phy) {
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_USB_PHY,
				       BEGONIA_BOOT_FAILED, -ENOMEM,
				       "probe: alloc phy failed (%d)", -ENOMEM);
		begonia_boot_state_msg("USB PHY probe failed: alloc (%d)", -ENOMEM);
		return -ENOMEM;
	}
	phy->dev = dev;
	mutex_init(&phy->lock);

	phy->phy_base = devm_platform_ioremap_resource_byname(pdev, "sif_base");
	if (IS_ERR(phy->phy_base)) {
		ret = PTR_ERR(phy->phy_base);
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_USB_PHY,
				       BEGONIA_BOOT_FAILED, ret,
				       "probe: map sif_base failed (%d)", ret);
		begonia_boot_state_msg("USB PHY probe failed: map sif_base (%d)", ret);
		dev_err(dev, "failed to map sif_base\n");
		return ret;
	}
	/*
	 * P3-D.4.1: the vendor DT lists a second "ippc" reg range for the
	 * PHY, but this driver never reads or writes any IPPC register
	 * (verified: no ippc_base dereference exists in this file). The
	 * MTU3 controller owns that window (U3D_SSUSB_IP_PW_CTRL0/1/2,
	 * U3D_SSUSB_HW_ID, ...), so leave the resource to MTU3 and do not
	 * reserve or map it here.
	 */

	phy->clk = devm_clk_get_optional(dev, "ref_clk");
	if (IS_ERR(phy->clk)) {
		ret = PTR_ERR(phy->clk);
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_USB_PHY,
				       BEGONIA_BOOT_FAILED, ret,
				       "probe: get ref_clk failed (%d)", ret);
		begonia_boot_state_msg("USB PHY probe failed: ref_clk (%d)", ret);
		dev_err(dev, "failed to get ref_clk: %d\n", ret);
		return ret;
	}

	phy->port_base = phy->phy_base;
	phy->sif_misc = phy->port_base + 0x0000;
	phy->sif_fmreg = phy->port_base + 0x0100;
	phy->sif_u2phy_com = phy->port_base + 0x0300;
	phy->sif_spllc = phy->port_base + 0x0700;
	phy->sif_chip = phy->port_base + 0x0800;
	phy->sif_u3phyd = phy->port_base + 0x0900;
	phy->sif_u3phyd_bank2 = phy->port_base + 0x0a00;
	phy->sif_u3phya = phy->port_base + 0x0b00;
	phy->sif_u3phya_da = phy->port_base + 0x0c00;

	phy->phy = devm_phy_create(dev, NULL, &mt6785_usb_phy_ops);
	if (IS_ERR(phy->phy)) {
		ret = PTR_ERR(phy->phy);
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_USB_PHY,
				       BEGONIA_BOOT_FAILED, ret,
				       "probe: phy_create failed (%d)", ret);
		begonia_boot_state_msg("USB PHY probe failed: phy_create (%d)", ret);
		dev_err(dev, "failed to create phy\n");
		return ret;
	}
	phy_set_drvdata(phy->phy, phy);

	provider = devm_of_phy_provider_register(dev, of_phy_simple_xlate);
	if (IS_ERR(provider)) {
		ret = PTR_ERR(provider);
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_USB_PHY,
				       BEGONIA_BOOT_FAILED, ret,
				       "probe: register provider failed (%d)", ret);
		begonia_boot_state_msg("USB PHY probe failed: provider (%d)", ret);
		dev_err(dev, "failed to register phy provider\n");
		return ret;
	}
	platform_set_drvdata(pdev, phy);
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_USB_PHY,
			       BEGONIA_BOOT_READY, 0,
			       "MT6785 USB PHY probe ok (port0, v2 layout)");
	begonia_boot_state_msg("USB PHY probe ok, provider registered");
	dev_info(dev, "MT6785 USB PHY (port0, v2 layout) registered\n");
	return 0;
}

static const struct of_device_id mt6785_usb_phy_of_match[] = {
	{ .compatible = "mediatek,mt6785-phy" },
	{ },
};
MODULE_DEVICE_TABLE(of, mt6785_usb_phy_of_match);

static struct platform_driver mt6785_usb_phy_driver = {
	.probe = mt6785_usb_phy_probe,
	.driver = {
		.name = "mt6785-usb-phy",
		.of_match_table = mt6785_usb_phy_of_match,
	},
};
module_platform_driver(mt6785_usb_phy_driver);

MODULE_DESCRIPTION("MediaTek MT6785 USB PHY driver");
MODULE_LICENSE("GPL v2");
