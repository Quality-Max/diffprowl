//! Conservative planning for externally collected, real-workflow evidence.
use crate::Result;
use serde::{Deserialize, Deserializer, Serialize};
use std::collections::{BTreeMap, BTreeSet};

// Absent fields default to None. A supplied field keeps its presence even when null.
fn present_time<'de, D>(deserializer: D) -> std::result::Result<Option<Option<u64>>, D::Error>
where
    D: Deserializer<'de>,
{
    Option::<u64>::deserialize(deserializer).map(Some)
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct Baseline {
    pub shared: String,
    pub symbols: BTreeMap<String, String>,
    pub tests: BTreeMap<String, TestEvidence>,
    /// Schema 3: Unix time at which this evidence was observed.
    #[serde(
        default,
        deserialize_with = "present_time",
        skip_serializing_if = "Option::is_none"
    )]
    pub observed_at: Option<Option<u64>>,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct TestEvidence {
    pub passed: bool,
    pub dependencies: BTreeSet<String>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Request {
    pub schema: u32,
    pub shared: String,
    pub symbols: BTreeMap<String, String>,
    pub baseline: Option<Baseline>,
    /// Schema 3: Unix time of this request's observation. Supplied by the caller so
    /// that the same request always produces the same plan.
    #[serde(default, deserialize_with = "present_time")]
    pub observed_at: Option<Option<u64>>,
    /// Schema 3: maximum age in seconds of reusable evidence.
    #[serde(default, deserialize_with = "present_time")]
    pub max_evidence_age: Option<Option<u64>>,
}

#[derive(Debug, Serialize)]
pub struct Plan {
    pub expand: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub expand_reason: Option<ExpandReason>,
    pub selected: Vec<String>,
    pub reasons: BTreeMap<String, String>,
}

#[derive(Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum ExpandReason {
    NoBaseline,
    EmptyBaseline,
    SharedInputChanged,
    EvidenceExpired,
    RemovedModule,
    RemovedExternalInput,
    InventoryChanged,
}

#[derive(PartialEq, Eq)]
enum InputKind {
    Function,
    File,
    Directory,
    Closure,
    Module,
    Session,
    Unobserved,
    External,
}

/// Schema 3 adds `external:<name>`: an input outside the repository, such as a
/// container image digest, whose consumers the application declares.
fn input_kind(key: &str, schema: u32) -> Option<InputKind> {
    use InputKind::*;
    match key.split_once(':') {
        Some(("external", name)) if schema >= 3 && !name.trim().is_empty() => Some(External),
        Some(("function", name)) if !name.is_empty() => Some(Function),
        Some(("file", path)) if !path.is_empty() => Some(File),
        Some(("directory", _)) => Some(Directory),
        Some(("closure", name)) if !name.is_empty() => Some(Closure),
        Some(("module", path)) if !path.is_empty() => Some(Module),
        None if key == "session" => Some(Session),
        None if key == "unobserved" => Some(Unobserved),
        _ => None,
    }
}

fn inventory_expansion(request: &Request, old: &Baseline) -> Option<ExpandReason> {
    use ExpandReason::*;
    if request.schema == 1 {
        return old
            .symbols
            .keys()
            .ne(request.symbols.keys())
            .then_some(InventoryChanged);
    }

    let mut inventory_changed = old.symbols.is_empty() || request.symbols.is_empty();
    let removed: Vec<_> = old
        .symbols
        .keys()
        .filter(|key| !request.symbols.contains_key(*key))
        .collect();
    if removed
        .iter()
        .any(|key| input_kind(key, request.schema) == Some(InputKind::Module))
    {
        return Some(RemovedModule);
    }
    // Schema 3 closures belong to one test file each: a new file brings new tests,
    // which callers must run, and a removed file selects the tests that used it.
    let per_file_closures = request.schema >= 3;
    for key in removed {
        match input_kind(key, request.schema) {
            // The environment no longer supplies an input that evidence depended on.
            Some(InputKind::External) => return Some(RemovedExternalInput),
            Some(InputKind::Function | InputKind::File | InputKind::Directory) => {}
            Some(InputKind::Closure) if per_file_closures => {}
            _ => inventory_changed = true,
        }
    }
    if inventory_changed
        || request.symbols.keys().any(|key| {
            let kind = input_kind(key, request.schema);
            kind != Some(InputKind::Function)
                && !(per_file_closures && kind == Some(InputKind::Closure))
                && !old.symbols.contains_key(key)
        })
    {
        return Some(InventoryChanged);
    }
    None
}

/// Evidence without an observation time, or observed after the request, has no
/// known age and is treated as expired.
fn expired(request: &Request, old: &Baseline) -> bool {
    match (
        request.max_evidence_age.flatten(),
        request.observed_at.flatten(),
        old.observed_at.flatten(),
    ) {
        (None, _, _) => false,
        (Some(max), Some(now), Some(then)) => now < then || now - then > max,
        _ => true,
    }
}

pub fn plan(request: Request) -> Result<Plan> {
    if !matches!(request.schema, 1..=3) || (request.schema == 1 && request.symbols.is_empty()) {
        return Err("invalid shadow request schema or empty symbol inventory".into());
    }
    if request.schema >= 2 {
        if request.shared.trim().is_empty()
            || request
                .baseline
                .iter()
                .any(|old| old.shared.trim().is_empty())
        {
            return Err("missing shared fingerprint in shadow request".into());
        }
        for (key, fingerprint) in request
            .symbols
            .iter()
            .chain(request.baseline.iter().flat_map(|old| old.symbols.iter()))
        {
            if input_kind(key, request.schema).is_none() {
                return Err("invalid typed input key in shadow request".into());
            }
            if fingerprint.trim().is_empty() {
                return Err("missing typed input fingerprint in shadow request".into());
            }
        }
    }

    let timed = request.observed_at.is_some()
        || request.max_evidence_age.is_some()
        || request.baseline.iter().any(|old| old.observed_at.is_some());
    if timed && request.schema < 3 {
        return Err("observation times need shadow request schema 3".into());
    }
    if request.max_evidence_age.flatten().is_some() && request.observed_at.flatten().is_none() {
        return Err("a maximum evidence age needs the request's observation time".into());
    }

    use ExpandReason::*;
    let expansion = match &request.baseline {
        None => Some(NoBaseline),
        Some(old) if old.shared != request.shared => Some(SharedInputChanged),
        Some(old) if expired(&request, old) => Some(EvidenceExpired),
        Some(old) => inventory_expansion(&request, old)
            .or_else(|| old.tests.is_empty().then_some(EmptyBaseline)),
    };
    let mut result = Plan {
        expand: expansion.is_some(),
        expand_reason: if request.schema >= 2 { expansion } else { None },
        selected: Vec::new(),
        reasons: BTreeMap::new(),
    };
    let Some(old) = request.baseline else {
        return Ok(result);
    };
    let changed: BTreeSet<_> = if result.expand {
        BTreeSet::new()
    } else {
        old.symbols
            .iter()
            .filter(|(key, value)| request.symbols.get(*key) != Some(value))
            .map(|(key, _)| key)
            .collect()
    };
    for (id, evidence) in old.tests {
        let reason = if result.expand {
            Some("shared input or inventory changed")
        } else if !evidence.passed
            || evidence.dependencies.is_empty()
            || evidence
                .dependencies
                .iter()
                .any(|d| !old.symbols.contains_key(d))
        {
            Some("failed or incomplete dependency evidence")
        } else if evidence.dependencies.iter().any(|d| changed.contains(d)) {
            Some(if request.schema == 1 {
                "called function changed"
            } else {
                "tracked input changed"
            })
        } else {
            None
        };
        if let Some(reason) = reason {
            result.selected.push(id.clone());
            result.reasons.insert(id, reason.into());
        }
    }
    Ok(result)
}
