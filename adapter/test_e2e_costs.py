import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest

from e2e_costs import analyze

ROOT = Path(__file__).resolve().parents[1]
ledger = runpy.run_path(str(ROOT / "examples/e2e_cost_ledger.py"))["ledger"]


class E2ECosts(unittest.TestCase):
    def setUp(self):
        self.study = ledger()
        self.entry = self.study["entries"][0]
        self.receipt = self.entry["receipt"]

    def test_positive_fallback_fifth_bounded_and_measured_totals(self):
        report = analyze(self.study)
        self.assertEqual(report["audit_positions"], [6, 11, 16, 21, 26])
        self.assertEqual(report["cost_gate"], "pass")
        self.assertEqual(report["actual_experiment"]["cpu_seconds"], 29 * 43 + 61 + 12)
        projection = report["projected"]["wall_seconds"]
        self.assertEqual(projection["net_seconds"], 29 * 6 - 50 - 30 - 30)
        self.assertEqual(projection["break_even_shared_seconds"], 94)
        rows = report["paired_net_seconds"]
        self.assertEqual([rows[i]["cpu_seconds"]["median"] for i in (0, 2, 5)], [4, -2, -6])
        self.assertNotIn("synthetic", json.dumps(report))

    def test_zero_and_loss(self):
        self.study["targets"] = dict(cpu_seconds=0, wall_seconds=0)
        self.study["publication"] = dict(cpu_seconds=74, wall_seconds=75)
        report = analyze(self.study)
        self.assertEqual(report["cost_gate"], "fail")
        cpu = report["projected"]["cpu_seconds"]
        self.assertTrue(cpu["break_even"])
        self.assertFalse(cpu["meets_target"])
        self.assertEqual(report["projected"]["wall_seconds"]["net_seconds"], -1)

    def test_paired_median_and_range(self):
        for pair, full, trial in zip(self.receipt["pairs"], [10, 12, 16], [7, 4, 12]):
            for arm in pair["arms"]:
                amount = full if arm["role"] == "full" else trial
                arm["total"]["cpu_seconds"] = amount
        self.receipt["total"]["cpu_seconds"] = 70
        self.assertEqual(analyze(self.study)["paired_net_seconds"][0]["cpu_seconds"], dict(min=1, median=2, max=6))

    def test_separate_targets_and_missing_costs(self):
        self.study["targets"]["wall_seconds"] = 65
        self.assertEqual(analyze(self.study)["cost_gate"], "fail")
        del self.entry["observer"]["wall_seconds"]
        report = analyze(self.study)
        self.assertEqual(report["cost_gate"], "unknown")
        self.assertIsNone(report["projected"]["wall_seconds"]["net_seconds"])
        self.assertTrue(report["projected"]["cpu_seconds"]["meets_target"])

    def test_decimal_break_even_and_independent_measured_cost(self):
        for entry in self.study["entries"]:
            entry["planning"]["wall_seconds"] = 0.1
        self.study["publication"]["wall_seconds"] = 77
        report = analyze(self.study)
        self.assertEqual(report["projected"]["wall_seconds"]["net_seconds"], 0)
        self.assertEqual(report["actual_experiment"]["wall_seconds"], 1320)
        self.assertFalse(report["projected"]["wall_seconds"]["meets_target"])

    def test_incomplete_or_incomparable(self):
        for mutation in (
            lambda s, e, r: s["entries"].pop(),
            lambda s, e, r: s.update(refreshes=None),
            lambda s, e, r: s.pop("other_actual"),
            lambda s, e, r: r["pins"].update(original_failures=["synthetic-a"]),
            lambda s, e, r: r.pop("total"),
            lambda s, e, r: r["total"].update(cpu_seconds=1),
            lambda s, e, r: e.pop("retrieval"),
            lambda s, e, r: r["pins"].update(commit="other"),
            lambda s, e, r: r.update(environment_hash="other"),
            lambda s, e, r: r.update(workers=2),
            lambda s, e, r: r["pairs"].pop(),
            lambda s, e, r: r.update(unstable=["x"]),
            lambda s, e, r: r["pairs"][0]["differences"].update(omitted=["x"]),
            lambda s, e, r: r["pairs"][0]["arms"][0]["cases"].pop("synthetic-b"),
            lambda s, e, r: r["pairs"][0]["arms"][0].update(reset_hash="reset-1-0-trial"),
            lambda s, e, r: r["pairs"][1]["arms"][0].update(mode="full"),
            lambda s, e, r: r["pairs"][0]["arms"][1]["cases"]["synthetic-a"].update(project="other"),
            lambda s, e, r: r["pairs"][0]["arms"][1].pop("total"),
            lambda s, e, r: e.update(pr=2),
            lambda s, e, r: r.update(verdict="inconclusive"),
        ):
            with self.subTest(line=mutation.__code__.co_firstlineno):
                study = ledger()
                entry = study["entries"][0]
                mutation(study, entry, entry["receipt"])
                result = analyze(study)
                self.assertEqual(result["cost_gate"], "unknown")
                self.assertIsNone(result["projected"]["cpu_seconds"]["break_even"])

    def test_cli_redacts_input_and_rejects_negative_cost(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "secret-ledger"
            self.entry["transfer"]["cpu_seconds"] = -1
            path.write_text(json.dumps(self.study))
            result = subprocess.run([sys.executable, ROOT / "adapter/e2e_costs.py", path], capture_output=True)
            self.assertEqual(result.returncode, 2)
            self.assertNotIn(b"secret", result.stderr)
            self.assertEqual(result.stdout, b"")
