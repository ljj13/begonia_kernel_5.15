/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * begonia_dash2.h - P3-E.8 Dashboard 2.0 state and pure renderer interface.
 * Shared verbatim by the kernel glue (begonia_dash2.c), the host render test
 * and the PNG preview generator.
 */
#ifndef _BEGONIA_DASH2_H
#define _BEGONIA_DASH2_H

#include <linux/types.h>

#define BEGONIA_DASH2_W		1080
#define BEGONIA_DASH2_H		2340
#define BEGONIA_DASH2_EVENTS	8
#define BEGONIA_DASH2_STAGES	15
#define BEGONIA_DASH2_HEADER_H	165

enum begonia_d2_st {
	BEGONIA_D2_PASS = 0,
	BEGONIA_D2_FAIL,
	BEGONIA_D2_WAIT,
	BEGONIA_D2_NOT_ENABLED,
	BEGONIA_D2_UNKNOWN,
};

enum begonia_d2_section {
	BEGONIA_D2_SEC_WDT = 0,
	BEGONIA_D2_SEC_POWER,
	BEGONIA_D2_SEC_STORAGE,
	BEGONIA_D2_SEC_USB,
	BEGONIA_D2_SEC_ANDROID,
	BEGONIA_D2_SEC_EVENTS,
	BEGONIA_D2_SEC_TOUCH,
	BEGONIA_D2_SEC_COUNT,
};

struct begonia_d2_item {
	const char *value;
	enum begonia_d2_st state;
};

struct begonia_d2_state {
	/* header */
	const char *image_name;
	const char *build_id;
	const char *uptime;
	const char *heartbeat;
	const char *boot_mode;
	const char *milestones;
	const char *hw_timeout;
	const char *ping_count;
	const char *last_ping;
	const char *last_result;
	const char *worker;
	const char *batt_present;
	const char *batt_voltage;
	const char *batt_current;
	const char *batt_capacity;
	const char *batt_temp;
	const char *charger;
	const char *usb_online;
	const char *batt_probe;
	const char *ufs_phy;
	const char *ufs_hce;
	const char *ufs_link;
	const char *ufs_lun;
	const char *ufs_gpt;
	const char *ufs_block;
	const char *ufs_err;
	const char *usb_phy;
	const char *usb_mtu3;
	const char *usb_udc;
	const char *usb_gadget;
	const char *usb_configured;
	const char *usb_host;
	const char *stage[15];	/* D00..D14 value strings */
	const char *android[8];	/* init1, init2, servicemanager, vold, keymaster, zygote, system_server, surfaceflinger */
	const char *event[8];
	const char *blocking;
	const char *last_errno;
	const char *reboot_src;
	const char *power_err;
	/* 03 REGULATOR (P3-C.15) */
	const char *reg_registered;
	const char *reg_enabled;
	const char *reg_always_on;
	const char *reg_consumers;
	const char *reg_cleanup_pending;
	const char *reg_cleanup_started;
	const char *reg_cleanup_completed;
	const char *reg_last_name;
	const char *reg_last_action;
	const char *reg_last_rc;
	const char *reg_vs1;
	const char *reg_vs2;
	const char *reg_vcore;
	/* 08 TOUCH */
	const char *touch_driver;
	const char *touch_point;
	const char *touch_trail;
	const char *touch_events;
	enum begonia_d2_st hw_running_state;
	enum begonia_d2_st active_state;
	enum begonia_d2_st wdt_state;
	enum begonia_d2_st batt_state;
	enum begonia_d2_st ufs_state;
	enum begonia_d2_st usb_state;
	enum begonia_d2_st android_state;
	enum begonia_d2_st stage_state[15];
	enum begonia_d2_st android_state_item[8];
	enum begonia_d2_st event_state[8];
	enum begonia_d2_st reboot_state;
	enum begonia_d2_st power_err_state;
	enum begonia_d2_st usb_online_state;
	enum begonia_d2_st reg_state;
	enum begonia_d2_st reg_vs1_state;
	enum begonia_d2_st reg_vs2_state;
	enum begonia_d2_st reg_vcore_state;
	enum begonia_d2_st touch_diag_state;
};

void begonia_dash2_render_defaults(struct begonia_d2_state *s);
void begonia_dash2_paint_screen(u32 *fb, unsigned int width, unsigned int height,
				const struct begonia_d2_state *s);
void begonia_dash2_paint_region(u32 *fb, unsigned int width, unsigned int height,
				const struct begonia_d2_state *s,
				unsigned int y0, unsigned int y1);
unsigned int begonia_dash2_layout_height(void);

#endif /* _BEGONIA_DASH2_H */
