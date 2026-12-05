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
                        "--config=repeated.config.cjs",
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
