//! Compare the list preview with a full scan of each replay in the selected corpus.
use gw2_rebuild::_scaffold::replay_meta::{parse_with_cap, HEAD_CAP};
use gw2_rebuild::graphwar_replay_player::{gunzip, is_gzip};
use std::collections::BTreeSet;
use std::path::{Path, PathBuf};

fn files(dir: &Path) -> BTreeSet<PathBuf> {
    let mut files = BTreeSet::new();
    for entry in dir.read_dir().expect("cannot list replay corpus") {
        let entry = entry.expect("unreadable replay directory entry");
        let name = entry.file_name();
        if name == "MANIFEST.tsv" || name == "SHA256SUMS" {
            continue;
        }
        if entry.file_type().unwrap().is_file() {
            files.insert(entry.path());
        }
    }
    assert!(!files.is_empty(), "empty replay corpus");
    let frozen = crate::repo_root().join(".reference/replays/gw2-replays-snapshot/replays");
    if frozen.is_dir() && dir.canonicalize().unwrap() == frozen.canonicalize().unwrap() {
        let expected: BTreeSet<_> = include_str!("../../fixtures/replay_player_truth.jsonl")
            .lines()
            .filter(|s| s.starts_with("{\"replay\""))
            .map(|s| {
                let row: serde_json::Value = serde_json::from_str(s).unwrap();
                dir.join(row["replay"].as_str().unwrap())
            })
            .collect();
        assert_eq!(expected.len(), 401);
        assert_eq!(files, expected, "unexpected frozen replay set");
    }
    files
}

#[test]
#[cfg_attr(not(gw2_meta_corpus), ignore = "requires a replay corpus")]
fn corpus_head_cap_equals_full_parse() {
    let dir = std::env::var_os("GW2_REPLAYS_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(crate::replay_corpus);
    let files = files(&dir);
    let mut last = 0;
    let (mut bytes, mut plain, mut scanned, mut with_meta) = (0, 0, 0, 0);
    for path in &files {
        let raw = std::fs::read(path).expect("unreadable replay");
        bytes += raw.len();
        let data = if is_gzip(&raw) {
            gunzip(&raw).expect("bad gzip replay")
        } else {
            raw
        };
        plain += data.len();
        let text = std::str::from_utf8(&data).expect("invalid replay text");
        let head = parse_with_cap(text, HEAD_CAP);
        let full = parse_with_cap(text, usize::MAX);
        scanned += head.scanned;
        with_meta += usize::from(full.ok);
        assert_eq!(
            (
                head.game_name,
                head.axis_mode,
                head.function_mode,
                head.turn_mode,
                head.time_mode
            ),
            (
                full.game_name,
                full.axis_mode,
                full.function_mode,
                full.turn_mode,
                full.time_mode
            ),
            "metadata differs in {}",
            path.display()
        );
        let mut off = 0;
        for line in text.split_inclusive('\n') {
            if [
                "GameNameInfo",
                "AxisModeInfo",
                "FunctionModeInfo",
                "TurnModeInfo",
                "TimeModeInfo",
            ]
            .iter()
            .any(|key| line.contains(key))
            {
                last = last.max(off);
            }
            off += line.len();
        }
    }
    assert!(with_meta > 0, "no metadata found in replay corpus");
    assert!(last < HEAD_CAP, "metadata past the preview limit");
    eprintln!(
        "replay files {}, {with_meta} with metadata, {bytes} bytes, {plain} decoded, {scanned} scanned, last metadata line {last}",
        files.len()
    );
}
