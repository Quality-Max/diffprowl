"""Normalize private, decoded CI observer artifacts. See docs/ci-observation.md."""

from collections import Counter
import hashlib
import math
import re

SCHEMA = 1
CHANGE_KINDS = {"source", "test", "helper", "fixture", "docs", "config", "dependency", "refactor", "other"}
EXPANSIONS = {
    "no_baseline",
    "empty_baseline",
    "shared_input_changed",
    "evidence_expired",
    "removed_module",
    "removed_external_input",
    "inventory_changed",
    "transport_fallback",
    "incomplete_run",
    "collection_changed",
    "unrecognized_config",
    "unresolved_config_import",
    "unresolved_setup_import",
    "unrecognized_global_setup",
    "unreadable_baseline",
    "baseline_schema_unsupported",
    "incompatible_baseline",
    "baseline_commit_unavailable",
    "baseline_ancestry_unverifiable",
    "unverified_inputs",
    "undeclared_external_input",
    "missing_external_input",
    "inputs_changed_during_run",
    "unknown_consumer",
    "planner_unavailable",
    "runner_version_changed",
    "observer_unavailable",
}


class Rejected(Exception):
    """Only fixed reason codes may leave ingestion."""


def require(condition, reason="malformed"):
    if not condition:
        raise Rejected(reason)


def count(value, minimum=0):
    require(type(value) is int and value >= minimum)
    return value


def seconds(value):
    if value is not None:
        require(type(value) in (float, int) and math.isfinite(value) and value >= 0)
    return value


def digest(value):
    require(re.fullmatch("[0-9a-f]{64}", value))
    return value


def cases(values):
    require(isinstance(values, list) and all(isinstance(item, str) and item for item in values))
    unique = set(values)
    require(len(unique) == len(values))
    return unique


def hashes(nodes):
    return sorted(hashlib.sha256(node.encode()).hexdigest() for node in nodes)


def pytest_fields(sample, report, selected):
    from pytest_observer import complete_inventory

    require(report.get("mode") == "observation")
    plan, receipts = sample["plan"], sample["receipts"]
    require(type(receipts["schema"]) is int and receipts["schema"] == 3, "unsupported_schema")
    require(report["engine_sha256"] == sample["context"]["engine_sha256"], "inconsistent")
    require(report["inputs"] == plan["inputs"] and report["baseline"] == plan["baseline"], "inconsistent")
    require(seconds(report["planning_seconds"]) == seconds(plan["planning_seconds"]) is not None, "inconsistent")
    require(count(report["tests_skipped_by_panthera"]) == count(report["reused_tests"]) == 0, "inconsistent")

    complete = report["complete"]
    tests = receipts["tests"]
    require(isinstance(tests, dict) and all(isinstance(phases, dict) for phases in tests.values()))
    collections = receipts["collections"]
    require(isinstance(collections, list) and all(isinstance(ids, list) for ids in collections))
    require(not complete or (collections and all(collections)))
    observed = cases(list(tests))
    require(count(report["observed_tests"]) == len(observed), "inconsistent")
    opaque = count(report["opaque_tests"])
    require(not complete or opaque <= len(observed), "inconsistent")
    require(not complete or complete_inventory(receipts), "inconsistent")
    failures = {node for node, phases in tests.items() if "failed" in phases.values()}

    baseline = plan["inputs"].get("baseline_commit")
    prior = cases(plan["baseline_tests"]) if baseline else set()
    require((plan["baseline_tests"] is None) == (baseline is None), "inconsistent")
    planned = cases(plan["selected"])
    require(planned <= prior and (not plan["expand"] or planned == prior), "inconsistent")
    require(type(plan["expand"]) is bool and (baseline or plan["expand"]), "inconsistent")
    new = len(observed - prior) if baseline else None
    if report["new_tests"] is not None:
        count(report["new_tests"])
    require(report["new_tests"] == new, "inconsistent")
    reason = plan.get("expand_reason") or ("transport_fallback" if plan.get("transport_fallback") else None)
    require(plan["expand"] == (reason is not None), "inconsistent")
    require(reason != "no_baseline" or baseline is None, "inconsistent")
    if not reason:
        if not complete:
            reason = "incomplete_run"
        elif observed != prior:
            reason = "collection_changed"
    require(report["expand_reason"] == reason and report["expand"] is bool(reason), "inconsistent")
    require(selected == (observed if reason else planned), "inconsistent")

    # The observer compares against the *final* plan. Inventory drift can expand it
    # after planning, masking a failure outside the original decision.
    native = report["omitted_observed_failures"]
    comparable = complete and baseline is not None
    require(cases(native) == failures - selected if comparable else native is None, "inconsistent")
    original = selected if plan["expand"] else planned
    elapsed = seconds(sample["context"].get("full_run_seconds"))
    inventory = hashes(observed)
    chosen = inventory if reason else hashes(selected)
    original_ids = None
    if not plan["expand"]:
        original_ids = hashes(planned) if reason else chosen
    return {
        "baseline_commit": baseline,
        "observed": len(observed),
        "observed_ids": inventory,
        "selected": chosen,
        "planned_before_run": original_ids,
        "new_tests": new,
        "opaque_tests": opaque,
        "not_run": None,
        "exit_code": receipts["exit_code"],
        "failures": hashes(failures),
        "native_omitted_failures": hashes(native) if comparable else None,
        "omitted_failures": hashes(failures - original) if comparable else None,
        "timings": {
            "planning_seconds": report["planning_seconds"],
            "export_seconds": seconds(report["export_seconds"]),
            "full_run_seconds": elapsed,
            "full_run_source": "ci" if elapsed is not None else None,
        },
    }


def playwright_fields(sample, report, selected):
    require(report["shadow_only"] is True)
    require(isinstance(report["narrowed"], list))
    require(not report["narrowed"], "narrowed_run")
    complete, baseline = report["complete"], report["baseline_commit"]
    reason = report["expand_reason"]
    incomplete = reason in {"observer_unavailable", "incomplete_run", "inputs_changed_during_run"}
    require(incomplete == (not complete), "inconsistent")
    require(reason != "no_baseline" or baseline is None, "inconsistent")
    observed = count(report["observed"])
    failures = cases(report["failures"])
    for node in failures | selected:
        digest(node)
    require(len(selected | failures) <= observed, "inconsistent")
    inventory = selected if len(selected) == observed else None
    if "observed_ids" in sample:
        inventory = cases(sample["observed_ids"])
        for node in inventory:
            digest(node)
        require(len(inventory) == observed and selected | failures <= inventory, "inconsistent")
    planned = report["planned_before_run"]
    # These are the only two expansions decided after the bounded plan.
    bounded = reason in {None, "collection_changed", "runner_version_changed"}
    require((planned is not None) == bounded, "inconsistent")
    if planned is not None:
        planned = cases(planned)
        require(complete and baseline and planned <= selected, "inconsistent")
    if reason:
        require(len(selected) == observed, "inconsistent")
    else:
        require(planned == selected, "inconsistent")
    native = report["omitted_failures"]
    expected = failures - (planned if planned is not None else selected)
    require(cases(native) == expected if complete else native is None, "inconsistent")
    require(count(report["not_run"]) + len(failures) <= observed, "inconsistent")
    new = report["new_cases"]
    require(count(new) <= observed if complete and baseline else new is None, "inconsistent")
    # The observer always adds each new case to a bounded plan.
    require(planned is None or new <= len(planned), "inconsistent")
    elapsed = seconds(report["full_run_seconds"])
    return {
        "baseline_commit": baseline,
        "observed": observed,
        "observed_ids": sorted(inventory) if inventory is not None else None,
        "selected": sorted(selected),
        "planned_before_run": sorted(planned) if planned is not None else None,
        "new_tests": new,
        "opaque_tests": None,
        "not_run": report["not_run"],
        "exit_code": report["exit_code"],
        "failures": sorted(failures),
        "native_omitted_failures": sorted(native) if complete else None,
        "omitted_failures": sorted(native) if complete and baseline else None,
        "timings": {
            "planning_seconds": seconds(report["planning_seconds"]),
            "export_seconds": None,
            "full_run_seconds": elapsed,
            "full_run_source": "observer" if elapsed is not None else None,
        },
    }


def normalize(sample):
    context, report = sample["context"], sample["report"]
    runner = "pytest" if report.get("mode") == "observation" else report.get("runner")
    require(runner in ("pytest", "playwright"), "unsupported_runner")
    schema = report["schema"]
    require(type(schema) is int and schema == (3 if runner == "pytest" else 2), "unsupported_schema")
    complete = report["complete"]
    require(type(complete) is bool)
    reason = report["expand_reason"]
    if reason == "planner request cannot fit within 16 MiB":
        reason = "transport_fallback"
    require(reason is None or reason in EXPANSIONS)
    selected = cases(report["selected"])
    fields = (
        pytest_fields(sample, report, selected) if runner == "pytest" else playwright_fields(sample, report, selected)
    )
    head, baseline = report["commit"], fields["baseline_commit"]
    if head is not None:
        require(re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", head))
    else:
        require(runner == "playwright" and reason in {"observer_unavailable", "unverified_inputs", "incomplete_run"})
    distance = context["baseline_distance"]
    if baseline is not None:
        require(re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", baseline) and len(baseline) == len(head))
        require((count(distance) == 0) == (head == baseline), "inconsistent")
    else:
        require(distance is None and reason is not None, "inconsistent")
    kinds = cases(context["change_kinds"])
    require(kinds and kinds <= CHANGE_KINDS)
    require(type(fields["exit_code"]) is int)
    if complete:
        require(fields["observed"] and fields["exit_code"] == int(bool(fields["failures"])), "inconsistent")
    return {
        "schema": SCHEMA,
        "runner": runner,
        **{key: count(context[key], 1) for key in ("run_id", "attempt", "pr", "concurrency")},
        **{key: digest(context[key]) for key in ("engine_sha256", "collector_sha256", "scope_sha256")},
        "baseline_distance": distance,
        "change_kinds": sorted(kinds),
        "head_commit": head,
        "complete": complete,
        "expand_reason": reason,
        **fields,
    }


def ingest(samples):
    """Reject every copy of a duplicated attempt so input order cannot decide which outcome wins."""
    records, rejected = {}, Counter()
    for sample in samples:
        try:
            row = normalize(sample)
        except Rejected as error:
            rejected[error.args[0]] += 1
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError):
            rejected["malformed"] += 1
        else:
            key = row["run_id"], row["attempt"], row["runner"], row["scope_sha256"]
            if key in records:
                rejected["duplicate"] += 1 + (records[key] is not None)
                records[key] = None
            else:
                records[key] = row
    return {
        "schema": SCHEMA,
        "records": [records[key] for key in sorted(records) if records[key] is not None],
        "rejected": dict(sorted(rejected.items())),
    }
