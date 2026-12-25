# P6 — MT6785 native DRM/KMS build-only evidence summary

`WS=/home/Fog/projects/begonia-gki-5.15`, `common=WS/sources/gki/common`. All P6 deliverables live under `WS/evidence/p3c28/p6_drm/`. **Offline build-only; native DRM is not installed into the normal diagnostic image, simpledrm remains its display route.** No full kernel/vmlinux build; no hardware probe/power-on test; no Kconfig, defconfig, arch DTS, docs, patches, scripts, workflow, or outer WS repo commit.

## Files changed in `common` (uncommitted; exactly P6-owned diff below)

| File | Change | LOC |
|---|---|---:|
| `common/drivers/gpu/drm/mediatek/mtk_disp_color.c` | add vendor-derived `DISP_COLOR_START_MT6785=0x0c00`, `mt6785_color_driver_data`, OF match `mediatek,mt6785-disp-color` | +8 / -0 |
| `common/drivers/gpu/drm/mediatek/mtk_drm_drv.c` | expand MT6785 fixed-chain comment; map `mediatek,mt6785-disp-color` → `MTK_DISP_COLOR` and `mediatek,mt6785-disp-dither` → `MTK_DISP_DITHER` in component DT ids | +9 / -2 |

**Total 2 files, +17/-2 (19 changed lines).** No new `.c` file. `mtk-mmsys.c`, `mtk-mutex.c`, `mtk-smi.c`, `mtk_iommu.c`, `mtk_dsi.c`, `mtk_disp_ovl.c`, `mtk_disp_rdma.c`, `mtk-mipi-dsi-mt6785.c`, panel/backlight drivers were already present/committed from prior work; P6 did not duplicate or delete them. `git status` is a shared, concurrently edited worktree (HEAD/time and unrelated files differ); the two-row diff above is P6's own output and was re-read before delivery. Do not commit P6 changes without lead review. No vendor tree/reference files were modified.

## Deliverables

| File | Contents |
|---|---|
| [mmsys_routing.md](mmsys_routing.md) | vendor `ddp_path.c`/`ddp_reg_mmsys.h` route proof, in-tree routing table/register fields, fixed PQ chain gap |
| [mutex_ddp.md](mutex_ddp.md) | vendor mutex module-bit/SOF/EOF proof, native mt6785 table audit, ADD_VIRTUAL no-op behavior |
| [smi_larb_iommu_cmdq.md](smi_larb_iommu_cmdq.md) | real vendor display SMI port map, native SMI/IOMMU data, GCE binding gap and proposed client windows |
| [dsi_dphy_panel_backlight.md](dsi_dphy_panel_backlight.md) | native DSI0/MT6785 D-PHY dependencies, live FDT gaps, CSOT vs Tianma identity, LM36273/LM36274 register/model/DT comparison |
| `dts/` | five proposed fragment/wrapper sources, cpp preprocessed output, compiled DTB, [compile.log](dts/compile.log) |
| [object_compile.log](object_compile.log) | exact toolchain/flags source, per-object results, partial-link result and limits; raw make log `object_compile_raw_v1.log` beside it |
| `link/p6_drm_mediatek.partial.o` | standalone `ld.lld -r` relocatable archive, not a `.ko`/not linked into vmlinux |

## Evidence classification: real vendor vs template/proposed

| Area | Real vendor / repository evidence | Template, inferred, or UNVERIFIED |
|---|---|---|
| MMSYS route table | All entries in `mt6785_mmsys_routing_table[]` are backed by vendor `mt6785/dispsys/ddp_path.c` + `ddp_reg_mmsys.h`: OVL0 out RDMA0 (0xf08 bit0) + PATH0 select OVL0 (0xf74); RDMA0 output via RDMA_VIRTUAL0 select RDMA0/COLOR0/DSI0 (0xf40/f44/f8c); DITHER0 out DSI0 (0xf00 bit0) + DSI0 select DITHER0. No MMSYS row needs template-UNVERIFIED. | Modeling RDMA0→COLOR0 directly collapses vendor RDMA0→RDMA_VIRTUAL0→COLOR0 because native lacks RDMA_VIRTUAL0 component. Vendor fixed chain `COLOR0→CCORR0→AAL0→GAMMA0→POSTMASK→DITHER0` has no native adapted drivers; no invented COLOR0→DITHER0 mux was added. |
| DISP_MUTEX | mt6785 module bits RDMA0=0,RDMA1=1,OVL0=9,OVL0_2L=10,OVL1_2L=11,WDMA0=12,COLOR0=13,CCORR0=14,AAL0=15,GAMMA0=16,DITHER0=17,PWM0=18; MOD0=0x30, SOF=0x2c; DSI0 SOF source select1 + EOF_FROM_DSI0 bit6 = `(1<<0)\|(1<<6)`; vendor `ddp_mutex.c`/`ddp_reg_mutex.h` prove them. | Source register `no_clk=true` is native driver behavior, not a claim all vendor clocks absent. Runtime programming unverified. |
| OVL/RDMA/COLOR/DITHER data | OVL `addr=MT8173, gmc_bits=10, layer_nr=4, smi_id_en=true` based vendor MT6785 OVL layer stride/base/GMC fields and vendor SMI-ID enable; RDMA `fifo_size=1536` based vendor golden-setting `is_wrot_sram=0`; COLOR offset 0xc00 vendor `ddp_reg_pq.h`. This tree's OVL data has no `fmt_support` field; RDMA data only `fifo_size`, no format/size flags. | OVL `fmt_rgb565_is_0=true` encoding follows upstream 8173/8183 template, not explicitly vendor-proven → template-derived. COLOR match and wrapper valid compile but not runtime. DITHER `mediatek,mt6785-disp-dither` has only DT-id alias + generic DDP ops, **no platform driver/of_match/GAMMA MT6785 data**, so functional registration is a binding gap. Full CCORR/AAL/GAMMA/POSTMASK not implemented by P6. |
| SMI / LARB | Vendor `smi_port.h`: 8 LARBs counts 9,14,12,19,3,26,31,5; display ports L0 p0 POSTMASK0, p1 OVL0_HDR, p3 OVL0, p6 RDMA0, p7 WDMA0; L1 p0 OVL0_2L_HDR,p2 OVL0_2L,p3 OVL1_2L,p4 RDMA1,p7..11 MDP. Native prior data GEN2 callbacks, no direct-to-common mask. | Native table has no per-port enumeration, only DT iommus-driven generic GEN2 enable; proposed iommu cell args are vendor `(larb,port)` pairs encoded as proposal. `bus_sel=0`/no GALS models absence from native data, not hardware absence; runtime enable/resume untested. |
| IOMMU | Vendor initializer/register comments basis for GEN1 invalidate selector 0x038, out-order write/throttle/35-bit PTE flags and comm→physical larb remap. | Native `mt6785_data` prior work includes inferred flags/single domain and lacks RESET_AXI deliberately; not exercised. Vendor TF_ID numeric encoding differs from generic native cell encoding; equivalence not proven. Fragment lists only display larb0/1, full integration would need all IOMMU dependencies. |
| CMDQ/GCE | Live FDT vendor native-shape GCE node at 0x10228000+0x4000 IRQ SPI185 `mediatek,mt6785-gce`, GIC/GCE clocks IDs9/25; vendor driver maps MT6785 to v4 class (24 threads,shift3,control_by_sw=false). Timer checked vendor clock gates. | In-tree `mtk-cmdq-mailbox.c` has **no mt6785 of_match**, so node cannot probe; driver/Kconfig not changed. No vendor per-client `gce-client-reg` table exists; proposed window offsets are derived from vendor base windows (indexes1/2/3) + client address arithmetic → template-shaped proposal/UNVERIFIED. Mutex not assigned generic gce-client-reg. |
| DSI/D-PHY | Native DSI/PHY code already in tree; real addresses/size/IRQ from live FDT (`mipi_tx0@11e50000`, `dsi0@14014000` SPI260, GIC low). Native D-PHY constants/probe require 26MHz APLL ref, `clock-output-names`, #clock-cells/#phy-cells0. | Live nodes use old vendor compat/no clocks/no phys/no graph; native bindings `mediatek,mt6785-dsi`/`mediatek,mt6785-mipi-tx` and graph properties in P6 fragments are compile-valid proposals, not live hardware proof. PHY/DSI output timings, power/regulators/MTCMOS unvalidated. |
| Panel | Earlier decoded target LK ATAG: **CSOT NT36672A** `csot_fhd_nt36672a_dsi_vdo_lcm_drv`, 1080×2340 4-lane sync-pulse RGB888 ~60Hz. Vendor defconfig also builds Tianma and EBBG FT8719 alternates; both vendor CSOT/Tianma share ID 0xf5/version0x81 but init/control differ. | In-tree `panel-csot-nt36672a.c` matches `csot,fhd-nt36672a-vdo`; upstream `panel-novatek-nt36672a.c` matches `tianma,fhd-video` but targets other Tianma panels. Both were already in tree; P6 added none. Real board binding/DT panel/reset/regulator and D-PHY rate still unverified. |
| LM36273 vs LM36274 | Vendor/live target only LM36273 at I2C 0x11 lowercase `mediatek,i2c_lcd_bias`. Native `lm36273_bl.c` matches it (plus uppercase/ti alias); vendor-derived register writes BC1=0x60,BC2=0x85,BOOST=0x24,VPOS/VNEG=0x1e,BIAS_CONF1 0x9c→0x9e enable, BB LSB/MSB remap, BL_EN=0x17/0x00 + BC2=0xcd first enable. | In-tree LM36274 is upstream TI LMU MFD-backed LED-class driver (`ti,lm36274` parent, `ti,lm36274-backlight` child) using regmap 8/8, per-string enable bits/BIT4, TI resource/brightness helpers; zero vendor LM36274 references. Addresses overlap 0x01..0x0e but drivers/values/architecture differ; not drop-in substitute. No LM36274 enabled/added; hardware behavior of native LM36273 untested. |

## 9. DTS fragments and compile result

Proposed sources live only in `WS/evidence/p3c28/p6_drm/dts/` (not `arch/arm64/boot/dts`): `p6_mt6785_smi_iommu.dtsi` (SMI common, larb0/1, IOMMU), `p6_mt6785_cmdq_gce.dtsi` (GCE), `p6_mt6785_mmsys_display.dtsi` (mmsys override properties through `p6_mt6785_mmsys_override.dtsi`, mipi_tx0, ovl0, rdma0, color0, dither0, dsi0, mutex; of_graph endpoints OVL0→RDMA0→COLOR0→DITHER0→DSI0, panel endpoint intentionally unwired), wrapper `p6_mt6785_native_drm.dts` includes real in-tree `mt6785.dtsi` for providers and compiles all fragments together. New hardware nodes default `status="disabled"`; no live/in-tree DTS was changed installed or built into image. GCE client regs are proposal/UNVERIFIED as stated above.

Tools from WS toolchain: `/usr/bin/cpp` (13.3.0), `/usr/bin/dtc` (DTC 1.7.0); same cpp flags as `WS/scripts/ci_dts_check.sh` with include paths `-I include -I arch/arm64/boot/dts -I arch/arm64/boot/dts/mediatek -I <evidence/dts> -nostdinc -undef -D__DTS__ -x assembler-with-cpp`. Final commands:
```
cpp ... $dst/p6_mt6785_native_drm.dts -o $dst/p6_mt6785_native_drm.pp.dts   # rc 0
dtc -I dts -O dtb -o $dst/p6_mt6785_native_drm.dtb $dst/p6_mt6785_native_drm.pp.dts  # rc 0, stderr empty
dtc -I dtb -O dts p6_mt6785_native_drm.dtb -o /tmp/p6_roundtrip.dts          # rc 0, stderr empty
```
Result **PASS syntax/roundtrip**, DTB 13,592 B. First attempts exposed plain top-level nodes after root close and properties after subnodes; fixed by nesting inside root append and ordering scalars before ports; single-port nodes simplified to remove graph_child_address warnings. Full iteration/errors in [dts/compile.log](dts/compile.log); final dtc has zero warnings. Roundtrip shows 12 new disabled nodes plus enabled in-tree mmsys_config augmented with native compatible/properties, and graph phandle to mipi_tx resolved. This is syntax only, **not proof of probe/power/clock/IOMMU/panel bind**.

## 10. Arm64 object compile and standalone partial link

From `WS/sources/gki/common`, PATH prepends `WS/sources/gki/prebuilts/clang/host/linux-x86/clang-r487747c/bin` and `WS/sources/gki/build-tools/linux-x86/bin`; Android clang 17.0.2 (r487747c), LLD 17.0.2. Kernel Kbuild generated `.cmd` flags under `O=/tmp/p6_drm_out` (arm64, LLVM=1, -nostdinc, kernel includes, clang isystem resource include etc.).

```
make O=/tmp/p6_drm_out ARCH=arm64 CC=clang LLVM=1 V=1 -j4 drivers/gpu/drm/mediatek/ > /tmp/p6_make_drm.log 2>&1
# rc=0, 110 log lines; 13 objects
make O=/tmp/p6_drm_out ARCH=arm64 CC=clang LLVM=1 V=1 -j4 drivers/soc/mediatek/mtk-mmsys.o
# rc=0, mtk-mmsys.o 103,824 B (compiled separately, not in 13-object link)
ld.lld -r -o /tmp/p6_drm_partial.o <13 mediatek DRM objects> > /tmp/p6_link.log 2>&1
# rc=0, log 0 bytes; output 5,400,184 B ELF64 relocatable ARM aarch64 with debug_info not stripped
```
13 succeeded objects: `mtk_disp_aal.o` 261600, `mtk_disp_ccorr.o` 262664, `mtk_disp_color.o` 260844, `mtk_disp_gamma.o` 267668, `mtk_disp_ovl.o` 285924, `mtk_disp_rdma.o` 279888, `mtk_dpi.o` 365148, `mtk_drm_crtc.o` 353312, `mtk_drm_ddp_comp.o` 292848, `mtk_drm_drv.o` 341476, `mtk_drm_gem.o` 180980, `mtk_drm_plane.o` 281416, `mtk_dsi.o` 394968 bytes. Partial archive: 613 defined / 184 undefined symbols (expected, unlinked kernel API references; not a loadable `.ko`, not inserted into vmlinux). Raw log `object_compile_raw_v1.log`; archive `link/p6_drm_mediatek.partial.o`. Compile/link establish syntax/type/intra-set relocatability only.

## Open risks / recommended next gates

1. **Build evidence ≠ hardware bring-up.** No native route probe, clock enable, MTCMOS/power-domain, SMI/IOMMU translation, mutex SOF handshake, CMDQ/GCE polling, D-PHY PLL lock, DSI panel init or backlight was tested. Normal image deliberately still uses simpledrm; keep native bits out of it until guarded experiments.
2. **PQ chain incomplete.** Active `mt6785_mtk_ddp_main[]` remains OVL0→RDMA0→DSI0. Adding `mediatek,mt6785-disp-dither` alias without a dedicated probe driver will not instantiate DITHER; COLOR match alone cannot bridge missing CCORR0/AAL0/GAMMA0/POSTMASK fixed chain. Do not insert COLOR/DITHER mid-chain or write a fictitious direct mux.
3. **CMDQ/GCE cannot bind**: native driver lacks `mediatek,mt6785-gce` match for v4 data. GCE client window indexes/offsets are derived proposals; no runtime CMDQ validation. Also SMI GEN2/IOMMU flags prior work need silicon validation.
4. **DT integration must be deliberate**: fragments are standalone build-only proposals; GCE/IOMMU full dependency graph incomplete (all eight LARBs, clocks/power), native DSI/PHY panel endpoint/backlight link absent. Live FDT uses old vendor compatibles/properties and cannot bind new stack unchanged.
5. **Panel/backlight**: observed target is CSOT NT36672A; do not substitute Tianma driver on CSOT. Existing CSOT driver uses derived mode bitrate (~1036 Mbps) vs vendor 553 PLL clock (1106 Mbps/lane); vendor fixed init/timing and GPIO/bias sequencing need board-level validation. Native LM36273 matches live lowercase compatible but hardware register timing/voltage rails unverified; LM36274 is a different upstream MFD LED model and was not added.
