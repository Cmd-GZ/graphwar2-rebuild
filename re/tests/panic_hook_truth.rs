//! tools/panic_hook_oracle.py executes the installed callback on two ELF and
//! four Mach-O images. The child process test alone changes the Rust hook.
use gw2_rebuild::backtracer::{merged_panic_log, panic_log_line, version_line, Backtracer};
use gw2_rebuild::graphwar_version::graphwar_version_get_full_version;
use serde::Deserialize;
use std::{env, fs, panic, process, sync::mpsc, thread};

#[derive(Deserialize)]
struct Sample {
    case: String,
    existing: Option<String>,
    padding: usize,
    name: Option<String>,
    kind: String,
    msg: String,
    events: Vec<String>,
    text: Option<String>,
}

#[test]
fn log_bytes_match_original_callbacks() {
    let version = graphwar_version_get_full_version();
    assert_eq!((version.as_str(), version.capacity()), ("2.0.60", 8));
    let header = version_line(&version, Some("Synthetic OS"));
    for row in include_str!("../fixtures/panic_hook_truth.jsonl").lines() {
        let sample: Sample = serde_json::from_str(row).unwrap();
        let pad = "X".repeat(sample.padding);
        let mut file = pad.clone() + sample.existing.as_deref().unwrap_or_default();
        let mut info = "panicked at src/demo.rs:123:45".to_owned();
        if sample.kind != "other" {
            info.push_str(":\n");
            info.push_str(&sample.msg);
        }
        let line = panic_log_line("2026-01-01 00:00:00.123 UTC", sample.name.as_deref(), &info);
        let mut last = None;
        let mut events = Vec::new();
        let registrations = if matches!(sample.case.as_str(), "once" | "twice") { 2 } else { 1 };
        for _ in 0..registrations {
            events.push("read");
            if file.is_empty() {
                events.push("version");
            }
            last = merged_panic_log(&file, &header, &line);
            if let Some(text) = last.as_ref() {
                events.push("write");
                if sample.case != "write_error" {
                    file.clone_from(text);
                }
            }
        }
        events.push("previous");
        assert_eq!(events, sample.events, "{}", sample.case);
        assert_eq!(last, sample.text.map(|s| pad + &s), "{}", sample.case);
    }
    assert_eq!(merged_panic_log("", &"v".repeat(10240), "x"), None);
}

#[test]
fn process_local_hook_chains_and_preserves_first_path() {
    const CHILD: &str = "GW2_PANIC_HOOK_TEST_CHILD";
    if env::var_os(CHILD).is_none() {
        let child = process::Command::new(env::current_exe().unwrap())
            .args(["--exact", "process_local_hook_chains_and_preserves_first_path", "--nocapture"])
            .env(CHILD, "1")
            .output()
            .unwrap();
        assert!(
            child.status.success() && String::from_utf8_lossy(&child.stdout).contains("1 passed"),
            "{}\n{}",
            String::from_utf8_lossy(&child.stdout),
            String::from_utf8_lossy(&child.stderr),
        );
        return;
    }

    // Run the real hook on both a named and an anonymous thread. A copy of
    // the log at handoff distinguishes writing before and after the old hook.
    let dir = env::temp_dir().join(format!("gw2-panic-log-{}", process::id()));
    fs::create_dir(&dir).unwrap();
    let path = dir.join("test.txt");
    let ignored = dir.join("ignored.txt");
    let read = path.clone();
    let default = panic::take_hook();
    let (tx, rx) = mpsc::channel();
    panic::set_hook(Box::new(move |info| {
        let _ = tx.send((info.to_string(), fs::read_to_string(&read).ok()));
    }));
    Backtracer::install_panic_log_hook_with(path.to_string_lossy().into_owned(), "first".into());
    let a = thread::Builder::new().name("命名".into()).spawn(|| panic!("one")).unwrap().join();

    Backtracer::install_panic_log_hook_with(ignored.to_string_lossy().into_owned(), "second".into());
    let b = thread::spawn(|| panic::panic_any(String::from("two"))).join();
    let last = fs::read_to_string(&path);
    // An unreadable/unwritable target must still reach the old hook.
    fs::remove_file(&path).unwrap();
    fs::create_dir(&path).unwrap();
    let c = panic::catch_unwind(|| panic!("three"));
    panic::set_hook(default);

    assert!(a.is_err() && b.is_err() && c.is_err());
    let records: Vec<_> = rx.try_iter().collect();
    assert_eq!(records.len(), 3);
    let first = records[0].1.as_deref().unwrap();
    assert!(first.starts_with("Graphwar version: 2.0.60 (first)\n["));
    assert!(first.contains(" UTC] PANIC in thread '命名': "));
    assert!(first.ends_with(&format!("{}\n", records[0].0)));
    let last = last.unwrap();
    assert_eq!(records[1].1.as_deref(), Some(last.as_str()));
    assert!(last.starts_with(first));
    assert_eq!(last.matches("Graphwar version:").count(), 1);
    assert_eq!(last.matches("PANIC in thread '<unnamed>'").count(), 2);
    assert_eq!(last.matches(&records[1].0).count(), 2);
    assert!(records[2].1.is_none() && records[2].0.ends_with("three"));
    assert!(!ignored.exists());
    fs::remove_dir(&path).unwrap();
    fs::remove_dir(&dir).unwrap();
}
