"""End-to-end tests with synthetic schema 1 batches."""

import json
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_observation import A, B, ingest, playwright_sample, pytest_sample

ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "target/debug/diffprowl"


class Report(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)

    def write(self, name, batch):
        (self.directory / name).write_text(json.dumps(batch))

    def cli(self, *args, status=0):
        result = subprocess.run([CLI, "report", self.directory, *args], capture_output=True, text=True)
        self.assertEqual(result.returncode, status, result.stderr)
        if status:
            self.assertEqual(result.stdout, "")
            self.assertEqual(result.stderr, "Invalid observation input or I/O error\n")
        return result.stdout

    def test_empty(self):
        self.assertEqual(
            self.cli("--format", "markdown"),
            """# CI observations

Groups overlap by change kind. Counts describe cases, not CPU use.
Conflicting attempts excluded: 0. Import rejections: {}.

## Totals

- Attempts: 0, PRs: 0, baseline-backed: 0
- Selected/observed: 0/0, expanded: 0 (unknown)
- Expansion causes: none
- Red: 0, incomplete: 0, comparable: 0, unknown: 0
- Comparable bounded plans: 0, with failures: 0
- Missed cases: 0, attempts with misses: 0

| Seconds | n | p50 | p95 |
|---|---:|---:|---:|
| Planning | 0 | — | — |
| Observer export | 0 | — | — |
| Execution | 0 | — | — |
""",
        )

    def test_ignores_json_named_subdirectory(self):
        self.write("batch.json", ingest([pytest_sample()]))
        (self.directory / "archive.json").mkdir()
        self.write("archive.json/invalid.json", {})
        self.assertEqual(json.loads(self.cli())["totals"]["attempts"], 1)

    def test_shuffled_batches_and_retries(self):
        first = playwright_sample()
        first["report"].update(selected=[A, B], expand_reason="collection_changed")
        retry = playwright_sample()
        retry["context"].update(attempt=2)
        retry["report"].update(
            complete=False,
            exit_code=2,
            expand_reason="incomplete_run",
            planned_before_run=None,
            selected=[A, B],
            omitted_failures=None,
            new_cases=None,
            planning_seconds=None,
            full_run_seconds=None,
        )
        cold = playwright_sample()
        cold["context"].update(run_id=43, baseline_distance=None)
        cold["report"].update(
            baseline_commit=None,
            expand_reason="no_baseline",
            planned_before_run=None,
            selected=[A, B],
            omitted_failures=[],
            new_cases=None,
            planning_seconds=0,
            full_run_seconds=20,
        )
        batch = dict(ingest([first, retry]), lane="demo", version="v1")
        other = dict(ingest([cold]), lane="demo", version="v2")
        self.write("a.json", batch)
        self.write("b.json", other)
        self.write("copy.json", batch)
        raw = self.cli()
        md = self.cli("--format", "markdown")
        batch["records"].reverse()
        self.write("a.json", other)
        self.write("b.json", batch)
        self.assertEqual(raw, self.cli())
        self.assertEqual(md, self.cli("--format", "markdown"))
        self.assertNotIn(B, raw + md)
        data = json.loads(raw)
        self.assertEqual(
            data["totals"],
            dict(
                attempts=3,
                prs=1,
                baseline_backed=2,
                selected=6,
                observed=6,
                expanded=3,
                expansion_rate=1,
                causes=[dict(reason=k, attempts=1) for k in ("collection_changed", "incomplete_run", "no_baseline")],
                red=3,
                incomplete=1,
                comparable=1,
                unknown=2,
                bounded_comparable=1,
                bounded_with_failures=1,
                missed_cases=1,
                missed_attempts=1,
                timings=dict(
                    planning_seconds=dict(n=2, p50=0, p95=0.3),
                    export_seconds=dict(n=0, p50=None, p95=None),
                    full_run_seconds=dict(n=2, p50=10, p95=20),
                ),
            ),
        )
        self.assertEqual(
            [(g["version"], g["change_kind"], g["attempts"]) for g in data["groups"]],
            [("v1", "source", 2), ("v1", "test", 2), ("v2", "source", 1), ("v2", "test", 1)],
        )
        hits = json.loads(self.cli("--case-hash", B))["lookup"]
        self.assertEqual([h["outcome"] for h in hits], ["miss", "unknown", "unknown"])

    def test_pytest_and_conflicting_reimports(self):
        batch = ingest([pytest_sample()])
        self.write("a.json", batch)
        totals = json.loads(self.cli())["totals"]
        self.assertEqual(totals["timings"]["export_seconds"], dict(n=1, p50=0.2, p95=0.2))
        self.assertEqual(totals["selected"], 1)
        batch["records"][0]["engine_sha256"] = A
        self.write("b.json", batch)
        self.write("c.json", batch)
        data = json.loads(self.cli())
        self.assertEqual(data["conflicting_attempts"], 1)
        self.assertEqual(data["totals"]["attempts"], 0)

    def test_invalid_fails_without_echo(self):
        batch = ingest([playwright_sample()])
        for key, value in (("schema", 2), ("expand_reason", "private input"), ("omitted_failures", [])):
            self.write("private.json", dict(batch, records=[dict(batch["records"][0], **{key: value})]))
            self.cli(status=2)

    def test_digest_drift_and_lane_boundaries(self):
        for i in range(4):
            sample = playwright_sample()
            sample["context"].update(run_id=42 + i)
            if i == 1:
                sample["context"]["engine_sha256"] = A
            if i == 2:
                sample["context"]["scope_sha256"] = B
            self.write(f"{i}.json", dict(ingest([sample]), lane="other" if i == 3 else "demo"))
        data = json.loads(self.cli())
        self.assertEqual(len(data["groups"]), 8)
        self.assertEqual(data["totals"]["attempts"], 4)

    def test_bounded_pytest_reconciles_new_and_departed_cases(self):
        batch = ingest([pytest_sample()])
        (row,) = batch["records"]
        row.update(
            planned_before_run=["c" * 64],
            observed_ids=[A, B],
            selected=[B],
            new_tests=1,
            exit_code=1,
            failures=[A, B],
            native_omitted_failures=[A],
            omitted_failures=[A, B],
        )
        self.write("bounded.json", batch)
        totals = json.loads(self.cli())["totals"]
        self.assertEqual((totals["expanded"], totals["selected"], totals["missed_cases"]), (0, 1, 2))
        self.assertEqual(json.loads(self.cli("--case-hash", B))["lookup"][0]["outcome"], "miss")
        for change in (
            {"new_tests": 0},
            {"planned_before_run": [A], "omitted_failures": [B]},
            {"native_omitted_failures": []},
            {"omitted_failures": [A]},
        ):
            self.write("bounded.json", dict(batch, records=[row | change]))
            self.cli(status=2)

    def test_pytest_drift_preserves_original_miss(self):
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
        self.write("drift.json", ingest([sample]))
        totals = json.loads(self.cli())["totals"]
        self.assertEqual((totals["missed_cases"], totals["selected"], totals["observed"]), (1, 3, 3))
