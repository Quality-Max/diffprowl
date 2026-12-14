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
    let Some((options, command)) = args
        .iter()
        .position(|arg| arg == "--")
        .map(|index| (&args[..index], &args[index + 1..]))
        .filter(|(_, command)| !command.is_empty())
    else {
        return Err("supply the full runner command after --".into());
    };

    let workspace = ObserverWorkspace::create();
    let observer = workspace.as_ref().and_then(|workspace| {
        let adapter_args = [
            std::env::current_exe().ok()?.to_string_lossy().into_owned(),
            workspace.0.to_string_lossy().into_owned(),
        ];
        adapter_command(
            "python3",
            "e2e.py",
            serde_json::json!({
                "shadow.py": include_str!("../adapter/shadow.py"),
                "e2e.py": include_str!("../adapter/e2e.py"),
                "js_closure.py": include_str!("../adapter/js_closure.py"),
            }),
            &adapter_args,
        )
        .ok()?
        .args(args)
        .env("TMPDIR", &workspace.0)
        .stdin(std::process::Stdio::piped())
        .spawn()
        .ok()
        .and_then(|mut child| {
            if wait_for_observer(&mut child, Some(&workspace.0.join("ready"))) {
                Some(child)
            } else {
                None
            }
        })
    });

    let mut native = std::process::Command::new(&command[0]);
    native.args(&command[1..]);
    if let Some(workspace) = &workspace {
        native.env("DIFFPROWL_RESULTS_DIR", workspace.0.join("results"));
        if options.first().is_some_and(|runner| runner == "playwright")
            || (observer.is_some() && workspace.0.join("playwright").is_file())
        {
            let reporter = workspace.0.join("playwright_reporter.cjs");
            if std::fs::write(
                &reporter,
                include_str!("../adapter/playwright_reporter.cjs"),
            )
            .is_ok()
            {
                native.env("DIFFPROWL_PLAYWRIGHT_REPORTER", reporter);
            }
        }
    }

    // Only Rust starts and waits for the native command. The adapter can exit
    // at any point without changing whether the command runs or its status.
    let started = std::time::Instant::now();
    let code = match native.status() {
        Ok(status) => exit_code(status),
        Err(error) if error.kind() == std::io::ErrorKind::NotFound => 127,
        Err(_) => 126,
    };
    let elapsed = started.elapsed().as_secs_f64();
    let observed = observer.is_some_and(|mut child| {
        use std::io::Write;
        if let Some(mut input) = child.stdin.take() {
            let _ = writeln!(input, "{code} {elapsed}");
        }
        wait_for_observer(&mut child, None)
    });
    if !observed {
        report_unobserved(options, code, elapsed);
    }
    Ok(code)
}

/// Wait for either preparation or completion. A stalled observer never owns
/// the runner's lifetime. The native command itself has no observer time limit.
fn wait_for_observer(child: &mut std::process::Child, ready: Option<&Path>) -> bool {
    use std::time::{Duration, Instant};
    let deadline = Instant::now() + Duration::from_secs(60);
    loop {
        match child.try_wait() {
            Ok(Some(status)) => return ready.is_none() && status.success(),
            Ok(None) => {}
            Err(_) => break,
        }
        if ready.is_some_and(Path::is_file) {
            return true;
        }
        if Instant::now() >= deadline {
            break;
        }
        std::thread::sleep(Duration::from_millis(10));
    }
    if child.kill().is_ok() {
        let _ = child.wait();
    } else {
        let _ = child.try_wait();
    }
    false
}

struct ObserverWorkspace(std::path::PathBuf);

impl ObserverWorkspace {
    fn create() -> Option<Self> {
        let nonce = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .ok()?
            .as_nanos();
        let name = format!("diffprowl-observer-{}-{nonce}", std::process::id());
        let mut builder = std::fs::DirBuilder::new();
        #[cfg(unix)]
        std::os::unix::fs::DirBuilderExt::mode(&mut builder, 0o700);
        let create = |parent: &Path| {
            let directory = std::path::absolute(parent).ok()?.join(&name);
            builder.create(&directory).ok()?;
            let workspace = Self(directory);
            builder.create(workspace.0.join("results")).ok()?;
            Some(workspace)
        };
        let workspace = create(&std::env::temp_dir());
        #[cfg(unix)]
        let workspace = workspace.or_else(|| create(Path::new("/tmp")));
        workspace
    }
}

impl Drop for ObserverWorkspace {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn exit_code(status: std::process::ExitStatus) -> i32 {
    #[cfg(unix)]
    if let Some(signal) = std::os::unix::process::ExitStatusExt::signal(&status) {
        return 128 + signal;
    }
    status.code().unwrap_or(2)
}

fn report_unobserved(options: &[String], code: i32, elapsed: f64) {
    eprintln!("DiffProwl observer unavailable; the command ran without observation");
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
            "pre_run_problem": "observer adapter did not complete",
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
            "full_run_seconds": elapsed,
        });
        if let Ok(text) = serde_json::to_string_pretty(&report) {
            let _ = std::fs::write(output.join("report.json"), text + "\n");
        }
    }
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
        Some("report") => run_adapter(
            "python3",
            "ci_report.py",
            serde_json::json!({
                "ci_report.py": include_str!("../adapter/ci_report.py"),
                "observation.py": include_str!("../adapter/observation.py"),
            }),
            &args[1..],
        ),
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
                "diffprowl demo OUTPUT_DIR [SEEDS=32] [REPETITIONS=25]\ndiffprowl run OUTPUT_DIR DEFECT [SEEDS=32] [BASELINE_EVIDENCE.json]\ndiffprowl replay REPLAY.json\ndiffprowl shadow-plan REQUEST.json\ndiffprowl observe <playwright|appium> --scope SCOPE.json --output NEW_DIR [--baseline BASELINE.json] [--runtime-id ID] [--external-inputs NAMES.json] [--observation-time UNIX_SECONDS] [--identities NEW_PRIVATE_FILE] -- FULL_COMMAND ...\ndiffprowl report DIRECTORY [--format json|markdown] [--case-hash SHA256]\ndiffprowl qualify REPOSITORY SCOPE.json CAMPAIGN.json OUTPUT_DIR [--python PYTHON] [--timeout SECONDS] [--full-every N]\n\nDefects: none, double_release, missing_authorization, lost_cancellation, double_settlement, duplicate_submission\nExit codes: 0 success/matching replay, 1 detected regression or failed experiment, 2 invalid input/I/O.\nobserve exits with the observed command's status; 2 only when no command follows --.\nLocal fixture only. Evidence is trusted local input, not a signed CI attestation."
            );
            Ok(0)
        }
        _ => Err("invalid arguments; use --help".into()),
    }
}
