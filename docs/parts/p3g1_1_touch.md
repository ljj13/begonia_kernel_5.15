# P3-G.1.1 — Novatek NVT-ts SPI touch port (evidence fragment)

## Deliverables

Common worktree (`wt/touch`):

- `drivers/input/touchscreen/novatek/nvt_ts_spi.c` — mainline SPI/platform input driver.
- `drivers/input/touchscreen/novatek/Kconfig`, `Makefile` — `TOUCHSCREEN_NOVATEK_NVT_TS` (tristate, depends on `SPI_MASTER`, `INPUT`, `FW_LOADER`, `OF || COMPILE_TEST`).
- `drivers/input/touchscreen/Kconfig`, `Makefile` — source/obj wiring for `novatek/`.
- `Documentation/devicetree/bindings/input/touchscreen/novatek,nvt-ts-spi.yaml` — binding for the mainline-style node and the Xiaomi vendor properties.

Project worktree (`wtp/touch`):

- `kernel/src/arch/arm64/configs/begonia_gki_touch.config`
- `docs/parts/p3g1_1_touch.md` (this fragment)

## Vendor source studied

Read-only vendor 4.14 tree:
`sources/ref/begonia-dev_14.0/drivers/input/touchscreen/NT36672A/`

- `nt36xxx.c` — SPI read/write framing, page addressing, reset/IRQ setup, ISR protocol.
- `nt36xxx_fw_update.c` — volatile SRAM bootloader download, ILM/DLM handling and CRC.
- `nt36xxx_mem_map.h` — NT36672A register map (event buffer `0x21C00`, boot-ready `0x3F10D`, ILM/DLM addresses).
- vendor DTS for `ts_novatek` / Novatek `config_array` firmware-name properties.
Only the NT36672A register family is encoded in this driver. NT36672C / alternate IC IDs were not independently validated.

## Live DT facts verified from `logs/p3c3_fdt_live_now.bin`

- `/ts_novatek`: compatible `novatek,NVT-ts-spi`, status `ok`.
  - `novatek,reset-gpio` = `<0x1d 0x2 0>`; `novatek,reset-tddi` = `<0x1d 0x2c 0>`.
  - `novatek,irq-gpio` = `<0x1d 0x1 0x2001>` (EDGE_RISING).
  - `novatek,reset-tddi` is not consumed by the driver (no reset-tddi control implemented).
  - `novatek,swrst-n8-addr` = `0x03f0fe`; `novatek,spi-rd-fast-addr` = `0x03f310`; `spi-max-frequency` = `5000000`.
  - `novatek,config-array-size` = 2; config child names translated by vendor as `novatek_nt36672a_g7_fw01.bin` / `_fw02.bin`.
- `/spi5@11019000`: compatible `mediatek,mt6765-spi`, `mediatek,pad-select` = `<0>` (one cell, not three), clock-names `parent-clk`, `sel-clk`, `spi-clk`, `#address-cells=1`, `#size-cells=0`.
  - Mainline `spi-mt65xx.c` matches `mediatek,mt6765-spi`; clock names, pad count and IRQ numbering match. With a single pad select and no `cs-gpios`, its probe checks are satisfied (`num_chipselect` defaults to 1). No SPI-controller patch was required in this deliverable.
- `/spi5@11019000/touch_spi@0`: compatible `xiaomi,spi-for-tp`, status `ok`, `spi-max-frequency` = `0x00989680` (10 MHz).

## DT handling — no firmware FDT rewrite

The driver deliberately avoids editing `begonia_dt_compat.c` (shared by other agents):

1. A `platform_driver` matching `novatek,NVT-ts-spi` probes `/ts_novatek`.
2. It finds the already-instantiated, unbound `spi_device` `xiaomi,spi-for-tp` on the SPI bus (parent compatible `mediatek,mt6765-spi` / `mt6785-spi` / `mt6768-spi`) and borrows it with `bus_find_device(&spi_bus_type, ...)`. No new SPI device is registered, so the same chip-select 0 is not probed twice.
3. A normal `spi_driver` matching `novatek,NVT-ts-spi` / `novatek,nt36672a` also supports a mainline-style child that carries the Novatek properties directly.
4. The driver parses the vendor properties itself (legacy names first, then standard `reset-gpios` / SPI IRQ fallback). GPIOs are resolved with `of_get_named_gpio` from the live pinctrl phandle; it does not hard-code Linux global GPIO numbers.

## Driver behaviour

- SPI mode 0, 8 bits/word; speed bounded by DT/module values (defaults 5 MHz, capped by controller `max_speed_hz`). Uses a 63 KiB bounce buffer for download chunks; no DMA mapping is requested by this driver.
- Probe requests optional `vddi` and `avdd` regulators, reset/IRQ GPIOs, reads chip information over SPI and registers an input device (`NVTCapacitiveTouchScreen`) with multitouch protocol B slots. Defaults: 1080x2340, 10 fingers; overridable by `novatek,max-x`, `novatek,max-y`, `novatek,max-fingers`.
- Firmware is loaded with `request_firmware()` by the DT-selected filename, parsed in-kernel, and downloaded by the vendor bootloader protocol only into volatile SRAM. CRC paths from the vendor downloader are ported. There are **no NOR flash erase/program, NV calibration, MP test or persistent firmware-upgrade commands** in this driver.
- Firmware selection: nested `novatek,fw-name` config children first; `novatek,fw-name` or `novatek,fw-cfg-index` at the root; module parameters `fw_name` and `fw_cfg_index` override; otherwise config 0. **Gap:** the vendor clicknum-based `nvt+csot` / `nvt+tianma` selection is not invoked. On a dual-panel image the default is config 0 unless overridden.
- Module parameters (0444 after load): `fw_name`, `fw_cfg_index` (default -1), `auto_update` (default true), `fw_delay_ms` (default 14000 ms).
- Read-only sysfs attributes on the bound device: `chip_id`, `fw_version`, `fw_name`, `fw_loaded`, `project_id`, `resolution`, `config`.
- PM: suspend masks IRQ and keeps state consistent with the firmware work; resume restores power state and enables IRQ only when firmware is ready. Remove cancels delayed work, masks IRQ and unregisters input/sysfs. The borrowed SPI child is released with `spi_dev_put`.
- Diagnostic prints use `NOVATEK-TOUCH:` / `dev_info` markers.

## Verification performed here

- Host-only `clang --target=aarch64-linux-gnu -fsyntax-only -std=gnu89` against 5.15.216 headers and a generated arm64 autoconf: exit 0, no `error:` diagnostics (17 lines of environment-noise diagnostics). This is a syntax/API-shape check only, not a kernel build or link.
- Live DT facts above were read from the supplied FDT with `scripts/fdt_probe.py`.
- No Bazel/kernel build was run here (lead builds serially); no device, adb, fastboot or runtime test was performed.

## Unverified / known risks

- Real SPI transfers, chip-ID response, firmware container parsing, CRC/SRAM download timing and IRQ event protocol are unverified on silicon. Failure is fail-safe: IRQ stays masked and no persistent write is attempted.
- Reset GPIO polarity/timing and reset-tddi handling are assumptions from vendor source, not validated. Regulators are optional because the live node does not expose regulator supplies; real power sequencing may require board-specific fixed regulators.
- Firmware must be reachable through the kernel firmware search path (initramfs or `/lib/firmware`); `/vendor/firmware` is not automatically searched unless linked/placed there. If absent, `request_firmware()` fails and touch remains disabled while probe diagnostics stay in dmesg.
- `tianma`/`csot` clicknum selection, NT36672C alternate IC, gesture/wakeup, pen and double-tap features are out of scope for this milestone.

## Lead integration steps

1. Add `begonia_gki_touch.config` from the project worktree to the new touch/vendor Kleaf target's `defconfig_fragments` (base `begonia_gki_defconfig` already supplies `SPI=y` and input/FW-loader infrastructure). Required symbols: `CONFIG_SPI_MT65XX=y`, `CONFIG_TOUCHSCREEN_NOVATEK_NVT_TS=y` (plus explicit `SPI`, `SPI_MASTER`, `FW_LOADER` for clarity).
2. Sync the common files listed above into the project's kernel source mirror; no change to `begonia_dt_compat.c` is included.
3. Build the DTBs/data image with the new target and check `CONFIG_TOUCHSCREEN_NOVATEK_NVT_TS`, `CONFIG_SPI_MT65XX`, `CONFIG_INPUT_EVDEV`, `CONFIG_FW_LOADER` in the resulting config. For an early read-only probe, adding `nvt_ts_spi.auto_update=0` to the command line keeps SRAM download/IRQ disabled and still logs identification/sysfs diagnostics.
