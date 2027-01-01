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
#include <linux/begonia_panel.h>
#include <linux/begonia_bias.h>
#include <linux/mutex.h>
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
	bool prepared;
	struct backlight_device *bias_bl;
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
		if (IS_ENABLED(CONFIG_BEGONIA_DSI_PANEL_STRICT) && ret >= 0 &&
		    ret != 1 + c->len)
			ret = -EIO;
		if (ret < 0) {
			dev_err(ctx->dev, "DCS write 0x%02x failed: %d\n",
				c->cmd, ret);
			return ret;
		}
	}
	return 0;
}

#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
static DEFINE_MUTEX(csot_lock);
static struct csot_nt36672a *csot_owner;
static u8 csot_bytes[BEGONIA_LOCKDOWN_SIZE];
static int csot_status = -EPROBE_DEFER;

int begonia_panel_get_lockdown(u8 *out, size_t len)
{
	int ret;

	if (!out || len != BEGONIA_LOCKDOWN_SIZE)
		return -EINVAL;
	mutex_lock(&csot_lock);
	ret = csot_status;
	if (!ret)
		memcpy(out, csot_bytes, len);
	mutex_unlock(&csot_lock);
	return ret;
}

static void csot_invalidate(struct csot_nt36672a *ctx)
{
	mutex_lock(&csot_lock);
	if (csot_owner == ctx) {
		csot_owner = NULL;
		csot_status = -EPROBE_DEFER;
		memset(csot_bytes, 0, sizeof(csot_bytes));
	}
	mutex_unlock(&csot_lock);
}

static int csot_measure(struct csot_nt36672a *ctx)
{
	struct device_node *np;
	u8 measured[BEGONIA_LOCKDOWN_SIZE] = {};
	int ret;

	if (!of_property_read_bool(ctx->dev->of_node, "xiaomi,allow-csot-lockdown-read"))
		return 0;
	for_each_compatible_node(np, NULL, "csot,fhd-nt36672a-vdo") {
		if (np != ctx->dev->of_node && of_device_is_available(np)) {
			of_node_put(np);
			return -EINVAL;
		}
	}
	mutex_lock(&csot_lock);
	if (csot_owner && csot_owner != ctx) {
		mutex_unlock(&csot_lock);
		return -EBUSY;
	}
	/* A failed prepare never reaches prepared=true, so disable may
	 * legitimately skip invalidation. Keep the DSI errno for prepare,
	 * not as a permanent probe result for the waiting SPI consumer.
	 */
	ret = mt6785_csot_read_lockdown(ctx->dsi, measured);
	if (ret) {
		csot_owner = NULL;
		csot_status = -EPROBE_DEFER;
		memset(csot_bytes, 0, sizeof(csot_bytes));
	} else {
		csot_owner = ctx;
		memcpy(csot_bytes, measured, sizeof(csot_bytes));
		csot_status = 0;
	}
	mutex_unlock(&csot_lock);
	return ret;
}
#endif

static int csot_prepare(struct drm_panel *panel)
{
	struct csot_nt36672a *ctx = panel_to_csot(panel);
	int ret;

	if (IS_ENABLED(CONFIG_BEGONIA_DSI_PANEL_STRICT) && ctx->prepared)
		return 0;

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
#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
	if (!ret)
		ret = csot_measure(ctx);
#endif
	if (IS_ENABLED(CONFIG_BEGONIA_DSI_PANEL_STRICT)) {
		if (ret)
			gpiod_set_value_cansleep(ctx->reset, 0);
		else {
			ctx->prepared = true;
#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
			/* Never invoke the consumer under csot_lock. The
			 * no-permission path also returns 0 from csot_measure.
			 */
			if (of_property_read_bool(ctx->dev->of_node,
						  "xiaomi,allow-csot-lockdown-read"))
				begonia_nvt_panel_ready();
#endif
		}
	}
	return ret;
}

static int csot_enable(struct drm_panel *panel)
{
	struct csot_nt36672a *ctx = panel_to_csot(panel);
	int ret, off;

	if (!IS_ENABLED(CONFIG_BEGONIA_DSI_PANEL_STRICT))
		return 0;
	if (!ctx->prepared)
		return -EIO;
	ret = backlight_set_blank_checked(ctx->bias_bl, false);
	if (ret < 0) {
		/* A failed update may already have enabled the current sink. */
		off = backlight_set_blank_checked(ctx->bias_bl, true);
		if (off < 0)
			dev_err(ctx->dev, "backlight rollback failed: %d\n", off);
	}
	return ret;
}

static int csot_disable(struct drm_panel *panel)
{
	struct csot_nt36672a *ctx = panel_to_csot(panel);
	int ret, off = 0;

	if (IS_ENABLED(CONFIG_BEGONIA_DSI_PANEL_STRICT)) {
		if (!ctx->prepared)
			return 0;
		off = backlight_set_blank_checked(ctx->bias_bl, true);
	}
#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
	csot_invalidate(ctx);
#endif
	ret = csot_send_cmds(ctx, csot_suspend_cmds, ARRAY_SIZE(csot_suspend_cmds));
	msleep(10);
	if (IS_ENABLED(CONFIG_BEGONIA_DSI_PANEL_STRICT)) {
		ctx->prepared = false;
		if (off && ret)
			dev_err(ctx->dev, "DCS suspend also failed: %d\n", ret);
		return off ?: ret;
	}
	return 0;
}

static int csot_unprepare(struct drm_panel *panel)
{
	/* A failed enable can skip disable. Do not retain prepared state
	 * or publish a stale lockdown measurement across that unwind.
	 */
	if (IS_ENABLED(CONFIG_BEGONIA_DSI_PANEL_STRICT))
		return csot_disable(panel);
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

#if IS_ENABLED(CONFIG_BEGONIA_DSI_PANEL_STRICT)
/* Called in the same serialized modeset as panel_bridge_pre_enable(). */
bool begonia_csot_prepared(struct drm_panel *panel)
{
	return panel && panel->funcs == &csot_panel_funcs &&
		panel_to_csot(panel)->prepared;
}

static void csot_put_backlight(void *data)
{
	struct backlight_device *bl = data;

	put_device(&bl->dev);
}

static int csot_get_bias(struct csot_nt36672a *ctx)
{
	struct device_node *provider, *explicit;
	struct backlight_device *bl;
	int ret;

	provider = begonia_bias_find();
	if (IS_ERR(provider))
		return PTR_ERR(provider);
	if (of_find_property(ctx->dev->of_node, "backlight", NULL)) {
		explicit = of_parse_phandle(ctx->dev->of_node, "backlight", 0);
		ret = explicit == provider &&
		      of_property_count_u32_elems(ctx->dev->of_node, "backlight") == 1 ?
		      0 : -EINVAL;
		of_node_put(explicit);
		if (ret) {
			of_node_put(provider);
			return ret;
		}
	}
	bl = of_find_backlight_by_node(provider);
	of_node_put(provider);
	if (!bl)
		return -EPROBE_DEFER;
	ret = devm_add_action_or_reset(ctx->dev, csot_put_backlight, bl);
	if (!ret) {
		/* Strict mode owns the transitions: DRM 5.15 logs errors
		 * from panel.backlight but returns success to its caller.
		 */
		ctx->bias_bl = bl;
	}
	return ret;
}
#endif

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
	if (IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)) {
		int len;

		if (of_find_property(dev->of_node, "xiaomi,allow-csot-lockdown-read",
				     &len) && len)
			return -EINVAL;
	}

	if (IS_ENABLED(CONFIG_BEGONIA_DSI_PANEL_STRICT))
		ctx->reset = devm_gpiod_get(dev, "reset", GPIOD_ASIS);
	else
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

#if IS_ENABLED(CONFIG_BEGONIA_DSI_PANEL_STRICT)
	ret = csot_get_bias(ctx);
	if (!ret)
		ret = gpiod_direction_output(ctx->reset, 0);
#else
	ret = drm_panel_of_backlight(&ctx->panel);
#endif
	if (ret)
		return dev_err_probe(dev, ret, "backlight or reset setup failed\n");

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

	if (IS_ENABLED(CONFIG_BEGONIA_DSI_PANEL_STRICT)) {
		drm_panel_disable(&ctx->panel);
		drm_panel_unprepare(&ctx->panel);
	} else {
		drm_panel_unprepare(&ctx->panel);
		drm_panel_disable(&ctx->panel);
	}
#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
	csot_invalidate(ctx);
#endif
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
