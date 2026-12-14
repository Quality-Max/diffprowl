# Offline CI report

Run this after the authoritative full job. The installed binary embeds the
reporter and needs Python 3.11+ as `python3` on PATH (standard library only).
It needs no network, credentials, Git metadata or application checkout.
It never starts tests or changes a native status. Preserve that status separately.

## Synthetic example

With a built binary on PATH, run from this repository or copy the
[sample](../examples/ci-report/sample.json) to the same relative path.

```sh
diffprowl report examples/ci-report
diffprowl report examples/ci-report --format markdown
diffprowl report examples/ci-report --case-hash "$(python3 -c 'print("b"*64)')"
```

The example has one red Playwright attempt. Its bounded plan selected one
of two cases and missed the failing case. The lookup returns run 42, attempt 1.

`diffprowl report DIRECTORY [--format json|markdown] [--case-hash SHA256]`
writes one report to stdout (default JSON). Redirect outside DIRECTORY.
Exit 0 means the report was generated, including empty input, red runs,
unknown comparisons or misses. Exit 2 indicates invalid arguments, unreadable
input, malformed or unsupported evidence, or an unavailable interpreter.
Fix the batch and rerun. No input record is printed in a validation error.

## Input schema 1

Use a dedicated local directory per trusted repository. Every immediate
`*.json` file must be a decoded-and-serialized [observation batch](ci-observation.md)
with `schema: 1`, `records` and `rejected`. Subdirectories are ignored.
Supply one lane and manifest version per file. For example, in the private
integration that already calls the importer, write the following.

```python
batch = ingest(samples)
batch.update(lane="unit", version="v4.1")
path.write_text(json.dumps(batch))
```

Both top-level labels are optional and default to `unknown`. Use public-safe
labels of 1–64 ASCII letters, digits, dots, underscores, plus or minus signs,
starting with a letter or digit. Change version when the pinned invocation,
runner or platform changes. Keep actual manifests, paths and identity maps
private. Records retain their original format. Supply all nullable fields,
including null timing values. The reporter checks summary inputs and assumes
the importer already validated native evidence and the application verified
provenance. It cannot detect missing jobs.

## Output schema 1

JSON contains `schema`, `totals`, `groups`, `rejected`, `conflicting_attempts`
and optionally `lookup`. Markdown renders the same measures.

- One attempt key consists of lane, run ID, attempt number, runner and scope
  digest. Identical records count once. Conflicting copies (including version
  drift on that key) exclude the entire key and increment `conflicting_attempts`
  once. Importer rejection counts sum per file because they have no identities.
- Each summary counts `attempts` including retries and distinct `prs`.
  Groups split by lane, runner, scope SHA-256, version, engine SHA-256,
  collector SHA-256 and individual change kind. Multi-tag attempts contribute
  to multiple groups and once to totals. This is an all-attempt report.
  Apply the [study protocol](ci-study-protocol.md) separately for cohort selection.
- `baseline_backed` counts loaded baselines out of attempts. `selected` and
  `observed` sum final selections and observed inventories, including partial
  observations. A converted pytest run can add new tests and remove departed
  tests without expanding. Misses still use the original plan.
  `expanded` counts non-null expansion reasons. `expansion_rate`
  divides by attempts (null for no attempts). `causes` ranks those reasons by
  descending count with alphabetical ties.
- `red` counts nonzero native exits. `incomplete` counts incomplete evidence.
  These can overlap. `comparable` requires non-null normalized omissions.
  Cold or incomplete comparisons count as `unknown`. `bounded_comparable`
  requires an original plan, including an empty one. If `bounded_with_failures`
  is zero, failure detection on bounded plans remains untested.
- `missed_cases` counts original-plan omissions across comparable attempts,
  including repeat occurrences. `missed_attempts` counts affected attempts.
  A later full expansion can mask a miss in the native report. Neither measure
  establishes what would happen during actual subset execution.
- `timings` gives measured sample count `n` and nearest-rank p50 and p95
  (rank rounded up) in seconds for planning, observer export and full
  execution. Nulls are excluded independently. Empty percentiles are null
  (— in Markdown). Export is available for pytest only and measures one
  observer phase. Durations may overlap. Case counts cannot establish CPU
  savings or billing changes.
- For private investigation, pass a lowercase 64-hex case hash from the
  private identity map. Only observed failures match. Each hit includes
  lane, runner, scope digest, run ID, attempt, native status and outcome
  (`miss`, `covered` by the original decision, or `unknown`). An empty lookup
  gives no passing evidence. Keep arguments and results private. Ordinary
  summaries omit case hashes and individual run IDs.
