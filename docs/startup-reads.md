# Startup read attribution experiment

[Issue #6](https://github.com/Quality-Max/diffprowl/issues/6) reports nine
full selections among 21 clean reversions from 40 attempts. The original
change/base pairs were unavailable for all 21. The private evidence file
was absent from 34 local application worktrees and its path had no history
on local refs. Neither the issue nor its comments supplied the list.
The separate 25-change manifest was excluded. No historical revision was
replayed or classified as a failed revert.

## Synthetic regression only

Run the observer tests from the repository root after building the debug engine.

```sh
python -m unittest discover -s adapter -p test_pytest_observer.py
```

Each case starts a fresh Git fixture, collects a green full baseline and
changes only a tracked text file. Two xdist workers collect the suite.
The second importer uses Python's module cache. Each changed run executes
all three tests with native exit 1. The table counts selected nodes on
the changed revision. A full selection means 3/3 regardless of planner reason.

| Import order | Original 592576b | Current default | Experimental |
| --- | --- | --- | --- |
| Direct first | 1/3 | 3/3 | 2/3 |
| Transitive first | 1/3 | 3/3 | 2/3 |
| Direct first, two readers | 2/3 | 3/3 | 3/3 |

Full selections were 0/3 originally, 3/3 by default and
1/3 experimentally. Every full control failed only
`tests/test_other.py::test_value` and `tests/test_registry.py::test_value`
in the call phase. The original plan missed the registry failure in each
single-reader order. Experimental selections contained all six failing
node/phase pairs across the three controls. These are intersections with
full receipts. No subset was executed and no CPU savings were measured.

## Limits

The observer defaults to session scope for collection resource reads.
For local experiments only, pass `--diffprowl-startup-reads` in the pytest
arguments to both prepare and pytest. Rebuild the baseline for each mode.
Collector content and invocation arguments participate in shared fingerprints.
Worker evidence missing the reader field is incompatible.

Only direct main-thread module reads during test collection with a matching
repository module name and import path qualify. Follow static imports including
deferred ones transitively. Multiple owners, unproven paths, conftest or
boot consumers, parse failures, wildcard imports and recognized dynamic imports
(including those in function annotations) keep session scope. Pre-collection
reads remain shared. The extra graph requires another
parse of tracked Python sources. Arbitrary plugin behavior, runtime aliases
and shared mutable state cannot be proved from static imports. Keep the
experiment off pending recovery of the original pairs and fresh full runs
of each base and change in both modes. Compare failures by node and phase
and retain full execution even when the predicted selection is small.
