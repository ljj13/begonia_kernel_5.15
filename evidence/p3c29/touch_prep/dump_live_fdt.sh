#!/usr/bin/env bash
# Offline reproduction of live-FDT facts. Reads the copied blob only.
set -u
B="$(dirname "$0")/live_fdt.bin"
dump() { local node="$1"; shift; local p; for p in "$@"; do printf '%s %s = ' "$node" "$p"; fdtget -tx "$B" "$node" "$p" 2>&1 || true; done; }
echo "== children =="
for n in /ts_novatek /spi5@11019000 /spi5@11019000/touch_spi@0; do echo "$n:"; fdtget -l "$B" "$n" 2>&1 || true; done
echo "== touch root =="
dump /ts_novatek compatible status spi-max-frequency novatek,config-array-size novatek,reset-gpio novatek,irq-gpio novatek,reset-tddi novatek,swrst-n8-addr novatek,spi-rd-fast-addr pinctrl-names pinctrl-0 pinctrl-1 phandle
for n in /ts_novatek/novatek,cfg_0 /ts_novatek/novatek,cfg_1; do
  echo "== $n =="
  dump "$n" novatek,fw-name novatek,mp-name novatek,tp-vendor novatek,display-maker novatek,clicknum-file-name
done
echo "== SPI controller =="
dump '/spi5@11019000' compatible status reg clocks clock-names interrupts mediatek,pad-select phandle '#address-cells' '#size-cells'
echo "== SPI child =="
dump '/spi5@11019000/touch_spi@0' compatible status reg spi-max-frequency interrupt-parent interrupts
echo "== alias =="
dump /aliases spi5 ts_novatek
