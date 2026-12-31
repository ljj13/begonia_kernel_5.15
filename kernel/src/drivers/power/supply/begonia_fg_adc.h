/* SPDX-License-Identifier: GPL-2.0-only */
/* MT6359 request strobes/ratios: mt6359-auxadc.c, 91d9e26ce3f7.
 * No shared ADC reset. If RDY was high, require an observed low phase.
 * Missing a short pulse is a lost sample, not permission to reuse old data.
 */
#ifndef BEGONIA_FG_ADC_H
#define BEGONIA_FG_ADC_H
struct bfg_adc {
	struct regmap *map;
	bool uncertain;
};

static int bfg_convert(struct bfg_adc *adc, unsigned int ch, int *mv)
{
	struct regmap *map = adc->map;
	unsigned int reg = 0x1088 + 2 * ch, before, val;
	int ret;

	/* A late completion from a prior timeout could be mistaken for
	 * this request. There is no verified per-channel cancel command.
	 * Do not issue another strobe until external quiescence/reprobe.
	 */
	if (adc->uncertain)
		return -EIO;
	if (ch != 0 && ch != 3 && ch != 11)
		return -EINVAL;
	ret = regmap_read(map, reg, &before);
	if (ret)
		return ret;
	adc->uncertain = true;
	ret = regmap_write(map, 0x1108, BIT(ch));
	if (ret)
		return ret;
	if (before & BIT(15)) {
		ret = regmap_read_poll_timeout(map, reg, val, !(val & BIT(15)), 5, 2000);
		if (ret)
			return ret;
	}
	if (ch)
		usleep_range(80, 120);
	else
		usleep_range(1280, 1500);
	ret = regmap_read_poll_timeout(map, reg, val, val & BIT(15), 100, 32000);
	if (ret)
		return ret;
	adc->uncertain = false;
	if (!ch)
		return begonia_bat_adc_raw_to_mv(val & 0x7fff, mv);
	return begonia_bat_temp_adc_raw_to_mv(val & 0xfff, mv);
}

/* Bracket the thermistor with fresh rail measurements. The optional
 * drift budget is a lab acceptance criterion in mV, not a PMIC limit.
 */
struct bfg_ntc_sample {
	int first_mv, ntc_mv, last_mv, ohms, tenths;
};

static int bfg_ntc_sample(struct bfg_adc *adc, unsigned int budget,
			  struct bfg_ntc_sample *out)
{
	int first, last, ntc, rail, ret, temp;
	u64 ohms;

	ret = bfg_convert(adc, 11, &first);
	if (!ret)
		ret = bfg_convert(adc, 3, &ntc);
	if (!ret)
		ret = bfg_convert(adc, 11, &last);
	if (ret)
		return ret;
	if (first < 2500 || last < 2500 || first > 3100 || last > 3100 ||
	    ntc <= 0 || ntc >= first || ntc >= last)
		return -ERANGE;
	if ((unsigned int)(first > last ? first - last : last - first) > budget)
		return -EAGAIN;
	rail = (first + last) / 2;
	ohms = div_u64((u64)ntc * BEGONIA_BAT_TEMP_PULLUP_OHM, rail - ntc);
	if (ohms < 3014 || ohms > 195652)
		return -ERANGE;
	ret = begonia_bat_ntc_res_to_temp_tenths(ohms, &temp);
	if (ret)
		return ret;
	*out = (struct bfg_ntc_sample) {
		.first_mv = first, .ntc_mv = ntc, .last_mv = last,
		.ohms = ohms, .tenths = temp,
	};
	return 0;
}

static int bfg_temperature(struct bfg_adc *adc, unsigned int budget, int *out)
{
	struct bfg_ntc_sample sample;
	int ret = bfg_ntc_sample(adc, budget, &sample);

	if (!ret)
		*out = sample.tenths;
	return ret;
}
#endif
