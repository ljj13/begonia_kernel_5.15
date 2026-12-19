// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_heartbeat.c - P3-E.6.2 low-dependency heartbeat display.
 *
 * Uses only the P3-E.2 device-verified simpledrm route A framebuffer, the
 * shared native-format/ABGR8888 canvas writer and simpledrm's generic fbdev
 * shadow/damage worker.  It deliberately has no Boot State, boot-UI, native
 * DRM, panel, PHY or backlight dependency.  Its only inputs after init are
 * the kernel release string, a local heartbeat counter and the monotonic
 * clock; it is started from simpledrm probe after fbdev registration and
 * updates once per second from a delayed work item in process context.
 */
#include <linux/align.h>
#include <linux/compiler.h>
#include <linux/fb.h>
#include <linux/font.h>
#include <linux/io.h>
#include <linux/jiffies.h>
#include <linux/kernel.h>
#include <linux/ktime.h>
#include <linux/minmax.h>
#include <linux/module.h>
#include <linux/string.h>
#include <linux/timekeeping.h>
#include <linux/types.h>
#include <linux/utsname.h>
#include <linux/workqueue.h>
#include <linux/preempt.h>

#include <drm/drm_device.h>
#include <drm/drm_fb_helper.h>
#include <drm/drm_fourcc.h>
#include <drm/drm_print.h>

#include "begonia_fbtest.h"
#include "begonia_heartbeat.h"

#define BEGONIA_HB_TICK_MS	1000
#define BEGONIA_HB_MIN_DIM	320
#define BEGONIA_HB_MAX_DIM	16384

/* Colours are 0xRRGGBB. */
#define BEGONIA_HB_BG		0x0b1220
#define BEGONIA_HB_PANEL	0x142338
#define BEGONIA_HB_BORDER	0x3b82f6
#define BEGONIA_HB_TITLE	0x7dd3fc
#define BEGONIA_HB_KERNEL	0xe2e8f0
#define BEGONIA_HB_STAGE	0xfbbf24
#define BEGONIA_HB_UPTIME	0x86efac
#define BEGONIA_HB_COUNTER	0xfef08a

struct begonia_heartbeat {
	struct delayed_work work;
	struct drm_device *dev;
	struct fb_info *info;
	void __iomem *screen_base;
	unsigned int scan_pitch;
	u32 scan_format;
	unsigned int width;
	unsigned int height;
	unsigned int pitch;
	u32 shadow_format;
	unsigned long long counter;
	bool direct;
	bool active;
};

static struct begonia_heartbeat heartbeat;

struct begonia_hb_layout {
	unsigned int x, y, w, h;
	unsigned int pad, inner_w;
	unsigned int title_rel, title_h, title_gap, ts;
	unsigned int body_rel, line_h, line_gap, line_adv, bs;
};

static unsigned int begonia_hb_title_scale(unsigned int width)
{
	if (width >= 1000)
		return 5;
	if (width >= 720)
		return 4;
	if (width >= 480)
		return 3;
	return 2;
}

static unsigned int begonia_hb_body_scale(unsigned int width)
{
	if (width >= 1000)
		return 4;
	if (width >= 720)
		return 3;
	if (width >= 480)
		return 2;
	return 1;
}

static void begonia_hb_layout_calc(struct begonia_hb_layout *g,
				   unsigned int width, unsigned int height)
{
	memset(g, 0, sizeof(*g));
	g->x = max_t(unsigned int, width / 24, 12);
	g->w = width - 2 * g->x;
	g->pad = max_t(unsigned int, width / 36, 10);
	g->inner_w = g->w - 2 * g->pad;
	g->ts = begonia_hb_title_scale(width);
	g->bs = begonia_hb_body_scale(width);
	g->title_rel = g->pad;
	g->title_h = 16 * g->ts;
	g->title_gap = g->ts * 6;
	g->body_rel = g->title_rel + g->title_h + g->title_gap;
	g->line_h = 16 * g->bs;
	g->line_gap = g->bs * 6;
	g->line_adv = g->line_h + g->line_gap;
	g->h = g->body_rel + 3 * g->line_adv + g->line_h + g->pad;
	g->y = max_t(unsigned int, height / 8, g->x);
	if (g->h + g->y > height - g->x)
		g->y = (height > g->h + g->x) ? height - g->x - g->h : g->x;
}

static void begonia_hb_fill(struct begonia_fb_canvas *c, unsigned int x,
			    unsigned int y, unsigned int w, unsigned int h,
			    u32 rgb)
{
	begonia_fb_canvas_fill_rect(c, x, y, w, h,
				    (rgb >> 16) & 0xff, (rgb >> 8) & 0xff,
				    rgb & 0xff);
}

static unsigned int begonia_hb_fit(const struct begonia_hb_layout *g,
				   const char *text, unsigned int desired)
{
	size_t len = strlen(text);

	while (desired > 1 && len * 8u * desired > g->inner_w)
		desired--;
	return desired;
}

/* Draw one ASCII line with the kernel's built-in VGA 8x16 glyph table. */
static void begonia_hb_text(struct begonia_fb_canvas *c,
			    const struct begonia_hb_layout *g,
			    unsigned int x, unsigned int y, const char *text,
			    unsigned int scale, u32 rgb)
{
	unsigned int i, row, col;
	u8 r = (rgb >> 16) & 0xff;
	u8 gr = (rgb >> 8) & 0xff;
	u8 b = rgb & 0xff;

	if (!font_vga_8x16.data || !scale)
		return;
	for (i = 0; text[i]; i++) {
		unsigned char ch = text[i];
		const u8 *glyph;

		if (ch < 0x20 || ch >= 0x7f)
			ch = '?';
		glyph = (const u8 *)font_vga_8x16.data + (unsigned int)ch * 16;
		for (row = 0; row < 16; row++) {
			u8 bits = glyph[row];

			if (!bits)
				continue;
			for (col = 0; col < 8; col++) {
				if (!(bits & (0x80u >> col)))
					continue;
				begonia_fb_canvas_fill_rect(c,
					x + (i * 8 + col) * scale,
					y + row * scale, scale, scale, r, gr, b);
			}
		}
	}
}

/*
 * Paint exactly these five lines: the product title, kernel release, local
 * boot-stage tag, uptime and heartbeat counter.  "full" is true only for the
 * initial paint (whole framebuffer background); every later tick repaints
 * only the compact panel and damages only that rectangle.
 */
static void begonia_hb_draw(struct begonia_fb_canvas *c, time64_t uptime,
			    unsigned long long counter, bool full)
{
	static const char *const stage = "heartbeat-ready";
	struct begonia_hb_layout g;
	char kernel_line[160];
	char stage_line[64];
	char uptime_line[64];
	char counter_line[64];
	unsigned int ty, ks, ss, us, cs, border;

	begonia_hb_layout_calc(&g, c->width, c->height);
	if (full)
		begonia_hb_fill(c, 0, 0, c->width, c->height,
				BEGONIA_HB_BG);

	/* Compact high-contrast panel; remains visible over fbcon traffic. */
	begonia_hb_fill(c, g.x, g.y, g.w, g.h, BEGONIA_HB_PANEL);
	border = max_t(unsigned int, c->width / 360, 2);
	begonia_hb_fill(c, g.x, g.y, g.w, border, BEGONIA_HB_BORDER);
	begonia_hb_fill(c, g.x, g.y + g.h - border, g.w, border,
			BEGONIA_HB_BORDER);
	begonia_hb_fill(c, g.x, g.y, border, g.h, BEGONIA_HB_BORDER);
	begonia_hb_fill(c, g.x + g.w - border, g.y, border, g.h,
			BEGONIA_HB_BORDER);

	begonia_hb_text(c, &g, g.x + g.pad, g.y + g.title_rel,
			"BEGONIA 5.15", g.ts, BEGONIA_HB_TITLE);

	snprintf(kernel_line, sizeof(kernel_line), "Kernel: %s",
		 utsname()->release);
	snprintf(stage_line, sizeof(stage_line), "Boot stage: %s", stage);
	snprintf(uptime_line, sizeof(uptime_line), "Uptime: %lld s",
		 (long long)uptime);
	snprintf(counter_line, sizeof(counter_line), "Heartbeat: %llu",
		 counter);

	ks = begonia_hb_fit(&g, kernel_line, g.bs);
	ss = begonia_hb_fit(&g, stage_line, g.bs);
	us = begonia_hb_fit(&g, uptime_line, g.bs);
	cs = begonia_hb_fit(&g, counter_line, g.bs);

	ty = g.y + g.body_rel;
	begonia_hb_text(c, &g, g.x + g.pad, ty, kernel_line, ks,
			BEGONIA_HB_KERNEL);
	ty += g.line_adv;
	begonia_hb_text(c, &g, g.x + g.pad, ty, stage_line, ss,
			BEGONIA_HB_STAGE);
	ty += g.line_adv;
	begonia_hb_text(c, &g, g.x + g.pad, ty, uptime_line, us,
			BEGONIA_HB_UPTIME);
	ty += g.line_adv;
	begonia_hb_text(c, &g, g.x + g.pad, ty, counter_line, cs,
			BEGONIA_HB_COUNTER);
}

static void begonia_hb_damage(struct fb_info *info, unsigned int x,
			      unsigned int y, unsigned int w, unsigned int h)
{
	struct fb_copyarea area;

	if (!info || x >= info->var.xres || y >= info->var.yres)
		return;
	if (w > info->var.xres - x)
		w = info->var.xres - x;
	if (h > info->var.yres - y)
		h = info->var.yres - y;
	if (!w || !h)
		return;

	memset(&area, 0, sizeof(area));
	area.sx = x;
	area.sy = y;
	area.dx = x;
	area.dy = y;
	area.width = w;
	area.height = h;
	/* Publish all shadow stores before queueing the fbdev damage worker. */
	wmb();
	drm_fb_helper_sys_copyarea(info, &area);
}

static void begonia_hb_paint(struct begonia_heartbeat *t, struct fb_info *info,
			     bool full)
{
	time64_t uptime = ktime_get_seconds();
	struct begonia_hb_layout g;
	struct begonia_fb_canvas c;

	if (t->direct) {
		memset(&c, 0, sizeof(c));
		c.width = t->width;
		c.height = t->height;
		c.pitch = t->scan_pitch;
		c.format = t->scan_format;
		c.hw = t->screen_base;
		begonia_hb_draw(&c, uptime, t->counter, full);
	}

	memset(&c, 0, sizeof(c));
	c.width = t->width;
	c.height = t->height;
	c.pitch = t->pitch;
	c.format = t->shadow_format;
	c.shadow = (u8 *)info->screen_buffer;
	begonia_hb_draw(&c, uptime, t->counter, full);

	begonia_hb_layout_calc(&g, t->width, t->height);
	if (full)
		begonia_hb_damage(info, 0, 0, t->width, t->height);
	else
		begonia_hb_damage(info, g.x, g.y, g.w, g.h);
}

static void begonia_heartbeat_work(struct work_struct *work)
{
	struct begonia_heartbeat *t = container_of(work,
						   struct begonia_heartbeat,
						   work.work);
	struct drm_device *dev = READ_ONCE(t->dev);
	struct drm_fb_helper *helper;
	struct fb_info *info;

	if (!READ_ONCE(t->active) || !dev)
		return;
	helper = READ_ONCE(dev->fb_helper);
	if (!helper || READ_ONCE(helper->dev) != dev)
		return;
	info = READ_ONCE(helper->fbdev);
	if (info != t->info || !info || !info->screen_buffer ||
	    info->state != FBINFO_STATE_RUNNING)
		return;

	t->counter++;
	begonia_hb_paint(t, info, false);
	if (!READ_ONCE(t->active) || READ_ONCE(t->dev) != dev)
		return;
	queue_delayed_work(system_wq, &t->work,
			   msecs_to_jiffies(BEGONIA_HB_TICK_MS));
}

static bool begonia_hb_scan_format_ok(u32 format)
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

bool begonia_heartbeat_init(struct drm_device *dev, void __iomem *screen_base,
			    unsigned int scan_pitch, u32 scan_format,
			    unsigned int scan_width, unsigned int scan_height)
{
	struct begonia_heartbeat *t = &heartbeat;
	struct drm_fb_helper *helper;
	struct fb_info *info;
	struct begonia_hb_layout g;
	size_t fb_size;
	unsigned int scan_bpp;
	u32 shadow_format;

	if (!dev)
		return false;
	if (READ_ONCE(t->active)) {
		drm_info(dev, "begonia-heartbeat: already active\n");
		return true;
	}


	/*
	 * Only run in a real task context with the scheduler's system_wq
	 * already available.  Timekeeping is only read below (probe context
	 * after fbdev registration) and in the delayed worker, never from
	 * setup_arch or an early DT fixup.
	 */
	if (!system_wq || !in_task()) {
		drm_warn(dev, "begonia-heartbeat: scheduler/workqueue not ready; disabled\n");
		return false;
	}

	/* simpledrm calls this only after drm_fbdev_generic_setup(); verify it. */
	helper = READ_ONCE(dev->fb_helper);
	if (!helper || !helper->fb || READ_ONCE(helper->dev) != dev) {
		drm_warn(dev, "begonia-heartbeat: generic fb helper unavailable; disabled\n");
		return false;
	}
	info = READ_ONCE(helper->fbdev);
	if (!info || !info->screen_buffer ||
	    info->state != FBINFO_STATE_RUNNING) {
		drm_warn(dev, "begonia-heartbeat: registered fbdev shadow unavailable; disabled\n");
		return false;
	}
	shadow_format = helper->fb->format->format;
	if (shadow_format != DRM_FORMAT_XRGB8888 &&
	    shadow_format != DRM_FORMAT_ARGB8888) {
		drm_warn(dev, "begonia-heartbeat: unsupported fbdev format %p4cc; disabled\n",
			 &shadow_format);
		return false;
	}
	if (info->var.xres < BEGONIA_HB_MIN_DIM ||
	    info->var.yres < BEGONIA_HB_MIN_DIM ||
	    info->var.xres > BEGONIA_HB_MAX_DIM ||
	    info->var.yres > BEGONIA_HB_MAX_DIM ||
	    info->var.xoffset || info->var.yoffset ||
	    info->var.bits_per_pixel != 32) {
		drm_warn(dev, "begonia-heartbeat: unsupported fbdev layout %ux%u bpp=%u; disabled\n",
			 info->var.xres, info->var.yres,
			 info->var.bits_per_pixel);
		return false;
	}
	fb_size = (size_t)info->fix.line_length * info->var.yres;
	if (!info->fix.line_length ||
	    info->fix.line_length < info->var.xres * 4 ||
	    info->fix.line_length % 4 ||
	    !IS_ALIGNED((unsigned long)info->screen_buffer, 4) ||
	    (info->fix.smem_len && fb_size > info->fix.smem_len) ||
	    (info->screen_size && fb_size > info->screen_size)) {
		drm_warn(dev, "begonia-heartbeat: unsafe fbdev buffer layout; disabled\n");
		return false;
	}
	begonia_hb_layout_calc(&g, info->var.xres, info->var.yres);
	if (g.y + g.h > info->var.yres || g.x + g.w > info->var.xres) {
		drm_warn(dev, "begonia-heartbeat: fb %ux%u cannot fit panel; disabled\n",
			 info->var.xres, info->var.yres);
		return false;
	}

	t->dev = dev;
	t->info = info;
	t->screen_base = screen_base;
	t->scan_pitch = scan_pitch;
	t->scan_format = scan_format;
	t->width = info->var.xres;
	t->height = info->var.yres;
	t->pitch = info->fix.line_length;
	t->shadow_format = shadow_format;
	t->counter = 0;
	t->direct = false;

	/* Optional direct native scanout path, same verified ABGR8888 route. */
	if (screen_base && scan_pitch && scan_width == t->width &&
	    scan_height == t->height && begonia_hb_scan_format_ok(scan_format)) {
		scan_bpp = (scan_format == DRM_FORMAT_RGB565) ? 2 :
			   (scan_format == DRM_FORMAT_RGB888) ? 3 : 4;
		if (scan_pitch >= t->width * scan_bpp)
			t->direct = true;
	}

	INIT_DELAYED_WORK(&t->work, begonia_heartbeat_work);
	WRITE_ONCE(t->active, true);

	drm_info(dev, "begonia-heartbeat: active on simpledrm fbdev %ux%u pitch=%u format=%p4cc direct=%s (1 Hz)\n",
		 t->width, t->height, t->pitch, &t->shadow_format,
		 t->direct ? "yes" : "no");

	/* Paint last: avoid fbcon log traffic overwriting the first frame. */
	begonia_hb_paint(t, info, true);
	queue_delayed_work(system_wq, &t->work,
			   msecs_to_jiffies(BEGONIA_HB_TICK_MS));
	return true;
}

void begonia_heartbeat_fini(struct drm_device *dev)
{
	struct begonia_heartbeat *t = &heartbeat;

	if (!READ_ONCE(t->active) && READ_ONCE(t->dev) != dev)
		return;
	WRITE_ONCE(t->active, false);
	cancel_delayed_work_sync(&t->work);
	if (READ_ONCE(t->dev) == dev) {
		WRITE_ONCE(t->dev, NULL);
		t->info = NULL;
		t->direct = false;
	}
}

MODULE_DESCRIPTION("Begonia low-dependency simpledrm heartbeat display");
MODULE_LICENSE("GPL");
