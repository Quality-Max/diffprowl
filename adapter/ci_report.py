"""Offline summaries of private schema 1 observation batches."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re

from observation import CHANGE_KINDS, EXPANSIONS, Rejected, cases, count, digest, require, seconds

GROUP = ("lane", "runner", "scope_sha256", "version", "engine_sha256", "collector_sha256", "change_kind")
TIMES = ("planning_seconds", "export_seconds", "full_run_seconds")
REJECTIONS = {"malformed", "inconsistent", "unsupported_schema", "unsupported_runner", "narrowed_run", "duplicate"}


def validate(row):
    require(count(row["schema"]) == 1 and row["runner"] in ("pytest", "playwright"))
    for name in ("run_id", "attempt", "pr", "concurrency"):
        count(row[name], 1)
    for name in ("engine_sha256", "collector_sha256", "scope_sha256"):
        digest(row[name])
    kinds = cases(row["change_kinds"])
    require(kinds and kinds <= CHANGE_KINDS)
    reason = row["expand_reason"]
    require(reason is None or reason in EXPANSIONS)
    complete = row["complete"]
    require(type(complete) is bool and type(row["exit_code"]) is int)
    baseline = row["baseline_commit"]
    head = row["head_commit"]
    if head is None:
        require(
            row["runner"] == "playwright" and reason in {"observer_unavailable", "unverified_inputs", "incomplete_run"}
        )
    else:
        require(re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", head))
    if baseline is not None:
        require(re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", baseline))
        require(len(head) == len(baseline))
        require((count(row["baseline_distance"]) == 0) == (head == baseline))
    else:
        require(row["baseline_distance"] is None and reason is not None)

    observed = count(row["observed"])
    for key in (
        "selected",
        "failures",
        "planned_before_run",
        "omitted_failures",
        "observed_ids",
        "native_omitted_failures",
    ):
        if row[key] is not None:
            for case in cases(row[key]):
                digest(case)
    require(isinstance(row["failures"], list) and isinstance(row["selected"], list))
    failures, selected = set(row["failures"]), set(row["selected"])
    require(len(selected | failures) <= observed)
    inventory = set(row["observed_ids"]) if row["observed_ids"] is not None else None
    if inventory is not None:
        require(len(inventory) == observed and selected | failures <= inventory)
    plan = row["planned_before_run"]
    if row["runner"] == "playwright":
        require((plan is not None) == (reason in {None, "collection_changed", "runner_version_changed"}))
        if plan is not None:
            require(complete and baseline and set(plan) <= selected)
    if reason is None:
        require(complete and baseline and plan is not None)
        if row["runner"] == "pytest":
            # A legacy observer may add new cases and drop departed cases without expanding.
            require(inventory is not None)
            original = set(plan)
            require(original & inventory <= selected)
            require(len(selected - original) == count(row["new_tests"]))
            require(set(row["native_omitted_failures"]) == failures - selected)
        else:
            require(selected == set(plan))
    else:
        require(len(selected) == observed)
    if complete:
        require(observed and row["exit_code"] == int(bool(failures)))
    omissions = row["omitted_failures"]
    if complete and baseline is not None:
        require(set(omissions) == failures - (selected if plan is None else set(plan)))
    else:
        require(omissions is None)
    for key in TIMES:
        seconds(row["timings"][key])


def load(directory):
    attempts = {}
    rejected = Counter()
    for path in directory.iterdir():
        if path.suffix != ".json" or path.is_dir():
            continue
        batch = json.loads(path.read_bytes())
        require(count(batch["schema"]) == 1 and isinstance(batch["records"], list))
        lane, version = batch.get("lane", "unknown"), batch.get("version", "unknown")
        for label in (lane, version):
            require(re.fullmatch("[A-Za-z0-9][A-Za-z0-9._+-]{0,63}", label))
        for code, n in batch["rejected"].items():
            require(code in REJECTIONS)
            rejected[code] += count(n)
        for row in batch["records"]:
            validate(row)
            key = lane, row["run_id"], row["attempt"], row["runner"], row["scope_sha256"]
            # Keep only summary inputs across files, even for full inventories.
            fingerprint = hashlib.sha256(json.dumps(row, sort_keys=True).encode()).digest()
            value = dict(row, lane=lane, version=version, fingerprint=fingerprint)
            value["selected"] = len(row["selected"])
            value["bounded"] = row["planned_before_run"] is not None
            for field in ("observed_ids", "planned_before_run", "native_omitted_failures"):
                del value[field]
            if key not in attempts:
                attempts[key] = value
            elif attempts[key] != value:
                attempts[key] = None
    rows = [row for key, row in sorted(attempts.items()) if row is not None]
    conflicts = len(attempts) - len(rows)
    return rows, dict(rejected=rejected, conflicting_attempts=conflicts)


def distribution(values):
    samples = sorted(x for x in values if x is not None)
    n = len(samples)
    return dict(n=n, p50=samples[(n - 1) // 2] if n else None, p95=samples[(95 * n - 1) // 100] if n else None)


def summarize(rows):
    causes = Counter(r["expand_reason"] for r in rows if r["expand_reason"])
    expanded = sum(causes.values())
    comparable = [r for r in rows if r["omitted_failures"] is not None]
    bounded = [r for r in comparable if r["bounded"]]
    return dict(
        attempts=len(rows),
        prs=len({r["pr"] for r in rows}),
        baseline_backed=sum(r["baseline_commit"] is not None for r in rows),
        selected=sum(r["selected"] for r in rows),
        observed=sum(r["observed"] for r in rows),
        expanded=expanded,
        expansion_rate=expanded / len(rows) if rows else None,
        causes=[dict(reason=k, attempts=v) for k, v in sorted(causes.items(), key=lambda item: (-item[1], item[0]))],
        red=sum(r["exit_code"] != 0 for r in rows),
        incomplete=sum(not r["complete"] for r in rows),
        comparable=len(comparable),
        unknown=len(rows) - len(comparable),
        bounded_comparable=len(bounded),
        bounded_with_failures=sum(bool(r["failures"]) for r in bounded),
        missed_cases=sum(len(r["omitted_failures"]) for r in comparable),
        missed_attempts=sum(bool(r["omitted_failures"]) for r in comparable),
        timings={key: distribution(r["timings"][key] for r in rows) for key in TIMES},
    )


def report(directory, case_hash=None):
    rows, diagnostics = load(directory)
    groups = defaultdict(list)
    for row in rows:
        for kind in row["change_kinds"]:
            groups[tuple(row[k] for k in GROUP[:-1]) + (kind,)].append(row)
    result = dict(
        schema=1,
        **diagnostics,
        totals=summarize(rows),
        groups=[dict(zip(GROUP, key), **summarize(group)) for key, group in sorted(groups.items())],
    )
    if case_hash is not None:
        digest(case_hash)
        result["lookup"] = [
            dict(
                lane=r["lane"],
                runner=r["runner"],
                scope_sha256=r["scope_sha256"],
                run_id=r["run_id"],
                attempt=r["attempt"],
                exit_code=r["exit_code"],
                outcome="unknown"
                if r["omitted_failures"] is None
                else "miss"
                if case_hash in r["omitted_failures"]
                else "covered",
            )
            for r in rows
            if case_hash in r["failures"]
        ]
    return result


def markdown(data):
    lines = [
        "# CI observations",
        "",
        "Groups overlap by change kind. Counts describe cases, not CPU use.",
        f"Conflicting attempts excluded: {data['conflicting_attempts']}. Import rejections: {json.dumps(data['rejected'], sort_keys=True)}.",
    ]
    for index, row in enumerate([data["totals"], *data["groups"]]):
        title = "Totals" if not index else " / ".join(row[k] for k in ("lane", "runner", "version", "change_kind"))
        lines.extend(["", f"## {title}", ""])
        if index:
            lines.extend(f"- {k}: `{row[k]}`" for k in ("scope_sha256", "engine_sha256", "collector_sha256"))
        rate = "unknown" if not row["attempts"] else f"{row['expansion_rate']:.2%}"
        causes = ", ".join(f"{c['reason']} ({c['attempts']})" for c in row["causes"]) or "none"
        lines.extend(
            [
                f"- Attempts: {row['attempts']}, PRs: {row['prs']}, baseline-backed: {row['baseline_backed']}",
                f"- Selected/observed: {row['selected']}/{row['observed']}, expanded: {row['expanded']} ({rate})",
                f"- Expansion causes: {causes}",
                f"- Red: {row['red']}, incomplete: {row['incomplete']}, comparable: {row['comparable']}, unknown: {row['unknown']}",
                f"- Comparable bounded plans: {row['bounded_comparable']}, with failures: {row['bounded_with_failures']}",
                f"- Missed cases: {row['missed_cases']}, attempts with misses: {row['missed_attempts']}",
                "",
                "| Seconds | n | p50 | p95 |",
                "|---|---:|---:|---:|",
            ]
        )
        for name, key in zip(("Planning", "Observer export", "Execution"), TIMES):
            t = row["timings"][key]
            lines.append(f"| {name} | {t['n']} | {t['p50'] if t['n'] else '—'} | {t['p95'] if t['n'] else '—'} |")
    if "lookup" in data:
        lines.extend(["", "## Private failure lookup", ""])
        for hit in data["lookup"]:
            lines.append(
                "- {lane} / {runner} / `{scope_sha256}` run {run_id} attempt {attempt} exit {exit_code}: {outcome}".format(
                    **hit
                )
            )
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(prog="diffprowl report")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    parser.add_argument("--case-hash")
    args = parser.parse_args()
    try:
        data = report(args.directory, args.case_hash)
        print(markdown(data) if args.format == "markdown" else json.dumps(data, sort_keys=True, indent=2))
    except (Rejected, KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError, RecursionError):
        parser.exit(2, "Invalid observation input or I/O error\n")


if __name__ == "__main__":
    main()
