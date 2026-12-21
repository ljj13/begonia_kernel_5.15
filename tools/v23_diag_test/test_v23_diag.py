#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Host source-contract tests for v23 touch/wakeup diagnostic interfaces."""
import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
COMMON = ROOT / "sources" / "gki" / "common"


def text(rel):
    return (COMMON / rel).read_text(encoding="utf-8")


class TouchDiagContract(unittest.TestCase):
    def test_proc_read_only_and_independent(self):
        s = text("drivers/input/touchscreen/begonia_touch_diag.c")
        self.assertIn('proc_create("begonia_touch_diag", 0444, NULL', s)
        self.assertIn("input_register_handler(&btd_handler)", s)
        self.assertIn("struct input_handle *handle", s)
        self.assertIn("input_open_device(handle)", s)
        for bad in ("input_event(", "input_report", "proc_mkdir", "sysfs"):
            self.assertNotIn(bad, s)

    def test_records_coordinates_and_trail(self):
        s = text("drivers/input/touchscreen/begonia_touch_diag.c")
        self.assertIn("ABS_MT_POSITION_X", s)
        self.assertIn("ABS_MT_POSITION_Y", s)
        self.assertIn("SYN_REPORT", s)
        self.assertIn("BTN_TOUCH", s)
        self.assertIn("BEGONIA_TOUCH_TRAIL_MAX", s)
        self.assertIn("trail_x[i]", s)
        self.assertIn("position: x=%d y=%d", s)
        self.assertIn("trail:", s)
        self.assertIn("touch: %s points=%u events=%u down=%u up=%u", s)

    def test_novatek_markers_are_wired(self):
        s = text("drivers/input/touchscreen/novatek/nvt_ts_spi.c")
        self.assertIn("begonia_touch_diag_set_firmware", s)
        self.assertIn("begonia_touch_diag_set_driver", s)
        h = text("include/linux/begonia_touch_diag.h")
        self.assertIn("CONFIG_BEGONIA_TOUCH_DIAG", h)
        self.assertIn("static inline void begonia_touch_diag_get", h)

    def test_dashboard_has_dedicated_touch_section(self):
        r = text("drivers/gpu/drm/tiny/dash2_render.c")
        self.assertIn('SEC("08 TOUCH")', r)
        self.assertIn("Touch trail", r)
        d = text("drivers/gpu/drm/tiny/begonia_dash2.c")
        self.assertIn("begonia_touch_diag_get(&ti)", d)
        self.assertIn("touch_diag_state", d)


class WakeupDiagContract(unittest.TestCase):
    def test_proc_read_only_pm_observer(self):
        s = text("drivers/power/supply/begonia_wakeup_diag.c")
        self.assertIn('proc_create("begonia_wakeup_diag", 0444, NULL', s)
        self.assertIn("register_pm_notifier(&bwd_nb)", s)
        self.assertIn("PM_SUSPEND_PREPARE", s)
        self.assertIn("PM_POST_SUSPEND", s)
        self.assertIn("wakeup_sources_read_lock", s)
        for bad in ("pm_wakeup_event(", "pm_stay_awake(", "pm_relax(",
                    "__pm_stay_awake(", "__pm_relax(",
                    "wakeup_source_add", "wakeup_source_register"):
            self.assertNotIn(bad, s)

    def test_no_write_side_effects_on_proc_open(self):
        s = text("drivers/power/supply/begonia_wakeup_diag.c")
        self.assertIn(".proc_open = bwd_proc_open", s)
        self.assertNotIn(".proc_write", s)
        self.assertNotIn("copy_from_user", s)


class BuildConfigContract(unittest.TestCase):
    def test_kconfig_makefile_and_targets(self):
        k = text("drivers/input/touchscreen/Kconfig")
        self.assertIn("config BEGONIA_TOUCH_DIAG", k)
        mk = text("drivers/input/touchscreen/Makefile")
        self.assertIn("CONFIG_BEGONIA_TOUCH_DIAG", mk)
        pw = text("drivers/power/supply/Kconfig")
        self.assertIn("config BEGONIA_WAKEUP_DIAG", pw)
        pm = text("drivers/power/supply/Makefile")
        self.assertIn("CONFIG_BEGONIA_WAKEUP_DIAG", pm)
        frag = text("arch/arm64/configs/begonia_gki_v23_touch_wakeup.config")
        self.assertIn("CONFIG_BEGONIA_TOUCH_DIAG=y", frag)
        self.assertIn("CONFIG_BEGONIA_WAKEUP_DIAG=y", frag)
        b = text("BUILD.bazel")
        for name in ("control", "power", "usb", "combined"):
            self.assertIn("kernel_aarch64_begonia_v23_%s_dist" % name, b)
        bcfg = text("build.config.begonia")
        self.assertIn("CONFIG_NATIVE", bcfg) if "CONFIG_NATIVE" in bcfg else None


if __name__ == "__main__":
    unittest.main(verbosity=2)
