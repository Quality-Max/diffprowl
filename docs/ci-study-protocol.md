# QualityMax unit CI study, protocol 1

This protocol fixes the sampling and cost rules for [the PR study](https://github.com/Quality-Max/diffprowl/issues/7).
The sampling window opens only after the private manifest is registered.
The question is whether a bounded plan catches the same failures and reduces CPU
and elapsed time after overhead. The ordinary CI gate remains authoritative.
Every study observation runs the entire scope. Playwright has a separate study.

## Freeze the lane

Use QualityMax Woodpecker `main.yml`, step `test-unit`, PRs targeting `master`.
The reference is the application tree at `3ab4dc1f2a7a6a9f264199c4bd59080b83b1d521`.
Use the full branch of `scripts/woodpecker-unit-tests-with-summary.sh` from that
tree. The ordinary control runs from the application root with its pytest defaults.

```sh
python -m pytest tests/unit/ --cov=. --cov-report= --timeout=300 \
  --timeout-method=thread -n auto --durations=25 -m "not live and not security" \
  --junit-xml=junit-unit.xml
```

Keep coverage in the control. For observation add the coverage context flag
`--cov-context=test`, plugin `-p scripts.panthera_observer` and the application's
prepare and finish steps.
The application pins Panthera **v0.2.0-rc.1** for Linux x86-64 at source
`c52dbd75d8a437177506547a105f7393e85875b4`, planner request 1, application observer
schema 2. Verify the binary against `tools/panthera/pin.json` and use the matching
`tools/panthera/observer.json`. These legacy schema 2 receipts differ from
DiffProwl's schema 3 pytest receipts. Before activation, validate an application-side
conversion to the [CI observation record](ci-observation.md) against private plans,
collections and phase receipts. Never relabel schema 2 as schema 3 or infer phases
from summaries.

Verify these SHA-256 digests before accepting a study attempt. Hash the raw
tracked file bytes from the reference tree and the executable after extraction.

| Input | SHA-256 |
|---|---|
| Linux x86-64 engine | `cca4887bd85faff43202eb85018de686569dfbbf296a9673c477f6e40eb68948` |
| `scripts/panthera_observer.py` | `315d5093f39d156eeb2c1f35da8ae70a72288eb60d4bb345e8cf0b66a6f71451` |
| `tools/panthera/observer.json` | `7748797bcdae6705d9fdccc1999943e960dbde545b619a22c14bfdac30b04df2` |
| `scripts/woodpecker-unit-tests-with-summary.sh` | `23f4fe2dcce032a5a6a7e5f51fdaeefe51cd6c64c95731e0c2d31f1041c436ac` |

The lane specifies `python:3.12-slim` and pytest 8.3.5. The image tag, plugin
versions and automatic worker count can vary. Before opening the window, freeze
the resolved image digest, Python patch, pytest, xdist, pytest-cov, coverage,
pytest-timeout, package lock digest, worker count, CPU and memory limits, engine
and collector digests, scope digest and protocol revision in an immutable private
manifest. Preserve the runner class and coverage settings. Record drift separately
and exclude mismatches from matched pairs. If the underlying pin, collector or
lane changes, close the window as incomplete and register a new version.

## Count PRs once

1. Register the manifest's UTC activation time in application-controlled storage.
   Start with the first PR pipeline created at or after activation. Order by
   creation time, numeric pipeline ID, then attempt. Resolve pending earlier
   attempts before closing a checkpoint. Do not backfill historical successes.
2. Keep a private ledger of every pipeline, including canceled, filtered, focused,
   missing and failed jobs. Key attempts by repository, lane, run ID and attempt.
   Ignore identical reimports. Quarantine conflicting duplicates. Record PR,
   target and tested revisions, head, full scope, actual baseline commit and
   distance (`git rev-list --count BASELINE..HEAD` after verifying ancestry).
   Distinguish the PR head from any synthetic merge revision.
3. Use the first attempt per PR with the frozen full invocation and a verified
   ancestor baseline **actually loaded** in the plan. Count it even if pytest
   fails, the plan expands or the comparison is incomplete. Keep later heads,
   retries and reruns as secondary evidence. A cold first attempt stays in the
   ledger even if a later head becomes the first baseline-backed observation.
4. The application's fast paths can bypass the job, focus files or activate a
   landing-page selection plugin. Record these separately. Only an independent
   full observation on the same revision can qualify such a run. Keep cold,
   incompatible, missing and unverifiable baselines outside the baseline-backed
   denominator. Show all attempts and unique PR counts by reason.
5. Freeze a checkpoint at 10 and a final cohort at **30 distinct qualifying PRs
   total**, including those first 10. Stop after 60 calendar days from activation
   if short and report the shortfall. Report red, expanded and incomplete counts
   as overlapping dimensions. Review misses on secondary attempts too.

Assign all matching change kinds from the merge-base to head diff before inspecting
outcomes. Use both sides of renames. Apply the first matching row per path, then
add `refactor` for any rename or at least 20 changed paths as a size proxy.
Keep the path rules and actual paths private to the application.

| Kind | Rule |
|---|---|
| dependency | Dependency manifests, lockfiles, vendored packages |
| fixture | conftest modules and fixture directories |
| test | Test modules |
| helper | Remaining test support files |
| docs | Documentation directories and Markdown |
| config | CI, runner, build and deployment settings |
| source | Application code, static assets and templates |
| other | Everything else, including unavailable diffs |

Freeze the exact path matchers in the manifest. Report tag overlap. Count each
PR once in totals. Reserve positions **1, 5, 11, 17, 24, 30** for paired runs
regardless of tags, plan size or result. No replacements for unavailable inputs.

## Run paired controls

For each reserved revision, retain the original plan, tested tree and baseline.
Run three fresh pairs, alternating full-first and selected-first across successive
pairs, starting full-first. Each arm gets a clean checkout, new processes,
coverage files, caches, temporary directories and reset local service state.
Use identical pinned inputs, worker count and runner allocation. Run serially on
the same isolated runner. Disable study profiling in both arms. Verify the full
collected inventory and exact selected identities including new cases before
interpreting a pair. An expanded plan gets two full runs. If the subset cannot
be reconstructed, retain the full control and mark the pair inconclusive.

Cap extra experiments at **24 CPU-hours** across all processes and **60 minutes
wall per arm**. Enforce the remaining budget on the experiment runner. Never
interrupt required CI for this budget. Record timeouts and unfinished pairs.
Stop extra trials on a suspected miss, corrupted evidence, loss of isolation or
budget exhaustion. Preserve full CI and investigate before any new study.

## Compare outcomes

Use the private parametrized node ID and phase (setup, call, teardown). Compare
the original plan with observed failures before applying any post-run expansion.
Count failing new tests outside a bounded plan even if the native observer later
adds them. An initial full-suite decision already includes new tests.
Retain the native omission count separately. Keep distinct counts
for selection omissions and disagreements in actual paired execution.

| Outcome | Classification |
|---|---|
| Miss | A full failure lies outside the plan, or a full failure on a selected node is absent in the subset. Separate those two causes. |
| Extra failure | A subset failure has no failing node in the full control. |
| Phase disagreement | Both runs fail the same node with different sets of failing phases. Record separately from missing or extra nodes. |
| Flaky | The same arm varies across clean repeats. Flag every affected comparison and retain any observed miss. |
| Inconclusive | Collection error, invalid inventory, missing receipts, timeout, unresolved drift or incomplete arm. Preserve observed discrepancies and mark unknown counts unavailable. |

Skipped and unexecuted tests supply no passing evidence. Report passing versus
skipped differences separately. Report both the number of comparable PRs and
the number with observed failures on bounded plans. If no such failures occur,
failure detection remains untested. Keep the scope observation-only and schedule
a known-failure replay separately. Never add seeded faults to the PR denominator.

## Account for costs

The [paired cost calculator](paired-costs.md) applies these rules offline to a
private ledger. Its worked examples use synthetic timings.

Record per-arm process-tree CPU seconds and elapsed seconds independently.
Measure end-to-end job time separately from the pytest interval. Include startup
once. Charge concurrent work by the union of wall intervals and by actual CPU.
Record actual study cost including both arms, profiling, extra full observations,
failed attempts and preparation. Keep that ledger separate from the model below.

For each matched pair let F be ordinary full cost, S selected cost and P the
incremental cost of retrieval, snapshotting, planning and applying the plan.
Use paired differences and report each revision's median and range across the
three repeats. Model both CPU and wall separately.

- Use S for bounded plans and F for fallback. Charge P even on fallback for work
  actually performed. Model an independent additional full audit on every fifth
  bounded plan in cohort order. Never duplicate a fallback as an audit.
- Charge one initial profile and publication plus incremental refresh and upload
  on every eligible green full master publication in the window. Subtract the
  ordinary master run only if independently measured. Allocate these shared costs
  equally across cohort PRs and disclose the publication count.
- Net saving per PR equals F minus modeled execution, preparation, audit and
  allocated profile costs. Retain losses. Break-even occurs when the sum of
  execution savings covers all incremental costs. Report unknown when required
  measurements are unavailable. Keep cold-run costs visible separately.

Show measured sample sizes and unmeasured classes. Six sampled revisions cannot
establish total CI savings. Avoid extrapolating provider bills or pipeline speed
from case counts or worker times. Publish only sanitized aggregates and opaque
investigation references. Any rollout requires a separate [decision](https://github.com/Quality-Max/diffprowl/issues/8).
