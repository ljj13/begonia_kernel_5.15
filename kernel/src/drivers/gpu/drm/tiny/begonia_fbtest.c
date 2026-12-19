// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_fbtest.c - visual bring-up pattern for the Xiaomi MT6785 begonia
 * LK framebuffer handoff.
 *
 * This is a built-in diagnostic consumer of the DRM framebuffer framework,
 * not a KMS driver.  simpledrm owns the LK reserved-memory region and exposes
 * its native format; this file only paints a deterministic test pattern:
 *
 *   mode bit 0: write the native scanout memory through screen_base
 *               (formats: ABGR8888, XRGB8888, ARGB8888, RGB565, RGB888)
 *   mode bit 1: paint simpledrm's fbdev shadow (XRGB8888) and mark the whole
 *               area damaged through drm_fb_helper_sys_copyarea(), which makes
 *               fbdev copy it into the GEM buffer and run dirtyfb
 *
 * The hardware is deliberately not reprogrammed.  If LK's OVL/RDMA/DSI is
 * still scanning the handed-over buffer, a pattern written here is visible.
 */
#include <linux/bitops.h>
#include <linux/fb.h>
#include <linux/io.h>
#include <linux/jiffies.h>
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/moduleparam.h>
#include <linux/types.h>
#include <linux/workqueue.h>

#include <drm/drm_device.h>
#include <drm/drm_fb_helper.h>
#include <drm/drm_fourcc.h>
#include <drm/drm_print.h>

#ifdef CONFIG_BEGONIA_BOOT_UI
#include <linux/begonia_boot_state.h>
#endif

#include "begonia_fbtest.h"
#include "begonia_heartbeat.h"
#ifdef CONFIG_BEGONIA_DASH2
#include "begonia_dash2.h"
#endif

#define BEGONIA_FBTEST_DIRECT	BIT(0)
#define BEGONIA_FBTEST_FBDEV	BIT(1)
#define BEGONIA_FBTEST_BOTH	(BEGONIA_FBTEST_DIRECT | BEGONIA_FBTEST_FBDEV)

/*
 * mode: 0 disables the test, 1 paints only screen_base, 2 uses only the fbdev
 * shadow/damage path, 3 (default) drives both paths.  Built-in parameters are
 * given on the kernel command line as begonia_fbtest.mode=...
 */
static int mode = BEGONIA_FBTEST_BOTH;
module_param(mode, int, 0444);
MODULE_PARM_DESC(mode, "Bitmask: 1=direct scanout memory, 2=fbdev shadow+damage, 3=both, 0=off");

/* Milliseconds each numbered stage stays current (stage 1 is at init). */
static int stage_ms = 1000;
module_param(stage_ms, int, 0444);
MODULE_PARM_DESC(stage_ms, "Milliseconds between numbered stage markers (100..60000)");

/* Highest stage marker to draw; digits 1..9 are available. */
static int last_stage = 6;
module_param(last_stage, int, 0444);
MODULE_PARM_DESC(last_stage, "Last numbered stage to display (1..9)");

/*
 * fbcon prints every kernel message into the same fbdev shadow.  A periodic
 * repaint keeps the diagnostic visible while the console is chatty.  Set
 * refresh_ms=0 to paint only when the stage number advances (or hold_ms=0 to
 * disable the heartbeat).
 */
static int refresh_ms = 1000;
module_param(refresh_ms, int, 0444);
MODULE_PARM_DESC(refresh_ms, "Heartbeat repaint interval in ms; 0 disables heartbeat");

static int hold_ms = 15000;
module_param(hold_ms, int, 0444);
MODULE_PARM_DESC(hold_ms, "Heartbeat duration in ms after the first paint; 0 disables heartbeat");

struct begonia_fbtest {
	struct delayed_work work;
	struct drm_device *dev;
	void __iomem *screen_base;
	unsigned int pitch;
	u32 hw_format;
	unsigned int width;
	unsigned int height;
	unsigned int mode;
	unsigned int stage;
	unsigned int nstages;
	unsigned int stage_ms;
	unsigned int tick_ms;
	unsigned int elapsed_ms;
	unsigned int hold_ms;
	bool heartbeat;
	bool active;
};

static struct begonia_fbtest fbtest;

static bool begonia_fbtest_hw_format_supported(u32 format)
{
	switch (format) {
	case DRM_FORMAT_ABGR8888:
	case DRM_FORMAT_XRGB8888:
	case DRM_FORMAT_ARGB8888:
	case DRM_FORMAT_RGB565:
	case DRM_FORMAT_RGB888:
		return true;
	default:
		return false;
	}
}

/*
 * Fill a clipped rectangle with one RGB colour.  The direct branch emits the
 * byte order of the native DRM format in memory; the shadow branch emits the
 * XRGB8888 layout expected from fbdev emulation.
 */
void begonia_fb_canvas_fill_rect(struct begonia_fb_canvas *c, unsigned int x,
			     unsigned int y, unsigned int w, unsigned int h,
			     u8 r, u8 g, u8 b)
{
	unsigned int row, i;

	if (!w || !h || x >= c->width || y >= c->height)
		return;
	if (w > c->width - x)
		w = c->width - x;
	if (h > c->height - y)
		h = c->height - y;

	if (c->shadow) {
		u32 val = (u32)b | ((u32)g << 8) | ((u32)r << 16);

		if (c->format == DRM_FORMAT_ARGB8888)
			val |= 0xff000000u;
		for (row = 0; row < h; row++) {
			u32 *p = (u32 *)(c->shadow +
					 (size_t)(y + row) * c->pitch +
					 (size_t)x * 4);
			for (i = 0; i < w; i++)
				p[i] = val;
		}
		return;
	}

	if (!c->hw)
		return;

	switch (c->format) {
	case DRM_FORMAT_ABGR8888: {
		/* memory bytes R,G,B,A -> 0xAABBGGRR */
		u32 val = (u32)r | ((u32)g << 8) | ((u32)b << 16) | 0xff000000u;

		for (row = 0; row < h; row++) {
			void __iomem *p = c->hw + (size_t)(y + row) * c->pitch +
					  (size_t)x * 4;
			for (i = 0; i < w; i++)
				writel(val, p + i * 4);
		}
		break;
	}
	case DRM_FORMAT_XRGB8888:
	case DRM_FORMAT_ARGB8888: {
		/* memory bytes B,G,R,X/A -> 0xXXRRGGBB */
		u32 val = (u32)b | ((u32)g << 8) | ((u32)r << 16);

		if (c->format == DRM_FORMAT_ARGB8888)
			val |= 0xff000000u;
		for (row = 0; row < h; row++) {
			void __iomem *p = c->hw + (size_t)(y + row) * c->pitch +
					  (size_t)x * 4;
			for (i = 0; i < w; i++)
				writel(val, p + i * 4);
		}
		break;
	}
	case DRM_FORMAT_RGB565: {
		u16 val = (u16)(((u16)(r >> 3) << 11) |
				((u16)(g >> 2) << 5) | (u16)(b >> 3));

		for (row = 0; row < h; row++) {
			void __iomem *p = c->hw + (size_t)(y + row) * c->pitch +
					  (size_t)x * 2;
			for (i = 0; i < w; i++)
				writew(val, p + i * 2);
		}
		break;
	}
	case DRM_FORMAT_RGB888:
		/* memory bytes B,G,R */
		for (row = 0; row < h; row++) {
			void __iomem *p = c->hw + (size_t)(y + row) * c->pitch +
					  (size_t)x * 3;
			for (i = 0; i < w; i++) {
				writeb(b, p);
				writeb(g, p + 1);
				writeb(r, p + 2);
				p += 3;
			}
		}
		break;
	default:
		break;
	}
}

static void canvas_fill_rgb(struct begonia_fb_canvas *c, unsigned int x,
			    unsigned int y, unsigned int w, unsigned int h,
			    u32 rgb)
{
	begonia_fb_canvas_fill_rect(c, x, y, w, h, (rgb >> 16) & 0xff,
			 (rgb >> 8) & 0xff, rgb & 0xff);
}

/* Vivid, distinct stage colours (0xRRGGBB). */
static u32 begonia_fbtest_stage_color(unsigned int stage)
{
	static const u32 colors[10] = {
		0xffffff,	/* 0: unused */
		0xff453a,	/* 1: red-orange */
		0xff9f0a,	/* 2: orange */
		0xffd60a,	/* 3: yellow */
		0x32d74b,	/* 4: green */
		0x40c8e0,	/* 5: cyan */
		0xbf5af2,	/* 6: purple */
		0xffffff,	/* 7: white */
		0xff375f,	/* 8: pink */
		0x64d2ff,	/* 9: light blue */
	};

	return colors[stage % 10];
}

#define SEG_A	BIT(0)
#define SEG_B	BIT(1)
#define SEG_C	BIT(2)
#define SEG_D	BIT(3)
#define SEG_E	BIT(4)
#define SEG_F	BIT(5)
#define SEG_G	BIT(6)

/* Large seven-segment digit: unmistakable even through a phone camera. */
static void draw_digit(struct begonia_fb_canvas *c, unsigned int stage, u32 color,
		       unsigned int panel_y, unsigned int panel_h)
{
	static const u8 segments[10] = {
		SEG_A | SEG_B | SEG_C | SEG_D | SEG_E | SEG_F,
		SEG_B | SEG_C,
		SEG_A | SEG_B | SEG_D | SEG_E | SEG_G,
		SEG_A | SEG_B | SEG_C | SEG_D | SEG_G,
		SEG_B | SEG_C | SEG_F | SEG_G,
		SEG_A | SEG_C | SEG_D | SEG_F | SEG_G,
		SEG_A | SEG_C | SEG_D | SEG_E | SEG_F | SEG_G,
		SEG_A | SEG_B | SEG_C,
		SEG_A | SEG_B | SEG_C | SEG_D | SEG_E | SEG_F | SEG_G,
		SEG_A | SEG_B | SEG_C | SEG_D | SEG_F | SEG_G,
	};
	unsigned int w = c->width, h = c->height;
	unsigned int t = w * 6 / 100;		/* bar thickness */
	unsigned int dw = w * 34 / 100;		/* digit box width */
	unsigned int dh = h * 28 / 100;		/* digit box height */
	unsigned int gap = w / 100;
	unsigned int x = (w - dw) / 2;
	unsigned int y = panel_y + (panel_h - dh) / 2;
	unsigned int mid = y + (dh - t) / 2;
	unsigned int bottom = y + dh - t;
	unsigned int hx = x + t + gap;
	unsigned int hw = dw - 2 * t - 2 * gap;
	unsigned int vtop = y + t + gap;
	unsigned int vbot = mid + t + gap;
	unsigned int vh = (dh - 3 * t) / 2 - 2 * gap;
	u8 mask;

	if (w < 320 || h < 320)
		return;
	if (!hw || !vh || (int)hw < 0 || (int)vh < 0 || vtop + vh >= bottom)
		return;

	mask = segments[stage % 10];

	if (mask & SEG_A)
		canvas_fill_rgb(c, hx, y, hw, t, color);
	if (mask & SEG_G)
		canvas_fill_rgb(c, hx, mid, hw, t, color);
	if (mask & SEG_D)
		canvas_fill_rgb(c, hx, bottom, hw, t, color);
	if (mask & SEG_F)
		canvas_fill_rgb(c, x, vtop, t, vh, color);
	if (mask & SEG_E)
		canvas_fill_rgb(c, x, vbot, t, vh, color);
	if (mask & SEG_B)
		canvas_fill_rgb(c, x + dw - t, vtop, t, vh, color);
	if (mask & SEG_C)
		canvas_fill_rgb(c, x + dw - t, vbot, t, vh, color);
}

/*
 * Pattern layout, top to bottom (all positions derived from the actual mode):
 *   - dark grey background everywhere
 *   - fixed top-left status square in the current stage colour
 *   - eight full-width vertical bars: W Y C G M R B K
 *   - seven small RGB blocks: R G B W Y C M, centred on one row
 *   - dark navy panel with a thin border and a huge stage digit
 *   - bottom row of last_stage progress pips: white=done, stage colour=now,
 *     dark grey=pending
 */
static void begonia_fbtest_draw(struct begonia_fb_canvas *c, unsigned int stage,
				unsigned int nstages)
{
	static const u32 bars[8] = {
		0xffffff, 0xffff00, 0x00ffff, 0x00ff00,
		0xff00ff, 0xff0000, 0x0000ff, 0x000000,
	};
	static const u32 blocks[7] = {
		0xff0000, 0x00ff00, 0x0000ff, 0xffffff,
		0xffff00, 0x00ffff, 0xff00ff,
	};
	unsigned int w = c->width, h = c->height;
	unsigned int color = begonia_fbtest_stage_color(stage);
	unsigned int y, bh, block, panel_x, panel_y, panel_w, panel_h, border;
	unsigned int pip, pip_gap, pips_w, pip_x, pip_y;
	unsigned int i;

	if (w < 320 || h < 320)
		return;

	/* Background. */
	canvas_fill_rgb(c, 0, 0, w, h, 0x181818);

	/* Fixed-position stage status square (top-left, in the header). */
	canvas_fill_rgb(c, w * 3 / 100, h / 100, w * 9 / 100, w * 9 / 100,
			color);

	/* RGB colour bars across the full width. */
	y = h * 6 / 100;
	bh = h * 25 / 100;
	for (i = 0; i < 8; i++) {
		unsigned int x1 = i * w / 8;
		unsigned int x2 = (i + 1) * w / 8;

		canvas_fill_rgb(c, x1, y, x2 - x1, bh, bars[i]);
	}

	/* Seven small, well-separated colour blocks on a dark background. */
	block = w / 12;
	y = h * 33 / 100;
	for (i = 0; i < 7; i++) {
		unsigned int center = (unsigned int)(((unsigned long)(2 * i + 1) * w) / 14);
		unsigned int x = center - block / 2;

		canvas_fill_rgb(c, x, y, block, block, blocks[i]);
	}

	/* Large stage panel with digit. */
	panel_x = w * 8 / 100;
	panel_w = w * 84 / 100;
	panel_y = h * 39 / 100;
	panel_h = h * 41 / 100;
	canvas_fill_rgb(c, panel_x, panel_y, panel_w, panel_h, 0x18243a);
	border = w / 270;
	if (!border)
		border = 1;
	canvas_fill_rgb(c, panel_x, panel_y, panel_w, border, 0x3c5678);
	canvas_fill_rgb(c, panel_x, panel_y + panel_h - border, panel_w,
			border, 0x3c5678);
	canvas_fill_rgb(c, panel_x, panel_y, border, panel_h, 0x3c5678);
	canvas_fill_rgb(c, panel_x + panel_w - border, panel_y, border,
			panel_h, 0x3c5678);
	/* draw_digit uses absolute coordinates and the full mode width/height. */
	draw_digit(c, stage, color, panel_y, panel_h);

	/* Fixed bottom progress/status row. */
	pip = w * 5 / 100;
	pip_gap = w * 2 / 100;
	pips_w = nstages * pip + (nstages - 1) * pip_gap;
	pip_x = (w - pips_w) / 2;
	pip_y = h * 89 / 100;
	for (i = 0; i < nstages; i++) {
		u32 pc;

		if (i + 1 < stage)
			pc = 0xffffff;
		else if (i + 1 == stage)
			pc = color;
		else
			pc = 0x4a4a4a;
		canvas_fill_rgb(c, pip_x + i * (pip + pip_gap), pip_y, pip, pip,
				pc);
	}
}

static void begonia_fbtest_paint(struct begonia_fbtest *t)
{
	struct drm_device *dev = t->dev;

	if (t->mode & BEGONIA_FBTEST_DIRECT) {
		struct begonia_fb_canvas c = {
			.width = t->width,
			.height = t->height,
			.pitch = t->pitch,
			.format = t->hw_format,
			.hw = t->screen_base,
		};

		begonia_fbtest_draw(&c, t->stage, t->nstages);
	}

	if (t->mode & BEGONIA_FBTEST_FBDEV) {
		struct drm_fb_helper *helper = dev->fb_helper;
		struct fb_info *info;
		struct begonia_fb_canvas c;
		struct fb_copyarea area = {
			.dx = 0, .dy = 0,
			.width = 0, .height = 0,
			.sx = 0, .sy = 0,
		};

		if (!helper || !helper->fb || !helper->fbdev)
			return;
		info = helper->fbdev;
		if (!info->screen_buffer)
			return;

		c.width = info->var.xres;
		c.height = info->var.yres;
		c.pitch = info->fix.line_length;
		c.format = helper->fb->format->format;
		c.hw = NULL;
		c.shadow = (u8 *)info->screen_buffer;
		begonia_fbtest_draw(&c, t->stage, t->nstages);

		/*
		 * A full-screen self-copy leaves the shadow pixels unchanged but
		 * goes through the fbdev damage wrapper.  The worker then copies
		 * the shadow into simpledrm's GEM buffer and calls dirtyfb,
		 * driving simpledrm's atomic update path.  This is the only
		 * reason the fbdev half uses the DRM fbdev framework at all.
		 */
		wmb();
		area.width = c.width;
		area.height = c.height;
		drm_fb_helper_sys_copyarea(info, &area);
	}
}

static void begonia_fbtest_work(struct work_struct *work)
{
	struct begonia_fbtest *t = container_of(work, struct begonia_fbtest,
						work.work);
	struct drm_device *dev = READ_ONCE(t->dev);
	unsigned int desired;
	bool advanced;

	if (!READ_ONCE(t->active) || !dev)
		return;

	if (!t->heartbeat) {
		if (t->stage >= t->nstages)
			return;
		t->stage++;
		begonia_fbtest_paint(t);
		if (t->stage < t->nstages)
			queue_delayed_work(system_wq, &t->work,
					   msecs_to_jiffies(t->tick_ms));
		return;
	}

	t->elapsed_ms += t->tick_ms;
	desired = 1 + t->elapsed_ms / t->stage_ms;
	if (desired > t->nstages)
		desired = t->nstages;
	advanced = desired != t->stage;
	t->stage = desired;

	/* At the end of the hold period, stop unless this tick reaches the final stage. */
	if (t->elapsed_ms >= t->hold_ms && !advanced && t->stage == t->nstages)
		return;

	if (!READ_ONCE(t->active) || !t->dev)
		return;
	begonia_fbtest_paint(t);

	if (t->elapsed_ms >= t->hold_ms)
		return;
	queue_delayed_work(system_wq, &t->work, msecs_to_jiffies(t->tick_ms));
}

void begonia_fbtest_init(struct drm_device *dev, void __iomem *screen_base,
			 unsigned int pitch, u32 format,
			 unsigned int width, unsigned int height)
{
	struct begonia_fbtest *t = &fbtest;
	struct drm_fb_helper *helper;
	int req_mode = mode;
	int req_stage = stage_ms;
	int req_last = last_stage;
	int req_refresh = refresh_ms;
	int req_hold = hold_ms;
	int eff_mode;
	unsigned int min_hold;

	if (t->active) {
		drm_warn(dev, "begonia-fbtest: already active, ignoring second instance\n");
		return;
	}
#ifdef CONFIG_BEGONIA_DASH2
	/*
	 * P3-E.8 Dashboard 2.0 owns the framebuffer when enabled.  It is built
	 * exclusively with simpledrm and never touches native DRM/DSI.
	 */
	if (begonia_dash2_init(dev, screen_base, pitch, format, width, height))
		return;
#endif
	/* The boot dashboard owns the framebuffer when available. */
	if (begonia_boot_ui_init(dev))
		return;
	/*
	 * P3-E.6.2: the low-dependency heartbeat is the next claimant.  Like
	 * the dashboard it only runs from this point, i.e. after simpledrm has
	 * registered both its DRM device and generic fbdev.  It has no
	 * boot_state dependency; the legacy self-test remains the fallback.
	 */
	if (begonia_heartbeat_init(dev, screen_base, pitch, format, width,
				   height))
		return;
	if (req_mode <= 0 || !(req_mode & BEGONIA_FBTEST_BOTH))
		return;

	eff_mode = req_mode & BEGONIA_FBTEST_BOTH;
	if (width < 320 || height < 320) {
		drm_warn(dev, "begonia-fbtest: mode %ux%u too small, disabled\n",
			 width, height);
		return;
	}

	if (eff_mode & BEGONIA_FBTEST_DIRECT) {
		if (!screen_base || !pitch || !begonia_fbtest_hw_format_supported(format)) {
			drm_warn(dev, "begonia-fbtest: direct path unavailable (base=%p pitch=%u fourcc=%p4cc), dropping it\n",
				 screen_base, pitch, &format);
			eff_mode &= ~BEGONIA_FBTEST_DIRECT;
		}
	}

	if (eff_mode & BEGONIA_FBTEST_FBDEV) {
		helper = dev->fb_helper;
		if (!helper || !helper->fb || !helper->fbdev ||
		    !helper->fbdev->screen_buffer) {
			drm_warn(dev, "begonia-fbtest: fbdev shadow unavailable, dropping fbdev path\n");
			eff_mode &= ~BEGONIA_FBTEST_FBDEV;
		} else if (helper->fb->format->format != DRM_FORMAT_XRGB8888 &&
			   helper->fb->format->format != DRM_FORMAT_ARGB8888) {
			drm_warn(dev, "begonia-fbtest: fbdev shadow format %p4cc unsupported, dropping fbdev path\n",
				 &helper->fb->format->format);
			eff_mode &= ~BEGONIA_FBTEST_FBDEV;
		}
	}

	if (!eff_mode) {
		drm_warn(dev, "begonia-fbtest: no usable paint path, disabled\n");
		return;
	}

	if (req_last < 1)
		req_last = 1;
	if (req_last > 9)
		req_last = 9;
	if (req_stage < 100)
		req_stage = 100;
	if (req_stage > 60000)
		req_stage = 60000;
	if (req_refresh < 0)
		req_refresh = 0;
	if (req_refresh > 0 && req_refresh < 20)
		req_refresh = 20;
	if (req_refresh > 60000)
		req_refresh = 60000;
	if (req_hold < 0)
		req_hold = 0;
	if (req_hold > 3600000)
		req_hold = 3600000;

	t->dev = dev;
	t->screen_base = screen_base;
	t->pitch = pitch;
	t->hw_format = format;
	t->width = width;
	t->height = height;
	t->mode = eff_mode;
	t->stage = 1;
	t->nstages = req_last;
	t->stage_ms = req_stage;
	t->elapsed_ms = 0;

	min_hold = (t->nstages - 1) * t->stage_ms;
	t->heartbeat = req_refresh > 0 && req_hold > 0;
	if (t->heartbeat) {
		t->tick_ms = min(req_refresh, req_stage);
		/* Always keep running long enough to reach the final stage. */
		t->hold_ms = max_t(unsigned int, req_hold, min_hold);
	} else {
		t->tick_ms = req_stage;
		t->hold_ms = min_hold;
	}

	INIT_DELAYED_WORK(&t->work, begonia_fbtest_work);
	WRITE_ONCE(t->active, true);

#ifdef CONFIG_BEGONIA_BOOT_UI
	if (t->mode & BEGONIA_FBTEST_FBDEV) {
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DISPLAY,
				       BEGONIA_BOOT_READY, 0,
				       "fbtest fbdev %ux%u active",
				       t->width, t->height);
		begonia_boot_state_msg("fbtest: self-test active on fbdev %ux%u",
				       t->width, t->height);
	} else {
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DISPLAY,
				       BEGONIA_BOOT_UNVERIFIED, 0,
				       "fbtest direct-only; fbdev unverified");
	}
#endif

	drm_info(dev, "begonia-fbtest: active mode=%u stage=1/%u stage_ms=%u tick_ms=%u hold_ms=%u format=%p4cc %ux%u pitch=%u\n",
		 t->mode, t->nstages, t->stage_ms, t->tick_ms, t->hold_ms,
		 &t->hw_format, t->width, t->height, t->pitch);

	/* Paint first; do not print anything through fbcon after this point. */
	begonia_fbtest_paint(t);

	if (t->nstages > 1 || t->heartbeat)
		queue_delayed_work(system_wq, &t->work,
				   msecs_to_jiffies(t->tick_ms));
}

void begonia_fbtest_fini(struct drm_device *dev)
{
	struct begonia_fbtest *t = &fbtest;

	/* A dashboard or heartbeat may be active while the self-test is not. */
	begonia_boot_ui_fini(dev);
#ifdef CONFIG_BEGONIA_DASH2
	begonia_dash2_fini(dev);
#endif
	begonia_heartbeat_fini(dev);
	if (!t->active || t->dev != dev)
		return;

	WRITE_ONCE(t->active, false);
	cancel_delayed_work_sync(&t->work);
	t->dev = NULL;
	t->mode = 0;
	t->heartbeat = false;
}

MODULE_DESCRIPTION("Begonia LK-handoff framebuffer visual bring-up pattern");
MODULE_LICENSE("GPL");
