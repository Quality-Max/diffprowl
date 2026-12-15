"""Worked protocol 1 examples with synthetic seconds only."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from paired_costs import DIFFERENCES, analyze


def cost(cpu, wall):
    return {"cpu_seconds": cpu, "wall_seconds": wall}


def study(plans=("bounded",), positions=(1,)):
    return dict(
        schema=1,
        plans=list(plans),
        initial_profile=cost(8, 4),
        refreshes=[cost(2, 1)],
        other_actual=cost(15, 7),
        pairs=[
            dict(
                position=i,
                first="trial" if (index + repeat) % 2 else "full",
                differences=dict.fromkeys(DIFFERENCES, 0),
                full=cost(100, 25),
                trial=cost(40, 20),
                preparation=cost(5, 2),
            )
            for index, i in enumerate(positions)
            for repeat in range(3)
        ],
    )


class PairedCosts(unittest.TestCase):
    def test_cpu_profit_and_wall_loss_are_distinct_from_actual_cost(self):
        result = analyze(study())
        self.assertEqual(result["actual_experiment"], cost(450, 148))
        cpu, wall = (result["projected"][m] for m in ("cpu_seconds", "wall_seconds"))
        self.assertEqual(cpu["sampled_net_seconds"], 45)
        self.assertEqual(cpu["break_even_shared_per_pr_seconds"], 55)
        self.assertTrue(cpu["cohort_break_even"])
        self.assertEqual(wall["sampled_net_seconds"], -2)
        self.assertFalse(wall["cohort_break_even"])
        self.assertEqual(result["refresh_count"], 1)

    def test_median_of_paired_differences_and_exact_break_even(self):
        data = study()
        for pair, full, trial in zip(data["pairs"], (100, 50, 90), (85, 10, 86)):
            pair["full"]["cpu_seconds"] = full
            pair["trial"]["cpu_seconds"] = trial
        result = analyze(data)
        self.assertEqual(result["paired_net_seconds"][0]["cpu_seconds"], dict(min=-11, median=0, max=25))
        self.assertTrue(result["projected"]["cpu_seconds"]["sampled_break_even"])

    def test_decimal_break_even_preserves_a_small_real_loss(self):
        data = study()
        data["initial_profile"] = cost(0, 0.1)
        data["refreshes"] = [cost(0, 0.2)]
        for pair in data["pairs"]:
            pair["full"] = cost(60.3, 60.3)
            pair["trial"] = cost(60, 60)
            pair["preparation"] = cost(0.3, 0)
        result = analyze(data)
        for metric in ("cpu_seconds", "wall_seconds"):
            summary = result["projected"][metric]
            self.assertEqual(summary["sampled_net_seconds"], 0)
            self.assertTrue(summary["sampled_break_even"])
            self.assertTrue(summary["cohort_break_even"])
        for pair in data["pairs"]:
            pair["preparation"]["cpu_seconds"] = 0.300000000000001
        loss = analyze(data)["projected"]["cpu_seconds"]
        self.assertLess(loss["sampled_net_seconds"], 0)
        self.assertFalse(loss["sampled_break_even"])

    def test_cli_preserves_decimal_precision_from_ledger(self):
        data = study()
        for pair in data["pairs"]:
            pair["full"]["cpu_seconds"] = 55.0
        # A float parser would round this full cost up to the break-even point.
        with tempfile.TemporaryDirectory() as folder:
            ledger = Path(folder) / "study.json"
            ledger.write_text(json.dumps(data).replace("55.0", "54.999999999999999"))
            output = subprocess.check_output([sys.executable, Path(__file__).with_name("paired_costs.py"), ledger])
        summary = json.loads(output)["projected"]["cpu_seconds"]
        self.assertEqual(summary["sampled_net_seconds"], -1e-15)
        self.assertFalse(summary["sampled_break_even"])

    def test_all_fallbacks_charge_full_and_preparation_but_never_audit(self):
        data = study(["full"] * 5, (1, 5))
        for pair in data["pairs"]:
            pair["trial"] = cost(110, 30)
        result = analyze(data)
        self.assertEqual(result["actual_experiment"], cost(1305, 349))
        self.assertEqual(result["audit_positions"], [])
        cpu = result["projected"]["cpu_seconds"]
        self.assertEqual(cpu["sampled_net_seconds"], -14)
        self.assertEqual(cpu["break_even_shared_per_pr_seconds"], -5)
        self.assertFalse(cpu["sampled_break_even"])
        self.assertIsNone(cpu["cohort_break_even"])

    def test_audit_counts_all_bounded_plans_and_adds_a_full_run(self):
        result = analyze(study(["bounded"] * 5, (1, 5)))
        self.assertEqual(result["audit_positions"], [5])
        self.assertEqual([r["cpu_seconds"]["median"] for r in result["paired_net_seconds"]], [53, -47])
        self.assertIsNone(result["projected"]["cpu_seconds"]["cohort_break_even"])
        mixed = analyze(study(["full"] + ["bounded"] * 5, (1, 5)))
        self.assertEqual(mixed["audit_positions"], [6])

    def test_missing_time_or_publication_count_is_unknown(self):
        data = study()
        data["pairs"][1]["trial"]["cpu_seconds"] = None
        result = analyze(data)
        self.assertIsNone(result["actual_experiment"]["cpu_seconds"])
        self.assertIsNone(result["projected"]["cpu_seconds"]["sampled_break_even"])
        self.assertEqual(result["projected"]["wall_seconds"]["sampled_net_seconds"], -2)
        data["refreshes"] = None
        self.assertIsNone(analyze(data)["projected"]["wall_seconds"]["sampled_net_seconds"])

    def test_keep_inconclusive_costs_and_do_not_replace_unavailable_positions(self):
        data = study(["bounded"] * 11)
        data["pairs"][1]["differences"]["phase_disagreements"] = 1
        data["pairs"][2]["differences"] = None
        result = analyze(data)
        self.assertEqual(result["actual_experiment"]["cpu_seconds"], 450)
        rows = result["paired_net_seconds"]
        self.assertEqual([r["repeats"] for r in rows], [3, 0, 0])
        self.assertEqual(rows[0]["matched"], 1)
        self.assertEqual(rows[0]["inconclusive"], 1)
        self.assertEqual(rows[0]["observed_differences"]["phase_disagreements"], 1)
        self.assertIsNone(rows[1]["observed_differences"])
        self.assertEqual(rows[0]["wall_seconds"]["unknown"], "inconclusive_or_disagreement")
        self.assertIsNone(result["projected"]["cpu_seconds"]["sampled_break_even"])

    def test_refuse_unregistered_slots_wrong_order_and_invalid_numbers(self):
        for key, value in (
            ("position", 2),
            ("first", "trial"),
            ("trial", cost(-1, 1)),
            ("full", cost(1, float("nan"))),
        ):
            data = study(["bounded"] * 5)
            data["pairs"][0][key] = value
            with self.assertRaises(ValueError):
                analyze(data)

    def test_cli_omits_private_fields_and_rejects_bad_schema_without_echo(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = Path(folder) / "study.json"
            command = [sys.executable, Path(__file__).with_name("paired_costs.py"), ledger]
            for schema, code in ((1, 0), (2, 2)):
                ledger.write_text(json.dumps(study() | {"schema": schema, "private": "do-not-export"}))
                proc = subprocess.run(command, capture_output=True, text=True)
                self.assertEqual(proc.returncode, code)
                self.assertNotIn("do-not-export", proc.stdout + proc.stderr)
                if code == 0:
                    self.assertEqual(json.loads(proc.stdout), analyze(study()))


if __name__ == "__main__":
    unittest.main()
