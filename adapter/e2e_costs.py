"""Offline cost model for private Playwright pairs. See docs/e2e-costs.md."""

import argparse
from decimal import Decimal
import json
from pathlib import Path

from paired_costs import METRICS, estimate, report_seconds, require, seconds, total

COHORT = 30
OVERHEAD = ("planning", "retrieval", "observer", "transfer", "cold_start")
DIFFERENCES = {"omitted", "only_full", "only_trial", "skips", "retries", "attempts", "outcomes"}
LANE = ("environment_hash", "workers", "config", "project")
PINS = ("commit", "baseline_commit", "baseline_hash", "inventory_hash", "observation_hash", "version", "list_hash")


def cost(value):
    """Missing costs stay unknown. Reject negative or nonfinite measurements."""
    if value is None:
        value = {}
    require(isinstance(value, dict))
    result = {key: value.get(key) for key in METRICS}
    for key in METRICS:
        seconds(result, key)
    return result


def same_cases(arm, expected):
    cases = arm["cases"]
    require(cases.keys() == expected.keys())
    failed = False
    for node, case in cases.items():
        require(case["project"] == expected[node])
        attempts = case["attempts"]
        require(isinstance(attempts, list) and case["expected"] in ("passed", "failed", "skipped"))
        if case["outcome"] == "skipped":
            require(
                (attempts and set(attempts) == {"skipped"})
                or (case["expected"] == "skipped" and set(attempts) <= {"notRun", "skipped"})
            )
        else:
            require(attempts and set(attempts) <= {"passed", "failed", "timedOut"})
            matches = [a == case["expected"] for a in attempts]
            require(case["outcome"] == ("expected" if all(matches) else "flaky" if any(matches) else "unexpected"))
            failed |= case["outcome"] == "unexpected"
    require(type(arm["exit_code"]) is int and arm["exit_code"] == int(failed))
    return cases


def validate(entry, lane, resets):
    """Cross-check the receipt against independently frozen inputs and the raw arms."""
    receipt = entry["receipt"]
    require(
        type(receipt["schema"]) is int
        and receipt["schema"] == 1
        and receipt["verdict"] == "agreement"
        and receipt["unstable"] == []
    )
    require(type(receipt["workers"]) is int and all(receipt[k] == lane[k] for k in LANE))
    pins = receipt["pins"]
    require(all(pins[k] == entry["expected"][k] for k in PINS))
    require(pins["version"] == lane["version"] and pins["original_omissions"] == [])
    require(all(isinstance(pins[k], str) and pins[k] for k in PINS if k != "baseline_commit"))
    inventory = entry["inventory"]
    require(isinstance(inventory, dict) and inventory and all(isinstance(p, str) for p in inventory.values()))
    bounded = entry["plan"] == "bounded"
    selected = pins["selected"]
    require(isinstance(selected, list) and selected and len(set(selected)) == len(selected))
    require(sorted(entry["selected"]) == sorted(selected))
    require(pins["fallback"] == entry["fallback"])
    if bounded:
        require(pins["fallback"] is None and pins["baseline_commit"] and set(selected) < inventory.keys())
        require(sorted(selected) == sorted(pins["planned"]))
    else:
        require(isinstance(pins["fallback"], str) and pins["fallback"] and set(selected) == inventory.keys())
    require(len(receipt["pairs"]) == 3)
    previous = {}
    for pair, first in zip(receipt["pairs"], ("full", "trial", "full"), strict=True):
        diffs = pair["differences"]
        require(set(diffs) == DIFFERENCES and all(v == [] for v in diffs.values()))
        arms = pair["arms"]
        require(len(arms) == 2 and arms[0]["role"] == first and {a["role"] for a in arms} == {"full", "trial"})
        for arm in arms:
            role = arm["role"]
            subset = bounded and role == "trial"
            require(arm["mode"] == ("subset" if subset else "full"))
            token = arm["reset_hash"]
            require(isinstance(token, str) and token and token not in resets)
            resets.add(token)
            cases = same_cases(arm, {k: inventory[k] for k in selected} if subset else inventory)
            require(role not in previous or previous[role] == cases)
            previous[role] = cases
        require(all(previous["full"][k] == v for k, v in previous["trial"].items()))
        failures = sorted(k for k, c in previous["full"].items() if c["outcome"] == "unexpected")
        require(sorted(pins["original_failures"]) == failures)
        require(not any(c["outcome"] == "flaky" for c in previous["full"].values()))
        require(
            all(c["outcome"] not in ("unexpected", "flaky") for k, c in previous["full"].items() if k not in selected)
        )


def measurements(entry, metric):
    overhead = total([cost(entry.get(k)) for k in OVERHEAD], metric)
    experiment = seconds(cost(entry["receipt"].get("total")), metric)
    measured_sum = 0
    pairs = []
    for pair in entry["receipt"]["pairs"]:
        # The paired estimator charges preparation separately. Both arm totals
        # here already include it, so only incremental overhead remains.
        row = {"preparation": {metric: 0}}
        for arm in pair["arms"]:
            amount = cost(arm.get("total"))
            measured = seconds(amount, metric)
            parts = total([cost(arm.get(k)) for k in ("execution", "preparation")], metric)
            if measured is None or parts is None or measured < parts:
                return None
            measured_sum += measured
            row[arm["role"]] = amount
        pairs.append(row)
    if experiment is None or measured_sum > experiment or overhead is None:
        return None
    return pairs, overhead


def analyze(study):
    require(type(study["schema"]) is int and study["schema"] == 1)
    entries = study["entries"]
    require(isinstance(entries, list) and len(entries) <= COHORT)
    lane = study.get("lane") or {}
    refreshes = study.get("refreshes")
    require(refreshes is None or isinstance(refreshes, list))
    shared = [cost(study.get("initial_profile")), cost(study.get("publication")), *(cost(c) for c in refreshes or [])]
    actual = [cost(study.get("other_actual"))]
    rows, audits = [], []
    revisions, prs, resets = set(), set(), set()
    count = 0
    for i, entry in enumerate(entries, 1):
        require(entry["plan"] in ("bounded", "full"))
        bounded = entry["plan"] == "bounded"
        count += bounded
        audit = bounded and count % 5 == 0
        if audit:
            audits.append(i)
        receipt = entry.get("receipt") or {}
        actual.append(cost(receipt.get("total")))
        row = dict(position=i, bounded=bounded, audit=audit)
        rows.append(row)
        try:
            require(lane["environment_hash"] and type(lane["workers"]) is int and lane["workers"] > 0)
            revision, pr = entry["expected"]["commit"], entry["pr"]
            require(pr and revision not in revisions and pr not in prs)
            revisions.add(revision)
            prs.add(pr)
            validate(entry, lane, resets)
        except (ValueError, KeyError, TypeError, AttributeError):
            row["unknown"] = "incomplete_or_incomparable"
    projected = {}
    for metric in METRICS:
        target = seconds(cost(study.get("targets")), metric)
        shared_cost = total(shared, metric) if refreshes is not None else None
        share = None if shared_cost is None else shared_cost / COHORT
        medians = []
        for entry, row in zip(entries, rows, strict=True):
            measured = None if "unknown" in row else measurements(entry, metric)
            if measured is None or share is None:
                row[metric] = None
                continue
            pairs, overhead = measured
            summary = estimate(pairs, metric, row["bounded"], row["audit"], share + overhead)
            medians.append(summary["median"])
            row[metric] = {k: report_seconds(v) for k, v in summary.items()}
        net = sum(medians) if len(medians) == COHORT and total(actual, metric) is not None else None
        projected[metric] = dict(
            comparable_positions=len(medians),
            net_seconds=report_seconds(net),
            shared_seconds=report_seconds(shared_cost),
            break_even_shared_seconds=None if net is None else report_seconds(net + shared_cost),
            break_even=None if net is None else net >= 0,
            target_seconds=report_seconds(target),
            meets_target=None if net is None or target is None else net > 0 and net >= target,
        )
    decisions = [result["meets_target"] for result in projected.values()]
    return dict(
        schema=1,
        cohort_size=len(entries),
        audit_positions=audits,
        actual_experiment={m: report_seconds(total(actual, m)) for m in METRICS},
        projected=projected,
        paired_net_seconds=rows,
        cost_gate="unknown" if None in decisions else "pass" if all(decisions) else "fail",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    args = parser.parse_args()
    try:
        study = json.loads(args.ledger.read_bytes(), parse_float=Decimal)
        print(json.dumps(analyze(study), allow_nan=False, indent=2, sort_keys=True))
    except (OSError, ValueError, KeyError, AttributeError, TypeError, ArithmeticError, RecursionError):
        parser.exit(2, "Invalid or unreadable E2E cost ledger\n")


if __name__ == "__main__":
    main()
