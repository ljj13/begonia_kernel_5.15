// SPDX-License-Identifier: GPL-2.0-only
/*
 * begonia_battery.c - P3-G.4 read-only MT6359 FGADC battery monitor.
 *
 * v20.1 fixes from the v20 review:
 *  - regmap owner is the PMIC's parent (mtk-pmic-wrap), not the mt6397 MFD
 *    child device.  mt6397-core.c itself uses dev_get_regmap(pdev->dev.parent,
 *    NULL); regmap_init/register happens in pwrap_probe() and mt6359 gauge is a
 *    root-level platform_device created from DT.  The driver walks the parent
 *    chain to find the regmap owner.  If the MT6359 PMIC DT node exists but the
 *    owner is not ready yet, probe keeps returning -EPROBE_DEFER (no permanent
 *    give-up: pwrap/mt6397 may probe later in any init order); -ENODEV is
 *    returned only when no MT6359 PMIC DT node exists at all.
 *  - every probe stage emits BAT00..BAT10 with return codes; the latest stage
 *    and the first failure are exported through /sys/kernel/begonia_power/last_probe
 *    and boot_state.
 *  - presence/voltage/current/STATUS are derived from successful register
 *    reads.  Raw ADC0/ADC3/current/CAR words and monotonic timestamps are kept
 *    for battery_diag.  TEMP is unavailable (nominal VBIF28/NTC conversion is
 *    not calibrated); HEALTH is UNKNOWN.  CAPACITY/CHARGE_COUNTER/AVG are
 *    unavailable: provisional OCV and coulomb estimates are separate read-only
 *    diagnostics and are never fused into a published calibrated capacity.
 *  - inputs are never written; no charger/PMIC safety register is modified.
 */
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/errno.h>
#include <linux/kernel.h>
#include <linux/ktime.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/of_platform.h>
#include <linux/platform_device.h>
#include <linux/power_supply.h>
#include <linux/regmap.h>
#include <linux/slab.h>
#include <linux/string.h>
#include <linux/sysfs.h>
#include <linux/workqueue.h>
#include <linux/version.h>
#include <linux/begonia_boot_state.h>

#include "begonia_battery_calc.h"
#include "begonia_battery_model.h"
#include "begonia_power_diag.h"

#define BEGONIA_FG_REG_ADC0		0x1088
#define BEGONIA_FG_REG_ADC3		0x108e
#define BEGONIA_FG_REG_CAR_CON0		0x0d16
#define BEGONIA_FG_REG_CAR_CON1		0x0d18
#define BEGONIA_FG_REG_CUR_CON0		0x0d8a
#define BEGONIA_FG_ADC0_RDY		BIT(15)
#define BEGONIA_FG_ADC0_MASK		0x7fff
#define BEGONIA_FG_ADC3_RDY		BIT(15)
#define BEGONIA_FG_ADC3_MASK		0x0fff
#define BEGONIA_FG_CAR_MASK		0xffff
#define BEGONIA_FG_CUR_MASK		0xffff
#define BEGONIA_BAT_DEFAULT_R_FG	50

struct begonia_battery {
	struct device *dev;
	struct regmap *regmap;
	struct power_supply *psy;
	struct mutex lock;
	struct begonia_bat_profile profile;
	u32 r_fg_value;
	s64 charge_full_uah;
	struct begonia_bat_model model;
	/* Every field is the result of an actual read, not a generated sample. */
	u32 raw_adc0_word, raw_adc3_word, raw_cur_word, raw_car_lo, raw_car_hi;
	u32 raw_car;
	s64 adc_ms, temp_ms, cur_ms, car_ms;
	s64 adc_since, cur_since, car_since;
	int last_mv, last_temp_tenths, last_ua, last_err;
	s64 last_ocv_ms;
	u32 last_ocv_permille;
	char last_probe[192];
	/* P3 read-only runtime diagnostics.  vbif is a passive ADC11 read;
	 * ntc_* is a separate passive ADC3 read for the measured divider, so
	 * legacy nominal fields above keep their original meaning. */
	struct begonia_vbif_sample vbif;
	u32 ntc_word;
	s64 ntc_ms;
	int ntc_read_err;
	const char *vbif_ratio_source;
};

static DEFINE_MUTEX(g_bat_global_lock);
static struct begonia_battery *g_bat;
static char g_probe_stage[192] = "BAT00 driver registered";
static char g_first_failure[192] = "(none yet)";
static int g_defer_retries;

const char *begonia_battery_probe_stage(void)
{
	return g_probe_stage;
}
EXPORT_SYMBOL_GPL(begonia_battery_probe_stage);

static void bat_stage(const char *id, int rc, const char *fmt, ...)
{
	va_list ap;
	char detail[96];
	int n;

	va_start(ap, fmt);
	n = vscnprintf(detail, sizeof(detail), fmt, ap);
	va_end(ap);
	if (rc)
		snprintf(g_probe_stage, sizeof(g_probe_stage), "%s rc=%d %s", id, rc, detail);
	else
		snprintf(g_probe_stage, sizeof(g_probe_stage), "%s ok %s", id, detail);
	if (rc && !strcmp(g_first_failure, "(none yet)"))
		snprintf(g_first_failure, sizeof(g_first_failure), "%s rc=%d %s", id, rc, detail);
	if (g_bat)
		strscpy(g_bat->last_probe, g_probe_stage, sizeof(g_bat->last_probe));
	if (rc)
		pr_warn("BEGONIA-BAT %s\n", g_probe_stage);
	else
		pr_info("BEGONIA-BAT %s\n", g_probe_stage);
}

static ssize_t last_probe_show(struct kobject *kobj, struct kobj_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "last=%s\nfirst_failure=%s\n", g_probe_stage,
			  g_first_failure);
}

static struct kobj_attribute begonia_bat_probe_attr =
	__ATTR(last_probe, 0444, last_probe_show, NULL);

static struct kobject *g_power_kobj;

/* Append without ever letting a full line advance past PAGE_SIZE. */
static int begonia_diag_add(char *buf, int off, const char *fmt, ...)
{
	va_list ap;
	int n;

	if (off < 0 || off >= PAGE_SIZE)
		return PAGE_SIZE - 1;
	va_start(ap, fmt);
	n = vsnprintf(buf + off, PAGE_SIZE - off, fmt, ap);
	va_end(ap);
	if (n < 0 || n >= PAGE_SIZE - off)
		return PAGE_SIZE - 1;
	return off + n;
}

static int begonia_battery_diag_reg_read(void *ctx, u32 reg, u32 *val)
{
	return regmap_read(ctx, reg, val);
}

/* Ratio is a documented board/vendor constant, never a calibration fudge.
 * Prefer the live auxadc child property; retain the vendor default if its
 * provider node is absent.  This only reads DT, no PMIC writes. */
static void begonia_battery_init_vbif(struct begonia_battery *b)
{
	u32 ratio[2];
	struct device_node *aux, *vbif;

	begonia_vbif_sample_reset(&b->vbif, BEGONIA_VBIF_RATIO_NUM,
				  BEGONIA_VBIF_RATIO_DEN);
	b->vbif_ratio_source = "vendor_default_5_2";
	aux = of_find_compatible_node(NULL, NULL, "mediatek,mt6359-auxadc");
	if (!aux)
		return;
	vbif = of_get_child_by_name(aux, "vbif");
	of_node_put(aux);
	if (!vbif)
		return;
	if (!of_property_read_u32_array(vbif, "resistance-ratio", ratio, 2) &&
	    ratio[0] && ratio[1]) {
		b->vbif.ratio_num = ratio[0];
		b->vbif.ratio_den = ratio[1];
		b->vbif_ratio_source = "dt_mt6359_auxadc_vbif";
	}
	of_node_put(vbif);
}

static ssize_t battery_diag_show(struct kobject *kobj, struct kobj_attribute *attr, char *buf)
{
	struct begonia_battery *b;
	struct begonia_bat_model m;
	struct begonia_power_io io = { .ctx = NULL,
		.read = begonia_battery_diag_reg_read };
	s64 now;
	s64 vbif_age = -1, ntc_age = -1;
	u32 ocv = 0, coul = 0, vap = 0, ntc_ohm = 0;
	int est, off = 0, vrc = -ENODATA, measured_rc = -ENODATA;
	int measured_tenths = 0, ntc_rdy, vbif_state, ntc_state, ntc_rc;
	s64 remaining = 0;

	mutex_lock(&g_bat_global_lock);
	b = g_bat;
	if (!b || !b->regmap) {
		mutex_unlock(&g_bat_global_lock);
		return sysfs_emit(buf,
			"calibration=not_calibrated sampling=no_sample driver_ready=0\n"
			"vbif_mv_measured=UNAVAILABLE vbif_measured_status=UNAVAILABLE vbif_measured_errno=%d provider=mediatek,mt6359-auxadc register_writes=0\n"
			"ntc_resistance_ohm_measured=UNAVAILABLE temp_tenths_measured=UNAVAILABLE ntc_measured_status=UNAVAILABLE ntc_measured_errno=%d\n",
			-ENODEV, -ENODEV);
	}
	mutex_lock(&b->lock);
	mutex_unlock(&g_bat_global_lock);
	now = div_s64(ktime_get_ns(), 1000000);
	m = b->model;
	est = begonia_bat_model_eval(&m, now, b->last_ocv_permille,
				    b->charge_full_uah, &ocv, &coul, &remaining);

	/* Refresh only two hardware status words.  No conversion is started,
	 * no write callback exists in begonia_power_io. */
	io.ctx = b->regmap;
	(void)begonia_vbif_sample_update(&b->vbif, &io, now);
	/* Timestamp the start of each passive read, not the conversion. */
	now = div_s64(ktime_get_ns(), 1000000);
	ntc_rc = regmap_read(b->regmap, BEGONIA_FG_REG_ADC3, &vap);
	if (ntc_rc) {
		b->ntc_read_err = ntc_rc;
	} else {
		b->ntc_word = vap & 0xffff;
		b->ntc_ms = now;
		b->ntc_read_err = 0;
	}
	now = div_s64(ktime_get_ns(), 1000000);
	(void)begonia_sample_age_ms(now, b->vbif.ms, &vbif_age);
	ntc_rdy = !b->ntc_read_err && !!(b->ntc_word & BEGONIA_FG_ADC3_RDY);
	(void)begonia_sample_age_ms(now, b->ntc_ms, &ntc_age);
	vbif_state = begonia_sample_state(now, b->vbif.ms,
					 b->vbif.measured_valid,
					 BEGONIA_BAT_SAMPLE_MAX_AGE_MS);
	ntc_state = begonia_sample_state(now, b->ntc_ms, ntc_rdy,
					 BEGONIA_BAT_SAMPLE_MAX_AGE_MS);
	vrc = b->vbif.measured_rc;
	if (!vrc && vbif_state != BEGONIA_SAMPLE_VALID)
		vrc = vbif_state == BEGONIA_SAMPLE_STALE ? -ESTALE : -ENODATA;
	if (vrc)
		measured_rc = vrc;
	else if (ntc_state != BEGONIA_SAMPLE_VALID)
		measured_rc = b->ntc_read_err ? b->ntc_read_err :
			(ntc_state == BEGONIA_SAMPLE_STALE ? -ESTALE : -EAGAIN);
	else
		measured_rc = begonia_ntc_diag_tenths(
			b->ntc_word & BEGONIA_FG_ADC3_MASK,
			b->vbif.measured_mv, &ntc_ohm, &measured_tenths);
	if (measured_rc && ntc_state == BEGONIA_SAMPLE_VALID)
		ntc_state = BEGONIA_SAMPLE_INVALID;

	off = begonia_diag_add(buf, off,
		"driver=begonia_battery version=3 calibration=not_calibrated clock=ktime_monotonic ns_timestamp_ms=MONOTONIC_MILLISECONDS\n"
		"reason=no_proven_ocv_temperature_compensation_or_production_CAR_seed\n"
		"raw_adc0_word=0x%04x raw_adc0=0x%04x adc_rdy=%d adc_ms=%lld voltage_mv=%d voltage_quality=nominal_conversion\n",
		b->raw_adc0_word, b->raw_adc0_word & BEGONIA_FG_ADC0_MASK,
		!!(b->raw_adc0_word & BEGONIA_FG_ADC0_RDY), b->adc_ms, b->last_mv);
	off = begonia_diag_add(buf, off,
		"raw_adc3_word=0x%04x raw_adc3=0x%03x bat_temp_rdy=%d temp_ms=%lld temp_tenths_nominal=%d temp_quality=not_calibrated_vbif28_nominal_2800mV_24000ohm\n",
		b->raw_adc3_word, b->raw_adc3_word & BEGONIA_FG_ADC3_MASK,
		!!(b->raw_adc3_word & BEGONIA_FG_ADC3_RDY), b->temp_ms,
		b->last_temp_tenths);
	off = begonia_diag_add(buf, off,
		"raw_cur_con0=0x%04x raw_cur_signed=%d cur_ms=%lld current_uA=%d current_direction=positive_charging current_scale=610352nA_LSB_trunc_100uA_LIVE_HW_UNVERIFIED current_encoding=mt6359_ones_complement current_quality=nominal_no_latch_no_rfg_no_tune\n",
		b->raw_cur_word, begonia_mt6359_counts(b->raw_cur_word), b->cur_ms, b->last_ua);
	off = begonia_diag_add(buf, off,
		"raw_car_lo=0x%04x raw_car_hi=0x%04x raw_car=0x%08x raw_car_decimal=%u car_ms=%lld r_fg=%u profile_qmax_uAh=%lld profile_source=bootloader_mediatek_bat_gm30_battery0_profile_t1\n",
		b->raw_car_lo, b->raw_car_hi, b->raw_car, b->raw_car,
		b->car_ms, b->r_fg_value, b->charge_full_uah);
	off = begonia_diag_add(buf, off,
		"model_anchored=%d model_calibrated=%d model_continuity=%d model_invalid=%d anchor_ms=%lld anchor_base_permille=%u anchor_base_car=%u delta_uah=%lld\n",
		m.anchored, m.calibrated, m.continuity, m.invalid,
		m.anchor_ms, m.base_permille, m.base_car, m.delta_uah);
	off = begonia_diag_add(buf, off,
		"ocv_estimate_permille=%u ocv_ms=%lld ocv_quality=provisional_raw_voltage_no_temp_comp\n"
		"coulomb_estimate_permille=%u coulomb_remaining_uAh_diagnostic=%lld coulomb_eval_rc=%d coulomb_quality=uncalibrated_diagnostic_only\n"
		"mcu_charge_counter_raw=not_in_this_driver CAPACITY=unavailable CHARGE_COUNTER=unavailable TEMP=unavailable HEALTH=unknown\n",
		ocv, b->last_ocv_ms, coul, remaining, est);
	off = begonia_diag_add(buf, off,
		"last_err=%d attach=max_age_ms=%lld max_car_gap_ms=%lld anchor_ttl_ms=%lld relaxed_anchor_current_abs_uA=%d register_writes=0\n",
		b->last_err, BEGONIA_BAT_SAMPLE_MAX_AGE_MS, BEGONIA_BAT_CAR_GAP_MS,
		BEGONIA_BAT_ANCHOR_TTL_MS, BEGONIA_BAT_RELAX_CURRENT_UA);

	/* Additive P3 fields; all existing field names above are unchanged. */
	off = begonia_diag_add(buf, off,
		"power_diag_rev=1 power_diag_access=read_only power_diag_writes=0\n"
		"auxadc_age_basis=passive_read_start auxadc_conversion_age=unknown ntc_range_policy=reject_outside_table\n"
		"vbif_raw_word=0x%04x vbif_rdy=%d vbif_raw=0x%03x vbif_ms=%lld vbif_sample_age_ms=%lld vbif_state=%s vbif_read_errno=%d\n"
		"vbif_mv_nominal=%d vbif_nominal_quality=nominal_fixed_2800mV_model_not_a_reading\n",
		b->vbif.word, !b->vbif.read_err && (b->vbif.word & BEGONIA_PWR_ADC_RDY_BIT),
		b->vbif.word & BEGONIA_VBIF_RAW_MASK, b->vbif.ms, vbif_age,
		begonia_sample_state_name(vbif_state), b->vbif.read_err,
		BEGONIA_VBIF_NOMINAL_MV);
	if (!vrc) {
		off = begonia_diag_add(buf, off,
			"vbif_mv_measured=%d vbif_measured_status=MEASURED_VALID vbif_measured_errno=0 vbif_measurement_quality=measured_vendor_ratio_conversion_no_per_die_calibration\n",
			b->vbif.measured_mv);
	} else if (b->vbif.ms <= 0) {
		off = begonia_diag_add(buf, off,
			"vbif_mv_measured=UNAVAILABLE vbif_measured_status=UNAVAILABLE vbif_measured_errno=%d\n",
			vrc);
	} else {
		off = begonia_diag_add(buf, off,
			"vbif_mv_measured=UNAVAILABLE vbif_measured_status=%s vbif_measured_errno=%d\n",
			vrc == -EAGAIN || vrc == -ERANGE ? "INVALID" : "UNAVAILABLE", vrc);
	}
	off = begonia_diag_add(buf, off,
		"vbif_formula=((raw*num*1800)/den)>>12_mV vbif_ratio_num=%u vbif_ratio_den=%u vbif_ratio_source=%s vbif_calibration=none_vendor_ratio_only vbif_calibration_status=not_factory_calibrated\n",
		b->vbif.ratio_num, b->vbif.ratio_den, b->vbif_ratio_source);
	off = begonia_diag_add(buf, off,
		"bat_temp_diag_raw_word=0x%04x bat_temp_diag_raw=0x%03x bat_temp_diag_rdy=%d bat_temp_diag_ms=%lld bat_temp_diag_sample_age_ms=%lld bat_temp_diag_state=%s bat_temp_diag_errno=%d\n"
		"ntc_pullup_ohm=%d ntc_formula=Rpu*Vadc/(Vbif28_measured-Vadc)\n",
		b->ntc_word, b->ntc_word & BEGONIA_FG_ADC3_MASK, ntc_rdy,
		b->ntc_ms, ntc_age, begonia_sample_state_name(ntc_state),
		b->ntc_read_err ? b->ntc_read_err : (ntc_rdy ? 0 : -EAGAIN),
		BEGONIA_BAT_NTC_PULLUP_OHM);
	if (!measured_rc) {
		off = begonia_diag_add(buf, off,
			"ntc_resistance_ohm_measured=%u temp_tenths_measured=%d temp_millidegC_measured=%d ntc_measured_status=MEASURED_VALID calibration_source=vendor_table_mt6785_include_mach_mtk_battery_table.h_BAT_NTC_10_Fg_Temperature_Table_plus_measured_vbif\n",
			ntc_ohm, measured_tenths, measured_tenths * 100);
	} else {
		off = begonia_diag_add(buf, off,
			"ntc_resistance_ohm_measured=UNAVAILABLE temp_tenths_measured=UNAVAILABLE ntc_measured_status=UNAVAILABLE ntc_measured_errno=%d\n",
			measured_rc);
	}
	off = begonia_diag_add(buf, off,
		"cache_basis=last_successful_read conversion_age=unknown missing_age_ms=-1\n"
		"adc_cache_age_ms=%lld cur_cache_age_ms=%lld car_cache_age_ms=%lld temp_cache_age_ms=%lld\n"
		"adc_equal_span_ms=%lld cur_equal_span_ms=%lld car_equal_span_ms=%lld\n",
		begonia_read_delta(now, b->adc_ms),
		begonia_read_delta(now, b->cur_ms),
		begonia_read_delta(now, b->car_ms),
		begonia_read_delta(now, b->temp_ms),
		begonia_read_delta(b->adc_ms, b->adc_since),
		begonia_read_delta(b->cur_ms, b->cur_since),
		begonia_read_delta(b->car_ms, b->car_since));
	mutex_unlock(&b->lock);
	return off;
}

static struct kobj_attribute begonia_bat_diag_attr =
	__ATTR(battery_diag, 0444, battery_diag_show, NULL);

static int begonia_battery_read_adc(struct begonia_battery *b, int *mv)
{
	unsigned int raw;
	int ret, tries;

	for (tries = 0; tries < 10; tries++) {
		ret = regmap_read(b->regmap, BEGONIA_FG_REG_ADC0, &raw);
		if (ret)
			return ret;
		if (raw & BEGONIA_FG_ADC0_RDY) {
			ret = begonia_bat_adc_raw_to_mv(raw & BEGONIA_FG_ADC0_MASK, mv);
			if (!ret) {
				s64 stamp = div_s64(ktime_get_ns(), 1000000);

				b->adc_since = begonia_same_since(b->adc_since, b->adc_ms,
						stamp, b->raw_adc0_word, raw & 0xffff);
				b->raw_adc0_word = raw & 0xffff;
				b->adc_ms = stamp;
				b->last_mv = *mv;
			}
			return ret;
		}
		usleep_range(1000, 2000);
	}
	return -ETIMEDOUT;
}

static int begonia_battery_read_temp(struct begonia_battery *b, int *tenths)
{
	unsigned int raw;
	int ret, tries;

	for (tries = 0; tries < 10; tries++) {
		ret = regmap_read(b->regmap, BEGONIA_FG_REG_ADC3, &raw);
		if (ret)
			return ret;
		if (raw & BEGONIA_FG_ADC3_RDY) {
			ret = begonia_bat_temp_adc_raw_to_tenths(raw & BEGONIA_FG_ADC3_MASK,
								 tenths);
			if (!ret) {
				b->raw_adc3_word = raw & 0xffff;
				b->temp_ms = div_s64(ktime_get_ns(), 1000000);
				b->last_temp_tenths = *tenths;
			}
			return ret;
		}
		usleep_range(1000, 2000);
	}
	return -ETIMEDOUT;
}

static int begonia_battery_read_current(struct begonia_battery *b, int *ua)
{
	unsigned int raw;
	int ret;

	ret = regmap_read(b->regmap, BEGONIA_FG_REG_CUR_CON0, &raw);
	if (ret)
		return ret;
	ret = begonia_mt6359_nominal_ua(raw & BEGONIA_FG_CUR_MASK, ua);
	if (!ret) {
		s64 stamp = div_s64(ktime_get_ns(), 1000000);

		b->cur_since = begonia_same_since(b->cur_since, b->cur_ms,
				stamp, b->raw_cur_word, raw & BEGONIA_FG_CUR_MASK);
		b->raw_cur_word = raw & BEGONIA_FG_CUR_MASK;
		b->cur_ms = stamp;
		b->last_ua = *ua;
	}
	return ret;
}

static int begonia_battery_read_car(struct begonia_battery *b, u32 *car)
{
	unsigned int hi1, lo, hi2;
	s64 stamp;
	int ret, tries;

	/* Read high, low, high again.  Accept only an unchanged high half, so a
	 * 16-bit boundary crossing between regmap reads cannot tear the counter. */
	for (tries = 0; tries < 4; tries++) {
		ret = regmap_read(b->regmap, BEGONIA_FG_REG_CAR_CON1, &hi1);
		if (ret)
			return ret;
		ret = regmap_read(b->regmap, BEGONIA_FG_REG_CAR_CON0, &lo);
		if (ret)
			return ret;
		ret = regmap_read(b->regmap, BEGONIA_FG_REG_CAR_CON1, &hi2);
		if (ret)
			return ret;
		if ((hi1 & 0xffff) != (hi2 & 0xffff))
			continue;
		ret = begonia_bat_car_combine(lo, hi2, car);
		if (ret)
			return ret;
		b->raw_car_lo = lo & 0xffff;
		b->raw_car_hi = hi2 & 0xffff;
		stamp = div_s64(ktime_get_ns(), 1000000);

		b->car_since = begonia_same_since(b->car_since, b->car_ms,
				stamp, b->raw_car, *car);
		b->raw_car = *car;
		b->car_ms = stamp;
		return 0;
	}
	return -EAGAIN;
}
static int begonia_battery_load_profile(struct begonia_battery *b)
{
	struct device_node *np;
	const __be32 *prop;
	int len, rows, i, out = 0;
	u32 r_fg = BEGONIA_BAT_DEFAULT_R_FG;

	b->profile.rows = 0;
	np = of_find_compatible_node(NULL, NULL, "mediatek,bat_gm30");
	if (!np) {
		pr_warn("BEGONIA-BAT BAT05 battery node mediatek,bat_gm30 absent\n");
		return -ENODEV;
	}
	if (!of_property_read_u32(np, "R_FG_VALUE", &r_fg) && r_fg >= 1 && r_fg <= 50)
		b->r_fg_value = r_fg;
	prop = of_get_property(np, "battery0_profile_t1", &len);
	if (!prop || len < 3 * 2 * (int)sizeof(u32) || len % (3 * (int)sizeof(u32))) {
		of_node_put(np);
		pr_warn("BEGONIA-BAT BAT05 profile battery0_profile_t1 missing/invalid len=%d\n", len);
		return -ENODATA;
	}
	rows = min_t(int, len / (3 * (int)sizeof(u32)), BEGONIA_BAT_MAX_PROFILE_ROWS);
	for (i = 0; i < rows; i++) {
		u32 q = be32_to_cpu(prop[i * 3]);
		u32 v = be32_to_cpu(prop[i * 3 + 1]);
		int mv;

		/* Vendor table stores voltage in 0.1 mV; convert to mV. */
		if (v < 10000 || v > 60000)
			continue;
		mv = (int)(v / 10);
		if (out > 0 && (mv >= (int)b->profile.v[out - 1] || q <= b->profile.q[out - 1]))
			continue;
		b->profile.q[out] = q;
		b->profile.v[out] = mv;
		out++;
	}
	of_node_put(np);
	b->profile.rows = out;
	if (out < 2) {
		pr_warn("BEGONIA-BAT BAT05 profile rows=%d insufficient\n", out);
		return -ENODATA;
	}
	b->charge_full_uah = (s64)b->profile.q[out - 1] * 100;
	pr_info("BEGONIA-BAT BAT05 profile rows=%d charge_full_uah=%lld r_fg=%u\n",
		out, b->charge_full_uah, b->r_fg_value);
	return 0;
}

/*
 * Walk from the gauge device upwards and return the first ancestor that owns
 * a regmap.  The mt6359 gauge is a root DT platform device; the PMIC/MFD node
 * (mt6359-pmic) is a child of the pwrap device, and pwrap_probe() registers
 * the regmap on the pwrap device.  Therefore neither the gauge device nor a
 * hypothetical MFD sibling owns it; the shared ancestor pwrap does.
 */
static struct device *begonia_find_regmap_owner(struct device *dev, struct regmap **map)
{
	struct device *p;
	int depth = 0;

	for (p = dev; p && depth < 8; p = p->parent, depth++) {
		struct regmap *m = dev_get_regmap(p, NULL);

		if (m) {
			*map = m;
			return p;
		}
	}
	return NULL;
}

static int begonia_battery_get_property(struct power_supply *psy,
					enum power_supply_property psp,
					union power_supply_propval *val)
{
	struct begonia_battery *b = power_supply_get_drvdata(psy);
	int ret = 0, mv, ua;
	u32 car, permille = 0, ocv, coul;
	s64 remaining;

	if (!b || !b->regmap)
		return -ENODEV;
	mutex_lock(&b->lock);
	switch (psp) {
	case POWER_SUPPLY_PROP_PRESENT:
		ret = begonia_battery_read_adc(b, &mv);
		if (!ret)
			val->intval = 1;
		break;
	case POWER_SUPPLY_PROP_VOLTAGE_NOW:
		ret = begonia_battery_read_adc(b, &mv);
		if (!ret)
			val->intval = mv * 1000;
		break;
	case POWER_SUPPLY_PROP_CURRENT_NOW:
		ret = begonia_battery_read_current(b, &ua);
		if (!ret) {
			begonia_bat_model_set_current(&b->model, ua, b->cur_ms);
			val->intval = ua; /* raw signed * 610: LIVE_HW_UNVERIFIED */
		}
		break;
	case POWER_SUPPLY_PROP_CURRENT_AVG:
		/* Only instantaneous FG_CURRENT_OUT is read; do not call it AVG. */
		ret = -ENODATA;
		break;
	case POWER_SUPPLY_PROP_TEMP:
		/* Nominal 2.8V pull-up is not a measured/calibrated VBIF28. */
		ret = -ENODATA;
		break;
	case POWER_SUPPLY_PROP_CHARGE_COUNTER:
		if (b->profile.rows < 2) {
			ret = -ENODATA;
			break;
		}
		ret = begonia_battery_read_car(b, &car);
		if (!ret) {
			begonia_bat_model_observe(&b->model, car, b->car_ms,
						   b->r_fg_value, b->charge_full_uah,
						   BEGONIA_BAT_CAR_GAP_MS);
			/* Never expose the provisional diagnostic as a calibrated
			 * charge counter.  Raw CAR and estimate are in battery_diag. */
			ret = -ENODATA;
		}
		break;
	case POWER_SUPPLY_PROP_CAPACITY:
		if (b->profile.rows < 2) {
			ret = -ENODATA;
			break;
		}
		ret = begonia_battery_read_adc(b, &mv);
		if (ret)
			break;
		ret = begonia_battery_read_car(b, &car);
		if (ret)
			break;
		begonia_bat_model_observe(&b->model, car, b->car_ms,
					   b->r_fg_value, b->charge_full_uah,
					   BEGONIA_BAT_CAR_GAP_MS);
		ret = begonia_bat_ocv_permille(&b->profile, mv, &permille);
		if (!ret) {
			b->last_ocv_permille = permille;
			b->last_ocv_ms = b->adc_ms;
			begonia_bat_model_eval(&b->model, b->car_ms, permille,
						b->charge_full_uah, &ocv, &coul,
						&remaining);
		}
		/* No complete calibration => CAPACITY is intentionally unavailable.
		 * The two independent provisional estimates are exported in diag. */
		ret = -ENODATA;
		break;
	case POWER_SUPPLY_PROP_STATUS:
		ret = begonia_battery_read_current(b, &ua);
		if (!ret) {
			begonia_bat_model_set_current(&b->model, ua, b->cur_ms);
			val->intval = begonia_bat_status_from_ua(ua);
		}
		break;
	case POWER_SUPPLY_PROP_TECHNOLOGY:
		val->intval = POWER_SUPPLY_TECHNOLOGY_LION;
		break;
	case POWER_SUPPLY_PROP_CHARGE_FULL_DESIGN:
		if (b->profile.rows < 2 || b->charge_full_uah <= 0) {
			ret = -ENODATA;
			break;
		}
		if (b->charge_full_uah > INT_MAX) {
			ret = -ERANGE;
			break;
		}
		val->intval = (int)b->charge_full_uah;
		break;
	case POWER_SUPPLY_PROP_HEALTH:
		val->intval = POWER_SUPPLY_HEALTH_UNKNOWN;
		break;
	default:
		ret = -ENODATA;
		break;
	}
	if (ret)
		b->last_err = ret;
	mutex_unlock(&b->lock);
	return ret;
}

static enum power_supply_property begonia_battery_props[] = {
	POWER_SUPPLY_PROP_PRESENT,
	POWER_SUPPLY_PROP_TECHNOLOGY,
	POWER_SUPPLY_PROP_STATUS,
	POWER_SUPPLY_PROP_VOLTAGE_NOW,
	POWER_SUPPLY_PROP_CURRENT_NOW,
	POWER_SUPPLY_PROP_CURRENT_AVG,
	POWER_SUPPLY_PROP_TEMP,
	POWER_SUPPLY_PROP_CHARGE_COUNTER,
	POWER_SUPPLY_PROP_CAPACITY,
	POWER_SUPPLY_PROP_CHARGE_FULL_DESIGN,
	POWER_SUPPLY_PROP_HEALTH,
};

static const struct power_supply_desc begonia_battery_desc = {
	.name = "battery",
	.type = POWER_SUPPLY_TYPE_BATTERY,
	.properties = begonia_battery_props,
	.num_properties = ARRAY_SIZE(begonia_battery_props),
	.get_property = begonia_battery_get_property,
};

static int begonia_battery_probe(struct platform_device *pdev)
{
	struct device *dev = &pdev->dev;
	struct device *owner;
	struct regmap *map = NULL;
	struct power_supply_config cfg = {};
	struct begonia_battery *b;
	int ret, mv = 0, ua = 0, temp = 0, anch;
	u32 permille = 0, car = 0;
	bool have_mv = false, have_ocv = false, have_ua = false, have_temp = false, have_car = false;

	bat_stage("BAT01", 0, "gauge device found device=%s", dev_name(dev));
	bat_stage("BAT02", 0, "probe entered");
	b = devm_kzalloc(dev, sizeof(*b), GFP_KERNEL);
	if (!b)
		return -ENOMEM;
	b->dev = dev;
	b->r_fg_value = BEGONIA_BAT_DEFAULT_R_FG;
	b->last_err = 0;
	mutex_init(&b->lock);
	begonia_bat_model_reset(&b->model);
	begonia_battery_init_vbif(b);

	/* BAT03: locate the PMIC/wrap device that owns the regmap. */
	owner = begonia_find_regmap_owner(dev->parent ? dev->parent : dev, &map);
	if (!owner || !map) {
		/* Also try the DT PMIC node's parent chain explicitly. */
		struct device_node *pmic = of_find_compatible_node(NULL, NULL, "mediatek,mt6359-pmic");
		struct device *pdev_pmic = NULL;

		if (pmic) {
			struct platform_device *pp = of_find_device_by_node(pmic);

			if (pp) {
				struct device *owner2;

				pdev_pmic = &pp->dev;
				owner2 = begonia_find_regmap_owner(pdev_pmic, &map);
				if (!owner2)
					owner = NULL;
				else
					owner = owner2;
				put_device(pdev_pmic);
			}
			of_node_put(pmic);
		}
	}
	if (!owner || !map) {
		struct device_node *pmic_dt = of_find_compatible_node(NULL, NULL,
								      "mediatek,mt6359-pmic");

		if (!pmic_dt)
			pmic_dt = of_find_compatible_node(NULL, NULL, "mediatek,mt6359");
		if (!pmic_dt) {
			bat_stage("BAT03", -ENODEV,
				  "no MT6359 PMIC DT node; regmap owner cannot appear");
			return -ENODEV;
		}
		of_node_put(pmic_dt);
		g_defer_retries++;
		if (g_defer_retries <= 3 || !(g_defer_retries & 15))
			bat_stage("BAT03", -EPROBE_DEFER,
				  "regmap owner not ready try=%d (PMIC node present)",
				  g_defer_retries);
		return -EPROBE_DEFER;
	}
	g_defer_retries = 0;
	b->regmap = map;
	bat_stage("BAT03", 0, "pmic owner=%s", dev_name(owner));
	bat_stage("BAT04", 0, "regmap acquired");
	begonia_boot_state_set(BEGONIA_BOOT_SUBSYS_PMIC, BEGONIA_BOOT_READY, 0, "gauge regmap owner %s", dev_name(owner));

	ret = begonia_battery_load_profile(b);
	if (!ret)
		bat_stage("BAT05", 0, "profile loaded");
	else
		bat_stage("BAT05", ret, "profile unavailable");

	ret = begonia_battery_read_adc(b, &mv);
	if (!ret) {
		have_mv = true;
		bat_stage("BAT06", 0, "voltage_mv=%d raw=0x%04x", mv, b->raw_adc0_word);
		ret = begonia_bat_ocv_permille(&b->profile, mv, &permille);
		if (!ret) {
			have_ocv = true;
			b->last_ocv_permille = permille;
			b->last_ocv_ms = b->adc_ms;
		}
	} else {
		bat_stage("BAT06", ret, "initial voltage read failed");
	}
	/* Record the real nominal NTC reading without claiming calibration. */
	ret = begonia_battery_read_temp(b, &temp);
	if (!ret) {
		have_temp = true;
		bat_stage("BAT06T", 0, "temp_tenths_nominal=%d raw=0x%04x calibration=not_calibrated", temp, b->raw_adc3_word);
	} else {
		bat_stage("BAT06T", ret, "temperature read failed");
	}
	ret = begonia_battery_read_adc(b, &mv);
	if (!ret)
		have_mv = true;
	ret = begonia_battery_read_current(b, &ua);
	if (!ret) {
		have_ua = true;
		bat_stage("BAT07", 0, "current_ua=%d raw_signed=%d scale=LIVE_HW_UNVERIFIED", ua, begonia_mt6359_counts(b->raw_cur_word));
	} else {
		bat_stage("BAT07", ret, "current read failed");
	}
	if (b->profile.rows >= 2) {
		ret = begonia_battery_read_car(b, &car);
		if (!ret)
			have_car = true;
	}
	/* Initialize freshness tracking on every probe; only a relaxed-current
	 * reference is eligible. This remains explicitly not calibrated. */
	anch = -ENODATA;
	if (have_mv && have_ocv && have_ua && have_car && b->profile.rows >= 2)
		anch = begonia_bat_model_anchor(&b->model, permille, car, ua,
					      b->car_ms, b->r_fg_value, b->charge_full_uah);
	if (!anch) {
		bat_stage("BAT08", 0, "provisional anchor permille=%u car=%u current_ua=%d calibrated=0", permille, car, ua);
	} else {
		bat_stage("BAT08", anch, "not_anchored calibration=not_calibrated mv_ok=%d ua_ok=%d car_ok=%d temp_ok=%d", have_mv, have_ua, have_car, have_temp);
	}
	cfg.drv_data = b;
	cfg.of_node = dev->of_node;
	b->psy = devm_power_supply_register(dev, &begonia_battery_desc, &cfg);
	if (IS_ERR(b->psy)) {
		ret = PTR_ERR(b->psy);
		bat_stage("BAT09", ret, "power_supply registration failed");
		return ret;
	}
	bat_stage("BAT09", 0, "power_supply registered name=battery");
	mutex_lock(&g_bat_global_lock);
	g_bat = b;
	mutex_unlock(&g_bat_global_lock);
	platform_set_drvdata(pdev, b);
	bat_stage("BAT10", 0, "first property query ready");
	return 0;
}

static int begonia_battery_remove(struct platform_device *pdev)
{
	mutex_lock(&g_bat_global_lock);
	if (g_bat && g_bat->dev == &pdev->dev) {
		mutex_lock(&g_bat->lock);
		mutex_unlock(&g_bat->lock);
		g_bat = NULL;
	}
	mutex_unlock(&g_bat_global_lock);
	if (g_defer_retries)
		g_defer_retries = 0;
	return 0;
}

static const struct of_device_id begonia_battery_of_match[] = {
	{ .compatible = "mediatek,mt6359_gauge" },
	{ .compatible = "mediatek,mt6359-gauge" },
	{ }
};
MODULE_DEVICE_TABLE(of, begonia_battery_of_match);

static struct platform_driver begonia_battery_driver = {
	.driver = {
		.name = "begonia-mt6359-gauge",
		.of_match_table = begonia_battery_of_match,
	},
	.probe = begonia_battery_probe,
	.remove = begonia_battery_remove,
};

static int __init begonia_battery_init(void)
{
	int ret;

	pr_info("BEGONIA-BAT BAT00 driver registered\n");
	g_power_kobj = kobject_create_and_add("begonia_power", kernel_kobj);
	if (g_power_kobj) {
		int src = sysfs_create_file(g_power_kobj, &begonia_bat_probe_attr.attr);

		if (src)
			pr_warn("BEGONIA-BAT BAT01 sysfs_create_file rc=%d\n", src);
		src = sysfs_create_file(g_power_kobj, &begonia_bat_diag_attr.attr);
		if (src)
			pr_warn("BEGONIA-BAT BAT01 battery_diag sysfs_create_file rc=%d\n", src);
	}
	ret = platform_driver_register(&begonia_battery_driver);
	if (ret)
		pr_err("BEGONIA-BAT BAT00 platform_driver_register rc=%d\n", ret);
	return ret;
}
device_initcall(begonia_battery_init);

MODULE_DESCRIPTION("Begonia MT6359 read-only battery gauge monitor");
MODULE_LICENSE("GPL");
