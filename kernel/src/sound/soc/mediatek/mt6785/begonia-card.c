// SPDX-License-Identifier: GPL-2.0-only
/* Begonia lab card, adapted from mkukuruza/mt6785-linux mt6785-mt6359.c
 * Copyright (c) 2020 MediaTek Inc.
 * Copyright (c) 2021 XiaoMi, Inc.
 * No rosemary amplifier, modem routes or forced transmitter enable.
 */
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/pm_runtime.h>
#include <linux/regmap.h>
#include <sound/soc.h>
#include "../common/mtk-base-afe.h"
#include "mt6785-afe-clk.h"
#include "mt6785-afe-common.h"
#include "mt6785-afe-gpio.h"
#include "mt6785-reg.h"
#include "../../codecs/mt6359.h"
#include "begonia-mtkaif.h"

static int bk_set(struct regmap *map, unsigned int reg, unsigned int mask, unsigned int v)
{
	unsigned int got;
	int ret = regmap_update_bits(map, reg, mask, v);

	if (!ret)
		ret = regmap_read(map, reg, &got);
	return ret ?: ((got & mask) == (v & mask) ? 0 : -EIO);
}

static int bk_phase(struct regmap *map, unsigned int pair, unsigned int last)
{
	int ret = bk_set(map, MT6359_AUDIO_DIG_CFG, 0x7f7f, pair);

	return ret ?: bk_set(map, MT6359_AUDIO_DIG_CFG1, 0x7f, last);
}

static int bk_init(struct snd_soc_pcm_runtime *rtd)
{
	struct snd_soc_component *codec = asoc_rtd_to_codec(rtd, 0)->component;
	struct mt6359_priv *c = snd_soc_component_get_drvdata(codec);
	struct mtk_base_afe *afe = snd_soc_component_get_drvdata(asoc_rtd_to_cpu(rtd, 0)->component);
	struct mt6785_afe_private *a = afe ? afe->platform_priv : NULL;
	struct bk_window w = {};
	unsigned int pad, cfg, pair, last, mon;
	int ret, err, p, pins = 0, old;

	if (!c || !c->regmap || !a || IS_ERR_OR_NULL(a->topckgen))
		return -ENODEV;
	ret = pm_runtime_resume_and_get(afe->dev);
	if (ret < 0)
		return ret;
	ret = regmap_read(afe->regmap, AFE_AUD_PAD_TOP, &pad);
	if (!ret)
		ret = regmap_read(a->topckgen, CKSYS_AUD_TOP_CFG, &cfg);
	if (!ret && (cfg & 1))
		ret = -EBUSY;
	if (!ret)
		ret = regmap_read(c->regmap, MT6359_AUDIO_DIG_CFG, &pair);
	if (!ret)
		ret = regmap_read(c->regmap, MT6359_AUDIO_DIG_CFG1, &last);
	if (ret)
		goto put;
	old = c->mtkaif_protocol;
	while (pins < 4) {
		int i = pins++;

		ret = mt6785_afe_gpio_request(afe->dev, true,
			i < 2 ? MT6785_DAI_ADDA : MT6785_DAI_ADDA_CH34, !(i & 1));
		if (ret)
			goto release;
	}
	mt6359_set_mtkaif_protocol(codec, MT6359_MTKAIF_PROTOCOL_2_CLK_P2);
	mt6359_mtkaif_calibration_enable(codec);
	ret = bk_set(afe->regmap, AFE_AUD_PAD_TOP, 0xff, 0x38);
	if (!ret)
		ret = bk_set(afe->regmap, AFE_AUD_PAD_TOP, 0xff, 0x39);
	if (!ret)
		ret = bk_set(a->topckgen, CKSYS_AUD_TOP_CFG, 0xffff, 4);
	for (p = 0; !ret && p <= 42; p++) {
		ret = bk_phase(c->regmap, p | (p << 8), p);
		if (!ret)
			ret = regmap_read_poll_timeout(a->topckgen, CKSYS_AUD_TOP_MON,
				mon, !(mon & 0x70000000), 10, 10000);
		if (!ret)
			ret = regmap_update_bits(a->topckgen, CKSYS_AUD_TOP_CFG, 1, 1);
		if (!ret)
			ret = regmap_read_poll_timeout(a->topckgen, CKSYS_AUD_TOP_MON,
				mon, (mon & 0x70000000) == 0x70000000, 10, 10000);
		if (!ret)
			ret = bk_set(a->topckgen, CKSYS_AUD_TOP_CFG, 1, 0);
		if (ret)
			break;
		ret = bk_edge(&w, p, mon);
		if (ret != -EAGAIN || p == 42)
			break;
		ret = 0;
	}
	err = bk_set(a->topckgen, CKSYS_AUD_TOP_CFG, 0xffff, cfg);
	ret = ret ?: err;
	err = bk_set(afe->regmap, AFE_AUD_PAD_TOP, 0xff, pad);
	ret = ret ?: err;
	mt6359_mtkaif_calibration_disable(codec);
release:
	while (pins) {
		int i = --pins;

		err = mt6785_afe_gpio_request(afe->dev, false,
			i < 2 ? MT6785_DAI_ADDA : MT6785_DAI_ADDA_CH34, !(i & 1));
		ret = ret ?: err;
	}
	if (!ret)
		ret = bk_phase(c->regmap, w.phase[0] | (w.phase[1] << 8), w.phase[2]);
	if (ret) {
		mt6359_set_mtkaif_protocol(codec, old);
		err = bk_set(c->regmap, MT6359_AUDIO_DIG_CFG, 0x7f7f, pair);
		if (bk_set(c->regmap, MT6359_AUDIO_DIG_CFG1, 0x7f, last) || err)
			dev_err(afe->dev, "phase restore failed\n");
	} else {
		a->mtkaif_protocol = MTKAIF_PROTOCOL_2_CLK_P2;
		a->mtkaif_calibration_num_phase = 42;
		for (p = 0; p < 3; p++) {
			a->mtkaif_chosen_phase[p] = w.phase[p];
			a->mtkaif_phase_cycle[p] = w.cycle[p];
		}
	}
put:
	pm_runtime_put(afe->dev);
	return ret;
}

struct bk_card {
	struct snd_soc_card card;
	struct snd_soc_dai_link links[3];
	struct snd_soc_dai_link_component cpu[3], platform[3], codec[3];
};

static const struct snd_soc_dapm_route bk_routes[] = {
	{ "UL1", NULL, "ADDA Capture" },
};

static void bk_put(void *node)
{
	of_node_put(node);
}

static int bk_probe(struct platform_device *pdev)
{
	int flag_len;
	static const char * const names[] = { "DL1", "UL1", "ADDA" };
	struct device *dev = &pdev->dev;
	struct device_node *np;
	struct bk_card *b;
	int i, ret;

	if (!of_find_property(dev->of_node, "xiaomi,exclusive-mtkaif-calibration", &flag_len) || flag_len)
		return -EPERM;
	b = devm_kzalloc(dev, sizeof(*b), GFP_KERNEL);
	if (!b)
		return -ENOMEM;
	np = of_parse_phandle(dev->of_node, "mediatek,platform", 0);
	if (!np)
		return -EINVAL;
	ret = devm_add_action_or_reset(dev, bk_put, np);
	if (ret)
		return ret;
	if (!of_device_is_compatible(np, "xiaomi,begonia-mt6785-afe-lab") ||
	    !of_device_is_available(np) || !of_find_property(np, "xiaomi,exclusive-audio-handoff", &flag_len) || flag_len)
		return -EINVAL;
	for (i = 0; i < 3; i++) {
		struct snd_soc_dai_link *l = &b->links[i];

		l->name = l->stream_name = names[i];
		l->num_cpus = l->num_platforms = l->num_codecs = 1;
		l->cpus = &b->cpu[i];
		l->platforms = &b->platform[i];
		l->codecs = &b->codec[i];
		l->cpus->dai_name = names[i];
		l->cpus->of_node = np;
		l->platforms->of_node = np;
		l->dynamic = i != 2;
		l->no_pcm = i == 2;
		l->dpcm_playback = i != 1;
		l->dpcm_capture = i != 0;
		l->codecs->name = i == 2 ? "mt6359-sound" : "snd-soc-dummy";
		l->codecs->dai_name = i == 2 ? "mt6359-snd-codec-aif1" : "snd-soc-dummy-dai";
	}
	b->links[2].init = bk_init;
	b->card.dev = dev;
	b->card.owner = THIS_MODULE;
	b->card.name = "Begonia-MT6359-Lab";
	b->card.dai_link = b->links;
	b->card.num_links = ARRAY_SIZE(b->links);
	b->card.dapm_routes = bk_routes;
	b->card.num_dapm_routes = ARRAY_SIZE(bk_routes);
	return devm_snd_soc_register_card(dev, &b->card);
}

static const struct of_device_id bk_ids[] = {
	{ .compatible = "xiaomi,begonia-mt6359-card-lab" }, {}
};
MODULE_DEVICE_TABLE(of, bk_ids);
static struct platform_driver bk_driver = {
	.driver = { .name = "begonia-mt6359-card", .of_match_table = bk_ids,
		    .pm = &snd_soc_pm_ops },
	.probe = bk_probe,
};
module_platform_driver(bk_driver);
MODULE_LICENSE("GPL");
