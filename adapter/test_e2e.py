import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import unittest

from e2e import ObservationError, classify_command, junit, playwright
from observation import ingest

ENGINE = Path(__file__).resolve().parents[1] / "target/debug/diffprowl"
FAKE_PLAYWRIGHT = Path(__file__).with_name("fake_playwright.py")


def git_in(root, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
        cwd=root,
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


class FakePlaywrightRepository(unittest.TestCase):
    """A Git root with spec files, observed through the fake Playwright runner."""

    FILES = {}
    SCOPE = {"schema": 2, "inputs": {}}

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.root = self.work / "app"
        self.root.mkdir()
        # An installed package, ignored by Git like a real node_modules.
        (self.root / "node_modules/@playwright/test").mkdir(parents=True)
        shim = self.root / "node_modules/.bin/playwright"
        shim.parent.mkdir()
        # `playwright test ARGS` runs the fake runner with ARGS.
        shim.write_text(f'#!/bin/sh\nshift\nexec "{sys.executable}" "{FAKE_PLAYWRIGHT}" "$@"\n')
        shim.chmod(0o755)
        self.write({".gitignore": "node_modules\n"})
        self.write(self.FILES)
        self.write({"scope.json": json.dumps(self.SCOPE)})
        git_in(self.root, "init", "-q")
        self.commit()

    def write(self, files):
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def commit(self, files=None):
        if files:
            self.write(files)
        git_in(self.root, "add", "-A")
        git_in(self.root, "commit", "-qm", "change", "--allow-empty")

    def observe(self, name, baseline=None, args=(), runner_args=(), external=None, **env):
        output = self.work / name
        options = ["--scope", "scope.json", "--output", output, "--runtime-id", "browsers-1", *args]
        if baseline:
            options += ["--baseline", self.work / baseline / "baseline.json"]
        if external is not None:
            stack = self.work / f"{name}-stack.json"
            stack.write_text(json.dumps(external))
            options += ["--external-inputs", stack]
        result = subprocess.run(
            [ENGINE, "observe", "playwright", *options, "--", "node_modules/.bin/playwright", "test", *runner_args],
            cwd=self.root,
            env={**os.environ, **env},
            capture_output=True,
            text=True,
        )
        report = json.loads((output / "report.json").read_text())
        report["_code"] = result.returncode
        return report

    def selected_groups(self, name, *args, **kwargs):
        identities = self.work / f"{name}.names.json"
        extra = [*kwargs.pop("args", ()), "--identities", identities]
        report = self.observe(name, *args, args=extra, **kwargs)
        return report, sorted({json.loads(identities.read_text())[n]["group"] for n in report["selected"]})


class ExternalInputs(FakePlaywrightRepository):
    FILES = {
        "tests/a-login.spec.ts": "test('signs in'\ntest('signs out'\n",
        "tests/a-cart.spec.ts": "test('adds'\n",
        "tests/b-search.spec.ts": "test('finds'\n",
    }
    SCOPE = {
        "schema": 2,
        "inputs": {},
        "external": {"image:app-a": ["tests/a-*.spec.ts"], "image:app-b": ["tests/b-*.spec.ts"]},
    }
    STACK = {"image:app-a": "sha256:aaaa-private-digest", "image:app-b": "sha256:bbbb-private-digest"}

    def test_ingest_real_observer_output_with_failures_outside_the_plan(self):
        self.observe("base", external=self.STACK)
        report, _ = self.selected_groups("red", "base", external=self.STACK, FAKE_FAIL="tests/a-cart.spec.ts:adds")
        inventory = list(json.loads((self.work / "red.names.json").read_text()))
        context = {
            "run_id": 1,
            "attempt": 1,
            "pr": 1,
            "concurrency": 1,
            "baseline_distance": 0,
            "engine_sha256": "a" * 64,
            "collector_sha256": "b" * 64,
            "scope_sha256": "c" * 64,
            "change_kinds": ["other"],
        }
        result = ingest([{"report": report, "context": context, "observed_ids": inventory}])
        self.assertEqual(result["rejected"], {})
        (record,) = result["records"]
        self.assertEqual((record["exit_code"], record["observed"]), (1, 8))
        self.assertEqual(record["observed_ids"], sorted(inventory))
        self.assertEqual(record["planned_before_run"], [])
        self.assertEqual(len(record["omitted_failures"]), 2)
        self.assertEqual(record["omitted_failures"], report["failures"])

    def test_a_changed_digest_selects_only_its_declared_consumers(self):
        base, _ = self.selected_groups("base", external=self.STACK)
        self.assertEqual((base["expand_reason"], base["observed"]), ("no_baseline", 8))
        same, groups = self.selected_groups("same", "base", external=self.STACK)
        self.assertEqual((same["expand_reason"], groups), (None, []))
        report, groups = self.selected_groups("a-moved", "base", external={**self.STACK, "image:app-a": "sha256:a2"})
        self.assertEqual((report["expand_reason"], report["complete"]), (None, True))
        self.assertEqual(groups, ["tests/a-cart.spec.ts", "tests/a-login.spec.ts"])
        self.assertEqual(report["selected_by_group"], {"tests/a-cart.spec.ts": 2, "tests/a-login.spec.ts": 4})
        # Digest values never reach an artifact; only their hashes do.
        for artifact in ("base/report.json", "base/baseline.json", "a-moved/report.json"):
            self.assertNotIn("private-digest", (self.work / artifact).read_text())

    def test_undeclared_and_missing_keys_expand_with_machine_readable_reasons(self):
        self.observe("base", external=self.STACK)
        report = self.observe("undeclared", "base", external={**self.STACK, "image:mock-mail": "sha256:m1"})
        self.assertEqual(report["expand_reason"], "undeclared_external_input")
        self.assertEqual(report["external_inputs"], {"undeclared": ["image:mock-mail"], "missing": []})
        self.assertEqual(len(report["selected"]), 8)
        report = self.observe("removed", "base", external={"image:app-a": self.STACK["image:app-a"]})
        self.assertEqual(report["expand_reason"], "missing_external_input")
        self.assertEqual(report["external_inputs"], {"undeclared": [], "missing": ["image:app-b"]})
        self.assertEqual(len(report["selected"]), 8)
        # Without a baseline the reason stays no_baseline; the problem is still reported.
        report = self.observe("cold", external={})
        self.assertEqual(report["expand_reason"], "no_baseline")
        self.assertEqual(report["external_inputs"]["missing"], ["image:app-a", "image:app-b"])

    def test_a_pattern_that_matches_no_spec_is_an_unknown_consumer(self):
        scope = {**self.SCOPE, "external": {**self.SCOPE["external"], "image:app-c": ["tests/c-*.spec.ts"]}}
        self.commit({"scope.json": json.dumps(scope)})
        report = self.observe("base", external={**self.STACK, "image:app-c": "sha256:c"})
        self.assertEqual(report["expand_reason"], "unknown_consumer")
        self.assertEqual(report["unmatched_consumers"], ["tests/c-*.spec.ts"])
        self.assertFalse((self.work / "base/baseline.json").exists())

    def test_a_newer_scope_key_is_rejected_and_the_run_still_happens(self):
        self.commit({"scope.json": json.dumps({**self.SCOPE, "candidate": {"groups": ["tests/a-*.spec.ts"]}})})
        report = self.observe("future", external=self.STACK)
        self.assertEqual((report["_code"], report["pre_run_problem"]), (0, "unknown scope key"))

    def test_schema_one_rejects_external_consumer_declarations(self):
        scope = {"schema": 1, "inputs": {}, "external": {"image:app-a": []}}
        self.commit({"scope.json": json.dumps(scope)})
        report = self.observe("legacy", external=self.STACK)
        self.assertEqual((report["_code"], report["pre_run_problem"]), (0, "external inputs require scope schema 2"))
        self.assertEqual(report["expand_reason"], "observer_unavailable")
        self.assertFalse((self.work / "legacy/baseline.json").exists())


class MobileObservation(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name) / "app"
        self.root.mkdir()
        self.artifacts = Path(work.name) / "output"
        (self.root / "one").write_text("good")
        (self.root / "two").write_text("good")
        (self.root / "scope.json").write_text(
            json.dumps({"schema": 1, "inputs": {"one": ["One"], "two": ["Two"]}, "junit_reports": ["tests.xml"]})
        )
        (self.root / "run.py").write_text(
            """import os, sys
from pathlib import Path
from xml.etree.ElementTree import Element, SubElement, ElementTree
suite = Element('testsuite', tests='2')
for group in ('One', 'Two'):
    case = SubElement(suite, 'testcase', classname=group, name='screen')
    if Path(group.lower()).read_text() == 'broken' or group == os.environ.get('FAIL_GROUP'):
        SubElement(case, 'failure')
if os.environ.get('MUTATE'):
    Path('one').write_text('changed during the run')
if 'CHANGE_EXTERNAL' in os.environ:
    external = Path('../external.json')
    if os.environ['CHANGE_EXTERNAL']:
        external.write_text(os.environ['CHANGE_EXTERNAL'])
    else:
        external.unlink()
if os.environ.get('REPORT') != 'missing':
    ElementTree(suite).write(Path(os.environ['DIFFPROWL_RESULTS_DIR']) / 'tests.xml')
sys.exit(int(os.environ.get('EXIT', bool(suite.findall('.//failure')))))
"""
        )
        self.git("init", "-q")
        self.commit()

    def git(self, *args):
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
            cwd=self.root,
            check=True,
            stdout=subprocess.DEVNULL,
        )

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "fixture")

    def observe(self, name, baseline=None, runtime="device-image-1", extra=(), cwd=None, **env):
        output = self.artifacts / name
        args = [ENGINE, "observe", "appium", "--scope", "scope.json", "--output", output, "--runtime-id", runtime]
        if baseline:
            args.extend(["--baseline", self.artifacts / baseline / "baseline.json"])
        result = subprocess.run(
            [*args, *extra, "--", sys.executable, self.root / "run.py"],
            cwd=cwd or self.root,
            env={**os.environ, **env},
            capture_output=True,
        )
        return result.returncode, json.loads((output / "report.json").read_text())

    def test_schema_one_rejects_inert_patterns(self):
        scope_path = self.root / "scope.json"
        scope = json.loads(scope_path.read_text())
        scope["inert"] = ["docs/**"]
        scope_path.write_text(json.dumps(scope))
        self.commit()
        code, report = self.observe("legacy", EXIT="7")
        self.assertEqual((code, report["pre_run_problem"]), (7, "inert patterns require scope schema 2"))
        self.assertEqual(report["expand_reason"], "observer_unavailable")
        self.assertFalse((self.artifacts / "legacy/baseline.json").exists())

    def test_full_control_observes_bounded_plan_and_a_failure(self):
        self.assertEqual(self.observe("base")[1]["expand_reason"], "no_baseline")
        self.assertEqual(self.observe("same", "base")[1]["selected"], [])
        (self.root / "one").write_text("broken")
        self.commit()
        code, report = self.observe("changed", "base")
        self.assertEqual(code, 1)
        self.assertEqual(report["selected_by_group"], {"One": 1})
        self.assertEqual(report["observed"], 2)
        self.assertEqual(report["failures"], report["selected"])
        self.assertEqual(report["omitted_failures"], [])

    def test_a_complete_red_run_keeps_receipts_that_are_never_reused(self):
        self.observe("base")
        (self.root / "one").write_text("broken")
        self.commit()
        code, red = self.observe("red", "base")
        self.assertEqual((code, red["complete"]), (1, True))
        evidence = json.loads((self.artifacts / "red/baseline.json").read_text())["evidence"]["tests"]
        self.assertEqual({node: e["passed"] for node, e in evidence.items()}[red["failures"][0]], False)
        self.assertEqual(sum(e["passed"] for e in evidence.values()), 1)
        # Planned from the red baseline with no change: the failed receipt is selected again.
        code, again = self.observe("again", "red")
        self.assertEqual((code, again["expand_reason"]), (1, None))
        self.assertEqual(again["planned_before_run"], red["failures"])
        self.assertEqual(again["omitted_failures"], [])

    def test_old_and_unreadable_baselines_name_their_cause(self):
        self.observe("base")
        baseline = self.artifacts / "base/baseline.json"
        old = json.loads(baseline.read_text())
        (self.artifacts / "old").mkdir()
        (self.artifacts / "old/baseline.json").write_text(json.dumps({**old, "schema": 1}))
        self.assertEqual(self.observe("from-old", "old")[1]["expand_reason"], "baseline_schema_unsupported")
        self.assertEqual(self.observe("from-missing", "absent")[1]["expand_reason"], "unreadable_baseline")
        (self.artifacts / "other").mkdir()
        (self.artifacts / "other/baseline.json").write_text(json.dumps({**old, "runner": "playwright"}))
        self.assertEqual(self.observe("from-other", "other")[1]["expand_reason"], "incompatible_baseline")

    def test_identities_are_a_private_side_file_the_report_never_names(self):
        identities = self.artifacts / "names.json"
        self.artifacts.mkdir()
        _, report = self.observe("base", extra=["--identities", identities])
        self.assertEqual(stat.S_IMODE(identities.stat().st_mode), 0o600)
        names = json.loads(identities.read_text())
        self.assertCountEqual(names, report["selected"])
        self.assertCountEqual(
            [(n["group"], n["name"], n["report"]) for n in names.values()],
            [("One", "screen", "tests.xml"), ("Two", "screen", "tests.xml")],
        )
        self.assertNotIn("names.json", (self.artifacts / "base/report.json").read_text())
        # An existing path is never replaced or followed.
        identities.write_text("kept")
        code, report = self.observe("again", extra=["--identities", identities])
        self.assertEqual((code, identities.read_text()), (0, "kept"))
        self.assertTrue(report["complete"])

    def test_dirty_staged_shared_and_runtime_changes(self):
        self.observe("base")
        self.assertEqual(
            self.observe("device", "base", runtime="device-image-2")[1]["expand_reason"], "shared_input_changed"
        )
        (self.root / "shared").write_text("config")
        for stage in ("untracked", "staged"):
            if stage == "staged":
                self.git("add", "shared")
            self.assertEqual(self.observe(stage, "base")[1]["expand_reason"], "unverified_inputs")
            self.assertFalse((self.artifacts / stage / "baseline.json").exists())
        self.commit()
        self.assertEqual(self.observe("shared", "base")[1]["expand_reason"], "shared_input_changed")

    def test_report_errors_preserve_the_native_status(self):
        self.observe("base")
        for code in (0, 7):
            status, report = self.observe(f"missing-{code}", "base", REPORT="missing", EXIT=str(code))
            self.assertEqual(status, code)
            self.assertFalse(report["complete"])
            self.assertIsNone(report["omitted_failures"])
            self.assertFalse((self.artifacts / f"missing-{code}/baseline.json").exists())

    def test_full_run_exposes_an_unselected_failure(self):
        self.observe("base")
        code, report = self.observe("unplanned", "base", FAIL_GROUP="Two")
        self.assertEqual((code, report["complete"], report["planned_before_run"]), (1, True, []))
        self.assertEqual(len(report["failures"]), 1)
        self.assertEqual(report["omitted_failures"], report["failures"])

    def test_hidden_or_changing_inputs_cannot_supply_evidence(self):
        self.observe("base")
        _, report = self.observe("mutated", "base", MUTATE="yes")
        self.assertEqual(report["expand_reason"], "inputs_changed_during_run")
        self.assertFalse(report["complete"])
        self.assertIsNone(report["omitted_failures"])
        self.git("update-index", "--assume-unchanged", "one")
        _, report = self.observe("hidden", "base")
        self.assertEqual(report["expand_reason"], "unverified_inputs")
        self.assertFalse((self.artifacts / "hidden/baseline.json").exists())

    def test_external_input_file_is_rechecked_after_the_native_run(self):
        scope = self.root / "scope.json"
        scope.write_text(json.dumps({**json.loads(scope.read_text()), "schema": 2, "external": {"image:app": ["One"]}}))
        self.commit()
        external = self.root.parent / "external.json"
        initial = '{"image:app":"version-one"}'
        external.write_text(initial)
        extra = ("--external-inputs", external)
        self.assertEqual(self.observe("base", extra=extra)[1]["expand_reason"], "no_baseline")
        for name, value in (("changed", '{"image:app":"version-two"}'), ("invalid", "{"), ("removed", "")):
            with self.subTest(name=name):
                external.write_text(initial)
                code, report = self.observe(name, "base", extra=extra, CHANGE_EXTERNAL=value)
                self.assertEqual((code, report["complete"], report["planned_before_run"]), (0, False, None))
                self.assertEqual(report["expand_reason"], "inputs_changed_during_run")
                self.assertEqual(len(report["selected"]), 2)
                self.assertFalse((self.artifacts / name / "baseline.json").exists())

    def test_declared_runner_failure_code_requires_a_matching_failure(self):
        scope = self.root / "scope.json"
        scope.write_text(json.dumps({**json.loads(scope.read_text()), "failure_exit_codes": [3]}))
        self.commit()
        self.observe("base")
        code, report = self.observe("failed", "base", FAIL_GROUP="One", EXIT="3")
        self.assertEqual((code, report["complete"]), (3, True))
        code, report = self.observe("infra", "base", EXIT="3")
        self.assertEqual((code, report["complete"]), (3, False))


class ImportClosures(FakePlaywrightRepository):
    FILES = {
        "playwright.config.ts": (
            "import { defineConfig } from '@playwright/test';\n"
            "export default defineConfig({ testDir: './tests', globalSetup: './tests/global-setup.ts' });\n"
        ),
        "tests/global-setup.ts": "import { seed } from './seed';\nexport default async () => seed();\n",
        "tests/seed.ts": "export const seed = () => 1;\n",
        "tests/shared.ts": "export const prefix = 'run';\n",
        "tests/helpers.ts": "import { prefix } from './shared';\nexport const label = (t) => prefix + t;\n",
        "tests/only-a.ts": "export const a = 1;\n",
        "tests/data.txt": "read at runtime through fs\n",
        "tests/a.spec.ts": "import { label } from './helpers';\nimport { a } from './only-a';\ntest('one'\ntest('two'\n",
        "tests/b.spec.ts": "import { label } from './helpers';\ntest('three'\n",
        "tests/c.spec.ts": "import { seed } from './seed';\ntest('four'\n",
        "tests/dynamic.spec.ts": "const page = require(process.env.PAGE);\ntest('five'\n",
    }
    ALWAYS = ["tests/dynamic.spec.ts"]

    def test_each_edit_selects_exactly_the_specs_whose_closure_contains_it(self):
        self.observe("base")
        report, groups = self.selected_groups("same", "base")
        self.assertEqual((report["expand_reason"], groups), (None, self.ALWAYS))
        self.assertEqual(report["selected_by_reason"], {"unresolved_import": 2})
        self.assertEqual(list(report["unresolved_imports"]), self.ALWAYS)
        for edited, importers in [
            ("tests/only-a.ts", ["tests/a.spec.ts"]),
            ("tests/helpers.ts", ["tests/a.spec.ts", "tests/b.spec.ts"]),
            ("tests/shared.ts", ["tests/a.spec.ts", "tests/b.spec.ts"]),
            ("tests/b.spec.ts", ["tests/b.spec.ts"]),
        ]:
            with self.subTest(edited):
                self.commit({edited: (self.root / edited).read_text() + "// edited\n"})
                name = edited.replace("/", "-")
                report, groups = self.selected_groups(name, "base")
                self.assertEqual(report["expand_reason"], None)
                self.assertEqual(groups, sorted(importers + self.ALWAYS))
                git_in(self.root, "revert", "--no-edit", "HEAD")

    def test_setup_code_and_unreached_files_stay_shared(self):
        self.observe("base")
        for edited in ["tests/seed.ts", "tests/global-setup.ts", "playwright.config.ts", "tests/data.txt"]:
            with self.subTest(edited):
                self.commit({edited: (self.root / edited).read_text() + "// edited\n"})
                report = self.observe(edited.replace("/", "-"), "base")
                self.assertEqual(report["expand_reason"], "shared_input_changed")
                git_in(self.root, "revert", "--no-edit", "HEAD")

    def test_setup_the_runner_loaded_but_the_configuration_did_not_name_is_not_trusted(self):
        self.observe("base")
        report = self.observe("hidden", "base", FAKE_GLOBAL_SETUP="tests/hidden-setup.ts")
        self.assertEqual(report["expand_reason"], "unrecognized_global_setup")
        # Every project depends on a setup project: its specs' closures become shared.
        self.commit({"tests/dynamic.spec.ts": "test('five'\n"})
        self.observe("with-setup", FAKE_SETUP_PROJECTS="api")
        self.commit({"tests/b.spec.ts": "import { label } from './helpers';\ntest('three'\n// edited\n"})
        report = self.observe("setup-edit", "with-setup", FAKE_SETUP_PROJECTS="api")
        self.assertEqual(report["expand_reason"], "shared_input_changed")

    def test_unresolved_setup_project_expands_the_plan_and_cannot_supply_a_baseline(self):
        self.observe("base")
        for name, old in (("cold", None), ("warm", "base")):
            with self.subTest(name):
                report = self.observe(name, old, FAKE_SETUP_PROJECTS="api")
                self.assertEqual(report["expand_reason"], "unresolved_setup_import")
                self.assertEqual(len(report["selected"]), report["observed"])
                self.assertTrue(report["complete"])
                self.assertFalse((self.work / name / "baseline.json").exists())

    def test_global_setup_dependencies_stay_shared_when_owned_and_listed_as_inert(self):
        scope = {"schema": 2, "inputs": {"tests/seed.ts": ["tests/c.spec.ts"]}, "inert": ["tests/seed.ts"]}
        self.commit({"scope.json": json.dumps(scope)})
        self.observe("base", FAKE_GLOBAL_SETUP="tests/global-setup.ts")
        self.commit({"tests/seed.ts": "export const seed = () => 2;\n"})
        report = self.observe("edited", "base", FAKE_GLOBAL_SETUP="tests/global-setup.ts")
        self.assertEqual(report["expand_reason"], "shared_input_changed")
        self.assertEqual(len(report["selected"]), report["observed"])
        self.assertEqual(report["inert_overridden"], ["tests/seed.ts"])

    def test_absolute_config_options_allow_a_bounded_plan(self):
        config = self.root / "playwright.config.ts"
        alias = self.work / "app-alias"
        alias.symlink_to(self.root, target_is_directory=True)
        for index, runner_args in enumerate(
            (("-c", config), ("--config", config), (f"--config={alias / config.name}",))
        ):
            with self.subTest(runner_args):
                baseline = f"config-{index}"
                self.observe(baseline, runner_args=runner_args)
                report, groups = self.selected_groups(f"same-{index}", baseline, runner_args=runner_args)
                self.assertEqual((report["expand_reason"], groups), (None, self.ALWAYS))


class InertFiles(FakePlaywrightRepository):
    FILES = {
        "README.md": "# App\n",
        "docs/runbook.md": "Start the stack.\n",
        "scripts/report/summary.cjs": "console.log('summary');\n",
        "scripts/report/format.ts": "export const format = (s) => `[${s}]`;\n",
        ".github/workflows/e2e.yml": "on: push\n",
        "tests/a.spec.ts": "test('one'\n",
        "tests/b.spec.ts": "import { format } from '../scripts/report/format';\ntest('two'\n",
    }
    SCOPE = {"schema": 2, "inputs": {}, "inert": ["README.md", "docs/**", "scripts/report/**"]}
    DOCS = {
        "README.md": "# App, revised\n",
        "docs/runbook.md": "Restart first.\n",
        "scripts/report/summary.cjs": "//\n",
    }

    def test_a_docs_only_commit_reuses_everything_reusable(self):
        self.observe("base")
        self.commit(self.DOCS)
        report = self.observe("docs", "base")
        self.assertEqual((report["expand_reason"], report["selected"]), (None, []))
        self.assertEqual(report["inert_overridden"], ["scripts/report/format.ts"])

    def test_without_an_inert_list_the_same_commit_expands(self):
        self.commit({"scope.json": json.dumps({"schema": 2, "inputs": {}})})
        self.observe("base")
        self.commit(self.DOCS)
        self.assertEqual(self.observe("docs", "base")["expand_reason"], "shared_input_changed")

    def test_an_inert_file_a_spec_imports_still_selects_that_spec(self):
        self.observe("base")
        self.commit({"scripts/report/format.ts": "export const format = (s) => `<${s}>`;\n"})
        report, groups = self.selected_groups("format", "base")
        self.assertEqual((report["expand_reason"], groups), (None, ["tests/b.spec.ts"]))

    def test_unlisted_workflow_files_stay_shared(self):
        self.observe("base")
        self.commit({".github/workflows/e2e.yml": "on: [push, pull_request]\n"})
        self.assertEqual(self.observe("workflow", "base")["expand_reason"], "shared_input_changed")


class PlaywrightCommands(unittest.TestCase):
    def test_only_supported_launchers_allow_narrowing(self):
        for launcher in (
            ["playwright"],
            ["node_modules/.bin/playwright"],
            ["npx", "playwright"],
            ["npx", "--no-install", "playwright"],
            ["npm", "exec", "--", "playwright"],
            ["node", "/app/node_modules/playwright/cli.js"],
            ["node", "node_modules/@playwright/test/cli.js"],
        ):
            with self.subTest(launcher):
                command = [*launcher, "test", "--workers=2", "--project=ui"]
                self.assertEqual(classify_command("playwright", command), (command[:-1], True))

        for launcher in (
            ["python", "wrapper.py", "playwright"],
            ["node", "scripts/cli.js"],
            ["scripts/cli.js"],
            ["scripts/playwright"],
            ["node", "wrapper.js", "node_modules/playwright/cli.js"],
        ):
            with self.subTest(launcher):
                command = [*launcher, "test", "--project=ui"]
                self.assertEqual(classify_command("playwright", command), (command, False))

    def test_a_missing_selection_value_does_not_consume_a_behaviour_option(self):
        command = ["playwright", "test", "--project", "--workers=2"]
        self.assertEqual(classify_command("playwright", command), (command, False))


class NarrowedInvocations(FakePlaywrightRepository):
    FILES = {
        "tests/a.spec.ts": "test('due before {date}'\ntest('smoke opens'\n",
        "tests/b.spec.ts": "test('three'\n",
        "tests/data.txt": "read through fs\n",
    }
    SCOPE = {"schema": 2, "inputs": {}, "environment": {"TIER": "selection", "LOCALE": "behaviour"}}

    def setUp(self):
        super().setUp()
        self.base = self.observe("base")
        self.assertEqual((self.base["observed"], self.base["expand_reason"]), (6, "no_baseline"))

    def test_narrowed_run_without_baseline_keeps_unmatched_consumers_as_diagnostics(self):
        scope = {**self.SCOPE, "inputs": {"tests/data.txt": ["tests/b.spec.ts"]}}
        self.commit({"scope.json": json.dumps(scope)})
        report = self.observe("cold", runner_args=["--grep=smoke"])
        self.assertEqual(report["unmatched_consumers"], ["tests/b.spec.ts"])
        self.assertEqual(report["expand_reason"], "no_baseline")
        self.assertEqual(len(report["selected"]), report["observed"])
        self.assertFalse((self.work / "cold/baseline.json").exists())

    def test_full_baseline_resolves_consumers_outside_the_grep_selection(self):
        scope = {**self.SCOPE, "inputs": {"tests/data.txt": ["tests/b.spec.ts"]}}
        self.commit({"scope.json": json.dumps(scope)})
        self.observe("full")
        report = self.observe("filtered", "full", runner_args=["--grep=smoke"])
        self.assertIsNone(report["expand_reason"])
        self.assertEqual(report["selected"], [])

    def test_a_full_baseline_plans_project_and_grep_narrowed_runs(self):
        for name, runner_args, env, observed, narrowed in [
            ("projects", ["--project=ui"], {}, 3, ["argv"]),
            ("grep", ["--grep=smoke"], {}, 2, ["argv"]),
            ("files", ["tests/b.spec.ts"], {}, 6, ["argv"]),
            ("tier", [], {"TIER": "smoke"}, 6, ["environment"]),
        ]:
            with self.subTest(name):
                report = self.observe(name, "base", runner_args=runner_args, **env)
                self.assertEqual(
                    (report["expand_reason"], report["narrowed"], report["observed"], report["selected"]),
                    (None, narrowed, observed, []),
                )
                # A partial inventory never becomes a baseline.
                self.assertFalse((self.work / name / "baseline.json").exists())

    def test_declared_behaviour_changes_expand_and_undeclared_variables_change_nothing(self):
        report = self.observe("unrelated", "base", UNRELATED="flipped")
        self.assertEqual((report["expand_reason"], report["selected"]), (None, []))
        report = self.observe("locale", "base", LOCALE="de")
        self.assertEqual(report["expand_reason"], "shared_input_changed")
        self.assertEqual(report["shared_changes"]["components"], ["environment"])
        self.assertNotIn('"de"', (self.work / "locale/report.json").read_text())
        for name, runner_args in [("workers", ["--workers=2"]), ("unknown", ["--project=ui", "--frobnicate"])]:
            with self.subTest(name):
                report = self.observe(name, "base", runner_args=runner_args)
                self.assertEqual(report["expand_reason"], "shared_input_changed")
                self.assertEqual((report["shared_changes"]["components"], report["narrowed"]), (["command"], []))

    def test_a_shared_file_change_is_named(self):
        self.commit({"tests/data.txt": "changed\n"})
        report = self.observe("data", "base")
        self.assertEqual(report["expand_reason"], "shared_input_changed")
        self.assertEqual(
            report["shared_changes"], {"components": ["files"], "files": ["tests/data.txt"], "files_changed": 1}
        )

    def test_a_shared_file_mode_change_is_named(self):
        data = self.root / "tests/data.txt"
        data.chmod(data.stat().st_mode | stat.S_IXUSR)
        git_in(self.root, "update-index", "--chmod=+x", "tests/data.txt")
        git_in(self.root, "commit", "-qm", "make data executable")
        report = self.observe("executable", "base")
        self.assertEqual(report["expand_reason"], "shared_input_changed")
        self.assertEqual(
            report["shared_changes"], {"components": ["files"], "files": ["tests/data.txt"], "files_changed": 1}
        )

    def test_narrowed_runs_keep_absent_setup_projects_shared(self):
        self.observe("setup", FAKE_SETUP_PROJECTS="api")
        observe_ui = {"runner_args": ["--project=ui"], "FAKE_SETUP_PROJECTS": "api"}
        same = self.observe("same", "setup", **observe_ui)
        self.assertEqual((same["expand_reason"], same["observed"], same["selected"]), (None, 3, []))
        self.commit({"tests/b.spec.ts": "test('changed'\n"})
        edited = self.observe("setup-edit", "setup", **observe_ui)
        self.assertEqual(edited["expand_reason"], "shared_input_changed")
        self.assertEqual(edited["shared_changes"]["files"], ["tests/b.spec.ts"])

    def test_new_and_renamed_cases_are_selected_without_expanding(self):
        self.commit({"tests/c.spec.ts": "test('four'\n"})
        report = self.observe("added", "base")
        self.assertEqual((report["expand_reason"], report["new_cases"]), (None, 2))
        self.assertEqual(report["selected_by_reason"], {"new_case": 2})
        # The calendar moves: a dated title changes with no commit.
        git_in(self.root, "revert", "--no-edit", "HEAD")
        report = self.observe("calendar", "base", FAKE_DATE="2027-10-31")
        self.assertEqual((report["expand_reason"], report["new_cases"], len(report["selected"])), (None, 2, 2))

    def test_cases_that_vanish_without_a_source_change_or_narrowing_expand(self):
        report = self.observe("vanished", "base", FAKE_PROJECTS="ui")
        self.assertEqual((report["expand_reason"], report["observed"]), ("collection_changed", 3))
        self.assertIsNotNone(report["planned_before_run"])

    def test_an_unchanged_spec_that_vanishes_cannot_replace_the_baseline(self):
        report = self.observe("lost-spec", "base", FAKE_OMIT_SPEC="tests/b.spec.ts")
        self.assertEqual((report["expand_reason"], report["observed"]), ("collection_changed", 4))
        self.assertFalse((self.work / "lost-spec/baseline.json").exists())

    def test_a_deleted_spec_explains_its_missing_cases(self):
        (self.root / "tests/b.spec.ts").unlink()
        self.commit()
        report = self.observe("deleted-spec", "base")
        self.assertEqual((report["expand_reason"], report["observed"]), (None, 4))


class VolatileAndExpiringEvidence(FakePlaywrightRepository):
    FILES = {
        "tests/a.spec.ts": "test('closes the day', { tag: '@clock' }\ntest('opens'\n",
        "tests/weekday.spec.ts": "test('runs the batch'\n",
        "tests/b.spec.ts": "test('three'\n",
    }
    SCOPE = {
        "schema": 2,
        "inputs": {},
        "volatile": {"tags": ["@clock"], "groups": ["tests/weekday.spec.ts"]},
        "max_evidence_age_hours": 48,
    }
    T0 = 1_796_400_000

    def at(self, seconds):
        return ["--observation-time", str(self.T0 + seconds)]

    def test_volatile_cases_are_always_selected_with_their_own_reason(self):
        self.observe("base", args=self.at(0))
        report, groups = self.selected_groups("same", "base", args=self.at(3600))
        self.assertEqual((report["expand_reason"], report["selected_by_reason"]), (None, {"volatile": 4}))
        self.assertEqual(groups, ["tests/a.spec.ts", "tests/weekday.spec.ts"])
        names = json.loads((self.work / "same.names.json").read_text())
        self.assertNotIn("opens", {names[n]["title_path"][-1] for n in report["selected"]})

    def test_evidence_past_the_maximum_age_is_selected(self):
        self.observe("base", args=self.at(0))
        self.assertEqual(self.observe("day", "base", args=self.at(24 * 3600))["expand_reason"], None)
        for name, offset in [("stale", 49 * 3600), ("earlier", -60)]:
            with self.subTest(name):
                report = self.observe(name, "base", args=self.at(offset))
                self.assertEqual((report["expand_reason"], len(report["selected"])), ("evidence_expired", 8))
        baseline = json.loads((self.work / "base/baseline.json").read_text())
        self.assertEqual(baseline["evidence"]["observed_at"], self.T0)
        self.assertEqual(json.loads((self.work / "day/report.json").read_text())["observed_at"], self.T0 + 86400)

    def test_out_of_range_observation_times_preserve_the_native_status(self):
        for value in (-1, 2**64):
            with self.subTest(value):
                report = self.observe(
                    str(value), args=[f"--observation-time={value}"], FAKE_FAIL="tests/a.spec.ts:opens"
                )
                self.assertEqual((report["_code"], report["exit_code"]), (1, 1))
                self.assertEqual(report["expand_reason"], "observer_unavailable")
                self.assertEqual(
                    report["pre_run_problem"], "observation time must be an unsigned 64-bit Unix timestamp"
                )
                self.assertFalse((self.work / str(value) / "baseline.json").exists())

    def test_invalid_baseline_observation_times_are_incompatible(self):
        self.observe("base", args=self.at(0))
        path = self.work / "base/baseline.json"
        baseline = json.loads(path.read_text())
        for value in (-1, 2**64):
            with self.subTest(value):
                baseline["evidence"]["observed_at"] = value
                path.write_text(json.dumps(baseline))
                report = self.observe(f"invalid-{value}", "base", args=self.at(0))
                self.assertEqual((report["_code"], report["expand_reason"]), (0, "incompatible_baseline"))


class NeverBlocksTheNativeRun(unittest.TestCase):
    """Every pre-run problem still runs the command once and returns its status."""

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        self.root = self.work / "app"
        (self.root / "nested").mkdir(parents=True)
        (self.root / "scope.json").write_text(json.dumps({"schema": 1, "inputs": {}, "junit_reports": ["t.xml"]}))
        (self.root / "run.py").write_text(
            "import os, pathlib, signal, sys\n"
            "results = pathlib.Path(os.environ['DIFFPROWL_RESULTS_DIR'])\n"
            "assert results.is_absolute()\n"
            "with (results / 't.xml').open('x') as junit:\n"
            "    junit.write('<testsuite/>')\n"
            "if pid_file := os.environ.get('OBSERVER_PID_FILE'):\n"
            "    os.kill(int(pathlib.Path(pid_file).read_text()), signal.SIGKILL)\n"
            "with open(sys.argv[1], 'a') as marker:\n"
            "    marker.write('ran\\n')\n"
            "if os.environ.get('TERMINATE'):\n"
            "    os.kill(os.getpid(), signal.SIGTERM)\n"
            "sys.exit(int(os.environ.get('EXIT', '7')))\n"
        )
        for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "fixture"]):
            subprocess.run(
                ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
                cwd=self.root,
                check=True,
                stdout=subprocess.DEVNULL,
            )

    def run_observer(self, options, cwd=None, env=None, engine=ENGINE):
        marker = self.work / "ran"
        marker.unlink(missing_ok=True)
        result = subprocess.run(
            [engine, "observe", *options, "--", sys.executable, self.root / "run.py", marker],
            cwd=cwd or self.root,
            env={**os.environ, **(env or {})},
            capture_output=True,
            text=True,
            timeout=10,
        )
        return result.returncode, marker.read_text() if marker.exists() else "", result.stderr

    def test_each_pre_run_failure_runs_the_command_and_keeps_its_status(self):
        output = self.work / "out"
        (self.root / "bad.json").write_text("{}")
        (self.work / "taken").mkdir()
        for name, options, cwd, recorded in [
            ("invalid scope", ["appium", "--scope", "bad.json"], None, "invalid scope"),
            ("missing scope", ["appium", "--scope", "absent.json"], None, "observer setup failed (FileNotFoundError)"),
            ("not the Git root", ["appium", "--scope", "../scope.json"], self.root / "nested", "Git root"),
            ("unknown option", ["appium", "--scope", "scope.json", "--bogus"], None, "invalid observer options"),
            ("unknown runner", ["cypress", "--scope", "scope.json"], None, "invalid observer options"),
        ]:
            with self.subTest(name):
                shutil.rmtree(output, ignore_errors=True)
                code, ran, _ = self.run_observer([*options, "--output", output], cwd=cwd)
                self.assertEqual((code, ran), (7, "ran\n"))
                report = json.loads((output / "report.json").read_text())
                self.assertIn(recorded, report["pre_run_problem"])
                self.assertEqual((report["exit_code"], report["complete"]), (7, False))
                self.assertEqual(report["expand_reason"], "observer_unavailable")
                self.assertIsNone(report["omitted_failures"])
        # The report cannot be placed: the problem goes to stderr instead.
        code, ran, stderr = self.run_observer(["appium", "--scope", "scope.json", "--output", self.work / "taken"])
        self.assertEqual((code, ran), (7, "ran\n"))
        self.assertIn("use a new output directory", stderr)
        self.assertEqual(list((self.work / "taken").iterdir()), [])

    def test_success_and_signals_pass_through_and_only_a_missing_command_exits_2(self):
        code, ran, _ = self.run_observer(
            ["appium", "--scope", "scope.json", "--output", self.work / "o"], env={"EXIT": "0"}
        )
        self.assertEqual((code, ran), (0, "ran\n"))
        output = self.work / "signal"
        code, ran, _ = self.run_observer(
            ["appium", "--scope", "scope.json", "--output", output], env={"TERMINATE": "1"}
        )
        self.assertEqual((code, ran), (128 + signal.SIGTERM, "ran\n"))
        self.assertEqual(json.loads((output / "report.json").read_text())["exit_code"], code)
        result = subprocess.run([ENGINE, "observe", "appium", "--scope", "scope.json", "--"], cwd=self.root)
        self.assertEqual(result.returncode, 2)
        result = subprocess.run(
            [ENGINE, "observe", "appium", "--output", self.work / "n", "--", self.work / "absent"],
            cwd=self.root,
            capture_output=True,
        )
        self.assertEqual(result.returncode, 127)

    def test_without_python3_the_engine_runs_the_command_itself(self):
        bin_dir = self.work / "bin"
        bin_dir.mkdir()
        output = self.work / "no-python"
        code, ran, stderr = self.run_observer(
            ["appium", "--scope", "scope.json", "--output", output], env={"PATH": str(bin_dir)}
        )
        self.assertEqual((code, ran), (7, "ran\n"))
        self.assertIn("observer unavailable", stderr)
        report = json.loads((output / "report.json").read_text())
        self.assertEqual((report["exit_code"], report["expand_reason"]), (7, "observer_unavailable"))

    def test_unusable_tmpdir_still_supplies_a_fresh_results_directory(self):
        output = self.work / "unusable-temp"
        code, ran, _ = self.run_observer(
            ["appium", "--scope", "scope.json", "--output", output],
            env={"TMPDIR": str(self.work / "missing")},
        )
        self.assertEqual((code, ran), (7, "ran\n"))

    def test_adapter_death_does_not_change_the_native_run(self):
        bin_dir = self.work / "bin"
        bin_dir.mkdir()
        python = bin_dir / "python3"
        for phase, script in [
            ("before ready", "exit 1"),
            ("after ready", 'touch "$6/ready"; exit 9'),
            ("during run", 'echo "$$" > "$OBSERVER_PID_FILE"; touch "$6/ready"; exec /bin/sleep 30'),
        ]:
            with self.subTest(phase):
                python.write_text(f"#!/bin/sh\n{script}\n")
                python.chmod(0o755)
                env = {"PATH": f"{bin_dir}:/usr/bin:/bin"}
                if phase == "during run":
                    env["OBSERVER_PID_FILE"] = str(self.work / "observer.pid")
                output = self.work / phase
                code, ran, _ = self.run_observer(["appium", "--output", output], env=env)
                self.assertEqual((code, ran), (7, "ran\n"))
                report = json.loads((output / "report.json").read_text())
                self.assertEqual((report["exit_code"], report["expand_reason"]), (7, "observer_unavailable"))


@unittest.skipUnless(shutil.which("node"), "requires node")
class ReporterCannotBreakTheRunner(unittest.TestCase):
    REPORTER = Path(__file__).with_name("playwright_reporter.cjs")
    DRIVER = """
const Reporter = require(process.argv[1]);
const test = {id: 'a', parent: {project: () => ({name: 'p'})}, location: {file: process.cwd() + '/a.spec.ts', line: 3},
  titlePath: () => ['', 'p', 'a.spec.ts', 'works'], outcome: () => 'expected', expectedStatus: 'passed',
  results: [{workerIndex: 0, status: 'passed'}]};
const reporter = new Reporter();
if (reporter.printsToStdio() !== false) throw new Error('claims stdio');
reporter.onBegin({version: '1.64.1', maxFailures: 0, configFile: process.cwd() + '/playwright.config.ts',
  globalSetup: null, globalTeardown: null, projects: [{name: 'p', dependencies: []}]}, {allTests: () => [test]});
reporter.onError(new Error('x'));
reporter.onEnd({status: 'passed'});
reporter.onBegin(null, null);
reporter.onEnd({status: 'passed'});
console.log('runner continued');
"""

    def drive(self, results):
        env = {k: v for k, v in os.environ.items() if k != "DIFFPROWL_RESULTS_DIR"}
        if results is not None:
            env["DIFFPROWL_RESULTS_DIR"] = str(results)
        return subprocess.run(
            ["node", "-e", self.DRIVER, str(self.REPORTER)],
            env=env,
            capture_output=True,
            text=True,
            cwd=tempfile.gettempdir(),
        )

    def test_unset_existing_and_unwritable_results_never_throw(self):
        with tempfile.TemporaryDirectory() as work:
            existing = Path(work) / "existing"
            existing.mkdir()
            (existing / "playwright.json").write_text("first")
            not_a_directory = Path(work) / "file"
            not_a_directory.write_text("")
            for results in (None, existing, not_a_directory, Path(work) / "absent"):
                with self.subTest(str(results)):
                    result = self.drive(results)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("runner continued", result.stdout)
            self.assertEqual((existing / "playwright.json").read_text(), "first")


class ShallowCheckouts(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.work = Path(work.name)
        source = self.work / "source"
        source.mkdir()
        scope = {"schema": 1, "inputs": {"run.py": ["C"]}, "junit_reports": ["t.xml"]}
        (source / "scope.json").write_text(json.dumps(scope))
        (source / "run.py").write_text(
            "import os, pathlib\n"
            "pathlib.Path(os.environ['DIFFPROWL_RESULTS_DIR'], 't.xml').write_text("
            '\'<testsuite><testcase classname="C" name="t"/></testsuite>\')\n'
        )
        self.git(source, "init", "-q")
        self.git(source, "add", ".")
        self.git(source, "commit", "-qm", "base")
        # The middle commit has its own tree; the head returns to the base tree, so only
        # ancestry can stand between the baseline and a bounded plan.
        (source / "middle").write_text("only in the middle commit")
        self.git(source, "add", "middle")
        self.git(source, "commit", "-qm", "middle")
        self.git(source, "rm", "-q", "middle")
        self.git(source, "commit", "-qm", "head")
        self.git(source, "config", "uploadpack.allowFilter", "true")
        self.git(source, "config", "uploadpack.allowAnySHA1InWant", "true")
        self.source = source
        self.base = subprocess.check_output(["git", "rev-parse", "HEAD~2"], cwd=source, text=True).strip()
        # A full observation at the older commit supplies the baseline.
        self.git(source, "checkout", "-q", self.base)
        self.observe(source, "base")
        self.git(source, "checkout", "-q", "-")

    @staticmethod
    def git(cwd, *args):
        subprocess.run(
            ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *args],
            cwd=cwd,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def observe(self, cwd, name, baseline=None):
        args = [ENGINE, "observe", "appium", "--scope", "scope.json", "--output", self.work / name, "--runtime-id", "r"]
        if baseline:
            args += ["--baseline", self.work / baseline / "baseline.json"]
        subprocess.run([*args, "--", sys.executable, "run.py"], cwd=cwd, check=True, capture_output=True)
        return json.loads((self.work / name / "report.json").read_text())

    def test_depth_one_names_the_missing_commit_and_a_treeless_fetch_restores_ancestry(self):
        clone = self.work / "clone"
        self.git(self.work, "clone", "-q", "--depth", "1", f"file://{self.source}", clone)
        self.assertEqual(self.observe(clone, "shallow", "base")["expand_reason"], "baseline_commit_unavailable")
        self.git(clone, "fetch", "-q", "--filter=tree:0", "--unshallow", "origin")
        # Ancestry needs commit objects only: the old trees are not fetched, and nothing is fetched lazily.
        self.git(clone, "remote", "set-url", "origin", f"file://{self.work}/gone")
        offline = {**os.environ, "GIT_NO_LAZY_FETCH": "1"}
        middle = subprocess.check_output(["git", "rev-parse", "HEAD~1"], cwd=clone, env=offline, text=True).strip()
        commit = subprocess.check_output(["git", "cat-file", "-p", middle], cwd=clone, env=offline, text=True)
        old_tree = commit.split()[1]
        absent = subprocess.run(["git", "cat-file", "-e", old_tree], cwd=clone, env=offline, stderr=subprocess.DEVNULL)
        self.assertNotEqual(absent.returncode, 0)
        report = self.observe(clone, "treeless", "base")
        self.assertEqual((report["expand_reason"], report["baseline_commit"]), (None, self.base))

    def test_a_present_commit_beyond_the_shallow_boundary_is_unverifiable_not_incompatible(self):
        clone = self.work / "cut"
        self.git(self.work, "clone", "-q", "--depth", "1", f"file://{self.source}", clone)
        self.git(clone, "fetch", "-q", "--depth", "1", "origin", self.base)
        self.assertEqual(self.observe(clone, "cut-off", "base")["expand_reason"], "baseline_ancestry_unverifiable")


class NativeReceipts(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_junit_retries_skips_duplicate_ids_and_lost_shards(self):
        path = self.root / "first.xml"
        case = '<testcase classname="Mobile" name="launch">{}</testcase>'
        for marker in ("<skipped/>", "<flakyFailure/>", "<rerunFailure/>"):
            path.write_text("<testsuite>" + case.format(marker) + "</testsuite>")
            cases, *_ = junit(self.root, ["first.xml"])
            self.assertEqual(
                list(cases.values()), [{"group": "Mobile", "outcome": "non_reusable", "project": None, "tags": []}]
            )
        with self.assertRaises(ValueError):
            junit(self.root, ["first.xml", "second.xml"])
        for body in (case.format("") * 2, "<error/>", '<testsuite tests="1"/>'):
            path.write_text("<testsuite>" + body + "</testsuite>")
            with self.assertRaises(ValueError):
                junit(self.root, ["first.xml"])

    def test_namespaced_nested_shards_with_suite_name_fallback(self):
        for shard in ("one.xml", "two.xml"):
            (self.root / shard).write_text(
                '<testsuites xmlns="urn:junit" tests="1"><testsuite name="Device" tests="1">'
                '<testcase name="launch"/></testsuite></testsuites>'
            )
        cases, *_ = junit(self.root, ["one.xml", "two.xml"])
        self.assertEqual(
            list(cases.values()), [{"group": "Device", "outcome": "passed", "project": None, "tags": []}] * 2
        )

    @staticmethod
    def playwright_case(
        case_id, expected="passed", attempts=("passed",), outcome="expected", project="p", group="a.spec.ts"
    ):
        return {
            "id": case_id,
            "project": project,
            "group": group,
            "titlePath": ["block", case_id],
            "line": 1,
            "tags": [],
            "expected": expected,
            "attempts": list(attempts),
            "outcome": outcome,
        }

    def receipt(self, cases, status="passed", max_failures=0):
        (self.root / "playwright.json").write_text(
            json.dumps(
                {
                    "version": "1.64.1",
                    "status": status,
                    "globalError": False,
                    "maxFailures": max_failures,
                    "configFile": None,
                    "globalSetup": [],
                    "setupProjects": [],
                    "cases": cases,
                }
            )
        )
        return playwright(self.root)

    def test_playwright_project_repeats_retries_and_global_errors(self):
        case = self.playwright_case
        cases = [
            case("project-one-0"),
            case("project-one-1", attempts=["failed", "passed"], outcome="flaky"),
            case("project-two-0", expected="failed", attempts=["failed"]),
        ]
        found, version, identities, _ = self.receipt(cases)
        self.assertCountEqual([v["outcome"] for v in found.values()], ["passed", "non_reusable", "non_reusable"])
        self.assertEqual(version, "1.64.1")
        self.assertCountEqual(
            [i["title_path"][-1] for i in identities.values()], ["project-one-0", "project-one-1", "project-two-0"]
        )
        (self.root / "playwright.json").write_text(
            json.dumps(
                {
                    "version": "1",
                    "status": "passed",
                    "globalError": True,
                    "maxFailures": 0,
                    "configFile": None,
                    "globalSetup": [],
                    "setupProjects": [],
                    "cases": cases,
                }
            )
        )
        with self.assertRaises(ValueError):
            playwright(self.root)

    def test_the_rest_of_a_failed_serial_block_is_not_run_and_the_run_stays_complete(self):
        # Shape observed from Playwright 1.64.1 and 1.65.1 with retries: 1 (README of this test).
        case = self.playwright_case
        serial = [
            case("one", attempts=["passed", "passed"]),
            case("two", attempts=["failed", "failed"], outcome="unexpected"),
            case("three", attempts=["notRun", "notRun"], outcome="skipped"),
            case("four", attempts=["notRun", "notRun"], outcome="skipped"),
        ]
        found, *_ = self.receipt([*serial, case("other", group="b.spec.ts")], status="failed")
        self.assertEqual(
            sorted(v["outcome"] for v in found.values()), ["failed", "non_reusable", "not_run", "not_run", "passed"]
        )
        # Not explained by a failure in the same file and project: the observation is invalid.
        for cases, status in [
            (serial[2:], "failed"),
            ([*serial[:2], case("three", attempts=["notRun"], outcome="skipped", project="q")], "failed"),
            ([case("three", attempts=["notRun"], outcome="skipped")], "passed"),
        ]:
            with self.subTest(cases=[c["id"] for c in cases], status=status):
                with self.assertRaises(ObservationError):
                    self.receipt(cases, status=status)

    def test_never_started_cases_and_max_failures_invalidate_the_run(self):
        case = self.playwright_case
        failed = case("two", attempts=["failed"], outcome="unexpected")
        with self.assertRaises(ObservationError):
            self.receipt([failed, case("later", attempts=[], outcome="skipped")], status="failed")
        with self.assertRaises(ObservationError):
            self.receipt([failed, case("other", group="b.spec.ts")], status="failed", max_failures=1)
        found, *_ = self.receipt([failed, case("other", group="b.spec.ts")], status="failed", max_failures=5)
        self.assertEqual(len(found), 2)
        # A declared skip has no attempts and is never reusable.
        found, *_ = self.receipt([case("skip", expected="skipped", attempts=[], outcome="skipped")])
        self.assertEqual([v["outcome"] for v in found.values()], ["non_reusable"])
