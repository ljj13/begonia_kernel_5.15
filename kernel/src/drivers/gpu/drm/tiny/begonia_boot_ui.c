/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Begonia (Xiaomi Redmi Note 8 Pro, MT6785) framebuffer boot dashboard.
 *
 * The dashboard is an optional consumer of the unified begonia_boot_state
 * records.  It draws on the generic fbdev shadow buffer set up by simpledrm
 * for the bootloader framebuffer; no GPU, Android userspace, USB or UFS
 * mount is required.  Every pixel write stays inside the visible rectangle
 * described by fb_info and is pushed out through drm_fb_helper_sys_copyarea()
 * so only damaged strips are blitted by the generic fbdev damage worker.
 */

#include <linux/align.h>
#include <linux/bug.h>
#include <linux/compiler.h>
#include <linux/fb.h>
#include <linux/init.h>
#include <linux/jiffies.h>
#include <linux/kernel.h>
#include <linux/ktime.h>
#include <linux/minmax.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/string.h>
#include <linux/timekeeping.h>
#include <linux/types.h>
#include <linux/utsname.h>
#include <linux/workqueue.h>
#include <drm/drm_device.h>
#include <drm/drm_fb_helper.h>
#include <drm/drm_fourcc.h>
#include <drm/drm_print.h>

#include <linux/begonia_boot_state.h>

#include "begonia_fbtest.h"

#define BEGONIA_BOOT_UI_ROWS		15
#define BEGONIA_BOOT_UI_MAX_MSGS	15
#define BEGONIA_BOOT_UI_MIN_MSGS	8
#define BEGONIA_BOOT_UI_TICK_MS		1000
#define BEGONIA_BOOT_UI_MIN_WIDTH	320
#define BEGONIA_BOOT_UI_MIN_HEIGHT	320
#define BEGONIA_BOOT_UI_MAX_DIM		16384

#define UI_COLOR_BG		0x000b1220u
#define UI_COLOR_TEXT		0x00e6edf3u
#define UI_COLOR_LIGHT		0x00c9d1d9u
#define UI_COLOR_MUTED		0x008b949eu
#define UI_COLOR_ACCENT		0x0058a6ffu
#define UI_COLOR_BORDER		0x0030363du
#define UI_COLOR_ROWLINE	0x001f2a3au
#define UI_COLOR_GREEN		0x003fb950u
#define UI_COLOR_YELLOW		0x00d29922u
#define UI_COLOR_RED		0x00f85149u
#define UI_COLOR_RED_TEXT	0x00ff7b72u
#define UI_COLOR_GRAY		0x008b949eu

/* One byte per row, sixteen rows per glyph, MSB is the leftmost pixel. */
static const u8 begonia_font8x16[95 * 16] = {
	0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x18, 0x3c, 0x3c, 0x3c, 0x18, 0x18, 0x18, 0x00, 0x18, 0x18, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x66, 0x66, 0x66, 0x24, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x6c, 0x6c, 0xfe, 0x6c, 0x6c, 0x6c, 0xfe, 0x6c, 0x6c, 0x00, 0x00, 0x00, 0x00,
	0x18, 0x18, 0x7c, 0xc6, 0xc2, 0xc0, 0x7c, 0x06, 0x06, 0x86, 0xc6, 0x7c, 0x18, 0x18, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0xc2, 0xc6, 0x0c, 0x18, 0x30, 0x60, 0xc6, 0x86, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x38, 0x6c, 0x6c, 0x38, 0x76, 0xdc, 0xcc, 0xcc, 0xcc, 0x76, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x30, 0x30, 0x30, 0x60, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x0c, 0x18, 0x30, 0x30, 0x30, 0x30, 0x30, 0x30, 0x18, 0x0c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x30, 0x18, 0x0c, 0x0c, 0x0c, 0x0c, 0x0c, 0x0c, 0x18, 0x30, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x66, 0x3c, 0xff, 0x3c, 0x66, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x18, 0x18, 0x7e, 0x18, 0x18, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x18, 0x18, 0x18, 0x30, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xfe, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x18, 0x18, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x02, 0x06, 0x0c, 0x18, 0x30, 0x60, 0xc0, 0x80, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x38, 0x6c, 0xc6, 0xc6, 0xd6, 0xd6, 0xc6, 0xc6, 0x6c, 0x38, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x18, 0x38, 0x78, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x7e, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x7c, 0xc6, 0x06, 0x0c, 0x18, 0x30, 0x60, 0xc0, 0xc6, 0xfe, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x7c, 0xc6, 0x06, 0x06, 0x3c, 0x06, 0x06, 0x06, 0xc6, 0x7c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x0c, 0x1c, 0x3c, 0x6c, 0xcc, 0xfe, 0x0c, 0x0c, 0x0c, 0x1e, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xfe, 0xc0, 0xc0, 0xc0, 0xfc, 0x06, 0x06, 0x06, 0xc6, 0x7c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x38, 0x60, 0xc0, 0xc0, 0xfc, 0xc6, 0xc6, 0xc6, 0xc6, 0x7c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xfe, 0xc6, 0x06, 0x06, 0x0c, 0x18, 0x30, 0x30, 0x30, 0x30, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x7c, 0xc6, 0xc6, 0xc6, 0x7c, 0xc6, 0xc6, 0xc6, 0xc6, 0x7c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x7c, 0xc6, 0xc6, 0xc6, 0x7e, 0x06, 0x06, 0x06, 0x0c, 0x78, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x18, 0x18, 0x00, 0x00, 0x00, 0x18, 0x18, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x18, 0x18, 0x00, 0x00, 0x00, 0x18, 0x18, 0x30, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x06, 0x0c, 0x18, 0x30, 0x60, 0x30, 0x18, 0x0c, 0x06, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x7e, 0x00, 0x00, 0x7e, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x60, 0x30, 0x18, 0x0c, 0x06, 0x0c, 0x18, 0x30, 0x60, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x7c, 0xc6, 0xc6, 0x0c, 0x18, 0x18, 0x18, 0x00, 0x18, 0x18, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x7c, 0xc6, 0xc6, 0xde, 0xde, 0xde, 0xdc, 0xc0, 0x7c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x10, 0x38, 0x6c, 0xc6, 0xc6, 0xfe, 0xc6, 0xc6, 0xc6, 0xc6, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xfc, 0x66, 0x66, 0x66, 0x7c, 0x66, 0x66, 0x66, 0x66, 0xfc, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x3c, 0x66, 0xc2, 0xc0, 0xc0, 0xc0, 0xc0, 0xc2, 0x66, 0x3c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xf8, 0x6c, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x6c, 0xf8, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xfe, 0x66, 0x62, 0x68, 0x78, 0x68, 0x60, 0x62, 0x66, 0xfe, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xfe, 0x66, 0x62, 0x68, 0x78, 0x68, 0x60, 0x60, 0x60, 0xf0, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x3c, 0x66, 0xc2, 0xc0, 0xc0, 0xde, 0xc6, 0xc6, 0x66, 0x3a, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xc6, 0xc6, 0xc6, 0xc6, 0xfe, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x3c, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x3c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x1e, 0x0c, 0x0c, 0x0c, 0x0c, 0x0c, 0xcc, 0xcc, 0xcc, 0x78, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xe6, 0x66, 0x66, 0x6c, 0x78, 0x78, 0x6c, 0x66, 0x66, 0xe6, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xf0, 0x60, 0x60, 0x60, 0x60, 0x60, 0x60, 0x62, 0x66, 0xfe, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xc6, 0xee, 0xfe, 0xfe, 0xd6, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xc6, 0xe6, 0xf6, 0xfe, 0xde, 0xce, 0xc6, 0xc6, 0xc6, 0xc6, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x7c, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0x7c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xfc, 0x66, 0x66, 0x66, 0x7c, 0x60, 0x60, 0x60, 0x60, 0xf0, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x7c, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0xd6, 0xde, 0x7c, 0x0c, 0x0e, 0x00, 0x00,
	0x00, 0x00, 0xfc, 0x66, 0x66, 0x66, 0x7c, 0x6c, 0x66, 0x66, 0x66, 0xe6, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x7c, 0xc6, 0xc6, 0x60, 0x38, 0x0c, 0x06, 0xc6, 0xc6, 0x7c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x7e, 0x7e, 0x5a, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x3c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0x7c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0x6c, 0x38, 0x10, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xc6, 0xc6, 0xc6, 0xc6, 0xd6, 0xd6, 0xd6, 0xfe, 0xee, 0x6c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xc6, 0xc6, 0x6c, 0x7c, 0x38, 0x38, 0x7c, 0x6c, 0xc6, 0xc6, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x66, 0x66, 0x66, 0x66, 0x3c, 0x18, 0x18, 0x18, 0x18, 0x3c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xfe, 0xc6, 0x86, 0x0c, 0x18, 0x30, 0x60, 0xc2, 0xc6, 0xfe, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x3c, 0x30, 0x30, 0x30, 0x30, 0x30, 0x30, 0x30, 0x30, 0x3c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x80, 0xc0, 0xe0, 0x70, 0x38, 0x1c, 0x0e, 0x06, 0x02, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x3c, 0x0c, 0x0c, 0x0c, 0x0c, 0x0c, 0x0c, 0x0c, 0x0c, 0x3c, 0x00, 0x00, 0x00, 0x00,
	0x10, 0x38, 0x6c, 0xc6, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0xff, 0x00, 0x00,
	0x00, 0x30, 0x18, 0x0c, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x78, 0x0c, 0x7c, 0xcc, 0xcc, 0xcc, 0x76, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0xe0, 0x60, 0x60, 0x78, 0x6c, 0x66, 0x66, 0x66, 0x66, 0x7c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x7c, 0xc6, 0xc0, 0xc0, 0xc0, 0xc6, 0x7c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x1c, 0x0c, 0x0c, 0x3c, 0x6c, 0xcc, 0xcc, 0xcc, 0xcc, 0x76, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x7c, 0xc6, 0xfe, 0xc0, 0xc0, 0xc6, 0x7c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x1c, 0x36, 0x32, 0x30, 0x78, 0x30, 0x30, 0x30, 0x30, 0x78, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x76, 0xcc, 0xcc, 0xcc, 0xcc, 0xcc, 0x7c, 0x0c, 0xcc, 0x78, 0x00,
	0x00, 0x00, 0xe0, 0x60, 0x60, 0x6c, 0x76, 0x66, 0x66, 0x66, 0x66, 0xe6, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x18, 0x18, 0x00, 0x38, 0x18, 0x18, 0x18, 0x18, 0x18, 0x3c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x06, 0x06, 0x00, 0x0e, 0x06, 0x06, 0x06, 0x06, 0x06, 0x06, 0x66, 0x66, 0x3c, 0x00,
	0x00, 0x00, 0xe0, 0x60, 0x60, 0x66, 0x6c, 0x78, 0x78, 0x6c, 0x66, 0xe6, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x38, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x3c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0xec, 0xfe, 0xd6, 0xd6, 0xd6, 0xd6, 0xc6, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0xdc, 0x66, 0x66, 0x66, 0x66, 0x66, 0x66, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x7c, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0x7c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0xdc, 0x66, 0x66, 0x66, 0x66, 0x66, 0x7c, 0x60, 0x60, 0xf0, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x76, 0xcc, 0xcc, 0xcc, 0xcc, 0xcc, 0x7c, 0x0c, 0x0c, 0x1e, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0xdc, 0x76, 0x66, 0x60, 0x60, 0x60, 0xf0, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x7c, 0xc6, 0x60, 0x38, 0x0c, 0xc6, 0x7c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x10, 0x30, 0x30, 0xfc, 0x30, 0x30, 0x30, 0x30, 0x36, 0x1c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0xcc, 0xcc, 0xcc, 0xcc, 0xcc, 0xcc, 0x76, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0x6c, 0x38, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0xc6, 0xc6, 0xd6, 0xd6, 0xd6, 0xfe, 0x6c, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0xc6, 0x6c, 0x38, 0x38, 0x38, 0x6c, 0xc6, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0xc6, 0x7e, 0x06, 0x0c, 0xf8, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0xfe, 0xcc, 0x18, 0x30, 0x60, 0xc6, 0xfe, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x0e, 0x18, 0x18, 0x18, 0x70, 0x18, 0x18, 0x18, 0x18, 0x0e, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x18, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x70, 0x18, 0x18, 0x18, 0x0e, 0x18, 0x18, 0x18, 0x18, 0x70, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x76, 0xdc, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
};

struct begonia_boot_ui {
	struct delayed_work work;
	struct drm_device *dev;
	struct fb_info *info;
	unsigned int width;
	unsigned int height;
	unsigned int pitch;
	u32 format;
	bool active;
	bool frame_valid;
	u32 frame_hash;
	u32 last_event_seq;
	u32 last_msg_seq;
	u32 last_stage_id;
	u32 heartbeat;
};

struct begonia_ui_canvas {
	u8 *base;
	int width;
	int height;
	unsigned int pitch;
};

struct begonia_ui_geom {
	unsigned int s;
	unsigned int ts;
	unsigned int ds;
	unsigned int is;
	unsigned int hs;
	int mx;
	int my;
	int title_y;
	int ver_y;
	int build_y;
	int elapsed_y;
	int sep_y;
	int sep_h;
	int table_hdr_y;
	int table_y;
	int gap1;
	int row_gap;
	int row_h;
	int msg_hdr_y;
	int msg_y;
	int msg_adv;
	int max_msgs;
	int footer_y[3];
	int footer_h;
	int footer_sep_y;
	int label_x;
	int state_x;
	int state_box_x;
	int state_box;
	int state_text_x;
	int detail_x;
	int title_cols;
	int info_cols;
	int label_cols;
	int state_cols;
	int hdr_cols;
	int detail_cols;
	int msg_hdr_cols;
	int msg_cols;
	int footer_cols;
};

struct begonia_ui_row {
	const char *label;
	enum begonia_boot_subsystem subsys;
};

static const struct begonia_ui_row begonia_ui_rows[BEGONIA_BOOT_UI_ROWS] = {
	{ "CPU/SMP",	BEGONIA_BOOT_SUBSYS_CPU_SMP },
	{ "Memory",	BEGONIA_BOOT_SUBSYS_MEMORY },
	{ "Pinctrl",	BEGONIA_BOOT_SUBSYS_PINCTRL },
	{ "PMIC",	BEGONIA_BOOT_SUBSYS_PMIC },
	{ "Regulator",	BEGONIA_BOOT_SUBSYS_REGULATOR },
	{ "Watchdog",	BEGONIA_BOOT_SUBSYS_WATCHDOG },
	{ "UFS PHY",	BEGONIA_BOOT_SUBSYS_UFS_PHY },
	{ "UFS Link",	BEGONIA_BOOT_SUBSYS_UFS_LINK },
	{ "UFS LUN",	BEGONIA_BOOT_SUBSYS_UFS_LUN },
	{ "GPT",	BEGONIA_BOOT_SUBSYS_GPT },
	{ "USB PHY",	BEGONIA_BOOT_SUBSYS_USB_PHY },
	{ "MTU3",	BEGONIA_BOOT_SUBSYS_MTU3 },
	{ "UDC",	BEGONIA_BOOT_SUBSYS_UDC },
	{ "Display",	BEGONIA_BOOT_SUBSYS_DISPLAY },
	{ "Android Init", BEGONIA_BOOT_SUBSYS_ANDROID_INIT },
};

static struct begonia_boot_ui begonia_ui;
static int begonia_boot_ui_requested = -1;

static int __init begonia_boot_ui_setup(char *str)
{
	if (!str)
		return 1;
	if (!strcmp(str, "0"))
		begonia_boot_ui_requested = 0;
	else if (!strcmp(str, "1"))
		begonia_boot_ui_requested = 1;
	return 1;
}
__setup("begonia.boot_ui=", begonia_boot_ui_setup);

static void begonia_boot_ui_fmt_time(u64 ms, char *buf, size_t len)
{
	unsigned long long tenths = ms / 100;
	unsigned long long minutes = tenths / 600;
	unsigned int seconds = (unsigned int)((tenths / 10) % 60);
	unsigned int tenth = (unsigned int)(tenths % 10);

	scnprintf(buf, len, "%02llu:%02u.%u", minutes, seconds, tenth);
}

static void begonia_ui_fill(struct begonia_ui_canvas *c, int x, int y, int w,
			    int h, u32 color)
{
	int x0 = max(x, 0);
	int y0 = max(y, 0);
	int x1 = min(x + w, c->width);
	int y1 = min(y + h, c->height);
	u32 val = color | 0xff000000u;
	int row, col;

	if (x1 <= x0 || y1 <= y0)
		return;

	for (row = y0; row < y1; row++) {
		u32 *p = (u32 *)(c->base + (size_t)row * c->pitch);

		for (col = x0; col < x1; col++)
			WRITE_ONCE(p[col], val);
	}
}

static void begonia_ui_glyph(struct begonia_ui_canvas *c, int x, int y,
			     unsigned int scale, u32 color, u8 ch)
{
	const u8 *glyph;
	unsigned int row, col;
	unsigned int scale_y, scale_x;

	if (ch < 0x20 || ch > 0x7e)
		ch = '?';
	glyph = &begonia_font8x16[(ch - 0x20) * 16];

	for (row = 0; row < 16; row++) {
		u8 bits = glyph[row];

		if (!bits)
			continue;
		for (col = 0; col < 8; col++) {
			if (!(bits & (0x80 >> col)))
				continue;
			for (scale_y = 0; scale_y < scale; scale_y++) {
				int py = y + (int)row * (int)scale + (int)scale_y;
				u32 *line;

				if (py < 0 || py >= c->height)
					continue;
				line = (u32 *)(c->base + (size_t)py * c->pitch);
				for (scale_x = 0; scale_x < scale; scale_x++) {
					int px = x + (int)col * (int)scale + (int)scale_x;

					if (px >= 0 && px < c->width)
						WRITE_ONCE(line[px], color | 0xff000000u);
				}
			}
		}
	}
}

static int begonia_ui_text(struct begonia_ui_canvas *c, int x, int y,
			   unsigned int scale, u32 color, int max_cols,
			   const char *text)
{
	int limit;
	int drawn = 0;

	if (!text || !scale || max_cols <= 0)
		return 0;
	if (x < 0 || y < 0 || x >= c->width || y >= c->height)
		return 0;
	if (y + (int)(16 * scale) > c->height)
		return 0;

	limit = (c->width - x) / (int)(8 * scale);
	if (max_cols > limit)
		max_cols = limit;

	while (*text && drawn < max_cols) {
		u8 ch = (u8)*text++;

		if (ch == '\t')
			ch = ' ';
		if (ch != ' ')
			begonia_ui_glyph(c, x, y, scale, color, ch);
		x += (int)(8 * scale);
		drawn++;
	}
	return drawn;
}

static const char *begonia_ui_state_fallback(enum begonia_boot_state_value state)
{
	switch (state) {
	case BEGONIA_BOOT_INITIALIZING:
		return "initializing";
	case BEGONIA_BOOT_READY:
		return "ok";
	case BEGONIA_BOOT_DEFERRED:
		return "waiting / partial";
	case BEGONIA_BOOT_FAILED:
		return "failed";
	case BEGONIA_BOOT_UNVERIFIED:
		return "unverified";
	case BEGONIA_BOOT_NOT_STARTED:
	default:
		return "not executed yet";
	}
}

/*
 * Green only for a recorded READY without an error; the store already
 * downgrades READY plus errno, this is a second defensive check.
 */
static u32 begonia_ui_state_color(const struct begonia_boot_record *rec)
{
	if (!rec->recorded)
		return UI_COLOR_GRAY;

	switch (rec->state) {
	case BEGONIA_BOOT_READY:
		return rec->err ? UI_COLOR_RED : UI_COLOR_GREEN;
	case BEGONIA_BOOT_FAILED:
		return UI_COLOR_RED;
	case BEGONIA_BOOT_INITIALIZING:
	case BEGONIA_BOOT_DEFERRED:
		return UI_COLOR_YELLOW;
	case BEGONIA_BOOT_UNVERIFIED:
	case BEGONIA_BOOT_NOT_STARTED:
	default:
		return UI_COLOR_GRAY;
	}
}

static bool begonia_boot_ui_geom(const struct begonia_boot_ui *t,
				 struct begonia_ui_geom *g)
{
	int width = (int)t->width;
	int height = (int)t->height;
	unsigned int s, ts, ds, is, hs;
	int mx, my, y, sep_h, gap1, row_gap, row_h, table_end;
	int footer_h, limit, avail;
	bool fits = true;

	memset(g, 0, sizeof(*g));
	if (width <= 0 || height <= 0)
		return false;

	s = (unsigned int)min(width / 360, height / 760);
	s = clamp(s, 1u, 3u);
	ts = min(s + 1, 4u);
	ds = s >= 3 ? s - 1 : 1;
	hs = ds;
	is = s >= 3 ? s - 1 : 1;
	mx = clamp(width / 36, 8, 48);
	my = clamp(height / 60, 8, 64);

	g->s = s;
	g->ts = ts;
	g->ds = ds;
	g->is = is;
	g->hs = hs;
	g->mx = mx;
	g->my = my;

	y = my;
	g->title_y = y;
	y += (int)(16 * ts) + (int)(4 * s);
	g->ver_y = y;
	y += (int)(16 * is) + (int)(2 * is);
	g->build_y = y;
	y += (int)(16 * is) + (int)(2 * is) + (int)(6 * s);
	g->elapsed_y = y;
	y += (int)(16 * s) + (int)(8 * s);
	g->sep_y = y;
	sep_h = s >= 3 ? 2 : 1;
	g->sep_h = sep_h;
	y += sep_h + (int)(4 * s);
	g->table_hdr_y = y;
	y += (int)(16 * hs) + (int)(2 * hs) + (int)(4 * s);
	g->table_y = y;

	gap1 = max(2, (int)(2 * s));
	row_gap = max(3, (int)(3 * s));
	row_h = (int)(16 * s) + gap1 + (int)(16 * ds) + row_gap;
	g->gap1 = gap1;
	g->row_gap = row_gap;
	g->row_h = row_h;
	table_end = g->table_y + BEGONIA_BOOT_UI_ROWS * row_h;
	g->msg_hdr_y = table_end + (int)(6 * s);
	g->msg_y = g->msg_hdr_y + (int)(16 * hs) + (int)(4 * s);
	g->msg_adv = (int)(18 * ds);

	footer_h = (int)(16 * ds) + 2 * (int)(18 * ds);
	g->footer_h = footer_h;
	g->footer_y[0] = height - my - footer_h;
	g->footer_y[1] = g->footer_y[0] + (int)(18 * ds);
	g->footer_y[2] = g->footer_y[1] + (int)(18 * ds);
	g->footer_sep_y = g->footer_y[0] - max(4, (int)(3 * s));

	limit = g->footer_sep_y - max(2, (int)(2 * s));
	if (limit > g->msg_y + (int)(16 * ds))
		avail = (limit - (g->msg_y + (int)(16 * ds))) /
			g->msg_adv + 1;
	else
		avail = 0;
	avail = clamp(avail, 0, BEGONIA_BOOT_UI_MAX_MSGS);
	g->max_msgs = avail;

	if (table_end > g->footer_sep_y)
		fits = false;
	if (g->msg_hdr_y + (int)(16 * hs) > g->footer_sep_y)
		fits = false;
	if (g->max_msgs < BEGONIA_BOOT_UI_MIN_MSGS)
		fits = false;
	if (g->footer_y[2] + (int)(16 * ds) > height - my + 1)
		fits = false;

	g->label_x = mx;
	g->state_x = mx + 13 * 8 * (int)s;
	g->state_box = (int)(10 * s);
	g->state_box_x = g->state_x;
	g->state_text_x = g->state_x + g->state_box + (int)(3 * s);
	g->detail_x = mx + (int)(16 * ds);

	g->title_cols = (width - 2 * mx) / (8 * (int)ts);
	g->info_cols = (width - 2 * mx) / (8 * (int)is);
	g->label_cols = 13;
	g->state_cols = (width - mx - g->state_text_x) / (8 * (int)s);
	g->hdr_cols = (width - mx - g->state_x) / (8 * (int)hs);
	g->detail_cols = (width - mx - g->detail_x) / (8 * (int)ds);
	g->msg_hdr_cols = (width - 2 * mx) / (8 * (int)hs);
	g->msg_cols = (width - 2 * mx) / (8 * (int)ds);
	g->footer_cols = (width - 2 * mx) / (8 * (int)ds);

	if (g->title_cols < 19 || g->info_cols < 16 || g->state_cols < 12 ||
	    g->detail_cols < 16 || g->msg_cols < 16 || g->footer_cols < 32)
		fits = false;

	return fits;
}

static void begonia_ui_canvas_init(struct begonia_ui_canvas *c,
				   const struct begonia_boot_ui *t,
				   struct fb_info *info)
{
	c->base = (u8 *)info->screen_buffer;
	c->width = (int)t->width;
	c->height = (int)t->height;
	c->pitch = t->pitch;
}

/*
 * Strip painters clear only their own glyph rectangles with the uniform
 * background; the static main table, separators and header are untouched.
 */
static void begonia_ui_paint_elapsed(struct begonia_ui_canvas *c,
				     const struct begonia_ui_geom *g,
				     u64 now_ms)
{
	char timebuf[24];
	char buf[64];

	begonia_ui_fill(c, g->mx, g->elapsed_y, c->width - 2 * g->mx,
			(int)(16 * g->s), UI_COLOR_BG);
	begonia_boot_ui_fmt_time(now_ms, timebuf, sizeof(timebuf));
	scnprintf(buf, sizeof(buf), "Boot elapsed: %s", timebuf);
	begonia_ui_text(c, g->mx, g->elapsed_y, g->s, UI_COLOR_TEXT,
			g->info_cols, buf);
}

static void begonia_ui_paint_footer(struct begonia_ui_canvas *c,
				    const struct begonia_ui_geom *g,
				    const struct begonia_boot_meta *meta,
				    u64 now_ms, u32 heartbeat)
{
	char timebuf[24];
	char stage[32];
	char stage_buf[96];
	char buf[128];
	const char *stage_name;
	int prefix_chars;
	int x;

	begonia_ui_fill(c, g->mx, g->footer_y[0], c->width - 2 * g->mx,
			g->footer_h, UI_COLOR_BG);

	begonia_boot_ui_fmt_time(now_ms, timebuf, sizeof(timebuf));
	scnprintf(buf, sizeof(buf), "Running time: %s   Heartbeat: %u",
		  timebuf, heartbeat);
	begonia_ui_text(c, g->mx, g->footer_y[0], g->ds, UI_COLOR_LIGHT,
			g->footer_cols, buf);

	stage_name = begonia_boot_state_stage_name(meta->stage_id);
	if (!stage_name)
		stage_name = "UNKNOWN";
	scnprintf(stage, sizeof(stage), "%s", stage_name);
	prefix_chars = scnprintf(stage_buf, sizeof(stage_buf),
				 "Confirmed stage: %s (%u)   Last error: ",
				 stage, meta->stage_id);
	begonia_ui_text(c, g->mx, g->footer_y[1], g->ds, UI_COLOR_LIGHT,
			g->footer_cols, stage_buf);
	x = g->mx + prefix_chars * 8 * (int)g->ds;
	if (x < c->width - g->mx) {
		int remaining = (c->width - g->mx - x) / (8 * (int)g->ds);

		scnprintf(buf, sizeof(buf), "%d", meta->last_errno);
		begonia_ui_text(c, x, g->footer_y[1], g->ds,
				meta->last_errno ? UI_COLOR_RED : UI_COLOR_MUTED,
				remaining, buf);
	}

	scnprintf(buf, sizeof(buf), "Watchdog ping count: %u",
		  meta->wdt_ping_count);
	begonia_ui_text(c, g->mx, g->footer_y[2], g->ds, UI_COLOR_LIGHT,
			g->footer_cols, buf);
}

static void begonia_ui_damage(struct fb_info *info, int x, int y, int w, int h)
{
	struct fb_copyarea area;

	if (w <= 0 || h <= 0)
		return;
	if (x < 0) {
		w += x;
		x = 0;
	}
	if (y < 0) {
		h += y;
		y = 0;
	}
	if (x >= (int)info->var.xres || y >= (int)info->var.yres)
		return;
	if (x + w > (int)info->var.xres)
		w = (int)info->var.xres - x;
	if (y + h > (int)info->var.yres)
		h = (int)info->var.yres - y;
	if (w <= 0 || h <= 0)
		return;

	memset(&area, 0, sizeof(area));
	area.sx = x;
	area.sy = y;
	area.dx = x;
	area.dy = y;
	area.width = w;
	area.height = h;
	wmb();
	drm_fb_helper_sys_copyarea(info, &area);
}

static void begonia_boot_ui_draw_full(struct begonia_boot_ui *t,
				      struct fb_info *info,
				      const struct begonia_boot_meta *meta)
{
	struct begonia_ui_canvas c;
	struct begonia_ui_geom g;
	struct begonia_boot_record rec;
	struct begonia_boot_message msg;
	char timebuf[24];
	char buf[256];
	char detail_buf[BEGONIA_BOOT_DETAIL_LEN + 32];
	const char *state_name;
	const char *detail;
	u64 now_ms;
	u32 color;
	unsigned int shown, start, i;
	int row_y;

	if (!begonia_boot_ui_geom(t, &g))
		return;

	begonia_ui_canvas_init(&c, t, info);
	now_ms = ktime_to_ms(ktime_get());

	begonia_ui_fill(&c, 0, 0, c.width, c.height, UI_COLOR_BG);

	begonia_ui_text(&c, g.mx, g.title_y, g.ts, UI_COLOR_ACCENT,
			g.title_cols, "BEGONIA Linux 5.15");

	scnprintf(buf, sizeof(buf), "Kernel: %s", init_uts_ns.name.release);
	begonia_ui_text(&c, g.mx, g.ver_y, g.is, UI_COLOR_TEXT,
			g.info_cols, buf);

	scnprintf(buf, sizeof(buf), "Build: %s", init_uts_ns.name.version);
	begonia_ui_text(&c, g.mx, g.build_y, g.is, UI_COLOR_MUTED,
			g.info_cols, buf);

	begonia_ui_paint_elapsed(&c, &g, now_ms);
	begonia_ui_fill(&c, g.mx, g.sep_y, c.width - 2 * g.mx, g.sep_h,
			UI_COLOR_BORDER);

	begonia_ui_text(&c, g.label_x, g.table_hdr_y, g.hs, UI_COLOR_MUTED,
			g.hdr_cols, "SUBSYSTEM");
	begonia_ui_text(&c, g.state_x, g.table_hdr_y, g.hs, UI_COLOR_MUTED,
			g.state_cols, "STATE");

	for (i = 0; i < BEGONIA_BOOT_UI_ROWS; i++) {
		row_y = g.table_y + (int)i * g.row_h;
		memset(&rec, 0, sizeof(rec));
		begonia_boot_state_get(begonia_ui_rows[i].subsys, &rec);

		begonia_ui_text(&c, g.label_x, row_y, g.s, UI_COLOR_TEXT,
				g.label_cols, begonia_ui_rows[i].label);

		color = begonia_ui_state_color(&rec);
		state_name = begonia_boot_state_state_name(rec.state);
		if (!state_name)
			state_name = "UNKNOWN";
		begonia_ui_fill(&c, g.state_box_x,
				row_y + (int)((16 * g.s - g.state_box) / 2),
				g.state_box, g.state_box, color);
		begonia_ui_text(&c, g.state_text_x, row_y, g.s, color,
				g.state_cols, state_name);

		if (rec.recorded && rec.detail[0])
			detail = rec.detail;
		else
			detail = begonia_ui_state_fallback(rec.state);
		if (rec.err)
			scnprintf(detail_buf, sizeof(detail_buf),
				  "%s (errno %d)", detail, rec.err);
		else
			scnprintf(detail_buf, sizeof(detail_buf), "%s", detail);
		begonia_ui_text(&c, g.detail_x,
				row_y + (int)(16 * g.s) + g.gap1, g.ds,
				rec.state == BEGONIA_BOOT_FAILED ?
					UI_COLOR_RED_TEXT : UI_COLOR_MUTED,
				g.detail_cols, detail_buf);

		if (i + 1 < BEGONIA_BOOT_UI_ROWS)
			begonia_ui_fill(&c, g.mx,
					row_y + (int)(16 * g.s) + g.gap1 +
					(int)(16 * g.ds) + g.row_gap / 2,
					c.width - 2 * g.mx, 1,
					UI_COLOR_ROWLINE);
	}

	shown = min_t(unsigned int, meta->message_count,
		      (unsigned int)g.max_msgs);
	start = meta->message_count - shown;
	if (meta->message_count)
		scnprintf(buf, sizeof(buf),
			  "RECENT MESSAGES (showing last %u of %u)",
			  shown, meta->message_count);
	else
		scnprintf(buf, sizeof(buf), "RECENT MESSAGES (none recorded yet)");
	begonia_ui_text(&c, g.mx, g.msg_hdr_y, g.hs, UI_COLOR_ACCENT,
			g.msg_hdr_cols, buf);

	if (!shown) {
		begonia_ui_text(&c, g.mx, g.msg_y, g.ds, UI_COLOR_MUTED,
				g.msg_cols,
				"(no diagnostic messages recorded yet)");
	}
	for (i = 0; i < shown; i++) {
		memset(&msg, 0, sizeof(msg));
		if (begonia_boot_state_get_message(start + i, &msg))
			continue;
		begonia_boot_ui_fmt_time(msg.timestamp_ms, timebuf,
					 sizeof(timebuf));
		scnprintf(buf, sizeof(buf), "[%s] %s", timebuf, msg.text);
		begonia_ui_text(&c, g.mx, g.msg_y + (int)i * g.msg_adv,
				g.ds, i + 1 == shown ? UI_COLOR_TEXT :
				UI_COLOR_MUTED, g.msg_cols, buf);
	}

	begonia_ui_fill(&c, g.mx, g.footer_sep_y, c.width - 2 * g.mx, 1,
			UI_COLOR_BORDER);
	begonia_ui_paint_footer(&c, &g, meta, now_ms, t->heartbeat);

	begonia_ui_damage(info, 0, 0, c.width, c.height);
}

static u32 begonia_boot_ui_hash(const struct begonia_boot_ui *t,
				struct fb_info *info)
{
	const u8 *base = (const u8 *)info->screen_buffer;
	size_t len = (size_t)t->pitch * t->height;
	u32 hash = 2166136261u;
	size_t i;

	if (!base || !len)
		return 1;
	if (IS_ALIGNED((unsigned long)base, 4) && !(len & 3)) {
		const u32 *words = (const u32 *)base;

		for (i = 0; i < len / 4; i++) {
			hash ^= READ_ONCE(words[i]);
			hash *= 16777619u;
		}
	} else {
		for (i = 0; i < len; i++) {
			hash ^= READ_ONCE(base[i]);
			hash *= 16777619u;
		}
	}
	return hash ? hash : 1;
}

static void begonia_boot_ui_render_full(struct begonia_boot_ui *t,
					struct fb_info *info,
					const struct begonia_boot_meta *meta)
{
	begonia_boot_ui_draw_full(t, info, meta);
	t->frame_hash = begonia_boot_ui_hash(t, info);
	t->frame_valid = true;
	t->last_event_seq = meta->event_seq;
	t->last_msg_seq = meta->msg_seq;
	t->last_stage_id = meta->stage_id;
}

static void begonia_boot_ui_render_dynamic(struct begonia_boot_ui *t,
					   struct fb_info *info,
					   const struct begonia_boot_meta *meta)
{
	struct begonia_ui_canvas c;
	struct begonia_ui_geom g;
	u64 now_ms;

	if (!begonia_boot_ui_geom(t, &g))
		return;

	begonia_ui_canvas_init(&c, t, info);
	now_ms = ktime_to_ms(ktime_get());

	begonia_ui_paint_elapsed(&c, &g, now_ms);
	begonia_ui_damage(info, g.mx, g.elapsed_y, c.width - 2 * g.mx,
			  (int)(16 * g.s));

	begonia_ui_paint_footer(&c, &g, meta, now_ms, t->heartbeat);
	begonia_ui_damage(info, g.mx, g.footer_y[0], c.width - 2 * g.mx,
			  g.footer_h);

	t->frame_hash = begonia_boot_ui_hash(t, info);
	t->frame_valid = true;
	t->last_event_seq = meta->event_seq;
	t->last_msg_seq = meta->msg_seq;
	t->last_stage_id = meta->stage_id;
}

static bool begonia_boot_ui_master_present(struct drm_device *dev)
{
	bool present;

	mutex_lock(&dev->master_mutex);
	present = dev->master != NULL;
	mutex_unlock(&dev->master_mutex);
	return present;
}

static void begonia_boot_ui_stop(struct begonia_boot_ui *t,
				 struct drm_device *dev, const char *reason)
{
	WRITE_ONCE(t->active, false);
	t->info = NULL;
	WRITE_ONCE(t->dev, NULL);
	t->frame_valid = false;

	drm_info(dev, "begonia-boot-ui: stopped drawing (%s); leaving framebuffer alone\n",
		 reason);
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DISPLAY,
			       BEGONIA_BOOT_UNVERIFIED, 0,
			       "boot-ui stopped: %s", reason);
	begonia_boot_state_msg("boot-ui: stopped drawing (%s)", reason);
}

static void begonia_boot_ui_work(struct work_struct *work)
{
	struct begonia_boot_ui *t = container_of(to_delayed_work(work),
						 struct begonia_boot_ui, work);
	struct drm_device *dev = READ_ONCE(t->dev);
	struct drm_fb_helper *helper;
	struct fb_info *info;
	struct begonia_boot_meta meta;
	u32 hash;
	bool full;

	if (!READ_ONCE(t->active) || !dev)
		return;

	helper = READ_ONCE(dev->fb_helper);
	if (!helper || READ_ONCE(helper->dev) != dev) {
		begonia_boot_ui_stop(t, dev, "DRM fb helper no longer owned");
		return;
	}
	info = READ_ONCE(helper->fbdev);
	if (info != t->info || !info || info->state != FBINFO_STATE_RUNNING ||
	    !info->screen_buffer) {
		begonia_boot_ui_stop(t, dev, "fbdev is gone or suspended");
		return;
	}
	if (begonia_boot_ui_master_present(dev)) {
		begonia_boot_ui_stop(t, dev, "DRM master takeover");
		return;
	}

	t->heartbeat++;
	begonia_boot_state_get_meta(&meta);
	hash = begonia_boot_ui_hash(t, info);
	full = !t->frame_valid || hash != t->frame_hash ||
	       meta.event_seq != t->last_event_seq ||
	       meta.msg_seq != t->last_msg_seq ||
	       meta.stage_id != t->last_stage_id;

	if (full)
		begonia_boot_ui_render_full(t, info, &meta);
	else
		begonia_boot_ui_render_dynamic(t, info, &meta);

	if (!READ_ONCE(t->active) || READ_ONCE(t->dev) != dev)
		return;

	queue_delayed_work(system_wq, &t->work,
			   msecs_to_jiffies(BEGONIA_BOOT_UI_TICK_MS));
}

bool begonia_boot_ui_init(struct drm_device *dev)
{
	struct begonia_boot_ui *t = &begonia_ui;
	struct drm_fb_helper *helper;
	struct fb_info *info;
	struct begonia_boot_meta meta;
	struct begonia_ui_geom g;
	size_t fb_size;

	if (READ_ONCE(t->active)) {
		drm_info(dev, "begonia-boot-ui: already active\n");
		return true;
	}
	if (begonia_boot_ui_requested == 0)
		return false;
	if (!dev) {
		pr_warn("begonia-boot-ui: no DRM device\n");
		return false;
	}

	helper = READ_ONCE(dev->fb_helper);
	if (!helper || !helper->fb || READ_ONCE(helper->dev) != dev) {
		if (begonia_boot_ui_requested == 1)
			drm_warn(dev, "begonia-boot-ui: enabled but generic fb helper is unavailable\n");
		return false;
	}
	info = READ_ONCE(helper->fbdev);
	if (!info || !info->screen_buffer || info->state != FBINFO_STATE_RUNNING) {
		if (begonia_boot_ui_requested == 1)
			drm_warn(dev, "begonia-boot-ui: enabled but fbdev shadow is unavailable\n");
		return false;
	}
	if (helper->fb->format->format != DRM_FORMAT_XRGB8888 &&
	    helper->fb->format->format != DRM_FORMAT_ARGB8888) {
		if (begonia_boot_ui_requested == 1)
			drm_warn(dev, "begonia-boot-ui: unsupported fbdev format 0x%08x\n",
				 helper->fb->format->format);
		return false;
	}
	if (info->var.xres < BEGONIA_BOOT_UI_MIN_WIDTH ||
	    info->var.yres < BEGONIA_BOOT_UI_MIN_HEIGHT ||
	    info->var.xres > BEGONIA_BOOT_UI_MAX_DIM ||
	    info->var.yres > BEGONIA_BOOT_UI_MAX_DIM) {
		if (begonia_boot_ui_requested == 1)
			drm_warn(dev, "begonia-boot-ui: fb %ux%u is too small or too large\n",
				 info->var.xres, info->var.yres);
		return false;
	}
	if (info->var.xoffset || info->var.yoffset ||
	    info->var.bits_per_pixel != 32) {
		if (begonia_boot_ui_requested == 1)
			drm_warn(dev, "begonia-boot-ui: unsupported fbdev layout (bpp=%u, offsets=%u,%u)\n",
				 info->var.bits_per_pixel, info->var.xoffset,
				 info->var.yoffset);
		return false;
	}

	t->width = info->var.xres;
	t->height = info->var.yres;
	t->pitch = info->fix.line_length;
	t->format = helper->fb->format->format;

	fb_size = (size_t)t->pitch * t->height;
	if (!t->pitch || t->pitch < t->width * 4 || t->pitch % 4 ||
	    !IS_ALIGNED((unsigned long)info->screen_buffer, 4) ||
	    (info->fix.smem_len && fb_size > info->fix.smem_len) ||
	    (info->screen_size && fb_size > info->screen_size)) {
		if (begonia_boot_ui_requested == 1)
			drm_warn(dev, "begonia-boot-ui: fbdev buffer layout is unsafe (pitch=%u, smem_len=%u, screen_size=%lu)\n",
				 t->pitch, info->fix.smem_len, info->screen_size);
		return false;
	}
	if (!begonia_boot_ui_geom(t, &g)) {
		if (begonia_boot_ui_requested == 1)
			drm_warn(dev, "begonia-boot-ui: fb %ux%u cannot fit the full layout\n",
				 t->width, t->height);
		return false;
	}
	/*
	 * A userspace DRM master already driving the display takes precedence.
	 * Returning true makes the legacy fbtest self-test leave the fb alone
	 * as well; the dashboard itself stays inactive and draws nothing.
	 */
	if (begonia_boot_ui_master_present(dev)) {
		if (begonia_boot_ui_requested == 1)
			drm_warn(dev, "begonia-boot-ui: a DRM master already owns the device; leaving the fb alone\n");
		return true;
	}

	t->dev = dev;
	t->info = info;
	t->frame_valid = false;
	t->frame_hash = 0;
	t->last_event_seq = 0;
	t->last_msg_seq = 0;
	t->last_stage_id = 0;
	t->heartbeat = 0;

	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DISPLAY,
			       BEGONIA_BOOT_READY, 0,
			       "simpledrm fbdev %ux%u active", t->width,
			       t->height);
	begonia_boot_state_msg("boot-ui: simpledrm fbdev %ux%u, layout scale %u",
			       t->width, t->height, g.s);

	begonia_boot_state_get_meta(&meta);
	begonia_boot_ui_render_full(t, info, &meta);
	INIT_DELAYED_WORK(&t->work, begonia_boot_ui_work);
	WRITE_ONCE(t->active, true);
	queue_delayed_work(system_wq, &t->work,
			   msecs_to_jiffies(BEGONIA_BOOT_UI_TICK_MS));

	drm_info(dev, "begonia-boot-ui: active on %ux%u fbdev (%u messages, %u heartbeats/min)\n",
		 t->width, t->height, (unsigned int)g.max_msgs,
		 60000 / BEGONIA_BOOT_UI_TICK_MS);
	return true;
}

void begonia_boot_ui_fini(struct drm_device *dev)
{
	struct begonia_boot_ui *t = &begonia_ui;

	if (!READ_ONCE(t->active)) {
		if (!READ_ONCE(t->dev))
			return;
	}
	WRITE_ONCE(t->active, false);
	cancel_delayed_work_sync(&t->work);
	if (t->dev == dev) {
		WRITE_ONCE(t->dev, NULL);
		t->info = NULL;
		t->frame_valid = false;
		drm_info(dev, "begonia-boot-ui: stopped for fbdev teardown\n");
		begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_DISPLAY,
				       BEGONIA_BOOT_UNVERIFIED, 0,
				       "boot-ui stopped for fbdev teardown");
		begonia_boot_state_msg("boot-ui: stopped for fbdev teardown");
	}
}

MODULE_DESCRIPTION("Begonia framebuffer boot diagnostic dashboard");
MODULE_LICENSE("GPL");
