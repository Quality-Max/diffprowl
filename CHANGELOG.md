# Changelog

All notable changes to DiffProwl. Versions follow the tags whose binaries
consumers pin; see `build.json` in each release for the producing workflow run.

## [Unreleased]

## [0.4.2]

- Fixed the E2E observer's expansion reason for narrowed runs without a
  baseline ([#32](https://github.com/Quality-Max/diffprowl/issues/32)).
  The report keeps `no_baseline` and lists unmatched consumer patterns
  separately. Test selection and baseline eligibility are unchanged.

## [0.4.1]

- Added an offline [paired pytest cost calculator](docs/paired-costs.md).
  Run `python3 adapter/paired_costs.py PRIVATE_LEDGER.json` from the source
  checkout with Python 3.11+. It separates measured experiment costs from
  modeled CPU and elapsed time, preserves decimal precision at break-even,
  and reports unknown results when comparisons are incomplete.

## [0.4.0]

- Added [offline CI reports](docs/ci-report.md) in JSON and Markdown. Run
  `diffprowl report DIRECTORY` to summarize observations and look up missed
  cases by hash. Directories with a `.json` suffix are ignored.
- Fixed missed pytest dependencies when multiple tests reuse a cached module
  that reads a resource during collection. Startup reads stay session-wide by
  default. The [opt-in experiment](docs/startup-reads.md) keeps them shared for
  wildcard imports and recognized dynamic imports, including in annotations.
  Rebuild pytest baselines before comparing modes. Full test execution continues.
- Added an offline [CI observation importer](docs/ci-observation.md) for pytest
  and Playwright. It separates missing comparisons from zero omissions and
  checks observed failures against the original plan before expansion.
- Added an offline Playwright comparison helper and [pilot results](docs/playwright-pilot.md)
  from three repeated pairs and a separate failing control.

## [0.3.0]

- First stable release under the DiffProwl name. It includes the Playwright
  shadow observation, narrowed-run planning, and evidence expiry described
  in the release candidate section below.
- Corrected `build.json` to report that the release workflow does not generate
  signed artifact attestations.

## [0.3.0-rc.1]

First release with `diffprowl-*` asset names (`diffprowl-linux-x86_64`,
`diffprowl-darwin-arm64`, `SHA256SUMS`, `build.json`). v0.2.0-rc.2 predates `observe`
and shipped `panthera-*` assets.

- Renamed Panthera to DiffProwl. New builds use the `diffprowl` binary and asset names.
  The pytest plugins accept both `--diffprowl-*` and legacy `--panthera-*` options.
- Licensed the project source code under Apache-2.0.
- `observe` always runs the command after `--` exactly once and returns its status.
  Pre-run problems are recorded in `report.json`. Without `python3` the binary runs
  the command itself. Exit 2 now means only a missing command.
- The Playwright reporter cannot throw into the runner and no longer suppresses
  Playwright's default terminal output when every configured reporter is silent.
- A failed `describe.serial` block no longer invalidates the observation. Complete red
  runs report omitted failures and keep a baseline whose failed receipts are never reused.
- Distinct reasons for a baseline commit missing from a shallow clone and for
  unverifiable ancestry. Documented a treeless fetch that is enough for ancestry.
- `--identities PATH` writes a private side file naming each case hash.
- Report and E2E baseline schema 2. Schema 1 baselines give `baseline_schema_unsupported`.
- Typed external inputs: `observe --external-inputs NAMES.json` with consumers declared
  per name in a schema 2 scope. Planner request schema 3 adds the `external:` key kind
  and the `removed_external_input` reason; schemas 1 and 2 are unchanged.
- Schema 2 scopes accept glob consumer patterns resolved against the observed inventory
  and reject unknown keys. E2E baseline schema 3.
- Per-spec static import closures for Playwright JS/TS specs (`closure:<spec>` inputs).
  Unresolvable imports make a spec unobserved and always selected; configuration, global
  setup and setup-project closures stay shared. Planning now uses the observed spec list.
  Reports add `selected_by_reason` and `unresolved_imports`. E2E baseline schema 4.
- An explicit `inert` glob list in schema 2 scopes removes reviewed files from the shared
  fingerprint. No defaults; a closure reaching a listed file wins and is reported in
  `inert_overridden`. E2E baseline schema 5.
- Selection-only `playwright test` options (`--project`, `--grep`, `--only-changed`,
  `--test-list`, `--shard`, file filters) leave the fingerprint, so a full baseline plans
  narrowed runs. Unknown options fail closed. Declared `environment` variables are
  `behaviour` (fingerprinted, never written) or `selection` (narrowing). Inventory changes
  are classified per case (`new_case`, explained removals), and `shared_changes` names
  what changed in the shared fingerprint. E2E baseline schema 6.
- `volatile` cases (by tag or spec glob) are always selected, and `max_evidence_age_hours`
  expires old evidence (`evidence_expired`). The observation time is recorded in the
  baseline and passed to the planner (`--observation-time`, planner schema 3 fields
  `observed_at` and `max_evidence_age`). The reporter exports tags. E2E baseline schema 7.
- Synthetic Compose-stack Playwright fixture (`examples/e2e/stack`) and a live test that
  runs the observation sequence against one full baseline.

## [0.2.0-rc.2]

First release built and uploaded by the release workflow rather than by hand.

### Added
- CI on every pull request and on `main`: `cargo fmt`, `clippy -D warnings`,
  `cargo test`, ruff and the adapter test suite.
- Tag-triggered release workflow: static x86_64 musl and macOS arm64 builds,
  `SHA256SUMS`, and a schema 2 `build.json` naming the workflow run and toolchain.
- Opt-in per-file input dependencies, static import closure and file-open
  observation in the standalone adapter; experimental fixture-consumer tracking
  (PR #4).
- Reproducible qualification campaigns with seeded strata and cost accounting,
  and a frozen historical replay pilot (PR #4).
- How-it-works page and approval-gated Pages publication (PR #3).

### Fixed
- Cached-fixture dependencies are attributed to every consumer, not only the
  first test that ran the fixture (PR #4).
- Suite-local `pytest_generate_tests` changes, primed dynamic fixtures, Git
  executable modes and incomplete base collections in historical replay (PR #4).

### Unchanged
- The planner request schema (`shadow-plan`, schema 1) and its conservative
  expansion rules. No test skipping is enabled.

## [0.2.0-rc.1] - 2026-11-20

Private observation candidate, built manually. Deterministic fault
qualification campaigns (PR #2) and batched shadow plans with
security-inclusive selection (PR #1).
