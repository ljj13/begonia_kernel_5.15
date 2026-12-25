# begonia touch: staged diagnostic ladder T00..T17

Offline static + host-test evidence for the Novatek SPI touch bring-up. No device was
touched, nothing was flashed, and no full kernel build was run.

## What exists and what is missing

- The sole transport driver is `drivers/input/touchscreen/novatek/nvt_ts_spi.c`, a real
  `struct spi_driver`. Its `nvt_spi_of_match[]` has three OF match objects:
  `xiaomi,spi-for-tp`, `novatek,NVT-ts-spi`, `novatek,nt36672a`.
- **The analyzed live FDT has a real SPI child match object:**
  `/spi5@11019000/touch_spi@0`, compatible `xiaomi,spi-for-tp`, `status = "ok"`, under
  `/spi5@11019000` (compatible `mediatek,mt6765-spi`). `/ts_novatek` is the unbound vendor
  configuration root, not an SPI transport child.
- **The 5.15 `common` DTS for begonia has no SPI controller node and no touch child.**
  Therefore a kernel booted only with the in-tree common DTB cannot bind this driver:
  T00 and T02 must report `FAIL`, errno `-19` (-ENODEV), reason `no spi child in DT`.
  This is an honest observation, not a faked pass based on the stock/LK FDT.
- The analyzed live blob is `logs/p3a2_dt/fdt_live.bin` from the offline delivery tree:
  WSL path `/mnt/d/Project/REDMI/__gki_deliver/logs/p3a2_dt/fdt_live.bin`, 252,389 bytes,
  SHA-256 `cb5a163aa9fb456736059766079b81242f3af4e04401a1c8117131d1ba57975a`.
  The repository docs also mention a later `fdt_live_now.bin` (252,393 bytes) that was not
  available in WS for this check. The table below is the output of decoding the blob above.

## Ladder semantics and code points

Numbers are the task's T00..T17. They are a **new, separate namespace** from the legacy
`stage T00..T17` trace lines, which remain in `/proc/begonia_touch_diag` with their old
names and counters. `/proc` prints both: `ladder Txx:` (new) and `stage Txx:` (legacy).

Each ladder record has: status (`UNKNOWN`, `SKIP`, `RUNNING`, `PASS`, `FAIL`), signed `rc`
(errno), `reason` (bounded 56-byte text), `timestamp_ns` (time of last observation) and
`first_ns` (first observation in a non-UNKNOWN state). `ladder_clock:` reports
`source=ktime_get_boottime_ns`, the initialization time, and header validity. Invariants:
PASS always has rc 0; FAIL never has rc 0 (normalized to -EIO); RUNNING/UNKNOWN have rc 0;
SKIP may carry a negative errno explaining why it was not attempted. All 18 start UNKNOWN
with reason `not observed`.

| Step | Required meaning | Actual recording point and status policy | Legacy-stage crosswalk |
|---|---|---|---|
| T00 DT node present | Available touch SPI child under a supported MTK controller | `nvt_ts_init()` calls `nvt_dt_has_transport_child()`: available node with one of the three compatibles and an MTK SPI-controller parent. PASS or FAIL -ENODEV `no spi child in DT`. Probe entry also latches PASS when the core bound the child. `/ts_novatek` root alone is deliberately not counted. | Pre-probe inventory shown beside legacy `T02_SPI_PROVIDER`; no legacy stage had this dedicated semantic. |
| T01 SPI controller present/bound | Bound/provider controller usable | Init: candidates>0 => PASS (spi_device enumerated under MTK controller); DT child but zero candidates => UNKNOWN (binding not observed). Probe explicitly checks `spi->controller` and `nvt_controller_supported(parent)`: PASS or FAIL -EPROBE_DEFER `spi_device has no bound SPI controller` / FAIL -EINVAL `controller parent missing or unsupported compatible`. | Legacy `T02_SPI_PROVIDER` provider/parent check plus `spi:` snapshot. |
| T02 SPI child registered | `spi_device` exists | Pre-registration `bus_for_each_dev(&spi_bus_type, ... nvt_scan_child)`: PASS when matching child spi_device under supported controller exists; FAIL -ENODEV `no spi child in DT` or `DT child present but no spi_device under supported controller`. Probe entry confirms PASS. | Legacy `T02_SPI_PROVIDER` pre-probe child scan. |
| T03 driver match | OF match and driver bind actually happened | `nvt_ts_init()`: SKIP if no child; after `spi_register_driver()` success, FAIL -ENODEV `spi child exists but spi core never called probe (no match)` if the module's atomic probe-entry counter is still zero; FAIL rc if registration failed. `nvt_ts_spi_probe()` entry increments the counter and latches PASS `spi core matched child; probe entered`. | Legacy `T01_DRIVER_REGISTERED` (registration) and `T04_PROBE_ENTERED` (match was consumed); `driver_registration:` snapshot. |
| T04 probe entered/exited | Probe lifetime/result | Probe entry: RUNNING. `nvt_ts_probe_common()` success: PASS. Any probe exit path: FAIL with the returned errno, reason `probe exited with error; inspect prior layers`. Detailed sublayer result stays in legacy `probe:`/pipeline error records. | Legacy `T04_PROBE_ENTERED` and `probe:` counters. |
| T05 pinctrl acquired | Optional vendor active/suspend states | `nvt_pinctrl_init()`: PASS only after devm get, both lookups and `pinctrl_select_state(pmx_ts_active)` succeed. FAIL with errno on get/defer/select errors. SKIP if vendor states absent (core default only) or suspend lookup fails; defer => FAIL -EPROBE_DEFER. `pinctrl:` reports devm acquired, active selected, suspend available. | Legacy `T06_PINCTRL`. |
| T06 regulators acquired+enabled | Optional vddi/avdd handles | `nvt_get_regulator()` records each handle; probe sets PASS only if at least one optional rail was acquired, enabled, and devm action installed. FAIL on acquire/enable errors (-EPROBE_DEFER kept). SKIP -ENODEV when neither exists; SKIP is not hardware proof that rails are off. `regulators:` reports presence/enabled/microvolts (read-only `regulator_get_voltage`, never sets voltage). | Legacy `T09_REGULATORS`. |
| T07 reset sequence done | GPIO and/or bootloader software reset | Claim failure in probe: FAIL. `nvt_reset_for_id_locked()` starts RUNNING. If reset GPIO exists: drive low, mdelay(5), best-effort engineering-reset write, drive high, mdelay(10) => PASS (reason tells whether the engineering write also succeeded). Without GPIO: PASS only if the software reset write succeeded, else FAIL. | Legacy `T07_RESET_GPIO` (claim) and `T11_RESET_ASSERTED` (sequence). |
| T08 SPI transfer ok (first read) | First completed full-length read message | `spi_setup` failure => SKIP with errno (no transfer attempted); setup success => RUNNING `no completed read transfer yet`. Every `spi_sync()` message calls `begonia_touch_diag_note_xfer(rx != NULL, ...)`. First successful in-length read => PASS; a failed read before PASS => FAIL with -ETIMEDOUT / -EMSGSIZE (short) / -EIO. Once PASS, later failures do not downgrade it but still increment error counters. `nvt_transport_xfer()` keeps its existing fixed retry cap of 5; the callback itself never retries. | Legacy `T10_SPI_SETUP` plus new runtime transfer counters; old trace had no read-success state. |
| T09 trim ID read | Six trim bytes were actually read | Each observed ID attempt in `nvt_id_observe_cb()`: PASS for a completed read (even all-FF/all-00/invalid pattern: bytes arrived), FAIL for timeout, short transfer, I/O error, or reset-failed before read. | Legacy `T12_CHIP_ID_GATED` and `chip:` raw/trim fields. |
| T10 chip match | Read ID matches the existing trim table | Same callback: PASS only when `out->valid` is set by the existing `nvt_run_id_check()` classification. Otherwise FAIL with outcome errno and exact reason `chip ID rejected: all_ff|all_00|invalid_pattern|reset_failed|timeout|short_transfer|io_error`. | Legacy `T12_CHIP_ID_GATED` gate plus `id_gate:`. |
| T11 firmware selection | Name chosen and why | `nvt_parse_dt()`: FAIL -EINVAL when no name. On success PASS with selection reason: `DT root novatek,fw-name` > `DT novatek,fw-cfg-index property` > `DT default first config (cfg_0)`; then module `fw_cfg_index` override (in-range only); then nonempty module `fw_name` override. `firmware_select:` reports name, reason, cfg_index, config count. | Legacy `T05_DT_CONFIG` (parse/selection). |
| T12 firmware request | `request_firmware()` called/returned | `nvt_update_firmware_locked()` / `nvt_fw_work_fn()`: if chip ID is not confirmed => SKIP -ENODEV `chip ID not confirmed; request_firmware not called` (gate runs before any call). After gate opens: RUNNING `request_firmware called with selected name`; then PASS only if it returned an image, or FAIL with its errno `request_firmware failed (missing/unreadable?)`. PASS here is image retrieval, not readiness. New firmware cycle resets RUNNING. | Legacy `T16_FIRMWARE_SRAM` (request phase) and `firmware_request:` snapshot. |
| T13 firmware ready | Parsed, downloaded to volatile SRAM, active info read | RUNNING while awaiting. FAIL with errno for container parse rejection, SRAM download/verify failure, or post-load info read failure; SKIP -ENODEV if chip ID gate closed. PASS only after parse + SRAM download + info/ID read succeed, reason `firmware active in SRAM; info/ID read ok`. | Legacy `T16_FIRMWARE_SRAM` result, `T17_INPUT_EVENTS` begin, `firmware:`/`fw_loaded`. |
| T14 IRQ acquired+enabled | Requested mapped IRQ and unmasked only when usable | Request mapping is legacy `T08_IRQ_RESOURCE`; `devm_request_threaded_irq` in `T14_IRQ_REQUESTED`: FAIL on error; after request IRQ is explicitly masked => new T14 stays RUNNING `IRQ acquired but remains masked; firmware not ready`. After firmware ready, `enable_irq()` + `set_irq(... enabled=true)` => PASS `threaded IRQ enabled after firmware ready`. Firmware failure leaves RUNNING/masked, not a false PASS. Removal/suspend => SKIP. | Legacy `T08_IRQ_RESOURCE` + `T14_IRQ_REQUESTED`; `irq:`. |
| T15 input registration | Input device registered | `nvt_ts_probe_common()`: PASS only after input allocation/abs setup/`input_register_device()` success; FAIL with errno on allocation/registration failure `input registration failed`. | Legacy `T13_INPUT_REGISTERED` (`T15_WORKQUEUE_SYSFS` remains a separate legacy stage). |
| T16 first touch event | Decoded frame with contact accepted by evdev sink | `nvt_ts_irq_thread()` decodes and calls `nvt_touch_emit()` first, then `begonia_touch_diag_note_frame()`. Valid points>0 accepted => PASS `touch point frame emitted to evdev`; empty frame keeps/returns RUNNING; decode or emit rejection before PASS => FAIL (and error counted). PASS is latched against later empty/failed frames. New firmware cycle sets UNKNOWN, unmask sets RUNNING; removal/suspend SKIP. | Legacy `T17_INPUT_EVENTS` plus runtime `touches`. |
| T17 first valid coordinate | First in-range decoded/reported coordinate | Shared `nvt_record_frame()` after successful emit: points>0 => PASS with reason `in-range coordinate decoded and reported`; empty frame RUNNING; decode/emit rejection before PASS => FAIL. Once PASS, never downgraded. `last_coords:` prints last x/y and points. | Legacy `T17_INPUT_EVENTS` plus runtime `last_coords`. |

### Locking, memory and transfer bounds

- Writers live in `drivers/input/touchscreen/begonia_touch_diag.c`; every exported setter,
  runtime note, and the legacy setters take one `spinlock_t` with `spin_lock_irqsave`.
  The shared pure-C ladder/runtime helpers in `novatek/nvt_ts_ladder.h` have no locking of
  their own and are called only under that lock in kernel code.
- `begonia_touch_diag_get()` takes a fixed-size snapshot under the same lock. `btd_show()`
  allocates that private snapshot with `kmalloc` (not on the stack), releases the lock at
  once, then `seq_printf`s the private copy. Concurrent `/proc` readers never read live
  writer state. Host tests pass synthetic timestamps to the same helpers.
- Runtime last-frame buffer is fixed 66 bytes (`NVT_PROTO_FRAME_LEN`, driver reads 66);
  `nvt_record_frame()` copies `min(len, 66)` and zero-fills the rest. No frame-sized stack
  copy beyond the existing 66-byte IRQ `point_data`. With `-Wframe-larger-than=512` added
  to the real kbuild commands both changed objects still compile with zero warnings.

### New `/proc/begonia_touch_diag` fields (appended; legacy fields kept)

- `ladder T00..T17`: status, errno, last `at_ns`, `first_ns`, reason; `ladder_clock`.
- `spi`: validity, `controller_bus`, `chip_select`, mode, `max_frequency`,
  `bits_per_word`, child OF node name/unit and compatible, controller node/unit and
  compatible. Populated from the live `struct spi_device`/parents after `spi_setup`.
- `pinctrl`: devm acquired, active selected, suspend available.
- `regulators`: vddi/avdd present, enabled, microvolts, rc.
- `reset_gpio`: number, claimed, polarity (`active_low`; driver asserts low/releases high)
  or `unset`. `irq`: number, trigger name/hex, requested, enabled.
- `chip`: raw six-byte hex, valid, trim_entry, id_gate outcome, attempts, rc (or not_read).
- `firmware_select`: chosen name/reason/cfg index/config count. `firmware_request`:
  name/tried/loaded/rc/search paths.
- `events`: frames, touches, errors, crc_errors, short_reads, timeouts, transfers.
  `last_frame`: length + hex, bounded 66 bytes, decode_ok. `last_coords`: x/y/points.
  `crc_note`: point frames have no CRC field; crc_errors only counts explicit frame CRC
  rejection, of which this path produces none (never faked from other errors).

## DT evidence: live FDT vs common DTS vs vendor reference

Raw decoded live properties are saved in `live_fdt_dump.txt` (offline parser, read-only).
The common DTS check used `grep -nE` over
`sources/gki/common/arch/arm64/boot/dts/mediatek/mt6785*.dts*` for `spiN:`/`spi@`,
`mt6765-spi`, `mt6785-spi`, `novatek`, `NVT-ts-spi`, `xiaomi,spi-for-tp`, `touch_spi`,
`ts_novatek`, `ts_int_active`, `pmx_ts_active`: **no matches**. The tree there contains only
`mt6785-begonia.dts` (88 lines), `mt6785.dts` (33), `mt6785.dtsi` (768); the begonia board
header explicitly lists touch as not carried over.

| Node / item | Live FDT (analyzed blob) | 5.15 common DTS for begonia | Vendor 4.14 reference (context only) |
|---|---|---|---|
| SPI controllers | Eight `mediatek,mt6765-spi` nodes, all okay by absent status: `/spi0@1100a000`, `/spi1@11010000`, `/spi2@11012000`, `/spi3@11013000`, `/spi4@11018000`, `/spi5@11019000`, `/spi6@1101d000`, `/spi7@1101e000` | None. `mt6785.dtsi:552` has only the unrelated clock-name string `"spi"` on `pwrap`. | `sources/ref/begonia-dev_14.0/arch/arm64/boot/dts/mediatek/mt6785.dts:2390` defines `spi5: spi5@11019000`, compatible `mediatek,mt6765-spi`. |
| Touch controller node | `/spi5@11019000`: compatible `mediatek,mt6765-spi`; reg `<0 0x11019000 0 0x1000>`; phandle 0x113; #address-cells 1, #size-cells 0; interrupts cells `<0 157 8>` (GIC_SPI 157, IRQ_TYPE_LEVEL_LOW); clock-names `parent-clk`, `sel-clk`, `spi-clk`; `mediatek,pad-select` raw zero cells; no status => enabled | Absent (no `/spi5` node at all) | Same base/IRQ/clock wiring in vendor dts; its `&spi5` has #address-cells 1/#size-cells 0 and the child below. |
| Touch transport child | `/spi5@11019000/touch_spi@0`: compatible `xiaomi,spi-for-tp`; reg `<0>` (CS 0); `spi-max-frequency` 0x00989680 = 10,000,000 Hz; status `ok`. This is the driver's real OF match target. | Absent | `begonia-mt6785.dtsi` adds under `&spi5` a `touch_spi@0` with compatible `xiaomi,spi-for-tp`, reg 0, status ok, spi-max-frequency 10 MHz. |
| Novatek vendor config root | `/ts_novatek`: compatible `novatek,NVT-ts-spi`, status ok, phandle 0x145; not an SPI bus child and has no reg. Props below. | Absent (no novatek node/property) | `novatek-nt36xxx-spi.dtsi` fills `&ts_novatek`; `mt6785.dts:5391` has placeholder. Driver resolves it as read-only config, not transport. |
| Reset GPIO | Root prop `novatek,reset-gpio` cells `<0x1d 2 0>`: pio phandle 0x1d (/pinctrl), pin 2 (GPIO2), flags 0. Also `novatek,reset-tddi` `<0x1d 0x2c 0>` = GPIO44 flags 0; **the current driver does not consume reset-tddi**. | Absent | Same `novatek,reset-gpio`/`novatek,reset-tddi` in vendor dtsi. |
| IRQ GPIO / flags | Root prop `novatek,irq-gpio` cells `<0x1d 1 0x2001>`: GPIO1, raw flags 0x2001. Driver uses GPIO-to-IRQ and defaults to rising edge unless root `novatek,irq-flags` exists (not observed). | Absent | Same vendor property. |
| Software reset / fast read | Root `novatek,swrst-n8-addr` 0x0003f0fe; `novatek,spi-rd-fast-addr` 0x0003f310; `spi-max-frequency` 0x004c4b40 = 5 MHz; `novatek,config-array-size` = 2. | Absent | Same vendor props; vendor cfg children name fw01/fw02 etc. Live root count 2 is observed; host/firmware naming is not inferred from it. |
| Vendor pinctrl states | Root pinctrl-names `pmx_ts_active`, `pmx_ts_suspend`; pinctrl-0 phandles 0x180,0x181; pinctrl-1 phandles 0x182,0x183. `/pinctrl` compatible `mediatek,mt6785-pinctrl`, phandle 0x1d; child phandles: ts_int_active 0x180, ts_reset_active 0x181, ts_int_suspend 0x182, ts_reset_suspend 0x183. These dumped child nodes expose only phandles; live pin mux values were not inferred. | General `pio: pinctrl@10005000` exists at mt6785.dtsi:433, but none of the four touch state nodes nor pmx_ts_* names exist. | Vendor dtsi defines ts_int_active/ts_reset_active/ts_int_suspend/ts_reset_suspend pin configurations under pio and references them. |
| Regulator supplies on touch nodes | No regulator supply properties seen on `/ts_novatek` or the transport child in the dump. Runtime optional handle lookup result is reported by `regulators:`; absence would make T06 SKIP. | Absent | Vendor driver/platform data separate; not proven here. |
| Other touch-ish nodes (not bound by Novatek driver) | `/ts_focal` compatible `focaltech,fts` status ok; `/xiaomi_touch` compatible `xiaomi-touch` ok; `/touch` compatible `goodix,touch|mediatek,touch` status okay. Other SPI controller children: `/spi0@1100a000/fingerprint@0` `goodix,goodix-fp`; `/spi1@11010000/p61@31` `nxp,p61`. | Absent | Vendor board includes multiple touch options; irrelevant to the Novatek match except they must not be mistaken for its child. |

## What the next real-device run can distinguish

Reading `/proc/begonia_touch_diag` once after boot separates: common-DTB/no-child
(T00+T02 FAIL `no spi child in DT`) vs a DT child that never became an spi_device
(T00 PASS, T01 UNKNOWN, T02 FAIL) vs spi_device present but no bind/probe (T03 FAIL)
vs probe failing inside pinctrl/regulator/reset/spi_setup/gpio-to-irq (T04 FAIL plus first
failing layer T05..T14 with its errno). Once SPI reads happen, T08 vs T09/T10 separate
controller/wire failure from a completed read of the wrong ID (hex + outcome visible)
and firmware is visible as SKIPPED by the ID gate, or FAIL at request/parse/SRAM/info.
After a confirmed chip, T11 name+reason exposes firmware choice. T14 PASS plus T15 PASS
but T16/T17 stuck RUNNING separates "driver/firmware/IRQ path up, waiting for chip
interrupts or touch frames"; T08/errors/timeouts/last_frame then show whether IRQ reads
fail or return empty/malformed frames. None of those runtime statuses exist in offline
evidence yet; all on-target stages are UNKNOWN unless the live kernel actually records them.

## Host mock/test evidence and limitations

`tools/touch_test` builds host-only `mock_nvt_spi.o` + `test_touch.o`; the pure-C protocol
and ladder/runtime headers under `common/.../novatek/` are the code shared by kernel and
host. The mock is not kernel code and there is no in-kernel SPI fault injector: it proves
shared framing/decoding/ladder behavior, not the MT6785 SPI controller or real chip.
Coverage: all-FF/all-00/invalid pattern (id_rejections, firmware gate), short transfer and
timeout (id_transport_failures; runtime short-read/timeout accounting), delayed response
(two -EAGAIN then valid) and reset failure (new delayed_reset_failure), firmware missing
or gate closed (new firmware_inventory model: -ENOENT without download), and raw touch
frame decode -> shared abstract input sink -> T16/T17, bounded copy, no downgrade (new
ladder_frame_runtime). Output: `host_test_output.txt`, ending
`ALL TOUCH HOST TESTS PASSED (307 checks)` and `TOUCHTEST_PASS`.
