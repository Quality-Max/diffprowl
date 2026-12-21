# Qualify a frozen Playwright plan

Run this optional experiment **after** the ordinary full CI job. Preserve its
status and artifacts independently. Never use an experimental exit status to
override CI or a trial to publish a baseline. This source-checkout tool needs
Python 3.11+, Git and a POSIX host. Use a disposable runner with trusted code,
private inputs, a minimal environment and no production credentials. The tool
executes the revision and the reset hook. It provides no security sandbox.

## Prepare one private input directory

Freeze the lane before inspecting outcomes. Use the same commit, Playwright
version, configuration, project, worker count, environment and pinned dependencies
throughout. This driver supports a single optional project and config path.
Keep other options in the tracked config. Avoid mutable external state during
collection. A suite that mutates services in response to `--list` needs a
different isolation strategy.

| File | Source |
| --- | --- |
| `report.json` | Complete full [observation](e2e.md) at the head, including the original plan |
| `identities.json` | Private `--identities` output from that observation |
| `baseline.json` | Exact baseline **input** to that observation when it loaded one |
| `inventory.json` | Full native listing from the same head and configuration |
| `selected.txt` | Native Playwright test list for a nonempty strict subset |

To capture the inventory, run this from a clean checkout with an empty private
results directory. Add the same project and config flags used for the trial.

```sh
DIFFPROWL_RESULTS_DIR="$private" node_modules/.bin/playwright test --workers=2 \
  --list --reporter="$diffprowl/adapter/playwright_reporter.cjs"
mv "$private/playwright.json" "$private/inventory.json"
```

Resolve `planned_before_run` against the private identity map. Use the native
list format, for example `[desktop] › cart.spec.ts › cart › adds one item`,
with paths relative to Playwright's root directory. Include every new ID.
Each arm rechecks the full inventory. Each subset must also reproduce exactly
the planned IDs via `--test-list ... --list`. This catches ambiguous names,
implicit setup projects and repeat expansion. Empty, whole and expanded plans
use two full arms. A full-versus-full agreement supplies no subset evidence.

## Run three pairs

```sh
python3 adapter/playwright_pairs.py --repo "$checkout" --inputs "$private" \
  --output "$new_directory" --hook "$reset_script" --environment fixture-v1 \
  --workers 2 --seconds 1800
```

Use a local repository with the observed commit reachable from a branch and
baseline ancestry available. The driver creates a fresh clone, home, temp and
cache directories per arm. It calls a trusted executable hook from the clone:

- `reset` installs the locked dependencies or links an immutable installation,
  resets all services and caches, verifies readiness and the frozen environment,
  and prints only JSON such as `{"environment":"fixture-v1","token":"reset-1"}`.
  Return a unique nonsecret reset receipt ID for each arm. Fail closed if
  isolation cannot be verified. The driver checks the token and environment
  label. Only the hook can attest to the actual database, queue or service reset.
- `cleanup` tears down owned resources even after a failed reset. It must be
  idempotent and exit zero. Hooks cannot export environment variables to their
  parent. Supply immutable browser paths and other required settings up front.

The order is full/trial, trial/full, full/trial. Arms run serially. A suspected
miss stops further experiments. The wall budget covers the whole experiment.
A timed-out command loses its process group. Cleanup has a separate 30-second
grace period. Use external runner limits for the study's aggregate CPU budget
and a final teardown guard. Required CI must run outside these limits.

## Read the evidence

Only counts and the verdict go to stdout. Keep the new directory and its
`pairs.json` private. It contains hashes, revision and runner settings, fallback
reason, per-arm costs, reset hashes, project names, case IDs and ordered attempts.
The original observation's omissions remain a disagreement even if a replay
would pass. A full-only failure on a selected ID differs from an omitted ID.
Retries, skips, extra failures and differences between repeats remain visible.
An agreement can include matching failures or skips. Never count skips as passes.

| Exit | Meaning |
| --- | --- |
| 0 | Three comparable pairs agree |
| 1 | Observed miss, outcome disagreement or unstable repeat |
| 2 | Inconclusive, including invalid input, drift, timeout, reset failure or missing receipts |

Treat a missing output file or an interrupted process as inconclusive. The
private `total` includes preparation and execution. Do not sum it with its
components. Preparation includes cloning, reset and listing. Execution includes
the native invocation and reading its receipt. Teardown contributes to total.
Wall seconds use a monotonic clock. CPU seconds cover this process and reaped
children, excluding external services and detached workers. Collect separate
measurements for those services and the original observation, baseline
publication and transfer. These receipts alone cannot establish CI savings.

See the [live synthetic fixture](../adapter/test_playwright_live.py) for the
hook contract and an order-dependent failure, and the [roadmap](ROADMAP.md)
for the remaining pilot gates.
