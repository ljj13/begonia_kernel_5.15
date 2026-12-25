# P4 — real regulator consumers on begonia (MT6785, 5.15.216)

Offline evidence only; no device was touched, no kernel was built. Paths below are
relative to the WS root `/home/Fog/projects/begonia-gki-5.15`; `common/` means
`sources/gki/common`. Prepared 2026-12-26.

## 1. Verdict and reproducibility

**Added consumer phandles: 0. Changed DTS/config/driver lines: 0.** Every reliable
supply relation already in the compiler output is kept unchanged. The remaining
driver lookups are optional or gated on properties absent from the raw vendor FDT;
CPU/GPU OPP and upstream MT6360 have no binding node in the common DTS at all.
Adding any of them would describe hardware the common tree does not bind, or would
create a consumer for a driver lookup that does not exist. No always-on property,
audit behaviour, boot command line or cpuidle setting was modified.

* **Raw live FDT (hardware dump, ground truth for vendor nodes/phandles):**
  `evidence/p3c28/p4_regulator/live_fdt.bin`, 252389 bytes, sha256
  `cb5a163aa9fb456736059766079b81242f3af4e04401a1c8117131d1ba57975a`.
  Provenance: the dump referenced at `docs/TASK_REPORT.md:368`; `/tmp/fdt_live.bin`
  was preserved here. `dtc 1.7.0 -I dtb -O dts live_fdt.bin` is stored verbatim as
  `live_fdt.dts`, sha256 `93657371a947479ae8ea72fd1892e0ddae9b89b4bf07fc0c380fd60a3435caff`.
  It is the raw vendor tree (root `compatible = "mediatek,MT6785"`), not a dump taken
  after `begonia_dt_compat.c` early fixups. Raw phandles are integer cells.
* **Compiled common DTS:** `scripts/ci_dts_check.sh` first compiles
  `arch/arm64/boot/dts/mediatek/mt6785-begonia.dts` with Ubuntu cpp 13.3.0
  (`-nostdinc -undef -D__DTS__ -x assembler-with-cpp`, include root/common DTS dirs)
  and `dtc -I dts -O dtb`. Baseline output `dts_before/mt6785-begonia.dtb`, 14486
  bytes, sha256 `32150709d151547c51eea3d5654042b0ba0e81dac56fdf13ce7382c35def71f4`,
  byte-identical to `artifacts/dist_p3c28_p0_stack_20261226_003735/mt6785-begonia.dtb`.
  `static_before.dts` is its decompile. The post-change build is separately stored
  as `dts_after/mt6785-begonia.dtb`; the bytes/hash and 2 relations are identical.
* **Counts are static DT supply relations**, not a claim that each consumer probed
  or enabled its rail. They are checked against decompiled DTBs by
  `tools/regulator_consumer_test` (`REGCONSUMERTEST_PASS`), which also runs the
  existing `tools/regulator_diag_test` (`REGTEST_PASS`). Host tests do not replace a
  device read of the new `/proc/begonia_regulator_diag` consumer list.

### Before / after table

| Plane | Registered / relations | Distinct consumer nodes | Distinct regulator rails | Source |
|---|---:|---:|---:|---|
| Last real-device regulator audit, `v21ra-control` (before) | `registered=44 always_on=1 consumers=0` | not reported per rail | not reported per rail | `docs/TASK_REPORT.md:2898-2900`, evidence below |
| Raw live vendor FDT (hardware reference) | 17 `*-supply` phandle relations | 6 | 5 (`vtp`, `vemc`, `VMCH`, `VMC`, `vcamio`) | `live_fdt.dts`, parsed by host oracle |
| Common begonia compiled DTB, before P4 | 2 relations (both `vemc`) | 2 (`/mmc@11230000`, `/ufshci@11270000`) | 1 (`ldo_vemc`) | `static_before.dts`, host oracle |
| Common begonia compiled DTB, after P4 | **2 relations (both `vemc`) — delta 0** | **2 — delta 0** | **1 — delta 0** | `dts_after/`, host oracle |
| New `/proc/begonia_regulator_diag` on a real device | **not captured; UNKNOWN** | not captured | not captured | `docs/TASK_REPORT.md:4358-4362,4409` explicitly says host regulator mock is not a device result; real registered-consumer readback remains open |

Real-device before evidence (old audit provider; verbatim lines are in the report):
`REG00 regulator core initialized registered=44 always_on=1 consumers=0 uptime=3568 ms`
(`always_on=1` is `regulator-dummy`); `REG02 late cleanup entered registered=44
uptime=33760 ms`; `REG07 late cleanup completed candidates=... disabled=0 failed=0
elapsed_ms=402 uptime=34166 ms`. This was a stable control run. The separately
recorded R3 `v21rs` run printed `registered=44 always_on=11 consumers=0` and hung;
it is not the baseline and its always-on changes are not reused. `p3c21_regulator_audit.json`
records `new_real_consumers_added: 0` for that earlier audit. §49.5
(`docs/TASK_REPORT.md:4358-4362`) states that actual relations must come from core
`rdev->consumer_list` and that the old static declaration counter is retained only
as a legacy field, **not a real registered-relation list**. Thus `consumers=0` is not
evidence that the two static `vemc` links do not exist; phase/timing (REG00 at
registration vs late init) and the counter semantics differ. Because P4 adds no
phandle, a future device run should still see the same two DT links, but P4 has no
real-device "after" count and claims none.

## 2. Comparison table by subsystem

The driver paths in this section are relative to `common/`. “Raw live” is always the
unmodified vendor dump; the runtime `begonia_dt_compat.c` changes are called out
explicitly and are not misreported as live phandles. All rows share the same
real-device status: the last audit has no per-consumer runtime list, so the “audit”
column states what was actually observed, never a fabricated success.

| Subsystem | DT node: raw live path, compatible, status, supplies | Common begonia DTS node and supplies | Driver `regulator_get*()` calls: file:line, supply, optional/mandatory, get/enable pattern | Runtime state in last real-device audit | Gap / decision / evidence class |
|---|---|---|---|---|---|
| **UFS host** | `/ufshci@11270000`, raw `mediatek,ufshci`, no `status` property (effective enabled), `vcc-supply = <0x58>` → `/pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vemc`, rail `vemc`. No other supply property. | `/ufshci@11270000`, `mediatek,mt8183-ufshci`, `status = "okay"`, existing `vcc-supply = <&mt_pmic_vemc_ldo_reg>` → `ldo_vemc`, `vemc` (`static_before.dts:774`). | `ufshcd-pltfrm.c:127-166` (`populate_vreg`) + `ufshcd.c:9068` `devm_regulator_get`; core populates `vdd-hba` (:182), `vcc` (:186), `vccq` (:190), `vccq2` (:194). All four use optional `phandle_exists`; absent logs `assuming enabled` (:140), returns NULL. `vcc` present and get/enabled by UFS core (`ufshcd.c:9004,9022`). MTK `ufs-mediatek.c:695` `devm_regulator_get_optional("dvfsrc-vcore")` only under `mediatek,ufs-boost-crypt` (:750-751); `:733 regulator_get("va09")` only under `mediatek,ufs-support-va09` (:753-754), then enable :562 / disable :574. `ufs_mtk_vreg_fix_vcc` :966 returns immediately with `vcc` already populated; vendor `vcc-opt*`/`vcc-ufs*` path not reached. | REG00/02/07 global only; no UFS relation reported by old provider. New proc not read on device. | **No add.** `vcc→vemc` is already present in common and live-backed. `vdd-hba/vccq/vccq2` have no supply prop in raw vendor or common, optional assuming-enabled; `dvfsrc-vcore`, `va09`, `vcc-opt*` are gated and the gating properties are absent. Evidence for existing vcc: live FDT + standard driver. Optional gaps: no live mapping. |
| **UFS PHY** | Same UFS parent `/ufshci@11270000`; raw live `phys` points to UFS PHY. No PHY supply prop appears in the 17-row raw list. | `ufsphy` node enabled, no supply property. | `drivers/phy/mediatek/phy-mtk-ufs.c` and `phy-mtk-mt6785.c` contain no regulator get call. | Not individually reported. | **No driver-side consumer exists; do not invent one.** No add. |
| **USB3 PHY / MTU3 controller wrapper** | `/mtu3_0@11200000`, raw `mediatek,mt6785-mtu3`, no `status` property, raw `dr_mode = "otg"`, **no** `vusb33-supply`, `va09-supply`, or `vbus-supply`. Associated raw `usb3_xhci@11200000` and `usbphy0@11E40000` also expose no supply. | No mtu3/USB node in common `mt6785.dtsi`; no static supply can be attached. | `drivers/phy/mediatek/phy-mtk-tphy.c` (and MT6785 USB2 PHY) has no regulator get. Supplies are consumed by glue `drivers/usb/mtu3/mtu3_plat.c`: `:242 devm_regulator_get(dev,"vusb33")` **mandatory**, enable :157, disable :197/:213; MT6785 `quirk` detected at :248, then `:255 devm_regulator_get(dev,"va09")` **mandatory**, enable :164, disable :195/:212 (non-MT6785 branch :261 optional). Host/OTG `:355 devm_regulator_get(dev,"vbus")` non-optional API, reached when `dr_mode != peripheral`; `mtu3_dr.c:105-121` enables/disables stored vbus. | Global REG00 only; no per-rails runtime list. USB runtime normalization exists in source, not proof of a successful probe in last audit. | **Runtime compat, not a static DT addition.** `begonia_dt_compat.c` `begonia_usb_normalize` (`CONFIG_BEGONIA_USB_DT_COMPAT`, `:1183,:1348`; config frozen `=y`) resolves vendor rails **by `regulator-name`** `vusb` and `va09` (:1283 lookup; :1365-1379 adds `vusb33-supply`; :1404-1417 adds `va09-supply`) on the live node only, and rewrites `dr_mode` to `peripheral` (:1391-1394), which takes the gadget-only early exit before the `vbus` lookup. So `vusb33`/`va09` are real mandatory upstream glues with vendor rail-name evidence, handled at runtime compat layer; no raw live phandle and no common DTS node. `vbus` has no live phandle/evidence for this port and is skipped in normalized peripheral mode. |
| **SPI touch (Novatek)** | `/spi5@11019000`, `mediatek,mt6765-spi`, no `status`, no supplies. Child `/spi5@11019000/touch_spi@0`, `xiaomi,spi-for-tp`, `status = "ok"`, no supply props. Vendor root `/ts_novatek`, `novatek,NVT-ts-spi`, `status = "ok"`, no supply props. | No SPI or touch nodes in common `mt6785.dtsi` / begonia DTS. | `drivers/input/touchscreen/novatek/nvt_ts_spi.c:1143-1172 nvt_get_regulator`: `:1150 devm_regulator_get_optional(ts->dev,name)`; `-ENODEV` returns 0 :1155; `regulator_enable` :1161; `devm_add_action_or_reset` :1167 with disable action :1136-1141. Probe common sets `ts->dev=dev` :1479 and calls parse :1505; lookups `"vddi"` :1611 and `"avdd"` :1616. `ts->dev` is the bound SPI child (`xiaomi,spi-for-tp` match :1908-1913); root `/ts_novatek` is used only for config properties. | Optional handles absent read as no handle; old REG00 cannot show them. No touch-specific post-P4 runtime evidence. | **Driver-side gap, no add.** Both optional names absent from bound raw node and its root; driver explicitly tolerates `-ENODEV`, diagnostics record T09 optional handles. Raw vendor touch paths use Goodix `vtouch-supply→vtp` and camera has separate rails; our Novatek driver never looks up `vtouch`, so copying Goodix property names onto Novatek would be fake. Existing hardware mappings live-backed but for other consumers. |
| **I2C buses** | 11 raw nodes with `compatible = "mediatek,i2c"` (`i2c0`–`i2c9` at 0x11007000 etc. plus `/i2c@1401e000`), none has a `*-supply` or `vbus-supply`. I2C child supplies belong to touch/camera (counted in those rows), not to the bus controller. | No `i2c-mt65xx` controller nodes in common DTS. | `drivers/i2c/busses/i2c-mt65xx.c:1264 devm_regulator_get_optional(&pdev->dev,"vbus")`; `-ENODEV` cleared to NULL :1265-1267. Only reference in this driver is storing `adap.bus_regulator`; no enable/disable call in this file. | Not reported; optional bus recovery supply not present. | **No evidence and no consumer enable; no add.** Optional I2C bus-recovery `vbus` is a driver/DT gap only. |
| **MT6360 PMIC/LDO** | Three raw vendor root blocks: `mt6360_pmu_dts` (`status="ok"`), `mt6360_pmic_dts` (`status="ok"`, buck1 VMDLA, buck2 VDRAM1, ldo6 VMDDR, ldo7 VDRAM2), `mt6360_ldo_dts` (`status="ok"`, ldo1 VFP phandle 0x151, ldo2 vtp 0x152, ldo3 VMC 0x5f, ldo5 VMCH 0x5e). No parent `vin*` phandle prop. Existing raw consumers: vtp 3 relations (two Goodix nodes + one camera), VMCH one `/msdc@11240000 vmmc`, VMC one `/msdc@11240000 vqmmc`; other vendor rails unconsumed in this dump. | No MT6360 MFD or rail nodes in common begonia DTS. | Upstream `mfd/mt6360-core.c:614-615` matches only `mediatek,mt6360`; cells :337-344, regulator cell by resource :343. `regulator/mt6360-regulator.c:322-331` descriptor has `.name`, `.supply_name`, `.regulators_node="regulator"`; rails :354-375 buck1/buck2/ldo6/ldo7/ldo1/ldo2/ldo3/ldo5. Parent supply lookup is via the MFD/regulator binding (`BUCK1_VIN`, `BUCK2_VIN`, `LDO_VIN1/2/3` in descriptor table), not a `regulator_get` in our board code. Our `drivers/power/supply/begonia_mt6360_vbus.c` is an I2C/regmap diagnostic only and has zero `regulator_*` references. | Frozen config `CONFIG_MFD_MT6360` not set and `CONFIG_REGULATOR_MT6360` not enabled; `BEGONIA_MT6360_VBUS=y` only. REG00 `registered=44` is not a vendor MT6360 MFD registration result. No MT6360 consumer relation read on device. | **Do not add fake parent supplies or a pseudo-consumer.** Live vendor layout uses `regulator-compatible`, uppercase rail names and root `mt6360_*_dts` blocks; it is not the upstream `mediatek,mt6360` + `regulator` child binding, and the driver is not built. This is a driver/node-model gap; existing vendor rails are hardware evidence only for vendor consumers, not for an upstream probe. |
| **RTC** | `/pwrap@1000d000/mt6359-pmic/mt6359_rtc`, raw `mediatek,mt6359-rtc`, no `status` (enabled), `interrupts=<0x40 0>`, `base=<0x580>`, phandle 0xe8, no supply props. | `mt6359_rtc` in `mt6359.dtsi` (compat `mediatek,mt6358-rtc` in compiled static DTS), no supplies. | `drivers/rtc/rtc-mt6397.c:342-348` matches mt6323/mt6358/mt6397 RTC; probe only allocates/registers RTC and threaded IRQ. Zero `regulator_*` calls in the file (host oracle negative check). | No RTC regulator relation expected or reported. | **No gap.** Internal PMIC RTC has no regulator consumer API; adding any supply would be invented. |
| **CPU power / cpufreq OPP** | Raw live CPU/OPP nodes expose none of `proc-supply`, `sram-supply`, `cpu-supply`; raw 17 rows confirm. | Common `mt6785.dtsi` has no CPU `operating-points-v2` / OPP voltage table and no supply phandle. MT6359 providers `vproc1/vproc2/vsram_proc1/vsram_proc2/vcore/vs1/vs2` all exist as rails (41/41 parity). | Generic `drivers/cpufreq/mediatek-cpufreq.c:343 regulator_get_optional(cpu_dev,"proc")`, `:357 regulator_get_exclusive(cpu_dev,"sram")`; OPP paths read voltage and call `regulator_set_voltage` (:125 etc), not this P4 adding an enable. Frozen `CONFIG_ARM_MEDIATEK_CPUFREQ` **not set**. `mediatek-cpufreq-hw.c=m`, probe `:283 devm_regulator_get(cpu_dev,"cpu")` per possible CPU (mandatory API); matches only `mediatek,cpufreq-hw` (:309-312), no such common/live node. | No CPU voltage/OPP relation in REG00 or later old audit lines. New proc not read. | **Driver/config/node port gap; no add.** No OPP table or evidence mapping consumer names to rails in raw live/common. Referenced alternative lineage DTS has only vendor `mediatek,scp_dvfs` `sshub-vcore-supply`/`sshub-vsram-supply` to extra SSHUB rails; those two rails are descriptors in `mt6359-regulator.c` (`buck_vcore_sshub` ~:540, `ldo_vsram_others_sshub` ~:699) but neither rail node exists in common dtsi nor raw live FDT, and no matching SCP DVFS driver is in 5.15. Not evidence to wire `proc/sram/cpu`. |
| **GPU power / devfreq OPP** | Raw live contains no GPU OPP table or `vgpu`/GPU supply prop. Provider rail `vgpu11` exists among 41, not a consumer. | No GPU/OPP nodes in common begonia DTS. | Only relevant upstream consumer in common tree is Panfrost: `drivers/gpu/drm/panfrost/panfrost_devfreq.c:104 devm_pm_opp_set_regulators(dev,pfdev->comp->supply_names)`, names set in `panfrost_drv.c:632-647`. OPP framework looks up regulators; no enable is done by this call. Frozen `CONFIG_DRM_PANFROST` **not set**; no driver added. | No GPU regulator/OPP relation reported; vendor GPU state not an upstream consumer result. | **Not enabled/no DT binding; driver-side future work, no add.** `mt6359-regulator.c` has no descriptor literally named `gpu`; actual rails are `vgpu11`, `vpu`, `vcore` etc. Do not invent `vgpu-supply`. |
| **MMC / legacy G08 dependency (scope check)** | `/msdc@11230000`, raw `mediatek,msdc`, `status="okay"`, only `vmmc-supply=<0x58>`→MT6359 `vemc`; `/msdc@11240000`, raw `mediatek,msdc`, okay, `vmmc-supply=<0x5e>`→MT6360 `ldo5` `VMCH`, `vqmmc-supply=<0x5f>`→MT6360 `ldo3` `VMC`. | `/mmc@11230000`, `mediatek,mt6785-mmc`, `status="disabled"`, existing `vmmc-supply=<&mt_pmic_vemc_ldo_reg>` only, no `vqmmc-supply`. No common msdc1 node. | `drivers/mmc/host/mtk-sd.c` relies on `mmc_regulator_get_supply(mmc)` :2640 for `vmmc/vqmmc`; uses `mmc_regulator_set_vqmmc` :1510-1517, `regulator_enable(vqmmc)` :1900-1905 and disable :1912-1914, vmmc OCR `mmc_regulator_set_ocr` :1889-1894/:1909-1910. | Gate G08 reports `status=disabled vmmc=yes vqmmc=no`, old EMMC criterion FAIL but topology UFS so non-blocking; unchanged before/after. REG00 global only. | **No add.** Raw vendor msdc0 has no `vqmmc-supply`; ARM SDHCI `vqmmc` optional. msdc1 vendor supplies exist only on a vendor node/driver not present in common; cannot copy onto absent/common msdc1. Existing msdc0 vmmc is live+common-backed `vemc`. |

### Driver-side gap summary (no invented consumers)

1. **Optional and absent in the actual bound node:** Novatek `vddi`/`avdd` (`-ENODEV`
   accepted); I2C `vbus` bus-recovery field; UFS core `vdd-hba/vccq/vccq2`.
2. **Property-gated or unused in this boot mode:** UFS `dvfsrc-vcore`, `va09`,
   `vcc-opt*`; MTU3 `vbus` is skipped because runtime compat sets peripheral mode.
3. **Runtime compatibility wiring, not a static addition:** MTU3 `vusb33`/`va09`
   injected into the raw vendor node by `begonia_usb_normalize` by rail name.
4. **Not built or not bound:** upstream MT6360 MFD/regulator, MediaTek CPU OPP
   cpufreq, Panfrost GPU OPP. Extra SSHUB rails are just unused provider descriptors.
5. **Already covered:** common `ufshci vcc` and legacy disabled `mmc vmmc`, both
   point to the same `ldo_vemc`; raw live also backs them. No new phandle is needed.

## 3. Machine-checked evidence tables

The host oracle reconciles these tables with fresh `dtc` decompiles. `phandle` is
the raw integer cell printed in hexadecimal for readability; regex cells in the
lookup table are literal Python regular expressions over the driver file text.

### Raw live FDT — every `*-supply` relation (17)

<!-- P4:live-supplies -->
| consumer_path | supply_prop | phandle | regulator_path | regulator_name |
|---|---|---|---|---|
| /i2c0@11007000/gt9886@5d | vtouch-supply | 0x152 | /mt6360_ldo_dts/ldo2 | vtp |
| /msdc@11230000 | vmmc-supply | 0x58 | /pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vemc | vemc |
| /msdc@11240000 | vmmc-supply | 0x5e | /mt6360_ldo_dts/ldo5 | VMCH |
| /msdc@11240000 | vqmmc-supply | 0x5f | /mt6360_ldo_dts/ldo3 | VMC |
| /ufshci@11270000 | vcc-supply | 0x58 | /pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vemc | vemc |
| /kd_camera_hw1@1a040000 | cam0_vcamio-supply | 0x6d | /pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vcamio | vcamio |
| /kd_camera_hw1@1a040000 | cam1_vcamio-supply | 0x6d | /pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vcamio | vcamio |
| /kd_camera_hw1@1a040000 | cam2_vcamio-supply | 0x6d | /pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vcamio | vcamio |
| /kd_camera_hw1@1a040000 | cam3_vcamio-supply | 0x6d | /pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vcamio | vcamio |
| /kd_camera_hw1@1a040000 | cam4_vcamio-supply | 0x6d | /pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vcamio | vcamio |
| /kd_camera_hw1@1a040000 | vcamio-supply | 0x6d | /pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vcamio | vcamio |
| /kd_camera_hw1@1a040000 | vcamio_sub-supply | 0x6d | /pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vcamio | vcamio |
| /kd_camera_hw1@1a040000 | vcamio_main2-supply | 0x6d | /pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vcamio | vcamio |
| /kd_camera_hw1@1a040000 | vcamaf-supply | 0x6d | /pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vcamio | vcamio |
| /kd_camera_hw1@1a040000 | vcamaf_main2-supply | 0x6d | /pwrap@1000d000/mt6359-pmic/mt6359regulator/ldo_vcamio | vcamio |
| /kd_camera_hw1@1a040000 | vcamaf_sub2-supply | 0x152 | /mt6360_ldo_dts/ldo2 | vtp |
| /touch | vtouch-supply | 0x152 | /mt6360_ldo_dts/ldo2 | vtp |

Raw live consumer nodes are the vendor `mediatek,msdc` (two), `mediatek,ufshci`
(no status prop), `mediatek,imgsensor`, `goodix,gt9886`, and `goodix,touch` (the
last string also has a second `mediatek,touch` compatible). The vendor camera block
holds all 15 camera supply properties; the ten `vcamio*`/`vcamaf*` variants resolve
to MT6359 `ldo_vcamio` and `vcamaf_sub2` to MT6360 `ldo2`. `vtp` is marked
always-on/default-on by vendor; that vendor policy is not copied into common DTS.

### Common begonia compiled DTB — before P4, unchanged after P4 (2)

<!-- P4:static-supplies -->
| consumer_path | supply_prop | phandle | regulator_path | regulator_name |
|---|---|---|---|---|
| /mmc@11230000 | vmmc-supply | 0x11 | /pwrap@1000d000/mt6359/regulators/ldo_vemc | vemc |
| /ufshci@11270000 | vcc-supply | 0x11 | /pwrap@1000d000/mt6359/regulators/ldo_vemc | vemc |

The common path is `/pwrap@1000d000/mt6359/regulators/...` from the upstream-style
dtsi; the raw vendor path is `/pwrap@1000d000/mt6359-pmic/mt6359regulator/...`.
`begonia_dt_compat.c` clones the vendor rail node into the upstream layout at runtime;
names are what matter for this comparison. Only referenced rails retain phandle
labels in the compiled common DTB; the oracle instead compares all 41 provider
`regulator-name` children by name, and finds identical sets (41/41) in the static and
raw live decompiles. The two SSHUB descriptors in the driver table have no rail node
in either dump and are not counted among the 41.

### Added by P4

<!-- P4:added -->
| consumer_path | supply_prop | phandle | regulator_path | regulator_name |
|---|---|---|---|---|

Zero data rows. The generic row validator still resolves phandles against provider
nodes and has negative self-tests: a dangling `0xdead` phandle and a phandle to an
existing non-regulator node are both rejected. The empty added set is intentional,
not a missing test.

### Required driver lookups checked against source

<!-- P4:driver-lookups -->
| driver_file | supply_name | disposition | lookup_regex |
|---|---|---|---|
| drivers/mmc/host/mtk-sd.c | vmmc,vqmmc | via MMC core; vqmmc optional absent | mmc_regulator_get_supply\(mmc\) |
| drivers/ufs/host/ufshcd-pltfrm.c | vdd-hba | optional, absent assumes enabled | ufshcd_populate_vreg\(dev, "vdd-hba", &info->vdd_hba\) |
| drivers/ufs/host/ufshcd-pltfrm.c | vcc | populated, live/common phandle present | ufshcd_populate_vreg\(dev, "vcc", &info->vcc\) |
| drivers/ufs/host/ufshcd-pltfrm.c | vccq | optional, absent | ufshcd_populate_vreg\(dev, "vccq", &info->vccq\) |
| drivers/ufs/host/ufshcd-pltfrm.c | vccq2 | optional, absent | ufshcd_populate_vreg\(dev, "vccq2", &info->vccq2\) |
| drivers/ufs/host/ufs-mediatek.c | dvfsrc-vcore | optional API, DT-property gated | devm_regulator_get_optional\(dev, "dvfsrc-vcore"\) |
| drivers/ufs/host/ufs-mediatek.c | va09 | gated by mediatek,ufs-support-va09 | regulator_get\(hba->dev, "va09"\) |
| drivers/usb/mtu3/mtu3_plat.c | vusb33 | mandatory API, runtime compat injection | devm_regulator_get\(dev, "vusb33"\) |
| drivers/usb/mtu3/mtu3_plat.c | va09 | mandatory for mt6785 quirk, runtime compat injection | devm_regulator_get\(dev, "va09"\) |
| drivers/usb/mtu3/mtu3_plat.c | vbus | non-optional API, OTG/host path skipped in peripheral mode | devm_regulator_get\(dev, "vbus"\) |
| drivers/input/touchscreen/novatek/nvt_ts_spi.c | vddi | get_optional, enable + devm deferred disable | nvt_get_regulator\(ts, "vddi", &ts->vddi\) |
| drivers/input/touchscreen/novatek/nvt_ts_spi.c | avdd | get_optional, enable + devm deferred disable | nvt_get_regulator\(ts, "avdd", &ts->avdd\) |
| drivers/input/touchscreen/novatek/nvt_ts_spi.c | dynamic supply name | devm_regulator_get_optional implementation | devm_regulator_get_optional\(ts->dev, name\) |
| drivers/i2c/busses/i2c-mt65xx.c | vbus | optional bus recovery handle stored only | devm_regulator_get_optional\(&pdev->dev, "vbus"\) |
| drivers/regulator/mt6360-regulator.c | parent vin descriptors | supplies owned by upstream MFD regulator rails | \.supply_name = #_sname |
| drivers/regulator/mt6360-regulator.c | regulator child container | upstream binding expects child named regulator | \.regulators_node = of_match_ptr\("regulator"\) |
| drivers/cpufreq/mediatek-cpufreq.c | proc | get_optional; driver not configured | regulator_get_optional\(cpu_dev, "proc"\) |
| drivers/cpufreq/mediatek-cpufreq.c | sram | get_exclusive; OPP voltage scaling | regulator_get_exclusive\(cpu_dev, "sram"\) |
| drivers/cpufreq/mediatek-cpufreq-hw.c | cpu | mandatory API, driver matches mediatek,cpufreq-hw only | devm_regulator_get\(cpu_dev, "cpu"\) |
| drivers/gpu/drm/panfrost/panfrost_devfreq.c | comp->supply_names | OPP-regulator setup; PANFROST not set | devm_pm_opp_set_regulators\(dev, pfdev->comp->supply_names |

Negative driver checks in the oracle: `drivers/rtc/rtc-mt6397.c` contains no
`regulator_` symbol; `drivers/power/supply/begonia_mt6360_vbus.c` contains no
`regulator_` reference. Neither is a consumer, despite both touching MT6359/MT6360
related hardware.

### Phandle-backed supply properties that must stay absent in the raw live FDT

<!-- P4:absent-supplies -->
| node_path | supply_prop | reason |
|---|---|---|
| /spi5@11019000/touch_spi@0 | vddi-supply | Novatek bound SPI child; optional lookup, no vendor property |
| /spi5@11019000/touch_spi@0 | avdd-supply | Novatek bound SPI child; optional lookup, no vendor property |
| /ts_novatek | vddi-supply | vendor config root also has none; not the driver's bound device |
| /ts_novatek | avdd-supply | same |
| /msdc@11230000 | vqmmc-supply | raw msdc0 has vmmc only; G08 vqmmc=no maps to real hardware data |
| /ufshci@11270000 | vdd-hba-supply | UFS core optional lookup, absent assumes enabled |
| /ufshci@11270000 | vccq-supply | UFS core optional lookup, absent assumes enabled |
| /ufshci@11270000 | vccq2-supply | UFS core optional lookup, absent assumes enabled |
| /ufshci@11270000 | va09-supply | MTK gated va09 lookup not requested by raw DT; not MTU3 va09 |
| /ufshci@11270000 | dvfsrc-vcore-supply | boost-crypt property absent |
| /mtu3_0@11200000 | vusb33-supply | raw live lacks; runtime USB compat adds on normalized vendor node only |
| /mtu3_0@11200000 | va09-supply | raw live lacks; runtime USB compat adds for disclosed MT6359 va09 rail |
| /mtu3_0@11200000 | vbus-supply | raw live lacks; compat normalizes dr_mode to peripheral before OTG vbus lookup |

The oracle also requires 11 raw `mediatek,i2c` nodes with no `*-supply`, and checks
that every power rail name needed by the documented provider analysis exists. This
test reads text/source and DTC output only; it is not a device probe result.

## 4. Open risks / acceptance boundary

* No real-device run of the new relation list; P4 before/after runtime figures are
  the legacy REG00–REG07 evidence only. Host `REGCONSUMERTEST_PASS` is a static DT
  oracle, not proof of probe/enable counts.
* Optional Novatek/I2C/UFS supplies have no DT phandle; if hardware actually requires
  one of them, that is a driver/board wiring task needing new board evidence, not a
  safe P4 addition. Audit and always-on policy intentionally untouched.
* USB `vusb33`/`va09` rely on runtime FDT compat and matching rail names. Disabling
  that compat would remove the injected supplies; P4 does not change its config.
* MT6360 upstream binding and CPU/GPU DVFS/OPP integration remain unimplemented;
  provider rail availability is not a consumer mapping. Vendor consumers in the raw
  live tree are not registered by the common kernel merely because they exist in
  the dump.
* G08 stays legacy support FAIL (`mmc@11230000` disabled, vmmc yes/vqmmc no) but
  topology UFS makes it non-blocking; G07 rails=41 and all other baseline results
  are unchanged (see `gate_before.log` / `gate_after.log`).
