# DiffProwl roadmap

Status: implementation roadmap, 2026-11-20. Current changes are local and unreleased. Gates describe evidence needed to
advance; they are not claims that later phases have shipped.

## Purpose and boundaries

Reduce total test compute and CI cost without hiding regressions. DiffProwl is an
LLM-free selection and evidence engine. It decides which existing checks need
fresh execution and explains why. Test quality, runners and production behavior
remain separate responsibilities. Zero selection tokens does not prove lower
coding-agent token use or lower CI billing.

The Rust core owns deterministic planning, evidence validation and bounded artifact
handling. Language adapters own dependency collection and execution contracts.
A small Rust planner is a valid design; a rewrite or multi-language parser is not
an acceptance criterion. Parsing alone cannot establish runtime dependencies.

Keep DiffProwl and 9lives separate: DiffProwl selects; 9lives executes browser checks
and returns receipts. The simulation is an explicitly labeled experimental model.
Move it behind an examples/crate boundary when packaging requires that separation;
do not present its passing invariants as application or production verification.

## Current evidence

- Selected/full agreement has been observed on bounded QualityMax experiments,
  including a security-inclusive 20,117-case run. These are historical samples.
- A cached session fixture exposed a real collector omission. The new collector
  shares setup, teardown, import-time and background-thread observations across
  tests. The regression is covered with real pytest execution.
- Git-based discovery, opt-in file inputs, stratified campaigns and a conservative
  cost projection are implemented locally. Qualification always runs full oracles.
- QualityMax observation keeps full pytest authoritative. Auto-discovery widens
  indexing; ambiguous symbols remain shared whole-file inputs.
- No production skipping, general safety proof, CI billing reduction, external
  fault coverage or implemented 9lives adapter is claimed.

## Delivery sequence and evidence gates

| Stage | Deliverable | Required evidence before advancing |
|---|---|---|
| 1. Collector correctness | Cached fixture fix; automatic source discovery; per-file input evidence | Real regressions for session/module fixtures, test helpers, imports, resources and changed tests; no omitted failing cases; explicit unsupported-input behavior |
| 2. Representative qualification | Seeded, stratified campaigns and actual-change replay | Versioned source/seed/scope; complete trials; survivors distinguished from selection misses; repeated independent selected/full comparisons |
| 3. Cost and reliability | Cost ledger and observation across ordinary PRs | Net CPU and runner-wall savings after profiling, startup, transfer, fallbacks and full-run audits; fallback reasons and p50/p95 costs; no omitted observed failures |
| 4. Controlled selective execution | Opt-in selection for a bounded runner/scope | Stages 1–3 accepted; rollback drill; periodic full audits; missing/stale/unsupported evidence forces full; required checks preserved |
| 5. Broader execution | Additional language and 9lives adapters | Each adapter independently qualified against its own full-run oracle and cost gate |
| 6. Production contracts | Sanitized incidents and fault scenarios mapped to checks | Real integration environments and independent assertions; provenance, privacy and operational safeguards verified |

### 1. Complete the Python dependency model

The current file mode fingerprints test/helper files individually and tracks
explicit resources through Python file-open audit events. Resources with no observed
opens remain shared. Mixed observed and unobserved readers are not qualified; use
default shared mode for those scopes. Static import closure
connects test modules reused as helpers. Imported helpers may still be shared
across the suite. Test collection structure, conftest, target module structure,
configuration, runtime/package drift and input inventory changes remain broad
invalidations. This deliberately sacrifices precision at uncertain boundaries.

An opt-in fixture consumer graph and bounded historical replay are now implemented.
The graph covers cached/nested/dynamic consumers in regression fixtures, with
teardown still shared. Historical replay charges an exact-base profile per PR.
Neither feature is enabled in the CI observer.

Next work: qualify fixture consumers on real application suites; import aliases/re-exports and
namespace packages; cached property and module initialization behavior; plugin
loading; subprocesses; filesystem existence/glob/directory reads; generated files;
FFI/native access; environment dependencies represented without secret values.
Unsupported paths must be shared or unavailable, never silently marked complete.
Historical calls alone do not establish arbitrary cross-test isolation.

Acceptance: add a reproducible counterexample before narrowing a fallback. Test
both execution orders, parametrization, skips, setup/teardown errors and process
boundaries. A new collector version invalidates old evidence.

### 2. Expand qualification without an uncontrolled compute bill

Start with the seven curated change classes in `examples/input_demo`, then the
application's real scoped tests. Repetition checks variability; it does not turn
seven designed cases into hundreds of independent faults.

Build a deterministic candidate inventory from tracked functions and observed
consumers. Stratify by fixture lifetime, import-time effects, helper/resource
consumers, fan-out, dynamic behavior, uncovered code and high-risk application
contracts. Sample with a recorded seed; preserve the chosen manifest. Include
actual PR changes and equivalent rewrites to measure needless expansion.

Scale in bounded batches (for example 25, then 100, then several hundred independent
mutants), stopping a batch on omissions or evidence corruption. Set a CPU budget
before execution. Reuse one valid profile within a campaign; never reuse a full
oracle across different mutated inputs. Classify each trial as detected, survivor,
selection omission, extra selected failure, invalid mutation, incomplete or timeout.
Do not remove survivors from the denominator without explanation.

Acceptance: all supported strata represented, no unexplained selection omission,
all exclusions disclosed, repeatability checked. A finite campaign is evidence,
not proof that all future edits are safe.

### 3. Establish economic value on real CI

Collect a representative PR window before choosing a production policy. Include
source edits, tests, helpers, fixtures, docs, configuration, dependency updates,
large refactors and cold baselines. Record runner type, concurrency, commit,
collector/binary hashes and exact scope. Preserve failing PRs in the distribution.

Measure ordinary unprofiled full runs, selected execution, profile costs,
snapshot/plan/copy/transport overhead, startup/import cost, artifact size, fallback
frequency and cause, and periodic full-run frequency. Report CPU and critical-path
wall time separately; parallel step savings do not necessarily shorten a pipeline.
Add billed runner minutes only from actual provider receipts.

The current campaign projection charges a profile once over its measured change
sequence and substitutes a measured full run at the configured interval. It includes
fallbacks and selection preparation. It holds the baseline fixed, models no refresh,
and does not measure billing, queue time, network transfer or real PR frequency.
Use a negative result as a reason to keep observation-only behavior.

Acceptance: repeated net savings on representative CI changes after all overhead;
profile refresh and audit cadence included; no safety failures; observed benefit
large enough to justify the maintenance cost. Set numeric thresholds from that
baseline rather than selecting a flattering benchmark target.

### 4. Enable selective CI only through an explicit rollout

Skipping stays off. The following gates govern a future pilot
([#8](https://github.com/Quality-Max/diffprowl/issues/8)). Accepting these
criteria does not authorize a rollout. A separate implementation review must
record the evidence, the owner and the decision for each gate. A missing or
inconclusive result blocks approval.

#### Pilot entry gates

1. **Freeze one lane.** Complete stages 1–3 for one reviewed suite, runner,
   trusted baseline source and allowlisted change class. Record the path rules
   (including both sides of renames), tool versions, environment, compatible
   inventory, maximum baseline age and numeric savings targets before collecting
   evidence. A mixed or unclassified diff runs in full. Start a new window if
   the selection policy or compatibility rules change.
2. **Observe 30 distinct qualifying PRs within 60 days.** Count one revision per
   PR using the [study protocol](ci-study-protocol.md#count-prs-once). Apply the
   window to the proposed class. The first 10 are a checkpoint. Keep the
   first baseline-backed attempt even when incomplete. Require an independent
   complete full control for every cohort revision before approval. Never
   replace a missing result with a more favorable PR.
   Report exclusions, expansions, narrower plans, failing runs and failing cases.
   Compare the original plan before any post-run expansion.
   Require zero omitted observed failures across **all** attempts, including
   retries and superseded revisions with comparable evidence. Investigate every
   suspected miss. A confirmed miss requires a fix and a fresh window.
3. **Exercise actual subsets.** Compare selected and full outcomes on identical
   revisions using [three isolated pairs](ci-study-protocol.md#run-paired-controls)
   per revision. Require zero omitted failures and zero unresolved outcome
   differences. A full failure missing from the subset counts as a miss even
   when the plan selected that test. If no bounded plan encounters a real
   failure, stay in observation and run a known-failure replay separately.
   Seeded faults never count toward the 30 PRs. Keep the full run authoritative
   during qualification.
4. **Show positive net savings.** For both CPU and runner wall time, subtract
   modeled execution, preparation, independent audits and allocated profile
   costs from the ordinary full-run cost. Charge retrieval, observer overhead,
   publication, refresh and transfer once each. Charge full execution on fallback
   plus work already done. Include cold starts in the rollout budget. Require
   strictly positive totals meeting both predeclared targets over the pilot
   cohort. Report measured and modeled values separately. The six sampled
   revisions in the [paired study](paired-costs.md#reading-the-result) can
   justify further measurement only. Collect the missing pairs and costs before
   claiming cohort savings. Preapprove extra measurement capacity before
   extending the study. Stop at the agreed budget. Test counts alone cannot
   pass this gate.
5. **Rehearse rollback.** Inject a missed failure and a planner outage. Verify
   the alert reaches the owner, the affected revision runs in full, and the next
   eligible job runs in full with DiffProwl unavailable. Record both drills.

#### Runtime rules for an approved pilot

- Always run the full suite on every default-branch push and before every
  release. Preserve required checks and security, release and integration jobs.
  Only trusted, complete, green full runs may publish a baseline.
- Check the operator-controlled opt-in and the **full-ci** override before
  invoking the planner. Run full if the opt-in is off, the setting is missing
  or unreadable, or an operator requests **full-ci**.
  Any expansion reason, incompatible, stale or unverifiable evidence, planner
  error or inability to apply the exact plan forces full execution.
- Force full execution if any suite test failed in the last five completed
  full runs, including failures that passed on retry. Missing history also
  forces full execution. A failing selected run triggers a full diagnostic
  run and retains its failure status.
- Audit every fifth bounded plan with an additional independent full run on
  the same revision. Count across PRs in lane order and persist the counter.
  A fallback never counts as an audit. If the counter is unavailable, run full.
- On a suspected omission, incomplete audit or outcome disagreement, block
  selection automatically, alert the owner and require a complete full result
  for that revision. Keep exact case IDs private. Operators must be able to
  disable the pilot by configuration alone, without editing CI YAML or calling
  DiffProwl. Resume only after investigation and explicit review of the gates.

#### Additional E2E requirements

Before an E2E suite skips anything:

- Playwright 1.64 accepts `--test-list`, so a plan can be applied through the
  runner's own mechanism rather than a generated grep. The list must come from the
  same collected inventory the plan was made for (`playwright test --list`).
- Observation alone cannot show that a subset passes on a shared stack. Cases that
  share one database and queue can pass in the full order and fail alone, or the
  reverse. An E2E lane first needs repeated selected-then-full comparisons, each on
  freshly reset stack state, with the selected run's own outcomes compared with the
  full run's.

Storage work: byte-bounded request batching, scalable baseline artifacts, retention,
checksums and provenance. Do not widen baseline trust across forks or applications.
Concurrent writers need atomic publication and compatible source revisions.

### 5. Additional languages and 9lives

Playwright Test and Appium JUnit jobs have a [full-run observer](e2e.md).
Choose additional adapters such as Go or Rust from measured CI spend. Define a common receipt with
runner/version, source/input identity, environment compatibility, phase results,
dependencies, uncertainty/fallback reason and timing.

For 9lives, begin with observation: accept the exact collected test inventory and
receipts, emit a recommendation, and compare with a full browser run. Browser
state, authentication setup, network contracts, routes, fixtures and artifacts
must participate in invalidation. Do not infer browser coverage from Python ASTs.

Use Rust for efficient graph storage/querying or multi-language parsing only when
profiling or adapter demand justifies it. Keep language-specific semantics in
explicit adapters. Deterministic inverted indexes and content hashes come before
embedding/RAG services; no LLM is needed for planning or safety decisions.

### 6. Bring production reality into explicit contracts

Production is a source of sanitized scenarios and compatibility signals, not an
unrestricted test environment. Map incidents to affected contracts and executable
checks with independent assertions.

| Real-world condition | Required test mechanism |
|---|---|
| Threat actors and user misuse | Authorization/tenant-boundary contracts, malformed inputs, abuse limits, dedicated security suites |
| Network latency, loss and retries | Controlled transport faults, bounded deadlines, idempotency and cancellation assertions |
| Incomplete/delayed payments | Provider sandbox/events, duplicate and out-of-order webhook sequences, ledger invariants |
| Dependency/API/model version changes | Versioned schemas, dependency/config fingerprints, recorded contract fixtures, compatibility tests |
| Model behavioral drift | Versioned evaluation datasets and deterministic scoring where possible; external model execution costs tracked separately |
| Worker crashes and eventual consistency | Process-level failure injection and durable state assertions against isolated services |

Scenario simulation can explore event ordering, but claims about QualityMax require
its real code and integration boundaries. Never import production secrets or raw
customer payloads into evidence. Any live fault injection needs its own authorized
scope and operational controls.

## Backlog priorities

P0: maintain the cached-fixture regression; qualify input attribution; keep full CI.
P1: complete historical replay environments, real PR cost distribution, scalable baseline transport, fixture consumer qualification,
resource-existence/dynamic-import cases and repeated stratified campaigns.
P2: bounded selective rollout only after gates; first additional runner adapter.
P3: 9lives integration and contract-driven production scenario library.

Out of scope for this iteration: replacing pytest, regenerating tests, an AI planner,
a production digital twin, universal mutation safety, or automatic CI skipping.
