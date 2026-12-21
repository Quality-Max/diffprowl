"""Private, post-CI Playwright qualification. Never substitutes for the full CI job."""

import argparse
import json
import math
import os
from pathlib import Path
import resource
import signal
import subprocess
import tempfile
import time

from e2e import BASELINE_SCHEMA, REPORT_SCHEMA, digest
from playwright_pilot import _inventory

REPORTER = Path(__file__).with_name("playwright_reporter.cjs").resolve()


class Invalid(Exception):
    pass


def require(ok, reason):
    if not ok:
        raise Invalid(reason)


def read(path):
    return json.loads(path.read_text())


def freeze(inputs):
    report = read(inputs / "report.json")
    listing = read(inputs / "inventory.json")
    version = listing["version"]
    full = _inventory(listing, version, listing=True)
    require(
        report["schema"] == REPORT_SCHEMA
        and report["runner"] == "playwright"
        and report["complete"] is True
        and report["shadow_only"] is True
        and report["narrowed"] == []
        and report["observed"] == len(full)
        and report["not_run"] == 0
        and report["exit_code"] in (0, 1)
        and isinstance(version, str)
        and version,
        "invalid_observation",
    )
    identities = read(inputs / "identities.json")
    require(
        identities
        == {
            key: dict(project=c["project"], group=c["group"], title_path=c["titlePath"], line=c["line"])
            for key, c in full.items()
        },
        "observation_inventory_drift",
    )
    baseline = None
    if report["baseline_commit"]:
        baseline = read(inputs / "baseline.json")
        require(
            baseline["schema"] == BASELINE_SCHEMA
            and baseline["runner"] == "playwright"
            and baseline["commit"] == report["baseline_commit"]
            and baseline["cases"].keys() == baseline["evidence"]["tests"].keys(),
            "baseline_mismatch",
        )
    planned = report["planned_before_run"]
    if planned is not None:
        require(len(set(planned)) == len(planned) and set(planned) <= full.keys(), "invalid_plan")
    fallback = report["expand_reason"]
    if fallback is None:
        require(baseline and baseline["version"] == version and planned is not None, "missing_baseline")
        new = full.keys() - baseline["cases"].keys()
        require(new <= set(planned) and report["new_cases"] == len(new), "missing_new_case")
        require(sorted(report["selected"]) == sorted(planned), "plan_drift")
        if not planned or len(planned) == len(full):
            fallback = "empty_plan" if not planned else "whole_inventory"
    else:
        require(
            isinstance(fallback, str) and fallback and sorted(report["selected"]) == sorted(full), "invalid_expansion"
        )
    selected = set(full if fallback else planned)
    failed = report["failures"]
    require(
        len(set(failed)) == len(failed)
        and set(failed) <= full.keys()
        and report["exit_code"] == int(bool(failed))
        and sorted(report["omitted_failures"]) == sorted(set(failed) - set(planned if planned is not None else full)),
        "invalid_failures",
    )
    native = None if fallback else (inputs / "selected.txt").read_text()
    pins = dict(
        commit=report["commit"],
        baseline_commit=report["baseline_commit"],
        version=version,
        baseline_hash=digest(baseline),
        observation_hash=digest(report),
        inventory_hash=digest(listing),
        original_failures=failed,
        original_omissions=report["omitted_failures"],
        planned=planned,
        selected=sorted(selected),
        fallback=fallback,
        list_hash=digest(native),
    )
    return pins, full, native


def outcomes(receipt, inventory, version, code):
    require(receipt["version"] == version and receipt["globalError"] is False, "runner_error")
    results = {}
    for case in receipt["cases"]:
        key = digest(case["id"])
        require(key in inventory and key not in results, "inventory_drift")
        original = inventory[key]
        require(all(original[k] == case[k] for k in ("project", "group", "titlePath")), "identity_drift")
        attempts = case["attempts"]
        expected = case["expected"]
        require(
            expected in ("passed", "failed", "skipped")
            and isinstance(attempts, list)
            and set(attempts) <= {"passed", "failed", "timedOut", "skipped", "notRun"},
            "invalid_attempt",
        )
        outcome = case["outcome"]
        if outcome == "skipped":
            require(
                (attempts and set(attempts) == {"skipped"})
                or (expected == "skipped" and set(attempts) <= {"skipped", "notRun"}),
                "invalid_skip",
            )
        else:
            require(
                attempts and not {"skipped", "notRun"}.intersection(attempts) and expected == original["expected"],
                "missing_attempt",
            )
            matches = [a == expected for a in attempts]
            require(
                outcome == ("expected" if all(matches) else "flaky" if any(matches) else "unexpected"),
                "invalid_outcome",
            )
        results[key] = dict(project=case["project"], outcome=outcome, attempts=attempts, expected=expected)
    require(results.keys() == inventory.keys(), "inventory_drift")
    failed = any(c["outcome"] == "unexpected" for c in results.values())
    require(receipt["status"] == ("failed" if failed else "passed") and code == int(failed), "status_mismatch")
    return results


def failures(cases):
    return {k for k, c in cases.items() if c["outcome"] in ("unexpected", "flaky")}


def compare(full, trial, planned):
    red, extra = failures(full), failures(trial)
    return {
        "omitted": sorted(red - set(planned)),
        "only_full": sorted((red & trial.keys()) - extra),
        "only_trial": sorted(extra - red),
        "skips": sorted(k for k in trial if (trial[k]["outcome"] == "skipped") != (full[k]["outcome"] == "skipped")),
        "retries": sorted(k for k in trial if len(trial[k]["attempts"]) != len(full[k]["attempts"])),
        "attempts": sorted(k for k in trial if trial[k]["attempts"] != full[k]["attempts"]),
        "outcomes": sorted(k for k in trial if trial[k] != full[k]),
    }


def stamp():
    cpu = sum(
        u.ru_utime + u.ru_stime
        for u in (resource.getrusage(resource.RUSAGE_CHILDREN), resource.getrusage(resource.RUSAGE_SELF))
    )
    return time.monotonic(), cpu


def elapsed(start):
    wall, cpu = stamp()
    return {"wall_seconds": wall - start[0], "cpu_seconds": cpu - start[1]}


class Experiment:
    def __init__(self, args, pins, full, native, start):
        self.args, self.pins, self.full, self.native = args, pins, full, native
        self.deadline = start[0] + args.seconds
        self.env = dict(os.environ)
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "DIFFPROWL_RESULTS_DIR"):
            self.env.pop(key, None)
        self.tokens = set()

    def run(self, cmd, cwd, env, *, capture=False, cleanup=False):
        remaining = 30 if cleanup else self.deadline - time.monotonic()
        require(remaining > 0, "budget_exhausted")
        with subprocess.Popen(
            cmd,
            cwd=cwd,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        ) as child:
            try:
                output, _ = child.communicate(timeout=remaining)
            finally:
                try:
                    os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
        if capture:
            require(child.returncode == 0, "setup_failed")
            return output.strip()
        return child.returncode

    def arm(self, trial, record):
        args = self.args
        subset = trial and self.native is not None
        start = stamp()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "src"
            env = {
                **self.env,
                "HOME": tmp,
                "XDG_CACHE_HOME": str(root / "cache"),
                "TMPDIR": tmp,
                "PLAYWRIGHT_OUTPUT_DIR": str(root / "results"),
                "XDG_CONFIG_HOME": str(root / "config"),
                "XDG_DATA_HOME": str(root / "data"),
            }
            self.run(
                ["git", "clone", "-q", "--no-local", "--no-checkout", "--", args.repo, src], root, env, capture=True
            )

            def git(*parts):
                return self.run(["git", *parts], src, env, capture=True)

            git("checkout", "-q", "--detach", self.pins["commit"])

            if self.pins["baseline_commit"]:
                git("merge-base", "--is-ancestor", self.pins["baseline_commit"], "HEAD")

            def verify():
                require(
                    git("rev-parse", "HEAD").decode() == self.pins["commit"]
                    and not git("status", "--porcelain", "--untracked-files=no"),
                    "checkout_drift",
                )

            try:
                proof = json.loads(self.run([args.hook, "reset"], src, env, capture=True))
                token = proof["token"]
                require(
                    proof["environment"] == args.environment
                    and isinstance(token, str)
                    and token
                    and token not in self.tokens,
                    "reset_failed",
                )
                self.tokens.add(token)
                record["reset_hash"] = digest(token)
                verify()
                cmd = [
                    src / "node_modules/.bin/playwright",
                    "test",
                    f"--workers={args.workers}",
                    f"--reporter={REPORTER}",
                ]
                if args.project:
                    cmd.append(f"--project={args.project}")
                if args.config:
                    cmd.append(f"--config={args.config}")

                def invoke(name, extra):
                    out = root / name
                    out.mkdir()
                    code = self.run([*cmd, *extra], src, {**env, "DIFFPROWL_RESULTS_DIR": str(out)})
                    require((out / "playwright.json").is_file(), "missing_receipt")
                    return code, read(out / "playwright.json")

                def check(name, extra, expected):
                    code, listing = invoke(name, [*extra, "--list"])
                    require(
                        code == 0 and _inventory(listing, self.pins["version"], listing=True) == expected,
                        "inventory_drift",
                    )

                check("all", [], self.full)
                expected = self.full
                extra = []
                if subset:
                    path = root / "selected.txt"
                    path.write_text(self.native)
                    extra = ["--test-list", path]
                    expected = {k: self.full[k] for k in self.pins["selected"]}
                    check("subset", extra, expected)
                    require(path.read_text() == self.native, "list_changed")
                verify()
                record["preparation"] = elapsed(start)
                running = stamp()
                try:
                    code, receipt = invoke("run", extra)
                finally:
                    record["execution"] = elapsed(running)
                if subset:
                    require(path.read_text() == self.native, "list_changed")
                record["exit_code"] = code
                record["cases"] = outcomes(receipt, expected, self.pins["version"], code)
                verify()
            finally:
                require(self.run([args.hook, "cleanup"], src, env, cleanup=True) == 0, "cleanup_failed")


def qualify(args, result):
    start = stamp()
    require(
        math.isfinite(args.seconds) and args.seconds > 0 and args.workers > 0 and args.environment, "invalid_limits"
    )
    pins, full, native = freeze(args.inputs)
    result.update(
        pins=pins,
        workers=args.workers,
        project=args.project,
        config=args.config,
        environment_hash=digest(args.environment),
        budget_seconds=args.seconds,
        pairs=[],
    )
    if pins["original_omissions"]:
        return "disagreement"
    experiment = Experiment(args, pins, full, native, start)
    previous = {}
    result["unstable"] = []
    for order in (("full", "trial"), ("trial", "full"), ("full", "trial")):
        pair = {"arms": []}
        result["pairs"].append(pair)
        cases = {}
        for role in order:
            arm = {"role": role, "mode": "subset" if role == "trial" and native is not None else "full"}
            pair["arms"].append(arm)
            before = stamp()
            try:
                experiment.arm(role == "trial", arm)
            finally:
                arm["total"] = elapsed(before)
            current = cases[role] = arm["cases"]
            if role in previous:
                result["unstable"].extend(k for k in current if current[k] != previous[role][k])
            previous[role] = current
        planned = pins["planned"] if pins["planned"] is not None else full
        pair["differences"] = compare(cases["full"], cases["trial"], planned)
        if any(pair["differences"][k] for k in ("omitted", "only_full")):
            return "disagreement"
    require(time.monotonic() <= experiment.deadline, "budget_exhausted")
    return (
        "disagreement"
        if result["unstable"] or any(any(p["differences"].values()) for p in result["pairs"])
        else "agreement"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("repo", "inputs", "hook", "output"):
        parser.add_argument("--" + key, type=lambda s: Path(s).resolve(), required=True)
    parser.add_argument("--workers", type=int, required=True)
    parser.add_argument("--seconds", type=float, required=True)
    parser.add_argument("--environment", required=True)
    parser.add_argument("--project")
    parser.add_argument("--config")
    args = parser.parse_args()
    args.output.mkdir(mode=0o700)
    result = {"schema": 1, "verdict": "inconclusive"}
    start = stamp()
    try:
        result["verdict"] = qualify(args, result)
    except Invalid as error:
        result["reason"] = str(error)
    except subprocess.TimeoutExpired:
        result["reason"] = "budget_exhausted"
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError):
        result["reason"] = "invalid_evidence_or_setup"
    result["total"] = elapsed(start)
    with (args.output / "pairs.json").open("x") as stream:
        json.dump(result, stream, allow_nan=False)
    pairs = result.get("pairs", [])
    print(
        json.dumps(
            {
                "verdict": result["verdict"],
                "pairs_started": len(pairs),
                "pairs_completed": sum("differences" in pair for pair in pairs),
                "subset_arms": sum(
                    arm["mode"] == "subset" and "cases" in arm for pair in pairs for arm in pair["arms"]
                ),
            }
        )
    )
    return {"agreement": 0, "disagreement": 1, "inconclusive": 2}[result["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
