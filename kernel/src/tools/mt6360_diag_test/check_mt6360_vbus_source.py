#!/usr/bin/env python3
"""Host-side contract checks for drivers/power/supply/begonia_mt6360_vbus.c.

The kernel driver itself is compiled by the arm64 GKI build.  These checks pin
the safety and usability invariants that compile-time alone cannot express:
read-only register access, standard read-only power_supply, deterministic
adapter alias basis and bounded deferred-attach diagnostics.
"""
import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
DRIVER = ROOT / "drivers/power/supply/begonia_mt6360_vbus.c"
DIAG_H = ROOT / "drivers/power/supply/begonia_mt6360_diag.h"


def check_source():
    src = DRIVER.read_text()
    header = DIAG_H.read_text()
    failures = []
    count = [0]

    def need(cond, msg):
        count[0] += 1
        if not cond:
            failures.append(msg)

    need("#include <linux/power_supply.h>" in src, "missing power_supply.h")
    need("<linux/workqueue.h>" in src, "missing workqueue.h")
    need("#define BEGONIA_MT6360_I2C_BUS\t\t5" in src, "bus 5 constant changed")
    need("#define BEGONIA_MT6360_I2C_ADDR\t\t0x34" in src, "addr 0x34 constant changed")
    need("#define BEGONIA_MT6360_PSY_NAME\t\t\"begonia-vbus\"" in src,
         "read-only power_supply name missing")
    need("i2c5@11016000" in src and "i2c5" in src and "subpmic@34" in src,
         "DT alias/subpmic basis comment missing")
    need("of_alias_get_id" in src or "i2c_add_adapter" in src,
         "DT alias adapter numbering not documented")

    # Exactly one I2C transfer call site and exactly one read-only transfer.
    need(src.count("i2c_transfer(") == 1, "unexpected extra i2c_transfer call")
    need("msgs[1].flags = I2C_M_RD;" in src, "read phase not I2C_M_RD")
    need("msgs[1].len = 1;" in src, "read phase is not one byte")
    need("msgs[0].len = 2;" in src, "register-address phase is not two bytes")
    need("No register-data write exists" in src, "read-only register comment missing")
    for pat in (r"i2c_smbus_write", r"regmap_write", r"i2c_master_send",
                r"i2c_smbus_read_word", r"\.set_property\s*="):
        need(re.search(pat, src) is None, "forbidden access pattern: " + pat)

    # Read-only standard power_supply with no writable properties.
    need("devm_power_supply_register(" in src, "power_supply not registered")
    need("get_property = begonia_mt6360_vbus_get_property" in src,
         "get_property callback missing")
    need(".type = POWER_SUPPLY_TYPE_USB" in src, "power_supply type not USB")
    for name in ("POWER_SUPPLY_PROP_ONLINE", "POWER_SUPPLY_PROP_PRESENT",
                 "POWER_SUPPLY_PROP_STATUS", "POWER_SUPPLY_PROP_CHARGE_TYPE",
                 "POWER_SUPPLY_PROP_USB_TYPE"):
        need(name in src, "property missing: " + name)
    for name in ("POWER_SUPPLY_USB_TYPE_SDP", "POWER_SUPPLY_USB_TYPE_DCP",
                 "POWER_SUPPLY_USB_TYPE_CDP", "POWER_SUPPLY_USB_TYPE_UNKNOWN",
                 "POWER_SUPPLY_STATUS_DISCHARGING",
                 "POWER_SUPPLY_CHARGE_TYPE_FAST",
                 "POWER_SUPPLY_CHARGE_TYPE_TRICKLE",
                 "POWER_SUPPLY_CHARGE_TYPE_NONE"):
        need(name in src, "mapping missing: " + name)

    # Deferred attach, bounded retry and observable error state.
    for needle in ("INIT_DELAYED_WORK", "schedule_delayed_work",
                   "cancel_delayed_work_sync", "WAITING_FOR_ADAPTER",
                   "WAITING_FOR_PROBE", "PROBE_FAILED", "RETRY_WAIT",
                   "BEGONIA_MT6360_ATTACH_TRIES", "last_error=%d",
                   "adapter_nr=%d", "adapter_of=%s", "version=2"):
        need(needle in src, "lifecycle/diagnostic token missing: " + needle)
    need("g_stopping" in src, "shutdown guard missing")
    need("proc_remove" in src, "proc teardown missing")
    need("g_proc_entry" in src, "proc handle not tracked")

    # Shared decoder invariants.
    for token in ("0x0300", "0x0327", "0x034A", "0x03E7"):
        need(token in header, "register constant missing: " + token)
    if not failures:
        print("SOURCE_CONTRACT_OK checks=%d" % count[0])
    return failures


def main():
    failures = check_source()
    if failures:
        for f in failures:
            print("FAIL:", f)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
