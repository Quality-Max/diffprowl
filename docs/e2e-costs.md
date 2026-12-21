# Playwright paired costs

Use this offline calculator after the [paired experiment](playwright-pairs.md).
Python 3.11+ and the source checkout are sufficient. It reads a single private
JSON ledger and emits aggregate JSON. It never starts a test or changes CI.

## Try a synthetic cohort

```sh
python3 examples/e2e_cost_ledger.py > /tmp/synthetic-pairs.json
python3 adapter/e2e_costs.py /tmp/synthetic-pairs.json
```

The [generator](../examples/e2e_cost_ledger.py) is an executable schema example.
Each metric has 29 bounded positions and one fallback at position 3. A full
arm costs 10 seconds, a subset 4. Every position costs one extra second and
shares 30 seconds of fixed costs. Positions 6, 11, 16, 21 and 26 incur an
additional full audit. Projected net is 29 × 6 − 30 − 30 − 50 = **64 seconds**.
The actual experiment consumed 29 × 43 + 61 + 12 = **1,320 seconds** per metric.
These invented inputs demonstrate arithmetic only.

## Private ledger, schema 1

Use one frozen lane and the [roadmap](ROADMAP.md) cohort order. Keep the ledger
and all raw inputs private. The calculator trusts the operator to freeze the
manifest before outcome review, record all attempts, enforce the study window
and verify the provenance of each receipt. It cannot reconstruct those facts
from timings. Never put credentials in the ledger.

Each cost is an object containing nonnegative finite `cpu_seconds` and
`wall_seconds`. Use null for an unknown measurement. Zero means measured zero.
Use the same process boundary, resource allocation and time units throughout.

| Top-level field | Meaning |
| --- | --- |
| `schema` | Integer 1 |
| `lane` | Frozen `environment_hash`, Playwright `version`, `workers`, `project` and `config`. Preserve null options. |
| `targets` | Predeclared minimum net seconds across 30 PRs for each metric |
| `entries` | Up to 30 distinct PRs and revisions in cohort order. Keep failed and missing positions. |
| `other_actual` | Measured experiment costs outside the supplied receipt totals, including aborted attempts |
| `initial_profile`, `publication` | Separate incremental costs for the first profile and its publication |
| `refreshes` | One incremental profile and upload cost per refresh. Use [] for none, null for unknown. |

Each entry contains:

- `pr`, a unique private PR key, and `plan`, either `bounded` or `full`.
  Preserve the actual `fallback` string, or null for a bounded plan.
- `expected`, the independently retained `commit`, `baseline_commit`,
  `baseline_hash`, `inventory_hash`, `observation_hash`, `list_hash` and
  `version` corresponding to the driver's pins. The version is the Playwright
  version. The hashes use the driver's canonical JSON digest.
- `inventory`, a map from every full case hash to its project name, and
  `selected`, the exact effective list of hashes (all cases for fallback).
- `receipt`, the parsed contents of the private `pairs.json` from the driver.
  Use null for a missing receipt. Keep the other entry fields in place.
- Five separate incremental costs: `planning`, `retrieval`, `observer`,
  `transfer` and `cold_start`. Include work on fallback. Only allocate costs
  outside the arm totals and shared budget. Allocate cold starts outside the
  cohort once across entries and retain the allocation method privately.

## Measurement boundaries

`actual_experiment` sums each receipt's top-level total once plus `other_actual`,
including disagreement runs. This describes the supplied observations, even
for an unfinished cohort. The experiment already includes both arms of each
repeat, preparation, validation and cleanup. A missing total yields null.

The model uses each arm's inclusive total as the cost of a lane with equivalent
setup, listing, reset and teardown. Preparation and execution are components
of that total. Do not charge them again. If the ordinary job has different
setup, or external services consume unmetered CPU, collect comparable evidence
before using the model. The driver cannot measure remote service CPU.

For each repeat, start with the full arm total. Subtract the trial total for a
bounded plan or the same full total on fallback. Deduct one additional full
total every fifth bounded plan, all five incremental costs and one thirtieth
of shared costs. A fallback never increments the audit counter. The second
full arm in a fallback pair is measured experiment work only.

`paired_net_seconds` reports the minimum, median and maximum of three **paired
differences** at each ordinal position. `projected` sums the medians separately
for CPU and runner wall time. Losses stay negative. `break_even_shared_seconds`
is the maximum total shared charge before net turns negative. Zero net breaks
even. A pass requires strictly positive net meeting both targets. Decisions use
exact decimal inputs before rounding for display.

Incomplete cohorts, missing measurements, mismatched pins, reused resets,
inventory drift, unstable outcomes and unresolved discrepancies block a pass.
A missing target leaves the decision unknown even if net can be computed.
A valid report exits 0 for pass, fail or unknown. Malformed ledgers exit 2.
Only ordinal positions and aggregates leave the calculator. A passing cost
gate alone cannot authorize skipping or establish provider billing savings.
