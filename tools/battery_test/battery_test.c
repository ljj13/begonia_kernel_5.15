/* Host unit tests for the exact calculations shared with begonia_battery.c. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <math.h>
#include "begonia_battery_calc.h"

static int pass, fail;
#define CHECK(cond, name) do { if (cond) { pass++; } else { fail++; printf("FAIL %s (line %d)\n", name, __LINE__); } } while (0)

static void make_profile(struct begonia_bat_profile *p)
{
	/* Simple 3-point descending profile: 4300mV@0%, wait full->empty ordering:
	 * q=0 at 4300mV, q=2000 at 3800mV, q=4000 at 3300mV (0.1mAh units). */
	p->rows = 3;
	p->q[0] = 0; p->v[0] = 4300;
	p->q[1] = 2000; p->v[1] = 3800;
	p->q[2] = 4000; p->v[2] = 3300;
}

int main(void)
{
	struct begonia_bat_profile p;
	int mv, ua, ret;
	u32 permille, car;
	s64 uah, duah;
	int pct;

	/* ADC conversion matches vendor formula exactly and rejects bad raw. */
	CHECK(begonia_bat_adc_raw_to_mv(0x2aab, &mv) == 0 && mv == 2100, "adc midpoint 2100mV");
	ret = begonia_bat_adc_raw_to_mv(0x0001, &mv);
	CHECK(ret == -ERANGE, "adc low raw rejected");
	CHECK(begonia_bat_adc_raw_to_mv(0xffff, &mv) == -EINVAL, "adc raw >15bit rejected");
	CHECK(begonia_bat_adc_raw_to_mv(0x7fff, &mv) == -ERANGE, "adc max out of range rejected");
	/* monotonic for valid range */
	{
		int mv1, mv2;
		begonia_bat_adc_raw_to_mv(12000, &mv1);
		begonia_bat_adc_raw_to_mv(13000, &mv2);
		CHECK(mv2 > mv1 && mv1 >= 2000 && mv2 <= 5000, "adc monotonic");
	}

	/* Current: sign extension and 610uA/LSB. */
	CHECK(begonia_bat_cur_raw_to_ua(0x0000, &ua) == 0 && ua == 0, "cur zero");
	CHECK(begonia_bat_cur_raw_to_ua(0x0001, &ua) == 0 && ua == 610, "cur +1");
	CHECK(begonia_bat_cur_raw_to_ua(0x8000, &ua) == 0 && ua == -32768 * 610, "cur sign extend min");
	CHECK(begonia_bat_cur_raw_to_ua(0xffff, &ua) == 0 && ua == -610, "cur -1 LSB");
	CHECK(begonia_bat_cur_raw_to_ua(0x10000, &ua) == -EINVAL, "cur 17-bit rejected");
	CHECK(begonia_bat_cur_raw_to_ua(0x7ffe, &ua) == 0 && ua == 32766 * 610, "cur max positive");

	/* CAR combine low/high halves, big-endian independent. */
	CHECK(begonia_bat_car_combine(0x1234, 0xabcd, &car) == 0 && car == 0xabcd1234u, "car combine");
	CHECK(begonia_bat_car_combine(0x10000, 0, &car) == -EINVAL, "car lo 17bit rejected");

	/* CAR->uAh vendor compatibility: car*85*50/(1000*r_fg). */
	CHECK(begonia_bat_car_to_uah(1000, 50, &uah) == 0 && uah == 85, "car 1000 r_fg50 -> 85uAh");
	CHECK(begonia_bat_car_to_uah(-1000, 50, &uah) == 0 && uah == -85, "car negative sign");
	CHECK(begonia_bat_car_to_uah(1000, 25, &uah) == 0 && uah == 170, "car r_fg25 doubles");
	CHECK(begonia_bat_car_to_uah(1000, 0, &uah) == -EINVAL, "r_fg zero rejected");
	CHECK(begonia_bat_car_to_uah(1000, 100, &uah) == -EINVAL, "r_fg >50 rejected");
	/* Cross-check against independent double-precision vendor formula on random-ish values. */
	{
		int cars[] = {0, 1, 117, 65535, 1234567, -1, -65535, -1234567};
		size_t i;
		for (i = 0; i < sizeof(cars) / sizeof(cars[0]); i++) {
			double expect = (double)cars[i] * 0.085 * (50.0 / 50.0);
			begonia_bat_car_to_uah(cars[i], 50, &uah);
			CHECK(fabs((double)uah - expect) <= 1.0, "car cross-check vs vendor double");
		}
	}

	/* v23 BAT_TEMP AUXADC: 12-bit, ratio 5/2, NTC 10k table, 0.1 degC. */
	{
		int t10;
		u32 rohm;

		CHECK(begonia_bat_temp_adc_raw_to_mv(0, &mv) == 0 && mv == 0, "temp adc raw0 mv0");
		CHECK(begonia_bat_temp_adc_raw_to_mv(492, &mv) == 0 && mv == 540, "temp adc 492 -> 540mV");
		CHECK(begonia_bat_temp_adc_raw_to_mv(0xfff, &mv) == 0 && mv == 4498, "temp adc full-scale mv");
		CHECK(begonia_bat_temp_adc_raw_to_mv(0x1000, &mv) == -EINVAL, "temp adc >12bit rejected");
		CHECK(begonia_bat_temp_adc_raw_to_mv(492, NULL) == -EINVAL, "temp adc null rejected");

		CHECK(begonia_bat_ntc_mv_to_resistance(0, &rohm) == -ERANGE, "ntc mv=0 rejected");
		CHECK(begonia_bat_ntc_mv_to_resistance(2800, &rohm) == -ERANGE, "ntc mv=rail rejected");
		CHECK(begonia_bat_ntc_mv_to_resistance(2799, &rohm) == 0 && rohm == 67176000, "ntc near-rail accepted");
		CHECK(begonia_bat_ntc_mv_to_resistance(540, &rohm) == 0 && rohm == 5734, "ntc 540mV -> 5734 ohm");
		CHECK(begonia_bat_ntc_mv_to_resistance(541, &rohm) == 0 && rohm == 5747, "ntc 541mV -> 5747 ohm");
		CHECK(begonia_bat_ntc_mv_to_resistance(1000, &rohm) == 0 && rohm == 13333, "ntc 1000mV -> 13333 ohm");

		CHECK(begonia_bat_ntc_res_to_temp_tenths(10000, &t10) == 0 && t10 == 250, "ntc 10k -> 25.0C");
		CHECK(begonia_bat_ntc_res_to_temp_tenths(195652, &t10) == 0 && t10 == -400, "ntc high R -> -40C");
		CHECK(begonia_bat_ntc_res_to_temp_tenths(300000, &t10) == 0 && t10 == -400, "ntc R above top clamp");
		CHECK(begonia_bat_ntc_res_to_temp_tenths(3014, &t10) == 0 && t10 == 600, "ntc low R -> 60C");
		CHECK(begonia_bat_ntc_res_to_temp_tenths(1000, &t10) == 0 && t10 == 600, "ntc R below bottom clamp");
		CHECK(begonia_bat_ntc_res_to_temp_tenths(11000, &t10) == 0 && t10 == 225, "ntc 11k interpolation");
		CHECK(begonia_bat_ntc_res_to_temp_tenths(10000, NULL) == -EINVAL, "ntc null rejected");

		CHECK(begonia_bat_temp_adc_raw_to_mv(750, &mv) == 0 && mv == 823, "temp adc 750 -> 823mV");
		CHECK(begonia_bat_temp_adc_raw_to_tenths(750, &t10) == 0 && t10 >= 245 && t10 <= 255, "temp raw750 -> 24.5..25.5C");
		CHECK(begonia_bat_temp_adc_raw_to_tenths(0, &t10) == -ERANGE, "temp raw0 impossible voltage");
		CHECK(begonia_bat_temp_adc_raw_to_tenths(0xfff, &t10) == -ERANGE, "temp rawfull impossible voltage");
		CHECK(begonia_bat_temp_adc_raw_to_tenths(492, NULL) == -EINVAL, "temp null rejected");
	}

	/* OCV interpolation / anchoring. */
	make_profile(&p);
	CHECK(begonia_bat_ocv_permille(&p, 4300, &permille) == 0 && permille == 1000, "ocv full clamp");
	CHECK(begonia_bat_ocv_permille(&p, 5000, &permille) == 0 && permille == 1000, "ocv above full clamp");
	CHECK(begonia_bat_ocv_permille(&p, 3300, &permille) == 0 && permille == 0, "ocv empty clamp");
	CHECK(begonia_bat_ocv_permille(&p, 3000, &permille) == 0 && permille == 0, "ocv below empty clamp");
	CHECK(begonia_bat_ocv_permille(&p, 3800, &permille) == 0 && permille == 500, "ocv midpoint 50%");
	CHECK(begonia_bat_ocv_permille(&p, 4050, &permille) == 0 && permille == 750, "ocv 3/4");
	CHECK(begonia_bat_ocv_permille(&p, 3550, &permille) == 0 && permille == 250, "ocv 1/4");
	{
		struct begonia_bat_profile bad;
		memset(&bad, 0, sizeof(bad));
		CHECK(begonia_bat_ocv_permille(&bad, 3800, &permille) == -EINVAL, "ocv empty profile rejected");
		bad.rows = 2; bad.q[0] = 0; bad.q[1] = 0;
		CHECK(begonia_bat_ocv_permille(&bad, 3800, &permille) == -ENODATA, "ocv zero qmax rejected");
	}
	CHECK(begonia_bat_ocv_permille(NULL, 3800, &permille) == -EINVAL, "ocv null profile rejected");

	/* Estimate: anchoring + coulomb delta, clamping, overflow/error propagation. */
	CHECK(begonia_bat_estimate_permille(500, 0, 400000, &permille) == 0 && permille == 500, "estimate zero delta");
	CHECK(begonia_bat_estimate_permille(500, 40000, 400000, &permille) == 0 && permille == 600, "estimate +40mAh of 400mAh = +100permille");
	CHECK(begonia_bat_estimate_permille(500, -40000, 400000, &permille) == 0 && permille == 400, "estimate -40mAh");
	CHECK(begonia_bat_estimate_permille(1000, 999999, 400000, &permille) == 0 && permille == 1000, "estimate upper clamp");
	CHECK(begonia_bat_estimate_permille(0, -999999, 400000, &permille) == 0 && permille == 0, "estimate lower clamp");
	CHECK(begonia_bat_estimate_permille(500, 0, 0, &permille) == -EINVAL, "estimate full=0 rejected");
	CHECK(begonia_bat_estimate_permille(1001, 0, 400000, &permille) == -EINVAL, "estimate bad base rejected");
	CHECK(begonia_bat_estimate_permille(500, (s64)9e15, 400000, &permille) == -ERANGE, "estimate overflow rejected");
	CHECK(begonia_bat_permille_to_percent(0, &pct) == 0 && pct == 0, "pct 0");
	CHECK(begonia_bat_permille_to_percent(1000, &pct) == 0 && pct == 100, "pct 100");
	CHECK(begonia_bat_permille_to_percent(755, &pct) == 0 && pct == 75, "pct floor 75");
	CHECK(begonia_bat_permille_to_percent(1001, &pct) == -EINVAL, "pct invalid rejected");

	/* Charge counter uAh estimate with clamping and negative delta. */
	CHECK(begonia_bat_estimate_uah(500, 40000, 400000, &uah) == 0 && uah == 240000, "uah estimate");
	CHECK(begonia_bat_estimate_uah(500, -999999, 400000, &uah) == 0 && uah == 0, "uah estimate clamp low");
	CHECK(begonia_bat_estimate_uah(1000, 999999, 400000, &uah) == 0 && uah == 400000, "uah estimate clamp high");

	/* Status thresholds. */
	CHECK(begonia_bat_status_from_ua(20000) == 3, "status +20mA boundary not charging");
	CHECK(begonia_bat_status_from_ua(20001) == 1, "status +20mA+ charging");
	CHECK(begonia_bat_status_from_ua(-20000) == 3, "status -20mA boundary not charging");
	CHECK(begonia_bat_status_from_ua(-20001) == 2, "status -20mA- discharging");
	CHECK(begonia_bat_status_from_ua(0) == 3, "status zero");

	/* End-to-end chain identical to driver get_property: ADC->OCV anchor, then
	 * CAR delta -> permille, matching vendor CAR math. */
	{
		u32 base;
		mv = 3800;
		begonia_bat_ocv_permille(&p, mv, &base);
		begonia_bat_car_combine(0x0000, 0x0000, &car);
		begonia_bat_car_to_uah(0, 50, &duah);
		begonia_bat_estimate_permille(base, duah, 400000, &permille);
		CHECK(permille == 500, "e2e anchor 50%");
		car = 0x00010000; /* +65536 counts -> 5570 uAh */
		begonia_bat_car_to_uah((s32)car, 50, &duah);
		CHECK(duah == 5570, "e2e car 65536 -> 5570uAh");
		begonia_bat_estimate_permille(base, duah, 400000, &permille);
		CHECK(permille == 513, "e2e +5570uAh of 400mAh -> +13permille");
	}
	printf("battery_calc tests: pass=%d fail=%d\n", pass, fail);
	return fail ? 1 : 0;
}
