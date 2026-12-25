# MT6785 DISP mutex, DDP component data and PQ gaps (P6, build-only)

`WS = /home/Fog/projects/begonia-gki-5.15`, `common = WS/sources/gki/common`.
Vendor tree `V = WS/sources/ref/xiaomi-begonia-dev_aosp-13/drivers/misc/mediatek/video/mt6785/dispsys`.

## 1. DISP_MUTEX: real MT6785 vendor evidence

Implementation already committed before P6: `common/drivers/soc/mediatek/mtk-mutex.c` MT6785 data (`mt6785_mutex_mod`, `mt6785_mutex_sof`, `mt6785_mutex_data`, `mt6785_mutex_of_ids`). P6 did not edit it.

| Native item | In-tree location | Value | Vendor evidence |
|---|---|---|---|
| module register | `mtk-mutex.c` MT6785 defines | `MOD0` offset `0x30` | `V/ddp_reg_mutex.h:28-35` `MUTEX0_MOD0`; live FDT disp mutex base `0x14016000` (`evidence/p3c28/p4_regulator/live_fdt.dts`) |
| SOF/EOF source register | same | offset `0x2c` | `V/ddp_reg_mutex.h` `MUTEX0_SOF`, fields SOF `[2:0]`, EOF `[8:6]` |
| clocks | `mt6785_mutex_data.no_clk = true` | no `clocks` | vendor Pernament gate model does not use a native bulk clock list here; native decision is an implementation choice, probe not run |
| interrupts | proposed DT fragment IRQ `GIC_SPI 241` | descriptive | live FDT `mm_mutex@14016000`; native driver does not need IRQ for routing |

### Mutex module bitmap (`MOD0`, bits set for active modules)

Vendor source `V/ddp_mutex.c:20-55` (`module_mutex_map`) is the authority. In-tree enum-backed members are populated in `mt6785_mutex_mod`; vendor modules outside the native component enum (marked `--`) are listed only as hardware map facts and are not invented as native enum members.

| Vendor DDP module | Bit | Native component member present? | Used by proposed native path |
|---|---:|---|---|
| RDMA0 | 0 | yes | yes (active direct OVL0->RDMA0->DSI0) |
| RDMA1 | 1 | yes | no |
| WDMA0 | 12 | yes | no |
| OVL0 | 9 | yes | yes |
| OVL0_2L | 10 | yes (`OVL_2L0`) | no |
| OVL1_2L | 11 | yes (`OVL_2L1`) | no |
| COLOR0 | 13 | yes | no in current reduced path |
| CCORR0 | 14 | yes | no |
| AAL0 | 15 | yes | no |
| GAMMA0 | 16 | yes | no |
| DITHER0 | 17 | yes | no (no dedicated driver yet) |
| PWM0 | 18 | yes | no in current fragment |
| RSZ0 | 22 | -- | no |
| POSTMASK | 21 | -- | no (vendor fixed chain) |
| DPI / DPI_VIRTUAL | 20 / -- | -- | no |
| RDMA_VIRTUAL0 / WDMA_VIRTUAL0/1 / DSI1 / DSIDUAL | -- | -- | vendor-only virtual/other display modules |
| SMI / CONFIG / MUTEX / MIPI | -- | -- | not mutex client bits |

Vendor `ddp_mutex.c:160-187` ORs all module bits in the scenario, writes `MOD0`, then derives SOF/EOF source from the stream's final module. `ddp_get_mutex_src()` (`:58-99`) sends DSI0/DSIDUAL to `SOF_FROM_DSI0`, DPI to `SOF_FROM_DPI`; video mode uses the same source for SOF and EOF, command mode uses SINGLE for SOF and can use a separate EOF. Vendor constants `V/ddp_reg_mutex.h:103-109`: `SINGLE=0`, `FROM_DSI0=1`, `FROM_DPI=2`, `EOF_FROM_DSI0=1` (shift 6).

Native `mt6785_mutex_sof[SINGLE]=0`, `[DSI0]=(1 | (1<<6)) = 0x41`: SOF source DSI0 in bits[2:0], EOF source DSI0 in bits[8:6]. This is vendor-backed, not a guess. Native enum currently has no DPI mutex source entry in MT6785 table; DSI0 direct is the relevant implemented value.

**Conclusion:** mutex ID/bit/SOF data for MT6785 is **from MT6785 vendor source**, not template-UNVERIFIED. DSI0 is deliberately not in the module bitmap because vendor treats it as SOF/EOF origin. Runtime mutual-exclusion behavior with real RDMA/DSI is untested.

## 2. OVL0 / RDMA0 / COLOR0 / DITHER0 data and feature flags

This 5.15 backport's native structs are simpler than newer mainline; there is **no generic `fmt_support` member** in `mtk_disp_ovl.c`, `mtk_disp_rdma.c` or `mtk_disp_color.c` to fill. The actual available knobs are below. Formats are selected in code (`mtk_ovl_fmt_rgb565_is_0` / related format tables) rather than a per-SoC format bitmask.

| Block | In-tree driver/data | MT6785 flags/values now in tree | Evidence classification |
|---|---|---|---|
| OVL0 | `common/drivers/gpu/drm/mediatek/mtk_disp_ovl.c` data struct at :61-67 (`addr`, `gmc_bits`, `layer_nr`, `fmt_rgb565_is_0`, `smi_id_en`); `mt6785_disp_ovl_data` at :444-480; OF match `mediatek,mt6785-disp-ovl` at :489-502 | `.addr=DISP_REG_OVL_ADDR_MT8173`, `.gmc_bits=10`, `.layer_nr=4`, `.fmt_rgb565_is_0=true`, `.smi_id_en=true` | Address/layer count real vendor: vendor `ddp_reg_ovl.h` 4 layers stride `0x20`, L0 base `0xf40` matches MT8173/MT8183 layout. GMC 10 bits real vendor: `FLD_OVL_RDMA_MEM_GMC_{PRE_,}ULTRA_THRESHOLD [9:0]/[25:16]`. `smi_id_en=true` follows vendor OVL start programming per-layer SMI ID. **`fmt_rgb565_is_0=true`: template/upstream-compatible assumption, UNVERIFIED against explicit MT6785 vendor format encoding.** No separate max-resolution field in struct; `layer_nr=4` is the size/capability knob. |
| RDMA0 | `mtk_disp_rdma.c` data struct at :54-56 (only `fifo_size`), `mt6785_disp_rdma_data` at :360-370, OF match `mediatek,mt6785-disp-rdma` at :376-387 | `.fifo_size=1536` | Real vendor: register layout matches GKI `mtk_disp_rdma.c`; vendor `rdma_cal_golden_setting` primary/video path has `output_is_wrot_sram=0`, hence FIFO size `1536`. No `fmt_support`/resolution flag in this native struct; RDMA is a memory-to-memory DMA engine with format chosen by programming, not data flag. |
| COLOR0 | `mtk_disp_color.c` struct at :31-33 (`color_offset`), new `mt6785_disp_color_data` at :155-157, new OF match `mediatek,mt6785-disp-color` at :166-167 | `.color_offset=0x0c00` | Real vendor: `ddp_reg_pq.h` `DISP_COLOR_START` at `+0xC00` from vendor PQ base. Driver adds fixed width/height offsets `0x50/0x54` relative to start; start writes `CFG_MAIN=BYPASS_ALL BIT7|SEQ_SEL BIT13`, then `START=1`. P6 change: +8 lines (constant/comment plus data/match). |
| DITHER0 | No `mtk_disp_dither.c`; only generic helpers `mtk_dither_config/start/stop` in `mtk_drm_ddp_comp.c` and a compatible alias in `mtk_drm_drv.c` | In-tree alias `mediatek,mt6785-disp-dither` -> `MTK_DISP_DITHER` was added P6 in `mtk_drm_drv.c`; no `struct mtk_disp_*` zero data, no `platform_driver`/OF match/probe | **Binding gap, not functional support.** Generic register template uses `DITHER_CFG=0x20`, `SIZE=0x30`, `EN=0x0`, `_5/_7/_15/_16=0x114/0x11c/0x13c/0x140` (common `mtk_drm_ddp_comp.c:28-61`); those offsets follow the upstream MT8183-era generic implementation, not an MT6785-specific vendor readback. DITHER sits at vendor confirmed `0x14012000`; start address `0x14012000` and CMDQ window are consistent with common DDP layout, but no claim of full dither correctness. Pixel-width BPC feature is generic `mtk_dither_set_common`; MT6785 BPC selection/format flags not provided by dedicated data. |

### Intermediate PQ blocks missing natively

Vendor `ddp_info.c` makes COLOR0/CCORR0/AAL0/GAMMA0/POSTMASK/DITHER0/DSI0 chain connectable for primary display, but native tree has only OVL0, RDMA0, COLOR0, DSI0 and generic DITHER helpers. There is no MT6785-adapted dedicated CCORR/AAL/GAMMA/POSTMASK driver/data here; `mtk_disp_ccorr.c`/`mtk_disp_aal.c`/`mtk_disp_gamma.c` carry other SoC data only. Consequently the full vendor chain cannot be declared as an active native pipeline yet. Adding only a dither compatible does not make it probeable: OF alias lives in `mtk_ddp_comp_dt_ids` (component lookup) while no driver registers a `mediatek,mt6785-disp-dither` device. The safe current path stays `OVL0 -> RDMA0 -> DSI0`.

## 3. P6 code delta in common (uncommitted; build-only)

- `mtk_disp_color.c`: existing MT6785 offset data and OF match for the committed COLOR0 support. +8 lines.
- `mtk_drm_drv.c`: recognize `mediatek,mt6785-disp-color` and `mediatek,mt6785-disp-dither` in `mtk_ddp_comp_dt_ids`; expand comment around reduced active path. +11/-2 lines.
- Total 2 files changed, 17 insertions(+), 2 deletions(-). No Kconfig/defconfig/normal-image changes; no commit made by P6.
- Evidence for both objects and all sibling DRM objects: [object_compile.log](object_compile.log). No runtime probe evidence.
