/* SPDX-License-Identifier: GPL-2.0-only */
#include <stdio.h>
#include <string.h>
typedef unsigned char u8;
#include "begonia_mt6360_diag.h"

static int failures;

#define CHECK(cond, msg) do { \
	if (!(cond)) { printf("FAIL %s:%d: %s\n", __FILE__, __LINE__, msg); failures++; } \
} while (0)

int main(void)
{
	int i;
	const char *states[] = { "not-charging", "charging", "full", "fault" };

	CHECK(BEGONIA_MT6360_REG_DEV_INFO == 0x300, "dev_info reg");
	CHECK(BEGONIA_MT6360_REG_USB_STATUS1 == 0x327, "usb_status1 reg");
	CHECK(BEGONIA_MT6360_REG_CHG_STAT == 0x34A, "chg_stat reg");
	CHECK(BEGONIA_MT6360_REG_FOD_STAT == 0x3E7, "fod_stat reg");

	CHECK(begonia_mt6360_check_chip(0x50) == 0, "vendor 0x50 rev 0");
	CHECK(begonia_mt6360_check_chip(0x52) == 0, "vendor 0x52 rev 2");
	CHECK(begonia_mt6360_check_chip(0x5f) == 0, "vendor 0x5f rev 15");
	CHECK(begonia_mt6360_check_chip(0x40) != 0, "vendor 0x40 rejected");
	CHECK(begonia_mt6360_check_chip(0x60) != 0, "vendor 0x60 rejected");
	CHECK(begonia_mt6360_check_chip(0x00) != 0, "vendor 0 rejected");
	CHECK(begonia_mt6360_chip_revision(0x52) == 2, "rev 2");
	CHECK(begonia_mt6360_chip_revision(0xaf) == 15, "rev 15");

	CHECK(begonia_mt6360_vbus_present(0x10) == 1, "bit4 set");
	CHECK(begonia_mt6360_vbus_present(0xff) == 1, "all bits set");
	CHECK(begonia_mt6360_vbus_present(0x00) == 0, "none set");
	CHECK(begonia_mt6360_vbus_present(0xef) == 0, "only bit4 clear");
	for (i = 0; i < 256; i++)
		CHECK(begonia_mt6360_vbus_present((u8)i) == ((i & 0x10) ? 1 : 0),
		      "vbus all-byte mask");

	for (i = 0; i < 256; i++)
		CHECK(begonia_mt6360_usb_status((u8)i) == ((i >> 4) & 7),
		      "usb status mask");
	CHECK(!strcmp(begonia_mt6360_usb_type_str(0), "NO_VBUS"), "type 0");
	CHECK(!strcmp(begonia_mt6360_usb_type_str(2), "SDP"), "type 2");
	CHECK(!strcmp(begonia_mt6360_usb_type_str(4), "DCP"), "type 4");
	CHECK(!strcmp(begonia_mt6360_usb_type_str(5), "CDP"), "type 5");
	CHECK(!strcmp(begonia_mt6360_usb_type_str(6), "BC12_DISABLED"), "type 6");
	CHECK(!strcmp(begonia_mt6360_usb_type_str(7), "UNKNOWN"), "type 7");

	for (i = 0; i < 256; i++) {
		int s = (i >> 6) & 3;

		CHECK(begonia_mt6360_charge_state((u8)i) == s, "chg state mask");
		CHECK(!strcmp(begonia_mt6360_charge_state_str(s), states[s]), "state name");
		CHECK(begonia_mt6360_vbat_lvl((u8)i) == ((i & 0x20) ? 1 : 0),
		      "vbat lvl mask");
	}

	if (failures) {
		printf("P3C21_MT6360_HOST_TEST FAIL failures=%d\n", failures);
		return 1;
	}
	printf("P3C21_MT6360_HOST_TEST PASS vectors=1024 positive=7 negative=4\n");
	return 0;
}
