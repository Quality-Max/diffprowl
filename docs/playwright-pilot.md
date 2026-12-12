# Playwright pilot on the QualityMax landing page

This local trial compares an extra selected run with an independent full
control on the QualityMax landing compatibility Chromium lane. All 157 cases
from three real specs ran in every control. The static server has no database,
queue or persistent browser state. Results apply only to this snapshot.

## Results

The clean baseline passed all 157 tests. The native full list matched all 157
baseline IDs and the filtered native list matched all nine planned IDs for both
heads. Three repeats of the same equivalent edit tested run variability.

| Edit | Selected wall (s) | Full wall (s) | Selected / full failures | Omitted failures |
| --- | ---: | ---: | ---: | ---: |
| Equivalent, pair 1 | 6.100 | 59.066 | 0 / 0 | 0 |
| Equivalent, pair 2 | 4.017 | 66.504 | 0 / 0 | 0 |
| Equivalent, pair 3 | 6.173 | 61.799 | 0 / 0 | 0 |
| Positive control | 9.539 | 49.926 | 1 / 1 | 0 |

All 36 selected case outcomes and attempt histories agreed with their full
controls. The positive control failed on the same price assertion in both
runs. Both reported exit status 1. No retries, unexpected passes, setup errors
or order-dependent differences were observed. Retries were disabled and the
subset always ran first. This cannot establish order independence, especially
on lanes with shared databases or queues. Keep this lane observation-only.

These are elapsed process times on a shared developer host. The subset column
covers native Playwright. The full column includes the observer. Both include
server startup and teardown. Browser installation, list generation, baseline
creation and the separate preflight plan are outside the table. Host load was
uncontrolled. No CPU, billed minutes or net CI savings were measured.

## Pins

| Input | Value |
| --- | --- |
| QualityMax source | `3ab4dc1f2a7a6a9f264199c4bd59080b83b1d521` |
| Static asset Git tree | `a1b7b5606b9f843e003c56528ec40b32ca3ff7fb` |
| DiffProwl | `a5efe4d5518d1168f021d1a6a1520a6a1d88b888`, local debug build |
| Binary SHA-256 | `eea4aebb8f782522c1361fb6fa26979c2490969e4cd8189e08a64ed0d9e29d43` |
| Host | macOS 27.0.1 arm64, Node 24.18.0, Python 3.14.5 |
| Runner | Playwright Test 1.64.1, Chromium headless shell revision 1248, browser 156.0.8078.4 |
| Project | Chromium desktop, six workers, fully parallel, no retries |
| Scope | schema 2 with empty explicit inputs, automatic per-spec import closures |
| Scope SHA-256 | `02eb1278b22be90edb379d197b085c1e758b9c019ac0165f9510f479c00f8a48` |
| Private fixture baseline | `f1834e0018ca3aebc82239f445395f8126fc825f` |
| Equivalent edit | `8256a0b78586e78f10a5d1ee30c1ecd7f74b93b4` |
| Positive control | `2cfd4628cf41750a9364bcc5abf283863a96f864` |
| Baseline SHA-256 | `16b9fb9b3424afcf4b8ac54db0b93ca42615251848177b25c7acf321c321740a` |

Two tracked symlinks in the application would prevent a reusable whole-tree
baseline. A private Git fixture held the three unchanged specs, a dedicated
project configuration and a copy of the receipt reporter. A separate clean
application checkout supplied the pinned static files and server. This measures
the extracted lane with a fixed build and custom worker settings. Application CI
and its full gates were unchanged.

## Reproduction

1. In private scratch space, prepare the two checkouts as above. Install the
   pinned runner and browser locally. Keep generated screenshots, reports and
   browser artifacts out of the tracked inputs. Pin the application revision,
   runner and browser together in the observer runtime ID. Recheck the static
   tree and clean checkout before accepting results.
2. Use the application's loopback static test server through Playwright
   `webServer`. Disable server reuse and proxying, and restrict browser host
   resolution to loopback. Each invocation must start its own server, worker
   processes and browser contexts. Any occupied port, failed readiness check
   or setup error invalidates that comparison.
3. Use a private second copy of the [reporter](../adapter/playwright_reporter.cjs)
   with its own destination for each native list and run. Include the normal
   [observer](e2e.md) reporter on every full run. Keep titles, lists and raw
   receipts local. Generate a clean schema 7 baseline with one full observation.
   The initial calibration with a reporter outside the fixture gave
   `unrecognized_config`. It supplied no reusable evidence.
4. For the bounded change, add a trailing comma to the expected two-element
   annual price array. For the separate positive control, start from the
   original expectation and increase the first expected amount by one cent.
   Keep both edits confined to the same nine-case spec with stable titles.
5. At each head, run `playwright test --list` with the pinned project. Use
   the full list and baseline with `e2e.prepare`, `e2e.derive` and
   `shadow.plan_shadow` (schema 3) to plan without outcomes. Resolve selected
   hashes to native list entries, write a private test list and check it with
   `playwright test --test-list FILE --list`. Match all IDs, including project
   and repeat identity, to the full baseline and the bounded plan respectively.
   [check_lists](../adapter/playwright_pilot.py) enforces these checks for a
   fixed inventory. On mismatch, preserve the full run and mark the comparison
   inconclusive.
6. Run the selected list, then start a fresh full `diffprowl observe playwright`
   control against the original baseline even if the subset fails. Repeat three
   times on the bounded change and once for the positive control. Use separate
   fresh receipt directories, verify native exit statuses and record monotonic
   elapsed time around each process. Verify the failing assertion independently
   before counting a red control as a detection.
7. Pass the parsed baseline, selected hashes, two list receipts, two run
   receipts and full report to `playwright_pilot.compare_pair`, with the pinned
   fixture head and verified reset status. A missing file, unavailable reset,
   stale report, setup error or incomplete run means unknown omissions. The
   helper compares the original plan, native inventory, attempts, outcomes and
   failures. It does not launch the runner or verify host isolation.
