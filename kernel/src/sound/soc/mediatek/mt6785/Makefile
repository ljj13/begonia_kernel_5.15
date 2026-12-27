# SPDX-License-Identifier: GPL-2.0

# platform driver
snd-soc-mt6785-afe-y := \
	mt6785-afe-pcm.o \
	mt6785-afe-clk.o \
	mt6785-afe-gpio.o \
	mt6785-dai-adda.o \
	mt6785-afe-control.o \
	mt6785-dai-i2s.o \
	mt6785-dai-pcm.o \
	mt6785-dai-tdm.o \
	mt6785-dai-hostless.o

snd-soc-mt6785-afe-y += mtk-dai-adda-common.o
obj-$(CONFIG_SND_SOC_MT6785_LAB) += snd-soc-mt6785-afe.o
obj-$(CONFIG_SND_SOC_BEGONIA_CARD_LAB) += begonia-card.o
