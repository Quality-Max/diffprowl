use diffprowl::shadow::{Baseline, ExpandReason, Request, TestEvidence, plan};
use std::collections::{BTreeMap, BTreeSet};

fn request() -> Request {
    let symbols = BTreeMap::from([
        ("billing".into(), "v1".into()),
        ("ledger".into(), "v1".into()),
    ]);
    Request {
        schema: 1,
        shared: "same".into(),
        symbols: symbols.clone(),
        observed_at: None,
        max_evidence_age: None,
        baseline: Some(Baseline {
            shared: "same".into(),
            symbols,
            observed_at: None,
            tests: BTreeMap::from([
                (
                    "cancel".into(),
                    TestEvidence {
                        passed: true,
                        dependencies: BTreeSet::from(["billing".into()]),
                    },
                ),
                (
                    "refresh".into(),
                    TestEvidence {
                        passed: true,
                        dependencies: BTreeSet::from(["ledger".into()]),
                    },
                ),
            ]),
        }),
    }
}

#[test]
fn selects_changed_function_consumers() {
    let mut input = request();
    assert!(plan(request()).unwrap().selected.is_empty());
    input.symbols.insert("ledger".into(), "v2".into());
    let result = plan(input).unwrap();
    assert!(!result.expand);
    assert_eq!(result.selected, vec!["refresh"]);
}

#[test]
fn expands_for_shared_changes_inventory_and_missing_baseline() {
    let mut input = request();
    input.shared = "changed".into();
    assert!(plan(input).unwrap().expand);
    let mut input = request();
    input.symbols.remove("ledger");
    assert!(plan(input).unwrap().expand);
    let mut input = request();
    input.baseline = None;
    assert!(plan(input).unwrap().expand);
}

#[test]
fn failed_empty_and_unknown_dependencies_cannot_be_reused() {
    for mode in 0..3 {
        let mut input = request();
        let evidence = input
            .baseline
            .as_mut()
            .unwrap()
            .tests
            .get_mut("cancel")
            .unwrap();
        match mode {
            0 => evidence.passed = false,
            1 => evidence.dependencies.clear(),
            _ => {
                evidence.dependencies.insert("unknown".into());
            }
        }
        assert_eq!(plan(input).unwrap().selected, vec!["cancel"]);
    }
}

#[test]
fn rejects_unknown_schema_and_empty_inventory() {
    let mut input = request();
    input.schema = 3;
    assert!(plan(input).is_err());
    let mut input = request();
    input.symbols.clear();
    assert!(plan(input).is_err());
}

#[test]
fn legacy_expansion_keeps_the_schema_one_wire_format() {
    let mut input = request();
    input.symbols.insert("new_function".into(), "v1".into());
    assert_eq!(
        serde_json::to_value(plan(input).unwrap()).unwrap(),
        serde_json::json!({
            "expand": true,
            "selected": ["cancel", "refresh"],
            "reasons": {
                "cancel": "shared input or inventory changed",
                "refresh": "shared input or inventory changed"
            }
        })
    );
}

fn typed_request() -> Request {
    serde_json::from_value(serde_json::json!({
        "schema": 2,
        "shared": "same",
        "symbols": {
            "function:billing.py:cancel": "v1",
            "module:billing.py": "bindings-v1",
            "file:static/landing.html": "v1",
            "directory:": "v1",
            "closure:tests/test_landing.py": "v1",
            "session": "v1",
            "unobserved": "v1"
        },
        "baseline": {
            "shared": "same",
            "symbols": {
                "function:billing.py:cancel": "v1",
                "module:billing.py": "bindings-v1",
                "file:static/landing.html": "v1",
                "directory:": "v1",
                "closure:tests/test_landing.py": "v1",
                "session": "v1",
                "unobserved": "v1"
            },
            "tests": {
                "cancel": {"passed": true, "dependencies": ["function:billing.py:cancel", "session"]},
                "landing": {"passed": true, "dependencies": ["file:static/landing.html", "directory:", "closure:tests/test_landing.py", "session"]},
                "subprocess": {"passed": true, "dependencies": ["unobserved"]}
            }
        }
    }))
    .unwrap()
}

#[test]
fn typed_function_addition_keeps_valid_evidence_and_honors_other_changes() {
    let mut input = typed_request();
    input
        .symbols
        .insert("function:billing.py:refund".into(), "v1".into());
    let result = plan(input).unwrap();
    assert!(!result.expand);
    assert_eq!(result.expand_reason, None);
    assert!(result.selected.is_empty());

    let mut input = typed_request();
    input
        .symbols
        .insert("function:billing.py:refund".into(), "v1".into());
    input
        .symbols
        .insert("closure:tests/test_landing.py".into(), "v2".into());
    let result = plan(input).unwrap();
    assert!(!result.expand);
    assert_eq!(result.selected, ["landing"]);
    assert_eq!(result.reasons["landing"], "tracked input changed");
}

#[test]
fn typed_input_changes_and_trackable_removals_select_consumers() {
    for (key, expected) in [
        ("function:billing.py:cancel", vec!["cancel"]),
        ("file:static/landing.html", vec!["landing"]),
        ("directory:", vec!["landing"]),
        ("closure:tests/test_landing.py", vec!["landing"]),
        ("session", vec!["cancel", "landing"]),
        ("unobserved", vec!["subprocess"]),
    ] {
        let mut input = typed_request();
        input.symbols.insert(key.into(), "v2".into());
        let result = plan(input).unwrap();
        assert!(!result.expand, "{key}");
        assert_eq!(result.selected, expected, "{key}");
    }
    for (key, test) in [
        ("function:billing.py:cancel", "cancel"),
        ("file:static/landing.html", "landing"),
        ("directory:", "landing"),
    ] {
        let mut input = typed_request();
        input.symbols.remove(key);
        let result = plan(input).unwrap();
        assert!(!result.expand, "{key}");
        assert_eq!(result.selected, [test]);
        assert_eq!(result.reasons[test], "tracked input changed");
    }
}

#[test]
fn typed_expansion_reasons_are_stable_and_select_the_baseline_inventory() {
    for (reason, code) in [
        (ExpandReason::NoBaseline, "no_baseline"),
        (ExpandReason::EmptyBaseline, "empty_baseline"),
        (ExpandReason::SharedInputChanged, "shared_input_changed"),
        (ExpandReason::EvidenceExpired, "evidence_expired"),
        (ExpandReason::RemovedModule, "removed_module"),
        (ExpandReason::RemovedExternalInput, "removed_external_input"),
        (ExpandReason::InventoryChanged, "inventory_changed"),
    ] {
        let mut input = typed_request();
        let expected = match reason {
            ExpandReason::NoBaseline => {
                input.baseline = None;
                vec![]
            }
            ExpandReason::EmptyBaseline => {
                input.baseline.as_mut().unwrap().tests.clear();
                vec![]
            }
            ExpandReason::SharedInputChanged => {
                input.shared = "v2".into();
                vec!["cancel", "landing", "subprocess"]
            }
            ExpandReason::RemovedModule => {
                // Removed modules take precedence over other inventory changes.
                input.symbols.remove("module:billing.py");
                input.symbols.remove("closure:tests/test_landing.py");
                vec!["cancel", "landing", "subprocess"]
            }
            ExpandReason::EvidenceExpired => {
                input.schema = 3;
                input.observed_at = Some(Some(100));
                input.max_evidence_age = Some(Some(10));
                input.baseline.as_mut().unwrap().observed_at = Some(Some(1));
                vec!["cancel", "landing", "subprocess"]
            }
            ExpandReason::RemovedExternalInput => {
                input.schema = 3;
                input
                    .baseline
                    .as_mut()
                    .unwrap()
                    .symbols
                    .insert("external:image:app".into(), "v1".into());
                vec!["cancel", "landing", "subprocess"]
            }
            ExpandReason::InventoryChanged => {
                input.symbols.insert("module:new.py".into(), "v1".into());
                vec!["cancel", "landing", "subprocess"]
            }
        };
        let result = plan(input).unwrap();
        assert!(result.expand);
        assert_eq!(result.expand_reason, Some(reason));
        assert_eq!(result.selected, expected);
        assert_eq!(serde_json::to_value(result).unwrap()["expand_reason"], code);
    }
}

#[test]
fn typed_plans_cannot_reuse_unknown_dependencies_or_invalid_inventories() {
    let mut input = typed_request();
    input
        .baseline
        .as_mut()
        .unwrap()
        .tests
        .get_mut("cancel")
        .unwrap()
        .dependencies
        .insert("function:billing.py:unknown".into());
    let result = plan(input).unwrap();
    assert!(!result.expand);
    assert_eq!(result.selected, ["cancel"]);
    assert_eq!(
        result.reasons["cancel"],
        "failed or incomplete dependency evidence"
    );

    for key in ["untagged", "plugin:unknown", "module:", "session:other"] {
        let mut input = typed_request();
        input.symbols.insert(key.into(), "v1".into());
        assert!(plan(input).is_err(), "{key}");
        let mut input = typed_request();
        input
            .baseline
            .as_mut()
            .unwrap()
            .symbols
            .insert(key.into(), "v1".into());
        assert!(plan(input).is_err(), "{key}");
    }
}

#[test]
fn matching_blank_fingerprints_cannot_authorize_reuse() {
    for missing in ["", " \t"] {
        let mut input = typed_request();
        input.shared = missing.into();
        input.baseline.as_mut().unwrap().shared = missing.into();
        assert!(plan(input).is_err());

        let mut input = typed_request();
        let key = "function:billing.py:cancel";
        input.symbols.insert(key.into(), missing.into());
        input
            .baseline
            .as_mut()
            .unwrap()
            .symbols
            .insert(key.into(), missing.into());
        assert!(plan(input).is_err());
    }
}

#[test]
fn cli_reports_the_build_version() {
    for flag in ["--version", "-V"] {
        let result = std::process::Command::new(env!("CARGO_BIN_EXE_diffprowl"))
            .arg(flag)
            .output()
            .unwrap();
        assert!(result.status.success());
        assert_eq!(
            String::from_utf8(result.stdout).unwrap().trim(),
            concat!("diffprowl ", env!("CARGO_PKG_VERSION"))
        );
    }
}

fn external_request() -> Request {
    serde_json::from_value(serde_json::json!({
        "schema": 3,
        "shared": "same",
        "symbols": {"external:image:app-a": "a1", "external:image:app-b": "b1", "file:tests/data.json": "v1"},
        "baseline": {
            "shared": "same",
            "symbols": {"external:image:app-a": "a1", "external:image:app-b": "b1", "file:tests/data.json": "v1"},
            "tests": {
                "a": {"passed": true, "dependencies": ["external:image:app-a"]},
                "b": {"passed": true, "dependencies": ["external:image:app-b", "file:tests/data.json"]},
                "both": {"passed": true, "dependencies": ["external:image:app-a", "external:image:app-b"]}
            }
        }
    }))
    .unwrap()
}

#[test]
fn a_changed_external_digest_selects_only_its_declared_consumers() {
    assert!(plan(external_request()).unwrap().selected.is_empty());
    let mut input = external_request();
    input
        .symbols
        .insert("external:image:app-b".into(), "b2".into());
    let result = plan(input).unwrap();
    assert!(!result.expand);
    assert_eq!(result.selected, ["b", "both"]);
    assert_eq!(result.reasons["b"], "tracked input changed");
}

#[test]
fn a_removed_or_added_external_input_expands_with_its_own_reason() {
    let mut input = external_request();
    input.symbols.remove("external:image:app-a");
    let result = plan(input).unwrap();
    assert_eq!(
        result.expand_reason,
        Some(ExpandReason::RemovedExternalInput)
    );
    assert_eq!(
        serde_json::to_value(&result).unwrap()["expand_reason"],
        "removed_external_input"
    );
    assert_eq!(result.selected, ["a", "b", "both"]);

    let mut input = external_request();
    input.symbols.insert("external:queue".into(), "q1".into());
    assert_eq!(
        plan(input).unwrap().expand_reason,
        Some(ExpandReason::InventoryChanged)
    );

    // A removed module still takes precedence.
    let mut input = external_request();
    input.symbols.remove("external:image:app-a");
    input.symbols.insert("module:x.py".into(), "v1".into());
    input
        .baseline
        .as_mut()
        .unwrap()
        .symbols
        .insert("module:gone.py".into(), "v1".into());
    assert_eq!(
        plan(input).unwrap().expand_reason,
        Some(ExpandReason::RemovedModule)
    );
}

#[test]
fn external_keys_need_schema_3_and_a_name() {
    let mut input = external_request();
    input.schema = 2;
    assert!(plan(input).is_err());
    for key in ["external:", "external: "] {
        let mut input = external_request();
        input.symbols.insert(key.into(), "v1".into());
        assert!(plan(input).is_err(), "{key}");
    }
    // Schema 2 requests are unchanged by schema 3.
    let mut input = typed_request();
    input.schema = 3;
    assert!(plan(input).unwrap().selected.is_empty());
}

#[test]
fn schema_3_closures_come_and_go_with_their_test_files() {
    let request = |current: serde_json::Value| -> Request {
        serde_json::from_value(serde_json::json!({
            "schema": 3,
            "shared": "same",
            "symbols": current,
            "baseline": {
                "shared": "same",
                "symbols": {"closure:a.spec.ts": "a1", "closure:b.spec.ts": "b1"},
                "tests": {
                    "a": {"passed": true, "dependencies": ["closure:a.spec.ts"]},
                    "b": {"passed": true, "dependencies": ["closure:b.spec.ts"]}
                }
            }
        }))
        .unwrap()
    };
    // A new spec file: existing evidence stays valid.
    let result = plan(request(serde_json::json!({
        "closure:a.spec.ts": "a1", "closure:b.spec.ts": "b1", "closure:c.spec.ts": "c1"
    })))
    .unwrap();
    assert!(!result.expand);
    assert!(result.selected.is_empty());
    // A removed spec file selects only its own tests.
    let result = plan(request(serde_json::json!({"closure:a.spec.ts": "a1"}))).unwrap();
    assert!(!result.expand);
    assert_eq!(result.selected, ["b"]);
    // Schema 2 keeps treating closure inventory changes as expansions.
    let mut input = request(serde_json::json!({"closure:a.spec.ts": "a1"}));
    input.schema = 2;
    assert_eq!(
        plan(input).unwrap().expand_reason,
        Some(ExpandReason::InventoryChanged)
    );
}

fn aged(now: u64, then: Option<u64>, max: Option<u64>) -> Request {
    let mut input = external_request();
    input.observed_at = Some(Some(now));
    input.max_evidence_age = max.map(Some);
    input.baseline.as_mut().unwrap().observed_at = then.map(Some);
    input
}

#[test]
fn evidence_older_than_the_maximum_age_expands_with_its_own_reason() {
    let day = 86_400;
    let fresh = plan(aged(10 * day, Some(9 * day), Some(2 * day))).unwrap();
    assert!(!fresh.expand);
    assert!(fresh.selected.is_empty());
    let boundary = plan(aged(11 * day, Some(9 * day), Some(2 * day))).unwrap();
    assert!(!boundary.expand);
    for (now, then) in [
        (12 * day, Some(9 * day)),
        (10 * day, None),
        (8 * day, Some(9 * day)),
    ] {
        let result = plan(aged(now, then, Some(2 * day))).unwrap();
        assert_eq!(
            result.expand_reason,
            Some(ExpandReason::EvidenceExpired),
            "{now} {then:?}"
        );
        assert_eq!(result.selected, ["a", "b", "both"]);
        assert_eq!(
            serde_json::to_value(&result).unwrap()["expand_reason"],
            "evidence_expired"
        );
    }
    // Without a maximum age, times are recorded but never expire evidence.
    assert!(!plan(aged(100 * day, Some(day), None)).unwrap().expand);
    // A changed shared fingerprint still takes precedence.
    let mut input = aged(12 * day, Some(9 * day), Some(2 * day));
    input.shared = "changed".into();
    assert_eq!(
        plan(input).unwrap().expand_reason,
        Some(ExpandReason::SharedInputChanged)
    );
}

#[test]
fn evidence_age_needs_schema_3_and_an_explicit_observation_time() {
    let mut input = aged(10, Some(9), Some(5));
    input.observed_at = None;
    assert!(plan(input).is_err());
    let mut input = typed_request();
    input.observed_at = Some(Some(10));
    assert!(plan(input).is_err());
    let mut input = typed_request();
    input.baseline.as_mut().unwrap().observed_at = Some(Some(10));
    assert!(plan(input).is_err());
}

#[test]
fn legacy_schemas_reject_each_observation_time_field_even_when_null() {
    use serde_json::{Value, json};

    for schema in 1..=3 {
        let input = json!({
            "schema": schema,
            "shared": "fingerprint",
            "symbols": {"file:case": "same"},
            "baseline": {
                "shared": "fingerprint",
                "symbols": {"file:case": "same"},
                "tests": {"case": {"passed": true, "dependencies": ["file:case"]}}
            }
        });
        assert!(plan(serde_json::from_value(input.clone()).unwrap()).is_ok());
        for path in ["/observed_at", "/max_evidence_age", "/baseline/observed_at"] {
            let mut input = input.clone();
            let (parent, field) = path.rsplit_once('/').unwrap();
            input.pointer_mut(parent).unwrap()[field] = Value::Null;
            let result = plan(serde_json::from_value(input).unwrap());
            if schema < 3 {
                assert_eq!(
                    result.unwrap_err().to_string(),
                    "observation times need shadow request schema 3",
                    "{path} in schema {schema}"
                );
            } else {
                assert!(!result.unwrap().expand, "{path} in schema {schema}");
            }
        }
    }
}
