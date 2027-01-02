# SPDX-License-Identifier: GPL-2.0-only
obj-$(CONFIG_MTK_CMDQ) += mtk-cmdq-helper.o
obj-$(CONFIG_MTK_DEVAPC) += mtk-devapc.o
obj-$(CONFIG_MTK_INFRACFG) += mtk-infracfg.o
obj-$(CONFIG_MTK_PMIC_WRAP) += mtk-pmic-wrap.o
obj-$(CONFIG_MTK_SCPSYS) += mtk-scpsys.o
obj-$(CONFIG_MTK_SCPSYS_PM_DOMAINS) += mtk-pm-domains.o
obj-$(CONFIG_MTK_MMSYS) += mtk-mmsys.o
obj-$(CONFIG_MTK_MMSYS) += mtk-mutex.o
obj-$(CONFIG_BEGONIA_BOOT_DIAG) += begonia_diag.o
obj-$(CONFIG_BEGONIA_DT_COMPAT) += begonia_dt_compat.o
obj-$(CONFIG_BEGONIA_DISPLAY_DT_NATIVE) += begonia_display_dt.o
ifeq ($(CONFIG_PM_GENERIC_DOMAINS_OF),y)
obj-$(CONFIG_BEGONIA_DISPLAY_DT_NATIVE) += mt6785-dis-controller.o
ifeq ($(CONFIG_BEGONIA_DISPLAY_DT_NATIVE),)
obj-$(CONFIG_BEGONIA_DIS_INHERIT_PIN) += mt6785-dis-controller.o
endif
endif
obj-$(CONFIG_BEGONIA_BOOT_STATE) += begonia_boot_state.o
obj-$(CONFIG_BEGONIA_ANDROID_DIAG) += begonia_android_diag.o
obj-$(CONFIG_BEGONIA_ANDROID_OBS) += begonia_android_obs.o
obj-$(CONFIG_BEGONIA_GPUFREQ_RO) += begonia_gpufreq.o

obj-$(CONFIG_BEGONIA_GPUFREQ_RO) += begonia_gpu_idx.o
obj-$(CONFIG_BEGONIA_MFG_RAILS) += begonia_mfg_rails.o

obj-$(CONFIG_BEGONIA_ANDROID_IO) += begonia_android_io.o
obj-$(CONFIG_BEGONIA_BTIF_LOOP) += begonia-btif.o
obj-$(CONFIG_BEGONIA_FP_IRQ) += begonia-fp-irq.o
obj-$(CONFIG_BEGONIA_GPS_LNA) += begonia-gps-lna.o
obj-$(CONFIG_BEGONIA_GPS_PIO) += begonia-gps-pio.o
obj-$(CONFIG_BEGONIA_AP_CCIF) += begonia-ccif.o
obj-$(CONFIG_BEGONIA_WLAN_AXI) += begonia-wlan-axi.o
obj-$(CONFIG_BEGONIA_MFG_CORES) += begonia-mfg-cores.o
obj-$(CONFIG_BEGONIA_MFG_CHAIN) += begonia-mfg-chain.o
