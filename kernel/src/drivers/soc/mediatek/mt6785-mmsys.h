/* SPDX-License-Identifier: GPL-2.0-only */
#ifndef __SOC_MEDIATEK_MT6785_MMSYS_H
#define __SOC_MEDIATEK_MT6785_MMSYS_H

/*
 * MT6785 DISP_CONFIG mux registers.  Addresses and field values come from the
 * vendor display library in
 * sources/ref/xiaomi-begonia-dev_aosp-13/drivers/misc/mediatek/video/mt6785/dispsys:
 *   - ddp_reg_mmsys.h: DISP_DITHER0_MOUT_EN 0xf00, DISP_OVL0_MOUT_EN 0xf08,
 *     DISP_RDMA0_RSZ_IN_SOUT_SEL_IN 0xf40, DISP_RDMA0_SOUT_SEL_IN 0xf44,
 *     DISP_PATH0_SEL_IN 0xf74, DISP_DSI0_SEL_IN 0xf8c
 *   - ddp_path.c: mout_map[], sel_out_map[], sel_in_map[] and the
 *     ddp_connect_path_l() writer
 *
 * Hardware path notes (ddp_path.c module_list_scenario[DDP_SCENARIO_PRIMARY_DISP]
 * with DISP_COLOR_ON, ddp_info.c can_connect flags):
 *   OVL0 -> RDMA0 -> (RDMA_VIRTUAL0) -> COLOR0 -> CCORR0 -> AAL0 -> GAMMA0
 *        -> POSTMASK -> DITHER0 -> DSI0
 * Only the branches at RDMA0_SOUT_SEL_IN and DITHER0_MOUT_EN are programmable.
 * There is no COLOR0 -> DITHER0 mux register: the vendor connect code never
 * writes one for that pair.  Do not add a fabricated route for it.
 */

#define MT6785_DISP_DITHER0_MOUT_EN			0xf00
#define MT6785_DISP_OVL0_MOUT_EN			0xf08
#define MT6785_DISP_RDMA0_RSZ_IN_SOUT_SEL_IN		0xf40
#define MT6785_DISP_RDMA0_SOUT_SEL_IN			0xf44
#define MT6785_DISP_PATH0_SEL_IN			0xf74
#define MT6785_DISP_DSI0_SEL_IN				0xf8c

/* mout_map[0] OVL0: bit 0 selects RDMA0 (vendor ddp_path.c) */
#define MT6785_OVL0_MOUT_EN_RDMA0			BIT(0)
/* mout_map[3] DITHER0: bit 0 selects DSI0 (vendor ddp_path.c) */
#define MT6785_DITHER0_MOUT_EN_DSI0			BIT(0)
/* sel_out_map[0] RDMA0: index 0 = normal RDMA0 output via RDMA_VIRTUAL0 */
#define MT6785_RDMA0_RSZ_IN_SOUT_RDMA0			0x0
#define MT6785_RDMA0_RSZ_IN_SOUT_MASK			0x3
/* sel_in_map[1] RDMA0/PATH0: index 0 = OVL0 */
#define MT6785_PATH0_SEL_IN_OVL0			0x0
#define MT6785_PATH0_SEL_IN_MASK			0x3
/* sel_out_map[1] RDMA_VIRTUAL0: index 0 = DSI0, index 1 = COLOR0 */
#define MT6785_RDMA0_SOUT_DSI0				0x0
#define MT6785_RDMA0_SOUT_COLOR0			0x1
#define MT6785_RDMA0_SOUT_MASK				0x3
/* sel_in_map[7] DSI0: index 0 = DITHER0, index 1 = RDMA_VIRTUAL0 */
#define MT6785_DSI0_SEL_IN_DITHER0			0x0
#define MT6785_DSI0_SEL_IN_RDMA0			0x1
#define MT6785_DSI0_SEL_IN_MASK				0x3

/*
 * Each entry is one read-modify-write of a DISP_CONFIG register.
 * mtk_mmsys_ddp_connect() applies every entry whose (from_comp, to_comp)
 * matches, so a logical edge may program more than one mux.
 */
static const struct mtk_mmsys_routes mmsys_mt6785_routing_table[] = {
	/* OVL0 -> RDMA0: real vendor mt6785 ddp_path.c mout/sel_in maps */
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
	},
	/* RDMA0 -> COLOR0: real vendor mt6785 ddp_path.c mout/sel_out maps */
	{
		DDP_COMPONENT_RDMA0, DDP_COMPONENT_COLOR0,
		MT6785_DISP_RDMA0_RSZ_IN_SOUT_SEL_IN,
		MT6785_RDMA0_RSZ_IN_SOUT_MASK,
		MT6785_RDMA0_RSZ_IN_SOUT_RDMA0
	}, {
		DDP_COMPONENT_RDMA0, DDP_COMPONENT_COLOR0,
		MT6785_DISP_RDMA0_SOUT_SEL_IN,
		MT6785_RDMA0_SOUT_MASK,
		MT6785_RDMA0_SOUT_COLOR0
	},
	/* RDMA0 -> DSI0 direct (vendor PRIMARY_BYPASS_PQ_DISP style) */
	{
		DDP_COMPONENT_RDMA0, DDP_COMPONENT_DSI0,
		MT6785_DISP_RDMA0_RSZ_IN_SOUT_SEL_IN,
		MT6785_RDMA0_RSZ_IN_SOUT_MASK,
		MT6785_RDMA0_RSZ_IN_SOUT_RDMA0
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
	},
	/* DITHER0 -> DSI0: real vendor mt6785 ddp_path.c mout/sel_in maps */
	{
		DDP_COMPONENT_DITHER, DDP_COMPONENT_DSI0,
		MT6785_DISP_DITHER0_MOUT_EN,
		MT6785_DITHER0_MOUT_EN_DSI0,
		MT6785_DITHER0_MOUT_EN_DSI0
	}, {
		DDP_COMPONENT_DITHER, DDP_COMPONENT_DSI0,
		MT6785_DISP_DSI0_SEL_IN,
		MT6785_DSI0_SEL_IN_MASK,
		MT6785_DSI0_SEL_IN_DITHER0
	}
	/*
	 * Deliberately no COLOR0 -> DITHER0 entry: vendor ddp_path.c has no
	 * select for it.  RDMA0 -> COLOR0 above only selects the COLOR0 entry
	 * of the fixed chain; the MT6785 common path keeps RDMA0 -> DSI0 until
	 * CCORR0/AAL0/GAMMA0/POSTMASK are supported in tree.
	 */
};

#endif /* __SOC_MEDIATEK_MT6785_MMSYS_H */
