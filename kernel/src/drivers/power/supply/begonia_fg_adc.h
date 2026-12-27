/* SPDX-License-Identifier: GPL-2.0-only */
/* MT6359 request strobes/ratios: mt6359-auxadc.c, 91d9e26ce3f7.
 * No shared ADC reset. If RDY was high, require an observed low phase.
 * Missing a short pulse is a lost sample, not permission to reuse old data.
 */
#ifndef BEGONIA_FG_ADC_H
#define BEGONIA_FG_ADC_H
static int bfg_convert(struct regmap *map, unsigned int ch, int *mv)
{
	unsigned int reg = 0x1088 + 2 * ch, before, val;
	int ret;

	ret = regmap_read(map, reg, &before);
	if (ret)
		return ret;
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
	if (!ch)
		return begonia_bat_adc_raw_to_mv(val & 0x7fff, mv);
	return begonia_bat_temp_adc_raw_to_mv(val & 0xfff, mv);
}

static int bfg_adc_read(struct regmap *map, int *vbat, int *rail, int *ntc)
{
	int v, r, t, ret;

	ret = bfg_convert(map, 0, &v);
	if (!ret)
		ret = bfg_convert(map, 11, &r);
	if (!ret)
		ret = bfg_convert(map, 3, &t);
	if (ret)
		return ret;
	*vbat = v;
	*rail = r;
	*ntc = t;
	return 0;
}
#endif
