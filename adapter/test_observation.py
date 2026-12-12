"""Ingestion tests use opaque synthetic identifiers, never application artifacts."""

import hashlib
import json
import unittest

from observation import ingest


A, B = "a" * 64, "b" * 64
HEAD, BASE = "1" * 40, "2" * 40


def context():
    return dict(
        run_id=42,
        attempt=1,
        pr=7,
        concurrency=2,
        baseline_distance=1,
        change_kinds=["test", "source"],
        engine_sha256="3" * 64,
        collector_sha256="4" * 64,
        scope_sha256="5" * 64,
    )


def pytest_sample():
    plan = dict(
        inputs={"baseline_commit": BASE},
        baseline="historical baseline; advisory only",
        planning_seconds=0.1,
        baseline_tests=["id1", "id2"],
        selected=["id1"],
        expand=False,
    )
    report = dict(
        schema=3,
        mode="observation",
        commit=HEAD,
        engine_sha256=context()["engine_sha256"],
        inputs=plan["inputs"].copy(),
        baseline=plan["baseline"],
        planning_seconds=0.1,
        export_seconds=0.2,
        complete=True,
        expand=False,
        expand_reason=None,
        selected=["id1"],
        observed_tests=2,
        new_tests=0,
        opaque_tests=1,
        omitted_observed_failures=[],
        tests_skipped_by_panthera=0,
        reused_tests=0,
    )
    tests = {node: dict(setup="passed", call="passed", teardown="passed") for node in plan["baseline_tests"]}
    receipts = dict(
        schema=3,
        exit_code=0,
        tests=tests,
        collections=[list(tests)],
        duplicate_phases=False,
        collection_errors=0,
    )
    return dict(context=context(), plan=plan, report=report, receipts=receipts)


def playwright_sample():
    report = dict(
        schema=2,
        runner="playwright",
        shadow_only=True,
        commit=HEAD,
        baseline_commit=BASE,
        complete=True,
        exit_code=1,
        observed=2,
        failures=[B],
        omitted_failures=[B],
        selected=[A],
        planned_before_run=[A],
        new_cases=0,
        not_run=0,
        expand_reason=None,
        narrowed=[],
        planning_seconds=0.3,
        full_run_seconds=10,
    )
    return dict(context=context(), report=report)


class Ingestion(unittest.TestCase):
    def record(self, sample):
        result = ingest([sample])
        self.assertEqual(result["schema"], 1)
        self.assertEqual(result["rejected"], {})
        (row,) = result["records"]
        return row

    def test_green_pytest_exports_only_allowlisted_fields(self):
        sample = pytest_sample()
        for item in sample.values():
            item["ignored"] = "excluded"
        row = self.record(sample)
        self.assertEqual(row["schema"], 1)
        self.assertEqual(row["selected"], [hashlib.sha256(b"id1").hexdigest()])
        self.assertEqual(row["planned_before_run"], row["selected"])
        self.assertEqual(row["opaque_tests"], 1)
        self.assertEqual(row["omitted_failures"], [])
        self.assertIsNone(row["timings"]["full_run_seconds"])
        self.assertNotIn("id1", json.dumps(row))
        self.assertNotIn("excluded", json.dumps(row))
        sample["context"]["full_run_seconds"] = 15
        self.assertEqual(self.record(sample)["timings"]["full_run_source"], "ci")

    def test_pytest_drift_cannot_hide_a_new_failing_case(self):
        sample = pytest_sample()
        sample["receipts"]["tests"]["id3"] = dict(setup="failed", teardown="passed")
        sample["receipts"]["collections"][0].append("id3")
        sample["receipts"]["exit_code"] = 1
        sample["report"].update(
            observed_tests=3,
            new_tests=1,
            expand=True,
            expand_reason="collection_changed",
            selected=["id1", "id2", "id3"],
        )
        row = self.record(sample)
        self.assertEqual(row["native_omitted_failures"], [])
        self.assertEqual(row["omitted_failures"], [hashlib.sha256(b"id3").hexdigest()])
        self.assertEqual(row["observed_ids"], row["selected"])
        # A plan that already called for a full run includes new cases.
        sample["plan"].update(expand=True, expand_reason="shared_input_changed", selected=["id1", "id2"])
        sample["report"]["expand_reason"] = "shared_input_changed"
        row = self.record(sample)
        self.assertIsNone(row["planned_before_run"])
        self.assertEqual(row["omitted_failures"], [])

    def test_incomplete_receipts_cannot_be_a_zero(self):
        sample = pytest_sample()
        sample["receipts"].update(exit_code=2, collection_errors=1)
        sample["report"].update(
            complete=False,
            expand=True,
            expand_reason="incomplete_run",
            selected=["id1", "id2"],
            omitted_observed_failures=None,
        )
        row = self.record(sample)
        self.assertEqual(row["exit_code"], 2)
        self.assertIsNone(row["omitted_failures"])
        sample["report"]["omitted_observed_failures"] = []
        self.assertEqual(ingest([sample])["rejected"], {"inconsistent": 1})

    def test_pytest_without_a_baseline_retains_failures_but_has_no_comparison(self):
        sample = pytest_sample()
        sample["context"]["baseline_distance"] = None
        cold = dict(inputs={}, baseline="no trusted historical baseline", expand=True, expand_reason="no_baseline")
        sample["plan"].update(**cold, baseline_tests=None, selected=[])
        sample["report"].update(**cold, selected=["id1", "id2"], new_tests=None, omitted_observed_failures=None)
        sample["receipts"]["tests"]["id2"]["teardown"] = "failed"
        sample["receipts"]["exit_code"] = 1
        row = self.record(sample)
        self.assertEqual(row["failures"], [hashlib.sha256(b"id2").hexdigest()])
        self.assertIsNone(row["planned_before_run"])
        self.assertIsNone(row["omitted_failures"])

    def test_red_playwright_preserves_hashes_and_pre_expansion_omission(self):
        sample = playwright_sample()
        row = self.record(sample)
        self.assertEqual(row["failures"], [B])
        self.assertIsNone(row["observed_ids"])
        self.assertEqual(row["timings"]["full_run_source"], "observer")
        sample["report"].update(selected=[A, B], expand_reason="runner_version_changed")
        row = self.record(sample)
        self.assertEqual(row["planned_before_run"], [A])
        self.assertEqual(row["omitted_failures"], [B])
        self.assertEqual(row["observed_ids"], [A, B])
        sample["report"].update(planned_before_run=None, omitted_failures=[])
        self.assertEqual(ingest([sample])["rejected"], {"inconsistent": 1})

    def test_cold_playwright_distinguishes_native_zero_from_no_comparison(self):
        sample = playwright_sample()
        sample["context"]["baseline_distance"] = None
        sample["report"].update(
            baseline_commit=None,
            omitted_failures=[],
            selected=[A, B],
            planned_before_run=None,
            expand_reason="no_baseline",
            new_cases=None,
        )
        row = self.record(sample)
        self.assertEqual(row["native_omitted_failures"], [])
        self.assertIsNone(row["omitted_failures"])

    def test_optional_inventory_must_include_every_selected_and_failed_case(self):
        sample = playwright_sample()
        for inventory in ([A], [A, "c" * 64], ["c" * 64, B], [A, B, "c" * 64]):
            sample["observed_ids"] = inventory
            self.assertEqual(ingest([sample])["rejected"], {"inconsistent": 1})
        sample["observed_ids"] = [B, A]
        self.assertEqual(self.record(sample)["observed_ids"], [A, B])

    def test_conflicting_duplicates_are_all_rejected_but_retries_are_retained(self):
        conflict, retry = playwright_sample(), playwright_sample()
        conflict["report"].update(exit_code=0, failures=[], omitted_failures=[])
        retry["context"]["attempt"] = 2
        samples = [playwright_sample(), conflict, retry, conflict, pytest_sample()]
        result = ingest(samples)
        self.assertEqual(result, ingest(reversed(samples)))
        self.assertEqual(result["rejected"], {"duplicate": 3})
        self.assertEqual([(r["runner"], r["attempt"]) for r in result["records"]], [("pytest", 1), ("playwright", 2)])

    def test_invalid_records_are_counted_without_echoing_input(self):
        bad = [
            (pytest_sample, "report", "schema", 2, "unsupported_schema"),
            (pytest_sample, "receipts", "schema", True, "unsupported_schema"),
            (pytest_sample, "plan", "planning_seconds", 5, "inconsistent"),
            (pytest_sample, "plan", "selected", ["id4"], "inconsistent"),
            (pytest_sample, "receipts", "collections", [["id1"]], "inconsistent"),
            (pytest_sample, "receipts", "exit_code", 1, "inconsistent"),
            (pytest_sample, "report", "observed_tests", True, "malformed"),
            (pytest_sample, "report", "opaque_tests", 3, "inconsistent"),
            (pytest_sample, "context", "baseline_distance", 0, "inconsistent"),
            (pytest_sample, "context", "engine_sha256", "9" * 64, "inconsistent"),
            (playwright_sample, "report", "runner", "other", "unsupported_runner"),
            (playwright_sample, "report", "narrowed", ["argv"], "narrowed_run"),
            (playwright_sample, "report", "omitted_failures", [], "inconsistent"),
            (playwright_sample, "report", "new_cases", 2, "inconsistent"),
            (playwright_sample, "report", "selected", [A, A], "malformed"),
            (playwright_sample, "report", "selected", ["excluded"], "malformed"),
            (playwright_sample, "report", "expand_reason", "excluded", "malformed"),
            (playwright_sample, "report", "planning_seconds", float("nan"), "malformed"),
            (playwright_sample, "context", "change_kinds", ["excluded"], "malformed"),
        ]
        for factory, part, key, value, reason in bad:
            with self.subTest(part=part, key=key):
                sample = factory()
                sample[part][key] = value
                result = ingest([sample])
                self.assertEqual(result["records"], [])
                self.assertEqual(result["rejected"], {reason: 1})
        self.assertEqual(ingest([None, {}, []])["rejected"], {"malformed": 3})

    def test_bad_collections_do_not_abort_a_batch(self):
        samples = []
        for value in ([], {}, 1, None, [["id1"], {}], ["id1", "id2"], [[]]):
            sample = pytest_sample()
            sample["receipts"]["collections"] = value
            samples.append(sample)
        result = ingest([*samples, pytest_sample()])
        self.assertEqual(result["rejected"], {"malformed": len(samples)})
        self.assertEqual(len(result["records"]), 1)
