"""Offline checks for a fixed-inventory Playwright pilot. Never launches a runner."""

from e2e import BASELINE_SCHEMA, REPORT_SCHEMA, digest


def _require(condition):
    if not condition:
        raise ValueError("inconclusive Playwright pilot")


def _inventory(receipt, version, *, listing):
    _require(receipt["globalError"] is False and receipt["version"] == version)
    cases = {}
    for case in receipt["cases"]:
        identity = case["id"]
        node = digest(identity)
        _require(isinstance(identity, str) and identity and node not in cases)
        attempts = case["attempts"]
        if listing:
            _require(attempts == [])
        else:
            _require(isinstance(attempts, list) and attempts and set(attempts) <= {"passed", "failed", "timedOut"})
            _require(case["expected"] in {"passed", "failed"})
            matches = [result == case["expected"] for result in attempts]
            outcome = "expected" if all(matches) else "flaky" if any(matches) else "unexpected"
            _require(case["outcome"] == outcome)
        cases[node] = case
    status = "failed" if not listing and any(c["outcome"] == "unexpected" for c in cases.values()) else "passed"
    _require(cases and receipt["status"] == status)
    return cases


def check_lists(baseline, selected, full_list, selected_list):
    """Call before the additional subset trial. Any exception means run only the full control."""
    _require(baseline["schema"] == BASELINE_SCHEMA and baseline["runner"] == "playwright")
    full = _inventory(full_list, baseline["version"], listing=True)
    subset = _inventory(selected_list, baseline["version"], listing=True)
    _require(full.keys() == baseline["cases"].keys() == baseline["evidence"]["tests"].keys())
    _require(len(subset) == len(selected) and subset.keys() == set(selected) < full.keys())
    for node, case in full.items():
        old = baseline["cases"][node]
        _require((case["group"], case["project"]) == (old["group"], old["project"]))
        if node in subset:
            _require(case == subset[node])
    return full


def _stats(cases):
    return {
        "cases": len(cases),
        "retries": sum(len(c["attempts"]) - 1 for c in cases.values()),
        "unexpected_passes": sum(c["expected"] == "failed" and "passed" in c["attempts"] for c in cases.values()),
        "unexpected": sum(c["outcome"] == "unexpected" for c in cases.values()),
    }


def compare_pair(baseline, selected, full_list, selected_list, subset, control, report, *, head, resets_verified):
    """Compare two captured reporter receipts against the full control's observation.

    The private pilot driver verifies independent resets, pins and setup before calling.
    No case names, assertions or application data are returned.
    """
    try:
        _require(resets_verified is True)
        inventory = check_lists(baseline, selected, full_list, selected_list)
        a = _inventory(subset, baseline["version"], listing=False)
        b = _inventory(control, baseline["version"], listing=False)
        _require(a.keys() == set(selected) and b.keys() == baseline["cases"].keys())
        for observed in (a, b):
            for node, case in observed.items():
                _require(all(case[key] == inventory[node][key] for key in ("project", "group", "expected")))
        _require(report["schema"] == REPORT_SCHEMA and report["runner"] == "playwright")
        _require(report["complete"] is True and report["expand_reason"] is None)
        _require(report["narrowed"] == [] and report["not_run"] == 0 and report["observed"] == len(b))
        _require(isinstance(head, str) and head and report["commit"] == head)
        _require(baseline["commit"] and report["baseline_commit"] == baseline["commit"])
        _require(sorted(report["planned_before_run"]) == sorted(report["selected"]) == sorted(a))
        failures = {k for k, case in b.items() if case["outcome"] == "unexpected"}
        _require(type(report["exit_code"]) is int and report["exit_code"] == int(bool(failures)))
        omitted = failures - a.keys()
        _require(sorted(report["failures"]) == sorted(failures))
        _require(sorted(report["omitted_failures"]) == sorted(omitted))
        differences = sum(a[k] != b[k] for k in a)
    except (AttributeError, KeyError, TypeError, ValueError):
        return {"verdict": "inconclusive", "omitted_failures": None}
    return {
        "verdict": "disagreement" if differences or omitted else "agreement",
        "subset": _stats(a),
        "full": _stats(b),
        "different_selected_cases": differences,
        "omitted_failures": len(omitted),
    }
