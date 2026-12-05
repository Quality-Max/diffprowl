"""Set DIFFPROWL_PLAYWRIGHT_MODULES to a node_modules with @playwright/test and installed Chromium."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get("DIFFPROWL_PLAYWRIGHT_MODULES"), "requires a local Playwright installation")
class PlaywrightBrowser(unittest.TestCase):
    def test_project_and_repeat_ids_survive_reuse_and_select_the_failing_spec(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "app"
            shutil.copytree(ROOT / "examples/e2e", root, ignore=shutil.ignore_patterns("__pycache__", "node_modules"))
            (root / "node_modules").symlink_to(Path(os.environ["DIFFPROWL_PLAYWRIGHT_MODULES"]).resolve())
            (root / "repeated.config.cjs").write_text(
                "module.exports = {\n"
                "  ...require('./playwright.config.cjs'),\n"
                "  repeatEach: 2,\n"
                "  projects: ['desktop', 'laptop'].map(name => ({ name, use: { browserName: 'chromium' } })),\n"
                "};\n"
            )

            def git(*args):
                subprocess.run(
                    [
                        "git",
                        "-c",
                        "user.name=test",
                        "-c",
                        "user.email=test@example.invalid",
                        "-c",
                        "core.hooksPath=/dev/null",
                        "-c",
                        "commit.gpgsign=false",
                        *args,
                    ],
                    cwd=root,
                    check=True,
                    stdout=subprocess.DEVNULL,
                )

            def run(name, baseline=False):
                output = Path(tmp) / name
                args = [
                    ROOT / "target/debug/diffprowl",
                    "observe",
                    "playwright",
                    "--output",
                    output,
                    "--scope",
                    "playwright.json",
                    "--runtime-id",
                    "local-bundled-chromium",
                ]
                if baseline:
                    args.extend(["--baseline", Path(tmp) / "base/baseline.json"])
                code = subprocess.run(
                    [
                        *args,
                        "--",
                        "node_modules/.bin/playwright",
                        "test",
                        f"--config={root.resolve() / 'repeated.config.cjs'}",
                        "--workers=1",
                    ],
                    cwd=root,
                    stdout=subprocess.DEVNULL,
                ).returncode
                return code, json.loads((output / "report.json").read_bytes())

            git("init", "-q")
            git("add", ".")
            git("commit", "-qm", "baseline")
            code, base = run("base")
            self.assertEqual((code, base["complete"], base["observed"]), (0, True, 8))
            self.assertEqual(len(set(base["selected"])), 8)
            code, same = run("unchanged", baseline=True)
            self.assertEqual((code, same["complete"], same["observed"]), (0, True, 8))
            self.assertEqual(same["baseline_commit"], base["commit"])
            self.assertIsNone(same["expand_reason"])
            self.assertEqual(same["planned_before_run"], [])
            self.assertEqual(same["selected"], [])
            rerun_evidence = json.loads((Path(tmp) / "unchanged/baseline.json").read_bytes())
            self.assertCountEqual(rerun_evidence["evidence"]["tests"], base["selected"])
            (root / "landing.html").write_text("<button>Cancel</button>\n")
            git("add", "landing.html")
            git("commit", "-qm", "break checkout")
            code, report = run("changed", baseline=True)
            self.assertEqual((code, report["complete"], report["observed"]), (1, True, 8))
            self.assertEqual(report["selected_by_group"], {"landing.spec.cjs": 4})
            self.assertEqual(report["failures"], report["selected"])
            self.assertEqual(report["omitted_failures"], [])


def git(root, *args):
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.invalid",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        cwd=root,
        check=True,
        stdout=subprocess.DEVNULL,
    )


SERIAL_SPEC = """import { test, expect } from '@playwright/test';
test.describe.serial('checkout', () => {
  test('opens', () => {});
  test('pays', () => { expect(process.env.BREAK_PAYMENT ? 'declined' : 'paid').toBe('paid'); });
  test('confirms', () => {});
  test('emails', () => {});
});
test('pinned', () => { test.fail(); expect(1).toBe(2); });
"""


@unittest.skipUnless(os.environ.get("DIFFPROWL_PLAYWRIGHT_MODULES"), "requires a local Playwright installation")
class PlaywrightRunShapes(unittest.TestCase):
    """Run shapes that must neither invalidate the observation nor change the native run."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.root = self.work / "app"
        (self.root / "tests").mkdir(parents=True)
        (self.root / "node_modules").symlink_to(Path(os.environ["DIFFPROWL_PLAYWRIGHT_MODULES"]).resolve())
        (self.root / ".gitignore").write_text("node_modules\ntest-results\nresults.json\n")
        (self.root / "tests/checkout.spec.ts").write_text(SERIAL_SPEC)
        (self.root / "scope.json").write_text(json.dumps({"schema": 1, "inputs": {}}))

    def config(self, reporters):
        (self.root / "playwright.config.ts").write_text(
            "import { defineConfig } from '@playwright/test';\n"
            f"export default defineConfig({{ testDir: './tests', retries: 1, workers: 2, reporter: {reporters} }});\n"
        )
        git(self.root, "init", "-q")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "fixture")

    def observe(self, name, **env):
        output = self.work / name
        result = subprocess.run(
            [ROOT / "target/debug/diffprowl", "observe", "playwright", "--scope", "scope.json", "--output", output]
            + ["--runtime-id", "local", "--", "node_modules/.bin/playwright", "test"],
            cwd=self.root,
            env={**os.environ, **env},
            capture_output=True,
            text=True,
        )
        return result, json.loads((output / "report.json").read_text())

    def native(self, **env):
        return subprocess.run(
            ["node_modules/.bin/playwright", "test"],
            cwd=self.root,
            env={**os.environ, **env},
            capture_output=True,
            text=True,
        )

    def test_a_failed_serial_block_gives_a_complete_red_observation(self):
        self.config(
            "[['list'], ...(process.env.DIFFPROWL_PLAYWRIGHT_REPORTER ? "
            "[[process.env.DIFFPROWL_PLAYWRIGHT_REPORTER]] : [])]"
        )
        result, report = self.observe("red", BREAK_PAYMENT="1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual((report["complete"], report["observed"], report["not_run"]), (True, 5, 2))
        self.assertEqual(len(report["failures"]), 1)
        self.assertEqual(report["omitted_failures"], [])
        self.assertTrue((self.work / "red/baseline.json").exists())

    def test_a_config_without_the_reporter_line_is_incomplete_with_the_native_status(self):
        self.config("[['list']]")
        for env, code in (({}, 0), ({"BREAK_PAYMENT": "1"}, 1)):
            with self.subTest(code=code):
                result, report = self.observe(f"plain-{code}", **env)
                self.assertEqual((result.returncode, report["exit_code"], report["complete"]), (code, code, False))
                self.assertIn("reporter", report["receipt_problem"])
                self.assertIsNone(report["omitted_failures"])

    def test_silent_project_reporters_keep_playwrights_default_terminal_output(self):
        # Every configured reporter writes files only: Playwright then adds its own
        # terminal reporter. The observer's reporter must not suppress it.
        self.config(
            "[['json', { outputFile: 'results.json' }], ...(process.env.DIFFPROWL_PLAYWRIGHT_REPORTER ? "
            "[[process.env.DIFFPROWL_PLAYWRIGHT_REPORTER]] : [])]"
        )
        native = self.native(CI="")
        observed, report = self.observe("silent", CI="")
        self.assertTrue(report["complete"])
        self.assertIn("5 passed", native.stdout)
        self.assertIn("5 passed", observed.stdout)


FIXTURE = ROOT / "examples/e2e/stack"
STACK = {"image:app-a": "sha256:a1", "image:app-b": "sha256:b1"}
ALL_SPECS = sorted(f"tests/{p.name}" for p in (FIXTURE / "tests").glob("*.spec.ts"))


@unittest.skipUnless(os.environ.get("DIFFPROWL_PLAYWRIGHT_MODULES"), "requires a local Playwright installation")
class ComposeStackSuite(unittest.TestCase):
    """The synthetic Compose-stack fixture observed with the real runner."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.root = self.work / "app"
        shutil.copytree(FIXTURE, self.root, ignore=shutil.ignore_patterns("node_modules", "test-results"))
        (self.root / "node_modules").symlink_to(Path(os.environ["DIFFPROWL_PLAYWRIGHT_MODULES"]).resolve())
        self.stack = self.work / "stack.json"
        self.stack.write_text(json.dumps(STACK))
        # A Saturday: the weekday batch is skipped at collection time.
        self.env = {**os.environ, "FIXTURE_STACK": str(self.stack), "FIXTURE_TODAY": "2026-12-05", "CI": "1"}
        git(self.root, "init", "-q")
        git(self.root, "add", ".")
        git(self.root, "commit", "-qm", "fixture")

    def commit(self, files):
        for name, text in files.items():
            (self.root / name).write_text(text)
        git(self.root, "add", "-A")
        git(self.root, "commit", "-qm", "change")

    def edit(self, name, line):
        self.commit({name: (self.root / name).read_text() + line})

    def observe(self, name, baseline=None, args=(), runner=(), stack=None, **env):
        output = self.work / name
        identities = self.work / f"{name}.names.json"
        stack_file = self.stack
        if stack is not None:
            stack_file = self.work / f"{name}.stack.json"
            stack_file.write_text(json.dumps(stack))
        options = ["--scope", "scope.json", "--output", output, "--runtime-id", "bundled-chromium"]
        options += ["--external-inputs", stack_file, "--identities", identities, *args]
        if baseline:
            options += ["--baseline", self.work / baseline / "baseline.json"]
        result = subprocess.run(
            [ROOT / "target/debug/diffprowl", "observe", "playwright", *options]
            + ["--", "node_modules/.bin/playwright", "test", *runner],
            cwd=self.root,
            env={**self.env, "FIXTURE_STACK": str(stack_file), **env},
            capture_output=True,
            text=True,
        )
        report = json.loads((output / "report.json").read_text())
        names = json.loads(identities.read_text()) if identities.exists() else {}
        report["_code"] = result.returncode
        report["_groups"] = sorted({names[n]["group"] for n in report["selected"] if n in names})
        report["_names"] = names
        return report

    def only_changed(self, ref="HEAD~1"):
        """Spec files Playwright's own --only-changed selects: the independent oracle."""
        result = subprocess.run(
            ["node_modules/.bin/playwright", "test", "--list", f"--only-changed={ref}", "--reporter=json"],
            cwd=self.root,
            env=self.env,
            capture_output=True,
            text=True,
            check=True,
        )
        suites = json.loads(result.stdout).get("suites", [])
        return sorted({"tests/" + s["file"] if not s["file"].startswith("tests/") else s["file"] for s in suites})

    def test_helper_edits_select_their_importers_and_cover_playwrights_only_changed(self):
        base = self.observe("base")
        self.assertEqual((base["_code"], base["complete"], base["observed"]), (0, True, 20))
        same = self.observe("same", "base")
        self.assertEqual((same["expand_reason"], same["unresolved_imports"]), (None, {}))
        always = same["_groups"]
        for edited, importers in [
            (
                "tests/b-helpers.ts",
                ["tests/b-api-checkout.spec.ts", "tests/b-ui-cross.spec.ts", "tests/b-ui-search.spec.ts"],
            ),
            (
                "tests/cycle-b.ts",
                ["tests/a-api-orders.spec.ts", "tests/a-api-reports.spec.ts"]
                + ["tests/a-ui-cart.spec.ts", "tests/a-ui-login.spec.ts", "tests/b-ui-cross.spec.ts"],
            ),
            ("tests/shared.ts", [s for s in ALL_SPECS if s != "tests/b-api-legacy.spec.ts"]),
            ("tests/a-api-orders.spec.ts", ["tests/a-api-orders.spec.ts"]),
        ]:
            with self.subTest(edited):
                self.edit(edited, "\n// edited\n")
                report = self.observe(edited.replace("/", "-"), "base")
                self.assertEqual((report["expand_reason"], report["complete"]), (None, True))
                self.assertEqual(report["_groups"], sorted(set(importers) | set(always)))
                oracle = self.only_changed()
                self.assertTrue(set(oracle) <= set(report["_groups"]), (oracle, report["_groups"]))
                git(self.root, "revert", "--no-edit", "HEAD")

    def test_configuration_and_global_setup_closures_stay_shared(self):
        self.observe("base")
        for edited in ["tests/tier.ts", "tests/setup-support.ts", "tests/notes.md"]:
            with self.subTest(edited):
                self.edit(edited, "\n// edited\n")
                self.assertEqual(
                    self.observe(edited.replace("/", "-"), "base")["expand_reason"], "shared_input_changed"
                )
                git(self.root, "revert", "--no-edit", "HEAD")

    def test_docs_and_reporting_scripts_are_inert_unless_a_spec_imports_them(self):
        self.observe("base")
        same = self.observe("same", "base")
        self.commit({"docs/runbook.md": "# Runbook\n\nRestart first.\n", "scripts/report/summary.cjs": "//\n"})
        docs = self.observe("docs", "base")
        self.assertEqual((docs["expand_reason"], docs["selected"]), (None, same["selected"]))
        self.assertEqual(docs["inert_overridden"], ["scripts/report/format.ts"])
        self.edit("scripts/report/format.ts", "\n// edited\n")
        report = self.observe("format", "base")
        self.assertEqual(report["_groups"], sorted({*same["_groups"], "tests/b-api-legacy.spec.ts"}))

    def test_narrowed_invocations_environment_and_calendar_drift(self):
        base = self.observe("base")
        same = self.observe("same", "base")
        names = base["_names"]
        projects = self.observe("projects", "base", runner=["--project=a-ui", "--project=b-api"])
        in_projects = {n for n in names if names[n]["project"] in {"a-ui", "b-api"}}
        self.assertEqual((projects["expand_reason"], projects["narrowed"]), (None, ["argv"]))
        self.assertEqual(
            (projects["observed"], set(projects["selected"])), (len(in_projects), set(same["selected"]) & in_projects)
        )
        smoke = self.observe("smoke", "base", FIXTURE_TIER="smoke", FIXTURE_SMOKE_SPECS="b-ui-search")
        self.assertEqual((smoke["expand_reason"], smoke["narrowed"], smoke["observed"]), (None, ["environment"], 5))
        unrelated = self.observe("unrelated", "base", FIXTURE_UNRELATED="flipped")
        self.assertEqual((unrelated["expand_reason"], unrelated["selected"]), (None, same["selected"]))
        locale = self.observe("locale", "base", FIXTURE_LOCALE="de")
        self.assertEqual(locale["expand_reason"], "shared_input_changed")
        self.assertEqual(locale["shared_changes"]["components"], ["environment"])
        # Past the March switch the dated title names October: one new case, no expansion.
        drift = self.observe("calendar", "base", FIXTURE_TODAY="2027-03-29")
        self.assertEqual((drift["expand_reason"], drift["new_cases"]), (None, 1))
