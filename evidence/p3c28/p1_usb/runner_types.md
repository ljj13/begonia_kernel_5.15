# Runner LiveSummary type check (P1 item 9)

**Status: the affected stage runner already contains the integer
`active_session` fix. I independently reproduced and verified it, and changed
no runner source.** The repository has no C#/TypeScript runner project to
patch or compile.

## Location and toolchain discovery

- `grep -rIin LiveSummary` over `WS/tools`, `docs`, and `README.md` found no
  C#/TypeScript source: only documentation describing this fix. Searches for
  `.cs`, `.ts`, `.csproj`, `package.json`, and `tsconfig` under `WS/tools`
  found no runner project/build configuration.
- The actual E4 runner is outside the repository at
  `D:\Project\REDMI\__wsl\p36\stage\run_experiment_e4.ps1`, with its PowerShell
  syntax parsed under installed host `pwsh` 7.6.11. Pester 3.4.0 is installed
  globally on this host, but the runner directory has no Pester test project
  or test configuration; therefore no project unit-test file was added. The
  independent extracted-function harness below is the regression evidence.
- In WSL: `node` is `/usr/bin/node` (v18.19.1); `npm`/`npx` resolve under
  `/mnt/g/Environments/nodejs`; no `tsc`, `dotnet`, `pwsh`, or Windows
  `powershell` executable is on the WSL PATH. The Windows host has
  `node.exe`, `npm.ps1`, and `dotnet.exe`, and the `pwsh` tool works. Node was
  used for the inline-JS check; no C#/TS build or type check exists to run.

## Root cause and existing patch

The prior evidence bundle (`docs/parts/p3c26_e4_evidence.json`,
`offline_fixes_and_gaps[2]`) marks the active_session type mismatch as
`offline_fix_candidate`: the runner treated Collector 1.3's integer
`live_status.active_session` as an object. The task report already records the
offline stage patch. The patched function is lines 39–59:

```powershell
$a = $j.active_session
$ss = $j.sessions
$nSess = if ($ss) { @($ss).Count } else { 0 }
if ($a -is [int] -or $a -is [long] -or $a -is [double]) {
  $aid = [int]$a
  $a = @($ss) | Where-Object { $_.session -eq $aid } | Select-Object -First 1
}
```

The numeric case resolves the session object from `sessions` before reading
its `commands`/`keepalive`. A finished `null` uses the inactive summary; an
older E3 object still passes through. The `try/catch` returns
`live_status_unavailable=<message>` rather than hiding an error.

Runner SHA-256 (unchanged by me):
`75e518726ff4d260baf4d2e646aa35fe6b7220ff6164e8a50bfe4dbc603638c9`.

## Independent checks

The host validation harness parses the runner AST, extracts only `LiveSummary`,
and invokes it against three JSON fixtures derived from the REAL E4 status
capture (fixtures are synthesized offline; labels below are fixture names):

| Case | Observed summary | Result |
|---|---|---|
| Real captured finished state (`active_session=null`) | `active=false finished=True exit_reason=reconnect_window_expired sessions=1 updated_utc=12/25/2026 10:03:57` | OK |
| Collector 1.3 active integer (`active_session=7`, simulated modification) | `active=true session=7 hello=True frames=1867 rx_bytes=584687 proto=3 responded=16/16 completed=True pings=56 pongs=56 pong_timeouts=0 last_rtt_ms=63.221 avg_rtt_ms=179.245 disconnects=usb_disconnect sessions=1 …` | OK |
| Older E3 object compatibility (`active_session` is session object) | Same fully populated active summary as above | OK |

PowerShell AST parse errors: **0**. All three cases: **OK**. No blank-field
object-property access or `live_status_unavailable=` occurred.

## Limit

This validates the fixed function in isolation on a captured schema and two
compatibility fixtures; it is not a new hardware run and did not rerun the
full Windows adb experiment. If the runner is later copied into the
repository, move this harness into that project's PowerShell test framework.
