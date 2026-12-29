//! Linux 0x3b5290 and 0x3a2396..0x3a27c6. Reproduce with tools/root_args_oracle.py.
use clap::{error::ErrorKind, Parser};
use gw2_rebuild::_scaffold::re_meta::graphwar_root_node::{classify_cli_error, HelpOutcome};
use gw2_rebuild::graphwar_root_node::{user_args_from, Args};
use serde_json::{json, Value};

#[test]
fn user_args_match_the_native_argument_vectors() {
    #[derive(serde::Deserialize)]
    struct Case {
        case: String,
        argv: Vec<String>,
        cloned: usize,
        capacity: usize,
        user_args: Vec<String>,
    }
    let rows = include_str!("../fixtures/root_arg_collectors.jsonl");
    assert_eq!(rows.lines().count(), 32);
    for line in rows.lines() {
        let row: Case = serde_json::from_str(line).unwrap();
        let result = user_args_from(row.argv);
        assert_eq!(result, row.user_args, "{}", row.case);
        assert_eq!(result.len(), row.cloned + 1, "{}", row.case);
        assert_eq!(result.capacity(), row.capacity, "{}", row.case);
    }
}

#[test]
fn both_argument_passes_match_linux() {
    for line in include_str!("../fixtures/root_args_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let case = &row["case"];
        let argv: Vec<String> = serde_json::from_value(row["argv"].clone()).unwrap();
        let args = user_args_from(argv);
        assert_eq!(json!(args), row["user_args"], "{case}");
        let parsed = Args::try_parse_from(&args);
        let raw = parsed.as_ref().ok().map(|args| {
            json!({
                "broker_address": args.broker_address,
                "crash_report_address": args.crash_report_address,
                "server_port": args.server_port,
                "broadcast_port": args.broadcast_port,
                "logger_port": args.logger_port,
            })
        });
        assert_eq!(json!(raw), row["raw_args"], "{case}");
        let error = parsed.err();
        let kind = error.as_ref().map(|e| e.kind() as u8);
        assert_eq!(json!(kind), row["kind"], "{case}");
        let early = error.as_ref().filter(|error| {
            matches!(
                error.kind(),
                ErrorKind::DisplayHelp | ErrorKind::DisplayVersion
            )
        });
        assert_eq!(
            classify_cli_error(kind) == HelpOutcome::PrintedAndExited,
            early.is_some(),
            "{case}"
        );
        assert_eq!(json!(early.map(|_| 0)), row["exit"], "{case}");
        assert_eq!(
            json!(early.map_or_else(String::new, ToString::to_string)),
            row["stdout"],
            "{case}"
        );
        if early.is_some() {
            continue;
        }
        let mut logs = Vec::new();
        let options = Args::startup_from(args, |_, message| logs.push(message));
        assert_eq!(json!(logs), row["logs"], "{case}");
        assert_eq!(
            json!({
                "broker_address": options.broker_address,
                "broadcast_port": options.broadcast_port,
                "logger_port": options.logger_port,
                "server_port": options.server_port,
                "crash_report_address": options.crash_report_address,
            }),
            row["config"],
            "{case}"
        );
    }
}
