# P3-G.1.2 — Begonia read-only battery/thermal monitoring

**Status:** `READY (source candidate)` — code, Kconfig, config fragment, MFD hook and DT
binding are written and committed in the kernel worktree; host-side review and
compile-syntax checks passed. **UNVERIFIED in a built kernel and on hardware.**
No Bazel/kernel build was run by this workstream and no device or PMIC register was
touched. The lead must integrate and build it in a later round.

## 1. Chosen capability

A compact observer for the MT6359 PMIC AUXADC is the only battery/thermal-related
subsystem that can be attempted with reasonable confidence from the available
documentation. The vendor boot chain leaves the PMIC AUXADC configured, and its
result registers are accessible through the mainline MT6359 PMIC regmap already
present in this tree. The monitor only reads those registers. It does not request
a conversion and does not write any PMIC register.

It exposes these read-only sysfs attributes (group `begonia_power_mon`):

| Attribute | Content |
|---|---|
| `battery_adc_raw` | Battery voltage channel raw code (15-bit) |
| `battery_voltage_mv` | Scaled battery voltage in millivolts |
| `battery_temp_adc_raw` | Battery thermistor channel raw code (12-bit) |
| `battery_temp_adc_mv` | Scaled thermistor voltage in millivolts, **not degrees C** |
| `chip_temp_adc_raw` | PMIC chip temperature channel raw code (12-bit) |
| `tsx_temp_adc_raw` | TSX temperature channel raw code (15-bit) |

Each attribute returns `unavailable\n` when the hardware ready bit is clear (or
if it disappears mid-read); it never reports a stale value as current. Scaling
uses the ratio from the vendor DT child (`batadc` 7/2, `bat_temp` 5/2) and the
vendor formula `((raw * num * 1800) / den) >> resolution`, with 64-bit
intermediate arithmetic. Raw values are always available unchanged for offline
inspection. No state of charge, health, current, or calibrated temperature is
invented.

**Critical boundary:** this is telemetry only. Charging current/voltage,
battery protection, thermal protection, trips, cooling devices, charger
detection and fuel-gauge state are out of scope and untouched. There is no
`power_supply` or `thermal_zone` registration yet, because doing so correctly
would require verified NTC tables, calibration and trip semantics. Registering
a guessed thermal zone would be unsafe.

## 2. Kernel worktree changes

Worktree: `/home/Fog/projects/wt/power`, branch `wt/power`.
Commit: `4d3410082` — `power: supply: add read-only MT6359 AUXADC monitor for begonia`
(on base `666c5c889`; parent includes our HWRNG diagnostics commit `27631a72b`).

| File | Change |
|---|---|
| `drivers/power/supply/begonia_power_mon.c` | New passive MT6359 AUXADC monitor |
| `drivers/power/supply/Kconfig` | New `config BEGONIA_POWER_MON` (tristate, `depends on MFD_MT6397 && OF && REGMAP`) |
| `drivers/power/supply/Makefile` | `obj-$(CONFIG_BEGONIA_POWER_MON) += begonia_power_mon.o` |
| `drivers/mfd/mt6397-core.c` | Adds optional `mt6359-auxadc` MFD cell to the existing MT6359 cell table |
| `arch/arm64/configs/begonia_gki_power.config` | New candidate fragment: `CONFIG_BEGONIA_POWER_MON=y` |
| `Documentation/devicetree/bindings/power/supply/mediatek,mt6359-auxadc.yaml` | Binding for the passive monitor and its ratio children |

The driver matches `compatible = "mediatek,mt6359-auxadc"` and uses the parent
MT6359 regmap (`struct mt6397_chip`). Hardware constants in the source:

- Result registers (vendor `include/linux/mfd/mt6359/registers.h`):
  `ADC0` `0x1088` (BATADC), `ADC3` `0x108e` (BAT_TEMP), `ADC4` `0x1090`
  (CHIP_TEMP), `ADC7` `0x1096` (TSX).
- Each is a 16-bit word: bit 15 = ready, low 15 bits (BATADC/TSX) or low 12 bits
  (BAT_TEMP/CHIP_TEMP) = raw code.
- Scaling follows vendor `drivers/iio/adc/mt635x-auxadc.c`
  (`mt635x_auxadc_read_raw`), full-scale 1800 mV.
- Child ratios are read from the live-DT-style child nodes `batadc` and
  `bat_temp`, property `resistance-ratio = <num den>`, with the vendor reset
  defaults 7/2 and 5/2.

The only MMIO/regmap operation in the monitor is `regmap_read()` of those four
result registers. There is no `regmap_write`, `regmap_update_bits`, SMC, charger
command, thermal action, or fault injection anywhere in the driver. The probe
message `read-only AUXADC monitor registered (vbat ratio ..., battemp ratio ...)`
contains only configuration values.

## 3. Why the other vendor blocks were not ported

Surveyed vendor 4.14 source (`sources/ref/begonia-dev_14.0`):

- **Battery/gauge:** `drivers/power/supply/mediatek/battery_begonia/` and
  generic `.../battery/` (`mtk_battery.c`, `mtk_gauge_class.c`,
  `mtk_gauge_coulomb_service.c`, `mtk_battery_core.c`, recovery code), plus
  `mtk_gauge_time_service.c`. This is a large MTK proprietary stack coupled to
  charger, GED/thermal, NVRAM, coulomb/OCV tables, PMIC and sleep flows. It is
  not a mainline power-supply driver and cannot be dropped into 5.15 safely.
- **Charger:** `drivers/power/supply/mediatek/charger_begonia/`
  (`mtk_charger.c`, `smb1351-charger.c`, `mtk_charger_init.h`,
  `mtk_charger_intf.h`) drives SMB1351 and MT6359 charging with current/voltage
  control, interrupts and protection. Read-only exposure would still require
  the charging core and write paths; deliberately not enabled.
- **MT6359 charger/regulator:** the mainline tree has `REGULATOR_MT6359` and
  `MFD_MT6397`/`MTK_PMIC_WRAP` already enabled. Those provide regulator rails and
  the PMIC regmap, not a battery fuel gauge or charger driver.
- **Thermal:** vendor `drivers/misc/mediatek/thermal/` is the MTK thermal
  framework with PMIC TS channels (e.g. `mtk_ts_6359tsx.c`), SoC thermal
  controllers, IPI, trips and cooling integration. Vendor `mt635x-auxadc.c` is
  an IIO provider that also programs conversion requests. Mainline 5.15 has
  `CONFIG_MTK_THERMAL` (`drivers/thermal/Kconfig:404`) for older MediaTek SoC
  thermal controllers and `mt6577_auxadc.c` / `mt6360-adc.c`; grep found no
  MT6785 or MT6359 binding in `drivers/thermal`, `drivers/iio/adc` or
  `drivers/power/supply`. Enabling `CONFIG_MTK_THERMAL=y` would not bind this
  phone's thermal zones and would not create battery telemetry.
- **SMB1351 standalone charger:** not a mainline battery/power-supply driver in
  this tree; only the vendor MTK charger wrapper is present.

Live DT nodes confirming the hardware inventory include `smb1351-charger@1d`,
`mt6359_gauge`, `mediatek,gauge_timer_service`, `battery`, PMIC AUXADC children
under the MT6359 PMIC, thermal zones/NTC and auxadc. Being present in DT does not
make the vendor drivers bindable on 5.15.

## 4. Enabling it in the project Bazel build (lead action)

Prerequisites already in the tree:

- `CONFIG_MFD_MT6397=y` (`begonia_gki_defconfig:54`), `CONFIG_REGULATOR_MT6359=y`
  (`:55`), `CONFIG_MTK_PMIC_WRAP=y` (`:53`).
- `CONFIG_BEGONIA_DT_COMPAT=y` is currently set only in
  `arch/arm64/configs/begonia_gki_diag.config:23`. The DT compat fixup adds the
  `mediatek,mt6359` alias for the vendor PMIC node
  (`drivers/soc/mediatek/begonia_dt_compat.c:610-634`), which is required for the
  mainline MT6397 MFD to probe on the vendor DT. A target without the diag
  fragment would need `BEGONIA_DT_COMPAT=y` enabled for this path; the power
  fragment does not silently turn the compat fixup on globally.

Steps:

1. Sync the six files above into the project kernel source tree managed by the
   lead (e.g. `kernel/src/drivers/power/supply/begonia_power_mon.c`, the updated
   Kconfig/Makefile and `drivers/mfd/mt6397-core.c`,
   `kernel/src/arch/arm64/configs/begonia_gki_power.config`, and the binding).
   The source tree is populated from common by the established sync process;
   this workstream edited only `/home/Fog/projects/wt/power`.
2. Add the fragment to the chosen Begonia target's `defconfig_fragments` in
   `kernel/src/BUILD.bazel`, e.g. alongside the existing diag/vendor fragments
   for the diag/vendor candidate, or a new dedicated target. Existing targets:
   `kernel_aarch64_begonia` (defconfig only), `..._diag` (+diag),
   `..._vendor` (defconfig+diag+vendor). Do not add it to a target that lacks
   the PMIC/compat prerequisites without also enabling them.
3. Rebuild; new symbol is `CONFIG_BEGONIA_POWER_MON=y`.
   Because it is built-in, no new `module_outs` entry is needed. If someone
   changes it to `=m`, add `drivers/power/supply/begonia_power_mon.ko` to the
   Begonia module list.
4. `begonia_gki_power.config` is not yet referenced by any target. No change was
   made to `scripts/build_device.sh`; the existing dist mapping needs only a
   target choice by the lead.

## 5. Expected runtime evidence (not yet observed)

After a boot with the above target, look for:

```
begonia_power_mon ...: read-only AUXADC monitor registered (vbat ratio ..., battemp ratio ...)
```

and a sysfs group such as
`/sys/bus/platform/devices/*mt6359-auxadc*/begonia_power_mon/` containing the six
attributes. Read them read-only, e.g. `head -n1 .../battery_voltage_mv`. Values
are expected to be plausible integers or `unavailable`; neither outcome has been
measured on this device. A missing probe may reflect PMIC parent binding, DT
child name, missing `BEGONIA_DT_COMPAT`, or a regmap/read failure, none of which
can be distinguished without a device boot. This workstream did not run the
build or any hardware experiment.

## 6. Verification status and limitations

| Item | Status |
|---|---|
| Vendor register addresses/field layout/formula cross-checked | Done from vendor source |
| Source + Kconfig/Makefile/DT binding written and committed | Done |
| Host-side C syntax check with stub headers / style review | Done in workstream (see final report for compiler/check results) |
| Full kernel compile for aarch64 | **UNVERIFIED** — not run by this workstream |
| DT binding schema validation with dtschema | **UNVERIFIED** — not run here |
| Driver binds MT6359 MFD cell on device | **UNVERIFIED** |
| AUXADC ready flag remains set without requesting conversions | **UNVERIFIED** — the main open hardware assumption |
| Values calibrated/validated against vendor readings | **UNVERIFIED** — no temperature conversion claimed |
| No writes to charger/PMIC/protection | Enforced by code inspection; monitor contains only regmap reads |
| SoC thermal zones, charger, fuel gauge SoC | Not implemented; out of scope for this passive first step |

The most important caveat is that a passive read can only work if firmware leaves
the ADC enabled and results ready. If hardware reports `unavailable`, the next
step would require a separately reviewed, minimal conversion request path, not a
blind extension of this read-only driver.
