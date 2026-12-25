# MT6785 SMI / LARB / IOMMU / CMDQ-GCE evidence (P6, build-only)

`WS = /home/Fog/projects/begonia-gki-5.15`, `common = WS/sources/gki/common`.
P6 did **not** add or delete SMI/IOMMU/GCE driver code: the SMI and IOMMU platform data below was already present from prior bring-up (patch 0035 / 0042 lineage). This file records consistency checks, vendor port data that is not represented by native per-SoC tables, and the CMDQ binding gap. Nothing here was boot-tested.

## 1. SMI / LARB: real vendor map, native representation

Vendor authority: `WS/sources/ref/xiaomi-begonia-dev_aosp-13/drivers/misc/mediatek/smi/mt6785/smi_port.h:17-51`. Live FDT nodes: `WS/evidence/p3c28/p4_regulator/live_fdt.dts` (`smi_larb0@14017000`, `smi_larb1@14018000`, `smi_common@14019000`).

| Vendor LARB | Port count | Domain comment | Vendor `SMI_LARB_L1ARB` |
|---:|---:|---|---|
| 0 | 9 | SYS_DIS | 0 |
| 1 | 14 | SYS_DIS | 1 |
| 2 | 12 | SYS_VDE | 2 |
| 3 | 19 | SYS_VEN | 3 |
| 4 | 3 | SYS_ISP | `SMI_COMM_MASTER_NUM` (8, no L1ARB) |
| 5 | 26 | SYS_ISP | 4 |
| 6 | 31 | SYS_CAM | 7 |
| 7 | 5 | SYS_CAM | `SMI_COMM_MASTER_NUM` (8) |

`SMI_LARB_NUM=8`; vendor `SMI_COMM_BUS_SEL={0,1,1,0,1,1,1,1}` and `SMI_LARB_PORT_ID(l,p)=((l)<<16)|(p&0xffff)` (`smi_port.h:18-38`). The source also lists camera/vdec/venc/MDP clients beyond display; they are not needed for the display-only native path and are not duplicated here. MT6785 **display** ports (the complete named display subset at `:39-51`) are:

| Vendor macro | LARB, port | Vendor pipe / consumer | Native fragment consumer |
|---|---|---:|---|
| `SMI_DISP_POSTMASK0` | 0, 0 | fixed PQ tail POSTMASK0 write | no native POSTMASK driver; table only |
| `SMI_DISP_OVL0_HDR` | 0, 1 | OVL0 header | no separate native HDR pipe modeled |
| `SMI_DISP_OVL0` | 0, 3 | OVL0 pixel read | `ovl0` proposed `iommus` / larb0 |
| `SMI_DISP_RDMA0` | 0, 6 | RDMA0 memory read | `rdma0` proposed `iommus` / larb0 |
| `SMI_DISP_WDMA0` | 0, 7 | WDMA0 write | not in proposed active path |
| `SMI_DISP_OVL0_2L_HDR` | 1, 0 | OVL0_2L header | not in proposed active path |
| `SMI_DISP_OVL0_2L` | 1, 2 | OVL0_2L pixel read | not in proposed active path |
| `SMI_DISP_OVL1_2L` | 1, 3 | OVL1_2L | not in proposed active path |
| `SMI_DISP_RDMA1` | 1, 4 | RDMA1 | not in proposed active path |
| `SMI_MDP_RDMA0` | 1, 7 | MDP_RDMA0 | not display KMS path |
| `SMI_MDP_RDMA1` | 1, 8 | MDP_RDMA1 | not display KMS path |
| `SMI_MDP_WROT0_R` | 1, 9 | MDP_WROT0_R | not display KMS path |
| `SMI_MDP_WROT1_R` | 1, 11 | MDP_WROT1_R | not display KMS path |

Other LARB0/1 port indices up to their counts (e.g. 0,2,4,5,8; 1,5,6,10,12,13) have no named display client in the cited display subset and are not assigned invented names.

### Native `mtk-smi.c` (already committed, unchanged by P6)

- LARB driver data `mtk_smi_larb_mt6785` at `common/drivers/memory/mtk-smi.c:283-292`: `.config_port = mtk_smi_larb_config_port_gen2_general`, `.larb_direct_to_common_mask = 0`. OF id `mediatek,mt6785-smi-larb` at `:324-326`.
- Common data `mtk_smi_common_mt6785` at `:474-484`: `.gen = MTK_SMI_GEN2`, `.has_gals = false`, `.bus_sel = 0`. OF id `mediatek,mt6785-smi-common` follows in `mtk_smi_common_of_ids` (near `:516-518`).
- Native probe requests clocks named `apb`, `smi`; GALS clocks are optional and this data does not model them (`has_gals=false`). MT6785 MMSYS provides gates `MMSYS_SMI_COMMON=1`, `MMSYS_SMI_LARB0=2`, `MMSYS_SMI_LARB1=3` (`include/dt-bindings/clock/mt6785-clk.h:347-349`); only LARB0/1 are display-domain. Non-display LARBs use other subsystem gates/providers and are left out of the proposed display fragment.
- There is **no per-port `larb_common` table** in native `mtk-smi.c`: unlike older SoCs, native does not encode this vendor port list. It enables ports from DT `iommus` arguments using the generic GEN2 enable word. Vendor comment basis in-tree `:283-288`: vendor `smi_reg.h`/`smi_drv.c` `NON_SEC_CON(port)=0x380+port*4`.
- Evidence classification: GEN2/port-enable register basis and LARB count are real vendor; `gen2_general` callback reuse mirrors upstream generic code and `larb_direct_to_common_mask=0` is vendor/NativeConfig. `bus_sel=0` means "leave bootloader-programmed routing", **not** that hardware has no bus-select. No native `mt6795`-style direct-to-common assumptions were copied. Runtime port enablement and resume preservation unvalidated.

## 2. IOMMU (`mtk_iommu.c`: real vendor-backed platform data, not executed)

Native data `mt6785_data` at `common/drivers/iommu/mtk_iommu.c:1106-1132`, OF match `mediatek,mt6785-m4u` at `:1134-1143`; enum `M4U_MT6785` in `include/soc/mediatek/mtk-iommu.h`. Vendor basis (comments in tree): `WS/sources/ref/begonia-dev_14.0/drivers/misc/mediatek/include/mt-plat/mt6785/include/mach/mt_iommu_port.h` / `mt_iommu_plat.h`, vendor `drivers/iommu/mtk_iommu_v2.c`. Vendor live FDT `m4u@10220000` is `mediatek,mm_m4u`, reg `0x10220000+0x1000`, IRQ `GIC_SPI 187` low-level, `#iommu-cells=1`.

| Native field | Value | Meaning / evidence |
|---|---|---|
| `m4u_plat` | `M4U_MT6785` | MT6785-specific native hooks |
| `flags` | `HAS_SUB_COMM \| OUT_ORDER_WR_EN \| WR_THROT_EN \| PGTABLE_PA_35_EN` | `OUT_ORDER_WR_EN`: clear IN_ORDER_WR_EN in MISC_CTRL; `WR_THROT_EN`: throttle disable=0 in WR_LEN_CTRL; 35-bit page table programming. `RESET_AXI` deliberately absent to preserve vendor MISC_CTRL coherence bits. Some flag choices are conservative implementation inferred from vendor register touches, not runtime proof. |
| `inv_sel_reg` | `REG_MMU_INV_SEL_GEN1` (offset `0x038`) | GEN1 invalidate selector per vendor initializer |
| `iova_region`, `iova_region_nr` | `single_domain` | one display/MM IOMMU domain model; vendor multi-domain/secure behavior not claimed |
| `larbid_remap` | `{{0},{1},{2},{3},{5},{0},{7},{6}}` | in-tree comment `:1106-1113`: fault ID 10-bit TF_ID, TF_LARB bits[13:7], port bits[6:2]; decode COMM=[11:9], SUB=[8:7], then comm→physical larb `0→0,1→1,2→2,3→3,4→5,6→7,7→6`; array entry for common index5 is 0/dummy because populated ports have no nonzero SUB. Vendor TF_LARB values L0..L6 = 0,4,8,12,0(dummy L4),16,28; CCU larb7=24. LARB8+ belong other M4U instance. |

Vendor TF_LARB/TF port encoding in `mt_iommu_port.h` is **not identical** to the generic native `MTK_M4U_ID(larb,port)` DT cell encoding; native driver remaps. This report does not claim vendor numeric IOMMU port IDs were proven equivalent one-for-one. Native SMI counts differ from vendor MT6785 `SMI_LARB0_PORT_NUM=9` etc.; do not transplant the `mtk_iommu.c` per-port table from another SoC. P6's proposed fragments use `MTK_M4U_ID(larb,port)` with vendor display `(larb,port)` pairs only as an explicitly unvalidated DT proposal.

Binding gap: `Documentation/devicetree/bindings/iommu/mediatek,iommu.yaml` compatible enum is not updated for MT6785 even though driver matches. Proposed fragment `iommu@10220000` is `status="disabled"`, reg/IRQ from live FDT, lists only display `larb0,larb1`; full integration must supply all eight ordered LARBs, clocks (`bclk`), power/MTCMOS dependencies absent in this tree. Probe and translation untested.

## 3. CMDQ / GCE

### Driver state / gap

- Live FDT already contains `gce_mbox@10228000` with `compatible="mediatek,mt6785-gce"`, reg `0x10228000+0x4000`, IRQ `GIC_SPI 185`, `#mbox-cells=3`, `#gce-event-cells=1`, `#gce-subsys-cells=2`, clocks `<infracfg_ao 9,25>` names `gce`,`gce-timer`; it also carries an older vendor GCE node at same address (`mediatek,gce`).
- In-tree `common/drivers/mailbox/mtk-cmdq-mailbox.c:673-680` `cmdq_of_ids[]` lists only `mediatek,mt8173-gce`→v2, `mediatek,mt8183-gce`→v3, `mediatek,mt6779-gce`→v4, `mediatek,mt8192-gce`→v5, `mediatek,mt8195-gce`→v6. **No `mediatek,mt6785-gce` entry exists.**
- Vendor `WS/sources/ref/xiaomi-begonia-dev_aosp-13/drivers/misc/mediatek/mailbox/mtk-cmdq-mailbox.c` (mt6785 branch around line 1889; lineage-24 branch around 2054) matches MT6785 to `gce_plat_v4`: 24 threads, 3-bit shift, `control_by_sw=false`, one GCE. Native v4 table is `mt6779` and structurally same class, but adding missing compatible/driver enable is future work outside P6's build-only change set. Native Kconfig/defconfig was not changed and the normal diagnostic image is untouched. `mtk-cmdq-helper.c` API exists in tree but no MT6785 GCE binds now.
- Clock macro names confirmed: `INFRACFG_AO_GCE_CG=9`, `INFRACFG_AO_GCE_26M_CG=25` (`include/dt-bindings/clock/mt6785-clk.h:224,240`); numeric IDs match live FDT 9/25.

### Vendor GCE address windows → proposed native client-reg offsets

Vendor aosp-13 `mt6785.dts` GCE node (`gce@10228000`, around lines 1659-1693) describes windows to CMDQ subsys indexes: `mmsys_config_base=<0x14000000, index1, ...>` (0x1000), `disp_dither_base=<0x14010000,index2,...>` (0x1000), `mm_na_base=<0x14020000,index3,...>` plus `disp_mutex_reg=<0x14016000,0x1000>` special. Vendor `drivers/misc/mediatek/mdp/cmdq_subsys_common.[ch]` enum/group lists G3D=0, MMSYS_CONFIG=1, DISP_DITHER=2, NA=3, IMGSYS=4 etc; group `"MMSYS"` maps those mmsys/disp_dither/mm_na bases. Vendor GCE bound is legacy not native mailbox.

Native format `Documentation/devicetree/bindings/mailbox/mtk-gce.txt:28-45`: `mediatek,gce-client-reg = <&gce subsys_number start_offset size>`; `common/drivers/soc/mediatek/mtk-cmdq-helper.c` `cmdq_dev_get_client_reg()` parses `"mediatek,gce-client-reg"` with `of_parse_phandle_with_fixed_args(..., 3, idx, ...)`, casts first to `u8 subsys`, stores `(u16)offset`, `(u16)size`; absent property is tolerated with debug message. Upstream `mt6779-gce.h` names `SUBSYS_1400XXXX=1`, `SUBSYS_1401XXXX=2`, `SUBSYS_1402XXXX=3`. MT6785 has no in-tree `dt-bindings/gce/mt6785-gce.h`; fragments use local `P6_GCE_SUBSYS_*` numeric defines.

Client addresses are from vendor/live FDT display nodes; offsets for windows 1/2/3 are **derived by base arithmetic inside the vendor-declared windows**, not read from a vendor per-client `gce-client-reg` table (old vendor bind does not use that property). They are MEDIATEK template-shaped proposals, not runtime-proven CMDQ clients:

| Display client | Vendor/live FDT reg base | Window | Subsys index | Offset in window | Proposed size | In P6 fragment? |
|---|---:|---|---:|---:|---:|---|
| mmsys_config / MMSYS | 0x14000000 | `mmsys_config_base` | 1 | 0x0000 | 0x1000 | override on mmsys node |
| OVL0 | 0x14008000 | mmsys | 1 | 0x8000 | 0x1000 | ovl0 `mediatek,gce-client-reg` |
| OVL0_2L | 0x14009000 | mmsys | 1 | 0x9000 | 0x1000 | not included |
| OVL1_2L | 0x1400a000 | mmsys | 1 | 0xa000 | 0x1000 | not included |
| RDMA0 | 0x1400b000 | mmsys | 1 | 0xb000 | 0x1000 | rdma0 |
| RDMA1 | 0x1400c000 | mmsys | 1 | 0xc000 | 0x1000 | not included |
| WDMA0 | 0x1400d000 | mmsys | 1 | 0xd000 | 0x1000 | not included |
| COLOR0 | 0x1400e000 | mmsys | 1 | 0xe000 | 0x1000 | color0 |
| CCORR0 | 0x1400f000 | mmsys | 1 | 0xf000 | 0x1000 | no native driver included |
| AAL0 | 0x14010000 | `disp_dither_base` | 2 | 0x0000 | 0x1000 | not included |
| GAMMA0 | 0x14011000 | disp_dither | 2 | 0x1000 | 0x1000 | no native driver included |
| DITHER0 | 0x14012000 | disp_dither | 2 | 0x2000 | 0x1000 | dither0 |
| DSI_SPLIT | 0x14013000 | disp_dither | 2 | 0x3000 | 0x1000 | not included |
| DSI0 | 0x14014000 | disp_dither | 2 | 0x4000 | 0x1000 | dsi0 |
| DPI0 | 0x14015000 | disp_dither | 2 | 0x5000 | 0x1000 | not included |
| MUTEX0 | 0x14016000 | vendor special `disp_mutex_reg` | -- | -- | -- | **not** assigned generic client-reg; native mutex does not consume helper here |
| POSTMASK0 | 0x14021000 (vendor old node) | `mm_na_base` 0x14020000 | 3 | 0x1000 | 0x1000 | no native driver included |
| PWM0 | vendor infracfg PWM, not MMSYS window | -- | -- | -- | -- | no table row invented |

Vendor IRQ/reg cross-check for proposed nodes: OVL0 IRQ249, RDMA0 252, COLOR0 255, DITHER0 259, DSI0 260, MUTEX0 241, GCE185; all bases above exist in live FDT vendor nodes. These addresses are real hardware facts; **binding subindexes/offsets and hardware operation remain template/proposed**. GCE `status="disabled"` in `dts/p6_mt6785_cmdq_gce.dtsi`. No CMDQ runtime event/thread/command test was performed.

## 4. Cross-check with prior patches 0035 / 0042

- Patch 0035/committed bring-up contains SMI/IOMMU/MMSYS/mutex/DSI native pieces; P6 edited neither `mtk-smi.c`, `mtk_iommu.c` nor `mtk-mutex.c`. No duplicate vendor table was inserted into another file.
- Patch 0042 normalizes **vendor** DT data for a prior experimental native route (including differently numbered vendor/live nodes). P6 does not edit that patch and does not claim its synthetic route was proven. P6 fragments are separate offline proposals using live-FDT physical bases plus native `mediatek,mt6785-*` matches; normalize-vs-proposal naming differences must be reconciled by lead before any integration.
- See [dts/compile.log](dts/compile.log): cpp rc=0, dtc rc=0, no diagnostics, dtb→dts roundtrip rc=0. Syntax only.
