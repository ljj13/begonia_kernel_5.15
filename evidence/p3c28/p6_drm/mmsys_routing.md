# MT6785 MMSYS routing evidence (P6 native DRM/KMS, build-only)

Legend used on every route below:

- **from mt6785 vendor ddp source** — direct evidence in the vendor MT6785 display driver. The available evidence is vendor C source tables (`ddp_path.c`, `ddp_reg_mmsys.h`), not a silicon register readback/dump; the label is used in the requested sense "a vendor source exists".
- **template, UNVERIFIED** — inferred only from another SoC. **No MT6785 route in the in-tree table needs this label.**

`WS = /home/Fog/projects/begonia-gki-5.15`, `common = WS/sources/gki/common`.

## 1. Where the implementation and evidence live

| Item | Location |
|---|---|
| Native MT6785 register/mux definitions and route table | `common/drivers/soc/mediatek/mt6785-mmsys.h:24-48` (masks/values), `:55-115` (`mmsys_mt6785_routing_table[]`) |
| Native table binding | `common/drivers/soc/mediatek/mtk-mmsys.c:57-65` (`mt6785_mmsys_driver_data`, `.clk_driver = NULL`), `:187-188` OF match `mediatek,mt6785-mmsys` |
| Vendor MT6785 mux maps and writer | `WS/sources/ref/xiaomi-begonia-dev_aosp-13/drivers/misc/mediatek/video/mt6785/dispsys/ddp_path.c:153-199` (`mout_map`), `:247-275` (`sel_out_map`), `:278-355` (`sel_in_map`), `:397-432` (`ddp_path_init` register assignment) |
| Vendor MT6785 register offsets | same directory `ddp_reg_mmsys.h:174-195` |
| Native active component path | `common/drivers/gpu/drm/mediatek/mtk_drm_drv.c:161-174` (explanation), `:220-223` (`mt6785_mtk_ddp_main[]`) |

The mmsys header/table and `mtk-mmsys.c` data were already present in the native bring-up commits at the start of P6; P6 did not duplicate or rewrite them. P6 added only the matching color compatible/data and the dither compatible alias described in [mutex_ddp.md](mutex_ddp.md).

## 2. Vendor pipeline: what the hardware actually connects

`ddp_path.c:61-73` (`DDP_SCENARIO_PRIMARY_DISP`) builds:

```
OVL0 (optionally OVL0_2L/RSZ0) -> OVL0 -> RDMA0 -> RDMA_VIRTUAL0 ->
    COLOR0 -> CCORR0 -> AAL0 -> GAMMA0 -> POSTMASK -> DITHER0 -> PWM0 -> DSI0
```

- `ddp_path.c:75-81` (`PRIMARY_BYPASS_PQ_DISP`): `OVL0_2L, RSZ0, OVL0, RDMA0, RDMA_VIRTUAL0, PWM0, DSI0` — bypasses the PQ chain.
- `ddp_path.c:83-93` (`RDMA0_COLOR0_DISP`): same PQ chain entered from RDMA0.
- `ddp_path.c:95-100` (`RDMA0_DISP`): `RDMA0, RDMA_VIRTUAL0, PWM0, DSI0` — direct display from memory, no OVL.
- `mout_map[0]` (`OVL0`) at `:153-164`: outputs `{RDMA0, BIT(0)}`, `{WDMA_VIRTUAL0, BIT(2)}`, `{RSZ0, BIT(4)}`. `mout_map[3]` (`DITHER0`) at `:193-199`: `{DSI0, BIT(0)}`, `{DPI, BIT(1)}`, `{WDMA_VIRTUAL1, BIT(2)}`.
- `sel_out_map[0]` (`RDMA0_RSZ_IN_SOUT` selection) `:247-255`: `RDMA_VIRTUAL0, RSZ0`; `sel_out_map[1]` (`RDMA0_SOUT` selection) `:257-265`: `DSI0, COLOR0, CCORR0, DPI`.
- `sel_in_map[1]` (`PATH0_SEL`, RDMA0 input) `:288-296`: `OVL0, OVL0_2L, OVL1_2L, RSZ0`. `sel_in_map[0]` (`CCORR_SEL`) `:279-286`: `COLOR0, RDMA_VIRTUAL0`. `sel_in_map[7]` (`DSI_SEL`) `:347-355`: `DITHER0, RDMA_VIRTUAL0, RDMA1`.
- `ddp_path_init()` maps `mout_map[3]` to `DISP_DITHER0_MOUT_EN` (`:402`), `sel_out_map[0]` to `RDMA0_RSZ_IN_SOUT_SEL_IN` (`:411-412`), `sel_out_map[1]` to `RDMA0_SOUT_SEL_IN` (`:413-414`), `sel_in_map[1]` to `PATH0_SEL_IN` (`:420`) and `sel_in_map[7]` to `DSI_SEL_IN` (`:428`).
- The vendor register names resolve to offsets `0xf00` DITHER0_MOUT_EN, `0xf08` OVL0_MOUT_EN, `0xf40` RDMA0_RSZ_IN_SOUT_SEL_IN, `0xf44` RDMA0_SOUT_SEL_IN, `0xf74` PATH0_SEL_IN, `0xf8c` DSI0_SEL_IN (`ddp_reg_mmsys.h:174-195`; transcribed in `mt6785-mmsys.h:24-29`).

**Key structural fact:** between RDMA_VIRTUAL0 output selection and DITHER0 there is a fixed PQ chain. The vendor writer only programs muxes listed above; it never programs a COLOR0-to-DITHER0 selector. The chain is steered by choosing the COLOR0 branch at RDMA0_SOUT and DITHER0 as DSI input, with CCORR/AAL/GAMMA/POSTMASK being fixed pass-through stages. RDMA_VIRTUAL0 is a vendor software node/pipe representation, not a register block with a platform bound driver in native.

## 3. Native route table (each row is one or more RMW writes)

RMW format: register offset, clear mask, value. All values in `mt6785-mmsys.h`.

| Logical edge in native component names | Writes (offset mask value) | Vendor evidence label | Notes |
|---|---|---|---|
| OVL0 -> RDMA0 | `0xf08 &0x3 = 0x1`; `0xf74 &0x3 = 0x0` | **from mt6785 vendor ddp source** (`mout_map[0]` OVL0/RDMA0 bit0; `sel_in_map[1]` index0 OVL0) | Real first hop of all PRIMARY vendor scenarios. Native programs two muxes for one logical edge. |
| RDMA0 -> COLOR0 | `0xf40 &0x3 = 0x0`; `0xf44 &0x3 = 0x1` | **from mt6785 vendor ddp source** (`sel_out_map[0]` index0 normal RDMA0 path via RDMA_VIRTUAL0; `sel_out_map[1]` index1 COLOR0) | Native collapses vendor's RDMA0 -> RDMA_VIRTUAL0 -> COLOR0 into one logical edge because it has no RDMA_VIRTUAL0 component. It only enters the fixed chain at COLOR0; it does not bypass CCORR/AAL/GAMMA/POSTMASK in hardware. |
| RDMA0 -> DSI0 (direct, PQ bypass) | `0xf40 &0x3 = 0x0`; `0xf44 &0x3 = 0x0`; `0xf8c &0x3 = 0x1` | **from mt6785 vendor ddp source** (`sel_out_map[0]` index0 normal RDMA0 path; `sel_out_map[1]` index0 DSI0; `sel_in_map[7]` index1 RDMA_VIRTUAL0) | Functional shape of vendor `PRIMARY_BYPASS_PQ_DISP` / `RDMA0_DISP`. This is the edge used by the currently active reduced main path `OVL0 -> RDMA0 -> DSI0`. |
| DITHER0 -> DSI0 | `0xf00 &0x3 = 0x1`; `0xf8c &0x3 = 0x0` | **from mt6785 vendor ddp source** (`mout_map[3]` DITHER0/DSI0 bit0; `sel_in_map[7]` index0 DITHER0) | End of full PQ chain. Destined to follow the intermediate PQ stages once those have native drivers. |
| COLOR0 -> DITHER0 | **no entry; deliberately absent** | not a vendor route | `mt6785-mmsys.h:109-114` warns not to fabricate it. Native table has no COLOR0-to-DITHER0 write. |

No row above is "template, UNVERIFIED". mt8183/mt8192 were used only as structure for the driver table format (component enum pairs, RMW mask/value); MT6785 offsets, bit positions and index values are independently backed by the vendor files cited. `mtk-mmsys.c`'s table-application skeleton itself is generic upstream code.

## 4. What is active, what is only described, and risks

- `mt6785_mtk_ddp_main[]` in `mtk_drm_drv.c` currently lists only `OVL0, RDMA0, DSI0`. `mtk_drm_crtc.c` calls the mmsys routes for the component pairs in that list, so today it programs only OVL0->RDMA0 and the direct RDMA0->DSI0 route. COLOR0 is probed as a component but not in the active path; putting it in the path without the entire vendor fixed PQ chain would not magically make the intermediate stages pass pixels correctly. DITHER0 is not even probeable yet (see below).
- The active direct route nevertheless writes RDMA0_SOUT=DSI0 and DSI_SEL=RDMA0, which bypasses the vendor standard PQ chain. This is the vendor's documented bypass/PQ-off topology, not an invented route. Whether the actual panel image is acceptable through bypass is untested; hardware was not run.
- `DISP_REG_CONFIG` base/size and clocks are from the common mmsys node; `mt6785_mmsys_driver_data.clk_driver = NULL` because MT6785 MMSYS clocks are registered by `clk-mt6785` via `CLK_OF_DECLARE_DRIVER` on the `mmsys_config` string (`mtk-mmsys.c:57-65`). Clock providers were not changed by P6.
- Compile evidence: DRM objects and `mtk-mmsys.o` compiled with the kernel clang, and the 13 DRM objects partial-linked; see [object_compile.log](object_compile.log). That verifies data/code only, not register access.
- Proposed DT glue: [dts/p6_mt6785_mmsys_override.dtsi](dts/p6_mt6785_mmsys_override.dtsi) keeps the existing syscon/clock node and prepends `mediatek,mt6785-mmsys`; syntax compiled with dtc. Not integrated and not a probe proof.
- Open risk: table entry names `DDP_COMPONENT_DITHER` for DITHER0->DSI0, but there is no dedicated MT6785 dither driver; table entry is latent until one exists. Also native RDMA0 has FIFO/GMC/underflow and real pixel format constraints (ABGR8888 etc. per prior bring-up) not assessed by routing report.
