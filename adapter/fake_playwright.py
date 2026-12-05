"""A stand-in for `playwright test` that writes the embedded reporter's receipt.

Test support only. Each `test('<title>'` line of a tracked `*.spec.ts` file becomes
one case per project. FAKE_FAIL lists `<spec>:<title>` pairs that fail.
`--project=<name>` narrows the projects, like Playwright. The receipt names
`playwright.config.ts` when it exists, and FAKE_GLOBAL_SETUP and FAKE_SETUP_PROJECTS
(comma-separated) stand in for what Playwright reports about setup code.
"""

import json
import os
import pathlib
import sys

PROJECTS = ["ui", "api"]


def main(argv):
    projects = [a.split("=", 1)[1] for a in argv if a.startswith("--project=")] or PROJECTS
    fail = set(filter(None, os.environ.get("FAKE_FAIL", "").split(",")))
    cases = []
    for spec in sorted(pathlib.Path("tests").rglob("*.spec.ts")):
        group = spec.as_posix()
        titles = [line.split("'")[1] for line in spec.read_text().splitlines() if line.startswith("test('")]
        for project in projects:
            for title in titles:
                failed = f"{group}:{title}" in fail
                cases.append(
                    {
                        "id": f"{project}|{group}|{title}",
                        "project": project,
                        "group": group,
                        "titlePath": [title],
                        "line": 1,
                        "expected": "passed",
                        "attempts": ["failed"] if failed else ["passed"],
                        "outcome": "unexpected" if failed else "expected",
                    }
                )
    failed = any(c["outcome"] == "unexpected" for c in cases)
    results = os.environ.get("DIFFPROWL_RESULTS_DIR")
    if results:
        receipt = {
            "version": "1.64.1",
            "status": "failed" if failed else "passed",
            "globalError": False,
            "maxFailures": 0,
            "configFile": "playwright.config.ts" if pathlib.Path("playwright.config.ts").exists() else None,
            "globalSetup": list(filter(None, os.environ.get("FAKE_GLOBAL_SETUP", "").split(","))),
            "setupProjects": list(filter(None, os.environ.get("FAKE_SETUP_PROJECTS", "").split(","))),
            "cases": cases,
        }
        pathlib.Path(results, "playwright.json").write_text(json.dumps(receipt))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
