import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory

from e2e import BASELINE_SCHEMA, REPORT_SCHEMA, digest
from playwright_pairs import Experiment, Invalid, compare, freeze, outcomes, qualify
from test_playwright_pilot import receipt


class Qualification(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.args = SimpleNamespace(
            inputs=self.root, workers=1, seconds=60, project=None, config=None, environment="local"
        )
        self.a, self.b = digest("0"), digest("1")
        self.listing = receipt({"titlePath": ["one"]}, {"titlePath": ["two"]}, listing=True)
        for c in self.listing["cases"]:
            c["line"] = 1
        self.write("inventory", self.listing)
        self.write(
            "identities",
            {
                digest(c["id"]): dict(project=c["project"], group=c["group"], title_path=c["titlePath"], line=1)
                for c in self.listing["cases"]
            },
        )
        self.write(
            "baseline",
            dict(
                schema=BASELINE_SCHEMA,
                runner="playwright",
                commit="base",
                version="1",
                cases={self.a: {}},
                evidence={"tests": {self.a: {}}},
            ),
        )
        self.report = dict(
            schema=REPORT_SCHEMA,
            runner="playwright",
            commit="head",
            baseline_commit="base",
            complete=True,
            shadow_only=True,
            narrowed=[],
            observed=2,
            not_run=0,
            exit_code=0,
            planned_before_run=[self.b],
            selected=[self.b],
            new_cases=1,
            expand_reason=None,
            failures=[],
            omitted_failures=[],
        )
        self.write("report", self.report)
        (self.root / "selected.txt").write_text("spec.js > two")
        self.good = dict(attempts=["passed"], outcome="expected")
        self.bad = dict(attempts=["failed"], outcome="unexpected")

    def write(self, name, data):
        (self.root / (name + ".json")).write_text(json.dumps(data))

    def test_new_case_required(self):
        freeze(self.root)
        self.write("report", dict(self.report, planned_before_run=[self.a], selected=[self.a]))
        with self.assertRaisesRegex(Invalid, "missing_new_case"):
            freeze(self.root)

    def test_prior_miss_is_never_erased_by_replay(self):
        self.write("report", dict(self.report, exit_code=1, failures=[self.a], omitted_failures=[self.a]))
        result = {}
        self.assertEqual(qualify(self.args, result), "disagreement")
        self.assertEqual(result["pairs"], [])

    def test_same_size_wrong_inventory(self):
        self.write("identities", {self.a: {}, digest("other"): {}})
        with self.assertRaisesRegex(Invalid, "observation_inventory_drift"):
            freeze(self.root)

    def test_inventory_and_attempt_drift(self):
        _, inventory, _ = freeze(self.root)
        run = receipt({"titlePath": ["one"]}, {"titlePath": ["two"]})
        outcomes(run, inventory, "1", 0)
        run["cases"][0]["project"] = "another"
        with self.assertRaisesRegex(Invalid, "identity_drift"):
            outcomes(run, inventory, "1", 0)
        run["cases"][0]["project"] = "browser"
        run["cases"][0]["attempts"] = []
        with self.assertRaisesRegex(Invalid, "missing_attempt"):
            outcomes(run, inventory, "1", 0)

    def test_retry_skip_and_miss_classification(self):
        flaky = dict(attempts=["failed", "passed"], outcome="flaky")
        skipped = dict(attempts=["skipped"], outcome="skipped")
        diff = compare({"a": self.bad, "b": flaky, "c": self.good}, {"b": skipped, "c": self.bad}, ["b", "c"])
        self.assertEqual(diff["omitted"], ["a"])
        self.assertEqual(diff["only_full"], ["b"])
        self.assertEqual(diff["only_trial"], ["c"])
        self.assertEqual(diff["skips"], ["b"])
        self.assertEqual(diff["attempts"], ["b", "c"])

    def simulate(self, callback):
        result = {}

        def run(experiment, trial, arm):
            arm["cases"] = callback(trial, len(result["pairs"]), experiment.native)

        with patch.object(Experiment, "arm", run):
            verdict = qualify(self.args, result)
        return verdict, result

    def test_expansion_runs_two_full_arms(self):
        self.write(
            "report",
            dict(self.report, expand_reason="shared_input_changed", planned_before_run=None, selected=[self.a, self.b]),
        )

        def both(trial, index, native):
            self.assertIsNone(native)
            return {self.a: self.good, self.b: self.good}

        verdict, result = self.simulate(both)
        self.assertEqual(verdict, "agreement")
        self.assertEqual(
            [[a["role"] for a in p["arms"]] for p in result["pairs"]],
            [["full", "trial"], ["trial", "full"], ["full", "trial"]],
        )
        self.assertTrue(all(a["mode"] == "full" for p in result["pairs"] for a in p["arms"]))

    def test_unstable_repeats_are_not_agreement(self):
        def run(trial, index, native):
            return {self.b: self.bad if index == 2 else self.good, **({} if trial else {self.a: self.good})}

        verdict, result = self.simulate(run)
        self.assertEqual(verdict, "disagreement")
        self.assertIn(self.b, result["unstable"])

    def test_no_experiment_without_budget(self):
        self.args.seconds = 0
        with self.assertRaisesRegex(Invalid, "invalid_limits"):
            qualify(self.args, {})
