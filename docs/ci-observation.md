# CI observation record, version 1

Use `adapter/observation.py` **after** the full job to compare an advisory plan
with observed failures. The importer takes decoded objects in memory. It never
launches a runner, changes its exit status or publishes a baseline. An observation
cannot establish that a subset would pass in isolation.

## Input contract

Supply one sample per attempt from a single trusted repository. Join files from
one fresh output directory to its own private CI manifest. Validate the tested
revision, collector, scope, engine and full invocation before ingestion. The
importer can check internal consistency but cannot authenticate the files or
detect all cross-run substitutions.

| Source | Required sample keys |
|---|---|
| DiffProwl pytest observer schema 3 | `context`, `report` from report.json, `plan` from plan.json and `receipts` from receipts.json |
| Playwright observer report schema 2 | `context`, `report` from report.json for the full lane |

For a complete Playwright inventory, pass `--identities` a new private file on
the full observation. Supply only the keys as `sample["observed_ids"]` using
`list(json.loads(path.read_bytes()))`. The importer checks the count and inclusion
of all selected and failing cases. Verify exact membership against the native
list before a paired trial. Without this file a bounded report may expose only
part of the inventory.

A baseline file has a different schema. Do not supply one in place of a report.
Legacy Panthera pytest schema 2 requires separate qualification. Narrowed
Playwright invocations cannot serve as full controls. Keep the private attempt
ledger even for runs with missing or rejected reports.

### Context supplied by CI

| Field | Meaning |
|---|---|
| `run_id`, `attempt`, `pr` | Positive integer pipeline ID, one-based attempt number and PR number. Preserve reruns as distinct attempts. |
| `concurrency` | Positive integer worker count actually used. Resolve automatic settings before recording. |
| `baseline_distance` | Integer commit count from `git rev-list --count BASELINE..HEAD` after verifying ancestry. Zero for identical revisions, null without a loaded baseline. |
| `engine_sha256`, `collector_sha256`, `scope_sha256` | Lowercase 64-hex SHA-256 digests of the executed binary, pinned collector artifact and exact scope file bytes. For an embedded collector use its containing binary. Keep runner versions, platform and invocation in the private manifest. |
| `change_kinds` | Nonempty list of distinct tags from `source`, `test`, `helper`, `fixture`, `docs`, `config`, `dependency`, `refactor`, `other`. See the [sampling protocol](ci-study-protocol.md). |
| `full_run_seconds` | Optional pytest wall time measured by CI around the native test process, including startup. Omit if unavailable. Playwright uses the observer's own measurement. |

For a local example, use the development environment and run this Python code
with `adapter` on the module search path. Here `directory` is a private path and
`context` is the dictionary described above.

```python
import json
from pathlib import Path
from observation import ingest

def ingest_pytest(directory, context):
    files = {
        key: json.loads((Path(directory) / f"{key}.json").read_bytes())
        for key in ("report", "plan", "receipts")
    }
    return ingest([{"context": context, **files}])
```

The caller handles I/O and JSON decoding errors separately. Never log the input
or raw decoding errors. Pytest ingestion uses the existing inventory validator
and needs the adapter's pytest dependency.

## Reading the result

`ingest(samples)` returns `schema: 1`, a sorted list of `records` and a
`rejected` map of reason to count. Rejection codes are `malformed`,
`inconsistent`, `unsupported_schema`, `unsupported_runner`, `narrowed_run`
and `duplicate`. Within one batch every otherwise valid copy of the same
(run ID, attempt, runner, scope digest) is rejected if the key repeats.
Deduplicate identical file imports in the private ledger first. Preserve
conflicting duplicates for investigation. Keep one cohort per batch.

Each record contains `schema: 1`, the required context fields above and the
following allowlisted fields. Test lists are sorted, unique case hashes.
Pytest IDs use SHA-256 of the UTF-8 node ID. Playwright keeps its native hashes.
Keep these linkable identifiers private, including on rejected or incomplete runs.

| Field | Meaning |
|---|---|
| `runner` | `pytest` or `playwright`. |
| `head_commit`, `baseline_commit` | Tested and loaded Git revisions, full lowercase object IDs. Missing baseline is null. A Playwright observation with unverifiable inputs may lack a head. |
| `complete`, `exit_code` | Evidence completeness and native integer status. A failed suite can have complete evidence. |
| `observed`, `observed_ids` | Observed case count and identities. On incomplete runs this can be partial. A bounded Playwright report exposes only some identities, so the inventory list is null unless all IDs are known. |
| `planned_before_run`, `selected`, `expand_reason` | Original bounded decision, final selection and expansion code (null if bounded). An empty plan selects zero. A null plan has no bounded decision. Playwright reconstructs its decision from the observed inventory, including new and volatile cases. |
| `new_tests`, `opaque_tests`, `not_run` | Counts of new cases, pytest cases with opaque inputs and Playwright cases left unexecuted after a serial failure. Null means unavailable. |
| `failures`, `native_omitted_failures`, `omitted_failures` | Observed failing cases, omissions reported by the native observer and omissions relative to the original decision. Retain private phase receipts for diagnosis. |
| `timings` | Nonnegative elapsed seconds or null for each of `planning_seconds`, `export_seconds` (pytest only) and `full_run_seconds`. The first two come from the observer. `full_run_source` is `ci`, `observer` or null. These intervals do not establish CPU use or billed savings. |

For example, a new failing pytest case can cause a post-run expansion. The
native omission list can then be empty even though the original plan missed
the case. Inspect `omitted_failures` for that comparison. A decision to run
everything from the outset already covers new cases. A cold or incomplete run
has **null** normalized omissions even when a native report gives an empty
list. Separate full expansions from bounded decisions when measuring detection.

Use the [offline CI report](ci-report.md) to aggregate these batches. Supply
optional lane and version labels on the batch envelope.
