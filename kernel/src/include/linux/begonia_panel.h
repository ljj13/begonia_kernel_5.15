/* SPDX-License-Identifier: GPL-2.0 */
#ifndef _LINUX_BEGONIA_PANEL_H
#define _LINUX_BEGONIA_PANEL_H

#include <linux/types.h>

struct mipi_dsi_device;
struct drm_panel;

#define BEGONIA_LOCKDOWN_SIZE 8

void begonia_nvt_panel_ready(void);
bool begonia_csot_prepared(struct drm_panel *panel);
int begonia_panel_get_lockdown(u8 *out, size_t len);
int mt6785_csot_read_lockdown(struct mipi_dsi_device *panel, u8 *out);

#endif
