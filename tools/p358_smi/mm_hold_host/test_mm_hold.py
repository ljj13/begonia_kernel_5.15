#!/usr/bin/env python3
"""Compile and run the mt6785-mm-hold helper against isolated register stubs."""
import pathlib
import subprocess
import tempfile

here = pathlib.Path(__file__).resolve().parent
inc = here / "include"
kernel = here.parents[2] / "kernel/src/drivers/soc/mediatek"
with tempfile.TemporaryDirectory(prefix="mm_hold_") as tmp:
    binary = pathlib.Path(tmp) / "test_mm_hold"
    subprocess.run([
        "cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
        f"-I{inc}", f"-I{kernel}", str(here / "test_mm_hold.c"),
        "-o", str(binary),
    ], check=True)
    subprocess.run([str(binary)], check=True)
