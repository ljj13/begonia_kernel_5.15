/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef _BEGONIA_ADC_PAIR_H
#define _BEGONIA_ADC_PAIR_H
#include "begonia_power_diag.h"

/* Logical MT635x DT selectors, NOT the physical request bits. */
#define BEGONIA_ADC_VBIF_ID 14
#define BEGONIA_ADC_TEMP_ID 3
/* Policy bound for a sequential pair, not a conversion-time guarantee. */
#define BEGONIA_ADC_PAIR_MAX_MS 100

struct begonia_adc_pair {
	int vbif_raw, temp_raw;
	s32 vbif_mv;
	u32 ohm;
	int tenths;
	s64 span_ms;
};

struct begonia_adc_reader {
	void *ctx;
	int (*raw)(void *ctx, int selector, int *val);
	s64 (*clock_ms)(void *ctx);
};

/* Never publish a previous value, partial result or nominal 2800 mV. */
static inline int begonia_adc_read_pair(const struct begonia_adc_reader *io,
					struct begonia_adc_pair *out)
{
	struct begonia_adc_pair p = { .vbif_raw = -1, .temp_raw = -1 };
	s64 start, end;
	int ret;

	if (!out)
		return -EINVAL;
	*out = (struct begonia_adc_pair){};
	if (!io || !io->raw || !io->clock_ms)
		return -EINVAL;
	start = io->clock_ms(io->ctx);
	ret = io->raw(io->ctx, BEGONIA_ADC_VBIF_ID, &p.vbif_raw);
	if (ret)
		return ret;
	if (p.vbif_raw < 0 || p.vbif_raw > 4095)
		return -ERANGE;
	ret = begonia_vbif_raw_to_mv(p.vbif_raw, 5, 2, &p.vbif_mv);
	if (ret || !begonia_vbif_mv_plausible(p.vbif_mv))
		return -ERANGE;
	ret = io->raw(io->ctx, BEGONIA_ADC_TEMP_ID, &p.temp_raw);
	if (ret)
		return ret;
	end = io->clock_ms(io->ctx);
	if (start < 0 || end < start || end - start > BEGONIA_ADC_PAIR_MAX_MS)
		return -ETIMEDOUT;
	p.span_ms = end - start;
	if (p.temp_raw < 0 || p.temp_raw > 4095)
		return -ERANGE;
	ret = begonia_ntc_diag_tenths(p.temp_raw, p.vbif_mv, &p.ohm, &p.tenths);
	if (ret)
		return ret;
	*out = p;
	return 0;
}
#endif
