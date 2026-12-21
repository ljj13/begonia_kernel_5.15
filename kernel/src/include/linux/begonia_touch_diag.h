/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * begonia_touch_diag.h - read-only touch input diagnostic state.
 * Built-in companion to the Novatek NVT-ts driver and the Dashboard.
 */
#ifndef _LINUX_BEGONIA_TOUCH_DIAG_H
#define _LINUX_BEGONIA_TOUCH_DIAG_H

#include <linux/types.h>
#include <linux/string.h>

#define BEGONIA_TOUCH_TRAIL_MAX 5
#define BEGONIA_TOUCH_NAME_MAX 32
#define BEGONIA_TOUCH_FW_MAX 64

struct begonia_touch_diag_info {
	bool driver_bound;
	bool input_registered;
	bool handler_registered;
	bool connected;
	bool touching;
	bool have_coord;
	bool fw_tried;
	bool fw_loaded;
	int driver_rc;
	int handler_rc;
	int fw_rc;
	int last_x;
	int last_y;
	int trail_x[BEGONIA_TOUCH_TRAIL_MAX];
	int trail_y[BEGONIA_TOUCH_TRAIL_MAX];
	int trail_count;
	unsigned int event_count;
	unsigned int point_count;
	unsigned int down_count;
	unsigned int up_count;
	char driver[BEGONIA_TOUCH_NAME_MAX];
	char firmware[BEGONIA_TOUCH_FW_MAX];
};

#ifdef CONFIG_BEGONIA_TOUCH_DIAG
void begonia_touch_diag_set_driver(const char *name, int rc, bool registered);
void begonia_touch_diag_set_firmware(const char *name, int rc);
void begonia_touch_diag_get(struct begonia_touch_diag_info *info);
#else
static inline void begonia_touch_diag_set_driver(const char *name, int rc,
						 bool registered) { }
static inline void begonia_touch_diag_set_firmware(const char *name, int rc) { }
static inline void begonia_touch_diag_get(struct begonia_touch_diag_info *info)
{
	memset(info, 0, sizeof(*info));
}
#endif

#endif /* _LINUX_BEGONIA_TOUCH_DIAG_H */
