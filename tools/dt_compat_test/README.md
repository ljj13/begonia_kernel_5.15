# Begonia legacy DT compat host tests

Host-side regression tests for `drivers/soc/mediatek/begonia_dt_compat.c`
(the P3-B.3 v9 extension: PMIC compatible + `regulators` container cloning).

The tests compile the real compat source against the kernel tree's bundled
`scripts/dtc/libfdt` with small shim headers (`shim/linux/*.h`), build
synthetic vendor-style FDTs, run `begonia_dt_compat_early_fixup()` and check
the resulting FDT.  They require only a host C compiler.

Cases (11): normal_vendor, already_converted, missing_pmic,
invalid_pmic_compat, bad_phandle, existing_regulators, space_exhaustion,
non_target, idempotent, failure_cleanup, live_dtb (optional, set
LIVE_DTB to a compiled live.dts).

Run from the repository root:

    make -C tools/dt_compat_test run