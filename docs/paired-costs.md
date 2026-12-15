# Paired pytest costs

Run `python3 adapter/paired_costs.py PRIVATE_LEDGER.json` from the repository
root. Python 3.11+ is sufficient. The tool reads one trusted JSON file and
writes an aggregate JSON report. Exit 2 indicates unreadable or invalid input.
An unknown result is valid output. No runner, network or CI changes are involved.

## Input schema 1

Use one frozen [protocol 1](ci-study-protocol.md) cohort. Supply a JSON object
with the following fields. Every cost object has `cpu_seconds` and
`wall_seconds`, each a nonnegative finite number or null if unmeasured.
Use zero only for known zero cost.

| Field | Meaning |
|---|---|
| `schema` | Integer 1 |
| `plans` | One `bounded` or `full` per qualifying PR in cohort order, including unsampled positions. Use the actual fallback decision. |
| `pairs` | Additional experiments in chronological order. Keep failed attempts. |
| `other_actual` | Measured study work outside the listed arms and preparation, including actual profiling, publication, cold observations and aborted work. Keep the underlying ledger private. |
| `initial_profile` | Modeled initial profiling and publication cost. |
| `refreshes` | One incremental refresh and upload cost for each eligible green master publication. Use an empty list for none and null if the count is unknown. Subtract an ordinary master run only if independently measured. |

Each pair has a one-based `position` from 1, 5, 11, 17, 24 or 30. Supply
`first` as `full` or `trial`, alternating across successive pairs starting
with full. Each position needs three fresh pairs. Leave missing positions
empty. The calculator will show how many repeats were recorded.

- `full` measures ordinary unprofiled full pytest. `trial` measures selected
  execution or a second full run on fallback. Both include worker startup.
- `preparation` measures incremental retrieval, snapshotting, planning and
  application of the plan. Charge only work actually done, including on fallback.
- `differences` holds nonnegative counts for `omissions`, `missing_failures`,
  `extra_failures`, `phase_disagreements`, `skip_differences` and `flaky`.
  Count original-plan omissions separately from selected failures missing in
  the trial. Use null for an inconclusive pair. Retain the node and phase
  evidence for every discrepancy privately. Stop on a suspected miss.

The collector must verify identical inputs, full inventory, trial identities,
clean resets and runner allocation. Measure process-tree CPU across all workers.
Use elapsed time for serial arms and the union of overlapping wall intervals
inside each charge. Allocate overlap between charges once. Retain component
timings and end-to-end job duration separately. Enforce the experiment budget
on the runner. This offline calculation cannot establish those conditions.

## Reading the result

`actual_experiment` sums both arms, preparation and other measured work, even
on disagreement. The projection uses an equal share of the initial profile
and refreshes across all qualifying PRs. Each bounded plan uses the trial
cost, plus another full cost on every fifth bounded plan. A fallback uses the
ordinary full cost once. Deduct execution, preparation, audit and shared costs
from ordinary full cost for each pair before computing the median and range.

The sampled net sums the medians for the reserved positions. The calculator
keeps decimal inputs and shared costs exact until it decides break-even.
Zero counts as break-even. Any negative net counts as a loss. Missing repeats,
disagreements and unknown required costs prevent a break-even conclusion.
The break-even shared cost per PR is the largest average shared charge those
positions could absorb. A negative value means even free profiling would leave
a loss. A partially sampled cohort has unknown cohort break-even. Never infer
billed savings or extrapolate these estimates to unmeasured PRs.

## Worked example

Run `python3 -m unittest discover -s adapter -p 'test_paired_costs.py'` to
exercise the synthetic calculations. With one bounded PR, each of three pairs
costs 100 CPU seconds full, 40 selected and 5 in preparation. An initial
profile of 8 and a refresh of 2 give a modeled saving of **45 CPU seconds**.
The actual experiment with 15 more CPU seconds outside the pairs costs
**450 CPU seconds**. The same fixture loses two elapsed seconds per PR.
