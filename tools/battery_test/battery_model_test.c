/* Host tests compile the production battery model header, not a mirror. */
#include <stdio.h>
#include <limits.h>
/* The pre-existing shim covers the legacy calculator; supply model-only errnos
 * here so no existing tools file needs modification. */
#define _SHIM_LINUX_ERRNO_H
#define EINVAL 22
#define ERANGE 34
#define ENODATA 61
#define EAGAIN 11
#define ETIMEDOUT 110
#define ESTALE 116
#include "begonia_battery_model.h"

static int pass, fail;
#define CHECK(c, n) do { if (c) pass++; else { fail++; printf("FAIL %s line %d\n", n, __LINE__); } } while (0)
static int fresh(struct begonia_bat_model *m, u32 car, s64 now, s64 full)
{
	return begonia_bat_model_observe(m, car, now, 50, full, BEGONIA_BAT_CAR_GAP_MS);
}
int main(void)
{
	struct begonia_bat_model m, bad;
	u32 ocv, coul;
	s64 rem;
	int i;
	const s64 full = 4466000; /* uAh: only a test parameter */
	const s64 anchor_uah = (s64)755 * full / 1000;

	begonia_bat_model_reset(&m);
	CHECK(!m.have_car && !m.anchored && !m.calibrated && !m.invalid, "reset clear");
	CHECK(begonia_bat_model_anchor(&m, 1001, 100, 0, 0, 50, full) == -EINVAL, "permille range");
	CHECK(begonia_bat_model_anchor(&m, 755, 100, 0, 0, 50, 0) == -EINVAL, "full zero");
	CHECK(begonia_bat_model_anchor(&m, 755, 100, 0, 0, 0, full) == -EINVAL, "rfg zero");
	CHECK(begonia_bat_model_anchor(&m, 755, 100, 0, -1, 50, full) == -EINVAL, "negative time");
	CHECK(begonia_bat_model_anchor(&m, 755, 100, 20001, 1000, 50, full) == -EAGAIN, "charging prevents anchor");
	CHECK(!m.anchored && !m.calibrated && fresh(&m, 110, 1100, full) == -ENODATA, "unanchored coulomb not value");
	begonia_bat_model_reset(&m);
	CHECK(begonia_bat_model_anchor(&m, 755, 100, -20000, 1000, 50, full) == 0, "relaxed boundary anchor");
	CHECK(m.anchored && m.continuity && !m.calibrated, "anchor explicit uncalibrated");
	CHECK(fresh(&m, 65536, 2000, full) == 0 && m.delta_uah == (65536 - 100) * 85 / 1000, "CAR delta from actual base; 0.085uAh/LSB at rfg50");
	CHECK(begonia_bat_model_eval(&m, 2000, 755, full, &ocv, &coul, &rem) == 0, "diagnostic evaluation succeeds");
	CHECK(ocv == 755 && coul == 756 && rem == anchor_uah + m.delta_uah, "OCV and coulomb separate; integer division as implemented");
	CHECK(!m.calibrated, "calibration cannot become true by evaluation");
	CHECK(begonia_bat_model_eval(&m, 2000, 900, full, &ocv, &coul, &rem) == 0 && ocv == 900 && coul == 756,
	      "distinct OCV input leaves coulomb unchanged, no fusion");
	CHECK(begonia_bat_model_eval(&m, 2001, 755, full, &ocv, &coul, &rem) == -ESTALE, "future relative to last CAR stale");
	CHECK(fresh(&m, 65536, 2000, full) == -EINVAL && m.invalid && !m.continuity, "duplicate timestamp rejected");
	CHECK(begonia_bat_model_eval(&m, 2000, 755, full, &ocv, &coul, &rem) == -ENODATA, "invalid continuity blocks estimate");
	CHECK(begonia_bat_model_anchor(&m, 755, 65536, 0, 2000, 50, full) == 0 && !m.invalid, "new anchor resets invalid");
	CHECK(fresh(&m, 0, 2001, full) == 0 && m.delta_uah == -5570, "negative signed CAR delta");
	CHECK(fresh(&m, 65536 + 52541200, 5001, full) == -ERANGE && m.invalid, "impossible +delta above full rejected not clamped");
	CHECK(begonia_bat_model_anchor(&m, 500, 100, 0, 6000, 50, full) == 0, "reanchor after discontinuity");
	CHECK(fresh(&m, 70000, 16001, full) == -ENODATA && m.invalid, "gap>10s breaks continuity");
	CHECK(begonia_bat_model_anchor(&m, 500, 0xffffff00u, 0, 20000, 50, full) == 0, "near wrap anchor");
	CHECK(fresh(&m, 0x00000010u, 20300, full) == 0 && m.delta_uah == 272*85/1000, "32bit CAR wrap uses signed delta");
	CHECK(fresh(&m, 0x00000020u, 20300+310001, full) == -ENODATA && m.invalid, "large observation gap rejected before arithmetic");
	/* Frequent observations remain valid at exactly 300000ms; crossing it expires. */
	begonia_bat_model_reset(&m);
	CHECK(begonia_bat_model_anchor(&m, 500, 0xffffff00u, 0, 1000, 50, full) == 0, "TTL anchor");
	for (i = 1; i <= 30; i++) {
		int rc = fresh(&m, 0xffffff00u + (u32)i * 10u, 1000 + (s64)i * 10000, full);
		if (rc) printf("TTL stream step %d rc=%d invalid=%d\n", i, rc, m.invalid);
		CHECK(rc == 0, "frequent CAR within 10s gap and anchor TTL");
	}
	CHECK(!m.invalid && m.continuity && m.delta_uah == 25 && m.last_ms - m.anchor_ms == 300000, "TTL boundary still provisional fresh");
	CHECK(fresh(&m, 0xffffff00u + 310u, 311000, full) == -ETIMEDOUT && m.invalid, "anchor expires regardless of recent CAR");
	CHECK(begonia_bat_model_eval(&m, 311000, 500, full, &ocv, &coul, &rem) == -ENODATA, "expired invalid not reportable");
	for (i = 0; i < 10; i++) {
		begonia_bat_model_reset(&m);
		CHECK(begonia_bat_model_anchor(&m, 500, 123+i, 0, 100+i, 50, full) == 0 &&
		      fresh(&m, 123+i+100, 110+i, full) == 0, "fresh independent anchors");
	}
	bad = m;
	CHECK(begonia_bat_model_set_current(&bad, INT_MIN, 111) == 0 && bad.invalid, "extreme current invalidates");
	CHECK(begonia_bat_model_set_current(&m, -288000, 111) == 0 && !m.invalid, "large discharge alone does not invalidate or calibrate");
	CHECK(begonia_bat_model_eval(&m, 111, 755, 0, &ocv, &coul, &rem) == -EINVAL, "zero full eval rejected");
	CHECK(begonia_bat_model_eval(&m, 0, 755, full, NULL, &coul, &rem) == -EINVAL, "null OCV rejected");
	printf("battery_model tests: pass=%d fail=%d\n", pass, fail);
	return fail ? 1 : 0;
}
