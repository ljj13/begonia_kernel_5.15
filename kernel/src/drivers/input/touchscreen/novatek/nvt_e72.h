/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef NVT_E72_H
#define NVT_E72_H
/* Raw LK tag, not the unrelated split fallback name. Ignore bytes after NUL. */
static inline bool nvt_e72_csot(const unsigned char *tag, int len)
{
	static const char name[] = "csot_fhd_nt36672a_dsi_vdo_lcm_drv";

	return tag && len == 56 && tag[8] == 1 && !tag[9] && !tag[10] &&
		!tag[11] && !memcmp(tag + 20, name, sizeof(name));
}
#endif
