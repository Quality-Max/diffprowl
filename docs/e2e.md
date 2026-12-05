# Observe a browser or mobile test suite

Build the binary with `cargo build --release --locked`. From the **application's
Git root**, call it with a fresh output directory and the full command that CI
already runs. Use a separate observation for each browser shard, device lane or
application. DiffProwl runs all scoped tests on every invocation.

## Playwright Test

Append the embedded reporter in the existing JS/TS Playwright configuration. Keep
the project's current reporters. The observer sets the reporter path for the child
process. The reporter records one case per project and repeat, including its retry
outcomes. Runner errors, interruptions, a stop at `--max-failures` and tests that
never started invalidate the comparison. The reporter prints nothing, never throws
into the runner and does not count as a terminal reporter, so Playwright picks the
same default output with or without it. A branch whose configuration lacks the line
below still runs normally; its report is incomplete and names the missing reporter.

```js
reporter: [
  ['list'],
  ...(process.env.DIFFPROWL_PLAYWRIGHT_REPORTER
    ? [[process.env.DIFFPROWL_PLAYWRIGHT_REPORTER]]
    : []),
],
```

For the [example browser suite](../examples/e2e/playwright.config.cjs), copy
`examples/e2e/` into a fresh Git project as its root, install
`@playwright/test@1.65.1` there, install its browsers with
`npx playwright install`, and commit the fixture and lockfile. The example exercises
Chromium, Firefox and WebKit. Set `ENGINE` to the absolute path of the built binary.
Use a private artifact directory outside the application checkout.

```sh
"$ENGINE" observe playwright --scope playwright.json --runtime-id "$BROWSER_IMAGE_DIGEST" \
  --output ../browser-base -- npx --no-install playwright test --config=playwright.config.cjs

"$ENGINE" observe playwright --scope playwright.json --runtime-id "$BROWSER_IMAGE_DIGEST" \
  --baseline ../browser-base/baseline.json --output ../browser-head \
  -- npx --no-install playwright test --config=playwright.config.cjs
```

## Appium with JUnit XML

Run the existing Appium client and test framework. Have its reporter write XML
under `DIFFPROWL_RESULTS_DIR`, a fresh private directory supplied for that run.
List **every** expected XML path in the scope. Each worker needs its own stable
filename. A missing file, extra XML, empty file, duplicate identity or inconsistent
suite total makes the observation incomplete. Keep existing CI report destinations
by using an additional reporter or copying the fresh XML into the observation
directory before your runner command exits. Preserve the original test exit status.

For pytest and Appium-Python-Client, the shell expands the directory **inside**
the observed process. This example uses the [mobile scope](../examples/e2e/appium.json)
and its native Settings smoke test. Start a local Appium server on port 4789, supply
a dedicated booted test simulator/emulator in `DIFFPROWL_SIMULATOR`, and set
`DIFFPROWL_PLATFORM` to `ios` or `android`. Install the corresponding XCUITest or
UiAutomator2 driver. Use your own endpoint and normal test command for other suites.

Install `pytest` and `Appium-Python-Client` in the Python environment used below.
For iOS, XCUITest needs a working WebDriverAgent. If you already built its runner
for the simulator, the Appium server can use it with the default capabilities
`appium:usePreinstalledWDA=true` and `appium:prebuiltWDAPath` pointing to the
runner's `.app` directory.

```sh
"$ENGINE" observe appium --scope appium.json --runtime-id "$DEVICE_IMAGE_AND_APP_DIGEST" \
  --output ../mobile-base -- sh -c \
  'exec python -m pytest settings_appium.py --junitxml="$DIFFPROWL_RESULTS_DIR/results.xml"'
```

For WebdriverIO, configure the installed `@wdio/junit-reporter` alongside the
existing reporters. The following configuration uses the worker ID in the filename.
A job with workers `0-0` and `0-1` would declare
`"junit_reports": ["results-0-0.xml", "results-0-1.xml"]`. For concurrent devices
that assign unstable worker IDs, give each lane its own observation.

```js
['junit', {
  outputDir: process.env.DIFFPROWL_RESULTS_DIR,
  outputFileFormat: ({ cid }) => `results-${cid}.xml`,
}]
```

```sh
"$ENGINE" observe appium --scope mobile-scope.json --runtime-id "$DEVICE_IMAGE_AND_APP_DIGEST" \
  --output ../mobile-head --baseline ../mobile-base/baseline.json \
  -- npx --no-install wdio run ./wdio.conf.js
```

Java, .NET and other Appium clients can use the same interface when their runner
emits compatible JUnit XML. The observer reads testcase names, classnames (or the
containing suite name), failures, errors, skips and retry markers. It supports
nested suites and XML namespaces. Configure the producer to report retries and
session/setup failures and propagate its normal exit code. Frameworks that hide
failed attempts cannot establish first-attempt success from XML alone.

The default exit codes are 0 for success and 1 for test failure. If your runner
uses other specific codes for completed runs with failing assertions, declare
them in the Appium scope, for example `"failure_exit_codes": [1, 3]`. A failing
comparison also requires a matching baseline inventory and reported failures.
JUnit errors, including session setup errors, make the comparison incomplete.

## What can select fewer tests?

The scope maps a **tracked input owned by specific tests** to its complete list
of consumer groups. A Playwright group is the spec path relative to the application's
Git root. A JUnit group is the reported classname, falling back to the suite name.
Read those names from the runner's existing JUnit artifact when setting up a scope.
For example, a page used by two specs must list both spec paths. Keep shared
fixtures, page objects with unknown consumers, runner configuration and lockfiles
outside the map. DiffProwl fingerprints all other tracked entries together.
Unmapped cases and skipped or retried cases stay in the plan. Input ownership is
declared by the application. Browser traffic and mobile UI actions do not prove
which other tests consume a backend service.

### Import closures of Playwright specs

For Playwright, each spec's cases depend on the static import closure of the spec:
every tracked file it can load through `import … from`, `export … from`,
`import type`, side-effect imports, and `require()`, `require.resolve()` or `import()`
with a literal argument, including JSON modules, index files, extension resolution,
helper-to-helper chains and cycles. An edit to a helper selects every spec whose
closure contains it, so a helper imported by most specs selects most of the suite.
Granularity is the spec file; individual exports are not tracked.

A spec whose closure cannot be resolved statically is unobserved: its cases are
always selected, with reason `unresolved_import`, and the report lists it in
`unresolved_imports`. That covers escaped or computed specifiers, indirect loads,
ambiguous syntax, path aliases, a missing package, a workspace package linked
into the repository, and imports that may load an ignored or untracked file or
leave the repository. Installed packages are not followed. The lockfile and
`node_modules` remain shared inputs.

The configuration file (from `--config`, or Playwright's default names) and every
relative string literal in it that resolves to a tracked module, such as
`globalSetup` and `globalTeardown`, form the setup closure. It stays shared, as do
the closures of setup and teardown projects, even if the scope declares consumers
for those files. Unresolved imports in these projects expand the plan with
`unresolved_setup_import` and prevent the run from supplying a baseline. When the
runner reports setup code the configuration closure did not find, the plan expands
with `unrecognized_global_setup`. A tracked file that no closure reaches stays shared.

**Files read at runtime are invisible to closures.** Test data loaded with
`fs.readFileSync`, a directory listing, or a file a helper locates by computed path
is not an import. Declare such a file in `inputs` with its consumers, or leave it
shared. Never list it as inert. Deleting a spec while keeping a helper only it
imported makes that helper shared, which expands the next plan.

Closures depend on the observed list of spec files, which a selective runner would
take from `playwright test --list`. The observer therefore plans after the run from
the tree verified before it, and never from the observed outcomes.
`planning_seconds` measures that work. `selected_by_reason` counts the selected
cases per reason.

### Inert files

Documentation, CI summaries and other files that no test reads still change in most
commits. List them as `inert` globs in a schema 2 scope, for example
`"inert": ["README.md", "docs/**", "scripts/report/**"]`. A schema 1 scope that
includes `inert` is rejected. Listed files leave the shared fingerprint, so a
commit that touches only them plans just the cases that are never reused. The list
is part of the scope fingerprint: review it like code. There are no defaults.
Workflow files, lockfiles, `docker/` or Compose files and runner
configuration stay shared unless the application lists them. A listed file that a
spec closure or the setup closure reaches is not inert: the closure wins, and the
report names the file in `inert_overridden`.

### Narrowed invocations, environment and inventory drift

A full baseline can plan a narrowed run of the same configuration. The observer
splits a `playwright test` command into selection-only options (`--project`,
`--grep`/`-g`, `--grep-invert`, `--only-changed`, `--last-failed`, `--test-list`,
`--test-list-invert`, `--shard` and positional file filters) and everything else.
Only the rest of the command is fingerprinted. Options that can change behaviour,
such as `--config`, `--workers`, `--retries` or `--reporter`, stay in the
fingerprint. The observer recognizes the Playwright executable, the supported
`npx playwright` and `npm exec -- playwright` forms, and `node` with the installed
Playwright CLI script. It keeps the whole command in the fingerprint when it
encounters an unknown option or a wrapper script. A narrowed run lists
`narrowed: ["argv"]`, ignores
baseline cases it did not collect, and never writes a baseline.

Declare environment variables that matter in the scope:

```json
"environment": {"E2E_TIER": "selection", "E2E_SMOKE_SPECS": "selection", "FEATURE_FLAGS": "behaviour"}
```

A `behaviour` variable's value is part of the shared fingerprint, so changing it
expands with `shared_changes.components: ["environment"]`. A non-empty `selection`
variable marks the run as narrowed (`narrowed: ["environment"]`); leave it unset in
full runs. Values are never written to any artifact, and the environment has no
fingerprint of its own: a report names it only as the component left over when
everything else matches. Undeclared variables are not observed at all, so do not
leave a variable that changes behaviour undeclared.

Inventory changes are classified per case. A case missing from the baseline is
selected with reason `new_case`. In a full run, a baseline case that is no longer
collected is explained when its spec file is gone or changed, or when a new case
appeared for the same project and spec, as when a title carries a date computed at
collection time. Any other missing case expands with `collection_changed`
and prevents the run from writing a replacement baseline.
`new_cases` counts new cases. When the shared fingerprint changes,
`shared_changes` names the components that differ (`command`, `scope`, `runtime`,
`platform`, `engine`, `files`, `external`, or `environment`) and up to 50 changed
shared file paths.

### Clock-dependent cases and evidence age

Some defects appear only on one weekday, around midnight in the product's zone, or
on a daylight-saving switch day. List the cases that depend on the clock or other
uncontrolled state as `volatile`, by Playwright tag or by spec glob:

```json
"volatile": {"tags": ["@clock"], "groups": ["tests/scheduling-*.spec.ts"]},
"max_evidence_age_hours": 36
```

Volatile cases are selected by every plan with reason `volatile`. The reporter
exports each case's tags. With `max_evidence_age_hours`, a baseline older than the
limit expands with `evidence_expired`. The observation time is recorded in
`baseline.json` and passed to the planner explicitly, so the same inputs always
give the same plan. Pass `--observation-time UNIX_SECONDS` to fix it, for example
to the CI run's start time. It accepts a non-negative integer that fits in 64
unsigned bits and defaults to the current time. A baseline observed after the
current observation also counts as expired.

### Inputs outside the repository

A system under test that runs from container images, or any other input outside
Git, can be supplied as typed external inputs instead of one opaque runtime string.
Pass a JSON object of names and versions or digests, and declare each name's
consumers in a schema 2 scope:

```json
{"image:app-a": "sha256:…", "image:app-b": "sha256:…", "image:mail-mock": "sha256:…"}
```

```json
{
  "schema": 2,
  "inputs": {},
  "external": {
    "image:app-a": ["tests/a-*.spec.ts", "tests/checkout.spec.ts"],
    "image:app-b": ["tests/b-*.spec.ts"],
    "image:mail-mock": ["**"]
  }
}
```

```sh
"$ENGINE" observe playwright --scope playwright.json --runtime-id "$BROWSER_IMAGE_DIGEST" \
  --external-inputs ../stack.json --baseline ../base/baseline.json --output ../head \
  -- npx --no-install playwright test
```

A changed value selects only the cases whose spec matches that name's consumers.
A supplied name that the scope does not declare gives `undeclared_external_input`,
and a declared name that is not supplied gives `missing_external_input`. Both expand
to the full suite, are folded into the shared fingerprint, and are listed by name
in `external_inputs` in the report. Values are hashed before they reach any artifact.
Names are not special-cased: a component can publish one digest per area with
names such as `api:billing`. The same mechanism covers those finer keys.

The observer reads the external input file again after the native command exits.
If the values changed or the file can no longer be read or validated, the
observation records `inputs_changed_during_run` and writes no baseline.

In a schema 2 scope, consumer lists in `inputs` and `external` hold glob patterns
over spec paths: `**` crosses directories, `*` and `?` do not. Patterns resolve
against the observed inventory, and `baseline.json` records the resolved
dependencies of each case. A pattern that matches no spec gives `unknown_consumer`,
is listed in `unmatched_consumers`, and no baseline is written. A schema 2 scope
rejects keys this observer does not know, so an older observer never half-applies
a newer scope. Schema 1 scopes keep exact group names and reject the `external` key.

Use an immutable, nonsecret runtime identity covering the runner and driver versions,
device/OS or browser build, app build, backend/fixture revision, and any external
settings that affect discovery or behavior. Supply a new identity when any of those
change. Omit it for full observation without baseline reuse. Use equivalent reset
state for devices and accounts. The observer cannot detect hidden changes on a
remote device or endpoint. Keep generated dependencies and evidence outside Git
or in ignored directories, and include relevant ignored inputs in the runtime identity.

## The native run always happens

Once a command follows `--`, DiffProwl runs it exactly once and exits with its
status. A signal maps to 128 plus the signal number. Exit 2 means only that no
command was supplied. Problems found before the run, such as an invalid scope, an
existing output directory, a working directory other than the Git root, or unknown
options, are recorded as `pre_run_problem` with `expand_reason: "observer_unavailable"`.
The binary launches and waits for the native command and provides its private
results directory even without `python3`. Preparation and collection each have
up to 60 seconds. If either fails, the binary keeps the native status and reports
that observation was unavailable. The native command has no observer time limit.
If the report cannot be placed, the problem goes to stderr. A command that cannot
be found exits 127, as in a POSIX shell.

## Red runs and serial blocks

After a failure inside `test.describe.serial`, Playwright skips the rest of the
block without starting it, including in the retry of the block. These cases are
counted in `not_run`. They are never a pass and are never reused, but they do not
invalidate the observation when a failure in the same file and project explains
them. A complete red run reports `failures` and `omitted_failures`. From a clean
checkout it also writes `baseline.json`, where failed and not-run cases are
recorded as not passed and are selected by every later plan.

## Shallow checkouts

The observer checks that the baseline commit is an ancestor of the current commit.
A distinct reason names each way that check can fail:

| Reason | Meaning |
|---|---|
| `unreadable_baseline` | The baseline file is missing or is not JSON. |
| `baseline_schema_unsupported` | An older collector wrote it. Run a full observation. |
| `baseline_commit_unavailable` | This clone does not contain the baseline commit, for example with `fetch-depth: 1`. |
| `baseline_ancestry_unverifiable` | The commit is present, but the shallow history ends before reaching it. |
| `incompatible_baseline` | A different runner, or a commit that is not an ancestor. |

Ancestry needs commit objects only. After a shallow checkout, fetch the history
without trees or file contents:

```sh
git fetch --filter=tree:0 --unshallow origin
```

This was verified with Git 2.52 against a `file://` remote that allows filters.
After the fetch, `git merge-base --is-ancestor` succeeds with the remote URL
removed and `GIT_NO_LAZY_FETCH=1` set, and trees of older commits stay absent.
The fetch turns the clone into a partial clone. Later commands that need an old tree
fetch it on demand, which needs credentials for a private repository. The observer
needs only the current tree. The remote must support partial clone, as GitHub does.
`--deepen=N` also works when the baseline is at most N commits behind, but the
clone stays shallow.

## Naming omitted failures

`report.json` identifies cases only by hash. To triage a failure, pass
`--identities PATH`. The observer then creates a new file there with mode 0600
that maps each hash to its project, spec file, title path and line, or for JUnit
to its classname, name and XML file. It never replaces an existing path, and the
report does not mention the file. Test titles may contain data the application
considers sensitive, so keep this file out of shared artifacts.

## Evidence and exit status

Each run writes `report.json` with the source and baseline commits, full runner
exit status, observed count, selected case hashes and group counts, expansion reason,
failures and omitted failures. Case hashes allow matching identities across runs.
The `planned_before_run` field records the original bounded selection, or `null`
when the plan already called for the full suite. Omitted failures are measured
against that original decision, including when the observed inventory expands.
Runner output, screenshots, session capabilities and raw XML stay out of the
DiffProwl report. Store the artifacts in private application-controlled storage.

A complete run in a clean committed checkout can also produce `baseline.json`,
whether or not its tests passed. Reuse it only within the same trusted application
and lane.
The observer checks Git ancestry, the engine, command, scope, tracked inputs,
runtime identity and observed inventory. Dirty inputs or a changed inventory
expand the plan. An incomplete report has `complete: false` and
`omitted_failures: null`. Check these fields independently of the native exit
status. The normal CI gate still receives the runner's status. Selection counts
measure cases. The timing fields record planning and full-suite execution separately.
This is report schema 2 and baseline schema 7. An older baseline is not
reinterpreted; it gives `baseline_schema_unsupported`. Plans use planner schema 3.

## Running the example sequence

`adapter/test_playwright_live.py` runs [a synthetic Compose-stack suite](../examples/e2e/stack/)
with four projects through a fixed sequence planned from one full baseline: no
change, a docs-only commit, a spec edit, a helper edit compared with Playwright's
own `--only-changed`, a changed and an undeclared component digest, a two-project run
and a smoke tier, a failing serial block, expired evidence, and calendar drift.
Set `DIFFPROWL_PLAYWRIGHT_MODULES` to a `node_modules` with `@playwright/test` and
Chromium installed.

[Playwright reporter API](https://playwright.dev/docs/api/class-reporter) ·
[WebdriverIO JUnit reporter](https://webdriver.io/docs/junit-reporter/) ·
[Appium client and driver concepts](https://appium.io/docs/en/latest/intro/)
