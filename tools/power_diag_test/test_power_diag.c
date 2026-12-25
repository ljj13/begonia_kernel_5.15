/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Host regression tests for the pure power diagnostic headers and wire
 * transactions.  The in-memory regmap and I2C layers are read-only by
 * construction; this program never touches a device.
 */
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include "begonia_power_diag.h"
#include "begonia_mt6360_txn.h"
#include "begonia_mt6360_diag.h"

static int checks, failures;
static int tests_run;

#define CHECK(cond) do { \
	checks++; \
	if (!(cond)) { \
		failures++; \
		printf("  FAIL %s:%d: %s\n", __FILE__, __LINE__, #cond); \
	} \
} while (0)
#define CHECK_INT(actual, expected) do { \
	long long _a = (long long)(actual), _e = (long long)(expected); \
	checks++; \
	if (_a != _e) { \
		failures++; \
		printf("  FAIL %s:%d: %s = %lld, expected %lld\n", \
		       __FILE__, __LINE__, #actual, _a, _e); \
	} \
} while (0)
#define CHECK_STR(actual, expected) do { \
	const char *_a = (actual), *_e = (expected); \
	checks++; \
	if (strcmp(_a, _e)) { \
		failures++; \
		printf("  FAIL %s:%d: %s = %s, expected %s\n", \
		       __FILE__, __LINE__, #actual, _a, _e); \
	} \
} while (0)
#define TEST(name) static void name(void)

/* Mock regmap: a passive register file.  No write callback is exposed. */
struct mock_regmap {
	u32 adc11;
	u32 adc3;
	int adc11_errno;
	int adc3_errno;
	unsigned int reads;
	unsigned int reads_adc11;
	unsigned int reads_adc3;
	u32 last_reg;
};

static int mock_regmap_read(void *ctx, u32 reg, u32 *val)
{
	struct mock_regmap *m = ctx;

	CHECK(m != NULL);
	CHECK(val != NULL);
	m->reads++;
	m->last_reg = reg;
	if (reg == 0x109e) {
		m->reads_adc11++;
		if (m->adc11_errno)
			return m->adc11_errno;
		*val = m->adc11;
		return 0;
	}
	if (reg == 0x108e) {
		m->reads_adc3++;
		if (m->adc3_errno)
			return m->adc3_errno;
		*val = m->adc3;
		return 0;
	}
	return -EINVAL;
}

static unsigned int mock_regmap_writes(const struct mock_regmap *m)
{
	(void)m; /* A read-only struct has no writable state or write method. */
	return 0;
}

TEST(vbif_conversion_and_negative_errors)
{
	s64 uv;
	s32 mv;
	u32 raw;

	CHECK_INT(begonia_vbif_raw_to_uv(2549, 5, 2, &uv), 0);
	CHECK_INT(uv, 2800415);
	CHECK_INT(begonia_vbif_raw_to_mv(2549, 5, 2, &mv), 0);
	CHECK_INT(mv, 2800);
	/* Measured rail is above the fixed 2800 nominal model: +56 mV case. */
	CHECK_INT(begonia_vbif_raw_to_mv(2600, 5, 2, &mv), 0);
	CHECK_INT(mv, 2856);
	CHECK_INT(mv - BEGONIA_VBIF_NOMINAL_MV, 56);
	/* Measured rail is below nominal: -274 mV case. */
	CHECK_INT(begonia_vbif_raw_to_mv(2300, 5, 2, &mv), 0);
	CHECK_INT(mv, 2526);
	CHECK_INT(mv - BEGONIA_VBIF_NOMINAL_MV, -274);
	CHECK_INT(begonia_vbif_raw_to_mv(0, 5, 2, &mv), 0);
	CHECK_INT(mv, 0);
	CHECK_INT(begonia_vbif_mv_plausible(mv), 0);
	CHECK_INT(begonia_vbif_raw_to_mv(4095, 5, 2, &mv), 0);
	CHECK_INT(mv, 4498);
	CHECK_INT(begonia_vbif_mv_plausible(mv), 0);
	CHECK_INT(begonia_vbif_mv_plausible(2499), 0);
	CHECK_INT(begonia_vbif_mv_plausible(2500), 1);
	CHECK_INT(begonia_vbif_mv_plausible(3000), 1);
	CHECK_INT(begonia_vbif_mv_plausible(3001), 0);
	/* Raw mask is 12 bits; ratio and resolution are not silently changed. */
	for (raw = 4096; raw <= 4120; raw++) {
		CHECK_INT(begonia_vbif_raw_to_uv(raw, 5, 2, &uv), -EINVAL);
		CHECK_INT(begonia_vbif_raw_to_mv(raw, 5, 2, &mv), -EINVAL);
	}
	CHECK_INT(begonia_vbif_raw_to_uv(2549, 0, 2, &uv), -EINVAL);
	CHECK_INT(begonia_vbif_raw_to_uv(2549, 5, 0, &uv), -EINVAL);
	CHECK_INT(begonia_vbif_raw_to_uv(2549, 5, 2, NULL), -EINVAL);
	CHECK_INT(begonia_vbif_raw_to_mv(2549, 5, 2, NULL), -EINVAL);
	/* The nominal value is a fixed model, not a conversion result. */
	CHECK_INT(BEGONIA_VBIF_NOMINAL_MV, 2800);
}

TEST(ntc_table_edges_and_interpolation)
{
	int tenths = 0, st;
	u32 ohms = 0;
	u32 prev = 0;
	unsigned int i;

	st = begonia_bat_ntc_res_to_temp_tenths(195652, &tenths);
	CHECK_INT(st, 0); CHECK_INT(tenths, -400);
	st = begonia_bat_ntc_res_to_temp_tenths(195653, &tenths);
	CHECK_INT(st, 0); CHECK_INT(tenths, -400);
	st = begonia_bat_ntc_res_to_temp_tenths(100000000, &tenths);
	CHECK_INT(st, 0); CHECK_INT(tenths, -400);
	st = begonia_bat_ntc_res_to_temp_tenths(3014, &tenths);
	CHECK_INT(st, 0); CHECK_INT(tenths, 600);
	st = begonia_bat_ntc_res_to_temp_tenths(3013, &tenths);
	CHECK_INT(st, 0); CHECK_INT(tenths, 600);
	st = begonia_bat_ntc_res_to_temp_tenths(0, &tenths);
	CHECK_INT(st, 0); CHECK_INT(tenths, 600);
	/* Every table knot and a point on both sides of an interior interval. */
	for (i = 0; i < BEGONIA_BAT_NTC_POINTS; i++) {
		const struct begonia_ntc_point *p = &begonia_bat_ntc_table[i];
		st = begonia_bat_ntc_res_to_temp_tenths(p->r_ohm, &tenths);
		CHECK_INT(st, 0); CHECK_INT(tenths, p->temp_tenths);
		if (i) {
			CHECK(p->r_ohm < prev);
			st = begonia_bat_ntc_res_to_temp_tenths(p->r_ohm + 1, &tenths);
			CHECK_INT(st, 0);
			/* Signed division truncates toward zero; allow one tenth
			 * at either end of this exact table segment. */
			CHECK(tenths >= begonia_bat_ntc_table[i - 1].temp_tenths - 1);
			CHECK(tenths <= p->temp_tenths + 1);
		}
		prev = p->r_ohm;
	}
	st = begonia_bat_ntc_res_to_temp_tenths(195652 - 30, &tenths);
	CHECK_INT(st, 0); CHECK_INT(tenths, -399);
	CHECK_INT(begonia_bat_ntc_res_to_temp_tenths(20000, NULL), -EINVAL);
	CHECK_INT(begonia_bat_ntc_res_to_temp_tenths(20000, &tenths), 0);
	CHECK_INT(tenths, 74);
	st = begonia_bat_temp_measured_tenths(500, 2856, 24000, &ohms, &tenths);
	/* The existing BAT_TEMP helper scales raw by (5/2)*1800 mV/4096. */
	CHECK_INT(st, 0); CHECK_INT(ohms, 5711); CHECK_INT(tenths, 406);
	st = begonia_bat_temp_measured_tenths(300, 2856, 24000, &ohms, &tenths);
	CHECK_INT(st, 0); CHECK_INT(ohms, 3124); CHECK_INT(tenths, 589);
	st = begonia_bat_temp_measured_tenths(700, 2856, 24000, &ohms, &tenths);
	CHECK_INT(st, 0); CHECK_INT(ohms, 8843); CHECK_INT(tenths, 284);
	st = begonia_bat_temp_measured_tenths(500, 2800, 24000, &ohms, &tenths);
	CHECK_INT(st, 0); CHECK_INT(ohms, 5853); CHECK_INT(tenths, 399);
	/* A measured sub-zero temperature uses the measured VBIF28 rail. */
	st = begonia_bat_temp_measured_tenths(1457, 2856, 24000, &ohms, &tenths);
	CHECK_INT(st, 0); CHECK_INT(ohms, 30573); CHECK_INT(tenths, -25);
	st = begonia_bat_temp_measured_tenths(1500, 2856, 24000, &ohms, &tenths);
	CHECK_INT(st, 0); CHECK_INT(ohms, 32694); CHECK_INT(tenths, -41);
	/* Raw 1291 on the high rail remains a valid warm-room reading. */
	st = begonia_bat_temp_measured_tenths(1291, 2856, 24000, &ohms, &tenths);
	CHECK_INT(st, 0); CHECK_INT(ohms, 23666); CHECK_INT(tenths, 34);
	/* Raw 2599 really is cold enough to clamp at the high-R table end. */
	st = begonia_bat_temp_measured_tenths(2599, 2856, 24000, &ohms, &tenths);
	CHECK_INT(st, 0); CHECK_INT(ohms, 68520000); CHECK_INT(tenths, -400);
	/* Divider at/above rail, zero code, bad raw, and implausible rail fail. */
	CHECK_INT(begonia_bat_temp_measured_tenths(2600, 2856, 24000, &ohms, &tenths), -ERANGE);
	CHECK_INT(begonia_bat_temp_measured_tenths(4095, 2856, 24000, &ohms, &tenths), -ERANGE);
	CHECK_INT(begonia_bat_temp_measured_tenths(0, 2856, 24000, &ohms, &tenths), -ERANGE);
	CHECK_INT(begonia_bat_temp_measured_tenths(4096, 2856, 24000, &ohms, &tenths), -EINVAL);
	CHECK_INT(begonia_bat_temp_measured_tenths(500, 2499, 24000, &ohms, &tenths), -ERANGE);
	CHECK_INT(begonia_bat_temp_measured_tenths(500, 3001, 24000, &ohms, &tenths), -ERANGE);
	CHECK_INT(begonia_bat_temp_measured_tenths(500, 2856, 0, &ohms, &tenths), -ERANGE);
	CHECK_INT(begonia_bat_temp_measured_tenths(500, 2856, 24000, NULL, &tenths), 0);
	CHECK_INT(begonia_bat_temp_measured_tenths(500, 2856, 24000, &ohms, NULL), -EINVAL);
	CHECK_INT(begonia_ntc_measured_resistance(2500, 2500, 24000, &ohms), -ERANGE);
	CHECK_INT(begonia_ntc_measured_resistance(2501, 2500, 24000, &ohms), -ERANGE);
	CHECK_INT(begonia_ntc_measured_resistance(1000, 2500, 24000, &ohms), 0);
	CHECK_INT(ohms, 16000);
}

TEST(sample_age_validity_and_regmap_io)
{
	struct begonia_vbif_sample s;
	struct mock_regmap m;
	struct begonia_power_io io = { .ctx = &m, .read = mock_regmap_read };
	s64 age = 0;
	int i;

	memset(&m, 0, sizeof(m));
	m.adc11 = 2549 | BEGONIA_PWR_ADC_RDY_BIT;
	begonia_vbif_sample_reset(&s, 0, 0);
	CHECK_INT(s.ratio_num, 5); CHECK_INT(s.ratio_den, 2);
	CHECK_INT(s.measured_rc, -ENODATA);
	CHECK_STR(begonia_sample_state_name(BEGONIA_SAMPLE_ABSENT), "ABSENT");
	CHECK_STR(begonia_sample_state_name(BEGONIA_SAMPLE_VALID), "VALID");
	CHECK_STR(begonia_sample_state_name(BEGONIA_SAMPLE_STALE), "STALE");
	CHECK_STR(begonia_sample_state_name(BEGONIA_SAMPLE_INVALID), "INVALID");
	CHECK_INT(begonia_sample_state(1000, 0, true, 30000), BEGONIA_SAMPLE_ABSENT);
	CHECK_INT(begonia_sample_state(1000, 1001, true, 30000), BEGONIA_SAMPLE_INVALID);
	CHECK_INT(begonia_sample_state(1000, 1000, false, 30000), BEGONIA_SAMPLE_INVALID);
	CHECK_INT(begonia_sample_state(1000, 1000, true, 0), BEGONIA_SAMPLE_INVALID);
	CHECK_INT(begonia_sample_state(30999, 1000, true, 30000), BEGONIA_SAMPLE_VALID);
	CHECK_INT(begonia_sample_state(31000, 1000, true, 30000), BEGONIA_SAMPLE_VALID);
	CHECK_INT(begonia_sample_state(31001, 1000, true, 30000), BEGONIA_SAMPLE_STALE);
	CHECK_INT(begonia_sample_age_ms(31001, 1000, &age), 0); CHECK_INT(age, 30001);
	CHECK_INT(begonia_sample_age_ms(1000, 1001, &age), -EINVAL); CHECK_INT(age, -1);
	CHECK_INT(begonia_sample_age_ms(31001, 0, &age), -ENODATA); CHECK_INT(age, -1);
	CHECK_INT(begonia_sample_age_ms(31001, 1000, NULL), -EINVAL);
	CHECK_INT(begonia_vbif_sample_update(NULL, &io, 1000), -EINVAL);
	CHECK_INT(begonia_vbif_sample_update(&s, NULL, 1000), -EINVAL);
	CHECK_INT(begonia_vbif_sample_update(&s, &io, -1), -EINVAL);

	/* ABSENT -> VALID; already noticed raw stays distinct from measured. */
	CHECK_INT(begonia_vbif_sample_update(&s, &io, 1000), 0);
	CHECK_INT(s.word, 0x89f5); CHECK_INT(s.measured_mv, 2800);
	CHECK_INT(s.measured_valid, true); CHECK_INT(s.measured_rc, 0);
	CHECK_INT(begonia_sample_state(1000, s.ms, s.measured_valid, 30000), BEGONIA_SAMPLE_VALID);
	CHECK_INT(begonia_sample_age_ms(1000, s.ms, &age), 0); CHECK_INT(age, 0);
	CHECK_INT(m.reads, 1); CHECK_INT(m.reads_adc11, 1); CHECK_INT(m.last_reg, 0x109e);
	CHECK_INT(mock_regmap_writes(&m), 0);

	/* Positive and negative calibration residuals both pass live plausibility. */
	m.adc11 = 2600 | BEGONIA_PWR_ADC_RDY_BIT;
	CHECK_INT(begonia_vbif_sample_update(&s, &io, 31001), 0);
	CHECK_INT(s.word, 0x8a28); CHECK_INT(s.measured_mv, 2856);
	CHECK_INT(s.measured_valid, true); CHECK_INT(m.reads_adc11, 2);
	CHECK_INT(begonia_sample_state(31001, s.ms, s.measured_valid, 30000), BEGONIA_SAMPLE_VALID);
	CHECK_INT(begonia_sample_age_ms(61001, s.ms, &age), 0); CHECK_INT(age, 30000);
	CHECK_INT(begonia_sample_state(61001, s.ms, s.measured_valid, 30000), BEGONIA_SAMPLE_VALID);
	CHECK_INT(begonia_sample_state(61002, s.ms, s.measured_valid, 30000), BEGONIA_SAMPLE_STALE);
	CHECK_INT(begonia_sample_age_ms(61002, s.ms, &age), 0); CHECK_INT(age, 30001);
	/* Reading again refreshes age without changing value. */
	CHECK_INT(begonia_vbif_sample_update(&s, &io, 40000), 0);
	CHECK_INT(s.measured_mv, 2856);
	CHECK_INT(begonia_sample_state(40000, s.ms, s.measured_valid, 30000), BEGONIA_SAMPLE_VALID);
	m.adc11 = 2300 | BEGONIA_PWR_ADC_RDY_BIT;
	CHECK_INT(begonia_vbif_sample_update(&s, &io, 41000), 0);
	CHECK_INT(s.measured_mv, 2526); CHECK_INT(s.measured_valid, true);

	/* RDY clear: raw bits preserved, measured explicitly unavailable -EAGAIN. */
	m.adc11 = 2549;
	CHECK_INT(begonia_vbif_sample_update(&s, &io, 42000), 0);
	CHECK_INT(s.word, 2549); CHECK_INT(s.ms, 42000); CHECK_INT(s.read_err, 0);
	CHECK_INT(s.measured_valid, false); CHECK_INT(s.measured_rc, -EAGAIN);
	CHECK_INT(begonia_sample_state(42000, s.ms, s.measured_valid, 30000), BEGONIA_SAMPLE_INVALID);
	/* Successful read but implausible result is -ERANGE, not a measured rail. */
	m.adc11 = 2800 | BEGONIA_PWR_ADC_RDY_BIT;
	CHECK_INT(begonia_vbif_sample_update(&s, &io, 43000), 0);
	CHECK_INT(s.word, 0x8af0); CHECK_INT(s.measured_rc, -ERANGE);
	CHECK_INT(s.measured_valid, false);
	CHECK_INT(begonia_sample_state(43000, s.ms, s.measured_valid, 30000), BEGONIA_SAMPLE_INVALID);
	m.adc11 = 2600 | BEGONIA_PWR_ADC_RDY_BIT;
	CHECK_INT(begonia_vbif_sample_update(&s, &io, 44000), 0);
	CHECK_INT(s.measured_valid, true);

	/* I/O error invalidates value even while the old timestamp is young. */
	m.adc11_errno = -EIO;
	CHECK_INT(begonia_vbif_sample_update(&s, &io, 45000), -EIO);
	CHECK_INT(s.ms, 44000); CHECK_INT(s.read_err, -EIO); CHECK_INT(s.measured_rc, -EIO);
	CHECK_INT(s.measured_valid, false);
	CHECK_INT(begonia_sample_state(45000, s.ms, s.measured_valid, 30000), BEGONIA_SAMPLE_INVALID);

	/* Error clears on a real ready sample, including timer jump past old age. */
	m.adc11_errno = 0; m.adc11 = 2300 | BEGONIA_PWR_ADC_RDY_BIT;
	CHECK_INT(begonia_vbif_sample_update(&s, &io, 100000), 0);
	CHECK_INT(s.read_err, 0); CHECK_INT(s.measured_valid, true);
	CHECK_INT(s.measured_mv, 2526); CHECK_INT(s.ms, 100000);
	CHECK_INT(begonia_sample_state(100000, s.ms, s.measured_valid, 30000), BEGONIA_SAMPLE_VALID);
	/* Mock rejects reads of anything other than the two ADC result regs. */
	for (i = 0; i < 3; i++) {
		u32 val = 0;
		CHECK_INT(mock_regmap_read(&m, i ? 0x2000 : 0x1000, &val), -EINVAL);
	}
	m.adc3 = 500 | 0x8000;
	{
		u32 vap = 0;
		/* Direct read through the same mock, showing passive ADC3 access. */
		CHECK_INT(io.read(io.ctx, 0x108e, &vap), 0);
		CHECK_INT(vap, 0x81f4);
		CHECK_INT(vap & 0x0fff, 500); CHECK_INT(!!(vap & 0x8000), 1);
	}
	CHECK_INT(m.reads_adc3, 1); CHECK_INT(mock_regmap_writes(&m), 0);
}

/* Mock I2C adapter register file: only four audit allow-listed PMU status
 * registers at wire bytes 0x00/0x27/0x4A/0xE7 can be read from slave 0x34.
 * Logical 0x03xx names include the in-tree MFD PMU bank prefix. There is no
 * write API; a non-read flag or malformed transfer is counted as forbidden. */
struct mock_i2c {
	u8 chip_id;
	u8 vbus;
	u8 usb_status1;
	u8 chg_stat;
	int fail_reg;		/* negative: no injected failure */
	int fail_errno;
	unsigned int reads;
	unsigned int reads_chip_id;
	unsigned int writes;
};

static int mock_i2c_xfer(void *ctx, struct begonia_mt6360_wire_msg *msgs, int count)
{
	struct mock_i2c *m = ctx;
	unsigned int reg;
	u8 *out;

	CHECK(ctx != NULL);
	if (count != 2 || !msgs)
		return -BEGONIA_MT6360_TXN_EIO;
	/* A real PMU read is a one-byte command phase then read-phase data.
	 * Count anything else as a forbidden write attempt, never replay it. */
	if (msgs[0].flags != 0 || msgs[1].flags != BEGONIA_MT6360_TXN_READ)
		goto forbidden_write;
	if (msgs[0].addr != 0x34 || msgs[1].addr != 0x34)
		return -BEGONIA_MT6360_TXN_EIO;
	if (msgs[0].len != 1 || !msgs[0].buf || msgs[1].len != 1 || !msgs[1].buf)
		return -BEGONIA_MT6360_TXN_EIO;
	/* PMU bank is in the slave address; command phase is one register byte. */
	reg = msgs[0].buf[0];
	if ((int)reg == m->fail_reg)
		return m->fail_errno ? m->fail_errno : -BEGONIA_MT6360_TXN_EIO;
	out = msgs[1].buf;
	m->reads++;
	switch (reg) {
	case 0x00:
		m->reads_chip_id++;
		*out = m->chip_id;
		return count;
	case 0xe7:
		*out = m->vbus;
		return count;
	case 0x27:
		*out = m->usb_status1;
		return count;
	case 0x4a:
		*out = m->chg_stat;
		return count;
	default:
		return -BEGONIA_MT6360_TXN_EIO;
	}
forbidden_write:
	m->writes++;
	return -EBUSY;
}

/* A virtual adapter record.  nr is deliberately present but is not passed to
 * the production identity predicate: it can change across boots and drivers. */
struct mock_adapter {
	int nr;
	const char *of_path;
	unsigned long long reg;
	unsigned int controller_phandle;
};

static int mock_adapter_list_match(const struct mock_adapter *a, size_t n,
				   const char *of_path, unsigned long long reg,
				   unsigned int phandle)
{
	size_t i;

	for (i = 0; i < n; i++)
		if (!strcmp(a[i].of_path, of_path) && a[i].reg == reg &&
		    a[i].controller_phandle == phandle)
			return begonia_mt6360_adapter_dt_identity(a[i].of_path,
								 a[i].reg,
								 a[i].controller_phandle);
	return 0;
}

TEST(mt6360_identity_and_vbus_readonly_mock)
{
	struct mock_i2c m;
	u8 raw = 0xa5;
	unsigned int i;
	static const u8 mismatches[] = { 0x00, 0x10, 0x40, 0x60, 0xf0, 0xff };

	memset(&m, 0, sizeof(m));
	m.chip_id = 0x50;
	m.vbus = 0x10;
	m.usb_status1 = 0x50;
	m.chg_stat = 0xa0;
	m.fail_reg = -1;

	/* The transaction layer rejects a wrong slave or non-whitelisted reg
	 * before the mock sees anything. */
	CHECK_INT(begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x35, 0x0300, &raw), -EINVAL);
	for (i = 0; i < 0x400; i++) {
		if (i == 0x0300 || i == 0x0327 || i == 0x034a || i == 0x03e7)
			continue;
		CHECK_INT(begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, i, &raw), -EINVAL);
	}
	CHECK_INT(begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, 0x0300, NULL), -EINVAL);
	CHECK_INT(begonia_mt6360_read_reg_txn(&m, NULL, 0x34, 0x0300, &raw), -EINVAL);
	CHECK_INT(raw, 0xa5);
	CHECK_INT(m.reads, 0); CHECK_INT(m.writes, 0);

	/* Logical PMU bank 0x03, wire command 0x00 (DEV_INFO): high nibble 0x5 identifies MT6360. */
	raw = 0;
	CHECK_INT(begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, 0x0300, &raw), 0);
	CHECK_INT(raw, 0x50);
	CHECK_INT(raw & BEGONIA_MT6360_CHIP_VEN_MASK, 0x50);
	CHECK_INT(begonia_mt6360_check_chip(raw), 0);
	CHECK_STR(begonia_mt6360_identity_status(0, raw), "IDENTIFIED");
	CHECK_INT(begonia_mt6360_identity_errno(0, raw), 0);
	CHECK_INT(begonia_mt6360_chip_revision(raw), 0);
	CHECK_INT(m.reads_chip_id, 1); CHECK_INT(m.writes, 0);
	/* Revision nibble is independent of the vendor nibble. */
	m.chip_id = 0x5f;
	CHECK_INT(begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, 0x0300, &raw), 0);
	CHECK_STR(begonia_mt6360_identity_status(0, raw), "IDENTIFIED");
	CHECK_INT(begonia_mt6360_chip_revision(raw), 0x0f);
	CHECK_INT(m.reads_chip_id, 2);
	m.chip_id = 0x50;

	/* A responding but different chip is UNKNOWN (ENODEV), with its raw
	 * byte retained for diagnosis.  Do not relabel it as an MT6360. */
	for (i = 0; i < sizeof(mismatches); i++) {
		m.chip_id = mismatches[i];
		raw = 0xa5;
		CHECK_INT(begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, 0x0300, &raw), 0);
		CHECK_INT(raw, mismatches[i]);
		CHECK_INT(begonia_mt6360_check_chip(raw), -ENODEV);
		CHECK_STR(begonia_mt6360_identity_status(0, raw), "UNKNOWN");
		CHECK_INT(begonia_mt6360_identity_errno(0, raw), -ENODEV);
	}
	CHECK_INT(m.reads_chip_id, 2 + sizeof(mismatches));
	m.chip_id = 0x50;

	/* No response: UNKNOWN, propagate the bus errno and do not consume a
	 * sentinel byte as if it were a valid chip ID. */
	m.fail_reg = 0x00;
	m.fail_errno = -EIO;
	raw = 0xa5;
	{
		int ret = begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, 0x0300, &raw);
		CHECK_INT(ret, -EIO);
		CHECK_INT(raw, 0xa5);
		CHECK_STR(begonia_mt6360_identity_status(ret, raw), "UNKNOWN");
		CHECK_INT(begonia_mt6360_identity_errno(ret, raw), -EIO);
	}
	m.fail_errno = -ETIMEDOUT;
	{
		int ret = begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, 0x0300, &raw);
		CHECK_INT(ret, -ETIMEDOUT);
		CHECK_STR(begonia_mt6360_identity_status(ret, raw), "UNKNOWN");
		CHECK_INT(begonia_mt6360_identity_errno(ret, raw), -ETIMEDOUT);
	}
	m.fail_reg = -1;
	m.fail_errno = 0;
	CHECK_INT(m.reads_chip_id, 2 + sizeof(mismatches));
	CHECK_INT(m.writes, 0);

	/* VBUS is read from PMU bank 0x03, FOD_STAT wire command 0xE7, only bit 4.
	 * Exhaustively verify the decoder does not let neighbouring status
	 * bits turn charger-online into a guess. */
	for (i = 0; i < 256; i++) {
		u8 fod = (u8)i;
		CHECK_INT(begonia_mt6360_vbus_present(fod), !!(fod & 0x10));
	}
	m.vbus = 0x10;
	raw = 0;
	CHECK_INT(begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, 0x03e7, &raw), 0);
	CHECK_INT(raw, 0x10); CHECK_INT(begonia_mt6360_vbus_present(raw), 1);
	CHECK_INT(m.writes, 0);
	m.vbus = 0xef; /* all other bits set, bit 4 clear */
	CHECK_INT(begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, 0x03e7, &raw), 0);
	CHECK_INT(raw, 0xef); CHECK_INT(begonia_mt6360_vbus_present(raw), 0);
	m.vbus = 0xff;
	CHECK_INT(begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, 0x03e7, &raw), 0);
	CHECK_INT(raw, 0xff); CHECK_INT(begonia_mt6360_vbus_present(raw), 1);
	m.vbus = 0x00;
	CHECK_INT(begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, 0x03e7, &raw), 0);
	CHECK_INT(raw, 0x00); CHECK_INT(begonia_mt6360_vbus_present(raw), 0);
	CHECK_INT(m.writes, 0);

	/* Failed VBUS read must be reported UNAVAILABLE with errno, not zero. */
	m.fail_reg = 0xe7;
	m.fail_errno = -EIO;
	raw = 0x77;
	CHECK_INT(begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, 0x03e7, &raw), -EIO);
	CHECK_INT(raw, 0x77);
	m.fail_reg = -1;
	m.fail_errno = 0;

	/* Other allow-listed status decoders use their documented masks. */
	CHECK_INT(begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, 0x0327, &raw), 0);
	CHECK_INT(raw, 0x50); CHECK_INT(begonia_mt6360_usb_status(raw), 5);
	CHECK_STR(begonia_mt6360_usb_type_str(5), "CDP");
	CHECK_INT(begonia_mt6360_read_reg_txn(&m, mock_i2c_xfer, 0x34, 0x034a, &raw), 0);
	CHECK_INT(raw, 0xa0); CHECK_INT(begonia_mt6360_charge_state(raw), 2);
	CHECK_STR(begonia_mt6360_charge_state_str(2), "full");
	CHECK_INT(begonia_mt6360_vbat_lvl(raw), 1);
	CHECK_INT(m.reads, 14); /* 2 valid ids + 6 mismatch ids + 4 VBUS + 2 others */
	CHECK_INT(m.reads_chip_id, 2 + sizeof(mismatches));
	CHECK_INT(m.writes, 0);
}

TEST(mt6360_adapter_identity_is_of_not_bus_number)
{
	static const struct mock_adapter adapters[] = {
		/* nr is intentionally not the real probe bus: still identifiable. */
		{ 7, "/i2c5@11016000", 0x11016000ULL, 0x109 },
		/* Dynamic nr 5 alone does not make another controller I2C5. */
		{ 5, "/i2c6@11016000", 0x11016000ULL, 0x109 },
		/* Correct node spelling with a wrong/truncated physical address. */
		{ 5, "/i2c5@11016000", 0x00000000ULL, 0x109 },
		{ 5, "/i2c5@11016000", 0x11017000ULL, 0x109 },
		/* Unresolved DT phandle is not usable identity. */
		{ 5, "/i2c5@11016000", 0x11016000ULL, 0 },
	};
	size_t i;

	/* Controller own node: name + unit address + physical reg + phandle. */
	CHECK_INT(begonia_mt6360_adapter_dt_identity("/i2c5@11016000", 0x11016000ULL, 0x109), 1);
	CHECK_INT(begonia_mt6360_adapter_dt_identity("/soc/i2c5@11016000", 0x11016000ULL, 0x1), 1);
	CHECK_INT(begonia_mt6360_adapter_dt_identity("i2c@11016000", 0x11016000ULL, 0x109), 1);
	CHECK_INT(begonia_mt6360_adapter_dt_identity("i2c5", 0x11016000ULL, 0x109), 1);
	CHECK_INT(begonia_mt6360_adapter_dt_identity(NULL, 0x11016000ULL, 0x109), 0);
	CHECK_INT(begonia_mt6360_adapter_dt_identity("", 0x11016000ULL, 0x109), 0);
	CHECK_INT(begonia_mt6360_adapter_dt_identity("/i2c5evil", 0x11016000ULL, 0x109), 0);
	CHECK_INT(begonia_mt6360_adapter_dt_identity("/i2c5@11016000evil", 0x11016000ULL, 0x109), 0);
	CHECK_INT(begonia_mt6360_adapter_dt_identity("/i2c5@11017000", 0x11016000ULL, 0x109), 0);
	CHECK_INT(begonia_mt6360_adapter_dt_identity("/i2c5@11016000", 0, 0x109), 0);
	CHECK_INT(begonia_mt6360_adapter_dt_identity("/i2c5@11016000", 0x11016000ULL, 0), 0);
	CHECK_INT(begonia_mt6360_adapter_dt_identity("/i2c6@11016000", 0x11016000ULL, 0x109), 0);

	/* Same predicate used by the mock enumeration as the real driver. */
	CHECK_INT(mock_adapter_list_match(adapters, 1, adapters[0].of_path,
					 adapters[0].reg, adapters[0].controller_phandle), 1);
	for (i = 1; i < sizeof(adapters) / sizeof(adapters[0]); i++) {
		CHECK_INT(mock_adapter_list_match(adapters, sizeof(adapters) / sizeof(adapters[0]),
						 adapters[i].of_path, adapters[i].reg,
						 adapters[i].controller_phandle), 0);
	}
}

int main(void)
{
	static const struct {
		const char *name;
		void (*run)(void);
	} suite[] = {
		{ "VBIF conversion: positive/negative rail samples and invalid inputs", vbif_conversion_and_negative_errors },
		{ "NTC: vendor table knots, interpolation, clamping and divider rejection", ntc_table_edges_and_interpolation },
		{ "samples: age/freshness/validity transitions with read-only regmap mock", sample_age_validity_and_regmap_io },
		{ "MT6360: OF adapter identity, chip ID mismatch/failure and VBUS mask", mt6360_identity_and_vbus_readonly_mock },
		{ "MT6360: DT identity ignores dynamic bus number and rejects weak matches", mt6360_adapter_identity_is_of_not_bus_number },
	};
	unsigned int i;

	for (i = 0; i < sizeof(suite) / sizeof(suite[0]); i++) {
		int before = failures;

		tests_run++;
		suite[i].run();
		printf("POWERTEST_%s %s\n", failures == before ? "PASS" : "FAIL",
		       suite[i].name);
	}
	printf("POWERTEST checks=%d assertions=%d failed=%d\n", tests_run, checks, failures);
	printf("%s\n", failures ? "POWERTEST_FAIL" : "POWERTEST_PASS");
	return failures ? 1 : 0;
}
