// SPDX-License-Identifier: GPL-2.0
//
// mt6785-afe-gpio.c  --  Mediatek 8192 afe gpio ctrl
//
// Copyright (c) 2020 MediaTek Inc.
// Author: Shane Chien <shane.chien@mediatek.com>
//

#include <linux/pinctrl/consumer.h>

#include "mt6785-afe-common.h"
#include "mt6785-afe-gpio.h"

static struct pinctrl *aud_pinctrl;
static struct device *aud_owner;
static unsigned long aud_active;

enum mt6785_afe_gpio {
	MT6785_AFE_GPIO_DAT_MISO_OFF,
	MT6785_AFE_GPIO_DAT_MISO_ON,
	MT6785_AFE_GPIO_DAT_MOSI_OFF,
	MT6785_AFE_GPIO_DAT_MOSI_ON,
	MT6785_AFE_GPIO_DAT_MISO_CH34_OFF,
	MT6785_AFE_GPIO_DAT_MISO_CH34_ON,
	MT6785_AFE_GPIO_DAT_MOSI_CH34_OFF,
	MT6785_AFE_GPIO_DAT_MOSI_CH34_ON,
	MT6785_AFE_GPIO_I2S0_OFF,
	MT6785_AFE_GPIO_I2S0_ON,
	MT6785_AFE_GPIO_I2S1_OFF,
	MT6785_AFE_GPIO_I2S1_ON,
	MT6785_AFE_GPIO_I2S2_OFF,
	MT6785_AFE_GPIO_I2S2_ON,
	MT6785_AFE_GPIO_I2S3_OFF,
	MT6785_AFE_GPIO_I2S3_ON,
	MT6785_AFE_GPIO_I2S5_OFF,
	MT6785_AFE_GPIO_I2S5_ON,
	MT6785_AFE_GPIO_VOW_DAT_OFF,
	MT6785_AFE_GPIO_VOW_DAT_ON,
	MT6785_AFE_GPIO_VOW_CLK_OFF,
	MT6785_AFE_GPIO_VOW_CLK_ON,
	MT6785_AFE_GPIO_CLK_MOSI_OFF,
	MT6785_AFE_GPIO_CLK_MOSI_ON,
	MT6785_AFE_GPIO_TDM_OFF,
	MT6785_AFE_GPIO_TDM_ON,
	MT6785_AFE_GPIO_GPIO_NUM
};

struct audio_gpio_attr {
	const char *name;
	bool gpio_prepare;
	struct pinctrl_state *gpioctrl;
	bool optional;
};

static struct audio_gpio_attr aud_gpios[MT6785_AFE_GPIO_GPIO_NUM] = {
	[MT6785_AFE_GPIO_DAT_MISO_OFF] = {"aud_dat_miso_off", false, NULL, false},
	[MT6785_AFE_GPIO_DAT_MISO_ON] = {"aud_dat_miso_on", false, NULL, false},
	[MT6785_AFE_GPIO_DAT_MOSI_OFF] = {"aud_dat_mosi_off", false, NULL, false},
	[MT6785_AFE_GPIO_DAT_MOSI_ON] = {"aud_dat_mosi_on", false, NULL, false},
	[MT6785_AFE_GPIO_I2S0_OFF] = {"aud_gpio_i2s0_off", false, NULL, true},
	[MT6785_AFE_GPIO_I2S0_ON] = {"aud_gpio_i2s0_on", false, NULL, true},
	[MT6785_AFE_GPIO_I2S1_OFF] = {"aud_gpio_i2s1_off", false, NULL, true},
	[MT6785_AFE_GPIO_I2S1_ON] = {"aud_gpio_i2s1_on", false, NULL, true},
	[MT6785_AFE_GPIO_I2S2_OFF] = {"aud_gpio_i2s2_off", false, NULL, true},
	[MT6785_AFE_GPIO_I2S2_ON] = {"aud_gpio_i2s2_on", false, NULL, true},
	[MT6785_AFE_GPIO_I2S3_OFF] = {"aud_gpio_i2s3_off", false, NULL, true},
	[MT6785_AFE_GPIO_I2S3_ON] = {"aud_gpio_i2s3_on", false, NULL, true},
	[MT6785_AFE_GPIO_I2S5_OFF] = {"aud_gpio_i2s5_off", false, NULL, true},
	[MT6785_AFE_GPIO_I2S5_ON] = {"aud_gpio_i2s5_on", false, NULL, true},
	[MT6785_AFE_GPIO_TDM_OFF] = {"aud_gpio_tdm_off", false, NULL, true},
	[MT6785_AFE_GPIO_TDM_ON] = {"aud_gpio_tdm_on", false, NULL, true},
	[MT6785_AFE_GPIO_VOW_DAT_OFF] = {"vow_dat_miso_off", false, NULL, true},
	[MT6785_AFE_GPIO_VOW_DAT_ON] = {"vow_dat_miso_on", false, NULL, true},
	[MT6785_AFE_GPIO_VOW_CLK_OFF] = {"vow_clk_miso_off", false, NULL, true},
	[MT6785_AFE_GPIO_VOW_CLK_ON] = {"vow_clk_miso_on", false, NULL, true},
	[MT6785_AFE_GPIO_DAT_MISO_CH34_OFF] = {"aud_dat_miso_ch34_off",
					       false, NULL, true},
	[MT6785_AFE_GPIO_DAT_MISO_CH34_ON] = {"aud_dat_miso_ch34_on",
					      false, NULL, true},
	[MT6785_AFE_GPIO_DAT_MOSI_CH34_OFF] = {"aud_dat_mosi_ch34_off",
					       false, NULL, true},
	[MT6785_AFE_GPIO_DAT_MOSI_CH34_ON] = {"aud_dat_mosi_ch34_on",
					      false, NULL, true},
	[MT6785_AFE_GPIO_CLK_MOSI_OFF] = {"aud_clk_mosi_off", false, NULL, false},
	[MT6785_AFE_GPIO_CLK_MOSI_ON] = {"aud_clk_mosi_on", false, NULL, false},
};

static DEFINE_MUTEX(gpio_request_mutex);

static int mt6785_afe_gpio_select(struct device *dev,
				  enum mt6785_afe_gpio type)
{
	int ret;

	if (type < 0 || type >= MT6785_AFE_GPIO_GPIO_NUM) {
		dev_err(dev, "%s(), error, invalid gpio type %d\n",
			__func__, type);
		return -EINVAL;
	}

	if (!aud_gpios[type].gpio_prepare) {
		if (aud_gpios[type].optional)
			return 0;
		dev_warn(dev, "%s(), error, gpio type %d not prepared\n",
			 __func__, type);
		return -EIO;
	}

	if (type & 1)
		aud_active |= BIT(type - 1);
	ret = pinctrl_select_state(aud_pinctrl,
				   aud_gpios[type].gpioctrl);
	if (!ret && !(type & 1))
		aud_active &= ~BIT(type);
	if (ret)
		dev_err(dev, "%s(), error, can not set gpio type %d, ret %d\n",
			__func__, type, ret);

	return ret;
}

/* Single hardware bank. Drop cached states before devm releases pinctrl. */
static void mt6785_gpio_clear(void)
{
	int i;

	for (i = 0; i < ARRAY_SIZE(aud_gpios); i++) {
		aud_gpios[i].gpio_prepare = false;
		aud_gpios[i].gpioctrl = NULL;
	}
	aud_active = 0;
	aud_owner = NULL;
	aud_pinctrl = NULL;
}

static void mt6785_gpio_idle(struct device *dev)
{
	int i;

	for (i = 0; i < ARRAY_SIZE(aud_gpios); i += 2)
		if (i != MT6785_AFE_GPIO_CLK_MOSI_OFF && aud_gpios[i].gpio_prepare &&
		    (i < MT6785_AFE_GPIO_DAT_MISO_CH34_OFF || (aud_active & BIT(i))))
			mt6785_afe_gpio_select(dev, i);
	mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_CLK_MOSI_OFF);
}

static void mt6785_gpio_release(void *arg)
{
	mutex_lock(&gpio_request_mutex);
	if (arg == aud_owner) {
		mt6785_gpio_idle(arg);
		mt6785_gpio_clear();
	}
	mutex_unlock(&gpio_request_mutex);
}

int mt6785_afe_gpio_init(struct device *dev)
{
	int i, ret;

	mutex_lock(&gpio_request_mutex);
	if (aud_owner) {
		ret = -EBUSY;
		goto out;
	}
	aud_pinctrl = devm_pinctrl_get(dev);
	if (IS_ERR(aud_pinctrl)) {
		ret = PTR_ERR(aud_pinctrl);
		goto clear;
	}
	for (i = 0; i < ARRAY_SIZE(aud_gpios); i++) {
		struct pinctrl_state *st = pinctrl_lookup_state(aud_pinctrl, aud_gpios[i].name);

		if (IS_ERR(st)) {
			ret = PTR_ERR(st);
			if (aud_gpios[i].optional && (ret == -ENODEV || ret == -ENOENT))
				continue;
			dev_err(dev, "pin lookup %s failed: %d\n", aud_gpios[i].name, ret);
			goto clear;
		}
		aud_gpios[i].gpioctrl = st;
		aud_gpios[i].gpio_prepare = true;
	}
	/* Every enum pair is OFF followed by ON. Never arm a one-way mux. */
	for (i = 0; i < ARRAY_SIZE(aud_gpios); i += 2) {
		if (aud_gpios[i].gpio_prepare != aud_gpios[i + 1].gpio_prepare) {
			ret = -EINVAL;
			goto clear;
		}
	}
	ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_CLK_MOSI_ON);
	if (!ret)
		ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_DAT_MOSI_OFF);
	if (!ret)
		ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_DAT_MISO_OFF);
	if (!ret)
		ret = devm_add_action(dev, mt6785_gpio_release, dev);
	if (!ret) {
		aud_owner = dev;
		goto out;
	}
	mt6785_gpio_idle(dev);
clear:
	mt6785_gpio_clear();
out:
	mutex_unlock(&gpio_request_mutex);
	return ret;
}
EXPORT_SYMBOL(mt6785_afe_gpio_init);

static int mt6785_afe_gpio_adda_dl(struct device *dev, bool enable)
{
	if (enable) {
		return mt6785_afe_gpio_select(dev,
					      MT6785_AFE_GPIO_DAT_MOSI_ON);
	} else {
		return mt6785_afe_gpio_select(dev,
					      MT6785_AFE_GPIO_DAT_MOSI_OFF);
	}
}

static int mt6785_afe_gpio_adda_ul(struct device *dev, bool enable)
{
	if (enable) {
		return mt6785_afe_gpio_select(dev,
					      MT6785_AFE_GPIO_DAT_MISO_ON);
	} else {
		return mt6785_afe_gpio_select(dev,
					      MT6785_AFE_GPIO_DAT_MISO_OFF);
	}
}

static int mt6785_afe_gpio_adda_ch34_dl(struct device *dev, bool enable)
{
	if (enable) {
		return mt6785_afe_gpio_select(dev,
			MT6785_AFE_GPIO_DAT_MOSI_CH34_ON);
	} else {
		return mt6785_afe_gpio_select(dev,
			MT6785_AFE_GPIO_DAT_MOSI_CH34_OFF);
	}
}

static int mt6785_afe_gpio_adda_ch34_ul(struct device *dev, bool enable)
{
	if (enable) {
		return mt6785_afe_gpio_select(dev,
			MT6785_AFE_GPIO_DAT_MISO_CH34_ON);
	} else {
		return mt6785_afe_gpio_select(dev,
			MT6785_AFE_GPIO_DAT_MISO_CH34_OFF);
	}
}

int mt6785_afe_gpio_request(struct device *dev, bool enable,
			    int dai, int uplink)
{
	int ret;

	mutex_lock(&gpio_request_mutex);
	if (!dev || dev != aud_owner) {
		mutex_unlock(&gpio_request_mutex);
		return -ENODEV;
	}
	switch (dai) {
	case MT6785_DAI_ADDA:
		if (uplink)
			ret = mt6785_afe_gpio_adda_ul(dev, enable);
		else
			ret = mt6785_afe_gpio_adda_dl(dev, enable);
		break;
	case MT6785_DAI_ADDA_CH34:
		if (uplink)
			ret = mt6785_afe_gpio_adda_ch34_ul(dev, enable);
		else
			ret = mt6785_afe_gpio_adda_ch34_dl(dev, enable);
		break;
	case MT6785_DAI_I2S_0:
		if (enable)
			ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_I2S0_ON);
		else
			ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_I2S0_OFF);
		break;
	case MT6785_DAI_I2S_1:
		if (enable)
			ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_I2S1_ON);
		else
			ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_I2S1_OFF);
		break;
	case MT6785_DAI_I2S_2:
		if (enable)
			ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_I2S2_ON);
		else
			ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_I2S2_OFF);
		break;
	case MT6785_DAI_I2S_3:
		if (enable)
			ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_I2S3_ON);
		else
			ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_I2S3_OFF);
		break;
	case MT6785_DAI_I2S_5:
		if (enable)
			ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_I2S5_ON);
		else
			ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_I2S5_OFF);
		break;
	case MT6785_DAI_TDM:
		if (enable)
			ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_TDM_ON);
		else
			ret = mt6785_afe_gpio_select(dev, MT6785_AFE_GPIO_TDM_OFF);
		break;
	case MT6785_DAI_VOW:
		ret = -EOPNOTSUPP;
		break;
	default:
		ret = -EINVAL;
	}
	mutex_unlock(&gpio_request_mutex);
	return ret;
}
EXPORT_SYMBOL(mt6785_afe_gpio_request);
