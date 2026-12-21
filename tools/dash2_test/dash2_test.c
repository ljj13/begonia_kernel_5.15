/* Host render test + raw frame dump for Dashboard 2.0 (production renderer). */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include "begonia_dash2.h"

static int pass, fail;
#define CHECK(cond, name) do { if (cond) pass++; else { fail++; printf("FAIL %s (line %d)\n", name, __LINE__); } } while (0)

static u32 *frame;

static void base_state(struct begonia_d2_state *s)
{
	int i;
	begonia_dash2_render_defaults(s);
	s->image_name = "v20.1-control  (independent initramfs)";
	s->build_id = "build: 5.15.216-begonia-v20.1";
	s->uptime = "uptime: 96 s";
	s->heartbeat = "heartbeat: 96";
	s->boot_mode = "boot: normal boot";
	s->hw_running_state = BEGONIA_D2_PASS;
	s->active_state = BEGONIA_D2_PASS;
	s->wdt_state = BEGONIA_D2_PASS;
	s->hw_timeout = "16 s active / 31 s max HW";
	s->ping_count = "412";
	s->last_ping = "uptime 95 s";
	s->last_result = "ok";
	s->worker = "hrtimer+worker pinging";
	s->batt_state = BEGONIA_D2_PASS;
	s->batt_present = "yes";
	s->batt_voltage = "3987 mV";
	s->batt_current = "412000 uA (charging)";
	s->batt_capacity = "64 %";
	s->batt_temp = "N/A (no source, -ENODATA)";
	s->charger = "UNKNOWN (no charge driver bound)";
	s->batt_probe = "BAT10 ok first property query ready";
	s->reg_state = BEGONIA_D2_PASS;
	s->reg_registered = "43 rails";
	s->reg_enabled = "18 rails";
	s->reg_always_on = "10 rails";
	s->reg_consumers = "27 supplies";
	s->reg_cleanup_pending = "no (entered)";
	s->reg_cleanup_started = "33700 ms";
	s->reg_cleanup_completed = "33850 ms (elapsed 150 ms)";
	s->reg_last_name = "vio28";
	s->reg_last_action = "protected regulator skipped";
	s->reg_last_rc = "0";
	s->reg_vs1 = "ENABLED";
	s->reg_vs2 = "ENABLED";
	s->reg_vcore = "ENABLED";
	s->reg_vs1_state = BEGONIA_D2_PASS;
	s->reg_vs2_state = BEGONIA_D2_PASS;
	s->reg_vcore_state = BEGONIA_D2_PASS;
	for (i = 0; i < BEGONIA_DASH2_STAGES; i++) {
		/* USB not used by control: must be grey NOT_ENABLED, not red. */
		s->stage_state[i] = BEGONIA_D2_NOT_ENABLED;
		s->stage[i] = "NOT_ENABLED";
	}
	s->ufs_state = BEGONIA_D2_NOT_ENABLED;
	s->usb_state = BEGONIA_D2_NOT_ENABLED;
	s->android_state = BEGONIA_D2_NOT_ENABLED;
	s->reboot_state = BEGONIA_D2_UNKNOWN;
	s->reboot_src = "reboot source: UNKNOWN (no event)";
	s->power_err_state = BEGONIA_D2_PASS;
	s->power_err = "power err: none";
	s->blocking = "";
	s->last_errno = "last_errno: 0";
	for (i = 0; i < 8; i++) {
		s->event_state[i] = (i < 3) ? BEGONIA_D2_PASS : BEGONIA_D2_NOT_ENABLED;
		s->event[i] = (i < 3) ? "watchdog: registered; ping ok" : "--";
	}
}

static unsigned long count_color(u32 *f, u32 rgb)
{
	unsigned long n = 0;
	int i;

	for (i = 0; i < BEGONIA_DASH2_W * BEGONIA_DASH2_H; i++)
		if (f[i] == rgb) n++;
	return n;
}

static void dump(const char *dir, const char *tag, struct begonia_d2_state *s)
{
	char path[512];
	FILE *fp;

	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, s);
	snprintf(path, sizeof(path), "%s/%s.raw", dir, tag);
	fp = fopen(path, "wb");
	if (!fp) { perror(path); exit(2); }
	fwrite(frame, 4, BEGONIA_DASH2_W * BEGONIA_DASH2_H, fp);
	fclose(fp);
}

int main(int argc, char **argv)
{
	const char *dir = argc > 1 ? argv[1] : ".";
	struct begonia_d2_state s, t;
	u32 *copy;
	int i;

	frame = calloc((size_t)BEGONIA_DASH2_W * BEGONIA_DASH2_H, 4);
	copy = calloc((size_t)BEGONIA_DASH2_W * BEGONIA_DASH2_H, 4);
	CHECK(frame && copy, "buffers allocated");
	CHECK(begonia_dash2_layout_height() == 2340, "layout height 2340");

	/* 1. normal operation (control, no USB/UFS/Android) */
	base_state(&s);
	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	CHECK(frame[10 * BEGONIA_DASH2_W + 10] == 0x0b1220u, "background color");
	CHECK(count_color(frame, 0x22c55e) > 1000, "green PASS pixels present");
	CHECK(count_color(frame, 0x6b7280) > 1000, "grey NOT_ENABLED pixels present (USB/Android disabled)");
	CHECK(count_color(frame, 0xef4444) == 0, "no red FAIL pixels in normal control state");
	CHECK(count_color(frame, 0x7dd3fc) > 100, "title color present");
	dump(dir, "01_normal", &s);

	/* 2. battery gauge missing: red only in battery row, probe stage shown */
	base_state(&s);
	s.batt_state = BEGONIA_D2_FAIL;
	s.batt_present = "no: regmap owner missing (BAT03 -ENODEV)";
	s.batt_voltage = "read error -ENODEV";
	s.batt_current = "unavailable";
	s.batt_capacity = "unavailable";
	s.batt_temp = "N/A (no source)";
	s.batt_probe = "BAT03 rc=-ENODEV no regmap owner in parent chain";
	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	CHECK(count_color(frame, 0xef4444) > 50, "battery missing shows FAIL red");
	dump(dir, "02_gauge_missing", &s);

	/* 3. UFS fault */
	base_state(&s);
	s.ufs_state = BEGONIA_D2_FAIL;
	s.ufs_phy = "PASS"; s.ufs_hce = "PASS"; s.ufs_link = "FAIL (-ETIMEDOUT)";
	s.ufs_lun = "WAITING"; s.ufs_gpt = "NOT_ENABLED"; s.ufs_block = "NOT_ENABLED";
	s.ufs_err = "ufshcd link startup timeout";
	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	dump(dir, "03_ufs_fault", &s);

	/* 4. USB waiting for enumeration: D00..D12 done, D13/D14 WAIT yellow */
	base_state(&s);
	s.usb_state = BEGONIA_D2_WAIT;
	s.usb_phy = "PASS"; s.usb_mtu3 = "PASS"; s.usb_udc = "PASS";
	s.usb_gadget = "PASS"; s.usb_configured = "PASS"; s.usb_host = "WAITING";
	for (i = 0; i < 13; i++) {
		s.stage_state[i] = BEGONIA_D2_PASS;
		s.stage[i] = "PASS";
	}
	s.stage_state[13] = BEGONIA_D2_WAIT; s.stage[13] = "WAITING host HELLO";
	s.stage_state[14] = BEGONIA_D2_WAIT; s.stage[14] = "WAITING report";
	s.usb_online_state = BEGONIA_D2_WAIT;
	s.usb_online = "WAITING (no VBUS/CC source bound)";
	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	CHECK(count_color(frame, 0xfbbf24) > 50, "usb waiting shows WAITING yellow");
	dump(dir, "04_usb_wait_enum", &s);

	/* 5. WDT timeout risk: last ping stale */
	base_state(&s);
	s.wdt_state = BEGONIA_D2_WAIT;
	s.active_state = BEGONIA_D2_WAIT;
	s.last_ping = "uptime 20 s";
	s.last_result = "STALLED > 64 s";
	s.worker = "hrtimer armed, worker not running";
	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	dump(dir, "05_wdt_risk", &s);

	/* 6. Android waiting for Keymaster */
	base_state(&s);
	{
		const char *names[8] = {"PASS", "PASS", "PASS", "PASS", "WAITING", "WAITING", "WAITING", "WAITING"};
		enum begonia_d2_st st[8] = {BEGONIA_D2_PASS, BEGONIA_D2_PASS, BEGONIA_D2_PASS, BEGONIA_D2_PASS,
					       BEGONIA_D2_WAIT, BEGONIA_D2_WAIT, BEGONIA_D2_WAIT, BEGONIA_D2_WAIT};
		s.android_state = BEGONIA_D2_WAIT;
		for (i = 0; i < 8; i++) { s.android_state_item[i] = st[i]; s.android[i] = names[i]; }
		s.blocking = "Keymaster (waiting for TEE/KM service)";
	}
	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	dump(dir, "06_android_keymaster", &s);

	/* 7. Active poweroff request */
	base_state(&s);
	s.reboot_state = BEGONIA_D2_PASS;
	s.reboot_src = "reboot source: SYS_POWER_OFF by init pid 1";
	s.power_err_state = BEGONIA_D2_FAIL;
	s.power_err = "power err: -ECHILD? none; last_errno 0";
	s.last_errno = "last_errno: 0";
	s.event_state[7] = BEGONIA_D2_PASS;
	s.event[7] = "reboot-diag: SYS_POWER_OFF comm=init pid=1";
	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	dump(dir, "07_poweroff_request", &s);

	/* Partial refresh: only the header band may change when uptime changes;
	 * rest of the frame must stay byte-identical. */
	base_state(&s);
	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	begonia_dash2_paint_screen(copy, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	s.uptime = "uptime: 97 s";
	s.heartbeat = "heartbeat: 97";
	begonia_dash2_paint_region(copy, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s, 12, 12 + 146);
	{
		unsigned long diff_out = 0, diff_in = 0;
		int x, y;

		for (y = 0; y < BEGONIA_DASH2_H; y++)
			for (x = 0; x < BEGONIA_DASH2_W; x++) {
				u32 a = frame[y * BEGONIA_DASH2_W + x], b = copy[y * BEGONIA_DASH2_W + x];
				if (a != b) {
					if (y >= 12 && y < 12 + 146) diff_in++; else diff_out++;
				}
			}
		CHECK(diff_out == 0, "partial band refresh does not touch pixels outside band");
		CHECK(diff_in > 0, "partial band refresh updates uptime/heartbeat pixels");
	}

	/* Shorter text erase: painting a shorter value over longer text overwrites
	 * the row background completely (no ghosts). */
	base_state(&s);
	s.blocking = "VERY-LONG-BLOCKING-TEXT-THAT-MUST-BE-FULLY-ERASED-0123456789";
	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	s.blocking = "x";
	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	/* compare against fresh render of the short-text state: identical */
	{
		base_state(&t);
		t.blocking = "x";
		begonia_dash2_paint_screen(copy, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &t);
		CHECK(memcmp(frame, copy, (size_t)BEGONIA_DASH2_W * BEGONIA_DASH2_H * 4) == 0,
		      "repaint fully clears previous longer text");
	}
	/* State color mapping assertions via defaults: disabled components are grey. */
	base_state(&s);
	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	CHECK(count_color(frame, 0x3b82f6) > 100, "blue UNKNOWN pixels present");

	/* 8. Regulator section (P3-C.15): unknown default is grey, protected rails show green PASS */
	base_state(&s);
	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	CHECK(count_color(frame, 0x22c55e) > 1000, "regulator PASS rows render green");
	begonia_dash2_render_defaults(&t);
	CHECK(t.reg_state == BEGONIA_D2_UNKNOWN && t.reg_vs1_state == BEGONIA_D2_NOT_ENABLED,
	      "regulator defaults are UNKNOWN/NOT_ENABLED");
	begonia_dash2_paint_screen(copy, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &t);
	CHECK(count_color(copy, 0xef4444) == 0, "regulator defaults never paint red FAIL");
	dump(dir, "08_regulator_default", &t);
	/* 9. Touch section: disabled defaults are grey; a live finger shows PASS green + coordinates/trail */
	begonia_dash2_render_defaults(&t);
	CHECK(t.touch_diag_state == BEGONIA_D2_NOT_ENABLED, "touch default is NOT_ENABLED");
	base_state(&s);
	s.touch_diag_state = BEGONIA_D2_PASS;
	s.touch_driver = "novatek,nvt-ts-spi ready";
	s.touch_point = "x=540 y=1200 DOWN";
	s.touch_trail = "500,1190 510,1195 540,1200";
	s.touch_events = "points=3 events=7 down=1 up=0";
	begonia_dash2_paint_screen(frame, BEGONIA_DASH2_W, BEGONIA_DASH2_H, &s);
	CHECK(count_color(frame, 0x22c55e) > 1000 && count_color(frame, 0xef4444) == 0, "touch render PASS");
	dump(dir, "09_touch_pass", &s);
	printf("dash2 render tests: pass=%d fail=%d\n", pass, fail);
	return fail ? 1 : 0;
}
