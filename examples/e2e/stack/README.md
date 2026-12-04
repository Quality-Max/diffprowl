# Synthetic Compose-stack suite

A small Playwright Test suite shaped like a larger application suite that runs
against containers started outside the repository. Nothing here starts a container:
`tests/stack.ts` reads a JSON file named by `FIXTURE_STACK`, which stands in for
the running images and their digests. The same file is passed to DiffProwl with
`--external-inputs`.

- Four projects in one invocation: two Chromium projects and two API-only projects.
- Helpers shared across apps, a helper-to-helper chain, a cycle, a re-export, a type
  import, a JSON import, an index import and a literal `require`.
- A serial block whose later tests do not run after a failure, `test.fail()` pins,
  a flaky test, a volatile `@clock` test, a date computed at collection time in a
  title, and a calendar skip decided at collection time.
- A smoke tier selected by `FIXTURE_TIER=smoke` and `FIXTURE_SMOKE_SPECS`.
- Documentation and reporting scripts that no test reads, except one formatter that
  a spec imports.

`adapter/test_playwright_live.py` runs the observation sequence against it.
