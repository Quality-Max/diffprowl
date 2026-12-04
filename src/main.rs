use diffprowl::{
    Result,
    evidence::{Evidence, Replay, read_json, write_json},
    experiment,
    fixture::Defect,
};
use std::path::Path;

fn main() {
    match cli() {
        Ok(code) => std::process::exit(code),
        Err(error) => {
            eprintln!("diffprowl: {error}");
            std::process::exit(2);
        }
    }
}

fn qualify(args: &[String]) -> Result<i32> {
    let mut args = args.to_vec();
    let python = if let Some(index) = args.iter().position(|arg| arg == "--python") {
        if index + 1 >= args.len() {
            return Err("--python requires an executable path".into());
        }
        let executable = args.remove(index + 1);
        args.remove(index);
        executable
    } else {
        "python3".into()
    };
    if args.len() < 4 {
        return Err("qualify requires REPOSITORY SCOPE.json CAMPAIGN.json OUTPUT_DIR [--python PYTHON] [--timeout SECONDS] [--full-every N]".into());
    }
    let mut adapter_args = args[..4].to_vec();
    adapter_args.push(std::env::current_exe()?.to_string_lossy().into_owned());
    adapter_args.extend_from_slice(&args[4..]);
    run_adapter(
        &python,
        "qualify.py",
        serde_json::json!({
            "shadow.py": include_str!("../adapter/shadow.py"),
            "qualify.py": include_str!("../adapter/qualify.py"),
        }),
        &adapter_args,
    )
}

fn observe(args: &[String]) -> Result<i32> {
    // Exit 2 is reserved for a missing command. Once a command is known it runs
    // exactly once and its status is returned, even if the observer cannot start.
    let Some(command) = args
        .iter()
        .position(|arg| arg == "--")
        .map(|index| &args[index + 1..])
        .filter(|command| !command.is_empty())
    else {
        return Err("supply the full runner command after --".into());
    };
    let state = ObserverState::create();
    let mut adapter_args = vec![std::env::current_exe()?.to_string_lossy().into_owned()];
    adapter_args.extend_from_slice(args);
    let adapter = adapter_command(
        "python3",
        "e2e.py",
        serde_json::json!({
            "shadow.py": include_str!("../adapter/shadow.py"),
            "e2e.py": include_str!("../adapter/e2e.py"),
            "js_closure.py": include_str!("../adapter/js_closure.py"),
            "playwright_reporter.cjs": include_str!("../adapter/playwright_reporter.cjs"),
        }),
        &adapter_args,
    )
    .and_then(|mut adapter| {
        if let Some(state) = &state {
            adapter.env(OBSERVER_STATE, &state.directory);
        }
        Ok(adapter.status()?)
    });
    match (&state, adapter) {
        // The adapter removed the marker, so it started the command: never run it again.
        (Some(state), Ok(status)) if !state.pending() => {
            Ok(state.exit_code().unwrap_or_else(|| exit_code(status)))
        }
        (None, Ok(status)) => Ok(exit_code(status)),
        _ => Ok(run_unobserved(args, command)),
    }
}

const OBSERVER_STATE: &str = "DIFFPROWL_OBSERVER_STATE";

/// A private directory holding a `pending` marker that the adapter removes just
/// before it starts the native command, and the command's exit status afterwards.
struct ObserverState {
    directory: std::path::PathBuf,
}

impl ObserverState {
    fn create() -> Option<Self> {
        let nonce = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .ok()?
            .as_nanos();
        let directory =
            std::env::temp_dir().join(format!("diffprowl-observer-{}-{nonce}", std::process::id()));
        let mut builder = std::fs::DirBuilder::new();
        #[cfg(unix)]
        std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
        builder.create(&directory).ok()?;
        let state = Self { directory };
        std::fs::write(state.directory.join("pending"), b"").ok()?;
        Some(state)
    }

    fn pending(&self) -> bool {
        self.directory.join("pending").exists()
    }

    fn exit_code(&self) -> Option<i32> {
        std::fs::read_to_string(self.directory.join("exit"))
            .ok()?
            .trim()
            .parse()
            .ok()
    }
}

impl Drop for ObserverState {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.directory);
    }
}

fn exit_code(status: std::process::ExitStatus) -> i32 {
    #[cfg(unix)]
    if let Some(signal) = std::os::unix::process::ExitStatusExt::signal(&status) {
        return 128 + signal;
    }
    status.code().unwrap_or(2)
}

/// The adapter could not start (no python3, a broken interpreter): run the
/// command directly and record that it was not observed.
fn run_unobserved(args: &[String], command: &[String]) -> i32 {
    eprintln!("DiffProwl observer unavailable; the command ran without observation");
    let options = &args[..args.len() - command.len() - 1];
    let output = options.iter().enumerate().find_map(|(index, arg)| {
        arg.strip_prefix("--output=")
            .map(str::to_owned)
            .or_else(|| (arg == "--output").then(|| options.get(index + 1).cloned())?)
    });
    let output = output.and_then(|path| {
        let path = std::path::PathBuf::from(path);
        let mut builder = std::fs::DirBuilder::new();
        builder.recursive(false);
        #[cfg(unix)]
        std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
        if let Some(parent) = path.parent().filter(|p| !p.as_os_str().is_empty()) {
            std::fs::create_dir_all(parent).ok()?;
        }
        builder.create(&path).ok().map(|()| path)
    });
    let started = std::time::Instant::now();
    let code = match std::process::Command::new(&command[0])
        .args(&command[1..])
        .status()
    {
        Ok(status) => exit_code(status),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => 127,
        Err(_) => 126,
    };
    if let Some(output) = output {
        let runner = options
            .first()
            .filter(|runner| matches!(runner.as_str(), "playwright" | "appium"));
        let report = serde_json::json!({
            "schema": 2,
            "runner": runner,
            "commit": null,
            "baseline_commit": null,
            "shadow_only": true,
            "exit_code": code,
            "complete": false,
            "expand_reason": "observer_unavailable",
            "receipt_problem": null,
            "pre_run_problem": "observer adapter could not start",
            "observed": 0,
            "not_run": 0,
            "planned_before_run": null,
            "selected": [],
            "selected_by_group": {},
            "failures": [],
            "omitted_failures": null,
            "external_inputs": null,
            "unmatched_consumers": [],
            "unresolved_imports": {},
            "inert_overridden": [],
            "narrowed": [],
            "new_cases": null,
            "shared_changes": null,
            "observed_at": null,
            "selected_by_reason": {},
            "planning_seconds": null,
            "full_run_seconds": started.elapsed().as_secs_f64(),
        });
        if let Ok(text) = serde_json::to_string_pretty(&report) {
            let _ = std::fs::write(output.join("report.json"), text + "\n");
        }
    }
    code
}

fn run_adapter(
    python: &str,
    entry: &str,
    sources: serde_json::Value,
    args: &[String],
) -> Result<i32> {
    let status = adapter_command(python, entry, sources, args)?.status()?;
    Ok(status.code().unwrap_or(2))
}

fn adapter_command(
    python: &str,
    entry: &str,
    sources: serde_json::Value,
    args: &[String],
) -> Result<std::process::Command> {
    // Embed the adapter so a copied release binary does not need a source checkout.
    // Materialize it temporarily because pytest workers launch shadow.py by path.
    let bootstrap = r#"import json, pathlib, runpy, sys, tempfile
sources = json.loads(sys.argv.pop(1))
with tempfile.TemporaryDirectory(prefix="diffprowl-adapter-") as directory:
    root = pathlib.Path(directory)
    for name, source in sources.items():
        (root / name).write_text(source)
    sys.path.insert(0, directory)
    sys.argv[0] = str(root / sys.argv.pop(1))
    runpy.run_path(sys.argv[0], run_name="__main__")
"#;
    let mut command = std::process::Command::new(python);
    command
        .arg("-c")
        .arg(bootstrap)
        .arg(serde_json::to_string(&sources)?)
        .arg(entry)
        .args(args);
    Ok(command)
}

fn cli() -> Result<i32> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.first().map(String::as_str) {
        Some("--version" | "-V") if args.len() == 1 => {
            println!("diffprowl {}", env!("CARGO_PKG_VERSION"));
            Ok(0)
        }
        Some("observe") => observe(&args[1..]),
        Some("qualify") => qualify(&args[1..]),
        Some("shadow-plan") if args.len() == 2 => {
            let request = read_json(Path::new(&args[1]))?;
            println!(
                "{}",
                serde_json::to_string_pretty(&diffprowl::shadow::plan(request)?)?
            );
            Ok(0)
        }
        Some("demo") if (2..=4).contains(&args.len()) => {
            let directory = Path::new(&args[1]);
            std::fs::create_dir_all(directory)?;
            let seeds = args.get(2).map(|s| s.parse()).transpose()?.unwrap_or(32);
            let repetitions = args.get(3).map(|s| s.parse()).transpose()?.unwrap_or(25);
            let report = experiment::demo(directory, seeds, repetitions)?;
            let artifact = write_json(directory, &report)?;
            println!("{}", serde_json::to_string_pretty(&report)?);
            eprintln!("Report: {}", directory.join(artifact).display());
            Ok(i32::from(
                !report.no_selection_misses || !report.all_expected_defects_detected,
            ))
        }
        Some("run") if (3..=5).contains(&args.len()) => {
            let directory = Path::new(&args[1]);
            let defect = Defect::ALL
                .into_iter()
                .find(|d| d.name() == args[2])
                .ok_or("unknown defect")?;
            let seeds = args.get(3).map(|s| s.parse()).transpose()?.unwrap_or(32);
            let baseline: Option<Evidence> =
                args.get(4).map(|p| read_json(Path::new(p))).transpose()?;
            std::fs::create_dir_all(directory)?;
            let report = experiment::execute(directory, defect, seeds, baseline.as_ref())?;
            let artifact = write_json(directory, &report)?;
            println!("{}", serde_json::to_string_pretty(&report)?);
            eprintln!("Report: {}", directory.join(artifact).display());
            Ok(i32::from(!report.failures.is_empty()))
        }
        Some("replay") if args.len() == 2 => {
            let replay: Replay = read_json(Path::new(&args[1]))?;
            replay.verify()?;
            println!(
                "Replay matched: {} events, failures={:?}",
                replay.expected.trace.len(),
                replay.expected.failures
            );
            Ok(0)
        }
        Some("help" | "--help" | "-h") | None => {
            println!(
                "diffprowl demo OUTPUT_DIR [SEEDS=32] [REPETITIONS=25]\ndiffprowl run OUTPUT_DIR DEFECT [SEEDS=32] [BASELINE_EVIDENCE.json]\ndiffprowl replay REPLAY.json\ndiffprowl shadow-plan REQUEST.json\ndiffprowl observe <playwright|appium> --scope SCOPE.json --output NEW_DIR [--baseline BASELINE.json] [--runtime-id ID] [--external-inputs NAMES.json] [--observation-time UNIX_SECONDS] [--identities NEW_PRIVATE_FILE] -- FULL_COMMAND ...\ndiffprowl qualify REPOSITORY SCOPE.json CAMPAIGN.json OUTPUT_DIR [--python PYTHON] [--timeout SECONDS] [--full-every N]\n\nDefects: none, double_release, missing_authorization, lost_cancellation, double_settlement, duplicate_submission\nExit codes: 0 success/matching replay, 1 detected regression or failed experiment, 2 invalid input/I/O.\nobserve exits with the observed command's status; 2 only when no command follows --.\nLocal fixture only. Evidence is trusted local input, not a signed CI attestation."
            );
            Ok(0)
        }
        _ => Err("invalid arguments; use --help".into()),
    }
}
