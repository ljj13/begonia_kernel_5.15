// SPDX-License-Identifier: GPL-2.0-only
/*
 * CSOT FHD+ NT36672A DSI video-mode panel (1080x2340, 60 Hz, 4 lanes,
 * RGB888) found on Xiaomi Redmi Note 8 Pro (begonia / MT6785).
 *
 * Timings and the 22-entry init sequence are taken in order from the vendor
 * driver:
 *   drivers/misc/mediatek/lcm/csot_fhd_nt36672a_dsi_vdo/
 *                csot_fhd_nt36672a_dsi_vdo.c
 * (init_setting_vdo[] and lcm_get_params()).
 *
 * Note: the vendor stack uses a fixed DSI PLL_CLOCK=553 (data rate
 * 1106 Mbps), while this mainline-style driver derives the DSI bit rate
 * from the DRM mode pixel clock (timings below).  The D-PHY driver accepts
 * the resulting ~1036 Mbps rate.
 */
#include <linux/backlight.h>
#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/of_device.h>

#include <drm/drm_mipi_dsi.h>
#include <drm/drm_modes.h>
#include <drm/drm_panel.h>

#include <video/mipi_display.h>

struct csot_panel_cmd {
	u8 cmd;
	u8 len;
	u8 data[2];
	u8 delay_ms;
};

struct csot_nt36672a {
	struct device *dev;
	struct drm_panel panel;
	struct mipi_dsi_device *dsi;
	struct gpio_desc *reset;
};

static inline struct csot_nt36672a *panel_to_csot(struct drm_panel *panel)
{
	return container_of(panel, struct csot_nt36672a, panel);
}

/* Vendor init_setting_vdo[]: exact order, including 0x29 before 0x11. */
static const struct csot_panel_cmd csot_init_cmds[] = {
	{ 0xff, 1, { 0x25 } },
	{ 0xfb, 1, { 0x01 } },
	{ 0x05, 1, { 0x04 } },
	{ 0x13, 1, { 0x04 } },
	{ 0xff, 1, { 0x24 } },
	{ 0xfb, 1, { 0x01 } },
	{ 0xc3, 1, { 0x00 } },
	{ 0xc4, 1, { 0x20 } },
	{ 0xc2, 1, { 0x8e } },
	{ 0xff, 1, { 0x10 } },
	{ 0x35, 1, { 0x00 } },
	{ 0x51, 2, { 0xff, 0x00 } },
	{ 0x53, 1, { 0x24 } },
	{ 0x55, 1, { 0x00 } },
	{ 0x29, 0, { 0 } },
	{ 0x11, 0, { 0 } },
	{ 0xff, 0, { 0 }, 70 },
	{ 0xff, 1, { 0x24 } },
	{ 0xfb, 1, { 0x01 } },
	{ 0xc3, 1, { 0x01 } },
	{ 0xc4, 1, { 0x05 } },
	{ 0xff, 1, { 0x10 } },
};

/* Vendor lcm_suspend_setting[]: display off then sleep in, with delays. */
static const struct csot_panel_cmd csot_suspend_cmds[] = {
	{ 0xff, 1, { 0x24 } },
	{ 0xfb, 1, { 0x01 } },
	{ 0xc3, 1, { 0x00 } },
	{ 0xff, 1, { 0x10 } },
	{ 0x28, 0, { 0 } },
	{ 0x00, 0, { 0 }, 20 },
	{ 0x10, 0, { 0 } },
	{ 0x00, 0, { 0 }, 60 },
};

static int csot_send_cmds(struct csot_nt36672a *ctx,
			  const struct csot_panel_cmd *cmds, size_t num)
{
	struct mipi_dsi_device *dsi = ctx->dsi;
	size_t i;
	int ret;

	for (i = 0; i < num; i++) {
		const struct csot_panel_cmd *c = &cmds[i];
		u8 buf[3];

		if (c->delay_ms) {
			msleep(c->delay_ms);
			continue;
		}
		buf[0] = c->cmd;
		buf[1] = c->data[0];
		buf[2] = c->data[1];
		ret = mipi_dsi_dcs_write_buffer(dsi, buf, 1 + c->len);
		if (ret < 0) {
			dev_err(ctx->dev, "DCS write 0x%02x failed: %d\n",
				c->cmd, ret);
			return ret;
		}
	}
	return 0;
}

static int csot_prepare(struct drm_panel *panel)
{
	struct csot_nt36672a *ctx = panel_to_csot(panel);
	int ret;

	/* Vendor lcm_init_power(): reset pulse low 5 ms, high 5 ms, low 1 ms,
	 * high 11 ms.  LCD bias is enabled by the LM36273 driver.
	 */
	if (ctx->reset) {
		gpiod_set_value_cansleep(ctx->reset, 0);
		msleep(5);
		gpiod_set_value_cansleep(ctx->reset, 1);
		msleep(5);
		gpiod_set_value_cansleep(ctx->reset, 0);
		msleep(1);
		gpiod_set_value_cansleep(ctx->reset, 1);
		msleep(11);
	}

	ret = csot_send_cmds(ctx, csot_init_cmds, ARRAY_SIZE(csot_init_cmds));
	if (ret)
		return ret;
	return 0;
}

static int csot_enable(struct drm_panel *panel)
{
	return 0;
}

static int csot_disable(struct drm_panel *panel)
{
	struct csot_nt36672a *ctx = panel_to_csot(panel);

	csot_send_cmds(ctx, csot_suspend_cmds, ARRAY_SIZE(csot_suspend_cmds));
	msleep(10);
	return 0;
}

static int csot_unprepare(struct drm_panel *panel)
{
	return 0;
}

static int csot_get_modes(struct drm_panel *panel,
			  struct drm_connector *connector)
{
	static const struct drm_display_mode mode = {
		/* 1216 x 2366 x 60 Hz = 172623 kHz */
		.clock = 172623,
		.hdisplay = 1080,
		.hsync_start = 1080 + 16,
		.hsync_end = 1080 + 16 + 56,
		.htotal = 1080 + 16 + 56 + 64,
		.vdisplay = 2340,
		.vsync_start = 2340 + 2,
		.vsync_end = 2340 + 2 + 10,
		.vtotal = 2340 + 2 + 10 + 14,
		.width_mm = 69,
		.height_mm = 150,
		.type = DRM_MODE_TYPE_DRIVER | DRM_MODE_TYPE_PREFERRED,
	};
	struct drm_display_mode *m;

	m = drm_mode_duplicate(connector->dev, &mode);
	if (!m)
		return -ENOMEM;
	drm_mode_set_name(m);
	m->type |= DRM_MODE_TYPE_PREFERRED;
	drm_mode_probed_add(connector, m);
	return 1;
}

static const struct drm_panel_funcs csot_panel_funcs = {
	.prepare = csot_prepare,
	.enable = csot_enable,
	.disable = csot_disable,
	.unprepare = csot_unprepare,
	.get_modes = csot_get_modes,
};

static int csot_panel_probe(struct mipi_dsi_device *dsi)
{
	struct device *dev = &dsi->dev;
	struct csot_nt36672a *ctx;
	int ret;

	ctx = devm_kzalloc(dev, sizeof(*ctx), GFP_KERNEL);
	if (!ctx)
		return -ENOMEM;
	ctx->dev = dev;
	ctx->dsi = dsi;

	ctx->reset = devm_gpiod_get_optional(dev, "reset", GPIOD_OUT_LOW);
	if (IS_ERR(ctx->reset))
		return dev_err_probe(dev, PTR_ERR(ctx->reset),
				     "failed to get reset GPIO\n");

	dsi->mode_flags = MIPI_DSI_MODE_VIDEO |
			  MIPI_DSI_MODE_VIDEO_SYNC_PULSE;
	dsi->format = MIPI_DSI_FMT_RGB888;
	dsi->lanes = 4;

	mipi_dsi_set_drvdata(dsi, ctx);
	drm_panel_init(&ctx->panel, dev, &csot_panel_funcs,
		       DRM_MODE_CONNECTOR_DSI);

	ret = drm_panel_of_backlight(&ctx->panel);
	if (ret)
		return dev_err_probe(dev, ret, "failed to get backlight\n");

	drm_panel_add(&ctx->panel);
	ret = mipi_dsi_attach(dsi);
	if (ret) {
		drm_panel_remove(&ctx->panel);
		return dev_err_probe(dev, ret, "failed to attach DSI host\n");
	}
	return 0;
}

static int csot_panel_remove(struct mipi_dsi_device *dsi)
{
	struct csot_nt36672a *ctx = mipi_dsi_get_drvdata(dsi);

	drm_panel_unprepare(&ctx->panel);
	drm_panel_disable(&ctx->panel);
	mipi_dsi_detach(dsi);
	drm_panel_remove(&ctx->panel);
	return 0;
}

static void csot_panel_shutdown(struct mipi_dsi_device *dsi)
{
	struct csot_nt36672a *ctx = mipi_dsi_get_drvdata(dsi);

	drm_panel_disable(&ctx->panel);
	drm_panel_unprepare(&ctx->panel);
}

static const struct of_device_id csot_panel_of_match[] = {
	{ .compatible = "csot,fhd-nt36672a-vdo" },
	{ }
};
MODULE_DEVICE_TABLE(of, csot_panel_of_match);

static struct mipi_dsi_driver csot_panel_driver = {
	.driver = {
		.name = "panel-csot-fhd-nt36672a",
		.of_match_table = csot_panel_of_match,
	},
	.probe = csot_panel_probe,
	.remove = csot_panel_remove,
	.shutdown = csot_panel_shutdown,
};
module_mipi_dsi_driver(csot_panel_driver);

MODULE_DESCRIPTION("CSOT FHD+ NT36672A DSI video panel (MT6785 begonia)");
MODULE_LICENSE("GPL v2");
