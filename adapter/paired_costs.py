"""Offline protocol 1 paired costs. See docs/paired-costs.md for the private input contract."""

import argparse
from decimal import Decimal
from fractions import Fraction
import json
import math
from pathlib import Path
from statistics import median

POSITIONS = (1, 5, 11, 17, 24, 30)
METRICS = ("cpu_seconds", "wall_seconds")
DIFFERENCES = ("omissions", "missing_failures", "extra_failures", "phase_disagreements", "skip_differences", "flaky")


def require(ok):
    if not ok:
        raise ValueError("invalid paired study")


def seconds(cost, metric):
    value = cost[metric]
    if value is None:
        return None
    require(type(value) in (float, int, Decimal) and math.isfinite(value) and (value == 0 or float(value) > 0))
    # Keep decimal timings and per-PR shares exact until the break-even decision.
    return Fraction(str(value) if type(value) is float else value)


def total(costs, metric):
    values = [seconds(cost, metric) for cost in costs]
    return None if None in values else sum(values)


def report_seconds(value):
    return None if value is None else float(value)


def matched(pair):
    differences = pair["differences"]
    if differences is None:
        return False
    require(set(differences) == set(DIFFERENCES))
    require(all(type(n) is int and n >= 0 for n in differences.values()))
    return not any(differences.values())


def estimate(pairs, metric, bounded, audit, share):
    """Use paired differences, never the difference of two independent medians."""
    savings = []
    for pair in pairs:
        full, trial, prep = (seconds(pair[k], metric) for k in ("full", "trial", "preparation"))
        if None in (full, trial, prep, share):
            return {"unknown": "missing_measurement"}
        execution = trial if bounded else full
        savings.append(full - execution - prep - (full if audit else 0) - share)
    return dict(min=min(savings), median=median(savings), max=max(savings))


def analyze(study):
    """Return sanitized summaries without run, revision or test identifiers."""
    require(type(study["schema"]) is int and study["schema"] == 1)
    plans = study["plans"]
    require(isinstance(plans, list) and 1 <= len(plans) <= 30)
    require(all(plan in ("bounded", "full") for plan in plans))
    slots = {i: [] for i in POSITIONS if i <= len(plans)}
    actual = [study["other_actual"]]
    require(isinstance(study["pairs"], list))
    for index, pair in enumerate(study["pairs"]):
        position = pair["position"]
        require(type(position) is int and position in slots)
        repeats = slots[position]
        require(len(repeats) < 3 and pair["first"] == ("trial" if index % 2 else "full"))
        repeats.append(pair)
        # Both real arms are charged, even when the policy would fall back.
        actual.extend((pair["full"], pair["trial"], pair["preparation"]))

    refreshes = study["refreshes"]
    require(isinstance(refreshes, list) or refreshes is None)
    projected = {}
    for metric in METRICS:
        shared = total([study["initial_profile"], *(refreshes or [])], metric)
        share = None if refreshes is None or shared is None else shared / len(plans)
        projected[metric] = {"shared_per_pr": share}

    results = []
    bounded_count = 0
    audits = []
    for i, plan in enumerate(plans, 1):
        bounded = plan == "bounded"
        bounded_count += bounded
        audit = bounded and bounded_count % 5 == 0
        if audit:
            audits.append(i)
        if i not in slots:
            continue
        pairs = slots[i]
        matches = [matched(p) for p in pairs]
        row = dict(position=i, bounded=bounded, audit=audit, repeats=len(pairs), matched=sum(matches))
        observed = [p["differences"] for p in pairs if p["differences"] is not None]
        row["inconclusive"] = len(pairs) - len(observed)
        row["observed_differences"] = {key: sum(d[key] for d in observed) for key in DIFFERENCES} if observed else None
        for metric in METRICS:
            if not all(matches):
                result = {"unknown": "inconclusive_or_disagreement"}
            elif len(pairs) != 3:
                result = {"unknown": "missing_repeats"}
            else:
                result = estimate(pairs, metric, bounded, audit, projected[metric]["shared_per_pr"])
            row[metric] = result
        results.append(row)

    for metric, summary in projected.items():
        values = [row[metric]["median"] for row in results if "median" in row[metric]]
        net = sum(values) if len(values) == len(slots) else None
        share = summary["shared_per_pr"]
        summary.update(
            shared_per_pr=report_seconds(share),
            measured_positions=len(values),
            sampled_net_seconds=report_seconds(net),
            break_even_shared_per_pr_seconds=None if net is None else float(share + net / len(slots)),
            sampled_break_even=None if net is None else net >= 0,
            cohort_break_even=None if len(slots) != len(plans) or net is None else net >= 0,
        )
        for row in results:
            if "median" in row[metric]:
                row[metric] = {key: float(value) for key, value in row[metric].items()}
    return dict(
        schema=1,
        cohort_size=len(plans),
        audit_positions=audits,
        refresh_count=None if refreshes is None else len(refreshes),
        actual_experiment={metric: report_seconds(total(actual, metric)) for metric in METRICS},
        projected=projected,
        paired_net_seconds=results,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ledger", type=Path)
    args = parser.parse_args()
    try:
        result = analyze(json.loads(args.ledger.read_bytes(), parse_float=Decimal))
        print(json.dumps(result, sort_keys=True, indent=2, allow_nan=False))
    except (OSError, KeyError, ValueError, TypeError, AttributeError, ArithmeticError, RecursionError):
        parser.exit(2, "Invalid or unreadable paired study\n")


if __name__ == "__main__":
    main()
