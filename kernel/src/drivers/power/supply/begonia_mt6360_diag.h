/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Pure register decoding for the read-only MT6360 VBUS diagnostic.
 * Shared by begonia_mt6360_vbus.c and tools/mt6360_diag_test/.
 *
 * Register addresses and bit positions come from the in-tree mainline
 * drivers/mfd/mt6360-core.c and drivers/power/supply/mt6360_charger.c:
 *   0x300 DEV_INFO   [7:4] vendor (0x5 == MT6360), [3:0] revision
 *   0x3E7 FOD_STAT   bit4 CHRDET_EXT (VBUS/chrdet external status)
 *   0x327 USB_STATUS1 [6:4] USB status code reported by BC1.2
 *   0x34A CHG_STAT   [7:6] charge status, bit5 VBAT_LVL
 * Only these four read-only registers are accessed. No writes are issued.
 */
#ifndef _BEGONIA_MT6360_DIAG_H
#define _BEGONIA_MT6360_DIAG_H

#define BEGONIA_MT6360_REG_DEV_INFO	0x0300
#define BEGONIA_MT6360_REG_USB_STATUS1	0x0327
#define BEGONIA_MT6360_REG_CHG_STAT	0x034A
#define BEGONIA_MT6360_REG_FOD_STAT	0x03E7

#define BEGONIA_MT6360_CHIP_VEN_MASK	0xF0
#define BEGONIA_MT6360_CHIP_VEN		0x50
#define BEGONIA_MT6360_CHIP_REV_MASK	0x0F
#define BEGONIA_MT6360_CHRDET_EXT_MASK	0x10
#define BEGONIA_MT6360_CHG_STAT_MASK	0xC0
#define BEGONIA_MT6360_CHG_STAT_SHIFT	6
#define BEGONIA_MT6360_VBAT_LVL_MASK	0x20
#define BEGONIA_MT6360_USB_STATUS_MASK	0x70
#define BEGONIA_MT6360_USB_STATUS_SHIFT	4

#define BEGONIA_MT6360_CHG_NOT_CHARGING	0
#define BEGONIA_MT6360_CHG_CHARGING	1
#define BEGONIA_MT6360_CHG_FULL		2
#define BEGONIA_MT6360_CHG_FAULT	3

static inline int begonia_mt6360_check_chip(u8 dev_info)
{
	return ((dev_info & BEGONIA_MT6360_CHIP_VEN_MASK) ==
		BEGONIA_MT6360_CHIP_VEN) ? 0 : -19 /* -ENODEV */;
}

/* A failed read or a vendor-nibble mismatch is UNKNOWN, never guessed from
 * the dynamic I2C bus number or the requested diagnostic client address. */
static inline const char *begonia_mt6360_identity_status(int read_errno, u8 raw)
{
	if (read_errno)
		return "UNKNOWN";
	return begonia_mt6360_check_chip(raw) ? "UNKNOWN" : "IDENTIFIED";
}

static inline int begonia_mt6360_identity_errno(int read_errno, u8 raw)
{
	if (read_errno)
		return read_errno;
	return begonia_mt6360_check_chip(raw) ? -19 /* -ENODEV */ : 0;
}

static inline int begonia_mt6360_chip_revision(u8 dev_info)
{
	return dev_info & BEGONIA_MT6360_CHIP_REV_MASK;
}

static inline int begonia_mt6360_vbus_present(u8 fod_stat)
{
	return (fod_stat & BEGONIA_MT6360_CHRDET_EXT_MASK) ? 1 : 0;
}

static inline int begonia_mt6360_usb_status(u8 usb_status1)
{
	return (usb_status1 & BEGONIA_MT6360_USB_STATUS_MASK) >>
	       BEGONIA_MT6360_USB_STATUS_SHIFT;
}

static inline int begonia_mt6360_charge_state(u8 chg_stat)
{
	return (chg_stat & BEGONIA_MT6360_CHG_STAT_MASK) >>
	       BEGONIA_MT6360_CHG_STAT_SHIFT;
}

static inline int begonia_mt6360_vbat_lvl(u8 chg_stat)
{
	return (chg_stat & BEGONIA_MT6360_VBAT_LVL_MASK) ? 1 : 0;
}

static inline const char *begonia_mt6360_charge_state_str(int state)
{
	switch (state) {
	case BEGONIA_MT6360_CHG_NOT_CHARGING:
		return "not-charging";
	case BEGONIA_MT6360_CHG_CHARGING:
		return "charging";
	case BEGONIA_MT6360_CHG_FULL:
		return "full";
	case BEGONIA_MT6360_CHG_FAULT:
		return "fault";
	default:
		return "unknown";
	}
}

static inline const char *begonia_mt6360_usb_type_str(int code)
{
	switch (code) {
	case 0:
		return "NO_VBUS";
	case 1:
		return "UNDER_GOING";
	case 2:
		return "SDP";
	case 3:
		return "SDP_NSTD";
	case 4:
		return "DCP";
	case 5:
		return "CDP";
	case 6:
		return "BC12_DISABLED";
	default:
		return "UNKNOWN";
	}
}

#endif /* _BEGONIA_MT6360_DIAG_H */
