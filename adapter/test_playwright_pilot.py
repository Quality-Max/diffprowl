import unittest

from e2e import BASELINE_SCHEMA, REPORT_SCHEMA, digest
from playwright_pilot import check_lists, compare_pair


def receipt(*cases, listing=False):
    status = "failed" if any(case.get("outcome") == "unexpected" for case in cases) else "passed"
    return {
        "version": "1",
        "status": status,
        "globalError": False,
        "cases": [
            {
                "id": str(i),
                "group": "spec.js",
                "project": "browser",
                "attempts": [] if listing else ["passed"],
                "outcome": "skipped" if listing else "expected",
                "expected": "passed",
                **case,
            }
            for i, case in enumerate(cases)
        ],
    }


class Pilot(unittest.TestCase):
    def setUp(self):
        self.a, self.b = digest("0"), digest("1")
        cases = {node: {"group": "spec.js", "project": "browser"} for node in (self.a, self.b)}
        self.baseline = {
            "schema": BASELINE_SCHEMA,
            "runner": "playwright",
            "version": "1",
            "commit": "base",
            "evidence": {"tests": cases},
            "cases": cases,
        }
        self.full = receipt({}, {}, listing=True)
        self.picked = receipt({}, listing=True)
        self.report = {
            "schema": REPORT_SCHEMA,
            "runner": "playwright",
            "complete": True,
            "observed": 2,
            "not_run": 0,
            "narrowed": [],
            "expand_reason": None,
            "exit_code": 0,
            "commit": "head",
            "baseline_commit": "base",
            "planned_before_run": [self.a],
            "selected": [self.a],
            "failures": [],
            "omitted_failures": [],
        }

    def compare(self, *runs, reset=True, **changes):
        return compare_pair(
            self.baseline,
            [self.a],
            self.full,
            self.picked,
            *runs,
            self.report | changes,
            head="head",
            resets_verified=reset,
        )

    def test_listing_must_exactly_match_the_plan(self):
        for selected in ([self.b], [self.a, self.a], []):
            with self.assertRaises(ValueError):
                check_lists(self.baseline, selected, self.full, self.picked)

    def test_red_control_and_omission(self):
        failed = {"attempts": ["failed"], "outcome": "unexpected"}
        same = self.compare(receipt(failed), receipt(failed, {}), exit_code=1, failures=[self.a])
        self.assertEqual((same["verdict"], same["full"]["unexpected"]), ("agreement", 1))
        miss = self.compare(receipt({}), receipt({}, failed), exit_code=1, failures=[self.b], omitted_failures=[self.b])
        self.assertEqual((miss["verdict"], miss["omitted_failures"]), ("disagreement", 1))

    def test_retry_or_unexpected_pass(self):
        retry = self.compare(receipt({"attempts": ["failed", "passed"], "outcome": "flaky"}), receipt({}, {}))
        self.assertEqual((retry["verdict"], retry["subset"]["retries"]), ("disagreement", 1))
        self.full["cases"][0]["expected"] = self.picked["cases"][0]["expected"] = "failed"
        result = self.compare(
            receipt({"expected": "failed", "outcome": "unexpected"}),
            receipt({"expected": "failed", "attempts": ["failed"]}, {}),
        )
        self.assertEqual((result["verdict"], result["subset"]["unexpected_passes"]), ("disagreement", 1))

    def test_invalid_evidence_never_means_zero_misses(self):
        unknown = {"verdict": "inconclusive", "omitted_failures": None}
        for change in (
            {"commit": "stale"},
            {"baseline_commit": "stale"},
            {"narrowed": ["argv"]},
            {"reset": False},
            {"complete": False},
            {"selected": [self.b]},
            {"exit_code": 1},
            {"omitted_failures": None},
        ):
            self.assertEqual(self.compare(receipt({}), receipt({}, {}), **change), unknown)
        for bad in (None, receipt({}), receipt({}, {"id": "0"}), receipt({}, {}) | {"globalError": True}):
            self.assertEqual(self.compare(receipt({}), bad), unknown)
        for invalid in (["failed"], [], ["notRun"], ["interrupted"]):
            case = {"attempts": invalid}
            self.assertEqual(self.compare(receipt(case), receipt(case, {})), unknown)
