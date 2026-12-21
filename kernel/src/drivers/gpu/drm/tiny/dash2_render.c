// SPDX-License-Identifier: GPL-2.0-only
/*
 * dash2_render.c - pure Dashboard 2.0 renderer (P3-E.8).
 * Draws a 1080x2340 XRGB8888 screen from a begonia_d2_state.  The same code
 * is compiled into the kernel glue and into the host render test / PNG
 * preview tool, so previews are produced by the production drawing logic.
 * Partial refresh: the caller passes the vertical band [y0,y1); pixels outside
 * that band are never touched, so a 1 s heartbeat/uptime update can redraw
 * only the header band.
 */
#include <linux/kernel.h>
#include <linux/string.h>
#include "begonia_dash2.h"
#include "dash2_font.h"

#define D2_BG		0x0b1220u
#define D2_PANEL	0x142338u
#define D2_BORDER	0x1e3a5fu
#define D2_TITLEBAR	0x1d4ed8u
#define D2_TEXT		0xe2e8f0u
#define D2_MUTED	0x94a3b8u

#define D2_X		16
#define D2_W		1048
#define D2_TITLE_H	32
#define D2_ROW_H		23
#define D2_PAD		6
#define HEADER_HEIGHT	BEGONIA_DASH2_HEADER_H

static unsigned int g_y0, g_y1;

static u32 state_color(enum begonia_d2_st st)
{
	switch (st) {
	case BEGONIA_D2_PASS: return 0x22c55eu;
	case BEGONIA_D2_FAIL: return 0xef4444u;
	case BEGONIA_D2_WAIT: return 0xfbbf24u;
	case BEGONIA_D2_NOT_ENABLED: return 0x6b7280u;
	default: return 0x3b82f6u;
	}
}

static const char *state_name(enum begonia_d2_st st)
{
	switch (st) {
	case BEGONIA_D2_PASS: return "PASS";
	case BEGONIA_D2_FAIL: return "FAIL";
	case BEGONIA_D2_WAIT: return "WAITING";
	case BEGONIA_D2_NOT_ENABLED: return "NOT_ENABLED";
	default: return "UNKNOWN";
	}
}

static void fill_rect(u32 *fb, unsigned int w, unsigned int h, int x, int y, int rw, int rh, u32 rgb)
{
	int i, j;

	if (x < 0) { rw += x; x = 0; }
	if (y < 0) { rh += y; y = 0; }
	if (x + rw > (int)w) rw = (int)w - x;
	if (y + rh > (int)h) rh = (int)h - y;
	if (rw <= 0 || rh <= 0)
		return;
	for (j = y; j < y + rh; j++) {
		if (j < (int)g_y0 || j >= (int)g_y1)
			continue;
		for (i = x; i < x + rw; i++)
			fb[(unsigned int)j * w + (unsigned int)i] = rgb;
	}
}

static void draw_char(u32 *fb, unsigned int w, unsigned int h, int x, int y,
		      unsigned char ch, int scale, u32 rgb)
{
	const u8 *glyph;
	int row, col;

	if (ch < 32 || ch > 126)
		ch = '?';
	if (y + 16 * scale <= (int)g_y0 || y >= (int)g_y1)
		return;
	glyph = dash2_font[ch - 32];
	for (row = 0; row < 16; row++) {
		u8 bits = glyph[row];

		if (!bits)
			continue;
		for (col = 0; col < 8; col++) {
			if (!(bits & (0x80u >> col)))
				continue;
			fill_rect(fb, w, h, x + col * scale, y + row * scale, scale, scale, rgb);
		}
	}
}

static void draw_text(u32 *fb, unsigned int w, unsigned int h, int x, int y,
		      const char *s, int scale, u32 rgb, int max_chars)
{
	int i;

	if (!s)
		s = "(null)";
	for (i = 0; s[i] && i < max_chars; i++)
		draw_char(fb, w, h, x + i * 8 * scale, y, (unsigned char)s[i], scale, rgb);
}

struct d2_line {
	const char *label;
	const char *value;
	enum begonia_d2_st st;
	int show_state;
};

static void emit_line(u32 *fb, unsigned int w, unsigned int h, const struct d2_line *l,
		      int *y, int max_chars)
{
	int yy = *y;
	u32 vcol = state_color(l->st);
	int stw, vx, avail;
	enum begonia_d2_st vstate = l->st;
	const char *vtext = l->value ? l->value : "-";

	if (yy + D2_ROW_H <= (int)g_y0 || yy >= (int)g_y1) {
		*y += D2_ROW_H;
		return;
	}
	fill_rect(fb, w, h, D2_X + D2_PAD, yy, D2_W - 2 * D2_PAD, 20, D2_PANEL);
	fill_rect(fb, w, h, D2_X + D2_PAD, yy + 3, 4, 14, vcol);
	draw_text(fb, w, h, D2_X + D2_PAD + 10, yy + 2, l->label, 1, D2_MUTED, 30);
	stw = (int)strlen(state_name(l->st)) * 8;
	if (l->show_state) {
		vx = D2_X + D2_W - D2_PAD - stw - 8;
		draw_text(fb, w, h, vx, yy + 2, state_name(l->st), 1, vcol, 16);
	}
	vx = D2_X + D2_PAD + 10 + 27 * 8 + 8;
	avail = (D2_X + D2_W - D2_PAD - (l->show_state ? stw + 12 : 0) - 8 - vx) / 8;
	if (avail > max_chars)
		avail = max_chars;
	if (avail < 1)
		avail = 1;
	/* Unknown/no-source power rows stay blue/grey, never red. */
	draw_text(fb, w, h, vx, yy + 2, vtext, 1,
		  vstate == BEGONIA_D2_NOT_ENABLED ? 0x9ca3afu : D2_TEXT, avail);
	*y += D2_ROW_H;
}

static void section_title(u32 *fb, unsigned int w, unsigned int h, int *y, const char *title)
{
	int yy = *y;

	if (yy + D2_TITLE_H + 4 > (int)g_y0 && yy < (int)g_y1) {
		fill_rect(fb, w, h, D2_X, yy, D2_W, D2_TITLE_H, D2_TITLEBAR);
		draw_text(fb, w, h, D2_X + 8, yy + 8, title, 1, 0xffffffffu, 64);
	}
	*y += D2_TITLE_H + 4;
}

void begonia_dash2_render_defaults(struct begonia_d2_state *s)
{
	int i;

	memset(s, 0, sizeof(*s));
	s->image_name = "begonia v20.1 off-line candidate";
	s->build_id = "build: unknown";
	s->uptime = "uptime: --";
	s->heartbeat = "heartbeat: --";
	s->boot_mode = "boot: unknown";
	s->milestones = "milestones: --";
	s->hw_running_state = BEGONIA_D2_UNKNOWN;
	s->active_state = BEGONIA_D2_UNKNOWN;
	s->wdt_state = BEGONIA_D2_UNKNOWN;
	s->batt_state = BEGONIA_D2_UNKNOWN;
	s->ufs_state = BEGONIA_D2_NOT_ENABLED;
	s->usb_state = BEGONIA_D2_NOT_ENABLED;
	s->android_state = BEGONIA_D2_NOT_ENABLED;
	s->reboot_state = BEGONIA_D2_UNKNOWN;
	s->power_err_state = BEGONIA_D2_UNKNOWN;
	s->usb_online_state = BEGONIA_D2_NOT_ENABLED;
	s->hw_timeout = "--";
	s->ping_count = "0";
	s->last_ping = "--";
	s->last_result = "--";
	s->worker = "--";
	s->batt_present = "--";
	s->batt_voltage = "--";
	s->batt_current = "--";
	s->batt_capacity = "--";
	s->batt_temp = "N/A (no source)";
	s->charger = "UNKNOWN";
	s->usb_online = "NOT_ENABLED";
	s->batt_probe = "BAT00";
	s->ufs_phy = "NOT_ENABLED"; s->ufs_hce = "NOT_ENABLED"; s->ufs_link = "NOT_ENABLED";
	s->ufs_lun = "NOT_ENABLED"; s->ufs_gpt = "NOT_ENABLED"; s->ufs_block = "NOT_ENABLED"; s->ufs_err = "none";
	s->usb_phy = "NOT_ENABLED"; s->usb_mtu3 = "NOT_ENABLED"; s->usb_udc = "NOT_ENABLED";
	s->usb_gadget = "NOT_ENABLED"; s->usb_configured = "NOT_ENABLED"; s->usb_host = "NOT_ENABLED";
	s->blocking = "";
	s->last_errno = "last_errno: 0";
	s->reboot_src = "reboot source: UNKNOWN";
	s->power_err = "power err: none";
	s->reg_registered = "--";
	s->reg_enabled = "--";
	s->reg_always_on = "--";
	s->reg_consumers = "--";
	s->reg_cleanup_pending = "--";
	s->reg_cleanup_started = "--";
	s->reg_cleanup_completed = "--";
	s->reg_last_name = "--";
	s->reg_last_action = "--";
	s->reg_last_rc = "--";
	s->reg_vs1 = "NOT_ENABLED";
	s->reg_vs2 = "NOT_ENABLED";
	s->reg_vcore = "NOT_ENABLED";
	s->touch_driver = "--";
	s->touch_point = "no position";
	s->touch_trail = "no trail";
	s->touch_events = "points=0 events=0";
	s->touch_diag_state = BEGONIA_D2_NOT_ENABLED;
	s->reg_state = BEGONIA_D2_UNKNOWN;
	s->reg_vs1_state = BEGONIA_D2_NOT_ENABLED;
	s->reg_vs2_state = BEGONIA_D2_NOT_ENABLED;
	s->reg_vcore_state = BEGONIA_D2_NOT_ENABLED;
	for (i = 0; i < BEGONIA_DASH2_STAGES; i++) {
		s->stage_state[i] = BEGONIA_D2_NOT_ENABLED;
		s->stage[i] = "NOT_ENABLED";
	}
	for (i = 0; i < 8; i++) {
		s->android_state_item[i] = BEGONIA_D2_NOT_ENABLED;
		s->android[i] = "NOT_ENABLED";
	}
	for (i = 0; i < BEGONIA_DASH2_EVENTS; i++) {
		s->event_state[i] = BEGONIA_D2_NOT_ENABLED;
		s->event[i] = "--";
	}
}

static const char *const android_names[8] = {
	"First-stage init", "Second-stage init", "servicemanager", "vold",
	"Keymaster", "Zygote", "system_server", "SurfaceFlinger",
};

static const char *const stage_names[15] = {
	"D00 PHY", "D01 MTU3", "D02 UDC discover", "D03 ConfigFS mount",
	"D04 Gadget create", "D05 CDC ACM", "D06 Gadget config", "D07 Gadget bind",
	"D08 Host detect", "D09 Enumeration", "D10 CDC interface", "D11 Host PnP",
	"D12 HELLO TX", "D13 Protocol cmd", "D14 Report",
};

static int paint_full(u32 *fb, unsigned int w, unsigned int h,
		      const struct begonia_d2_state *s)
{
	int y = 12, i;
	char label[24];

	/* Header: only rows intersecting the band are written by fill_rect/draw_text. */
	fill_rect(fb, w, h, D2_X, y, D2_W, BEGONIA_DASH2_HEADER_H - 10, 0x0f1e33);
	fill_rect(fb, w, h, D2_X, y, D2_W, 4, 0x7dd3fc);
	draw_text(fb, w, h, D2_X + 12, y + 10, "BEGONIA Linux 5.15", 2, 0x7dd3fcu, 32);
	draw_text(fb, w, h, D2_X + 12, y + 52, s->image_name, 1, D2_TEXT, 64);
	draw_text(fb, w, h, D2_X + 12, y + 70, s->build_id, 1, D2_TEXT, 64);
	draw_text(fb, w, h, D2_X + 12, y + 88, s->uptime, 1, 0x86efacu, 36);
	draw_text(fb, w, h, D2_X + 360, y + 88, s->heartbeat, 1, 0xfef08au, 36);
	draw_text(fb, w, h, D2_X + 12, y + 108, s->boot_mode, 1, D2_TEXT, 64);
	draw_text(fb, w, h, D2_X + 12, y + 126, s->milestones ? s->milestones : "milestones: --", 1, 0x93c5fdu, 128);
	y += HEADER_HEIGHT;

#define SEC(title) section_title(fb, w, h, &y, title)
#define LINE(lbl, val, stv, show) do { struct d2_line _l; _l.label = (lbl); _l.value = (val); \
		_l.st = (stv); _l.show_state = (show); emit_line(fb, w, h, &_l, &y, 80); } while (0)

	SEC("01 WATCHDOG");
	LINE("HW running", s->hw_running_state == BEGONIA_D2_PASS ? "yes (WDOG_HW_RUNNING)" : (s->hw_running_state == BEGONIA_D2_FAIL ? "no" : "unknown"), s->hw_running_state, 1);
	LINE("Active", s->active_state == BEGONIA_D2_PASS ? "yes" : (s->active_state == BEGONIA_D2_FAIL ? "no" : "unknown"), s->active_state, 1);
	LINE("Timeout (max HW)", s->hw_timeout, s->wdt_state, 0);
	LINE("Ping count", s->ping_count, s->wdt_state, 0);
	LINE("Last ping", s->last_ping, s->active_state, 0);
	LINE("Last result", s->last_result, s->wdt_state, 0);
	LINE("Worker status", s->worker, s->wdt_state, 0);

	SEC("02 POWER");
	LINE("Battery detected", s->batt_present, s->batt_state, 1);
	LINE("Battery voltage", s->batt_voltage, s->batt_state, 0);
	LINE("Current", s->batt_current, s->batt_state, 0);
	LINE("Capacity", s->batt_capacity, s->batt_state, 0);
	LINE("Temperature", s->batt_temp, s->batt_state, 0);
	LINE("Charger status", s->charger, s->batt_state, 0);
	LINE("USB online", s->usb_online, s->usb_online_state, 1);
	LINE("Battery probe stage", s->batt_probe, s->batt_state, 0);

	SEC("03 REGULATOR");
	LINE("Registered count", s->reg_registered, s->reg_state, 0);
	LINE("Enabled count", s->reg_enabled, s->reg_state, 0);
	LINE("Always-on count", s->reg_always_on, s->reg_state, 0);
	LINE("Consumer count", s->reg_consumers, s->reg_state, 0);
	LINE("Late cleanup pending", s->reg_cleanup_pending, s->reg_state, 0);
	LINE("Late cleanup started", s->reg_cleanup_started, s->reg_state, 0);
	LINE("Late cleanup completed", s->reg_cleanup_completed, s->reg_state, 0);
	LINE("Last regulator", s->reg_last_name, s->reg_state, 0);
	LINE("Last action", s->reg_last_action, s->reg_state, 0);
	LINE("Last return code", s->reg_last_rc, s->reg_state, 0);
	LINE("VS1 status", s->reg_vs1, s->reg_vs1_state, 1);
	LINE("VS2 status", s->reg_vs2, s->reg_vs2_state, 1);
	LINE("VCORE status", s->reg_vcore, s->reg_vcore_state, 1);

	SEC("04 STORAGE");
	LINE("PHY", s->ufs_phy, s->ufs_state, 0);
	LINE("HCE", s->ufs_hce, s->ufs_state, 0);
	LINE("UFS Link", s->ufs_link, s->ufs_state, 0);
	LINE("LUN", s->ufs_lun, s->ufs_state, 0);
	LINE("GPT", s->ufs_gpt, s->ufs_state, 0);
	LINE("Block device", s->ufs_block, s->ufs_state, 0);
	LINE("Last error", s->ufs_err, s->ufs_state, 0);

	SEC("05 USB");
	LINE("PHY", s->usb_phy, s->usb_state, 0);
	LINE("MTU3", s->usb_mtu3, s->usb_state, 0);
	LINE("UDC", s->usb_udc, s->usb_state, 0);
	LINE("Gadget", s->usb_gadget, s->usb_state, 0);
	LINE("Configured", s->usb_configured, s->usb_state, 0);
	LINE("Host connected", s->usb_host, s->usb_state, 0);
	for (i = 0; i < BEGONIA_DASH2_STAGES; i++) {
		strscpy(label, stage_names[i], sizeof(label));
		LINE(label, s->stage[i], s->stage_state[i], 1);
	}

	SEC("06 ANDROID");
	for (i = 0; i < 8; i++)
		LINE(android_names[i], s->android[i], s->android_state_item[i], 1);

	SEC("07 EVENTS");
	for (i = 0; i < BEGONIA_DASH2_EVENTS; i++) {
		scnprintf(label, sizeof(label), "Event %d", i + 1);
		LINE(label, s->event[i], s->event_state[i], 0);
	}
	LINE("Blocking item", s->blocking && s->blocking[0] ? s->blocking : "none",
	     s->blocking && s->blocking[0] ? BEGONIA_D2_WAIT : BEGONIA_D2_NOT_ENABLED, 0);
	LINE("Last error code", s->last_errno, s->power_err_state, 0);
	LINE("Reboot source", s->reboot_src, s->reboot_state, 1);
	LINE("Power error", s->power_err, s->power_err_state, 0);

	SEC("08 TOUCH");
	LINE("Touch driver", s->touch_driver, s->touch_diag_state, 1);
	LINE("Touch point", s->touch_point, s->touch_diag_state, 0);
	LINE("Touch trail", s->touch_trail, s->touch_diag_state, 0);
	LINE("Touch events", s->touch_events, s->touch_diag_state, 0);

	if (y + 8 < (int)g_y1 && y + 8 >= (int)g_y0)
		fill_rect(fb, w, h, D2_X, y + 4, D2_W, 2, D2_BORDER);
	return y;
}

void begonia_dash2_paint_screen(u32 *fb, unsigned int width, unsigned int height,
				const struct begonia_d2_state *s)
{
	begonia_dash2_paint_region(fb, width, height, s, 0, height);
}

void begonia_dash2_paint_region(u32 *fb, unsigned int width, unsigned int height,
				const struct begonia_d2_state *s,
				unsigned int y0, unsigned int y1)
{
	if (!fb || !s || !width || !height)
		return;
	if (y1 > height)
		y1 = height;
	if (y0 >= y1)
		return;
	g_y0 = y0;
	g_y1 = y1;
	/* Background erase of exactly the damaged band. */
	fill_rect(fb, width, height, 0, (int)y0, (int)width, (int)(y1 - y0), D2_BG);
	paint_full(fb, width, height, s);
	g_y0 = 0;
	g_y1 = 0;
}

unsigned int begonia_dash2_layout_height(void)
{
	return BEGONIA_DASH2_H;
}
