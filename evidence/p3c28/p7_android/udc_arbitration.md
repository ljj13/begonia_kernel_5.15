# P7 USB diagnostic UDC arbitration helper

## Deliverable and boundary

`tools/combined_diag_initramfs/udc_arbiter.c` and `udc_arbiter.h` implement
the policy as a C11, libc-only helper with static storage and no allocation.
The shared header is the same policy vocabulary already present in the
kernel observer core; the helper includes it without kernel headers. The
existing gadget code lives under `tools/combined_diag_initramfs/`; its
`init.c` was not modified, so adding this helper does not change either
Android-ramdisk or USB-diagnostic behavior until it is explicitly invoked.
It was only compiled and tested on the host against fake trees. No USB
controller, configfs attribute store, gadget driver, or device was accessed.

Files:

| File | Purpose |
|---|---|
| `tools/combined_diag_initramfs/udc_arbiter.h` | Public configuration/snapshot/report structures, action names, limits and declarations. |
| `tools/combined_diag_initramfs/udc_arbiter.c` | Bounded discovery, conservative decision, only-own-attr writes, polling CLI. |
| `tools/udc_arbiter_test/Makefile` | Builds normal and `-static` tests; `make run` runs both. |
| `tools/udc_arbiter_test/test_udc_arbiter.c` | Fifteen host tests using `mkdtemp()` fake sysfs/configfs/config trees. |

## Inputs and discovery

Defaults: sysfs root `/sys`, configfs root `/sys/kernel/config`, Android
evidence root `/config`, our gadget name `g1`. CLI options can override the
roots or gadget only for discovery/testing.

1. List directories directly under `<sysfs>/class/udc`. Names are sorted
   lexicographically. At most `UDC_ARB_MAX_UDCS` (8) entries are kept;
   additional entries set `more_udcs`, and an unreadable/non-directory class
   root is distinguished from a valid empty list.
2. For each retained UDC read `<udc>/state` as bounded, NUL-terminated text.
   Whitespace trimming accepts normal attribute newlines, but the normalized
   value must be exactly `not attached` for a TAKE. Missing, unreadable, or
   any other value is not considered free.
3. Read `<udc>/uevent` into a bounded buffer (1024 bytes in the earlier
   reviewed implementation). A `USB_UDC_DRIVER=` property with a non-empty
   driver name marks `driver_bound`. Missing/unreadable `uevent` is treated
   conservatively as possibly driver-bound, not as evidence of freedom.
4. Read our own `<configfs>/usb_gadget/<gadget>/UDC` attribute. Empty or
   `none` means not bound; a valid non-empty value identifies the UDC to
   which our gadget is already bound. An unreadable or malformed attribute
   is not guessed to be empty.
5. Discover Android's claim by path existence/type only:
   `<android_root>/android_usb` (legacy marker) and foreign gadget
   directories under `<configfs>/usb_gadget` and
   `<android_root>/usb_gadget`. Our own configured gadget directory is
   excluded from the configfs scan. If `/config/usb_gadget` resolves to the
   same directory as the already scanned configfs root, that directory is
   deduplicated rather than counted twice. A directory named `g1` under the
   Android root is still foreign when it is a different directory from our
   configfs gadget. When readable, a foreign gadget's `UDC` attribute names
   the claimed UDC.

Discovery never opens a foreign gadget's UDC attribute for writing. Marker,
directory, and `UDC` attribute values are evidence only; the helper never
reads or writes `vendor_id`, `product_id`, configurations, functions,
strings, or any Android gadget nodes.

## Decision table

Rules are applied in this order by `udc_arb_decide(snapshot, udc)`. Invalid
or absent UDC, or an inconsistent snapshot that cannot be classified safely,
gives `REJECT`.

| Priority | Observed condition | Action |
|---:|---|---|
| 1 | A foreign/Android gadget reports this UDC in its `UDC` attribute | `RELEASE` if our gadget is bound to it, otherwise `WAIT`. Android wins even if stale kernel state still says unattached. |
| 2 | Any Android marker or foreign gadget exists, even if it has not written a UDC yet | Same back-off: `RELEASE` ours if bound, else `WAIT`; do not race Android bring-up. |
| 3 | Kernel `uevent` reports a bound gadget driver | `NOOP` only when it is already ours; otherwise `WAIT`. Never write or steal a driver-owned UDC. |
| 4 | State is missing/unreadable or normalized value is not exactly `not attached` | `REJECT`; no write and no optimistic assumption. |
| 5 | Our own UDC attribute already holds a different UDC | `REJECT`, leaving the existing claim untouched. |
| 6 | Otherwise our own UDC attribute already names this UDC | `NOOP`; already claimed, do not rewrite on each poll. |
| 7 | No Android evidence, no driver, exact unattached state, our own attribute empty/none | `TAKE`: bind our gadget to the selected UDC. |

`TAKE` is therefore allowed only when all three layers agree in the snapshot:
the kernel class state says unattached, uevent shows no bound driver, and
our configfs gadget UDC is empty/none, with no Android gadget evidence.
Unreadable uevent is conservative WAIT/NOOP rather than free evidence.

The polling `tick` scans once per interval and:

* yields/releases our existing claim as soon as Android evidence appears;
* otherwise walks sorted UDCs, keeps `NOOP` for our existing claim, and takes
  the first free UDC when none is ours yet; a busy UDC does not prevent a
  different free UDC from being selected;
* remembers a `WAIT`/busy candidate and reports `WAIT` if no free choice
  exists, rather than claiming success;
* applies only `TAKE` or `RELEASE`; scan/apply errors are returned and
  reflected in `write_error`. A failed write never reports `wrote`.

`scan`, `once`, and `monitor` are CLI modes. Defaults are a 200 ms interval
and infinite monitor iterations; `--iterations` makes a run finite. Only
failure to run/scan/write returns non-zero.

## The only write path

`udc_arb_apply` accepts only `TAKE` and `RELEASE`, both targeting
`<configfs_root>/usb_gadget/<our_gadget>/UDC`.

* `TAKE` writes `<validated-udc-name>\n`; `RELEASE` writes just `\n`.
* Gadget and UDC names are bounded and validated; path traversal/overlong or
  control-character names are refused.
* Open uses `O_WRONLY | O_CLOEXEC | O_NOFOLLOW`, with no `O_CREAT` and no
  `O_TRUNC`. Missing nodes or symlinks fail; they are never created or
  followed to Android's attributes.
* EINTR is retried; a short or failed write returns an error and is not
  counted as written. Close errors are propagated.
* Real configfs/sysfs attribute stores replace the value. The host fake
  attribute is an ordinary temporary file, so only for a regular file not
  on configfs/sysfs magic the helper emulates that replacement with
  `ftruncate` to the intended payload length. The device path never needs
  that emulation.

No keep-alive daemon lifecycle, init-ramdisk integration, kernel gadget
driver registration, or changes to Android's gadget are included here.

## Host test matrix and results

All tests ran only against `mkdtemp()` trees under `/tmp`. Both logs contain
all fifteen named checks passing: regular `checks=685 failures=0`,
`UDCARBITERTEST_PASS`; static `checks=685 failures=0`,
`UDCARBITERTEST_STATIC_PASS`.

| Host test (exact printed name) | Scenario / asserted arbitration behavior | Regular | Static |
|---|---|:---:|:---:|
| `test_api_surface_and_names` | Public action names/helpers, defaults and bounded API surface. | ok | ok |
| `test_discovery_sorting_and_overflow` | Arbitrary directory enumeration becomes sorted UDC names; more than eight entries sets overflow and never overruns the array. | ok | ok |
| `test_take_then_noop_then_kernel_bind` | Empty own attribute on an unattached, driverless UDC is taken once; our bound value then gives NOOP; kernel driver evidence prevents further writes. | ok | ok |
| `test_busy_udc_skipped_for_next_free` | Earlier busy/claimed UDC is not stolen; a later genuinely free UDC can be selected. | ok | ok |
| `test_state_must_be_exactly_not_attached` | Only normalized `not attached` is takeable; other/missing state values yield conservative refusal/wait. | ok | ok |
| `test_uevent_driver_variants` | Non-empty driver properties are treated as bound; missing/unreadable and malformed variants never grant TAKE. | ok | ok |
| `test_own_attr_values` | Empty/none versus bound/malformed own UDC values distinguish unclaimed, already ours, or inconsistent ownership. | ok | ok |
| `test_android_marker_release_and_reacquire` | Android marker appearing unbinds only our gadget with newline; after Android disappears and conditions are again free, our gadget can be acquired again. | ok | ok |
| `test_foreign_configfs_gadgets` | Existence of another configfs gadget blocks TAKE; ours is released when bound; foreign gadget is not written. | ok | ok |
| `test_android_root_gadget_same_name_is_foreign` | Android-root gadget sharing our local name is still a different, foreign directory; it forces WAIT/RELEASE rather than being mistaken for ours. | ok | ok |
| `test_same_usb_gadget_dir_deduplicated` | Same physical gadget directory reachable through both roots is counted once and does not alter ownership. | ok | ok |
| `test_foreign_nodes_never_written` | Byte/content checks confirm only our own UDC is changed; foreign/Android marker/foreign gadget attributes remain untouched. | ok | ok |
| `test_missing_nodes_and_direct_apply` | Missing roots/attributes do not become created nodes; direct apply of NOOP/WAIT/REJECT or invalid input does not write. | ok | ok |
| `test_no_udc_directory` | No class UDC directory is handled conservatively (no fictional UDC); only a previously owned bind with Android evidence can be released. | ok | ok |
| `test_invalid_gadget_names_refused` | Traversal/control/overlong names and invalid UDC names are refused before opening our UDC path. | ok | ok |

Evidence: `host_udc_arbiter_test.txt` and
`host_udc_arbiter_test_static.txt`. The static log identifies the static test
binary under `tools/udc_arbiter_test/build/`.

## Open risks / not yet integrated

* This is arbitration policy plus a testable helper, not a deployed daemon.
  `combined_diag_initramfs/init.c` remains unchanged and the helper is not
  started by either ramdisk or the Android init. Wiring needs an explicit
  decision about the diagnostic/Android boot handoff.
* Host filesystem emulation cannot validate configfs semantics, kernel UDC
  stores, delayed uevent/state transitions, gadget registration timing, or
  Android's actual `/config` layout on this handset. Read-only checks plus a
  write to our own UDC can still race another binder; this snapshot policy
  backs off upon observed Android evidence but is not a kernel lock.
* Only up to eight sorted UDCs are retained; overflow is reported, not
  dynamically allocated. UDC name/state/path and uevent buffers are bounded,
  so unusual vendor attributes beyond those bounds are conservatively
  rejected or truncated rather than fully interpreted.
* Any foreign gadget is treated as Android evidence even if unrelated to
  Android; this favours yielding the controller over diagnostic capture.
* No workflow here disables/bypasses AVB, TEE, Keymaster, Gatekeeper,
  SELinux or file-based encryption. USB arbitration is read-only observation
  followed by the helper's own configfs gadget bind/unbind.
