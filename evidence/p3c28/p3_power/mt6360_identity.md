# P3-C.28 — MT6360 adapter identity and read-only status

## Output and states

The existing read-only MT6360 path is in `common/drivers/power/supply/begonia_mt6360_vbus.c` with pure decoding in `begonia_mt6360_diag.h` and the shared wire transaction in `begonia_mt6360_txn.h`. Its diagnostic entry is `/proc/begonia_mt6360_diag` (0444), separate from `/sys/kernel/begonia_power/battery_diag`. The existing read-only VBUS power-supply object is unchanged; no `set_property` or synthetic property is added.

The diagnostic prints `adapter_of_node`, `adapter_identity_proven`, `adapter_identity_method=of_node_compatible_reg_phandle`, `adapter_reg_base`, `adapter_controller_phandle`, `adapter_parent_of_node_phandle` (and a value/presence field when available), and display-only `adapter_bus`/`adapter_nr`. Once a client exists it prints `chip_id_reg=0x0300`, PMU page, vendor mask/expected value, raw chip ID hex, revision, `mt6360_status`, errno; and VBUS register provenance, raw hex, `vbus_present`, `charger_online` and source. USB_STATUS1 and CHG_STAT passive decode fields are also exposed.

| Condition | Identity output |
|---|---|
| Correct adapter node but no diagnostic client yet, or attach exhausted before any chip read | `mt6360_status=UNAVAILABLE`, reason errno, chip ID `UNAVAILABLE`; not evidence of a wrong chip. |
| Read attempted and transport/regmap read failed | `mt6360_status=UNKNOWN`, `chip_id_raw=UNAVAILABLE`, `chip_id_read_errno=<original negative errno>`. |
| Read returned but `(raw & 0xF0) != 0x50` | raw hex is retained for diagnosis; `mt6360_status=UNKNOWN`, `mt6360_status_errno=-ENODEV`, `chip_valid=0`. |
| Read succeeded and vendor nibble is `0x5` | `mt6360_status=IDENTIFIED`, errno 0, revision is low nibble (`raw & 0x0F`). |
| VBUS status read failed | `charger_online=UNAVAILABLE`, `vbus_error=<errno>`, `charger_online_errno=<errno>`; never copied from chip identity or nominal DT state. |

`charger_online` here means the read-only external-charger detection status (`FOD_STAT.CHRDET_EXT`), not a claim that charging is allowed or that a charger-control register was written. It is `1` exactly when that bit is set on a successful read, otherwise `0`; a failed read follows the row above.

## Adapter identity method

The runtime search is `i2c_for_each_dev()` over existing adapters only, not a bus-number lookup and not an I2C address scan (`begonia_mt6360_vbus.c:111-152`). It uses `i2c_verify_adapter(dev)`, takes an adapter reference on a match, and releases it after the diagnostic client is created. `adap->nr` is saved only for display after identity succeeds.

A candidate must satisfy all of the following (`begonia_mt6360_vbus.c:111-138`, pure predicate `begonia_mt6360_txn.h:58-86`):

1. The adapter has a device-tree `of_node`.
2. That node is compatible with `mediatek,i2c`.
3. Its first `reg` address equals `0x11016000`, the MT6785 I2C5 controller physical base.
4. Its OF path basename is the controller's DT spelling: `i2c5@11016000`, `i2c5`, or `i2c@11016000` (the live-FDT spellings found in the reference material). Suffix/prefix spoofing is rejected.
5. The controller node's own phandle is nonzero. On Linux the adapter's `of_node` is the controller node, so this is the parent controller identity for clients on that bus. The bus above it (the controller node's parent) is not the controller: its phandle/value is reported separately when present and is not substituted for the controller phandle. A missing parent phandle does not fabricate one.

A successful match records the full OF node path, reg base and controller phandle. A failed lookup leaves `adapter_identity_proven=0` and causes no chip access or heuristic fallback to a different bus. The adapter-derived info is checked with the reported dynamic bus number varied in host tests: a positive identity still matches independent of that number.

## MT6360 register address table

The in-tree MFD driver is `common/drivers/mfd/mt6360-core.c`. Its slave enum (`18-24`) is TCPC=0, PMIC=1, LDO=2, PMU=3 with addresses (`35-38`) 0x4E, 0x1A, 0x64, **0x34**. Its register ranges (`40-50`) put DEV_INFO at logical `0x300`. `mt6360_check_vendor_info()` (`348-364`) reads DEV_INFO through this logical namespace and tests vendor mask `0xF0` against `0x50`.

`mt6360_regmap_read()` (`399-453`) extracts a big-endian logical register address, chooses `ddata->i2c[bank]`, and calls `i2c_smbus_read_i2c_block_data()` with only the low register address. PMU accesses take the ordinary byte path without the CRC conversion used for PMIC/LDO banks. The vendor implementation confirms this: `drivers/misc/mediatek/pmic/mt6360/pmu/mt6360_pmu_i2c.c:36-45,52-74` passes a `u8` register address to SMBus read/write-block-data helpers, and vendor chip checking at `236-246` reads `i2c_smbus_read_byte_data(client, 0x00)`. Vendor `mt6360_pmu.h` supplies the register offsets (`DEV_INFO` 0x00, `USB_STATUS1` 0x27, `CHG_STAT` 0x4A, `FOD_STAT` 0xE7).

| Diagnostic logical reg | In-tree bank / slave | Byte on wire before read | Value decode | Reference |
|---|---|---|---|---|
| `0x0300` DEV_INFO / chip ID | Bank 3 (PMU), slave `0x34` | `0x00` | `[7:4]` vendor, expect `0x5`; `[3:0]` revision | `mt6360-core.c:35-56,348-364`; `begonia_mt6360_diag.h:17-24,37-61` |
| `0x03E7` FOD_STAT | PMU, `0x34` | `0xE7` | bit 4 (`0x10`) `CHRDET_EXT` → VBUS present / charger online | `mt6360_charger.c:68-79,167-177`; `begonia_mt6360_diag.h:25,64-67` |
| `0x0327` USB_STATUS1 | PMU, `0x34` | `0x27` | `[6:4]` code 0..6: NO_VBUS, UNDER_GOING, SDP, SDP_NSTD, DCP, CDP, BC12_DISABLED; other unknown | `mt6360_charger.c:622-626`; `begonia_mt6360_diag.h:29-30,69-73,102-121` |
| `0x034A` CHG_STAT | PMU, `0x34` | `0x4A` | `[7:6]` state 0..3 not-charging/charging/full/fault; bit 5 VBAT_LVL | `mt6360_charger.c:208-212`; `begonia_mt6360_diag.h:26-28,32-35,75-100` |

"PMU page/bank 3" is a logical selection, **not a page-select register write**. The bank byte must not be sent as a second address byte. The corrected implementation in `begonia_mt6360_txn.h:32-55` therefore sends a one-byte command phase containing only the low register byte followed by a one-byte read, on slave 0x34 only. Only these four logical registers are allow-listed; other addresses and other slave addresses are rejected before the transport callback. Unsupported flags are rejected by the kernel adapter. Short/nonnegative non-two counts map to `-EIO`; negative transport errno is propagated unchanged; output is not invented on failure.

## Read-only proof and scope

- The pure transaction constructs exactly two messages: a one-byte command/address phase and a one-byte `READ` phase for the selected status register. The command phase is intrinsic to an I2C register read (the host writes the pointer then reads data); it is not a charger register payload write. It does not issue a write to a control/voltage/current/protection register.
- `begonia_mt6360_vbus.c:82-100` is the only conversion to `struct i2c_msg`, requesting `i2c_transfer()` with count 2. No SMBus emulation assumption is hidden. The allow-list rejects everything except the PMU status reads above. No register-value argument is sent to the chip.
- The only four register addresses in the read path are DEV_INFO (`0x300`), USB_STATUS1 (`0x327`), CHG_STAT (`0x34A`) and FOD_STAT (`0x3E7`). They are decoded, never used as a setpoint. USB type/charge state are observations, not commands. The VBUS diagnostic does not enable charging, change current/voltage limits, or touch protection.
- Adapter matching enumerates registered adapters. The only device creation is the fixed-address diagnostic client at 0x34 after proved DT identity, not probing addresses on the bus. The driver reports `register_writes=0 bus_scans=0 read_only=1`. Chip ID and status reads happen through `begonia_mt6360_read_reg()`. No charger-control API is called and no power_supply setter is installed.
- Earlier project evidence and device ownership are unchanged by this source-only work: no adb, fastboot, serial, I2C or runtime operation was run.

## Audit correction and remaining hardware risk

The first revision of this diagnostic emitted two address bytes (bank plus low byte) for PMU accesses. Cross-checking the in-tree regmap and vendor PMU code above showed that the bank must instead select slave 0x34 and only the low byte goes on the wire. That defect was corrected before final tests and object builds; the host mock now rejects a two-byte command phase or any flag mismatch. This correction is a protocol repair, not a charge-control change.

Remaining risks: this is compiled and mock-tested, not silicon-verified. A real adapter may not expose the expected OF node or the controller may not be registered; then identity stays unverified and nothing is read. The direct `i2c_transfer` status path may need controller/SMBus timing and concurrent-access validation, and an existing MT6360 MFD/charger driver may own the same physical client or access the PMU concurrently. The diagnostic only reads four status registers but does not claim to own or reset the charger. A real read must confirm that chip ID is `0x50..0x5F` and that `FOD_STAT.CHRDET_EXT` tracks the physical VBUS state; plug/unplug truth is not fabricated here. Sample field names and errno handling are exercised by the 1763-assertion host test.
