# Dashboard render precheck (P1 item 9)

**Result: PASS** against the REAL `tools/usb_diag_web/server.py`, loopback
ephemeral port, temporary state directory. No dependencies were installed.

## Added

- `tools/usb_diag_web/tests/render_precheck.py`: standalone and importable
  precheck. Starts the real server via `create_server(tempdir, port=0,
  simulation=True, poll_ms=777)` in a thread, uses `http.client` directly for
  `/`, `/ui.html`, and local static references in `src=`/`href=` attributes.
  Checks status 200, expected content type, non-empty body, no unresolved
  template placeholders, and inline JavaScript syntax with Node. Optional
  Playwright runs only if already importable. `--report-json PATH` emits the
  machine-readable report.
- `tools/usb_diag_web/tests/test_render_precheck.py`: seven unittest cases
  wired into normal discovery; errors in required checks fail the suite.
- `tools/usb_diag_web/server.py`: the only route change is serving the same
  sanitized inline UI at `/ui.html` as at `/`. Previously only `/` was served.
  Both responses resolve the server-owned poll interval; no duplicate UI file
  was introduced.

## Observed results (REAL server, SIMULATED collector mode, OFFLINE)

| Check | Result |
|---|---|
| `GET /` | 200, `text/html; charset=utf-8`, 58,432 bytes, non-empty |
| `GET /ui.html` | 200, same content type, 58,432 bytes, non-empty |
| Identity | `/` and `/ui.html` rendered bodies are byte-identical; SHA-256 `d1280297477d7cad900d8a37bef117c4c535fef3b5064ea0dfe1a5d328a8ed2f` |
| Static `src=`/`href=` references parsed from raw UI | 0 external/template-referenced assets; checked 0, failures 0. `ui.html` is self-contained inline CSS/JS, with local font names rather than remote font links. `/favicon.ico` exists as a server route but is not referenced by the HTML. |
| Template placeholders | Raw known: `__POLL_MS__` ×1; unknown `__…__`/`{{…}}`/`<%…%>`/`${…}`: 0. Served unresolved placeholders on both routes: 0. Both contain `var POLL_MS = 777;`. |
| Inline JS | Node v18.19.1 `/usr/bin/node`; one classic `<script>` block, 29,724 characters; `node --check` exit 0. |
| Server lifecycle | Real server thread stopped cleanly after checks. |
| Optional Playwright render | **SKIPPED** — Python package `playwright` is not installed; skipped with reason, nothing installed. No pixel/browser-layout screenshot claim is made. |

Commands:

```sh
cd /home/Fog/projects/begonia-gki-5.15/tools/usb_diag_web
python3 tests/render_precheck.py --report-json /tmp/p1usb_render.json
python3 -m unittest -v tests.test_render_precheck
# Ran 7 tests in 0.179s — OK
```

The precheck therefore proves HTTP availability, MIME type, non-empty rendered
HTML, placeholder resolution, and JavaScript parse validity. It does not
replace a real browser rendering check; that optional layer is unavailable on
this host.
