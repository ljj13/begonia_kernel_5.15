# v30.1 independent native-DRM build-only target — real Kleaf Thin-LTO build

## Result

**PASS (build/output only).** A real Android Kleaf Thin-LTO full kernel build
of a new independent native-DRM build-only target completed with exit code 0.
This is a complete kernel `Image` with MediaTek DRM built in, not the earlier
P6 object-compile / `ld.lld -r` partial link. It has **not** been booted or
validated on hardware, and it is not the normal simpledrm diagnostic image.

## Source/configuration provenance

- Authoritative common checkout: `sources/gki/common`, clean
  `port/begonia-5.15-bringup` at `5f50d7cc2fc01a7ac1718750b6448010aa944999`.
  This includes the reviewed v30.1 P2–P6 opt-in code. No commit/push was made.
- Existing old `kernel_aarch64_begonia_native_drm` target was not reused as-is:
  it carries the earlier P3-E native defconfig + diag + native_drm config
  fragments, not the v30.1 combined P2–P6 selection. No independent v301
  native build-only target existed before this work.
- A temporary **additive-only** patch defined
  `kernel_aarch64_begonia_v301_native_drm` and its `_dist` target in common
  `BUILD.bazel`; existing targets/fragments were not edited. Config
  fragments: defconfig + diag + `v30_combined` + `v301_combined` +
  `native_drm`. No dash2/simpledrm config: dash2 explicitly disables native
  DRM options and is the Route-A diagnostic variant.
- Attempt 1 (28 s, build rc 1) used the existing stacked configs including
  dash2. Real Kleaf config validation rejected the explicit conflicts:
  `CONFIG_DRM_MEDIATEK=y` vs expected empty;
  `CONFIG_PHY_MTK_MIPI_DSI_MT6785`, `CONFIG_DRM_PANEL_CSOT_NT36672A`,
  `CONFIG_BACKLIGHT_LM36273`, `CONFIG_BEGONIA_DISPLAY_DT_NATIVE` enabled vs
  expected unset. Its evidence is retained under `attempt1_conflict_*`.
- Temporary BUILD SHA-256 while building:
  `364d578b757acac9e48b2958464fb9ac529a609e9d1b847ac4edcc9a54483db5`.
  Cleanup trap restored the original: SHA-256
  `c367e2160fd9c1a3d3a82d7f19f8953804cdb3960f593bab9c6eeedac38d6caf`,
  `git apply -R` rc 0, `git status --porcelain` empty, HEAD unchanged.
  Target patch and BUILD copies are retained in this evidence directory.

## Build invocation and observed completion

From WS, actual `scripts/build_device.sh` invocation (Kleaf `tools/bazel run
--jobs=6 --make_jobs=6 --lto=thin --config=local`):

```sh
TARGET="//common:kernel_aarch64_begonia_v301_native_drm_dist" \
DIST_DIR="$WS/artifacts/dist_p3c28_v301_native_drm_20261226_051705" \
JOBS=6 LTO=thin LOCAL=1 BUILD_LOG="$E/build.log" \
  bash scripts/build_device.sh
```

- Real Kleaf Android common kernel Thin-LTO build elapsed **677.355 s**
  (reported 678 s / 11 min); rc **0**. Peaks: RSS 8,755,416 KB
  (~8550 MiB), 78 procs, 13 clang/lld; out size 40G. Host bounded JOBS=6.
- Clean attempt-2 stdout/log key evidence: target up-to-date;
  `P3-C.25 proc lifecycle` verdict PASS errors [];
  `P3-C.28 stack frame` PASS limit 2048, measured 239;
  `finalize_dist`; `BUILD_OK`; `build_device_rc=0`.
- `build.log` retains both attempts (appended); `attempt2_build.log` is the
  clean extracted second attempt (221 lines, 20,594 bytes).
- `build_exit_code.txt` = 0 (overwritten by the successful second run).

## Dist path, size, hashes

```
WS/artifacts/dist_p3c28_v301_native_drm_20261226_051705
```

79 top-level files, 625 MiB. Hashes of every file are in
`dist_sha256sums.txt`; key artifacts:

| artifact | bytes | SHA-256 |
|---|---:|---|
| `Image` | 41,462,272 | `022dffafa6e59932024fa398925378ee972fca5faee92d2bb6effa5fe0cacd65` |
| `Image.gz` | 16,170,259 | `921de1b1c5ea338c9cc15a2f1e428e3759ceed4fdd6fd226133d0e8108970fac` |
| `Image.lz4` | 19,385,707 | `62aef0700343a1f9b45d63fe7deb2de3341e4e0f596169ab5ff4490de5835c9c` |
| `System.map` | 10,914,977 | `edc7b5c0b0e8a65f3f8e5332108befc828915bb441d52c7b6e6ee1a3c7539b91` |
| `.config` | 193 KiB approx. | `82aa7afd4bfbee1832ebc361a98dc37f529e90074375d9f2ad7e2f468c7e193d` |
| `Module.symvers` | 891 KiB approx. | `3e8ae0fa59c5333c3004172ab9be28d4a80a55b0a7239c74406959d7bf728f5a` |
| `kernel_aarch64_begonia_v301_native_drm_Module.symvers` | same hash | `3e8ae0fa59c5333c3004172ab9be28d4a80a55b0a7239c74406959d7bf728f5a` |
| `modules.builtin` | 23,292 | `1359b8fd79111f9611130bcf6ca94b45a29699ea9472513329dcb12c7e0bd86d` |
| `modules.dep` | 1.5 KiB | `f10543b44aa4495d7b96dae14bc35b28d7862e72c6e95ba55d573c50716051f4` |
| `MANIFEST.txt` | 2,943 | `5cc12f57586b6fa7f0578548b694b44e597eb086c0f7bf5dfb6de12f3064a48f` |
| `proc_lifecycle_acceptance.json` | 2,519 | `50d8e5149d64ba5bf475190e5756b4f2b11f5965637899d61e5bebdae53b5b41` |
| `stack_frame_acceptance.json` | 546 | `47ce5ed39220609a63305ab917b18d4483c667f685f79c3480e0fdb1245f1135` |

Also present: `vmlinux.symvers`, `kernel_aarch64_begonia_v301_native_drm_modules`,
`modules.alias`, `modules.symbols`, `modules.builtin.modinfo`, 59 `*.ko`,
and acceptance JSON/MANIFEST. Exact byte sizes should be read from `ls`
where the table says approx.; `vmlinux` itself is retained by Kleaf in the
Bazel output base (not listed in dist).

## Linked image and config identity

- `file`: `Image` is `Linux kernel ARM64 boot executable Image, little-endian,
  4K pages`; `Image.gz` gzip max compression, original 41,462,272 bytes;
  `Image.lz4` LZ4. Bazel output-base `kernel_aarch64_begonia_v301_native_drm/`
  contains the real linked `vmlinux` 552,449,672 bytes, `Image`,
  `System.map`, symvers and the module set (mtimes 2026-12-26 05:28).
- Version: `Linux version 5.15.216-android14-11-maybe-dirty ... clang
  17.0.2 r487747c ... #1 SMP PREEMPT`. The `-maybe-dirty` suffix is from the
  temporary additive BUILD target patch, not unreviewed source edits.
- `.config`: `CONFIG_DRM=y`, `CONFIG_DRM_KMS_HELPER=y`,
  `CONFIG_DRM_MEDIATEK=y`, `CONFIG_DRM_FBDEV_EMULATION=y`,
  `CONFIG_DRM_PANEL_CSOT_NT36672A=y`,
  `CONFIG_PHY_MTK_MIPI_DSI_MT6785=y`, `CONFIG_BACKLIGHT_LM36273=y`,
  `CONFIG_FB=y`, `CONFIG_FRAMEBUFFER_CONSOLE=y`, `CONFIG_VT=y`,
  `CONFIG_BEGONIA_DISPLAY_COMPAT=y`, `CONFIG_BEGONIA_DISPLAY_DT_NATIVE=y`;
  `# CONFIG_DRM_SIMPLEDRM is not set` (native display variant).
- v30.1 P2–P5 options verified selected: touch diag + NVT touchscreen, wakeup
  diag, power monitor, battery, MT6360 VBUS, regulator diag/audit, Android
  diag + OBS; boot diag/state. Clocks/MMSYS/SMI enabled.
  `# CONFIG_MTK_IOMMU is not set`, `# CONFIG_MTK_CMDQ is not set` (still
  explicit runtime gaps, matching P6 build-only risks).

## Built-in native DRM identity

The native display stack is linked **into the kernel image**, not emitted as
loadable modules. `modules.builtin` contains, among other built-ins:

```
kernel/drivers/gpu/drm/drm.ko
kernel/drivers/gpu/drm/drm_kms_helper.ko
kernel/drivers/gpu/drm/drm_mipi_dsi.ko
kernel/drivers/gpu/drm/mediatek/mediatek-drm.ko
kernel/drivers/gpu/drm/panel/panel-csot-nt36672a.ko
kernel/drivers/phy/mediatek/phy-mtk-mipi-dsi-mt6785.ko
kernel/drivers/video/backlight/lm36273_bl.ko
kernel/drivers/soc/mediatek/begonia_android_obs.ko
```

Those `.ko` names are built-in markers; no standalone DRM/MIPI/panel/LM36273
`.ko` files exist in dist. `System.map` contains the linked MT6785 symbols:
`mt6785_color_driver_data`, `mt6785_ovl_driver_data`,
`mt6785_rdma_driver_data`, `mt6785_dsi_driver_data`, `mtk_mipi_tx_probe`,
`mt6785_mipi_tx_probe`, `mtk_mmsys_probe`, `mtk_mutex_probe`,
`mtk_dsi_probe`, `mtk_dither_config` (addresses in `identity_checks.log`).

## Modpost / loadable modules

The quiet Bazel progress output does not retain a literal `MODPOST` command
transcript; do not claim one was captured. Actual post-modpost outputs and
loadable module identities were verified instead:

- **59/59** `*.ko` in dist classified by `file` as
  `ELF 64-bit LSB relocatable, ARM aarch64, version 1 (SYSV)`, not stripped;
  inventory in `dist_ko_inventory.txt`, full identities in
  `identity_checks.log`.
- `modinfo` samples (diag, bluetooth, kheaders, mediatek-cpufreq-hw):
  `vermagic: 5.15.216-android14-11-maybe-dirty SMP preempt mod_unload
  modversions aarch64`, `intree: Y`, PKCS#7 signed by build-time generated
  kernel key SHA-256. ELF sections include `.modinfo` and
  `.gnu.linkonce.this_module`.
- `modules.dep`, `modules.alias`, `modules.symbols`, `modules.builtin.modinfo`
  and nonempty `Module.symvers` exported from the real link. Only
  `mediatek-cpufreq-hw.ko` is a standalone MediaTek `.ko`; it is not DRM.

## Integrity, scope and remaining risk

- Prior P6 evidence under `evidence/p3c28/p6_drm/` and its delivered source
  changes were not edited by this follow-up. Existing device targets and
  configs not modified. No commits/pushes, no frozen E4/device writes.
- BUILD restored and repository clean at the same authoritative HEAD; the
  independent v301 target exists only as an evidence patch, not in committed
  or current working-tree BUILD.
- Build-only proof: no boot, no DRM probe, no panel/DSI/PQ runtime validation;
  IOMMU and CMDQ remain disabled, so P6's documented runtime gaps remain.
- `identity_checks.log` ends with one harmless path probe error for
  `sources/gki/kernel/src/BUILD.bazel`; authoritative
  `sources/gki/common/BUILD.bazel` hash is recorded above and is clean.
