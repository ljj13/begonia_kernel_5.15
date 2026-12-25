# begonia touch firmware inventory (offline)

Search scope: regular files under WS whose path lies in a firmware directory and whose
basename matches `*novatek*`, `*nt36*`, `*nvt*`, or `*touch*`, with `.git` excluded.
Result: **18 files**, all 326,684 bytes, all ASCII Intel HEX (`:100000...`, final record
`:00000001FF`). They are three vendored copies of the same six files. No raw `.bin`
Novatek image and no `novatek_nt36672a_g7_fw01.bin`/`_fw02.bin` plain file was found in
any firmware directory under WS. Raw machine-readable rows: `firmware_inventory.tsv`.

Origin for every row is **UNKNOWN** unless documented otherwise: the only copies are in
`WS/sources/ref/` reference source trees, with no provenance manifest or vendor delivery
receipt establishing how those checked-in iHEX files were produced. Firmware-looking
names are not used to infer a chip model or to claim they match the attached panel.
The repo docs (`docs/parts/p3g1_1_touch.md`, `docs/TASK_REPORT.md` and related driver
matrix/status files) and the reference DTS mention these names, but that documents only
the vendor naming/selection, not the origin or authenticity of the blobs. No firmware was
loaded into a driver, compiled into an image, or downloaded to a chip in this work.

All paths are relative to `/home/Fog/projects/begonia-gki-5.15` (WS).

| Size (bytes) | SHA-256 | Path | Origin |
|---:|---|---|---|
| 326684 | `5b658c434b934ac28a7593356bcdf55193ba822fc34237dd58cfbad2d5afc61d` | `sources/ref/begonia-dev_14.0/firmware/novatek_nt36672a_g7_fw01.bin.ihex` | UNKNOWN |
| 326684 | `2a4fe7bc889322619e1680c9d7fea567fdcf273a065e780108ea12ac7b4b2503` | `sources/ref/begonia-dev_14.0/firmware/novatek_nt36672a_g7_fw02.bin.ihex` | UNKNOWN |
| 326684 | `f3bfa4e41744b18a920ab9e9a21908d1b45b8b2531df7ddff90f7f45dbfc70b7` | `sources/ref/begonia-dev_14.0/firmware/novatek_nt36672a_g7_mp01.bin.ihex` | UNKNOWN |
| 326684 | `b3813c6f1f3feb2bb4d5d0f07d34cbb571abf21a5e293bf64cd653a40ba0eca9` | `sources/ref/begonia-dev_14.0/firmware/novatek_nt36672a_g7_mp02.bin.ihex` | UNKNOWN |
| 326684 | `d7c8257fc33eb1d92668c570ca861cf392253fa087eb82eadeecb270cd7f24ff` | `sources/ref/begonia-dev_14.0/firmware/novatek_ts_fw.bin.ihex` | UNKNOWN |
| 326684 | `0ed6f4b30c5076d4503e929a7429d113cb1588baabe3f2cac2d92855ff8f8efa` | `sources/ref/begonia-dev_14.0/firmware/novatek_ts_mp.bin.ihex` | UNKNOWN |
| 326684 | `5b658c434b934ac28a7593356bcdf55193ba822fc34237dd58cfbad2d5afc61d` | `sources/ref/xiaomi-begonia-dev_aosp-13/firmware/novatek_nt36672a_g7_fw01.bin.ihex` | UNKNOWN |
| 326684 | `2a4fe7bc889322619e1680c9d7fea567fdcf273a065e780108ea12ac7b4b2503` | `sources/ref/xiaomi-begonia-dev_aosp-13/firmware/novatek_nt36672a_g7_fw02.bin.ihex` | UNKNOWN |
| 326684 | `f3bfa4e41744b18a920ab9e9a21908d1b45b8b2531df7ddff90f7f45dbfc70b7` | `sources/ref/xiaomi-begonia-dev_aosp-13/firmware/novatek_nt36672a_g7_mp01.bin.ihex` | UNKNOWN |
| 326684 | `b3813c6f1f3feb2bb4d5d0f07d34cbb571abf21a5e293bf64cd653a40ba0eca9` | `sources/ref/xiaomi-begonia-dev_aosp-13/firmware/novatek_nt36672a_g7_mp02.bin.ihex` | UNKNOWN |
| 326684 | `d7c8257fc33eb1d92668c570ca861cf392253fa087eb82eadeecb270cd7f24ff` | `sources/ref/xiaomi-begonia-dev_aosp-13/firmware/novatek_ts_fw.bin.ihex` | UNKNOWN |
| 326684 | `0ed6f4b30c5076d4503e929a7429d113cb1588baabe3f2cac2d92855ff8f8efa` | `sources/ref/xiaomi-begonia-dev_aosp-13/firmware/novatek_ts_mp.bin.ihex` | UNKNOWN |
| 326684 | `5b658c434b934ac28a7593356bcdf55193ba822fc34237dd58cfbad2d5afc61d` | `sources/ref/xiaomi-begonia-dev_fifteen/firmware/novatek_nt36672a_g7_fw01.bin.ihex` | UNKNOWN |
| 326684 | `2a4fe7bc889322619e1680c9d7fea567fdcf273a065e780108ea12ac7b4b2503` | `sources/ref/xiaomi-begonia-dev_fifteen/firmware/novatek_nt36672a_g7_fw02.bin.ihex` | UNKNOWN |
| 326684 | `f3bfa4e41744b18a920ab9e9a21908d1b45b8b2531df7ddff90f7f45dbfc70b7` | `sources/ref/xiaomi-begonia-dev_fifteen/firmware/novatek_nt36672a_g7_mp01.bin.ihex` | UNKNOWN |
| 326684 | `b3813c6f1f3feb2bb4d5d0f07d34cbb571abf21a5e293bf64cd653a40ba0eca9` | `sources/ref/xiaomi-begonia-dev_fifteen/firmware/novatek_nt36672a_g7_mp02.bin.ihex` | UNKNOWN |
| 326684 | `d7c8257fc33eb1d92668c570ca861cf392253fa087eb82eadeecb270cd7f24ff` | `sources/ref/xiaomi-begonia-dev_fifteen/firmware/novatek_ts_fw.bin.ihex` | UNKNOWN |
| 326684 | `0ed6f4b30c5076d4503e929a7429d113cb1588baabe3f2cac2d92855ff8f8efa` | `sources/ref/xiaomi-begonia-dev_fifteen/firmware/novatek_ts_mp.bin.ihex` | UNKNOWN |

Notes for the next on-target experiment:

- The current driver's firmware path is `request_firmware(&fw, name, dev)` with names
  selected in T11. On a target these resolve through the normal firmware search
  (`/vendor/firmware`, `/lib/firmware` as logged). The inventory above being only in
  `sources/ref` does not make it available to the target.
- iHEX text is not a raw firmware container accepted by the existing parser (the reference
  tree also has `.bin.ihex` names, not plain binaries). Nothing here was converted, and no
  claim is made that converting would produce a valid NVT36672A firmware package.
- In the ladder, a missing/unreadable image becomes T12 FAIL with `request_firmware`'s
  errno **only after T10 confirmed the chip ID**; an unconfirmed chip makes T12/T13 SKIP
  with `chip ID not confirmed; request_firmware not called`. No firmware lookup or chip
  register write was performed in this offline task.
