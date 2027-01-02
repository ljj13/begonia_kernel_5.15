#!/usr/bin/env python3
"""Compile and run the MT6785 MM island cycle against poisoned register stubs."""
import pathlib
import subprocess
import tempfile

here = pathlib.Path(__file__).resolve().parent
shim = here.parent / "mm_hold_host/include"
kernel = here.parents[2] / "kernel/src/drivers/soc/mediatek"
with tempfile.TemporaryDirectory(prefix="mm_power_") as tmp:
    binary = pathlib.Path(tmp) / "test_mm_power"
    subprocess.run([
        "cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
        f"-I{shim}", f"-I{kernel}", str(here / "test_mm_power.c"),
        "-o", str(binary),
    ], check=True)
    subprocess.run([str(binary)], check=True)
