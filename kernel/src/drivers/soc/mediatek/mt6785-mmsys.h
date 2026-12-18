/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * MT6785 (begonia) display subsystem routing tables.
 *
 * Values are derived from the vendor MT6785 display driver only:
 *  - drivers/misc/mediatek/video/mt6785/dispsys/ddp_reg_mmsys.h (offsets)
 *  - drivers/misc/mediatek/video/mt6785/dispsys/ddp_path.c (mux encodings)
 *
 * Only the primary path implemented in this tree is described:
 *   OVL0 -> RDMA0 -> DSI0
 * Other selectors (OVL0_2L/OVL1_2L, DPE, WROT, RSZ, WDMA, DPI, ...) are
 * intentionally absent until their consumers are implemented and verified.
 */
#ifndef __SOC_MEDIATEK_MT6785_MMSYS_H
#define __SOC_MEDIATEK_MT6785_MMSYS_H

/* Vendor ddp_reg_mmsys.h */
#define MT6785_DISP_OVL0_MOUT_EN		0xf08
#define MT6785_DISP_PATH0_SEL_IN		0xf74
#define MT6785_DISP_RDMA0_SOUT_SEL_IN		0xf44
#define MT6785_DISP_DSI0_SEL_IN			0xf8c

/*
 * ddp_path.c mout_map[0] (OVL0): output RDMA0 has bit mask (1 << 0).
 */
#define MT6785_OVL0_MOUT_EN_RDMA0		BIT(0)

/*
 * ddp_path.c sel_in_map[1] (RDMA0, register DISP_PATH0_SEL_IN):
 * input order {OVL0, OVL0_2L, OVL1_2L, RSZ0}; vendor writes the array index.
 * OVL0 is index 0.  The selector spans the low two bits (4 inputs).
 */
#define MT6785_PATH0_SEL_IN_OVL0		0x0
#define MT6785_PATH0_SEL_IN_MASK		0x3

/*
 * ddp_path.c sel_out_map[1] (register DISP_RDMA0_SOUT_SEL_IN):
 * output order {DSI0, COLOR0, CCORR0, DPI}; DSI0 is index 0.
 */
#define MT6785_RDMA0_SOUT_DSI0			0x0
#define MT6785_RDMA0_SOUT_MASK			0x3

/*
 * ddp_path.c sel_in_map[7] (DSI0, register DISP_DSI0_SEL_IN):
 * input order {DITHER0, RDMA_VIRTUAL0 (RDMA0), RDMA1}; RDMA0 is index 1.
 */
#define MT6785_DSI0_SEL_IN_RDMA0		0x1
#define MT6785_DSI0_SEL_IN_MASK			0x3

static const struct mtk_mmsys_routes mmsys_mt6785_routing_table[] = {
	{
		DDP_COMPONENT_OVL0, DDP_COMPONENT_RDMA0,
		MT6785_DISP_OVL0_MOUT_EN,
		MT6785_OVL0_MOUT_EN_RDMA0,
		MT6785_OVL0_MOUT_EN_RDMA0
	}, {
		DDP_COMPONENT_OVL0, DDP_COMPONENT_RDMA0,
		MT6785_DISP_PATH0_SEL_IN,
		MT6785_PATH0_SEL_IN_MASK,
		MT6785_PATH0_SEL_IN_OVL0
	}, {
		DDP_COMPONENT_RDMA0, DDP_COMPONENT_DSI0,
		MT6785_DISP_RDMA0_SOUT_SEL_IN,
		MT6785_RDMA0_SOUT_MASK,
		MT6785_RDMA0_SOUT_DSI0
	}, {
		DDP_COMPONENT_RDMA0, DDP_COMPONENT_DSI0,
		MT6785_DISP_DSI0_SEL_IN,
		MT6785_DSI0_SEL_IN_MASK,
		MT6785_DSI0_SEL_IN_RDMA0
	}
};

#endif /* __SOC_MEDIATEK_MT6785_MMSYS_H */
