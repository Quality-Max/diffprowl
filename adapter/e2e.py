"""Observe a complete Playwright Test or Appium runner invocation from its Git root.

Observation never decides whether or how the native command runs. Once a command
follows ``--`` it is executed exactly once and its exit status is returned, whatever
happens to the observer before or after it.
"""

import argparse
import collections
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
import types
import xml.etree.ElementTree as ET
from pathlib import Path

from js_closure import Graph
from shadow import plan_shadow

REPORT_SCHEMA = 2
BASELINE_SCHEMA = 7
PLANNER_SCHEMA = 3
SCOPE_KEYS = {
    "schema", "inputs", "external", "inert", "environment", "volatile", "max_evidence_age_hours",
    "junit_reports", "failure_exit_codes",
}  # fmt: skip
ENVIRONMENT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,127}\Z")
# `playwright test` options, Playwright 1.64. Selection options only choose which
# collected cases run; every other known option can change how they behave.
SELECTION_VALUE = {"--project", "--grep", "-g", "--grep-invert", "--test-list", "--test-list-invert", "--shard"}
SELECTION_OPTIONAL = {"--only-changed"}
SELECTION_FLAGS = {"--last-failed"}
BEHAVIOUR_VALUE = {
    "--config", "-c", "--workers", "-j", "--retries", "--repeat-each", "--timeout", "--global-timeout",
    "--max-failures", "--reporter", "--output", "--browser", "--trace", "--tsconfig", "--update-source-method",
}  # fmt: skip
BEHAVIOUR_OPTIONAL = {"--update-snapshots", "-u"}
BEHAVIOUR_FLAGS = {
    "--headed", "--debug", "--forbid-only", "--fully-parallel", "--ignore-snapshots", "--pass-with-no-tests",
    "--quiet", "--fail-on-flaky-tests", "--no-deps", "-x",
}  # fmt: skip

EXTERNAL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}\Z")
# Playwright's own search order when no --config is given.
DEFAULT_CONFIGS = [f"playwright.config.{ext}" for ext in ("ts", "js", "mts", "mjs", "cts", "cjs")]
Tree = collections.namedtuple("Tree", "entries commit clean")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def git(*args):
    return subprocess.check_output(["git", *args], stderr=subprocess.DEVNULL)


class ObservationError(ValueError):
    """A diagnostic independent of user- and runner-supplied strings."""


def read_tree():
    # Use index blob IDs and modes. A dirty tree cannot supply reusable evidence.
    if git("rev-parse", "--show-prefix").strip():
        raise ObservationError("run from the application Git root")
    entries = {}
    ordinary = True
    for row in git("ls-files", "-v", "--stage", "-z").split(b"\0"):
        if row:
            stat, name = row.split(b"\t", 1)
            flag, mode, blob, stage = stat.decode().split()
            ordinary = ordinary and flag == "H" and mode in {"100644", "100755"} and stage == "0"
            entries[os.fsdecode(name)] = (mode, blob)
    clean = ordinary and subprocess.run(["git", "diff-files", "--quiet", "--ignore-submodules=none"]).returncode == 0
    clean = clean and subprocess.run(["git", "diff-index", "--cached", "--quiet", "HEAD"]).returncode == 0
    clean = clean and not git("ls-files", "--others", "--exclude-standard", "-z")
    return Tree(entries, git("rev-parse", "HEAD").decode().strip(), clean)


def classify_command(runner, command):
    """Split a command into the part that can change behaviour and selection-only options.

    Returns (behaviour, narrowed). Unknown options and unrecognized command shapes
    fail closed: the whole command is behaviour and nothing counts as narrowing.
    """
    command = list(command)
    if runner != "playwright" or "test" not in command:
        return command, False
    test = command.index("test")
    if not is_playwright_launcher(command[:test]):
        return command, False
    behaviour, narrowed = command[: test + 1], False
    rest = command[test + 1 :]
    index = 0
    while index < len(rest):
        argument = rest[index]
        option = argument.split("=", 1)[0] if argument.startswith("--") else argument
        has_value = "=" in argument and argument.startswith("--")
        follows = index + 1 < len(rest) and not rest[index + 1].startswith("-")
        if argument == "--" or (option in SELECTION_VALUE | BEHAVIOUR_VALUE and not (has_value or follows)):
            return command, False
        if has_value and option in SELECTION_FLAGS | BEHAVIOUR_FLAGS:
            return command, False
        if option in SELECTION_VALUE:
            narrowed = True
            index += 1 if has_value else 2
        elif option in SELECTION_OPTIONAL or option in SELECTION_FLAGS:
            narrowed = True
            index += 2 if option in SELECTION_OPTIONAL and not has_value and follows else 1
        elif option in BEHAVIOUR_VALUE:
            width = 1 if has_value else 2
            behaviour += rest[index : index + width]
            index += width
        elif option in BEHAVIOUR_OPTIONAL:
            width = 2 if not has_value and follows else 1
            behaviour += rest[index : index + width]
            index += width
        elif option in BEHAVIOUR_FLAGS:
            behaviour.append(argument)
            index += 1
        elif argument.startswith("-"):
            return command, False
        else:
            # A file or line filter.
            narrowed = True
            index += 1
    return behaviour, narrowed


def is_playwright_launcher(launcher):
    if not launcher:
        return False
    program, *args = launcher
    executable = Path(program)
    if not args:
        return program in {"playwright", "playwright.cmd"} or executable.parts[-3:] in {
            ("node_modules", ".bin", "playwright"),
            ("node_modules", ".bin", "playwright.cmd"),
        }
    if executable.name in {"npx", "npx.cmd"}:
        return args in (["playwright"], ["--no-install", "playwright"])
    if executable.name in {"npm", "npm.cmd"}:
        return args == ["exec", "--", "playwright"]
    if executable.name in {"node", "node.exe"} and len(args) == 1:
        parts = Path(args[0]).parts
        return parts[-3:] == ("node_modules", "playwright", "cli.js") or parts[-4:] == (
            "node_modules",
            "@playwright",
            "test",
            "cli.js",
        )
    return False


def playwright_config(command):
    """The configuration file a Playwright command loads, as a path from the Git root."""
    for index, argument in enumerate(command):
        if argument.startswith("--config="):
            config = argument.split("=", 1)[1]
            break
        if argument in {"-c", "--config"} and index + 1 < len(command):
            config = command[index + 1]
            break
    else:
        return next((name for name in DEFAULT_CONFIGS if Path(name).is_file()), None)
    return os.path.relpath(os.path.realpath(config))


def derive(state, groups, setup_groups, info, known_groups=frozenset()):
    """Typed inputs, shared fingerprint and per-group dependencies for one observed inventory.

    Each spec's tests depend on `closure:<spec>`, the fingerprint of every tracked
    file its static import closure reaches. Unowned files outside those closures stay
    shared unless listed as inert. Configuration and setup closures are always shared.
    """
    entries, scope = state.tree.entries if state.tree else {}, state.scope
    owners = scope["inputs"]
    declared = scope.get("external", {})
    symbols = {f"file:{p}": digest(entries[p]) for p in owners if p in entries}
    # Values are hashed: a digest list or version string never reaches an artifact.
    symbols.update(
        {f"external:{n}": digest(["external", v]) for n, v in state.external_values.items() if n in declared}
    )
    undeclared = {n: digest(["external", v]) for n, v in state.external_values.items() if n not in declared}
    dependencies, unmatched = resolve(consumers(scope), groups)
    reached, roots, unresolved, problems = set(), set(), {}, set()
    if state.runner == "playwright":
        graph = Graph(Path.cwd(), entries)
        config = playwright_config(state.command)
        if config is not None:
            if config not in entries:
                problems.add("unrecognized_config")
            else:
                files, problem = graph.config_closure(config)
                roots |= files
                if problem:
                    problems.add("unresolved_config_import")
        # Baseline specs absent from a narrowed run keep their closures out of `shared`.
        closure_groups = groups | {g for g in known_groups if g in entries}
        for group in sorted(setup_groups) + sorted(closure_groups - setup_groups):
            files, problem = graph.closure(group) if group in entries else (frozenset(), "spec is not a tracked file")
            reached |= files
            if group in setup_groups:
                # Tests of other projects depend on a setup project: its closure is shared.
                roots |= files
                if problem:
                    problems.add("unresolved_setup_import")
            symbols[f"closure:{group}"] = digest([sorted((name, entries[name]) for name in files), problem])
            if problem:
                # Unobserved: no dependencies, so every plan selects its tests.
                unresolved[group] = problem
                dependencies[group] = []
            else:
                dependencies[group] = sorted([*dependencies.get(group, []), f"closure:{group}"])
        for name in [info.get("config"), *info.get("setup", [])]:
            if name is not None and name not in roots:
                # The runner loaded setup code that the configuration closure did not find.
                problems.add("unrecognized_config" if name == info.get("config") else "unrecognized_global_setup")
    # Inert files are reviewed as unable to affect any test. A closure or the setup
    # closure reaching one overrides that review, and the report names the file.
    inert = [glob(pattern) for pattern in scope.get("inert", [])]
    listed = {p for p in entries if any(pattern.match(p) for pattern in inert)}
    overridden = sorted(listed & (reached | roots))
    shared_files = {
        p: v for p, v in entries.items() if p in roots or (p not in owners and p not in reached and p not in listed)
    }
    # Each component is fingerprinted separately so a report can name what changed.
    # Environment values are never fingerprinted alone: only inside `shared`.
    components = {
        "command": digest([state.runner, state.behaviour]),
        "scope": digest(scope),
        "runtime": digest(state.runtime),
        "platform": digest([platform.system(), platform.machine()]),
        "engine": digest(state.engine_digest),
        "files": digest(shared_files),
        "external": digest(undeclared),
    }
    shared = digest([components, state.environment])
    return types.SimpleNamespace(
        inputs={"symbols": symbols, "shared": shared},
        dependencies=dependencies,
        unmatched=unmatched,
        unresolved=unresolved,
        problems=sorted(problems),
        inert_overridden=overridden,
        components=components,
        shared_files={p: digest(v) for p, v in shared_files.items()},
    )


def glob(pattern):
    """Compile a consumer pattern over spec paths: `**` crosses directories, `*` and `?` do not."""
    parts, index = [], 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            parts.append("(?:.*/)?")
            index += 3
        elif pattern.startswith("**", index):
            parts.append(".*")
            index += 2
        elif pattern[index] == "*":
            parts.append("[^/]*")
            index += 1
        elif pattern[index] == "?":
            parts.append("[^/]")
            index += 1
        else:
            parts.append(re.escape(pattern[index]))
            index += 1
    return re.compile("".join(parts) + r"\Z")


def consumers(scope):
    """Map each typed input key to (pattern, compiled) consumers. Schema 1 lists exact groups."""
    exact = scope["schema"] == 1
    declared = [(f"file:{name}", groups) for name, groups in scope["inputs"].items()]
    declared += [(f"external:{name}", groups) for name, groups in scope.get("external", {}).items()]
    return {
        key: [(g, re.compile(re.escape(g) + r"\Z") if exact else glob(g)) for g in groups] for key, groups in declared
    }


def resolve(patterns, groups):
    """Return each group's dependencies and the patterns that match no group."""
    dependencies = {
        group: sorted(key for key, compiled in patterns.items() if any(c.match(group) for _, c in compiled))
        for group in groups
    }
    unmatched = sorted(
        {text for compiled in patterns.values() for text, c in compiled if not any(c.match(g) for g in groups)}
    )
    return dependencies, unmatched


def is_volatile(scope, case):
    volatile = scope.get("volatile", {})
    return bool(set(case["tags"]) & set(volatile.get("tags", []))) or any(
        glob(pattern).match(case["group"]) for pattern in volatile.get("groups", [])
    )


def resolve_unmatched(patterns, groups):
    """The consumer patterns (as written) that match none of `groups`."""
    compiled = [(text, glob(text)) for text in patterns]
    return [text for text, pattern in compiled if not any(pattern.match(group) for group in groups)]


def unexplained_removals(old, cases, inputs):
    """Baseline cases missing from a full run that no source change explains.

    A missing case is explained when its spec file is gone or changed (its closure
    fingerprint differs), or when a new case appeared for the same project and spec,
    as when a title carries a date computed at collection time.
    """
    added = {(c["project"], c["group"]) for node, c in cases.items() if node not in old["cases"]}
    symbols, old_symbols = inputs["symbols"], old["evidence"]["symbols"]
    unexplained = []
    for node, meta in old["cases"].items():
        if node in cases:
            continue
        key, closure = (meta["project"], meta["group"]), f"closure:{meta['group']}"
        if key in added or symbols.get(closure) != old_symbols.get(closure):
            continue
        unexplained.append(node)
    return unexplained


def shared_changes(old, derived):
    """Name the shared components that differ from the baseline; environment is the residue."""
    if not old:
        return None
    changed = sorted(k for k, v in derived.components.items() if old["components"].get(k) != v)
    files = sorted(
        name
        for name in old["shared_files"].keys() | derived.shared_files.keys()
        if old["shared_files"].get(name) != derived.shared_files.get(name)
    )
    return {"components": changed or ["environment"], "files": files[:50], "files_changed": len(files)}


def read_external(path):
    """Name -> version/digest pairs for inputs outside the repository."""
    if path is None:
        return {}
    try:
        values = json.loads(path.read_bytes())
    except (OSError, ValueError):
        raise ObservationError("unreadable external inputs") from None
    if not isinstance(values, dict) or not all(
        isinstance(name, str)
        and EXTERNAL_NAME.match(name)
        and isinstance(value, str)
        and value.strip()
        and value.isprintable()
        and len(value) <= 1024
        for name, value in values.items()
    ):
        raise ObservationError("invalid external inputs")
    return values


def identifier(value):
    if not isinstance(value, str) or not value.strip():
        raise ObservationError("missing test identity")
    return value


def add_case(cases, key, case):
    node = digest(key)
    if node in cases:
        raise ObservationError("duplicate test identity")
    identifier(case["group"])
    cases[node] = case
    return node


def playwright(directory):
    """Return cases, runner version and triage identities from the embedded reporter."""
    data = json.loads((directory / "playwright.json").read_bytes())
    if data["globalError"] is not False or data["status"] not in {"passed", "failed"}:
        raise ObservationError("incomplete Playwright run")
    max_failures = data["maxFailures"]
    if type(max_failures) is not int or max_failures < 0:
        raise ObservationError("invalid Playwright configuration")
    cases, identities = {}, {}
    unexpected = set()
    not_run = []
    for test in data["cases"]:
        attempts = test["attempts"]
        if not isinstance(attempts, list):
            raise ObservationError("invalid Playwright attempts")
        if "interrupted" in attempts or test["outcome"] not in {"expected", "unexpected", "skipped", "flaky"}:
            raise ObservationError("incomplete Playwright case")
        if not attempts and test["expected"] != "skipped":
            # A test that never started: --max-failures, a lost worker or a crash.
            raise ObservationError("Playwright case never started")
        project = test["project"]
        if not isinstance(project, str):
            raise ObservationError("missing Playwright project")
        if test["outcome"] == "unexpected":
            outcome = "failed"
            unexpected.add((project, test["group"]))
        elif attempts and set(attempts) == {"notRun"} and test["expected"] != "skipped":
            # The rest of a serial block after a failure: never a pass, never reusable.
            outcome = "not_run"
        elif test["outcome"] == "expected" and test["expected"] == "passed" and attempts == ["passed"]:
            outcome = "passed"
        else:
            outcome = "non_reusable"
        tags = test["tags"]
        if not isinstance(tags, list) or not all(isinstance(tag, str) for tag in tags):
            raise ObservationError("invalid Playwright tags")
        node = add_case(
            cases,
            identifier(test["id"]),
            {"group": test["group"], "outcome": outcome, "project": project, "tags": sorted(tags)},
        )
        identities[node] = {
            "project": project,
            "group": test["group"],
            "title_path": test["titlePath"],
            "line": test["line"],
        }
        if outcome == "not_run":
            not_run.append((project, test["group"]))
    if not_run and (data["status"] != "failed" or not set(not_run) <= unexpected):
        # Only a failure earlier in the same file and project explains tests that did not run.
        raise ObservationError("unexplained Playwright case that did not run")
    if max_failures and sum(c["outcome"] == "failed" for c in cases.values()) >= max_failures:
        raise ObservationError("Playwright stopped at --max-failures")
    info = {
        "config": data["configFile"],
        "setup": [name for name in data["globalSetup"] if name is not None],
        "setup_projects": set(data["setupProjects"]),
    }
    return cases, identifier(data["version"]), identities, info


class JUnitTree(ET.TreeBuilder):
    def data(self, _):
        # Identities and outcomes use attributes and element names only.
        pass

    def doctype(self, *_):
        raise ObservationError("JUnit DTD is unsupported")


def junit(directory, reports):
    files = {p.relative_to(directory).as_posix() for p in directory.rglob("*.xml")}
    if files != set(reports):
        raise ObservationError("missing or unexpected JUnit report")
    cases, identities = {}, {}
    for name in reports:
        root = ET.parse(directory / name, parser=ET.XMLParser(target=JUnitTree())).getroot()
        for element in root.iter():
            element.tag = element.tag.rsplit("}", 1)[-1]
        if root.tag not in {"testsuite", "testsuites"}:
            raise ObservationError("unknown JUnit report")
        if next(root.iter("testcase"), None) is None:
            raise ObservationError("empty JUnit report")
        before = len(cases)
        for suite in root.iter():
            if suite.tag not in {"testsuite", "testsuites"}:
                continue
            items = list(suite.iter("testcase"))
            if "tests" in suite.attrib and int(suite.get("tests")) != len(items):
                raise ObservationError("incomplete JUnit inventory")
            for counter, tag in (("errors", "error"), ("failures", "failure"), ("skipped", "skipped")):
                if counter in suite.attrib and int(suite.get(counter)) != sum(t.find(tag) is not None for t in items):
                    raise ObservationError("unattributed JUnit outcome")
            if suite.find("error") is not None or suite.find("failure") is not None:
                raise ObservationError("JUnit suite error")
            for case in suite.findall("testcase"):
                group = identifier(case.get("classname") or suite.get("name"))
                tags = {child.tag for child in case}
                if "error" in tags or case.get("status") == "error":
                    outcome = "error"
                elif "failure" in tags or case.get("status") == "failed":
                    outcome = "failed"
                elif (
                    tags - {"system-out", "system-err", "properties"}
                    or case.get("status", "passed") not in {"passed", "run", "success"}
                    or case.get("result", "completed") != "completed"
                ):
                    outcome = "non_reusable"
                else:
                    outcome = "passed"
                title = identifier(case.get("name"))
                node = add_case(
                    cases, [name, group, title], {"group": group, "outcome": outcome, "project": None, "tags": []}
                )
                identities[node] = {"group": group, "name": title, "report": name}
        if len(cases) - before != sum(1 for _ in root.iter("testcase")):
            raise ObservationError("unrecognized JUnit suite structure")
    return cases, "junit", identities, {}


def read_scope(path, runner):
    scope = json.loads(path.read_bytes())
    if not isinstance(scope, dict) or scope.get("schema") not in {1, 2} or not isinstance(scope.get("inputs"), dict):
        raise ObservationError("invalid scope")
    if scope["schema"] == 2 and scope.keys() - SCOPE_KEYS:
        # A newer scope must not be half-understood by an older observer.
        raise ObservationError("unknown scope key")
    if scope["schema"] == 1 and "external" in scope:
        raise ObservationError("external inputs require scope schema 2")
    if scope["schema"] == 1 and "inert" in scope:
        raise ObservationError("inert patterns require scope schema 2")
    external = scope.get("external", {})
    if not isinstance(external, dict) or not all(isinstance(n, str) and EXTERNAL_NAME.match(n) for n in external):
        raise ObservationError("invalid external input names")
    for name, groups in [*scope["inputs"].items(), *external.items()]:
        if not isinstance(groups, list) or not groups or not all(identifier(g) for g in groups):
            raise ObservationError("invalid input consumers")
    if not all(relative(name) for name in scope["inputs"]):
        raise ObservationError("invalid input path")
    environment = scope.get("environment", {})
    if not isinstance(environment, dict) or not all(
        isinstance(n, str) and ENVIRONMENT_NAME.match(n) and kind in {"behaviour", "selection"}
        for n, kind in environment.items()
    ):
        raise ObservationError("invalid environment declarations")
    volatile = scope.get("volatile", {})
    if (
        not isinstance(volatile, dict)
        or volatile.keys() - {"groups", "tags"}
        or not all(
            isinstance(values, list) and all(isinstance(v, str) and v.strip() for v in values)
            for values in volatile.values()
        )
    ):
        raise ObservationError("invalid volatile selector")
    age = scope.get("max_evidence_age_hours")
    if age is not None and (type(age) not in {int, float} or not 0 < age <= 24 * 366):
        raise ObservationError("invalid maximum evidence age")
    inert = scope.get("inert", [])
    if not isinstance(inert, list) or not all(
        isinstance(p, str) and p.strip() and not p.startswith("/") for p in inert
    ):
        raise ObservationError("invalid inert patterns")
    if runner == "appium":
        reports = scope.get("junit_reports")
        if not isinstance(reports, list) or not reports or not all(relative(p) and p.endswith(".xml") for p in reports):
            raise ObservationError("declare expected relative JUnit XML report paths")
        if len(set(reports)) != len(reports):
            raise ObservationError("duplicate JUnit report path")
        codes = scope.get("failure_exit_codes", [1])
        if not isinstance(codes, list) or not all(type(code) is int and 1 <= code <= 255 for code in codes):
            raise ObservationError("invalid JUnit failure exit codes")
    return scope


def relative(name):
    path = Path(name)
    return bool(path.parts and not path.is_absolute() and ".." not in path.parts and path.as_posix() == name)


def valid_observation_time(value):
    return type(value) is int and 0 <= value < 2**64


def read_baseline(path, commit, runner):
    """Return (baseline, None) or (None, reason). Each reason names one distinct cause."""
    if path is None:
        return None, "no_baseline"
    try:
        old = json.loads(path.read_bytes())
    except (OSError, ValueError):
        return None, "unreadable_baseline"
    if not isinstance(old, dict) or old.get("schema") != BASELINE_SCHEMA:
        # Older collectors recorded different evidence. Never reinterpret it.
        return None, "baseline_schema_unsupported"
    try:
        ancestor = old["commit"]
        if len(ancestor) != len(commit) or any(c not in "0123456789abcdef" for c in ancestor):
            raise ValueError("invalid commit")
        if not (isinstance(old["evidence"]["tests"], dict) and old["evidence"]["tests"]):
            raise ValueError("empty evidence")
        if not isinstance(old["cases"], dict) or not isinstance(old["unresolved"], list):
            raise ValueError("missing case metadata")
        if not valid_observation_time(old["evidence"].get("observed_at")):
            raise ValueError("invalid observation time")
        if not isinstance(old["components"], dict) or not isinstance(old["shared_files"], dict):
            raise ValueError("missing case metadata")
        if not isinstance(old["version"], str) or old["runner"] != runner:
            raise ValueError("other runner")
    except (ValueError, TypeError, KeyError):
        return None, "incompatible_baseline"
    if subprocess.run(["git", "cat-file", "-e", f"{ancestor}^{{commit}}"], stderr=subprocess.DEVNULL).returncode:
        # A shallow or single-branch clone that never fetched the baseline commit.
        return None, "baseline_commit_unavailable"
    status = subprocess.run(["git", "merge-base", "--is-ancestor", ancestor, commit], stderr=subprocess.DEVNULL)
    if status.returncode == 0:
        return old, None
    if status.returncode == 1 and git("rev-parse", "--is-shallow-repository").strip() == b"true":
        # Grafts hide parents: in a shallow clone "not an ancestor" is not an answer.
        return None, "baseline_ancestry_unverifiable"
    return None, "incompatible_baseline"


def write(path, value):
    temporary = path.with_suffix(".tmp")
    try:
        temporary.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")
        temporary.replace(path)
        return True
    except OSError:
        print(f"DiffProwl could not write {path.name}", file=sys.stderr)
        return False


def write_private(path, value):
    """Create a new owner-only file. Never follows or replaces an existing path."""
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(descriptor, "w") as handle:
            handle.write(json.dumps(value, indent=2, sort_keys=True) + "\n")
        return True
    except OSError:
        print("DiffProwl could not write the identities file", file=sys.stderr)
        return False


def prepare(args, command, state):
    """Everything decided before the native run. Fills `state` as far as it gets.

    Planning waits for the observed inventory: closures need the list of spec files,
    which a selective runner would obtain from `playwright test --list` before running.
    The plan uses the pre-run tree and never the observed outcomes.
    """
    output = args.output.resolve()
    try:
        output.mkdir(parents=True, exist_ok=False, mode=0o700)
    except FileExistsError:
        raise ObservationError("use a new output directory") from None
    state.output = output
    observed_at = args.observation_time if args.observation_time is not None else int(time.time())
    if not valid_observation_time(observed_at):
        raise ObservationError("observation time must be an unsigned 64-bit Unix timestamp")
    state.observed_at = observed_at
    state.scope = read_scope(args.scope, args.runner)
    state.external_values = read_external(args.external_inputs)
    declared = state.scope.get("external", {})
    state.external = {
        "undeclared": sorted(state.external_values.keys() - declared.keys()),
        "missing": sorted(declared.keys() - state.external_values.keys()),
    }
    state.engine_digest = hashlib.sha256(args.engine.read_bytes()).hexdigest()
    state.runner, state.command, state.runtime = args.runner, command, args.runtime_id
    state.behaviour, narrowed_by_argv = classify_command(args.runner, command)
    declared_environment = state.scope.get("environment", {})
    state.environment = sorted(
        (name, os.environ.get(name)) for name, kind in declared_environment.items() if kind == "behaviour"
    )
    narrowed_by_environment = any(
        os.environ.get(name) for name, kind in declared_environment.items() if kind == "selection"
    )
    state.narrowed = sorted(
        source for source, flag in (("argv", narrowed_by_argv), ("environment", narrowed_by_environment)) if flag
    )

    def current():
        try:
            return read_tree()
        except (OSError, subprocess.SubprocessError):
            return None

    state.current = current
    state.tree = current()
    state.commit = state.tree and state.tree.commit
    state.reusable = bool(state.tree and state.tree.clean and args.runtime_id)
    state.reusable = state.reusable and state.scope["inputs"].keys() <= state.tree.entries.keys()
    state.old, state.reason = (
        read_baseline(args.baseline, state.commit, args.runner) if state.commit else (None, "unverified_inputs")
    )
    if not state.reusable:
        state.reason = "unverified_inputs"
    elif state.reason is None and state.external["undeclared"]:
        # The scope cannot say who consumes it: it stays shared and nothing is reused.
        state.reason = "undeclared_external_input"
    elif state.reason is None and state.external["missing"]:
        state.reason = "missing_external_input"


def read_receipt(args, state, directory, code):
    if directory is None:
        raise ObservationError("no private results directory")
    if args.runner == "playwright":
        cases, version, identities, info = playwright(Path(directory))
        failure_codes = [1]
    else:
        cases, version, identities, info = junit(Path(directory), state.scope["junit_reports"])
        failure_codes = state.scope.get("failure_exit_codes", [1])
    outcomes = {case["outcome"] for case in cases.values()}
    complete = (
        bool(cases)
        and "error" not in outcomes
        and ((code == 0 and "failed" not in outcomes) or (code in failure_codes and "failed" in outcomes))
    )
    if not complete:
        raise ObservationError("runner status and observed outcomes do not establish completion")
    if args.runner == "appium" and code and (not state.old or cases.keys() != state.old["evidence"]["tests"].keys()):
        # JUnit XML from a failed lane can silently lose cases; the reporter's inventory cannot.
        raise ObservationError("failing inventory could not be matched to a baseline")
    return cases, version, identities, info


def finish(args, state, directory, code, elapsed):
    """Classify the native run. Returns nothing; every outcome goes to report.json."""
    cases, version, identities, info = {}, None, {}, {}
    complete = False
    receipt_problem = None
    try:
        cases, version, identities, info = read_receipt(args, state, directory, code)
        complete = True
    except ObservationError as error:
        receipt_problem = str(error)
    except FileNotFoundError:
        receipt_problem = "runner report missing; is the DiffProwl reporter configured?"
    except (ValueError, OSError, KeyError, TypeError, ET.ParseError):
        receipt_problem = "unreadable or invalid runner report"

    reason, reusable = state.reason, state.reusable
    started = time.monotonic()
    groups = {case["group"] for case in cases.values()}
    setup_projects = info.get("setup_projects", ())
    setup_groups = {c["group"] for c in cases.values() if c["project"] in setup_projects}
    # Consumer patterns resolve against the observed inventory; the baseline records the result.
    known_cases = state.old["cases"].values() if state.old else ()
    known = {c["group"] for c in known_cases}
    if state.narrowed and state.tree:
        setup_groups.update(
            c["group"] for c in known_cases if c["project"] in setup_projects and c["group"] in state.tree.entries
        )
    derived = derive(state, groups, setup_groups, info, known)
    inputs, dependencies, unmatched = derived.inputs, derived.dependencies, derived.unmatched
    unresolved, problems = derived.unresolved, derived.problems
    mapped = {group for group, keys in dependencies.items() if keys}
    plan, planned = {}, None
    try:
        external_unchanged = read_external(args.external_inputs) == state.external_values
    except ObservationError:
        external_unchanged = False
    if state.current() != state.tree or not external_unchanged:
        reason, reusable = "inputs_changed_during_run", False
        complete = False
        receipt_problem = "source or input verification changed during execution"
    elif (
        complete
        and unmatched
        and not (
            # A narrowed run need not contain every consumer the full baseline matched.
            state.narrowed
            and state.old
            and not resolve_unmatched(unmatched, {c["group"] for c in state.old["cases"].values()})
        )
    ):
        # A partial inventory alone cannot distinguish an absent consumer from a typo.
        if not (state.narrowed and reason == "no_baseline"):
            reason = "unknown_consumer"
        reusable = False
    elif complete and problems:
        reason, reusable = problems[0], False
    elif complete and not reason:
        try:
            request = {**inputs, "observed_at": state.observed_at}
            if state.scope.get("max_evidence_age_hours") is not None:
                request["max_evidence_age"] = int(state.scope["max_evidence_age_hours"] * 3600)
            plan = plan_shadow(request, state.old["evidence"], state.output, args.engine, schema=PLANNER_SCHEMA)
            reason = plan.get("expand_reason") or plan.get("transport_fallback")
        except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
            reason = "planner_unavailable"
        if not reason:
            old_cases = state.old["cases"]
            new = sorted(cases.keys() - old_cases.keys())
            # Volatile cases depend on the clock or other uncontrolled state: never reused.
            volatile = sorted(node for node, case in cases.items() if is_volatile(state.scope, case))
            # The bounded decision: planned baseline cases that ran, new and volatile cases.
            planned = sorted((set(plan["selected"]) & cases.keys()) | set(new) | set(volatile))
            for node in new:
                plan["reasons"][node] = "new case"
            for node in volatile:
                plan["reasons"][node] = "volatile"
            if version != state.old["version"]:
                reason = "runner_version_changed"
            elif not state.narrowed and unexplained_removals(state.old, cases, inputs):
                reason, reusable = "collection_changed", False
    planning_seconds = time.monotonic() - started
    if not complete and reason != "inputs_changed_during_run":
        reason = "incomplete_run"
    selected = sorted(cases if reason else planned)
    if reason:
        by_reason = {reason: len(selected)} if selected else {}
    else:
        old_unresolved = set(state.old["unresolved"])
        old_cases = state.old["cases"]
        by_reason = collections.Counter(
            "volatile"
            if plan["reasons"][node] == "volatile"
            else "new_case"
            if plan["reasons"][node] == "new case"
            else "input_changed"
            if plan["reasons"][node] == "tracked input changed"
            else "unresolved_import"
            if old_cases.get(node, {}).get("group") in old_unresolved
            else "not_reusable"
            for node in selected
        )
    failed = sorted(node for node, case in cases.items() if case["outcome"] in {"failed", "error"})
    reported = write(
        state.output / "report.json",
        report(
            args,
            state,
            exit_code=code,
            complete=complete,
            expand_reason=reason,
            receipt_problem=receipt_problem,
            observed=len(cases),
            not_run=sum(case["outcome"] == "not_run" for case in cases.values()),
            planned_before_run=planned,
            selected=selected,
            selected_by_group=dict(
                collections.Counter(
                    cases[node]["group"] if cases[node]["group"] in mapped else "(unmapped)"
                    for node in selected
                    if node in cases
                )
            ),
            selected_by_reason=dict(by_reason),
            failures=failed,
            omitted_failures=(
                sorted(set(failed) - set(planned if planned is not None else selected)) if complete else None
            ),
            unmatched_consumers=unmatched if complete else [],
            unresolved_imports=unresolved,
            inert_overridden=derived.inert_overridden,
            narrowed=getattr(state, "narrowed", []),
            new_cases=len(cases.keys() - state.old["cases"].keys()) if state.old and complete else None,
            shared_changes=shared_changes(state.old, derived) if reason == "shared_input_changed" else None,
            planning_seconds=planning_seconds,
            full_run_seconds=elapsed,
        ),
    )
    if args.identities and identities:
        write_private(args.identities, identities)
    # A narrowed run's inventory is partial: it never becomes a baseline.
    if reported and reusable and complete and not state.narrowed:
        # Red runs keep their receipts: failed and not-run cases are recorded as not
        # passed, so a later plan always selects them and never reuses them.
        tests = {
            node: {"passed": case["outcome"] == "passed", "dependencies": dependencies[case["group"]]}
            for node, case in cases.items()
        }
        write(
            state.output / "baseline.json",
            {
                "schema": BASELINE_SCHEMA,
                "runner": args.runner,
                "commit": state.commit,
                "version": version,
                "cases": {
                    node: {"group": c["group"], "project": c["project"], "tags": c["tags"]} for node, c in cases.items()
                },
                "unresolved": sorted(unresolved),
                "components": derived.components,
                "shared_files": derived.shared_files,
                "evidence": {**inputs, "observed_at": state.observed_at, "tests": tests},
            },
        )
    print(
        f"DiffProwl {args.runner}: {len(selected)}/{len(cases)} planned; {reason or 'bounded plan'}",
        file=sys.stderr,
    )


def report(args, state, **fields):
    base = {
        "schema": REPORT_SCHEMA,
        "runner": getattr(args, "runner", None),
        "commit": getattr(state, "commit", None),
        "baseline_commit": state.old["commit"] if getattr(state, "old", None) else None,
        "shadow_only": True,
        "exit_code": None,
        "complete": False,
        "expand_reason": None,
        "receipt_problem": None,
        "pre_run_problem": getattr(state, "problem", None),
        "observed": 0,
        "not_run": 0,
        "planned_before_run": None,
        "selected": [],
        "selected_by_group": {},
        "failures": [],
        "omitted_failures": None,
        "external_inputs": getattr(state, "external", None),
        "unmatched_consumers": [],
        "unresolved_imports": {},
        "inert_overridden": [],
        "narrowed": [],
        "new_cases": None,
        "shared_changes": None,
        "observed_at": getattr(state, "observed_at", None),
        "selected_by_reason": {},
        "planning_seconds": getattr(state, "planning_seconds", None),
        "full_run_seconds": None,
    }
    return {**base, **fields}


def unobserved(args, state, code, elapsed):
    """The pre-run stage failed. Record that the native run happened, unclassified."""
    print(f"DiffProwl: {state.problem}; the command ran without observation", file=sys.stderr)
    if getattr(state, "output", None):
        write(
            state.output / "report.json",
            report(args, state, exit_code=code, expand_reason="observer_unavailable", full_run_seconds=elapsed),
        )


def observe(args, command, workspace, problem=None):
    state = types.SimpleNamespace(problem=problem, output=None, old=None, plan={})
    if problem and getattr(args, "output", None):
        try:
            args.output.resolve().mkdir(parents=True, exist_ok=False, mode=0o700)
            state.output = args.output.resolve()
        except OSError:
            pass
    if not problem:
        try:
            prepare(args, command, state)
        except ObservationError as error:
            state.problem = str(error)
        except Exception as error:  # noqa: BLE001 - the native run must still happen.
            state.problem = f"observer setup failed ({type(error).__name__})"
    # Rust owns the runner. Signal that planning is finished, then wait for
    # the normalized exit status and runtime before collecting its receipts.
    if args.runner == "playwright":
        (workspace / "playwright").touch()
    (workspace / "ready").touch()
    code_text, elapsed_text = sys.stdin.readline().split()
    code, elapsed = int(code_text), float(elapsed_text)
    try:
        if state.problem:
            unobserved(args, state, code, elapsed)
        else:
            finish(args, state, workspace / "results", code, elapsed)
    except Exception as error:  # noqa: BLE001 - report the collector failure without changing the native status.
        print(f"DiffProwl observation failed after the run ({type(error).__name__})", file=sys.stderr)
        return 1
    return 0


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ObservationError("invalid observer options")


def main(argv=None):
    engine, workspace, *argv = sys.argv[1:] if argv is None else argv
    workspace = Path(workspace)
    separator = argv.index("--") if "--" in argv else len(argv)
    command = argv[separator + 1 :]
    parser = Parser(description=__doc__, usage="diffprowl observe RUNNER [options] -- FULL_COMMAND ...")
    if not command:
        print("diffprowl observe: supply the full runner command after --", file=sys.stderr)
        return 2
    parser.add_argument("runner", choices=["playwright", "appium"])
    parser.add_argument("--scope", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--runtime-id", help="non-secret immutable identity of the external test environment")
    parser.add_argument(
        "--external-inputs", type=Path, help="JSON object of input names and versions outside the repository"
    )
    parser.add_argument(
        "--observation-time",
        type=int,
        help="Unix time of this observation (default: now); recorded in the baseline and compared with its maximum age",
    )
    parser.add_argument("--identities", type=Path, help="new owner-only file mapping case hashes to test names")
    try:
        args = parser.parse_args(argv[:separator])
    except ObservationError as error:
        # Keep what can be recovered so the report can still be placed.
        options = argv[:separator]
        output = next(
            (
                Path(value.split("=", 1)[1] if value.startswith("--output=") else options[index + 1])
                for index, value in enumerate(options)
                if value.startswith("--output=") or (value == "--output" and index + 1 < len(options))
            ),
            None,
        )
        runner = options[0] if options and options[0] in {"playwright", "appium"} else None
        return observe(types.SimpleNamespace(runner=runner, output=output), command, workspace, str(error))
    args.engine = Path(engine).resolve()
    return observe(args, command, workspace)


if __name__ == "__main__":
    sys.exit(main())
