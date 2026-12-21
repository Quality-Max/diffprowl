"""Generate a small, entirely synthetic 30-position Playwright ledger on stdout."""

import json


def cost(seconds):
    return {"cpu_seconds": seconds, "wall_seconds": seconds}


def entry(position):
    # A fallback before the fifth bounded plan moves the first audit to position six.
    fallback = "shared_input_changed" if position == 3 else None
    ids = ["synthetic-a", "synthetic-b"]
    selected = ids if fallback else ids[:1]
    expected = dict(
        commit=f"revision-{position}",
        baseline_commit="base",
        version="fixture",
        baseline_hash="baseline",
        inventory_hash="inventory",
        list_hash="list",
        observation_hash=f"observation-{position}",
    )
    pairs = []
    for repeat in range(3):
        arms = []
        for role in ("full", "trial"):
            subset = role == "trial" and not fallback
            duration = 4 if subset else 10
            cases = {
                key: dict(project="desktop", outcome="expected", expected="passed", attempts=["passed"])
                for key in (selected if subset else ids)
            }
            arms.append(
                dict(
                    role=role,
                    mode="subset" if subset else "full",
                    cases=cases,
                    exit_code=0,
                    reset_hash=f"reset-{position}-{repeat}-{role}",
                    total=cost(duration),
                    preparation=cost(1),
                    execution=cost(duration - 2),
                )
            )
        if repeat == 1:
            arms.reverse()
        pairs.append(
            dict(
                arms=arms,
                differences={
                    key: []
                    for key in ("omitted", "only_full", "only_trial", "skips", "retries", "attempts", "outcomes")
                },
            )
        )
    receipt = dict(
        schema=1,
        verdict="agreement",
        unstable=[],
        environment_hash="synthetic",
        workers=1,
        project=None,
        config=None,
        pairs=pairs,
        total=cost(61 if fallback else 43),
        pins=dict(
            **expected,
            planned=None if fallback else selected,
            selected=selected,
            fallback=fallback,
            original_failures=[],
            original_omissions=[],
        ),
    )
    return dict(
        pr=position,
        plan="full" if fallback else "bounded",
        fallback=fallback,
        expected=expected,
        inventory=dict.fromkeys(ids, "desktop"),
        selected=selected,
        receipt=receipt,
        planning=cost(0.2),
        retrieval=cost(0.2),
        observer=cost(0.2),
        transfer=cost(0.2),
        cold_start=cost(0.2),
    )


def ledger():
    return dict(
        schema=1,
        lane=dict(environment_hash="synthetic", workers=1, config=None, project=None, version="fixture"),
        targets=cost(50),
        initial_profile=cost(10),
        publication=cost(10),
        refreshes=[cost(10)],
        other_actual=cost(12),
        entries=[entry(i) for i in range(1, 31)],
    )


if __name__ == "__main__":
    print(json.dumps(ledger()))
