//! Compare the offline reader model with the captured inputs. Setting
//! GW2_ORACLE_PYTHON also replays the original load and save routines.
use gw2_rebuild::_scaffold::replay_reader_model::{load_game, load_games};
use gw2_rebuild::_scaffold::replaydiff::gz::crc32;
use gw2_rebuild::_scaffold::replay_store::compress_replay;
use gw2_rebuild::graphwar_game_recorder::EventInfo;
use gw2_rebuild::graphwar_replay_reader::{replay_file, GraphwarReplayReader, FILE_READ_CAP};
use std::io::Read;

#[derive(serde::Deserialize)]
#[serde(untagged)]
enum Row {
    Directory {
        names: Vec<String>,
        result: Vec<String>,
    },
    Case {
        case: String,
        text: String,
        mode: String,
        plain: String,
    },
    File {
        replay: String,
        count: usize,
        changed: usize,
        size: usize,
        crc: u32,
        exact: bool,
    },
}

fn rows() -> impl Iterator<Item = Row> {
    include_str!("../fixtures/replay_reader_truth.jsonl")
        .lines()
        .map(|line| serde_json::from_str(line).unwrap())
}

fn input(text: &str, mode: &str) -> Vec<u8> {
    let raw = text.as_bytes();
    let mut data = compress_replay(raw);
    match mode {
        "gzip" | "missing" => {}
        "plain" => return raw.to_owned(),
        "zero" => return vec![],
        "bad_utf8" => return compress_replay(&[raw, b"\n\xff\n", raw].concat()),
        "truncated" => data.truncate(data.len() - 4),
        "crc" => {
            let trailer = data.len() - 8;
            data[trailer] ^= 1;
        }
        "multi" => data.extend_from_within(..),
        "garbage" => data.extend_from_slice(b"unused"),
        _ => panic!("unknown case {mode}"),
    }
    data
}

fn serialize(events: &[EventInfo]) -> String {
    let mut text = String::new();
    for e in events {
        text.push_str(&e.to_json_line());
        text.push('\n');
    }
    text
}

#[test]
fn list_refresh_and_gzip_or_line_failure_scope() {
    let mut reader = GraphwarReplayReader::default();
    assert_eq!(std::mem::size_of_val(&reader), 24);
    let mut counts = (0, 0);
    for row in rows() {
        match row {
            Row::Directory { names, result } => {
                reader.games = load_games(names);
                assert_eq!(reader.games.capacity(), result.len());
                assert_eq!(reader.games, result);
                counts.0 += 1;
            }
            Row::Case {
                case,
                text,
                mode,
                plain,
            } => {
                assert_eq!(replay_file(&case), format!("user://replays/{case}"));
                assert_eq!(FILE_READ_CAP, 10_000_000);
                let events = (mode != "missing")
                    .then(|| load_game(&case, &input(&text, &mode)))
                    .unwrap_or_default();
                assert_eq!(serialize(&events), plain, "{case}");
                counts.1 += 1;
            }
            Row::File { .. } => {}
        }
    }
    assert_eq!(counts, (4, 17));
}

#[test]
#[cfg_attr(not(gw2_snapshot), ignore = "requires the private frozen replay snapshot")]
fn frozen_replays_compare_original_input_and_typed_reencode_separately() {
    let dir = gw2_re::repo_root()
        .join(".reference/replays/gw2-replays-snapshot/replays");
    assert!(dir.is_dir(), "missing frozen replay snapshot");
    let mut files = 0;
    let mut unchanged = 0;
    let mut loaded = 0;
    let mut changes = 0;
    let mut recompressed = Vec::new();
    for row in rows() {
        let Row::File {
            replay,
            count,
            changed,
            size,
            crc,
            exact,
        } = row
        else {
            continue;
        };
        let bytes = std::fs::read(dir.join(&replay)).unwrap();
        let mut raw = String::new();
        flate2::read::GzDecoder::new(&bytes[..])
            .read_to_string(&mut raw)
            .unwrap();
        assert_eq!(
            compress_replay(raw.as_bytes()),
            bytes,
            "compression alone {replay}"
        );

        let events = load_game(&replay, &bytes);
        assert_eq!(events.len(), count, "decoded {replay}");
        let text = serialize(&events);
        let packed = compress_replay(text.as_bytes());
        assert_eq!(raw.lines().count(), count);
        assert_eq!(
            raw.lines()
                .zip(text.lines())
                .filter(|(a, b)| a != b)
                .count(),
            changed
        );
        assert_eq!(
            (packed.len(), crc32(&packed), packed == bytes),
            (size, crc, exact),
            "{replay}"
        );
        recompressed.extend_from_slice(&packed);
        files += 1;
        unchanged += usize::from(exact);
        loaded += count;
        changes += changed;
    }
    assert_eq!(files, 401);
    eprintln!(
        "{files} replays {loaded} events {unchanged} unchanged {changes} changed lines {} bytes",
        recompressed.len()
    );
    if let Some(python) = std::env::var_os("GW2_ORACLE_PYTHON") {
        let output = std::process::Command::new(python)
            .args(["tools/replay_reader_oracle.py", "--gzip-bytes"])
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        assert_eq!(output.stdout.len(), recompressed.len());
        assert_eq!(
            output
                .stdout
                .iter()
                .zip(&recompressed)
                .position(|(a, b)| a != b),
            None
        );
    }
}
