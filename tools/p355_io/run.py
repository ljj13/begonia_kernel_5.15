#!/usr/bin/env python3
"""Compile production functions against a fault-injecting host shim."""
from pathlib import Path
import subprocess
import tempfile

here = Path(__file__).resolve().parent
src = here.parents[1] / 'kernel/src'
clk = (src / 'sound/soc/mediatek/mt6785/mt6785-afe-clk.c').read_text()
fifo = src / 'drivers/iio/common'
io = (fifo / 'begonia-fifo.c').read_text()
with tempfile.TemporaryDirectory(dir=here) as tmp:
    gen = Path(tmp) / 'callbacks.h'
    gen.write_text(clk[clk.index('int mt6785_set_audio_int_bus_parent('):clk.index('\n}', clk.index('int mt6785_set_audio_int_bus_parent(')) + 2] + '\n' +
                   clk[clk.index('int mt6785_afe_enable_clock('):clk.index('int mt6785_apll1_enable(')] +
                   io[io.index('struct bf_dev {'):io.index('static const struct iio_chan_spec_ext_info')])
    exe = Path(tmp) / 'check'
    subprocess.run(['cc', '-std=gnu11', '-O2', '-Wall', '-Wextra', '-Werror', '-I', tmp,
                    '-I', fifo, here / 'check.c', '-o', exe], check=True)
    subprocess.run([exe], check=True)
