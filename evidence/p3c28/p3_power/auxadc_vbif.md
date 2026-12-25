# P3-C.28 — AUXADC VBIF and BAT_TEMP, offline audit

## Result and limits

The read-only diagnostic now performs passive PMIC register reads for **AUXADC channel 11 (VBIF)** and **channel 3 (BAT_TEMP)** and exposes the raw words, converted values, provenance, errno, and sample age. The measured value is a hardware reading converted with the vendor's documented ratio and resistance network. It is **not a factory-calibrated voltage**: the audited vendor path supplies no per-die VBIF slope/offset correction to apply. The code does not invent one and does not call this value `calibrated`.

No device operation or live transfer was performed. The output field names and vendor findings below are the interface the next authorized device run can exercise.

## Vendor flow: request to processed value

Reference root used below: `sources/ref/begonia-dev_14.0` (the MT6785 vendor tree).

| Step | Vendor source | Behaviour |
|---|---|---|
| Channel selection | `drivers/iio/adc/mt635x-auxadc.c:69-81,98-113` | Hardware channel descriptors carry hardware channel, resolution, resistance ratio and optional convert/calibration callbacks. `VBIF` is hardware channel **11**, resolution **12 bits**. `BAT_TEMP` is hardware channel **3**, resolution **12 bits**. These hardware numbers are not the DT cell values. |
| DT cell mapping | `drivers/iio/adc/mt635x-auxadc.c:116-127,181-193`; `include/dt-bindings/iio/mt635x-auxadc.h:18-32` | DT cells select descriptor indices, not registers. `AUXADC_BATADC=0x00`, `AUXADC_BAT_TEMP=0x03`, `AUXADC_VBIF=0x0e`. The MT6359 table maps `VBIF` to request `AUXADC_CON_RQST0` bit 11 / result `AUXADC_CON11`; `BAT_TEMP` uses the same request bank bit 3 / result `AUXADC_CON3`. |
| Board ratios | `arch/arm64/boot/dts/mediatek/mt6359.dtsi:194-206,238-241`; included by `mt6785.dts:5647` | `mt635x-auxadc` declares `bat_temp` with `resistance-ratio=<5 2>` and `vbif` with `resistance-ratio=<5 2>`. `avg-num` is an averaging request parameter, not a calibration slope. |
| Request and raw result | `drivers/iio/adc/mt635x-auxadc.c:410-444` | Vendor `get_auxadc_out()` calls `convert_fn(1)`, writes the request bit under its lock, waits, reads the result, polls the ready bit, masks the low 12 bits, calls `convert_fn(0)`, and returns the raw code. This path **writes a conversion request**. Our diagnostic does not call it. |
| Conversion | `drivers/iio/adc/mt635x-auxadc.c:311-326,462-478,534-540` | Read DT resistance ratio, default 1:1 if absent. Processed conversion is `((raw × ratio[0] × 1800) / ratio[1]) >> resolution` mV. Only if the channel has a callback does processed conversion additionally call `val = cali_fn(val, 10)`. |

The PMIC glue is `drivers/misc/mediatek/pmic/mt6359/v1/pmic_auxadc.c`. At `528-560`, the only registered calibration callback is for `AUXADC_BAT_TEMP`; it implements debug/filter/resample handling around abnormal readings and does not supply a slope or offset to our output. At `562-572`, setup installs that callback only for battery temperature. At `583-592`, the VBIF path calls `iio_read_channel_processed()` and caches the result; `56-59` returns the cached `g_pmic_pad_vbif28_vol`. No VBIF `cali_fn` or arithmetic trim correction is installed. Although other copies of the PMIC glue exist in the vendor tree, the audited MT6359 v1 path has this behaviour. CON11 trim/dump registers are not consumed by the VBIF processed conversion.

Consequently the honest distinction is:

- **Calibration status:** emitted as `vbif_calibration=none_vendor_ratio_only` and `vbif_calibration_status=not_factory_calibrated`; measurement quality is `measured_vendor_ratio_conversion_no_per_die_calibration`.
- **Ratio source:** the ratio itself is the vendor static DT setting `5/2`, not an efuse coefficient. The GKI driver reads `/mt635x-auxadc/vbif` when present; absent property falls back to documented `5/2`, explicitly reported as `vendor_default`. It does not write or request a new conversion.
- **Nominal 2800 mV:** original `begonia_battery.c` model constant, kept unchanged as `vbif_mv_nominal=2800` / `vbif_nominal_quality=nominal_fixed_2800mV_model_not_a_reading`. It is not a measurement.
- **Measured VBIF mV:** new passive ADC11 read with the vendor conversion; labelled `vbif_mv_measured` and `vbif_measurement_quality=measured_vendor_ratio_conversion_no_per_die_calibration`. It represents a new direct register sample, not the vendor driver's cached `g_pmic_pad_vbif28_vol`.

## Implemented passive path

`common/drivers/power/supply/begonia_power_diag.h` contains the pure, host-tested conversion and validity helpers. `begonia_battery.c` supplies the existing MT6359 gauge regmap and performs reads; there is no new regmap creation and no auxadc register write.

1. Read `AUXADC_CON11` at offset `0x109e` using the existing gauge regmap. Hardware channel = 11, ready bit = bit 15 (`0x8000`), raw mask = low 12 bits (`0x0fff`). Offset is the vendor base plus generated offset (`0x1000 + 0x9e`); the existing GKI ADC0/ADC3 reads use the same namespace.
2. Callback error → no derived value, previous sample timestamp is not refreshed, first error errno is reported. The register read is a single read; no vendor request callback is invoked.
3. Ready clear → invalid (`-EAGAIN`), even though the word is displayed for debugging. Ready set but raw outside the plausibility window after conversion (`2500…3000 mV` inclusive) → invalid (`-ERANGE`), never clamped. Only a ready, in-range reading is `measured_valid`.
4. Formula in 64-bit integer arithmetic: `uV = ((raw × 5 × 1800 × 1000) / 2) >> 12`; `mV = uV / 1000`. 5/2 is the actual resistance ratio; 1800 is vendor full scale; shifting by 12 applies resolution. The nominal model's fixed 2800 is not an input to this formula.
5. `vbif_ms` updates on a completed ADC read, including an invalid result; sample age is monotonic `now_ms − vbif_ms`. A stale state (`>30000 ms`) is distinguishable from absent, invalid and valid. A read error invalidates the value rather than presenting the old one as fresh.

For NTC, `begonia_battery.c` separately reads real `FGADC_CON3` offset `0x108e`, ready bit 15, low 12 bits. This is an already-running gauge result, distinct from vendor hardware AUXADC channel 3; both paths assume vendor register namespace and neither requests a new ADC scan. The conversion helper uses the vendor full scale and 5/2 ratio to obtain a measured ADC voltage in mV. The NTC resistance uses the vendor 24 kΩ pull-up to VBIF28 and the same measured VBIF, not nominal 2800: `Rntc = 24000 × Vadc / (Vbif − Vadc)`. Positive, finite and strictly below the supply rail are required; zero, negative, above-rail and overflow are invalid rather than clamped. Temperature comes from linear interpolation in the compiled vendor `BAT_NTC_10` 10 kΩ table, output in tenths of °C. Out-of-table resistance saturates at table endpoints (−40 °C / +60 °C); this is a table boundary, not a claim about temperatures outside it. `calibration_source` is `vendor_table_mt6785_include_mach_mtk_battery_table.h_BAT_NTC_10_Fg_Temperature_Table_plus_measured_vbif`.

Measured battery temperature is emitted only when both measured VBIF and ready BAT_TEMP are valid. The original `temp_tenths_nominal` (fixed 2800/24 kΩ model) and `thermal_zone0` detail remain separately named and unchanged. IR-drop correction from FG current and R_FG was studied in vendor code but is not applied: it needs production resistance/current calibration. The raw value is therefore the board NTC/ADC temperature, not a claimed die or battery-core temperature.

## Runtime output contract

Extend the existing `/sys/kernel/begonia_power/battery_diag`. Existing fields remain; new fields are additive. `begonia_battery.c` refreshes the reads in its locked show path, holds the battery object lock while accessing sample state, and uses `sysfs_emit`/`sysfs_emit_at` with a page-sized bounded buffer. The conversion helpers use no stack buffer; the show frame stays far below both the 512 B buffer rule and 2048 B stack-frame gate. The host build reports the kernel clang frame-size evidence for the non-inlined wrapper.

| Group | New fields (names are literal prefixes) |
|---|---|
| Raw | `vbif_raw_word=0x…`, `vbif_rdy`, `vbif_raw=0x…`; measured BAT_TEMP word is `bat_temp_diag_raw_word=0x…`, `bat_temp_diag_rdy`, `bat_temp_diag_raw=0x…`. Old `raw_adc3_word` remains. Successful words include the ready bit in the word value; a prior read failure remains visible through the errno even if an older raw word is printed for diagnosis. |
| VBIF | `vbif_mv_nominal=2800`; on valid conversion `vbif_mv_measured`, `vbif_measured_status=MEASURED_VALID`, `vbif_measured_errno=0`, `vbif_measurement_quality`. Otherwise the measured value is `UNAVAILABLE` and `vbif_measured_status` is `INVALID` for `-EAGAIN`/`-ERANGE` or `UNAVAILABLE` for other errors, with `vbif_measured_errno`. Sample metadata: `vbif_ms`, `vbif_sample_age_ms`, `vbif_state`, `vbif_read_errno`, `vbif_formula`, `vbif_ratio_num`, `vbif_ratio_den`, `vbif_ratio_source`, `vbif_calibration`, `vbif_calibration_status`. `vbif_state` is `ABSENT`, `INVALID`, `STALE` or `VALID`; the measured-value status is distinct. |
| NTC and temperature | Sample metadata: `bat_temp_diag_ms`, `bat_temp_diag_sample_age_ms`, `bat_temp_diag_state`, `bat_temp_diag_errno`, `ntc_pullup_ohm`, `ntc_formula`. On valid temperature: `ntc_resistance_ohm_measured`, `temp_tenths_measured`, `temp_millidegC_measured`, `ntc_measured_status=MEASURED_VALID`, `calibration_source`. Otherwise resistance and both temperature fields are `UNAVAILABLE`, `ntc_measured_status=UNAVAILABLE`, `ntc_measured_errno`. Existing `temp_tenths_nominal` is retained. |
| Existing model and freshness | Raw ADC0/ADC3, CUR_CON0 signed value, CAR halves/combined value, VBAT mV, current µA, nominal temperature, OCV, existing SOC/coulomb estimate, existing validity and calibration flags remain. Sample ages are monotonic milliseconds since successful sample update; validity transitions and errors do not turn into plausible readings. |

If the battery provider/regmap has not bound, `battery_diag` reports `driver_ready=0`, calibration not done and sampling unavailable; no raw hardware value is fabricated. Read errors propagate as negative errno in the per-channel output. In particular, an unbound or unavailable provider gives `UNAVAILABLE` with `-ENODEV`, ready absent gives `INVALID` with `-EAGAIN` for VBIF, and implausible values give `INVALID`/`-ERANGE` for VBIF. NTC uses the `ntc_measured_status`/`ntc_measured_errno` names above.

## Verification and applicability

- Host tests: `make -C tools/power_diag_test run` → `POWERTEST_PASS`, 1763 assertions. They cover calibrated-formula arithmetic (including both positive and negative deviations from nominal 2800), plausible/out-of-range raw, ready handling, NTC table endpoints and interpolation, measured supply variation, sample-age/validity transitions, real mock I2C frames, chip mismatch and VBUS decoding.
- Object builds: real arm64 kernel clang r487747c, final `-Wframe-larger-than=2048`, exit 0/no diagnostics for `begonia_battery.o` and `begonia_mt6360_vbus.o`; commands/results/logs in `begonia_battery_compile.log`, `begonia_mt6360_vbus_compile.log`, and `objects/`.
- Open hardware risk: the offsets and ratio are from the vendor tree; passive-read timing/conversion latency and actual board ratio depend on the PMIC firmware/DT and need one authorized live read to confirm. No claim of factory voltage accuracy is made. Temperature shown for a mapped NTC is a board reading, not a guarantee of cell internal temperature. The older PMIC `thermal_zone0` value is not silently substituted.
