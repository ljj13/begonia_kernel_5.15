// SPDX-License-Identifier: GPL-2.0-only
/*
 * Copyright (c) 2015 MediaTek Inc.
 */

#include <linux/begonia_panel.h>
#include <linux/mutex.h>
#include <linux/clk.h>
#include <linux/component.h>
#include <linux/iopoll.h>
#include <linux/irq.h>
#include <linux/of.h>
#include <linux/of_platform.h>
#include <linux/phy/phy.h>
#include <linux/platform_device.h>
#include <linux/reset.h>

#include <video/mipi_display.h>
#include <video/videomode.h>

#include <drm/drm_atomic_helper.h>
#include <drm/drm_bridge.h>
#include <drm/drm_bridge_connector.h>
#include <drm/drm_mipi_dsi.h>
#include <drm/drm_of.h>
#include <drm/drm_panel.h>
#include <drm/drm_print.h>
#include <drm/drm_probe_helper.h>
#include <drm/drm_simple_kms_helper.h>

#include "mtk_disp_drv.h"
#include "mtk_drm_ddp_comp.h"

#define DSI_START		0x00

#define DSI_INTEN		0x08

#define DSI_INTSTA		0x0c
#define LPRX_RD_RDY_INT_FLAG		BIT(0)
#define CMD_DONE_INT_FLAG		BIT(1)
#define TE_RDY_INT_FLAG			BIT(2)
#define VM_DONE_INT_FLAG		BIT(3)
#define EXT_TE_RDY_INT_FLAG		BIT(4)
#define DSI_BUSY			BIT(31)

#define DSI_CON_CTRL		0x10
#define DSI_RESET			BIT(0)
#define DSI_EN				BIT(1)
#define DPHY_RESET			BIT(2)

#define DSI_MODE_CTRL		0x14
#define MODE				(3)
#define CMD_MODE			0
#define SYNC_PULSE_MODE			1
#define SYNC_EVENT_MODE			2
#define BURST_MODE			3
#define FRM_MODE			BIT(16)
#define MIX_MODE			BIT(17)

#define DSI_TXRX_CTRL		0x18
#define VC_NUM				BIT(1)
#define LANE_NUM			(0xf << 2)
#define DIS_EOT				BIT(6)
#define NULL_EN				BIT(7)
#define TE_FREERUN			BIT(8)
#define EXT_TE_EN			BIT(9)
#define EXT_TE_EDGE			BIT(10)
#define MAX_RTN_SIZE			(0xf << 12)
#define HSTX_CKLP_EN			BIT(16)

#define DSI_PSCTRL		0x1c
#define DSI_PS_WC			0x3fff
#define DSI_PS_SEL			(3 << 16)
#define PACKED_PS_16BIT_RGB565		(0 << 16)
#define PACKED_PS_18BIT_RGB666		(1 << 16)
#define LOOSELY_PS_24BIT_RGB666		(2 << 16)
#define PACKED_PS_24BIT_RGB888		(3 << 16)

#define DSI_VSA_NL		0x20
#define DSI_VBP_NL		0x24
#define DSI_VFP_NL		0x28
#define DSI_VACT_NL		0x2C
#define DSI_SIZE_CON		0x38
#define DSI_HSA_WC		0x50
#define DSI_HBP_WC		0x54
#define DSI_HFP_WC		0x58

#define DSI_CMDQ_SIZE		0x60
#define CMDQ_SIZE			0x3f

#define DSI_HSTX_CKL_WC		0x64

#define DSI_RX_DATA0		0x74
#define DSI_RX_DATA1		0x78
#define DSI_RX_DATA2		0x7c
#define DSI_RX_DATA3		0x80

#define DSI_RACK		0x84
#define RACK				BIT(0)

#define DSI_PHY_LCCON		0x104
#define LC_HS_TX_EN			BIT(0)
#define LC_ULPM_EN			BIT(1)
#define LC_WAKEUP_EN			BIT(2)

#define DSI_PHY_LD0CON		0x108
#define LD0_HS_TX_EN			BIT(0)
#define LD0_ULPM_EN			BIT(1)
#define LD0_WAKEUP_EN			BIT(2)

#define DSI_PHY_TIMECON0	0x110
#define LPX				(0xff << 0)
#define HS_PREP				(0xff << 8)
#define HS_ZERO				(0xff << 16)
#define HS_TRAIL			(0xff << 24)

#define DSI_PHY_TIMECON1	0x114
#define TA_GO				(0xff << 0)
#define TA_SURE				(0xff << 8)
#define TA_GET				(0xff << 16)
#define DA_HS_EXIT			(0xff << 24)

#define DSI_PHY_TIMECON2	0x118
#define CONT_DET			(0xff << 0)
#define CLK_ZERO			(0xff << 16)
#define CLK_TRAIL			(0xff << 24)

#define DSI_PHY_TIMECON3	0x11c
#define CLK_HS_PREP			(0xff << 0)
#define CLK_HS_POST			(0xff << 8)
#define CLK_HS_EXIT			(0xff << 16)

#define DSI_VM_CMD_CON		0x130
#define VM_CMD_EN			BIT(0)
#define TS_VFP_EN			BIT(5)

#define DSI_SHADOW_DEBUG	0x190U
#define FORCE_COMMIT			BIT(0)
#define BYPASS_SHADOW			BIT(1)

#define CONFIG				(0xff << 0)
#define SHORT_PACKET			0
#define LONG_PACKET			2
#define BTA				BIT(2)
#define DATA_ID				(0xff << 8)
#define DATA_0				(0xff << 16)
#define DATA_1				(0xff << 24)

#define NS_TO_CYCLE(n, c)    ((n) / (c) + (((n) % (c)) ? 1 : 0))

#define MTK_DSI_HOST_IS_READ(type) \
	((type == MIPI_DSI_GENERIC_READ_REQUEST_0_PARAM) || \
	(type == MIPI_DSI_GENERIC_READ_REQUEST_1_PARAM) || \
	(type == MIPI_DSI_GENERIC_READ_REQUEST_2_PARAM) || \
	(type == MIPI_DSI_DCS_READ))

struct mtk_phy_timing {
	u32 lpx;
	u32 da_hs_prepare;
	u32 da_hs_zero;
	u32 da_hs_trail;

	u32 ta_go;
	u32 ta_sure;
	u32 ta_get;
	u32 da_hs_exit;

	u32 clk_hs_zero;
	u32 clk_hs_trail;

	u32 clk_hs_prepare;
	u32 clk_hs_post;
	u32 clk_hs_exit;
};

struct phy;

struct mtk_dsi_driver_data {
	const u32 reg_cmdq_off;
	bool has_shadow_ctl;
	bool has_size_ctl;
};

struct mtk_dsi {
	struct device *dev;
	struct mipi_dsi_host host;
	struct drm_encoder encoder;
	struct drm_bridge bridge;
	struct drm_bridge *next_bridge;
	struct drm_connector *connector;
	struct phy *phy;

	void __iomem *regs;

	struct clk *engine_clk;
	struct clk *digital_clk;
	struct clk *hs_clk;

	u32 data_rate;

	unsigned long mode_flags;
	enum mipi_dsi_pixel_format format;
	unsigned int lanes;
	struct videomode vm;
	struct mtk_phy_timing phy_timing;
	int refcount;
	bool enabled;
	bool lanes_ready;
#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
	int panel_irq;
#endif
	struct mutex transfer_lock;
	bool ddp_power, bridge_power, phy_fault;
	struct drm_panel *strict_panel;
	atomic_t irq_data;
	bool strict_irq;
	int engine_irq;
	wait_queue_head_t irq_wait_queue;
	const struct mtk_dsi_driver_data *driver_data;
};

static inline struct mtk_dsi *bridge_to_dsi(struct drm_bridge *b)
{
	return container_of(b, struct mtk_dsi, bridge);
}

static inline struct mtk_dsi *host_to_dsi(struct mipi_dsi_host *h)
{
	return container_of(h, struct mtk_dsi, host);
}

static void mtk_dsi_mask(struct mtk_dsi *dsi, u32 offset, u32 mask, u32 data)
{
	u32 temp = readl(dsi->regs + offset);

	writel((temp & ~mask) | (data & mask), dsi->regs + offset);
}

static void mtk_dsi_phy_timconfig(struct mtk_dsi *dsi)
{
	u32 timcon0, timcon1, timcon2, timcon3;
	u32 data_rate_mhz = DIV_ROUND_UP(dsi->data_rate, 1000000);
	struct mtk_phy_timing *timing = &dsi->phy_timing;

	timing->lpx = (60 * data_rate_mhz / (8 * 1000)) + 1;
	timing->da_hs_prepare = (80 * data_rate_mhz + 4 * 1000) / 8000;
	timing->da_hs_zero = (170 * data_rate_mhz + 10 * 1000) / 8000 + 1 -
			     timing->da_hs_prepare;
	timing->da_hs_trail = timing->da_hs_prepare + 1;

	timing->ta_go = 4 * timing->lpx - 2;
	timing->ta_sure = timing->lpx + 2;
	timing->ta_get = 4 * timing->lpx;
	timing->da_hs_exit = 2 * timing->lpx + 1;

	timing->clk_hs_prepare = 70 * data_rate_mhz / (8 * 1000);
	timing->clk_hs_post = timing->clk_hs_prepare + 8;
	timing->clk_hs_trail = timing->clk_hs_prepare;
	timing->clk_hs_zero = timing->clk_hs_trail * 4;
	timing->clk_hs_exit = 2 * timing->clk_hs_trail;

	timcon0 = timing->lpx | timing->da_hs_prepare << 8 |
		  timing->da_hs_zero << 16 | timing->da_hs_trail << 24;
	timcon1 = timing->ta_go | timing->ta_sure << 8 |
		  timing->ta_get << 16 | timing->da_hs_exit << 24;
	timcon2 = 1 << 8 | timing->clk_hs_zero << 16 |
		  timing->clk_hs_trail << 24;
	timcon3 = timing->clk_hs_prepare | timing->clk_hs_post << 8 |
		  timing->clk_hs_exit << 16;

	writel(timcon0, dsi->regs + DSI_PHY_TIMECON0);
	writel(timcon1, dsi->regs + DSI_PHY_TIMECON1);
	writel(timcon2, dsi->regs + DSI_PHY_TIMECON2);
	writel(timcon3, dsi->regs + DSI_PHY_TIMECON3);
}

static void mtk_dsi_enable(struct mtk_dsi *dsi)
{
	mtk_dsi_mask(dsi, DSI_CON_CTRL, DSI_EN, DSI_EN);
}

static void mtk_dsi_disable(struct mtk_dsi *dsi)
{
	mtk_dsi_mask(dsi, DSI_CON_CTRL, DSI_EN, 0);
}

static void mtk_dsi_reset_engine(struct mtk_dsi *dsi)
{
	mtk_dsi_mask(dsi, DSI_CON_CTRL, DSI_RESET, DSI_RESET);
	mtk_dsi_mask(dsi, DSI_CON_CTRL, DSI_RESET, 0);
}

static void mtk_dsi_reset_dphy(struct mtk_dsi *dsi)
{
	mtk_dsi_mask(dsi, DSI_CON_CTRL, DPHY_RESET, DPHY_RESET);
	mtk_dsi_mask(dsi, DSI_CON_CTRL, DPHY_RESET, 0);
}

static void mtk_dsi_clk_ulp_mode_enter(struct mtk_dsi *dsi)
{
	mtk_dsi_mask(dsi, DSI_PHY_LCCON, LC_HS_TX_EN, 0);
	mtk_dsi_mask(dsi, DSI_PHY_LCCON, LC_ULPM_EN, 0);
}

static void mtk_dsi_clk_ulp_mode_leave(struct mtk_dsi *dsi)
{
	mtk_dsi_mask(dsi, DSI_PHY_LCCON, LC_ULPM_EN, 0);
	mtk_dsi_mask(dsi, DSI_PHY_LCCON, LC_WAKEUP_EN, LC_WAKEUP_EN);
	mtk_dsi_mask(dsi, DSI_PHY_LCCON, LC_WAKEUP_EN, 0);
}

static void mtk_dsi_lane0_ulp_mode_enter(struct mtk_dsi *dsi)
{
	mtk_dsi_mask(dsi, DSI_PHY_LD0CON, LD0_HS_TX_EN, 0);
	mtk_dsi_mask(dsi, DSI_PHY_LD0CON, LD0_ULPM_EN, 0);
}

static void mtk_dsi_lane0_ulp_mode_leave(struct mtk_dsi *dsi)
{
	mtk_dsi_mask(dsi, DSI_PHY_LD0CON, LD0_ULPM_EN, 0);
	mtk_dsi_mask(dsi, DSI_PHY_LD0CON, LD0_WAKEUP_EN, LD0_WAKEUP_EN);
	mtk_dsi_mask(dsi, DSI_PHY_LD0CON, LD0_WAKEUP_EN, 0);
}

static bool mtk_dsi_clk_hs_state(struct mtk_dsi *dsi)
{
	return readl(dsi->regs + DSI_PHY_LCCON) & LC_HS_TX_EN;
}

static void mtk_dsi_clk_hs_mode(struct mtk_dsi *dsi, bool enter)
{
	if (enter && !mtk_dsi_clk_hs_state(dsi))
		mtk_dsi_mask(dsi, DSI_PHY_LCCON, LC_HS_TX_EN, LC_HS_TX_EN);
	else if (!enter && mtk_dsi_clk_hs_state(dsi))
		mtk_dsi_mask(dsi, DSI_PHY_LCCON, LC_HS_TX_EN, 0);
}

static void mtk_dsi_set_mode(struct mtk_dsi *dsi)
{
	u32 vid_mode = CMD_MODE;

	if (dsi->mode_flags & MIPI_DSI_MODE_VIDEO) {
		if (dsi->mode_flags & MIPI_DSI_MODE_VIDEO_BURST)
			vid_mode = BURST_MODE;
		else if (dsi->mode_flags & MIPI_DSI_MODE_VIDEO_SYNC_PULSE)
			vid_mode = SYNC_PULSE_MODE;
		else
			vid_mode = SYNC_EVENT_MODE;
	}

	writel(vid_mode, dsi->regs + DSI_MODE_CTRL);
}

static void mtk_dsi_set_vm_cmd(struct mtk_dsi *dsi)
{
	mtk_dsi_mask(dsi, DSI_VM_CMD_CON, VM_CMD_EN, VM_CMD_EN);
	mtk_dsi_mask(dsi, DSI_VM_CMD_CON, TS_VFP_EN, TS_VFP_EN);
}

static void mtk_dsi_ps_control_vact(struct mtk_dsi *dsi)
{
	struct videomode *vm = &dsi->vm;
	u32 dsi_buf_bpp, ps_wc;
	u32 ps_bpp_mode;

	if (dsi->format == MIPI_DSI_FMT_RGB565)
		dsi_buf_bpp = 2;
	else
		dsi_buf_bpp = 3;

	ps_wc = vm->hactive * dsi_buf_bpp;
	ps_bpp_mode = ps_wc;

	switch (dsi->format) {
	case MIPI_DSI_FMT_RGB888:
		ps_bpp_mode |= PACKED_PS_24BIT_RGB888;
		break;
	case MIPI_DSI_FMT_RGB666:
		ps_bpp_mode |= LOOSELY_PS_24BIT_RGB666;
		break;
	case MIPI_DSI_FMT_RGB666_PACKED:
		ps_bpp_mode |= PACKED_PS_18BIT_RGB666;
		break;
	case MIPI_DSI_FMT_RGB565:
		ps_bpp_mode |= PACKED_PS_16BIT_RGB565;
		break;
	}

	writel(vm->vactive, dsi->regs + DSI_VACT_NL);
	writel(ps_bpp_mode, dsi->regs + DSI_PSCTRL);
	writel(ps_wc, dsi->regs + DSI_HSTX_CKL_WC);
}

static void mtk_dsi_rxtx_control(struct mtk_dsi *dsi)
{
	u32 tmp_reg;

	switch (dsi->lanes) {
	case 1:
		tmp_reg = 1 << 2;
		break;
	case 2:
		tmp_reg = 3 << 2;
		break;
	case 3:
		tmp_reg = 7 << 2;
		break;
	case 4:
		tmp_reg = 0xf << 2;
		break;
	default:
		tmp_reg = 0xf << 2;
		break;
	}

	if (dsi->mode_flags & MIPI_DSI_CLOCK_NON_CONTINUOUS)
		tmp_reg |= HSTX_CKLP_EN;

	if (dsi->mode_flags & MIPI_DSI_MODE_NO_EOT_PACKET)
		tmp_reg |= DIS_EOT;

	writel(tmp_reg, dsi->regs + DSI_TXRX_CTRL);
}

static void mtk_dsi_ps_control(struct mtk_dsi *dsi)
{
	u32 dsi_tmp_buf_bpp;
	u32 tmp_reg;

	switch (dsi->format) {
	case MIPI_DSI_FMT_RGB888:
		tmp_reg = PACKED_PS_24BIT_RGB888;
		dsi_tmp_buf_bpp = 3;
		break;
	case MIPI_DSI_FMT_RGB666:
		tmp_reg = LOOSELY_PS_24BIT_RGB666;
		dsi_tmp_buf_bpp = 3;
		break;
	case MIPI_DSI_FMT_RGB666_PACKED:
		tmp_reg = PACKED_PS_18BIT_RGB666;
		dsi_tmp_buf_bpp = 3;
		break;
	case MIPI_DSI_FMT_RGB565:
		tmp_reg = PACKED_PS_16BIT_RGB565;
		dsi_tmp_buf_bpp = 2;
		break;
	default:
		tmp_reg = PACKED_PS_24BIT_RGB888;
		dsi_tmp_buf_bpp = 3;
		break;
	}

	tmp_reg += dsi->vm.hactive * dsi_tmp_buf_bpp & DSI_PS_WC;
	writel(tmp_reg, dsi->regs + DSI_PSCTRL);
}

static void mtk_dsi_config_vdo_timing(struct mtk_dsi *dsi)
{
	u32 horizontal_sync_active_byte;
	u32 horizontal_backporch_byte;
	u32 horizontal_frontporch_byte;
	u32 horizontal_front_back_byte;
	u32 data_phy_cycles_byte;
	u32 dsi_tmp_buf_bpp, data_phy_cycles;
	u32 delta;
	struct mtk_phy_timing *timing = &dsi->phy_timing;

	struct videomode *vm = &dsi->vm;

	if (dsi->format == MIPI_DSI_FMT_RGB565)
		dsi_tmp_buf_bpp = 2;
	else
		dsi_tmp_buf_bpp = 3;

	writel(vm->vsync_len, dsi->regs + DSI_VSA_NL);
	writel(vm->vback_porch, dsi->regs + DSI_VBP_NL);
	writel(vm->vfront_porch, dsi->regs + DSI_VFP_NL);
	writel(vm->vactive, dsi->regs + DSI_VACT_NL);

	if (dsi->driver_data->has_size_ctl)
		writel(vm->vactive << 16 | vm->hactive,
		       dsi->regs + DSI_SIZE_CON);

	horizontal_sync_active_byte = (vm->hsync_len * dsi_tmp_buf_bpp - 10);

	if (dsi->mode_flags & MIPI_DSI_MODE_VIDEO_SYNC_PULSE)
		horizontal_backporch_byte = vm->hback_porch * dsi_tmp_buf_bpp - 10;
	else
		horizontal_backporch_byte = (vm->hback_porch + vm->hsync_len) *
					    dsi_tmp_buf_bpp - 10;

	data_phy_cycles = timing->lpx + timing->da_hs_prepare +
			  timing->da_hs_zero + timing->da_hs_exit + 3;

	delta = dsi->mode_flags & MIPI_DSI_MODE_VIDEO_BURST ? 18 : 12;
	delta += dsi->mode_flags & MIPI_DSI_MODE_NO_EOT_PACKET ? 0 : 2;

	horizontal_frontporch_byte = vm->hfront_porch * dsi_tmp_buf_bpp;
	horizontal_front_back_byte = horizontal_frontporch_byte + horizontal_backporch_byte;
	data_phy_cycles_byte = data_phy_cycles * dsi->lanes + delta;

	if (horizontal_front_back_byte > data_phy_cycles_byte) {
		horizontal_frontporch_byte -= data_phy_cycles_byte *
					      horizontal_frontporch_byte /
					      horizontal_front_back_byte;

		horizontal_backporch_byte -= data_phy_cycles_byte *
					     horizontal_backporch_byte /
					     horizontal_front_back_byte;
	} else {
		DRM_WARN("HFP + HBP less than d-phy, FPS will under 60Hz\n");
	}

	writel(horizontal_sync_active_byte, dsi->regs + DSI_HSA_WC);
	writel(horizontal_backporch_byte, dsi->regs + DSI_HBP_WC);
	writel(horizontal_frontporch_byte, dsi->regs + DSI_HFP_WC);

	mtk_dsi_ps_control(dsi);
}

static void mtk_dsi_start(struct mtk_dsi *dsi)
{
	writel(0, dsi->regs + DSI_START);
	writel(1, dsi->regs + DSI_START);
}

static void mtk_dsi_stop(struct mtk_dsi *dsi)
{
	writel(0, dsi->regs + DSI_START);
}

static void mtk_dsi_set_cmd_mode(struct mtk_dsi *dsi)
{
	writel(CMD_MODE, dsi->regs + DSI_MODE_CTRL);
}

static void mtk_dsi_set_interrupt_enable(struct mtk_dsi *dsi)
{
	u32 inten = LPRX_RD_RDY_INT_FLAG | CMD_DONE_INT_FLAG | VM_DONE_INT_FLAG;

	writel(inten, dsi->regs + DSI_INTEN);
}

static void mtk_dsi_irq_data_set(struct mtk_dsi *dsi, u32 irq_bit)
{
	atomic_or(irq_bit, &dsi->irq_data);
}

static void mtk_dsi_irq_data_clear(struct mtk_dsi *dsi, u32 irq_bit)
{
	atomic_andnot(irq_bit, &dsi->irq_data);
}

/* Keep the error outside the three hardware completion bits. */
#define MT6785_DSI_IRQ_FAULT BIT(30)

static bool mtk_dsi_irq_ready(struct mtk_dsi *dsi, u32 bits)
{
	u32 seen = atomic_read(&dsi->irq_data);

	if (!dsi->strict_irq)
		return seen & bits;
	return (seen & MT6785_DSI_IRQ_FAULT) || (seen & bits) == bits;
}

static s32 mtk_dsi_wait_for_irq_done(struct mtk_dsi *dsi, u32 irq_flag,
				     unsigned int timeout)
{
	s32 ret = 0;
	unsigned long jiffies = msecs_to_jiffies(timeout);

	ret = wait_event_interruptible_timeout(dsi->irq_wait_queue,
					       mtk_dsi_irq_ready(dsi, irq_flag),
					       jiffies);
	if (dsi->strict_irq && (atomic_read(&dsi->irq_data) & MT6785_DSI_IRQ_FAULT))
		return -EIO;
	if (ret == 0) {
		DRM_WARN("Wait DSI IRQ(0x%08x) Timeout\n", irq_flag);

		mtk_dsi_enable(dsi);
		mtk_dsi_reset_engine(dsi);
	}

	return ret;
}

static irqreturn_t mtk_dsi_irq(int irq, void *dev_id)
{
	struct mtk_dsi *dsi = dev_id;
	u32 status, tmp;
	/* Software safety budget, not a measured panel deadline. */
	unsigned int budget = 100;
	u32 flag = LPRX_RD_RDY_INT_FLAG | CMD_DONE_INT_FLAG | VM_DONE_INT_FLAG;

	status = readl(dsi->regs + DSI_INTSTA) & flag;

	if (status) {
		do {
			mtk_dsi_mask(dsi, DSI_RACK, RACK, RACK);
			tmp = readl(dsi->regs + DSI_INTSTA);
			if (dsi->strict_irq && (tmp & DSI_BUSY)) {
				if (!--budget) {
					writel(0, dsi->regs + DSI_INTEN);
					readl(dsi->regs + DSI_INTEN);
					mtk_dsi_irq_data_set(dsi, MT6785_DSI_IRQ_FAULT);
					wake_up_interruptible(&dsi->irq_wait_queue);
					return IRQ_HANDLED;
				}
				udelay(1);
			}
		} while (tmp & DSI_BUSY);

		mtk_dsi_mask(dsi, DSI_INTSTA, status, 0);
		mtk_dsi_irq_data_set(dsi, status);
		wake_up_interruptible(&dsi->irq_wait_queue);
	}

	return IRQ_HANDLED;
}

static bool mtk_dsi_strict(struct mtk_dsi *dsi)
{
	return IS_ENABLED(CONFIG_BEGONIA_DSI_PANEL_STRICT) &&
	       of_device_is_compatible(dsi->host.dev->of_node, "mediatek,mt6785-dsi");
}

static s32 mtk_dsi_switch_to_cmd_mode(struct mtk_dsi *dsi, u8 irq_flag, u32 t)
{
	int ret;

	mtk_dsi_irq_data_clear(dsi, irq_flag);
	mtk_dsi_set_cmd_mode(dsi);

	ret = mtk_dsi_wait_for_irq_done(dsi, irq_flag, t);
	if (ret < 0 && mtk_dsi_strict(dsi))
		return ret;
	if (!ret) {
		DRM_ERROR("failed to switch cmd mode\n");
		return -ETIME;
	} else {
		return 0;
	}
}

/* PHY core retains its power reference when provider power_off fails.
 * Do not take another reference or retry an ambiguous hardware transition.
 */
static void mtk_dsi_release_phy(struct mtk_dsi *dsi)
{
	int ret = phy_power_off(dsi->phy);

	if (ret && mtk_dsi_strict(dsi)) {
		dsi->phy_fault = true;
		dev_err(dsi->host.dev, "DSI PHY release failed: %d; quarantined\n", ret);
	}
}

static int mtk_dsi_poweron(struct mtk_dsi *dsi)
{
	struct device *dev = dsi->host.dev;
	int ret;
	u32 bit_per_pixel;

	if (++dsi->refcount != 1)
		return 0;

	switch (dsi->format) {
	case MIPI_DSI_FMT_RGB565:
		bit_per_pixel = 16;
		break;
	case MIPI_DSI_FMT_RGB666_PACKED:
		bit_per_pixel = 18;
		break;
	case MIPI_DSI_FMT_RGB666:
	case MIPI_DSI_FMT_RGB888:
	default:
		bit_per_pixel = 24;
		break;
	}

	dsi->data_rate = DIV_ROUND_UP_ULL(dsi->vm.pixelclock * bit_per_pixel,
					  dsi->lanes);

	ret = clk_set_rate(dsi->hs_clk, dsi->data_rate);
	if (ret < 0) {
		dev_err(dev, "Failed to set data rate: %d\n", ret);
		goto err_refcount;
	}

	ret = phy_power_on(dsi->phy);
	if (ret && mtk_dsi_strict(dsi)) {
		dev_err(dev, "D-PHY power-on failed: %d\n", ret);
		goto err_refcount;
	}

	ret = clk_prepare_enable(dsi->engine_clk);
	if (ret < 0) {
		dev_err(dev, "Failed to enable engine clock: %d\n", ret);
		goto err_phy_power_off;
	}

	ret = clk_prepare_enable(dsi->digital_clk);
	if (ret < 0) {
		dev_err(dev, "Failed to enable digital clock: %d\n", ret);
		goto err_disable_engine_clk;
	}

	mtk_dsi_enable(dsi);

	if (dsi->driver_data->has_shadow_ctl)
		writel(FORCE_COMMIT | BYPASS_SHADOW,
		       dsi->regs + DSI_SHADOW_DEBUG);

	mtk_dsi_reset_engine(dsi);
	mtk_dsi_phy_timconfig(dsi);

	mtk_dsi_ps_control_vact(dsi);
	mtk_dsi_set_vm_cmd(dsi);
	mtk_dsi_config_vdo_timing(dsi);
	if (dsi->strict_irq) {
		/* Only a full power-up following engine reset clears quarantine. */
		mtk_dsi_mask(dsi, DSI_INTSTA, LPRX_RD_RDY_INT_FLAG |
			     CMD_DONE_INT_FLAG | VM_DONE_INT_FLAG, 0);
		atomic_set(&dsi->irq_data, 0);
	}
	mtk_dsi_set_interrupt_enable(dsi);

	return 0;
err_disable_engine_clk:
	clk_disable_unprepare(dsi->engine_clk);
err_phy_power_off:
	mtk_dsi_release_phy(dsi);
err_refcount:
	dsi->refcount--;
	return ret;
}

static void mtk_dsi_poweroff(struct mtk_dsi *dsi)
{
	if (WARN_ON(dsi->refcount == 0))
		return;

	if (--dsi->refcount != 0)
		return;

	/*
	 * mtk_dsi_stop() and mtk_dsi_start() is asymmetric, since
	 * mtk_dsi_stop() should be called after mtk_drm_crtc_atomic_disable(),
	 * which needs irq for vblank, and mtk_dsi_stop() will disable irq.
	 * mtk_dsi_start() needs to be called in mtk_output_dsi_enable(),
	 * after dsi is fully set.
	 */
	mtk_dsi_stop(dsi);

	mtk_dsi_switch_to_cmd_mode(dsi, VM_DONE_INT_FLAG, 500);
	if (dsi->strict_irq) {
		writel(0, dsi->regs + DSI_INTEN);
		readl(dsi->regs + DSI_INTEN);
		synchronize_irq(dsi->engine_irq);
	}
	mtk_dsi_reset_engine(dsi);
	mtk_dsi_lane0_ulp_mode_enter(dsi);
	mtk_dsi_clk_ulp_mode_enter(dsi);
	/* set the lane number as 0 to pull down mipi */
	writel(0, dsi->regs + DSI_TXRX_CTRL);

	mtk_dsi_disable(dsi);

	clk_disable_unprepare(dsi->engine_clk);
	clk_disable_unprepare(dsi->digital_clk);

	mtk_dsi_release_phy(dsi);

	dsi->lanes_ready = false;
}

/* The bridge and DDP have separate void callbacks. A failed acquisition
 * must not allow the matching stop to drop the other owner's reference.
 * Serialize against DCS transfers, including setup and final shutdown.
 */
static int mtk_dsi_claim(struct mtk_dsi *dsi, bool *owner)
{
	int ret;

	if (!mtk_dsi_strict(dsi))
		return mtk_dsi_poweron(dsi);
	mutex_lock(&dsi->transfer_lock);
	if (dsi->phy_fault)
		ret = -EIO;
	else if (*owner)
		ret = -EALREADY;
	/* CRTC atomic_enable is void. Its LARB or DDP failure does not
	 * stop the later bridge pre-enable callback. Never let the bridge
	 * bring up the link independently of the admitted display path.
	 */
	else if (owner == &dsi->bridge_power && !dsi->ddp_power)
		ret = -EHOSTDOWN;
	else if (!dsi->vm.pixelclock || dsi->lanes != 4 ||
		 dsi->vm.pixelclock > U32_MAX / 6)
		ret = -ERANGE;
	else {
		ret = mtk_dsi_poweron(dsi);
		if (!ret)
			*owner = true;
	}
	mutex_unlock(&dsi->transfer_lock);
	return ret;
}

static void mtk_dsi_drop(struct mtk_dsi *dsi, bool *owner)
{
	if (!mtk_dsi_strict(dsi)) {
		mtk_dsi_poweroff(dsi);
		return;
	}
	mutex_lock(&dsi->transfer_lock);
	if (*owner) {
		*owner = false;
		mtk_dsi_poweroff(dsi);
	}
	mutex_unlock(&dsi->transfer_lock);
}

static void mtk_dsi_lane_ready(struct mtk_dsi *dsi)
{
	if (!dsi->lanes_ready) {
		dsi->lanes_ready = true;
		mtk_dsi_rxtx_control(dsi);
		usleep_range(30, 100);
		mtk_dsi_reset_dphy(dsi);
		mtk_dsi_clk_ulp_mode_leave(dsi);
		mtk_dsi_lane0_ulp_mode_leave(dsi);
		mtk_dsi_clk_hs_mode(dsi, 0);
		usleep_range(1000, 3000);
		/* The reaction time after pulling up the mipi signal for dsi_rx */
	}
}

static void mtk_output_dsi_enable(struct mtk_dsi *dsi)
{
	if (dsi->enabled)
		return;

	mtk_dsi_lane_ready(dsi);
	mtk_dsi_set_mode(dsi);
	mtk_dsi_clk_hs_mode(dsi, 1);

	mtk_dsi_start(dsi);

	dsi->enabled = true;
}

static void mtk_output_dsi_disable(struct mtk_dsi *dsi)
{
	if (!dsi->enabled)
		return;

	dsi->enabled = false;
}

static int mtk_dsi_bridge_attach(struct drm_bridge *bridge,
				 enum drm_bridge_attach_flags flags)
{
	struct mtk_dsi *dsi = bridge_to_dsi(bridge);

	/* Attach the panel or bridge to the dsi bridge */
	return drm_bridge_attach(bridge->encoder, dsi->next_bridge,
				 &dsi->bridge, flags);
}

/* The MT6785 lab link accepts only the CSOT panel's fixed video mode.
 * Reject userspace and adjusted timings before byte counts are computed:
 * short porches would wrap the unsigned subtraction of ten packet bytes.
 */
static enum drm_mode_status mt6785_csot_mode(const struct drm_display_mode *m)
{
	if (m->clock != 172623)
		return MODE_CLOCK_RANGE;
	if (m->hdisplay != 1080 || m->hsync_start != 1096 ||
	    m->hsync_end != 1152 || m->htotal != 1216 || m->hskew)
		return MODE_BAD_HVALUE;
	if (m->vdisplay != 2340 || m->vsync_start != 2342 ||
	    m->vsync_end != 2352 || m->vtotal != 2366 || m->vscan > 1)
		return MODE_BAD_VVALUE;
	return m->flags ? MODE_BAD : MODE_OK;
}

static enum drm_mode_status mtk_dsi_bridge_mode_valid(struct drm_bridge *bridge,
						      const struct drm_display_info *info,
						      const struct drm_display_mode *mode)
{
	return mtk_dsi_strict(bridge_to_dsi(bridge)) ? mt6785_csot_mode(mode) : MODE_OK;
}

static bool mtk_dsi_bridge_mode_fixup(struct drm_bridge *bridge,
				      const struct drm_display_mode *mode,
				      struct drm_display_mode *adjusted)
{
	if (!mtk_dsi_strict(bridge_to_dsi(bridge)))
		return true;
	return mt6785_csot_mode(mode) == MODE_OK &&
	       mt6785_csot_mode(adjusted) == MODE_OK;
}

static void mtk_dsi_bridge_mode_set(struct drm_bridge *bridge,
				    const struct drm_display_mode *mode,
				    const struct drm_display_mode *adjusted)
{
	struct mtk_dsi *dsi = bridge_to_dsi(bridge);

	if (!mtk_dsi_strict(dsi)) {
		drm_display_mode_to_videomode(adjusted, &dsi->vm);
		return;
	}
	mutex_lock(&dsi->transfer_lock);
	if (mt6785_csot_mode(adjusted) != MODE_OK)
		memset(&dsi->vm, 0, sizeof(dsi->vm));
	else
		drm_display_mode_to_videomode(adjusted, &dsi->vm);
	mutex_unlock(&dsi->transfer_lock);
}

static void mtk_dsi_bridge_atomic_disable(struct drm_bridge *bridge,
					  struct drm_bridge_state *old_bridge_state)
{
	struct mtk_dsi *dsi = bridge_to_dsi(bridge);

	mutex_lock(&dsi->transfer_lock);
	mtk_output_dsi_disable(dsi);
	mutex_unlock(&dsi->transfer_lock);
}

static void mtk_dsi_bridge_atomic_enable(struct drm_bridge *bridge,
					 struct drm_bridge_state *old_bridge_state)
{
	struct mtk_dsi *dsi = bridge_to_dsi(bridge);

	mutex_lock(&dsi->transfer_lock);
	/* The generic panel bridge discards drm_panel_prepare() errors. */
	if (dsi->refcount && (!mtk_dsi_strict(dsi) ||
			      (dsi->ddp_power && dsi->bridge_power &&
			       begonia_csot_prepared(dsi->strict_panel))))
		mtk_output_dsi_enable(dsi);
	mutex_unlock(&dsi->transfer_lock);
}

static void mtk_dsi_bridge_atomic_pre_enable(struct drm_bridge *bridge,
					     struct drm_bridge_state *old_bridge_state)
{
	struct mtk_dsi *dsi = bridge_to_dsi(bridge);
	int ret;

	ret = mtk_dsi_claim(dsi, &dsi->bridge_power);
	if (ret < 0)
		DRM_ERROR("failed to power on dsi: %d\n", ret);
}

static void mtk_dsi_bridge_atomic_post_disable(struct drm_bridge *bridge,
					       struct drm_bridge_state *old_bridge_state)
{
	struct mtk_dsi *dsi = bridge_to_dsi(bridge);

	mtk_dsi_drop(dsi, &dsi->bridge_power);
}

static const struct drm_bridge_funcs mtk_dsi_bridge_funcs = {
	.attach = mtk_dsi_bridge_attach,
	.atomic_destroy_state = drm_atomic_helper_bridge_destroy_state,
	.atomic_disable = mtk_dsi_bridge_atomic_disable,
	.atomic_duplicate_state = drm_atomic_helper_bridge_duplicate_state,
	.atomic_enable = mtk_dsi_bridge_atomic_enable,
	.atomic_pre_enable = mtk_dsi_bridge_atomic_pre_enable,
	.atomic_post_disable = mtk_dsi_bridge_atomic_post_disable,
	.atomic_reset = drm_atomic_helper_bridge_reset,
	.mode_valid = mtk_dsi_bridge_mode_valid,
	.mode_fixup = mtk_dsi_bridge_mode_fixup,
	.mode_set = mtk_dsi_bridge_mode_set,
};

void mtk_dsi_ddp_start(struct device *dev)
{
	struct mtk_dsi *dsi = dev_get_drvdata(dev);
	int ret = mtk_dsi_claim(dsi, &dsi->ddp_power);

	if (ret)
		dev_err(dev, "DDP DSI power failed: %d\n", ret);
}

void mtk_dsi_ddp_stop(struct device *dev)
{
	struct mtk_dsi *dsi = dev_get_drvdata(dev);

	mtk_dsi_drop(dsi, &dsi->ddp_power);
}

static int mtk_dsi_host_attach(struct mipi_dsi_host *host,
			       struct mipi_dsi_device *device)
{
	struct mtk_dsi *dsi = host_to_dsi(host);

	if (mtk_dsi_strict(dsi) &&
	    (device->channel || device->lanes != 4 ||
	     device->format != MIPI_DSI_FMT_RGB888 ||
	     !(device->mode_flags & MIPI_DSI_MODE_VIDEO) ||
	     !of_device_is_compatible(device->dev.of_node, "csot,fhd-nt36672a-vdo")))
		return -EINVAL;

	dsi->lanes = device->lanes;
	dsi->format = device->format;
	dsi->mode_flags = device->mode_flags;

	return 0;
}

static int mtk_dsi_wait_for_idle(struct mtk_dsi *dsi)
{
	int ret;
	u32 val;

	ret = readl_poll_timeout(dsi->regs + DSI_INTSTA, val, !(val & DSI_BUSY),
				 4, 2000000);
	if (ret) {
		DRM_WARN("polling dsi wait not busy timeout!\n");

		mtk_dsi_enable(dsi);
		mtk_dsi_reset_engine(dsi);
	}
	return ret;
}

static u32 mtk_dsi_recv_cnt(u8 type, u8 *read_data)
{
	switch (type) {
	case MIPI_DSI_RX_GENERIC_SHORT_READ_RESPONSE_1BYTE:
	case MIPI_DSI_RX_DCS_SHORT_READ_RESPONSE_1BYTE:
		return 1;
	case MIPI_DSI_RX_GENERIC_SHORT_READ_RESPONSE_2BYTE:
	case MIPI_DSI_RX_DCS_SHORT_READ_RESPONSE_2BYTE:
		return 2;
	case MIPI_DSI_RX_GENERIC_LONG_READ_RESPONSE:
	case MIPI_DSI_RX_DCS_LONG_READ_RESPONSE:
		return read_data[1] + read_data[2] * 16;
	case MIPI_DSI_RX_ACKNOWLEDGE_AND_ERROR_REPORT:
		DRM_INFO("type is 0x02, try again\n");
		break;
	default:
		DRM_INFO("type(0x%x) not recognized\n", type);
		break;
	}

	return 0;
}

static void mtk_dsi_cmdq(struct mtk_dsi *dsi, const struct mipi_dsi_msg *msg)
{
	const char *tx_buf = msg->tx_buf;
	u8 config, cmdq_size, cmdq_off, type = msg->type;
	u32 reg_val, cmdq_mask, i;
	u32 reg_cmdq_off = dsi->driver_data->reg_cmdq_off;

	if (MTK_DSI_HOST_IS_READ(type))
		config = BTA;
	else
		config = (msg->tx_len > 2) ? LONG_PACKET : SHORT_PACKET;

	if (msg->tx_len > 2) {
		cmdq_size = 1 + (msg->tx_len + 3) / 4;
		cmdq_off = 4;
		cmdq_mask = CONFIG | DATA_ID | DATA_0 | DATA_1;
		reg_val = (msg->tx_len << 16) | (type << 8) | config;
	} else {
		cmdq_size = 1;
		cmdq_off = 2;
		cmdq_mask = CONFIG | DATA_ID;
		reg_val = (type << 8) | config;
	}

	for (i = 0; i < msg->tx_len; i++)
		mtk_dsi_mask(dsi, (reg_cmdq_off + cmdq_off + i) & (~0x3U),
			     (0xffUL << (((i + cmdq_off) & 3U) * 8U)),
			     tx_buf[i] << (((i + cmdq_off) & 3U) * 8U));

	mtk_dsi_mask(dsi, reg_cmdq_off, cmdq_mask, reg_val);
	mtk_dsi_mask(dsi, DSI_CMDQ_SIZE, CMDQ_SIZE, cmdq_size);
}

static ssize_t mtk_dsi_host_send_cmd(struct mtk_dsi *dsi,
				     const struct mipi_dsi_msg *msg, u8 flag)
{
	int ret = mtk_dsi_wait_for_idle(dsi);

	if (ret && mtk_dsi_strict(dsi))
		return ret;
	mtk_dsi_irq_data_clear(dsi, flag);
	mtk_dsi_cmdq(dsi, msg);
	mtk_dsi_start(dsi);

	ret = mtk_dsi_wait_for_irq_done(dsi, flag, 2000);
	if (ret < 0 && mtk_dsi_strict(dsi))
		return ret;
	if (!ret)
		return -ETIME;
	else
		return 0;
}

/* Only the first two CMDQ words are needed by the qualified CSOT tables.
 * Encode data as unsigned bytes, including the high byte of a short packet.
 * Do not infer the packet format from the payload length or reuse the last
 * command's padding. The handler does not implement ACK/error collection.
 */
static int mt6785_pack_tx(const struct mipi_dsi_msg *msg, u32 *packet)
{
	const u8 *tx = msg->tx_buf;
	u32 header = (u32)msg->type << 8, data = 0;
	unsigned int n, i;
	bool is_long = false;

	if (msg->channel || msg->rx_len || msg->rx_buf || (msg->tx_len && !tx))
		return -EINVAL;
	if (msg->flags & ~MIPI_DSI_MSG_USE_LPM)
		return -EOPNOTSUPP;
	switch (msg->type) {
	case MIPI_DSI_GENERIC_SHORT_WRITE_0_PARAM:
		n = 0;
		break;
	case MIPI_DSI_DCS_SHORT_WRITE:
	case MIPI_DSI_GENERIC_SHORT_WRITE_1_PARAM:
		n = 1;
		break;
	case MIPI_DSI_DCS_SHORT_WRITE_PARAM:
	case MIPI_DSI_GENERIC_SHORT_WRITE_2_PARAM:
		n = 2;
		break;
	case MIPI_DSI_SET_MAXIMUM_RETURN_PACKET_SIZE:
		if (msg->tx_len != 2 || !tx[0] || tx[0] > 10 || tx[1])
			return -EMSGSIZE;
		n = 2;
		break;
	case MIPI_DSI_DCS_LONG_WRITE:
	case MIPI_DSI_GENERIC_LONG_WRITE:
		if (!msg->tx_len || msg->tx_len > 4)
			return -EMSGSIZE;
		n = msg->tx_len;
		is_long = true;
		break;
	default:
		return -EOPNOTSUPP;
	}
	if (msg->tx_len != n)
		return -EMSGSIZE;
	for (i = 0; i < n; i++)
		data |= (u32)tx[i] << (8 * i);
	packet[0] = header | (is_long ? LONG_PACKET | (n << 16) : data << 16);
	packet[1] = is_long ? data : 0;
	return is_long ? 2 : 1;
}

/* Serialize stale status removal and the only START against the hard IRQ.
 * A delayed completion after a timeout cannot satisfy the next transfer.
 */
static int mt6785_host_write(struct mtk_dsi *dsi, const u32 *packet, int words)
{
	u32 off = dsi->driver_data->reg_cmdq_off, status;
	u32 flags = CMD_DONE_INT_FLAG | LPRX_RD_RDY_INT_FLAG;
	int ret = -EIO;

	disable_irq(dsi->engine_irq);
	if (atomic_read(&dsi->irq_data) & MT6785_DSI_IRQ_FAULT)
		goto out;
	ret = mtk_dsi_wait_for_idle(dsi);
	if (ret)
		goto fault;
	mtk_dsi_irq_data_clear(dsi, flags);
	mtk_dsi_mask(dsi, DSI_INTSTA, flags, 0);
	if (readl(dsi->regs + DSI_INTSTA) & flags) {
		ret = -EIO;
		goto fault;
	}
	writel(packet[0], dsi->regs + off);
	if (words == 2)
		writel(packet[1], dsi->regs + off + 4);
	mtk_dsi_mask(dsi, DSI_CMDQ_SIZE, CMDQ_SIZE, words);
	mtk_dsi_start(dsi);
	ret = readl_poll_timeout(dsi->regs + DSI_INTSTA, status,
				 (status & CMD_DONE_INT_FLAG) && !(status & DSI_BUSY),
				 4, 2000000);
	if (ret)
		goto fault;
	if (status & LPRX_RD_RDY_INT_FLAG) {
		ret = -EPROTO;
		goto fault;
	}
	mtk_dsi_mask(dsi, DSI_INTSTA, flags, 0);
	goto out;
fault:
	writel(0, dsi->regs + DSI_INTEN);
	readl(dsi->regs + DSI_INTEN);
	mtk_dsi_irq_data_set(dsi, MT6785_DSI_IRQ_FAULT);
out:
	enable_irq(dsi->engine_irq);
	return ret;
}

/* MT6785 RX has four words including the header and long-packet CRC.
 * Do not infer the location of the payload from the byte count. */
static int mt6785_rx_check(const struct mipi_dsi_msg *msg)
{
	size_t params;

	switch (msg->type) {
	case MIPI_DSI_GENERIC_READ_REQUEST_0_PARAM:
		params = 0;
		break;
	case MIPI_DSI_GENERIC_READ_REQUEST_1_PARAM:
	case MIPI_DSI_DCS_READ:
		params = 1;
		break;
	case MIPI_DSI_GENERIC_READ_REQUEST_2_PARAM:
		params = 2;
		break;
	default:
		return -EOPNOTSUPP;
	}
	if (msg->channel || msg->tx_len != params || (params && !msg->tx_buf) ||
	    !msg->rx_buf || !msg->rx_len)
		return -EINVAL;
	return msg->rx_len > 10 ? -EMSGSIZE : 0;
}

static int mt6785_rx_copy(const struct mipi_dsi_msg *msg, const u8 *rx)
{
	bool dcs = msg->type == MIPI_DSI_DCS_READ;
	unsigned int len, offset = 1;

	if (rx[0] == MIPI_DSI_RX_ACKNOWLEDGE_AND_ERROR_REPORT)
		return -EREMOTEIO;
	if (rx[0] == (dcs ? MIPI_DSI_RX_DCS_SHORT_READ_RESPONSE_1BYTE :
		      MIPI_DSI_RX_GENERIC_SHORT_READ_RESPONSE_1BYTE)) {
		len = 1;
	} else if (rx[0] == (dcs ? MIPI_DSI_RX_DCS_SHORT_READ_RESPONSE_2BYTE :
			     MIPI_DSI_RX_GENERIC_SHORT_READ_RESPONSE_2BYTE)) {
		len = 2;
	} else if (rx[0] == (dcs ? MIPI_DSI_RX_DCS_LONG_READ_RESPONSE :
			     MIPI_DSI_RX_GENERIC_LONG_READ_RESPONSE)) {
		len = rx[1] | ((unsigned int)rx[2] << 8);
		offset = 4;
	} else {
		return -EPROTO;
	}
	if (!len || len > 10 || len > msg->rx_len)
		return -EMSGSIZE;
	memcpy(msg->rx_buf, rx + offset, len);
	return len;
}

/* transfer_lock held, engine in command mode. As in the CSOT path, keep
 * the exclusive handler from issuing RACK before all four words are saved.
 * This path must not clear a quarantined engine or retry a timed-out BTA. */
static int mt6785_host_read(struct mtk_dsi *dsi, const struct mipi_dsi_msg *msg)
{
	const u32 flags = LPRX_RD_RDY_INT_FLAG | CMD_DONE_INT_FLAG;
	const u8 *tx = msg->tx_buf;
	u32 status, rx[4], header = BTA | ((u32)msg->type << 8);
	int ret, i;

	if (msg->tx_len)
		header |= (u32)tx[0] << 16;
	if (msg->tx_len == 2)
		header |= (u32)tx[1] << 24;
	disable_irq(dsi->engine_irq);
	ret = -EIO;
	if (atomic_read(&dsi->irq_data) & MT6785_DSI_IRQ_FAULT)
		goto out;
	ret = mtk_dsi_wait_for_idle(dsi);
	if (ret)
		goto fault;
	mtk_dsi_irq_data_clear(dsi, flags);
	mtk_dsi_mask(dsi, DSI_INTSTA, flags, 0);
	if (readl(dsi->regs + DSI_INTSTA) & flags) {
		ret = -EIO;
		goto fault;
	}
	writel(header, dsi->regs + dsi->driver_data->reg_cmdq_off);
	mtk_dsi_mask(dsi, DSI_CMDQ_SIZE, CMDQ_SIZE, 1);
	mtk_dsi_start(dsi);
	ret = readl_poll_timeout(dsi->regs + DSI_INTSTA, status,
				 status & LPRX_RD_RDY_INT_FLAG, 4, 2000000);
	if (ret)
		goto fault;
	mtk_dsi_mask(dsi, DSI_INTSTA, LPRX_RD_RDY_INT_FLAG, 0);
	for (i = 0; i < ARRAY_SIZE(rx); i++)
		rx[i] = readl(dsi->regs + DSI_RX_DATA0 + 4 * i);
	mtk_dsi_mask(dsi, DSI_RACK, RACK, RACK);
	ret = readl_poll_timeout(dsi->regs + DSI_INTSTA, status,
				 (status & CMD_DONE_INT_FLAG) && !(status & DSI_BUSY),
				 4, 2000000);
	if (ret)
		goto fault;
	mtk_dsi_mask(dsi, DSI_INTSTA, flags, 0);
	ret = mt6785_rx_copy(msg, (const u8 *)rx);
	goto out;
fault:
	writel(0, dsi->regs + DSI_INTEN);
	readl(dsi->regs + DSI_INTEN);
	mtk_dsi_irq_data_set(dsi, MT6785_DSI_IRQ_FAULT);
out:
	enable_irq(dsi->engine_irq);
	return ret;
}

static ssize_t mtk_dsi_do_transfer(struct mipi_dsi_host *host,
				     const struct mipi_dsi_msg *msg)
{
	struct mtk_dsi *dsi = host_to_dsi(host);
	ssize_t recv_cnt;
	u8 read_data[16];
	void *src_addr;
	u8 irq_flag = CMD_DONE_INT_FLAG;
	u32 dsi_mode, packet[2];
	int ret, i, words = 0;

	if (mtk_dsi_strict(dsi) && (!dsi->regs || !dsi->refcount))
		return -EHOSTDOWN;

	if (dsi->strict_irq && (atomic_read(&dsi->irq_data) & MT6785_DSI_IRQ_FAULT))
		return -EIO;
	if (dsi->strict_irq && MTK_DSI_HOST_IS_READ(msg->type)) {
		ret = mt6785_rx_check(msg);
		if (ret)
			return ret;
	} else if (dsi->strict_irq) {
		words = mt6785_pack_tx(msg, packet);
		if (words < 0)
			return words;
	}
	dsi_mode = readl(dsi->regs + DSI_MODE_CTRL);
	if (dsi_mode & MODE) {
		mtk_dsi_stop(dsi);
		ret = mtk_dsi_switch_to_cmd_mode(dsi, VM_DONE_INT_FLAG, 500);
		if (ret)
			goto restore_dsi_mode;
	}

	if (MTK_DSI_HOST_IS_READ(msg->type))
		irq_flag |= LPRX_RD_RDY_INT_FLAG;

	mtk_dsi_lane_ready(dsi);

	if (dsi->strict_irq && MTK_DSI_HOST_IS_READ(msg->type)) {
		recv_cnt = mt6785_host_read(dsi, msg);
		ret = recv_cnt < 0 ? recv_cnt : 0;
		goto restore_dsi_mode;
	}
	if (dsi->strict_irq) {
		ret = mt6785_host_write(dsi, packet, words);
		recv_cnt = msg->tx_len;
		goto restore_dsi_mode;
	}
	ret = mtk_dsi_host_send_cmd(dsi, msg, irq_flag);
	if (ret)
		goto restore_dsi_mode;

	if (!MTK_DSI_HOST_IS_READ(msg->type)) {
		recv_cnt = mtk_dsi_strict(dsi) ? msg->tx_len : 0;
		goto restore_dsi_mode;
	}

	if (!msg->rx_buf) {
		DRM_ERROR("dsi receive buffer size may be NULL\n");
		ret = -EINVAL;
		goto restore_dsi_mode;
	}

	for (i = 0; i < 16; i++)
		*(read_data + i) = readb(dsi->regs + DSI_RX_DATA0 + i);

	recv_cnt = mtk_dsi_recv_cnt(read_data[0], read_data);

	if (recv_cnt > 2)
		src_addr = &read_data[4];
	else
		src_addr = &read_data[1];

	if (recv_cnt > 10)
		recv_cnt = 10;

	if (recv_cnt > msg->rx_len)
		recv_cnt = msg->rx_len;

	if (recv_cnt)
		memcpy(msg->rx_buf, src_addr, recv_cnt);

	DRM_INFO("dsi get %zd byte data from the panel address(0x%x)\n",
		 recv_cnt, *((u8 *)(msg->tx_buf)));

restore_dsi_mode:
	if (dsi->strict_irq && (atomic_read(&dsi->irq_data) & MT6785_DSI_IRQ_FAULT))
		return ret < 0 ? ret : -EIO;
	if (dsi_mode & MODE) {
		mtk_dsi_set_mode(dsi);
		mtk_dsi_start(dsi);
	}

	return ret < 0 ? ret : recv_cnt;
}

static ssize_t mtk_dsi_host_transfer(struct mipi_dsi_host *host,
				     const struct mipi_dsi_msg *msg)
{
	struct mtk_dsi *dsi = host_to_dsi(host);
	ssize_t ret;

	if (!IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN) && !mtk_dsi_strict(dsi))
		return mtk_dsi_do_transfer(host, msg);

	mutex_lock(&dsi->transfer_lock);
	ret = mtk_dsi_do_transfer(host, msg);
	mutex_unlock(&dsi->transfer_lock);
	return ret;
}

static const struct mipi_dsi_host_ops mtk_dsi_ops = {
	.attach = mtk_dsi_host_attach,
	.transfer = mtk_dsi_host_transfer,
};

#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
/* CSOT lcm_get_lockdowninfo_for_tp + MT6785 ddp_dsi_read_lcm_cmdq.
 * Only in the panel prepare window (command mode, no active video).
 * Keep the vendor two-command queue separate from ordinary host reads.
 * Snapshot RX before RACK as in the vendor CMDQ, never use a stale reply.
 */
static int csot_decode_rx(const u8 *rx, u8 *out)
{
	if (rx[0] != MIPI_DSI_RX_GENERIC_LONG_READ_RESPONSE &&
	    rx[0] != MIPI_DSI_RX_DCS_LONG_READ_RESPONSE)
		return -EPROTO;
	if (rx[1] != BEGONIA_LOCKDOWN_SIZE || rx[2])
		return -EMSGSIZE;
	memcpy(out, rx + 4, BEGONIA_LOCKDOWN_SIZE);
	return 0;
}

static int csot_cmdq_xfer(struct mtk_dsi *dsi, u8 page, u8 *out)
{
	u32 off = dsi->driver_data->reg_cmdq_off;
	u32 flags = LPRX_RD_RDY_INT_FLAG | CMD_DONE_INT_FLAG;
	u32 status, rx[4];
	int i, ret;

	ret = mtk_dsi_wait_for_idle(dsi);
	if (ret)
		return ret;
	mtk_dsi_mask(dsi, DSI_INTSTA, flags, 0);
	if (readl(dsi->regs + DSI_INTSTA) & flags)
		return -EIO;
	if (out) {
		/* SET_MAXIMUM_RETURN_PACKET_SIZE(10), GENERIC_READ_1(F7). */
		writel(0x000a3700, dsi->regs + off);
		writel(0x00f71400 | BTA, dsi->regs + off + 4);
	} else {
		/* GENERIC_SHORT_WRITE_2(FF, page). */
		writel(((u32)page << 24) | 0x00ff2300, dsi->regs + off);
	}
	mtk_dsi_mask(dsi, DSI_CMDQ_SIZE, CMDQ_SIZE, out ? 2 : 1);
	mtk_dsi_start(dsi);
	if (out) {
		ret = readl_poll_timeout(dsi->regs + DSI_INTSTA, status,
					 status & LPRX_RD_RDY_INT_FLAG, 4, 2000000);
		if (ret)
			goto reset;
		mtk_dsi_mask(dsi, DSI_INTSTA, LPRX_RD_RDY_INT_FLAG, 0);
		for (i = 0; i < ARRAY_SIZE(rx); i++)
			rx[i] = readl(dsi->regs + DSI_RX_DATA0 + 4 * i);
		mtk_dsi_mask(dsi, DSI_RACK, RACK, RACK);
	}
	ret = readl_poll_timeout(dsi->regs + DSI_INTSTA, status,
				 (status & CMD_DONE_INT_FLAG) && !(status & DSI_BUSY),
				 4, 2000000);
	if (ret)
		goto reset;
	mtk_dsi_mask(dsi, DSI_INTSTA, flags, 0);
	return out ? csot_decode_rx((u8 *)rx, out) : 0;
reset:
	mtk_dsi_reset_engine(dsi);
	mtk_dsi_mask(dsi, DSI_INTSTA, flags, 0);
	return ret;
}

int mt6785_csot_read_lockdown(struct mipi_dsi_device *panel, u8 *out)
{
	u8 data[BEGONIA_LOCKDOWN_SIZE];
	struct mtk_dsi *dsi;
	int ret, restore, len;

	if (!panel || !out || panel->channel || !panel->host ||
	    panel->host->ops != &mtk_dsi_ops ||
	    !of_device_is_compatible(panel->dev.of_node, "csot,fhd-nt36672a-vdo") ||
	    !of_find_property(panel->dev.of_node, "xiaomi,allow-csot-lockdown-read", &len) || len)
		return -EPERM;
	dsi = host_to_dsi(panel->host);
	if (!mtk_dsi_strict(dsi))
		return -ENODEV;
	mutex_lock(&dsi->transfer_lock);
	ret = -EHOSTDOWN;
	if (!dsi->regs || !dsi->refcount || !dsi->lanes_ready || dsi->panel_irq <= 0)
		goto done;
	ret = -EBUSY;
	if (dsi->enabled || (readl(dsi->regs + DSI_MODE_CTRL) & MODE))
		goto done;
	/* Exclusive IRQ: prevent mtk_dsi_irq from acknowledging RX first. */
	disable_irq(dsi->panel_irq);
	if (atomic_read(&dsi->irq_data) & MT6785_DSI_IRQ_FAULT) {
		enable_irq(dsi->panel_irq);
		ret = -EIO;
		goto done;
	}
	ret = csot_cmdq_xfer(dsi, 0x21, NULL);
	if (!ret)
		ret = csot_cmdq_xfer(dsi, 0, data);
	restore = csot_cmdq_xfer(dsi, 0x10, NULL);
	enable_irq(dsi->panel_irq);
	if (restore)
		ret = restore;
	if (!ret)
		memcpy(out, data, sizeof(data));
done:
	mutex_unlock(&dsi->transfer_lock);
	return ret;
}
#endif

static int mtk_dsi_encoder_init(struct drm_device *drm, struct mtk_dsi *dsi)
{
	int ret;

	ret = drm_simple_encoder_init(drm, &dsi->encoder,
				      DRM_MODE_ENCODER_DSI);
	if (ret) {
		DRM_ERROR("Failed to encoder init to drm\n");
		return ret;
	}

	dsi->encoder.possible_crtcs = mtk_drm_find_possible_crtc_by_comp(drm, dsi->host.dev);

	ret = drm_bridge_attach(&dsi->encoder, &dsi->bridge, NULL,
				DRM_BRIDGE_ATTACH_NO_CONNECTOR);
	if (ret)
		goto err_cleanup_encoder;

	dsi->connector = drm_bridge_connector_init(drm, &dsi->encoder);
	if (IS_ERR(dsi->connector)) {
		DRM_ERROR("Unable to create bridge connector\n");
		ret = PTR_ERR(dsi->connector);
		goto err_cleanup_encoder;
	}
	drm_connector_attach_encoder(dsi->connector, &dsi->encoder);

	return 0;

err_cleanup_encoder:
	drm_encoder_cleanup(&dsi->encoder);
	return ret;
}

static int mtk_dsi_bind(struct device *dev, struct device *master, void *data)
{
	int ret;
	struct drm_device *drm = data;
	struct mtk_dsi *dsi = dev_get_drvdata(dev);

	ret = mtk_dsi_encoder_init(drm, dsi);
	if (ret)
		return ret;

	return device_reset_optional(dev);
}

static void mtk_dsi_unbind(struct device *dev, struct device *master,
			   void *data)
{
	struct mtk_dsi *dsi = dev_get_drvdata(dev);

	drm_encoder_cleanup(&dsi->encoder);
}

static const struct component_ops mtk_dsi_component_ops = {
	.bind = mtk_dsi_bind,
	.unbind = mtk_dsi_unbind,
};

static int mtk_dsi_probe(struct platform_device *pdev)
{
	struct mtk_dsi *dsi;
	struct device *dev = &pdev->dev;
	struct drm_panel *panel;
	struct resource *regs;
	int irq_num;
	int ret;

	dsi = devm_kzalloc(dev, sizeof(*dsi), GFP_KERNEL);
	if (!dsi)
		return -ENOMEM;

	mutex_init(&dsi->transfer_lock);
	dsi->host.ops = &mtk_dsi_ops;
	dsi->host.dev = dev;
	ret = mipi_dsi_host_register(&dsi->host);
	if (ret < 0) {
		dev_err(dev, "failed to register DSI host: %d\n", ret);
		return ret;
	}

	ret = drm_of_find_panel_or_bridge(dev->of_node, 0, 0,
					  &panel, &dsi->next_bridge);
	if (ret)
		goto err_unregister_host;

	if (mtk_dsi_strict(dsi) && (!panel || !dsi->lanes)) {
		ret = dev_err_probe(dev, -ENODEV, "CSOT panel not attached\n");
		goto err_unregister_host;
	}

	if (panel) {
		if (mtk_dsi_strict(dsi))
			dsi->strict_panel = panel;
		dsi->next_bridge = devm_drm_panel_bridge_add(dev, panel);
		if (IS_ERR(dsi->next_bridge)) {
			ret = PTR_ERR(dsi->next_bridge);
			goto err_unregister_host;
		}
	}

	dsi->driver_data = of_device_get_match_data(dev);

	dsi->engine_clk = devm_clk_get(dev, "engine");
	if (IS_ERR(dsi->engine_clk)) {
		ret = PTR_ERR(dsi->engine_clk);

		if (ret != -EPROBE_DEFER)
			dev_err(dev, "Failed to get engine clock: %d\n", ret);
		goto err_unregister_host;
	}

	dsi->digital_clk = devm_clk_get(dev, "digital");
	if (IS_ERR(dsi->digital_clk)) {
		ret = PTR_ERR(dsi->digital_clk);

		if (ret != -EPROBE_DEFER)
			dev_err(dev, "Failed to get digital clock: %d\n", ret);
		goto err_unregister_host;
	}

	dsi->hs_clk = devm_clk_get(dev, "hs");
	if (IS_ERR(dsi->hs_clk)) {
		ret = PTR_ERR(dsi->hs_clk);
		dev_err(dev, "Failed to get hs clock: %d\n", ret);
		goto err_unregister_host;
	}

	regs = platform_get_resource(pdev, IORESOURCE_MEM, 0);
	dsi->regs = devm_ioremap_resource(dev, regs);
	if (IS_ERR(dsi->regs)) {
		ret = PTR_ERR(dsi->regs);
		dev_err(dev, "Failed to ioremap memory: %d\n", ret);
		goto err_unregister_host;
	}

	dsi->phy = devm_phy_get(dev, "dphy");
	if (IS_ERR(dsi->phy)) {
		ret = PTR_ERR(dsi->phy);
		dev_err(dev, "Failed to get MIPI-DPHY: %d\n", ret);
		goto err_unregister_host;
	}

	irq_num = platform_get_irq(pdev, 0);
	if (irq_num < 0) {
		dev_err(&pdev->dev, "failed to get dsi irq_num: %d\n", irq_num);
		ret = irq_num;
		goto err_unregister_host;
	}

	init_waitqueue_head(&dsi->irq_wait_queue);
	atomic_set(&dsi->irq_data, 0);
	dsi->engine_irq = irq_num;
	dsi->strict_irq = mtk_dsi_strict(dsi);
	ret = devm_request_irq(&pdev->dev, irq_num, mtk_dsi_irq,
			       IRQF_TRIGGER_NONE, dev_name(&pdev->dev), dsi);
	if (ret) {
		dev_err(&pdev->dev, "failed to request mediatek dsi irq\n");
		goto err_unregister_host;
	}

#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
	dsi->panel_irq = irq_num;
#endif

	platform_set_drvdata(pdev, dsi);

	dsi->bridge.funcs = &mtk_dsi_bridge_funcs;
	dsi->bridge.of_node = dev->of_node;
	dsi->bridge.type = DRM_MODE_CONNECTOR_DSI;

	drm_bridge_add(&dsi->bridge);

	ret = component_add(&pdev->dev, &mtk_dsi_component_ops);
	if (ret) {
		dev_err(&pdev->dev, "failed to add component: %d\n", ret);
		if (mtk_dsi_strict(dsi))
			drm_bridge_remove(&dsi->bridge);
		goto err_unregister_host;
	}

	return 0;

err_unregister_host:
	mipi_dsi_host_unregister(&dsi->host);
	return ret;
}

static int mtk_dsi_remove(struct platform_device *pdev)
{
	struct mtk_dsi *dsi = platform_get_drvdata(pdev);

	mtk_output_dsi_disable(dsi);
	drm_bridge_remove(&dsi->bridge);
	component_del(&pdev->dev, &mtk_dsi_component_ops);
	mipi_dsi_host_unregister(&dsi->host);

	return 0;
}

static const struct mtk_dsi_driver_data mt8173_dsi_driver_data = {
	.reg_cmdq_off = 0x200,
};

static const struct mtk_dsi_driver_data mt2701_dsi_driver_data = {
	.reg_cmdq_off = 0x180,
};

static const struct mtk_dsi_driver_data mt8183_dsi_driver_data = {
	.reg_cmdq_off = 0x200,
	.has_shadow_ctl = true,
	.has_size_ctl = true,
};

/*
 * MT6785 DSI0: vendor mt6785/dispsys/ddp_reg_dsi.h uses the same register
 * offsets as MT8183 (COM_CTRL 0x10, SIZE_CON 0x38, CMDQ at +0x200,
 * PHY_TIMECON0..3 0x110..0x11c, SHADOW_DEBUG 0x190), therefore the MT8183
 * driver data (command-queue offset 0x200, shadow and size control) applies.
 * D-PHY timing is computed by the 5.15 PHY timconfig; vendor's tuned
 * CLK_HS_POST etc. are not yet transplanted (see README).
 */
static const struct mtk_dsi_driver_data mt6785_dsi_driver_data = {
	.reg_cmdq_off = 0x200,
	.has_shadow_ctl = true,
	.has_size_ctl = true,
};

static const struct of_device_id mtk_dsi_of_match[] = {
	{ .compatible = "mediatek,mt2701-dsi",
	  .data = &mt2701_dsi_driver_data },
	{ .compatible = "mediatek,mt8173-dsi",
	  .data = &mt8173_dsi_driver_data },
	{ .compatible = "mediatek,mt8183-dsi",
	  .data = &mt8183_dsi_driver_data },
	{ .compatible = "mediatek,mt6785-dsi",
	  .data = &mt6785_dsi_driver_data },
	{ },
};
MODULE_DEVICE_TABLE(of, mtk_dsi_of_match);

struct platform_driver mtk_dsi_driver = {
	.probe = mtk_dsi_probe,
	.remove = mtk_dsi_remove,
	.driver = {
		.name = "mtk-dsi",
		.of_match_table = mtk_dsi_of_match,
	},
};
